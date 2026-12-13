#!/usr/bin/env python3
"""Vulkan and opt-in D3D12 Sponza owner lifetimes on the Windows 6 GB runner, with shared linear maps."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Tools.RenderBaseline import run_p1_native as native, run_p1_stress as stress
from Tools.RenderBaseline.webgpu_receipt import load_p1_browser_json
from scripts import build_d3d12_shaders as dxil, fetch_assets

MIB = 1024 * 1024
RECORDING_FAILURES = ("discard", "lost-receipt")
LIGHT_SAMPLES = ("both", "off", "on", "restored")
STATIC_FRAMES, CYCLES = stress.IMAGE_WARMUP + 1, 20
STRESS_FRAMES = stress.WARMUP + CYCLES * stress.STEPS
GPU = re.compile(r"(?:NVIDIA )?GeForce GTX 1060(?: 6GB)?", re.I)
SUN_SHA = "df6ba380d50ca544e32bb7b74e4bee5d8378904b5c9bbf49e000b85da1b0f5a5"
# Polling and headroom are safety checks, not a reservation or a claim about peak residency.
START_FREE_MIB, RESERVE_MIB = 4608, 512
REQUIRED_SHADERS = (
    "Forward/DeferredLighting_world_atlas.frag.spv", "Lumen/WorldBounceReference.comp.spv",
    "Lumen/WorldBounceReconstruct.comp.spv", "Lumen/SurfaceCachePageClear.comp.spv",
    "Lumen/SurfaceCacheLightEval_world_atlas.comp.spv", "Lumen/SurfaceCacheIndirectTrace.comp.spv",
    "Lumen/SurfaceCacheIndirectResolve.comp.spv", "Lumen/SurfaceCacheIndirectReconstruct.comp.spv",
)


def dxil_inputs(root: Path) -> dict:
    """Verify the project's DXC manifest, sources and compiled products without rebuilding."""
    folder = root / "EngineTest/shaders/d3d12"
    dxil.check(dxil.catalog(), folder, partial=False)
    artifacts = dxil.load_manifest(folder / dxil.MANIFEST)
    required = {name.removesuffix(".spv") + ".cso" for name in REQUIRED_SHADERS}
    if not required.issubset(artifacts):
        raise ValueError("missing D3D12 World GI or surface cache shader")
    seen = {}
    for name, recipe in artifacts.items():
        data = (folder / name).read_bytes()
        # Use the same FNV-1a/64 identifier as the successful D3D12 PSO creation log.
        # SHA-256 remains the provenance record checked by the project's DXC gate.
        if data[:4] != b"DXBC" or b"DXIL" not in data or hashlib.sha256(data).hexdigest() != recipe["cso_sha256"]:
            raise ValueError(f"invalid DXIL: {name}")
        fingerprint = 0xcbf29ce484222325
        for value in data:
            fingerprint = ((fingerprint ^ value) * 0x100000001b3) & 0xffffffffffffffff
        seen[name] = dict(bytes=len(data), fnv64=fingerprint, sha256=recipe["cso_sha256"],
                          stage=recipe["profile"].split("_")[0].upper())
    return seen


def verify_dxil(log: str, inputs: dict) -> dict:
    expected = {name.removesuffix(".spv") + ".cso" for name in REQUIRED_SHADERS}
    by_code = {}
    for name, item in inputs.items():
        key = item["stage"], item["bytes"], item["fnv64"]
        by_code.setdefault(key, set()).add(name)
    matched = set()
    records = re.findall(r"\[P1DXIL\] stage=(VS|PS|CS) bytes=(\d+) fnv64=(\d+)\b", log)
    if len(records) != log.count("[P1DXIL]"):
        raise ValueError("malformed PSO shader evidence")
    for stage, size, fingerprint in records:
        names = by_code.get((stage, int(size), int(fingerprint)))
        if not names or len({inputs[name]["sha256"] for name in names}) != 1:
            raise ValueError("unrecognized or ambiguous PSO shader bytecode")
        matched.update(names)
    if not expected.issubset(matched):
        raise ValueError(f"no successful PSO evidence for {sorted(expected - matched)}")
    return {name: inputs[name]["sha256"] for name in sorted(matched)}


def dxgi_observations(rows: list, info_queue: dict | None = None) -> dict:
    if not rows:
        raise ValueError("no DXGI snapshots")
    initial_denied = info_queue["initial_denied"] if info_queue is not None else 0
    usage, headroom, adapter = [], [], None
    allocated, blocks = [], []
    for row in rows:
        memory = row.get("dxgi")
        if not isinstance(memory, dict) or memory.get("info_queue_checked") is not True:
            raise ValueError("missing D3D12 InfoQueue or DXGI sample")
        native._check_counts(memory, ("vendor", "device", "dedicated_bytes", "local_budget", "local_usage",
                                      "local_allocated_bytes", "local_block_bytes", "denied", "discarded"), "DXGI")
        allocated.append(memory["local_allocated_bytes"])
        blocks.append(memory["local_block_bytes"])
        if allocated[-1] > blocks[-1]:
            raise ValueError("D3D12MA allocations exceed local blocks")
        current = (memory["vendor"], memory["device"], memory["dedicated_bytes"])
        if (memory["denied"] != initial_denied or memory["discarded"] or current[0] != 0x10de or not current[1]
                or not 6000 * MIB <= current[2] <= 6144 * MIB or (adapter is not None and current != adapter)):
            raise ValueError("lost InfoQueue messages or unexpected D3D12 adapter")
        adapter = current
        usage.append(memory["local_usage"])
        headroom.append(memory["local_budget"] - usage[-1])
        if not usage[-1] or headroom[-1] < RESERVE_MIB * MIB:
            raise ValueError("insufficient DXGI local budget headroom")
    if not max(allocated):
        raise ValueError("no D3D12MA allocations observed")
    return dict(observed_max_local_allocated_bytes=max(allocated), observed_max_local_block_bytes=max(blocks),
                vendor_id=adapter[0], device_id=adapter[1], dedicated_bytes=adapter[2],
                info_queue_samples=len(rows), observed_max_driver_usage_bytes=max(usage),
                observed_min_driver_headroom_bytes=min(headroom), per_owner_committed_bytes=None)


def staged_inputs(root: Path, scratch: Path, out: Path, backend: str = "vulkan") -> dict:
    """Reuse the parity checkout, never resolve missing textures from a previous checkout."""
    manifest = root / "asset-manifests/sponza.json"
    files = [a for a in fetch_assets.load_manifest(manifest)["assets"] if "windows-f350" in a["groups"]]
    hashes = {}
    for asset in files:
        name = asset["path"]
        # The single-sun profile uses Sponza.model and the precomputed v3 cache.
        # The separate rebake source and tangent-frame model are not loaded.
        if name.endswith(("Sponza_pipeline_signed_v5.model", "SponzaTangentFrames.model")):
            continue
        source = fetch_assets.destination(root, asset)
        if not fetch_assets.matches(source, asset):
            raise ValueError(f"missing or changed staged input: {name}")
        target = scratch / Path(name).relative_to("EngineTest/assets")
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        hashes[name] = asset["sha256"]
    if len(hashes) != 78 or sum(k.endswith(".png") for k in hashes) != 75:
        raise ValueError("unexpected F350 manifest, expected 75 textures plus model, HDR and SDF")
    sun = native.V5_SUN.read_bytes().replace(b"\r\n", b"\n")
    if hashlib.sha256(sun).hexdigest() != SUN_SHA:
        raise ValueError("single-sun fixture differs from the frozen input")
    (scratch / "sun.txt").write_bytes(sun)
    if backend == "d3d12":
        shaders = dxil_inputs(root)
    else:
        shaders = native.shader_inputs(root, "vulkan")
        for name in REQUIRED_SHADERS:
            relative = "Engine/Graphics/Vulkan/shaders/" + name
            if relative not in shaders:
                raise ValueError(f"missing SPIR-V: {relative}")
            with (root / relative).open("rb") as f:
                if f.read(4) != b"\x03\x02#\x07":
                    raise ValueError(f"invalid SPIR-V: {relative}")
    native.write_json(out / "shader-inputs.json", shaders)
    return {"assets": hashes, "manifest_sha256": native.digest(manifest), "sun_sha256": SUN_SHA,
            "shader_inputs_sha256": native.digest(out / "shader-inputs.json")}


def adapter_sample(text: str) -> dict:
    rows = list(csv.reader(text.strip().splitlines(), skipinitialspace=True))
    if len(rows) != 1 or len(rows[0]) != 5:
        raise ValueError("expected exactly one NVIDIA GPU with memory telemetry")
    name, uuid, driver, total, free = rows[0]
    if (not GPU.fullmatch(name) or not re.fullmatch(r"GPU-[0-9a-f-]{36}", uuid, re.I)
            or not re.fullmatch(r"[0-9.]+", driver) or not 6000 <= int(total) <= 6144
            or not 0 <= int(free) <= int(total)):
        raise ValueError(f"unexpected adapter or capacity: {rows[0]}")
    return dict(name=name, uuid=uuid, driver=driver, total_mib=int(total), free_mib=int(free))


def observe_adapter(samples: list, first: bool) -> dict:
    text = subprocess.check_output(["nvidia-smi", "--query-gpu=name,uuid,driver_version,memory.total,memory.free",
                                    "--format=csv,noheader,nounits"], text=True, timeout=10)
    sample = adapter_sample(text)
    sample["time_ns"] = time.time_ns()
    samples.append(sample)
    if sample["uuid"] != samples[0]["uuid"] or sample["driver"] != samples[0]["driver"]:
        raise ValueError("GPU or driver changed")
    if sample["free_mib"] < (START_FREE_MIB if first else RESERVE_MIB):
        raise ValueError(f"insufficient GPU headroom: {sample['free_mib']} MiB free")
    return sample


def recording_log(log: str, mode: str) -> str:
    """Allow exactly the intended latch diagnostic. Leave other errors visible."""
    discard = "Discarded D3D12 Surface Cache recording requires pipeline recreation"
    expected = (f"[P1Recording] mode={mode} ended=1 submitted={int(mode == 'lost-receipt')} "
                "idle=1 ticket=0 can_record=0")
    if (mode not in RECORDING_FAILURES or log.count("[P1Recording]") != 1 or
            not re.search(re.escape(expected) + r"\r?$", log, re.M) or
            log.count(discard) != 1 or log.index(discard) > log.index(expected) or
            "[FRAME_TIMING]" in log or "clean exit at frame" in log):
        raise ValueError("missing first-frame rejection or unexpected progress after failure")
    cleaned, count = re.subn(r"^(?:\[PRIMAL:ERROR\]\[Render\] )?" + re.escape(discard) + r"\r?$",
                             "", log, flags=re.M)
    if count != 1:
        raise ValueError("unexpected discard diagnostic")
    return cleaned


def recording_trace(path: Path, info_queue: dict | None = None) -> dict:
    # The intentional exit keeps the active generation alive. A quality
    # rebuild can release and recreate resources before the first submit.
    rows, live, retiring, seen = [], {}, {}, set()
    with path.open(encoding="utf-8") as f:
        for number, line in enumerate(f, 1):
            where = f"recording trace line {number}"
            row = load_p1_browser_json(line)
            if not isinstance(row, dict) or row.get("phase") != "P1" or len(rows) == 2:
                raise ValueError(f"{where}: invalid or trailing event")
            native._check_counts(row, ("frame", "ticket"), where)
            if row["ticket"] or row["frame"] > 1:
                raise ValueError(f"{where}: unconfirmed frame credited")
            if row.get("event") == "resource":
                native._check_counts(row, ("id", "kind", "generation", "bytes", "rhi_backing", "slot"), where)
                key, kind, owner = row["id"], row["kind"], row.get("owner")
                backing, size = row["rhi_backing"], row["bytes"]
                identity = owner, row["generation"], backing, size
                if (not key or owner not in native.OWNERS or row.get("queue") != "graphics" or
                        not row["generation"] or backing >= (1 << 64) - 1 or (owner == "sc" and not backing) or
                        size != (stress.SC_BYTES // 6 if owner == "sc" else stress.POOL_BYTES)):
                    raise ValueError(f"{where}: invalid resource identity")
                if kind == 0 and key not in seen:
                    if any(v[0] == owner and v[2] == backing for v in (*live.values(), *retiring.values())):
                        raise ValueError(f"{where}: overlapping resource")
                    live[key] = identity
                    seen.add(key)
                elif kind == 4 and live.get(key) == identity:
                    retiring[key] = live.pop(key)
                elif kind == 5 and retiring.get(key) == identity:
                    del retiring[key]
                else:
                    raise ValueError(f"{where}: unexpected submission or invalid transition")
                continue
            native._check_counts(row, ("completed_ticket", "cycle", "step", "debug_view"), where)
            if (row.get("event") != ("initialized", "submit_failed")[len(rows)] or row["frame"] != len(rows)
                    or any(row[k] for k in ("completed_ticket", "cycle", "step", "debug_view")) or retiring):
                raise ValueError(f"{where}: unexpected frame or completion")
            for owner in native.OWNERS:
                stats = row.get(owner)
                if not isinstance(stats, dict):
                    raise ValueError(f"{where}: missing ledger")
                native._check_counts(stats, native.COUNTERS, where)
                objects = [v for v in live.values() if v[0] == owner]
                if (len(objects) != stats["live_handles"] or len({v[1] for v in objects}) != 1 or
                        stats["create_failures"] or stats["retiring_handles"] or stats["retiring_bytes"] or
                        stats["peak_in_flight_bytes"] < stats["live_bytes"]):
                    raise ValueError(f"{where}: inconsistent {owner} ledger")
            stress.check_policy(row, "d3d12", *native.CASES["A"])
            rows.append(row)
    if len(rows) != 2 or rows[-1].get("can_record") is not False:
        raise ValueError("missing failed-submit snapshot or reuse still allowed")
    last = rows[-1]
    return dict(dxgi=dxgi_observations(rows, info_queue), can_record=last["can_record"], ticket=last["ticket"],
                completed_ticket=last["completed_ticket"])


def scene_identity(observation: dict) -> dict:
    # Validation is replayed from each log. Its check count and warning
    # totals depend on the number of recorded frames and submissions.
    return {k: v for k, v in observation.items() if k != "info_queue"}


def scene(log: str, settings: dict, adapter: str, *, recording_failure: str | None = None) -> tuple[dict, int | None]:
    backend = settings.get("RHI_TEST_PLATFORM", "vulkan")
    if recording_failure is not None:
        if (backend != "d3d12" or settings.get("PRIMAL_P1_TEST_D3D12_RECORDING") != recording_failure or
                "PRIMAL_P1_CYCLES" in settings or settings.get("PRIMAL_P1_SC") != "0" or
                settings.get("PRIMAL_P1_NANITE") != "0" or not settings.get("PRIMAL_P1_TRACE")):
            raise ValueError("incorrect recording test configuration")
        log = recording_log(log, recording_failure)
    result = native.scene_observation(log, backend)
    failure = stress.FAILURE.search(log)
    if failure or "[P1] validation=0" in log or "out of memory" in log.lower():
        raise ValueError(f"fault, validation or allocation failure: {failure and failure[0]}")
    if result["adapter"] != adapter or not GPU.fullmatch(adapter):
        raise ValueError("unexpected GPU")
    if backend == "d3d12":
        if (log.count("[Part30.4] D3D12 device:") != 1 or
                re.search(r"\[D3D12\w+\][^\r\n]*\b(?:skipped|failed|invalid|rejected)\b", log, re.I)):
            raise ValueError("D3D12 hardware or validation failure")
        result["info_queue"] = native.d3d12_validation(log)
        if (settings.get("PRIMAL_P1_EXTERNAL_PIPELINE") != "1" or
                re.findall(r"^.*\[P1FrameHost\].*$", log, re.MULTILINE) !=
                ["[P1FrameHost] external=1 builtin_forward=0"] or
                log.count("[D3D12SwapChain] create: factory=enumeration adapter_luid_match=1 ") != 1 or
                re.search(r"\[D3D12_VA\] name='(?:ShadowDepthBuffer|ShadowMap(?:Temp)?Array|ShadowCubeMapArray)'", log)):
            raise ValueError("missing external pipeline, unexpected built-in shadows or unverified adapter")
        result["external_pipeline"] = True
    elif (log.count("[VulkanDevice] Picked physical device:") != 1 or
            "[VulkanDevice] Initialized with validation layers enabled." not in log):
        raise ValueError("missing GTX 1060 hardware or validation")
    result["v5_inputs"] = native.v5_observation(log, backend, settings)
    assets = settings["PRIMAL_TEST_ASSET_DIR"]
    frames = settings["SPONZA_MAX_FRAMES"]
    required = (f"[Part30.4] model path: {assets}/Sponza.model (model=Sponza.model, source=env)",
                f"[Part37] Loading HDR: {assets}/textures/hdr/sunset.hdr (source=env)",
                "[Part37] IBL wired to pipeline", "[Part30.4] Registered 393 materials",
                "[Part30.4] Textures: diffuse 392 loaded / 1 fallback; normal 392 / 1; ORM 374 / 19",
                "[P1Sponza] normal_sources=24 orm_sources=18 format=RGBA8_UNorm shared_sampler=1")
    if backend == "vulkan":
        required += ("[VK-MEMBUDGET] init membudget ext=VK_EXT_memory_budget",)
    for marker in required:
        if marker not in log:
            raise ValueError(f"missing scene marker: {marker}")
    if (result["meshes"] != 393 or result["proxies"] != 393 or
            (recording_failure is None and not re.search(
                rf"SPONZA_MAX_FRAMES={frames} reached[^\r\n]*clean exit at frame {frames}\b", log))):
        raise ValueError("incomplete scene or early exit")
    if backend == "d3d12":
        return result, None
    heaps = re.findall(r"\[VK-MEMBUDGET\] init membudget heap=(\d+) used=[\d.]+MB budget=([\d.]+)MB \(device-local\)", log)
    if not heaps:
        raise ValueError("missing device-local memory budget")
    return result, int(max(heaps, key=lambda h: float(h[1]))[0])


def inspect_trace(path: Path, case: str, heap: int | None, *, cycles: int = 0,
                  backend: str = "vulkan", info_queue: dict | None = None) -> dict:
    events = []
    rows = list(stress.checked_snapshots(path, events))
    if cycles:
        if case != "both":
            raise ValueError("stress requires both policies before the first cycle")
        result = stress.read_stress_trace(path, backend, cycles)
        if (result["rollback"]["requested"] != dict.fromkeys(native.CASES, cycles) or
                result["rollback"]["pool_generations"] != 2 * cycles):
            raise ValueError("incomplete four-policy rollback or Nanite generation evidence")
    else:
        result = native.read_trace(path, case, STATIC_FRAMES)
        for row in rows:
            if row["event"] in ("initialized", "submitted"):
                stress.check_policy(row, backend, *native.CASES[case])
                if row.get("cycle") != 0 or row.get("debug_view") != 0:
                    raise ValueError("unexpected switching in a static case")
    if result["sc_fallback"]:
        raise ValueError("SC candidate unavailable on the requested profile")

    pending = [row for row in rows if cycles and row["event"] == "submitted" and
               row["cycle"] and row["step"] in (1, 3)]
    last_use, releases = {}, {}
    for e in events:
        key, ticket, kind = e["id"], e["ticket"], e["kind"]
        if kind == 3:
            last_use[key] = ticket
        elif kind == 4 and e["owner"] == "sc" and ticket and last_use.get(key) == ticket:
            releases[ticket] = releases.get(ticket, 0) + 1
    for row in pending:
        ticket = row["ticket"] - 1
        if (ticket <= row["completed_ticket"] or releases.get(ticket) != 6 or
                row["sc"]["retiring_handles"] < 6 or row["sc"]["retiring_bytes"] < stress.SC_BYTES):
            raise ValueError("SC switch lacks six last-used atlases pending fence completion")
    if len(pending) != 2 * cycles:
        raise ValueError("incomplete in-flight observations")
    if backend == "d3d12":
        result["dxgi"] = dxgi_observations(rows, info_queue)
        result["dxgi"]["confirmed_in_flight_switches"] = len(pending)
        return result

    blocks, allocations, usage, free = [], [], [], []
    for row in rows:
        native._check_counts(row, ("vma_total_block_bytes", "vma_total_allocation_bytes", "vma_total_unused_bytes"), "VMA")
        blocks.append(row["vma_total_block_bytes"])
        allocations.append(row["vma_total_allocation_bytes"])
        if not allocations[-1] or blocks[-1] != allocations[-1] + row["vma_total_unused_bytes"]:
            raise ValueError("inconsistent VMA allocation totals")
        heaps = row.get("driver_heaps")
        if not isinstance(heaps, list) or len(heaps) <= heap:
            raise ValueError("missing driver heap telemetry")
        for index, sample in enumerate(heaps):
            native._check_counts(sample, ("index", "usage_bytes", "budget_bytes"), "driver heap")
            if index != sample["index"]:
                raise ValueError("driver heap indices changed")
        local = heaps[heap]
        usage.append(local["usage_bytes"])
        free.append(local["budget_bytes"] - usage[-1])
        if not usage[-1] or free[-1] < RESERVE_MIB * MIB:
            raise ValueError("insufficient device-local budget headroom")
    active = {}
    created = {owner: 0 for owner in native.OWNERS}
    for e in events:
        key, kind = e["id"], e["kind"]
        if kind == 0:
            native._check_counts(e, ("vma_block_id", "vma_block_bytes", "vma_allocation_bytes",
                                     "vma_offset", "vma_dedicated"), "VMA binding")
            block, start, size = e["vma_block_id"], e["vma_offset"], e["vma_allocation_bytes"]
            if (not block or size < e["bytes"] or start + size > e["vma_block_bytes"]
                    or e["vma_dedicated"] not in (0, 1)):
                raise ValueError("invalid VMA allocation range")
            for other, lo, hi in active.values():
                if other == block and start < hi and lo < start + size:
                    raise ValueError("overlapping live VMA allocations")
            active[key] = (block, start, start + size)
            created[e["owner"]] += 1
        elif kind == 5:
            del active[key]
    result["vma"] = dict(creates=created, observed_max_all_heap_block_bytes=max(blocks),
                         observed_max_all_heap_allocation_bytes=max(allocations),
                         device_local_heap=heap, observed_max_driver_usage_bytes=max(usage),
                         observed_min_driver_headroom_bytes=min(free),
                         confirmed_in_flight_switches=len(pending), per_owner_committed_bytes=None)
    return result


def launch(binary: Path, directory: Path, settings: dict, samples: list, *,
           expected_exit: int = 0, log_name: str = "render.log") -> None:
    # Match run_p1_native's environment isolation. Never inherit a WARP override,
    # a diagnostic switch or an alternate Vulkan loader from the persistent worker.
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("PRIMAL_", "VK_", "LUMEN_", "DDGI_", "SPGI_", "SPONZA_", "GI_", "SC_",
                                        "RHI_TEST_", "FROXEL", "SSR", "SDF_", "OFFLINE_SDF_", "WRC_", "TAA_"))}
    observe_adapter(samples, True)
    started = time.monotonic()
    with (directory / log_name).open("wb") as log:
        process = subprocess.Popen([str(binary)], env=env | settings, cwd=native.ROOT,
                                   stdout=log, stderr=subprocess.STDOUT)
        try:
            while process.poll() is None:
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    if time.monotonic() - started > 900:
                        raise ValueError("native Sponza watchdog timeout")
                    observe_adapter(samples, False)
        finally:
            if process.poll() is None:
                process.kill()
                process.wait(timeout=10)
            (directory / "exit-code.txt").write_text(str(process.returncode), encoding="ascii")
        if process.returncode != expected_exit:
            raise ValueError(f"native host exited {process.returncode}, expected {expected_exit}")


def check_matrix_budget(run: dict, backend: str) -> None:
    # Allow two generations of SC during a D3D12 reactivation before the
    # previous fence completes. Keep the existing Vulkan gate unchanged.
    source, copies = ("dxgi", 2) if backend == "d3d12" else ("vma", 1)
    required = RESERVE_MIB * MIB + copies * stress.SC_BYTES + stress.POOL_BYTES
    if run[source]["observed_min_driver_headroom_bytes"] < required:
        raise ValueError("insufficient measured margin for atlas generations and page pool")


def check_light_inputs(args, scratch: Path, report: dict) -> None:
    # The diagnostic reuses one private asset copy across four processes.
    # Check its contents after every launch, including the restored control.
    source = native.source_status()
    if (source["sha"] != report["sha"] or source["tracked_changes"] or source["untracked_sources"] or
            native.digest(args.binary) != report["binary_sha256"] or
            native.digest(native.ROOT / "asset-manifests/sponza.json") != report["manifest_sha256"] or
            native.digest(scratch / "sun.txt") != SUN_SHA or len(report["assets"]) != 78):
        raise ValueError("changed light diagnostic source, binary or inputs")
    for name, expected in report["assets"].items():
        if native.digest(scratch / Path(name).relative_to("EngineTest/assets")) != expected:
            raise ValueError(f"changed light diagnostic asset: {name}")
    inventory = args.out / "shader-inputs.json"
    if native.digest(inventory) != report["shader_inputs_sha256"]:
        raise ValueError("changed light diagnostic shader inventory")
    for name, record in json.loads(inventory.read_text(encoding="utf-8")).items():
        path, expected = native.ROOT / name, record
        if args.backend == "d3d12":
            path, expected = native.ROOT / "EngineTest/shaders/d3d12" / name, record["sha256"]
        if native.digest(path) != expected:
            raise ValueError(f"changed light diagnostic shader: {name}")


def check_light_sample(sample: str, run: dict, log: str, trace: Path, report: dict) -> None:
    settings = run["environment"]
    if sample != "on" and re.search(r"\[P1\.Light(?:Submit|Upload|Eval)", log):
        raise ValueError("slot diagnostic active in control")
    if sample == "both":
        return
    # Only the single, merged dispatch announcement is common to all
    # three arms. It describes the first recorded workload, not GPU reads.
    first = re.findall(r"\[SurfaceCache\] LightEval dispatch: ([0-9]+) texels, ([0-9]+) cards, ([0-9]+) groups", log)
    if len(first) != 1 or log.count("[SurfaceCache] LightEval dispatch:") != 1:
        raise ValueError("missing or duplicate LightEval announcement")
    texels, cards, groups = map(int, first[0])
    if not texels or not 1 <= cards <= 4096 or groups != (texels + 255) // 256:
        raise ValueError("invalid LightEval workload")
    run["first_light_eval"] = dict(texels=texels, cards=cards, groups=groups)
    if sample != "off":
        control = report["runs"]["off"]
        expected = dict(control["environment"], PRIMAL_P1_TRACE=trace.as_posix())
        if sample == "on":
            expected["PRIMAL_P1_SC_LIGHT_SLOTS"] = "1"
        if settings != expected or run["first_light_eval"] != control["first_light_eval"]:
            raise ValueError("light diagnostic settings or workload changed")
    if sample == "on":
        # Explicit NODIRECT requires LightEval even on the world-light profile.
        # D3D12 uses the world table at t17. The t6 entry is CPU evidence only.
        observed = native.light_slot_observation(log, trace, settings["RHI_TEST_PLATFORM"], v5=False)
        if observed["samples"][0]["cards"] != cards or any(s["light_count"] != 1 for s in observed["samples"]):
            raise ValueError("light diagnostic inputs disagree with the single-sun fixture")
        run["light_slots"] = observed


def collect(args: argparse.Namespace, scratch: Path, report: dict, sample: str) -> dict:
    light = getattr(args, "light_slots", False)
    if light:
        if (args.d3d12_matrix or sample not in LIGHT_SAMPLES or
                tuple(report["runs"]) != LIGHT_SAMPLES[:LIGHT_SAMPLES.index(sample)] or
                any(r["status"] != "observed" for r in report["runs"].values())):
            raise ValueError("invalid light diagnostic sequence or failed preflight")
    fault = sample if sample in RECORDING_FAILURES else None
    if fault and (args.backend != "d3d12" or not args.d3d12_matrix):
        raise ValueError("recording rejection requires the D3D12 matrix")
    directory = args.out / sample
    directory.mkdir()
    case = "A" if fault else ("both" if sample == "stress" else sample)
    if light and sample != "both":
        case = "Nanite"  # Keep all six SC atlases, without the unused page pool.
    cycles = CYCLES if sample == "stress" else 0
    frames = STRESS_FRAMES if cycles else STATIC_FRAMES
    sc, nanite = native.CASES[case]
    # Fault hosts exit before teardown and cannot supply a full PSO twin
    # lifecycle. Keep them separate from the normal render.log audit.
    trace, log = directory / "p1.jsonl", directory / ("fault.log" if fault else "render.log")
    cache = scratch / "Sponza_global_sdf.v3.cache"
    settings = dict(native.V5_VULKAN, PRIMAL_P1_TRACE=trace.as_posix(), PRIMAL_P1_SC=str(int(sc)),
                    PRIMAL_P1_NANITE=str(int(nanite)), PRIMAL_P1_SHARE_LINEAR_MAPS="1",
                    PRIMAL_TEST_ASSET_DIR=scratch.as_posix(), PRIMAL_TEST_MODEL="Sponza.model",
                    PRIMAL_SHADER_ROOT=native.ROOT.as_posix(), PRIMAL_SDF_CACHE_PATH=cache.as_posix(),
                    PRIMAL_TEST_LIGHT_FILE=(scratch / "sun.txt").as_posix(), RHI_TEST_PLATFORM="vulkan",
                    SPONZA_MAX_FRAMES=str(frames), SPGI_CAM_LOCK="1", PRIMAL_FIXED_DT="0.016",
                    PRIMAL_SPONZA_WATCHDOG_SECS="300")
    if args.backend == "d3d12":
        settings.update(RHI_TEST_PLATFORM="d3d12", PRIMAL_P1_D3D12_SCENE="1", PRIMAL_D3D12_VALIDATION="1",
                        PRIMAL_P1_EXTERNAL_PIPELINE="1",
                        PRIMAL_D3D12_ERROR_LOG="1", PRIMAL_P1_D3D12_EXACT_NANITE="1",
                        PRIMAL_P1_D3D12_STABLE_TABLES="1", PRIMAL_P1_D3D12_EXACT_GI="1", PRIMAL_P1_D3D12_TWIN_AUDIT="1", PRIMAL_D3D12_MEASURED_GEOMETRY="1",
                        PRIMAL_WORLD_LIGHTS="1", PRIMAL_LIGHT_SHADOW_PAGES="16",
                        PRIMAL_WORLD_BOUNCE_SPACING="64", PRIMAL_WORLD_BOUNCE_REUSE="1",
                        PRIMAL_WORLD_BOUNCE_SAMPLES="256")
        for name in ("PRIMAL_VK_WORLD_LIGHTS", "PRIMAL_VK_LIGHT_SHADOW_PAGES", "PRIMAL_VK_MEM_BUDGET_DIAG",
                     "PRIMAL_VK_PASS_TIMESTAMP_AUDIT", "PRIMAL_VK_BOUNCE_TIMESTAMPS", "PRIMAL_VK_PRESENT_TIMING",
                     "PRIMAL_VK_WORLD_BOUNCE_SPACING", "PRIMAL_VK_WORLD_BOUNCE_REUSE", "PRIMAL_VK_WORLD_BOUNCE_SAMPLES"):
            settings.pop(name, None)
    else:
        settings.update(PRIMAL_P1_VULKAN_COMPLETED_SC_RELEASE="1", PRIMAL_P1_VMA_EVENTS="1")
    if light and sample != "both":
        settings["PRIMAL_SPGI_SC_NODIRECT"] = "1"
        if sample == "on":
            settings["PRIMAL_P1_SC_LIGHT_SLOTS"] = "1"
    if cycles:
        settings["PRIMAL_P1_CYCLES"] = str(cycles)
    run = {"case": case, "status": "failed", "frames": frames, "command": [str(args.binary)],
           "cwd": str(native.ROOT), "environment": settings, "adapter_samples": []}
    if fault:
        settings["PRIMAL_P1_TEST_D3D12_RECORDING"] = fault
        run.update(recording_failure=fault, frames=0)
        report.setdefault("recording_failures", {})[fault] = run
    else:
        report["runs"][sample] = run
    native.write_json(directory / "run.json", run)
    try:
        launch(args.binary, directory, settings, run["adapter_samples"],
               expected_exit=7 if fault else 0, log_name=log.name)
        if native.digest(cache) != report["assets"]["EngineTest/assets/Sponza_global_sdf.v3.cache"]:
            raise ValueError("Sponza cache changed during launch")
        text = log.read_text(encoding="utf-8", errors="replace")
        run["scene"], heap = scene(text, settings, run["adapter_samples"][0]["name"], recording_failure=fault)
        if args.backend == "d3d12":
            shaders = json.loads((args.out / "shader-inputs.json").read_text(encoding="utf-8"))
            run["pso_matching_dxil_sha256"] = verify_dxil(text, shaders)
        if fault:
            run.update(recording_trace(trace, run["scene"]["info_queue"]), submitted_to_device=fault == "lost-receipt")
        else:
            run.update(inspect_trace(trace, case, heap, cycles=cycles, backend=args.backend,
                                     info_queue=run["scene"].get("info_queue")))
        if sample != "both":
            first = report["runs"]["both"]
            adapter, reference = run["adapter_samples"][0], first["adapter_samples"][0]
            if (scene_identity(run["scene"]) != scene_identity(first["scene"]) or
                    adapter["uuid"] != reference["uuid"] or adapter["driver"] != reference["driver"]):
                raise ValueError("adapter or scene changed")
        elif args.backend == "vulkan" or args.d3d12_matrix or light:
            check_matrix_budget(run, args.backend)
        if light:
            check_light_sample(sample, run, text, trace, report)
            check_light_inputs(args, scratch, report)
        run["status"] = "observed"
    finally:
        for path in (log, trace):
            if path.is_file():
                run[path.name + "_sha256"] = native.digest(path)
        code = directory / "exit-code.txt"
        run["returncode"] = int(code.read_text()) if code.is_file() else None
        native.write_json(directory / "run.json", run)
    return run


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--backend", choices=("vulkan", "d3d12"), default="vulkan")
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--light-slots", action="store_true",
                       help="Run an isolated both probe then Nanite off/on/restored light-slot diagnostics")
    modes.add_argument("--d3d12-matrix", action="store_true",
                        help="After the probe, run A/SC/Nanite, 20 cycles and two first-frame submission faults")
    args = parser.parse_args()
    if args.d3d12_matrix and args.backend != "d3d12":
        parser.error("--d3d12-matrix requires --backend d3d12")
    args.out, args.binary = args.out.resolve(), args.binary.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    probe = args.backend == "d3d12" and not args.d3d12_matrix
    scope = f"windows_{args.backend}_sponza_owner_" + ("probe" if probe else "lifecycle")
    report = {"scope": scope, "phase": "P1", "status": "failed",
              "profile": "sponza_shared_linear_maps_1080p", "baseline_comparable_to_frozen_v5": False,
              "p1_signed_off": False, "performance": "unmeasured", "quality": "unmeasured",
              "page_payload_readback": "unmeasured", "runs": {}}
    if args.light_slots:
        report.update(scope=f"windows_{args.backend}_sponza_light_slots", diagnostic_only=True,
                      light_slot_scope="CPU uploads and descriptor inputs only, GPU reads unmeasured")
        if args.backend == "d3d12":
            report["light_binding_scope"] = "world lights at t17, host declaration at t6 does not prove a shader read"
    if args.backend == "d3d12":
        report["sun_screen_cache"] = "unavailable_on_d3d12"
        report["dxil_scope"] = "bytecode accepted at PSO creation, dispatch counts unmeasured"
        if args.d3d12_matrix:
            report["recording_failure_scope"] = "first-frame injection only, no presentation or full twin teardown"
    try:
        report.update(native.source_status())
        if not re.fullmatch("[a-f0-9]{40}", args.expected_sha) or report["sha"] != args.expected_sha:
            raise ValueError("source revision mismatch")
        if args.light_slots and (report["tracked_changes"] or report["untracked_sources"]):
            raise ValueError("unverified source inputs for light diagnostic")
        if os.name != "nt" or args.binary.name.lower() != "testvulkansponzarendergraph.exe":
            raise ValueError("expected the Windows parity TestVulkanSponzaRenderGraph.exe")
        report["binary_sha256"] = native.digest(args.binary)
        with tempfile.TemporaryDirectory(prefix="p1-sponza-") as tmp:
            scratch = Path(tmp)
            report.update(staged_inputs(native.ROOT, scratch, args.out, args.backend))
            # Start with the least allocation pressure. Stop at the first failed probe.
            samples = ("both",) if probe else ("both", "A", "SC", "Nanite", "stress")
            if args.light_slots:
                samples = LIGHT_SAMPLES
            elif args.d3d12_matrix:
                samples += RECORDING_FAILURES
            for sample in samples:
                if native.digest(args.binary) != report["binary_sha256"]:
                    raise ValueError("native binary changed")
                collect(args, scratch, report, sample)
                native.write_json(args.out / "report.json", report)
                print(f"P1 Sponza {sample}: observed", flush=True)
        if not probe and not args.light_slots:
            report["candidate_minus_A_observed_max"] = native.compare_to_baseline(
                {name: report["runs"][name] for name in native.CASES})
        report["status"] = "observed"
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as exc:
        report["reason"] = str(exc)
        print(str(exc), file=sys.stderr)
    native.write_json(args.out / "report.json", report)
    return int(report["status"] != "observed")


if __name__ == "__main__":
    sys.exit(main())
