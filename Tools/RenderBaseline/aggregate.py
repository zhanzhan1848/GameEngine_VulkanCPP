#!/usr/bin/env python3
"""Cross-platform P0 receipt aggregator and Markdown summary generator."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline.parser import parse_and_validate_receipt
from Tools.RenderBaseline.schema import SCHEMA_VERSION


def aggregate_reports(
    expected_matrix: Dict[str, Any],
    receipts: List[Dict[str, Any]],
) -> Dict[str, Any]:
    by_job: Dict[str, List[Dict[str, Any]]] = {}
    for rec in receipts:
        job = rec.get("job", "unknown")
        by_job.setdefault(job, []).append(rec)

    rows: List[Dict[str, Any]] = []
    overall_passed = True

    for spec in expected_matrix.get("jobs", []):
        job = spec["job"]
        required = bool(spec.get("required", False))
        routed = bool(spec.get("routed", False))
        route_status = spec.get("route_status", "routed")
        expected_adapter_kind = spec.get("expected_adapter_kind", "any")

        job_receipts = by_job.get(job, [])
        if not routed:
            rows.append(
                {
                    "job": job,
                    "required": required,
                    "routed": False,
                    "aggregate_status": route_status,
                    "reason": spec.get("reason", ""),
                    "receipts": [],
                }
            )
            continue

        if not job_receipts:
            agg_status = "missing_artifact"
            if required:
                overall_passed = False
            rows.append(
                {
                    "job": job,
                    "required": required,
                    "routed": True,
                    "aggregate_status": agg_status,
                    "reason": "Routed job produced no receipt artifact",
                    "receipts": [],
                }
            )
            continue

        row_status = "passed"
        row_reasons: List[str] = []
        for rec in job_receipts:
            parsed = parse_and_validate_receipt(rec)
            if not parsed["valid"]:
                row_status = "invalid_receipt"
                row_reasons.extend(parsed["errors"])
                continue

            rec_status = rec.get("status")
            actual_adapter_kind = rec.get("identity", {}).get("adapter_kind", "unknown")
            if expected_adapter_kind != "any" and actual_adapter_kind != expected_adapter_kind:
                row_status = "adapter_mismatch"
                row_reasons.append(
                    f"expected adapter_kind='{expected_adapter_kind}', got '{actual_adapter_kind}'"
                )
            elif rec_status == "failed":
                row_status = "failed"
                row_reasons.append("receipt reported status=failed")
            elif rec_status == "unavailable" and expected_adapter_kind == "hardware":
                row_status = "failed"
                row_reasons.append("hardware job reported unavailable")

        if required and row_status != "passed":
            overall_passed = False

        rows.append(
            {
                "job": job,
                "required": required,
                "routed": True,
                "aggregate_status": row_status,
                "reason": "; ".join(row_reasons) if row_reasons else spec.get("reason", ""),
                "receipts": job_receipts,
            }
        )

    return {
        "schema_version": SCHEMA_VERSION,
        "phase": expected_matrix.get("phase", "P0"),
        "sha": expected_matrix.get("sha", ""),
        "overall_passed": overall_passed,
        "rows": rows,
    }


def render_markdown_summary(report: Dict[str, Any]) -> str:
    lines = [
        f"# P0 Cross-Backend Baseline Summary (`{report.get('sha', '')[:8]}`)",
        "",
        f"- **Overall Status**: {'PASSED' if report.get('overall_passed') else 'FAILED'}",
        f"- **Schema Version**: `{report.get('schema_version')}`",
        "",
        "| Job | Required | Routed | Status | Reason |",
        "|---|---|---|---|---|",
    ]
    for row in report.get("rows", []):
        lines.append(
            f"| `{row['job']}` | {row['required']} | {row['routed']} | `{row['aggregate_status']}` | {row['reason']} |"
        )
    lines.append("")
    return "\n".join(lines)


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aggregate P0 render baseline receipts.")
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
            if path.name in ("expected-matrix.json", "aggregate-report.json"):
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and "receipt_type" in data:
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

    return 0 if report["overall_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
