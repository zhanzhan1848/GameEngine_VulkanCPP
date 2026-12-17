#!/usr/bin/env python3
"""Export an authored project, relocate it, and exercise its Lua world in three independent Players."""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid


def stable_id(name):
    return str(uuid.uuid5(uuid.NAMESPACE_DNS, "primal-world-export-test." + name))


def write_json(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")


def add_script(project, name, source):
    path = project / "Content" / (name + ".lua")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(source, encoding="utf-8")
    identity = stable_id("lua-" + name)
    write_json(path.with_suffix(".lua.meta"), {"MetaVersion": 1, "Guid": identity, "Importer": "Lua", "Settings": {}})
    return {"$type": "scriptLua", "Data": {"ScriptAssetGuid": identity}}


def entity(name, *components):
    return {"EntityGuid": stable_id(name), "Name": name, "Components": list(components)}


def write_project(directory):
    hall, yard = stable_id("hall"), stable_id("yard")
    door = add_script(directory, "door", """
local M = {}
function M:begin_play() state.entities[entity_id].ticks = 0 end
function M:on_restore() end
function M:update(dt)
    local s = state.entities[entity_id]
    s.ticks = s.ticks + 1
    if s.ticks == 1 then entity.set_position(0, 3, -2) end
    if s.ticks == 2 then assert(world.switch("Courtyard")) end
    if s.ticks == 3 then
        local x, y, z = entity.position()
        assert(x == 0 and y == 3 and z == -2, "door did not stay open")
        assert(world.save("returned"))
    end
end
return M
""")
    guard = add_script(directory, "guard", """
local M = {}
function M:begin_play() state.entities[entity_id].patrol = 0 end
function M:on_restore() end
function M:update(dt)
    local s = state.entities[entity_id]
    s.patrol = s.patrol + 1
    entity.set_position(s.patrol, 0, 2)
end
return M
""")
    director = add_script(directory, "director", """
local M = {}
local yard, root, child = "%s", "/%s", "/%s"
function M:begin_play() state.entities[entity_id].ticks = 0 end
function M:on_restore() end
function M:update(dt)
    local s = state.entities[entity_id]
    s.ticks = s.ticks + 1
    if s.ticks == 1 then
        local handle, why = world.reference()
        assert(not handle and why == "scene not resident", "reference resolved against wrong scene")
        s.removed = assert(world.spawn("Guard patrol", 5, 0, 0))
        s.kept = assert(world.spawn("Guard patrol", 10, 0, 0))
    elseif s.ticks == 3 then
        assert(world.resolve(yard, s.removed .. child))
        assert(world.destroy(s.removed))
    elseif s.ticks == 6 then
        assert(not world.resolve(yard, s.removed .. root))
        local id = assert(world.resolve(yard, s.kept .. root))
        s.saved_patrol = state.entities[id].patrol
        assert(s.saved_patrol > 0)
        assert(world.save("mid-patrol"))
    elseif s.ticks == 9 then
        assert(not world.resolve(yard, s.removed .. child))
        assert(world.resolve(yard, s.kept .. child))
        local id = assert(world.resolve(yard, s.kept .. root))
        assert(state.entities[id].patrol == s.saved_patrol + 3, "guard patrol phase changed")
        assert(world.switch("Hall"))
    end
end
return M
""" % (yard, stable_id("Guard"), stable_id("Hat")))
    door_entity = entity("Door", door)
    link = {"$type": "crossSceneReference", "Data": {"Target": door_entity["EntityGuid"], "Label": "Door"}}
    for scene_id, title, objects in [
        (hall, "Hall", [door_entity]),
        (yard, "Courtyard", [entity("Director", director, link)]),
    ]:
        write_json(directory / "Scenes" / (scene_id + ".scene"), {
            "SchemaVersion": 2, "$id": scene_id, "Name": title, "Entities": objects
        })
    root = entity("Guard", guard)
    hat = entity("Hat")
    hat.update(ParentEntityGuid=root["EntityGuid"], InheritParentTransform=True)
    write_json(directory / "Content" / "guard.prefab", {
        "SchemaVersion": 1, "Guid": stable_id("prefab"), "Name": "Guard patrol", "Entities": [root, hat]
    })
    project = directory / "Authored.primal"
    write_json(project, {"SchemaVersion": 2, "ProjectGuid": stable_id("project"), "Name": "Authored",
                         "DefaultScene": hall, "Scenes": [hall, yard], "BuildConfig": "DebugEditor"})
    return project


def run(args, cwd, logfile):
    completed = subprocess.run(args, cwd=cwd, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=120)
    logfile.write_text(completed.stdout, encoding="utf-8")
    if completed.returncode or "Lua error in " in completed.stdout:
        raise RuntimeError(f"{args[0]} returned {completed.returncode}\n{completed.stdout[-6000:]}")
    return completed.stdout


def verify(work, builder, player):
    work.mkdir(parents=True, exist_ok=True)
    source = work / "authored source"
    if source.exists() or (work / "shipping").exists() or (work / "reference").exists() or (work / "resumed").exists():
        raise ValueError("use an empty work directory")
    project = write_project(source)
    target = work / "export"
    run([builder, str(project), "--export-world", str(target)], work, work / "export.log")

    shipping = work / "shipping"
    target.rename(shipping)
    shutil.rmtree(source)
    manifest = shipping / "project.primalworld"
    rows = manifest.read_text(encoding="utf-8").splitlines()
    assert sum(row.startswith("scene ") for row in rows) == 2
    assert sum(row.startswith("prefab ") for row in rows) == 1
    assert sorted(p.name for p in shipping.rglob("*.lua")) == ["director.lua", "door.lua", "guard.lua"]

    def play(label, slots, steps, load=False):
        arguments = [player, "--headless", "--world", str(manifest), "--save-dir", str(slots),
                     "--logic-steps", str(steps)]
        if load:
            arguments.extend(["--load-slot", "mid-patrol"])
        output = run(arguments, work, work / (label + ".log"))
        assert f"logic_steps={steps} rendered_frames=0 rhi_device=0" in output, output

    reference = work / "reference"
    resumed = work / "resumed"
    play("continuous", reference, 13)
    play("checkpoint", resumed, 8)
    assert (resumed / "mid-patrol.sav").is_file()
    assert not (resumed / "returned.sav").exists()
    play("new-process", resumed, 5, load=True)
    for slot in ("mid-patrol.sav", "returned.sav"):
        assert (reference / slot).read_bytes() == (resumed / slot).read_bytes(), f"divergent saved state: {slot}"
    print("PASS: portable two-scene project, two spawned hierarchies, deletion, patrol + door restoration, matching slots")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--builder", required=True, type=Path, help="path to built PrimalBuild executable")
    parser.add_argument("--player", required=True, type=Path, help="path to built PrimalPlayer executable")
    parser.add_argument("--work-dir", type=Path, help="empty directory in which to retain package, logs and slots")
    arguments = parser.parse_args()
    builder, player = str(arguments.builder.resolve()), str(arguments.player.resolve())
    if arguments.work_dir:
        verify(arguments.work_dir.resolve(), builder, player)
    else:
        with tempfile.TemporaryDirectory(prefix="primal-world-export-") as temporary:
            verify(Path(temporary), builder, player)
