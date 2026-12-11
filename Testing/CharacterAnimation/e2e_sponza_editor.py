#!/usr/bin/env python3
"""Exercise Play and Stop through the real macOS editor viewport."""

import argparse
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

from PIL import Image, ImageChops

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Testing/RuntimeClockS0"))
from editor_fixture import private_editor


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--editor", type=Path, default=ROOT / "Darwin/PrimalEditor_Avalonia/DebugEditor/PrimalEditor_Avalonia")
    parser.add_argument("--cli", type=Path, default=ROOT / "Darwin/PrimalCli/DebugEditor/primal")
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--interactive", action="store_true", help="Leave the test viewport open for up to five minutes for input checks")
    args = parser.parse_args()
    output = args.output.resolve()
    app = output / "app"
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
    env = dict(os.environ, PRIMAL_OPEN_PROJECT=str(args.project.resolve()), PRIMAL_REPO_ROOT=str(ROOT),
               PRIMAL_SHADER_ROOT=str(app), XDG_CONFIG_HOME=str(prefs / "config"),
               XDG_DATA_HOME=str(prefs / "data"), XDG_CACHE_HOME=str(prefs / "cache"),
               CFFIXED_USER_HOME=str(prefs), DOTNET_CLI_HOME=str(prefs), PRIMAL_TONE_ADAPT="0", PRIMAL_TONE_EV="0")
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
