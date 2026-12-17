#!/usr/bin/env python3
"""Validate the normal Player entry for four read-only observations."""

import argparse
import csv
import json
import math
from pathlib import Path
import subprocess
import tempfile


def verify(player, work, fluids):
    scene = work / "observe.primalrun"
    scene.write_text(
        '# primal-runtime-scene v2\nscene "Observer"\n'
        'entity\nname "Rigid"\nidentity rigid\npos 0 2 0\ncollider 0 .2 .2 .2 0 0 0 0 1\n'
        'rigidbody 1 1 .1 .5 0 0 0\nend\n'
        'entity\nname "Cloth"\nidentity cloth\npos 1 2 0\n'
        'softbody 8 8 1 1 .3 0 1 .1 .2 .005 1 5 0 0 0\n'
        'soft_fallback 1\nend\n', encoding="utf-8")

    def run(name, extra, enabled, world=None):
        output = work / (name + ".neural.csv")
        entry = ["--scene", scene] if world is None else ["--world", world, "--save-dir", work / name]
        command = [player, *entry, "--logic-steps", "12", *extra]
        if enabled:
            command.extend(["--neural-observation", output])
        result = subprocess.run(command, cwd=work, capture_output=True, text=True,
                                encoding="utf-8", errors="replace", timeout=140)
        log = result.stdout + result.stderr
        (work / (name + ".log")).write_text(log, encoding="utf-8")
        assert result.returncode == 0, log[-7500:]
        if not enabled:
            assert not output.exists()
            return []
        with output.open(newline="", encoding="utf-8") as file:
            return list(csv.DictReader(file))

    def check(rows, domain, minimum):
        pairs = [row for row in rows if row["domain"] == domain and row["status"] == "paired"]
        assert len(pairs) >= minimum, (domain, len(pairs), rows[-10:])
        assert all(int(row["samples"]) > 0 and math.isfinite(float(row["rmse"])) for row in pairs)
        assert all(row["target_domain_step"] == row["domain_step"] and
                   int(row["source_world_step"]) < int(row["step"]) for row in pairs)
        print(f"{domain}: {len(pairs)} paired committed observations")
        return pairs

    rows = run("headless", ["--headless"], True)
    check(rows, "rigid_position_m", 8)
    check(rows, "cloth_position_m", 8)
    run("headless-off", ["--headless"], False)

    world = work / "observe.primalworld"
    world.write_text('# primal-runtime-world v1\nproject neural\nentry A\n'
                     'scene A "a.primalrun"\nscene B "observe.primalrun"\n', encoding="utf-8")
    (work / "a.primalrun").write_text(
        scene.read_text(encoding="utf-8").replace("rigidbody 1 ", "rigidbody 0 ") +
        'entity\nname "Switch"\nidentity director\nscript "switch.lua"\nend\n',
        encoding="utf-8")
    (work / "switch.lua").write_text(
        "local M = {}\nlocal step = 0\nfunction M:update()\n"
        "step = step + 1\nif step == 4 then assert(world.switch('B')) end\nend\nreturn M\n",
        encoding="utf-8")
    rows = run("switch", ["--headless"], True, world)
    for domain in ("rigid_position_m", "cloth_position_m"):
        pairs = check(rows, domain, 6)
        assert any(int(row["step"]) <= 4 for row in pairs) and any(int(row["step"]) >= 7 for row in pairs)
        assert all(int(row["step"]) <= 4 or int(row["source_world_step"]) > 4 for row in pairs), pairs
    if fluids:
        for preset, domain in (("pour", "water_surface_m"), ("explosion", "smoke_density_kg_per_m3")):
            case = work / (preset + ".json")
            case.write_text(json.dumps({"schemaVersion": 1, "id": preset, "preset": preset}), encoding="utf-8")
            plain_trace = work / f"{preset}-off.fluid.csv"
            observed_trace = work / f"{preset}.fluid.csv"
            extra = ["--offscreen", "--width", "160", "--height", "96", "--mode", "3", "--fluid-case", case]
            run(preset + "-off", [*extra, "--fluid-trace", plain_trace], False)
            rows = run(preset, [*extra, "--fluid-trace", observed_trace], True)
            check(rows, domain, 3)
            assert plain_trace.read_bytes() == observed_trace.read_bytes(), preset


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path)
    parser.add_argument("--fluids", action="store_true")
    args = parser.parse_args()
    if args.work_dir:
        args.work_dir.mkdir(parents=True)
        verify(args.player.resolve(), args.work_dir.resolve(), args.fluids)
    else:
        with tempfile.TemporaryDirectory(prefix="primal-player-observation-") as temporary:
            verify(args.player.resolve(), Path(temporary), args.fluids)
