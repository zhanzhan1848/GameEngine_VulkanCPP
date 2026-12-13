#!/usr/bin/env python3
"""Unit and fault-injection tests for P0 RenderBaseline schema, parser, fixtures, and aggregator."""

import hashlib
import io
import json
import os
import tempfile
import unittest
from unittest.mock import patch
from contextlib import redirect_stdout
from pathlib import Path

from Tools.RenderBaseline.aggregate import aggregate_reports, main as aggregate_main, render_markdown_summary
from Tools.RenderBaseline.expected_matrix import (
    build_expected_matrix,
    classify_macos_runner_inventory,
    normalize_baseline_phase,
    phase_includes_p0,
    phase_includes_p1,
)
from Tools.RenderBaseline.p1_receipt import (
    build_p1_windows_gpu_receipt, retarget_webgpu_receipt_as_p1, main as p1_receipt_main,
)
from Tools.RenderBaseline.parser import (
    compute_frame_stats,
    parse_and_validate_receipt,
    validate_manifest,
)
from Tools.RenderBaseline import run_p0_local, run_p1_local, run_p1_native
from Tools.RenderBaseline.schema import (
    SCHEMA_VERSION,
    MetricStatus,
    build_metric,
    validate_identity,
)
from Tools.RenderBaseline.webgpu_receipt import (
    MODE_STATUS_FAILED,
    MODE_STATUS_HARDWARE_VERIFIED,
    MODE_STATUS_SOFTWARE_ONLY,
    MODE_STATUS_UNAVAILABLE,
    REQUIRE_AT_LEAST_SOFTWARE_ONLY_FOR_ALL_REQUIRED_MODES,
    build_webgpu_browser_receipt,
    load_p1_browser_json,
    main as webgpu_receipt_main,
)
from Tools.RenderBaseline.windows_gpu_receipt import (
    build_windows_gpu_receipt,
    main as windows_gpu_receipt_main,
)


def make_valid_receipt(
    job: str = "linux-vulkan",
    os_name: str = "linux",
    backend: str = "vulkan",
    adapter: str = "llvmpipe",
    adapter_kind: str = "software",
    status: str = "passed",
    metrics=None,
):
    return {
        "schema_version": SCHEMA_VERSION,
        "receipt_type": "build" if job == "p1-prepare" else "run",
        "job": job,
        "status": status,
        "identity": {
            "phase": "P1" if job.startswith("p1-") else "P0",
            "sha": "b0d6c63b70adb5aa909da7521116e34a86e59489",
            "os": os_name,
            "backend": backend,
            "adapter": adapter,
            "adapter_kind": adapter_kind,
            "driver": "Mesa 24.0",
            "scene": "two_room",
            "tier": "high",
            "workload": "static_600f",
            "run_id": "run-001",
            "input_fingerprint": "sha256:" + "a" * 64,
            "artifact_fingerprint": "sha256:" + "b" * 64,
            "features": ["timestamp_query"],
            "limits": {"maxStorageBufferBindingSize": 134217728},
            "fallback": "none",
            "resolution": "1920x1080",
        },
        "metrics": metrics
        if metrics is not None
        else [
            build_metric(
                metric="frame_gpu_ms",
                unit="ms",
                source="vulkan_timestamp_query",
                sample_count=600,
                statistic="p95",
                value=12.4,
                status=MetricStatus.OK,
            )
        ],
        "rerun_command": "python3 Tools/RenderBaseline/run_p0_local.py --out /tmp/p0-out",
    }


class TestSchemaAndParser(unittest.TestCase):
    def test_valid_identity_and_receipt(self):
        receipt = make_valid_receipt()
        errors = validate_identity(receipt["identity"])
        self.assertEqual(errors, [])
        parsed = parse_and_validate_receipt(receipt)
        self.assertTrue(parsed["valid"])
        self.assertEqual(parsed["errors"], [])

    def test_bad_sample_detection_out_of_order_drop_freq_unresolved(self):
        frames = [
            {"frame_index": 0, "cpu_ms": 5.0, "gpu_ms": 8.0, "present_ms": 16.6, "queue_freq_hz": 1000000000, "resolved": True, "completed_order": 0},
            {"frame_index": 1, "cpu_ms": 6.0, "gpu_ms": 9.0, "present_ms": 16.7, "queue_freq_hz": 0, "resolved": True, "completed_order": 1},  # invalid freq
            {"frame_index": 2, "cpu_ms": 5.5, "gpu_ms": 8.5, "present_ms": 16.6, "queue_freq_hz": 1000000000, "resolved": False, "completed_order": 2},  # unresolved
            {"frame_index": 4, "cpu_ms": 7.0, "gpu_ms": 35.0, "present_ms": 36.0, "queue_freq_hz": 1000000000, "resolved": True, "completed_order": 4},  # dropped frame 3
            {"frame_index": 5, "cpu_ms": 8.0, "gpu_ms": 52.0, "present_ms": 53.0, "queue_freq_hz": 1000000000, "resolved": True, "completed_order": 3},  # out-of-order completion
        ]
        stats = compute_frame_stats(frames, metric_key="gpu_ms")
        self.assertEqual(stats["valid_samples"], 2)  # frames 0 and 4
        self.assertEqual(stats["dropped_frames"], 1)  # frame 3
        self.assertEqual(stats["invalid_frequency_count"], 1)
        self.assertEqual(stats["unresolved_count"], 1)
        self.assertEqual(stats["out_of_order_count"], 1)
        self.assertEqual(stats["over_33_33ms_count"], 1)  # frame 4 (35.0)
        self.assertEqual(stats["over_50ms_count"], 0)  # frame 5 was invalid (out of order)
        self.assertEqual(stats["max_frame_index"], 4)

    def test_missing_metric_status_requires_reason_and_null_value(self):
        m = build_metric(
            metric="d3d12_gpu_ms",
            unit="ms",
            source="d3d12_timestamp",
            sample_count=0,
            statistic="p95",
            value=None,
            status=MetricStatus.NOT_INSTRUMENTED,
            reason="d3d12 runner unavailable on host",
        )
        self.assertIsNone(m["value"])
        self.assertEqual(m["status"], "not_instrumented")

        bad_receipt = make_valid_receipt(
            metrics=[
                {
                    "metric": "d3d12_gpu_ms",
                    "unit": "ms",
                    "source": "d3d12_timestamp",
                    "sample_count": 0,
                    "statistic": "p95",
                    "value": 1.23,  # invalid: non-null value for unsupported
                    "status": "unsupported",
                    "reason": "",  # invalid: empty reason
                }
            ]
        )
        parsed = parse_and_validate_receipt(bad_receipt)
        self.assertFalse(parsed["valid"])
        self.assertTrue(len(parsed["errors"]) >= 2)


class TestP0ManifestFixtures(unittest.TestCase):
    def test_p1_to_p7_baselines_present_and_valid(self):
        manifest_path = Path("Tools/RenderBaseline/fixtures/p0_manifest.json")
        self.assertTrue(manifest_path.exists(), "p0_manifest.json must exist")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        errors = validate_manifest(manifest)
        self.assertEqual(errors, [], f"Manifest validation errors: {errors}")

        phases = {entry["target_phase"] for entry in manifest["baselines"]}
        for phase in ["P1", "P2", "P3", "P4", "P5", "P6", "P7"]:
            self.assertIn(phase, phases, f"Missing baseline A fixture for {phase}")


class TestAggregatorFaultInjection(unittest.TestCase):
    def test_macos_runner_inventory_classification(self):
        self.assertEqual(classify_macos_runner_inventory(None, api_ok=False), "inventory_unavailable")
        self.assertEqual(classify_macos_runner_inventory([], api_ok=True), "skipped_no_runner")
        self.assertEqual(
            classify_macos_runner_inventory(
                [{"os": "macOS", "status": "online", "busy": True, "labels": [{"name": "self-hosted"}, {"name": "macOS"}]}],
                api_ok=True,
            ),
            "skipped_busy",
        )
        self.assertEqual(
            classify_macos_runner_inventory(
                [{"os": "macOS", "status": "online", "busy": False, "labels": [{"name": "self-hosted"}, {"name": "macOS"}]}],
                api_ok=True,
            ),
            "routed",
        )

    def test_missing_artifact_and_failed_required_job_fail_aggregate(self):
        matrix = build_expected_matrix(sha="b0d6c63b70adb5aa909da7521116e34a86e59489", macos_route_status="skipped_no_runner")
        # Only provide linux-vulkan, omit required prepare, fail webgpu-browser
        receipts = [
            make_valid_receipt(job="linux-vulkan", status="passed"),
            make_valid_receipt(job="webgpu-browser", os_name="linux", backend="webgpu", adapter="SwiftShader", adapter_kind="software", status="failed"),
        ]
        result = aggregate_reports(matrix, receipts)
        self.assertFalse(result["overall_passed"])
        statuses = {row["job"]: row["aggregate_status"] for row in result["rows"]}
        self.assertEqual(statuses["prepare"], "missing_artifact")
        self.assertEqual(statuses["macos-gpu"], "skipped_no_runner")

    def test_adapter_mismatch_detected(self):
        matrix = build_expected_matrix(sha="b0d6c63b70adb5aa909da7521116e34a86e59489", macos_route_status="skipped_busy")
        # windows-gpu expects hardware adapter, inject software adapter
        receipts = [
            make_valid_receipt(job="prepare", os_name="linux", backend="none", adapter="none", adapter_kind="none", status="passed"),
            make_valid_receipt(job="linux-vulkan", os_name="linux", backend="vulkan", adapter="llvmpipe", adapter_kind="software", status="passed"),
            make_valid_receipt(job="windows-gpu", os_name="windows", backend="d3d12", adapter="Microsoft Basic Render Driver", adapter_kind="software", status="passed"),
            make_valid_receipt(job="webgpu-browser", os_name="linux", backend="webgpu", adapter="llvmpipe", adapter_kind="software", status="passed"),
        ]
        result = aggregate_reports(matrix, receipts)
        self.assertFalse(result["overall_passed"])
        win_row = next(r for r in result["rows"] if r["job"] == "windows-gpu")
        self.assertEqual(win_row["aggregate_status"], "adapter_mismatch")

    def test_three_macos_skip_reasons_do_not_fail_optional_job(self):
        for skip_reason in ("skipped_no_runner", "skipped_busy", "inventory_unavailable"):
            matrix = build_expected_matrix(
                sha="b0d6c63b70adb5aa909da7521116e34a86e59489",
                macos_route_status=skip_reason,
                windows_gpu_available=False,
            )
            receipts = [
                make_valid_receipt(
                    job="prepare", os_name="linux", backend="none", adapter="none", adapter_kind="none", status="passed",
                    metrics=[build_metric(metric="manifest_baseline_count", unit="count", source="p0_manifest.json", sample_count=7, statistic="count", value=7.0, status=MetricStatus.OK)],
                ),
                make_valid_receipt(
                    job="linux-vulkan", os_name="linux", backend="vulkan", adapter="llvmpipe", adapter_kind="software", status="passed",
                    metrics=[
                        build_metric(metric="cpp_unit_tests_passed", unit="count", source="linux_gxx_unit", sample_count=5, statistic="count", value=5.0, status=MetricStatus.OK),
                        build_metric(metric="lavapipe_offscreen_pixels_verified", unit="count", source="vulkan_lavapipe_offscreen_smoke", sample_count=4096, statistic="count", value=4096.0, status=MetricStatus.OK),
                    ],
                ),
                make_valid_receipt(
                    job="webgpu-browser", os_name="windows", backend="webgpu", adapter="NVIDIA GeForce RTX 4090", adapter_kind="hardware", status="passed",
                    metrics=[
                        build_metric(metric="mode12_tiers_verified", unit="count", source="verify_webgpu_browser.mjs", sample_count=3, statistic="count", value=3.0, status=MetricStatus.OK),
                        build_metric(metric="mode11_sponza_verified", unit="count", source="verify_webgpu_browser.mjs", sample_count=1, statistic="count", value=1.0, status=MetricStatus.OK),
                    ],
                ),
            ]
            result = aggregate_reports(matrix, receipts)
            self.assertTrue(result["overall_passed"], f"Should pass when optional macos-gpu is {skip_reason}: {result}")
            mac_row = next(r for r in result["rows"] if r["job"] == "macos-gpu")
            self.assertEqual(mac_row["aggregate_status"], skip_reason)
            self.assertEqual(mac_row["qualification_status"], "pending_runner")
            win_row = next(r for r in result["rows"] if r["job"] == "windows-gpu")
            self.assertEqual(win_row["qualification_status"], "pending_runner")
            md = render_markdown_summary(result)
            self.assertIn(skip_reason, md)

    def test_missing_required_real_scene_evidence_fails_aggregate(self):
        matrix = build_expected_matrix(
            sha="b0d6c63b70adb5aa909da7521116e34a86e59489",
            macos_route_status="skipped_no_runner",
            windows_gpu_available=False,
        )
        # Unit-only linux-vulkan and unsupported webgpu-browser MUST fail aggregate
        receipts = [
            make_valid_receipt(
                job="prepare", os_name="linux", backend="none", adapter="none", adapter_kind="none", status="passed",
                metrics=[build_metric(metric="manifest_baseline_count", unit="count", source="p0_manifest.json", sample_count=7, statistic="count", value=7.0, status=MetricStatus.OK)],
            ),
            make_valid_receipt(
                job="linux-vulkan", os_name="linux", backend="vulkan", adapter="llvmpipe", adapter_kind="software", status="passed",
                metrics=[build_metric(metric="cpp_unit_tests_passed", unit="count", source="linux_gxx_unit", sample_count=5, statistic="count", value=5.0, status=MetricStatus.OK)],
            ),
            make_valid_receipt(
                job="webgpu-browser", os_name="windows", backend="webgpu", adapter="NVIDIA GeForce RTX 4090", adapter_kind="hardware", status="passed",
                metrics=[build_metric(metric="browser_gpu_ms", unit="ms", source="verify_webgpu_browser.mjs", sample_count=0, statistic="p95", value=None, status=MetricStatus.UNSUPPORTED, reason="no wasm")],
            ),
        ]
        result = aggregate_reports(matrix, receipts)
        self.assertFalse(result["overall_passed"])
        statuses = {row["job"]: row["aggregate_status"] for row in result["rows"]}
        self.assertEqual(statuses["linux-vulkan"], "missing_real_evidence")
        self.assertEqual(statuses["webgpu-browser"], "missing_real_evidence")


def _make_browser_summary(
    *,
    status: str = "passed",
    adapter_kind: str = "software",
    adapter_name: str = "llvmpipe (LLVM 17.0.6)",
    qualification_status: str = "software_only",
    visibility: str = "visible",
    canvas_w: int = 1280,
    canvas_h: int = 720,
    mode12_spps=None,
    include_mode11: bool = True,
):
    if status == "unavailable":
        return {
            "passed": False,
            "status": "unavailable",
            "reason": "navigator.gpu.requestAdapter() returned null",
            "platform": "linux",
            "userAgent": "HeadlessChrome/130.0",
            "browserAdapter": None,
            "adapterKind": "none",
            "adapterName": "none",
            "qualificationStatus": "unavailable",
            "mode12TiersVerified": 0,
            "mode11SponzaVerified": 0,
            "runs": {},
        }

    spps = mode12_spps or {"high": 256, "balanced": 128, "constrained": 64}
    runs = {}
    for tier, spp in spps.items():
        runs[f"mode12_{tier}"] = {
            "mode": 12,
            "scene": "world_gi",
            "tier": tier,
            "expectedSpp": {"high": 256, "balanced": 128, "constrained": 64}[tier],
            "actualSpp": spp,
            "sessionState": {"visibilityState": visibility, "canvasWidth": canvas_w, "canvasHeight": canvas_h},
            "timings": {"rafMs": 16.5, "cpuMs": 3.2, "gpuMs": None},
            "report": {"passed": True, "config": {"bounceSamples": spp}},
            "validationErrors": [],
            "validationPassed": True,
        }
    if include_mode11:
        for tier in ("high", "balanced", "constrained"):
            runs[f"mode11_{tier}"] = {
                "mode": 11,
                "scene": "sponza",
                "tier": tier,
                "expectedSpp": None,
                "actualSpp": None,
                "sessionState": {"visibilityState": visibility, "canvasWidth": canvas_w, "canvasHeight": canvas_h},
                "timings": {"rafMs": 16.7, "cpuMs": 4.1, "gpuMs": None},
                "report": {"passed": True},
                "validationErrors": [],
                "validationPassed": True,
            }
    return {
        "passed": True,
        "status": "passed",
        "platform": "linux",
        "userAgent": "HeadlessChrome/130.0",
        "browserAdapter": {
            "info": {"vendor": "mesa" if adapter_kind == "software" else "apple", "description": adapter_name},
            "isFallbackAdapter": adapter_kind == "software",
            "hasTimestampQuery": adapter_kind == "hardware",
            "limits": {"maxTextureDimension2D": 8192},
        },
        "adapterKind": adapter_kind,
        "adapterName": adapter_name,
        "qualificationStatus": qualification_status,
        "mode12TiersVerified": len(spps),
        "mode11SponzaVerified": 3 if include_mode11 else 0,
        "runs": runs,
    }


class TestWebGPUBrowserReceiptAndAggregate(unittest.TestCase):
    SHA = "1ed9abfb6e53120f65446e513cfde20a56cf8ab8"

    def _base_receipts(self, webgpu_receipt):
        return [
            make_valid_receipt(
                job="prepare",
                os_name="linux",
                backend="none",
                adapter="none",
                adapter_kind="none",
                status="passed",
                metrics=[
                    build_metric(
                        metric="manifest_baseline_count",
                        unit="count",
                        source="p0_manifest.json",
                        sample_count=7,
                        statistic="count",
                        value=7.0,
                        status=MetricStatus.OK,
                    )
                ],
            ),
            make_valid_receipt(
                job="linux-vulkan",
                os_name="linux",
                backend="vulkan",
                adapter="llvmpipe",
                adapter_kind="software",
                status="passed",
                metrics=[
                    build_metric(metric="cpp_unit_tests_passed", unit="count", source="linux_gxx_unit", sample_count=5, statistic="count", value=5.0, status=MetricStatus.OK),
                    build_metric(metric="lavapipe_offscreen_pixels_verified", unit="count", source="vulkan_lavapipe_offscreen_smoke", sample_count=4096, statistic="count", value=4096.0, status=MetricStatus.OK),
                ],
            ),
            webgpu_receipt,
        ]

    def test_webgpu_software_adapter_rejected_by_hardware_gate(self):
        summary = _make_browser_summary(status="passed", adapter_kind="software", adapter_name="llvmpipe", qualification_status="software_only")
        wasm_manifest = {"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"}
        rec = build_webgpu_browser_receipt(summary=summary, wasm_manifest=wasm_manifest, sha=self.SHA, run_id="run-sw", chrome_exit_code=0)
        self.assertEqual(rec["status"], "passed")
        self.assertEqual(rec["identity"]["adapter_kind"], "software")
        self.assertEqual(rec["identity"]["fallback"], "software_only")
        self.assertTrue(parse_and_validate_receipt(rec)["valid"])

        matrix = build_expected_matrix(sha=self.SHA, macos_route_status="skipped_no_runner", windows_gpu_available=False)
        agg = aggregate_reports(matrix, self._base_receipts(rec))
        self.assertFalse(agg["overall_passed"])
        row = next(r for r in agg["rows"] if r["job"] == "webgpu-browser")
        self.assertEqual(row["aggregate_status"], "adapter_mismatch")
        self.assertEqual(row["qualification_status"], "software_only")
        self.assertEqual(row["aa_status"], "not_applicable_software")

        # With --require-hardware, software adapter fails receipt directly.
        rec_strict = build_webgpu_browser_receipt(
            summary=summary,
            wasm_manifest=wasm_manifest,
            sha=self.SHA,
            run_id="run-sw-strict",
            chrome_exit_code=0,
            os_name="windows",
            require_hardware=True,
        )
        self.assertEqual(rec_strict["status"], "failed")

    def test_adapter_capability_does_not_supply_a_gpu_timing(self):
        from Tools.RenderBaseline.webgpu_receipt import _browser_gpu_metric
        for supported, expected in ((True, "not_instrumented"), (False, "unsupported"), (None, "not_instrumented")):
            adapter = {} if supported is None else {"hasTimestampQuery": supported}
            metric = _browser_gpu_metric({"high": {"timings": {"gpuMs": None}}}, adapter)
            self.assertEqual((metric["status"], metric["sample_count"], metric["value"]), (expected, 0, None))
        for value in (True, -1, "5.0", float("inf"), float("nan")):
            self.assertEqual(_browser_gpu_metric({"high": {"timings": {"gpuMs": value}}}, {})["status"],
                             "invalid_sample")
        measured = _browser_gpu_metric({"high": {"timings": {"gpuMs": 5.0}}}, {"hasTimestampQuery": True})
        self.assertEqual((measured["status"], measured["sample_count"], measured["value"]), ("ok", 1, 5.0))

    def test_webgpu_hardware_adapter_produces_qualified_pass(self):
        summary = _make_browser_summary(status="passed", adapter_kind="hardware", adapter_name="Apple M4 Pro", qualification_status="hardware")
        wasm_manifest = {"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"}
        rec = build_webgpu_browser_receipt(summary=summary, wasm_manifest=wasm_manifest, sha=self.SHA, run_id="run-hw", chrome_exit_code=0)
        self.assertEqual(rec["status"], "passed")
        self.assertEqual(rec["identity"]["adapter_kind"], "hardware")
        self.assertEqual(rec["identity"]["fallback"], "none")

        matrix = build_expected_matrix(sha=self.SHA, macos_route_status="skipped_no_runner", windows_gpu_available=False)
        agg = aggregate_reports(matrix, self._base_receipts(rec))
        self.assertTrue(agg["overall_passed"])
        row = next(r for r in agg["rows"] if r["job"] == "webgpu-browser")
        self.assertEqual(row["aggregate_status"], "passed")
        self.assertEqual(row["qualification_status"], "qualified")

    def test_webgpu_require_hardware_accepts_single_verified_mode12_tier_and_rejects_software(self):
        wasm_manifest = {"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"}
        # 1) Hardware adapter with at least one verified mode 12 tier passes require_hardware gate
        hw_one_tier = {
            "passed": True,
            "status": "passed",
            "platform": "win32",
            "userAgent": "HeadlessChrome/132.0",
            "browserAdapter": {
                "info": {"vendor": "nvidia", "description": "NVIDIA GeForce RTX 4090"},
                "isFallbackAdapter": False,
                "hasTimestampQuery": True,
                "limits": {"maxStorageTexturesPerShaderStage": 8},
            },
            "adapterKind": "hardware",
            "adapterName": "NVIDIA GeForce RTX 4090",
            "qualificationStatus": "hardware",
            "runs": {
                "mode12_constrained": {
                    "mode": 12,
                    "scene": "world_gi",
                    "tier": "constrained",
                    "status": "hardware_verified",
                    "expectedSpp": 64,
                    "actualSpp": 64,
                    "sessionState": {"visibilityState": "visible", "canvasWidth": 1440, "canvasHeight": 900},
                    "timings": {"rafMs": 16.0, "cpuMs": 3.0, "gpuMs": 5.0},
                    "report": {"passed": True, "config": {"bounceSamples": 64}},
                    "validationErrors": [],
                    "validationPassed": True,
                }
            },
        }
        rec_ok = build_webgpu_browser_receipt(
            summary=hw_one_tier,
            wasm_manifest=wasm_manifest,
            sha=self.SHA,
            run_id="run-win-hw-1tier",
            chrome_exit_code=0,
            os_name="windows",
            require_hardware=True,
        )
        self.assertEqual(rec_ok["status"], "passed")
        self.assertEqual(rec_ok["identity"]["adapter_kind"], "hardware")
        matrix = build_expected_matrix(sha=self.SHA, macos_route_status="skipped_no_runner", windows_gpu_available=False)
        agg = aggregate_reports(matrix, self._base_receipts(rec_ok))
        self.assertTrue(agg["overall_passed"])

        # 2) Hardware adapter with 0 verified mode 12 tiers (only deviceInitialized) fails
        hw_zero_m12 = dict(hw_one_tier, runs={}, deviceInitialized=True)
        rec_zero = build_webgpu_browser_receipt(
            summary=hw_zero_m12,
            wasm_manifest=wasm_manifest,
            sha=self.SHA,
            run_id="run-win-hw-0tier",
            chrome_exit_code=0,
            os_name="windows",
            require_hardware=True,
        )
        self.assertEqual(rec_zero["status"], "failed")

    def test_webgpu_skipped_when_not_requested_does_not_fail_aggregate(self):
        matrix = build_expected_matrix(
            sha=self.SHA,
            macos_route_status="skipped_no_runner",
            windows_gpu_available=False,
            webgpu_browser_available=False,
        )
        receipts = [
            make_valid_receipt(
                job="prepare",
                os_name="linux",
                backend="none",
                adapter="none",
                adapter_kind="none",
                status="passed",
                metrics=[
                    build_metric(
                        metric="manifest_baseline_count",
                        unit="count",
                        source="p0_manifest.json",
                        sample_count=7,
                        statistic="count",
                        value=7.0,
                        status=MetricStatus.OK,
                    )
                ],
            ),
            make_valid_receipt(
                job="linux-vulkan",
                os_name="linux",
                backend="vulkan",
                adapter="llvmpipe",
                adapter_kind="software",
                status="passed",
                metrics=[
                    build_metric(
                        metric="cpp_unit_tests_passed",
                        unit="count",
                        source="linux_gxx_unit",
                        sample_count=5,
                        statistic="count",
                        value=5.0,
                        status=MetricStatus.OK,
                    ),
                    build_metric(
                        metric="lavapipe_offscreen_pixels_verified",
                        unit="count",
                        source="vulkan_lavapipe_offscreen_smoke",
                        sample_count=4096,
                        statistic="count",
                        value=4096.0,
                        status=MetricStatus.OK,
                    ),
                ],
            ),
        ]
        agg = aggregate_reports(matrix, receipts)
        self.assertTrue(agg["overall_passed"], f"Skipped webgpu-browser should not fail aggregate: {agg}")
        self.assertFalse(agg["p0_signed_off"])
        self.assertTrue(any(b.startswith("windows-gpu:") for b in agg["p0_signoff_blockers"]))
        self.assertTrue(any(b.startswith("webgpu-browser:") for b in agg["p0_signoff_blockers"]))
        md = render_markdown_summary(agg)
        self.assertIn("路由子集通过，P0 未签收", md)
        row = next(r for r in agg["rows"] if r["job"] == "webgpu-browser")
        self.assertFalse(row["routed"])
        self.assertFalse(row["required"])
        self.assertEqual(row["aggregate_status"], "skipped_not_requested")
        self.assertEqual(row["qualification_status"], "pending_runner")

    def test_p0_signed_off_true_only_when_both_hardware_gates_verified(self):
        matrix = build_expected_matrix(
            sha=self.SHA,
            macos_route_status="skipped_no_runner",
            windows_gpu_available=True,
            webgpu_browser_available=True,
        )
        base_prepare = make_valid_receipt(
            job="prepare",
            os_name="linux",
            backend="none",
            adapter="none",
            adapter_kind="none",
            status="passed",
            metrics=[
                build_metric(
                    metric="manifest_baseline_count",
                    unit="count",
                    source="p0_manifest.json",
                    sample_count=7,
                    statistic="count",
                    value=7.0,
                    status=MetricStatus.OK,
                )
            ],
        )
        base_linux = make_valid_receipt(
            job="linux-vulkan",
            os_name="linux",
            backend="vulkan",
            adapter="llvmpipe",
            adapter_kind="software",
            status="passed",
            metrics=[
                build_metric(
                    metric="cpp_unit_tests_passed",
                    unit="count",
                    source="linux_gxx_unit",
                    sample_count=5,
                    statistic="count",
                    value=5.0,
                    status=MetricStatus.OK,
                ),
                build_metric(
                    metric="lavapipe_offscreen_pixels_verified",
                    unit="count",
                    source="vulkan_lavapipe_offscreen_smoke",
                    sample_count=4096,
                    statistic="count",
                    value=4096.0,
                    status=MetricStatus.OK,
                ),
            ],
        )
        win_hw = make_valid_receipt(
            job="windows-gpu",
            os_name="windows",
            backend="d3d12+vulkan",
            adapter="NVIDIA GeForce RTX 4090",
            adapter_kind="hardware",
            status="passed",
            metrics=[
                build_metric(
                    metric="d3d12_gpu_ms",
                    unit="ms",
                    source="UnitD3D12TimestampGpu",
                    sample_count=10,
                    statistic="p95",
                    value=1.25,
                    status=MetricStatus.OK,
                )
            ],
        )
        webgpu_hw = make_valid_receipt(
            job="webgpu-browser",
            os_name="windows",
            backend="webgpu",
            adapter="NVIDIA GeForce RTX 4090",
            adapter_kind="hardware",
            status="passed",
            metrics=[
                build_metric(
                    metric="mode12_tiers_verified",
                    unit="count",
                    source="verify_webgpu_browser.mjs",
                    sample_count=1,
                    statistic="count",
                    value=1.0,
                    status=MetricStatus.OK,
                )
            ],
        )

        # 1) Both hardware gates verified -> p0_signed_off=True, blockers=[]
        agg_ok = aggregate_reports(matrix, [base_prepare, base_linux, win_hw, webgpu_hw])
        self.assertTrue(agg_ok["overall_passed"])
        self.assertTrue(agg_ok["p0_signed_off"])
        self.assertEqual(agg_ok["p0_signoff_blockers"], [])
        self.assertIn("SIGNED OFF", render_markdown_summary(agg_ok))

        # 2) Software adapter on webgpu-browser -> p0_signed_off=False with blocker
        webgpu_sw = make_valid_receipt(
            job="webgpu-browser",
            os_name="linux",
            backend="webgpu",
            adapter="Google SwiftShader",
            adapter_kind="software",
            status="passed",
            metrics=[
                build_metric(
                    metric="mode12_tiers_verified",
                    unit="count",
                    source="verify_webgpu_browser.mjs",
                    sample_count=1,
                    statistic="count",
                    value=1.0,
                    status=MetricStatus.OK,
                )
            ],
        )
        agg_sw = aggregate_reports(matrix, [base_prepare, base_linux, win_hw, webgpu_sw])
        self.assertFalse(agg_sw["p0_signed_off"])
        self.assertTrue(any(b.startswith("webgpu-browser:") for b in agg_sw["p0_signoff_blockers"]))

        # 3) deviceInitialized only (0 verified mode 12 tiers) -> p0_signed_off=False with blocker
        webgpu_dev_only = make_valid_receipt(
            job="webgpu-browser",
            os_name="windows",
            backend="webgpu",
            adapter="NVIDIA GeForce RTX 4090",
            adapter_kind="hardware",
            status="passed",
            metrics=[
                build_metric(
                    metric="mode12_tiers_verified",
                    unit="count",
                    source="verify_webgpu_browser.mjs",
                    sample_count=0,
                    statistic="count",
                    value=0.0,
                    status=MetricStatus.OK,
                )
            ],
        )
        agg_dev_only = aggregate_reports(matrix, [base_prepare, base_linux, win_hw, webgpu_dev_only])
        self.assertFalse(agg_dev_only["p0_signed_off"])
        self.assertTrue(any(b.startswith("webgpu-browser:") for b in agg_dev_only["p0_signoff_blockers"]))

    def test_webgpu_unavailable_adapter_marks_unavailable_and_never_false_passes(self):
        summary = _make_browser_summary(status="unavailable")
        wasm_manifest = {"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"}
        rec = build_webgpu_browser_receipt(summary=summary, wasm_manifest=wasm_manifest, sha=self.SHA, run_id="run-unavail", chrome_exit_code=0)
        self.assertEqual(rec["status"], "unavailable")
        self.assertEqual(rec["identity"]["adapter_kind"], "none")
        self.assertTrue(parse_and_validate_receipt(rec)["valid"])

        matrix = build_expected_matrix(sha=self.SHA, macos_route_status="skipped_no_runner", windows_gpu_available=False)
        agg = aggregate_reports(matrix, self._base_receipts(rec))
        self.assertFalse(agg["overall_passed"])
        row = next(r for r in agg["rows"] if r["job"] == "webgpu-browser")
        self.assertEqual(row["aggregate_status"], "failed")
        self.assertIn("requestAdapter", row["reason"])

    def test_webgpu_missing_wasm_or_invalid_session_fails_receipt_and_aggregate(self):
        # Missing WASM bundle
        rec_no_wasm = build_webgpu_browser_receipt(summary=None, wasm_manifest=None, sha=self.SHA, run_id="run-nowasm", chrome_exit_code=1)
        self.assertEqual(rec_no_wasm["status"], "failed")

        # SHA mismatch on WASM bundle
        summary_ok = _make_browser_summary(status="passed", adapter_kind="software")
        rec_bad_sha = build_webgpu_browser_receipt(
            summary=summary_ok,
            wasm_manifest={"sha": "0000000000000000000000000000000000000000", "artifact_fingerprint": "sha256:wrong"},
            sha=self.SHA,
            run_id="run-badsha",
            chrome_exit_code=0,
        )
        self.assertEqual(rec_bad_sha["status"], "failed")

        # Hidden tab or wrong spp
        bad_session = _make_browser_summary(status="passed", visibility="hidden", mode12_spps={"high": 128, "balanced": 128, "constrained": 64})
        rec_bad_session = build_webgpu_browser_receipt(
            summary=bad_session,
            wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
            sha=self.SHA,
            run_id="run-badsess",
            chrome_exit_code=0,
        )
        self.assertEqual(rec_bad_session["status"], "failed")

        matrix = build_expected_matrix(sha=self.SHA, macos_route_status="skipped_no_runner", windows_gpu_available=False)
        for bad_rec in (rec_no_wasm, rec_bad_sha, rec_bad_session):
            agg = aggregate_reports(matrix, self._base_receipts(bad_rec))
            self.assertFalse(agg["overall_passed"])
            row = next(r for r in agg["rows"] if r["job"] == "webgpu-browser")
            self.assertEqual(row["aggregate_status"], "failed")

    def test_webgpu_failed_summary_preserves_reason_and_adapter_kind(self):
        failed_summary = {
            "passed": False,
            "status": "failed",
            "reason": "Timed out waiting for WebGPU report (mode=12, tier=high)",
            "platform": "linux",
            "userAgent": "HeadlessChrome/130.0",
            "browserAdapter": {
                "info": {"vendor": "mesa", "description": "llvmpipe"},
                "isFallbackAdapter": True,
                "hasTimestampQuery": False,
                "limits": {"maxTextureDimension2D": 8192},
            },
            "adapterKind": "software",
            "adapterName": "llvmpipe",
            "qualificationStatus": "software_only",
            "mode12TiersVerified": 0,
            "mode11SponzaVerified": 0,
            "runs": {},
        }
        rec = build_webgpu_browser_receipt(
            summary=failed_summary,
            wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
            sha=self.SHA,
            run_id="run-timeout",
            chrome_exit_code=1,
        )
        self.assertEqual(rec["status"], "failed")
        self.assertEqual(rec["identity"]["adapter_kind"], "software")
        self.assertEqual(rec["identity"]["adapter"], "llvmpipe")
        self.assertTrue(parse_and_validate_receipt(rec)["valid"])
        self.assertIn("Timed out waiting for WebGPU report", rec["metrics"][0]["reason"])

    def test_webgpu_swiftshader_low_storage_texture_fallback_is_software_only_never_hardware_qualified(self):
        summary = _make_browser_summary(
            status="passed",
            adapter_kind="software",
            adapter_name="Google SwiftShader",
            qualification_status="software_only",
        )
        summary["browserAdapter"]["limits"]["maxStorageTexturesPerShaderStage"] = 4
        for run in summary["runs"].values():
            run["report"]["capabilityFallback"] = True
            run["report"]["storageTextures8SlotSupported"] = False

        rec = build_webgpu_browser_receipt(
            summary=summary,
            wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
            sha=self.SHA,
            run_id="run-swiftshader-fallback",
            chrome_exit_code=0,
        )
        self.assertEqual(rec["status"], "passed")
        self.assertEqual(rec["identity"]["adapter_kind"], "software")
        self.assertEqual(rec["identity"]["fallback"], "software_only_low_storage_textures")
        self.assertTrue(parse_and_validate_receipt(rec)["valid"])

        matrix = build_expected_matrix(sha=self.SHA, macos_route_status="skipped_no_runner", windows_gpu_available=False)
        agg = aggregate_reports(matrix, self._base_receipts(rec))
        row = next(r for r in agg["rows"] if r["job"] == "webgpu-browser")
        self.assertEqual(row["qualification_status"], "software_only")
        self.assertNotEqual(row["qualification_status"], "qualified")

    def test_webgpu_capability_unsupported_receipt_marks_unsupported_boundary(self):
        summary = {
            "passed": False,
            "status": "unsupported",
            "reason": "capability unsupported on Google SwiftShader: maxStorageTexturesPerShaderStage requested=8 supported=4",
            "platform": "linux",
            "userAgent": "HeadlessChrome/130.0",
            "browserAdapter": {
                "info": {"vendor": "google", "description": "Google SwiftShader"},
                "isFallbackAdapter": True,
                "hasTimestampQuery": False,
                "limits": {"maxStorageTexturesPerShaderStage": 4},
            },
            "adapterKind": "software",
            "adapterName": "Google SwiftShader",
            "qualificationStatus": "software_only",
            "mode12TiersVerified": 0,
            "mode11SponzaVerified": 0,
            "runs": {},
        }
        rec = build_webgpu_browser_receipt(
            summary=summary,
            wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
            sha=self.SHA,
            run_id="run-swiftshader-unsupported",
            chrome_exit_code=0,
        )
        self.assertEqual(rec["status"], "unavailable")
        self.assertEqual(rec["identity"]["adapter_kind"], "software")
        self.assertEqual(rec["identity"]["fallback"], "capability_unsupported")
        self.assertTrue(parse_and_validate_receipt(rec)["valid"])

        matrix = build_expected_matrix(sha=self.SHA, macos_route_status="skipped_no_runner", windows_gpu_available=False)
        agg = aggregate_reports(matrix, self._base_receipts(rec))
        self.assertFalse(agg["overall_passed"])
        row = next(r for r in agg["rows"] if r["job"] == "webgpu-browser")
        self.assertEqual(row["aggregate_status"], "failed")
        self.assertIn("unavailable", row["reason"])

    def test_webgpu_software_compat_boundary_emits_software_only_and_never_hardware_qualified(self):
        summary = {
            "passed": True,
            "status": "software_compat",
            "reason": "Software adapter Google SwiftShader reached sync boundary on: mode12_high",
            "platform": "linux",
            "userAgent": "HeadlessChrome/130.0",
            "browserAdapter": {
                "info": {"vendor": "google", "description": "Google SwiftShader"},
                "isFallbackAdapter": True,
                "hasTimestampQuery": False,
                "limits": {"maxStorageTexturesPerShaderStage": 4},
            },
            "adapterKind": "software",
            "adapterName": "Google SwiftShader",
            "qualificationStatus": "software_only",
            "deviceInitialized": True,
            "mode12TiersVerified": 1,
            "mode11SponzaVerified": 0,
            "softwareCompatibilityBoundary": {
                "exceeded": True,
                "runs": [
                    {
                        "runKey": "mode12_high",
                        "mode": 12,
                        "tier": "high",
                        "expectedSpp": 256,
                        "reason": "Fatal WebGPU init error: [DawnCommandBuffer] WaitForCompletion timed out",
                    }
                ],
                "reason": "Software adapter Google SwiftShader reached sync boundary on: mode12_high",
            },
            "runs": {
                "mode12_constrained": {
                    "mode": 12,
                    "scene": "world_gi",
                    "tier": "constrained",
                    "expectedSpp": 64,
                    "actualSpp": 64,
                    "sessionState": {"visibilityState": "visible", "canvasWidth": 1280, "canvasHeight": 720},
                    "timings": {"rafMs": 45.0, "cpuMs": 22.0, "gpuMs": None},
                    "report": {
                        "passed": True,
                        "config": {"bounceSamples": 64},
                        "capabilityFallback": True,
                        "storageTextures8SlotSupported": False,
                    },
                    "validationErrors": [],
                    "validationPassed": True,
                },
                "mode12_high": {
                    "mode": 12,
                    "scene": "world_gi",
                    "tier": "high",
                    "expectedSpp": 256,
                    "actualSpp": None,
                    "validationErrors": [],
                    "validationPassed": False,
                    "softwareBoundaryExceeded": True,
                    "failureReason": "Fatal WebGPU init error: [DawnCommandBuffer] WaitForCompletion timed out",
                },
            },
            "validationErrors": [],
        }
        rec = build_webgpu_browser_receipt(
            summary=summary,
            wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
            sha=self.SHA,
            run_id="run-sw-compat",
            chrome_exit_code=0,
        )
        self.assertEqual(rec["status"], "passed")
        self.assertEqual(rec["identity"]["adapter_kind"], "software")
        self.assertEqual(rec["identity"]["fallback"], "software_only_sync_boundary_low_storage_textures")
        self.assertTrue(parse_and_validate_receipt(rec)["valid"])
        metrics_by_name = {m["metric"]: m for m in rec["metrics"]}
        self.assertEqual(metrics_by_name["software_compat_verified"]["status"], "ok")
        self.assertEqual(metrics_by_name["mode12_tiers_verified"]["status"], "ok")
        self.assertEqual(metrics_by_name["mode12_tiers_verified"]["value"], 1.0)
        self.assertEqual(metrics_by_name["mode11_sponza_verified"]["status"], "unsupported")
        verified_cfgs = rec["identity"]["verified_mode_configs"]
        self.assertEqual(len(verified_cfgs), 1)
        self.assertEqual(verified_cfgs[0]["run_key"], "mode12_constrained")
        self.assertEqual(verified_cfgs[0]["resolution"], "1280x720")
        self.assertEqual(verified_cfgs[0]["spp"], 64)
        self.assertFalse(rec["identity"].get("diagnostic_config", False))

        matrix = build_expected_matrix(sha=self.SHA, macos_route_status="skipped_no_runner", windows_gpu_available=False)
        agg = aggregate_reports(matrix, self._base_receipts(rec))
        self.assertFalse(agg["overall_passed"])
        row = next(r for r in agg["rows"] if r["job"] == "webgpu-browser")
        self.assertEqual(row["aggregate_status"], "adapter_mismatch")
        self.assertEqual(row["qualification_status"], "software_only")
        self.assertEqual(row["aa_status"], "not_applicable_software")
        self.assertNotEqual(row["qualification_status"], "qualified")

    def test_webgpu_software_compat_with_zero_verified_fails_even_if_device_initialized(self):
        """Owner gate: software_compat + verified=0 must fail; deviceInitialized alone is not acceptance."""
        summary = {
            "passed": True,
            "status": "software_compat",
            "reason": "Software adapter Google SwiftShader reached sync boundary on: mode12_constrained, mode12_balanced, mode12_high, mode11_constrained, mode11_balanced, mode11_high",
            "platform": "linux",
            "userAgent": "HeadlessChrome/130.0",
            "browserAdapter": {
                "info": {"vendor": "google", "description": "Google SwiftShader"},
                "isFallbackAdapter": True,
                "hasTimestampQuery": False,
                "limits": {"maxStorageTexturesPerShaderStage": 4},
            },
            "adapterKind": "software",
            "adapterName": "Google SwiftShader",
            "qualificationStatus": "software_only",
            "deviceInitialized": True,
            "mode12TiersVerified": 0,
            "mode11SponzaVerified": 0,
            "softwareCompatibilityBoundary": {
                "exceeded": True,
                "runs": [
                    {
                        "runKey": "mode12_constrained",
                        "mode": 12,
                        "tier": "constrained",
                        "expectedSpp": 64,
                        "reason": "Fatal WebGPU init error: [DawnCommandBuffer] WaitForCompletion timed out",
                    }
                ],
                "reason": "Software adapter Google SwiftShader reached sync boundary on all modes",
            },
            "runs": {
                "mode12_constrained": {
                    "mode": 12,
                    "scene": "world_gi",
                    "tier": "constrained",
                    "status": MODE_STATUS_SOFTWARE_ONLY,
                    "expectedSpp": 64,
                    "actualSpp": None,
                    "validationErrors": [],
                    "validationPassed": False,
                    "softwareBoundaryExceeded": True,
                    "syncBoundary": {
                        "exceeded": True,
                        "reason": "Fatal WebGPU init error: [DawnCommandBuffer] WaitForCompletion timed out",
                    },
                    "failureReason": "Fatal WebGPU init error: [DawnCommandBuffer] WaitForCompletion timed out",
                },
            },
            "validationErrors": [],
        }
        rec = build_webgpu_browser_receipt(
            summary=summary,
            wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
            sha=self.SHA,
            run_id="run-48612589682-not-acceptance",
            chrome_exit_code=0,
        )
        self.assertEqual(rec["status"], "failed")
        reason = "; ".join(
            str(m.get("reason") or "") for m in rec["metrics"] if isinstance(m, dict) and m.get("reason")
        )
        self.assertIn("verified report count is 0", reason)
        self.assertIn("deviceInitialized alone is not acceptance evidence", reason)

        matrix = build_expected_matrix(sha=self.SHA, macos_route_status="skipped_no_runner", windows_gpu_available=False)
        agg = aggregate_reports(matrix, self._base_receipts(rec))
        self.assertFalse(agg["overall_passed"])
        row = next(r for r in agg["rows"] if r["job"] == "webgpu-browser")
        self.assertEqual(row["aggregate_status"], "failed")

    def test_webgpu_diagnostic_config_fields_enter_receipt_with_resolution_and_spp(self):
        summary = {
            "passed": True,
            "status": "software_compat",
            "reason": "Software adapter Google SwiftShader reached sync boundary on: mode12_balanced",
            "platform": "linux",
            "userAgent": "HeadlessChrome/130.0",
            "browserAdapter": {
                "info": {"vendor": "google", "description": "Google SwiftShader"},
                "isFallbackAdapter": True,
                "hasTimestampQuery": False,
                "limits": {"maxStorageTexturesPerShaderStage": 4},
            },
            "adapterKind": "software",
            "adapterName": "Google SwiftShader",
            "qualificationStatus": "software_only",
            "deviceInitialized": True,
            "mode12TiersVerified": 1,
            "mode11SponzaVerified": 0,
            "diagnosticConfig": {
                "enabled": True,
                "resolution": "256x144",
                "spp": 64,
                "tiers": ["constrained"],
                "modes": [12],
                "note": "diagnostic config (not P0 spec)",
            },
            "runs": {
                "mode12_constrained": {
                    "mode": 12,
                    "scene": "world_gi",
                    "tier": "constrained",
                    "expectedSpp": 64,
                    "actualSpp": 64,
                    "sessionState": {"visibilityState": "visible", "canvasWidth": 256, "canvasHeight": 144},
                    "timings": {"rafMs": 120.0, "cpuMs": 80.0, "gpuMs": None},
                    "report": {
                        "passed": True,
                        "config": {"bounceSamples": 64},
                        "capabilityFallback": True,
                        "storageTextures8SlotSupported": False,
                    },
                    "validationErrors": [],
                    "validationPassed": True,
                },
                "mode12_balanced": {
                    "mode": 12,
                    "scene": "world_gi",
                    "tier": "balanced",
                    "expectedSpp": 128,
                    "actualSpp": None,
                    "validationErrors": [],
                    "validationPassed": False,
                    "softwareBoundaryExceeded": True,
                    "failureReason": "Fatal WebGPU init error: [DawnCommandBuffer] WaitForCompletion timed out",
                },
            },
            "validationErrors": [],
        }
        rec = build_webgpu_browser_receipt(
            summary=summary,
            wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
            sha=self.SHA,
            run_id="run-diag-256x144",
            chrome_exit_code=0,
        )
        self.assertEqual(rec["status"], "passed")
        self.assertTrue(rec["identity"]["diagnostic_config"])
        self.assertIn("diagnostic_not_p0_spec", rec["identity"]["features"])
        self.assertEqual(rec["identity"]["resolution"], "256x144")
        verified_cfgs = rec["identity"]["verified_mode_configs"]
        self.assertEqual(len(verified_cfgs), 1)
        self.assertEqual(verified_cfgs[0]["resolution"], "256x144")
        self.assertEqual(verified_cfgs[0]["spp"], 64)
        self.assertEqual(verified_cfgs[0]["mode"], 12)
        self.assertEqual(verified_cfgs[0]["tier"], "constrained")
        self.assertIn("diagnostic", (rec.get("rerun_command") or "").lower())

    def test_webgpu_hardware_cannot_use_software_compat_or_spoof_software_adapter(self):
        # 1) Hardware adapter reporting software_compat MUST fail (never silently downgrade hardware)
        hw_compat_summary = {
            "passed": True,
            "status": "software_compat",
            "platform": "darwin",
            "userAgent": "Chrome/130.0",
            "browserAdapter": {
                "info": {"vendor": "apple", "description": "Apple M4 Pro"},
                "isFallbackAdapter": False,
                "hasTimestampQuery": True,
                "limits": {"maxStorageTexturesPerShaderStage": 8},
            },
            "adapterKind": "hardware",
            "adapterName": "Apple M4 Pro",
            "qualificationStatus": "hardware",
            "deviceInitialized": True,
            "runs": {},
            "validationErrors": [],
        }
        rec_hw_compat = build_webgpu_browser_receipt(
            summary=hw_compat_summary,
            wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
            sha=self.SHA,
            run_id="run-hw-compat-illegal",
            chrome_exit_code=0,
        )
        self.assertEqual(rec_hw_compat["status"], "failed")

        # 2) Software adapter spoofing adapterKind='hardware' MUST be reclassified as software_only
        spoofed_summary = _make_browser_summary(
            status="passed",
            adapter_kind="hardware",
            adapter_name="Google SwiftShader",
            qualification_status="hardware",
        )
        spoofed_summary["browserAdapter"]["isFallbackAdapter"] = True
        rec_spoofed = build_webgpu_browser_receipt(
            summary=spoofed_summary,
            wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
            sha=self.SHA,
            run_id="run-sw-spoof",
            chrome_exit_code=0,
        )
        self.assertEqual(rec_spoofed["identity"]["adapter_kind"], "software")
        self.assertTrue(rec_spoofed["identity"]["fallback"].startswith("software_only"))

        matrix = build_expected_matrix(sha=self.SHA, macos_route_status="skipped_no_runner", windows_gpu_available=False)
        agg = aggregate_reports(matrix, self._base_receipts(rec_spoofed))
        row = next(r for r in agg["rows"] if r["job"] == "webgpu-browser")
        self.assertEqual(row["qualification_status"], "software_only")
        self.assertNotEqual(row["qualification_status"], "qualified")

    def test_webgpu_mode_enum_policy_and_anti_spoofing(self):
        self.assertTrue(REQUIRE_AT_LEAST_SOFTWARE_ONLY_FOR_ALL_REQUIRED_MODES)

        # 1) Partial unavailable mode MUST fail under conservative policy (not all required modes >= software_only)
        partial_unavail_summary = {
            "passed": False,
            "status": "unavailable",
            "reason": "mode11_high unavailable: requestAdapter returned null",
            "platform": "linux",
            "userAgent": "HeadlessChrome/130.0",
            "browserAdapter": {
                "info": {"vendor": "google", "description": "Google SwiftShader"},
                "isFallbackAdapter": True,
                "hasTimestampQuery": False,
                "limits": {"maxStorageTexturesPerShaderStage": 4},
            },
            "adapterKind": "software",
            "adapterName": "Google SwiftShader",
            "qualificationStatus": "software_only",
            "deviceInitialized": True,
            "assetIssues": [
                {"type": "remote_asset_error", "url": "https://example.r2.dev/missing.png", "status": 404}
            ],
            "runs": {
                "mode12_constrained": {
                    "mode": 12,
                    "scene": "world_gi",
                    "tier": "constrained",
                    "status": MODE_STATUS_SOFTWARE_ONLY,
                    "expectedSpp": 64,
                    "actualSpp": None,
                    "validationErrors": [],
                    "validationPassed": False,
                    "softwareBoundaryExceeded": True,
                    "syncBoundary": {"exceeded": True, "reason": "WaitForCompletion timed out"},
                },
                "mode11_high": {
                    "mode": 11,
                    "scene": "sponza",
                    "tier": "high",
                    "status": MODE_STATUS_UNAVAILABLE,
                    "validationErrors": [],
                    "validationPassed": False,
                    "reason": "requestAdapter returned null",
                },
            },
            "validationErrors": [],
        }
        rec_partial = build_webgpu_browser_receipt(
            summary=partial_unavail_summary,
            wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
            sha=self.SHA,
            run_id="run-partial-unavail",
            chrome_exit_code=0,
        )
        self.assertEqual(rec_partial["status"], "failed")
        self.assertEqual(rec_partial["mode_results"]["mode11_high"]["status"], MODE_STATUS_UNAVAILABLE)
        self.assertEqual(rec_partial["mode_results"]["mode12_constrained"]["status"], MODE_STATUS_SOFTWARE_ONLY)
        self.assertEqual(len(rec_partial["asset_issues"]), 1)

        # 2) Software adapter claiming hardware_verified MUST fail (no false hardware_verified)
        spoof_hw_mode = _make_browser_summary(status="passed", adapter_kind="software", adapter_name="Google SwiftShader")
        spoof_hw_mode["runs"]["mode12_high"]["status"] = MODE_STATUS_HARDWARE_VERIFIED
        rec_spoof_hw = build_webgpu_browser_receipt(
            summary=spoof_hw_mode,
            wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
            sha=self.SHA,
            run_id="run-spoof-hw-mode",
            chrome_exit_code=0,
        )
        self.assertEqual(rec_spoof_hw["status"], "failed")

        # 3) Failed run disguised as software_only (no validationPassed and no syncBoundary) MUST fail
        disguised_fail = {
            "passed": True,
            "status": "software_compat",
            "platform": "linux",
            "userAgent": "HeadlessChrome/130.0",
            "browserAdapter": {
                "info": {"vendor": "google", "description": "Google SwiftShader"},
                "isFallbackAdapter": True,
                "hasTimestampQuery": False,
                "limits": {"maxStorageTexturesPerShaderStage": 4},
            },
            "adapterKind": "software",
            "adapterName": "Google SwiftShader",
            "qualificationStatus": "software_only",
            "deviceInitialized": True,
            "runs": {
                "mode12_constrained": {
                    "mode": 12,
                    "scene": "world_gi",
                    "tier": "constrained",
                    "status": MODE_STATUS_SOFTWARE_ONLY,
                    "validationErrors": ["WebGPU validation error: invalid shader"],
                    "validationPassed": False,
                    "softwareBoundaryExceeded": True,
                    "syncBoundary": {"exceeded": True, "reason": "WaitForCompletion timed out"},
                },
            },
            "validationErrors": [],
        }
        rec_disguised = build_webgpu_browser_receipt(
            summary=disguised_fail,
            wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
            sha=self.SHA,
            run_id="run-disguised-fail",
            chrome_exit_code=0,
        )
        self.assertEqual(rec_disguised["status"], "failed")

        # 4) Explicit failed mode MUST fail
        explicit_fail = _make_browser_summary(status="passed", adapter_kind="software", adapter_name="Google SwiftShader")
        explicit_fail["runs"]["mode11_high"]["status"] = MODE_STATUS_FAILED
        explicit_fail["runs"]["mode11_high"]["failureReason"] = "Uncaught ReferenceError"
        rec_explicit_fail = build_webgpu_browser_receipt(
            summary=explicit_fail,
            wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
            sha=self.SHA,
            run_id="run-explicit-fail",
            chrome_exit_code=0,
        )
        self.assertEqual(rec_explicit_fail["status"], "failed")

    def test_aggregate_cli_prints_failed_metrics_reason_and_summary_path_to_stdout(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            matrix = build_expected_matrix(sha=self.SHA, macos_route_status="skipped_no_runner", windows_gpu_available=False)
            matrix_path = tmp / "expected-matrix.json"
            matrix_path.write_text(json.dumps(matrix), encoding="utf-8")

            receipts_dir = tmp / "receipts"
            receipts_dir.mkdir()
            failed_webgpu = build_webgpu_browser_receipt(
                summary={
                    "passed": False,
                    "status": "failed",
                    "reason": "mode11_high failed: Uncaught ReferenceError",
                    "platform": "linux",
                    "userAgent": "HeadlessChrome/130.0",
                    "adapterKind": "software",
                    "adapterName": "Google SwiftShader",
                    "runs": {},
                },
                wasm_manifest={"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"},
                sha=self.SHA,
                run_id="run-agg-stdout",
                chrome_exit_code=1,
            )
            for idx, rec in enumerate(self._base_receipts(failed_webgpu)):
                (receipts_dir / f"receipt-{idx}.json").write_text(json.dumps(rec), encoding="utf-8")

            out_json = tmp / "out" / "aggregate-report.json"
            out_md = tmp / "out" / "summary.md"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = aggregate_main([
                    "--expected-matrix", str(matrix_path),
                    "--receipts-dir", str(receipts_dir),
                    "--out-json", str(out_json),
                    "--out-md", str(out_md),
                ])
            stdout_text = buf.getvalue()
            self.assertEqual(rc, 1)
            self.assertIn("webgpu-browser", stdout_text)
            self.assertIn("mode12_tiers_verified", stdout_text)
            self.assertIn("invalid_sample", stdout_text)
            self.assertIn("mode11_high failed: Uncaught ReferenceError", stdout_text)
            self.assertIn(str(out_md), stdout_text)

    def test_webgpu_software_compat_zero_verified_end_to_end_cli_fails_and_prints_failure_line(self):
        """E2E regression: software_compat + deviceInitialized=true + verified=0 -> webgpu_receipt.py -> aggregate.py -> failed + stdout failure line."""
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            summary = {
                "passed": True,
                "status": "software_compat",
                "reason": "Software adapter Google SwiftShader reached sync boundary on all modes",
                "platform": "linux",
                "userAgent": "HeadlessChrome/130.0",
                "browserAdapter": {
                    "info": {"vendor": "google", "description": "Google SwiftShader"},
                    "isFallbackAdapter": True,
                    "hasTimestampQuery": False,
                    "limits": {"maxStorageTexturesPerShaderStage": 4},
                },
                "adapterKind": "software",
                "adapterName": "Google SwiftShader",
                "qualificationStatus": "software_only",
                "deviceInitialized": True,
                "mode12TiersVerified": 0,
                "mode11SponzaVerified": 0,
                "softwareCompatibilityBoundary": {
                    "exceeded": True,
                    "runs": [
                        {
                            "runKey": "mode12_constrained",
                            "mode": 12,
                            "tier": "constrained",
                            "expectedSpp": 64,
                            "reason": "Fatal WebGPU init error: [DawnCommandBuffer] WaitForCompletion timed out",
                        }
                    ],
                    "reason": "Software adapter Google SwiftShader reached sync boundary on all modes",
                },
                "runs": {
                    "mode12_constrained": {
                        "mode": 12,
                        "scene": "world_gi",
                        "tier": "constrained",
                        "status": MODE_STATUS_SOFTWARE_ONLY,
                        "expectedSpp": 64,
                        "actualSpp": None,
                        "validationErrors": [],
                        "validationPassed": False,
                        "softwareBoundaryExceeded": True,
                        "syncBoundary": {
                            "exceeded": True,
                            "reason": "Fatal WebGPU init error: [DawnCommandBuffer] WaitForCompletion timed out",
                        },
                        "failureReason": "Fatal WebGPU init error: [DawnCommandBuffer] WaitForCompletion timed out",
                    }
                },
                "validationErrors": [],
            }
            summary_path = tmp / "browser-webgpu-summary.json"
            summary_path.write_text(json.dumps(summary, indent=2), encoding="utf-8")

            manifest_path = tmp / "wasm-bundle-manifest.json"
            manifest_path.write_text(
                json.dumps({"sha": self.SHA, "artifact_fingerprint": "sha256:wasm123"}, indent=2),
                encoding="utf-8",
            )

            receipts_dir = tmp / "receipts"
            receipts_dir.mkdir()
            webgpu_receipt_path = receipts_dir / "webgpu-browser-receipt.json"

            rc_receipt = webgpu_receipt_main([
                "--summary", str(summary_path),
                "--wasm-manifest", str(manifest_path),
                "--sha", self.SHA,
                "--run-id", "run-e2e-sw-compat-zero",
                "--chrome-exit-code", "0",
                "--os", "linux",
                "--out", str(webgpu_receipt_path),
            ])
            self.assertEqual(rc_receipt, 0)
            emitted_receipt = json.loads(webgpu_receipt_path.read_text(encoding="utf-8"))
            self.assertEqual(emitted_receipt["status"], "failed")

            # Add required prepare and linux-vulkan receipts alongside webgpu-browser receipt
            for idx, rec in enumerate(self._base_receipts(emitted_receipt)[:-1]):
                (receipts_dir / f"base-{idx}.json").write_text(json.dumps(rec), encoding="utf-8")

            matrix = build_expected_matrix(sha=self.SHA, macos_route_status="skipped_no_runner", windows_gpu_available=False)
            matrix_path = tmp / "expected-matrix.json"
            matrix_path.write_text(json.dumps(matrix), encoding="utf-8")

            out_json = tmp / "out" / "aggregate-report.json"
            out_md = tmp / "out" / "summary.md"
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc_agg = aggregate_main([
                    "--expected-matrix", str(matrix_path),
                    "--receipts-dir", str(receipts_dir),
                    "--out-json", str(out_json),
                    "--out-md", str(out_md),
                ])

            stdout_text = buf.getvalue()
            self.assertEqual(rc_agg, 1)
            agg_report = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertFalse(agg_report["overall_passed"])
            row = next(r for r in agg_report["rows"] if r["job"] == "webgpu-browser")
            self.assertEqual(row["aggregate_status"], "failed")
            self.assertIn("webgpu-browser", stdout_text)
            self.assertIn("failed", stdout_text)
            self.assertIn("verified report count is 0", stdout_text)
            self.assertIn("deviceInitialized alone is not acceptance evidence", stdout_text)
            self.assertIn(str(out_md), stdout_text)


class TestRunP0Local(unittest.TestCase):
    def test_run_p0_local_vertical_slice_passes_with_manifest_baseline_count(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            rc = run_p0_local.main(["--out", tmpdir, "--suite", "ALL"])
            self.assertEqual(rc, 0)
            agg = json.loads((Path(tmpdir) / "aggregate-report.json").read_text(encoding="utf-8"))
            self.assertTrue(agg["overall_passed"])
            prep_rec = json.loads((Path(tmpdir) / "prepare-receipt.json").read_text(encoding="utf-8"))
            metrics_by_name = {m["metric"]: m for m in prep_rec["metrics"]}
            self.assertIn("manifest_baseline_count", metrics_by_name)
            self.assertEqual(metrics_by_name["manifest_baseline_count"]["status"], "ok")
            self.assertEqual(metrics_by_name["manifest_baseline_count"]["value"], 7.0)


class TestWindowsGpuReceipt(unittest.TestCase):
    SHA = "3ff2770600000000000000000000000000000000"

    def _hardware_d3d12_payload(self):
        return {
            "backend": "d3d12",
            "adapter": "NVIDIA GeForce GTX 1060 6GB",
            "adapter_kind": "hardware",
            "driver": "31.0.15.5186",
            "queue_frequency_hz": 1000000000,
            "sample_count": 8,
            "samples_ms": [0.35, 0.37, 0.38, 0.39, 0.40, 0.41, 0.42, 0.43],
            "p95_ms": 0.42,
            "pass": True,
        }

    def _hardware_vulkan_payload(self):
        return {
            "adapter": "NVIDIA GeForce GTX 1060 6GB",
            "adapter_kind": "hardware",
            "device_type": "discrete_gpu",
            "driver_version": 2312142848,
            "pixels_verified": 4096,
            "non_black_pixels": 4096,
            "pass": True,
        }

    def test_real_hardware_d3d12_and_vulkan_passes(self):
        rec = build_windows_gpu_receipt(
            d3d12_data=self._hardware_d3d12_payload(),
            vulkan_data=self._hardware_vulkan_payload(),
            sha=self.SHA,
            run_id="run-win-001",
            d3d12_exit_code=0,
            vulkan_exit_code=0,
            ctest_exit_code=0,
            unit_tests_passed=5,
        )
        self.assertEqual(rec["job"], "windows-gpu")
        self.assertEqual(rec["status"], "passed")
        self.assertEqual(rec["identity"]["os"], "windows")
        self.assertEqual(rec["identity"]["backend"], "d3d12+vulkan")
        self.assertEqual(rec["identity"]["adapter"], "NVIDIA GeForce GTX 1060 6GB")
        self.assertEqual(rec["identity"]["adapter_kind"], "hardware")
        self.assertEqual(rec["identity"]["driver"], "31.0.15.5186")
        self.assertNotIn("self-hosted-gpu", rec["identity"]["adapter"])

        parsed = parse_and_validate_receipt(rec)
        self.assertTrue(parsed["valid"], parsed["errors"])

        by_metric = {m["metric"]: m for m in rec["metrics"]}
        self.assertIn("d3d12_gpu_ms", by_metric)
        self.assertEqual(by_metric["d3d12_gpu_ms"]["status"], "ok")
        self.assertEqual(by_metric["d3d12_gpu_ms"]["unit"], "ms")
        self.assertEqual(by_metric["d3d12_gpu_ms"]["sample_count"], 8)
        self.assertAlmostEqual(by_metric["d3d12_gpu_ms"]["value"], 0.42)
        self.assertIn("vulkan_offscreen_pixels_verified", by_metric)
        self.assertEqual(by_metric["vulkan_offscreen_pixels_verified"]["status"], "ok")
        self.assertIn("UnitD3D12TimestampGpu", rec["rerun_command"])

        matrix = build_expected_matrix(sha=self.SHA, macos_route_status="skipped_no_runner", windows_gpu_available=True)
        # Filter expected matrix to only windows-gpu for focused aggregate verification
        win_matrix = {**matrix, "jobs": [j for j in matrix["jobs"] if j["job"] == "windows-gpu"]}
        agg = aggregate_reports(win_matrix, [rec])
        self.assertTrue(agg["overall_passed"], agg)

    def test_missing_d3d12_gpu_ms_or_zero_samples_fails(self):
        bad_d3d12 = self._hardware_d3d12_payload()
        bad_d3d12["sample_count"] = 0
        bad_d3d12["p95_ms"] = None
        rec = build_windows_gpu_receipt(
            d3d12_data=bad_d3d12,
            vulkan_data=self._hardware_vulkan_payload(),
            sha=self.SHA,
            run_id="run-win-002",
            d3d12_exit_code=0,
            vulkan_exit_code=0,
            ctest_exit_code=0,
            unit_tests_passed=5,
        )
        self.assertEqual(rec["status"], "failed")
        by_metric = {m["metric"]: m for m in rec["metrics"]}
        self.assertEqual(by_metric["d3d12_gpu_ms"]["status"], MetricStatus.INVALID_SAMPLE.value)
        self.assertIsNone(by_metric["d3d12_gpu_ms"]["value"])
        self.assertTrue(by_metric["d3d12_gpu_ms"]["reason"])
        self.assertTrue(parse_and_validate_receipt(rec)["valid"])

        rec_missing = build_windows_gpu_receipt(
            d3d12_data=None,
            vulkan_data=self._hardware_vulkan_payload(),
            sha=self.SHA,
            run_id="run-win-003",
            d3d12_exit_code=1,
            vulkan_exit_code=0,
            ctest_exit_code=0,
            unit_tests_passed=5,
        )
        self.assertEqual(rec_missing["status"], "failed")
        by_metric_missing = {m["metric"]: m for m in rec_missing["metrics"]}
        self.assertEqual(by_metric_missing["d3d12_gpu_ms"]["status"], MetricStatus.INVALID_SAMPLE.value)
        self.assertTrue(parse_and_validate_receipt(rec_missing)["valid"])

    def test_software_adapter_warp_cannot_masquerade_as_hardware(self):
        warp_d3d12 = self._hardware_d3d12_payload()
        warp_d3d12["adapter"] = "Microsoft Basic Render Driver"
        warp_d3d12["adapter_kind"] = "hardware"  # spoofed hardware
        rec = build_windows_gpu_receipt(
            d3d12_data=warp_d3d12,
            vulkan_data=self._hardware_vulkan_payload(),
            sha=self.SHA,
            run_id="run-win-004",
            d3d12_exit_code=0,
            vulkan_exit_code=0,
            ctest_exit_code=0,
            unit_tests_passed=5,
        )
        self.assertEqual(rec["identity"]["adapter_kind"], "software")
        self.assertEqual(rec["status"], "failed")
        self.assertTrue(parse_and_validate_receipt(rec)["valid"])

        warp_vulkan = self._hardware_vulkan_payload()
        warp_vulkan["adapter"] = "llvmpipe (LLVM 17.0.6, 256 bits)"
        warp_vulkan["adapter_kind"] = "software"
        rec2 = build_windows_gpu_receipt(
            d3d12_data=self._hardware_d3d12_payload(),
            vulkan_data=warp_vulkan,
            sha=self.SHA,
            run_id="run-win-005",
            d3d12_exit_code=0,
            vulkan_exit_code=0,
            ctest_exit_code=0,
            unit_tests_passed=5,
        )
        self.assertEqual(rec2["identity"]["adapter_kind"], "software")
        self.assertEqual(rec2["status"], "failed")

    def test_cli_roundtrip_and_workflow_yaml_validity(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            d3d12_path = tmp / "d3d12.json"
            vk_path = tmp / "vulkan.json"
            out_path = tmp / "windows-gpu-receipt.json"
            d3d12_path.write_text(json.dumps(self._hardware_d3d12_payload()), encoding="utf-8")
            vk_path.write_text(json.dumps(self._hardware_vulkan_payload()), encoding="utf-8")
            rc = windows_gpu_receipt_main([
                "--d3d12-json", str(d3d12_path),
                "--vulkan-json", str(vk_path),
                "--sha", self.SHA,
                "--run-id", "run-win-cli",
                "--d3d12-exit-code", "0",
                "--vulkan-exit-code", "0",
                "--ctest-exit-code", "0",
                "--unit-tests-passed", "5",
                "--out", str(out_path),
            ])
            self.assertEqual(rc, 0)
            rec = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(rec["status"], "passed")

        wf_path = Path(__file__).resolve().parents[2] / ".github" / "workflows" / "render-p0-baseline.yml"
        wf_text = wf_path.read_text(encoding="utf-8")
        try:
            import yaml  # type: ignore
            parsed_wf = yaml.safe_load(wf_text)
            self.assertIsInstance(parsed_wf, dict)
            self.assertIn("jobs", parsed_wf)
            self.assertIn("windows-gpu", parsed_wf["jobs"])
        except ImportError:
            self.assertIn("windows-gpu:", wf_text)
        # Ensure placeholder receipt strings are gone from windows-gpu
        win_section = wf_text.split("  windows-gpu:")[1].split("  macos-gpu:")[0]
        self.assertNotIn("self-hosted-gpu", win_section)
        self.assertNotIn("NOT_INSTRUMENTED", win_section)
        self.assertNotIn("Host binary invocation wired per runner env", win_section)
        self.assertIn("windows_gpu_receipt.py", win_section)
        self.assertIn("UnitD3D12TimestampGpu", win_section)
        # Checkout must not rely on actions/checkout clean of deep MSVC trees
        # (Filename too long / EBUSY on D3D12_runner). Require short -B + wipe.
        self.assertNotIn("uses: actions/checkout@v4", win_section)
        self.assertIn("robocopy", win_section)
        self.assertIn("C:\\b\\p0", win_section)
        self.assertIn("P0_BUILD_DIR", win_section)
        self.assertIn("remove_long_path_tree.ps1", win_section)
        self.assertIn("EBUSY", win_section)
        self.assertIn("out/windows-gpu/", win_section)

        # P1 CI extension: phase input, path filters, p1 jobs, gated hardware, independent artifacts.
        self.assertIn("baseline_phase:", wf_text)
        self.assertIn("default: both", wf_text)
        self.assertIn("Engine/Graphics/RenderPipeline/**", wf_text)
        self.assertIn("Engine/Graphics/Lumen/SurfaceCache/**", wf_text)
        self.assertIn("Engine/Graphics/Nanite/**", wf_text)
        self.assertIn("EngineTest/UnitTests/RHI/**", wf_text)
        self.assertIn("p1-linux-vulkan:", wf_text)
        self.assertIn("p1-windows-gpu:", wf_text)
        p1_windows = wf_text.split("\n  p1-windows-gpu:")[1].split("\n  p1-macos-gpu:")[0]
        self.assertIn("TestVulkanSurfaceCacheOptionalAtlases", p1_windows.split("- name: Run P1 Windows")[0])
        self.assertIn("-R '^TestVulkanSurfaceCacheOptionalAtlases$'", p1_windows)
        self.assertIn("sc-recovery-gpu.log", p1_windows)
        self.assertIn("--output-log $scLog", p1_windows)
        self.assertIn("--sc-recovery-log $scLog", p1_windows)
        self.assertIn("--sc-recovery-exit-code $scRc", p1_windows)
        before, after = p1_windows.split("Tools/RenderBaseline/p1_receipt.py windows-gpu", 1)
        preflight = before.split("$preflightRc = 0", 1)[1]
        self.assertIn("'UnitWorldSunBounds'", preflight)
        self.assertIn("'TestVulkanIBL_BRDFLUT'", preflight)
        self.assertIn("--output-log $testLog", preflight)
        self.assertNotIn("exit $LASTEXITCODE", preflight)
        self.assertIn("if ($preflightRc -ne 0) { $ctestRc = $preflightRc }", preflight)
        self.assertIn("if ($preflightRc -ne 0) { exit $preflightRc }", after)
        self.assertIn("exit $receiptRc", after)
        self.assertNotIn("TestVulkanSurfaceCacheOptionalAtlases", win_section)
        self.assertIn("p1-webgpu-browser:", wf_text)
        # A preflight env override alone does not reach the recording process.
        chrome_step = next(step for step in wf_text.split("\n      - ")
                           if "p1_receipt.py webgpu-browser" in step)
        self.assertIn("Testing/DynamicGI/verify_webgpu_browser.mjs", chrome_step)
        for flag in ("PRIMAL_WEBGPU_REQUIRE_HARDWARE", "PRIMAL_WEBGPU_SPONZA_WORLD_GI",
                     "PRIMAL_WEBGPU_P1_LIFECYCLE"):
            self.assertIn(f"{flag}: '1'", chrome_step)
        self.assertIn("p1-macos-gpu:", wf_text)
        self.assertIn("p1-aggregate-report", wf_text)
        self.assertIn("name: p1-prepare", wf_text)
        # P1 hardware remains dispatch-gated via the same inputs as P0.
        self.assertIn("include_p1 == 'true' && needs.prepare.outputs.windows_gpu_available == 'true'", wf_text)
        self.assertIn("include_p1 == 'true' && needs.prepare.outputs.webgpu_browser_available == 'true'", wf_text)
        # Ordinary push must not auto-enable Windows GPU inputs.
        dispatch = wf_text.split("workflow_dispatch:")[1].split("push:")[0]
        self.assertIn("run_windows_gpu:", dispatch)
        self.assertIn("run_webgpu_browser:", dispatch)
        self.assertEqual(dispatch.count("default: false"), 2)


def _make_p1_browser_summary(adapter_name="NVIDIA GeForce GTX 1060 6GB", vendor="nvidia"):
    summary = _make_browser_summary(adapter_kind="hardware", adapter_name=adapter_name,
                                    qualification_status="hardware")
    summary["browserAdapter"]["info"]["vendor"] = vendor
    for run in summary["runs"].values():
        tier = run["tier"]
        samples = {"high": 256, "balanced": 128, "constrained": 64}[tier]
        run["report"].update(tier=tier.capitalize(), config={"bounceSamples": samples, "bounceSpacing": 64})
        run["modeAdapter"] = {"adapterKind": "hardware", "isFallbackAdapter": False,
                              "adapterName": summary["adapterName"], "info": dict(summary["browserAdapter"]["info"])}
        run["engineAdapter"] = dict(run["modeAdapter"], source="GPUAdapter.requestDevice",
                                    info=dict(summary["browserAdapter"]["info"]))
        if run["mode"] == 11:
            final_frame = 108 if tier == "balanced" else 30
            run["report"].update(mode=11, scene="sponza", framesRendered=final_frame, validationErrorCount=0,
                                 width=1280, height=720, internalWidth=2560, internalHeight=1440,
                                 p1Queue=dict(completedFrame=final_frame, bounceWarmup=tier == "high",
                                              bounceWorkgroupsCompleted=27600 if tier == "high" else 0,
                                              bounceTileRowsCompleted=690 if tier == "high" else 0,
                                              bounceBatchesCompleted=360 if tier == "high" else 0,
                                              bounceFramesCompleted=30 if tier == "high" else 0),
                                 deviceLost=False, worldGIEnabled=True, requestedTier=tier.capitalize())
            if tier == "balanced":
                def atlas(index):
                    return dict(handle=str(index), format="rgba16f", width=2048, height=2048, logicalBytes=33554432)

                frames = []
                for i in range(15):
                    slot = i % 3
                    w, h = (960, 540) if 3 <= i < 12 else (1280, 720)
                    ddgi, spgi = ("31", "32") if 6 <= i < 9 else ("30", "30")
                    frames.append(dict(frame=90 + i, slot=slot, width=w, height=h,
                                       canvasWidth=w, canvasHeight=h, world="30", ddgi=ddgi, spgi=spgi,
                                       indirectActive=True, noDirect=atlas(10 + slot), indirect=atlas(20 + slot)))
                run["report"].update(p1Lifecycle=dict(scope="mode11-output-and-fusion", frames=frames))
        else:
            run["report"].update(cpuRefRed=0.046228, onscreenR=0.046, offscreenR=0.046,
                                 sealedR=0, multiShadowPages=7)
    return summary


class TestP1CiMatrixAndAggregate(unittest.TestCase):
    SHA = "b0d6c63b70adb5aa909da7521116e34a86e59489"

    def _p1_software_receipts(self):
        return [
            make_valid_receipt(
                job="p1-prepare",
                os_name="linux",
                backend="none",
                adapter="none",
                adapter_kind="none",
                status="passed",
                metrics=[
                    build_metric(
                        metric="p1_model_fault_tests_passed",
                        unit="count",
                        source="test_render_baseline.py",
                        sample_count=1,
                        statistic="count",
                        value=1.0,
                        status=MetricStatus.OK,
                    )
                ],
            ),
            make_valid_receipt(
                job="p1-linux-vulkan",
                os_name="linux",
                backend="vulkan",
                adapter="llvmpipe",
                adapter_kind="software",
                status="passed",
                metrics=[
                    build_metric(
                        metric="p1_lifecycle_unit_passed",
                        unit="count",
                        source="UnitP1OnDemandLifecycle",
                        sample_count=1,
                        statistic="count",
                        value=1.0,
                        status=MetricStatus.OK,
                    ),
                    build_metric(
                        metric="lavapipe_offscreen_pixels_verified",
                        unit="count",
                        source="vulkan_lavapipe_offscreen_smoke",
                        sample_count=4096,
                        statistic="count",
                        value=4096.0,
                        status=MetricStatus.OK,
                    ),
                ],
            ),
        ]

    def test_phase_helpers_and_default_matrix_stays_p0_only(self):
        self.assertEqual(normalize_baseline_phase(None), "both")
        self.assertEqual(normalize_baseline_phase(""), "both")
        self.assertTrue(phase_includes_p0("both"))
        self.assertTrue(phase_includes_p1("both"))
        self.assertFalse(phase_includes_p1("P0"))
        matrix = build_expected_matrix(sha=self.SHA, windows_gpu_available=False, webgpu_browser_available=False)
        jobs = {j["job"] for j in matrix["jobs"]}
        self.assertIn("prepare", jobs)
        self.assertNotIn("p1-prepare", jobs)
        self.assertEqual(matrix["phase"], "P0")

    def test_p1_ci_jobs_fixture_lists_negative_cases(self):
        path = Path("Tools/RenderBaseline/fixtures/p1_ci_jobs.json")
        self.assertTrue(path.exists())
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["dispatch_inputs"]["baseline_phase"]["default"], "both")
        self.assertFalse(data["dispatch_inputs"]["run_windows_gpu"]["default"])
        self.assertFalse(data["dispatch_inputs"]["run_webgpu_browser"]["default"])
        self.assertIn("request_without_draw", data["negative_cases"])
        self.assertIn("incomplete_nanite_page_draw_or_corrupt_page_control", data["negative_cases"])
        self.assertIn("missing_sc_rollback_reconstruction_or_completion", data["negative_cases"])
        windows = next(j for j in data["jobs"] if j["job"] == "p1-windows-gpu")
        self.assertIn("p1_nanite_steps_verified", windows["required_evidence"])
        self.assertIn("p1_sc_recoveries_verified", windows["required_evidence"])
        self.assertEqual(data["signoff"]["field"], "p1_signed_off")
        self.assertIn("p0_signed_off", data["signoff"]["must_not_affect"])
        matrix = build_expected_matrix(sha=self.SHA, baseline_phase="P1", run_id="run-001")
        self.assertEqual({j["job"]: j["required_evidence"] for j in data["jobs"]},
                         {j["job"]: j["required_evidence"] for j in matrix["jobs"]})

    def test_p1_software_pass_does_not_flip_p0_signed_off(self):
        matrix = build_expected_matrix(
            sha=self.SHA,
            run_id="run-001",
            macos_route_status="skipped_no_runner",
            windows_gpu_available=False,
            webgpu_browser_available=False,
            baseline_phase="both",
        )
        p0_receipts = [
            make_valid_receipt(
                job="prepare",
                os_name="linux",
                backend="none",
                adapter="none",
                adapter_kind="none",
                status="passed",
                metrics=[
                    build_metric(
                        metric="manifest_baseline_count",
                        unit="count",
                        source="p0_manifest.json",
                        sample_count=7,
                        statistic="count",
                        value=7.0,
                        status=MetricStatus.OK,
                    )
                ],
            ),
            make_valid_receipt(
                job="linux-vulkan",
                os_name="linux",
                backend="vulkan",
                adapter="llvmpipe",
                adapter_kind="software",
                status="passed",
                metrics=[
                    build_metric(
                        metric="cpp_unit_tests_passed",
                        unit="count",
                        source="linux_gxx_unit",
                        sample_count=5,
                        statistic="count",
                        value=5.0,
                        status=MetricStatus.OK,
                    ),
                    build_metric(
                        metric="lavapipe_offscreen_pixels_verified",
                        unit="count",
                        source="vulkan_lavapipe_offscreen_smoke",
                        sample_count=4096,
                        statistic="count",
                        value=4096.0,
                        status=MetricStatus.OK,
                    ),
                ],
            ),
        ]
        agg = aggregate_reports(matrix, p0_receipts + self._p1_software_receipts())
        self.assertTrue(agg["overall_passed"])
        self.assertTrue(agg["p1_overall_passed"])
        self.assertFalse(agg["p0_signed_off"])
        self.assertFalse(agg["p1_signed_off"])
        self.assertTrue(any(b.startswith("windows-gpu:") for b in agg["p0_signoff_blockers"]))
        self.assertTrue(any(b.startswith("p1-windows-gpu:") for b in agg["p1_signoff_blockers"]))
        md = render_markdown_summary(agg)
        self.assertIn("P1 Sign-Off", md)

    @staticmethod
    def _nanite_log():
        lines = ["71: [VulkanDevice] Picked physical device: NVIDIA GeForce GTX 1060 6GB",
                 "71: [VulkanDevice] Initialized with validation layers enabled.",
                 "71: [TestGPUCulling] visibility_buffer_ non-zero u32s: 392/4096"]
        for lazy, empty in ((0, 268435456), (1, 0)):
            for step, gen, digest, upload, visible, albedo in (
                    (0, 1, 123, 1, 392, 1), (1, 1, 123, 1, 392, 1), (2, 1, 456, 1, 0, 0),
                    (3, 1, 123, 1, 392, 1), (4, 2, 123, 5, 392, 1)):
                lines.append(f"71: [P1Nanite] lazy={lazy} empty_bytes={empty} step={step} generation={gen} "
                             f"page=1023 offset=268173312 bytes=192 source_digest=123 readback_digest={digest} "
                             f"upload={upload} draw={step + 1} visible={visible} albedo_equal={albedo} allocations={gen}")
        for step, line in enumerate(lines[-5:]):
            lines.append(line.replace("[P1Nanite]", "[P1NaniteSpan] pages=3 page_size=64")
                         .replace("page=1023 offset=268173312", "page=4 offset=256")
                         .replace(f"allocations={1 + (step == 4)}", f"allocations={6 if step == 4 else 3}"))
        lines.append("71: [P1PageDetach] generation=2 upload=5 draw=6 release=6 completed=6 pool_bytes=512 "
                     "retained_bytes=512 remaining=0 readback_digest=123 visible=392 albedo_equal=1")
        lines.append("71: [P1PageDrain] variants=3 draws=15 live=0 retiring=0 detach_draws=1")
        lines.append("1/1 Test #71: TestVulkanNaniteSmoke ............   Passed    1.18 sec")
        return "\n".join(lines)

    @staticmethod
    def _sc_log():
        return "\n".join((
            "72: [VulkanDevice] Debug messenger initialized.",
            "72: [VulkanDevice] Picked physical device: NVIDIA GeForce GTX 1060 6GB",
            "72: [VulkanDevice] Driver: driver_id=4 api_version=4220000 driver_version=123 vendor_id=4318 device_id=1",
            "72: [VulkanDevice] Initialized with validation layers enabled.",
            "72: [SC recovery] failAt=2 rollback=1 cleared=6 valid=128 rejected=128 completed=1 retiring=0",
            "72: [SC recovery] failAt=3 rollback=2 cleared=6 valid=128 rejected=128 completed=2 retiring=0",
            "72: [SC history] resolve=tile cold_mask=1 warm_mask=3 carry=1 invalid=2",
            "72: [SC history] resolve=direct cold_mask=1 warm_mask=3 carry=1 invalid=2",
            "72: [SC slots] rollback=2,3,5,6 legacy=2 slotted=6 submitted=4 completed=4 verified_pairs=6",
            "72: [WRC slots] frame=256 slot=2 before=0,1 completed=7,5 reset=0,1",
            "1/1 Test #72: TestVulkanSurfaceCacheOptionalAtlases ...   Passed    0.17 sec",
        ))

    def _windows(self, **overrides):
        args = dict(
            sha=self.SHA, run_id="run-001", ctest_rc=0, d3d12_rc=0, vulkan_rc=0,
            nanite_log=self._nanite_log(),
            sc_recovery_log=self._sc_log(), sc_recovery_exit_code=0,
            ctest_passed=["UnitP1OnDemandLifecycle", "UnitRHIResourceLedger",
                          "UnitD3D12DescriptorSlotPolicy", "UnitLumenPassLifetime", "UnitSurfaceCacheOptionalAtlases", "TestNaniteStreamingManager"],
            d3d12_data={"pass": True, "adapter": "NVIDIA GeForce GTX 1060 6GB",
                        "driver": "610", "adapter_kind": "hardware", "queue_frequency_hz": 1000,
                        "samples_ms": [0.13, 0.15], "sample_count": 2, "p95_ms": 0.15},
            vulkan_data={"pass": True, "adapter": "NVIDIA GeForce GTX 1060 6GB",
                         "adapter_kind": "hardware", "device_type": "discrete_gpu",
                         "driver_version": 123, "pixels_verified": 4096, "non_black_pixels": 4096},
        )
        args.update(overrides)
        return build_p1_windows_gpu_receipt(**args)

    def _browser_source(self, mutate=None):
        summary = _make_p1_browser_summary()
        if mutate:
            mutate(summary["runs"])
        with tempfile.TemporaryDirectory() as tmp:
            files, digest = {}, hashlib.sha256()
            for name in ("wasm.html", "TestDawnWASM.js", "TestDawnWASM.wasm"):
                payload = name.encode()
                (Path(tmp) / name).write_bytes(payload)
                digest.update(payload)
                files[name] = dict(bytes=len(payload), sha256=hashlib.sha256(payload).hexdigest())
            return build_webgpu_browser_receipt(
                summary=summary, wasm_manifest=dict(sha=self.SHA, files=files,
                                                    artifact_fingerprint="sha256:" + digest.hexdigest()[:16]),
                sha=self.SHA, run_id="run-001", os_name="windows", require_hardware=True, p1_deploy_dir=Path(tmp),
            )

    def _aggregate(self, *receipts):
        matrix = build_expected_matrix(sha=self.SHA, baseline_phase="P1", run_id="run-001")
        return aggregate_reports(matrix, self._p1_software_receipts() + list(receipts))

    def test_p1_hardware_smoke_is_not_native_candidate_signoff(self):
        web = retarget_webgpu_receipt_as_p1(self._browser_source(), sha=self.SHA, run_id="run-001")
        self.assertIn("PRIMAL_WEBGPU_P1_LIFECYCLE='1'", web["rerun_command"])
        self.assertIn("PRIMAL_WEBGPU_SPONZA_WORLD_GI='1'", web["rerun_command"])
        agg = self._aggregate(self._windows(), web)
        self.assertFalse(agg["overall_passed"])  # P0 excluded
        self.assertTrue(agg["p1_overall_passed"], agg["rows"])
        self.assertTrue(agg["p1_hardware_smoke_passed"])
        self.assertFalse(agg["p0_signed_off"])
        self.assertFalse(agg["p1_signed_off"])
        self.assertTrue(any("native" in reason for reason in agg["p1_signoff_blockers"]))
        self.assertFalse(self._aggregate(web)["p1_hardware_smoke_passed"])

    def test_p1_browser_requires_original_identity_and_six_distinct_runtime_reports(self):
        for key, wrong in [("sha", "0" * 40), ("run_id", "other"), ("os", "linux"),
                           ("diagnostic_config", True), ("adapter_kind", "software")]:
            source = self._browser_source()
            source["identity"][key] = wrong
            rec = retarget_webgpu_receipt_as_p1(source, sha=self.SHA, run_id="run-001")
            self.assertEqual(rec["status"], "failed", key)
            self.assertEqual(rec["identity"][key], wrong)
        for modify in (
            lambda rec: rec["mode_results"].pop("mode11_high"),
            lambda rec: rec["identity"].pop("verified_wasm_files"),
            lambda rec: rec["identity"]["verified_wasm_files"].pop("TestDawnWASM.wasm"),
            lambda rec: rec["identity"]["verified_wasm_files"]["wasm.html"].update(sha256="1" * 64),
            lambda rec: rec["identity"].pop("preflight_adapter"),
            lambda rec: rec["identity"]["verified_mode_configs"][0].pop("engine_adapter"),
            lambda rec: rec["identity"]["verified_mode_configs"][1]["engine_adapter"].update(isFallbackAdapter=True),
            lambda rec: rec["identity"]["verified_mode_configs"][-1]["engine_adapter"]["info"].update(device="other"),
            lambda rec: rec["mode_results"]["mode11_high"].update(status="unavailable"),
            lambda rec: rec["identity"]["verified_mode_configs"][-1].update(reported_tier="high"),
            lambda rec: rec["identity"]["verified_mode_configs"][-1].update(reported_spp=None),
            lambda rec: rec["identity"]["verified_mode_configs"][0].pop("mode_adapter"),
            lambda rec: rec["identity"]["verified_mode_configs"][0]["mode_adapter"].update(isFallbackAdapter=True),
            lambda rec: rec["identity"]["verified_mode_configs"][-1]["mode_adapter"].update(adapterName="other"),
            lambda rec: rec["identity"]["verified_mode_configs"][-1]["observation"].update(framesRendered=1),
            lambda rec: rec["identity"]["verified_mode_configs"][-1]["observation"].update(mode=12),
            lambda rec: rec["identity"]["verified_mode_configs"][-1]["observation"].update(deviceLost=True),
            lambda rec: rec["identity"]["verified_mode_configs"][0]["observation"].pop("onscreenR"),
            lambda rec: rec["identity"]["verified_mode_configs"][0]["observation"].update(sealedR=1),
            lambda rec: rec["identity"]["verified_mode_configs"][0].update(reported_spp=8),
            lambda rec: rec["identity"]["verified_mode_configs"][0].update(tier="balanced"),
        ):
            source = self._browser_source()
            modify(source)
            rec = retarget_webgpu_receipt_as_p1(source, sha=self.SHA, run_id="run-001")
            self.assertEqual(rec["status"], "failed")
        web = retarget_webgpu_receipt_as_p1(self._browser_source(), sha=self.SHA, run_id="run-001")
        web["identity"]["verified_mode_configs"][1].pop("engine_adapter")
        self.assertFalse(self._aggregate(self._windows(), web)["p1_overall_passed"])
        web = retarget_webgpu_receipt_as_p1(self._browser_source(), sha=self.SHA, run_id="run-001")
        del web["mode_results"]
        self.assertFalse(self._aggregate(self._windows(), web)["p1_overall_passed"])

    def test_p1_browser_requires_exact_completed_stripes_and_bounces(self):
        for tier in ("high", "balanced", "constrained"):
            key = f"mode11_{tier}"
            for field, high_count in (("bounceWorkgroupsCompleted", 27600), ("bounceTileRowsCompleted", 690), ("bounceBatchesCompleted", 360),
                                      ("bounceFramesCompleted", 30)):
                expected = high_count if tier == "high" else 0
                self.assertEqual(self._browser_source(
                    lambda runs: runs[key]["report"]["p1Queue"].pop(field))["status"], "failed")
                for value in (None, True, False, -1, 2 * high_count, expected - 1, expected + 1,
                              float(expected), str(expected), [expected, expected]):
                    source = self._browser_source()
                    queue = next(c["observation"]["p1Queue"] for c in source["identity"]["verified_mode_configs"]
                                 if c["run_key"] == key)
                    queue[field] = value
                    receipt = retarget_webgpu_receipt_as_p1(source, sha=self.SHA, run_id="run-001")
                    self.assertEqual(receipt["status"], "failed", (key, field, value))
        web = retarget_webgpu_receipt_as_p1(self._browser_source(), sha=self.SHA, run_id="run-001")
        high = next(c for c in web["identity"]["verified_mode_configs"] if c["run_key"] == "mode11_high")
        high["observation"]["p1Queue"]["bounceBatchesCompleted"] = 359
        self.assertFalse(self._aggregate(self._windows(), web)["p1_hardware_smoke_passed"])

    def test_p1_browser_rejects_duplicate_json_keys(self):
        for key in ("mode11_high", "p1Queue", "bounceTileRowsCompleted", "bounceBatchesCompleted", "bounceFramesCompleted"):
            with self.assertRaisesRegex(ValueError, "Duplicate"):
                load_p1_browser_json('{"report":{"%s":-1,"%s":0}}' % (key, key))

    def test_p1_browser_rechecks_mode11_final_queue(self):
        for tier in ("high", "balanced", "constrained"):
            for change in (
                lambda obs: obs.pop("p1Queue"),
                lambda obs: obs["config"].update(bounceSpacing=128),
                lambda obs: obs["p1Queue"].update(completedFrame=obs["framesRendered"] - 1),
                lambda obs: obs["p1Queue"].update(completedFrame=float(obs["framesRendered"])),
                lambda obs: obs["p1Queue"].update(bounceWarmup=tier != "high"),
                lambda obs: obs["p1Queue"].update(bounceWarmup=int(tier == "high")),
                lambda obs: obs.update(framesRendered=obs["framesRendered"] + 1),
                lambda obs: obs.update(validationErrorCount=1),
                lambda obs: obs.update(deviceLost=True),
                lambda obs: obs.update(internalHeight=720),
            ):
                source = self._browser_source()
                obs = next(c["observation"] for c in source["identity"]["verified_mode_configs"]
                           if c["run_key"] == f"mode11_{tier}")
                change(obs)
                rec = retarget_webgpu_receipt_as_p1(source, sha=self.SHA, run_id="run-001")
                self.assertEqual(rec["status"], "failed", (tier, change))

    def test_p1_browser_rechecks_dawn_session_without_trusting_chrome_pass_flag(self):
        for change in (
            lambda obs, rows: obs.pop("p1Lifecycle"),
            lambda obs, rows: obs.update(requestedTier="High"),
            lambda obs, rows: obs.update(worldGIEnabled=False),
            lambda obs, rows: obs.update(framesRendered=30),
            lambda obs, rows: obs.update(internalWidth=1280),
            lambda obs, rows: rows.pop(),
            lambda obs, rows: rows[3].update(frame=92),
            lambda obs, rows: rows[4].update(width=1280),
            lambda obs, rows: rows[12].update(canvasWidth=960),
            lambda obs, rows: rows[6].update(ddgi="30"),
            lambda obs, rows: rows[9].update(spgi="32"),
            lambda obs, rows: rows[7].update(slot=0),
            lambda obs, rows: rows[8].update(indirectActive=False),
            lambda obs, rows: rows[10]["indirect"].update(handle="0"),
            lambda obs, rows: rows[11]["noDirect"].update(logicalBytes=1),
            lambda obs, rows: rows[8]["indirect"].update(format="bgra8"),
            lambda obs, rows: [r["indirect"].update(handle=r["noDirect"]["handle"]) for r in rows],
        ):
            source = self._browser_source()
            obs = next(c["observation"] for c in source["identity"]["verified_mode_configs"]
                       if c["run_key"] == "mode11_balanced")
            change(obs, obs["p1Lifecycle"]["frames"])
            rec = retarget_webgpu_receipt_as_p1(source, sha=self.SHA, run_id="run-001")
            self.assertEqual(rec["status"], "failed", change)

    def test_p1_windows_smoke_requires_both_probes_and_complete_execution(self):
        probes = self._windows()["probes"]
        for overrides in (
            {"ctest_passed": ["UnitRHIResourceLedger"]}, {"ctest_rc": 1}, {"d3d12_rc": 1},
            {"ctest_passed": ["UnitP1OnDemandLifecycle", "UnitRHIResourceLedger"]},
            {"vulkan_rc": 1}, {"vulkan_data": None}, {"d3d12_data": None},
            {"vulkan_data": dict(probes["vulkan"], pixels_verified=4095)},
            {"vulkan_data": dict(probes["vulkan"], adapter_kind="unknown")},
            {"d3d12_data": dict(probes["d3d12"], samples_ms=[])},
            {"d3d12_data": dict(probes["d3d12"], p95_ms=1.0)},
        ):
            self.assertEqual(self._windows(**overrides)["status"], "failed", overrides)
        win = self._windows()
        win["probes"]["vulkan"]["pixels_verified"] = 1
        web = retarget_webgpu_receipt_as_p1(self._browser_source(), sha=self.SHA, run_id="run-001")
        self.assertFalse(self._aggregate(win, web)["p1_overall_passed"])

    def test_p1_windows_nanite_requires_all_complete_draw_and_readback_sequences(self):
        log = self._nanite_log()
        for change, replacement in (
            ("Passed", "Skipped"), ("validation layers enabled", "validation disabled"),
            ("NVIDIA GeForce GTX 1060 6GB", "llvmpipe"), ("392/4096", "3/4096"),
            ("[P1NaniteSpan]", "[omitted]"), ("pages=3", "pages=1"), ("allocations=6", "allocations=5"),
            ("draws=15", "draws=10"), ("live=0", "live=1"),
            ("[P1Nanite]", "[omitted]"), ("lazy=1", "lazy=0"), ("empty_bytes=0", "empty_bytes=1"),
            ("step=1", "step=0"), ("generation=2", "generation=1"), ("bytes=192", "bytes=0"),
            ("page=1023 offset=268173312", "page=1024 offset=268435456"),
            ("step=1 generation=1 page=1023 offset=268173312", "step=1 generation=1 page=0 offset=0"),
            ("source_digest=123", "source_digest=0"), ("readback_digest=123", "readback_digest=456"),
            ("readback_digest=456", "readback_digest=123"), ("visible=0", "visible=392"),
            ("draw=4 visible=392", "draw=4 visible=0"), ("albedo_equal=1", "albedo_equal=0"),
            ("upload=1 draw=2", "upload=2 draw=2"), ("upload=5", "upload=1"), ("draw=5", "draw=4"),
            ("allocations=2", "allocations=1"), ("draw=1", "draw=1 draw=1"), ("upload=5", "upload=?"),
        ):
            with self.subTest(change=change):
                self.assertIn(change, log)
                self.assertEqual(self._windows(nanite_log=log.replace(change, replacement, 1))["status"], "failed")
        for invalid in ("", log + "\n" + log, log + "\n[Vulkan validation] ERROR: failed",
                        log + "\nGPU fault", log + "\nVK_ERROR_DEVICE_LOST"):
            self.assertEqual(self._windows(nanite_log=invalid)["status"], "failed")
        win = self._windows()
        win["metrics"] = [m for m in win["metrics"] if m["metric"] != "p1_nanite_steps_verified"]
        web = retarget_webgpu_receipt_as_p1(self._browser_source(), sha=self.SHA, run_id="run-001")
        self.assertFalse(self._aggregate(win, web)["p1_hardware_smoke_passed"])

    def test_p1_windows_requires_two_sc_faults_and_complete_reconstruction(self):
        log = self._sc_log()
        win = self._windows()
        self.assertEqual(win["status"], "passed")
        self.assertEqual(win["probes"]["sc_recovery_log"], log)
        self.assertIn("TestVulkanSurfaceCacheOptionalAtlases", win["rerun_command"])
        metric = next(m for m in win["metrics"] if m["metric"] == "p1_sc_recoveries_verified")
        self.assertEqual((metric["value"], metric["sample_count"]), (2, 2))
        for old, new in (
            ("Passed", "Skipped"), ("#72:", "#73:"), ("72: [SC recovery]", "73: [SC recovery]"),
            ("validation layers enabled", "validation disabled"), ("driver_version=123", "driver_version=124"),
            ("NVIDIA GeForce GTX 1060 6GB", "other hardware"), ("failAt=2", "failAt=1"),
            ("failAt=3", "failAt=2"), ("rollback=2", "rollback=1"), ("cleared=6", "cleared=5"),
            ("valid=128", "valid=0"), ("rejected=128", "rejected=127"), ("completed=1", "completed=0"),
            ("completed=2", "completed=1"), ("retiring=0", "retiring=1"), ("valid=128", "valid=128 valid=128"),
        ):
            with self.subTest(change=old):
                self.assertIn(old, log)
                self.assertEqual(self._windows(sc_recovery_log=log.replace(old, new, 1))["status"], "failed")
        lines = log.splitlines()
        for invalid in ("", self._nanite_log(), log + "\n" + log,
                        "\n".join(lines[:4] + lines[4:6][::-1] + lines[6:]),
                        *("\n".join(lines[:i] + lines[i+1:]) for i in range(len(lines))),
                        *(log + "\n" + s for s in ("[Vulkan validation] WARN: issue", "[Vulkan validation] ERROR: issue",
                                                   "debug messenger setup failed", "GPU fault", "VK_ERROR_DEVICE_LOST",
                                                   "VUID-1234", "Double-free", lines[0], lines[4]))):
            self.assertEqual(self._windows(sc_recovery_log=invalid)["status"], "failed", invalid)
        for code in (1, None, False):
            self.assertEqual(self._windows(sc_recovery_exit_code=code)["status"], "failed")

    def test_p1_windows_requires_both_resolve_histories_before_success(self):
        log = self._sc_log()
        *head, tile, direct, light, probe, passed = log.splitlines()
        for tail in ([passed], [direct, tile, light, probe, passed], [tile, passed, direct, light, probe],
                     [tile, tile, direct, light, probe, passed], [tile.replace("72:", "73:"), direct, light, probe, passed],
                     [tile, direct, probe, light, passed], [tile, direct, light, passed, probe],
                     [tile, direct, light, probe.replace("72:", "73:"), passed]):
            with self.subTest(tail=tail):
                self.assertEqual(self._windows(sc_recovery_log="\n".join(head + tail))["status"], "failed")
        for field in ("cold_mask=1", "warm_mask=3", "carry=1", "invalid=2", "verified_pairs=6",
                      "frame=256", "slot=2", "before=0,1", "completed=7,5", "reset=0,1"):
            with self.subTest(field=field):
                self.assertEqual(self._windows(sc_recovery_log=log.replace(field, field[:-1] + "0"))["status"], "failed")

    def test_p1_windows_replays_sc_raw_evidence_at_aggregation(self):
        web = retarget_webgpu_receipt_as_p1(self._browser_source(), sha=self.SHA, run_id="run-001")
        for mutation in ("missing", "source", "count", "fingerprint", "recomputed"):
            win = self._windows()
            metric = next(m for m in win["metrics"] if m["metric"] == "p1_sc_recoveries_verified")
            if mutation == "missing":
                win["metrics"].remove(metric)
            elif mutation == "source":
                metric["source"] = "UnitSurfaceCacheOptionalAtlases"
            elif mutation == "count":
                metric["value"] = 1
            elif mutation == "fingerprint":
                win["probes"]["sc_recovery_log"] += "\n"
            else:
                win["probes"]["sc_recovery_log"] = self._sc_log().replace("completed=2", "completed=1")
                raw = json.dumps(win["probes"], sort_keys=True, separators=(",", ":")).encode()
                win["identity"]["artifact_fingerprint"] = "sha256:" + hashlib.sha256(raw).hexdigest()
            self.assertFalse(self._aggregate(win, web)["p1_hardware_smoke_passed"], mutation)

    def test_p1_windows_cli_reports_skipped_ctest_and_accepts_utf8_bom(self):
        probes = self._windows()["probes"]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td)
            for name in ("d3d12", "vulkan"):
                (path / name).write_text(json.dumps(probes[name]), encoding="utf-8-sig")
            for status, log, sc, code, rc in (
                ("run", self._nanite_log(), self._sc_log(), 0, 0),
                ("notrun", self._nanite_log(), self._sc_log(), 0, 1),
                ("run", "", self._sc_log(), 0, 1),
                ("run", self._nanite_log(), "", 0, 1),
                ("run", self._nanite_log(), self._sc_log(), 1, 1),
            ):
                (path / "nanite.log").write_text(log, encoding="utf-8-sig")
                (path / "sc.log").write_text(sc, encoding="utf-8-sig")
                (path / "ctest.xml").write_text(
                    '<testsuite><testcase name="UnitRHIResourceLedger" status="run"/>'
                    '<testcase name="UnitSurfaceCacheOptionalAtlases" status="run"/>'
                    '<testcase name="UnitD3D12DescriptorSlotPolicy" status="run"/>'
                    '<testcase name="UnitLumenPassLifetime" status="run"/>'
                    '<testcase name="TestNaniteStreamingManager" status="run"/>'
                    f'<testcase name="UnitP1OnDemandLifecycle" status="{status}"/></testsuite>',
                    encoding="utf-8",
                )
                self.assertEqual(p1_receipt_main([
                    "windows-gpu", "--sha", self.SHA, "--run-id", "run-001",
                    "--ctest-junit", str(path / "ctest.xml"), "--ctest-exit-code", "0",
                    "--nanite-log", str(path / "nanite.log"),
                    "--sc-recovery-log", str(path / "sc.log"), "--sc-recovery-exit-code", str(code),
                    "--d3d12-json", str(path / "d3d12"), "--d3d12-exit-code", "0",
                    "--vulkan-json", str(path / "vulkan"), "--vulkan-exit-code", "0",
                    "--out", str(path / "output.json"),
                ]), rc)
                self.assertEqual(json.loads((path / "output.json").read_text())["status"],
                                 "passed" if rc == 0 else "failed")

    def test_p1_negative_sha_mismatch_and_request_without_draw(self):
        matrix = build_expected_matrix(
            sha=self.SHA,
            run_id="run-001",
            macos_route_status="skipped_no_runner",
            windows_gpu_available=False,
            webgpu_browser_available=False,
            baseline_phase="P1",
        )
        bad_sha = make_valid_receipt(
            job="p1-linux-vulkan",
            os_name="linux",
            backend="vulkan",
            adapter="llvmpipe",
            adapter_kind="software",
            status="passed",
            metrics=[
                build_metric(
                    metric="p1_lifecycle_unit_passed",
                    unit="count",
                    source="UnitP1OnDemandLifecycle",
                    sample_count=1,
                    statistic="count",
                    value=1.0,
                    status=MetricStatus.OK,
                ),
                build_metric(
                    metric="lavapipe_offscreen_pixels_verified",
                    unit="count",
                    source="vulkan_lavapipe_offscreen_smoke",
                    sample_count=4096,
                    statistic="count",
                    value=4096.0,
                    status=MetricStatus.OK,
                ),
            ],
        )
        bad_sha["identity"]["sha"] = "deadbeef" * 5
        prepare = self._p1_software_receipts()[0]
        agg = aggregate_reports(matrix, [prepare, bad_sha])
        self.assertFalse(agg["p1_overall_passed"])
        row = next(r for r in agg["rows"] if r["job"] == "p1-linux-vulkan")
        self.assertEqual(row["aggregate_status"], "failed")
        self.assertIn("sha mismatch", row["reason"])

        req_only = make_valid_receipt(
            job="p1-linux-vulkan",
            os_name="linux",
            backend="vulkan",
            adapter="llvmpipe",
            adapter_kind="software",
            status="passed",
            metrics=[
                build_metric(
                    metric="p1_lifecycle_unit_passed",
                    unit="count",
                    source="UnitP1OnDemandLifecycle",
                    sample_count=1,
                    statistic="count",
                    value=1.0,
                    status=MetricStatus.OK,
                ),
                build_metric(
                    metric="lavapipe_offscreen_pixels_verified",
                    unit="count",
                    source="vulkan_lavapipe_offscreen_smoke",
                    sample_count=4096,
                    statistic="count",
                    value=4096.0,
                    status=MetricStatus.OK,
                ),
            ],
        )
        req_only["identity"]["request_without_draw"] = True
        agg2 = aggregate_reports(matrix, [prepare, req_only])
        row2 = next(r for r in agg2["rows"] if r["job"] == "p1-linux-vulkan")
        self.assertEqual(row2["aggregate_status"], "failed")
        self.assertIn("request without draw", row2["reason"])

    def test_p1_hardware_software_fallback_blocks_signoff(self):
        win = self._windows()
        win["identity"]["adapter"] = "Microsoft Basic Render Driver"
        agg = self._aggregate(win)
        self.assertFalse(agg["p1_signed_off"])
        win_row = next(r for r in agg["rows"] if r["job"] == "p1-windows-gpu")
        self.assertEqual(win_row["aggregate_status"], "adapter_mismatch")

    def test_p1_rejects_unqualified_model_receipts(self):
        matrix = build_expected_matrix(sha=self.SHA, run_id="run-001", baseline_phase="P1",
                                       windows_gpu_available=False, webgpu_browser_available=False)
        for change in (
            lambda r: r.update(status="skipped"),
            lambda r: r["identity"].update(phase="P0"),
            lambda r: r["identity"].update(run_id="other"),
            lambda r: r["identity"].update(artifact_fingerprint="sha256:p1-linux-vulkan"),
            lambda r: r["metrics"][0].update(sample_count=0),
            lambda r: r["metrics"][0].update(value=True),
            lambda r: r["metrics"][0].update(value=float("inf")),
            lambda r: r["metrics"][0].update(value="1"),
            lambda r: r["metrics"][1].update(value=1),
            lambda r: r["metrics"].append(dict(r["metrics"][0], metric="p1_page_requests")),
        ):
            receipts = self._p1_software_receipts()
            change(receipts[-1])
            self.assertFalse(aggregate_reports(matrix, receipts)["p1_overall_passed"])
        receipts = self._p1_software_receipts()
        self.assertFalse(aggregate_reports(matrix, receipts + receipts)["p1_overall_passed"])

    def test_p1_local_coverage_rejects_missing_model_case_or_failed_process(self):
        good = {"returncode": 0, "stdout": "\n".join(
            f"[PASS] {case}" for cases in run_p1_local._CASES.values() for case in cases)}
        self.assertTrue(all(r["status"] == "covered_model"
                            for r in run_p1_local.model_coverage([good, good]).values()))
        for bad in (dict(good, returncode=1), dict(good, stdout="")):
            self.assertTrue(all(r["status"] == "failed"
                                for r in run_p1_local.model_coverage([good, bad]).values()))


class TestP1NativeCollector(unittest.TestCase):
    @staticmethod
    def _snapshots(sc=False, nanite=False):
        def snapshot(event, ticket, completed):
            row = dict(phase="P1", frame=ticket, event=event, ticket=ticket, completed_ticket=completed,
                       sc_requested=sc, sc_effective=sc, nanite_requested=nanite, nanite_effective=nanite)
            for name, lazy, capacity in [("sc", sc, 1024), ("nanite", nanite, 4096)]:
                live = not lazy and event != "drained"
                row[name] = dict(live_handles=int(live), live_bytes=capacity if live else 0,
                                 retiring_handles=0, retiring_bytes=0, create_failures=0,
                                 peak_in_flight_bytes=0 if lazy else capacity)
            return row
        return [snapshot("initialized", 0, 0), snapshot("submitted", 1, 0),
                snapshot("submitted", 2, 0), snapshot("completed", 2, 2), snapshot("drained", 2, 2)]

    @staticmethod
    def _write(path, rows):
        path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")

    def test_native_trace_rejects_malformed_switches_completion_or_drain(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace.jsonl"
            for mutate in (
                lambda rows: rows.pop(0),
                lambda rows: rows.pop(-1),
                lambda rows: rows.pop(-2),
                lambda rows: rows[1].update(sc_effective=True),
                lambda rows: rows[1].update(nanite_requested=0),
                lambda rows: rows[1].update(phase="P0"),
                lambda rows: rows[1].update(ticket=2),
                lambda rows: rows[2].update(frame=3),
                lambda rows: rows[2].update(completed_ticket=3),
                lambda rows: rows[3].update(completed_ticket=0),
                lambda rows: rows[3].update(completed_ticket=1),
                lambda rows: rows[3].update(ticket=1),
                lambda rows: rows[-1].update(completed_ticket=1),
                lambda rows: rows[-1]["sc"].update(retiring_handles=1),
                lambda rows: rows[-1]["nanite"].update(live_bytes=1),
                lambda rows: rows[2]["sc"].update(create_failures=1),
                lambda rows: rows[0]["sc"].update(live_bytes=-1),
                lambda rows: rows[0]["nanite"].pop("live_bytes"),
                lambda rows: rows[2]["sc"].update(peak_in_flight_bytes=1),
            ):
                rows = self._snapshots()
                mutate(rows)
                self._write(path, rows)
                with self.assertRaises(ValueError):
                    run_p1_native.read_trace(path, "A", 2)
            rows = self._snapshots(True, True)
            rows.insert(1, {"event": "extra"})
            self._write(path, rows)
            self.assertEqual(run_p1_native.read_trace(path, "both", 2)["last_ticket"], 2)
            with self.assertRaises(ValueError):
                run_p1_native.read_trace(path, "both", 3)

    def test_native_page_requests_alone_are_not_submitted_page_draws(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace.jsonl"
            rows = self._snapshots()
            rows[2].update(page_requests=2, page_allocations=1, page_draws=0, page_fallbacks=1, pool_generation=1)
            self._write(path, rows)
            with self.assertRaisesRegex(ValueError, "submitted draw"):
                run_p1_native.read_trace(path, "A", 2, page_draw=True)
            rows[2]["page_draws"] = 1
            self._write(path, rows)
            observed = run_p1_native.read_trace(path, "A", 2, page_draw=True)
            self.assertEqual(observed["nanite_pages"]["page_draws"], 1)
            self.assertEqual(observed["page_payload_readback"], "unmeasured")

    def test_native_v5_preserves_frozen_inputs_and_separates_sc_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shader = root / "Engine/Graphics/Vulkan/shaders/test.spv"
            shader.parent.mkdir(parents=True)
            cache = root / "Sponza_global_sdf.v3.cache"
            for path in (root / "host", root / "Sponza.model", shader, cache):
                path.write_bytes(b"fixture")
            original_digest = run_p1_native.digest

            def fixture_digest(path):
                if path.name == "Sponza.model":
                    return "b0c1f2d5e583508aab922c6e4c2c38cf2a564f952709f45827ac10d4c4757390"
                return original_digest(path)

            def fake_host(command, *, env, stdout, **kwargs):
                self.assertEqual(env["PRIMAL_VK_WORLD_BOUNCE_SAMPLES"], "256")
                self.assertEqual(env["PRIMAL_VK_WORLD_BOUNCE_SPACING"], "64")
                self.assertEqual(env["PRIMAL_GI_FIXED_SCALE"], "0.25")
                self.assertEqual(env["PRIMAL_SC_BUDGET"], "8")
                self.assertEqual(env["SPONZA_TIMING_ONLY"], "1")
                self.assertNotIn("SDF_REBAKE_V6", env)
                isolated = Path(env["PRIMAL_SDF_CACHE_PATH"])
                self.assertFalse(isolated.samefile(cache))
                self.assertEqual(isolated.read_bytes(), cache.read_bytes())
                stdout.write("[Part30.4] Loaded 3 meshes from Sponza.model\n[Part30.4] Scene proxies: 3\n"
                             "[WorldGI.NativeExtent] image=1920x1080 desc=1920x1080\n[Pipeline] render=1920x1080\n"
                             "[WorldBounceReference] grid=30x17 cosine_samples=256 material=owner_card\n"
                             "[Part37] IBL wired to pipeline\n" f"[WorldLightFixture] loaded lights=1 file={env['PRIMAL_TEST_LIGHT_FILE']}\n"
                             f"[OfflineSDFMerger] Loaded cache: {isolated} (108 MB)\n")
                requested = env["PRIMAL_P1_SC"] == "1"
                rows = self._snapshots(False, env["PRIMAL_P1_NANITE"] == "1")
                if requested:
                    stdout.write("[P1] sc_on_demand requested=1 effective=0 atlas_ledger_live=6 owner_live_handles=6\n")
                for row in rows:
                    row["sc_requested"] = requested
                    if row["event"] != "drained":
                        row["sc"]["live_handles"] = 6
                self._write(Path(env["PRIMAL_P1_TRACE"]), rows)
                return run_p1_native.subprocess.CompletedProcess(command, 0)

            args = ["--binary", str(root / "host"), "--backend", "vulkan", "--v5", "--frames", "2",
                    "--out", str(root / "result"), "--asset-dir", str(root), "--shader-root", str(root)]
            with patch.object(run_p1_native, "git", side_effect=["a" * 40, ""]), \
                 patch.object(run_p1_native, "digest", side_effect=fixture_digest), \
                 patch.dict(os.environ, {"SDF_REBAKE_V6": "1", "PRIMAL_SC_BUDGET": "999"}), \
                 patch.object(run_p1_native.subprocess, "run", side_effect=fake_host), redirect_stdout(io.StringIO()):
                self.assertEqual(run_p1_native.main(args), 0)
            report = json.loads((root / "result/report.json").read_text())
            self.assertEqual(report["status"], "fallback_observed")
            self.assertEqual(report["runs"]["SC"]["status"], "fallback_observed")
            self.assertEqual(report["runs"]["both"]["status"], "fallback_observed")
            self.assertEqual(set(report["candidate_minus_A_observed_max"]), {"Nanite"})
            self.assertIn("--v5", report["rerun_command"])
            self.assertEqual(report["sdf_sha256"], original_digest(cache))
            self.assertFalse((root / "result/v5-sdf.cache").exists())
            self.assertFalse(report["p1_signed_off"])

    def test_native_rejects_missing_scene_switches_or_wrong_v5_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "trace.jsonl"
            for rows in (self._snapshots(), self._snapshots(True), self._snapshots(True, True)):
                for row in rows:
                    row["sc_effective"] = False
                self._write(path, rows)
                with self.assertRaises(ValueError):
                    run_p1_native.read_trace(path, "SC", 2)
        settings = {"PRIMAL_TEST_LIGHT_FILE": "sun", "PRIMAL_SDF_CACHE_PATH": "cache"}
        metal = ("[TestModularPipeline] Vulkan-reference sunset IBL wired\n"
                 "[TestModularPipeline] Loaded 1 lights from sun\n[OfflineSDFMerger] Loaded cache: cache\n"
                 "[WorldBounceReference] grid=20x12 cosine_samples=256 material=owner_card\n"
                 "[Pipeline] render=1280x720\n")
        self.assertEqual(run_p1_native.v5_observation(metal, "metal", settings)["bounce_grid"], "20x12")
        for marker in ("1 lights", "Loaded cache:", "20x12", "256", "1280x720", "sunset IBL wired"):
            with self.assertRaises(ValueError):
                run_p1_native.v5_observation(metal.replace(marker, "missing"), "metal", settings)

    def test_native_requires_nonempty_scene_backend_and_clean_log(self):
        log = "[TestModularPipeline] Loaded 2 meshes\n[TestModularPipeline] Added 3 proxies\n"
        self.assertEqual(run_p1_native.scene_observation(log, "metal")["proxies"], 3)
        for text, backend in [(log, "vulkan"), ("", "metal"), (log + "GPU fault", "metal"),
                              (log + "[Vulkan validation] ERROR: bad barrier", "metal"),
                              (log.replace("3 proxies", "0 proxies"), "metal")]:
            with self.assertRaises(ValueError):
                run_p1_native.scene_observation(text, backend)

    def test_native_all_uses_separate_processes_and_reports_logical_deltas_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shader = root / "Engine/Graphics/Vulkan/shaders/test.spv"
            shader.parent.mkdir(parents=True)
            for path in (root / "host", root / "Sponza.model", shader):
                path.write_bytes(b"test fixture")
            def fake_host(command, *, env, stdout, **kwargs):
                self.assertEqual(env["SPONZA_MAX_FRAMES"], "2")
                self.assertEqual(env["RHI_TEST_PLATFORM"], "vulkan")
                self.assertNotIn("GI_ALL_OFF", env)
                stdout.write("[Part30.4] Loaded 3 meshes from Sponza.model\n[Part30.4] Scene proxies: 3\n")
                self._write(Path(env["PRIMAL_P1_TRACE"]), self._snapshots(
                    env["PRIMAL_P1_SC"] == "1", env["PRIMAL_P1_NANITE"] == "1"))
                return run_p1_native.subprocess.CompletedProcess(command, 0)
            args = ["--binary", str(root / "host"), "--backend", "vulkan",
                    "--out", str(root / "result"), "--frames", "2", "--case", "all",
                    "--asset-dir", str(root), "--shader-root", str(root)]
            with patch.object(run_p1_native, "git", side_effect=["a" * 40, " M file"]), \
                 patch.dict(os.environ, {"GI_ALL_OFF": "1"}), \
                 patch.object(run_p1_native.subprocess, "run", side_effect=fake_host) as run, \
                 redirect_stdout(io.StringIO()):
                self.assertEqual(run_p1_native.main(args), 0)
                self.assertEqual(run.call_count, 4)
            report = json.loads((root / "result/report.json").read_text())
            self.assertEqual(report["status"], "observed")
            self.assertFalse(report["p1_signed_off"])
            self.assertTrue(report["worktree_dirty"])
            self.assertEqual(report["performance"], "unmeasured")
            self.assertEqual(report["candidate_minus_A_observed_max"]["Nanite"]["nanite"]["live_bytes"], -4096)
            self.assertEqual(report["candidate_minus_A_observed_max"]["SC"]["nanite"]["live_bytes"], 0)
            self.assertEqual(len({r["trace"] for r in report["runs"].values()}), 4)
            report["runs"]["both"]["scene"]["meshes"] = 2
            with self.assertRaises(ValueError):
                run_p1_native.compare_to_baseline(report["runs"])


if __name__ == "__main__":
    unittest.main()
