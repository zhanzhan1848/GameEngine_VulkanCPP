#!/usr/bin/env python3
"""Opt-in Vulkan startup and blocking-upload diagnostics. No P2 policy or signoff."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

if __package__:
    from . import run_p1_native as native
else:
    import run_p1_native as native

MIB = 1 << 20
STEPS = ("vma_create", "vma_staging_create", "zero", "copy", "flush", "queue_submit",
         "queue_wait_idle", "wait_for_fences")
GROUPS = ("vertex", "index", "texture", "ring", "fallback")
# Vulkan memory property / heap flag values. HOST_VISIBLE alone does not imply a live mapping.
DEVICE_LOCAL, HOST_VISIBLE, HOST_COHERENT = 1, 2, 4
IDENTITY = ("vendor_id", "device_id", "driver_version", "device_type")
FAULT = re.compile(r"\bVUID[-:]|\bERROR\b|VK_ERROR_|Validation Error|\[Vulkan validation\]\s*ERROR|GPU (?:page )?fault|"
                   r"debug messenger setup failed|submit FAILED|recording failed|device lost|out of memory|TIMEOUT \(5s\)|"
                   r"Offline SDF merge/upload failed|No offline SDF data|\[UploadAudit\] write failed", re.I)


def require(value, reason):
    if not value:
        raise ValueError(reason)


def number(row, field):
    value = row.get(field)
    require(type(value) is int and value >= 0, f"missing or invalid {field}")
    return value


def unique_fields(pairs):
    result = dict(pairs)
    require(len(result) == len(pairs), "duplicate upload audit field")
    return result


def size_bounds(g):
    """Validate every bucket. Report nearest-rank upper bounds, never exact percentiles."""
    buckets = g.get("request_sizes")
    require(isinstance(buckets, list), "missing request sizes")
    total, payload, largest = (number(g, key) for key in ("requests", "bytes", "largest_bytes"))
    count, size, previous = 0, 0, -1
    bounds = {}
    for bucket in buckets:
        power, n, b = (number(bucket, key) for key in ("upper_log2_bytes", "requests", "bytes"))
        require(previous < power <= 64 and n > 0, "invalid request bucket")
        previous = power
        low = 1 if not power else (1 << (power - 1)) + 1
        high = min(1 << power, largest)
        required = low * n + (largest - low if low <= largest <= 1 << power else 0)
        require(required <= b <= high * n, "impossible bucket payload")
        count += n
        size += b
        for q in (50, 95, 99):
            if count * 100 >= total * q:
                bounds.setdefault(f"p{q}", 1 << power)
    require((count, size, previous) == (total, payload, (largest-1).bit_length() if largest else -1),
            "request distribution mismatch")
    return bounds


def memory_layout(row):
    types, heaps = row.get("memory_types"), row.get("memory_heaps")
    require(isinstance(types, list) and 0 < len(types) <= 32 and
            isinstance(heaps, list) and 0 < len(heaps) <= 16, "missing memory layout")
    for h in heaps:
        require(number(h, "size_bytes") > 0, "empty memory heap")
        number(h, "flags")
    for t in types:
        flags, heap = number(t, "flags"), number(t, "heap")
        require(heap < len(heaps) and (not flags & DEVICE_LOCAL or heaps[heap]["flags"] & DEVICE_LOCAL),
                "invalid memory heap")
    return types, heaps


def placement(g, role, types):
    entries = g.get(role)
    require(isinstance(entries, list), f"missing {role} memory")
    seen, count, mapped, coherent, size = set(), 0, 0, 0, 0
    for entry in entries:
        typ = number(entry, "memory_type")
        require(typ < len(types) and typ not in seen, f"invalid {role} memory type")
        seen.add(typ)
        n, m, b = (number(entry, k) for k in ("allocations", "mapped", "vma_bytes"))
        flags = types[typ]["flags"]
        require(0 < n <= b and m <= n and (not m or flags & HOST_VISIBLE), f"invalid {role} mapping")
        count += n
        size += b
        mapped += m
        if flags & HOST_COHERENT:
            coherent += m
    return count, mapped, coherent, size


def check_roles(row, name, types):
    g = row[name]
    n, size = g["requests"], g["bytes"]
    dst, dm, dc, db = placement(g, "destination", types)
    src, sm, sc, sb = placement(g, "staging", types)
    require(dm + sm == number(g, "mapped_allocations") and dc + sc == number(g, "coherent_mappings"),
            f"{name} memory properties mismatch")
    # Fixture textures already exist before recording. The ring observes one active pool.
    expected_dst = n if name in ("vertex", "index", "texture") else 0
    expected_src = 0 if name == "index" else n
    if name == "ring":
        expected_src = int(n > 0)
    require((dst, dm, src, sm) == (expected_dst, n if name == "index" else 0, expected_src, expected_src),
            f"{name} unexpected destination or staging mapping")
    require((not dst or db >= size) and (not src or sb >= size) and
            (name != "ring" or not src or sb >= number(row, "capacity_bytes")), f"{name} allocation too small")


def validate(row, log, adapter, *, replay=False):
    require(number(row, "schema") == 3 and row.get("backend") == "vulkan" and
            number(row, "errors") == number(row, "hang_diag") == 0, "audit failure or hang diagnostics")
    ids = tuple(number(row, key) for key in IDENTITY)
    require(ids[3] in (1, 2) and ids[0] and ids[2], "missing hardware device or driver")
    picks = re.findall(r"\[VulkanDevice\] Picked physical device: ([^\r\n]+)", log)
    drivers = re.findall(r"\[VulkanDevice\] Driver: .*?driver_version=(\d+) vendor_id=(\d+) device_id=(\d+)", log)
    require(picks and all(x.strip() == adapter for x in picks) and
            len(picks) == len(drivers) == log.count("[VulkanDevice] Debug messenger initialized.") ==
            log.count("[VulkanDevice] Initialized with validation layers enabled.") and
            all((int(v), int(d), int(dr)) == ids[:3] for dr, v, d in drivers) and not FAULT.search(log),
            "wrong device, driver, missing validation or GPU fault")
    require(number(row, "vma_block_bytes") >= number(row, "vma_allocation_bytes") > 0, "invalid VMA snapshot")
    types, heaps = memory_layout(row)
    if row["driver_heaps"] is None:
        require(row.get("budget_reason") == "VK_EXT_memory_budget unavailable",
                "missing or disabled budget query")
    else:
        require(len(row["driver_heaps"]) == len(heaps) and all(
            number(h, "index") == i and number(h, "budget_bytes") and number(h, "usage_bytes") >= 0
            for i, h in enumerate(row["driver_heaps"])), "invalid driver budgets")
    wall = number(row, "wall_ns")
    subtotal = 0
    for name in GROUPS:
        g = row[name]
        count, size = number(g, "requests"), number(g, "bytes")
        require((not count and size == number(g, "largest_bytes") == 0) or
                (count and 0 < number(g, "largest_bytes") <= size), f"{name} payload")
        size_bounds(g)
        check_roles(row, name, types)
        allowed = ("vertex", "index", "texture") if row["window"] == "sponza_init_to_first_end_frame" else ("ring", "fallback")
        if replay:
            allowed = ("vertex", "ring", "fallback")
        if name not in allowed:
            require(count == number(g, "mapped_writes") == number(g, "staged_writes") == 0 and
                    all(g[k]["calls"] == 0 for k in STEPS), f"out-of-window {name} operations")
        for key in STEPS:
            m = g[key]
            calls, ns, peak = (number(m, k) for k in ("calls", "ns", "max_ns"))
            require(number(m, "errors") == number(m, "first_error") == 0 and
                    ((calls and peak <= ns <= peak * calls) or calls == ns == peak == 0),
                    f"{name}.{key} failed or inconsistent")
            subtotal += ns
        require(g["copy"]["calls"] == count, f"{name} incomplete copy")
    require(wall > 0 and subtotal <= wall, "invalid or overlapping upload intervals")
    return ids


def startup(row, log, settings, expected_sdf):
    require(row["window"] == "sponza_init_to_first_end_frame" and row["sdf"] == expected_sdf, "wrong SDF state")
    model, root = settings["PRIMAL_TEST_MODEL"], settings["PRIMAL_TEST_ASSET_DIR"]
    cache, frames = settings["PRIMAL_SDF_CACHE_PATH"], int(settings["SPONZA_MAX_FRAMES"])
    needed = [f"model path: {root}/{model} (model={model}, source=env)",
              f"Loading HDR: {root}/textures/hdr/sunset.hdr (source=env)",
              "[Part37] IBL wired to pipeline",
              f"[WorldLightFixture] loaded lights=1 file={settings['PRIMAL_TEST_LIGHT_FILE']}",
              "[WorldBounceReference] grid=30x17 cosine_samples=256 ",
              "[WorldGI.NativeExtent] image=1920x1080 desc=1920x1080", " render=1920x1080",
              f"SPONZA_MAX_FRAMES={frames} reached", f"clean exit at frame {frames}",
              ("[OfflineSDFMerger] Cache written: " if expected_sdf == "rebuilt" else
               "[OfflineSDFMerger] Loaded cache: ") + cache]
    require(all(x in log for x in needed), "missing scene, SDF path, workload or clean exit")
    require([int(x) for x in re.findall(r"\[FRAME_TIMING\] frame=(\d+) ", log)] == list(range(frames)),
            "missing host frame evidence")
    meshes = re.search(r"\[Part30\.4\] Loaded (\d+) meshes from " + re.escape(model), log)
    proxies = re.search(r"\[Part30\.4\] Scene proxies: (\d+)", log)
    require(meshes and proxies and int(meshes[1]) == int(proxies[1]) > 0, "incomplete scene")
    if model == "Sponza.model":
        require(int(meshes[1]) == 393 and
                "[Part30.4] Registered 393 materials" in log and
                "Textures: diffuse 392 loaded / 1 fallback; normal 392 / 1; ORM 374 / 19" in log,
                "frozen texture workload changed")
    require(number(row, "shared_linear") == int(settings.get("PRIMAL_P1_SHARE_LINEAR_MAPS", 0)),
            "texture policy mismatch")
    textures = re.search(r"Textures: diffuse (\d+) loaded / (\d+) fallback; normal (\d+) / (\d+); ORM (\d+) / (\d+)", log)
    require(textures and all(int(textures[i]) + int(textures[i+1]) == int(meshes[1]) for i in (1, 3, 5)),
            "incomplete texture totals")
    normal, orm = int(textures[3]), int(textures[5])
    shared = re.findall(r"\[P1Sponza\] normal_sources=(\d+) orm_sources=(\d+) "
                        r"format=RGBA8_UNorm shared_sampler=1", log)
    require(len(shared) == row["shared_linear"], "unexpected or missing shared texture identity")
    if shared:
        normal_sources, orm_sources = map(int, shared[0])
        require(0 < normal_sources <= normal and 0 < orm_sources <= orm and
                (model != "Sponza.model" or (normal_sources, orm_sources) == (24, 18)), "wrong shared texture workload")
        normal, orm = normal_sources, orm_sources
    diffuse = number(row, "diffuse_sources")
    require(0 < diffuse <= int(textures[1]) and number(row, "texture_calls") == diffuse + normal + orm,
            "texture calls differ from material sources")
    pieces = [number(row, x + "_ns") for x in ("geometry", "decode", "materials", "sdf")]
    require(min(pieces) > 0 and sum(pieces) <= number(row, "scene_ns") <= number(row, "init_ns") <= row["wall_ns"],
            "invalid startup boundaries")
    summary = {}
    for name in ("vertex", "index", "texture"):
        g = row[name]
        n = g["requests"]
        require(n == (row["texture_calls"] if name == "texture" else int(meshes[1])) and n > 0,
                f"{name} missing uploads")
        staged, direct = number(g, "staged_writes"), number(g, "mapped_writes")
        require((staged, direct) == ((n, 0) if name == "vertex" else (0, n)) and n == g["mapped_allocations"],
                f"{name} unexpected desktop upload path")
        expected = (n, staged, direct, n, n, n if name == "texture" else staged,
                    staged, n if name == "texture" else 0)
        require(tuple(g[x]["calls"] for x in STEPS) == expected, f"{name} operation count mismatch")
        if name != "index":
            require(g["queue_submit"]["ns"] and (g["queue_wait_idle"]["ns"] or g["wait_for_fences"]["ns"]),
                    f"{name} missing submit or waiting time")
        total = sum(g[k]["ns"] for k in STEPS)
        require(total <= (row["materials_ns"] if name == "texture" else row["geometry_ns"]),
                f"{name} operations exceed the window")
        summary[name] = {"requests": n, "requested_bytes": g["bytes"],
                         "request_size_upper_bounds_bytes": size_bounds(g),
                         "destination": g["destination"], "staging": g["staging"],
                         "mapped_writes": direct, "staged_writes": staged, "submit_calls": g["queue_submit"]["calls"],
                         "queue_idle_ns": g["queue_wait_idle"]["ns"], "fence_ns": g["wait_for_fences"]["ns"],
                         "observed_operations_ns": total}
    require(summary["vertex"]["observed_operations_ns"] + summary["index"]["observed_operations_ns"]
            <= row["geometry_ns"], "overlapping geometry operations")
    waits = sum(g["queue_idle_ns"] + g["fence_ns"] for g in summary.values())
    return dict(groups=summary, wait_ns=waits, scene_ns=row["scene_ns"], wait_fraction_of_load=waits/row["scene_ns"],
                init_to_first_end_frame_ns=row["wall_ns"], first_physical_display_ns=None,
                gpu_completed_mib_per_s=None, image_quality="not_instrumented")


def staging(rows, log):
    require([x["window"] for x in rows] == ["ring_normal", "ring_overflow"], "missing ordered staging pair")
    wanted = ("300-frame rolling max-abs-diff =", "untouched-region mismatches:",
              "overflow fallback max-abs-diff =", "FlushBlocking mismatches:")
    ssim = re.findall(r"SSIM vs Metal staged ref: (\S+)", log)
    require(len(ssim) == 1 and 0.95 <= float(ssim[0]) <= 1 and
            all(log.count(x) == 1 and re.search(re.escape(x)+r" 0\s*$", log, re.M) for x in wanted),
            "missing or conflicting staging controls")
    ring_controls(enumerate(rows))
    for row in rows:
        # The deterministic two-texture pattern is also byte-compared by the host.
        require(number(row, "readback_bytes") == 64 * 64 * 4 + 4 * MIB and
                number(row, "readback_fnv1a64") == 3153422833977467685,
                "unexpected readback hash or size")


def ring_controls(controls):
    for forced, row in controls:
        ring, fallback = row["ring"], row["fallback"]
        prefix, big = 64 * 64 * 4, 4 * MIB
        # Desktop uses 16 MiB per frame pool (64 MiB ring); 6 GB discrete GPUs use 8 MiB (32 MiB ring).
        cap = number(row, "capacity_bytes")
        require(cap in (8 * MIB, 16 * MIB), "unexpected staging ring capacity tier")
        reserve = (cap - big) * forced
        timed = sum(g[k]["ns"] for g in (ring, fallback) for k in STEPS)
        require(0 < timed <= number(row, "fixture_upload_ns") <= number(row, "wall_ns"),
                "readback and upload windows not separated")
        require(tuple(number(row, key) for key in ("capacity_bytes", "reserved_bytes", "high_water_bytes",
                                                   "overflows", "pending_before_flush")) ==
                (cap, reserve, reserve + prefix + (1-forced)*big, forced, forced), "ring pressure mismatch")
        require((ring["requests"], ring["bytes"], fallback["requests"], fallback["bytes"]) ==
                (2-forced, prefix+(1-forced)*big, forced, forced*big), "staging payload mismatch")
        small_bucket = dict(upper_log2_bytes=14, requests=1, bytes=prefix)
        large_bucket = dict(upper_log2_bytes=22, requests=1, bytes=big)
        require(ring["request_sizes"] == [small_bucket] + [large_bucket] * (1-forced) and
                fallback["request_sizes"] == [large_bucket] * forced, "unexpected fixture distribution")
        require(tuple(ring[x]["calls"] for x in STEPS) == (0, 0, 0, 2-forced, 0, 1, forced, 1-forced) and
                tuple(fallback[x]["calls"] for x in STEPS) == (0, forced, 0, forced, 0, forced, forced, 0),
                "unobserved nonempty flush or fallback")
        require(tuple(number(g, key) for g in (ring, fallback) for key in ("mapped_writes", "staged_writes"))
                == (0, 0, 0, forced), "unexpected staging path")
        require(ring["mapped_allocations"] == ring["coherent_mappings"] == 1 and
                fallback["mapped_allocations"] == fallback["coherent_mappings"] == forced,
                "unflushed non-coherent staging requires separate investigation")


def launch(args, report, name, binary, cwd, settings, expected_sdf=None, *, replay=None):
    folder = args.out / name
    folder.mkdir()
    trace, log = folder / "upload.jsonl", folder / "render.log"
    settings = dict(settings, PRIMAL_VK_UPLOAD_AUDIT=str(trace), PRIMAL_VK_MEM_BUDGET_DIAG="1")
    if settings.get("PRIMAL_P1_SHARE_LINEAR_MAPS") == "1":
        settings["PRIMAL_P1_TRACE"] = str(folder / "p1.jsonl")
    run = report["runs"][name] = dict(command=[str(binary)], cwd=str(cwd), environment=settings,
                                     binary_sha256=native.digest(binary), returncode=None)
    env = {k:v for k, v in os.environ.items() if not k.startswith((
        "LUMEN_COMPARE_", "PRIMAL_", "DDGI_", "SPGI_", "SPONZA_", "GI_", "SC_", "RHI_TEST_",
        "FROXEL", "SSR", "SDF_", "OFFLINE_SDF_", "MODULAR_CAPTURE_"))}
    try:
        with log.open("wb") as stream:
            proc = subprocess.run(run["command"], env=env | settings, cwd=cwd, timeout=args.timeout,
                                  stdout=stream, stderr=subprocess.STDOUT)
        run["returncode"] = proc.returncode
        require(not proc.returncode, f"{name} exited {proc.returncode}")
        output = log.read_text(encoding="utf-8", errors="replace")
        rows = [json.loads(line, object_pairs_hook=unique_fields) for line in trace.read_text().splitlines()]
        require(len(rows) == (4 if replay else 1 if expected_sdf else 2), f"{name} incomplete audit")
        for i, row in enumerate(rows):
            device = validate(row, output, args.adapter, replay=bool(replay and i))
            require(device == report.setdefault("device", device), "device or driver changed")
        if expected_sdf:
            row = rows[0]
            run["startup"] = startup(row, output, settings, expected_sdf)
            signature = {key: (row[key]["requests"], row[key]["bytes"], row[key]["staged_writes"],
                               row[key]["largest_bytes"], row[key]["request_sizes"])
                         for key in ("vertex", "index", "texture")}
            require(signature == report.setdefault("workload", signature), "upload workload changed")
            require(run["binary_sha256"] == report.setdefault("host_sha256", run["binary_sha256"]),
                    "binary changed between runs")
            if replay:
                run["replay"] = replay(rows[1:], output, settings, report)
        else:
            staging(rows, output)
        run["status"] = "observed"
    finally:
        for file in (trace, log):
            if file.is_file():
                run[file.name + "_sha256"] = native.digest(file)
        native.write_json(folder / "run.json", run)


def prepare(args, scratch, report):
    # Use only checked-out files. Verify the manifest before staging so searching
    # a previous checkout or resolving a same-name alternate texture is impossible.
    entries = json.loads((native.ROOT / "asset-manifests/sponza.json").read_text())["assets"]
    model = "Sponza_pipeline_signed_v5.model" if args.rebuild_sdf else "Sponza.model"
    hashes = report["assets"] = {}
    for entry in entries:
        if "vulkan-default" not in entry["groups"]:
            continue
        rel = Path(entry["path"]).relative_to("EngineTest/assets")
        if (rel.suffix == ".model" and rel.name != model) or (args.rebuild_sdf and rel.suffix == ".cache"):
            continue
        source = args.asset_dir / rel
        require(native.digest(source) == entry["sha256"], f"changed input {source}")
        hashes[rel.as_posix()] = entry["sha256"]
        if rel.suffix != ".cache":
            target = scratch / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
    require(len(hashes) == 78-int(args.rebuild_sdf) and sum(k.endswith(".png") for k in hashes) == 75,
            "incomplete Vulkan asset set")
    lights = native.V5_SUN.read_bytes().replace(b"\r\n", b"\n")
    require(hashlib.sha256(lights).hexdigest() == "df6ba380d50ca544e32bb7b74e4bee5d8378904b5c9bbf49e000b85da1b0f5a5",
            "sun fixture changed")
    (scratch / "sun.txt").write_bytes(lights)
    shaders = native.shader_inputs(args.shader_root, "vulkan")
    require(shaders, "no local Vulkan shaders")
    native.write_json(args.out / "shader-inputs.json", shaders)
    report["shader_inputs_sha256"] = native.digest(args.out / "shader-inputs.json")
    settings = dict(native.V5_VULKAN)
    # Preserve scene configuration. Skip pass-query and presentation traces in this short CPU window.
    for key in ("PRIMAL_VK_PASS_TIMESTAMP_AUDIT", "PRIMAL_VK_BOUNCE_TIMESTAMPS",
                "DDGI_FAR_UPDATE_AUDIT", "PRIMAL_VK_PRESENT_TIMING"):
        settings.pop(key, None)
    return dict(settings, RHI_TEST_PLATFORM="vulkan", PRIMAL_TEST_MODEL=model, SPGI_CAM_LOCK="1",
                PRIMAL_TEST_ASSET_DIR=str(scratch), PRIMAL_TEST_LIGHT_FILE=str(scratch / "sun.txt"),
                PRIMAL_SHADER_ROOT=str(args.shader_root), PRIMAL_FIXED_DT="0.016", SPONZA_MAX_FRAMES="8",
                PRIMAL_P1_SHARE_LINEAR_MAPS=str(int(args.shared_linear)), PRIMAL_P1_SC="0", PRIMAL_P1_NANITE="0")


def collect_pairs(args, report):
    require("GTX 1060" not in args.adapter.upper() or args.shared_linear,
            "use the shared texture diagnostic on the 6 GB runner")
    with tempfile.TemporaryDirectory(dir=args.out) as tmp:
        scratch = Path(tmp)
        settings = prepare(args, scratch, report)
        for i in range(args.pairs):
            cache = scratch / f"pair-{i}.cache"
            settings["PRIMAL_SDF_CACHE_PATH"] = str(cache)
            if not args.rebuild_sdf:
                shutil.copyfile(args.asset_dir / "Sponza_global_sdf.v3.cache", cache)
            for ordinal in (1, 2):
                name = f"pair-{i}-process-{ordinal}"
                expected = "rebuilt" if args.rebuild_sdf and ordinal == 1 else "hit"
                if expected == "hit":
                    previous = report.get("cache_sha256") or report["assets"]["Sponza_global_sdf.v3.cache"]
                    require(native.digest(cache) == previous, "wrong cache input")
                else:
                    require(not cache.exists(), "cold cache path already exists")
                launch(args, report, name, args.binary, args.shader_root, settings, expected)
                require(cache.stat().st_size > 0, "missing cache after launch")
                actual = native.digest(cache)
                require(actual == report.setdefault("cache_sha256", actual) and
                        (expected != "hit" or actual == previous), "cache changed across processes")
                native.write_json(args.out / "report.json", report)
        require(json.loads((args.out / "shader-inputs.json").read_text()) ==
                native.shader_inputs(args.shader_root, "vulkan"), "shader inventory changed")


def staging_directory(binary, report):
    # UnitTestAssetsCopy uses Tests/UnitTests/Assets even for multi-config
    # generators that put TestVulkanStagingUpload.exe in a Release/ subfolder.
    cwd = binary.parent
    if cwd.parent.name == "UnitTests":
        cwd = cwd.parent
    ref = Path("ReferenceImages/P4c-F4/rolling_final_metal.png")
    actual = native.digest(cwd / "Assets" / ref)
    require(actual == native.digest(native.ROOT / "EngineTest/assets" / ref),
            "staging reference differs from checkout")
    report["staging_reference_sha256"] = actual
    return cwd


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, help="TestVulkanSponzaRenderGraph")
    parser.add_argument("--staging", type=Path, help="TestVulkanStagingUpload with sibling Assets/")
    parser.add_argument("--adapter", required=True, help="exact Vulkan hardware device name")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--asset-dir", type=Path, default=native.ROOT/"EngineTest/assets")
    parser.add_argument("--shader-root", type=Path, default=native.ROOT)
    parser.add_argument("--pairs", default=2, type=int)
    parser.add_argument("--timeout", default=600, type=int)
    parser.add_argument("--rebuild-sdf", action="store_true", help="separate signed-model cache miss/hit diagnostic")
    parser.add_argument("--shared-linear", action="store_true", help="separate P1 deduplicated texture profile")
    args = parser.parse_args(argv)
    if not (args.binary or args.staging) or min(args.pairs, args.timeout) < 1:
        parser.error("specify a host and positive pair count and timeout")
    for key, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args, key, value.resolve())
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        parser.error("--out must be new or empty")
    args.out.mkdir(parents=True, exist_ok=True)
    report = dict(phase="P0", target="P2", backend="vulkan", os=platform.platform(), adapter=args.adapter,
                  scope="validation_enabled_upload_diagnostic", p2_signed_off=False,
                  cache_policy="signed_model_rebuild_then_hit" if args.rebuild_sdf else "seeded_cache_both_processes",
                  os_and_driver_cache="uncontrolled", shared_linear=args.shared_linear, runs={}, status="failed",
                  unmeasured=["motion_streaming", "overlapping_frames", "GPU_throughput", "physical_display",
                              "Sponza_image_quality", "peak_residency", "all_other_upload_sites"],
                  command=[sys.executable, str(Path(__file__).resolve()), *(sys.argv[1:] if argv is None else argv)])
    try:
        report.update(sha=native.git("rev-parse", "HEAD"), dirty=bool(native.git("status", "--porcelain")))
        if args.staging:
            launch(args, report, "staging", args.staging, staging_directory(args.staging, report), {})
        if args.binary:
            collect_pairs(args, report)
        require(report["sha"] == native.git("rev-parse", "HEAD"), "checkout changed")
        report["status"] = "observed"
    except (ValueError, TypeError, KeyError, AttributeError, OSError, subprocess.SubprocessError) as exc:
        report["reason"] = str(exc)
        print(exc, file=sys.stderr)
    native.write_json(args.out / "report.json", report)
    return int(report["status"] != "observed")


if __name__ == "__main__":
    raise SystemExit(main())
