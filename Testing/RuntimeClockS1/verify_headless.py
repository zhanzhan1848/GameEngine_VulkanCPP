#!/usr/bin/env python3
"""Compare the same portable project in the fixed-step Metal Player and in CPU-only simulation."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
import runtime_clock_s0_probe as probe


def observe_positions(package, actor):
    # Access the same live ECS positions through the public Lua API in both Players.
    for name, subject in (("mover_probe.lua", "Player"), ("probe_player.lua", "Player"),
                          ("door.lua", actor), ("g1_fixed.lua", actor), ("g2_varied.lua", actor)):
        lua = package / name
        if not lua.exists():
            continue
        tail = f'''local original_late = M.late_update
function M:late_update(dt)
    if original_late then original_late(self, dt) end
    local x, y, z = entity.position()
    print(string.format("HEADLESS_POSITION %d {subject} %.9g %.9g %.9g", state.engine.frame, x, y, z))
end
return M'''
        lua.write_text(probe.replace_once(lua.read_text(), "return M", tail))


def states(log, ticks, actor):
    rows = []
    for line in log.read_text(errors="replace").splitlines():
        if line.startswith("HEADLESS_POSITION "):
            _, tick, subject, *xyz = line.split()
            rows.append((int(tick), subject, *map(float, xyz)))
    for subject in ("Player", actor):
        assert [r[0] for r in rows if r[1] == subject] == list(range(1, ticks + 1)), (log, subject)
    return rows


def check_case(runtime, output, case, ticks):
    package = output / (case + "-package")
    probe.prepare(case, package, int(case == "g2"), plain=False)
    actor = "Door" if case == "door" else "Guard"
    observe_positions(package, actor)
    rendered = output / (case + "-rendered")
    subprocess.run([sys.executable, ROOT / "Testing/RuntimeClockS0/run_sample.py",
                    package / "scene.primalrun", rendered, "--steps", str(ticks),
                    "--runtime", runtime, "--player", runtime / "PrimalPlayer"], check=True)
    assert "dryrun complete" in (rendered / "player.log").read_text()
    cpu = output / (case + "-cpu")
    cpu.mkdir()
    with (cpu / "player.log").open("w") as log:
        subprocess.run([runtime / "PrimalPlayer", "--headless", "--scene", package / "scene.primalrun",
                        "--logic-steps", str(ticks), "--trace-out", "trace.csv"], cwd=cpu,
                       stdout=log, stderr=subprocess.STDOUT, check=True, timeout=60)
    assert f"headless complete: logic_steps={ticks} rendered_frames=0 rhi_device=0" in (cpu / "player.log").read_text()
    ref_log, cpu_log = (rendered / "player.log", cpu / "player.log")
    assert probe.read(ref_log, ticks) == probe.read(cpu_log, ticks), f"{case}: runtime state, events or script properties differ"
    positions = states(cpu_log, ticks, actor)
    assert states(ref_log, ticks, actor) == positions, f"{case}: actor or Sequence positions differ"
    trace = (cpu / "trace.csv").read_bytes()
    assert (rendered / "trace.csv").read_bytes() == trace, f"{case}: native traces differ"
    native = trace.decode().splitlines()
    assert len(native) == (6 if case == "door" else 5), f"{case}: expected native events"
    with (cpu / "steps.csv").open("w", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["step", "entity", "x", "y", "z"])
        writer.writerows(positions)
    return {"case": case, "logic_steps": ticks, "entity_positions_compared": len(positions),
            "native_records": len(native) - 1, "trace_sha256": hashlib.sha256(trace).hexdigest()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    runtime, output = args.runtime.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    results = [check_case(runtime, output, case, ticks) for case, ticks in (("door", 150), ("g1", 120), ("g2", 120))]
    summary = json.dumps(results, indent=2) + "\n"
    (output / "summary.json").write_text(summary)
    print(summary, end="")


if __name__ == "__main__":
    main()
