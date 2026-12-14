"""Versioned schema for P2 upload batch / dynamic-UBO receipts (four association tables)."""

from __future__ import annotations

from enum import Enum
from typing import Any, Dict, List, Optional, Sequence, Tuple

P2_SCHEMA_VERSION = "2.0.0"
P2_PHASE = "P2"

# Pre-registered staging physical budgets (P2.md §3.3). Must not be skipped before freeze.
BUDGET_DESKTOP_STAGING_MIB = 64
BUDGET_6GB_DISCRETE_STAGING_MIB = 32
BUDGET_DYNAMIC_UBO_MIB = 1

VALID_BUILD_TYPES = frozenset({"Debug", "Release"})
VALID_G_U = frozenset({0, 1, False, True})

REQUIRED_RUN_FIELDS = (
    "sha",
    "dirty",
    "build_type",
    "validation_enabled",
    "sync_validation_enabled",
    "binary_digest",
    "shader_digest",
    "asset_digest",
    "g_requested",
    "g_effective",
    "u_requested",
    "u_effective",
    "adapter",
    "driver",
    "trajectory",
    "command",
    "exit_code",
)

REQUIRED_REQUEST_BATCH_FIELDS = (
    "request_id",
    "batch_id",
    "page_id",
    "page_generation",
    "submission_ticket",
    "first_consumer",
    "payload_bytes",
    "padding_bytes",
    "flush_range_bytes",
    "allocation_kind",
    "memory_property_flags",
    "fallback",
    "queue_submit_ns",
    "wait_ns",
)

REQUIRED_COMPLETION_FIELDS = (
    "last_use_ticket",
    "completion_signal",
    "syncval_hazard_count",
    "readback_digest",
    "guard_ok",
    "mismatch_offset",
    "first_correct_frame",
    "stale_generation_residual",
    "deferred_retire_count",
)

REQUIRED_SUMMARY_FIELDS = (
    "workload",
    "event_aligned_peak_ms",
    "stutter_over_33_33_count",
    "window_p95_ms",
    "window_p99_ms",
    "worst_frame_ms",
    "geometry_queue_wait_ns",
    "texture_fence_wait_ns",
    "submit_count",
    "in_flight_high_water_bytes",
    "resident_high_water_bytes",
    "overflow_count",
    "first_visible_frame",
    "completed_payload_mib_per_s",
)

# Dense streaming timing window (P2.md §5.1 / §5.2). Fixed sequence, ≥12 geometry triggers.
DENSE_STREAM_TOTAL_FRAMES = 600
DENSE_STREAM_INTERVAL = 45
DENSE_STREAM_TRIGGER_FRAMES: Tuple[int, ...] = tuple(
    range(DENSE_STREAM_INTERVAL, DENSE_STREAM_TOTAL_FRAMES, DENSE_STREAM_INTERVAL)
)
assert len(DENSE_STREAM_TRIGGER_FRAMES) >= 12


class P2ReceiptStatus(str, Enum):
    PASSED = "passed"
    FAILED = "failed"
    REJECTED = "rejected"
    SKIPPED = "skipped"


def build_switch_state(*, g_requested: bool, u_requested: bool,
                       g_implemented: bool = False, u_implemented: bool = False) -> Dict[str, Any]:
    """Record request vs effective.

    P2.3 arms u_effective in-process when the dynamic UBO path is linked and
    adopt has not failed. Schema callers still pass u_implemented explicitly;
    cross-machine receipt wiring is P2.4.
    """
    return {
        "g_requested": int(bool(g_requested)),
        "g_effective": int(bool(g_requested) and g_implemented),
        "u_requested": int(bool(u_requested)),
        "u_effective": int(bool(u_requested) and u_implemented),
    }


def device_staging_budget_mib(*, adapter: str, discrete_6gb: bool = False) -> int:
    if discrete_6gb:
        return BUDGET_6GB_DISCRETE_STAGING_MIB
    name = (adapter or "").lower()
    if "1060" in name or "6 gb" in name or "6gb" in name:
        return BUDGET_6GB_DISCRETE_STAGING_MIB
    return BUDGET_DESKTOP_STAGING_MIB


def validate_run_table(row: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    if not isinstance(row, dict):
        return ["run table must be a dict"]
    for field in REQUIRED_RUN_FIELDS:
        if field not in row:
            errors.append(f"run.{field} missing")
    if "build_type" in row and row["build_type"] not in VALID_BUILD_TYPES:
        errors.append(f"run.build_type must be Debug|Release, got {row.get('build_type')!r}")
    sha = row.get("sha")
    if isinstance(sha, str) and (len(sha) < 7 or sha in ("", "0000000", "deadbeef" * 5)):
        errors.append("run.sha rejected (placeholder or too short)")
    for key in ("g_requested", "g_effective", "u_requested", "u_effective"):
        if key in row and row[key] not in (0, 1, False, True):
            errors.append(f"run.{key} must be 0|1")
    if row.get("g_effective") and not row.get("g_requested"):
        errors.append("run.g_effective cannot be set without g_requested")
    if row.get("u_effective") and not row.get("u_requested"):
        errors.append("run.u_effective cannot be set without u_requested")
    if row.get("build_type") == "Release" and (
            row.get("validation_enabled") or row.get("sync_validation_enabled")):
        errors.append("Release timing batch must disable Validation and SyncVal")
    if row.get("build_type") == "Debug" and row.get("validation_enabled") is False:
        errors.append("Debug correctness batch requires validation_enabled")
    return errors


def validate_request_batch_rows(rows: Sequence[Dict[str, Any]]) -> List[str]:
    errors: List[str] = []
    if not isinstance(rows, (list, tuple)):
        return ["request_batch table must be a list"]
    seen_req = set()
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            errors.append(f"request_batch[{i}] must be a dict")
            continue
        for field in REQUIRED_REQUEST_BATCH_FIELDS:
            if field not in row:
                errors.append(f"request_batch[{i}].{field} missing")
        rid = row.get("request_id")
        if rid in seen_req:
            errors.append(f"duplicate request_id {rid!r}")
        seen_req.add(rid)
        ticket = row.get("submission_ticket")
        if ticket is not None and (not isinstance(ticket, int) or ticket < 0):
            errors.append(f"request_batch[{i}].submission_ticket invalid")
        if row.get("payload_bytes") == 0 and not row.get("fallback"):
            errors.append(f"request_batch[{i}] zero payload without fallback")
    return errors


def validate_completion_rows(rows: Sequence[Dict[str, Any]]) -> List[str]:
    errors: List[str] = []
    if not isinstance(rows, (list, tuple)):
        return ["completion table must be a list"]
    for i, row in enumerate(rows):
        if not isinstance(row, dict):
            errors.append(f"completion[{i}] must be a dict")
            continue
        for field in REQUIRED_COMPLETION_FIELDS:
            if field not in row:
                errors.append(f"completion[{i}].{field} missing")
        hazards = row.get("syncval_hazard_count")
        if hazards is not None and (not isinstance(hazards, int) or hazards < 0):
            errors.append(f"completion[{i}].syncval_hazard_count invalid")
        if row.get("guard_ok") is False and row.get("mismatch_offset") in (None, -1, ""):
            errors.append(f"completion[{i}] guard failure without mismatch_offset")
        if row.get("completion_signal") in (None, "", "lost", "missing"):
            errors.append(f"completion[{i}] missing or lost completion signal")
        if row.get("first_correct_frame") in (None, "fake", "claimed_without_draw"):
            errors.append(f"completion[{i}] first_correct_frame invalid or fabricated")
    return errors


def validate_summary_table(row: Dict[str, Any]) -> List[str]:
    errors: List[str] = []
    if not isinstance(row, dict):
        return ["summary table must be a dict"]
    for field in REQUIRED_SUMMARY_FIELDS:
        if field not in row:
            errors.append(f"summary.{field} missing")
    samples = row.get("sample_count")
    if samples is not None and (not isinstance(samples, int) or samples <= 0):
        errors.append("summary.sample_count must be positive")
    return errors


def validate_p2_report(report: Dict[str, Any]) -> List[str]:
    """Validate a full versioned P2 report containing the four association tables."""
    errors: List[str] = []
    if not isinstance(report, dict):
        return ["report must be a dict"]
    if report.get("schema_version") != P2_SCHEMA_VERSION:
        errors.append(f"schema_version must be {P2_SCHEMA_VERSION}")
    if report.get("phase") != P2_PHASE:
        errors.append("phase must be P2")
    run = report.get("run")
    errors.extend(validate_run_table(run if isinstance(run, dict) else {}))
    req = report.get("request_batch", [])
    errors.extend(validate_request_batch_rows(req if isinstance(req, list) else req))
    comp = report.get("completion", [])
    errors.extend(validate_completion_rows(comp if isinstance(comp, list) else comp))
    summary = report.get("summary")
    errors.extend(validate_summary_table(summary if isinstance(summary, dict) else {}))
    if isinstance(req, list) and isinstance(comp, list) and req and not comp:
        errors.append("non-empty request_batch requires completion rows")
    # Cross-table ticket consistency
    if isinstance(req, list) and isinstance(comp, list):
        tickets = {r.get("submission_ticket") for r in req if isinstance(r, dict)}
        pages = {r.get("page_id") for r in req if isinstance(r, dict)}
        for i, c in enumerate(comp):
            if not isinstance(c, dict):
                continue
            last = c.get("last_use_ticket")
            if last is not None and tickets and last not in tickets:
                errors.append(f"completion[{i}].last_use_ticket {last!r} not in request tickets")
            page = c.get("page_id")
            if page is not None and pages and page not in pages:
                errors.append(f"completion[{i}] wrong page_id {page!r}")
    return errors
