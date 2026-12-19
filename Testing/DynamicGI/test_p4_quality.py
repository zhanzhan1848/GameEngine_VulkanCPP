"""CPU-side P4 comparison checks."""

import unittest

from Testing.DynamicGI import p4_quality as quality


class TestP4Quality(unittest.TestCase):
    def test_spatial_error_is_visible_even_with_unchanged_mean(self):
        result = quality.compare_rgb([1, 0, 0, 0, 0, 0], [0, 0, 0, 1, 0, 0])
        self.assertEqual(result["full_mean_rgb"], result["wlg1_mean_rgb"])
        self.assertEqual(result["max_abs"], 1)
        self.assertEqual(result["max_relative"], 1000)
        with self.assertRaises(ValueError):
            quality.compare_rgb([0, float("nan"), 0], [0, 0, 0])

    def test_unmatched_probes_are_explicit_gaps(self):
        coverage = quality.probe_coverage({"deferred": 1, "bounce": 0})
        self.assertEqual(coverage["deferred"]["matched"], 1)
        for key in ("surface", "bounce"):
            self.assertIsNone(coverage[key]["matched"])
            self.assertEqual(coverage[key]["status"], "not_instrumented")

    def test_wlg2_fault_requires_shader_rejection_and_full_traversal(self):
        query = dict(queries=2, readable_count=66, visible_count=65, full=2, fallback_mask=4)
        self.assertEqual(quality.verify_wlg2({"surface": query}, "generation"), ["surface"])
        for change in (dict(full=1), dict(fallback_mask=1), dict(fallback_mask=0), dict(readable_count=65)):
            with self.assertRaises(ValueError):
                quality.verify_wlg2({"surface": dict(query, **change)}, "generation")
        with self.assertRaises(ValueError):
            quality.verify_wlg2({"surface": query}, None)

    def test_wlg2_local_fallback_can_coexist_with_other_routes(self):
        query = dict(queries=2, readable_count=2, visible_count=1, full=1, fallback_mask=32)
        no_probe = dict(queries=0)
        self.assertEqual(quality.verify_wlg2({"deferred": query, "bounce": no_probe}, "index"), ["deferred"])
        overflow = dict(query, full=0, fallback_mask=128)
        self.assertEqual(quality.verify_wlg2({"deferred": overflow}, None), [])
        with self.assertRaises(ValueError):
            quality.verify_wlg2({"deferred": overflow}, "index")

    def test_candidate_upload_failure_uses_full_main_table(self):
        query = dict(queries=3, readable_count=65, visible_count=65, full=3, fallback_mask=0)
        self.assertEqual(quality.verify_wlg2({"surface": query}, "allocation"), ["surface"])
        for change in (dict(full=2), dict(readable_count=66), dict(fallback_mask=4)):
            with self.assertRaises(ValueError):
                quality.verify_wlg2({"surface": dict(query, **change)}, "mapping")

    def test_main_table_error_requires_correct_cause_and_host_rejection(self):
        cause = quality.MAIN_FAILURES["main_map"]
        rejected = "Vulkan Sponza pipeline did not record the frame"
        result = quality.verify_main_failure("main_map", 1, cause + "\n" + rejected)
        self.assertEqual(result["outcome"], "main_table_rejected")
        for code, log in ((0, cause + rejected), (1, rejected), (1, cause), (1, "timeout")):
            with self.assertRaises(ValueError):
                quality.verify_main_failure("main_map", code, log)
