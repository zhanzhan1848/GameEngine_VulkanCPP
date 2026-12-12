#!/usr/bin/env python3
"""Exercise Play and Stop through the real macOS editor viewport."""

import argparse
import json
import math
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import time

from PIL import Image, ImageChops
from e2e_sponza_light_render import mean_wall_blue

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Testing/RuntimeClockS0"))
from editor_fixture import private_editor


def check_lights(require, call, screenshot, authored, presets, window_input=None):
    spawn = next(entity for entity in authored if entity["name"] == "Player Init Point")
    floor = next(component["position"][1] for component in spawn["components"] if component["type"] == "Transform")
    require("entity.set-transform", entityGuid=spawn["entityGuid"], position=[8, floor, 0],
            rotationEuler=[0, math.pi / 2, 0])
    authored = require("scene.tree")["entities"]
    assert not call("run.cast-light")["ok"]

    def wait_for(predicate, seconds):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            state = require("run.launch", mode="surface")
            if predicate(state):
                return state
            time.sleep(.12)
        raise AssertionError(state)

    fixtures = {}
    for mode in presets:
        before = require("run.launch", mode="surface", renderPreset=mode)
        assert before["hudActive"] and before["mana"] == 100 and not before["lights"], before
        # Mode switches invalidate the viewport target. A capture can still contain
        # its initial clear color until the first Play frame is presented.
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            initial = screenshot(f"light-{mode}-before")
            with Image.open(initial) as image:
                if image.convert("RGB").getcolors(256) is None:
                    break
            time.sleep(.12)
        else:
            raise AssertionError(f"Preset {mode} never presented the Sponza viewport")
        assert require("run.cast-light")["queued"]
        lit = wait_for(lambda state: len(state["lights"]) == 1 and state["lights"][0]["landed"], 12)
        orb = lit["lights"][0]
        assert lit["mana"] == 80 and not lit["lightMessage"], lit
        assert 12.5 < orb["position"][0] < 13 and 0 < orb["position"][1] < .25, orb
        assert math.dist(lit["cameraPosition"], before["cameraPosition"]) < .001
        illuminated = screenshot(f"light-{mode}-on")
        expired = wait_for(lambda state: not state["lights"], 30)
        assert expired["mana"] == 80
        after = screenshot(f"light-{mode}-after")
        visual = list(map(mean_wall_blue, (initial, illuminated, after)))
        assert visual[1] > visual[0] + 2 and abs(visual[2] - visual[0]) < (visual[1] - visual[0]) * .6, (mode, visual)
        assert require("run.stop")["stopped"]
        assert require("scene.tree")["entities"] == authored
        fixtures[mode] = {"wallBlue": visual, "orb": orb}

    reset = require("run.launch", mode="surface", renderPreset=0)
    assert reset["mana"] == 100 and not reset["lights"] and not reset["lightMessage"]
    if window_input:
        window_input("focus")
        window_input("click", ".46", ".53")
        wait_for(lambda status: status["inputCaptured"], 5)
    spent = []
    for count, mana in enumerate((80, 60, 40, 20, 0), 1):
        if window_input:
            if count <= 2:
                window_input("key", "12", ".40" if count == 1 else ".05")  # Q
            else:
                if count == 3:
                    window_input("key", "53", ".05")  # Esc
                    released = wait_for(lambda status: not status["inputCaptured"], 5)
                window_input("click", ".676", ".310")  # Default layout, top-right HUD button
        else:
            assert require("run.cast-light")["queued"]
        state = wait_for(lambda state: state["mana"] == mana, 6)
        assert len(state["lights"]) == count, state
        if window_input and count >= 3:
            assert not state["inputCaptured"]
            for position in ("cameraPosition", "playerPosition"):
                assert math.dist(state[position], released[position]) < .002, state
        spent.append(state)
    if window_input:
        window_input("click", ".676", ".310")
    else:
        assert require("run.cast-light")["queued"]
    rejected = wait_for(lambda state: state["lightMessage"] == "蓝量不足", 6)
    assert rejected["mana"] == 0 and len(rejected["lights"]) == 5
    rejected_view = screenshot("light-rejected")
    if window_input:
        window_id = window_input("window")
        subprocess.run(["screencapture", "-x", "-o", "-l", window_id,
                        str(rejected_view.with_name("window-rejected.png"))], check=True)
    assert require("run.stop")["stopped"]
    assert not call("run.cast-light")["ok"]
    assert require("scene.tree")["entities"] == authored
    fresh = require("run.launch", mode="surface", renderPreset=0)
    assert fresh["hudActive"] and fresh["mana"] == 100 and not fresh["lights"]
    assert require("run.stop")["stopped"] and require("scene.tree")["entities"] == authored
    return {"presets": fixtures, "states": spent, "rejection": rejected, "nextPlay": fresh}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--editor", type=Path, default=ROOT / "Darwin/PrimalEditor_Avalonia/DebugEditor/PrimalEditor_Avalonia")
    parser.add_argument("--cli", type=Path, default=ROOT / "Darwin/PrimalCli/DebugEditor/primal")
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--interactive", action="store_true", help="Leave the test viewport open for up to five minutes for input checks")
    parser.add_argument("--lights", action="store_true", help="Check the Play HUD, point light, expiry and cleanup in the real viewport")
    parser.add_argument("--light-preset", type=int, choices=range(4), action="append",
                        help="Replay selected light presets without repeating the project fixtures")
    parser.add_argument("--physical-input", action="store_true",
                        help="Focus the isolated macOS editor and cast with two Q presses and three HUD clicks")
    parser.add_argument("--open-air", action="store_true", help="Unload Sponza and cast in a scene with only a footing")
    parser.add_argument("--project-overrides", action="store_true", help="Load the project's own Lua, HUD and orb prefab")
    args = parser.parse_args()
    output = args.output.resolve()
    project = args.project.resolve()
    if args.lights and not args.light_preset:
        for case in ("open-air", "project-overrides"):
            subprocess.run([sys.executable, str(Path(__file__).resolve()), f"--{case}", "--project", str(project),
                            "--editor", str(args.editor.resolve()), "--engine", str(args.engine.resolve()),
                            "--cli", str(args.cli.resolve()), "--output", str(output / case)], check=True)
    if args.project_overrides:
        fixture = output / "project"
        kit = fixture / "Content/DefaultPlay"
        kit.mkdir(parents=True)
        shutil.copytree(project.parent / "Scenes", fixture / "Scenes")
        (kit.parent / "Sponza").symlink_to(project.parent / "Content/Sponza", target_is_directory=True)
        stock = ROOT / "PrimalEditor_Avalonia/Assets/DefaultPlay"
        rules = (stock / "DefaultPlay.lua").read_text().replace("mana = 100", "mana = 75").replace("castCost = 20", "castCost = 15")
        (kit / "DefaultPlay.lua").write_text(rules)
        (kit / "DefaultPlay.pui.json").write_text((stock / "DefaultPlay.pui.json").read_text().replace("#4BB9F4FF", "#EE33BCFF"))
        shutil.copy2(stock / "LightOrb.prefab", kit)
        shutil.copy2(project, fixture)
        project = fixture / project.name
    if args.open_air:
        output.mkdir(parents=True, exist_ok=True)
        scene_id = json.loads(project.read_text(encoding="utf-8"))["DefaultScene"]
        source = project.parent / "Scenes" / f"{scene_id}.scene"
        doc = json.loads(source.read_text(encoding="utf-8"))
        step = next(entity for entity in doc["Entities"] if entity["Name"] == "Gallery Stone Step")
        marker = next(entity for entity in doc["Entities"] if entity["Name"] == "Player Init Point")
        transform = step["Components"][0]["Data"]
        marker["Components"][0]["Data"].update(PositionX=transform["PositionX"], PositionZ=transform["PositionZ"],
                                              PositionY=transform["PositionY"] + transform["ScaleY"] * .5)
        doc.update({"$id": "61a0d98e-3809-446f-b8b9-961bfd68f891", "Name": "Open air", "Entities": [step, marker]})
        (output / "open-air.scene").write_text(json.dumps(doc), encoding="utf-8")
    app = output / "app"
    if args.physical_input:
        bundle = output / "Sponza Input Test.app/Contents"
        bundle.mkdir(parents=True)
        with (bundle / "Info.plist").open("wb") as plist:
            plistlib.dump({"CFBundleExecutable": args.editor.name, "CFBundleIdentifier": "com.primal.sponza-input-test",
                           "CFBundleName": "Sponza Input Test", "CFBundlePackageType": "APPL",
                           "NSHighResolutionCapable": True}, plist)
        app = bundle / "MacOS"
        subprocess.run(["swiftc", str(Path(__file__).with_name("sponza_window_input.swift")),
                        "-o", str(output / "window-input")], check=True)
    app.mkdir(parents=True)
    editor_source = args.editor.resolve()
    editor = private_editor(editor_source, app)
    shutil.copy2(args.engine, app / "libEngineDLL.dylib")
    packaged_content = editor_source.parent / "Content"
    if (packaged_content / "DefaultPlay").is_dir():
        (app / "Content").symlink_to(packaged_content, target_is_directory=True)
    prefs = output / "prefs"
    for folder in ("config", "data", "cache", "Library/Application Support", "Library/Preferences"):
        (prefs / folder).mkdir(parents=True)
    env = dict(os.environ, PRIMAL_OPEN_PROJECT=str(project), PRIMAL_REPO_ROOT=str(ROOT),
               PRIMAL_SHADER_ROOT=str(app), XDG_CONFIG_HOME=str(prefs / "config"),
               XDG_DATA_HOME=str(prefs / "data"), XDG_CACHE_HOME=str(prefs / "cache"),
               CFFIXED_USER_HOME=str(prefs), DOTNET_CLI_HOME=str(prefs), PRIMAL_TONE_ADAPT="0", PRIMAL_TONE_EV="0")
    if args.project_overrides:
        env["PRIMAL_DEFAULT_PLAY_CONTENT"] = str(args.project.resolve().parent / "Content/DefaultPlay")
    with (output / "editor.log").open("wb") as log:
        proc = subprocess.Popen([editor], cwd=app, env=env, stdout=log, stderr=subprocess.STDOUT)
        try:
            (output / "pid").write_text(str(proc.pid))
            sockets = [root / ".primal" / f"editor-{proc.pid}.sock" for root in (Path.home(), prefs)]

            def call(verb, **parameters):
                result = subprocess.run([str(args.cli.resolve()), "--socket", str(socket), "--timeout", "50000",
                                         verb, json.dumps(parameters)], env=env, capture_output=True,
                                        text=True, timeout=55, check=False)
                with (output / "commands.log").open("a", encoding="utf-8") as trace:
                    print(verb, result.stdout, result.stderr, file=trace)
                if not result.stdout:
                    raise RuntimeError(f"{verb} {parameters} exited {result.returncode}: {result.stderr}")
                return json.loads(result.stdout)

            def require(verb, **parameters):
                response = call(verb, **parameters)
                if not response["ok"]:
                    raise RuntimeError(f"{verb}: {response}")
                return response["data"]

            def screenshot(name):
                path = output / f"{name}.png"
                require("editor.screenshot", path=str(path))
                return path

            def start(preset):
                play = require("run.launch", mode="surface", renderPreset=preset)
                assert play["playerEntityId"] != play["cameraEntityId"]
                assert play["cameraPosition"][2] < play["playerPosition"][2] - 0.5, play
                assert abs(play["cameraPosition"][0] - play["playerPosition"][0]) < 0.01, play
                assert math.dist(play["playerPosition"], play["cameraPosition"]) > 1.0, play
                return play

            deadline = time.monotonic() + 90
            while time.monotonic() < deadline and proc.poll() is None:
                socket = next((path for path in sockets if path.exists()), None)
                if socket is not None:
                    ping = call("editor.ping")
                    if ping.get("data", {}).get("engineInitialized") and ping["data"].get("scene") == "Sponza":
                        break
                time.sleep(0.25)
            else:
                raise RuntimeError("Sponza did not load in the isolated editor")

            initial = require("scene.tree")["entities"]
            if args.project_overrides:
                marker = next(entity for entity in initial if entity["name"] == "Player Init Point")
                floor = next(c["position"][1] for c in marker["components"] if c["type"] == "Transform")
                require("entity.set-transform", entityGuid=marker["entityGuid"], position=[8, floor, 0],
                        rotationEuler=[0, math.pi / 2, 0])
                launched = require("run.launch", mode="surface", renderPreset=0)
                assert launched["hudActive"] and launched["mana"] == 75, launched
                assert require("run.cast-light")["queued"]
                deadline = time.monotonic() + 60
                while time.monotonic() < deadline:
                    cast = require("run.launch", mode="surface")
                    if cast["lights"] and cast["lights"][0]["landed"]:
                        break
                    time.sleep(.15)
                assert cast["mana"] == 60 and len(cast["lights"]) == 1 and cast["lights"][0]["landed"], cast
                with Image.open(screenshot("custom-hud")) as shot:
                    pixels = shot.convert("RGB").crop((0, 0, shot.width // 2, shot.height // 3))
                    count = sum(n for n, (r, g, b) in pixels.getcolors(pixels.width * pixels.height)
                                if abs(r - 238) + abs(g - 51) + abs(b - 188) < 6)
                    assert count > 25, count
                assert require("run.stop")["stopped"]
                prefab = json.loads((kit / "LightOrb.prefab").read_text())
                lamp = next(c for c in prefab["Entities"][0]["Components"] if c["$type"] == "light")
                lamp["Data"]["LightType"] = 0
                (kit / "LightOrb.prefab").write_text(json.dumps(prefab))
                invalid = call("run.launch", mode="surface")
                assert not invalid["ok"] and "光球 Prefab" in str(invalid), invalid
                (output / "summary.json").write_text(json.dumps({"cast": cast, "hudPixels": count, "invalidPrefab": invalid},
                                                      ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                return
            if args.open_air:
                assert require("run.launch", mode="surface", renderPreset=0)["hasCharacter"]
                assert require("run.stop")["stopped"]
                require("scene.load", path=str(output / "open-air.scene"))
                assert require("editor.ping")["scene"] == "Open air"
                initial = require("scene.tree")["entities"]
                assert {entity["name"] for entity in initial} == {"Player Init Point", "Gallery Stone Step"}
                assert require("run.launch", mode="surface", renderPreset=0)["hasCharacter"]
                assert require("run.cast-light")["queued"]
                deadline = time.monotonic() + 8
                while time.monotonic() < deadline:
                    miss = require("run.launch", mode="surface")
                    if miss["lightMessage"] or miss["lights"]:
                        break
                    time.sleep(.1)
                assert miss["lightMessage"] == "请瞄准可碰撞的建筑表面" and miss["mana"] == 100 and not miss["lights"], miss
                screenshot("open-air-rejected")
                assert require("run.stop")["stopped"] and require("scene.tree")["entities"] == initial
                (output / "summary.json").write_text(json.dumps(miss, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                return
            if args.lights or args.light_preset or args.physical_input:
                def input_event(*args):
                    return subprocess.check_output([str(output / "window-input"), str(proc.pid), str(editor), *args],
                                                   text=True, timeout=10).strip()

                presets = args.light_preset or (range(4) if args.lights else ())
                summary = check_lights(require, call, screenshot, initial, presets,
                                       input_event if args.physical_input else None)
                (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
                                                     encoding="utf-8")
                return
            assert not any(component["type"] == "Camera" for entity in initial for component in entity["components"])
            summary = {"withoutAuthorCamera": start(0), "presets": {}}
            assert not require("sim.status")["running"]
            screenshot("no-author-camera")
            assert require("run.stop")["stopped"]
            assert require("sim.play")["running"] and require("sim.status")["running"]
            assert not require("run.stop")["stopped"] and not require("sim.pause")["running"]
            assert require("scene.tree")["entities"] == initial

            author = require("entity.create", kind="Camera", name="Author One",
                             position=[0, 2, 5], rotationEuler=[-0.12, 0, 0])
            require("entity.create", kind="Camera", name="Author Two", position=[1, 3, 0])
            require("sequence.new", name="Author Cameras", durationFrames=24)
            require("sequence.add-camera-cut", startFrame=0, endFrame=24, cameraEntityGuid=author["entityGuid"])
            require("sequence.set-frame", frame=0)
            before = screenshot("author-before-play")
            authored = require("scene.tree")["entities"]
            for preset in range(4):
                play = start(preset)
                repeat = require("run.launch", mode="surface")
                assert (play["playerEntityId"], play["cameraEntityId"]) == (repeat["playerEntityId"], repeat["cameraEntityId"])
                screenshot(f"preset-{preset}")
                assert require("run.stop")["stopped"] and not require("run.stop")["stopped"]
                assert require("scene.tree")["entities"] == authored
                summary["presets"][preset] = play
                if preset == 0:
                    after = screenshot("author-after-play")
                    with Image.open(before) as first, Image.open(after) as second:
                        assert ImageChops.difference(first.convert("RGB"), second.convert("RGB")).getbbox() is None

            spawn = next(entity for entity in authored if entity["name"] == "Player Init Point")
            authored_origin = next(component["position"] for component in spawn["components"]
                                   if component["type"] == "Transform")
            origin = summary["withoutAuthorCamera"]["playerPosition"]
            clear_eye = summary["withoutAuthorCamera"]["cameraPosition"]
            offset = (1.1, 0, 4.0)
            beside_column = [p + d for p, d in zip(origin, offset)]
            unobstructed_eye = [p + d for p, d in zip(clear_eye, offset)]
            require("entity.set-transform", entityGuid=spawn["entityGuid"], position=beside_column)
            blocked = require("run.launch", mode="surface", renderPreset=0)
            assert math.dist(blocked["playerPosition"], beside_column) < 1e-4
            assert math.dist(blocked["cameraPosition"], unobstructed_eye) > 0.15, blocked
            screenshot("column-camera")
            assert require("run.stop")["stopped"]
            require("entity.set-transform", entityGuid=spawn["entityGuid"], position=authored_origin)
            restored = start(0)
            assert math.dist(restored["cameraPosition"], clear_eye) < 1e-4
            assert require("run.stop")["stopped"]
            assert require("scene.tree")["entities"] == authored
            summary["columnCamera"] = blocked
            summary["returnToCourtyard"] = restored
            if restored.get("hasCharacter"):
                assert restored["grounded"] and restored["animationClip"] == 1
                for label, x, z, hint in (("insideColumn", 1.50, 2.06, "净空不足"),
                                           ("offGround", 0, 15, "没有可站立的落脚面")):
                    require("entity.set-transform", entityGuid=spawn["entityGuid"], position=[x, authored_origin[1], z])
                    failed = call("run.launch", mode="surface", renderPreset=0)
                    assert not failed["ok"] and hint in failed["error"]["hint"], failed
                    assert not require("run.stop")["stopped"]
                    summary[label] = failed["error"]
                require("entity.set-transform", entityGuid=spawn["entityGuid"], position=authored_origin)
                assert require("scene.tree")["entities"] == authored
                assert start(0)["hasCharacter"] and require("run.stop")["stopped"]
            (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
            if args.interactive:
                (output / "socket").write_text(str(socket))
                (output / "ready").touch()
                deadline = time.monotonic() + 300
                while not (output / "finish").exists() and time.monotonic() < deadline and proc.poll() is None:
                    time.sleep(0.25)
        finally:
            proc.terminate()
            proc.wait(timeout=15)


if __name__ == "__main__":
    main()
