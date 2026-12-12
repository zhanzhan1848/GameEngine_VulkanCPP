"""Fault injection for the desktop evidence join. Fixtures never stand in for a native run."""
from contextlib import redirect_stderr
import gzip
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from Tools.RenderBaseline import check_p1_pc as pc
from Tools.RenderBaseline import test_check_page_draw as pages, test_p1_stress as stress, test_render_baseline as baseline


class PCProof(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sha = baseline.TestP1CiMatrixAndAggregate.SHA

    def put(self, name, payload):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload), encoding="utf-8")
        return path

    def gaps(self, **paths):
        result = pc.Audit(self.put("manifest.json", paths), self.sha).run()
        self.assertIs(result["p1_signed_off"], False)
        return result["gaps"]

    def test_missing_and_ambiguous_sources(self):
        groups = {g["where"] for g in self.gaps()}
        for key in ("metal-aa", "vulkan-aa", "ema", "legacy-history", "discard", "metal-shadow", "vulkan-wait",
                    "ci", "recovery", "static", "moving", "sun", "recreate-both", "win-scene/d3d12",
                    "metal-images", "vulkan-page", "vulkan-cycles", "win-player/vulkan"):
            self.assertIn(key, groups)
        with self.assertRaises(ValueError):
            pc.Audit(self.root / "manifest.json", self.sha[:12])
        (self.root / "manifest.json").write_text('{"ci":"a","ci":"b"}', encoding="utf-8")
        with self.assertRaises(ValueError):
            pc.Audit(self.root / "manifest.json", self.sha)

    def test_cli_fails_closed_and_never_replaces_receipt(self):
        out = self.root / "audit.json"
        args = ["--manifest", str(self.put("manifest.json", {})), "--sha", self.sha, "--out", str(out)]
        self.assertEqual(pc.main(args), 1)
        before = out.read_bytes()
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            pc.main(args)
        self.assertEqual(before, out.read_bytes())

    def test_page_provenance_and_raw_replay_are_independent(self):
        path = self.root / "page-draw.log"
        path.write_text(pages.fixture("metal").replace("adapter=GPU", "adapter=Apple M4 Pro")
                        .replace("visible=0", "visible=392"), encoding="utf-8")
        page = dict(sha="a" * 40, backend="metal", adapter=pc.MAC, worktree_dirty=True,
                    status="observed", binary_sha256="1" * 64, log_sha256=pc.native.digest(path), exit_code=0)

        def issues():
            self.put("report.json", page)
            return [g["reason"] for g in self.gaps(**{"metal-page": "."}) if g["where"] == "metal-page"]

        errors = issues()
        self.assertIn("SHA mismatch", errors)
        self.assertTrue(any("dirty" in s for s in errors))
        self.assertTrue(any("ValueError" in s for s in errors))
        page.update(sha=self.sha, worktree_dirty=False, adapter="WARP")
        self.assertIn("page adapter", issues()[0])
        path.write_bytes(b"stale")
        self.assertIn("SHA-256 mismatch", issues()[0])

    def test_image_replay_rejects_stale_readback_and_ledger(self):
        trace, frame = self.root / "p1.jsonl", self.root / "frame.ppm"
        rows = stress.trace("metal", 0, "A")
        stress.write_trace(trace, rows)
        frame.write_bytes(b"P6\n1280 720\n255\n" + bytes(1280 * 720 * 3))
        run = {"image": dict(sha256=pc.native.digest(frame), path=str(frame), extent="1280x720", submitted_frame=121)}
        marker = "saved " + str(frame)
        with self.assertRaisesRegex(ValueError, "confirmation"):
            pc.image(self.root, "metal", "A", run, "saved elsewhere")
        frame.write_bytes(b"tampered")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            pc.image(self.root, "metal", "A", run, marker)
        stress.write_trace(trace, rows[:-1])
        with self.assertRaises(ValueError) as exc:
            pc.image(self.root, "metal", "A", run, marker)
        self.assertNotIn("SHA-256", str(exc.exception))

    def test_windows_status_keeps_both_source_checks_and_exact_output_paths(self):
        adapter = "NVIDIA GeForce GTX 1060 6GB"
        path = self.root / "page-draw.log"
        path.write_text(pages.fixture().replace("adapter=GPU", "adapter=" + adapter), encoding="utf-8")
        r = dict(sha=self.sha, backend="d3d12", adapter=adapter, exit_code=0, status="observed",
                 log_sha256=pc.native.digest(path), binary_sha256="a" * 64,
                 tracked_changes=[], untracked_sources=[], worktree_status=["?? out/", "?? ci-out/"], worktree_dirty=True)
        self.put("report.json", r)
        a = pc.Audit(self.put("manifest.json", {"d3d12-page": "."}), self.sha)
        a.group("d3d12-page", "d3d12", "page")
        self.assertEqual(a.gaps, [])
        self.assertEqual(a.inputs["d3d12-page"]["worktree_status"], r["worktree_status"])
        self.assertTrue(pc.clean_source(dict(r, worktree_dirty=False, worktree_status=[]), True))
        self.assertFalse(pc.clean_source(r, False))
        for key in ("worktree_dirty", "worktree_status", "tracked_changes", "untracked_sources"):
            self.assertFalse(pc.clean_source({k: v for k, v in r.items() if k != key}, True))
        for bad in (dict(worktree_dirty=False), dict(tracked_changes=["Engine/test.cpp"]),
                    dict(untracked_sources=["Engine/untracked.h"]), dict(worktree_status=[]),
                    *(dict(worktree_status=[line]) for line in
                      (" M out/", "?? out", "?? out-old/", "?? out/../Engine/", "?? Engine/", "?? stale.log"))):
            with self.subTest(change=bad):
                self.assertFalse(pc.clean_source({**r, **bad}, True))

    def test_persistent_cmake_trees_require_a_matching_cache(self):
        root = self.root.resolve()
        output = root / "build-winparity"
        (output / "CMakeFiles").mkdir(parents=True)
        status = ["?? build-winparity/", "?? bvh-out/"]
        report = dict(worktree_status=status, worktree_dirty=True, tracked_changes=[], untracked_sources=[])
        self.assertFalse(pc.clean_source(report, True))
        for source, target in ((root.parent, output), (root, output.parent), (root, output)):
            (output / "CMakeCache.txt").write_text(
                f"CMAKE_HOME_DIRECTORY:INTERNAL={source}\nCMAKE_CACHEFILE_DIR:INTERNAL={target}\n", encoding="utf-8")
            report["cmake_outputs"] = pc.native.cmake_outputs(root, status)
            self.assertEqual(pc.clean_source(report, True), source == root and target == output)
        self.assertFalse(pc.clean_source(report, False))
        for bad in ({"build-other": "f" * 64}, {"build-winparity": "not-a-digest"}, {"Engine": "f" * 64}):
            self.assertFalse(pc.clean_source(dict(report, cmake_outputs=bad), True))
        self.assertFalse(pc.clean_source(dict(report, untracked_sources=["Tools/PrimalPlayer/local.cpp"]), True))

    def test_vulkan_page_replay_requires_isolated_test(self):
        path = self.root / "page-draw.log"
        path.write_text(pages.fixture("vulkan").replace("device: GPU", "device: " + pc.MAC)
                        .replace("1/1 Test", "2/3 Test"), encoding="utf-8")
        self.put("report.json", dict(sha=self.sha, backend="vulkan", adapter=pc.MAC, exit_code=0, status="observed",
                                     log_sha256=pc.native.digest(path), binary_sha256="a" * 64, worktree_dirty=False))
        a = pc.Audit(self.put("manifest.json", {"vulkan-page": "."}), self.sha)
        with self.assertRaisesRegex(ValueError, "one successful"):
            a.group("vulkan-page", "vulkan", "page")

    def test_timing_and_debug_binaries_are_separate_but_shaders_match(self):
        paths = {k: k for k in ("vulkan-cycles", "static", "moving", "sun", "vulkan-images")}
        a = pc.Audit(self.put("manifest.json", paths), self.sha)
        shaders = {"Engine/Graphics/Vulkan/shaders/Debug/Foo.spv": "3" * 64}
        digest = hashlib.sha256(json.dumps({"Debug/Foo.spv": "3" * 64}, sort_keys=True).encode()).hexdigest()
        profile = dict(sha=self.sha, worktree_dirty=False, phase="P1", model_sha256=pc.MODEL,
                       lights_sha256=pc.win.SUN_SHA, sdf_sha256=pc.SDF)
        with patch.object(a, "replay_runs"), patch.object(pc.timing, "verify_series", return_value={}):
            for role, scope, binary in (("cycles", "native_sponza_switch_stress", "1"),
                                        ("images", "native_sponza_rgb8", "2")):
                key = "vulkan-" + role
                path = self.put(key + "/shader-inputs.json", shaders)
                self.put(key + "/report.json", dict(profile, binary_sha256=binary * 64, scope=scope,
                         status="observed", backend="vulkan", shader_inputs_sha256=pc.native.digest(path)))
                a.group(key, "vulkan", role)
            self.assertEqual(a.gaps.pop()["reason"], "inconsistent vulkan Sponza binary")
            for key, binary, manifest in (("static", "a", digest), ("moving", "b", digest), ("sun", "a", "f" * 64)):
                self.put(key + "/report.json", dict(profile, binary_sha256=binary * 64,
                                                    vulkan_shader_manifest_sha256=manifest))
                a.group(key, "vulkan", "timing")
        self.assertEqual(a.gaps, [dict(where="moving", reason="inconsistent vulkan timing Sponza binary"),
                                  dict(where="sun", reason="inconsistent Vulkan SPIR-V")])

    def test_vulkan_cannot_inherit_metal_fallback(self):
        audit = pc.Audit(self.put("manifest.json", {}), self.sha)
        run = dict(case="both", returncode=0, status="fallback_observed",
                   environment=dict(PRIMAL_P1_SC="1", PRIMAL_P1_NANITE="1"))
        self.put("both/run.json", run)
        with self.assertRaisesRegex(ValueError, "unexpected fallback"):
            audit.replay_runs({"runs": {"both": run}}, self.root, "vulkan", "cycles", "vulkan-cycles", {}, False)

    def test_corrupted_or_escaping_archived_payload_is_rejected(self):
        name = "linear/frame-1/test.raw"
        self.put("linear/frame-1/capture.json", {})
        row = dict(path=name, bytes=4, sha256="a" * 64, object="objects/" + "a" * 64 + ".gz")
        (self.root / "objects").mkdir()
        (self.root / row["object"]).write_bytes(gzip.compress(b"fake"))
        for path, message in ((name, "SHA-256"), ("linear/frame-1/../../escape.raw", "invalid raw")):
            self.put("raw-manifest.json", dict(verified=True, files=[dict(row, path=path)]))
            with self.assertRaisesRegex(ValueError, message), pc.captures(self.root, "linear"):
                self.fail("accepted bad archived payload")
        self.assertFalse((self.root / name).exists())

    def test_dispatch_replays_original_receipts_and_detects_tamper(self):
        # Exercise the repository's own P1 Windows and browser fault fixtures.
        source = baseline.TestP1CiMatrixAndAggregate()
        web = baseline.retarget_webgpu_receipt_as_p1(source._browser_source(), sha=self.sha, run_id="run-001")
        rows = source._p1_software_receipts() + [source._windows(), web]
        run = dict(event="workflow_dispatch", headSha=self.sha, headBranch=pc.BRANCH, conclusion="success", databaseId=1234)
        self.put("run.json", run)
        for r in rows:
            r["identity"]["run_id"] = "1234"
            self.put("receipts/" + r["job"] + ".json", r)
        matrix = pc.expected_matrix.build_expected_matrix(sha=self.sha, baseline_phase="P1", run_id="1234")
        self.put("expected-matrix.json", matrix)
        report = pc.aggregate.aggregate_reports(matrix, rows)
        self.put("aggregate-report.json", report)
        self.assertFalse(report["p1_signed_off"])
        self.assertFalse(any(g["where"] == "ci" for g in self.gaps(ci=".")))
        self.put("run.json", dict(run, event="push"))
        with self.assertRaisesRegex(ValueError, "manual CI"):
            pc.manual(self.root, self.sha)
        self.put("run.json", run)
        rows[2]["probes"]["nanite_log"] = "Passed"
        self.put("receipts/p1-windows-gpu.json", rows[2])
        with self.assertRaisesRegex(ValueError, "incomplete"):
            pc.manual(self.root, self.sha)
        self.put("expected-matrix.json", dict(matrix, jobs=matrix["jobs"][:2]))
        with self.assertRaisesRegex(ValueError, "matrix"):
            pc.manual(self.root, self.sha)


if __name__ == "__main__":
    unittest.main()
