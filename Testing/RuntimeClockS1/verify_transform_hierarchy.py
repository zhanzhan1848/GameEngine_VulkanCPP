#!/usr/bin/env python3
"""Check rotating-door colliders and world-authoritative dynamics in the packaged Player."""
import argparse
import math
from pathlib import Path
import subprocess
import tempfile

PACKAGE = '''# primal-runtime-scene v2
scene "Door handle"
entity
name "Static handle"
identity handle
transform_parent door
pos 1 0 0
builtin box
collider 0 0.25 0.08 0.06 0 0 0 0 0
script "handle.lua"
end
entity
name "Kinematic handle"
transform_parent door
pos -1 0 1
builtin box
collider 0 0.25 0.08 0.06 0 0 0 0 1
rigidbody 2 1 0 0 0 0 0
script "kinematic.lua"
end
entity
name "Dynamic child"
transform_parent door
pos 1 4 2
collider 0 0.1 0.1 0.1 0 0 0 0 1
rigidbody 1 1 0 0 0 0 0
script "dynamic.lua"
end
entity
name "Independent"
pos 1 0 0
script "independent.lua"
end
entity
name "Door"
identity door
pos 3 0 0
scl 2 1 1
script "door.lua"
end
'''
DOOR = '''local M = {}
function M:late_update(dt)
    local tick = state.engine.frame
    entity.set_rotation(0,0,tick*math.pi/4)
end
return M
'''
# PipelineTick runs scripts before the solver. Sample on the next logic tick,
# before the door is commanded again, to see what physics actually wrote back.
SAMPLE = '''local M = {}
function M:update(dt)
    local tick = state.engine.frame
    local x,y,z = entity.position()
    print(string.format("WORLD %s %d %.6f %.6f %.6f", "@LABEL@", tick, x, y, z))
end
return M
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--window", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        scene = folder / "scene.primalrun"
        scene.write_text(PACKAGE)
        (folder / "door.lua").write_text(DOOR)
        for label in ("handle", "kinematic", "dynamic", "independent"):
            (folder / (label + ".lua")).write_text(SAMPLE.replace("@LABEL@", label))
        mode = ["--dryrun", "5", "--width", "160", "--height", "90"] if args.window else ["--headless", "--logic-steps", "5"]
        player = [args.player.resolve(), "--scene", scene, *mode]
        run = subprocess.run(player, cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=90)
        samples = {}
        for line in run.stdout.splitlines():
            if line.startswith("WORLD "):
                _, label, tick, *values = line.split()
                samples[label, int(tick)] = tuple(map(float, values))
        if run.returncode or len(samples) != 20 or "physics running=1" not in run.stdout:
            raise RuntimeError(run.stdout)
        for tick in range(1, 6):
            angle = (tick - 1) * math.pi / 4
            for label, radius, z in (("handle", 2, 0), ("kinematic", -2, 1)):
                expected = (3 + radius * math.cos(angle), radius * math.sin(angle), z)
                actual = samples[label, tick]
                assert math.dist(actual, expected) < 1e-5, (tick, label, expected, actual)
            x, y, z = samples["dynamic", tick]
            assert abs(x - 5) < 1e-5 and abs(z - 2) < 1e-5, (tick, x, y, z)
            assert 3.8 < y <= 4 and (tick == 1 or y < samples["dynamic", tick - 1][1]), (tick, y)
            assert math.dist(samples["independent", tick], (1, 0, 0)) < 1e-5
            print(tick, "static", samples["handle", tick], "kinematic", samples["kinematic", tick],
                  "dynamic", samples["dynamic", tick])
        # A Collider is itself a static Jolt body. A hierarchy made exclusively
        # of static colliders must also opt into physics without a RigidBody component.
        static_scene = (PACKAGE[:PACKAGE.index('entity\nname "Kinematic handle"')] +
                        PACKAGE[PACKAGE.index('entity\nname "Independent"'):])
        for attached in (True, False):
            scene.write_text(static_scene if attached else static_scene.replace("transform_parent door\n", ""))
            static = subprocess.run(player, cwd=folder, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, timeout=90)
            assert static.returncode == 0, static.stdout
            assert ("physics running=1" in static.stdout) == attached, static.stdout
            lines = [line.split() for line in static.stdout.splitlines() if line.startswith("WORLD handle ")]
            assert len(lines) == 5, static.stdout
            for _, _, tick, *pos in lines:
                expected = samples["handle", int(tick)] if attached else (1, 0, 0)
                assert math.dist(tuple(map(float, pos)), expected) < 1e-5
            print("static-only", "hierarchy" if attached else "independent", "5 samples verified")
        for malformed in (PACKAGE.replace("transform_parent door", "transform_parent missing"),
                          PACKAGE.replace("identity door", "identity door\ntransform_parent handle")):
            scene.write_text(malformed)
            failure = subprocess.run(player, cwd=folder, capture_output=True, text=True, timeout=90)
            assert failure.returncode != 0 and "invalid transform parent" in failure.stderr


if __name__ == "__main__":
    main()
