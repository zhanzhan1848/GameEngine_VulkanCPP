#!/usr/bin/env python3
"""Compare real Player physics/fluid states at three requested render cadences."""

import argparse
from collections import Counter
import csv
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys
import time


ROOT = Path(__file__).resolve().parents[2]
HZ = (30, 60, 120)
DEFAULT_STEPS = 240
EXPECTED_COUNTS = {"float": 1, "pour": 27, "smoke": 15}
XYZV = ("x", "y", "z", "vx", "vy", "vz")


def validate(condition, message):
    if not condition:
        raise ValueError(message)


def save(path, data):
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")


def run_player(player, fixture, source, solver, hz, directory, backend, offscreen, steps):
    directory.mkdir()
    cmd = [str(player), "--fluid-case", str(fixture), "--width", "128", "--height", "72",
           "--render-hz", str(hz), "--logic-steps", str(steps),
           "--clock-trace", str(directory / "clock.csv"),
           "--fluid-trace", str(directory / "fluid.csv")]
    if backend:
        cmd.extend(["--backend", backend])
    if offscreen:
        cmd.append("--offscreen")
    meta = {"command": cmd, "exit_code": None, "timed_out": False, "solver": solver,
            "backend": backend or "default", "offscreen": offscreen, "logic_steps": steps,
            "source_fixture": str(source.relative_to(ROOT)),
            "source_fixture_sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
            "fixture_sha256": hashlib.sha256(fixture.read_bytes()).hexdigest()}
    start = time.monotonic()
    with (directory / "player.log").open("wb") as log:
        try:
            meta["exit_code"] = subprocess.run(cmd, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                               timeout=max(120, 60 + steps / 15), check=False).returncode
        except subprocess.TimeoutExpired:
            meta["timed_out"] = True
    meta["wall_seconds_including_startup_and_shutdown"] = time.monotonic() - start
    save(directory / "run.json", meta)


def interval_summary(intervals):
    if not intervals:
        return {"frames": 0, "mean_hz": None}
    ordered = sorted(intervals)
    frames = len(ordered)
    return {"frames": frames, "mean_hz": frames * 1e9 / sum(ordered),
            "interval_ms": {f"p{p}": ordered[math.ceil(frames * p / 100) - 1] / 1e6
                            for p in (50, 95, 99, 100)}}


def clock_metrics(directory, hz, offscreen, steps):
    total_ns = steady_ns = steady_frames = last = dropped = blits = phase = 0
    batches = Counter()
    steady_intervals, after_first_second, final_second = [], [], []
    with (directory / "clock.csv").open(newline="") as source:
        for frame, row in enumerate(csv.DictReader(source), 1):
            elapsed, first, count, new_last, render, blit = (
                int(row[key]) for key in ("elapsed_ns", "first_step", "step_count",
                                          "last_step", "render_ok", "blit_ok"))
            validate(int(row["render_frame"]) == frame and elapsed > 0, f"bad frame {frame}")
            validate(0 <= count <= 5 and new_last == last + count and
                     first == (last + 1 if count else 0), f"logic range on frame {frame}")
            due, phase = divmod(phase + 60 * elapsed, 1_000_000_000)
            validate(count == min(due, 5, steps - last), f"wall/logic timing mismatch on frame {frame}")
            lost = max(0, due - 5)
            if "dropped_steps" in row:
                validate(int(row["dropped_steps"]) == lost, f"catch-up accounting on frame {frame}")
            validate(render == 1, f"render failed on frame {frame}")
            validate(blit == (-1 if offscreen else 1),
                     f"unexpected presentation result {blit} on frame {frame} (offscreen={offscreen})")
            blits += blit == 1
            if total_ns >= 1_000_000_000:
                steady_ns += elapsed
                steady_frames += 1
                steady_intervals.append(elapsed)
            # Classify an entire host interval by the committed logical step at its start.
            if last >= 60:
                after_first_second.append(elapsed)
            if last >= max(0, steps - 60):
                final_second.append(elapsed)
            total_ns += elapsed
            dropped += lost
            batches[count] += 1
            last = new_last
    frames = sum(batches.values())
    validate(last == steps, "incomplete clock trace")
    steady_hz = steady_frames * 1e9 / steady_ns if steady_ns else None
    return {"frames": frames, "logic_steps": last, "steps_per_frame_histogram": dict(batches),
            "dropped_wall_clock_steps": dropped, "window_blits": blits, "offscreen_frames": frames - blits,
            "mean_host_render_hz": frames * 1e9 / total_ns, "steady_frames": steady_frames,
            "steady_mean_host_render_hz": steady_hz,
            "steady_host_rate_within_5pct_of_target": steady_hz is not None and abs(steady_hz / hz - 1) <= 0.05,
            "host_intervals_after_first_wall_second": interval_summary(steady_intervals),
            "host_intervals_after_first_logic_second": interval_summary(after_first_second),
            "host_intervals_in_final_logic_second": interval_summary(final_second)}


def fluid_states(directory, case, steps):
    states = []
    with (directory / "fluid.csv").open(newline="") as source:
        for step, row in enumerate(csv.DictReader(source), 1):
            seconds = float(row["seconds"])
            count = int(row["count"])
            state_hash = int(row["state_hash"])
            values = tuple(float(row[k]) for k in XYZV)
            validate(int(row["step"]) == step and abs(seconds - step / 60) < 1e-6,
                     f"step/time mismatch at {step}")
            validate(count == EXPECTED_COUNTS[case] and 0 <= state_hash < 2**64 and
                     all(map(math.isfinite, values)), f"invalid state at step {step}")
            states.append((seconds, count, state_hash, values))
    validate(len(states) == steps, f"expected {steps} fluid samples, found {len(states)}")
    if steps > 1:
        validate(any(s[3][:3] != states[0][3][:3] for s in states)
                 and any(s[2] != states[0][2] for s in states), "fluid trajectory is stationary")
    return states


def compare(states_by_rate):
    reference = states_by_rate[60]
    max_seconds = max_position = max_velocity = 0.0
    mismatched = 0
    first = None
    for hz in (30, 120):
        for step, (actual, expected) in enumerate(zip(states_by_rate[hz], reference), 1):
            max_seconds = max(max_seconds, abs(actual[0] - expected[0]))
            diff = [abs(a - b) for a, b in zip(actual[3], expected[3])]
            max_position = max(max_position, *diff[:3])
            max_velocity = max(max_velocity, *diff[3:])
            if actual != expected:
                mismatched += 1
                if first is None:
                    first = {"hz": hz, "step": step, "actual": actual, "reference": expected}
    return {"reference_hz": 60, "step_pairs_compared": len(reference) * 2,
            "mismatched_step_pairs": mismatched, "first_mismatch": first,
            "max_sample_seconds_difference": max_seconds, "max_sample_position_difference_m": max_position,
            "max_sample_velocity_difference_m_s": max_velocity}


def log_values(log, marker):
    return [line.split(marker, 1)[1].strip() for line in log.splitlines() if marker in line]


def solver_evidence(log, solver):
    statuses = log_values(log, "[FluidSession] solver backend ")
    if solver == "gpu":
        # At configuration the session reports cpu until the first successful GPU dispatch.
        active = statuses[1:] if statuses[:1] == ["cpu"] else statuses
        validate(len(active) == 1 and active[0].startswith("gpu on ") and
                 len(active[0]) > len("gpu on "),
                 f"expected successful GPU dispatch on one device without fallback, observed {statuses}")
    elif statuses:
        validate(statuses == ["cpu"], f"expected CPU solver, observed {statuses}")
    return statuses


def backend_evidence(log, backend, offscreen, window_blits):
    active = [entry.split()[0] for entry in log_values(log, "[player] active RHI backend=") if entry]
    if backend != "default":
        validate(active == [backend], f"expected active RHI {backend}, observed {active}")
    evidence = {"active_backend": active[-1] if active else None}
    if evidence["active_backend"] == "vulkan":
        devices = log_values(log, "[VulkanDevice] Picked physical device: ")
        validate(any(devices), "Vulkan physical device selection missing from Player log")
        evidence["physical_devices"] = devices
        evidence["drivers"] = log_values(log, "[VulkanDevice] Driver: ")
        if not offscreen:
            counters = log_values(log, "[PlayerVulkanSurface] vkQueuePresentKHR successful=")
            validate(len(counters) == 1, f"expected one final Vulkan presentation counter, observed {counters}")
            presentations = int(counters[0])
            validate(presentations == window_blits,
                     f"vkQueuePresentKHR succeeded {presentations} times, clock trace recorded {window_blits} blits")
            evidence["vk_queue_present_successes"] = presentations
    return evidence


def verify_case(player, output, case, solver, backend, offscreen, steps):
    states, runs = {}, {}
    source = ROOT / "Testing/Fluid/cases" / f"{case}.fluid"
    fixture = source
    if solver == "gpu":
        fixture = output / f"{case}-gpu.fluid"
        if player:
            config = json.loads(source.read_text())
            config["solverBackend"] = "gpu"
            save(fixture, config)
    for hz in HZ:
        directory = output / f"{case}-{hz}hz"
        if player:
            print(f"Running {case} at requested {hz} Hz", flush=True)
            run_player(player, fixture, source, solver, hz, directory, backend, offscreen, steps)
        try:
            meta = json.loads((directory / "run.json").read_text())
            validate(meta["exit_code"] == 0 and not meta["timed_out"], "Player failed or timed out")
            validate(meta.get("solver", "cpu") == solver, "evidence was recorded for a different solver")
            if "logic_steps" in meta:
                validate(meta["logic_steps"] == steps, "evidence was recorded for a different logical duration")
            recorded_backend = meta.get("backend", "default")
            if backend and "backend" in meta:
                validate(recorded_backend == backend, "evidence was recorded for a different RHI")
            if "offscreen" in meta:
                validate(meta["offscreen"] == offscreen, "evidence was recorded for a different presentation mode")
            if solver == "gpu":
                validate(meta["fixture_sha256"] == hashlib.sha256(fixture.read_bytes()).hexdigest(),
                         "saved GPU fixture hash differs from execution receipt")
            log = (directory / "player.log").read_text(errors="replace")
            validate("[player] clean exit" in log and "[RHIAllocator] LEAK:" not in log,
                     "Player shutdown did not complete cleanly")
            runs[hz] = clock_metrics(directory, hz, offscreen, steps)
            runs[hz]["rhi_evidence"] = backend_evidence(log, backend or recorded_backend, offscreen,
                                                       runs[hz]["window_blits"])
            runs[hz]["solver_backend_log"] = solver_evidence(log, solver)
            if runs[hz]["rhi_evidence"]["active_backend"] == "vulkan" and solver == "cpu":
                validate(runs[hz]["solver_backend_log"] == ["cpu"], "missing CPU solver evidence")
            states[hz] = fluid_states(directory, case, steps)
        except (OSError, ValueError, TypeError, KeyError) as error:
            runs.setdefault(hz, {})["error"] = str(error)
    comparison = compare(states) if len(states) == len(HZ) else None
    return {"runs": runs, "comparison": comparison}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--player", type=Path)
    mode.add_argument("--analyze-only", action="store_true", help="read existing runs and print JSON")
    parser.add_argument("--output", required=True, type=Path, help="fresh directory for live runs")
    parser.add_argument("--solver", choices=("cpu", "gpu"), default="cpu",
                        help="CPU uses the source fixtures. GPU derives GPU-requested pour/smoke fixtures.")
    parser.add_argument("--backend", choices=("vulkan",), help="require the specified Player RHI")
    parser.add_argument("--logic-steps", type=int, default=DEFAULT_STEPS,
                        help="number of 60 Hz logical steps to run and compare at every render rate (default 240)")
    parser.add_argument("--offscreen", action="store_true",
                        help="render offscreen for all frames (default requires successful window presentations)")
    parser.add_argument("--case", action="append", choices=EXPECTED_COUNTS,
                        help="repeat to select fixtures (CPU defaults to float/pour, GPU to pour/smoke)")
    args = parser.parse_args()
    if args.logic_steps < 1:
        parser.error("--logic-steps must be positive")
    selected = dict.fromkeys(args.case or (["pour", "smoke"] if args.solver == "gpu" else ["float", "pour"]))
    if args.solver == "gpu" and "float" in selected:
        parser.error("the GPU solver supports pour and smoke")
    player = args.player.resolve(strict=True) if args.player else None
    output = args.output.resolve()
    if player:
        output.mkdir(parents=True, exist_ok=False)
    cases = {case: verify_case(player, output, case, args.solver, args.backend, args.offscreen, args.logic_steps)
             for case in selected}
    states_match = all(case["comparison"] and case["comparison"]["mismatched_step_pairs"] == 0
                       for case in cases.values())
    rates_met = all(run.get("steady_host_rate_within_5pct_of_target", False)
                    for case in cases.values() for run in case["runs"].values())
    summary = {"logic_hz": 60, "logic_steps": args.logic_steps, "solver": args.solver, "states_match": states_match,
               "requested_backend": args.backend or "default",
               "presentation": "offscreen" if args.offscreen else "window",
               "all_steady_host_rate_targets_met": rates_met, "cases": cases,
               "cadence_measurement": "Host render intervals. Steady mean excludes the first second. " +
                   ("All frames render offscreen." if args.offscreen else
                    "Every frame presents to the window. Physical display scanout is unmeasured.")}
    if player:
        save(output / "summary.json", summary)
    print(json.dumps(summary, indent=2, allow_nan=False))
    return 1 if not states_match else (0 if rates_met else 2)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        sys.exit(str(error))
