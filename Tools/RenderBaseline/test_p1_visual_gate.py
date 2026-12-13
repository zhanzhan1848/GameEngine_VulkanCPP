"""Unit tests for the layered P1 perceptual, structural and linear-energy visual gate."""
import math
import unittest

from Tools.RenderBaseline import p1_visual_gate as vg


def make_gradient(width: int, height: int) -> bytearray:
    buf = bytearray(width * height * 3)
    for y in range(height):
        for x in range(width):
            off = (y * width + x) * 3
            buf[off] = (x * 255) // max(1, width - 1)
            buf[off + 1] = (y * 255) // max(1, height - 1)
            buf[off + 2] = ((x + y) * 127) // max(1, width + height - 2) + 40
    return buf


class PerceptualGateTests(unittest.TestCase):
    def test_identical_images_score_perfect(self):
        img = bytes(make_gradient(128, 128))
        m = vg.perceptual_metrics(img, img, 128, 128)
        self.assertEqual(m["different_pixels"], 0)
        self.assertEqual(m["max_abs"], 0)
        self.assertEqual(m["p99_abs"], 0)
        self.assertEqual(m["rmse"], 0.0)
        self.assertEqual(m["ssim"], 1.0)
        self.assertEqual(m["worst_tile_ssim"], 1.0)
        self.assertEqual(m["outlier_pixels"], 0)
        self.assertEqual(m["max_outlier_blob"], 0)

    def test_harmless_gi_jitter_and_isolated_specular_pixels_pass(self):
        w, h = 128, 128
        ref = make_gradient(w, h)
        cand = bytearray(ref)
        # Mild +-2 LSB jitter across 10% of pixels (typical TAA/GI rounding noise)
        for y in range(0, h, 2):
            for x in range(0, w, 5):
                off = (y * w + x) * 3
                cand[off] = min(255, cand[off] + 2)
                cand[off + 1] = max(0, cand[off + 1] - 1)
        # 5 isolated specular edge pixels jumping by +25 (non-adjacent -> blob size 1)
        for x, y in ((10, 10), (30, 20), (70, 50), (100, 90), (120, 120)):
            off = (y * w + x) * 3
            cand[off + 2] = min(255, cand[off + 2] + 25)

        m = vg.perceptual_metrics(bytes(ref), bytes(cand), w, h)
        self.assertGreater(m["different_pixels"], 1000)
        self.assertEqual(m["max_abs"], 25)
        self.assertLessEqual(m["p99_abs"], 2)
        self.assertEqual(m["outlier_pixels"], 5)
        self.assertEqual(m["max_outlier_blob"], 1)
        self.assertGreater(m["ssim"], 0.998)
        self.assertGreater(m["worst_tile_ssim"], 0.99)

        cal = vg.calibrate_gate({"c1/c2": vg.perceptual_metrics(bytes(ref), bytes(ref), w, h)})
        verdict = vg.evaluate_gate(m, cal["thresholds"])
        self.assertTrue(verdict["passed"], verdict["failures"])

    def test_localized_corrupted_patch_caught_by_tile_ssim_and_blob(self):
        w, h = 256, 256
        ref = make_gradient(w, h)
        cand = bytearray(ref)
        # Corrupt a 16x16 patch (only 0.39% of pixels, simulating a missing/dirty SC tile)
        for y in range(80, 96):
            for x in range(140, 156):
                off = (y * w + x) * 3
                cand[off] = 0
                cand[off + 1] = 0
                cand[off + 2] = 0

        m = vg.perceptual_metrics(bytes(ref), bytes(cand), w, h)
        self.assertEqual(m["max_outlier_blob"], 256)
        self.assertLess(m["worst_tile_ssim"], 0.96)
        cal = vg.calibrate_gate({"c1/c2": vg.perceptual_metrics(bytes(ref), bytes(ref), w, h)})
        verdict = vg.evaluate_gate(m, cal["thresholds"])
        self.assertFalse(verdict["passed"])
        joined = " ".join(verdict["failures"])
        self.assertIn("max_outlier_blob", joined)
        self.assertIn("worst_tile_ssim", joined)

    def test_global_indirect_darkening_caught_even_without_outliers(self):
        w, h = 128, 128
        ref = make_gradient(w, h)
        cand = bytearray(max(0, b - 10) for b in ref)
        m = vg.perceptual_metrics(bytes(ref), bytes(cand), w, h)
        self.assertEqual(m["outlier_pixels"], 0)  # all diffs <= 10 < 16
        cal = vg.calibrate_gate({"c1/c2": vg.perceptual_metrics(bytes(ref), bytes(ref), w, h)})
        verdict = vg.evaluate_gate(m, cal["thresholds"])
        self.assertFalse(verdict["passed"])
        joined = " ".join(verdict["failures"])
        self.assertIn("p99_abs", joined)
        self.assertIn("rmse", joined)

    def test_unstable_aa_controls_flagged_and_thresholds_clamped(self):
        w, h = 128, 128
        ref = make_gradient(w, h)
        broken = bytearray(ref)
        for y in range(0, 64):
            for x in range(0, 64):
                off = (y * w + x) * 3
                broken[off] = broken[off + 1] = broken[off + 2] = 0
        bad_pair = vg.perceptual_metrics(bytes(ref), bytes(broken), w, h)
        cal = vg.calibrate_gate({"c1/c2": bad_pair})
        self.assertFalse(cal["aa_sane"])
        self.assertTrue(cal["aa_violations"])
        self.assertGreaterEqual(cal["thresholds"]["min_ssim"], vg.DEFAULT_POLICY["aa_sanity_min_ssim"])
        self.assertLessEqual(cal["thresholds"]["max_outlier_blob"], vg.DEFAULT_POLICY["aa_sanity_max_outlier_blob"])

    def test_linear_energy_gate_checks_direct_indirect_and_nan(self):
        ref = {
            "red_wall": {"direct": 1.0, "indirect": 0.40, "composite": 1.40},
            "closed_room": {"direct": 0.0, "indirect": 0.02, "composite": 0.02},
        }
        good = {
            "red_wall": {"direct": 1.005, "indirect": 0.415, "composite": 1.42},
            "closed_room": {"direct": 0.0, "indirect": 0.0205, "composite": 0.0205},
        }
        res_ok = vg.evaluate_linear_energy(ref, good)
        self.assertTrue(res_ok["passed"], res_ok["failures"])

        dropped_gi = {
            "red_wall": {"direct": 1.0, "indirect": 0.30, "composite": 1.30},
            "closed_room": {"direct": 0.0, "indirect": math.nan, "composite": 0.02},
        }
        res_bad = vg.evaluate_linear_energy(ref, dropped_gi)
        self.assertFalse(res_bad["passed"])
        joined = " ".join(res_bad["failures"])
        self.assertIn("red_wall.indirect", joined)
        self.assertIn("closed_room.indirect", joined)


if __name__ == "__main__":
    unittest.main()
