"""CPU-only P2.0 schema / receipt / dense-stream plan tests. No hardware evidence."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from Tools.RenderBaseline import p2_receipt, p2_stream_timing
from Tools.RenderBaseline.p2_schema import (
    BUDGET_6GB_DISCRETE_STAGING_MIB,
    BUDGET_DESKTOP_STAGING_MIB,
    DENSE_STREAM_TRIGGER_FRAMES,
    P2_SCHEMA_VERSION,
    device_staging_budget_mib,
    validate_p2_report,
)


SHA = "a2e460f2c8db6e6e2fde0425b940896cbf695fec"


class TestP2Schema(unittest.TestCase):
    def test_dense_stream_has_at_least_twelve_triggers(self):
        self.assertGreaterEqual(len(DENSE_STREAM_TRIGGER_FRAMES), 12)
        self.assertEqual(DENSE_STREAM_TRIGGER_FRAMES[0], 45)
        self.assertLess(DENSE_STREAM_TRIGGER_FRAMES[-1], 600)

    def test_device_budgets(self):
        self.assertEqual(device_staging_budget_mib(adapter="Apple M4 Pro"), BUDGET_DESKTOP_STAGING_MIB)
        self.assertEqual(
            device_staging_budget_mib(adapter="NVIDIA GeForce GTX 1060", discrete_6gb=True),
            BUDGET_6GB_DISCRETE_STAGING_MIB,
        )

    def test_valid_a_group_accepts(self):
        report = p2_receipt.build_minimal_a_group_report(
            sha=SHA,
            build_type="Debug",
            validation_enabled=True,
            sync_validation_enabled=True,
        )
        self.assertEqual(validate_p2_report(report), [])
        verdict = p2_receipt.accept_report(report, expected_sha=SHA)
        self.assertEqual(verdict["status"], "passed")
        self.assertEqual(verdict["rejection_reasons"], [])

    def test_release_timing_rejects_validation(self):
        report = p2_receipt.build_minimal_a_group_report(
            sha=SHA,
            build_type="Release",
            validation_enabled=True,
            sync_validation_enabled=False,
        )
        reasons = p2_receipt.reject_reasons(report, expected_sha=SHA)
        self.assertTrue(any("Release timing" in r or "validation" in r.lower() for r in reasons))


class TestP2FaultInjection(unittest.TestCase):
    def setUp(self):
        self.base = p2_receipt.build_minimal_a_group_report(
            sha=SHA,
            build_type="Debug",
            validation_enabled=True,
            sync_validation_enabled=True,
        )

    def test_each_prepare_fault_is_rejected(self):
        for fault in p2_receipt._REJECT_REASONS:
            with self.subTest(fault=fault):
                bad = p2_receipt.inject_fault(self.base, fault)
                verdict = p2_receipt.accept_report(bad, expected_sha=SHA)
                self.assertEqual(verdict["status"], "rejected", msg=verdict)
                blob = " ".join(verdict["rejection_reasons"])
                if fault == "wrong_sha":
                    self.assertTrue("wrong_sha" in verdict["rejection_reasons"] or "sha" in blob)
                elif fault == "lost_ticket":
                    self.assertTrue(
                        "lost_ticket" in verdict["rejection_reasons"]
                        or "lost" in blob
                        or "completion_signal" in blob
                    )
                elif fault == "fake_first_use":
                    self.assertTrue(
                        "fake_first_use" in verdict["rejection_reasons"]
                        or "first_correct_frame" in blob
                        or "fabricated" in blob
                    )
                elif fault == "wrong_page":
                    self.assertTrue(
                        "wrong_page" in verdict["rejection_reasons"]
                        or "page_id" in blob
                    )
                elif fault == "missing_build_type":
                    self.assertTrue(
                        "missing_build_type" in verdict["rejection_reasons"]
                        or "build_type" in blob
                    )
                elif fault == "empty_sample":
                    self.assertTrue(
                        "empty_sample" in verdict["rejection_reasons"]
                        or "empty sample" in blob
                    )
                elif fault == "placeholder_timing":
                    self.assertIn("placeholder_timing", verdict["rejection_reasons"])
                elif fault == "staging_budget_exceeded":
                    self.assertIn("staging_budget_exceeded", verdict["rejection_reasons"])

    def test_measured_report_with_empty_tables_and_zero_timing_rejected(self):
        report = p2_receipt.build_minimal_a_group_report(
            sha=SHA,
            build_type="Release",
            validation_enabled=False,
            sync_validation_enabled=False,
        )
        report["measured"] = True
        verdict = p2_receipt.accept_report(report, expected_sha=SHA)
        self.assertEqual(verdict["status"], "rejected")
        self.assertIn("empty_sample", verdict["rejection_reasons"])
        self.assertIn("placeholder_timing", verdict["rejection_reasons"])

    def test_cli_inject_faults_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "faults.json"
            rc = p2_receipt.main(["--inject-faults", "--expected-sha", SHA, "--out", str(out)])
            self.assertEqual(rc, 0)
            data = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(data["status"], "passed")
            self.assertEqual(len(data["faults"]), len(p2_receipt._REJECT_REASONS))


class TestP2StreamTiming(unittest.TestCase):
    def test_plan_shape(self):
        plan = p2_stream_timing.dense_stream_plan()
        self.assertEqual(plan["schema_version"], P2_SCHEMA_VERSION)
        self.assertGreaterEqual(plan["trigger_count"], 12)
        self.assertFalse(plan["readback"])
        self.assertEqual(plan["build_type_required"], "Release")

    def test_event_aligned_metrics(self):
        intervals = [16.0] * 600
        for t in DENSE_STREAM_TRIGGER_FRAMES:
            intervals[t] = 40.0
        metrics = p2_stream_timing.event_aligned_metrics(intervals, DENSE_STREAM_TRIGGER_FRAMES)
        self.assertEqual(metrics["trigger_count"], len(DENSE_STREAM_TRIGGER_FRAMES))
        self.assertEqual(metrics["event_aligned_peak_ms"], 40.0)
        self.assertGreater(metrics["stutter_over_33_33_count"], 0)

    def test_submit_only_stream_log_does_not_fabricate_completion_or_guard(self):
        submit_only = (
            "[P2StreamDraw] first_use=1 ticket=77 generation=1 offset=0 sentinel=109 "
            "frame=165 consumer=RenderMesh::Draw camera=v5 page=1 page_generation=1 "
            "pool_ticket=1 guard=0xA5 layout=sponza32\n"
        )
        reqs, comps, _ = p2_stream_timing.parse_live_upload_tables(submit_only, None)
        self.assertEqual(len(reqs), 1)
        self.assertEqual(len(comps), 0)
        self.assertIsNone(reqs[0]["wait_ns"])
        report = p2_receipt.build_minimal_a_group_report(
            sha=SHA, build_type="Release",
            validation_enabled=False, sync_validation_enabled=False,
        )
        report["measured"] = True
        report.pop("legacy_a_group_ref", None)
        report["request_batch"] = reqs
        report["completion"] = comps
        report["summary"].update(window_p95_ms=20.0, window_p99_ms=25.0, worst_frame_ms=30.0, sample_count=600)
        verdict = p2_receipt.accept_report(report, expected_sha=SHA)
        self.assertEqual(verdict["status"], "rejected")
        self.assertTrue(
            "lost_ticket" in verdict["rejection_reasons"]
            or "empty_sample" in verdict["rejection_reasons"]
        )

    def test_completed_no_readback_stream_leaves_guard_unobserved_in_release(self):
        log = (
            "[P2StreamDraw] first_use=1 ticket=77 generation=1 offset=0 sentinel=109 "
            "frame=165 consumer=RenderMesh::Draw camera=v5 page=1 page_generation=1 "
            "pool_ticket=1 guard=0xA5 layout=sponza32\n"
            "[P2StreamDrawComplete] ticket=77 pool_ticket=1 submit_frame=165 complete_frame=166 "
            "completed=1 readback=0 guard_ok=unobserved pixel_matched=unobserved\n"
        )
        reqs, comps, _ = p2_stream_timing.parse_live_upload_tables(log, None)
        self.assertEqual(len(reqs), 1)
        self.assertEqual(len(comps), 1)
        self.assertEqual(comps[0]["completion_signal"], 77)
        self.assertIsNone(comps[0]["guard_ok"])
        self.assertIsNone(comps[0]["readback_digest"])

        report = p2_receipt.build_minimal_a_group_report(
            sha=SHA, build_type="Release",
            validation_enabled=False, sync_validation_enabled=False,
        )
        report["measured"] = True
        report.pop("legacy_a_group_ref", None)
        report["request_batch"] = reqs
        report["completion"] = comps
        report["summary"].update(window_p95_ms=20.0, window_p99_ms=25.0, worst_frame_ms=30.0, sample_count=600)
        self.assertEqual(p2_receipt.accept_report(report, expected_sha=SHA)["status"], "passed")

        # Same unobserved guard must be rejected in a Debug correctness batch.
        debug_rep = p2_receipt.build_minimal_a_group_report(
            sha=SHA, build_type="Debug",
            validation_enabled=True, sync_validation_enabled=True,
        )
        debug_rep["request_batch"] = reqs
        debug_rep["completion"] = comps
        debug_verdict = p2_receipt.accept_report(debug_rep, expected_sha=SHA)
        self.assertEqual(debug_verdict["status"], "rejected")
        self.assertIn("missing_debug_correctness_evidence", debug_verdict["rejection_reasons"])

    def test_dry_run_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            rc = p2_stream_timing.main([
                "--out", str(out),
                "--sha", SHA,
                "--dry-run",
            ])
            self.assertEqual(rc, 0)
            self.assertTrue((out / "dense_stream_plan.json").is_file())
            verdict = json.loads((out / "p2_verdict.json").read_text(encoding="utf-8"))
            self.assertEqual(verdict["status"], "passed")


class TestP2Aggregate(unittest.TestCase):
    def test_aggregate_rejects_mixed(self):
        good = p2_receipt.build_minimal_a_group_report(
            sha=SHA, build_type="Debug",
            validation_enabled=True, sync_validation_enabled=True)
        bad = p2_receipt.inject_fault(good, "empty_sample")
        agg = p2_receipt.aggregate_p2_reports([good, bad], expected_sha=SHA)
        self.assertEqual(agg["accepted_count"], 1)
        self.assertEqual(agg["rejected_count"], 1)
        self.assertEqual(agg["status"], "failed")


if __name__ == "__main__":
    unittest.main()
