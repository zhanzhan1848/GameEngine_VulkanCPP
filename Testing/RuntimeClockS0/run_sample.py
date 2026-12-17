#!/usr/bin/env python3
"""Run one macOS Player sample in a fresh sandbox and preserve its actual exit status."""

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def stage_shader_sources(runtime, repo):
    # Several Metal passes open sources relative to cwd, including the RHI
    # includes used by the forward pass. Stage only their source directories.
    for rel in ("Engine/Graphics/Metal/shaders", "Engine/Graphics/RHI/Shaders", "EngineTest/shaders"):
        staged = runtime / rel
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.symlink_to(repo / rel, target_is_directory=True)


def content_tools(runtime, player):
    library = runtime / "libContentTools.dylib"
    if library.is_file():
        return [library]
    # Builtin geometry and gameplay are in EngineDLL; a NoCT build has no
    # import for ContentTools. A missing linked library is a broken deployment.
    imports = subprocess.check_output(["/usr/bin/otool", "-L", player, runtime / "libEngineDLL.dylib"], text=True)
    for line in imports.splitlines():
        install_name = line.strip().split(" (compatibility version", 1)[0]
        if Path(install_name).name == library.name:
            raise FileNotFoundError(f"Missing linked runtime library {library}")
    return []


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="absolute or relative scene.primalrun")
    parser.add_argument("output", type=Path, help="new run directory")
    parser.add_argument("--player", type=Path, default=Path("Darwin/Debug/PrimalPlayer"))
    parser.add_argument("--runtime", type=Path, default=Path("Darwin/Debug"))
    parser.add_argument("--steps", type=int, required=True)
    parser.add_argument("--wall-clock", action="store_true")
    parser.add_argument("--observer", action="store_true", help="collect the test host's ABI observations")
    parser.add_argument("--cap-hz", type=int, choices=(30, 60))
    args = parser.parse_args()
    scene = args.package.resolve(strict=True)
    player = args.player.resolve(strict=True)
    runtime = args.runtime.resolve(strict=True)
    output = args.output.resolve()
    if args.steps < 2:
        parser.error("use at least two steps")
    if args.cap_hz and not (args.observer and args.wall_clock):
        parser.error("host pacing requires --wall-clock and --observer")
    output.mkdir(parents=True, exist_ok=False)
    executable = output / player.name
    shutil.copy2(player, executable)
    optional_libraries = content_tools(runtime, player)
    for dependency in (runtime / "shaders", runtime / "assets", runtime / "libEngineDLL.dylib", *optional_libraries):
        (output / dependency.name).symlink_to(dependency)
    cmd = [str(executable), "--scene", str(scene), "--width", "320", "--height", "180",
           "--fixed", "--mode", "0"]
    repo = Path(__file__).resolve().parents[2]
    stage_shader_sources(output, repo)
    settings = {"PRIMAL_SHADER_ROOT": str(repo)}
    if args.observer:
        settings["PRIMAL_S0_OUT"] = str(output)
        if args.wall_clock:
            settings["PRIMAL_S0_STOP_AFTER_BLITS"] = str(args.steps)
        if args.cap_hz:
            settings["PRIMAL_S0_CAP_HZ"] = str(args.cap_hz)
    if args.wall_clock and not args.observer:
        # Keep the ordinary wall-clock path. Capture only the first and last frame.
        cmd += ["--record", str(output / "captures"), "--record-every", str(args.steps-1),
                "--record-frames", "2"]
    elif not args.wall_clock:
        cmd += ["--dryrun", str(args.steps), "--trace-out", str(output / "trace.csv")]
    started = time.monotonic()
    timed_out = False
    with (output / "player.log").open("wb") as log:
        try:
            env = {k: v for k, v in os.environ.items() if not k.startswith("PRIMAL_S0_")}
            exit_code = subprocess.run(cmd, env=env | settings, stdout=log, stderr=subprocess.STDOUT, cwd=output,
                                       timeout=90, check=False).returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            exit_code = None
    files = [scene, *sorted(scene.parent.glob("*.lua")), player, runtime / "libEngineDLL.dylib",
             *optional_libraries, runtime / "shaders/metal/shaders.metallib"]
    result = dict(command=cmd, observer_settings=settings, wall_seconds=round(time.monotonic() - started, 4),
                  process_returncode=exit_code, timed_out=timed_out,
                  sha256={str(f): digest(f) for f in files})
    (output / "run.json").write_text(json.dumps(result, indent=2) + "\n")
    print(f"{output.name}: returncode={exit_code} seconds={result['wall_seconds']}", flush=True)
    return 124 if timed_out else (128 - exit_code if exit_code < 0 else exit_code)


if __name__ == "__main__":
    sys.exit(main())
