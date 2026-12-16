"""CPU-only tests for Windows P2 receipt builder."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from Tools.RenderBaseline import p2_windows_receipt as win


class TestP2WindowsReceipt(unittest.TestCase):
    def test_parse_adapter(self):
        text = "[VulkanDevice] Picked physical device: NVIDIA GeForce GTX 1060\nDriver: driver_id=4\n"
        info = win.parse_adapter(text)
        self.assertIn("1060", info["adapter"])

    def test_receipt_clears_windows_pending_on_success(self):
        from unittest import mock
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ctest-summary.json").write_text(json.dumps({
                "tests": {n: True for n in win._REQUIRED_TESTS}
            }), encoding="utf-8")
            for n in win._REQUIRED_TESTS:
                (root / f"{n}.log").write_text(
                    f"{n} Passed\n"
                    f"[VulkanStagingAllocator] staging_total_bytes={32 * 1024 * 1024} "
                    f"staging_high_water_bytes={4 * 1024 * 1024}\n",
                    encoding="utf-8",
                )
            probe = root / "probe.txt"
            probe.write_text(
                "[VulkanDevice] Picked physical device: NVIDIA GeForce GTX 1060 6GB\n"
                "Driver: NVIDIA\n",
                encoding="utf-8",
            )
            # Simulate executing directly on Windows OS (reproduces Blocker #2).
            with mock.patch("Tools.RenderBaseline.run_p2_matrix.platform.system", return_value="Windows"):
                receipt = win.build_receipt(sha="a" * 40, results_dir=root, probe_path=probe)
            self.assertEqual(receipt["status"], "passed")
            self.assertNotIn("pending_windows_gtx1060", receipt["pending"])
            self.assertIn("pending_non_coherent", receipt["pending"])
            self.assertIn("pending_release_timing_samples", receipt["pending"])
            self.assertFalse(receipt["matrix"]["non_coherent_evidence"])
            by_name = {m["metric"]: m for m in receipt["metrics"]}
            # Must NOT falsely report OK when non_coherent_evidence is False or Release timing is absent.
            self.assertNotEqual(by_name["p2_non_coherent_status"]["status"], "ok")
            self.assertEqual(by_name["p2_non_coherent_status"]["value"], 0.0)
            self.assertNotEqual(by_name["p2_release_timing_or_skip_reason"]["status"], "ok")
            self.assertIsNone(by_name["p2_release_timing_or_skip_reason"]["value"])
            self.assertEqual(by_name["p2_staging_budget_ok"]["status"], "ok")
            self.assertTrue(all(not r["measured"] for r in receipt["matrix"]["reports"]))

    def test_receipt_fails_when_6gb_staging_exceeds_32mib_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ctest-summary.json").write_text(json.dumps({
                "tests": {n: True for n in win._REQUIRED_TESTS}
            }), encoding="utf-8")
            for n in win._REQUIRED_TESTS:
                (root / f"{n}.log").write_text(
                    f"{n} Passed\n"
                    f"[VulkanStagingAllocator] staging_total_bytes={64 * 1024 * 1024}\n",
                    encoding="utf-8",
                )
            probe = root / "probe.txt"
            probe.write_text(
                "[VulkanDevice] Picked physical device: NVIDIA GeForce GTX 1060 6GB\n"
                "Driver: NVIDIA\n",
                encoding="utf-8",
            )
            receipt = win.build_receipt(sha="a" * 40, results_dir=root, probe_path=probe)
            self.assertEqual(receipt["status"], "failed")
            self.assertTrue(receipt["budget_exceeded"])

    def test_receipt_accepts_verified_non_coherent_probe(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ctest-summary.json").write_text(json.dumps({
                "tests": {n: True for n in win._REQUIRED_TESTS}
            }), encoding="utf-8")
            for n in win._REQUIRED_TESTS:
                (root / f"{n}.log").write_text(
                    f"{n} Passed\n"
                    f"[P2NonCoherent] status=verified non_coherent_heap_count=1 memory_property_flags=0x2\n",
                    encoding="utf-8",
                )
            probe = root / "probe.txt"
            probe.write_text(
                "[VulkanDevice] Picked physical device: NVIDIA GeForce GTX 1060 6GB\n"
                "Driver: NVIDIA\n",
                encoding="utf-8",
            )
            receipt = win.build_receipt(sha="a" * 40, results_dir=root, probe_path=probe)
            self.assertTrue(receipt["matrix"]["non_coherent_evidence"])
            self.assertNotIn("pending_non_coherent", receipt["pending"])
            by_name = {m["metric"]: m for m in receipt["metrics"]}
            self.assertEqual(by_name["p2_non_coherent_status"]["status"], "ok")
            self.assertEqual(by_name["p2_non_coherent_status"]["value"], 1.0)

    def test_receipt_fails_when_physical_peak_exceeds_32mib_despite_32mib_ring(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ctest-summary.json").write_text(json.dumps({
                "tests": {n: True for n in win._REQUIRED_TESTS}
            }), encoding="utf-8")
            for n in win._REQUIRED_TESTS:
                (root / f"{n}.log").write_text(
                    f"{n} Passed\n"
                    f"[VulkanStagingAllocator] staging_total_bytes={32 * 1024 * 1024} "
                    f"staging_physical_peak_bytes={38 * 1024 * 1024}\n",
                    encoding="utf-8",
                )
            probe = root / "probe.txt"
            probe.write_text(
                "[VulkanDevice] Picked physical device: NVIDIA GeForce GTX 1060 6GB\nDriver: NVIDIA\n",
                encoding="utf-8",
            )
            receipt = win.build_receipt(sha="a" * 40, results_dir=root, probe_path=probe)
            self.assertEqual(receipt["status"], "failed")
            self.assertTrue(receipt["budget_exceeded"])

    def test_receipt_fails_on_non_coherent_allocation_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ctest-summary.json").write_text(json.dumps({
                "tests": {n: True for n in win._REQUIRED_TESTS}
            }), encoding="utf-8")
            for n in win._REQUIRED_TESTS:
                (root / f"{n}.log").write_text(
                    f"{n} Passed\n"
                    f"[P2NonCoherent] status=allocation_failed non_coherent_heap_count=1 memory_property_flags=0x0\n",
                    encoding="utf-8",
                )
            probe = root / "probe.txt"
            probe.write_text(
                "[VulkanDevice] Picked physical device: NVIDIA GeForce GTX 1060 6GB\nDriver: NVIDIA\n",
                encoding="utf-8",
            )
            receipt = win.build_receipt(sha="a" * 40, results_dir=root, probe_path=probe)
            self.assertEqual(receipt["status"], "failed")
            by_name = {m["metric"]: m for m in receipt["metrics"]}
            self.assertEqual(by_name["p2_non_coherent_status"]["status"], "invalid_sample")

    def test_receipt_fails_on_missing_test(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ctest-summary.json").write_text(json.dumps({
                "tests": {n: (n != "TestVulkanP2DynamicUbo") for n in win._REQUIRED_TESTS}
            }), encoding="utf-8")
            receipt = win.build_receipt(sha="a" * 40, results_dir=root, probe_path=None)
            self.assertEqual(receipt["status"], "failed")
            self.assertIn("TestVulkanP2DynamicUbo", receipt["failed_tests"])

    def test_timing_matrix_clears_pending_release_and_enforces_32mib_peak(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            probe = root / "probe.txt"
            probe.write_text(
                "[VulkanDevice] Picked physical device: NVIDIA GeForce GTX 1060 6GB\n"
                "[VulkanDevice] Driver: 591.74\n"
                "[VulkanStagingAllocator] pool_count=4 pool_size_bytes=8388608 "
                "staging_total_bytes=33554432 staging_high_water_bytes=65536 "
                "staging_physical_peak_bytes=33554432\n"
                "[P2NonCoherent] status=unavailable non_coherent_heap_count=0 memory_property_flags=0x0\n",
                encoding="utf-8",
            )
            (root / "ctest-summary.json").write_text(
                json.dumps({"tests": {n: True for n in win._REQUIRED_TESTS}}),
                encoding="utf-8",
            )
            sha = "a" * 40
            def mk_cfg(g: int, u: int):
                return {
                    "run": {"sha": sha, "dirty": False, "g_requested": g, "g_effective": g,
                            "u_requested": u, "u_effective": u, "validation_enabled": False,
                            "sync_validation_enabled": False, "build_type": "Release"},
                    "budget": {"staging_mib": 32, "staging_allocated_bytes": 33554432,
                               "staging_physical_peak_bytes": 33554432},
                    "request_batch": [{"request_id": 1, "batch_id": 1, "page_id": 1, "page_generation": 1,
                                       "submission_ticket": 10, "first_consumer": "RenderMesh::Draw",
                                       "payload_bytes": 96, "padding_bytes": 0, "flush_range_bytes": 96,
                                       "allocation_kind": "geometry_stream_page", "memory_property_flags": 6,
                                       "fallback": False, "queue_submit_ns": None, "wait_ns": None}],
                    "completion": [{"last_use_ticket": 10, "completion_signal": 10, "syncval_hazard_count": None,
                                    "readback_digest": None, "guard_ok": None, "mismatch_offset": None,
                                    "first_correct_frame": 165, "stale_generation_residual": 0,
                                    "deferred_retire_count": 0, "page_id": 1, "first_consumer_verified": True}],
                    "summary": {"sample_count": 1200, "window_p95_ms": 24.5, "window_p99_ms": 26.0,
                                "worst_frame_ms": 30.0, "cpu_p95_ms": 3.2, "gpu_p95_ms": 22.1,
                                "geometry_queue_wait_ns": 0 if g else 40000000, "long_tail_gt_900_count": 0},
                }
            tm = {
                "sha": sha,
                "total_runs": 14,
                "all_verdicts_passed": True,
                "all_validation_off": True,
                "max_physical_staging_peak_bytes": 33554432,
                "aa_calibration": {"gpu_p95_swing_ms": 0.4},
                "comparisons": {
                    cfg: {"gpu_p95_diversion": {"p2_introduces_regression": False, "status": "passed"}}
                    for cfg in ("G", "U", "G+U")
                },
                "config_measurements": {
                    "A": mk_cfg(0, 0), "G": mk_cfg(1, 0), "U": mk_cfg(0, 1), "G+U": mk_cfg(1, 1),
                },
            }
            receipt = win.build_receipt(
                sha=sha, results_dir=root, probe_path=probe, timing_matrix=tm
            )
            self.assertEqual(receipt["status"], "passed")
            self.assertNotIn("pending_release_timing_samples", receipt["pending"])
            self.assertIn("pending_non_coherent", receipt["pending"])
            self.assertFalse(receipt["budget_exceeded"])

            # Exceeding 32 MiB during Sponza matrix must fail the Windows receipt.
            tm_over = dict(tm, max_physical_staging_peak_bytes=38 * 1024 * 1024)
            bad = win.build_receipt(
                sha=sha, results_dir=root, probe_path=probe, timing_matrix=tm_over
            )
            self.assertEqual(bad["status"], "failed")
            self.assertTrue(bad["budget_exceeded"])


if __name__ == "__main__":
    unittest.main()
