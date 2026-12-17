#!/usr/bin/env python3
"""Compare two plain Player, two Lua-probed Player and two ABI-host runs per case.

    python3 Testing/RuntimeClockS0/compare_runs.py RUN_ROOT --write GOLDEN_DIR
    python3 Testing/RuntimeClockS0/compare_runs.py RUN_ROOT --check GOLDEN_DIR

The JSON stdout report separates process exit from content. Exit 0 means both
passed, 1 means incomplete/different evidence, 3 means matching content with an
unclean process exit. Wall time and process-specific addresses never enter goldens.
Each case has a summary JSON and a steps CSV keyed by one-based logic tick.
Native samples follow PipelineTick. Player positions bracket Sequence evaluation
(after tick and after blit). Lua late_update precedes bus drain and gameplay tick.
"""

import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
import runtime_clock_s0_probe as probe


KINDS = ("trigger", "state_auto", "state_lua", "build_error", "task_completed", "task_failed", "warn")
TASK_STATES = {"0": "active", "1": "completed", "2": "failed"}


def match(actual, expected, context):
    if actual != expected:
        if isinstance(actual, list) and isinstance(expected, list):
            first = next((i for i, pair in enumerate(zip(actual, expected)) if pair[0] != pair[1]),
                         min(len(actual), len(expected)))
            raise ValueError(f"{context}: first differing row {first + 1}; "
                             f"found {actual[first:first+1]}, expected {expected[first:first+1]}")
        raise ValueError(f"{context}: values differ")


def digest(rows):
    return hashlib.sha256(json.dumps(rows, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def changes(samples):
    result = []
    for tick, value in samples:
        if not result or result[-1]["value"] != value:
            result.append({"tick": tick, "value": value})
    return result


def stable_rows(path):
    with path.open(newline="") as source:
        return [{k: v for k, v in row.items() if not k.endswith("_ns")} for row in csv.DictReader(source)]


def compare(root, case):
    ticks = 150 if case == "door" else 120
    actor, task = ("Door", "open_door") if case == "door" else ("Guard", "patrol_quality")
    paths = {kind: [root / f"{case}-{kind}-{i}" for i in (1, 2)] for kind in ("plain", "obs", "abi")}
    reference = (paths["plain"][0] / "trace.csv").read_bytes()
    # Checks native frame count, trace index, line count and task construction errors.
    probe.task_history(paths["plain"][0] / "trace.csv", actor, ticks)
    statuses, builds = {}, {}
    for kind, runs in paths.items():
        manifests = []
        for directory in runs:
            match((directory / "trace.csv").read_bytes(), reference, f"{directory.name} native trace")
            run = json.loads((directory / "run.json").read_text())
            if run["timed_out"]:
                raise ValueError(f"{directory.name}: timeout")
            statuses[directory.name] = run["process_returncode"]
            manifests.append({Path(k).name: v for k, v in run["sha256"].items()})
        match(*manifests, f"{case} {kind} repeated input and build hashes")
        builds[kind] = manifests[0]
    for name, sha in builds["plain"].items():
        for kind in ("abi", "obs"):
            if kind == "abi" and name == "PrimalPlayer" or kind == "obs" and name.endswith(".lua"):
                continue
            match(builds[kind][name], sha, f"{case} {kind} {name}")

    p1, p2 = paths["abi"]
    tables = {}
    for name in ("steps", "events", "presents"):
        rows = stable_rows(p1 / f"{name}.csv")
        match(stable_rows(p2 / f"{name}.csv"), rows, f"{case} ABI {name}")
        tables[name] = rows
    step_range = list(range(1, ticks + 1))
    for name in ("steps", "presents"):
        match([int(r["host_step"]) for r in tables[name]], step_range, f"{case} {name} coverage")
    states = tables["steps"]
    match([int(r["gameplay_frame"]) for r in states], step_range, f"{case} committed steps")
    if any(r["render_ok"] != "1" or r["blit_ok"] != "1" for r in tables["presents"]):
        raise ValueError(f"{case}: render/blit call failed")
    if any(r["entity"] != actor or r["task_id"] != task or abs(float(r["dt_s"]) - 1/60) > 1e-8 for r in states):
        raise ValueError(f"{case}: unexpected actor, task or step duration")

    events = []
    trace_lines = []
    for r in tables["events"]:
        index, frame, kind = (int(r[key]) for key in ("trace_index", "trace_frame", "kind"))
        tick = int(r["host_step"])
        match(tick, frame + 1, f"{case} event {index} host tick")
        events.append({"tick": tick, "kind": KINDS[kind], "detail": r["detail"]})
        trace_lines.append(f'{index},{frame},{kind},{r["detail"]}')
    match(trace_lines, reference.decode().splitlines()[1:], f"{case} ABI versus shipping trace")
    lua = [probe.read(p / "player.log", ticks) for p in paths["obs"]]
    match(*lua, f"{case} Lua phase/step/value")
    phases = [r for r in lua[0] if r["phase"] != "late_update"]
    prop = "opened" if case == "door" else "waypoint"
    prop_series = [(r["tick"], r["value"]) for r in lua[0] if r["phase"] == "late_update" and r["name"] == prop]
    match([t for t, _ in prop_series], step_range, f"{case} Lua property coverage")
    machines = [r["value"] for r in lua[0] if r["phase"] == "late_update" and r["name"] == "machine"]
    columns = ["tick", "native_entity", "native_machine", "task_id", "native_task_state",
               "subject_x", "subject_y", "subject_z",
               "player_before_sequence_x", "player_before_sequence_y", "player_before_sequence_z",
               "player_after_blit_x", "player_after_blit_y", "player_after_blit_z",
               "lua_late_machine", f"lua_late_{prop}"]
    step_csv = [columns]
    for native, present, machine, (_, value) in zip(states, tables["presents"], machines, prop_series, strict=True):
        step_csv.append([native["host_step"], actor, native["state"], task, TASK_STATES[native["task_state"]],
                         native["x"], native["y"], native["z"],
                         native["player_x"], native["player_y"], native["player_z"],
                         present["player_x"], present["player_y"], present["player_z"], machine, value])
    snapshots = changes((int(r["host_step"]), {"machine": r["state"], "task_state": TASK_STATES[r["task_state"]],
                         "position": [float(r[k]) for k in ("x", "y", "z")]}) for r in states)
    expected_changes = {"door": [1, 76, 130], "g1": [1, 30, 60, 90, 120], "g2": [1, 27, 54, 81, 108]}
    match([r["tick"] for r in snapshots], expected_changes[case], f"{case} fixture state changes")
    expected_task = ["active", "completed", "completed"] if case == "door" else ["active"] * len(snapshots)
    match([r["value"]["task_state"] for r in snapshots], expected_task, f"{case} fixture task states")
    expected_callbacks = [(76, "handler", "button.near"), (76, "handler", "door.opened"),
                          (77, "bus_observer", "gameplay.task.open_door.completed"), (131, "bus_observer", "door.closed")]
    if case != "door":
        expected_callbacks = [(t, hook, "patrol.rounds") for t in (60, 120) for hook in ("update_emit", "bus_observer")]
    match([(r["tick"], r["phase"], r["name"]) for r in phases], expected_callbacks, f"{case} fixture deliveries")
    return {
        "schema": 1, "fixture": case, "ticks": ticks, "logical_hz": 60, "actor": actor, "task": task,
        "package_sha256": {k: v for k, v in builds["plain"].items() if k.endswith((".lua", ".primalrun"))},
        "native_trace": events, "post_tick_actor_changes": snapshots,
        "lua_late_update_property": prop, "lua_property_changes": changes(prop_series), "lua_events": phases,
        "normalized_sha256": {**{k: digest(v) for k, v in tables.items()}, "lua": digest(lua[0])},
    }, step_csv, statuses


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("root", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--write", type=Path, help="write {door,g1,g2}.json and {door,g1,g2}.steps.csv")
    action.add_argument("--check", type=Path, help="check each saved tick and each summary")
    args = parser.parse_args()
    baselines, statuses = {}, {}
    for case in ("door", "g1", "g2"):
        baseline, step_csv, outcomes = compare(args.root, case)
        baselines[case] = baseline, step_csv
        statuses.update(outcomes)
        if args.check:
            with (args.check / f"{case}.steps.csv").open(newline="") as source:
                saved = csv.reader(source)
                match(step_csv[0], next(saved, []), f"{case} saved step columns")
                match(step_csv[1:], list(saved), f"{case} saved steps")
            match(baseline, json.loads((args.check / f"{case}.json").read_text()), f"{case} saved baseline")
    if args.write:
        args.write.mkdir(exist_ok=True, parents=True)
        for case, (data, step_csv) in baselines.items():
            (args.write / f"{case}.json").write_text(json.dumps(data, indent=2) + "\n")
            with (args.write / f"{case}.steps.csv").open("w", newline="") as target:
                csv.writer(target, lineterminator="\n").writerows(step_csv)
    clean = all(code == 0 for code in statuses.values())
    print(json.dumps({"content_match": True, "clean_exit": clean, "returncodes": statuses}, indent=2))
    return 0 if clean else 3


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, ValueError, KeyError, IndexError) as error:
        sys.exit(f"S0 evidence mismatch: {error}")
