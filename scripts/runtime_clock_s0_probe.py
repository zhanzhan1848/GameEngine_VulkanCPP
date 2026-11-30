#!/usr/bin/env python3
"""Prepare a portable copy of one gameplay fixture, or read its S0 observations.

    python3 scripts/runtime_clock_s0_probe.py prepare g2 /tmp/s0-g2 --run 1
    python3 scripts/runtime_clock_s0_probe.py read player.log --ticks 120
    python3 scripts/runtime_clock_s0_probe.py read player.log --ticks 120 --trace native.csv

Run Player separately with scene.primalrun and capture stdout (Lua print flushes
each line). Use --plain to generate a matching package without observers. Compare
the complete original and observed native gameplay traces before accepting a run.
"""

import argparse
import json
import re
from pathlib import Path


FIXTURES = Path(__file__).resolve().parents[1] / "EngineTest/GameplayTests/fixtures"
PREFIX = "PRIMAL_CLOCK_S0_V1"
LUA_LOG = '''
local function s0_record(actor, phase, name, value)
    print(string.format("PRIMAL_CLOCK_S0_V1\\t%d\\t%s\\t%s\\t%s\\t%s",
        state.engine.frame, actor, phase, name, tostring(value)))
end
'''


def replace_once(source, old, new):
    if source.count(old) != 1:
        raise ValueError(f"Expected one fixture anchor {old!r}")
    return source.replace(old, new)


def observe_actor(source, actor, task):
    """Observe the original module's state before the script event bus drains."""
    if actor == "Door":
        for event in ("button.near", "door.opened"):
            anchor = f'bus.on("{event}", function(payload)'
            source = replace_once(
                source, anchor, anchor + f'\n        s0_record("Door", "handler", "{event}", game.state.get())'
            )
    module_tail = f'''
local original_begin = M.begin_play
function M:begin_play()
    original_begin(self)
    local function watch(event)
        bus.on(event, function()
            s0_record("{actor}", "bus_observer", event, "received")
        end)
    end
    watch("gameplay.task.{task}.completed")
    watch("gameplay.task.{task}.failed")
'''
    if actor == "Door":
        module_tail += '    watch("door.closed")\n'
    if "function M:late_update" in source:
        raise ValueError("Review the fixture's existing late_update before adding an observer")
    prop = "opened" if actor == "Door" else "waypoint"
    module_tail += f'''end
function M:late_update(dt)
    s0_record("{actor}", "late_update", "machine", game.state.get())
    s0_record("{actor}", "late_update", "{prop}", state.entities[entity_id].{prop})
end
return M'''
    return LUA_LOG + replace_once(source, "return M", module_tail)


def observe_rounds(source):
    # Lua table payloads can only be consumed in the VM that emitted them.
    call = 'bus.emit("patrol.rounds", { round = M.n / 60 })'
    source = replace_once(source, call, call + '\n        s0_record("Player", "update_emit", "patrol.rounds", M.n / 60)')
    hook = "function M:begin_play()"
    return LUA_LOG + replace_once(source, hook, hook + '''
    bus.on("patrol.rounds", function(payload)
        s0_record("Player", "bus_observer", "patrol.rounds", payload.round)
    end)''')


def prepare(case, output, run, plain):
    if case == "door":
        source = FIXTURES / "player_smoke"
        package = (source / "scene.primalrun").read_text()
        scripts = {name: (source / name).read_text() for name in ("door.lua", "mover_probe.lua")}
        if not plain:
            scripts["door.lua"] = observe_actor(scripts["door.lua"], "Door", "open_door")
    else:
        source = FIXTURES / "themes/guard-patrol"
        guard = {"g1": "g1_fixed.lua", "g2": "g2_varied.lua"}[case]
        package = (source / "base.primalrun").read_text()
        package = replace_once(package, '"__THEME_DIR__/GUARD_LUA"', f'"{guard}"')
        package = replace_once(package, '"__THEME_DIR__/probe_player.lua"', '"probe_player.lua"')
        package = replace_once(package, 'param run "0"', f'param run "{run}"')
        scripts = {name: (source / name).read_text() for name in (guard, "probe_player.lua")}
        if not plain:
            scripts[guard] = observe_actor(scripts[guard], "Guard", "patrol_quality")
            scripts["probe_player.lua"] = observe_rounds(scripts["probe_player.lua"])
    output.mkdir(parents=True, exist_ok=False)
    for name, body in scripts.items():
        (output / name).write_text(body)
    (output / "scene.primalrun").write_text(package)


def read(log, ticks):
    """Require one actor machine observation for each one-based logical tick."""
    records = []
    for line in log.read_text(errors="replace").splitlines():
        if re.search(r"\[player\] gameplay task (begin|cond|end) failed|Lua (event handler error|error in |load error)", line):
            raise ValueError(f"{log}: fixture or observer reported an error: {line}")
        if not line.startswith(PREFIX + "\t"):
            continue
        _, tick, actor, phase, name, value = line.split("\t")
        records.append(dict(tick=int(tick), actor=actor, phase=phase, name=name, value=value))
    samples = [r for r in records if r["phase"] == "late_update" and r["name"] == "machine"]
    if [r["tick"] for r in samples] != list(range(1, ticks + 1)) or len({r["actor"] for r in samples}) != 1:
        raise ValueError(f"{log}: expected one actor sample per tick 1..{ticks}, found {len(samples)}")
    return records


def task_history(native_trace, actor, ticks):
    """Reconstruct the declared initial state and any recorded terminal change."""
    task = {"Door": "open_door", "Guard": "patrol_quality"}[actor]
    lines = native_trace.read_text().splitlines()
    header = re.fullmatch(r"# gameplay trace v1 frames=(\d+) records=(\d+)", lines[0] if lines else "")
    if not header or int(header[1]) != ticks or int(header[2]) != len(lines) - 1:
        raise ValueError(f"{native_trace}: incomplete native trace or different tick count")
    history = [{"tick": 0, "state": "active", "source": "fixture task declaration and creation default"}]
    for index, line in enumerate(lines[1:]):
        sequence, frame, kind, detail = line.split(",", 3)
        tick = int(frame) + 1
        if int(sequence) != index or not 1 <= tick <= ticks:
            raise ValueError(f"{native_trace}: invalid trace index or frame on line {index + 2}")
        if kind == "3":
            raise ValueError(f"{native_trace}: native gameplay build error on line {index + 2}")
        if kind in ("4", "5"):
            fields = dict(part.split("=", 1) for part in detail.split("|") if "=" in part)
            if fields.get("entity") == actor and fields.get("task") == task:
                if len(history) > 1:
                    raise ValueError(f"{native_trace}: repeated terminal transition for {task}")
                history.append({"tick": tick, "state": "completed" if kind == "4" else "failed",
                                "source": "native gameplay terminal trace"})
    return {"task": task, "history": history, "at_last_tick": history[-1]["state"],
            "evidence": "Derived from fixture construction and the native trace; no Lua task getter."}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ops = parser.add_subparsers(dest="action", required=True)
    prep = ops.add_parser("prepare")
    prep.add_argument("case", choices=("door", "g1", "g2"))
    prep.add_argument("output", type=Path, help="new output directory")
    prep.add_argument("--run", type=int, default=0, help="guard run parameter")
    prep.add_argument("--plain", action="store_true", help="copy original scripts without observers")
    report = ops.add_parser("read")
    report.add_argument("log", type=Path)
    report.add_argument("--ticks", type=int, required=True)
    report.add_argument("--trace", type=Path, help="matching native trace to reconstruct task state")
    args = parser.parse_args()
    if args.action == "prepare":
        prepare(args.case, args.output, args.run, args.plain)
    else:
        records = read(args.log, args.ticks)
        if args.trace:
            actor = next(r["actor"] for r in records if r["name"] == "machine")
            print(json.dumps({"records": records, "task": task_history(args.trace, actor, args.ticks)}, indent=2))
        else:
            print(json.dumps(records, indent=2))


if __name__ == "__main__":
    main()
