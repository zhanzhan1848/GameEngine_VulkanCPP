"""Replay raw samples and reject replacement of evidence across policies."""
from copy import deepcopy
import json
from pathlib import Path
import tempfile
import unittest

from Testing.DynamicGI import test_bench_bounce as fixture
from Testing.DynamicGI import verify_p1_timing as verify


def matrix():
    def series(index):
        return dict(identity={"driver": "GPU"}, scene={"scene": "Sponza"}, start=index, end=index+1,
                    status="measured", rounds={"Nanite": {"gate": "within_limit"}})
    result = {name: series(i) for i, name in enumerate(("static", "sun", "moving", "Nanite"))}
    result["sun"]["rounds"]["Nanite"]["gate"] = "needs_retest"
    result["sun"]["status"] = "needs_retest"
    return result


class TimingEvidence(unittest.TestCase):
    def test_boundaries_for_whole_series_replay(self):
        d = matrix()
        self.assertEqual(verify.decision(d)[0], "within_limits")
        del d["Nanite"]
        self.assertEqual(verify.decision(d)[0], "needs_retest")
        d["moving"]["status"] = "failed"
        self.assertEqual(verify.decision(d)[0], "failed")

    def test_do_not_replace_a_regression_or_mix_revisions(self):
        for group, field, value in (("sun", "rounds", {"Nanite": {"gate": "regression"}}),
                                    ("moving", "identity", {"driver": "other"}),
                                    ("Nanite", "scene", {}), ("Nanite", "start", 0.5)):
            d = matrix()
            d[group][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify.decision(d)

    def test_process_conflicts_and_missing_samples(self):
        hw = dict(start_unix=1, end_unix=3, overlapping_engine_processes=[])
        self.assertEqual(verify.check_processes(hw, "[1,[]]\n[2,[]]"), (1, 3))
        for text in ("", "[2,[]]", "[1,[]]\n[4,[]]", '[1,["other"]]\n[3,[]]', "[2,[]]\n[1,[]]"):
            with self.assertRaises(ValueError):
                verify.check_processes(hw, text)

    def test_recompute_from_original_log(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            code, _ = fixture.TestP1Timing().drive(folder, ["--p1-case", "SC", "--p1-single"])
            self.assertEqual(code, 0)
            root = folder / "out"
            report = json.loads((root / "report.json").read_text())
            entry = report["windows"][0]
            sample = root / entry["capture"]
            (sample / "gpu-processes.jsonl").write_text("[1,[]]\n[2,[]]\n")
            run = json.loads((sample / "run.json").read_text())
            run["hardware_window"].update(start_unix=1, end_unix=3)
            (sample / "run.json").write_text(json.dumps(run))

            def replay(row, case="SC"):
                return verify.replay(root, row, case, "256", False, report, [])

            self.assertEqual(replay(entry)[1], report["scene"])
            with self.assertRaises(ValueError):
                replay(entry, "A")
            bad = deepcopy(entry)
            bad["p95_ms"]["cpu"] = 0
            with self.assertRaises(ValueError):
                replay(bad)
            bad = deepcopy(entry)
            bad["discarded"] = [dict(entry, reason="invalid")]
            with self.assertRaises(ValueError):
                replay(bad)
            log = sample / "render.log"
            log.write_text(log.read_text().replace("render_cpu_ms=2", "render_cpu_ms=8"))
            with self.assertRaises(ValueError):
                replay(entry)
