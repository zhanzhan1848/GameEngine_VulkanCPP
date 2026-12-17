#!/usr/bin/env python3
"""Qualify actual Vulkan NR/FG recovery through two drawable size changes."""

import argparse
import json
import os
from pathlib import Path
import re
import subprocess


def verify(binary, output):
    output.mkdir(parents=True)
    env = dict(os.environ, DLSS_GATE_MANUAL="1", DLSS_GATE="0", DLSS_GATE_RESIZE="1",
               DLSS_MAX_FRAMES="105", PRIMAL_FRAMEGEN="1", PRIMAL_NEURAL_NR="1",
               PRIMAL_NEURAL_NR_INTERVAL="6", PRIMAL_FRAMEGEN_PRESENT="1",
               PRIMAL_TEST_NEURAL_PRESENT_TRACE="1", DLSS_GATE_OUTPUT_DIR=str(output))
    log = output / "run.log"
    with log.open("w", encoding="utf-8") as stream:
        run = subprocess.run([binary], env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=180)
    trace = log.read_text(encoding="utf-8", errors="replace")
    if run.returncode or "[Vulkan validation] ERROR:" in trace:
        raise RuntimeError(f"Native resize failed; see {log}")
    presents = re.findall(r"\[NeuralPresent\] FinalBlit source=(\S+)", trace)
    resizes = re.findall(r"resize frame=(\d+) requested=\d+x\d+ drawable=(\d+x\d+)", trace)
    assert len(presents) == 105 and [int(frame) for frame, _ in resizes] == [25, 55], log
    assert resizes[0][1] != resizes[1][1], log
    assert trace.count("[NeuralFrameGen] resources ready:") >= 3, log
    assert trace.count("[NeuralNR] resources ready:") >= 3, log
    for frame, _ in resizes:
        start = int(frame)
        assert presents[start] == "ToneMapping_Output", log
        assert "NeuralFrameGen_Output" in presents[start + 1:start + 12], log
    summary = {"frames": len(presents), "fg_frames": presents.count("NeuralFrameGen_Output"),
               "drawable_changes": dict(resizes), "validation_errors": 0}
    print(json.dumps(summary))
    (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    verify(args.binary.resolve(), args.output.resolve())
