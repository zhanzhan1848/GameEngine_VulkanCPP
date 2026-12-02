"""Stage an isolated authoring project with the same Lua, rules and Sequence as the S0 Player fixture."""

import hashlib
import json
from pathlib import Path

from run_sample import stage_shader_sources
import shlex
import shutil
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import runtime_clock_s0_probe as probe

BASELINES = ROOT / "Testing/Baselines/runtime-clock-s0"
CASES = {"door": "Door", "g1": "GuardG1", "g2": "GuardG2"}


def write_json(path, data):
    path.write_text(json.dumps(data, indent=2) + "\n")


def package_rows(path):
    return [tokens for line in path.read_text().splitlines() if (tokens := shlex.split(line, comments=True))]


def canonical_package(path):
    """Preserve entity/component association and rule order. Expand the package's implicit transform defaults."""
    entities = {}
    sequence = []
    environment = None
    entity = None
    for key, *values in package_rows(path):
        if key == "scene":
            continue
        if key == "env":
            environment = values
        elif key == "entity":
            entity = {"rot": ["0"] * 3, "scl": ["1"] * 3, "rules": []}
        elif key == "name":
            if values[0] in entities:
                raise ValueError(f"{path}: repeated entity {values[0]}")
            entities[values[0]] = entity
        elif key == "end":
            entity = None
        elif entity is None:
            # Player accepts an optional number of keys after the track target.
            sequence.append([key, *(values[:1] if key == "seqpos" else values)])
        elif key in ("pos", "rot", "scl", "camera", "light", "builtin"):
            entity[key] = values
        else:
            if key == "script":
                values = [Path(values[0]).name]
            entity["rules"].append([key, *values])
    return environment, entities, sequence


def stage(case, work):
    baseline = json.loads((BASELINES / f"{case}.json").read_text())
    variant = int(case == "g2")
    plain = work / "player-source"
    probe.prepare(case, plain, variant, plain=True)
    for name, expected in baseline["package_sha256"].items():
        if hashlib.sha256((plain / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"{case}: Player fixture {name} differs from the recorded baseline")

    project = work / "ClockS0"
    scripts = project / "Content/Scripts"
    probe.prepare(case, scripts, variant, plain=False)
    # Stage scripts inside Content. Keep the reference package outside asset discovery.
    source = work / "scene.primalrun"
    (scripts / "scene.primalrun").rename(source)
    name = CASES[case]
    template = HERE / "editor_fixtures" / ("door.scene" if case == "door" else "guard.scene")
    scene = json.loads(template.read_text())
    scene["Name"] = name
    for entity in scene["Entities"]:
        for component in entity["Components"]:
            if component["$type"] != "scriptLua":
                continue
            data = component["Data"]
            if entity["Name"] == "Guard":
                data["ScriptName"] = "g1_fixed.lua" if case == "g1" else "g2_varied.lua"
                data["Parameters"]["run"] = str(variant)
            script = scripts / data["ScriptName"]
            if not script.is_file():
                raise ValueError(f"{case}: editor document references missing file {script}")
            write_json(script.with_suffix(".lua.meta"), {
                "MetaVersion": 1, "Guid": data["ScriptAssetGuid"], "Importer": "UnknownImporter", "Settings": {}})
    (project / "Scenes").mkdir()
    write_json(project / "Scenes" / (scene["$id"] + ".scene"), scene)
    project_file = project / "ClockS0.primal"
    write_json(project_file, {"SchemaVersion": 2, "ProjectGuid": "7e37177b-cb29-5983-8936-668b4c0fdb1f",
                             "Name": "ClockS0", "BuildConfig": "Debug", "DefaultScene": scene["$id"],
                             "Scenes": [scene["$id"]], "RenderSettings": {"Pipeline": "Standard", "ColorSpace": "Linear"}})

    entities = {e["Name"]: e["EntityGuid"] for e in scene["Entities"]}
    sequence = {"Version": 1, "Name": name, "Tracks": []}
    for key, *values in package_rows(source):
        if key == "seqmeta":
            sequence["Fps"], sequence["DurationFrames"] = map(int, values)
        elif key == "seqpos":
            keys = []
            sequence["Tracks"].append({"type": "transform", "EntityGuid": entities[values[0]], "Keys": keys})
        elif key == "seqposkey":
            if values[-1] != "0":
                raise ValueError(f"Unsupported fixture interpolation {values[-1]}")
            xyz = list(map(float, values[1:-1]))
            keys.append({"Frame": int(values[0]), "Position": xyz[:3], "RotationEuler": xyz[3:6],
                         "Scale": xyz[6:], "Interpolation": "Linear"})
    (project / "Sequences").mkdir()
    sequence_file = project / "Sequences" / f"{name}.pseq"
    write_json(sequence_file, sequence)
    return project_file, sequence_file


def check_export(work, exported):
    source = work / "scene.primalrun"
    if canonical_package(exported) != canonical_package(source):
        raise ValueError(f"Editor exported different gameplay, transforms or Sequence. Compare {exported} and {source}")
    for script in (work / "ClockS0/Content/Scripts").glob("*.lua"):
        if script.read_bytes() != (exported.parent / "_assets" / script.name).read_bytes():
            raise ValueError(f"Editor resolved a different Lua asset for {script.name}")


def private_editor(editor, runtime):
    """Copy the apphost beside its read-only dependencies so ScriptsSave and native caches are private."""
    executable = runtime / editor.name
    shutil.copy2(editor, executable)
    stage_shader_sources(runtime, ROOT)
    main_assembly = editor.with_suffix(".dll")
    shutil.copy2(main_assembly, runtime / main_assembly.name)
    for dep in editor.parent.iterdir():
        if dep == main_assembly:
            continue
        # P/Invoke resolves additional entry points lazily. An editor/test build
        # may replace the deployed dylib mid-run; keep one engine image for
        # every import, including the historical PrimalEngine alias.
        if dep.name == "libPrimalEngine.dylib" and (editor.parent / "libEngineDLL.dylib").is_file():
            (runtime / dep.name).symlink_to("libEngineDLL.dylib")
            continue
        if dep.name in ("libEngineDLL.dylib", "libContentTools.dylib"):
            shutil.copy2(dep, runtime / dep.name)
            continue
        if dep.suffix in (".dylib", ".dll", ".json", ".so") or dep.name in ("shaders", "assets", "runtimes"):
            (runtime / dep.name).symlink_to(dep)
    return executable
