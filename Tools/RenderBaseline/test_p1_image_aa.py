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
from Tools.RenderBaseline.test_p1_stress import stable_log, trace, write_trace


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


    def test_perceptual_envelope_tolerates_jitter_and_catches_bad_blob(self):
        w, h = 64, 64
        base = bytearray(w * h * 3)
        for y in range(h):
            for x in range(w):
                off = (y * w + x) * 3
                base[off] = (x * 4) % 256
                base[off + 1] = (y * 4) % 256
                base[off + 2] = 96
        controls = {name: bytes(base) for name in aa.CONTROLS}
        cal = aa.envelope(controls, extent="64x64", gate="perceptual")
        self.assertTrue(cal["aa_sane"])
        self.assertEqual(cal["gate_mode"], "perceptual")

        # Harmless +-2 LSB jitter on 10 pixels -> passes perceptual gate even though not exact
        jitter = bytearray(base)
        for i in range(10):
            jitter[(i * 19) * 3] = min(255, jitter[(i * 19) * 3] + 2)
        blind = dict.fromkeys(aa.BLIND, bytes(base))
        blind["SC"] = bytes(jitter)
        report = aa.measure(controls, blind, cal["limits"], extent="64x64", gate="perceptual", aa_sane=cal["aa_sane"])
        self.assertEqual(report["status"], "within_perceptual_gate")
        self.assertFalse(report["candidates_vs_fresh_A"]["SC"]["exact"])
        self.assertTrue(report["candidates_vs_fresh_A"]["SC"]["within_gate"])

        # Corrupted 8x8 black block (64 connected outlier pixels) -> fails perceptual gate
        corrupt = bytearray(base)
        for y in range(16, 24):
            for x in range(16, 24):
                off = (y * w + x) * 3
                corrupt[off] = corrupt[off + 1] = corrupt[off + 2] = 0
        blind["SC"] = bytes(corrupt)
        bad = aa.measure(controls, blind, cal["limits"], extent="64x64", gate="perceptual", aa_sane=cal["aa_sane"])
        self.assertEqual(bad["status"], "outside_perceptual_gate")
        self.assertFalse(bad["candidates_vs_fresh_A"]["SC"]["within_gate"])
        self.assertTrue(bad["candidates_vs_fresh_A"]["SC"]["failures"])

        # Unstable controls are rejected explicitly
        unstable = aa.measure(controls, dict.fromkeys(aa.BLIND, bytes(base)), cal["limits"],
                              extent="64x64", gate="perceptual", aa_sane=False)
        self.assertEqual(unstable["status"], "control_unstable")


class AASplit(unittest.TestCase):
    def host(self, command, *, env, cwd, stdout, **kwargs):
        ppm = Path(env["SPONZA_CAPTURE"])
        name = ppm.parent.name
        case = aa.CONTROLS.get(name, name)
        self.calls.append(case)
        if case != "A":
            self.assertEqual(aa.native.digest(self.freeze), self.digest)
        if env.get("PRIMAL_P1_STABLE_COMPACTION") == "1":
            print(stable_log("metal"), file=stdout)
        print("[TestModularPipeline] Loaded 393 meshes\n[TestModularPipeline] Added 393 proxies\n"
              "[MetalSponza] device=Test\n[P1] sc_on_demand requested=1 effective=0 atlas_ledger_live=6 ok\n"
              "[TestModularPipeline] Vulkan-reference sunset IBL wired\n" f"[TestModularPipeline] Loaded 1 lights from {env['PRIMAL_TEST_LIGHT_FILE']}\n"
              f"[OfflineSDFMerger] Loaded cache: {env['PRIMAL_SDF_CACHE_PATH']}\n"
              "[Pipeline] render=1280x720\n[WorldBounceReference] grid=20x12 cosine_samples=256 ok\n"
              "Metal API Validation Enabled\nmeshes=393 albedo=392 normal=392 orm=374\n"
              "clean exit at frame 121\n[TAA] depth reprojection active\nGI content-ready at frame 0\n"
              "[SunContract] {}\n[DDGI_GATHER_BASE] test\n[DDGI_GATHER_RESOLUTION] test\n"
              "[LumenDDGI] Initialized (grid fixture)\n[LumenDDGI] RaySampleMode = 0\n"
              f"[SponzaCapture] saved {ppm}", file=stdout)
        payload = bytearray(1280 * 720 * 3)
        payload[-1] = 1
        if self.candidate_mode == "jitter" and case == "SC":
            payload[0] = 2
            payload[300] = 3
        elif self.candidate_mode == "corrupt_patch" and case == "SC":
            for y in range(20, 32):
                for x in range(20, 32):
                    off = (y * 1280 + x) * 3
                    payload[off] = 200
                    payload[off + 1] = 200
                    payload[off + 2] = 200
        ppm.write_bytes(b"P6\n1280 720\n255\n" + bytes(payload))
        write_trace(Path(env["PRIMAL_P1_TRACE"]), trace("metal", 0, case))
        return subprocess.CompletedProcess(command, 0)

    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.calls = []
        self.candidate_mode = "exact"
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
        self.assertEqual(report["scope"], aa.PERCEPTUAL_SCOPE)
        self.assertEqual(report["status"], "within_perceptual_gate")
        with self.assertRaises(ValueError):
            aa.replay_blind(self.blind, self.freeze, "f" * 64)
        self.assertFalse(aa.read(self.blind / "report.json")["p1_signed_off"])
        self.assertEqual(aa.main(self.verify), 2)
        self.assertEqual(self.calls, ["A"] * 6 + list(aa.BLIND))
        (self.blind / "SC/render.log").write_text("copied log")
        self.assertEqual(aa.main(self.replay), 2)

    def test_default_perceptual_gate_tolerates_jitter_and_rejects_corrupt_patch(self):
        self.candidate_mode = "jitter"
        self.assertEqual(aa.main(self.verify), 0)
        report = aa.read(self.blind / "report.json")
        self.assertEqual(report["status"], "within_perceptual_gate")
        self.assertFalse(report["candidates_vs_fresh_A"]["SC"]["exact"])
        self.assertTrue(report["candidates_vs_fresh_A"]["SC"]["within_gate"])

        corrupt_out = self.blind.parent / "blind-corrupt"
        self.candidate_mode = "corrupt_patch"
        verify_corrupt = ["verify", "--binary", self.inputs["binary"], "--out", str(corrupt_out),
                          "--calibration", str(self.freeze), "--sha256", self.digest]
        self.assertEqual(aa.main(verify_corrupt), 1)
        bad_report = aa.read(corrupt_out / "report.json")
        self.assertEqual(bad_report["status"], "outside_perceptual_gate")
        self.assertFalse(bad_report["candidates_vs_fresh_A"]["SC"]["within_gate"])

    def test_changed_inputs_or_forged_ceiling_stop_before_candidates(self):
        self.assertEqual(aa.main(self.verify[:-1] + ["f" * 64]), 2)
        self.inputs["sha"] = "b" * 40
        self.assertEqual(aa.main(self.verify), 2)
        self.inputs["sha"] = "a" * 40
        info = aa.read(self.freeze)
        info["limits"]["max_outlier_blob"] = 999999
        aa.native.write_json(self.freeze, info)
        self.assertEqual(aa.main(self.verify[:-1] + [aa.native.digest(self.freeze)]), 2)
        self.assertEqual(self.calls, ["A"] * 6)

    def test_legacy_strict_aa_mode_remains_replayable(self):
        strict_cal = self.freeze.parent.parent / "strict-cal"
        strict_blind = self.blind.parent / "strict-blind"
        binary = self.inputs["binary"]
        self.assertEqual(aa.main(["calibrate", "--backend", "metal", "--binary", binary,
                                  "--out", str(strict_cal), "--gate", "strict-aa"]), 0)
        self.freeze = strict_cal / "freeze.json"
        self.digest = aa.native.digest(self.freeze)
        self.assertEqual(aa.read(self.freeze)["scope"], aa.SCOPE)
        self.assertEqual(aa.main(["verify", "--binary", binary, "--out", str(strict_blind),
                                  "--calibration", str(self.freeze), "--sha256", self.digest]), 0)
        _, report = aa.replay_blind(strict_blind, self.freeze, self.digest)
        self.assertEqual(report["status"], "within_aa_only")
        # Mismatched explicit gate flag is rejected
        self.assertEqual(aa.main(["replay", "--out", str(strict_blind), "--calibration", str(self.freeze),
                                  "--sha256", self.digest, "--gate", "perceptual"]), 2)

    def test_stable_order_separate_calibration_and_replay(self):
        self.assertEqual(aa.main(self.verify + ["--stable-order"]), 2)
        self.assertEqual(aa.main(["calibrate", "--backend", "metal", "--binary", self.inputs["binary"],
                                  "--out", str(self.freeze.parent.parent / "bad-combo"),
                                  "--stable-order", "--gate", "perceptual"]), 2)
        self.assertEqual(self.calls, ["A"] * 6)
        self.freeze = self.freeze.parent.parent / "stable-cal" / "freeze.json"
        self.inputs["order_profile"] = aa.order_profile("metal")
        binary = self.inputs["binary"]
        self.assertEqual(aa.main(["calibrate", "--backend", "metal", "--binary", binary,
                                  "--out", str(self.freeze.parent), "--stable-order"]), 0)
        frozen = aa.read(self.freeze)
        self.assertEqual((frozen["scope"], len(frozen["pairs"])), (aa.STABLE_SCOPE, 15))
        self.digest = aa.native.digest(self.freeze)
        common = ["--out", str(self.blind), "--calibration", str(self.freeze), "--sha256", self.digest]
        verify = ["verify", "--binary", binary, *common]
        self.assertEqual(aa.main(verify), 2)
        self.assertEqual(aa.main(verify + ["--stable-order"]), 0)
        self.assertEqual(aa.main(["replay", *common]), 2)
        self.assertEqual(aa.main(["replay", *common, "--stable-order"]), 0)
        self.assertEqual(self.calls, ["A"] * 12 + list(aa.BLIND))
        report = aa.read(self.blind / "report.json")
        self.assertFalse(report["p1_signed_off"])
        self.assertEqual(report["scope"], aa.STABLE_SCOPE)
        self.assertEqual(report["sc_fallback_samples"], ["SC", "both"])
        self.assertEqual(report["scene"]["order_evidence"]["ddgi_history"], "unmeasured")
        with self.assertRaises(ValueError):
            aa.replay_blind(self.blind, self.freeze, self.digest)
        with patch.object(aa, "order_profile", return_value={"script_sha256": {"p1_image_aa.py": "b"*64}}):
            self.assertEqual(aa.main(["replay", *common, "--stable-order"]), 2)
        run = self.blind / "SC/run.json"
        changed = aa.read(run)
        del changed["environment"]["PRIMAL_P1_STABLE_COMPACTION"]
        aa.native.write_json(run, changed)
        self.assertEqual(aa.main(["replay", *common, "--stable-order"]), 2)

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
