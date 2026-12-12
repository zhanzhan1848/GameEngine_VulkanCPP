#!/usr/bin/env python3
"""Emit P1 CI receipts for linux/windows/webgpu/macos scaffolding jobs."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline.schema import SCHEMA_VERSION, MetricStatus, build_metric


def build_p1_windows_gpu_receipt(
    *,
    sha: str,
    run_id: str,
    unit_passed: int,
    ctest_rc: int,
    d3d12_rc: int,
    adapter: str,
    adapter_kind: str,
) -> Dict[str, Any]:
    ok = ctest_rc == 0 and unit_passed > 0 and d3d12_rc == 0 and adapter_kind == "hardware"
    return {
        "schema_version": SCHEMA_VERSION,
        "receipt_type": "run",
        "job": "p1-windows-gpu",
        "status": "passed" if ok else "failed",
        "identity": {
            "phase": "P1",
            "sha": sha,
            "os": "windows",
            "backend": "d3d12+vulkan",
            "adapter": adapter,
            "adapter_kind": adapter_kind,
            "driver": "windows-self-hosted",
            "scene": "p1_lifecycle_native",
            "tier": "hardware",
            "workload": "unit_p1_lifecycle_and_d3d12_probe",
            "run_id": run_id,
            "input_fingerprint": "sha256:p1-windows-gpu",
            "artifact_fingerprint": "sha256:p1-windows-gpu",
            "features": ["p1_lifecycle", "d3d12_timestamp_probe"],
            "limits": {},
            "fallback": "none" if adapter_kind == "hardware" else "software_only",
            "resolution": "n/a",
        },
        "metrics": [
            build_metric(
                metric="p1_lifecycle_unit_passed",
                unit="count",
                source="UnitP1OnDemandLifecycle",
                sample_count=max(unit_passed, 0),
                statistic="count",
                value=float(unit_passed) if unit_passed > 0 else None,
                status=MetricStatus.OK if unit_passed > 0 else MetricStatus.INVALID_SAMPLE,
                reason="" if unit_passed > 0 else f"ctest rc={ctest_rc}",
            )
        ],
        "rerun_command": "ctest --test-dir C:/b/p1 -C Release -R UnitP1OnDemandLifecycle --output-on-failure",
    }


def retarget_webgpu_receipt_as_p1(
    webgpu_receipt: Dict[str, Any],
    *,
    sha: str,
) -> Dict[str, Any]:
    data = dict(webgpu_receipt)
    data["job"] = "p1-webgpu-browser"
    identity = dict(data.get("identity") or {})
    identity["phase"] = "P1"
    identity["sha"] = sha
    identity["scene"] = "p1_shared_webgpu_regression"
    identity["workload"] = "mode12_tiers_and_mode11_sponza_shared_regression"
    data["identity"] = identity

    metrics: List[Dict[str, Any]] = [
        m for m in (data.get("metrics") or []) if isinstance(m, dict)
    ]
    verified = 0.0
    for m in metrics:
        if m.get("metric") == "mode12_tiers_verified" and m.get("status") == "ok":
            verified = float(m.get("value") or 0.0)
            break
    metrics.append(
        build_metric(
            metric="p1_shared_regression_verified",
            unit="count",
            source="verify_webgpu_browser.mjs",
            sample_count=int(verified) if verified > 0 else 0,
            statistic="count",
            value=verified if verified > 0 else None,
            status=MetricStatus.OK if verified > 0 else MetricStatus.INVALID_SAMPLE,
            reason="" if verified > 0 else "shared WebGPU regression produced zero verified mode12 tiers",
        )
    )
    data["metrics"] = metrics
    if verified <= 0 and data.get("status") == "passed":
        data["status"] = "failed"
    return data


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Emit P1 CI receipts")
    sub = parser.add_subparsers(dest="cmd", required=True)

    win = sub.add_parser("windows-gpu")
    win.add_argument("--sha", required=True)
    win.add_argument("--run-id", required=True)
    win.add_argument("--unit-passed", type=int, required=True)
    win.add_argument("--ctest-exit-code", type=int, required=True)
    win.add_argument("--d3d12-exit-code", type=int, required=True)
    win.add_argument("--adapter", default="unknown")
    win.add_argument("--adapter-kind", default="unknown")
    win.add_argument("--out", required=True)

    web = sub.add_parser("webgpu-browser")
    web.add_argument("--from-receipt", required=True)
    web.add_argument("--sha", required=True)
    web.add_argument("--out", required=True)

    args = parser.parse_args(argv)
    if args.cmd == "windows-gpu":
        receipt = build_p1_windows_gpu_receipt(
            sha=args.sha,
            run_id=args.run_id,
            unit_passed=args.unit_passed,
            ctest_rc=args.ctest_exit_code,
            d3d12_rc=args.d3d12_exit_code,
            adapter=args.adapter,
            adapter_kind=args.adapter_kind,
        )
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        return 0 if receipt["status"] == "passed" else 1

    if args.cmd == "webgpu-browser":
        src = Path(args.from_receipt)
        if not src.exists():
            print(f"missing source receipt: {src}", file=sys.stderr)
            return 1
        data = json.loads(src.read_text(encoding="utf-8"))
        receipt = retarget_webgpu_receipt_as_p1(data, sha=args.sha)
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
        return 0 if receipt["status"] == "passed" else 1

    return 2


if __name__ == "__main__":
    sys.exit(main())
