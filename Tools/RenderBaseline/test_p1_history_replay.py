"""Synthetic capture bundles for the offline Vulkan P1 gate. Never opens a device."""
from __future__ import annotations

import argparse
import json
from pathlib import Path, PurePosixPath
import tempfile
import unittest

from Tools.RenderBaseline import p1_history_replay as replay
from Tools.RenderBaseline.p1_history_replay import discard, legacy, native, stress
from Tools.RenderBaseline.test_p1_legacy_history import fixture
from Tools.RenderBaseline.test_p1_stress import trace, write_trace

SHA, ADAPTER = "a" * 40, "Apple M4 Pro"


def activation():
    # The synthetic recovery trace completes each submission immediately.
    # Defer the last completion to the recording that will be rejected.
    for row in trace(cycles=0, case="both", recovery=True):
        if row["event"] == "submitted" and row["ticket"] == 121:
            yield dict(row, event="completed", ticket=120, completed_ticket=120)
            yield dict(row, event="submit_failed", ticket=120, completed_ticket=120, can_record=False)
            break
        if row["event"] == "resource" and row["kind"] != 0:
            continue
        if row["event"] == "completed":
            if row["ticket"] == 120:
                continue
            row["frame"] += 1
        yield row


def bundle(root, history):
    # The recorded paths deliberately do not exist on the replay host.
    args = argparse.Namespace(out=PurePosixPath("/capture"), asset_dir=PurePosixPath("/assets"),
                              shader_root=PurePosixPath("/shader"), backend="vulkan", frames=153,
                              images=False, indirect_recovery=True)
    manifest = root / "shader-inputs.json"
    native.write_json(manifest, {replay.PREFIX + name: "b" * 64 for name in
                                 (*replay.HISTORY_SHADERS, *replay.win.REQUIRED_SHADERS)})
    report = dict(phase="P1", backend="vulkan", status="observed", sha=SHA, worktree_dirty=False,
                  tracked_changes=[], untracked_sources=[], worktree_status=[], p1_signed_off=False,
                  binary_sha256="c" * 64, shader_inputs_sha256=native.digest(manifest), model_sha256=replay.MODEL,
                  sdf_source="/assets/Sponza_global_sdf.v3.cache", sdf_sha256=replay.SDF,
                  lights_sha256=replay.win.SUN_SHA, runs={})
    if history:
        report.update(scope="legacy SC dispatch gates and debug source selection", frames=121, views=list(legacy.VIEWS),
                      shader_sampling_verified=False, quality="unmeasured", performance="unmeasured")
    else:
        report.update(scope="before_submit_discard", gpu_drain="unmeasured")
    for name in legacy.VIEWS if history else ("first", "activation"):
        folder = root / name
        folder.mkdir()
        log, ledger = folder / "render.log", folder / "p1.jsonl"
        env = (legacy.settings_for(args, name, args.out / "sponza-sdf.cache")
               if history else discard.settings_for(args, name))
        env["PRIMAL_TEST_LIGHT_FILE"] = "/engine/Testing/DynamicGI/sponza_reference_receivers/sponza-sun.txt"
        scene = dict(adapter=ADAPTER, meshes=393, proxies=393)
        run = dict(command=["/bin/TestVulkanSponzaRenderGraph"], cwd="/shader", environment=env, scene=scene,
                   validation_warnings=[], returncode=0 if history else 7, status="observed")
        lines = ["[VulkanDevice] Initialized with validation layers enabled.",
                 f"[VulkanDevice] Picked physical device: {ADAPTER}",
                 "[Part30.4] Loaded 393 meshes from Sponza.model", "[Part30.4] Scene proxies: 393",
                 "[OfflineSDFMerger] Loaded cache: " + env["PRIMAL_SDF_CACHE_PATH"],
                 "[Part37] IBL wired to pipeline",
                 "[WorldLightFixture] loaded lights=1 file=" + env["PRIMAL_TEST_LIGHT_FILE"]]
        if history:
            if name != "off":
                lines.append(f"[Pipeline] PassDebugView → {name}")
            lines.extend(f"[FIXED_DT] frame {i} dt=0.016" for i in range(121))
            lines.append("[SponzaRun] SPONZA_MAX_FRAMES=121 reached — clean exit at frame 121")
            write_trace(ledger, fixture(name, ready=0))
            run.update(legacy.read_trace(ledger, name), view=name, trace=env["PRIMAL_P1_TRACE"],
                       log=f"/capture/{name}/render.log")
        else:
            lines.extend(["[WorldGI.NativeExtent] image=1920x1080 desc=1920x1080 render=1920x1080",
                          "[WorldBounceReference] grid=30x17 cosine_samples=256 lights=1"])
            count = 0 if name == "first" else 120
            for i in range(count):
                lines.extend([f"[FIXED_DT] frame {i} dt=0.016", f"[P1Discard] present frame={i}", f"[FRAME_TIMING] frame={i}"])
            lines.append(f"[FIXED_DT] frame {count} dt=0.016")
            if count:
                lines.append("[Pipeline] PassDebugView → sc_indirect")
                write_trace(ledger, activation())
                run.update(submitted=120, completed=120, unsubmitted_atlas_handles=6)
            lines.extend([f"[P1Discard] before_submit frame={count} ticket={count} generation_clear={int(bool(count))}",
                          "Discarded Vulkan Surface Cache recording requires pipeline recreation"])
            if not count:
                lines.append("[P1Discard] rejected ticket=0 can_record=0")
            scene.update(v5=dict(render_extent="1920x1080", bounce_grid="30x17", cosine_samples=256, lights=1))
            run.update(discard_frame=count, prior_presents=count, can_record=False)
        log.write_text("\n".join(lines) + "\n", encoding="utf-8")
        for file in (log, ledger):
            if file.exists():
                run[file.name + "_sha256"] = native.digest(file)
        native.write_json(folder / "run.json", run)
        report["runs"][name] = run
    native.write_json(root / "report.json", report)
    return report


class TestHistoryReplay(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_history_relocation_and_early_read_even_with_updated_digests(self):
        report = bundle(self.root, history=True)
        result = replay.verify_history(self.root, SHA, ADAPTER)
        self.assertEqual(set(result["runs"]), set(legacy.VIEWS))
        self.assertEqual(result["runs"]["off"]["dispatches"]["light_history_reads"], 28)
        folder = self.root / "sc_indirect"
        rows = fixture("sc_indirect", ready=0)
        next(r for r in rows if r.get("gi_frame") == 92)["indirect_dispatches"]["light_history_reads"] = 1
        write_trace(folder / "p1.jsonl", rows)
        run = report["runs"]["sc_indirect"]
        run["p1.jsonl_sha256"] = native.digest(folder / "p1.jsonl")
        native.write_json(folder / "run.json", run)
        native.write_json(self.root / "report.json", report)
        with self.assertRaisesRegex(ValueError, "wrong history gates"):
            replay.verify_history(self.root, SHA, ADAPTER)

    def test_source_scope_and_missing_artifacts(self):
        report = bundle(self.root, history=False)
        for change in (dict(sha="b" * 40), dict(worktree_dirty=True), dict(untracked_sources=["shader.comp"]),
                       dict(binary_sha256=""), dict(lights_sha256="a" * 64), dict(sdf_sha256="b" * 64),
                       dict(gpu_drain="observed"), dict(p1_signed_off=True), dict(runs={"first": {}})):
            native.write_json(self.root / "report.json", dict(report, **change))
            with self.subTest(change=change), self.assertRaises(ValueError):
                replay.verify_discard(self.root, SHA, ADAPTER)
        native.write_json(self.root / "report.json", report)
        with self.assertRaises(ValueError):
            replay.verify_discard(self.root, SHA, "different device")
        for name in ("activation/p1.jsonl", "first/run.json", "first/render.log", "shader-inputs.json", "report.json"):
            file = self.root / name
            moved = file.rename(file.with_suffix(".missing"))
            with self.subTest(missing=name), self.assertRaises(OSError):
                replay.verify_discard(self.root, SHA, ADAPTER)
            moved.rename(file)

    def test_discard_order_and_trace_identity(self):
        report = bundle(self.root, history=False)
        result = replay.verify_discard(self.root, SHA, ADAPTER)
        self.assertEqual(result["runs"]["first"]["prior_presents"], 0)
        self.assertEqual(result["runs"]["activation"]["submitted"], 120)
        folder = self.root / "activation"
        log, ledger = folder / "render.log", folder / "p1.jsonl"
        run = report["runs"]["activation"]
        original = log.read_text(encoding="utf-8")
        timing = "[FRAME_TIMING] frame=119\n"
        for changed in (original.replace(timing, "") + timing, original + "[P1Discard] present frame=120\n",
                        original.replace("generation_clear=1", "generation_clear=0"), original + "VUID-test\n"):
            log.write_text(changed, encoding="utf-8")
            run["render.log_sha256"] = native.digest(log)
            native.write_json(folder / "run.json", run)
            native.write_json(self.root / "report.json", report)
            with self.assertRaises(ValueError):
                replay.verify_discard(self.root, SHA, ADAPTER)
        log.write_text(original, encoding="utf-8")
        run["render.log_sha256"] = native.digest(log)
        for bad in ("queue", "early", "ticket", "retry"):
            rows = list(activation())
            if bad == "queue":
                next(r for r in rows if r["event"] == "resource")["queue"] = "compute"
            elif bad == "early":
                next(r for r in rows if r["event"] == "submitted")["indirect_dispatches"]["trace"] = 1
            elif bad == "ticket":
                rows[-1]["ticket"] = 121
            else:
                rows[-1]["can_record"] = True
            write_trace(ledger, rows)
            run["p1.jsonl_sha256"] = native.digest(ledger)
            native.write_json(folder / "run.json", run)
            native.write_json(self.root / "report.json", report)
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                replay.verify_discard(self.root, SHA, ADAPTER)

    def test_discard_forged_summary_and_manifest(self):
        report = bundle(self.root, history=False)
        first = report["runs"]["first"]
        for changes in (dict(returncode=0), dict(returncode=7.0), dict(can_record=True),
                        dict(environment={**first["environment"], "PRIMAL_P1_SC": "1"}),
                        dict(command=["/bin/OtherHost"]), dict(scene={**first["scene"], "meshes": 1})):
            report["runs"]["first"] = altered = dict(first, **changes)
            native.write_json(self.root / "first/run.json", altered)
            native.write_json(self.root / "report.json", report)
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                replay.verify_discard(self.root, SHA, ADAPTER)
        report["runs"]["first"] = first
        native.write_json(self.root / "first/run.json", first)
        manifest = self.root / "shader-inputs.json"
        shaders = json.loads(manifest.read_text(encoding="utf-8"))
        del shaders[replay.PREFIX + "Lumen/SurfaceCachePageClear.comp.spv"]
        native.write_json(manifest, shaders)
        report["shader_inputs_sha256"] = native.digest(manifest)
        native.write_json(self.root / "report.json", report)
        with self.assertRaisesRegex(ValueError, "missing Lumen/SurfaceCachePageClear"):
            replay.verify_discard(self.root, SHA, ADAPTER)


if __name__ == "__main__":
    unittest.main()
