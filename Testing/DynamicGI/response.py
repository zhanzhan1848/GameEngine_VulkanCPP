"""Measure a linear RGB response on a bounded production texture from run_room.py."""
import argparse
import gzip
import hashlib
import json
import math
import statistics as stats
import struct
from pathlib import Path


def samples(run, output):
    rows = {}
    manifest = run / "raw-manifest.json"
    stored = {f["path"]: f for f in json.loads(manifest.read_text())["files"]} if manifest.exists() else {}
    for directory in run.glob("frame-*"):
        meta = json.loads((directory / "capture.json").read_text())
        resource = next(r for r in meta["resources"] if f"{r['pass']}/{r['name']}" == output)
        if not meta["complete"] or resource["format"] != 55 or resource["status"] != "captured":
            raise ValueError(f"expected a completed RGBA16F producer at {directory}")
        path = directory / resource["file"]
        if path.is_file():
            raw = path.read_bytes()
        else:
            item = stored[str(path.relative_to(run))]
            raw = gzip.decompress((run / item["object"]).read_bytes())
            if len(raw) != item["bytes"] or hashlib.sha256(raw).hexdigest() != item["sha256"]:
                raise ValueError(f"archive does not match the capture at {path}")
        rgb = list(zip(*struct.iter_unpack("<4e", raw)))[:3]
        if not all(math.isfinite(v) for channel in rgb for v in channel):
            raise ValueError(f"non-finite texel at {directory}")
        rows[meta["ordinal"]] = (tuple(map(stats.mean, rgb)), meta["elapsed_seconds"])
    return rows


def measure(run, output, initial, final, start, end):
    rows = samples(run, output)
    x0, median, sigma = initial, final[0], final[1]
    # Near-zero channels are reported for the physical absolute check. Use the
    # dominant channel to time an unambiguous change larger than five sigma.
    c = max(range(3), key=lambda i: abs(median[i] - x0[i]))
    change = abs(median[c] - x0[c])
    good = [abs(rows[i][0][c] - median[c]) <= change * 0.1 for i in range(start, end+1)]
    first = next((j for j in range(len(good)-2) if all(good[j:j+3])), None) if change > 5*sigma[c] else None
    return {"producer": output, "receiver_median_before": x0, "target_median": median,
            "target_standard_deviation": sigma, "timed_channel": "RGB"[c],
            "step_frame": start, "last_frame": end, "first_frame_rgb": rows[start][0],
            "t90_frames": first,
            "t90_wall_ms": 1000*(rows[start+first][1]-rows[start][1]) if first is not None else None,
            "stayed_in_band": all(good[first:]) if first is not None else None,
            "trace": [[n, *rows[n][0]] for n in range(start, end+1)]}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("run", type=Path)
    p.add_argument("--producer", required=True, help="exact PASS/NAME read back as RGBA16F")
    p.add_argument("--step", type=int, required=True)
    p.add_argument("--end", type=int, required=True)
    p.add_argument("--baseline", type=int, default=5, help="old-state frames immediately before the change")
    target = p.add_mutually_exclusive_group(required=True)
    target.add_argument("--target-run", type=Path, help="independent fixed-state capture of this ROI")
    target.add_argument("--target-rgb", nargs=3, type=float, help="independent exact linear RGB target")
    args = p.parse_args()
    if args.baseline < 1 or args.end < args.step + 2:
        p.error("need an old-state window and three consecutive new-state frames")
    rows = samples(args.run, args.producer)
    old = list(zip(*(rows[i][0] for i in range(args.step-args.baseline, args.step))))
    initial = tuple(map(stats.median, old))
    if args.target_run:
        values = list(zip(*(r[0] for r in samples(args.target_run, args.producer).values())))
        final = tuple(map(stats.median, values)), tuple(map(stats.pstdev, values))
    else:
        final = args.target_rgb, (0., 0., 0.)
    print(json.dumps(measure(args.run, args.producer, initial, final, args.step, args.end), indent=2))


if __name__ == "__main__":
    main()
