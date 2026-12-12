#!/usr/bin/env python3
"""Build and verify P1 hardware smoke receipts. Neither job measures a candidate A/B."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline.schema import MetricStatus, build_metric
from Tools.RenderBaseline.webgpu_receipt import EXPECTED_MODE12_SPP, MODE_STATUS_HARDWARE_VERIFIED
from Tools.RenderBaseline.windows_gpu_receipt import build_windows_gpu_receipt

_MODEL_TESTS = {"UnitP1OnDemandLifecycle", "UnitRHIResourceLedger",
                "UnitSurfaceCacheOptionalAtlases", "TestNaniteStreamingManager"}
_BROWSER_CASES = {(mode, tier) for mode in (11, 12) for tier in EXPECTED_MODE12_SPP}
_NANITE_FIELDS = set("lazy empty_bytes step generation page offset bytes source_digest "
                     "readback_digest upload draw visible albedo_equal allocations".split())


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _read_ctest(path: Path) -> list[str]:
    """CTest may return success for a skipped test or a partially matched regex."""
    try:
        cases = ET.parse(path).findall(".//testcase")
    except (ET.ParseError, OSError):
        return []
    return [case.get("name", "") for case in cases
            if case.get("status") == "run" and not any(
                case.find(tag) is not None for tag in ("skipped", "failure", "error"))]


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _reject(receipt: dict, reason: str) -> None:
    receipt["status"] = "failed"
    receipt["metrics"].append(build_metric(
        metric="p1_smoke_evidence", unit="count", source="p1_receipt.py",
        sample_count=0, statistic="count", value=None,
        status=MetricStatus.INVALID_SAMPLE, reason=reason,
    ))


def _valid_count(metric: dict, expected: int) -> bool:
    return (metric.get("status") == "ok" and metric.get("sample_count") == expected
            and metric.get("value") == expected)


def _nanite_error(log: str, vk: dict) -> str:
    """Replay TestVulkanNaniteSmoke's two five-draw sequences from CTest -V."""
    if not isinstance(log, str) or not re.search(
            r"Test\s+#\d+:\s+TestVulkanNaniteSmoke\s+\.+\s+Passed\b", log):
        return "Missing or unsuccessful TestVulkanNaniteSmoke log"
    if ("[VulkanDevice] Initialized with validation layers enabled." not in log
            or re.search(r"validation disabled|validation requested but|debug messenger setup failed"
                         r"|\[Vulkan validation\]\s+ERROR|validation error|GPU fault|VK_ERROR_DEVICE_LOST"
                         r"|device (?:lost|removed|hung)|page fault", log, re.IGNORECASE)):
        return "Vulkan validation missing, validation error or GPU fault during Nanite smoke"
    devices = re.findall(r"\[VulkanDevice\] Picked physical device: ([^\r\n]+)", log)
    if not devices or any(d.strip() != vk.get("adapter") for d in devices):
        return "Nanite device differs from the Vulkan hardware probe"
    baseline = re.findall(r"\[TestGPUCulling\] visibility_buffer_ non-zero u32s: (\d{1,4})/4096\b", log)
    if len(baseline) != 1 or not 0 < int(baseline[0]) <= 4096:
        return "Missing or invalid baseline visibility readback"
    lines = [line.partition("[P1Nanite]")[2] for line in log.splitlines() if "[P1Nanite]" in line]
    if len(lines) != 10:
        return "Expected five eager and five on-demand Vulkan Nanite page draws"
    rows = []
    # TestVulkanNaniteSmoke uses NaniteStreamingConfig's default page geometry.
    page_size, pool_size = 256 * 1024, 256 * 1024 * 1024
    for index, line in enumerate(lines):
        lazy, step = divmod(index, 5)
        label = f"Nanite lazy={lazy} step={step}"
        row = {}
        for field in line.split():
            key, _, value = field.partition("=")
            if key in row or not re.fullmatch(r"[0-9]{1,20}", value) or int(value) >= 2**64:
                return f"{label}: malformed or duplicate {key}"
            row[key] = int(value)
        if row.keys() != _NANITE_FIELDS or (row["lazy"], row["step"]) != (lazy, step):
            return f"{label}: missing fields or incorrect order"
        if (row["empty_bytes"] != (0 if lazy else pool_size)
                or row["offset"] != row["page"] * page_size or not 0 < row["bytes"] <= page_size
                or row["offset"] + row["bytes"] > pool_size):
            return f"{label}: invalid empty-pool size or payload range"
        if (row["draw"] != step + 1 or row["upload"] != (5 if step == 4 else 1)
                or row["generation"] != (2 if step == 4 else 1)
                or row["allocations"] != (2 if step == 4 else 1)):
            return f"{label}: inconsistent draw, upload, generation or allocation count"
        if step in (1, 2, 3) and row["page"] != rows[-1]["page"]:
            return f"{label}: repeated draw changed page"
        if not row["source_digest"] or (rows and any(
                row[key] != rows[0][key] for key in ("bytes", "source_digest"))):
            return f"{label}: inconsistent source payload"
        if step == 2:
            if (row["readback_digest"] in (0, row["source_digest"]) or row["visible"]
                    or row["albedo_equal"] or (lazy and row["readback_digest"] != rows[2]["readback_digest"])):
                return f"{label}: corrupt-page negative control did not change the readback and image"
        elif (row["readback_digest"] != row["source_digest"]
              or row["visible"] != int(baseline[0]) or row["albedo_equal"] != 1):
            return f"{label}: page readback, visibility or albedo differs from baseline"
        rows.append(row)
    return ""


def _windows_error(receipt: dict, metrics: dict) -> str:
    raw = receipt.get("probes")
    if not isinstance(raw, dict) or receipt["identity"].get("artifact_fingerprint") != _fingerprint(raw):
        return "Windows probe evidence is absent or its fingerprint differs"
    tests = raw.get("ctest_passed")
    if (not isinstance(tests, list) or not all(isinstance(name, str) for name in tests)
            or sorted(tests) != sorted(_MODEL_TESTS)
            or not _valid_count(metrics.get("p1_lifecycle_unit_passed", {}), len(tests))):
        return "CTest must execute and pass the lifecycle, ledger, SC and Nanite tests"
    d3d, vk = raw.get("d3d12"), raw.get("vulkan")
    for name, probe in (("D3D12", d3d), ("Vulkan", vk)):
        if (not isinstance(probe, dict) or probe.get("pass") is not True
                or probe.get("adapter_kind") != "hardware"
                or str(probe.get("adapter") or "").strip().lower() in ("", "none", "unknown")):
            return f"{name} hardware probe missing or failed"
    if (vk.get("device_type") not in ("discrete_gpu", "integrated_gpu")
            or vk.get("pixels_verified") != 4096 or vk.get("non_black_pixels") != 4096
            or not _valid_count(metrics.get("vulkan_offscreen_pixels_verified", {}), 4096)):
        return "Vulkan must verify the full 64x64 hardware readback"
    if error := _nanite_error(raw.get("nanite_log"), vk):
        return error
    if not _valid_count(metrics.get("p1_nanite_steps_verified", {}), 10):
        return "Nanite verified count disagrees with eager and on-demand draws"
    samples = d3d.get("samples_ms")
    freq = d3d.get("queue_frequency_hz")
    if (type(freq) is not int or freq <= 0 or not isinstance(samples, list) or not samples
            or len(samples) != d3d.get("sample_count")
            or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in samples)):
        return "D3D12 timestamps require valid raw samples and frequency"
    # TestD3D12TimestampGpu uses llround for the nearest-rank index.
    p95 = sorted(samples)[int(0.95 * (len(samples) - 1) + 0.5)]
    timing = metrics.get("d3d12_gpu_ms", {})
    if (p95 <= 0 or p95 != d3d.get("p95_ms") or timing.get("value") != p95
            or timing.get("sample_count") != len(samples) or timing.get("status") != "ok"):
        return "D3D12 P95 disagrees with raw samples"
    return ""


def _browser_error(receipt: dict, metrics: dict) -> str:
    identity = receipt["identity"]
    if (identity.get("diagnostic_config") or identity.get("fallback") != "none"
            or identity.get("adapter_kind") != "hardware"):
        return "P1 browser requires hardware without fallback or diagnostic overrides"
    configs = identity.get("verified_mode_configs")
    results = receipt.get("mode_results")
    if (not isinstance(configs, list) or not isinstance(results, dict)
            or len(configs) != len(_BROWSER_CASES) or len(results) != len(_BROWSER_CASES)):
        return "Expected three verified tiers in each of mode 12 and mode 11"
    remaining = _BROWSER_CASES.copy()
    for config in configs:
        if not isinstance(config, dict):
            return "Invalid browser config"
        mode, tier = config.get("mode"), config.get("tier")
        if type(mode) is not int or not isinstance(tier, str) or (mode, tier) not in remaining:
            return "Duplicate or invalid browser mode/tier"
        remaining.remove((mode, tier))
        key = config.get("run_key")
        result = results.get(key) if isinstance(key, str) else None
        if (not isinstance(result, dict) or result.get("status") != MODE_STATUS_HARDWARE_VERIFIED
                or result.get("mode") != mode or result.get("tier") != tier
                or not re.fullmatch(r"[1-9]\d*x[1-9]\d*", str(config.get("resolution")))
                or str(config.get("reported_tier")).lower() != tier
                or config.get("reported_spp") != EXPECTED_MODE12_SPP[tier]
                or config.get("spp") != EXPECTED_MODE12_SPP[tier]):
            return f"Missing hardware report or wrong effective tier/spp for mode {mode} {tier}"
        adapter = config.get("mode_adapter")
        if (not isinstance(adapter, dict) or adapter.get("adapterKind") != "hardware"
                or adapter.get("isFallbackAdapter") is not False or not identity.get("adapter")
                or adapter.get("adapterName") != identity["adapter"]):
            return f"Missing or mismatched hardware probe for {key}"
        observed = config.get("observation")
        if not isinstance(observed, dict):
            return f"Missing engine observation for {key}"
        if mode == 11:
            if (observed.get("mode") != 11 or observed.get("scene") != "sponza"
                    or type(observed.get("framesRendered")) is not int or observed["framesRendered"] < 30
                    or observed.get("validationErrorCount") != 0 or observed.get("deviceLost") is not False):
                return f"Missing clean 30-frame Sponza report for {key}"
        else:
            if (observed.get("mode", 12) != 12 or observed.get("multiShadowPages") != 7
                    or any(type(observed.get(field)) not in (int, float) or not math.isfinite(observed[field])
                           for field in ("cpuRefRed", "onscreenR", "offscreenR", "sealedR"))
                    or min(observed["cpuRefRed"], observed["onscreenR"], observed["offscreenR"]) <= 0
                    or observed["sealedR"] >= 1e-4):
                return f"Missing two-room radiance and shadow-page evidence for {key}"
    for name, count in (("mode12_tiers_verified", 3), ("mode11_sponza_verified", 3),
                        ("p1_shared_regression_verified", len(_BROWSER_CASES))):
        if not _valid_count(metrics.get(name, {}), count):
            return f"{name} does not match the six real-scene reports"
    return ""


def hardware_smoke_error(receipt: dict) -> str:
    """Recheck hardware data at aggregation so substituting a count cannot pass."""
    metrics = {m["metric"]: m for m in receipt["metrics"]}
    if receipt["job"] == "p1-windows-gpu":
        return _windows_error(receipt, metrics)
    if receipt["job"] == "p1-webgpu-browser":
        return _browser_error(receipt, metrics)
    return ""


def build_p1_windows_gpu_receipt(
    *, sha: str, run_id: str, ctest_passed: list[str], ctest_rc: int,
    d3d12_data: dict | None, vulkan_data: dict | None, d3d12_rc: int, vulkan_rc: int,
    nanite_log: str,
) -> dict:
    receipt = build_windows_gpu_receipt(
        sha=sha, run_id=run_id, d3d12_data=d3d12_data, vulkan_data=vulkan_data,
        ctest_exit_code=ctest_rc, unit_tests_passed=len(ctest_passed),
        d3d12_exit_code=d3d12_rc, vulkan_exit_code=vulkan_rc,
        rerun_command=(
            'ctest --test-dir C:/b/p1 -C Release -R "^(' + "|".join(sorted(_MODEL_TESTS)) + ')$" '
            '--no-tests=error --output-junit C:/b/p1/lifecycle.xml && '
            'ctest --test-dir C:/b/p1 -C Release -V -R "^TestVulkanNaniteSmoke$" --no-tests=error && '
            'C:/b/p1/Tests/UnitTests/Release/UnitD3D12TimestampGpu.exe --out d3d12-timestamp.json && '
            'C:/b/p1/Tests/UnitTests/Release/UnitVulkanOffscreenSmoke.exe --prefer-hardware'
        ),
    )
    receipt["job"] = "p1-windows-gpu"
    receipt["probes"] = {"ctest_passed": ctest_passed, "d3d12": d3d12_data,
                         "vulkan": vulkan_data, "nanite_log": nanite_log}
    receipt["identity"].update(
        phase="P1", scene="p1_models_and_hardware_probes",
        input_fingerprint=_fingerprint([sha, receipt["rerun_command"]]),
        artifact_fingerprint=_fingerprint(receipt["probes"]),
    )
    for metric in receipt["metrics"]:
        if metric["metric"] == "cpp_unit_tests_passed":
            metric["metric"] = "p1_lifecycle_unit_passed"
    if not _nanite_error(nanite_log, vulkan_data or {}):
        steps = nanite_log.count("[P1Nanite]")
        receipt["metrics"].append(build_metric(
            metric="p1_nanite_steps_verified", unit="count", source="TestVulkanNaniteSmoke",
            sample_count=steps, statistic="count", value=steps,
        ))
    error = hardware_smoke_error(receipt)
    if error:
        _reject(receipt, error)
    return receipt


def retarget_webgpu_receipt_as_p1(webgpu_receipt: dict, *, sha: str, run_id: str) -> dict:
    """Reuse P0's browser parser but preserve and verify the source identity."""
    identity = dict(webgpu_receipt.get("identity") or {})
    data = dict(webgpu_receipt, job="p1-webgpu-browser", identity=identity,
                metrics=list(webgpu_receipt.get("metrics") or []))
    if (webgpu_receipt.get("job") != "webgpu-browser" or identity.get("phase") != "P0"
            or identity.get("sha") != sha or identity.get("run_id") != run_id
            or identity.get("os") != "windows" or identity.get("backend") != "webgpu"):
        _reject(data, "WebGPU source job, SHA, run ID or platform mismatch")
        return data
    identity.update(phase="P1", scene="p1_shared_webgpu_regression",
                    workload="mode12_tiers_and_mode11_sponza_shared_regression")
    if data.get("status") != "passed":
        _reject(data, "Source browser receipt did not pass")
        return data
    configs = identity.get("verified_mode_configs")
    count = len(configs) if isinstance(configs, list) else 0
    data["metrics"].append(build_metric(
        metric="p1_shared_regression_verified", unit="count", source="verify_webgpu_browser.mjs",
        sample_count=count, statistic="count", value=float(count),
    ))
    error = hardware_smoke_error(data)
    if error:
        _reject(data, error)
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Emit P1 CI smoke receipts")
    sub = parser.add_subparsers(dest="cmd", required=True)
    win = sub.add_parser("windows-gpu")
    win.add_argument("--ctest-junit", required=True, type=Path)
    win.add_argument("--ctest-exit-code", type=int, required=True)
    win.add_argument("--nanite-log", required=True, type=Path)
    win.add_argument("--d3d12-json", required=True, type=Path)
    win.add_argument("--vulkan-json", required=True, type=Path)
    win.add_argument("--d3d12-exit-code", type=int, required=True)
    win.add_argument("--vulkan-exit-code", type=int, required=True)
    web = sub.add_parser("webgpu-browser")
    web.add_argument("--from-receipt", required=True, type=Path)
    for command in (win, web):
        command.add_argument("--sha", required=True)
        command.add_argument("--run-id", required=True)
        command.add_argument("--out", required=True, type=Path)

    args = parser.parse_args(argv)
    if args.cmd == "windows-gpu":
        try:
            nanite_log = args.nanite_log.read_text(encoding="utf-8-sig")
        except (OSError, UnicodeError):
            nanite_log = ""
        receipt = build_p1_windows_gpu_receipt(
            sha=args.sha, run_id=args.run_id,
            nanite_log=nanite_log,
            ctest_passed=_read_ctest(args.ctest_junit), ctest_rc=args.ctest_exit_code,
            d3d12_data=_read_json(args.d3d12_json), vulkan_data=_read_json(args.vulkan_json),
            d3d12_rc=args.d3d12_exit_code, vulkan_rc=args.vulkan_exit_code,
        )
    else:
        source = _read_json(args.from_receipt)
        if not source:
            print(f"Missing or invalid source receipt: {args.from_receipt}", file=sys.stderr)
            return 1
        receipt = retarget_webgpu_receipt_as_p1(source, sha=args.sha, run_id=args.run_id)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
