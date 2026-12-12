#!/usr/bin/env python3
"""Vulkan Sponza owner lifetimes on the Windows 6 GB runner, with shared linear maps."""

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
from scripts import fetch_assets

MIB = 1024 * 1024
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


def staged_inputs(root: Path, scratch: Path, out: Path) -> dict:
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


def scene(log: str, settings: dict, adapter: str) -> tuple[dict, int]:
    result = native.scene_observation(log, "vulkan")
    failure = stress.FAILURE.search(log)
    if failure or "[P1] validation=0" in log or "out of memory" in log.lower():
        raise ValueError(f"fault, validation or allocation failure: {failure and failure[0]}")
    if (result["adapter"] != adapter or not GPU.fullmatch(adapter) or
            log.count("[VulkanDevice] Picked physical device:") != 1 or
            "[VulkanDevice] Initialized with validation layers enabled." not in log):
        raise ValueError("missing GTX 1060 hardware or validation")
    result["v5_inputs"] = native.v5_observation(log, "vulkan", settings)
    assets = settings["PRIMAL_TEST_ASSET_DIR"]
    frames = settings["SPONZA_MAX_FRAMES"]
    required = (f"[Part30.4] model path: {assets}/Sponza.model (model=Sponza.model, source=env)",
                f"[Part37] Loading HDR: {assets}/textures/hdr/sunset.hdr (source=env)",
                "[Part37] IBL wired to pipeline", "[Part30.4] Registered 393 materials",
                "[Part30.4] Textures: diffuse 392 loaded / 1 fallback; normal 392 / 1; ORM 374 / 19",
                "[P1Sponza] normal_sources=24 orm_sources=18 format=RGBA8_UNorm shared_sampler=1",
                "[VK-MEMBUDGET] init membudget ext=VK_EXT_memory_budget")
    for marker in required:
        if marker not in log:
            raise ValueError(f"missing scene marker: {marker}")
    if (result["meshes"] != 393 or result["proxies"] != 393 or
            not re.search(rf"SPONZA_MAX_FRAMES={frames} reached[^\r\n]*clean exit at frame {frames}\b", log)):
        raise ValueError("incomplete scene or early exit")
    heaps = re.findall(r"\[VK-MEMBUDGET\] init membudget heap=(\d+) used=[\d.]+MB budget=([\d.]+)MB \(device-local\)", log)
    if not heaps:
        raise ValueError("missing device-local memory budget")
    return result, int(max(heaps, key=lambda h: float(h[1]))[0])


def inspect_trace(path: Path, case: str, heap: int, *, cycles: int = 0) -> dict:
    events = []
    rows = list(stress.checked_snapshots(path, events))
    if cycles:
        result = stress.read_stress_trace(path, "vulkan", cycles)
    else:
        result = native.read_trace(path, case, STATIC_FRAMES)
        for row in rows:
            if row["event"] in ("initialized", "submitted"):
                stress.check_policy(row, "vulkan", *native.CASES[case])
                if row.get("cycle") != 0 or row.get("debug_view") != 0:
                    raise ValueError("unexpected switching in a static case")
    if result["sc_fallback"]:
        raise ValueError("SC candidate unavailable on the requested Vulkan profile")

    blocks, allocations, usage, free = [], [], [], []
    pending = []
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
        if cycles and row["event"] == "submitted" and row["cycle"] and row["step"] in (1, 3):
            pending.append(row)

    active, last_use, releases = {}, {}, {}
    created = {owner: 0 for owner in native.OWNERS}
    for e in events:
        key, ticket, kind = e["id"], e["ticket"], e["kind"]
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
        elif kind == 3:
            last_use[key] = ticket
        elif kind == 4 and e["owner"] == "sc" and ticket and last_use.get(key) == ticket:
            releases[ticket] = releases.get(ticket, 0) + 1
        elif kind == 5:
            del active[key]
    for row in pending:
        ticket = row["ticket"] - 1
        if (ticket <= row["completed_ticket"] or releases.get(ticket) != 6 or
                row["sc"]["retiring_handles"] < 6 or row["sc"]["retiring_bytes"] < stress.SC_BYTES):
            raise ValueError("SC switch lacks six last-used atlases pending fence completion")
    if len(pending) != 2 * cycles:
        raise ValueError("incomplete in-flight observations")
    result["vma"] = dict(creates=created, observed_max_all_heap_block_bytes=max(blocks),
                         observed_max_all_heap_allocation_bytes=max(allocations),
                         device_local_heap=heap, observed_max_driver_usage_bytes=max(usage),
                         observed_min_driver_headroom_bytes=min(free),
                         confirmed_in_flight_switches=len(pending), per_owner_committed_bytes=None)
    return result


def launch(binary: Path, directory: Path, settings: dict, samples: list) -> None:
    # Match run_p1_native's environment isolation. Never inherit a WARP override,
    # a diagnostic switch or an alternate Vulkan loader from the persistent worker.
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith(("PRIMAL_", "VK_", "LUMEN_", "DDGI_", "SPGI_", "SPONZA_", "GI_", "SC_",
                                        "RHI_TEST_", "FROXEL", "SSR", "SDF_", "OFFLINE_SDF_", "WRC_", "TAA_"))}
    observe_adapter(samples, True)
    started = time.monotonic()
    with (directory / "render.log").open("wb") as log:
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
        if process.returncode:
            raise ValueError(f"native host exited {process.returncode}")


def collect(args: argparse.Namespace, scratch: Path, report: dict, sample: str) -> dict:
    directory = args.out / sample
    directory.mkdir()
    case = "both" if sample == "stress" else sample
    cycles = CYCLES if sample == "stress" else 0
    frames = STRESS_FRAMES if cycles else STATIC_FRAMES
    sc, nanite = native.CASES[case]
    trace, log = directory / "p1.jsonl", directory / "render.log"
    cache = scratch / "Sponza_global_sdf.v3.cache"
    settings = dict(native.V5_VULKAN, PRIMAL_P1_TRACE=trace.as_posix(), PRIMAL_P1_SC=str(int(sc)),
                    PRIMAL_P1_NANITE=str(int(nanite)), PRIMAL_P1_SHARE_LINEAR_MAPS="1",
                    PRIMAL_TEST_ASSET_DIR=scratch.as_posix(), PRIMAL_TEST_MODEL="Sponza.model",
                    PRIMAL_SHADER_ROOT=native.ROOT.as_posix(), PRIMAL_SDF_CACHE_PATH=cache.as_posix(),
                    PRIMAL_TEST_LIGHT_FILE=(scratch / "sun.txt").as_posix(), RHI_TEST_PLATFORM="vulkan",
                    SPONZA_MAX_FRAMES=str(frames), SPGI_CAM_LOCK="1", PRIMAL_FIXED_DT="0.016",
                    PRIMAL_SPONZA_WATCHDOG_SECS="300")
    if cycles:
        settings["PRIMAL_P1_CYCLES"] = str(cycles)
    run = {"case": case, "status": "failed", "frames": frames, "command": [str(args.binary)],
           "cwd": str(native.ROOT), "environment": settings, "adapter_samples": []}
    report["runs"][sample] = run
    native.write_json(directory / "run.json", run)
    try:
        launch(args.binary, directory, settings, run["adapter_samples"])
        if native.digest(cache) != report["assets"]["EngineTest/assets/Sponza_global_sdf.v3.cache"]:
            raise ValueError("Sponza cache changed during launch")
        run["scene"], heap = scene(log.read_text(encoding="utf-8", errors="replace"), settings,
                                   run["adapter_samples"][0]["name"])
        run.update(inspect_trace(trace, case, heap, cycles=cycles))
        if sample != "both":
            first = report["runs"]["both"]
            if run["scene"] != first["scene"] or run["adapter_samples"][0]["uuid"] != first["adapter_samples"][0]["uuid"]:
                raise ValueError("adapter or scene changed")
        elif run["vma"]["observed_min_driver_headroom_bytes"] < RESERVE_MIB * MIB + stress.SC_BYTES + stress.POOL_BYTES:
            raise ValueError("insufficient measured margin for the six atlases and page pool")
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
    args = parser.parse_args()
    args.out, args.binary = args.out.resolve(), args.binary.resolve()
    args.out.mkdir(parents=True, exist_ok=False)
    report = {"scope": "windows_vulkan_sponza_owner_lifecycle", "phase": "P1", "status": "failed",
              "profile": "sponza_shared_linear_maps_1080p", "baseline_comparable_to_frozen_v5": False,
              "p1_signed_off": False, "performance": "unmeasured", "quality": "unmeasured",
              "page_payload_readback": "unmeasured", "runs": {}}
    try:
        report["sha"] = native.git("rev-parse", "HEAD")
        if not re.fullmatch("[a-f0-9]{40}", args.expected_sha) or report["sha"] != args.expected_sha:
            raise ValueError("source revision mismatch")
        report["tracked_changes"] = native.git("diff", "--name-only", "HEAD").splitlines()
        if os.name != "nt" or args.binary.name.lower() != "testvulkansponzarendergraph.exe":
            raise ValueError("expected the Windows parity TestVulkanSponzaRenderGraph.exe")
        report["binary_sha256"] = native.digest(args.binary)
        with tempfile.TemporaryDirectory(prefix="p1-sponza-") as tmp:
            scratch = Path(tmp)
            report.update(staged_inputs(native.ROOT, scratch, args.out))
            # Start with the least allocation pressure. Stop at the first failed probe.
            for sample in ("both", "A", "SC", "Nanite", "stress"):
                if native.digest(args.binary) != report["binary_sha256"]:
                    raise ValueError("native binary changed")
                collect(args, scratch, report, sample)
                native.write_json(args.out / "report.json", report)
                print(f"P1 Sponza {sample}: observed", flush=True)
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
