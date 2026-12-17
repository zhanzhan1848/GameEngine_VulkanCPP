#!/usr/bin/env python3
"""Run the shipping and instrumented Metal Players twice per fixture against the S0 goldens."""

import argparse
from pathlib import Path
import subprocess
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from runtime_clock_s0_probe import prepare


def check_shutdown(log):
    clean_exit = False
    with log.open(errors="replace") as source:
        for line in source:
            if "[RHIAllocator] LEAK:" in line:
                raise ValueError(f"{log}: {line.strip()}")
            if line.strip() == "[player] clean exit":
                clean_exit = True
    if not clean_exit:
        raise ValueError(f"{log}: missing Player shutdown completion")


def run_gate(runtime, output):
    output.mkdir(parents=True, exist_ok=False)
    build = output / "observer-build"
    subprocess.run(["bash", HERE / "build_observer.sh", build, runtime], check=True)

    for case, ticks, seed in (("door", 150, 0), ("g1", 120, 0), ("g2", 120, 1)):
        for kind in ("plain", "obs", "abi"):
            package = output / "inputs" / f"{case}-{kind}"
            prepare(case, package, seed, plain=kind != "obs")
            player = build / "PrimalPlayerS0" if kind == "abi" else runtime / "PrimalPlayer"
            for repetition in (1, 2):
                directory = output / f"{case}-{kind}-{repetition}"
                command = [sys.executable, HERE / "run_sample.py", package / "scene.primalrun",
                           directory, "--steps", str(ticks), "--runtime", runtime, "--player", player]
                if kind == "abi":
                    command.append("--observer")
                subprocess.run(command, check=True)
                check_shutdown(directory / "player.log")

    result = subprocess.run([sys.executable, HERE / "compare_runs.py", output,
                             "--check", ROOT / "Testing/Baselines/runtime-clock-s0"],
                            check=True, stdout=subprocess.PIPE, text=True)
    (output / "player-summary.json").write_text(result.stdout)
    print(result.stdout, end="")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, default=ROOT / "Darwin/Debug",
                        help="directory containing PrimalPlayer, its dylibs and Metal shaders")
    parser.add_argument("--output", required=True, type=Path, help="new evidence directory")
    args = parser.parse_args()
    run_gate(args.runtime.resolve(strict=True), args.output.resolve())


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Player S0 gate failed: {error}")
