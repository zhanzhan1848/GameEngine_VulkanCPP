"""CPU-only P2.4 matrix / baseline diversion / default policy tests."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from Tools.RenderBaseline import p2_baseline, run_p2_matrix
from Tools.RenderBaseline.p2_schema import P2_SCHEMA_VERSION

SHA = "4107e105aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


class TestP2BaselineDiversion(unittest.TestCase):
    def test_net_delta_within_aa_swing_passes_with_owner_flag_when_a_over(self):
        result = p2_baseline.evaluate_baseline_diversion(
            a_gpu_p95_ms=33.34,
            b_gpu_p95_ms=33.40,
            aa_a1_ms=33.20,
            aa_a2_ms=33.50,
            a_long_tail_gt_900=1,
            b_long_tail_gt_900=1,
        )
        self.assertTrue(result["a_near_or_over_absolute_gate"])
        self.assertTrue(result["a_over_limit_must_be_preserved"])
        self.assertTrue(result["net_delta_ok"])
        self.assertTrue(result["owner_decision_required"])
        self.assertEqual(result["status"], "a_over_limit_preserve")

    def test_p2_regression_when_net_delta_exceeds_allowance(self):
        result = p2_baseline.evaluate_baseline_diversion(
            a_gpu_p95_ms=20.0,
            b_gpu_p95_ms=22.0,
            aa_a1_ms=20.0,
            aa_a2_ms=20.1,
        )
        self.assertTrue(result["p2_introduces_regression"])
        self.assertEqual(result["status"], "failed")

    def test_long_tail_increase_fails(self):
        result = p2_baseline.evaluate_baseline_diversion(
            a_gpu_p95_ms=20.0,
            b_gpu_p95_ms=20.1,
            aa_a1_ms=20.0,
            aa_a2_ms=20.2,
            a_long_tail_gt_900=0,
            b_long_tail_gt_900=2,
        )
        self.assertFalse(result["long_tail_ok"])
        self.assertEqual(result["status"], "failed")

    def test_relative_improvement(self):
        self.assertAlmostEqual(p2_baseline.relative_improvement(100.0, 70.0), 0.3)
        self.assertIsNone(p2_baseline.relative_improvement(0.0, 1.0))


class TestP2DefaultPolicy(unittest.TestCase):
    def test_policy_fixture_defaults_off(self):
        policy = run_p2_matrix.load_default_policy()
        self.assertEqual(policy["schema_version"], P2_SCHEMA_VERSION)
        self.assertEqual(policy["switches"]["PRIMAL_P2_GEOMETRY_BATCH"]["default_effective"], 0)
        self.assertEqual(policy["switches"]["PRIMAL_P2_DYNAMIC_UBO"]["default_effective"], 0)
        backends = {b["backend"]: b for b in policy["backends"]}
        self.assertIn("pending_non_coherent", backends["vulkan_windows_discrete"]["pending"])
        self.assertEqual(backends["d3d12"]["u_default"], "disabled_three_slot_dynamic_offset_zero")
        self.assertEqual(backends["metal"]["g_default"], "disabled_keep_old_path")


class TestP2Matrix(unittest.TestCase):
    def test_config_switches(self):
        self.assertEqual(run_p2_matrix.config_switches("A")["g_requested"], 0)
        self.assertEqual(run_p2_matrix.config_switches("G")["g_requested"], 1)
        self.assertEqual(run_p2_matrix.config_switches("U")["u_requested"], 1)
        both = run_p2_matrix.config_switches("G+U")
        self.assertEqual((both["g_requested"], both["u_requested"]), (1, 1))

    def test_apple_adapter_marks_pending_non_coherent(self):
        pending = run_p2_matrix.pending_markers_for_adapter(
            "Apple M4 Pro", have_non_coherent_evidence=False)
        self.assertIn("pending_non_coherent", pending)
        self.assertNotIn("pending_windows_gtx1060", pending)

    def test_windows_adapter_marks_pending_gpu(self):
        pending = run_p2_matrix.pending_markers_for_adapter(
            "NVIDIA GeForce GTX 1060", have_non_coherent_evidence=False)
        self.assertIn("pending_windows_gtx1060", pending)
        self.assertIn("pending_non_coherent", pending)

    def test_windows_os_without_non_coherent_evidence_still_marks_pending(self):
        from unittest import mock
        with mock.patch("Tools.RenderBaseline.run_p2_matrix.platform.system", return_value="Windows"):
            pending = run_p2_matrix.pending_markers_for_adapter(
                "NVIDIA GeForce GTX 1060 6GB", have_non_coherent_evidence=False)
        self.assertIn("pending_non_coherent", pending)

    def test_measured_matrix_without_real_data_is_rejected(self):
        matrix = run_p2_matrix.build_matrix(
            sha=SHA,
            dirty=False,
            adapter="Apple M4 Pro",
            driver="MoltenVK",
            have_non_coherent_evidence=False,
            measured_configs=["A", "G", "U", "G+U"],
        )
        self.assertEqual(matrix["aggregate"]["status"], "failed")
        self.assertEqual(matrix["aggregate"]["rejected_count"], 4)

    def test_matrix_dry_run_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            rc = run_p2_matrix.main([
                "--out", str(out),
                "--sha", SHA,
                "--adapter", "Apple M4 Pro",
            ])
            self.assertEqual(rc, 0)
            matrix = json.loads((out / "p2_matrix.json").read_text(encoding="utf-8"))
            self.assertEqual(matrix["milestone"], "P2.4")
            self.assertEqual(len(matrix["reports"]), 4)
            self.assertIn("pending_non_coherent", matrix["pending"])
            self.assertEqual(matrix["aggregate"]["status"], "passed")
            self.assertTrue(matrix["honesty"]["fake_hardware_forbidden"])

    def test_dry_run_does_not_claim_effective(self):
        report = run_p2_matrix.build_config_report(
            sha=SHA, dirty=False, config="G+U",
            adapter="Apple M4 Pro", driver="MoltenVK",
            command="test", measured=False)
        self.assertEqual(report["run"]["g_requested"], 1)
        self.assertEqual(report["run"]["u_requested"], 1)
        self.assertEqual(report["run"]["g_effective"], 0)
        self.assertEqual(report["run"]["u_effective"], 0)


if __name__ == "__main__":
    unittest.main()
