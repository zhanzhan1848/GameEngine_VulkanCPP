"""Parser and statistical validator for P0 frame/event samples, receipts, and manifests."""

from __future__ import annotations

import math
from typing import Any, Dict, Iterable, List, Optional

from Tools.RenderBaseline.schema import SCHEMA_VERSION, validate_identity, validate_metric


def _percentile(sorted_vals: List[float], pct: float) -> Optional[float]:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return sorted_vals[0]
    rank = (pct / 100.0) * (len(sorted_vals) - 1)
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return sorted_vals[lo]
    frac = rank - lo
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * frac


def compute_frame_stats(
    frames: Iterable[Dict[str, Any]],
    metric_key: str = "gpu_ms",
) -> Dict[str, Any]:
    """Compute P50/P95/P99/max and fault counts while filtering invalid samples."""
    valid_pairs: List[tuple[int, float]] = []
    dropped_frames = 0
    invalid_frequency_count = 0
    unresolved_count = 0
    out_of_order_count = 0

    prev_frame_index: Optional[int] = None
    max_completed_order: Optional[int] = None

    for sample in frames:
        frame_idx = sample.get("frame_index")
        if not isinstance(frame_idx, int):
            continue
        if prev_frame_index is not None and frame_idx > prev_frame_index + 1:
            dropped_frames += frame_idx - prev_frame_index - 1
        prev_frame_index = frame_idx

        is_valid = True
        freq = sample.get("queue_freq_hz")
        if freq is not None and (not isinstance(freq, (int, float)) or freq <= 0):
            invalid_frequency_count += 1
            is_valid = False

        if sample.get("resolved") is False:
            unresolved_count += 1
            is_valid = False

        completed_order = sample.get("completed_order")
        if completed_order is not None:
            if max_completed_order is not None and completed_order < max_completed_order:
                out_of_order_count += 1
                is_valid = False
            else:
                max_completed_order = completed_order

        val = sample.get(metric_key)
        if is_valid and isinstance(val, (int, float)) and math.isfinite(val) and val >= 0.0:
            valid_pairs.append((frame_idx, float(val)))

    values = sorted(v for _, v in valid_pairs)
    max_val = max(values) if values else None
    max_frame_index = None
    if valid_pairs:
        max_frame_index = max(valid_pairs, key=lambda pair: pair[1])[0]

    return {
        "metric_key": metric_key,
        "valid_samples": len(valid_pairs),
        "dropped_frames": dropped_frames,
        "invalid_frequency_count": invalid_frequency_count,
        "unresolved_count": unresolved_count,
        "out_of_order_count": out_of_order_count,
        "p50": _percentile(values, 50.0),
        "p95": _percentile(values, 95.0),
        "p99": _percentile(values, 99.0),
        "max": max_val,
        "max_frame_index": max_frame_index,
        "over_33_33ms_count": sum(1 for v in values if v > 33.33),
        "over_50ms_count": sum(1 for v in values if v > 50.0),
    }


def compute_aa_variance_pct(run_a1: float, run_a2: float) -> Optional[float]:
    if run_a1 <= 0.0 and run_a2 <= 0.0:
        return 0.0
    denom = max(abs(run_a1), abs(run_a2))
    if denom == 0.0:
        return None
    return abs(run_a1 - run_a2) / denom * 100.0


def parse_and_validate_receipt(receipt: Dict[str, Any]) -> Dict[str, Any]:
    errors: List[str] = []
    if not isinstance(receipt, dict):
        return {"valid": False, "errors": ["receipt must be a dict"], "receipt": receipt}

    if receipt.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"schema_version must be '{SCHEMA_VERSION}', got '{receipt.get('schema_version')}'")
    if receipt.get("receipt_type") not in ("build", "run"):
        errors.append("receipt_type must be 'build' or 'run'")
    if not isinstance(receipt.get("job"), str) or not receipt["job"].strip():
        errors.append("job must be a non-empty string")
    if receipt.get("status") not in ("passed", "failed", "skipped", "unavailable"):
        errors.append(f"invalid receipt status: {receipt.get('status')}")

    errors.extend(validate_identity(receipt.get("identity", {})))

    metrics = receipt.get("metrics")
    if not isinstance(metrics, list):
        errors.append("metrics must be a list")
    else:
        for idx, m in enumerate(metrics):
            errors.extend(validate_metric(m, idx))

    return {"valid": len(errors) == 0, "errors": errors, "receipt": receipt}


def validate_manifest(manifest: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    if not isinstance(manifest, dict):
        return ["manifest must be a dict"]
    if manifest.get("schema_version") != SCHEMA_VERSION:
        errors.append(f"manifest schema_version must be '{SCHEMA_VERSION}'")
    baselines = manifest.get("baselines")
    if not isinstance(baselines, list) or len(baselines) < 7:
        errors.append("manifest.baselines must contain at least 7 entries (P1-P7)")
        return errors

    required_entry_fields = (
        "id",
        "target_phase",
        "scene",
        "asset_ref",
        "camera",
        "seed",
        "step_mode",
        "present_mode",
        "resolution",
        "required_metrics",
        "rerun_command",
        "gaps",
    )
    for idx, entry in enumerate(baselines):
        for field in required_entry_fields:
            if field not in entry:
                errors.append(f"baselines[{idx}] missing field '{field}'")
    return errors
