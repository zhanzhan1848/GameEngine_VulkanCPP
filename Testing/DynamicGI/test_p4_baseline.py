"""Small CPU checks for production-light receipts and per-frame timing."""
import unittest

from Testing.DynamicGI import p4_baseline as p4, p4_adoption as adoption


class TestP4Baseline(unittest.TestCase):
    def test_abba_route_must_repeat_and_clear_same_device_noise(self):
        def window(cpu, gpu, pan=.1):
            return dict(cpu=cpu, gpu=gpu, pan_cpu=pan, pan_gpu=10, present=None)
        aa = [window(1, 100), window(1.1, 101)]
        def compare(candidate):
            return adoption.compare_round(aa, [window(.9, 98), candidate, candidate, window(1.1, 102)])
        cpu = compare(window(.7, 101))
        gpu = compare(window(1.2, 85))
        self.assertAlmostEqual(cpu["cpu"]["gain_pct"], 30)
        self.assertIsNone(cpu["present"])
        self.assertTrue(adoption.verdict([cpu, cpu])["qualifies"])
        self.assertTrue(adoption.verdict([gpu, gpu])["qualifies"])
        self.assertFalse(adoption.verdict([cpu, gpu])["qualifies"])
        aa[1] = window(1.4, 101)
        self.assertFalse(compare(window(.7, 100))["cpu_benefit"])

    def test_panning_and_opposite_metric_guards(self):
        def window(cpu, gpu, pan):
            return dict(cpu=cpu, gpu=gpu, pan_cpu=pan, pan_gpu=50)
        a = window(2, 100, 0)
        for b in [window(1, 104, .1), window(2.5, 80, .1), window(1, 100, .3)]:
            check = adoption.compare_round([a, a], [a, b, b, a])
            self.assertFalse(adoption.verdict([check, check])["qualifies"])

    def test_cache_hits_and_uploads_are_distinct(self):
        rows = []
        for build, upload in [(0, 7), (11, 0), (0, 0)]:
            row = {name + "_ns": 0 for name in p4.TIMERS}
            row.update(build_ns=build, upload_ns=upload, rebuilt=int(build > 0),
                       written=80 if upload else 0, reserved=240, table_bytes=128,
                       overflow=0, fence_ms=.01, pages=6, dirty=0, projected=1)
            rows.append(row)
        result = p4.host_stats(rows)
        self.assertEqual(result["cpu_ms"]["build_plus_upload"]["p95"], 11 / 1e6)
        self.assertEqual((result["rebuilds"], result["upload_frames"], result["grid_upload_bytes"]), (1, 1, 80))

    def test_wrong_source_frame_or_binding_is_not_an_observation(self):
        case = dict(id="1-sparse-static-single", record_fnv64=["33"] * 3, id_fnv64="17", shadow_flags=1)
        row = dict(frame=1, input=1, packed=1, table_bytes=128, ids=17, records=33,
                   shadows=1, budget=0, submitted=1, slot=1, host_slot=1, geometry=1,
                   path="wlg1", sun_only=0, capacity=32)
        def check(rows):
            p4.validate(rows, case, "wlg1", 0, 32, 1, 3)
        check([row, dict(row, frame=2)])
        for bad in ([], [row, row], [row, dict(row, frame=2, ids=0)], [row, dict(row, frame=2, path="full")]):
            with self.assertRaises(ValueError):
                check(bad)
