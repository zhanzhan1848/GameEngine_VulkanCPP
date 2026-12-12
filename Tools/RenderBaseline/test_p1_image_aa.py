"""CPU-only tests. Synthetic hosts exercise collection, freezing and raw replay."""
import contextlib
import hashlib
import io
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from Tools.RenderBaseline import p1_image_aa as aa
from Tools.RenderBaseline.test_p1_stress import trace, write_trace


def pixels(delta):
    return b"\0\0\0\1\0" + bytes([delta])


class AABounds(unittest.TestCase):
    def test_pairwise_limits_and_exact_status(self):
        controls = {name: pixels(index) for index, name in enumerate(aa.CONTROLS)}
        pairs = aa.envelope(controls)
        self.assertEqual(len(pairs["pairs"]), 15)
        self.assertEqual(pairs["limits"]["max_abs"], 5)
        blind = dict.fromkeys(aa.BLIND, pixels(0))
        blind["SC"] = pixels(5)
        report = aa.measure(controls, blind, pairs["limits"])
        self.assertEqual(report["status"], "within_aa_only")
        self.assertFalse(report["candidates_vs_fresh_A"]["SC"]["exact"])
        blind["SC"] = pixels(6)
        self.assertEqual(aa.measure(controls, blind, pairs["limits"])["status"], "outside_aa")
        blind["A"] = pixels(7)
        self.assertEqual(aa.measure(controls, blind, pairs["limits"])["status"], "control_drift")
        with self.assertRaises(ValueError):
            aa.envelope(blind)

    def test_identical_controls_freeze_zero(self):
        controls = dict.fromkeys(aa.CONTROLS, pixels(0))
        limits = aa.envelope(controls)["limits"]
        self.assertFalse(any(limits.values()))
        blind = dict.fromkeys(aa.BLIND, pixels(0))
        blind["both"] = pixels(1)
        self.assertEqual(aa.measure(controls, blind, limits)["status"], "outside_aa")
        del blind["Nanite"]
        with self.assertRaises(ValueError):
            aa.measure(controls, blind, limits)


class AASplit(unittest.TestCase):
    def host(self, command, *, env, cwd, stdout, **kwargs):
        ppm = Path(env["SPONZA_CAPTURE"])
        name = ppm.parent.name
        case = aa.CONTROLS.get(name, name)
        self.calls.append(case)
        if case != "A":
            self.assertEqual(aa.native.digest(self.freeze), self.digest)
        print("[TestModularPipeline] Loaded 393 meshes\n[TestModularPipeline] Added 393 proxies\n"
              "[MetalSponza] device=Test\n[P1] sc_on_demand requested=1 effective=0 atlas_ledger_live=6 ok\n"
              f"[TestModularPipeline] Loaded 1 lights from {env['PRIMAL_TEST_LIGHT_FILE']}\n"
              f"[OfflineSDFMerger] Loaded cache: {env['PRIMAL_SDF_CACHE_PATH']}\n"
              "[Pipeline] render=1280x720\n[WorldBounceReference] grid=20x12 cosine_samples=256 ok\n"
              "Metal API Validation Enabled\nmeshes=393 albedo=392 normal=392 orm=374\n"
              "clean exit at frame 121\n[TAA] depth reprojection active\nGI content-ready at frame 0\n"
              "[SunContract] {}\n[DDGI_GATHER_BASE] test\n[DDGI_GATHER_RESOLUTION] test\n"
              "[LumenDDGI] Initialized (grid fixture)\n[LumenDDGI] RaySampleMode = 0\n"
              f"[SponzaCapture] saved {ppm}", file=stdout)
        ppm.write_bytes(b"P6\n1280 720\n255\n" + b"\0" * (1280 * 720 * 3 - 1) + b"\1")
        write_trace(Path(env["PRIMAL_P1_TRACE"]), trace("metal", 0, case))
        return subprocess.CompletedProcess(command, 0)

    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.calls = []
        self.freeze = root / "cal/freeze.json"
        self.blind = root / "blind"
        binary = str(root / aa.EXE["metal"])
        self.inputs = dict(backend="metal", binary=binary, sha="a" * 40, shaders={"a": "a" * 64},
                           assets={"Sponza.model": "", "Sponza_global_sdf.v3.cache": hashlib.sha256(b"x").hexdigest()})
        stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        stack.enter_context(contextlib.redirect_stderr(io.StringIO()))
        stack.enter_context(patch.object(aa, "inputs", return_value=self.inputs))
        stack.enter_context(patch.object(aa.native, "prepare_v5_assets", side_effect=lambda a, b, c: b.write_bytes(b"x")))
        stack.enter_context(patch.object(aa.stress.subprocess, "run", side_effect=self.host))
        self.assertEqual(aa.main(["calibrate", "--backend", "metal", "--binary", binary,
                                  "--out", str(self.freeze.parent)]), 0)
        self.assertEqual(self.calls, ["A"] * 6)
        self.digest = aa.native.digest(self.freeze)
        common = ["--out", str(self.blind), "--calibration", str(self.freeze), "--sha256", self.digest]
        self.verify = ["verify", "--binary", binary, *common]
        self.replay = ["replay", *common]

    def test_replay_cannot_collect_or_sign_off(self):
        self.assertEqual(aa.main(self.verify), 0)
        self.assertEqual(aa.main(self.replay), 0)
        fixed, report = aa.replay_blind(self.blind, self.freeze, self.digest)
        self.assertEqual(fixed, self.inputs)
        self.assertEqual(report["status"], "within_aa_only")
        with self.assertRaises(ValueError):
            aa.replay_blind(self.blind, self.freeze, "f" * 64)
        self.assertFalse(aa.read(self.blind / "report.json")["p1_signed_off"])
        self.assertEqual(aa.main(self.verify), 2)
        self.assertEqual(self.calls, ["A"] * 6 + list(aa.BLIND))
        (self.blind / "SC/render.log").write_text("copied log")
        self.assertEqual(aa.main(self.replay), 2)

    def test_changed_inputs_or_forged_ceiling_stop_before_candidates(self):
        self.assertEqual(aa.main(self.verify[:-1] + ["f" * 64]), 2)
        self.inputs["sha"] = "b" * 40
        self.assertEqual(aa.main(self.verify), 2)
        self.inputs["sha"] = "a" * 40
        info = aa.read(self.freeze)
        info["limits"]["max_abs"] = 255
        aa.native.write_json(self.freeze, info)
        self.assertEqual(aa.main(self.verify[:-1] + [aa.native.digest(self.freeze)]), 2)
        self.assertEqual(self.calls, ["A"] * 6)

    def test_reused_evidence_and_mixed_sets_rejected(self):
        cal = self.freeze.parent
        (cal / "SC").mkdir()
        self.assertEqual(aa.main(self.verify), 2)
        (cal / "SC").rmdir()
        ppm = cal / "control-1/frame.ppm"
        (cal / "control-2/frame.ppm").unlink()
        (cal / "control-2/frame.ppm").hardlink_to(ppm)
        self.assertEqual(aa.main(self.verify), 2)
        self.assertEqual(self.calls, ["A"] * 6)
