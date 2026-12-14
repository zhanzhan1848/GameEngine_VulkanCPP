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
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "ctest-summary.json").write_text(json.dumps({
                "tests": {n: True for n in win._REQUIRED_TESTS}
            }), encoding="utf-8")
            for n in win._REQUIRED_TESTS:
                (root / f"{n}.log").write_text(f"{n} Passed\n", encoding="utf-8")
            probe = root / "probe.txt"
            probe.write_text(
                "[VulkanDevice] Picked physical device: NVIDIA GeForce GTX 1060 6GB\n"
                "Driver: NVIDIA\n",
                encoding="utf-8",
            )
            receipt = win.build_receipt(sha="a" * 40, results_dir=root, probe_path=probe)
            self.assertEqual(receipt["status"], "passed")
            self.assertNotIn("pending_windows_gtx1060", receipt["pending"])
            self.assertIn("pending_non_coherent", receipt["pending"])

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
