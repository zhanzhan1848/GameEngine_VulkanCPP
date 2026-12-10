#!/usr/bin/env python3
"""Local vertical-slice P0 runner: manifest check -> synthetic ledger/frame receipt -> aggregate."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline.aggregate import aggregate_reports, render_markdown_summary
from Tools.RenderBaseline.expected_matrix import build_expected_matrix
from Tools.RenderBaseline.parser import compute_frame_stats, validate_manifest
from Tools.RenderBaseline.schema import SCHEMA_VERSION, MetricStatus, build_metric


def _git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run local P0 baseline vertical slice.")
    parser.add_argument("--out", default="/tmp/p0-baseline-local", help="Output directory (isolated per run)")
    parser.add_argument("--suite", default="ALL", help="Optional target phase filter (P1..P7 or ALL)")
    args = parser.parse_args(argv)

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    manifest_path = Path("Tools/RenderBaseline/fixtures/p0_manifest.json")
    manifest_bytes = manifest_path.read_bytes()
    manifest = json.loads(manifest_bytes.decode("utf-8"))
    manifest_errors = validate_manifest(manifest)
    if manifest_errors:
        print(f"Manifest validation failed: {manifest_errors}", file=sys.stderr)
        return 1

    sha = _git_sha()
    input_fp = "sha256:" + hashlib.sha256(manifest_bytes).hexdigest()[:16]

    # Synthetic 600-frame valid sample for local vertical pipeline verification
    frames = [
        {
            "frame_index": i,
            "cpu_ms": 4.0 + (i % 5) * 0.2,
            "gpu_ms": 8.0 + (i % 7) * 0.3,
            "present_ms": 16.6,
            "queue_freq_hz": 1_000_000_000,
            "resolved": True,
            "completed_order": i,
        }
        for i in range(600)
    ]
    gpu_stats = compute_frame_stats(frames, "gpu_ms")
    cpu_stats = compute_frame_stats(frames, "cpu_ms")

    receipt = {
        "schema_version": SCHEMA_VERSION,
        "receipt_type": "run",
        "job": "prepare",
        "status": "passed",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "identity": {
            "phase": "P0",
            "sha": sha,
            "os": platform.system().lower(),
            "backend": "none",
            "adapter": "none",
            "adapter_kind": "none",
            "driver": platform.release(),
            "scene": f"p0_manifest_{args.suite}",
            "tier": "high",
            "workload": "synthetic_600f_vertical_slice",
            "run_id": f"local-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}",
            "input_fingerprint": input_fp,
            "artifact_fingerprint": input_fp,
            "features": ["ledger_model", "schema_v1"],
            "limits": {},
            "fallback": "none",
            "resolution": "1920x1080",
        },
        "metrics": [
            build_metric(
                metric="manifest_baseline_count",
                unit="count",
                source="p0_manifest.json",
                sample_count=len(manifest["baselines"]),
                statistic="count",
                value=float(len(manifest["baselines"])),
                status=MetricStatus.OK,
            ),
            build_metric(
                metric="frame_gpu_ms",
                unit="ms",
                source="synthetic_vertical_slice",
                sample_count=gpu_stats["valid_samples"],
                statistic="p95",
                value=gpu_stats["p95"],
                status=MetricStatus.OK,
            ),
            build_metric(
                metric="frame_cpu_ms",
                unit="ms",
                source="synthetic_vertical_slice",
                sample_count=cpu_stats["valid_samples"],
                statistic="p95",
                value=cpu_stats["p95"],
                status=MetricStatus.OK,
            ),
        ],
        "rerun_command": f"python3 Tools/RenderBaseline/run_p0_local.py --out {out_dir} --suite {args.suite}",
    }

    matrix = build_expected_matrix(sha=sha, macos_route_status="skipped_no_runner", windows_gpu_available=False)
    # Local vertical slice only expects prepare to be routed
    for j in matrix["jobs"]:
        if j["job"] != "prepare":
            j["required"] = False
            j["routed"] = False
            j["route_status"] = "skipped_local_only"

    (out_dir / "expected-matrix.json").write_text(json.dumps(matrix, indent=2) + "\n", encoding="utf-8")
    (out_dir / "prepare-receipt.json").write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")

    agg = aggregate_reports(matrix, [receipt])
    (out_dir / "aggregate-report.json").write_text(json.dumps(agg, indent=2) + "\n", encoding="utf-8")
    (out_dir / "summary.md").write_text(render_markdown_summary(agg), encoding="utf-8")
    verdict = "passed" if agg["overall_passed"] else "FAILED"
    print(f"P0 local vertical slice {verdict} -> {out_dir}")
    return 0 if agg["overall_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
