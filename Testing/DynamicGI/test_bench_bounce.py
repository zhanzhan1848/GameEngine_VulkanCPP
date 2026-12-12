"""CPU-only replay for the Vulkan P1 timing driver. Never launches the engine."""

from contextlib import redirect_stderr, redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from Testing.DynamicGI import bench_bounce as bench
from Tools.RenderBaseline import run_p1_native as native


def timing_lines():
    for frame in range(120, 720):
        yield (f"[FRAME_TIMING] frame={frame} timing_only=1 interval_ms=19 submit_ms=0.4 endframe_ms=0.1 "
               "render_cpu_ms=2 fence_ms=0.5 acquire_ms=0.2 acquire_ok=1 fence_valid=1")
        yield f"[DDGI_FAR_FRAME] native_frame={frame} near_count=220 far_count=0 far_policy=false"
        for name in ("FrameCommandBuffer", "WorldBounceReference"):
            yield (f"[VK_PASS_TIMESTAMP_AUDIT] source_frame={frame} pass={name} "
                   "occurrence=0 elapsed_ns=11500000 status=accepted")
    for tick in range(120, 721):
        yield f"[WorldGI.Displayed] id={tick} actual_ns={tick * 20000000}"


class TestP1Timing(unittest.TestCase):
    def test_plan_is_independent_aa_then_exactly_two_rounds_for_each_candidate(self):
        self.assertEqual(bench.p1_plan("A"), [("aa-1", "A"), ("aa-2", "A")])
        plan = bench.p1_plan("all")
        self.assertEqual(len(set(folder for folder, _ in plan)), 26)
        self.assertEqual([name for _, name in plan], ["A", "A"] + sum(
            (["A", b, b, "A"] * 2 for b in ("SC", "Nanite", "both")), []))
        windows = [{"case": case, "p95_ms": {"gpu": ms}}
                   for (_, case), ms in zip(bench.p1_plan("SC"), (10, 11, 10, 11, 11, 10, 10, 8, 8, 10))]
        first, second = bench.p1_comparisons(windows)["SC"]
        self.assertFalse(first["gpu"]["outside_aa_spread"])
        self.assertTrue(second["gpu"]["outside_aa_spread"])
        self.assertAlmostEqual(second["gpu"]["delta_pct"], -20)

    def test_measured_window_rejects_dropped_duplicate_and_nonfinite_samples(self):
        lines = list(timing_lines())
        def valid(data):
            return bench.read_measurements(data, 723, ["FrameCommandBuffer", "WorldBounceReference"],
                                           strict=True)["valid_frame_window"]
        self.assertTrue(valid(lines))
        for altered in (lines[1:], lines[:2] + lines[3:], lines + [lines[0]], lines + [lines[2]],
                        [lines[0].replace("render_cpu_ms=2", "render_cpu_ms=nan"), *lines[1:]],
                        [lines[0].replace("fence_valid=1", "fence_valid=0"), *lines[1:]],
                        lines + ["[VK_PASS_TIMESTAMP_AUDIT] status=capacity_overflow"]):
            self.assertFalse(valid(altered))

    def drive(self, root, options, mutate=lambda text: text, overlaps=()):
        shader = root / "Engine/Graphics/Vulkan/shaders/test.spv"
        shader.parent.mkdir(parents=True, exist_ok=True)
        for path in (root / "host", root / "Sponza.model", shader):
            path.write_bytes(b"fixture")
        calls = []

        class Host:
            pid = 123
            returncode = None

            def __init__(self, command, *, cwd, env, stdout, stderr):
                calls.append(env)
                sc, nanite = env.get("PRIMAL_P1_SC"), env.get("PRIMAL_P1_NANITE")
                switch = (f"[P1] sc_requested={sc} sc_effective={sc} "
                          f"nanite_requested={nanite} nanite_effective={nanite}")
                lines = [
                    "[VulkanDevice] Picked physical device: Apple M4 Pro",
                    "[VulkanDevice] Driver: driver_id=14 name=MoltenVK",
                    "[VulkanDevice] Initialized (validation disabled).", "[P1] validation=0 timing=1",
                    "[Part30.4] Loaded 3 meshes from Sponza.model", "[Part30.4] Scene proxies: 3",
                    "[WorldGI.NativeExtent] image=1920x1080 desc=1920x1080", "[Pipeline] render=1920x1080",
                    "[WorldBounceReference] grid=30x17 cosine_samples=256 material=owner_card",
                    f"[WorldLightFixture] loaded lights=1 file={env.get('PRIMAL_TEST_LIGHT_FILE')}",
                    f"[OfflineSDFMerger] Loaded cache: {env.get('PRIMAL_SDF_CACHE_PATH')} (108 MB)",
                    switch, switch, *timing_lines(), f"clean exit at frame {env['SPONZA_MAX_FRAMES']}",
                ]
                if env.get("SPONZA_CAM_SCRIPT") == "1":
                    lines.extend(f"[CamScript] frame={frame} phase={i}"
                                 for i, frame in enumerate((120, 240, 300, 360), 1))
                stdout.write(mutate("\n".join(lines)))

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def poll(self):
                return self.returncode

            def wait(self, timeout):
                self.returncode = 0

        def fixtures(scene, cache, report):
            cache.write_bytes(b"sdf")
            report.update(sdf_sha256=native.digest(cache), lights_sha256=native.digest(native.V5_SUN))

        args = [str(root / "out"), "--binary", str(root / "host"), "--shader-root", str(root), *options]
        if "--p1-case" in options:
            args.extend(["--asset-dir", str(root)])
        with patch.object(native, "git", side_effect=["b" * 40, ""]), \
                patch.object(native, "prepare_v5_assets", side_effect=fixtures), \
                patch.object(bench.subprocess, "Popen", Host), patch.object(bench, "ROOT", root), \
                patch.object(bench, "other_engine_processes", return_value=list(overlaps)), \
                patch.dict(bench.os.environ, {"PRIMAL_P1_TRACE": "should_not_write", "PRIMAL_P1_SC": "1"}), \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = bench.main(args)
        return code, calls

    def test_capture_reuses_legacy_parser_and_separates_traffic_from_gpu_completion(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            code, calls = self.drive(root, ["--p1-case", "SC", "--moving-camera"])
            result = json.loads((root / "out/report.json").read_text())
            self.assertEqual(code, 0, result.get("reason"))
            self.assertEqual(len(calls), 10)
            self.assertTrue(all("PRIMAL_P1_TRACE" not in env and env["PRIMAL_P1_TIMING"] == "1"
                                and env["SPONZA_CAM_SCRIPT"] == "1" for env in calls))
            self.assertEqual(result["trajectory"], "moving")
            self.assertEqual(result["aa_spread_ms"]["gpu"], 0)
            self.assertEqual(result["windows"][0]["p95_ms"], {"cpu": 2, "gpu": 11.5, "bounce": 11.5, "present": 20})
            self.assertFalse(result["p1_signed_off"])
            self.assertFalse((root / "out/v5-sdf.cache").exists())
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "EngineTest/assets").mkdir(parents=True)
            (root / "EngineTest/assets/Sponza.model").write_bytes(b"fixture")
            code, calls = self.drive(root, ["--mode", "legacy", "--frames", "124"])
            self.assertIsNone(code)
            self.assertNotIn("PRIMAL_P1_TIMING", calls[0])
            self.assertNotIn("PRIMAL_P1_SC", calls[0])
            self.assertEqual(json.loads((root / "out/metrics.json").read_text())["expected"], 1)

    def test_missing_strategy_display_or_exclusivity_retains_failed_window(self):
        for marker, overlaps in (("sc_effective=1", ()), ("validation=0 timing=1", ()),
                                 ("[WorldGI.Displayed] id=250 ", ()), ("source_frame=123 ", ()),
                                 ("", ("456 TestModularPipeline",))):
            with self.subTest(marker=marker), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                code, calls = self.drive(root, ["--p1-case", "SC", "--p1-single"],
                                         lambda text: text.replace(marker, "missing ", 1), overlaps)
                result = json.loads((root / "out/report.json").read_text())
                self.assertEqual(code, 1)
                self.assertEqual(result["status"], "failed")
                self.assertIn("reason", result)
                self.assertEqual(len(calls), 1)
                self.assertTrue((root / "out/single-SC/render.log").is_file())
                self.assertNotIn("comparisons", result)


if __name__ == "__main__":
    unittest.main()
