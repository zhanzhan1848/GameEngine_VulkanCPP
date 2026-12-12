#!/usr/bin/env python3
"""Assert that each real raster path draws the animated robot inside the pinned Sponza sample."""

import argparse
import json
import os
from pathlib import Path
import struct
import subprocess

from PIL import Image, ImageChops


def sponza_geometry(project):
    rows = []
    for path in sorted((project / "Content/Sponza").glob("*.mesh")):
        slots = ''.join(f'tex {pin - 4} "{p.as_posix()}"\n' for pin in range(4, 7)
                        if (p := path.with_name(f"{path.stem}-{pin}.texture")).is_file())
        rows.append(f'entity\nname "{path.stem}"\nmesh "{path.as_posix()}"\n{slots}end\n')
    return ''.join(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--backend", choices=("metal", "vulkan", "d3d12"), required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    project = args.project.resolve()
    work = args.output.resolve()
    work.mkdir(parents=True, exist_ok=True)
    player = args.player.resolve()
    scene_id = json.loads((project / "Sponza.primal").read_text())["DefaultScene"]
    entities = json.loads((project / "Scenes" / f"{scene_id}.scene").read_text())["Entities"]
    spawn = next(e for e in entities if e["Name"] == "Player Init Point")
    ground = spawn["Components"][0]["Data"]["PositionY"]
    sun = next(e for e in entities if e["Name"] == "Sun")
    sun_pitch = sun["Components"][0]["Data"]["RotationX"]
    sun_intensity = sun["Components"][1]["Data"]["Intensity"]
    fixed = (f'# primal-runtime-scene v2\nscene "Sponza Play"\nentity\nname "Main"\n'
             f'pos 0 {ground + 1.31} -2.34\nrot -0.16 3.14159265 0\ncamera 0 48 0.05 500 1\nend\n'
             f'entity\nname "Sun"\nrot {sun_pitch} 0 0\nlight 0 {sun_intensity} 1 1 1 60 0 0 1 v2_rad_half 0 1\nend\n'
             'entity\nname "Courtyard Light"\npos -2 3 -2\nlight 1 45 1 1 1 10 0 0 1 v2_rad_half 0 1\nend\n')
    fixed += sponza_geometry(project)
    robot = (project / "Content/DefaultPlay/robot_v1_play").as_posix()
    mesh = f'entity\nname "Player"\npos 0 {ground} 0\nmesh "{robot}.mesh"\n'
    for pin, name in enumerate(("albedo", "normal", "orm")):
        texture = (project / "Content/DefaultPlay" / f"{name}.texture").as_posix()
        mesh += f'tex {pin} "{texture}"\n'
    for case, body in {"empty": "", "bind": mesh + 'end\n',
                       "walk": mesh + f'animation "{robot}.skel" "{robot}.anims" 0 1 1\nend\n'}.items():
        (work / f"{case}.primalrun").write_text(fixed + body, encoding="utf-8")

    results = {}
    for mode in range(4):
        for case in ("empty", "bind", "walk"):
            name = f"{args.backend}-{mode}-{case}"
            output = work / name
            command = [str(player), "--backend", args.backend, "--scene", str(work / f"{case}.primalrun"),
                       "--mode", str(mode), "--editor-mode", str(int(mode == 0)), "--offscreen", "--fixed",
                       "--width", "320", "--height", "240", "--record", str(output),
                       "--record-frames", "2", "--record-every", "20"]
            env = dict(os.environ, PRIMAL_TONE_ADAPT="0", PRIMAL_TONE_EV="0",
                       PRIMAL_TEST_PLAYER_GRAPH_ENTRY="scene-camera")
            if mode == 0:
                # Match the editor's multi-light forward renderer in the Player fixture.
                env["PRIMAL_WORLD_LIGHTS"] = "1"
            else:
                env.update(LUMEN_COMPARE_DIR=str(output / "passes"), LUMEN_COMPARE_FRAMES="21",
                           LUMEN_COMPARE_PASSES="DeferredLighting,ShadowFilter,LumenSSAO,FusionIndirect")
            with (work / f"{name}.log").open("wb") as log:
                subprocess.run(command, cwd=work, env=env,
                               stdout=log, stderr=subprocess.STDOUT, timeout=180, check=True)

        def compare(a, b):
            paths = [work / f"{args.backend}-{mode}-{case}" / "frame_0001.png" for case in (a, b)]
            with Image.open(paths[0]) as first, Image.open(paths[1]) as second:
                crop = ImageChops.difference(first.convert("RGB"), second.convert("RGB")).crop((106, 35, 214, 205))
            red, green, blue = crop.split()
            return sum(ImageChops.lighter(ImageChops.lighter(red, green), blue).histogram()[6:])

        results[mode] = {"bindPixels": compare("bind", "empty"), "walkPixels": compare("walk", "empty"),
                         "posePixels": compare("walk", "bind")}
        assert min(results[mode].values()) >= 100, f"Missing robot or deformation in preset {mode}"
        if mode:
            captures = {}
            for case in ("bind", "walk"):
                folder = work / f"{args.backend}-{mode}-{case}" / "passes/frame-21"
                capture = json.loads((folder / "capture.json").read_text())
                assert capture["complete"], folder
                captures[case] = {r["name"]: (folder / r["file"]).read_bytes()
                                  for r in capture["resources"] if r["status"] == "captured"}
            walk = captures["walk"]
            bind = captures["bind"]
            assert walk["DeferredOutput"] != bind["DeferredOutput"], "Deferred output did not change with the robot pose"
            assert ("ShadowVisibility" in walk) == (mode >= 2), "Shadow execution does not match the preset"
            assert ("LumenSSAO_Filter" in walk) == (mode >= 2), "SSAO execution does not match the preset"
            if mode >= 2:
                visibility = walk["ShadowVisibility"]
                assert min(visibility) <= 32 and max(visibility) >= 223, "Missing lit or shadowed receivers"
                shadow_pixels = sum(a != b for y in range(75, 105)
                                    for a, b in zip(visibility[y * 160 + 44:y * 160 + 116],
                                                    bind["ShadowVisibility"][y * 160 + 44:y * 160 + 116]))
                assert shadow_pixels >= 20, f"Only {shadow_pixels} moving shadow pixels near the robot's feet"
                assert walk["LumenSSAO_Filter"] != bind["LumenSSAO_Filter"], "SSAO did not respond to the animated geometry"
                results[mode]["movingShadowPixelsNearFeet"] = shadow_pixels
            indirect_pixels = sum(max(r, g, b) > 1e-4 for r, g, b, _ in struct.iter_unpack("<4e", walk["FusionIndirect"]))
            assert (indirect_pixels >= 100) if mode == 3 else (indirect_pixels == 0), "Indirect light does not match the preset"
            results[mode]["indirectPixels"] = indirect_pixels
        print(f"{args.backend} preset {mode}: {results[mode]}", flush=True)
    (work / "summary.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
