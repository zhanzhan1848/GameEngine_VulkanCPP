#!/usr/bin/env python3
"""Collect Sponza SC/Nanite lifecycle observations from one real native host per process."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
CASES = {"A": (False, False), "SC": (True, False), "Nanite": (False, True), "both": (True, True)}
OWNERS = ("sc", "nanite")
COUNTERS = ("live_handles", "live_bytes", "retiring_handles", "retiring_bytes",
            "peak_in_flight_bytes", "create_failures")
EVENTS = ("initialized", "submitted", "completed", "drained")
PAGE_COUNTERS = ("page_requests", "page_allocations", "page_draws", "page_fallbacks", "pool_generation")
V5_SUN = ROOT / "Testing/DynamicGI/sponza_reference_receivers/sponza-sun.txt"
# Static 54c3e32f/prod-abba Sponza profile from Testing/DynamicGI/bench_bounce.py.
# The frame count is caller-controlled. Capturing a ledger is not a timing run.
V5_VULKAN = dict(
    PRIMAL_TEST_NATIVE_1080="1", PRIMAL_RENDER_SCALE="0.5", PRIMAL_TONE_ADAPT="0", PRIMAL_TONE_EV="0",
    PRIMAL_FRAME_TIMING="1", SPONZA_TIMING_ONLY="1", SPONZA_REFERENCE="1", PRIMAL_RG_TIMESTAMPS="0",
    PRIMAL_VK_PASS_TIMESTAMP_AUDIT="1", PRIMAL_VK_BOUNCE_TIMESTAMPS="all", PRIMAL_VK_WORLD_LIGHTS="1",
    PRIMAL_SC_OWNER_CARD_DIRECTORY="1", DDGI_RAY_SAMPLE="7", DDGI_MEASURED_GEOMETRY="1",
    SPGI_DDGI_VISIBILITY="2", PRIMAL_VK_LIGHT_SHADOW_PAGES="16", DDGI_FAR_UPDATE_AUDIT="1",
    PRIMAL_VK_SUN_RECEIVER_CACHE="1", PRIMAL_VK_SUN_SCREEN_CACHE="1", PRIMAL_VK_SUN_DEPTH_REUSE="1",
    PRIMAL_VK_SUN_INTERVALS="1", PRIMAL_GI_FIXED_SCALE="0.25", PRIMAL_VK_PRESENT_TIMING="1",
    PRIMAL_VK_MEM_BUDGET_DIAG="1", PRIMAL_GI_VIS_DIVISOR="4", PRIMAL_SC_RADIOSITY_STRIDE="4",
    PRIMAL_VK_WORLD_BOUNCE_SPACING="64", PRIMAL_VK_WORLD_BOUNCE_REUSE="1", PRIMAL_SC_BUDGET="8",
    PRIMAL_VK_WORLD_BOUNCE_SAMPLES="256",
)
# Metal's host owns a different native extent. Record its workload separately.
V5_METAL = dict(PRIMAL_WORLD_LIGHTS="1", PRIMAL_WORLD_BOUNCE_SAMPLES="256", PRIMAL_WORLD_BOUNCE_SPACING="64",
                PRIMAL_LIGHT_SHADOW_PAGES="16", PRIMAL_SC_OWNER_CARD_DIRECTORY="1")


def digest(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            hasher.update(block)
    return hasher.hexdigest()


def write_json(path: Path, payload: dict) -> None:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def git(*args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=ROOT, text=True).strip()


def d3d12_validation(log: str) -> dict:
    """Check error/warning coverage independently of all-severity capture."""
    if ("[D3D12:init] stage 1.2 debug layer enabled" not in log or "adapter=hw)" not in log or
            re.search(r"DXGI_ERROR_|ID3D12InfoQueue unavailable|severity=(?:CORRUPTION|ERROR)|"
                      r"storage filter denied|message count limit dropped|adapter=WARP|"
                      r"InfoQueue validation failed|hr=0x8[0-9a-f]{7}", log, re.I)):
        raise ValueError("missing hardware validation or D3D12 error")
    # The SDK storage filter is captured before any application filter push.
    # Severity 3 is D3D12_MESSAGE_SEVERITY_INFO. No IDs, categories, other
    # severities, additional filter layers or later losses may be hidden.
    tags = ("[P1StorageFilter]", "[P1InfoQueue]", "[P1ValidationEnd]")
    found = [(line, tag) for line in log.splitlines() for tag in tags if tag in line]
    if [tag for _, tag in found] != [tags[0], tags[1], tags[0], tags[2]]:
        raise ValueError("missing, duplicate or unordered InfoQueue evidence")
    common = r" allow categories=- severities=- ids=- deny categories=- severities="
    counts = r" denied=(\d+) discarded=0 stored=(\d+)"
    patterns = (r"initial depth=1" + common + r"(3|-) ids=-" + counts,
                "before_filters" + counts, r"installed depth=2" + common + "- ids=-" + counts,
                r"checks=([1-9]\d*) denied=(\d+) discarded=0 unreadable=0 warnings=(\d+) errors=0")
    rows = []
    for (line, tag), pattern in zip(found, patterns):
        match = re.fullmatch(r"(?:\d+: )?(?:\[PRIMAL:INFO\]\[RHI\.D3D12\] )?" +
                             re.escape(tag) + " " + pattern, line.strip())
        if not match:
            raise ValueError(f"invalid or incomplete {tag} record")
        rows.append(match.groups())
    severity, denied, stored = rows[0]
    checks, final, warnings = rows[3]
    if ((denied, stored) != rows[1] or rows[2] != rows[1] or final != denied or
            (int(denied) and severity != "3") or int(checks) < 2):
        raise ValueError("unexpected or unaccounted InfoQueue loss")
    result = dict(initial_denied=int(denied), initial_severity="INFO" if severity == "3" else None,
                  warnings=int(warnings), errors=0, checks=int(checks), error_coverage=True,
                  all_messages_retained=int(denied) == 0)
    # Keep existing receipts replayable. A histogram, when present, must
    # reconcile exactly and have an actual validation message for every ID.
    if "[P1WarningCount]" in log:
        by_id = {}
        for line in log.splitlines():
            if "[P1WarningCount]" not in line:
                continue
            hit = re.fullmatch(r"(?:\d+: )?(?:\[PRIMAL:INFO\]\[RHI\.D3D12\] )?"
                               r"\[P1WarningCount\] id=(0|[1-9]\d*) count=([1-9]\d*)", line.strip())
            if not hit or hit[1] in by_id:
                raise ValueError("malformed or duplicate warning counter")
            by_id[hit[1]] = int(hit[2])
        examples = set(re.findall(r"\[D3D12:validation\][^\r\n]*? id=(\d+) severity=WARNING:", log))
        if set(by_id) != examples or sum(by_id.values()) != result["warnings"]:
            raise ValueError("warning counts do not match InfoQueue")
        result["warning_ids"] = by_id
    return result


# Only these persistent Windows workflow build roots can accompany the
# clean tracked tree. A name alone does not establish a CMake output tree.
WINDOWS_BUILD = re.compile(r"build-(?:winparity|d3d12|bvhperf|rui|skel|sponza-p[0-4])")


def cmake_outputs(root: Path, status: list[str]) -> dict:
    hashes = {}
    for line in status:
        name = line[3:-1]
        if not (line == f"?? {name}/" and WINDOWS_BUILD.fullmatch(name)):
            continue
        directory = root / name
        cache = directory / "CMakeCache.txt"
        if (directory.resolve() != directory or not cache.is_file() or cache.resolve() != cache or
                not (directory / "CMakeFiles").is_dir()):
            continue
        data = cache.read_bytes()
        fields = dict(re.findall(rb"^CMAKE_(HOME_DIRECTORY|CACHEFILE_DIR):INTERNAL=([^\r\n]+)", data, re.M))
        if (Path(os.fsdecode(fields.get(b"HOME_DIRECTORY", b""))) == root and
                Path(os.fsdecode(fields.get(b"CACHEFILE_DIR", b""))) == directory):
            hashes[name] = hashlib.sha256(data).hexdigest()
    return hashes


def source_status() -> dict:
    """Keep generated logs visible but reject untracked build inputs on persistent CI workers."""
    status = git("status", "--porcelain", "--untracked-files=normal").splitlines()
    sources = git("ls-files", "--others", "--exclude-standard", "--", "CMakeLists.txt",
                  "Engine", "EngineDLL", "EngineTest", "PrimalPlayer", "Tools/PrimalPlayer", "Tools/RenderBaseline",
                  "Testing/DynamicGI", "cmake", "scripts", ".github/workflows").splitlines()
    suffixes = {".cpp", ".cc", ".c", ".cxx", ".h", ".hpp", ".inl", ".mm", ".m", ".cmake",
                ".glsl", ".wgsl", ".hlsl", ".hlsli", ".metal", ".frag", ".vert", ".comp",
                ".py", ".sh", ".ps1", ".yml", ".mjs"}
    return dict(sha=git("rev-parse", "HEAD"), worktree_status=status, worktree_dirty=bool(status),
                cmake_outputs=cmake_outputs(ROOT, status),
                tracked_changes=git("diff", "--name-only", "HEAD").splitlines(),
                untracked_sources=[s for s in sources if Path(s).suffix.lower() in suffixes or
                                   Path(s).name == "CMakeLists.txt"])


def shader_inputs(root: Path, backend: str) -> dict:
    # Inventory of available code, not proof of a particular pipeline binding.
    trees = ["Engine/Graphics/Vulkan/shaders"] if backend == "vulkan" else [
        "Engine/Graphics/Metal/shaders", "EngineTest/shaders",
    ]
    suffixes = (".spv",) if backend == "vulkan" else (".metal", ".h", ".metalh")
    return {path.relative_to(root).as_posix(): digest(path)
            for tree in trees for path in sorted((root / tree).rglob("*"))
            if path.suffix in suffixes and path.is_file()}


def scene_observation(log: str, backend: str) -> dict:
    if backend == "metal":
        meshes = re.search(r"\[TestModularPipeline\] Loaded (\d+) meshes", log)
        proxies = re.search(r"\[TestModularPipeline\] Added (\d+) proxies", log)
        device = re.search(r"\[MetalSponza\] device=([^\r\n]+)", log)
    else:
        meshes = re.search(r"\[Part30\.4\] Loaded (\d+) meshes from Sponza\.model", log)
        proxies = re.search(r"\[Part30\.4\] Scene proxies: (\d+)", log)
        if backend == "d3d12":
            device = re.search(r"\[Part30\.4\] D3D12 device: ([^\r\n]+)", log)
            if "[VulkanDevice] Picked physical device:" in log:
                raise ValueError("requested D3D12 but the process selected Vulkan")
        else:
            device = re.search(r"\[VulkanDevice\] Picked physical device: ([^\r\n]+)", log)
            if "[Part30.4] D3D12 device:" in log:
                raise ValueError("requested Vulkan but the process selected D3D12")
    if not meshes or not proxies or not int(meshes[1]) or not int(proxies[1]):
        raise ValueError(f"missing {backend} Sponza mesh and proxy evidence")
    failure = re.search(r"VK_ERROR_DEVICE_LOST|Validation Error:|\[Vulkan validation\]\s+ERROR|GPU (?:page )?fault|"
                        r"MTLCommandBufferErrorDomain|render submission failed|command recording failed|"
                        r"double-free (?:texture|buffer)|segmentation fault", log, re.I)
    if failure:
        raise ValueError(f"render log contains {failure[0]}")
    return {"meshes": int(meshes[1]), "proxies": int(proxies[1]),
            "adapter": device[1].strip() if device else None}


def prepare_v5_assets(asset_dir: Path, cache: Path, report: dict) -> None:
    report["lights_sha256"] = digest(V5_SUN)
    if (report["model_sha256"] != "b0c1f2d5e583508aab922c6e4c2c38cf2a564f952709f45827ac10d4c4757390"
            or report["lights_sha256"] != "df6ba380d50ca544e32bb7b74e4bee5d8378904b5c9bbf49e000b85da1b0f5a5"):
        raise ValueError("V5 Sponza model or sun differs from the frozen fixture")
    # The native host can rebuild the cache on a read error. Isolate the asset.
    source = asset_dir / "Sponza_global_sdf.v3.cache"
    report["sdf_source"] = str(source)
    report["sdf_sha256"] = digest(source)
    shutil.copyfile(source, cache)
    if digest(cache) != report["sdf_sha256"]:
        raise ValueError("SDF cache copy changed")


def v5_observation(log: str, backend: str, settings: dict) -> dict:
    lights = settings["PRIMAL_TEST_LIGHT_FILE"]
    cache = settings["PRIMAL_SDF_CACHE_PATH"]
    sponza_host = backend in ("vulkan", "d3d12")
    marker = (f"[WorldLightFixture] loaded lights=1 file={lights}" if sponza_host else
              f"[TestModularPipeline] Loaded 1 lights from {lights}")
    if marker not in log or f"[OfflineSDFMerger] Loaded cache: {cache}" not in log:
        raise ValueError("missing V5 shadowed sun or SDF cache load")
    ibl = ("[Part37] IBL wired to pipeline" if sponza_host else
           "[TestModularPipeline] Vulkan-reference sunset IBL wired")
    if ibl not in log or "IBL unavailable" in log or "InitializeIBL failed" in log:
        raise ValueError("missing required V5 environment lighting")
    extent = "1920x1080" if sponza_host else "1280x720"
    grid = "30x17" if sponza_host else "20x12"
    if (f" render={extent}" not in log or (sponza_host
            and f"[WorldGI.NativeExtent] image={extent} desc={extent}" not in log)):
        raise ValueError(f"V5 requires {extent} render extent on {backend}")
    if (f"[WorldBounceReference] grid={grid} cosine_samples=256 " not in log
            or "[WorldBounceReference] initialization failed" in log):
        raise ValueError("V5 bounce estimator did not initialize at the expected grid and 256 spp")
    return {"render_extent": extent, "bounce_grid": grid, "cosine_samples": 256, "lights": 1}


def _check_counts(row: dict, fields: tuple[str, ...], location: str) -> None:
    for field in fields:
        if type(row.get(field)) is not int or row[field] < 0:
            raise ValueError(f"{location}: invalid {field}")


def read_trace(path: Path, case: str, frames: int, page_draw: bool = False) -> dict:
    snapshots = []
    with path.open(encoding="utf-8") as source:
        for number, line in enumerate(source, 1):
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"line {number}: invalid trace event")
            if row.get("event") not in EVENTS:
                continue
            if row.get("phase") != "P1":
                raise ValueError(f"line {number}: wrong phase")
            _check_counts(row, ("frame", "ticket", "completed_ticket"), f"line {number}")
            for owner in OWNERS:
                stats = row.get(owner)
                if not isinstance(stats, dict):
                    raise ValueError(f"line {number}: missing {owner} ledger")
                _check_counts(stats, COUNTERS, f"line {number} {owner}")
                if stats["peak_in_flight_bytes"] < stats["live_bytes"] + stats["retiring_bytes"]:
                    raise ValueError(f"line {number}: inconsistent {owner} in-flight bytes")
                if stats["create_failures"]:
                    raise ValueError(f"line {number}: {owner} allocation failure")
            snapshots.append(row)

    if not snapshots or snapshots[0]["event"] != "initialized" or snapshots[-1]["event"] != "drained":
        raise ValueError("missing initial or drained snapshot")
    counts = {event: sum(s["event"] == event for s in snapshots) for event in EVENTS}
    if counts["initialized"] != 1 or counts["drained"] != 1 or counts["submitted"] != frames:
        raise ValueError(f"expected {frames} submissions with one initialization and drain, got {counts}")
    submitted = completed = last_completion = 0
    sc_fallback = CASES[case][0] and snapshots[0].get("sc_effective") is False
    previous_frame = None
    last_submit = None
    for row in snapshots:
        event = row["event"]
        for owner, expected in zip(OWNERS, CASES[case]):
            effective = expected and not (owner == "sc" and sc_fallback)
            if row.get(owner + "_requested") is not expected or row.get(owner + "_effective") is not effective:
                raise ValueError(f"{owner} switch mismatch at {event} frame {row['frame']}")
        if event == "submitted":
            if row["ticket"] <= submitted or (previous_frame is not None and row["frame"] != previous_frame + 1):
                raise ValueError("non-increasing submission ticket or non-contiguous frame sequence")
            submitted, previous_frame, last_submit = row["ticket"], row["frame"], row
        if row["ticket"] != submitted or not completed <= row["completed_ticket"] <= submitted:
            raise ValueError("completion regressed or exceeded submitted work")
        completed = row["completed_ticket"]
        if event == "completed":
            if completed <= last_completion:
                raise ValueError("completion event did not advance")
            last_completion = completed
    if last_completion != submitted or completed != submitted:
        raise ValueError("drain did not complete the last submitted ticket")

    owners = {}
    for owner, enabled in zip(OWNERS, CASES[case]):
        drained = snapshots[-1][owner]
        if any(drained[key] for key in COUNTERS[:4]):
            raise ValueError(f"{owner} still has live or retiring resources after drain: {drained}")
        maxima = {key: max(s[owner][key] for s in snapshots) for key in COUNTERS}
        if not enabled and not maxima["live_bytes"]:
            raise ValueError(f"no {owner} baseline allocation observed")
        owners[owner] = {"observed_max": maxima, "last_submission": last_submit[owner], "drained": drained}
    if sc_fallback and (last_submit["sc"]["live_handles"] != 6 or not last_submit["sc"]["live_bytes"]):
        raise ValueError("SC fallback lacks the six live baseline atlases")
    page_stats = None
    if any(key in last_submit for key in PAGE_COUNTERS):
        _check_counts(last_submit, PAGE_COUNTERS, "final page accounting")
        page_stats = {key: last_submit[key] for key in PAGE_COUNTERS}
    if page_draw and (not page_stats or not last_submit["nanite"]["live_bytes"] or not all(page_stats[field] for field in
                      ("page_requests", "page_allocations", "page_draws", "pool_generation"))):
        raise ValueError("page draw requested without proof of page allocation and submitted draw")
    return {"event_counts": counts, "last_ticket": submitted, "completed_ticket": completed,
            "sc_fallback": sc_fallback,
            "nanite_pages": page_stats, "page_payload_readback": "unmeasured",
            "physical_committed_bytes": last_submit.get("physical_committed_bytes"),
            "physical_reason": last_submit.get("physical_reason"),
            "switches": {key: last_submit[key] for key in
                         ("sc_requested", "sc_effective", "nanite_requested", "nanite_effective")},
            "owners": owners}


def light_slot_observation(log: str, trace: Path, backend: str, v5: bool) -> dict:
    """Join every CPU upload and descriptor input to the host timeline."""
    frames = range(121)
    # Metal retains the lighting producer. Vulkan V5 may omit it even
    # when the old allocation policy keeps all six baseline atlases.
    expect_eval = not (v5 and backend == "vulkan")
    pattern = re.compile(
        r"(?:\[PRIMAL:INFO\]\[Render\] )?\[P1\.Light(Upload|Eval)\] frame=([0-9]+) slot=([0-9]+)"
        r" serial=([0-9]+) lights=([0-9]+) dispatch=([0-9]+) light_count=([0-9]+) cards=([0-9]+)")
    submit = re.compile(r"(?:\[PRIMAL:INFO\]\[Render\] )?\[P1\.LightSubmit\] frame=([0-9]+)"
                        r" slot=([0-9]+) serial=([0-9]+) ticket=([0-9]+)")
    last_serial = [0, 0, 0]
    host = []
    uploads = {}
    tags = []
    for line in log.splitlines():
        if "[P1.LightSubmit" in line:
            hit = submit.fullmatch(line.strip())
            if not hit:
                raise ValueError("malformed light submission")
            frame, slot, serial, ticket = map(int, hit.groups())
            if (frame != len(host) or slot != frame % 3 or ticket != frame + 1 or
                    not last_serial[slot] < serial < 2**64):
                raise ValueError(f"invalid host light receipt at frame {frame}")
            tags.append((frame, "Submit"))
            host.append((slot, serial, ticket))
            last_serial[slot] = serial
            continue
        if "[P1.LightUpload" not in line and "[P1.LightEval" not in line:
            continue
        match = pattern.fullmatch(line.strip())
        if not match:
            raise ValueError("malformed light slot record")
        frame, slot, serial, lights, dispatch, count, cards = map(int, match.groups()[1:])
        tags.append((frame, match[1]))
        if (frame not in frames or slot != frame % 3 or not frame // 3 < serial < 2**64 or
                max(lights, dispatch) >= 2**64 - 1 or not 1 <= count <= 64 or
                not 1 <= cards <= 4096 or (v5 and count != 1)):
            raise ValueError(f"invalid light slot data at frame {frame}")
        row = dict(frame=frame, slot=slot, serial=serial, lights=lights, dispatch=dispatch,
                   light_count=count, cards=cards)
        if match[1] == "Upload":
            uploads[frame] = row
        elif row != uploads.get(frame):
            raise ValueError(f"LightEval inputs differ from the upload at frame {frame}")

    stages = ("Upload", "Eval") if expect_eval else ("Upload",)
    expected = [(frame, tag) for frame in frames for tag in (*stages, "Submit")]
    if len(host) != 121:
        raise ValueError("need 121 host light submissions")
    if tags != expected:
        raise ValueError(f"missing, duplicate or unexpected light samples for frames {frames}: "
                         f"{[(f, tag) for f, tag in tags if tag != 'Submit']}")
    if len({uploads[i][field] for i in range(3) for field in ("lights", "dispatch")}) != 6:
        raise ValueError("light or dispatch handle aliased across slots")
    for frame in range(3, len(frames)):
        if any(uploads[frame][key] != uploads[frame % 3][key] for key in ("lights", "dispatch")):
            raise ValueError(f"light slot was replaced at frame {frame}")

    # read_trace verifies the lifecycle and final drain. Here require that a
    # completed event preceding each submission already covers its prior use.
    submitted = completed = 0
    with trace.open(encoding="utf-8") as stream:
        for line in stream:
            event = json.loads(line)
            if event.get("event") == "completed":
                completed = event["completed_ticket"]
            if event.get("event") != "submitted":
                continue
            frame = submitted
            submitted += 1
            if (event["frame"] != submitted or event["ticket"] != submitted or
                    event["completed_ticket"] != completed or not max(0, submitted - 3) <= completed < submitted):
                raise ValueError(f"light slot reused without covering completion at frame {frame}")
            if frame in uploads:
                if (uploads[frame]["slot"], uploads[frame]["serial"], event["ticket"]) != host[frame]:
                    raise ValueError(f"light upload differs from host receipt at frame {frame}")
                uploads[frame].update(ticket=submitted, completed_ticket=completed)
    if submitted != 121 or completed != submitted:
        raise ValueError("light slot observations require 121 submissions and a final drain")
    return dict(host_submissions=len(host), samples=list(uploads.values()), light_eval_inputs="observed" if expect_eval else "absent",
                gpu_consumption="unmeasured")


def collect_case(args: argparse.Namespace, name: str) -> dict:
    folder = args.out / name
    folder.mkdir()
    trace, log = folder / "p1.jsonl", folder / "render.log"
    sc, nanite = CASES[name]
    # Match bench_bounce.py's isolation and keep both hosts' existing quality defaults.
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("LUMEN_COMPARE_", "PRIMAL_", "DDGI_", "SPGI_", "SPONZA_", "GI_", "SC_",
                                "RHI_TEST_", "FROXEL", "SSR", "MODULAR_CAPTURE_", "SDF_", "OFFLINE_SDF_"))}
    settings = dict(PRIMAL_P1_TRACE=str(trace), PRIMAL_P1_SC=str(int(sc)), PRIMAL_P1_NANITE=str(int(nanite)),
                    PRIMAL_TEST_ASSET_DIR=str(args.asset_dir), PRIMAL_TEST_MODEL="Sponza.model",
                    PRIMAL_SHADER_ROOT=str(args.shader_root), SPONZA_MAX_FRAMES=str(args.frames),
                    SPGI_CAM_LOCK="1", PRIMAL_FIXED_DT="0.016")
    if args.backend == "vulkan":
        settings["RHI_TEST_PLATFORM"] = "vulkan"
    if args.v5:
        settings.update(V5_VULKAN if args.backend == "vulkan" else V5_METAL)
        settings.update(PRIMAL_TEST_LIGHT_FILE=str(V5_SUN), PRIMAL_SDF_CACHE_PATH=str(args.out / "v5-sdf.cache"))
    if args.page_draw:
        settings["PRIMAL_P1_PAGE_DRAW"] = "1"
    if getattr(args, "light_slots", False):
        settings["PRIMAL_P1_SC_LIGHT_SLOTS"] = "1"
    run = {"case": name, "command": [str(args.binary)], "cwd": str(args.shader_root), "environment": settings,
           "log": str(log), "trace": str(trace), "returncode": None, "status": "failed"}
    try:
        with log.open("w", encoding="utf-8") as stream:
            process = subprocess.run(run["command"], env=env | settings, cwd=args.shader_root,
                                     stdout=stream, stderr=subprocess.STDOUT, timeout=args.timeout)
        run["returncode"] = process.returncode
        if process.returncode:
            raise ValueError(f"host exited with code {process.returncode}")
        output = log.read_text(encoding="utf-8", errors="replace")
        run["scene"] = scene_observation(output, args.backend)
        if args.v5:
            run["scene"]["v5"] = v5_observation(output, args.backend, settings)
        run.update(read_trace(trace, name, args.frames, args.page_draw))
        if getattr(args, "light_slots", False):
            run["light_slots"] = light_slot_observation(output, trace, args.backend, args.v5)
        if run["sc_fallback"]:
            if "[P1] sc_on_demand requested=1 effective=0 atlas_ledger_live=6 " not in output:
                raise ValueError("missing explicit SC fallback and atlas evidence in render log")
            run.update(status="fallback_observed", reason="SC request retained the six baseline atlases")
        else:
            run["status"] = "observed"
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        run["reason"] = str(exc)
    for file in (log, trace):
        if file.is_file():
            run[file.name + "_sha256"] = digest(file)
    write_json(folder / "run.json", run)
    return run


def compare_to_baseline(runs: dict) -> dict:
    baseline = runs.get("A", {})
    comparisons = {}
    if baseline.get("status") != "observed":
        return comparisons
    for name, run in runs.items():
        if name == "A" or run["status"] != "observed":
            continue
        if run["scene"] != baseline["scene"]:
            raise ValueError(f"scene or adapter mismatch between A and {name}")
        comparisons[name] = {
            owner: {key: run["owners"][owner]["observed_max"][key] - baseline["owners"][owner]["observed_max"][key]
                    for key in COUNTERS} for owner in OWNERS
        }
    return comparisons


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--backend", choices=("metal", "vulkan"), required=True)
    parser.add_argument("--out", type=Path, required=True, help="New or empty evidence directory")
    parser.add_argument("--frames", type=int, help="Submission count, default 120 or 121 with --light-slots")
    parser.add_argument("--light-slots", action="store_true",
                        help="Diagnose three light and dispatch slots for 121 frames, outside PC acceptance")
    parser.add_argument("--case", choices=[*CASES, "all"], default="all")
    parser.add_argument("--v5", action="store_true", help="Static V5 single-sun fixture (Vulkan 1080p or Metal host extent)")
    parser.add_argument("--page-draw", action="store_true", help="Require real Nanite page allocation and draw submission")
    parser.add_argument("--asset-dir", type=Path, default=os.environ.get("PRIMAL_TEST_ASSET_DIR", ROOT / "EngineTest/assets"))
    parser.add_argument("--shader-root", type=Path, default=os.environ.get("PRIMAL_SHADER_ROOT", ROOT))
    parser.add_argument("--timeout", type=int, default=600, help="Per-host timeout in seconds")
    args = parser.parse_args(argv)
    if args.frames is None:
        args.frames = 121 if args.light_slots else 120
    if args.light_slots and args.frames != 121:
        parser.error("--light-slots requires --frames 121")
    if args.frames <= 0 or args.timeout <= 0:
        parser.error("--frames and --timeout must be positive")
    for key in ("out", "binary", "asset_dir", "shader_root"):
        setattr(args, key, getattr(args, key).resolve())
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        parser.error("--out must be new or empty")
    args.out.mkdir(parents=True, exist_ok=True)
    report = {
        "phase": "P1", "scope": "native_sponza_owner_lifecycle", "backend": args.backend,
        "profile": f"v5_static_{args.backend}" if args.v5 else "host_default",
        "frames": args.frames, "p1_signed_off": False, "performance": "unmeasured", "quality": "unmeasured",
        "rerun_command": shlex.join([sys.executable, str(Path(__file__).resolve()), "--binary", str(args.binary),
            "--backend", args.backend, "--asset-dir", str(args.asset_dir), "--shader-root", str(args.shader_root),
            "--frames", str(args.frames), "--case", args.case, "--timeout", str(args.timeout),
            "--out", str(args.out) + "-rerun"] + (["--page-draw"] if args.page_draw else [])
            + (["--v5"] if args.v5 else []) + (["--light-slots"] if args.light_slots else [])),
        "runs": {}, "status": "failed",
    }
    if args.light_slots:
        report.update(scope="diagnostic_light_dispatch_slots", diagnostic_only=True)
    cache = args.out / "v5-sdf.cache"
    try:
        report["sha"] = git("rev-parse", "HEAD")
        report["worktree_dirty"] = bool(git("status", "--porcelain", "--untracked-files=normal"))
        report["binary_sha256"] = digest(args.binary)
        report["model_sha256"] = digest(args.asset_dir / "Sponza.model")
        if args.v5:
            prepare_v5_assets(args.asset_dir, cache, report)
        shaders = shader_inputs(args.shader_root, args.backend)
        if not shaders:
            raise ValueError("no shader inputs found at the selected shader root")
        shader_file = args.out / "shader-inputs.json"
        write_json(shader_file, shaders)
        report["shader_inputs_sha256"] = digest(shader_file)
        for name in (CASES if args.case == "all" else [args.case]):
            run = report["runs"][name] = collect_case(args, name)
            print(f"{name} {run['status']} {run.get('reason', '')}".rstrip(), flush=True)
            write_json(args.out / "report.json", report)
        report["candidate_minus_A_observed_max"] = compare_to_baseline(report["runs"])
        states = {r["status"] for r in report["runs"].values()}
        if states <= {"observed", "fallback_observed"}:
            report["status"] = "fallback_observed" if "fallback_observed" in states else "observed"
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        report["reason"] = str(exc)
        print(str(exc), file=sys.stderr)
    if args.v5 and cache.is_file():
        if digest(cache) == report["sdf_sha256"]:
            cache.unlink()
        else:
            report.update(status="failed", reason="host modified the V5 SDF cache")
            report.pop("candidate_minus_A_observed_max", None)
    write_json(args.out / "report.json", report)
    return 0 if report["status"] in ("observed", "fallback_observed") else 1


if __name__ == "__main__":
    sys.exit(main())
