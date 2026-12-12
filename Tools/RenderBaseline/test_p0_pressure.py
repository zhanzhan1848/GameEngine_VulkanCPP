import unittest
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

if __package__:
    from . import p0_pressure as pressure
else:
    import p0_pressure as pressure


class PressureInputs(unittest.TestCase):
    def run_case(self, case):
        return pressure.replay(case, 8200 * pressure.MIB, [16666667] * pressure.COUNT)

    def test_all_scenarios_keep_one_working_set(self):
        for case in pressure.CURVES:
            result, rows = self.run_case(case)
            self.assertEqual(len(rows), 600)
            self.assertEqual({r["fixed_usage_bytes"] for r in rows}, {8200 * pressure.MIB})
            self.assertEqual(result["memory_actions"], 0)
            self.assertIsNone(result["actual_driver_release_bytes"])

    def test_recovery_from_budget_only(self):
        result, rows = self.run_case("recovery")
        self.assertEqual(result["first_high_dwell_end"], 179)
        self.assertEqual(result["first_low_dwell_end_after_high"], 539)
        self.assertEqual(result["outcome"], "budget_recovered")
        self.assertGreater(rows[239]["over_budget_bytes"], 0)
        self.assertEqual(rows[240]["over_budget_bytes"], 0)
        self.assertEqual(result["simulated_released_bytes"], 0)

    def test_oscillation_does_not_trigger_dwell(self):
        result, rows = self.run_case("oscillating")
        self.assertIsNone(result["first_high_dwell_end"])
        self.assertGreater(result["max_excess_bytes"], 0)
        self.assertEqual(result["max_gap_bytes"], 0)

    def test_gradual_and_sudden_and_insufficient(self):
        slow, _ = self.run_case("gradual")
        fast, _ = self.run_case("sudden")
        impossible, _ = self.run_case("unsatisfiable")
        self.assertGreater(slow["first_high_dwell_end"], fast["first_high_dwell_end"])
        self.assertEqual(slow["max_gap_bytes"], fast["max_gap_bytes"])
        for summary in (slow, fast, impossible):
            self.assertEqual(summary["outcome"], "unresolved")
            self.assertGreater(summary["last_gap_bytes"], 0)
        self.assertTrue(fast["hypothetical_covers_peak_and_margin"])
        self.assertFalse(impossible["hypothetical_covers_peak_and_margin"])

    def test_absent_budget_remains_unknown(self):
        result, rows = self.run_case("no_budget")
        self.assertIsNone(result["max_gap_bytes"])
        self.assertIsNone(result["hypothetical_covers_peak_and_margin"])
        self.assertTrue(all(r["simulated_budget_bytes"] is None and
                            r["over_budget_bytes"] is None for r in rows))

    def test_reject_short_input(self):
        with self.assertRaises(ValueError):
            pressure.replay("recovery", 1 << 30, [16000000] * 599)

    def test_reject_inconsistent_governor(self):
        for output in ("", "0 1 882 256", "0 0.25 220 63", "1 0.25 220 64"):
            with patch.object(pressure.subprocess, "run", return_value=SimpleNamespace(stdout=output)):
                with self.assertRaises(ValueError):
                    pressure.governor(Path("UnitGIAdaptiveGovernor"), [16000000], True, 256)


if __name__ == "__main__":
    unittest.main()
