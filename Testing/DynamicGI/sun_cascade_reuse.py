"""Verify per-slot main-sun depth against full redraw through door motion and restoration."""
import argparse
from array import array
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import sys


FRAMES = tuple(range(6, 15))
CASCADE_ROIS = ((640, 640, 768), (864, 864, 320), (960, 960, 128), (992, 992, 64))


def capture(args, lamp, reuse):
    run = args.output / f"cache-{int(reuse)}"
    if not args.verify_only:
        command = [sys.executable, str(Path(__file__).with_name("run_room.py")), str(args.scene), str(run),
                   "--binary", str(args.binary), "--frame", "14", "--sample-frames", *map(str, FRAMES[:-1]),
                   "--lights", str(lamp), "--passes", "WorldSunDepth", "--step-frame", "8",
                   "--return-frame", "11", "--door-height", "3"]
        for cascade, (x, y, width) in enumerate(CASCADE_ROIS):
            command.extend(["--texture-roi", f"WorldSunDepth/Cascade{cascade}@{x},{y},{width},{width}"])
        env = dict(os.environ, PRIMAL_VK_LIGHT_SHADOW_PAGES="16", PRIMAL_VK_SUN_DEPTH_REUSE=str(int(reuse)),
                   PRIMAL_SHADER_ROOT=str(args.binary.resolve().parent))
        with (args.output / f"run-{int(reuse)}.log").open("w") as log:
            subprocess.run(command, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
    fixture = json.loads((run / "fixture-capture.json").read_text())
    if fixture["validation_errors"] or [e["frame"] for e in fixture["steps"]] != [8, 11]:
        raise ValueError("Missing dynamic geometry event or Vulkan validation error")
    trace = next(run.glob("final/*/render.log")).read_text()
    receipts = re.findall(r"\[WorldSunDepth\] slot=(\d+) cascade=(\d+) sun=(\d+) epoch=(\d+) "
                          r"certified=(true|false|1|0) reused=(true|false|1|0)", trace)
    if len(receipts) != 4 * len(FRAMES):
        raise ValueError(f"Expected four cascade decisions per captured frame, found {len(receipts)}")
    frames = {}
    for index, frame in enumerate(FRAMES):
        directory = run / f"frame-{frame}"
        meta = json.loads((directory / "capture.json").read_text())
        rows = receipts[4 * index:4 * index + 4]
        resources = {r["name"]: r for r in meta["resources"] if r["pass"] == "WorldSunDepth" and r["status"] == "captured"}
        if not meta["complete"] or len(resources) != 4:
            raise ValueError(f"Incomplete cascade readback at frame {frame}")
        entries = []
        for cascade, row in enumerate(rows):
            slot, recorded, sun_id, epoch = map(int, row[:4])
            certified, reused = (value in ("true", "1") for value in row[4:])
            if recorded != cascade:
                raise ValueError(f"Missing cascade decision at frame {frame}")
            resource = resources[f"Cascade{cascade}"]
            raw = (directory / resource["file"]).read_bytes()
            x, y, width = CASCADE_ROIS[cascade]
            if (resource["source_x"], resource["source_y"], resource["width"], resource["height"], resource["bpp"]) != (x, y, width, width, 4):
                raise ValueError(f"Unexpected depth source at {frame}/{cascade}")
            pixels = array("f")
            pixels.frombytes(raw)
            if sys.byteorder != "little":
                pixels.byteswap()
            low, high = min(pixels), max(pixels)
            if not math.isfinite(low) or not math.isfinite(high) or low == high:
                raise ValueError(f"Depth ROI lacks spatial signal at {frame}/{cascade}")
            entries.append(dict(sha256=hashlib.sha256(raw).hexdigest(), depth_range=[low, high],
                                slot=slot, sun_id=sun_id, epoch=epoch, certified=certified, reused=reused))
        frames[frame] = entries
    return frames


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path, help="cooked closed two-room fixture")
    parser.add_argument("output", type=Path)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true", help="recheck existing local captures")
    args = parser.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    lamp = args.output / "sun.txt"
    if not args.verify_only:
        lamp.write_text("world-lights-v1\n7001 0 0 0 0 -0.35 -1 0.1 1 1 1 8 0 0.9 0.8 1\n")
    full = capture(args, lamp, False)
    cached = capture(args, lamp, True)
    report = dict(frames=list(FRAMES), full=full, cached=cached, passed=False)
    result_path = args.output / "results.json"
    result_path.write_text(json.dumps(report, indent=2) + "\n")
    for frame in FRAMES:
        for cascade in range(4):
            expected, actual = full[frame][cascade], cached[frame][cascade]
            if expected["sha256"] != actual["sha256"] or expected["reused"]:
                raise ValueError(f"Full redraw comparison failed at {frame}/{cascade}")
            if actual["reused"] and (not actual["certified"] or 8 <= frame <= 13):
                raise ValueError(f"Uncertified or stale reuse at {frame}/{cascade}: {actual}")
    for cascade in range(4):
        initial = full[7][cascade]["sha256"]
        if not any(cached[f][cascade]["reused"] for f in (6, 7)):
            raise ValueError(f"Static cascade {cascade} never exercised resident depth")
        if initial == full[8][cascade]["sha256"] or initial != full[11][cascade]["sha256"]:
            raise ValueError(f"Door did not change and restore captured depth on cascade {cascade}")
    report["passed"] = True
    result_path.write_text(json.dumps(report, indent=2) + "\n")
    print(f"Verified four cascades across {len(FRAMES)} frames, door motion and restoration")


if __name__ == "__main__":
    main()
