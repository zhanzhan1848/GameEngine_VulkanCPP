"""Fault injection for the desktop evidence join. Fixtures never stand in for a native run."""
from contextlib import redirect_stderr
from copy import deepcopy
import gzip
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from Tools.RenderBaseline import check_p1_pc as pc, test_d3d12_page_audit as compute, test_d3d12_twin_audit as reads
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

    def page_fixture(self):
        adapter = "NVIDIA GeForce GTX 1060 6GB"
        path = self.root / "page-draw.log"
        log = pages.fixture().replace("adapter=GPU", "adapter=" + adapter) + "\n" + compute.sample()
        path.write_bytes(log.replace("\n", "\r\n").encode())
        r = dict(sha=self.sha, backend="d3d12", adapter=adapter, exit_code=0, status="observed",
                 info_queue=pc.native.d3d12_validation(path.read_text()),
                 log_sha256=pc.native.digest(path), binary_sha256="a" * 64,
                 tracked_changes=[], untracked_sources=[], worktree_status=["?? out/", "?? ci-out/"], worktree_dirty=True)
        self.put("report.json", r)
        reflections = {}
        for i, name in enumerate(sorted(set(pc.page.SEQUENCE)), 1):
            _, entries = compute.resolve("CS", i, i)
            reflections[name] = dict(stage="CS", bytes=i, fnv64=i, sha256=f"{i:064x}", dump_sha256="f" * 64,
                                     bindings=[dict(e, name=f"slot{j}") for j, e in enumerate(entries)])
        receipt = dict(status="observed", scope="D3D12 Nanite page compute submissions", log_sha256=r["log_sha256"],
                       compiler="DXC", manifest_sha256="b" * 64, reflections=reflections,
                       dispatches=pc.page.inspect(log, compute.resolve))
        self.put("page-audit.json", receipt)
        return r, receipt

    def replay_page(self):
        a = pc.Audit(self.put("manifest.json", {"d3d12-page": "."}), self.sha)
        a.group("d3d12-page", "d3d12", "page")
        return a

    def test_page_replays_submissions_and_links_windows_inventory(self):
        r, receipt = self.page_fixture()
        audit = self.replay_page()
        proof = audit.inputs["d3d12-page"]["page_audit"]
        self.assertEqual((proof["dispatches"], proof["fences"], len(proof["shader_inputs"])), (28, 17, 9))
        self.assertFalse(proof["reflection_recomputed"])
        self.assertEqual(proof["log_sha256"], r["log_sha256"])
        self.assertEqual(proof["report_sha256"], pc.native.digest(self.root / "page-audit.json"))
        scene = deepcopy(proof["shader_inputs"])
        scene[pc.page.CULL[5]]["sha256"] = "e" * 64
        other = deepcopy(receipt["reflections"][pc.page.CULL[5]])
        other["bindings"].pop()
        shared = pc.page_reflections({pc.page.CULL[5]: other})
        audit.bind_dxil(dict(proof, compiler="other", manifest_sha256="c" * 64, page_reflections=shared), scene, "scene")
        self.assertEqual({g["reason"] for g in audit.gaps}, {"inconsistent " + s for s in (
            "DXC manifest", "DXC compiler", "D3D12 page shaders", "DXC reflection for " + pc.page.CULL[5])})

    def test_page_requires_matched_positive_audit_and_valid_reflection(self):
        _, original = self.page_fixture()
        (self.root / "page-audit.json").unlink()
        with self.assertRaises(FileNotFoundError):
            self.replay_page()
        for label, change in (
                ("failed", lambda d: d.update(status="failed", error="incomplete submitted CS trace")),
                ("error", lambda d: d.update(error="rejected")), ("wrong scope", lambda d: d.update(scope="other")),
                ("stale", lambda d: d.update(log_sha256="f" * 64)),
                ("bad manifest", lambda d: d.update(manifest_sha256="invalid")),
                ("missing row", lambda d: d["dispatches"].pop(8)),
                ("false fence", lambda d: d["dispatches"][8].update(fence=2)),
                ("extra", lambda d: d["reflections"].update(extra={})),
                ("missing", lambda d: d["reflections"].pop(pc.page.CULL[5])),
                ("bad CS", lambda d: d["reflections"][pc.page.COPY].update(stage="PS")),
                ("dump", lambda d: d["reflections"][pc.page.COPY].update(dump_sha256="")),
                ("wrong SHA", lambda d: d["reflections"][pc.page.COPY].update(sha256="not-a-sha")),
                ("boolean size", lambda d: d["reflections"][pc.page.COPY].update(bytes=True)),
                ("empty compiler", lambda d: d.update(compiler=" ")),
                ("wrong bytecode", lambda d: d["reflections"][pc.page.COPY].update(fnv64=12345)),
                ("malformed", lambda d: d["reflections"][pc.page.COPY]["bindings"][0].update(name="")),
                ("wrong slot", lambda d: d["reflections"][pc.page.COPY]["bindings"][0].update(first=4))):
            receipt = deepcopy(original)
            change(receipt)
            self.put("page-audit.json", receipt)
            with self.subTest(label=label), self.assertRaises(ValueError):
                self.replay_page()

    def test_page_rehash_cannot_hide_missing_stage_or_invalid_draw(self):
        r, receipt = self.page_fixture()
        path = self.root / "page-draw.log"
        original = path.read_bytes()
        stage = receipt["dispatches"][8]["pso"]
        marker = f"[P1PageCS] cs pso={stage} ".encode()
        for before, after in ((marker, b"missing "), (b"end dispatches=28", b"end dispatches=27"),
                              (b"visible=0", b"visible=392")):
            self.assertIn(before, original)
            path.write_bytes(original.replace(before, after, 1))
            digest = pc.native.digest(path)
            self.put("report.json", dict(r, log_sha256=digest))
            self.put("page-audit.json", dict(receipt, log_sha256=digest))
            with self.subTest(before=before), self.assertRaises(ValueError):
                self.replay_page()

    def test_windows_status_keeps_both_source_checks_and_exact_output_paths(self):
        r, _ = self.page_fixture()
        a = self.replay_page()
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

    def test_diagnostic_runs_cannot_replace_the_production_matrix(self):
        audit = pc.Audit(self.put("manifest.json", {}), self.sha)
        for switch in ("PRIMAL_P1_STABLE_COMPACTION", "PRIMAL_DDGI_VARIANCE_FENCED",
                       "PRIMAL_DDGI_VARIANCE_FENCE_STRICT_EXPERIMENT", "primal_ddgi_history_cpu_audit",
                       "DDGI_VARIANCE_FENCE_AUDIT", "primal_sc_light_dispatch_slots",
                       "PRIMAL_VK_QUERY_NONBLOCKING", "PRIMAL_P1_SC_LIGHT_SLOTS"):
            run = dict(case="both", returncode=0, status="observed",
                       environment={"PRIMAL_P1_SC": "1", "PRIMAL_P1_NANITE": "1", switch: "1"})
            self.put("both/run.json", run)
            with self.subTest(switch=switch), self.assertRaisesRegex(ValueError, "diagnostic override"):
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

    def twin_fixture(self, player=False):
        env = {"PRIMAL_P1_D3D12_" + key: "1" for key in ("EXACT_GI", "EXACT_NANITE", "TWIN_AUDIT", "STABLE_TABLES")}
        sha = "6" * 64
        recipe = dict(cso=reads.ATLAS, profile="cs_6_0", cso_sha256=sha)
        manifest = dict(manifest_version=2, tools=dict(dxc="DXC"), shaders=[recipe])
        digest = pc.native.digest(self.put("dxil-manifest.json", manifest))
        item = dict(stage="CS", bytes=64, fnv64=1, sha256=sha)
        product = dict(item, dump_sha256="a" * 64, bindings=reads.reflect()("CS", 64, 1)[1])
        report = dict(status="observed", scope="diagnostic_only", dxc="DXC", manifest_sha256=digest,
                      logs={}, products={reads.ATLAS: product})
        expected = {}
        for case in ("A", "both"):
            relative = f"inputs/onscreen-{case}-room-internal/player.log" if player else f"{case}/render.log"
            path = self.root / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            original = "C:/ci/capture/d3d12/" + relative
            pc.record_twin_log(expected, self.root, path, original, env, None if player else {reads.ATLAS: sha})
            text = case + "\n" + reads.exact_log()
            path.write_bytes(text.encode())
            report["logs"][original] = dict(pc.twin.inspect(text, reads.reflect()), sha256=pc.native.digest(path))
        self.put("twin-audit.json", report)
        return expected, {reads.ATLAS: item}, report, env

    def test_exact_audit_replays_expected_logs_and_ignores_fault_hosts(self):
        expected, shaders, report, _ = self.twin_fixture()
        (self.root / "discard").mkdir()
        (self.root / "discard/fault.log").write_bytes(b"injected failure")
        result = pc.replay_twin(self.root, expected, shaders)
        self.assertEqual((result["logs"], result["products"], result["exact_rows"], result["exact_uses"]), (2, 1, 2, 6))
        self.assertFalse(result["reflection_recomputed"])
        path, psos = next(iter(expected.values()))
        psos.clear()
        with self.assertRaisesRegex(ValueError, "Sponza PSO"):
            pc.replay_twin(self.root, expected, shaders)
        psos[reads.ATLAS] = shaders[reads.ATLAS]["sha256"]
        path.write_bytes(path.read_bytes() + b"modified")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            pc.replay_twin(self.root, expected, shaders)

    def test_exact_audit_checks_environment_and_full_relocated_paths(self):
        expected, shaders, report, env = self.twin_fixture(player=True)
        self.assertEqual(pc.replay_twin(self.root, expected, shaders)["logs"], 2)
        original, (path, _) = next(iter(expected.items()))
        for key in env:
            with self.subTest(mode=key), self.assertRaisesRegex(ValueError, "mode"):
                pc.record_twin_log({}, self.root, path, original, dict(env, **{key: "0"}))
        with self.assertRaisesRegex(ValueError, "path"):
            pc.record_twin_log({}, self.root, path, "C:/ci/d3d12/other/player.log", env)
        for key in (None, "C:/ci/d3d12/other/player.log", str(original)):
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "audit logs"):
                modified = deepcopy(report)
                entry = modified["logs"].pop(next(iter(modified["logs"])))
                if key:
                    modified["logs"][key] = entry
                    if key == str(original):
                        modified["logs"][key.lower()] = entry
                self.put("twin-audit.json", modified)
                pc.replay_twin(self.root, expected, shaders)
        self.put("twin-audit.json", report)
        (self.root / "player.log").write_bytes(b"unreported run")
        with self.assertRaisesRegex(ValueError, "audit logs"):
            pc.replay_twin(self.root, expected, shaders)

    def test_exact_audit_never_trusts_success_or_unverified_products(self):
        expected, shaders, report, _ = self.twin_fixture()
        for change in ("status", "scope", "manifest_sha256", "dxc", "sha256", "bytes", "fnv64", "stage",
                       "dump_sha256", "binding", "overlap", "unused", "detail", "summary", "raw"):
            modified = deepcopy(report)
            product = modified["products"][reads.ATLAS]
            entry = next(iter(modified["logs"].values()))
            if change in modified:
                modified[change] = "incorrect"
            elif change in product:
                product[change] = "invalid"
            elif change == "binding":
                product["bindings"][1]["first"] = 5
            elif change == "overlap":
                product["bindings"].append(product["bindings"][0])
            elif change == "unused":
                modified["products"]["Another.cso"] = product
            elif change == "detail":
                entry["exact"][0]["offset"] += 1
            elif change == "summary":
                entry["counts"]["submitted"] += 1
            elif change == "raw":
                path, _ = next(iter(expected.values()))
                path.write_bytes(reads.exact_log().replace("invalid=0", "invalid=1").encode())
                entry["sha256"] = pc.native.digest(path)
            self.put("twin-audit.json", modified)
            with self.subTest(change=change), self.assertRaises(ValueError):
                pc.replay_twin(self.root, expected, shaders)

    def test_exact_audit_rechecks_stable_heap_after_log_rehash(self):
        expected, shaders, report, _ = self.twin_fixture()
        path, _ = next(iter(expected.values()))
        entry = next(iter(report["logs"].values()))
        for heap in ("", reads.HEAP * 2, reads.HEAP.replace("stableTables=1", "stableTables=0")):
            path.write_bytes(reads.exact_log().replace(reads.HEAP, heap).encode())
            entry["sha256"] = pc.native.digest(path)
            self.put("twin-audit.json", report)
            with self.subTest(heap=heap), self.assertRaisesRegex(ValueError, "stableTables=1"):
                pc.replay_twin(self.root, expected, shaders)

    def test_exact_audit_checks_manifest_against_real_inventory(self):
        expected, shaders, report, _ = self.twin_fixture()
        with self.assertRaisesRegex(ValueError, "inventory mismatch"):
            pc.replay_twin(self.root, expected, {reads.ATLAS: dict(shaders[reads.ATLAS], sha256="f"*64)})
        manifest = pc.load(self.root / "dxil-manifest.json")
        other = dict(manifest["shaders"][0], cso="Another.cso", cso_sha256="b"*64)
        manifest["shaders"].append(other)
        report["manifest_sha256"] = pc.native.digest(self.put("dxil-manifest.json", manifest))
        self.put("twin-audit.json", report)
        with self.assertRaisesRegex(ValueError, "incomplete"):
            pc.replay_twin(self.root, expected, shaders)
        shaders["Another.cso"] = dict(shaders[reads.ATLAS], sha256=other["cso_sha256"])
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            pc.replay_twin(self.root, expected, shaders)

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

    def test_perceptual_images_scope_accepted_by_group(self):
        paths = {"vulkan-images": "vulkan-images"}
        a = pc.Audit(self.put("manifest.json", paths), self.sha)
        shaders = {"Engine/Graphics/Vulkan/shaders/Debug/Foo.spv": "3" * 64}
        profile = dict(sha=self.sha, worktree_dirty=False, phase="P1", model_sha256=pc.MODEL,
                       lights_sha256=pc.win.SUN_SHA, sdf_sha256=pc.SDF)
        path = self.put("vulkan-images/shader-inputs.json", shaders)
        self.put("vulkan-images/report.json", dict(
            profile, binary_sha256="2" * 64, scope="native_sponza_rgb8_perceptual_v1",
            status="observed", backend="vulkan", shader_inputs_sha256=pc.native.digest(path),
        ))
        with patch.object(a, "replay_runs"):
            a.group("vulkan-images", "vulkan", "images")
        self.assertEqual(a.gaps, [])


if __name__ == "__main__":
    unittest.main()
