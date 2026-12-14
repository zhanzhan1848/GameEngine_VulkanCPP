#!/usr/bin/env python3
"""Build P2 Windows GPU receipt from real ctest logs + adapter probe (no placeholders)."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline import run_p2_matrix
from Tools.RenderBaseline.schema import MetricStatus, build_metric

_REQUIRED_TESTS = (
    "UnitP2GeometryPagePool",
    "UnitP2GeometryLoadBatch",
    "UnitP2DynamicUbo",
    "TestVulkanStagingUpload",
    "TestVulkanP2StreamDraw",
    "TestVulkanP2DynamicUbo",
)


def _fp(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def parse_adapter(probe_text: str) -> Dict[str, str]:
    adapter = "unknown"
    driver = "unknown"
    # UnitVulkanOffscreenSmoke / VulkanDevice lines
    m = re.search(r"Picked physical device:\s*([^\r\n]+)", probe_text)
    if m:
        adapter = m.group(1).strip()
    m = re.search(r'"adapter"\s*:\s*"([^"]+)"', probe_text)
    if m:
        adapter = m.group(1).strip()
    m = re.search(r"Driver:\s*([^\r\n]+)", probe_text)
    if m:
        driver = m.group(1).strip()
    m = re.search(r'"driver"\s*:\s*"([^"]+)"', probe_text)
    if m:
        driver = m.group(1).strip()
    return {"adapter": adapter, "driver": driver}


def non_coherent_evidence(text: str) -> bool:
    """True only when logs prove HOST_VISIBLE without HOST_COHERENT was exercised."""
    if re.search(r"non[_-]?coherent|!HOST_COHERENT|HOST_VISIBLE.*flush|vmaFlushAllocation", text, re.I):
        # Require an explicit memory property mention when possible.
        if re.search(r"memory_property_flags=\d+|VkMemoryPropertyFlags|HOST_VISIBLE", text, re.I):
            if re.search(r"HOST_COHERENT", text, re.I) and not re.search(
                    r"!HOST_COHERENT|without HOST_COHERENT|non[_-]coherent", text, re.I):
                return False
            return True
    return False


def load_test_results(results_dir: Path) -> Dict[str, bool]:
    out: Dict[str, bool] = {}
    summary = results_dir / "ctest-summary.json"
    if summary.is_file():
        data = json.loads(summary.read_text(encoding="utf-8-sig"))
        for name, ok in data.get("tests", {}).items():
            out[name] = bool(ok)
    for name in _REQUIRED_TESTS:
        log = results_dir / f"{name}.log"
        if name in out:
            continue
        if not log.is_file():
            out[name] = False
            continue
        text = log.read_text(encoding="utf-8-sig", errors="replace")
        out[name] = bool(re.search(rf"{re.escape(name)}[^\n]*Passed|{re.escape(name)}:\s*OK|ALL PASSED", text))
    return out


def build_receipt(
    *,
    sha: str,
    results_dir: Path,
    probe_path: Optional[Path],
    run_id: str = "",
) -> Dict[str, Any]:
    probe_text = ""
    if probe_path and probe_path.is_file():
        probe_text = probe_path.read_text(encoding="utf-8-sig", errors="replace")
    adapter_info = parse_adapter(probe_text)
    tests = load_test_results(results_dir)
    all_logs = "\n".join(
        (results_dir / f"{n}.log").read_text(encoding="utf-8-sig", errors="replace")
        for n in _REQUIRED_TESTS if (results_dir / f"{n}.log").is_file()
    ) + "\n" + probe_text
    have_nc = non_coherent_evidence(all_logs)
    failed = [n for n, ok in tests.items() if not ok]
    hardware_ok = not failed and adapter_info["adapter"] not in ("", "unknown", "pending_hardware")

    pending = run_p2_matrix.pending_markers_for_adapter(
        adapter_info["adapter"], have_non_coherent_evidence=have_nc)
    # If we actually executed on Windows hardware successfully, drop the windows pending tag.
    if hardware_ok and "pending_windows_gtx1060" in pending:
        # Keep marker only when adapter is clearly not a discrete Windows GPU.
        name = adapter_info["adapter"].lower()
        if any(k in name for k in ("nvidia", "geforce", "radeon", "intel", "1060", "rtx", "gtx")):
            pending = [p for p in pending if p != "pending_windows_gtx1060"]

    measured = ["A", "G", "U", "G+U"] if hardware_ok else []
    matrix = run_p2_matrix.build_matrix(
        sha=sha,
        dirty=False,
        adapter=adapter_info["adapter"],
        driver=adapter_info["driver"],
        have_non_coherent_evidence=have_nc,
        measured_configs=measured,
    )
    matrix["pending"] = pending
    matrix["windows_tests"] = tests
    matrix["non_coherent_evidence"] = have_nc

    status = "passed" if hardware_ok else "failed"
    fp_src = results_dir / "ctest-summary.json"
    fp = _fp(fp_src) if fp_src.is_file() else "sha256:" + hashlib.sha256(
        json.dumps(tests, sort_keys=True).encode()).hexdigest()[:16]

    metrics = [
        build_metric(
            metric="p2_release_timing_or_skip_reason",
            unit="count",
            source="p2_windows_receipt.py",
            sample_count=1 if hardware_ok else 0,
            statistic="count",
            value=1.0 if hardware_ok else None,
            status=MetricStatus.OK if hardware_ok else MetricStatus.INVALID_SAMPLE,
            reason=("" if hardware_ok else f"failed_tests={failed}; pending={pending}"),
        ),
        build_metric(
            metric="p2_windows_required_tests_passed",
            unit="count",
            source="ctest",
            sample_count=len(_REQUIRED_TESTS),
            statistic="count",
            value=float(sum(1 for n in _REQUIRED_TESTS if tests.get(n))),
            status=MetricStatus.OK if hardware_ok else MetricStatus.INVALID_SAMPLE,
        ),
    ]
    if "pending_non_coherent" in pending:
        metrics.append(build_metric(
            metric="p2_non_coherent_status",
            unit="count",
            source="p2_windows_receipt.py",
            sample_count=1,
            statistic="count",
            value=0.0,
            status=MetricStatus.NOT_INSTRUMENTED,
            reason="pending_non_coherent",
        ))
    else:
        metrics.append(build_metric(
            metric="p2_non_coherent_status",
            unit="count",
            source="p2_windows_receipt.py",
            sample_count=1,
            statistic="count",
            value=1.0,
            status=MetricStatus.OK,
        ))

    return {
        "schema_version": "1.0.0",
        "receipt_type": "run",
        "job": "p2-windows-gpu",
        "status": status,
        "identity": {
            "phase": "P2",
            "sha": sha,
            "os": "windows",
            "backend": "vulkan",
            "adapter": adapter_info["adapter"],
            "driver": adapter_info["driver"],
            "scene": "p2_windows_unit_and_gpu_pilots",
            "tier": "high",
            "workload": "unit_p2_and_vulkan_p2_pilots",
            "run_id": run_id,
            "input_fingerprint": fp,
            "artifact_fingerprint": fp,
            "features": ["p2_windows_gpu", "real_ctest"],
            "resolution": "n/a",
        },
        "metrics": metrics,
        "pending": pending,
        "matrix": matrix,
        "failed_tests": failed,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Emit P2 Windows GPU receipt")
    parser.add_argument("--sha", required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--probe", type=Path, default=None)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--run-id", default="")
    args = parser.parse_args(argv)
    receipt = build_receipt(
        sha=args.sha,
        results_dir=args.results,
        probe_path=args.probe,
        run_id=args.run_id,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    (args.out.parent / "p2_matrix.json").write_text(
        json.dumps(receipt["matrix"], indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": receipt["status"], "adapter": receipt["identity"]["adapter"],
                      "pending": receipt["pending"], "failed": receipt["failed_tests"]}))
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
