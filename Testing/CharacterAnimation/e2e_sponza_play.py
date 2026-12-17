#!/usr/bin/env python3
"""Assert that each real raster path draws the animated robot inside the pinned Sponza sample."""

import argparse
import json
import os
from pathlib import Path
import struct
import subprocess

from PIL import Image, ImageChops, ImageStat


def sponza_geometry(project):
    rows = []
    for path in sorted((project / "Content/Sponza").glob("*.mesh")):
        slots = ''.join(f'tex {pin - 4} "{p.as_posix()}"\n' for pin in range(4, 7)
                        if (p := path.with_name(f"{path.stem}-{pin}.texture")).is_file())
        rows.append(f'entity\nname "{path.stem}"\nmesh "{path.as_posix()}"\n{slots}end\n')
    return ''.join(rows)


def check_plant_cutouts(player, backend, project, work):
    # Only child 281 (thorn) and 369 (vase plant) face this camera. Neither
    # is its model's first submesh. The opaque wall makes holes measurable.
    scene = '''# primal-runtime-scene v2
scene "Plant cutouts"
entity
name "Main"
pos 1.2 1 -0.5
rot 0 3.14159265 0
camera 0 54 0.05 100 1
end
entity
name "Lamp"
pos 1.2 1 -0.2
light 1 1000 1 1 1 10 0 0 1 v2_rad_half 0 1
end
entity
name "Wall"
pos 1.2 1 3
scl 8 5 0.1
builtin box
end
'''
    plants = {"wall": scene, "opaque": scene, "clipped": scene}
    for stem in ("sponza-00", "sponza-01"):
        mesh = project / "Content/Sponza" / f"{stem}.mesh"
        # The editor evaluates the technique on the model owner. Its
        # additional submeshes and the standalone Player use the TEXR tag.
        graph = json.loads(mesh.with_suffix(".material.material.graph.json").read_text(encoding="utf-8"))
        technique, = (graph["nodes"][link["from_node"]] for link in graph["connections"]
                      if link["to_node"] == 0 and link["to_pin"] == 7)
        assert technique["type"] == "ConstantFloat" and technique["params"]["value"] == 1, stem
        tagged = mesh.with_name(stem + "-4.texture")
        data = bytearray(tagged.read_bytes())
        offset = 40 + struct.unpack_from("<I", data, 8)[0] + 12
        flags, = struct.unpack_from("<I", data, offset)
        assert flags & 0x100 and not flags & 0x80, f"Expected alpha clip, not emission in {tagged}"
        struct.pack_into("<I", data, offset, flags & ~0x100)
        control = work / (stem + "-opaque.texture")
        control.write_bytes(data)
        for case, tex in (("opaque", control), ("clipped", tagged)):
            plants[case] += (f'entity\nname "{stem}"\nmesh "{mesh.as_posix()}"\n'
                             f'tex 0 "{tex.as_posix()}"\nend\n')

    stats = {}
    for mode in (0, 1):
        frames = {}
        for case, text in plants.items():
            output = work / f"plants-{mode}-{case}"
            path = output.with_suffix(".primalrun")
            path.write_text(text, encoding="utf-8")
            command = [str(player), "--backend", backend, "--scene", str(path), "--mode", str(mode),
                       "--editor-mode", str(int(mode == 0)), "--offscreen", "--fixed", "--dryrun", "2",
                       "--width", "320", "--height", "240", "--record", str(output),
                       "--record-frames", "1", "--record-every", "2"]
            env = dict(os.environ, PRIMAL_TONE_ADAPT="0", PRIMAL_TONE_EV="0", PRIMAL_WORLD_LIGHTS="1",
                       PRIMAL_TEST_PLAYER_GRAPH_ENTRY="scene-camera")
            with output.with_suffix(".log").open("wb") as log:
                subprocess.run(command, cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT,
                               timeout=180, check=True)
            with Image.open(output / "frame_0000.png") as image:
                frames[case] = image.convert("RGB")

        # Some offscreen targets return bottom first. Require both separated
        # silhouettes, including visible leaves and newly revealed wall pixels.
        stats[mode] = []
        for y in (0, 120):
            box = (85, y + 3, 235, y + 117)
            masks = {}
            for case in ("opaque", "clipped"):
                r, g, b = ImageChops.difference(frames[case], frames["wall"]).crop(box).split()
                masks[case] = ImageChops.lighter(ImageChops.lighter(r, g), b).point(lambda v: 255 if v > 12 else 0)
            visible = masks["clipped"].histogram()[255]
            revealed = ImageChops.subtract(masks["opaque"], masks["clipped"]).histogram()[255]
            stats[mode].append({"visible": visible, "revealed": revealed})
            assert min(visible, revealed) >= 50, f"{backend} preset {mode} plant cutout failed: {stats[mode]}"
    print(f"{backend} plant cutouts: {stats}", flush=True)
    (work / "plants.json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")


def gallery_metrics(image):
    # Fixed 640x400 view along +X. Keep each side separate: a blacked-out
    # arcade must not be hidden by the brightly lit fabric opposite it.
    assert image.size == (640, 400), image.size
    rgb = image.convert("RGB")
    coverage, failed = {}, []
    for name, box, channel, minimum in (
        ("leftGreenCurtain", (7, 131, 122, 318), 1, .49),
        ("rightBlueCurtain", (470, 130, 599, 318), 2, .56),
        ("leftRedCurtain", (168, 154, 205, 247), 0, .78),
        ("rightGreenCurtain", (404, 151, 428, 250), 1, .46),
        ("upperGreen", (145, 24, 184, 83), 1, .74),
        ("upperBlue", (215, 74, 236, 111), 2, .53),
        ("upperRed", (409, 19, 443, 76), 0, .78),
        ("upperRightGreen", (382, 80, 396, 110), 1, .52),
    ):
        tile = rgb.crop(box)
        channels = tile.split()
        others = ImageChops.lighter(channels[(channel + 1) % 3], channels[(channel + 2) % 3])
        chroma = ImageChops.subtract(channels[channel], others)
        visible = ImageChops.multiply(channels[channel].point(lambda c: 255 if c > 42 else 0), chroma)
        fraction = sum(visible.histogram()[14:]) / (tile.width * tile.height)
        coverage[name] = round(fraction, 4)
        if fraction < minimum:
            failed.append(name)

    # Require the arch's dark inner rim and its lit opening. Both stone
    # shafts must stand out from the capitals and the floor at their feet.
    gray = rgb.convert("L")
    luma = {}
    for name, box in {
        "archRim": (300, 135, 327, 142), "archOpening": (298, 149, 328, 157),
        "leftArcade": (148, 103, 170, 141), "rightArcade": (429, 100, 449, 134),
        "leftCapital": (133, 197, 155, 231), "rightCapital": (437, 197, 459, 231),
        "leftColumn": (133, 234, 156, 306), "rightColumn": (437, 234, 459, 306),
        "leftFloor": (136, 326, 154, 352), "rightFloor": (437, 326, 458, 352),
        "robot": (309, 235, 330, 274), "aisle": (370, 282, 392, 309),
    }.items():
        luma[name] = round(ImageStat.Stat(gray.crop(box)).mean[0], 2)
    hist = gray.histogram()
    if sum(hist[:9]) > .3 * sum(hist) or sum(hist[245:]) > .1 * sum(hist):
        failed.append("exposure")
    if luma["archOpening"] < luma["archRim"] + 35:
        failed.append("centralArch")
    for side in ("left", "right"):
        if luma[side + "Arcade"] < 48:
            failed.append(side + "Arcade")
        shaft = luma[side + "Column"]
        if not (shaft >= 27 and luma[side + "Capital"] + 7 <= shaft <= luma[side + "Floor"] - 24):
            failed.append(side + "Column")
    if luma["aisle"] - luma["robot"] < 28:
        failed.append("idleRobot")
    return {"colorCoverage": coverage, "meanLuma": luma, "failed": failed}


def check_gallery(player, backend, work, entities, geometry, robot, mesh):
    scene = ('# primal-runtime-scene v2\nscene "Sponza gallery"\nentity\nname "Main"\n'
             'pos -3.095676 2.1744404 0\nrot -0.065 4.712389 0\ncamera 0 60 0.05 500 1\nend\n')
    lights = []
    spawn = None
    for entity in entities:
        if not entity["IsEnabled"]:
            continue
        parts = {item["$type"]: item["Data"] for item in entity["Components"]}
        transform = parts["transform"]
        position = " ".join(str(transform.get("Position" + axis, 0)) for axis in "XYZ")
        rotation = " ".join(str(transform.get("Rotation" + axis, 0)) for axis in "XYZ")
        pose = f"pos {position}\nrot {rotation}\n"
        if entity["Name"] == "Player Init Point":
            assert abs(transform["RotationY"] - 1.57079633) < .001, "Expected the long-axis spawn"
            spawn = pose
        if "light" not in parts or not parts["light"].get("IsEnabled", True):
            continue
        light = parts["light"]
        assert light["Photometric"], entity["Name"]
        lights.append(entity["Name"])
        scene += (f'entity\nname "{entity["Name"]}"\n{pose}'
                  f'light {light["LightType"]} {light["Intensity"]} {light["ColorR"]} {light["ColorG"]} '
                  f'{light["ColorB"]} {light.get("Range", 10)} 0 0 1 v2_rad_half '
                  f'{int(light["CastShadow"])} {int(light.get("Photometric", False))}\nend\n')
    assert spawn and sum(name.startswith("Arcade Light ") for name in lights) == 3, lights
    scene += (geometry + f'entity\nname "Player"\n{spawn}{mesh}'
              f'animation "{robot}.skel" "{robot}.anims" 1 1 1\nend\n')
    path = work / "gallery.primalrun"
    path.write_text(scene, encoding="utf-8")
    env = dict(os.environ, PRIMAL_TONE_ADAPT="0", PRIMAL_TONE_EV="0", PRIMAL_WORLD_LIGHTS="1",
               PRIMAL_TEST_PLAYER_GRAPH_ENTRY="scene-camera")
    failures = {}
    for mode in range(4):
        output = work / ("gallery" if mode == 0 else f"gallery-{mode}")
        command = [str(player), "--backend", backend, "--scene", str(path), "--mode", str(mode),
                   "--editor-mode", str(int(mode == 0)), "--offscreen", "--fixed", "--dryrun", "2",
                   "--width", "640", "--height", "400", "--record", str(output),
                   "--record-frames", "2", "--record-every", "1"]
        with output.with_suffix(".log").open("wb") as log:
            subprocess.run(command, cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=180, check=True)
        metrics = []
        for index in range(2):
            with Image.open(output / f"frame_{index:04d}.png") as image:
                metrics.append(gallery_metrics(image))
            if metrics[index]["failed"]:
                failures[mode, index] = metrics[index]["failed"]
        stats = {"backend": backend, "mode": mode, "lights": lights, **metrics[0], "nextFrame": metrics[1]}
        output.with_suffix(".json").write_text(json.dumps(stats, indent=2) + "\n", encoding="utf-8")
        print(f"{backend} gallery: {stats}", flush=True)
        if backend == "d3d12" and mode == 1 and any(m["failed"] for m in metrics):
            # Keep the cold run intact. Pass capture inserts extra copies and barriers.
            probe = work / "gallery-1-probe"
            command[command.index("--record") + 1] = str(probe)
            trace = dict(env, LUMEN_COMPARE_DIR=str(probe / "passes"), LUMEN_COMPARE_FRAMES="1,2",
                         LUMEN_COMPARE_PASSES="Culling.Result,DeferredLighting,FusionComposite",
                         PRIMAL_D3D12_FRAME_TRACE="1", PRIMAL_D3D12_UPLOAD_TRACE="1")
            with probe.with_suffix(".log").open("wb") as log:
                subprocess.run([*command, "--debug"], cwd=work, env=trace, stdout=log,
                               stderr=subprocess.STDOUT, timeout=180, check=True)
    assert not failures, f"{backend} gallery missing: {failures}"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--backend", choices=("metal", "vulkan", "d3d12"), required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--gallery-only", action="store_true", help="Render only the default long-axis gallery view")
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
    geometry = sponza_geometry(project)
    fixed += geometry
    robot = (project / "Content/DefaultPlay/robot_v1_play").as_posix()
    mesh = f'mesh "{robot}.mesh"\n'
    for pin, name in enumerate(("albedo", "normal", "orm")):
        texture = (project / "Content/DefaultPlay" / f"{name}.texture").as_posix()
        mesh += f'tex {pin} "{texture}"\n'
    check_gallery(player, args.backend, work, entities, geometry, robot, mesh)
    if args.gallery_only:
        return

    mesh = f'entity\nname "Player"\npos 0 {ground} 0\n' + mesh
    for case, body in {"empty": "", "bind": mesh + 'end\n',
                       "walk": mesh + f'animation "{robot}.skel" "{robot}.anims" 0 1 1\nend\n'}.items():
        (work / f"{case}.primalrun").write_text(fixed + body, encoding="utf-8")

    check_plant_cutouts(player, args.backend, project, work)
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
