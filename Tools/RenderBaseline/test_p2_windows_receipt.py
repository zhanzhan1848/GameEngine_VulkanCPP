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


if __name__ == "__main__":
    unittest.main()
