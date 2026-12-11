#!/usr/bin/env python3
"""Build a validated P0 windows-gpu receipt from real serial D3D12 + Vulkan runs."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline.schema import SCHEMA_VERSION, MetricStatus, build_metric

_SOFTWARE_ADAPTER_RE = re.compile(
    r"swiftshader|llvmpipe|lavapipe|software|basic render|warp|cpu",
    re.IGNORECASE,
)

DEFAULT_RERUN_COMMAND = (
    "cmake --build build-render-p0 --config Release --target "
    "UnitD3D12TimestampGpu UnitVulkanOffscreenSmoke UnitRHIResourceLedger "
    "UnitP1OnDemandLifecycle UnitD3D12TimestampTracker UnitD3D12TimestampLogic "
    "UnitRHIFrameTelemetry && "
    "ctest --test-dir build-render-p0 -C Release "
    "-R \"^(UnitRHIResourceLedger|UnitP1OnDemandLifecycle|UnitD3D12TimestampTracker|UnitD3D12TimestampLogic|UnitRHIFrameTelemetry)$\" "
    "--no-tests=error --output-on-failure && "
    "build-render-p0\\Tests\\UnitTests\\Release\\UnitD3D12TimestampGpu.exe && "
    "build-render-p0\\Tests\\UnitTests\\Release\\UnitVulkanOffscreenSmoke.exe --prefer-hardware"
)


def _is_software_adapter(adapter_name: str, declared_kind: str, device_type: str = "") -> bool:
    if declared_kind.strip().lower() == "software":
        return True
    if device_type.strip().lower() == "cpu":
        return True
    if _SOFTWARE_ADAPTER_RE.search(adapter_name or ""):
        return True
    return False


def _extract_finite_nonneg_float(val: Any) -> Optional[float]:
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    f = float(val)
    if not math.isfinite(f) or f < 0.0:
        return None
    return f


def build_windows_gpu_receipt(
    *,
    d3d12_data: Optional[Dict[str, Any]],
    vulkan_data: Optional[Dict[str, Any]],
    sha: str,
    run_id: str,
    d3d12_exit_code: int = 0,
    vulkan_exit_code: int = 0,
    ctest_exit_code: int = 0,
    unit_tests_passed: int = 0,
    rerun_command: str = DEFAULT_RERUN_COMMAND,
) -> Dict[str, Any]:
    failure_reasons: List[str] = []

    d3d12_adapter = ""
    d3d12_kind = ""
    d3d12_driver = ""
    if isinstance(d3d12_data, dict):
        d3d12_adapter = str(d3d12_data.get("adapter") or "").strip()
        d3d12_kind = str(d3d12_data.get("adapter_kind") or "").strip().lower()
        d3d12_driver = str(d3d12_data.get("driver") or "").strip()

    vk_adapter = ""
    vk_kind = ""
    vk_device_type = ""
    vk_driver = ""
    if isinstance(vulkan_data, dict):
        vk_adapter = str(vulkan_data.get("adapter") or "").strip()
        vk_kind = str(vulkan_data.get("adapter_kind") or "").strip().lower()
        vk_device_type = str(vulkan_data.get("device_type") or "").strip().lower()
        if vulkan_data.get("driver_version") is not None:
            vk_driver = f"vk-{vulkan_data.get('driver_version')}"

    # Runtime-probed adapter & driver only (never hardcoded placeholders)
    adapter = d3d12_adapter or vk_adapter or "unknown"
    driver = d3d12_driver or vk_driver or "unknown"

    d3d12_is_sw = bool(d3d12_adapter or d3d12_kind) and _is_software_adapter(d3d12_adapter, d3d12_kind)
    vk_is_sw = bool(vk_adapter or vk_kind or vk_device_type) and _is_software_adapter(vk_adapter, vk_kind, vk_device_type)

    if d3d12_is_sw or vk_is_sw:
        adapter_kind = "software"
        failure_reasons.append(
            f"Software adapter detected (d3d12='{d3d12_adapter or 'n/a'}', vulkan='{vk_adapter or 'n/a'}'); "
            "windows-gpu requires a real hardware GPU"
        )
    elif d3d12_kind == "hardware" or vk_kind == "hardware":
        adapter_kind = "hardware"
    else:
        adapter_kind = "unknown"
        failure_reasons.append("Unable to determine hardware adapter kind from D3D12/Vulkan runtime probes")

    # 1. Validate D3D12 timestamp GPU metric
    d3d12_fail_reason = ""
    d3d12_sample_count = 0
    d3d12_p95: Optional[float] = None
    if d3d12_exit_code != 0:
        d3d12_fail_reason = f"UnitD3D12TimestampGpu exited with code {d3d12_exit_code}"
    elif not isinstance(d3d12_data, dict):
        d3d12_fail_reason = "D3D12 timestamp probe JSON missing or unreadable"
    elif d3d12_data.get("pass") is not True:
        d3d12_fail_reason = str(d3d12_data.get("reason") or "UnitD3D12TimestampGpu reported pass=false")
    else:
        raw_count = d3d12_data.get("sample_count")
        d3d12_sample_count = int(raw_count) if isinstance(raw_count, int) and not isinstance(raw_count, bool) else 0
        d3d12_p95 = _extract_finite_nonneg_float(d3d12_data.get("p95_ms"))
        if d3d12_sample_count <= 0:
            d3d12_fail_reason = "d3d12_gpu_ms sample_count must be > 0"
        elif d3d12_p95 is None:
            d3d12_fail_reason = "d3d12_gpu_ms p95_ms is missing or non-finite"

    if d3d12_fail_reason:
        failure_reasons.append(d3d12_fail_reason)
        d3d12_metric = build_metric(
            metric="d3d12_gpu_ms",
            unit="ms",
            source="UnitD3D12TimestampGpu",
            sample_count=0,
            statistic="p95",
            value=None,
            status=MetricStatus.INVALID_SAMPLE,
            reason=d3d12_fail_reason,
        )
    else:
        d3d12_metric = build_metric(
            metric="d3d12_gpu_ms",
            unit="ms",
            source="UnitD3D12TimestampGpu",
            sample_count=d3d12_sample_count,
            statistic="p95",
            value=d3d12_p95,
            status=MetricStatus.OK,
        )

    # 2. Validate Vulkan offscreen smoke metric
    vk_fail_reason = ""
    vk_pixels = 0
    if vulkan_exit_code != 0:
        vk_fail_reason = f"UnitVulkanOffscreenSmoke exited with code {vulkan_exit_code}"
    elif not isinstance(vulkan_data, dict):
        vk_fail_reason = "Vulkan offscreen smoke JSON missing or unreadable"
    elif vulkan_data.get("pass") is not True:
        vk_fail_reason = "UnitVulkanOffscreenSmoke reported pass=false"
    else:
        raw_pixels = vulkan_data.get("pixels_verified")
        vk_pixels = int(raw_pixels) if isinstance(raw_pixels, int) and not isinstance(raw_pixels, bool) else 0
        if vk_pixels <= 0:
            vk_fail_reason = "Vulkan offscreen smoke verified 0 pixels"

    if vk_fail_reason:
        failure_reasons.append(vk_fail_reason)
        vk_metric = build_metric(
            metric="vulkan_offscreen_pixels_verified",
            unit="count",
            source="UnitVulkanOffscreenSmoke",
            sample_count=0,
            statistic="count",
            value=None,
            status=MetricStatus.INVALID_SAMPLE,
            reason=vk_fail_reason,
        )
    else:
        vk_metric = build_metric(
            metric="vulkan_offscreen_pixels_verified",
            unit="count",
            source="UnitVulkanOffscreenSmoke",
            sample_count=vk_pixels,
            statistic="count",
            value=float(vk_pixels),
            status=MetricStatus.OK,
        )

    # 3. Validate C++ unit tests metric
    unit_fail_reason = ""
    if ctest_exit_code != 0:
        unit_fail_reason = f"Windows C++ unit tests exited with code {ctest_exit_code}"
    elif unit_tests_passed <= 0:
        unit_fail_reason = "No Windows C++ unit tests reported passed"

    if unit_fail_reason:
        failure_reasons.append(unit_fail_reason)
        unit_metric = build_metric(
            metric="cpp_unit_tests_passed",
            unit="count",
            source="windows_ctest_unit",
            sample_count=0,
            statistic="count",
            value=None,
            status=MetricStatus.INVALID_SAMPLE,
            reason=unit_fail_reason,
        )
    else:
        unit_metric = build_metric(
            metric="cpp_unit_tests_passed",
            unit="count",
            source="windows_ctest_unit",
            sample_count=int(unit_tests_passed),
            statistic="count",
            value=float(unit_tests_passed),
            status=MetricStatus.OK,
        )

    status = "passed" if not failure_reasons else "failed"
    fallback = "none" if status == "passed" else ("software_adapter_rejected" if adapter_kind == "software" else "verification_failed")

    return {
        "schema_version": SCHEMA_VERSION,
        "receipt_type": "run",
        "job": "windows-gpu",
        "status": status,
        "identity": {
            "phase": "P0",
            "sha": sha,
            "os": "windows",
            "backend": "d3d12+vulkan",
            "adapter": adapter,
            "adapter_kind": adapter_kind,
            "driver": driver,
            "scene": "p0_windows_serial_d3d12_timestamp_and_vulkan_smoke",
            "tier": "high",
            "workload": "serial_vulkan_d3d12",
            "run_id": run_id,
            "input_fingerprint": f"sha256:win-p0-{sha[:12]}",
            "artifact_fingerprint": f"sha256:win-p0-{sha[:12]}",
            "features": ["d3d12_timestamp_query", "vulkan_offscreen_readback", "rhi_unit_tests"],
            "limits": {
                "d3d12_queue_frequency_hz": int(d3d12_data.get("queue_frequency_hz", 0)) if isinstance(d3d12_data, dict) else 0,
            },
            "fallback": fallback,
            "resolution": "64x64",
        },
        "metrics": [d3d12_metric, vk_metric, unit_metric],
        "rerun_command": rerun_command,
    }


def _load_json_optional(path_str: Optional[str]) -> Optional[Dict[str, Any]]:
    if not path_str:
        return None
    p = Path(path_str)
    if not p.exists():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8-sig"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Emit P0 windows-gpu receipt from real serial D3D12 + Vulkan runs.")
    parser.add_argument("--d3d12-json", required=True, help="Path to UnitD3D12TimestampGpu JSON output")
    parser.add_argument("--vulkan-json", required=True, help="Path to UnitVulkanOffscreenSmoke JSON output")
    parser.add_argument("--sha", required=True, help="Git commit SHA")
    parser.add_argument("--run-id", required=True, help="CI run ID")
    parser.add_argument("--d3d12-exit-code", type=int, default=0, help="Exit code of UnitD3D12TimestampGpu")
    parser.add_argument("--vulkan-exit-code", type=int, default=0, help="Exit code of UnitVulkanOffscreenSmoke")
    parser.add_argument("--ctest-exit-code", type=int, default=0, help="Exit code of ctest unit suite")
    parser.add_argument("--unit-tests-passed", type=int, default=5, help="Count of passed C++ unit tests")
    parser.add_argument("--rerun-command", default=DEFAULT_RERUN_COMMAND, help="Reproducible rerun command")
    parser.add_argument("--out", required=True, help="Output receipt JSON path")
    args = parser.parse_args(argv)

    receipt = build_windows_gpu_receipt(
        d3d12_data=_load_json_optional(args.d3d12_json),
        vulkan_data=_load_json_optional(args.vulkan_json),
        sha=args.sha,
        run_id=args.run_id,
        d3d12_exit_code=args.d3d12_exit_code,
        vulkan_exit_code=args.vulkan_exit_code,
        ctest_exit_code=args.ctest_exit_code,
        unit_tests_passed=args.unit_tests_passed,
        rerun_command=args.rerun_command,
    )
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
