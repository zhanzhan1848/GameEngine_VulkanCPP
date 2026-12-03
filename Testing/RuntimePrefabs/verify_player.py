#!/usr/bin/env python3
"""Exercise packaged prefab lifetime and cross-process state through the ordinary Player."""
import argparse
from pathlib import Path
import subprocess
import tempfile


def write_package(root):
    (root / "project.primalworld").write_text(
        '# primal-runtime-world v1\nproject project\nentry A\nscene A "a.primalrun"\n'
        'scene B "b.primalrun"\nprefab F "templates/guard.primalrun" "Guard"\n')
    (root / "a.primalrun").write_text(
        '# primal-runtime-scene v2\nscene "Atrium"\nentity\nname "Controller"\nidentity controller\n'
        'script "controller.lua"\nend\n')
    (root / "b.primalrun").write_text(
        '# primal-runtime-scene v2\nscene "Yard"\nentity\nname "Controller"\nidentity other\n'
        'script "yard.lua"\nend\n')
    templates = root / "templates"
    templates.mkdir()
    (templates / "guard.primalrun").write_text(
        '# primal-runtime-scene v2\nscene "Guard"\nentity\nname "Root"\nidentity root\n'
        'pos 1 0 0\nbuiltin box\nend\nentity\nname "Child"\nidentity child\n'
        'transform_parent root\npos 0 2 0\nbuiltin box\nscript "child.lua"\n'
        'cross_ref F root\nend\nentity\nname "Root"\nidentity repeated-name\nend\n')
    (templates / "child.lua").write_text('''
local M = {}
function M:begin_play()
    local parent = assert(world.reference())
    assert(parent ~= entity_id and assert(world.resolve("A","controller")) ~= parent)
    print("PREFAB begin resolved parent and controller")
end
function M:update(dt)
    local x,y,z = entity.position()
    local p = assert(world.reference())
    assert(type(p) == "number" and p ~= entity_id)
    local s = state.entities[entity_id]
    s.age = (s.age or 0) + 1
    print(string.format("PREFAB child x=%.0f y=%.0f z=%.0f age=%.0f", x,y,z,s.age))
end
return M
''')
    (root / "controller.lua").write_text('''
local M = {}
function M:update(dt)
    local s = state.entities[entity_id]
    s.phase = (s.phase or 0) + 1
    if s.phase == 1 then
        local bad, err = world.spawn("Missing")
        assert(bad == nil and err ~= nil)
        s.first = assert(world.spawn("Guard", 10, 0, 0))
        s.second = assert(world.spawn("F", 20, 0, 0))
        assert(s.first ~= s.second)
        print("PREFAB spawned " .. s.first .. " " .. s.second)
    elseif s.phase == 2 then
        local a = assert(world.resolve("A",s.first .. "/child"))
        local b = assert(world.resolve("A",s.second .. "/child"))
        assert(a ~= b)
        assert(world.resolve("A",s.first .. "/repeated-name") ~= world.resolve("A",s.first .. "/root"))
        assert(world.destroy(s.first))
        local bad, err = world.destroy(s.first)
        assert(bad == nil and err ~= nil)
        print("PREFAB delete queued")
    elseif s.phase == 3 then
        assert(not world.resolve("A",s.first .. "/child"))
        assert(world.resolve("A",s.second .. "/child"))
        assert(world.save("live"))
        print("PREFAB save queued")
    elseif s.phase == 4 then
        assert(world.switch("B"))
    elseif s.phase == 5 then
        assert(not world.resolve("A",s.first .. "/child"))
        assert(world.resolve("A",s.second .. "/child"))
        assert(not world.resolve("B","other"))
        local third = assert(world.spawn("F",30,0,0))
        assert(third ~= s.first and third ~= s.second)
        print("PREFAB restored survivor " .. s.second .. " next " .. third)
    end
end
return M
''')
    (root / "yard.lua").write_text('''
local M = {}
function M:update(dt)
    local n,err = world.resolve("A","A:2/child")
    assert(n == nil and err == "scene not resident")
    assert(world.switch("A"))
    print("PREFAB nonresident")
end
return M
''')


def run(player, root, steps, mode, load=False):
    args = [str(player), "--world", str(root / "project.primalworld"), "--save-dir",
            str(root / "slots"), "--logic-steps", str(steps)]
    if mode == "headless":
        args.append("--headless")
    else:
        args.extend(["--offscreen", "--width", "128", "--height", "72"])
    if load:
        args.extend(["--load-slot", "live"])
    result = subprocess.run(args, capture_output=True, encoding="utf-8", errors="backslashreplace", timeout=120)
    output = result.stdout + result.stderr
    if result.returncode != 0 or "Lua error" in output or "assertion failed!" in output:
        raise AssertionError(f"Player returned {result.returncode}:\n{output}")
    return [s.strip() for s in result.stdout.splitlines() if s.startswith("PREFAB ")]


def check_failed_spawn(player, root, mode):
    with (root / "project.primalworld").open("a") as manifest:
        manifest.write('prefab Broken "templates/broken.primalrun" "Broken"\n')
    (root / "templates/broken.primalrun").write_text(
        '# primal-runtime-scene v2\nscene "Broken"\n'
        'entity\nname "A"\nidentity one\nbuiltin box\nscript "first.lua"\nend\n'
        'entity\nname "B"\nidentity two\nscript "invalid.lua"\nend\n')
    (root / "templates/first.lua").write_text(
        'return { begin_play = function(self) print("PREFAB ghost hook") end }\n')
    (root / "templates/invalid.lua").write_text('return { missing = }\n')
    (root / "controller.lua").write_text("""
local M = {}
function M:update(dt)
    local s = state.entities[entity_id]
    s.n = (s.n or 0) + 1
    if s.n == 1 then
        s.failed = assert(world.spawn("Broken"))
    elseif s.n == 2 then
        assert(world.error() ~= "")
        assert(not world.resolve("A", s.failed .. "/one"))
        assert(not world.destroy(s.failed))
        s.guard = assert(world.spawn("Guard"))
    elseif s.n == 3 then
        assert(world.resolve("A", s.guard .. "/child"))
        print("PREFAB failed spawn recovered")
    end
end
return M
""")
    trace = run(player, root, 4, mode)
    assert "PREFAB ghost hook" not in trace and "PREFAB failed spawn recovered" in trace, trace


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("player", type=Path)
    parser.add_argument("--mode", choices=["headless", "metal"], default="headless")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="primal-prefab-e2e-") as temp:
        root = Path(temp)
        write_package(root)
        initial = run(args.player.resolve(), root, 8, args.mode)
        resumed = run(args.player.resolve(), root, 5, args.mode, load=True)
        assert "PREFAB spawned A:1 A:2" in initial, initial
        assert "PREFAB delete queued" in initial, initial
        assert initial.count("PREFAB begin resolved parent and controller") >= 2, initial
        assert "PREFAB child x=11 y=2 z=0 age=1" in initial, initial
        assert "PREFAB child x=21 y=2 z=0 age=1" in initial, initial
        boundary = initial.index("PREFAB save queued")
        # The two objects have identical scripts, names, source IDs and mesh assets.
        # Compare the child's age as well as its pose after re-creating native entities.
        next_step = initial.index("PREFAB nonresident", boundary)
        resumed_step = resumed.index("PREFAB nonresident")
        assert resumed[resumed_step:] == initial[next_step:], (initial, resumed)
        assert all("x=11 " not in s for s in initial[boundary:]), initial
        assert "PREFAB restored survivor A:2 next A:3" in resumed, resumed
        assert any(s.startswith("PREFAB child x=31 y=2 z=0") for s in resumed), resumed
        check_failed_spawn(args.player.resolve(), root, args.mode)
    print("Prefab hierarchy, scripts, duplicate destroy, slot restart, failed-spawn recovery and scene residency passed", args.mode)


if __name__ == "__main__":
    main()
