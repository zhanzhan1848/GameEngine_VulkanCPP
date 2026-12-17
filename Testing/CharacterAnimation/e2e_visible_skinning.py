#!/usr/bin/env python3
"""Verify visible default-robot poses in Player's GPU-skinned editor renderer."""

import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--backend", choices=("metal", "vulkan", "d3d12"), required=True)
    parser.add_argument("--robot", type=Path, required=True, help="Cooked asset prefix with mesh, skel and anims")
    parser.add_argument("--run-anims", type=Path, required=True, help="Separately cooked running clip applied to the body rig")
    args = parser.parse_args()
    player = args.player.resolve()
    prefix = args.robot.resolve().as_posix()
    run_anims = args.run_anims.resolve().as_posix()

    with tempfile.TemporaryDirectory(prefix="primal-skinning-") as tmp:
        work = Path(tmp)
        process_options = dict(cwd=work, env=dict(os.environ, PRIMAL_TONE_ADAPT="0", PRIMAL_TONE_EV="0"),
                               encoding="utf-8", errors="replace", stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=120)
        camera_light = (
            '# primal-runtime-scene v2\nscene "Skinning"\n'
            'entity\nname "Camera"\npos 0 0.9 -3.4\ncamera 0 48 0.05 500 1\nend\n'
            'entity\nname "White key"\npos -1 1.9 -2\n'
            'light 1 40 1 1 1 10 0 0 1 v2_rad_half 0 1\nend\n'
        )
        mesh = f'entity\nname "Robot"\nmesh "{prefix}.mesh"\n'
        animation = f'animation "{prefix}.skel"'
        assets = {"empty": camera_light, "bind": camera_light + mesh + "end\n"}
        for clip, name in enumerate(("walk", "idle", "airborne", "land", "wave", "scan", "cast", "run")):
            assets[name] = camera_light + mesh + f'{animation} "{prefix}.anims" {clip} 1 1\nend\n'
        assets["standalone_run"] = camera_light + mesh + f'{animation} "{run_anims}" 0 1 1\nend\n'
        for case, scene in assets.items():
            package = work / (case + ".primalrun")
            package.write_text(scene, encoding="utf-8")
            record = work / case
            command = [
                str(player), "--backend", args.backend, "--scene", str(package),
                "--mode", "0", "--editor-mode", "1", "--offscreen", "--fixed",
                "--width", "320", "--height", "240", "--dryrun", "21",
                "--record", str(record), "--record-frames", "2", "--record-every", "20",
            ]
            result = subprocess.run(command, **process_options)
            log = f"{args.backend}/{case}\n{result.stdout}"
            if result.returncode:
                raise RuntimeError(f"Player returned {result.returncode}\n{log}")
            first, later = ((record / f"frame_{i:04}.png").read_bytes() for i in range(2))
            if case == "empty":
                empty = later
            elif case == "bind":
                assert first == later, f"Static robot changed with a fixed camera and light\n{log}"
                if later == empty and args.backend == "d3d12":
                    diagnostic = subprocess.run([*command, "--debug"], **process_options)
                    log += f"\nD3D12 debug layer (exit {diagnostic.returncode})\n{diagnostic.stdout}"
                assert later != empty, f"Static robot is missing\n{log}"
                bind = later
            else:
                assert first != empty and later != empty, f"Animated robot is missing\n{log}"
                assert first != later, f"Pose did not change over 20 steps\n{log}"
                assert later != bind, f"Still showing the bind pose\n{log}"
                if case == "standalone_run":
                    assert later == (work / "run/frame_0001.png").read_bytes(), "Merged run differs from Meshy run"
    print(f"{args.backend}: all eight robot clips visible, merged run matches standalone run")


if __name__ == "__main__":
    main()
