"""Synthetic CPU evidence for the P1 switch timestamp reader. No graphics calls."""
from __future__ import annotations

import argparse
from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import tempfile
import unittest

from Tools.RenderBaseline import check_p1_switch_time as check
from Tools.RenderBaseline import run_p1_stress as stress
from Tools.RenderBaseline.test_p1_stress import trace, write_trace


def _log(expanded):
    rows = []
    for f in range(328):
        # Deliberately choose a different initial slot than frame % 3.
        rows.append(f"[FRAME_TIMING] frame={f} slot={(f+1)%3} timing_only=1 begin_ms=0.8 fence_ms=0.5 "
                    f"fence_serial={1+f//3} fence_valid=1 acquire_ok=1 acquire_ms=0.3 "
                    f"render_cpu_ms={f+1}.5 submit_ms=1.2 endframe_ms=0.4")
    start = 8 if expanded else 120
    for f in range(start, 328 if expanded else 325):
        slot = (f + 1) % 3
        tail = f >= 325
        serial = ("unavailable completion_basis=p1_graphics_drain drain_ticket=328" if tail else str(2 + f // 3))
        rows.append(f"[VK_PASS_TIMESTAMP_AUDIT] source_frame={f} read_frame={327 if tail else f+3} slot={slot} "
                    f"graph=0 pass=FrameCommandBuffer occurrence=0 begin_index=0 end_index=1 pool={slot+1} "
                    f"generation={1+(f-start)//3} cmd={slot} fence={slot*2} ticket={f-start+1} "
                    f"recorded_serial={1+f//3} completion_serial={serial} device_generation=1 "
                    f"vk_called=1 vk_result=0 start_available=1 end_available=1 host_bound_ns=100000000 "
                    f"start_tick=1 end_tick=2000001 valid_bits=64 period_ns=1 elapsed_ns=2000000 status=accepted")
    return "\n".join(rows + ["[SponzaRun] clean exit at frame 328"])


def _fixture(root, expanded):
    folder = root / "both"
    folder.mkdir()
    trace_path, log = folder / "p1.jsonl", folder / "render.log"
    write_trace(trace_path, trace(cycles=20))
    log.write_text(_log(expanded))
    args = argparse.Namespace(backend="vulkan", frames=328, cycles=20, images=False, indirect_recovery=False,
                              shader_root=root, asset_dir=root, out=root, switch_timestamps=expanded)
    run = dict(case="both", status="observed", returncode=0, environment=stress.settings_for(args, "both", folder),
               **stress.read_stress_trace(trace_path, "vulkan", 20))
    for path in (log, trace_path):
        run[path.name + "_sha256"] = stress.native.digest(path)
    stress.native.write_json(folder / "run.json", run)
    stress.native.write_json(root / "report.json", dict(phase="P1", profile="v5_static_vulkan", backend="vulkan",
                             scope="native_sponza_switch_stress", status="observed", warmup=8, cycles=20, frames=328,
                             sha="a"*40, binary_sha256="b"*64, shader_inputs_sha256="c"*64, runs={"both": run}))


class TestSwitchTime(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_early_and_tail(self):
        _fixture(self.root, True)
        data = check.analyze(self.root)
        self.assertEqual(data["coverage"], "complete")
        self.assertEqual(data["gpu_observed"], 320)
        self.assertEqual([r["gpu_observed"] for r in data["by_step"]], [20] * 16)
        self.assertEqual([d["drain_native_frame"] for d in data["cycles"]], list(range(23, 328, 16)))
        self.assertEqual(data["sc_overlap"]["cycles_observed"], 20)
        self.assertEqual(data["cycles"][-1]["peak_retiring_bytes"],
                         {"sc": stress.SC_BYTES, "nanite": stress.POOL_BYTES})
        self.assertEqual(data["events"][0]["render_cpu_ms"], 9.5)
        self.assertEqual(data["events"][0]["slot"], 0)
        self.assertEqual(data["events"][-3]["completion_basis"], "p1_graphics_drain")
        self.assertEqual(data["events"][-1]["gpu_ms"], 2.0)
        self.assertEqual(data["events"][-1]["submitted_ticket"], 328)
        self.assertEqual(data["events"][-1]["query_ticket"], 320)
        with self.assertRaises(ValueError):
            check.analyze(self.root, legacy=True)

    def test_standard_window_and_hashes(self):
        _fixture(self.root, False)
        data = check.analyze(self.root)
        self.assertEqual(data["coverage"], "partial")
        self.assertEqual(data["gpu_observed"], 205)
        self.assertEqual(data["gpu_missing"], {"before_frame_120": 112, "no_later_slot_read": 3})
        self.assertIsNone(data["events"][0]["gpu_ms"])
        self.assertIsNone(data["events"][-1]["gpu_ms"])
        self.assertEqual(data["events"][112]["native_frame"], 120)
        self.assertEqual(data["events"][112]["read_frame"], 123)
        (self.root / "both" / "render.log").write_text("changed")
        with self.assertRaises(ValueError):
            check.analyze(self.root)

    def test_missing_query_remains_null(self):
        _fixture(self.root, True)
        path = self.root / "both" / "render.log"
        path.write_text("\n".join(s for s in path.read_text().splitlines() if "source_frame=202 " not in s))
        report = json.loads((self.root / "report.json").read_text())
        run = report["runs"]["both"]
        run["render.log_sha256"] = stress.native.digest(path)
        stress.native.write_json(self.root / "report.json", report)
        stress.native.write_json(self.root / "both" / "run.json", run)
        data = check.analyze(self.root)
        self.assertFalse(data["expected_queries_valid"])
        self.assertEqual(data["gpu_missing"], {"missing_expected_query": 1})
        self.assertIsNone(data["events"][194]["gpu_ms"])

    def test_wrong_query_or_host_evidence(self):
        body = _log(True)
        for before, after in (("frame=4 slot=2", "frame=3 slot=2"), ("acquire_ok=1", "acquire_ok=0"),
                              ("render_cpu_ms=1.5", "render_cpu_ms=nan"),
                              ("read_frame=11 slot=0", "read_frame=12 slot=0"),
                              ("recorded_serial=3 ", "recorded_serial=4 "),
                              ("completion_serial=4 ", "completion_serial=3 "),
                              ("drain_ticket=328", "drain_ticket=327"),
                              ("completion_serial=unavailable", "completion_serial=0"),
                              ("source_frame=8 ", "source_frame=9 "), ("slot=0 graph=0", "slot=1 graph=0"),
                              ("status=accepted", "status=quarantine"), ("start_available=1", "start_available=0"),
                              ("elapsed_ns=2000000", "elapsed_ns=1"), ("period_ns=1", "period_ns=0"),
                              ("vk_result=0", "vk_result=2"), ("ticket=1 ", "ticket=2 ")):
            with self.subTest(before=before):
                self.assertIn(before, body)
                with self.assertRaises(ValueError):
                    check._timings(body.replace(before, after, 1), 328, True)

    def test_overlap_is_recomputed_from_raw_resources(self):
        _fixture(self.root, True)
        report = json.loads((self.root / "report.json").read_text())
        run = report["runs"]["both"]
        for old_receipt in (False, True):
            if old_receipt:
                del run["sc_overlap"]
            else:
                run["sc_overlap"]["cycles_observed"] = 0
            stress.native.write_json(self.root / "report.json", report)
            stress.native.write_json(self.root / "both" / "run.json", run)
            if old_receipt:
                self.assertEqual(check.analyze(self.root)["sc_overlap"]["cycles_observed"], 20)
            else:
                with self.assertRaisesRegex(ValueError, "does not match replay"):
                    check.analyze(self.root)

    def test_stable_per_slot_bindings_must_also_be_unique(self):
        body = _log(True)
        for key, old, alias in (("cmd", 1, 0), ("fence", 2, 0), ("pool", 2, 1)):
            before = f" {key}={old} "
            with self.subTest(key=key, issue="changed"), self.assertRaisesRegex(ValueError, "binding changed"):
                check._timings(body.replace(before, f" {key}=99999 ", 1), 328, True)
            with self.subTest(key=key, issue="alias"), self.assertRaisesRegex(ValueError, "aliased"):
                check._timings(body.replace(before, f" {key}={alias} "), 328, True)

    def test_other_modes_refused(self):
        for args in (["--images"], ["--cycles", "19"], ["--indirect-recovery"], ["--indirect-readback"],
                     ["--backend", "metal"]):
            with self.subTest(args=args), self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
                stress.main(["--binary", "none", "--backend", "vulkan", "--out", str(self.root),
                             "--switch-timestamps", *args])
