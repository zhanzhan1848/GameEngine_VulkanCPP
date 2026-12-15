#!/usr/bin/env python3
"""Exercise the actual plane-channel optimizer checkpoint across fresh processes."""

from pathlib import Path
import subprocess
import sys
import tempfile


trainer = Path(__file__).resolve().parents[2] / "ContentTools" / "neural" / "train_plane_channel.py"


def train(directory, *args, success=True):
    result = subprocess.run([sys.executable, trainer, directory, *args], capture_output=True,
                            text=True, timeout=120)
    assert (result.returncode == 0) == success, result.stdout + result.stderr
    return result


with tempfile.TemporaryDirectory(prefix="primal-neural-resume-") as directory:
    root = Path(directory)
    checkpoint = root / "initial" / "checkpoint.pt"
    train(root / "initial", "--adam-steps", "8", "--lbfgs-steps", "0", "--save-adam-checkpoint")
    train(root / "resumed", "--adam-steps", "20", "--lbfgs-steps", "3", "--resume-adam", checkpoint)
    train(root / "continuous", "--adam-steps", "20", "--lbfgs-steps", "3")
    assert (root / "resumed" / "plane_channel.pnn").read_bytes() == (
        root / "continuous" / "plane_channel.pnn").read_bytes()
    rejected = train(root / "wrong-seed", "--seed", "38", "--adam-steps", "20",
                     "--resume-adam", checkpoint, success=False)
    assert "checkpoint must match the case, seed" in rejected.stderr
    print("PASS: resumed optimizer matches continuous export; wrong checkpoint seed rejected")
