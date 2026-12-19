"""Compare a small Vulkan linear RGB window and the actual P4 shaded UID probes.

Run full traversal and WLG1 (or --wlg2) in separate processes. --fault
selects a WLG2 fault diagnostic under synchronization validation. Main-table
faults require explicit frame rejection and have no rendered image to compare.
No performance measurement or indirect/composite image acceptance threshold.
"""

import argparse
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys

HERE = Path(__file__).resolve().parent
if __package__:
    sys.path.insert(0, str(HERE))
from check_receivers import Frame
from light_scale import verify_table
from p4_audit import CONSUMERS, compare_audits, read_audit

LAYERS = {"direct": "DeferredLighting/DeferredOutput",
          "indirect": "FusionIndirect/FusionIndirect",
          "composite": "FusionComposite/FusionOutput"}
ROI = (956, 536, 8, 8)
# Audit word 13, written by the shader when the candidate chain is rejected.
FAULT_BITS = dict(magic=1, layout=1, truncated=2, generation=4, offset=8, index=32)
UPLOAD_FAILURES = dict(allocation="allocation_failed", mapping="upload_failed")
MAIN_FAILURES = dict(main_alloc="[WorldLights] allocation failed:",
                     main_map="[WorldLights] upload mapping failed for slot",
                     main_truncated="[WorldLights] incomplete main table upload for slot")


def capture(args, mode):
    out = args.output / mode
    passes = [label.split("/")[0] for label in LAYERS.values()]
    passes += ["WorldLight.Audit", "SurfaceCache.WorldLights"]
    cmd = [sys.executable, str(HERE / "run_room.py"), str(args.scene), str(out),
           "--binary", str(args.binary), "--native-1080", "--frame", "6",
           "--lights", str(args.lights), "--camera=" + args.camera, "--passes", ",".join(passes),
           "--bounce-samples", "256", "--spacing", "64"]
    for label in LAYERS.values():
        cmd += ["--texture-roi", label + "@" + ",".join(map(str, ROI))]
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("LUMEN_COMPARE_", "PRIMAL_", "DDGI_", "SPGI_", "SPONZA_", "GI_", "SC_"))}
    env.update(RHI_TEST_PLATFORM="vulkan", PRIMAL_SHADER_ROOT=str(args.shader_root.resolve()),
               PRIMAL_P4_LIGHT_AUDIT="1", PRIMAL_VK_LIGHT_GRID="0" if mode == "full" else "1",
               PRIMAL_VK_LIGHT_CELL_CAPACITY=str(args.cell_capacity), PRIMAL_VK_WORLD_SKY_SAMPLES="0",
               PRIMAL_LIGHT_SHADOW_PAGES=str(args.shadow_pages), PRIMAL_GI_FIXED_SCALE="1")
    if mode == "wlg2":
        env["PRIMAL_P4_WLG2"] = "1"
        if args.fault:
            env["PRIMAL_P4_WLG2_FAULT"] = args.fault
    if args.sync_validation:
        env["PRIMAL_VULKAN_SYNC_VALIDATION"] = "1"
    if args.fault in UPLOAD_FAILURES:
        # Capture the requested path and actual host fallback reason on the
        # frame receipt. Keep SPONZA_TIMING_ONLY off for the GPU readbacks.
        env.update(PRIMAL_P4_LIGHT_TIMING="1", PRIMAL_FRAME_TIMING="1")
    if args.readback_timeout:
        # The diagnostic fence can queue behind several full 10k frames.
        # Use the existing bounded Vulkan wait only in these capture processes.
        env.update(PRIMAL_VK_HANG_DIAG="1", PRIMAL_VK_HANG_TIMEOUT_SECS=str(args.readback_timeout))
    with (args.output / (mode + ".log")).open("x") as log:
        return subprocess.run(cmd, env=env, check=args.fault not in MAIN_FAILURES,
                              stdout=log, stderr=subprocess.STDOUT).returncode


def validation_log(out):
    path = next(out.glob("final/*/render.log"), None)
    if not path:
        raise ValueError(f"missing engine log in {out}")
    log = path.read_text(errors="replace")
    if ("[VulkanDevice] Initialized with validation layers enabled." not in log or
            "[VulkanDevice] synchronization validation enabled" not in log):
        raise ValueError(f"missing Vulkan validation or SyncVal receipt in {out}")
    if "[Vulkan validation] ERROR:" in log:
        raise ValueError(f"Vulkan validation errors in {out}")
    return log


def verify_main_failure(fault, returncode, log):
    # The capture driver normalizes renderer errors to a generic nonzero exit.
    # Require the cause and the host's rejection, never just a failed subprocess.
    if (not returncode or MAIN_FAILURES[fault] not in log or
            "Vulkan Sponza pipeline did not record the frame" not in log):
        raise ValueError(f"expected explicit frame rejection for {fault}")
    return dict(outcome="main_table_rejected", reason=MAIN_FAILURES[fault],
                capture_returncode=returncode, validation_errors=0)


def rgb(frame, label):
    key = tuple(label.split("/"))
    desc = frame.resources[key]
    rect = tuple(desc[field] for field in ("source_x", "source_y", "width", "height"))
    if rect != ROI or desc["format"] != 55:
        raise ValueError(f"unexpected RGBA16F region for {label}")
    pixels = frame.read(*key, f'<{ROI[2]*ROI[3]*4}e')
    return [v for i, v in enumerate(pixels) if i % 4 != 3]


def compare_rgb(full, grid, mode="wlg1"):
    if not all(map(math.isfinite, full + grid)):
        raise ValueError("non-finite linear RGB sample")
    errors = [abs(a-b) for a, b in zip(full, grid, strict=True)]
    result = dict(max_abs=max(errors), mean_abs=sum(errors)/len(errors),
                  max_relative=max(d/max(.001, abs(v)) for d, v in zip(errors, full)))
    for path, pixels in (("full", full), (mode, grid)):
        result[path + "_mean_rgb"] = [sum(pixels[i::3])/(len(pixels)//3) for i in range(3)]
    return result


def probe_coverage(matched):
    return {name: (dict(status="observed", matched=matched[name]) if matched.get(name)
                   else dict(status="not_instrumented", matched=None, reason="no common sampled receiver"))
            for name in CONSUMERS}


def verify_wlg2(audit, fault):
    active = {name: q for name, q in audit.items() if q["queries"]}
    if not active:
        raise ValueError("no shader queries observed for WLG2")
    rejected = []
    for name, q in active.items():
        if fault in UPLOAD_FAILURES:
            if (q["full"] != q["queries"] or q["visible_count"] != q["readable_count"] or q["fallback_mask"]):
                raise ValueError(f"{name} expected host fallback to the complete main table")
            rejected.append(name)
            continue
        # WLG2 appends a metadata record outside the analytic UID range.
        if q["readable_count"] != q["visible_count"] + 1:
            raise ValueError(f"{name} missing WLG2 main-table metadata")
        mask = q["fallback_mask"]
        # Only bits 0..5 denote damaged candidate data. Precision, overflow
        # and outside-coverage fallbacks are also legal with a healthy grid.
        damaged = mask & 63
        if damaged and damaged == FAULT_BITS.get(fault) and q["full"]:
            rejected.append(name)
        elif damaged or (q["full"] and not (mask & 64)):
            raise ValueError(f"{name} unexpected WLG2 fallback mask {mask}")
        # A corrupt local index can affect only the queries for that cell.
        if fault and fault != "index" and q["full"] != q["queries"]:
            raise ValueError(f"{name} failed to reject damaged WLG2 header")
    if fault and not rejected:
        raise ValueError(f"no shader observed the requested WLG2 fault {fault}")
    return rejected


def analyze(args, report):
    lines = args.lights.read_text().splitlines()[1:]
    ids = sorted(int(row.split()[0]) for row in lines)
    frames, audits = {}, {}
    grid = report["grid"]
    for mode in ("full", grid):
        out = args.output / mode
        fixture = json.loads((out / "fixture-capture.json").read_text())
        if fixture["validation_errors"]:
            raise ValueError(f"Vulkan validation errors in {out}")
        if args.sync_validation:
            log = validation_log(out)
            if mode == "wlg2" and args.fault in UPLOAD_FAILURES:
                reason = UPLOAD_FAILURES[args.fault]
                if not any("wl_path=full " in line and "grid_request=wlg2 " in line and
                           f"grid_reason={reason} " in line for line in log.splitlines()):
                    raise ValueError(f"missing WLG2 host fallback receipt for {args.fault}")
                report["host_fallback"] = reason
        frame = frames[mode] = Frame(out, 6)
        size = frame.resources["SurfaceCache.WorldLights", "table"]["bytes"]
        table = verify_table(frame.read("SurfaceCache.WorldLights", "table", f"{size}s")[0], lines)
        audit = audits[mode] = read_audit(frame, visible_uids=ids)
        report[mode] = dict(lights_sha256=fixture["lights_sha256"], table=table, audit=audit,
                            validation_errors=fixture["validation_errors"])
    for key in ("lights_sha256", "table"):
        if report["full"][key] != report[grid][key]:
            raise ValueError(f"mismatched {key} between runs")
    report["linear_rgb"] = {
        key: compare_rgb(rgb(frames["full"], label), rgb(frames[grid], label), grid)
        for key, label in LAYERS.items()}
    if grid == "wlg2":
        report["fault_observed_by"] = verify_wlg2(audits[grid], args.fault)
    report["probe_linear"] = {}
    report["uid_comparison"] = probe_coverage(compare_audits(
        audits["full"], audits[grid], allow_fallback=grid == "wlg2", linear=report["probe_linear"]))
    if grid == "wlg2" and any(q["max_relative"] > 1e-4 for q in report["probe_linear"].values()):
        raise ValueError("WLG2 receiver lighting relative error exceeds 1e-4")
    if grid == "wlg2" and report["linear_rgb"]["direct"]["max_relative"] > 1e-4:
        raise ValueError("WLG2 direct RGB relative error exceeds 1e-4")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--lights", type=Path, required=True, help="world-lights-v1 fixture")
    parser.add_argument("--shader-root", type=Path, default=HERE.parents[1])
    parser.add_argument("--shadow-pages", type=int, choices=(0, 6, 16), default=6)
    parser.add_argument("--cell-capacity", type=int, default=32)
    parser.add_argument("--camera", default="-1.5,1.5,-1.3,0,90")
    parser.add_argument("--readback-timeout", type=int, help="opt into the Vulkan diagnostic fence timeout in seconds")
    parser.add_argument("--wlg2", action="store_true", help="compare WLG2 against full traversal")
    parser.add_argument("--sync-validation", action="store_true", help="require Vulkan SyncVal for both runs")
    parser.add_argument("--fault", choices=(*FAULT_BITS, *UPLOAD_FAILURES, *MAIN_FAILURES),
                        help="inject a fault, implies --wlg2 --sync-validation")
    args = parser.parse_args()
    if args.fault:
        args.wlg2 = args.sync_validation = True
    if not 1 <= args.cell_capacity <= 256:
        parser.error("cell capacity must be 1..256")
    args.output.mkdir(parents=True, exist_ok=True)
    if (args.output / "quality.json").exists():
        parser.error("use a new output directory")
    grid = "wlg2" if args.wlg2 else "wlg1"
    report = dict(scope="P4 fixture ROI and sampled UID diagnostics only", ordinal=6,
                  grid=grid, fault=args.fault, sync_validation=args.sync_validation,
                  camera=args.camera, roi=ROI, layers=LAYERS, shadow_page_budget=args.shadow_pages,
                  readback_timeout=args.readback_timeout,
                  cell_capacity=args.cell_capacity, bounce_samples=256, spacing=64)
    try:
        if args.fault in MAIN_FAILURES:
            code = capture(args, grid)
            report["rejection"] = verify_main_failure(args.fault, code, validation_log(args.output / grid))
        else:
            for mode in ("full", grid):
                capture(args, mode)
            analyze(args, report)
        report["status"] = "observed"
    except (OSError, ValueError, KeyError, struct.error, subprocess.SubprocessError) as exc:
        report.update(status="invalid_sample", reason=str(exc))
    (args.output / "quality.json").write_text(json.dumps(report, allow_nan=False) + "\n")
    print(json.dumps({k: v for k, v in report.items() if k not in ("full", grid)}, indent=2))
    return int(report["status"] != "observed")


if __name__ == "__main__":
    raise SystemExit(main())
