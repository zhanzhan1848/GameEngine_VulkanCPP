#!/usr/bin/env python3
"""Check the HUD, a switched Sponza point light, and the indirect attachment on a native backend."""

import argparse
import json
import os
from pathlib import Path
import statistics
import struct
import subprocess

from PIL import Image, ImageStat

from e2e_sponza_play import sponza_geometry


def mean_wall_blue(path):
    with Image.open(path) as image:
        w, h = image.size
        wall = image.convert("RGB").crop((int(.34 * w), int(.30 * h), int(.44 * w), int(.49 * h)))
        return ImageStat.Stat(wall).mean[2]


def attachment(output, frame, name):
    directory = output / "passes" / f"frame-{frame}"
    capture = json.loads((directory / "capture.json").read_text())
    assert capture["complete"], capture
    item = next(item for item in capture["resources"] if item["name"] == name and item["status"] == "captured")
    return list(struct.iter_unpack("<4e", (directory / item["file"]).read_bytes()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--backend", choices=("metal", "vulkan", "d3d12"), required=True)
    parser.add_argument("--preset", type=int, choices=range(4), action="append")
    args = parser.parse_args()
    work = args.output.resolve()
    work.mkdir(parents=True, exist_ok=True)
    project = args.project.resolve()
    scene_id = json.loads((project / "Sponza.primal").read_text())["DefaultScene"]
    entities = json.loads((project / "Scenes" / f"{scene_id}.scene").read_text())["Entities"]
    sun = next(entity for entity in entities if entity["Name"] == "Sun")
    pitch = sun["Components"][0]["Data"]["RotationX"]
    intensity = sun["Components"][1]["Data"]["Intensity"]
    kit = project / "Content/DefaultPlay"
    prefab = kit / "LightOrb.prefab"
    assert (kit / "DefaultPlay.lua").is_file()
    orb = json.loads(prefab.read_text(encoding="utf-8"))["Entities"][0]
    components = {c["$type"]: c["Data"] for c in orb["Components"]}
    point = components["light"]
    assert point["LightType"] == 1 and point["UseEntityMeshAsEmitter"] and point["CastShadow"] and point["Photometric"]
    assert components["meshRenderer"]["BuiltinMesh"] == 1
    scale = " ".join(str(components["transform"]["Scale" + axis]) for axis in "XYZ")
    color = " ".join(str(point["Color" + channel]) for channel in "RGB")
    robot = (kit / "robot_v1_play").as_posix()
    scene = work / "wall-light.primalrun"
    def write_scene(path, energy, shadows, display_mesh=True, repeated=False):
        second = f'''entity
name "Second Orb"
builtin sphere
scl {scale}
pos 12.7419 0.1005 0
light 1 {energy} {color} {point["Range"]} 0 0 1 v5_point_mesh 1 1
end
''' if repeated else ""
        path.write_text(f'''# primal-runtime-scene v2
scene "Sponza Gallery Light"
entity
name "Camera"
pos 5.66 1.2884 0
rot -0.16 4.71238898 0
camera 0 48 0.05 500 1
end
entity
name "Sun"
rot {pitch} 0 0
light 0 {intensity} 1 1 1 60 0 0 1 v2_rad_half 0 1
end
entity
name "Landed Orb"
builtin sphere
scl {scale}
pos 12.7419 0.1005 0
light 1 0 {color} {point["Range"]} 0 0 1 {"v5_point_mesh" if display_mesh else "v2_rad_half"} {int(shadows)} 1
end
{second}entity
name "Player"
pos 8 -0.02506283 0
rot 0 1.57079633 0
mesh "{robot}.mesh"
tex 0 "{(kit / 'albedo.texture').as_posix()}"
tex 1 "{(kit / 'normal.texture').as_posix()}"
tex 2 "{(kit / 'orm.texture').as_posix()}"
animation "{robot}.skel" "{robot}.anims" 1 1 1
end
{sponza_geometry(project)}seqmeta 60 320
seqprop "Landed Orb" light intensity 5
seqkey 0 0 0
seqkey 25 0 0
seqkey 26 {energy} 0
seqkey 73 {energy} 0
seqkey 74 0 0
''', encoding="utf-8")
    write_scene(scene, point["Intensity"], True)
    hud = kit / "DefaultPlay.pui.json"
    results = {}
    for preset in args.preset or range(4):
        capture = work / f"preset-{preset}"
        opts = dict(os.environ, PRIMAL_TONE_ADAPT="0", PRIMAL_TONE_EV="0", PRIMAL_UI_NO_SYSTEM_FONT="1",
                    PRIMAL_TEST_PLAYER_GRAPH_ENTRY="scene-camera", PRIMAL_WORLD_LIGHTS="1")
        def render(source, destination, frames):
            if preset == 3:
                opts.update(LUMEN_COMPARE_DIR=str(destination / "passes"),
                            LUMEN_COMPARE_FRAMES="25,73,97,145,313" if frames == 313 else "73",
                            LUMEN_COMPARE_PASSES="DeferredLighting,FusionIndirect" if frames == 313 else "DeferredLighting")
            command = [str(args.player.resolve()), "--backend", args.backend, "--scene", str(source),
                       "--mode", str(preset), "--editor-mode", str(int(preset == 0)), "--offscreen", "--fixed",
                       "--width", "320", "--height", "240", "--dryrun", str(frames), "--ui-doc", str(hud),
                       "--record", str(destination), "--record-frames", str(1 + frames // 24), "--record-every", "24"]
            with destination.with_suffix(".log").open("wb") as log:
                subprocess.run(command, cwd=work, env=opts, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=300)

        render(scene, capture, 313 if preset == 3 else 97)
        before, lit, after = (capture / f"frame_{frame:04d}.png" for frame in (1, 3, 4))
        base, on, off = map(mean_wall_blue, (before, lit, after))
        with Image.open(capture / "frame_0000.png") as image:
            rgb = image.convert("RGB")
            mana = rgb.getpixel((49, 33))
            reticle = rgb.getpixel((160, 120))
        values = {"wallBlue": [base, on, off], "hudManaPixel": mana, "firstFrameReticle": reticle}
        assert max(abs(v - e) for v, e in zip(mana, (85, 233, 249))) <= 2, (preset, values)
        assert min(reticle) > 200, (preset, values)
        assert on > base + 4 and abs(off - base) < (on - base) * .5, (preset, values)
        if preset == 1:
            opaque = work / "control-opaque"
            source = opaque.with_suffix(".primalrun")
            write_scene(source, point["Intensity"], True, display_mesh=False)
            render(source, opaque, 73)
            blocked = mean_wall_blue(opaque / "frame_0003.png")
            values["opaqueShellBlue"] = blocked
            assert blocked - base < .5 * (on - base), values
            pair = work / "repeat-cast"
            source = pair.with_suffix(".primalrun")
            write_scene(source, point["Intensity"], True, repeated=True)
            render(source, pair, 73)
            values["repeatedShellBlue"] = mean_wall_blue(pair / "frame_0003.png")
            assert values["repeatedShellBlue"] > on, values
        if preset == 3:
            dark, unshadowed = work / "control-dark", work / "control-unshadowed"
            for dest, energy, shadows, frames in ((dark, 0, True, 313), (unshadowed, point["Intensity"], False, 73)):
                source = dest.with_suffix(".primalrun")
                write_scene(source, energy, shadows)
                render(source, dest, frames)
            direct, baseline, open_light = (attachment(dest, 73, "DeferredOutput")
                                            for dest in (capture, dark, unshadowed))
            # Fixed facade left of the carved doorway. Select occluded receivers
            # using direct lighting alone, before reading any indirect response.
            receivers = [i for y in range(40, 79) for i in range(320*y + 84, 320*y + 121)
                         if abs(direct[i][2] - baseline[i][2]) < .0002
                         and open_light[i][2] - baseline[i][2] > .003]
            assert len(receivers) >= 20, (preset, "missing occluded facade", len(receivers))
            gain = []
            for frame in (25, 73, 97, 145, 313):
                live, control = (attachment(dest, frame, "FusionIndirect") for dest in (capture, dark))
                gain.append(statistics.mean(live[i][2] - control[i][2] for i in receivers))
            values.update(occludedReceiverPixels=len(receivers), indirectBlueGain=gain)
            assert abs(gain[0]) < .0005 and gain[1] > .002 and abs(gain[2]) < .9 * gain[1], values
            assert abs(gain[4]) < .5 * gain[1] and abs(gain[4]) < abs(gain[3]) < abs(gain[2]), values
        results[preset] = values
        print(json.dumps({"preset": preset, **values}), flush=True)
    (work / "summary.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
