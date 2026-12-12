"""P0 pressure inputs from one frozen P1 A window, no GPU or allocations.

Reuse the recorded intervals twice, through the locked and the unlocked
GIAdaptiveGovernor. Each injected memory curve shares exactly those outputs:
the existing governor has no memory input. The raw heap observations are
preserved separately and never interpolated into a simulated measurement.
"""
from __future__ import annotations

import argparse
from decimal import Decimal
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess

FIRST, STOP = 120, 720
COUNT = STOP - FIRST
MIB = 1 << 20
CURVES = ("gradual", "sudden", "oscillating", "recovery", "unsatisfiable", "no_budget")
# Offline test inputs, not the platform's current or recommended memory limits.
HIGH, LOW = 85, 70
DWELL, RECOVER = 120, 300


def require(ok, why):
    if not ok:
        raise ValueError(why)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_capture(path):
    root = path.parent
    report = json.loads((root / "report.json").read_text())
    run = json.loads((path / "run.json").read_text())
    metrics = json.loads((path / "metrics.json").read_text())
    matches = [w for w in report["windows"] if w.get("capture") == path.name]
    require(len(matches) == 1 and matches[0]["status"] == "measured" and matches[0]["case"] == "A"
            and report["worktree_dirty"] is False and run["mode"] == "256"
            and run["returncode"] == 0 and run["hardware_window"]["overlapping_engine_processes"] == []
            and metrics["valid_frame_window"] is True and metrics["physical_display"]["valid"] is True
            and metrics["expected"] == COUNT and metrics["near_far_updates"] == {"(220, 0)": COUNT},
            "expected one eligible measured A window (V5, 600 frames)")
    for key in ("binary_sha256", "model_sha256", "lights_sha256", "vulkan_shader_manifest_sha256"):
        require(re.fullmatch(r"[0-9a-f]{64}", run[key]) and run[key] == report[key], f"mismatched {key}")
    env = run["environment"]
    require(all(env.get(k) == v for k, v in dict(PRIMAL_P1_SC="0", PRIMAL_P1_NANITE="0",
            PRIMAL_GI_FIXED_SCALE="0.25", PRIMAL_VK_MEM_BUDGET_DIAG="1", PRIMAL_SC_BUDGET="8").items()),
            "expected frozen A environment")
    log = (path / "render.log").read_text(errors="replace")
    times = [(int(f), int(Decimal(t) * 1000000)) for f, t in re.findall(
        r"\[FRAME_TIMING\] frame=(\d+) [^\n]*?\binterval_ms=([0-9.]+) ", log)]
    require([f for f, _ in times] == list(range(723)) and all(0 < ns <= 60_000_000_000 for _, ns in times[1:]),
            "incomplete or invalid host interval stream")
    rows = []
    for h, used, budget, frame in re.findall(
            r"\[VK-MEMBUDGET\] periodic membudget heap=(\d+) used=([0-9.]+)MB budget=([0-9.]+)MB "
            r"\(device-local\) frame=(\d+)", log):
        if FIRST <= int(frame) < STOP:
            rows.append(dict(heap=int(h), frame=int(frame), used_mib=float(used), budget_mib=float(budget)))
    require([r["frame"] for r in rows] == list(range(FIRST, STOP, 30)) and
            len({r["heap"] for r in rows}) == 1 and all(
                math.isfinite(r[k]) and r[k] > 0 for r in rows for k in ("used_mib", "budget_mib")),
            "expected exactly one local heap sampled every 30 frames")
    observations = metrics["device_local_heap_observations"]
    peak = max(rows, key=lambda r: r["used_mib"])
    require(observations == {str(peak["heap"]): dict(samples=len(rows),
            max_used={k: v for k, v in peak.items() if k != "heap"})}, "heap summary mismatch")
    source = dict(sha=report["sha"], capture=path.name, scene=report["scene"], trajectory=report["trajectory"],
                  binary_sha256=run["binary_sha256"], heap_samples=rows,
                  heap_resolution_mib=0.1, files={p.name: digest(p) for p in
                  [path / "run.json", path / "metrics.json", path / "render.log"]})
    return source, [ns for _, ns in times[FIRST:STOP]], math.ceil(peak["used_mib"]) * MIB


def governor(binary, ns, lock, pages):
    env = os.environ.copy()
    env.pop("PRIMAL_GI_FIXED_SCALE", None)
    if lock:
        env["PRIMAL_GI_FIXED_SCALE"] = "0.25"
    payload = f"{len(ns)} 882 {pages}\n" + "\n".join(map(str, ns)) + "\n"
    result = subprocess.run([str(binary), "--replay-intervals"], input=payload, env=env, check=True,
                            timeout=15, capture_output=True, text=True)
    outputs = []
    for line in result.stdout.splitlines():
        frame, factor, near, cap = line.split()
        scale, probes, page_count = float(factor), int(near), int(cap)
        require(int(frame) == len(outputs) and scale in (1, .5, .25) and (not lock or scale == .25)
                and probes == int(882 * scale) and page_count == max(1, int(pages * scale)),
                "invalid production governor output")
        outputs.append(dict(scale=scale, near_cap=probes, page_cap=page_count,
                            page_cap_with_ceiling=min(8, page_count)))
    require(len(outputs) == len(ns), "missing governor samples")
    return outputs


def budget_at(case, i, use):
    high = use * 3 // 2
    tight = use * 9 // 10
    if case == "no_budget":
        return None
    if i < 60:
        return high
    if case == "gradual":
        return high - (high - tight) * min(i - 60, 240) // 240
    if case == "sudden":
        return tight
    if case == "oscillating":
        return use * 100 // (84 if ((i-60)//30) % 2 else 86)
    if case == "recovery":
        return tight if i < 240 else high
    if case == "unsatisfiable":
        return use // 2
    raise ValueError(case)


def replay(case, use, intervals):
    require(case in CURVES and len(intervals) == COUNT and use >= MIB, "invalid replay input")
    rows, above, below = [], 0, 0
    first = recovered = None
    for i, ns in enumerate(intervals):
        budget = budget_at(case, i, use)
        gap = excess = None
        if budget is not None:
            gap = max(0, use - budget)
            excess = max(0, use - budget * HIGH // 100)
            above = above + 1 if 100 * use > HIGH * budget else 0
            below = below + 1 if 100 * use < LOW * budget else 0
            if first is None and above >= DWELL:
                first = i
            if first is not None and recovered is None and below >= RECOVER:
                recovered = i
        rows.append(dict(frame=i, interval_ns=ns, simulated_budget_bytes=budget, fixed_usage_bytes=use,
                         over_budget_bytes=gap, excess_above_85pct_bytes=excess))
    unknown = case == "no_budget"
    summary = dict(first_high_dwell_end=first, first_low_dwell_end_after_high=recovered,
                   max_gap_bytes=None if unknown else max(r["over_budget_bytes"] for r in rows),
                   max_excess_bytes=None if unknown else max(r["excess_above_85pct_bytes"] for r in rows),
                   last_gap_bytes=rows[-1]["over_budget_bytes"], memory_actions=0,
                   simulated_released_bytes=0, actual_driver_release_bytes=None,
                   outcome=("unavailable" if unknown else "no_high_dwell" if first is None else
                            "budget_recovered" if recovered is not None else "unresolved"))
    # A/B input classification only. No allocator is asked to release memory.
    assumed = use // 4
    margin = use // 100
    summary.update(hypothetical_capacity_bytes=assumed, margin_bytes=margin,
                   hypothetical_covers_peak_and_margin=None if unknown or first is None else
                   summary["max_excess_bytes"] + margin <= assumed)
    return summary, rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--capture", required=True, type=Path, help="eligible P1 A window, e.g. bench/aa-1")
    parser.add_argument("--binary", required=True, type=Path, help="UnitGIAdaptiveGovernor")
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--base-pages", type=int, default=256, help="test input before recorded ceiling, not observed work")
    args = parser.parse_args(argv)
    if not 0 < args.base_pages <= 2**24:
        parser.error("base page cap out of range")
    args.out.mkdir(parents=True, exist_ok=False)
    report = dict(phase="P0", target="P7", scope="cpu_only_injected_budget", status="failed",
                  p7_signed_off=False, curves={}, files={})
    try:
        source, ns, use = load_capture(args.capture.resolve())
        binary = args.binary.resolve(strict=True)
        report.update(source=source, governor_binary_sha256=digest(binary), frames=len(ns),
                      usage_policy="ceil of measured peak MiB, constant, simulated",
                      high_percent=HIGH, low_percent=LOW, high_frames=DWELL, low_frames=RECOVER,
                      page_input=args.base_pages, fixed_usage_bytes=use, source_frame_start=FIRST,
                      interval_p99_ns=sorted(ns)[math.ceil(.99*len(ns))-1],
                      limits="CPU caps only. No residency action, OS pressure, rendered quality or GPU recovery measured.")
        locked = governor(binary, ns, True, args.base_pages)
        adaptive = governor(binary, ns, False, args.base_pages)
        def save(name, rows):
            path = args.out / (name + ".jsonl")
            with path.open("x", encoding="utf8") as out:
                for row in rows:
                    out.write(json.dumps(row, separators=(",", ":"), allow_nan=False) + "\n")
            report["files"][path.name] = digest(path)
        save("host", (dict(frame=i, interval_ns=n, locked=locked[i], adaptive=adaptive[i])
                      for i, n in enumerate(ns)))
        for case in CURVES:
            report["curves"][case], rows = replay(case, use, ns)
            save(case, rows)
        report["status"] = "observed"
    except (ValueError, KeyError, TypeError, OSError, ArithmeticError, subprocess.SubprocessError) as exc:
        report["error"] = str(exc)
    (args.out / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    return int(report["status"] != "observed")


if __name__ == "__main__":
    raise SystemExit(main())
