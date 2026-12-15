#!/usr/bin/env python3
"""Compare an offline base-color decode with its source and test original-texture fallback."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import statistics
import struct
import subprocess
import tempfile


def tga(path):
    contents = path.read_bytes()
    assert contents[:3] == b"\0\0\2" and contents[16:18] == b"\x18\x20", path
    width, height = struct.unpack_from("<HH", contents, 12)
    assert len(contents) == 18 + width * height * 3, path
    return width, height, contents[18:]


def cook(importer, texture, target, size):
    command = [importer, "import-texture", "--in", texture, "--out", target, "--format", "rgba8"]
    run = subprocess.run(command, capture_output=True, text=True, check=True, timeout=30)
    info = json.loads(run.stdout)["data"]
    assert (info["width"], info["height"]) == size, run.stdout
    assert target.read_bytes().startswith(b"TEXR")
    return target.stat().st_size


def verify(tool, fixtures, work, importer):
    source = fixtures / "basecolor.tga"
    compressed = fixtures / "basecolor.pnmt"
    manifest = json.loads((fixtures / "training.json").read_text(encoding="utf-8"))
    assert hashlib.sha256(source.read_bytes()).hexdigest() == manifest["source_sha256"]
    assert hashlib.sha256(compressed.read_bytes()).hexdigest() == manifest["payload_sha256"]
    width, height, reference = tga(source)
    decoded = work / "decoded.tga"
    timings = []
    for _ in range(5):
        run = subprocess.run([tool, "decode", compressed, decoded], capture_output=True,
                             text=True, check=True, timeout=30)
        timings.append(float(re.search(r"decode_ms=(\S+)", run.stdout)[1]))
        assert math.isfinite(timings[-1]) and timings[-1] >= 0
    output_width, output_height, candidate = tga(decoded)
    assert (width, height) == (output_width, output_height) == (127, 95)
    mse = statistics.mean((original - reconstructed) ** 2 for original, reconstructed in zip(reference, candidate))
    psnr = 20 * math.log10(255 / math.sqrt(mse))
    ratio = compressed.stat().st_size / len(reference)
    assert ratio <= 0.65 and psnr >= 32, (ratio, psnr)

    corrupt = work / "truncated.pnmt"
    corrupt.write_bytes(compressed.read_bytes()[:-1])
    preserved = work / "original fallback.tga"
    preserved.write_bytes(source.read_bytes())
    run = subprocess.run([tool, "decode", corrupt, preserved], capture_output=True, text=True, timeout=30)
    assert run.returncode != 0 and "payload size" in run.stderr, run.stderr
    assert preserved.read_bytes() == source.read_bytes()
    report = {"dimensions": [width, height], "raw_rgb_bytes": len(reference),
              "compressed_bytes": compressed.stat().st_size, "ratio": ratio, "psnr_db": psnr,
              "decode_median_ms": statistics.median(timings), "decode_runs": len(timings)}
    if importer:
        report["decoded_texr_bytes"] = cook(importer, decoded, work / "decoded.texture", (width, height))
        report["original_texr_bytes"] = cook(importer, preserved, work / "original.texture", (width, height))
    print(json.dumps(report))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tool", required=True, type=Path)
    parser.add_argument("--fixtures", required=True, type=Path)
    parser.add_argument("--importer", type=Path)
    parser.add_argument("--work-dir", type=Path)
    args = parser.parse_args()
    if args.work_dir:
        args.work_dir.mkdir(parents=True, exist_ok=True)
        verify(args.tool.resolve(), args.fixtures.resolve(), args.work_dir.resolve(), args.importer)
    else:
        with tempfile.TemporaryDirectory(prefix="primal-neural-material-") as temporary:
            verify(args.tool.resolve(), args.fixtures.resolve(), Path(temporary), args.importer)
