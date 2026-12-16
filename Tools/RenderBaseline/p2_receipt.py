#!/usr/bin/env python3
"""Parse, validate, and aggregate versioned P2 reports (four association tables)."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline.p2_schema import (
    DENSE_STREAM_INTERVAL,
    DENSE_STREAM_TOTAL_FRAMES,
    DENSE_STREAM_TRIGGER_FRAMES,
    P2_PHASE,
    P2_SCHEMA_VERSION,
    P2ReceiptStatus,
    build_switch_state,
    device_staging_budget_mib,
    validate_p2_report,
)

_REJECT_REASONS = (
    "wrong_sha",
    "lost_ticket",
    "fake_first_use",
    "wrong_page",
    "missing_build_type",
    "empty_sample",
    "placeholder_timing",
    "staging_budget_exceeded",
)


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def load_report(path: Path) -> Dict[str, Any]:
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict):
        raise ValueError(f"{path}: report must be a JSON object")
    return data


def reject_reasons(report: Dict[str, Any], *, expected_sha: Optional[str] = None) -> List[str]:
    """Return human-readable rejection reasons. Empty list means structurally acceptable."""
    reasons: List[str] = []
    errors = validate_p2_report(report)
    reasons.extend(errors)

    run = report.get("run") if isinstance(report.get("run"), dict) else {}
    if expected_sha and run.get("sha") and run.get("sha") != expected_sha:
        reasons.append("wrong_sha")
    if "build_type" not in run or run.get("build_type") in (None, "", "unknown"):
        if "run.build_type missing" not in reasons and "missing_build_type" not in reasons:
            reasons.append("missing_build_type")

    req = report.get("request_batch") if isinstance(report.get("request_batch"), list) else []
    comp = report.get("completion") if isinstance(report.get("completion"), list) else []
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}

    # Lost ticket: submission recorded but completion_signal absent/lost.
    for i, row in enumerate(req):
        if not isinstance(row, dict):
            continue
        ticket = row.get("submission_ticket")
        if ticket is None:
            continue
        matched = [
            c for c in comp
            if isinstance(c, dict) and (
                c.get("last_use_ticket") == ticket or c.get("completion_signal") == ticket
            )
        ]
        if not matched:
            reasons.append("lost_ticket")
            break
        if any(c.get("completion_signal") in ("lost", "missing", None, "") for c in matched):
            reasons.append("lost_ticket")
            break

    for i, c in enumerate(comp):
        if not isinstance(c, dict):
            continue
        if c.get("first_correct_frame") in ("fake", "claimed_without_draw"):
            reasons.append("fake_first_use")
        if c.get("first_consumer_verified") is False:
            reasons.append("fake_first_use")
        page = c.get("page_id")
        if page is not None and req:
            pages = {r.get("page_id") for r in req if isinstance(r, dict)}
            if page not in pages:
                reasons.append("wrong_page")

    # Empty sample: no requests, no legacy A-group reference, and no positive sample_count.
    legacy = report.get("legacy_a_group_ref")
    is_measured = report.get("measured") is True
    if is_measured:
        # Measured reports must never pass on empty request/completion tables or zero placeholder timings.
        if not req or not comp:
            reasons.append("empty_sample")
        if run.get("build_type") == "Release":
            timing_keys = ("window_p95_ms", "window_p99_ms", "worst_frame_ms")
            bad_timing = False
            for k in timing_keys:
                v = summary.get(k)
                if not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0.0:
                    bad_timing = True
                    break
            samples = summary.get("sample_count")
            if not isinstance(samples, int) or samples <= 0:
                bad_timing = True
            if bad_timing:
                reasons.append("placeholder_timing")
    elif (not req and not legacy
            and (not summary or summary.get("sample_count") in (0, None))):
        reasons.append("empty_sample")

    # Enforce pre-registered staging budget ceiling when real allocation / resident data is present.
    budget = report.get("budget") if isinstance(report.get("budget"), dict) else {}
    budget_mib = budget.get("staging_mib")
    if isinstance(budget_mib, (int, float)) and budget_mib > 0:
        budget_bytes = int(budget_mib) * 1024 * 1024
        for field in ("resident_high_water_bytes", "in_flight_high_water_bytes"):
            val = summary.get(field)
            if isinstance(val, (int, float)) and val > budget_bytes:
                reasons.append("staging_budget_exceeded")
                break
        for budget_field in ("staging_allocated_bytes", "staging_physical_peak_bytes"):
            allocated_bytes = budget.get(budget_field)
            if isinstance(allocated_bytes, (int, float)) and allocated_bytes > budget_bytes:
                reasons.append("staging_budget_exceeded")
                break

    # In Debug correctness batches, guard_ok and readback_digest must not be unobserved/null.
    if run.get("build_type") == "Debug" and comp:
        for c in comp:
            if isinstance(c, dict) and (c.get("guard_ok") is None or c.get("readback_digest") in (None, "")):
                reasons.append("missing_debug_correctness_evidence")
                break

    # Deduplicate while preserving order
    seen = set()
    ordered: List[str] = []
    for r in reasons:
        key = r if r in _REJECT_REASONS else r
        if key not in seen:
            seen.add(key)
            ordered.append(r)
    return ordered


def accept_report(report: Dict[str, Any], *, expected_sha: Optional[str] = None) -> Dict[str, Any]:
    reasons = reject_reasons(report, expected_sha=expected_sha)
    status = P2ReceiptStatus.PASSED.value if not reasons else P2ReceiptStatus.REJECTED.value
    return {
        "schema_version": P2_SCHEMA_VERSION,
        "phase": P2_PHASE,
        "status": status,
        "rejection_reasons": reasons,
        "report_fingerprint": _fingerprint(report),
    }


def build_minimal_a_group_report(
    *,
    sha: str,
    build_type: str,
    validation_enabled: bool,
    sync_validation_enabled: bool,
    g_requested: bool = False,
    u_requested: bool = False,
    adapter: str = "Apple M4 Pro",
    driver: str = "MoltenVK",
    trajectory: str = "v5_motion_600",
    command: str = "p2_a_group",
    exit_code: int = 0,
    legacy_a_group_ref: Optional[str] = "p0_upload:startup",
    discrete_6gb: bool = False,
) -> Dict[str, Any]:
    """Construct a valid A-group (G/U off) wrapper that still ties to recalculable legacy counts."""
    switches = build_switch_state(g_requested=g_requested, u_requested=u_requested)
    budget = device_staging_budget_mib(adapter=adapter, discrete_6gb=discrete_6gb)
    return {
        "schema_version": P2_SCHEMA_VERSION,
        "phase": P2_PHASE,
        "legacy_a_group_ref": legacy_a_group_ref,
        "budget": {
            "staging_mib": budget,
            "dynamic_ubo_mib": 1,
            "logical_page_candidates_kib": [512, 1024],
        },
        "run": {
            "sha": sha,
            "dirty": False,
            "build_type": build_type,
            "validation_enabled": bool(validation_enabled),
            "sync_validation_enabled": bool(sync_validation_enabled),
            "binary_digest": "sha256:pending_local_binary",
            "shader_digest": "sha256:pending_local_shaders",
            "asset_digest": "sha256:pending_local_assets",
            **switches,
            "adapter": adapter,
            "driver": driver,
            "cache": "sdf_hit",
            "trajectory": trajectory,
            "command": command,
            "exit_code": exit_code,
        },
        "request_batch": [],
        "completion": [],
        "summary": {
            "workload": "a_group_baseline",
            "event_aligned_peak_ms": 0.0,
            "stutter_over_33_33_count": 0,
            "window_p95_ms": 0.0,
            "window_p99_ms": 0.0,
            "worst_frame_ms": 0.0,
            "geometry_queue_wait_ns": 0,
            "texture_fence_wait_ns": 0,
            "submit_count": 0,
            "in_flight_high_water_bytes": 0,
            "resident_high_water_bytes": 0,
            "overflow_count": 0,
            "first_visible_frame": None,
            "completed_payload_mib_per_s": 0.0,
            "sample_count": 1,
        },
        "dense_stream_plan": {
            "total_frames": DENSE_STREAM_TOTAL_FRAMES,
            "interval": DENSE_STREAM_INTERVAL,
            "trigger_frames": list(DENSE_STREAM_TRIGGER_FRAMES),
            "trigger_count": len(DENSE_STREAM_TRIGGER_FRAMES),
        },
    }


def aggregate_p2_reports(
    reports: Sequence[Dict[str, Any]],
    *,
    expected_sha: Optional[str] = None,
) -> Dict[str, Any]:
    accepted: List[Dict[str, Any]] = []
    rejected: List[Dict[str, Any]] = []
    for report in reports:
        verdict = accept_report(report, expected_sha=expected_sha)
        entry = {"verdict": verdict, "report": report}
        if verdict["status"] == P2ReceiptStatus.PASSED.value:
            accepted.append(entry)
        else:
            rejected.append(entry)
    return {
        "schema_version": P2_SCHEMA_VERSION,
        "phase": P2_PHASE,
        "expected_sha": expected_sha,
        "accepted_count": len(accepted),
        "rejected_count": len(rejected),
        "accepted": accepted,
        "rejected": rejected,
        "status": (
            P2ReceiptStatus.PASSED.value
            if accepted and not rejected
            else P2ReceiptStatus.FAILED.value
        ),
    }


def inject_fault(report: Dict[str, Any], fault: str) -> Dict[str, Any]:
    """Clone a valid report and inject one prepare-time fault used by CI negative tests."""
    import copy
    out = copy.deepcopy(report)
    if fault == "wrong_sha":
        out["run"]["sha"] = "0" * 40
    elif fault == "lost_ticket":
        out["request_batch"] = [{
            "request_id": 1,
            "batch_id": 1,
            "page_id": 7,
            "page_generation": 1,
            "submission_ticket": 42,
            "first_consumer": "RenderMesh::Draw",
            "payload_bytes": 4096,
            "padding_bytes": 0,
            "flush_range_bytes": 4096,
            "allocation_kind": "geometry_page",
            "memory_property_flags": 2,
            "fallback": False,
            "queue_submit_ns": 100,
            "wait_ns": 0,
        }]
        out["completion"] = [{
            "last_use_ticket": 42,
            "completion_signal": "lost",
            "syncval_hazard_count": 0,
            "readback_digest": "sha256:x",
            "guard_ok": True,
            "mismatch_offset": -1,
            "first_correct_frame": 10,
            "stale_generation_residual": 0,
            "deferred_retire_count": 0,
            "page_id": 7,
            "first_consumer_verified": True,
        }]
        out.pop("legacy_a_group_ref", None)
    elif fault == "fake_first_use":
        out["request_batch"] = [{
            "request_id": 1,
            "batch_id": 1,
            "page_id": 3,
            "page_generation": 1,
            "submission_ticket": 9,
            "first_consumer": "claimed",
            "payload_bytes": 1024,
            "padding_bytes": 0,
            "flush_range_bytes": 1024,
            "allocation_kind": "geometry_page",
            "memory_property_flags": 2,
            "fallback": False,
            "queue_submit_ns": 10,
            "wait_ns": 0,
        }]
        out["completion"] = [{
            "last_use_ticket": 9,
            "completion_signal": 9,
            "syncval_hazard_count": 0,
            "readback_digest": "sha256:x",
            "guard_ok": True,
            "mismatch_offset": -1,
            "first_correct_frame": "claimed_without_draw",
            "stale_generation_residual": 0,
            "deferred_retire_count": 0,
            "page_id": 3,
            "first_consumer_verified": False,
        }]
        out.pop("legacy_a_group_ref", None)
    elif fault == "wrong_page":
        out["request_batch"] = [{
            "request_id": 1,
            "batch_id": 1,
            "page_id": 1,
            "page_generation": 1,
            "submission_ticket": 5,
            "first_consumer": "RenderMesh::Draw",
            "payload_bytes": 2048,
            "padding_bytes": 0,
            "flush_range_bytes": 2048,
            "allocation_kind": "geometry_page",
            "memory_property_flags": 2,
            "fallback": False,
            "queue_submit_ns": 10,
            "wait_ns": 0,
        }]
        out["completion"] = [{
            "last_use_ticket": 5,
            "completion_signal": 5,
            "syncval_hazard_count": 0,
            "readback_digest": "sha256:x",
            "guard_ok": True,
            "mismatch_offset": -1,
            "first_correct_frame": 12,
            "stale_generation_residual": 0,
            "deferred_retire_count": 0,
            "page_id": 99,
            "first_consumer_verified": True,
        }]
        out.pop("legacy_a_group_ref", None)
    elif fault == "missing_build_type":
        out["run"].pop("build_type", None)
    elif fault == "empty_sample":
        out["request_batch"] = []
        out["completion"] = []
        out.pop("legacy_a_group_ref", None)
        out["summary"]["sample_count"] = 0
    elif fault == "placeholder_timing":
        out["measured"] = True
        out["run"]["build_type"] = "Release"
        out["run"]["validation_enabled"] = False
        out["run"]["sync_validation_enabled"] = False
        out["request_batch"] = [{
            "request_id": 1,
            "batch_id": 1,
            "page_id": 1,
            "page_generation": 1,
            "submission_ticket": 1,
            "first_consumer": "RenderMesh::Draw",
            "payload_bytes": 4096,
            "padding_bytes": 0,
            "flush_range_bytes": 4096,
            "allocation_kind": "geometry_page",
            "memory_property_flags": 6,
            "fallback": False,
            "queue_submit_ns": 1000,
            "wait_ns": 0,
        }]
        out["completion"] = [{
            "last_use_ticket": 1,
            "completion_signal": 1,
            "syncval_hazard_count": 0,
            "readback_digest": "sha256:timing_no_readback",
            "guard_ok": True,
            "mismatch_offset": -1,
            "first_correct_frame": 45,
            "stale_generation_residual": 0,
            "deferred_retire_count": 0,
            "page_id": 1,
            "first_consumer_verified": True,
        }]
        out["summary"]["window_p95_ms"] = 0.0
        out["summary"]["window_p99_ms"] = 0.0
        out["summary"]["worst_frame_ms"] = 0.0
        out["summary"]["sample_count"] = 600
    elif fault == "staging_budget_exceeded":
        out["budget"]["staging_mib"] = 32
        out["budget"]["staging_allocated_bytes"] = 64 * 1024 * 1024
        out["summary"]["resident_high_water_bytes"] = 64 * 1024 * 1024
    else:
        raise ValueError(f"unknown fault {fault!r}")
    return out


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Validate / aggregate versioned P2 reports")
    parser.add_argument("reports", nargs="*", type=Path, help="P2 report JSON files")
    parser.add_argument("--expected-sha", default=None)
    parser.add_argument("--out", type=Path, default=None)
    parser.add_argument("--inject-faults", action="store_true",
                        help="Build a valid A report and inject prepare faults; expect all rejected")
    args = parser.parse_args(argv)

    if args.inject_faults:
        base = build_minimal_a_group_report(
            sha=args.expected_sha or "a" * 40,
            build_type="Debug",
            validation_enabled=True,
            sync_validation_enabled=True,
        )
        results = []
        for fault in _REJECT_REASONS:
            bad = inject_fault(base, fault)
            verdict = accept_report(bad, expected_sha=args.expected_sha or base["run"]["sha"])
            results.append({"fault": fault, "verdict": verdict})
            if verdict["status"] != P2ReceiptStatus.REJECTED.value:
                print(f"FAULT {fault} was not rejected: {verdict}", file=sys.stderr)
                return 2
            if fault == "wrong_sha":
                # wrong_sha injection changes sha; also pass expected_sha to force mismatch
                v2 = accept_report(bad, expected_sha="b" * 40)
                if "wrong_sha" not in v2["rejection_reasons"] and not any(
                        "sha" in r for r in v2["rejection_reasons"]):
                    print("wrong_sha not detected against expected_sha", file=sys.stderr)
                    return 2
        summary = {"status": "passed", "faults": results}
        text = json.dumps(summary, indent=2) + "\n"
        if args.out:
            args.out.write_text(text, encoding="utf-8")
        else:
            sys.stdout.write(text)
        return 0

    if not args.reports:
        parser.error("provide report paths or --inject-faults")

    reports = [load_report(p) for p in args.reports]
    agg = aggregate_p2_reports(reports, expected_sha=args.expected_sha)
    text = json.dumps(agg, indent=2) + "\n"
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    return 0 if agg["status"] == P2ReceiptStatus.PASSED.value else 1


if __name__ == "__main__":
    raise SystemExit(main())
