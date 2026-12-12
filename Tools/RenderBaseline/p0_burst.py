#!/usr/bin/env python3
"""Validation-enabled, synthetic Sponza upload replay during the existing V5 camera route."""
import argparse
import json
import math
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

if __package__:
    from . import p0_upload as audit
else:
    import p0_upload as audit

native, number, require = audit.native, audit.number, audit.require
FRAMES = (180, 270, 360)
TOTAL = 422
BIG = 4 * audit.MIB
PREFIX = 64 * 64 * 4
PAYLOAD = BIG * 2 + PREFIX


def timing(log):
    require(re.findall(r"\[CamScript\] frame=(\d+) phase=(\d+) ", log) ==
            [(str(f), str(i)) for i, f in enumerate((0, 120, 240, 300, 360))], "camera phases missing")
    rows = re.findall(r"\[FRAME_TIMING\] ([^\r\n]+)", log)
    require(len(rows) == TOTAL, "missing motion frames")
    intervals = []
    prior = [0, 0, 0]
    for f, line in enumerate(rows):
        row = audit.unique_fields([part.split("=", 1) for part in line.split() if "=" in part])
        slot = int(row["slot"])
        phase = sum(f >= begin for begin in (120, 240, 300, 360))
        require(int(row["frame"]) == f and int(row["phase"]) == phase and slot == f % 3 and
                row["fence_valid"] == row["acquire_ok"] == row["timing_only"] == "1" and
                int(row["fence_serial"]) > prior[slot], "missing frame, acquisition or fence")
        prior[slot] = int(row["fence_serial"])
        ms = float(row["interval_ms"])
        require(math.isfinite(ms) and ms >= 0 and (not f or ms > 0), "missing CPU interval")
        intervals.append(ms)
    return intervals


def receipts(rows, log, settings, report):
    mode = settings["PRIMAL_VK_UPLOAD_BURST"]
    require(mode in ("normal", "overflow") and settings["SPONZA_CAM_SCRIPT"] == "1" and
            settings["SPONZA_MAX_FRAMES"] == str(TOTAL), "invalid replay configuration")
    force = int(mode == "overflow")
    intervals = timing(log)
    require([r["window"] for r in rows] == [f"sponza_burst_{f}_{mode}" for f in FRAMES],
            "missing, repeated or reordered burst")
    audit.ring_controls((force, row) for row in rows)
    lines = re.findall(r"\[P0Burst\] ([^\r\n]+)", log)
    require(len(lines) == log.count("[P0Burst]") == 10, "unexpected burst log")
    source = re.fullmatch(r"source frame=60 meshes=(\d+) diffuse_mesh=(\d+) vertex_hash=(\d+) "
                          r"pixel_hash=(\d+) combined=(\d+)", lines[0])
    require(source, "missing source proof")
    n, mesh, vb, pixels, combined = map(int, source.groups())
    require(1 < n <= 393 and mesh < 393 and all(0 < h < 2**64 for h in (vb, pixels, combined)), "bad input")
    guards = 128 * n + 8 * (1024 + 64)
    identity = dict(meshes=n, diffuse_mesh=mesh, vertex_fnv64=vb, pixel_fnv64=pixels, combined_fnv64=combined)
    require(identity == report.setdefault("source", identity), "captured scene payload changed")
    summary = []
    for i, (f, row, prime) in enumerate(zip(FRAMES, rows, (60, 220, 320))):
        primed, verified, submitted = lines[1 + 3*i:4 + 3*i]
        require(primed == f"primed frame={prime} for={f}", "missing poison control")
        readback = re.fullmatch(rf"verified frame={f} overflow={force} payload={PAYLOAD} guards={guards} "
                                rf"hash={combined} verify_ns=(\d+)", verified)
        require(readback and number(row, "readback_fnv1a64") == combined and
                number(row, "readback_bytes") == PAYLOAD + guards, "missing or corrupt payload or guard")
        main = re.fullmatch(rf"submitted frame={f} draws=(\d+) dispatches=(\d+) ring_offset=(\d+)", submitted)
        require(main and min(map(int, main.groups())) > 0 and int(main[3]) == row["high_water_bytes"],
                "missing production draw, dispatch, submission or clean ring")
        g = row["vertex"]
        require((g["requests"], g["bytes"], number(g, "mapped_writes"), number(g, "staged_writes")) == (n, BIG, 0, n) and
                tuple(g[k]["calls"] for k in audit.STEPS) == (0, n, 0, n, n, n, n, 0) and
                g["queue_wait_idle"]["ns"] and g["queue_submit"]["ns"],
                "unexpected static geometry path")
        # The observed prefix cannot contain a larger chunk than the complete load.
        full = report["workload"]["vertex"]
        require(full[:3] == (393, 5165024, 393) and 0 < g["largest_bytes"] <= full[3],
                "frozen geometry totals or chunk bounds changed")
        signature = dict(largest_bytes=g["largest_bytes"], request_sizes=g["request_sizes"])
        require(signature == report.setdefault("vertex_shape", signature), "vertex chunking changed")
        geometry, texture, verify = number(row, "geometry_ns"), number(row, "materials_ns"), int(readback[1])
        require(0 < sum(g[k]["ns"] for k in audit.STEPS) <= geometry and
                0 < sum(row[name][k]["ns"] for name in ("ring", "fallback") for k in audit.STEPS) <= texture and
                0 < verify and geometry + texture == row["fixture_upload_ns"] and geometry + texture + verify <= row["wall_ns"],
                "invalid window or verification included in upload time")
        draw = (int(main[1]), int(main[2]))
        require(draw == report.setdefault("draw_dispatch_by_frame", {}).setdefault(str(f), draw),
                "render workload changed")
        summary.append(dict(frame=f, phase=("slow", "fast_yaw", "cut")[i], geometry_api_ns=geometry,
                            geometry_queue_idle_ns=g["queue_wait_idle"]["ns"], texture_api_ns=texture,
                            texture_queue_idle_ns=sum(row[name]["queue_wait_idle"]["ns"] for name in ("ring", "fallback")),
                            texture_fence_ns=row["ring"]["wait_for_fences"]["ns"], verify_ns=verify,
                            including_verification_cpu_interval_ms=intervals[f + 1], guard_bytes=guards,
                            verified_payload_bytes=PAYLOAD, peak_ring_offset_bytes=row["high_water_bytes"]))
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--adapter", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--asset-dir", type=Path, default=native.ROOT / "EngineTest/assets")
    parser.add_argument("--shader-root", type=Path, default=native.ROOT)
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--shared-linear", action="store_true", help="P1 texture profile, required on the 6 GB runner")
    args = parser.parse_args(argv)
    for key, value in vars(args).items():
        if isinstance(value, Path):
            setattr(args, key, value.resolve())
    if args.out.exists() or args.timeout <= 0:
        parser.error("a new output directory and positive timeout are required")
    args.out.mkdir(parents=True)
    args.rebuild_sdf = False
    report = dict(status="failed", phase="P0", scope="artificial_scene_payload_replay", runs={},
                  natural_streaming=False, p2_signed_off=False, gpu_throughput=None, image_quality=None,
                  startup_timing_comparable=False, adapter=args.adapter, os=platform.platform(),
                  command=[sys.executable, str(Path(__file__).resolve()), *(sys.argv[1:] if argv is None else argv)])
    try:
        require("GTX 1060" not in args.adapter.upper() or args.shared_linear, "use --shared-linear on the 6 GB runner")
        report.update(sha=native.git("rev-parse", "HEAD"), dirty=bool(native.git("status", "--porcelain")))
        with tempfile.TemporaryDirectory(dir=args.out) as tmp:
            scratch = Path(tmp)
            settings = audit.prepare(args, scratch, report)
            cache = scratch / "seed.cache"
            settings.update(SPONZA_CAM_SCRIPT="1", SPONZA_MAX_FRAMES=str(TOTAL), PRIMAL_SDF_CACHE_PATH=str(cache))
            for mode in ("normal", "overflow"):
                shutil.copyfile(args.asset_dir / "Sponza_global_sdf.v3.cache", cache)
                expected = report["assets"]["Sponza_global_sdf.v3.cache"]
                require(native.digest(cache) == expected, "wrong initial cache")
                audit.launch(args, report, mode, args.binary, args.shader_root,
                             dict(settings, PRIMAL_VK_UPLOAD_BURST=mode), "hit", replay=receipts)
                require(native.digest(cache) == expected, "cache changed")
                native.write_json(args.out / "report.json", report)
            require(json.loads((args.out / "shader-inputs.json").read_text()) ==
                    native.shader_inputs(args.shader_root, "vulkan"), "shader inventory changed")
        require(report["sha"] == native.git("rev-parse", "HEAD"), "checkout changed")
        report["status"] = "observed"
    except (ValueError, TypeError, KeyError, AttributeError, OSError, subprocess.SubprocessError) as error:
        report["reason"] = str(error)
        print(error, file=sys.stderr)
    native.write_json(args.out / "report.json", report)
    return int(report["status"] != "observed")


if __name__ == "__main__":
    raise SystemExit(main())
