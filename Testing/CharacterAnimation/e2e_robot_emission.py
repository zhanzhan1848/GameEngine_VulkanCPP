"""Compare the three Play robot lamps with an identical untagged texture in low light."""

import argparse
import os
from pathlib import Path
import struct
import subprocess

from PIL import Image, ImageChops


def lamp_pixels(delta):
    red, green, blue = delta.split()
    # Exclude white specular highlights and small temporal differences.
    cyan = ImageChops.darker(green, blue).point(lambda n: 255 if n > 85 else 0)
    tint = ImageChops.subtract(blue, red).point(lambda n: 255 if n > 30 else 0)
    lamps = ImageChops.multiply(cyan, tint)
    boxes = [(344, 310, 400, 362), (400, 310, 456, 362), (354, 536, 446, 589)]
    counts = [lamps.crop(box).histogram()[255] for box in boxes]
    return counts, lamps.histogram()[255] - sum(counts)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--backend", choices=("metal", "vulkan", "d3d12"), required=True)
    parser.add_argument("--preset", type=int, choices=range(4), action="append")
    args = parser.parse_args()
    kit = args.project.resolve() / "Content/DefaultPlay"
    work = args.output.resolve()
    work.mkdir(parents=True, exist_ok=True)
    tagged = kit / "albedo.texture"
    control = work / "untagged.texture"
    data = bytearray(tagged.read_bytes())
    flags = 40 + struct.unpack_from("<I", data, 8)[0] + 12
    assert data[:4] == b"TEXR" and data[flags] & 0x80, "Cook the Play kit with the emission mask"
    data[flags] &= ~0x80
    control.write_bytes(data)

    def render(mode, texture):
        out = work / f"{mode}-{texture.stem}"
        scene = out.with_suffix(".primalrun")
        # Explicit faint lights prevent the player's no-light default sun.
        scene.write_text(f"""# primal-runtime-scene v2
scene "Robot lamps"
entity
name "Camera"
pos 0 1.57 -1.12
rot -0.017 3.14159265 0
camera 0 30 0.05 200 1
end
entity
name "Dim"
pos 1 3 -1
light 1 0.005 1 1 1 6 0 0 1 v2_rad_half 0 1
end
entity
name "Sun"
rot 0.4 2.6 0
light 0 0.00001 1 1 1 60 0 0 1 v2_rad_half 0 1
end
entity
name "Robot"
rot 0 3.14159265 0
mesh "{kit.as_posix()}/robot_v1_play.mesh"
tex 0 "{texture.as_posix()}"
tex 1 "{kit.as_posix()}/normal.texture"
tex 2 "{kit.as_posix()}/orm.texture"
animation "{kit.as_posix()}/robot_v1_play.skel" "{kit.as_posix()}/robot_v1_play.anims" 1 1 1
end
""", encoding="utf-8")
        command = [str(args.player.resolve()), "--backend", args.backend, "--scene", str(scene),
                   "--mode", str(mode), "--editor-mode", str(int(mode == 0)), "--offscreen", "--fixed",
                   "--width", "800", "--height", "864", "--dryrun", "2",
                   "--record", str(out), "--record-frames", "1", "--record-every", "2"]
        env = dict(os.environ, PRIMAL_TONE_ADAPT="0", PRIMAL_TONE_EV="0", PRIMAL_WORLD_LIGHTS="1",
                   PRIMAL_TEST_PLAYER_GRAPH_ENTRY="scene-camera")
        with out.with_suffix(".log").open("wb") as log:
            subprocess.run(command, cwd=work, env=env, stdout=log, stderr=subprocess.STDOUT,
                           check=True, timeout=180)
        with Image.open(out / "frame_0000.png") as frame:
            return frame.convert("RGB")

    failures = []
    for mode in args.preset or range(4):
        delta = ImageChops.subtract(render(mode, tagged), render(mode, control))
        counts, outside = lamp_pixels(delta)
        print(args.backend, mode, "eyes and chest", counts, "outside", outside)
        if min(counts[:2]) < 30 or counts[2] < 100 or outside >= 20:
            failures.append(f"preset {mode}: eyes and chest {counts}, outside {outside}")
    if failures:
        raise AssertionError(f"{args.backend} robot lamp placement failed: " + "; ".join(failures))


if __name__ == "__main__":
    main()
