#!/usr/bin/env python3
"""Unit and fault-injection tests for P0 RenderBaseline schema, parser, fixtures, and aggregator."""

import json
import os
import tempfile
import unittest
from pathlib import Path

from Tools.RenderBaseline.aggregate import aggregate_reports, render_markdown_summary
from Tools.RenderBaseline.expected_matrix import build_expected_matrix, classify_macos_runner_inventory
from Tools.RenderBaseline.parser import (
    compute_frame_stats,
    parse_and_validate_receipt,
    validate_manifest,
)
from Tools.RenderBaseline.schema import (
    SCHEMA_VERSION,
    MetricStatus,
    build_metric,
    validate_identity,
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
        "receipt_type": "run",
        "job": job,
        "status": status,
        "identity": {
            "phase": "P0",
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
            "input_fingerprint": "sha256:input123",
            "artifact_fingerprint": "sha256:artifact123",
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
                    job="webgpu-browser", os_name="linux", backend="webgpu", adapter="llvmpipe", adapter_kind="software", status="passed",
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
                job="webgpu-browser", os_name="linux", backend="webgpu", adapter="chrome", adapter_kind="software", status="passed",
                metrics=[build_metric(metric="browser_gpu_ms", unit="ms", source="verify_webgpu_browser.mjs", sample_count=0, statistic="p95", value=None, status=MetricStatus.UNSUPPORTED, reason="no wasm")],
            ),
        ]
        result = aggregate_reports(matrix, receipts)
        self.assertFalse(result["overall_passed"])
        statuses = {row["job"]: row["aggregate_status"] for row in result["rows"]}
        self.assertEqual(statuses["linux-vulkan"], "missing_real_evidence")
        self.assertEqual(statuses["webgpu-browser"], "missing_real_evidence")


if __name__ == "__main__":
    unittest.main()
