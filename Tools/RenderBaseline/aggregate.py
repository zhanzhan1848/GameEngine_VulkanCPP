#!/usr/bin/env python3
"""Cross-platform P0/P1 receipt aggregator and Markdown summary generator."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline.parser import parse_and_validate_receipt
from Tools.RenderBaseline.p1_receipt import hardware_smoke_error
from Tools.RenderBaseline.webgpu_receipt import load_p1_browser_json
from Tools.RenderBaseline.schema import SCHEMA_VERSION

_SOFTWARE_ADAPTER_RE = re.compile(
    r"swiftshader|llvmpipe|lavapipe|software|basic render|warp|cpu",
    re.IGNORECASE,
)


def _p1_errors(matrix: dict, spec: dict, receipt: dict) -> list[str]:
    identity = receipt["identity"]
    errors = []
    for key, expected in (("phase", "P1"), ("sha", matrix.get("sha")),
                          ("run_id", matrix.get("run_id")), ("os", spec.get("expected_os"))):
        if not expected or identity.get(key) != expected:
            errors.append(f"{key} mismatch: expected {expected!r}, got {identity.get(key)!r}")
    expected_type = "build" if spec["job"] == "p1-prepare" else "run"
    if receipt["receipt_type"] != expected_type:
        errors.append(f"expected {expected_type} receipt")
    if receipt["status"] == "skipped":
        errors.append("routed P1 job was skipped")
    if receipt["status"] != "passed":
        return errors
    for key in ("input_fingerprint", "artifact_fingerprint"):
        if not re.fullmatch(r"sha256:(?:[a-f0-9]{16}|[a-f0-9]{64})", str(identity.get(key))):
            errors.append(f"invalid {key}")
    metrics = {}
    for m in receipt["metrics"]:
        name = m["metric"]
        if name in metrics:
            errors.append(f"duplicate metric {name}")
        if m["status"] == "ok":
            value = m.get("value")
            if (type(value) not in (int, float) or not math.isfinite(value)
                    or type(m["sample_count"]) is not int or m["sample_count"] <= 0):
                errors.append(f"invalid samples for {name}")
            else:
                metrics[name] = value
    if spec["job"] == "p1-linux-vulkan" and metrics.get("lavapipe_offscreen_pixels_verified") != 4096:
        errors.append("incomplete lavapipe pixel verification")
    if (identity.get("request_without_draw") or metrics.get("p1_page_requests", 0) > 0):
        if max(metrics.get("p1_draw_verified", 0), metrics.get("draw_verified", 0)) <= 0:
            errors.append("request without draw: missing draw verification evidence")
    if error := hardware_smoke_error(receipt):
        errors.append(error)
    return errors


def _job_phase(spec_or_row: Dict[str, Any], job_name: str = "") -> str:
    phase = spec_or_row.get("phase")
    if isinstance(phase, str) and phase.strip():
        return phase.strip()
    name = job_name or str(spec_or_row.get("job", ""))
    return "P1" if name.startswith("p1-") else "P0"


def aggregate_reports(
    expected_matrix: Dict[str, Any],
    receipts: List[Dict[str, Any]],
) -> Dict[str, Any]:
    by_job: Dict[str, List[Dict[str, Any]]] = {}
    for rec in receipts:
        job = rec.get("job", "unknown")
        by_job.setdefault(job, []).append(rec)

    rows: List[Dict[str, Any]] = []
    job_phase_by_name: Dict[str, str] = {}

    for spec in expected_matrix.get("jobs", []):
        job = spec["job"]
        job_phase = _job_phase(spec, job)
        job_phase_by_name[job] = job_phase
        required = bool(spec.get("required", False))
        routed = bool(spec.get("routed", False))
        route_status = spec.get("route_status", "routed")
        expected_adapter_kind = spec.get("expected_adapter_kind", "any")
        required_evidence = list(spec.get("required_evidence", []))
        qualification_status = spec.get("qualification_status", "pending")
        aa_status = spec.get("aa_status", "pending_aa")

        job_receipts = by_job.get(job, [])
        if not routed:
            rows.append(
                {
                    "job": job,
                    "phase": job_phase,
                    "required": required,
                    "routed": False,
                    "aggregate_status": route_status,
                    "qualification_status": qualification_status,
                    "aa_status": aa_status,
                    "reason": spec.get("reason", ""),
                    "receipts": [],
                }
            )
            continue

        if not job_receipts:
            agg_status = "missing_artifact"
            rows.append(
                {
                    "job": job,
                    "phase": job_phase,
                    "required": required,
                    "routed": True,
                    "aggregate_status": agg_status,
                    "qualification_status": qualification_status,
                    "aa_status": aa_status,
                    "reason": "Routed job produced no receipt artifact",
                    "receipts": [],
                }
            )
            continue

        row_status = "passed"
        row_reasons: List[str] = []
        if job_phase == "P1" and len(job_receipts) != 1:
            row_status = "failed"
            row_reasons.append("expected one P1 receipt per job, cannot merge different runs")
        row_qualification = qualification_status
        row_aa_status = aa_status
        observed_ok_metrics: set[str] = set()
        software_sync_boundary_compat = False
        for rec in job_receipts:
            parsed = parse_and_validate_receipt(rec)
            if not parsed["valid"]:
                row_status = "invalid_receipt"
                row_reasons.extend(parsed["errors"])
                continue

            identity = rec.get("identity", {}) if isinstance(rec.get("identity"), dict) else {}
            if job_phase == "P1":
                errors = _p1_errors(expected_matrix, spec, rec)
                if errors:
                    row_status = "failed"
                    row_reasons.extend(errors)
                    continue

            rec_status = rec.get("status")
            actual_adapter_kind = str(identity.get("adapter_kind", "unknown"))
            actual_adapter_name = str(identity.get("adapter", ""))
            rec_fallback = str(identity.get("fallback", ""))
            # Never allow a software adapter to masquerade as hardware.
            if actual_adapter_kind == "hardware" and (
                _SOFTWARE_ADAPTER_RE.search(actual_adapter_name)
                or rec_fallback.startswith("software_only")
            ):
                actual_adapter_kind = "software"

            if rec_status == "failed":
                row_status = "failed"
                fail_reasons = [
                    str(m.get("reason"))
                    for m in rec.get("metrics", [])
                    if isinstance(m, dict) and m.get("reason")
                ]
                row_reasons.append(
                    "; ".join(dict.fromkeys(fail_reasons)) if fail_reasons else "receipt reported status=failed"
                )
            elif rec_status == "unavailable":
                if expected_adapter_kind == "hardware":
                    row_status = "failed"
                    unavail_reasons = [
                        str(m.get("reason"))
                        for m in rec.get("metrics", [])
                        if isinstance(m, dict) and m.get("reason")
                    ]
                    reason_detail = (
                        "; ".join(dict.fromkeys(unavail_reasons))
                        if unavail_reasons
                        else "hardware job reported unavailable"
                    )
                    row_reasons.append(f"hardware job reported unavailable: {reason_detail}")
                else:
                    row_status = "unavailable"
                    row_qualification = "unsupported" if rec_fallback == "capability_unsupported" else "unavailable"
                    unavail_reasons = [
                        str(m.get("reason"))
                        for m in rec.get("metrics", [])
                        if isinstance(m, dict) and m.get("reason")
                    ]
                    row_reasons.append(
                        "; ".join(dict.fromkeys(unavail_reasons))
                        if unavail_reasons
                        else "adapter unavailable in CI environment"
                    )
            elif expected_adapter_kind != "any" and actual_adapter_kind != expected_adapter_kind:
                row_status = "adapter_mismatch"
                if actual_adapter_kind == "software":
                    row_qualification = "software_only"
                    row_aa_status = "not_applicable_software"
                row_reasons.append(
                    f"expected adapter_kind='{expected_adapter_kind}', got '{actual_adapter_kind}'"
                )
            elif rec_status == "passed":
                if expected_adapter_kind == "hardware" and actual_adapter_kind == "hardware":
                    row_qualification = "hardware_smoke" if job_phase == "P1" else "qualified"
                elif expected_adapter_kind == "any":
                    if actual_adapter_kind == "software":
                        row_qualification = "software_only"
                        row_aa_status = "not_applicable_software"
                        if rec_fallback.startswith("software_only_sync_boundary"):
                            software_sync_boundary_compat = True
                    elif rec_fallback.startswith("capability_unsupported"):
                        row_qualification = "unsupported"
                    elif actual_adapter_kind == "hardware":
                        row_qualification = "qualified"

            for m in rec.get("metrics", []):
                if (
                    isinstance(m, dict)
                    and m.get("status") == "ok"
                    and m.get("value") is not None
                    and float(m.get("value", 0.0)) > 0.0
                    and int(m.get("sample_count", 0)) > 0
                ):
                    observed_ok_metrics.add(str(m.get("metric", "")))

        if row_status == "passed" and required_evidence:
            missing_ev = [ev for ev in required_evidence if ev not in observed_ok_metrics]
            if missing_ev:
                if (
                    software_sync_boundary_compat
                    and row_qualification == "software_only"
                    and "software_compat_verified" in observed_ok_metrics
                ):
                    row_reasons.append(
                        f"software_only compatibility boundary (not hardware qualified); deferred on software adapter: {', '.join(missing_ev)}"
                    )
                else:
                    row_status = "missing_real_evidence"
                    row_reasons.append(f"missing required real-scene evidence: {', '.join(missing_ev)}")

        rows.append(
            {
                "job": job,
                "phase": job_phase,
                "required": required,
                "routed": True,
                "aggregate_status": row_status,
                "qualification_status": row_qualification,
                "aa_status": row_aa_status,
                "reason": "; ".join(row_reasons) if row_reasons else spec.get("reason", ""),
                "receipts": job_receipts,
            }
        )

    def _phase_passed(phase: str) -> bool:
        ok = True
        for row in rows:
            if _job_phase(row, row.get("job", "")) != phase:
                continue
            if row.get("required") and row.get("aggregate_status") != "passed":
                ok = False
        return ok

    has_p0_jobs = any(_job_phase(r, r.get("job", "")) == "P0" for r in rows)
    has_p1_jobs = any(_job_phase(r, r.get("job", "")) == "P1" for r in rows)
    # overall_passed remains the P0 rollup for backward compatibility with P0 consumers.
    overall_passed = _phase_passed("P0") if has_p0_jobs else False
    p1_overall_passed = _phase_passed("P1") if has_p1_jobs else False

    rows_by_job = {row["job"]: row for row in rows}
    p0_signoff_blockers: List[str] = []
    p1_signoff_blockers: List[str] = []

    def _has_verified_hardware_receipt(row: Optional[Dict[str, Any]], required_metric: str, min_value: float = 0.0) -> Tuple[bool, str]:
        if not row:
            return False, "missing from expected matrix"
        if not row.get("routed"):
            return False, f"{row.get('aggregate_status', 'skipped')} ({row.get('qualification_status', 'pending_runner')})"
        if row.get("aggregate_status") != "passed":
            return False, f"{row.get('aggregate_status', 'failed')}: {row.get('reason', '')}".rstrip(": ")
        for rec in row.get("receipts", []):
            if not isinstance(rec, dict) or rec.get("status") != "passed":
                continue
            identity = rec.get("identity") if isinstance(rec.get("identity"), dict) else {}
            adapter_kind = str(identity.get("adapter_kind", "unknown"))
            adapter_name = str(identity.get("adapter", ""))
            fallback = str(identity.get("fallback", ""))
            if adapter_kind != "hardware" or _SOFTWARE_ADAPTER_RE.search(adapter_name) or fallback.startswith("software_only"):
                continue
            for m in rec.get("metrics", []):
                if (
                    isinstance(m, dict)
                    and str(m.get("metric", "")) == required_metric
                    and m.get("status") == "ok"
                    and m.get("value") is not None
                    and float(m.get("value", 0.0)) > min_value
                    and int(m.get("sample_count", 0)) > 0
                ):
                    return True, ""
        return False, f"no verified hardware receipt with metric '{required_metric}'"

    if has_p0_jobs:
        win_ok, win_reason = _has_verified_hardware_receipt(rows_by_job.get("windows-gpu"), "d3d12_gpu_ms", min_value=0.0)
        if not win_ok:
            p0_signoff_blockers.append(f"windows-gpu: {win_reason}")

        webgpu_ok, webgpu_reason = _has_verified_hardware_receipt(rows_by_job.get("webgpu-browser"), "mode12_tiers_verified", min_value=0.0)
        if not webgpu_ok:
            p0_signoff_blockers.append(f"webgpu-browser: {webgpu_reason}")
    else:
        p0_signoff_blockers.append("baseline_phase excludes P0")

    if has_p1_jobs:
        p1_win_ok, p1_win_reason = _has_verified_hardware_receipt(
            rows_by_job.get("p1-windows-gpu"), "d3d12_gpu_ms", min_value=0.0
        )
        if not p1_win_ok:
            p1_signoff_blockers.append(f"p1-windows-gpu: {p1_win_reason}")

        p1_web_ok, p1_web_reason = _has_verified_hardware_receipt(
            rows_by_job.get("p1-webgpu-browser"), "p1_shared_regression_verified", min_value=0.0
        )
        if not p1_web_ok:
            p1_signoff_blockers.append(f"p1-webgpu-browser: {p1_web_reason}")
    else:
        p1_signoff_blockers.append("baseline_phase excludes P1")

    p0_signed_off = bool(has_p0_jobs and overall_passed and not p0_signoff_blockers)
    p1_hardware_smoke_passed = bool(has_p1_jobs and p1_overall_passed and not p1_signoff_blockers)
    # All current P1 jobs are model or smoke jobs. None validates native A/B acceptance.
    if has_p1_jobs:
        p1_signoff_blockers.extend([
            "Missing native SC/Nanite A/B and fallback runs with owner snapshots and post-drain checks",
            "Missing page payload and draw verification, image comparisons and device timing windows",
        ])

    return {
        "schema_version": SCHEMA_VERSION,
        "phase": expected_matrix.get("phase", "P0"),
        "sha": expected_matrix.get("sha", ""),
        "overall_passed": overall_passed,
        "p0_signed_off": p0_signed_off,
        "p0_signoff_blockers": p0_signoff_blockers,
        "p1_overall_passed": p1_overall_passed,
        "p1_hardware_smoke_passed": p1_hardware_smoke_passed,
        "p1_signed_off": p1_hardware_smoke_passed and not p1_signoff_blockers,
        "p1_signoff_blockers": p1_signoff_blockers,
        "rows": rows,
    }


def render_markdown_summary(report: Dict[str, Any]) -> str:
    overall_passed = bool(report.get("overall_passed"))
    p0_signed_off = bool(report.get("p0_signed_off"))
    p1_signed_off = bool(report.get("p1_signed_off"))
    p1_overall = bool(report.get("p1_overall_passed"))
    blockers = list(report.get("p0_signoff_blockers") or [])
    p1_blockers = list(report.get("p1_signoff_blockers") or [])
    if p0_signed_off:
        signoff_line = "- **P0 Sign-Off**: SIGNED OFF"
    elif overall_passed:
        signoff_line = "- **P0 Sign-Off**: NOT SIGNED OFF (路由子集通过，P0 未签收)"
    else:
        signoff_line = "- **P0 Sign-Off**: NOT SIGNED OFF"

    if p1_signed_off:
        p1_signoff_line = "- **P1 Sign-Off**: SIGNED OFF"
    elif p1_overall:
        p1_signoff_line = "- **P1 Sign-Off**: NOT SIGNED OFF (路由子集通过，P1 未签收)"
    elif "baseline_phase excludes P1" in p1_blockers:
        p1_signoff_line = "- **P1 Sign-Off**: NOT REQUESTED"
    else:
        p1_signoff_line = "- **P1 Sign-Off**: NOT SIGNED OFF"

    lines = [
        f"# Cross-Backend Baseline Summary (`{report.get('sha', '')[:8]}`)",
        "",
        f"- **Phase**: `{report.get('phase', 'P0')}`",
        f"- **P0 Overall Status**: {'PASSED' if overall_passed else 'FAILED'}",
        signoff_line,
    ]
    if blockers:
        lines.append(f"- **P0 Sign-Off Blockers**: {'; '.join(blockers)}")
    lines.append(f"- **P1 Overall Status**: {'PASSED' if p1_overall else 'FAILED'}")
    if "baseline_phase excludes P1" not in p1_blockers:
        lines.append(f"- **P1 Hardware Smoke**: {'PASSED' if report.get('p1_hardware_smoke_passed') else 'INCOMPLETE'}")
    lines.append(p1_signoff_line)
    if p1_blockers:
        lines.append(f"- **P1 Sign-Off Blockers**: {'; '.join(p1_blockers)}")
    lines.extend([
        f"- **Schema Version**: `{report.get('schema_version')}`",
        "",
        "| Job | Phase | Required | Routed | Status | Qualification | A/A | Reason |",
        "|---|---|---|---|---|---|---|---|",
    ])
    for row in report.get("rows", []):
        lines.append(
            f"| `{row['job']}` | `{row.get('phase', 'P0')}` | {row['required']} | {row['routed']} | `{row['aggregate_status']}` | `{row.get('qualification_status', 'unknown')}` | `{row.get('aa_status', 'unknown')}` | {row['reason']} |"
        )
    lines.append("")
    return "\n".join(lines)


def format_aggregate_failure_report(
    report: Dict[str, Any],
    *,
    out_json: str | Path | None = None,
    out_md: str | Path | None = None,
) -> str:
    lines = ["[aggregate] FAILED"]
    if out_md is not None:
        lines.append(f"[aggregate] summary: {out_md}")
    if out_json is not None:
        lines.append(f"[aggregate] report: {out_json}")
    for row in report.get("rows", []):
        if row.get("required") and row.get("aggregate_status") != "passed":
            lines.append(
                f"  - job={row.get('job')} status={row.get('aggregate_status')} "
                f"qualification={row.get('qualification_status')} reason={row.get('reason')}"
            )
            for rec in row.get("receipts", []):
                for m in rec.get("metrics", []):
                    if isinstance(m, dict) and m.get("status") != "ok":
                        lines.append(
                            f"      metric={m.get('metric')} status={m.get('status')} "
                            f"value={m.get('value')} reason={m.get('reason')}"
                        )
                mode_results = rec.get("mode_results")
                if isinstance(mode_results, dict):
                    for run_key, mr in mode_results.items():
                        if isinstance(mr, dict) and mr.get("status") != "hardware_verified":
                            lines.append(
                                f"      mode={run_key} status={mr.get('status')} reason={mr.get('reason', '')}"
                            )
    return "\n".join(lines)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aggregate P0/P1 render baseline receipts.")
    parser.add_argument("--expected-matrix", required=True, help="Path to expected-matrix.json")
    parser.add_argument("--receipts-dir", required=True, help="Directory containing receipt JSON files")
    parser.add_argument("--out-json", required=True, help="Output path for aggregate-report.json")
    parser.add_argument("--out-md", required=True, help="Output path for summary.md")
    args = parser.parse_args(argv)

    matrix = json.loads(Path(args.expected_matrix).read_text(encoding="utf-8"))
    receipts: List[Dict[str, Any]] = []
    receipts_dir = Path(args.receipts_dir)
    if receipts_dir.exists():
        for path in sorted(receipts_dir.rglob("*.json")):
            if path.name in ("expected-matrix.json", "aggregate-report.json", "expected-matrix-p1.json"):
                continue
            try:
                text = path.read_text(encoding="utf-8")
                data = json.loads(text)
                if isinstance(data, dict) and "receipt_type" in data:
                    if data.get("job") == "p1-webgpu-browser":
                        data = load_p1_browser_json(text)
                    receipts.append(data)
            except Exception as exc:
                receipts.append(
                    {
                        "schema_version": SCHEMA_VERSION,
                        "receipt_type": "run",
                        "job": path.stem,
                        "status": "failed",
                        "identity": {},
                        "metrics": [],
                        "parse_error": str(exc),
                    }
                )

    report = aggregate_reports(matrix, receipts)
    Path(args.out_json).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_json).write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    md = render_markdown_summary(report)
    Path(args.out_md).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out_md).write_text(md, encoding="utf-8")

    # Fail the step if any required routed job (P0 or P1) failed.
    any_required_failed = any(
        row.get("required") and row.get("aggregate_status") != "passed" for row in report.get("rows", [])
    )
    if any_required_failed:
        print(format_aggregate_failure_report(report, out_json=args.out_json, out_md=args.out_md))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
