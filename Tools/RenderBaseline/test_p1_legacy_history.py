"""Offline host-shaped legacy history traces. These tests never open a device."""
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

from Tools.RenderBaseline import p1_legacy_history as legacy, p1_discard as discard
from Tools.RenderBaseline.test_p1_stress import trace, write_trace


def fixture(view, ready=4):
    rows = trace(cycles=0, case="A")
    counts = dict.fromkeys(legacy.COUNTS, 0)
    initialized = set()
    for row in rows:
        if row["event"] != "submitted":
            continue
        frame = row["frame"] - 1
        age, slot = max(frame - ready, 0), frame % 3
        debug = -2
        if view == "sc_tile_aux":
            debug = 3 if initialized else -1
        elif view != "off":
            debug = slot if slot in initialized else -1
        if age >= 90:
            counts["light_history_reads" if slot in initialized else "light_history_suppressed"] += 1
            counts["warm_resolve" if (slot + 2) % 3 in initialized else "cold_resolve"] += 1
            for field in ("trace", "resolve", "reconstruct"):
                counts[field] += 1
            initialized.add(slot)
        row.update(debug_view={"off": 0, "sc_indirect": 21, "sc_tile": 22, "sc_tile_aux": 23}[view],
                   debug_slot=debug, gi_frame=age, gi_warmup=90, world_lights=False, has_clear_set=False,
                   indirect_dispatches=counts.copy())
    return rows


class TestLegacyHistory(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "p1.jsonl"

    def test_separate_clocks_and_three_slot_delay(self):
        for view, slots in (("off", [-2] * 8), ("sc_tile_aux", [-1] * 2 + [3] * 6),
                            ("sc_tile", [-1] * 4 + [1, 2, 0, 1]), ("sc_indirect", [-1] * 4 + [1, 2, 0, 1])):
            with self.subTest(view=view):
                write_trace(self.path, fixture(view))
                info = legacy.read_trace(self.path, view)
                window = info["history_window"]
                self.assertEqual(info["completed_ticket"], 121)
                self.assertEqual([r["ticket"] for r in window], list(range(94, 102)))
                self.assertEqual([r["debug_slot"] for r in window], slots)
                self.assertEqual([r["cold_resolve"] for r in window], [0] + [1] * 7)
                self.assertEqual([r["warm_resolve"] for r in window], [0, 0, 1, 2, 3, 4, 5, 6])
                self.assertEqual([r["light_history_suppressed"] for r in window], [0, 1, 2, 3, 3, 3, 3, 3])
                self.assertEqual([r["light_history_reads"] for r in window], [0, 0, 0, 0, 1, 2, 3, 4])

    def test_reject_early_reads_wrong_clocks_and_silent_fallback(self):
        for age, field, value in [
                (89, "trace", 1), (90, "cold_resolve", 0), (90, "warm_resolve", 1),
                (91, "warm_resolve", 0), (92, "reconstruct", 2), (92, "resolve", 4),
                (90, "light_history_reads", 1), (92, "light_history_suppressed", 2),
                (93, "light_history_reads", 0), (93, "light_history_reads", True),
                (89, "debug_slot", -2), (90, "debug_slot", 1), (92, "debug_slot", 0),
                (93, "debug_slot", 0), (93, "debug_slot", -1), (94, "debug_slot", 3),
                (95, "debug_slot", False), (90, "world_lights", True), (90, "has_clear_set", True),
                (90, "debug_view", 21), (90, "gi_frame", 91), (90, "gi_warmup", 89),
                (90, "sc_requested", True), (92, "indirect_dispatches", None), (96, "ticket", 102)]:
            with self.subTest(gi=age, field=field):
                rows = fixture("sc_tile")
                target = next(r for r in rows if r.get("gi_frame") == age)
                if field in legacy.COUNTS:
                    target = target["indirect_dispatches"]
                target[field] = value
                write_trace(self.path, rows)
                with self.assertRaises(ValueError):
                    legacy.read_trace(self.path, "sc_tile")

    def test_reject_aux_before_seed_delayed_content_and_missing_completion(self):
        for scenario in ("early", "late", "short", "incomplete", "missing_atlas"):
            with self.subTest(scenario=scenario):
                rows = fixture("sc_tile_aux", ready=26 if scenario == "short" else 0)
                if scenario == "early":
                    next(r for r in rows if r.get("gi_frame") == 90)["debug_slot"] = 3
                if scenario == "late":
                    next(r for r in rows if r.get("gi_frame") == 91)["debug_slot"] = -1
                if scenario == "incomplete":
                    rows = [r for r in rows if not (r["event"] == "completed" and r["ticket"] == 121)]
                if scenario == "missing_atlas":
                    rows.remove(next(r for r in rows if r.get("kind") == 3 and r["ticket"] == 91))
                write_trace(self.path, rows)
                with self.assertRaises(ValueError):
                    legacy.read_trace(self.path, "sc_tile_aux")

    def test_discard_requires_confirmed_clear_and_no_present(self):
        for mode, count in (("first", 0), ("activation", 120)):
            lines = ["[VulkanDevice] Initialized with validation layers enabled."]
            for i in range(count):
                lines += [f"[P1Discard] present frame={i}", f"[FRAME_TIMING] frame={i}"]
            lines += [f"[P1Discard] before_submit frame={count} ticket={count} generation_clear={int(count > 0)}",
                      "Discarded Vulkan Surface Cache recording requires pipeline recreation"]
            if not count:
                lines += ["[P1Discard] rejected ticket=0 can_record=0"]
            log = "\n".join(lines)
            self.assertEqual(discard.verify_log(log, mode, 7)["prior_presents"], count)
            for bad, code in [(log, 0), (log, 2), ("\n".join(lines[1:]), 7),
                              (log.replace("before_submit", "missing_clear"), 7),
                              (log + f"\n[P1Discard] present frame={count}", 7),
                              (log + "\nVUID-invalid-test", 7), (log + "\nVK_ERROR_DEVICE_LOST", 7)]:
                with self.subTest(mode=mode, code=code), self.assertRaises(ValueError):
                    discard.verify_log(bad, mode, code)

    def test_discard_rejects_phantom_submission(self):
        rows = []
        for row in trace(cycles=0, case="both", recovery=True):
            if row["event"] == "submitted" and row["ticket"] == 121:
                # Completion for the previous graphics ticket is observed
                # after recording, before the failed submission notification.
                rows.append(dict(row, event="completed", ticket=120, completed_ticket=120))
                rows.append(dict(rows[-1], event="submit_failed", can_record=False))
                break
            if row["event"] == "resource":
                if row["kind"] == 0:
                    rows.append(row)
            elif row["event"] == "completed":
                if row["ticket"] < 120:
                    rows.append(dict(row, frame=row["frame"] + 1))
            else:
                rows.append(row)
        write_trace(self.path, rows)
        self.assertEqual(discard.verify_trace(self.path)["unsubmitted_atlas_handles"], 6)
        for bad in (rows[:-1], rows[:-1] + [dict(rows[-1], can_record=True)],
                    rows[:-1] + [dict(rows[-1], ticket=121)],
                    [r for r in rows if r.get("id") != 2],
                    [dict(r, kind=3) if r["event"] == "resource" else r for r in rows]):
            write_trace(self.path, bad)
            with self.assertRaises(ValueError):
                discard.verify_trace(self.path)

    def test_host_isolation_and_evidence(self):
        def assets(asset_dir, cache, report):
            cache.write_bytes(b"fixture")
            report["sdf_sha256"] = legacy.native.digest(cache)

        def host(command, *, env, cwd, stdout, stderr, timeout):
            self.assertEqual(env["PRIMAL_P1_LEGACY_HISTORY"], "1")
            self.assertEqual(env["SPONZA_MAX_FRAMES"], "121")
            self.assertEqual(env["SPONZA_TIMING_ONLY"], "1")
            for key in ("PRIMAL_P1_SC", "PRIMAL_P1_NANITE", "PRIMAL_VK_WORLD_LIGHTS", "PRIMAL_WORLD_LIGHTS"):
                self.assertEqual(env[key], "0")
            for key in ("LUMEN_COMPARE_DIR", "PRIMAL_P1_INDIRECT_RECOVERY", "PRIMAL_SC_WARMUP_FRAMES"):
                self.assertNotIn(key, env)
            write_trace(Path(env["PRIMAL_P1_TRACE"]), fixture(env["PRIMAL_PASS_DEBUG"]))
            print("[Part30.4] Loaded 1 meshes from Sponza.model\n[Part30.4] Scene proxies: 1", file=stdout)
            print("[VulkanDevice] Initialized with validation layers enabled.", file=stdout)
            print("[VulkanDevice] Picked physical device: fixture", file=stdout)
            print("[OfflineSDFMerger] Loaded cache:", env["PRIMAL_SDF_CACHE_PATH"], file=stdout)
            print("[WorldLightFixture] loaded lights=1 file=" + env["PRIMAL_TEST_LIGHT_FILE"], file=stdout)
            return subprocess.CompletedProcess(command, 0)

        binary = self.root / "host"
        binary.write_bytes(b"fixture")
        (self.root / "Sponza.model").write_bytes(b"fixture")
        shaders = self.root / "Engine/Graphics/Vulkan/shaders/Debug"
        shaders.mkdir(parents=True)
        for stage in ("frag", "vert"):
            (shaders / f"PassDebugView.{stage}.spv").write_bytes(b"fixture")
        out = self.root / "result"
        argv = ["--binary", str(binary), "--asset-dir", str(self.root), "--shader-root", str(self.root),
                "--out", str(out)]
        with patch.object(legacy.native, "source_status", return_value={"sha": "a" * 40}), \
             patch.object(legacy.native, "prepare_v5_assets", side_effect=assets), \
             patch.dict(os.environ, PRIMAL_SC_WARMUP_FRAMES="1", LUMEN_COMPARE_DIR="bad",
                        PRIMAL_P1_INDIRECT_RECOVERY="1", PRIMAL_WORLD_LIGHTS="1"), \
             patch.object(legacy.subprocess, "run", side_effect=host) as process, \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(legacy.main(argv), 0)
            (shaders / "PassDebugView.frag.spv").unlink()
            self.assertEqual(legacy.main(argv[:-1] + [str(out) + "-incomplete"]), 1)
        self.assertEqual(process.call_count, 4)
        report = json.loads((out / "report.json").read_text())
        self.assertEqual(list(report["runs"]), ["off", "sc_indirect", "sc_tile", "sc_tile_aux"])
        self.assertFalse(report["shader_sampling_verified"])
        for run in report["runs"].values():
            self.assertEqual(run["p1.jsonl_sha256"], legacy.native.digest(Path(run["trace"])))
