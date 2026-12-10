"""Versioned schema for P0 cross-backend render baseline receipts and metrics."""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional

SCHEMA_VERSION = "1.0.0"

REQUIRED_IDENTITY_FIELDS = (
    "phase",
    "sha",
    "os",
    "backend",
    "adapter",
    "driver",
    "scene",
    "tier",
    "workload",
    "run_id",
    "input_fingerprint",
    "artifact_fingerprint",
    "resolution",
)


class MetricStatus(str, Enum):
    OK = "ok"
    NOT_INSTRUMENTED = "not_instrumented"
    UNSUPPORTED = "unsupported"
    INVALID_SAMPLE = "invalid_sample"
    NOT_IMPLEMENTED = "not_implemented"


VALID_METRIC_STATUSES = {s.value for s in MetricStatus}


def build_metric(
    *,
    metric: str,
    unit: str,
    source: str,
    sample_count: int,
    statistic: str,
    value: Optional[float],
    status: MetricStatus | str = MetricStatus.OK,
    reason: str = "",
) -> Dict[str, Any]:
    status_val = status.value if isinstance(status, MetricStatus) else str(status)
    return {
        "metric": metric,
        "unit": unit,
        "source": source,
        "sample_count": int(sample_count),
        "statistic": statistic,
        "value": value,
        "status": status_val,
        "reason": reason,
    }


def validate_identity(identity: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    if not isinstance(identity, dict):
        return ["identity must be a dict"]
    for field in REQUIRED_IDENTITY_FIELDS:
        val = identity.get(field)
        if val is None or (isinstance(val, str) and not val.strip()):
            errors.append(f"identity.{field} is required and must be non-empty")
    return errors


def validate_metric(metric: Dict[str, Any], index: int = 0) -> List[str]:
    errors: List[str] = []
    if not isinstance(metric, dict):
        return [f"metrics[{index}] must be a dict"]
    for field in ("metric", "unit", "source", "statistic", "status"):
        val = metric.get(field)
        if not isinstance(val, str) or not val.strip():
            errors.append(f"metrics[{index}].{field} must be a non-empty string")
    status = metric.get("status")
    if status not in VALID_METRIC_STATUSES:
        errors.append(f"metrics[{index}].status '{status}' is not in {sorted(VALID_METRIC_STATUSES)}")
    if not isinstance(metric.get("sample_count"), int) or metric["sample_count"] < 0:
        errors.append(f"metrics[{index}].sample_count must be a non-negative integer")
    if status != MetricStatus.OK.value:
        if metric.get("value") is not None:
            errors.append(f"metrics[{index}].value must be null when status is '{status}'")
        if not isinstance(metric.get("reason"), str) or not metric["reason"].strip():
            errors.append(f"metrics[{index}].reason is required when status is '{status}'")
    return errors
