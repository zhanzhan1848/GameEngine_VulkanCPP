"""Layered perceptual, structural and linear-energy visual acceptance gates for P1.

Pure Python stdlib (no numpy/Pillow dependency) so CI and local replays run anywhere.

Design goals:
- Tolerate harmless sub-perceptual GI/TAA/compaction single-pixel jitter (±1..3 LSB).
- Reliably catch real P1 resource lifecycle bugs: missing/corrupted Surface Cache tiles,
  uninitialized dirty patches, wrong bindings, dark/NaN frames, or global energy drift.
- Separate deterministic diagnostic debugging (--stable-order / strict-aa) from
  production acceptance so rendering performance is never crippled for pixel-exactness.
"""
from __future__ import annotations

from collections import deque
import math
from typing import Any

# Wang-Bovik SSIM constants for 8-bit Rec.709 luminance [0, 255].
_K1 = 0.01
_K2 = 0.03
_L = 255.0
_C1 = (_K1 * _L) ** 2
_C2 = (_K2 * _L) ** 2

OUTLIER_THRESHOLD = 16
BLOCK_SIZE = 8
TILE_SIZE = 64

# Default production policy for same-backend P1 A/B comparisons.
# Thresholds combine a physical safety floor with an A/A-adaptive margin,
# clamped by sanity limits so a broken A/A baseline cannot mask regressions.
DEFAULT_POLICY: dict[str, float | int] = {
    "outlier_threshold": OUTLIER_THRESHOLD,
    "block_size": BLOCK_SIZE,
    "tile_size": TILE_SIZE,
    # Global SSIM (Wang-Bovik 8x8 block luminance)
    "min_ssim_floor": 0.995,
    "ssim_aa_margin": 0.002,
    "aa_sanity_min_ssim": 0.985,
    # Local 64x64 tile worst SSIM
    "min_worst_tile_ssim_floor": 0.980,
    "worst_tile_aa_margin": 0.010,
    "aa_sanity_min_worst_tile_ssim": 0.920,
    # P99 per-pixel max-channel absolute diff [0..255]
    "max_p99_abs_floor": 3,
    "p99_aa_scale": 1.25,
    "p99_aa_pad": 1,
    "aa_sanity_max_p99_abs": 12,
    # Global RGB8 RMSE
    "max_rmse_floor": 2.0,
    "rmse_aa_scale": 1.5,
    "rmse_aa_pad": 0.5,
    "aa_sanity_max_rmse": 8.0,
    # Fraction of pixels with max(|dr|, |dg|, |db|) > outlier_threshold
    "max_outlier_ratio_floor": 0.001,
    "outlier_ratio_aa_scale": 1.5,
    "outlier_ratio_aa_pad": 0.0002,
    "aa_sanity_max_outlier_ratio": 0.01,
    # Largest 4-connected region (pixels) with max(|dr|, |dg|, |db|) > outlier_threshold
    "max_outlier_blob_floor": 16,
    "outlier_blob_aa_scale": 1.5,
    "outlier_blob_aa_pad": 4,
    "aa_sanity_max_outlier_blob": 64,
}


def parse_extent(extent: str) -> tuple[int, int]:
    parts = extent.lower().split("x")
    if len(parts) != 2:
        raise ValueError(f"invalid image extent: {extent}")
    width, height = int(parts[0]), int(parts[1])
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid image extent: {extent}")
    return width, height


def _percentile_from_hist(hist: list[int], total: int, fraction: float) -> int:
    target = math.ceil(total * fraction)
    if target <= 0:
        return 0
    seen = 0
    for value, count in enumerate(hist):
        seen += count
        if seen >= target:
            return value
    return 255


def _max_connected_blob(outliers: set[tuple[int, int]]) -> int:
    if not outliers:
        return 0
    if len(outliers) == 1:
        return 1
    remaining = set(outliers)
    best = 0
    while remaining:
        start = remaining.pop()
        queue = deque([start])
        size = 1
        while queue:
            x, y = queue.popleft()
            for nb in ((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)):
                if nb in remaining:
                    remaining.remove(nb)
                    size += 1
                    queue.append(nb)
        if size > best:
            best = size
    return best


def _block_ssim(ref: memoryview, cand: memoryview, stride: int,
                x0: int, y0: int, bw: int, bh: int) -> float:
    """Compute Wang-Bovik SSIM on Rec.709 luminance [0, 255] for one block."""
    # Fast path: C-speed row equality check.
    same = True
    bx0 = x0 * 3
    bx1 = (x0 + bw) * 3
    for y in range(y0, y0 + bh):
        row = y * stride
        if ref[row + bx0:row + bx1] != cand[row + bx0:row + bx1]:
            same = False
            break
    if same:
        return 1.0

    n = bw * bh
    sum_a = 0.0
    sum_b = 0.0
    sum_a2 = 0.0
    sum_b2 = 0.0
    sum_ab = 0.0
    for y in range(y0, y0 + bh):
        base = y * stride + bx0
        end = y * stride + bx1
        for off in range(base, end, 3):
            la = 0.2126 * ref[off] + 0.7152 * ref[off + 1] + 0.0722 * ref[off + 2]
            lb = 0.2126 * cand[off] + 0.7152 * cand[off + 1] + 0.0722 * cand[off + 2]
            sum_a += la
            sum_b += lb
            sum_a2 += la * la
            sum_b2 += lb * lb
            sum_ab += la * lb

    inv_n = 1.0 / n
    mu_a = sum_a * inv_n
    mu_b = sum_b * inv_n
    var_a = max(0.0, sum_a2 * inv_n - mu_a * mu_a)
    var_b = max(0.0, sum_b2 * inv_n - mu_b * mu_b)
    cov = sum_ab * inv_n - mu_a * mu_b

    num = (2.0 * mu_a * mu_b + _C1) * (2.0 * cov + _C2)
    den = (mu_a * mu_a + mu_b * mu_b + _C1) * (var_a + var_b + _C2)
    if den == 0.0:
        return 1.0
    return max(-1.0, min(1.0, num / den))


def _compute_ssim_and_tiles(ref: memoryview, cand: memoryview, width: int, height: int,
                            block_size: int, tile_size: int) -> tuple[float, float]:
    stride = width * 3
    if width < block_size or height < block_size:
        # Mirror ImageCompare.cpp fallback for tiny synthetic fixtures.
        acc = 0.0
        for off in range(0, width * height * 3, 3):
            la = (0.2126 * ref[off] + 0.7152 * ref[off + 1] + 0.0722 * ref[off + 2]) / 255.0
            lb = (0.2126 * cand[off] + 0.7152 * cand[off + 1] + 0.0722 * cand[off + 2]) / 255.0
            acc += 1.0 - min(1.0, abs(la - lb))
        val = acc / (width * height)
        return val, val

    tiles_x = (width + tile_size - 1) // tile_size
    tiles_y = (height + tile_size - 1) // tile_size
    tile_sums = [0.0] * (tiles_x * tiles_y)
    tile_counts = [0] * (tiles_x * tiles_y)

    total_ssim = 0.0
    total_blocks = 0
    for ty in range(tiles_y):
        ty0 = ty * tile_size
        ty1 = min(height, ty0 + tile_size)
        for tx in range(tiles_x):
            tx0 = tx * tile_size
            tx1 = min(width, tx0 + tile_size)
            # Fast path: skip entire tile if every row slice is identical.
            tbx0 = tx0 * 3
            tbx1 = tx1 * 3
            tile_same = True
            for y in range(ty0, ty1):
                row = y * stride
                if ref[row + tbx0:row + tbx1] != cand[row + tbx0:row + tbx1]:
                    tile_same = False
                    break
            t_idx = ty * tiles_x + tx
            if tile_same:
                bx_count = (tx1 - tx0 + block_size - 1) // block_size
                by_count = (ty1 - ty0 + block_size - 1) // block_size
                b_count = bx_count * by_count
                tile_sums[t_idx] = float(b_count)
                tile_counts[t_idx] = b_count
                total_ssim += b_count
                total_blocks += b_count
                continue

            t_sum = 0.0
            t_cnt = 0
            for y0 in range(ty0, ty1, block_size):
                bh = min(block_size, ty1 - y0)
                for x0 in range(tx0, tx1, block_size):
                    bw = min(block_size, tx1 - x0)
                    s = _block_ssim(ref, cand, stride, x0, y0, bw, bh)
                    t_sum += s
                    t_cnt += 1
            tile_sums[t_idx] = t_sum
            tile_counts[t_idx] = t_cnt
            total_ssim += t_sum
            total_blocks += t_cnt

    mean_ssim = total_ssim / total_blocks
    worst_tile = min(s / c for s, c in zip(tile_sums, tile_counts) if c > 0)
    return mean_ssim, worst_tile


def perceptual_metrics(
    reference: bytes,
    candidate: bytes,
    width: int,
    height: int,
    *,
    outlier_threshold: int = OUTLIER_THRESHOLD,
    block_size: int = BLOCK_SIZE,
    tile_size: int = TILE_SIZE,
) -> dict[str, Any]:
    """Compute both legacy RGB8 error stats and perceptual/structural gate metrics."""
    if width <= 0 or height <= 0:
        raise ValueError(f"invalid image dimensions: {width}x{height}")
    expected_bytes = width * height * 3
    if len(reference) != expected_bytes or len(candidate) != expected_bytes:
        raise ValueError(
            f"incompatible RGB8 payloads for {width}x{height}: "
            f"ref={len(reference)} cand={len(candidate)}"
        )
    total_pixels = width * height
    if reference == candidate:
        return {
            "different_pixels": 0,
            "different_ratio": 0.0,
            "max_abs": 0,
            "p99_abs": 0,
            "p99_9_abs": 0,
            "mae": 0.0,
            "rmse": 0.0,
            "ssim": 1.0,
            "worst_tile_ssim": 1.0,
            "outlier_threshold": outlier_threshold,
            "outlier_pixels": 0,
            "outlier_ratio": 0.0,
            "max_outlier_blob": 0,
        }

    ref_mv = memoryview(reference)
    cand_mv = memoryview(candidate)
    stride = width * 3

    hist = [0] * 256
    different = 0
    peak = 0
    absolute = 0
    squared = 0
    outliers: set[tuple[int, int]] = set()

    for y in range(height):
        row = y * stride
        if ref_mv[row:row + stride] == cand_mv[row:row + stride]:
            hist[0] += width
            continue
        for x in range(width):
            off = row + x * 3
            r0, g0, b0 = ref_mv[off], ref_mv[off + 1], ref_mv[off + 2]
            r1, g1, b1 = cand_mv[off], cand_mv[off + 1], cand_mv[off + 2]
            if r0 == r1 and g0 == g1 and b0 == b1:
                hist[0] += 1
                continue
            different += 1
            dr = abs(r0 - r1)
            dg = abs(g0 - g1)
            db = abs(b0 - b1)
            px_max = dr if dr >= dg else dg
            if db > px_max:
                px_max = db
            hist[px_max] += 1
            if px_max > peak:
                peak = px_max
            absolute += dr + dg + db
            squared += dr * dr + dg * dg + db * db
            if px_max > outlier_threshold:
                outliers.add((x, y))

    ssim, worst_tile_ssim = _compute_ssim_and_tiles(
        ref_mv, cand_mv, width, height, block_size, tile_size
    )
    outlier_count = len(outliers)
    max_blob = _max_connected_blob(outliers)
    return {
        "different_pixels": different,
        "different_ratio": different / total_pixels,
        "max_abs": peak,
        "p99_abs": _percentile_from_hist(hist, total_pixels, 0.99),
        "p99_9_abs": _percentile_from_hist(hist, total_pixels, 0.999),
        "mae": absolute / expected_bytes,
        "rmse": math.sqrt(squared / expected_bytes),
        "ssim": ssim,
        "worst_tile_ssim": worst_tile_ssim,
        "outlier_threshold": outlier_threshold,
        "outlier_pixels": outlier_count,
        "outlier_ratio": outlier_count / total_pixels,
        "max_outlier_blob": max_blob,
    }


def calibrate_gate(
    pairs: dict[str, dict[str, Any]],
    policy: dict[str, float | int] | None = None,
) -> dict[str, Any]:
    """Derive robust perceptual acceptance thresholds from pairwise A/A control metrics."""
    if not pairs:
        raise ValueError("empty A/A pair set")
    cfg = dict(DEFAULT_POLICY)
    if policy:
        cfg.update(policy)

    rows = list(pairs.values())
    aa_envelope = {
        "min_ssim": min(r["ssim"] for r in rows),
        "min_worst_tile_ssim": min(r["worst_tile_ssim"] for r in rows),
        "max_p99_abs": max(r["p99_abs"] for r in rows),
        "max_rmse": max(r["rmse"] for r in rows),
        "max_outlier_ratio": max(r["outlier_ratio"] for r in rows),
        "max_outlier_blob": max(r["max_outlier_blob"] for r in rows),
        "max_abs": max(r["max_abs"] for r in rows),
        "max_different_pixels": max(r["different_pixels"] for r in rows),
    }

    aa_violations: list[str] = []
    if aa_envelope["min_ssim"] < cfg["aa_sanity_min_ssim"]:
        aa_violations.append(
            f"aa_min_ssim={aa_envelope['min_ssim']:.6f} < {cfg['aa_sanity_min_ssim']:.6f}"
        )
    if aa_envelope["min_worst_tile_ssim"] < cfg["aa_sanity_min_worst_tile_ssim"]:
        aa_violations.append(
            f"aa_min_worst_tile_ssim={aa_envelope['min_worst_tile_ssim']:.6f} "
            f"< {cfg['aa_sanity_min_worst_tile_ssim']:.6f}"
        )
    if aa_envelope["max_p99_abs"] > cfg["aa_sanity_max_p99_abs"]:
        aa_violations.append(
            f"aa_max_p99_abs={aa_envelope['max_p99_abs']} > {cfg['aa_sanity_max_p99_abs']}"
        )
    if aa_envelope["max_rmse"] > cfg["aa_sanity_max_rmse"]:
        aa_violations.append(
            f"aa_max_rmse={aa_envelope['max_rmse']:.4f} > {cfg['aa_sanity_max_rmse']:.4f}"
        )
    if aa_envelope["max_outlier_ratio"] > cfg["aa_sanity_max_outlier_ratio"]:
        aa_violations.append(
            f"aa_max_outlier_ratio={aa_envelope['max_outlier_ratio']:.6f} "
            f"> {cfg['aa_sanity_max_outlier_ratio']:.6f}"
        )
    if aa_envelope["max_outlier_blob"] > cfg["aa_sanity_max_outlier_blob"]:
        aa_violations.append(
            f"aa_max_outlier_blob={aa_envelope['max_outlier_blob']} "
            f"> {cfg['aa_sanity_max_outlier_blob']}"
        )

    thresholds = {
        "min_ssim": max(
            float(cfg["aa_sanity_min_ssim"]),
            min(float(cfg["min_ssim_floor"]), aa_envelope["min_ssim"] - float(cfg["ssim_aa_margin"])),
        ),
        "min_worst_tile_ssim": max(
            float(cfg["aa_sanity_min_worst_tile_ssim"]),
            min(
                float(cfg["min_worst_tile_ssim_floor"]),
                aa_envelope["min_worst_tile_ssim"] - float(cfg["worst_tile_aa_margin"]),
            ),
        ),
        "max_p99_abs": min(
            int(cfg["aa_sanity_max_p99_abs"]),
            max(
                int(cfg["max_p99_abs_floor"]),
                math.ceil(aa_envelope["max_p99_abs"] * float(cfg["p99_aa_scale"])) + int(cfg["p99_aa_pad"]),
            ),
        ),
        "max_rmse": min(
            float(cfg["aa_sanity_max_rmse"]),
            max(
                float(cfg["max_rmse_floor"]),
                aa_envelope["max_rmse"] * float(cfg["rmse_aa_scale"]) + float(cfg["rmse_aa_pad"]),
            ),
        ),
        "max_outlier_ratio": min(
            float(cfg["aa_sanity_max_outlier_ratio"]),
            max(
                float(cfg["max_outlier_ratio_floor"]),
                aa_envelope["max_outlier_ratio"] * float(cfg["outlier_ratio_aa_scale"])
                + float(cfg["outlier_ratio_aa_pad"]),
            ),
        ),
        "max_outlier_blob": min(
            int(cfg["aa_sanity_max_outlier_blob"]),
            max(
                int(cfg["max_outlier_blob_floor"]),
                math.ceil(aa_envelope["max_outlier_blob"] * float(cfg["outlier_blob_aa_scale"]))
                + int(cfg["outlier_blob_aa_pad"]),
            ),
        ),
        "outlier_threshold": int(cfg["outlier_threshold"]),
    }
    return {
        "policy": cfg,
        "aa_envelope": aa_envelope,
        "aa_sane": not aa_violations,
        "aa_violations": aa_violations,
        "thresholds": thresholds,
    }


def evaluate_gate(metrics: dict[str, Any], thresholds: dict[str, Any]) -> dict[str, Any]:
    """Evaluate one image comparison against calibrated perceptual thresholds."""
    failures: list[str] = []
    if metrics["ssim"] < thresholds["min_ssim"]:
        failures.append(f"ssim={metrics['ssim']:.6f} < {thresholds['min_ssim']:.6f}")
    if metrics["worst_tile_ssim"] < thresholds["min_worst_tile_ssim"]:
        failures.append(
            f"worst_tile_ssim={metrics['worst_tile_ssim']:.6f} < {thresholds['min_worst_tile_ssim']:.6f}"
        )
    if metrics["p99_abs"] > thresholds["max_p99_abs"]:
        failures.append(f"p99_abs={metrics['p99_abs']} > {thresholds['max_p99_abs']}")
    if metrics["rmse"] > thresholds["max_rmse"]:
        failures.append(f"rmse={metrics['rmse']:.4f} > {thresholds['max_rmse']:.4f}")
    if metrics["outlier_ratio"] > thresholds["max_outlier_ratio"]:
        failures.append(
            f"outlier_ratio={metrics['outlier_ratio']:.6f} > {thresholds['max_outlier_ratio']:.6f}"
        )
    if metrics["max_outlier_blob"] > thresholds["max_outlier_blob"]:
        failures.append(
            f"max_outlier_blob={metrics['max_outlier_blob']} > {thresholds['max_outlier_blob']}"
        )
    return {"passed": not failures, "failures": failures}


def evaluate_linear_energy(
    reference_regions: dict[str, dict[str, float]],
    candidate_regions: dict[str, dict[str, float]],
    *,
    direct_rel_tol: float = 0.01,
    indirect_rel_tol: float = 0.05,
    composite_rel_tol: float = 0.03,
    abs_floor: float = 1e-4,
) -> dict[str, Any]:
    """Layer-3 linear HDR regional energy check (direct / indirect / composite)."""
    if set(reference_regions) != set(candidate_regions):
        raise ValueError("mismatched linear energy region keys")
    tolerances = {
        "direct": direct_rel_tol,
        "indirect": indirect_rel_tol,
        "composite": composite_rel_tol,
    }
    failures: list[str] = []
    details: dict[str, dict[str, Any]] = {}
    for region, ref_vals in reference_regions.items():
        cand_vals = candidate_regions[region]
        if set(ref_vals) != set(cand_vals):
            raise ValueError(f"region {region}: mismatched channel keys")
        region_detail: dict[str, Any] = {}
        for channel, ref_v in ref_vals.items():
            cand_v = cand_vals[channel]
            if not (math.isfinite(ref_v) and math.isfinite(cand_v)) or ref_v < 0.0 or cand_v < 0.0:
                failures.append(f"{region}.{channel}: non-finite or negative radiance ({ref_v}, {cand_v})")
                region_detail[channel] = {"ref": ref_v, "cand": cand_v, "rel_err": None, "passed": False}
                continue
            denom = max(abs(ref_v), abs_floor)
            rel_err = abs(cand_v - ref_v) / denom
            tol = tolerances.get(channel, composite_rel_tol)
            ok = rel_err <= tol
            if not ok:
                failures.append(f"{region}.{channel}: rel_err={rel_err:.4f} > {tol:.4f}")
            region_detail[channel] = {"ref": ref_v, "cand": cand_v, "rel_err": rel_err, "passed": ok}
        details[region] = region_detail
    return {"passed": not failures, "failures": failures, "regions": details}
