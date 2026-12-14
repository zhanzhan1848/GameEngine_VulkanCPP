#!/usr/bin/env python3
"""Local P2.0 entry: dual-tree reminders, A-group wrapper, dense-stream plan, fault inject."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline import p2_receipt, p2_stream_timing
from Tools.RenderBaseline.p2_schema import (
    BUDGET_6GB_DISCRETE_STAGING_MIB,
    BUDGET_DESKTOP_STAGING_MIB,
    BUDGET_DYNAMIC_UBO_MIB,
    P2_SCHEMA_VERSION,
)


def _git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def dual_tree_contract() -> dict:
    return {
        "schema_version": P2_SCHEMA_VERSION,
        "debug_validation_tree": {
            "cmake_build_dir": "Darwin/DebugVulkan",
            "cmake_args": ["-DENABLE_VULKAN=ON", "-DCMAKE_BUILD_TYPE=Debug"],
            "validation": True,
            "sync_validation": True,
            "purpose": "correctness_A_group",
            "reuse_commands": [
                "cmake --build Darwin/DebugVulkan --target TestVulkanStagingUpload "
                "TestVulkanSponzaRenderGraph -j 6",
                "ctest --test-dir Darwin/DebugVulkan --no-tests=error --output-on-failure "
                "-R 'TestVulkanStagingUpload|TestVulkanUnconfirmedDrain|UnitVulkanUploadProbeFailure'",
                "python3 -B Tools/RenderBaseline/p0_upload.py ...",
                "python3 -B Tools/RenderBaseline/p0_burst.py ...",
            ],
        },
        "release_timing_tree": {
            "cmake_build_dir": "Darwin/ReleaseVulkan",
            "cmake_args": ["-DENABLE_VULKAN=ON", "-DCMAKE_BUILD_TYPE=Release"],
            "validation": False,
            "sync_validation": False,
            "purpose": "timing_A_group_and_dense_stream",
            "isolation_note": (
                "Must NOT share object archives with Darwin/DebugVulkan "
                "(rm Darwin/Debug/libEngine.a when switching trees)."
            ),
            "entry": "python3 -B Tools/RenderBaseline/p2_stream_timing.py --dry-run --out <dir>",
        },
        "budgets_mib": {
            "desktop_staging": BUDGET_DESKTOP_STAGING_MIB,
            "discrete_6gb_staging": BUDGET_6GB_DISCRETE_STAGING_MIB,
            "dynamic_ubo": BUDGET_DYNAMIC_UBO_MIB,
        },
        "switches": {
            "PRIMAL_P2_GEOMETRY_BATCH": "G request (effective only after P2.1/P2.2)",
            "PRIMAL_P2_DYNAMIC_UBO": "U request (P2.3 arms u_effective; adopt failure clears it)",
            "PRIMAL_P2_DENSE_STREAM": "enable dense stream trigger plan in host",
        },
    }


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Local P2.0 freeze entry")
    parser.add_argument("--out", default="/tmp/p2-baseline-local")
    parser.add_argument("--g", type=int, choices=(0, 1), default=0)
    parser.add_argument("--u", type=int, choices=(0, 1), default=0)
    parser.add_argument("--adapter", default="Apple M4 Pro")
    parser.add_argument("--skip-faults", action="store_true")
    args = parser.parse_args(argv)

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    sha = _git_sha()

    contract = dual_tree_contract()
    (out / "dual_tree_contract.json").write_text(
        json.dumps(contract, indent=2) + "\n", encoding="utf-8")

    # Debug correctness A wrapper (links to recalculable p0_upload path).
    debug_report = p2_receipt.build_minimal_a_group_report(
        sha=sha,
        build_type="Debug",
        validation_enabled=True,
        sync_validation_enabled=True,
        g_requested=bool(args.g),
        u_requested=bool(args.u),
        adapter=args.adapter,
        command="run_p2_local:debug_a",
        legacy_a_group_ref="p0_upload:startup+p0_burst",
    )
    (out / "p2_debug_a_report.json").write_text(
        json.dumps(debug_report, indent=2) + "\n", encoding="utf-8")

    # Release timing dry-run + dense stream plan.
    rc = p2_stream_timing.main([
        "--out", str(out / "dense_stream"),
        "--sha", sha,
        "--adapter", args.adapter,
        "--g", str(args.g),
        "--u", str(args.u),
        "--dry-run",
    ])
    if rc != 0:
        return rc

    release_report = json.loads((out / "dense_stream" / "p2_report.json").read_text(encoding="utf-8"))
    agg = p2_receipt.aggregate_p2_reports([debug_report, release_report], expected_sha=sha)
    (out / "p2_aggregate.json").write_text(json.dumps(agg, indent=2) + "\n", encoding="utf-8")

    fault_status = "skipped"
    if not args.skip_faults:
        fault_out = out / "fault_inject.json"
        frc = p2_receipt.main([
            "--inject-faults",
            "--expected-sha", sha,
            "--out", str(fault_out),
        ])
        if frc != 0:
            return frc
        fault_status = "passed"

    summary = {
        "phase": "P2",
        "milestone": "P2.0",
        "sha": sha,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "aggregate_status": agg["status"],
        "fault_inject": fault_status,
        "out": str(out),
    }
    (out / "p2_local_summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))
    return 0 if agg["status"] == "passed" and fault_status in ("passed", "skipped") else 1


if __name__ == "__main__":
    raise SystemExit(main())
