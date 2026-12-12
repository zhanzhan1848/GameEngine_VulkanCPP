#!/usr/bin/env python3
"""Offline M4 Pro timing verification. No rendering, image verdict or P1 sign-off."""
from __future__ import annotations

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys
from types import SimpleNamespace

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Testing.DynamicGI import bench_bounce as bench
from Tools.RenderBaseline import run_p1_native as native


HASHES = ("binary_sha256", "model_sha256", "lights_sha256", "vulkan_shader_manifest_sha256")


def require(condition: bool, message: str):
    if not condition:
        raise ValueError(message)


def content(path: Path, receipts: dict):
    raw = path.read_bytes()
    receipts[path.name] = hashlib.sha256(raw).hexdigest()
    return raw.decode("utf-8", errors="replace")


def canonical(obj):
    # The collector serializes tuples as lists and heap indices as object keys.
    return json.dumps(json.loads(json.dumps(obj, allow_nan=False)), sort_keys=True)


def check_processes(hw, text):
    start, end = hw["start_unix"], hw["end_unix"]
    require(0 < start < end and math.isfinite(end), "invalid hardware interval")
    samples = [json.loads(line) for line in text.splitlines()]
    require(len(samples) >= 2, "missing process evidence")
    processes = set()
    last = start
    for stamp, others in samples:
        require(last <= stamp <= end and isinstance(others, list), "invalid hardware samples")
        processes.update(others)
        last = stamp
    require(sorted(processes) == hw["overlapping_engine_processes"], "inconsistent process samples")
    return start, end


def run_config(env, case, mode, moving):
    sc, nanite = native.CASES[case]
    keys = ("PRIMAL_TEST_ASSET_DIR", "PRIMAL_SHADER_ROOT", "PRIMAL_TEST_LIGHT_FILE", "PRIMAL_SDF_CACHE_PATH")
    paths = {k: env[k] for k in keys}
    require(all(isinstance(v, str) and v for v in paths.values()), "missing input path")
    expected = dict(native.V5_VULKAN, **paths, PRIMAL_FIXED_DT="0.016", SPGI_CAM_LOCK="1",
                    SPONZA_MAX_FRAMES="723", PRIMAL_TEST_MODEL="Sponza.model", RHI_TEST_PLATFORM="vulkan",
                    PRIMAL_P1_TIMING="1", PRIMAL_P1_SC=str(int(sc)), PRIMAL_P1_NANITE=str(int(nanite)))
    if moving:
        expected["SPONZA_CAM_SCRIPT"] = "1"
    if mode != "256":
        expected = bench.sun_settings(expected, mode)
    require(env == expected, "unexpected workload, camera or candidate")


def replay(root, entry, case, mode, moving, hashes, periods):
    sun = mode != "256"
    required = ["FrameCommandBuffer"] if sun else ["FrameCommandBuffer", "WorldBounceReference"]
    args = SimpleNamespace(mode=mode, frames=723, moving_camera=moving, p1_case=case,
                           shadow_motion_door=None, shadow_motion_lights=None, workload_audit=True,
                           memory_budget=True, present_timing=True, profile="frame" if sun else "passes")
    attempts = entry.get("discarded", []) + [entry]
    records = []
    for number, attempt in enumerate(attempts, 1):
        folder = entry["folder"] + ("" if number == 1 else f"-try{number}")
        require(attempt["capture"] == folder, "missing, reused or misordered attempt")
        directory = root / folder
        files = {}
        run = json.loads(content(directory / "run.json", files))
        require(type(run["returncode"]) is int and run["returncode"] == 0 and run["mode"] == mode and
                all(run[k] == hashes[k] for k in HASHES), "renderer or fingerprint mismatch")
        env = run["environment"]
        run_config(env, case, mode, moving)
        interval = check_processes(run["hardware_window"], content(directory / "gpu-processes.jsonl", files))
        require(not periods or periods[-1][1] <= interval[0], "hardware windows reused or out of order")
        periods.append(interval)
        log = content(directory / "render.log", files)
        decoded = bench.window_metrics(args, log, required)
        require(canonical(decoded) == canonical(json.loads(content(directory / "metrics.json", files))),
                "metrics differ from raw log")
        policy = bench.sun_policy(log, env) if sun else None
        records.append(dict(folder=folder, files=files, start=interval[0], end=interval[1]))
        try:
            device, p95 = bench.p1_window(log, env, run, decoded, policy)
        except bench.IneligibleTimingWindow as exc:
            require(number < len(attempts) and attempt["reason"] == str(exc), "unexplained invalid window")
            records[-1]["discarded"] = str(exc)
            continue
        require(number == len(attempts), "a valid window was discarded")
        samples = dict(cpu=decoded["host_ms"]["render_cpu_ms"], gpu=decoded["gpu_ms"]["FrameCommandBuffer"],
                       bounce=decoded["gpu_ms"].get("WorldBounceReference"),
                       present=decoded["physical_display"].get("interval_ms"))
        require(entry["p95_ms"] == p95 and entry["p99_ms"] == {k: samples[k]["p99"] for k in p95}
                and entry["sample_counts"] == {k: 600 for k in p95}
                and entry["near_far_updates"] == decoded["near_far_updates"], "summary differs from raw window")
        if sun:
            require(entry["policy"] == policy and entry["display_status"] ==
                    ("measured" if "present" in p95 else "unavailable"), "sun policy or presentation mismatch")
        else:
            require(entry["over_33_33_ms"] == [k for k in ("cpu", "gpu", "present") if p95[k] > 33.33],
                    "incorrect V5 budget decision")
        return records, device
    raise ValueError("no usable measurement")


def verify_series(root, sha, kind, policy="all"):
    receipts = {}
    report = json.loads(content(root / "report.json", receipts))
    sun, moving = kind == "sun", kind == "moving"
    plan = bench.sun_plan(policy) if sun else bench.p1_plan("all")
    windows = report["windows"]
    require(report["sha"] == sha and report["worktree_dirty"] is False and report["phase"] == "P1"
            and report["trajectory"] == ("moving" if moving else "static") and
            report["plan"] == list(map(list, plan)) and len(windows) == len(plan), "wrong revision or trajectory")
    identity = {k: report[k] for k in (*HASHES, "sdf_sha256")}
    require(all(re.fullmatch("[0-9a-f]{64}", x) for x in identity.values()), "invalid asset or binary hash")
    scene = report["scene"]
    require(scene["adapter"] == "Apple M4 Pro" and "MoltenVK" in scene["driver"], "unexpected adapter")
    records, periods = [], []
    for window, (folder, case, *mode) in zip(windows, plan):
        require(window["folder"] == folder and window["case"] == case and window["status"] == "measured" and
                (not sun or window["mode"] == mode[0]), "unexpected ABBA series")
        files, observed = replay(root, window, case, mode[0] if sun else "256", moving, identity, periods)
        require(observed == scene, "device, driver or scene changed")
        records.extend(files)
    comparison = bench.sun_comparisons(windows) if sun else bench.p1_comparisons(windows)
    require(canonical(comparison) == canonical(report["comparisons"]), "round comparison mismatch")
    identity.update(adapter=scene["adapter"], driver=scene["driver"])
    if sun:
        gates = [v["gate"] for v in comparison.values()]
        expected = "failed" if "regression" in gates else "needs_retest" if "needs_retest" in gates else "measured"
        require(report["status"] == expected, "incorrect single-sun gate")
    else:
        within = all(not w["over_33_33_ms"] for w in windows)
        require(report["status"] == "measured" and report["within_budget"] is within, "incorrect V5 budget")
        expected = "measured" if within else "failed"
    return dict(path=str(root), receipts=receipts, status=expected, identity=identity, scene=scene, evidence=records,
                windows=len(windows), rounds=comparison, start=periods[0][0], end=periods[-1][1],
                max_p95_ms={key: max(w["p95_ms"][key] for w in windows)
                            for key in ("cpu", "gpu", "present") if all(key in w["p95_ms"] for w in windows)})


def decision(series):
    control = series["sun"]
    for row in series.values():
        require(row["identity"] == control["identity"], "different revision inputs or devices")
    order = sorted((row["start"], row["end"]) for row in series.values())
    require(all(b[0] >= a[1] for a, b in zip(order, order[1:])), "series overlapped")
    gates = {k: v["gate"] for k, v in control["rounds"].items()}
    for case in series.keys() - {"static", "moving", "sun"}:
        retry = series[case]
        require(gates.get(case) == "needs_retest" and retry["start"] >= control["end"]
                and retry["scene"] == control["scene"] and set(retry["rounds"]) == {case},
                "unnecessary, mismatched or premature repeat")
        gates[case] = retry["rounds"][case]["gate"]
    if any(series[name]["status"] != "measured" for name in ("static", "moving")) or "regression" in gates.values():
        return "failed", gates
    return ("needs_retest" if "needs_retest" in gates.values() else "within_limits"), gates


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("static", "moving", "sun", "out"):
        p.add_argument("--"+name, required=True, type=Path)
    p.add_argument("--sha", required=True)
    p.add_argument("--repeat", nargs=2, metavar=("POLICY", "FOLDER"), action="append", default=[])
    args = p.parse_args()
    report = dict(sha=args.sha, status="failed", p1_signed_off=False, series={})
    try:
        require(re.fullmatch("[0-9a-f]{40}", args.sha), "invalid revision")
        for kind in ("static", "moving", "sun"):
            report["series"][kind] = verify_series(getattr(args, kind), args.sha, kind)
        for case, root in args.repeat:
            require(case in native.CASES and case not in report["series"], "duplicate or unknown repeat")
            report["series"][case] = verify_series(Path(root), args.sha, "sun", case)
        report["status"], report["sun_gates"] = decision(report["series"])
    except (OSError, KeyError, TypeError, ValueError, IndexError) as exc:
        report["reason"] = str(exc)
    with args.out.open("x", encoding="utf-8") as output:
        json.dump(report, output, indent=2, allow_nan=False)
        output.write("\n")
    print(report["status"], report.get("reason", report.get("sun_gates")))
    return int(report["status"] != "within_limits")


if __name__ == "__main__":
    sys.exit(main())
