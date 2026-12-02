#!/usr/bin/env python3
"""Compare TestFluidRenderComposite RGBA16F captures across RHI backends.

Run with one capture directory produced by `PRIMAL_FLUID_WATER_CAPTURE_DIR=...`,
e.g. `python3 Testing/Fluid/compare_ocean_captures.py /tmp/water`.
The integration fixture writes `<domain>_<backend>_camera{0,1}_{scene,water}.rgba16f`.
"""

import argparse
import itertools
import pathlib
import struct
import sys

WIDTH = 640
HEIGHT = 360
CHANNELS = 4
THRESHOLD = 0.02
OCCLUSION = (278, 132, 362, 222)
MIN_VISIBLE = 1000


def read_rgba16f(path):
    data = path.read_bytes()
    expected = WIDTH * HEIGHT * CHANNELS * 2
    if len(data) != expected:
        raise ValueError(f"{path}: expected {expected} bytes, found {len(data)}")
    return list(struct.unpack("<" + "e" * (WIDTH * HEIGHT * CHANNELS), data))


def scene_mask(scene, water):
    mask = bytearray(WIDTH * HEIGHT)
    for y in range(HEIGHT):
        for x in range(WIDTH):
            if OCCLUSION[0] <= x < OCCLUSION[2] and OCCLUSION[1] <= y < OCCLUSION[3]:
                continue
            i = (y * WIDTH + x) * CHANNELS
            mask[y * WIDTH + x] = any(abs(water[i + c] - scene[i + c]) > THRESHOLD for c in range(3))
    return mask


def analyze_backend(directory, backend, camera):
    prefix = f"{backend}_camera{camera}"
    scene = read_rgba16f(directory / f"{prefix}_scene.rgba16f")
    water = read_rgba16f(directory / f"{prefix}_water.rgba16f")
    mask = scene_mask(scene, water)
    visible = sum(mask)
    if visible < MIN_VISIBLE:
        raise ValueError(f"{prefix}: water coverage too small ({visible} pixels)")

    x0, y0, x1, y1 = OCCLUSION
    false_pixels = 0
    for y in range(y0, y1):
        for x in range(x0, x1):
            i = (y * WIDTH + x) * CHANNELS
            if any(abs(water[i + c] - scene[i + c]) > THRESHOLD for c in range(3)):
                false_pixels += 1
    if false_pixels > 1:
        raise ValueError(f"{prefix}: fully occluded false pixels={false_pixels} (limit 1)")
    return scene, water, mask, visible, false_pixels


def compare_reference(reference, candidate, camera):
    _, ref_water, ref_mask, _, _ = reference
    _, cur_water, cur_mask, _, _ = candidate
    intersection = sum(a and b for a, b in zip(ref_mask, cur_mask))
    union = sum(a or b for a, b in zip(ref_mask, cur_mask))
    iou = intersection / union if union else 1.0
    samples = [i for p, active in enumerate(ref_mask)
               if active or cur_mask[p] for i in range(p * CHANNELS, p * CHANNELS + 3)]
    mae = (sum(abs(ref_water[i] - cur_water[i]) for i in samples) / len(samples)) if samples else 0.0
    return iou, mae


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture_dir", type=pathlib.Path)
    parser.add_argument("--domain", choices=("all", "ocean", "pbf"), default="all",
                        help="compare ocean mesh, PBF water, or both domains")
    parser.add_argument("--require-backend", action="append",
                        choices=("metal", "vulkan", "d3d12", "dawn"), default=[],
                        help="require this backend in every requested domain; may be repeated")
    args = parser.parse_args()
    directory = args.capture_dir

    try:
        passed = True
        domains = ("ocean", "pbf") if args.domain == "all" else (args.domain,)
        for domain in domains:
            backends = sorted({p.name[len(domain) + 1:].split("_camera", 1)[0]
                               for p in directory.glob(f"{domain}_*_camera0_water.rgba16f")})
            if not backends:
                raise ValueError(f"{domain}: no captures found in {directory}")
            missing_required = sorted(set(args.require_backend) - set(backends))
            if missing_required:
                raise ValueError(f"{domain}: missing required backend(s): {', '.join(missing_required)}")
            if len(backends) < 2:
                raise ValueError(f"{domain}: need at least two complete backends, found {', '.join(backends)}")
            for backend in backends:
                missing_files = [
                    f"{domain}_{backend}_camera{camera}_{part}.rgba16f"
                    for camera in (0, 1) for part in ("scene", "water")
                    if not (directory / f"{domain}_{backend}_camera{camera}_{part}.rgba16f").is_file()
                ]
                if missing_files:
                    raise ValueError(f"{domain}/{backend}: incomplete captures: {', '.join(missing_files)}")
            results = {}
            for backend in backends:
                for camera in (0, 1):
                    result = analyze_backend(directory, f"{domain}_{backend}", camera)
                    results[(backend, camera)] = result
                    print(f"{domain}/{backend} camera{camera}: water={result[3]}px "
                          f"occlusion_false={result[4]}")
            for reference_backend, backend in itertools.combinations(backends, 2):
                for camera in (0, 1):
                    try:
                        iou, mae = compare_reference(results[(reference_backend, camera)],
                                                     results[(backend, camera)], camera)
                        print(f"{domain} {reference_backend} vs {backend} camera{camera}: "
                              f"IoU={iou:.6f} linear-MAE={mae:.6f}")
                        if iou < 0.97:
                            passed = False
                            print(f"FAIL: {domain} {reference_backend} vs {backend} camera{camera}: "
                                  f"IoU {iou:.6f} < 0.970000", file=sys.stderr)
                        if mae > 0.02:
                            passed = False
                            print(f"FAIL: {domain} {reference_backend} vs {backend} camera{camera}: "
                                  f"MAE {mae:.6f} > 0.020000", file=sys.stderr)
                    except ValueError as exc:
                        passed = False
                        print(f"FAIL: {domain}: {exc}", file=sys.stderr)
        if not passed:
            return 1
    except (OSError, ValueError) as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        return 1
    print("Per-domain captures passed; cross-backend comparisons run whenever multiple backends are present.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
