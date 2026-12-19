"""P4.0 native Vulkan full traversal vs WLG1. Run from the implementation tree.

Generate seeds with wlg1_cpu.py --fixtures. Example for the two-room fixture:
  python3 Testing/DynamicGI/p4_baseline.py SCENE OUT --binary VK_SPONZA --seed SEED \
      --case 256-sparse-moving-single
Use --matrix --screen 8 for a short integrity/timeout sweep of all 52 cases.
Use --targets for the preselected sparse trajectory IDs in p4_targets.json.
After the paired screen, --wlg1-aa measures just the P4.1 admission metric.
Without --screen each case runs independent A/A windows per path and a separate
pass profile. GPU UID and linear captures are separate (p4_quality.py).
"""

import argparse
from collections import Counter
import functools
import hashlib
import itertools
import json
from pathlib import Path
import re
import math
import struct
import subprocess

if __package__:
    from . import bench_bounce as bench, p4_trajectory, wlg1_cpu
else:
    import bench_bounce as bench
    import p4_trajectory
    import wlg1_cpu


CASES = {"-".join(map(str, key)): key for key in itertools.product(
    wlg1_cpu.COUNTS, ("sparse", "dense"), ("static", "moving"), ("single", "multi"))
    if key[0] != 1 or key[3] == "single"}
TIMERS = ("pack", "compare", "digest", "table", "lookup", "build", "upload")


def receipt(line):
    fields = dict(re.findall(r"(\w+)=(\S+)", line))
    row = {key[3:]: int(value) for key, value in fields.items()
           if key.startswith("wl_") and key != "wl_path"}
    row.update(frame=int(fields["frame"]), path=fields["wl_path"], host_slot=int(fields["slot"]),
               camera=fields["camera_pose"],
               submitted=int(fields["submitted"]), fence_ms=float(fields["fence_ms"]))
    return row


@functools.cache
def reciprocal_hash(fixture):
    # The strict CPU seed divides by float(4*pi). Release -ffast-math may
    # instead multiply by its rounded reciprocal. Reproduce just this change
    # for the point-light fixtures, retaining the original 112-byte layout.
    def f32(x):
        return struct.unpack("<f", struct.pack("<f", x))[0]
    inverse = f32(1 / f32(4 * math.pi))
    h = 0xcbf29ce484222325
    for line in fixture.read_text().splitlines()[1:]:
        uid, kind, x, y, z, dx, dy, dz, r, g, b, flux, radius, inner, outer, shadow = map(float, line.split())
        record = struct.pack("<16f4I32x", x, y, z, radius, r, g, b, f32(flux) * inverse,
                             dx, dy, dz, outer, inner, .005, 0, 0, int(uid), int(kind), int(shadow), 1)
        for byte in record:
            h = ((h ^ byte) * 0x100000001b3) & 0xffffffffffffffff
    return h


def validate(rows, case, path, pages, capacity, start, stop):
    count = CASES[case["id"]][0]
    for index, row in enumerate(rows, start):
        f = row["frame"]
        if f != index or f >= stop:
            raise ValueError(f"expected source frame {index}, got {f}")
        expected = case["record_fnv64"][f]
        if str(row["records"]) != expected and row["records"] != reciprocal_hash(
                Path(case["lights"]).with_name(expected + ".txt")):
            raise ValueError(f"wrong packed snapshot at frame {f}")
        if (row["input"] != count or row["packed"] != count or row["table_bytes"] != 16 + count * 112
                or str(row["ids"]) != case["id_fnv64"]
                or row["shadows"] != case["shadow_flags"] or row["budget"] != pages):
            raise ValueError(f"wrong lights, upload length or shadow budget at frame {f}")
        if not row["submitted"] or row["slot"] != row["host_slot"] or not row["geometry"]:
            raise ValueError(f"unsubmitted or incomplete world-light binding at frame {f}")
        if row["path"] != path or row["sun_only"] or (path == "wlg1" and row["capacity"] != capacity):
            raise ValueError(f"requested {path}, bound {row['path']} at frame {f}")
    if len(rows) != stop - start:
        raise ValueError(f"incomplete host receipts, got {len(rows)} frames")


def host_stats(rows):
    def ms(name):
        return bench.distribution([row[name + "_ns"] / 1e6 for row in rows])
    cpu = {name: ms(name) for name in TIMERS}
    cpu["build_plus_upload"] = bench.distribution([(r["build_ns"] + r["upload_ns"]) / 1e6 for r in rows])
    return dict(samples=len(rows), cpu_ms=cpu, frame_fence_ms=bench.distribution([r["fence_ms"] for r in rows]),
                rebuilds=sum(r["rebuilt"] for r in rows),
                upload_frames=sum(r["written"] > 0 for r in rows),
                grid_upload_bytes=sum(r["written"] for r in rows),
                main_upload_bytes=sum(r["table_bytes"] for r in rows),
                peak_requested_grid_bytes=max(r["reserved"] for r in rows),
                overflow_cells_max=max(r["overflow"] for r in rows),
                pages_allocated=sum(r["pages"] for r in rows), pages_redrawn=sum(r["dirty"] for r in rows),
                pages_reused=sum(r["pages"] - r["dirty"] for r in rows),
                atlas_lights_per_frame=Counter(r["projected"] for r in rows))


def observe(directory, case, path, pages, capacity, screen=False):
    run = json.loads((directory / "run.json").read_text())
    metrics = json.loads((directory / "metrics.json").read_text())
    log = (directory / "render.log").read_text(errors="replace")
    lines = log.splitlines()
    rows = [receipt(line) for line in lines if "[FRAME_TIMING]" in line]
    if run["trajectory_sha256"] != case["trajectory_sha256"] or "[WorldLightFixture] trajectory frames=" not in log:
        raise ValueError("missing or different light trajectory")
    start, stop = (0, len(case["record_fnv64"])) if screen else (120, 720)
    measured = [row for row in rows if start <= row["frame"] < stop]
    validate(measured, case, path, pages, capacity, start, stop)
    if not screen and (not metrics["valid_frame_window"] or metrics["expected"] != 600):
        raise ValueError("incomplete source frames or rejected GPU timestamps (see metrics.json)")
    if not screen and metrics["profile"] == "passes":
        for name in ("LumenSurfaceCache", "DeferredLighting"):
            if metrics["gpu_ms"].get(name, {}).get("samples") != 600:
                raise ValueError(f"incomplete {name} profile")
        raster = {int(f) for f in re.findall(
            r"\[VK_PASS_TIMESTAMP_AUDIT\] source_frame=(\d+) .*?pass=WorldLightShadowRaster .*?status=accepted", log)}
        if any(r["dirty"] and r["frame"] not in raster for r in measured):
            raise ValueError("missing timestamp for shadow redraw")
    if not screen and "[P1] validation=0 timing=1" not in log:
        raise ValueError("performance mode was not active")
    with (directory / "lights.jsonl").open("w") as stream:
        for row in rows:
            print(json.dumps(row), file=stream)
    adapter = re.search(r"Picked physical device: (.+)", log)
    driver = re.search(r"\[VulkanDevice\] Driver: (.+)", log)
    key = {k: run[k] for k in ("binary_sha256", "vulkan_shader_manifest_sha256", "model_sha256",
                               "sdf_sha256", "trajectory_sha256")}
    work = [(r["records"], r["shadows"], r["pages"], r["projected"], r["dirty"],
             r["camera"], r["near_updates"], r["far_updates"], r["sc_budget"]) for r in measured]
    key.update(adapter=adapter[1] if adapter else None, driver=driver[1] if driver else None,
               workload_sha256=hashlib.sha256(json.dumps(work).encode()).hexdigest())
    result = dict(status="screened" if screen else "observed", path=path, identity=key,
                  host=host_stats(measured), other_processes=run["hardware_window"]["overlapping_engine_processes"])
    if screen:
        return result
    result["gpu_ms"] = metrics["gpu_ms"]
    result["frame_cpu_ms"] = metrics["host_ms"]["render_cpu_ms"]
    result["probe_updates"] = Counter(f'{r["near_updates"]}/{r["far_updates"]}' for r in measured)
    result["sc_page_budget"] = Counter(r["sc_budget"] for r in measured)
    display = metrics["physical_display"]
    result["present_ms"] = display["interval_ms"]
    result["present_status"] = ("observed" if display["valid"] else "unsupported" if
                                "extension_supported=false" in log else "invalid_sample")
    result["phases"] = {}
    for phase, (a, b) in case["phases"].items():
        if phase in ("warmup", "drain"):
            continue
        part = bench.read_measurements(lines, metrics["frames"], ["FrameCommandBuffer"], a, b)
        result["phases"][phase] = dict(host=host_stats(measured[a-start:b-start]), gpu_ms=part["gpu_ms"]["FrameCommandBuffer"])
    return result


def aa(windows):
    spreads = {}
    for path in ("wlg1", "full"):
        if f"{path}-1" not in windows:
            continue
        a, b = (windows[f"{path}-{n}"] for n in (1, 2))
        def samples(w):
            return {"build_plus_upload": w["host"]["cpu_ms"]["build_plus_upload"]["p95"],
                    "frame_gpu": w["gpu_ms"]["FrameCommandBuffer"]["p95"],
                    "frame_cpu": w["frame_cpu_ms"]["p95"],
                    "present": w["present_ms"]["p95"] if w["present_ms"] else None}
        first, second = samples(a), samples(b)
        spreads[path] = {k: abs(v-second[k]) if None not in (v, second[k]) else None for k, v in first.items()}
    return spreads


def progress(log):
    # A submitted frame can still be in flight when a stress run times out.
    slots = {}
    last_submitted = completed = None
    for frame, slot, fence, submitted in re.findall(
            r"\[FRAME_TIMING\] frame=(\d+) slot=(\d+) .*?fence_valid=(\d) .*?submitted=(\d)", log):
        if fence == "1" and slot in slots:
            completed = slots[slot]
        if submitted == "1":
            slots[slot] = last_submitted = int(frame)
    return dict(last_submitted_frame=last_submitted, last_slot_completion_observed=completed)


def run_case(args, key):
    folder = args.output / key
    case = p4_trajectory.prepare_case(args.seed, CASES[key], folder, args.screen or 728)
    pages = args.shadow_pages if args.shadow_pages is not None else (16 if key.endswith("multi") else 6)
    (folder / "trajectory.json").write_text(json.dumps(case, indent=2) + "\n")
    names = ("wlg1", "full") if args.screen else ("wlg1-1", "wlg1-2")
    if not args.screen and not args.wlg1_aa:
        names += ("full-1", "full-2", "wlg1-passes", "full-passes")
    windows = {}
    report = dict(id=key, pages=pages, capacity=args.cell_capacity, windows=windows, status="invalid_sample")
    target = args.freeze["targets"].get(key)
    if target:
        report["frozen_input_match"] = (case["trajectory_sha256"] == target["trajectory_sha256"]
                                        and case["seed_sha256"] == args.freeze["seed_sha256"]
                                        and pages == target["shadow_pages"]
                                        and args.cell_capacity == args.freeze["cell_capacity"])
    if args.wlg1_aa and not report.get("frozen_input_match"):
        raise ValueError("admission measurements require the frozen target and budget")
    for name in names:
        path = name.split("-")[0]
        command = ["--binary", str(args.binary), "--scene", str(args.scene),
                   "--lights", case["lights"], "--light-trajectory", case["trajectory"],
                   "--mode", "256", "--spacing", "64", "--fixed-gi-scale", "1",
                   "--profile", "passes" if name.endswith("passes") else "frame",
                   "--light-grid", "on" if path == "wlg1" else "off", "--shadow-pages", str(pages),
                   "--cell-capacity", str(args.cell_capacity), "--trajectory-timeout", str(args.timeout),
                   "--frames", str(len(case["record_fnv64"]))]
        if not args.screen:
            command.append("--present-timing")
        try:
            for attempt in range(1, args.present_attempts + 1):
                directory = folder / (name if attempt == 1 else f"{name}-try{attempt}")
                bench.main([str(directory), *command])
                item = observe(directory, case, path, pages, args.cell_capacity, bool(args.screen))
                item["directory"] = directory.name
                if windows and next(iter(windows.values()))["identity"] != item["identity"]:
                    raise ValueError("mismatched device, assets, program or shadow workload across processes")
                # Retry only a missing physical sample, never a slow interval.
                if item.get("present_status") != "invalid_sample" or attempt == args.present_attempts:
                    break
                report.setdefault("incomplete_present", []).append(item)
            windows[name] = item
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
            log = directory / "render.log"
            observed = progress(log.read_text(errors="replace")) if log.exists() else {}
            windows[name] = dict(status="invalid_sample", reason=str(exc), **observed)
            break
        print(key, directory.name, item["status"], item.get("present_status", ""), flush=True)
    else:
        report["status"] = "screened" if args.screen else "observed"
        if not args.screen:
            report["aa_p95_spread_ms"] = aa(windows)
            if any(w["present_status"] == "invalid_sample" for w in windows.values()):
                report["status"] = "invalid_sample"
    (folder / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    return report["status"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("scene", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--binary", type=Path, required=True)
    p.add_argument("--seed", type=Path, required=True)
    choice = p.add_mutually_exclusive_group(required=True)
    choice.add_argument("--case", choices=CASES, nargs="+", metavar="COUNT-LAYOUT-MOTION-SHADOW")
    choice.add_argument("--matrix", action="store_true")
    choice.add_argument("--targets", action="store_true", help="preselected 4A light trajectories")
    p.add_argument("--screen", type=int, metavar="FRAMES", help="short integrity runs, no timing verdict")
    p.add_argument("--wlg1-aa", action="store_true", help="two WLG1 timing processes per frozen target only")
    p.add_argument("--present-attempts", type=int, default=1, help="whole-window attempts on missing display samples")
    p.add_argument("--timeout", type=int, default=240, help="seconds per renderer process")
    p.add_argument("--cell-capacity", type=int, default=32, choices=range(1,257), metavar="1..256")
    p.add_argument("--shadow-pages", type=int, choices=(0,6,16), help="defaults to 6 for single, 16 for multi")
    args = p.parse_args()
    if args.wlg1_aa and (args.screen or args.matrix):
        p.error("--wlg1-aa requires --targets or frozen --case IDs without --screen")
    if args.present_attempts < 1:
        p.error("--present-attempts must be positive")
    if (args.screen is not None and not 1 <= args.screen < 728) or args.timeout < 1:
        p.error("screen length must be 1..727 and timeout positive")
    args.output.mkdir(parents=True)
    freeze = bench.ROOT / "Tools/RenderBaseline/fixtures/p4_targets.json"
    args.freeze = json.loads(freeze.read_text())
    keys = list(CASES) if args.matrix else list(args.freeze["targets"]) if args.targets else args.case
    status = {}
    git = ["git", "-C", str(bench.ROOT)]
    report = dict(sha=subprocess.check_output(git + ["rev-parse", "HEAD"], text=True).strip(),
                  cases=keys, results=status, screen_frames=args.screen, performance_signed_off=False,
                  targets_sha256=bench.digest(freeze),
                  scene=str(args.scene.resolve()), wlg1_aa=args.wlg1_aa, present_attempts=args.present_attempts,
                  scope="Vulkan host bindings and timings. Run p4_quality.py separately for GPU UID probes.")
    changed = subprocess.check_output(git + ["ls-files", "--modified", "--others", "--exclude-standard", "--",
                                            "Engine", "EngineTest", "Testing/DynamicGI"], text=True).splitlines()
    report["source_changes"] = {f: bench.digest(bench.ROOT / f) for f in changed if (bench.ROOT / f).is_file()}
    index = args.output / "summary.json"
    index.write_text(json.dumps(report, indent=2) + "\n")
    for key in keys:
        status[key] = run_case(args, key)
        index.write_text(json.dumps(report, indent=2) + "\n")
    if "invalid_sample" in status.values():
        raise SystemExit("Some windows are invalid. See each case's report.json.")


if __name__ == "__main__":
    main()
