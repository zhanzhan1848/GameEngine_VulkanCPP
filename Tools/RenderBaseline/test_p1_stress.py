"""CPU-only regression checks for the P1 switch and image evidence collector."""

from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from Tools.RenderBaseline import run_p1_stress as stress


def trace(backend="vulkan", cycles=1, case="both"):
    """Generate host-shaped ledger transitions separately from the collector."""
    rows, handles = [], {"sc": [], "nanite": []}
    serial = generation = completed = 0
    frame = cycle = step = 0
    sc, nanite = stress.native.CASES[case]
    atlas = backend == "metal" or not sc
    rounds = 8 + 10 * cycles if cycles else stress.IMAGE_WARMUP + 1

    def resize(owner, count, size):
        nonlocal serial, generation
        if len(handles[owner]) == count:
            return
        for identity in handles[owner]:
            for kind in (4, 5):
                rows.append(dict(identity, kind=kind, ticket=completed, frame=frame))
        handles[owner].clear()
        if owner == "nanite" and count:
            generation += 1
        for _ in range(count):
            serial += 1
            identity = dict(phase="P1", event="resource", owner=owner, id=serial, frame=frame, slot=0,
                            rhi_backing=serial + 100, generation=serial, bytes=size, queue="graphics")
            handles[owner].append(identity)
            rows.append(dict(identity, kind=0, ticket=0))

    def snapshot(event):
        stats = {}
        for owner, objects in handles.items():
            size = sum(item["bytes"] for item in objects)
            stats[owner] = dict(live_handles=len(objects), live_bytes=size, retiring_handles=0,
                                retiring_bytes=0, peak_in_flight_bytes=268435456, create_failures=0)
        rows.append(dict(phase="P1", event=event, frame=frame, ticket=frame, completed_ticket=completed,
                         cycle=cycle, step=step, debug_view=21 if cycle and step in (0, 2) else 0,
                         render_scale=0.75 if step == 6 else 1,
                         sc_requested=sc, sc_effective=sc and step != 6 and backend == "vulkan",
                         nanite_requested=nanite, nanite_effective=nanite, pool_generation=generation,
                         page_requests=0, page_allocations=0, page_draws=0, page_fallbacks=0, **stats))

    resize("sc", 6 if atlas else 0, 33554432)
    resize("nanite", 0 if nanite else 1, 268435456)
    snapshot("initialized")
    for frame in range(1, rounds + 1):
        if cycles and frame > 8:
            cycle, step = 1 + (frame - 9) // 10, (frame - 9) % 10
            sc = nanite = step != 4
            atlas = step != 6 and (backend == "metal" or step in (0, 2, 4))
            resize("sc", 6 if atlas else 0, 33554432)
            resize("nanite", 1 if step == 4 else 0, 268435456)
        snapshot("submitted")
        completed = frame
        snapshot("completed")
        if cycle and step == 9:
            snapshot("cycle_drained")
    resize("sc", 0, 0)
    resize("nanite", 0, 0)
    snapshot("drained")
    return rows


def write_trace(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


class TestP1Stress(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_twenty_cycles_and_metal_fallback(self):
        for backend, count in (("vulkan", 0), ("metal", 6)):
            path = self.root / "stress.jsonl"
            write_trace(path, trace(backend, 20))
            result = stress.read_stress_trace(path, backend, 20)
            self.assertEqual(result["last_ticket"], 208)
            self.assertEqual(result["sc_fallback"], backend == "metal")
            self.assertEqual(len(result["cycles"]), 20)
            for i, cycle in enumerate(result["cycles"], 1):
                self.assertEqual(cycle["completed_ticket"], 8 + i * 10)
                self.assertEqual(cycle["pool_generation"], i)
                self.assertEqual(cycle["drained"]["sc"]["live_handles"], count)
                self.assertEqual(cycle["drained"]["nanite"]["live_handles"], 0)

    def test_rejects_bad_schedules_resource_events_or_completion(self):
        for event, selector, change in (
            ("submitted", {"frame": 8}, {"cycle": 1}),
            ("submitted", {"frame": 9}, {"debug_view": 0}),
            ("submitted", {"frame": 10}, {"step": 2}),
            ("submitted", {"frame": 13}, {"nanite_effective": True}),
            ("submitted", {"frame": 14}, {"pool_generation": 0}),
            ("submitted", {"frame": 15}, {"render_scale": 1}),
            ("submitted", {"frame": 16}, {"render_scale": 0.75}),
            ("submitted", {"frame": 17}, {"ticket": 18}),
            ("submitted", {"frame": 18}, {"sc_effective": False}),
            ("submitted", {"frame": 18}, {"page_draws": 1}),
            ("submitted", {"frame": 9}, {"sc": {}}),
            ("submitted", {"frame": 9}, {"phase": "P0"}),
            ("resource", {"kind": 0}, {"kind": 1}),
            ("resource", {"kind": 4}, {"ticket": 99}),
            ("resource", {"kind": 5}, {"generation": 99}),
            ("resource", {"kind": 0}, {"queue": "copy"}),
            ("completed", {"frame": 18}, {"completed_ticket": 17}),
            ("cycle_drained", {}, {"completed_ticket": 17}),
            ("cycle_drained", {}, {"event": "drain_failed"}),
            ("drained", {}, {"event": "shutdown_failed"}),
        ):
            rows = trace()
            next(r for r in rows if r["event"] == event and selector.items() <= r.items()).update(change)
            with self.subTest(event=event, selector=selector, change=change), self.assertRaises(ValueError):
                self.parse(rows)
        for event in ("initialized", "submitted", "resource", "completed", "cycle_drained", "drained"):
            with self.subTest(missing=event), self.assertRaises(ValueError):
                self.parse([r for r in trace() if r["event"] != event])

    def parse(self, rows):
        path = self.root / "stress.jsonl"
        write_trace(path, rows)
        return stress.read_stress_trace(path, "vulkan", 1)

    def test_rejects_leaked_or_missing_allocations_and_failure(self):
        for event, field in (("submitted", "live_bytes"), ("cycle_drained", "retiring_handles"),
                             ("initialized", "create_failures"), ("drained", "retiring_bytes")):
            rows = trace()
            next(r for r in rows if r["event"] == event)["sc"][field] += 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.parse(rows)
        rows = trace()
        for row in rows:
            if row["event"] != "resource":
                row["sc"]["live_handles"] = row["sc"]["live_bytes"] = 0
        with self.assertRaises(ValueError):
            self.parse([r for r in rows if r.get("owner") != "sc"])

    def test_rgb8_parser_and_error(self):
        path = self.root / "image.ppm"
        header = b"P6\n2 1\n255\n"
        pixels = b"\n\0\0\0\0 "
        path.write_bytes(header + pixels)
        self.assertEqual(stress.read_ppm(path, "2x1"), pixels)
        self.assertEqual(stress.rgb_error(pixels, pixels)["different_pixels"], 0)
        error = stress.rgb_error(pixels, b"\n\0\0\0\0&")
        self.assertEqual((error["different_pixels"], error["max_abs"], error["mae"]), (1, 6, 1))
        self.assertAlmostEqual(error["rmse"], 6**0.5)
        for content in (header + pixels[:-1], header + pixels + b"\n", header + b"abcabc", b"P5\n" + pixels):
            path.write_bytes(content)
            with self.assertRaises(ValueError):
                stress.read_ppm(path, "2x1")

    def test_cli_guards(self):
        args = ["--binary", "test", "--backend", "metal", "--out", str(self.root)]
        for extra in (["--cycles", "0"], ["--cycles", "21"], ["--cycles", "1", "--images"], ["--timeout", "-1"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                stress.main(args + extra)
        (self.root / "existing").write_text("preserve")
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            stress.main(args)
        self.assertEqual((self.root / "existing").read_text(), "preserve")

    def run_fixture(self, backend, out, images=False, problem=""):
        target = self.root / out
        binary = self.root / "host"
        binary.write_bytes(b"fixture")
        (self.root / "Sponza_global_sdf.v3.cache").write_bytes(b"sdf")
        real_digest = stress.native.digest

        def digest(path):
            if path.name == "Sponza.model":
                return "b0c1f2d5e583508aab922c6e4c2c38cf2a564f952709f45827ac10d4c4757390"
            if path == stress.native.V5_SUN:
                return "df6ba380d50ca544e32bb7b74e4bee5d8378904b5c9bbf49e000b85da1b0f5a5"
            return real_digest(path)

        def fake_host(command, *, env, cwd, stdout, stderr, timeout):
            self.assertEqual(env["SPONZA_MAX_FRAMES"], "121" if images else "18")
            self.assertNotIn("PRIMAL_P1_PAGE_DRAW", env)
            trace_file = Path(env["PRIMAL_P1_TRACE"])
            name = trace_file.parent.name
            lights = env["PRIMAL_TEST_LIGHT_FILE"]
            if backend == "vulkan":
                width, height = 1920, 1080
                print("[Part30.4] Loaded 2 meshes from Sponza.model\n[Part30.4] Scene proxies: 2\n"
                      "[VulkanDevice] Picked physical device: Test\n"
                      f"[WorldLightFixture] loaded lights=1 file={lights}\n"
                      "[WorldGI.NativeExtent] image=1920x1080 desc=1920x1080\n[Pipeline] render=1920x1080\n"
                      "[WorldBounceReference] grid=30x17 cosine_samples=256 ok", file=stdout)
            else:
                width, height = 1280, 720
                print("[TestModularPipeline] Loaded 2 meshes\n[TestModularPipeline] Added 2 proxies\n"
                      "[MetalSponza] device=Test\n[P1] sc_on_demand requested=1 effective=0 atlas_ledger_live=6 ok\n"
                      f"[TestModularPipeline] Loaded 1 lights from {lights}\n[Pipeline] render=1280x720\n"
                      "[WorldBounceReference] grid=20x12 cosine_samples=256 ok", file=stdout)
            print(f"[OfflineSDFMerger] Loaded cache: {env['PRIMAL_SDF_CACHE_PATH']}", file=stdout)
            if images:
                self.assertNotIn("PRIMAL_P1_CYCLES", env)
                self.assertNotIn("SPONZA_TIMING_ONLY", env)
                self.assertEqual(env["SPONZA_CAPTURE_FRAME"], "120" if backend == "vulkan" else "121")
                path = Path(env["SPONZA_CAPTURE"])
                payload = b"\x02" if problem == "difference" and name == "both" else b"\x01"
                if problem != "missing":
                    path.write_bytes(f"P6\n{width} {height}\n255\n".encode() +
                                     b"\0" * (3 * width * height - 1) + payload)
                print((f"[DEBUG] Frame 120 captured to {path} ({width}x{height})" if backend == "vulkan"
                       else f"[SponzaCapture] saved {path}"), file=stdout)
            else:
                self.assertEqual(env["PRIMAL_P1_CYCLES"], "1")
                self.assertNotIn("SPONZA_CAPTURE", env)
                self.assertNotIn("SPONZA_CAPTURE_FRAME", env)
            print(problem, file=stdout)
            write_trace(trace_file, trace(backend, 0 if images else 1, name))
            return subprocess.CompletedProcess(command, 0)

        argv = ["--binary", str(binary), "--backend", backend, "--asset-dir", str(self.root),
                "--shader-root", str(self.root), "--out", str(target)] + (["--images"] if images else ["--cycles", "1"])
        with patch.object(stress.native, "git", side_effect=["a" * 40, ""]), \
             patch.object(stress.native, "shader_inputs", return_value={"shader": "1" * 64}), \
             patch.object(stress.native, "digest", side_effect=digest), \
             patch.dict(os.environ, PRIMAL_P1_PAGE_DRAW="1", PRIMAL_P1_CYCLES="9", SPONZA_TIMING_ONLY="1",
                        SPONZA_CAPTURE="stale", SPONZA_CAPTURE_FRAME="4"), \
             patch.object(stress.subprocess, "run", side_effect=fake_host) as host, \
             redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            code = stress.main(argv)
        self.assertEqual(host.call_count, 4 if images else 1)
        self.assertFalse((target / "v5-sdf.cache").exists())
        report = json.loads((target / "report.json").read_text())
        self.assertFalse(report["p1_signed_off"])
        return code, report

    def test_process_modes_and_log_failures(self):
        for backend in ("vulkan", "metal"):
            code, report = self.run_fixture(backend, backend)
            self.assertEqual(code, 0)
            self.assertEqual(report["status"], "observed" if backend == "vulkan" else "fallback_observed")
            code, report = self.run_fixture(backend, backend + "-images", True)
            self.assertEqual(code, 0)
            self.assertEqual(len(report["candidate_vs_A_rgb8"]), 3)
            self.assertEqual(len({r["image"]["sha256"] for r in report["runs"].values()}), 1)
        for index, error in enumerate(("VUID-vkCmdDraw-1234", "ERROR validation", "VK_ERROR_DEVICE_LOST",
                                       "Device removed", "MTLCommandBufferErrorDomain")):
            code, report = self.run_fixture("vulkan", f"bad-{index}", problem=error)
            self.assertEqual((code, report["status"]), (1, "failed"))

    def test_missing_and_mismatched_image(self):
        code, report = self.run_fixture("metal", "missing", True, "missing")
        self.assertEqual((code, report["status"]), (1, "failed"))
        self.assertNotIn("candidate_vs_A_rgb8", report)
        code, report = self.run_fixture("metal", "different", True, "difference")
        self.assertEqual((code, report["status"]), (1, "differences_observed"))
        self.assertEqual(report["candidate_vs_A_rgb8"]["both"]["different_pixels"], 1)


if __name__ == "__main__":
    unittest.main()
