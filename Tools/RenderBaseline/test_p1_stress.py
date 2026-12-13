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


def trace(backend="vulkan", cycles=1, case="both", *, recovery=False, pending=True):
    """Generate host-shaped ledger transitions separately from the collector."""
    rows, handles = [], {"sc": [], "nanite": []}
    serial = generation = sc_generation = completed = 0
    retiring, last_use = [], {}
    frame = cycle = step = 0
    sc, nanite = stress.native.CASES[case]
    atlas = backend == "metal" or not sc
    rounds = 153 if recovery else 8 + 16 * cycles if cycles else stress.IMAGE_WARMUP + 1
    dispatched = cold = 0

    def resize(owner, count, size):
        nonlocal serial, generation, sc_generation
        if len(handles[owner]) == count:
            return
        event_frame = frame - int(recovery or owner == "nanite" and cycles and frame > 8)
        for identity in handles[owner]:
            last = last_use.get(identity["id"], 0)
            rows.append(dict(identity, kind=4, ticket=last, frame=event_frame, slot=last % 3))
            if last > completed:
                retiring.append(identity)
            else:
                rows.append(dict(identity, kind=5, ticket=completed, frame=event_frame))
        handles[owner].clear()
        if owner == "nanite" and count:
            generation += 1
        if owner == "sc" and count:
            sc_generation += 1
        for _ in range(count):
            serial += 1
            identity = dict(phase="P1", event="resource", owner=owner, id=serial, frame=event_frame, slot=0,
                            rhi_backing=serial + 100, bytes=size, queue="graphics",
                            generation=generation if owner == "nanite" else sc_generation)
            handles[owner].append(identity)
            rows.append(dict(identity, kind=0, ticket=0))

    def snapshot(event):
        stats = {}
        for owner, objects in handles.items():
            size = sum(item["bytes"] for item in objects)
            old = [item for item in retiring if item["owner"] == owner]
            held = sum(item["bytes"] for item in old)
            stats[owner] = dict(live_handles=len(objects), live_bytes=size, retiring_handles=len(old),
                                retiring_bytes=held, peak_in_flight_bytes=max(268435456, size + held), create_failures=0)
        low = not recovery and step == 6
        indirect = atlas if recovery else cycle and step in (0, 2)
        rows.append(dict(phase="P1", event=event, frame=frame, ticket=frame, completed_ticket=completed,
                         cycle=cycle, step=step, debug_view=21 if indirect else 0,
                         render_scale=0.75 if low else 1,
                         sc_requested=sc, sc_effective=sc and not low and backend == "vulkan",
                         nanite_requested=nanite, nanite_effective=nanite, pool_generation=generation,
                         page_requests=0, page_allocations=0, page_draws=0, page_fallbacks=0, **stats))
        if recovery and event == "submitted":
            rows[-1].update(gi_frame=max(0, frame - 4), gi_warmup=90,
                            indirect_dispatches=dict(trace=dispatched, resolve=dispatched, reconstruct=dispatched,
                                                     cold_resolve=cold, warm_resolve=dispatched - cold))

    resize("sc", 6 if atlas else 0, 33554432)
    resize("nanite", 0 if nanite else 1, 268435456)
    snapshot("initialized")
    for frame in range(1, rounds + 1):
        if recovery:
            if frame > 120:
                cycle, step = 1 + (frame - 121) // 11, (frame - 121) % 11
                atlas = step < 10
                resize("sc", 6 if atlas else 0, 33554432)
                if 2 <= step < 10:
                    dispatched += 1
                    cold += int(step == 2)
        elif cycles and frame > 8:
            cycle, step = 1 + (frame - 9) // 16, (frame - 9) % 16
            sc, nanite = step not in (4, 11, 12), step not in (4, 10, 11)
            atlas = step != 6 and (backend == "metal" or step in (0, 2, 4, 11, 12))
            resize("sc", 6 if atlas else 0, 33554432)
            resize("nanite", 0 if nanite else 1, 268435456)
        for item in handles["sc"]:
            last_use[item["id"]] = frame
            rows.append(dict(item, kind=3, ticket=frame, frame=frame, slot=frame % 3))
        snapshot("submitted")
        # Allow the old generation to survive the next reopen. Other
        # submissions can finish promptly, as on a lightly loaded adapter.
        overlap = pending and backend == "vulkan" and cycle and not recovery
        if overlap and step in (0, 1):
            continue
        completed = frame - int(bool(overlap and step == 2))
        for item in retiring:
            rows.append(dict(item, kind=5, ticket=completed, frame=frame))
        retiring.clear()
        snapshot("completed")
        if not recovery and cycle and step == 15:
            snapshot("cycle_drained")
    resize("sc", 0, 0)
    resize("nanite", 0, 0)
    snapshot("drained")
    return rows


def write_trace(path, rows):
    path.write_text("".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")


def stable_log(backend):
    lines = ["[P1Compaction] entry=stage6_compact_stable group=64 capacity=100000"]
    if backend == "metal":
        return lines[0]
    lines.append("[VulkanDevice] Initialized with validation layers enabled.")
    for i in range(121):
        src = i - 2
        accepted = int(i >= 5)
        if accepted:
            lines.append(f"[DDGIVarianceFenceExperiment] volume='' frame={i} status=source-certified miss_streak=0 "
                         f"source_frame={src} source_ticket={src+1} source_native={src} source_slot={src%3} "
                         f"completion_serial={src//3+1} scene_epoch=2 source_digest=911 generation=3 "
                         "ring_ready=true source_mismatch=false")
        near = dict(volume="Near", volume_frame=i, gi_frame=i, slot=i % 3, variance_fenced=1, probe_count=882, mode=7,
                    list_ok=1, seed_valid=1, volume_uploaded=1, ready=accepted, scores_valid=int(i >= 2),
                    rays_per_probe=128, updates=220 if i > 1 else 0, budget=220,
                    variance_accepted=accepted, variance_confirmed=accepted, map_ok=accepted,
                    variance_skip=0 if accepted else 5 if i < 2 else 6,
                    copy_completion="certified" if accepted else "unknown",
                    variance_source_frame=max(src, 0), variance_source_native=max(src, 0),
                    variance_source_ticket=src+1 if accepted else 0, variance_completed_serial=src//3+1 if accepted else 0,
                    ring_recorded=max(src, 0), ring_recorded_native=max(src, 0), ring_slot=src % 3,
                    max_hash=1, score_hash=2, list_hash=i, age_hash=4, seed_hash=5)
        row = dict(frame=i, slot=i % 3, slot_serial=i//3+1, slot_completed=1, begin_ok=1,
                   submit_called=1, submit_ok=1, frame_complete=1, overflow=False, scene_epoch=2, source_digest=911,
                   hash_schema="fnv1a64-le-u32-v1", history=[near])
        lines.append("[CPU_STALL_AUDIT] " + json.dumps(row))
    return "\n".join(lines)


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
            self.assertEqual(result["last_ticket"], 328)
            self.assertEqual(result["rollback"], dict(steps_per_cycle=16, pool_generations=40,
                                                       requested=dict(SC=20, A=20, Nanite=20, both=20)))
            self.assertEqual(result["sc_fallback"], backend == "metal")
            self.assertEqual(len(result["cycles"]), 20)
            overlap = result["sc_overlap"]
            self.assertEqual(overlap["status"], "fallback" if backend == "metal" else "observed")
            self.assertEqual(overlap["cycles_observed"], 0 if backend == "metal" else 20)
            for i, cycle in enumerate(result["cycles"], 1):
                self.assertEqual(cycle["completed_ticket"], 8 + i * 16)
                self.assertEqual(cycle["pool_generation"], 2 * i)
                self.assertEqual(cycle["drained"]["sc"]["live_handles"], count)
                self.assertEqual(cycle["drained"]["nanite"]["live_handles"], 0)

    def test_sc_requires_each_live_backing_once_per_submission(self):
        for mutation in ("missing", "duplicate", "wrong_slot", "wrong_frame", "wrong_ticket", "old_id",
                         "zero_backing", "reused_backing", "wrong_size", "late_release", "wrong_release_slot",
                         "early_retire", "reused_generation", "orphan"):
            rows = trace()
            use = next(r for r in rows if r.get("kind") == 3 and r["frame"] == 11)
            release = next(r for r in rows if r.get("kind") == 4)
            if mutation == "missing":
                rows.remove(use)
            elif mutation == "duplicate":
                rows.insert(rows.index(use), use.copy())
            elif mutation == "wrong_slot":
                use["slot"] = (use["slot"] + 1) % 3
            elif mutation == "wrong_frame":
                use["frame"] -= 1
            elif mutation == "wrong_ticket":
                use["ticket"] -= 1
            elif mutation == "old_id":
                use.update(id=release["id"], generation=release["generation"], rhi_backing=release["rhi_backing"])
            elif mutation in ("zero_backing", "reused_backing", "wrong_size"):
                for r in rows:
                    if r.get("id") == use["id"]:
                        if mutation == "wrong_size":
                            r["bytes"] -= 1
                        else:
                            r["rhi_backing"] = release["rhi_backing"] if mutation == "reused_backing" else 0
            elif mutation == "late_release":
                release["ticket"] += 1
            elif mutation == "wrong_release_slot":
                release["slot"] = (release["slot"] + 1) % 3
            elif mutation == "early_retire":
                next(r for r in rows if r.get("kind") == 5)["ticket"] = release["ticket"] - 1
            elif mutation == "reused_generation":
                for r in rows:
                    if r.get("owner") == "sc" and r["generation"] == 2:
                        r["generation"] = 1
            else:
                rows.insert(rows.index(use) + 1, dict(rows[0], event="completed"))
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                self.parse(rows)

    def test_unused_generation_and_metal_release_frame(self):
        rows = trace("metal")
        first = rows[:6]
        unused = [dict(r, id=r["id"]+100, rhi_backing=r["rhi_backing"]+100, generation=999) for r in first]
        for row in rows:
            if row.get("kind") == 4 and row["owner"] == "sc":
                row["frame"] = row["ticket"] - 1
        rows[0:0] = [dict(r, kind=k) for k in (0, 4, 5) for r in unused]
        path = self.root / "metal.jsonl"
        write_trace(path, rows)
        self.assertTrue(stress.read_stress_trace(path, "metal", 1)["sc_fallback"])

    def test_only_measured_reopens_count(self):
        path = self.root / "stress.jsonl"
        fast = trace(cycles=20, pending=False)
        write_trace(path, fast)
        with self.assertRaisesRegex(ValueError, "insufficient SC in-flight"):
            stress.read_stress_trace(path, "vulkan", 20)
        # One overlapping round among otherwise prompt completions suffices.
        first = trace(cycles=20)
        def end(rows):
            return next(i+1 for i, r in enumerate(rows) if r["event"] == "cycle_drained")
        write_trace(path, first[:end(first)] + fast[end(fast):])
        overlap = stress.read_stress_trace(path, "vulkan", 20)["sc_overlap"]
        self.assertEqual(overlap["cycles_observed"], 1)
        self.assertEqual(overlap["witnesses"],
                         [dict(cycle=1, step=2, ticket=11, completed=8, retiring_last_use=[9])])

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
            ("submitted", {"step": 10}, {"nanite_requested": True}),
            ("submitted", {"step": 10}, {"nanite_effective": True}),
            ("submitted", {"step": 10}, {"pool_generation": 1}),
            ("submitted", {"step": 11}, {"pool_generation": 3}),
            ("submitted", {"step": 11}, {"sc_requested": True}),
            ("submitted", {"step": 12}, {"sc_effective": True}),
            ("submitted", {"step": 13}, {"nanite_effective": False}),
            ("submitted", {"step": 14}, {"debug_view": 21}),
            ("submitted", {"step": 15}, {"render_scale": 0.75}),
            ("submitted", {"frame": 9}, {"sc": {}}),
            ("submitted", {"frame": 9}, {"phase": "P0"}),
            ("resource", {"kind": 0}, {"kind": 1}),
            ("resource", {"kind": 4}, {"ticket": 99}),
            ("resource", {"kind": 5}, {"generation": 99}),
            ("resource", {"kind": 0}, {"queue": "copy"}),
            ("completed", {"frame": 18}, {"completed_ticket": 17}),
            ("cycle_drained", {}, {"completed_ticket": 17}),
            ("cycle_drained", {}, {"pool_generation": 1}),
            ("cycle_drained", {}, {"event": "drain_failed"}),
            ("drained", {}, {"event": "shutdown_failed"}),
            ("drained", {}, {"frame": 18}),
        ):
            rows = trace()
            next(r for r in rows if r["event"] == event and selector.items() <= r.items()).update(change)
            with self.subTest(event=event, selector=selector, change=change), self.assertRaises(ValueError):
                self.parse(rows)
        for event in ("initialized", "submitted", "resource", "completed", "cycle_drained", "drained"):
            with self.subTest(missing=event), self.assertRaises(ValueError):
                self.parse([r for r in trace() if r["event"] != event])

    def test_legacy_ten_steps_and_forged_pool_generations_are_rejected(self):
        rows = [r for r in trace() if r["frame"] <= 18 and
                not (r.get("owner") == "nanite" and r["generation"] == 2)]
        rows.extend(dict(rows[-1], event=event) for event in ("cycle_drained", "drained"))
        with self.assertRaises(ValueError):
            self.parse(rows)
        for field, value in (("generation", 1), ("frame", 19)):
            rows = trace()
            for row in rows:
                if row.get("owner") == "nanite" and row["generation"] == 2:
                    row[field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "Nanite pool"):
                self.parse(rows)
        rows = trace()
        next(r for r in rows if r.get("owner") == "nanite" and r["kind"] == 5 and r["generation"] == 2)["ticket"] = 19
        with self.assertRaisesRegex(ValueError, "Nanite pool"):
            self.parse(rows)

    def test_recovery_rejects_missing_dispatches_or_stale_history(self):
        path = self.root / "recovery.jsonl"
        for ticket, field in ((120, "trace"), (121, "trace"), (122, "resolve"), (123, "cold_resolve"),
                              (127, "warm_resolve"), (130, "reconstruct"), (131, "trace"),
                              (134, "cold_resolve"), (145, "warm_resolve"), (152, "resolve")):
            rows = trace(recovery=True)
            counts = next(r for r in rows if r["event"] == "submitted" and r["ticket"] == ticket)["indirect_dispatches"]
            counts[field] += 1
            write_trace(path, rows)
            with self.subTest(ticket=ticket, field=field), self.assertRaisesRegex(ValueError, "dispatch increment"):
                stress.read_recovery_trace(path)
        for ticket, changes in ((127, {"indirect_dispatches": {}}), (120, {"gi_warmup": 0}),
                                (134, {"gi_frame": 2}), (131, {"debug_view": 21}), (140, {"sc_effective": False}),
                                (143, {"cycle": 1}), (150, {"pool_generation": 1}), (153, {"completed_ticket": 0})):
            rows = trace(recovery=True)
            next(r for r in rows if r["event"] == "submitted" and r["ticket"] == ticket).update(changes)
            write_trace(path, rows)
            with self.subTest(ticket=ticket, changes=changes), self.assertRaises(ValueError):
                stress.read_recovery_trace(path)

    def test_recovery_requires_fresh_submitted_and_retired_generations(self):
        path = self.root / "recovery.jsonl"
        for mutation in ("stale", "no_use", "early_release", "partial", "no_drain", "short_warmup"):
            rows = trace(recovery=True)
            if mutation == "stale":
                for row in rows:
                    if row.get("generation") == 2:
                        row["generation"] = 1
            elif mutation == "no_use":
                rows.remove(next(r for r in rows if r.get("kind") == 3 and r["ticket"] == 146))
            elif mutation == "early_release":
                next(r for r in rows if r.get("kind") == 4)["ticket"] -= 1
            elif mutation == "partial":
                rows.remove(next(r for r in rows if r.get("kind") == 5 and r["generation"] == 2))
            elif mutation == "no_drain":
                rows.pop()
            else:
                for row in rows:
                    if row["event"] == "submitted":
                        row["gi_frame"] = max(0, row["ticket"] - 40)
            write_trace(path, rows)
            with self.subTest(mutation=mutation), self.assertRaises(ValueError):
                stress.read_recovery_trace(path)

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
        for extra in (["--cycles", "0"], ["--cycles", "21"], ["--cycles", "1", "--images"], ["--timeout", "-1"],
                      ["--image-repeats", "3"], ["--cycles", "1", "--image-repeats", "1"],
                      ["--images", "--image-repeats", "0"], ["--images", "--image-repeats", "-2"],
                      ["--indirect-recovery"], ["--backend", "vulkan", "--indirect-recovery", "--images"],
                      ["--backend", "vulkan", "--indirect-recovery", "--cycles", "1"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                stress.main(args + extra)
        (self.root / "existing").write_text("preserve")
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            stress.main(args)
        self.assertEqual((self.root / "existing").read_text(), "preserve")

    def run_fixture(self, backend, out, images=False, problem="", repeats=None, *,
                    recovery=False, stable=False, visual_gate=None):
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
            self.assertEqual(env["SPONZA_MAX_FRAMES"], "153" if recovery else "121" if images else "24")
            self.assertNotIn("PRIMAL_P1_PAGE_DRAW", env)
            self.assertEqual(env.get("PRIMAL_P1_INDIRECT_RECOVERY"), "1" if recovery else None)
            trace_file = Path(env["PRIMAL_P1_TRACE"])
            sample = trace_file.parent.name
            name = "A" if sample.startswith("A-") else sample
            if stable:
                self.assertEqual(env["PRIMAL_P1_STABLE_COMPACTION"], "1")
                if backend == "vulkan":
                    self.assertEqual(env["PRIMAL_DDGI_VARIANCE_FENCED"], "source-frame")
                    for k in ("PRIMAL_DDGI_HISTORY_CPU_AUDIT", "DDGI_VARIANCE_FENCE_AUDIT",
                              "PRIMAL_DDGI_VARIANCE_FENCE_STRICT_EXPERIMENT"):
                        self.assertEqual(env[k], "1")
                else:
                    self.assertNotIn("PRIMAL_DDGI_VARIANCE_FENCED", env)
                audit = stable_log(backend)
                if problem == "history_drift" and name == "both":
                    audit = audit.replace('"age_hash": 4', '"age_hash": 6', 1)
                print(audit, file=stdout)
            else:
                self.assertNotIn("PRIMAL_P1_STABLE_COMPACTION", env)
                self.assertNotIn("PRIMAL_DDGI_VARIANCE_FENCED", env)
            switches = (env["PRIMAL_P1_SC"], env["PRIMAL_P1_NANITE"])
            self.assertEqual(switches, tuple(str(int(v)) for v in stress.native.CASES[name]))
            lights = env["PRIMAL_TEST_LIGHT_FILE"]
            if backend == "vulkan":
                width, height = 1920, 1080
                print("[Part30.4] Loaded 2 meshes from Sponza.model\n[Part30.4] Scene proxies: 2\n"
                      "[VulkanDevice] Picked physical device: Test\n"
                      "[Part37] IBL wired to pipeline\n" f"[WorldLightFixture] loaded lights=1 file={lights}\n"
                      "[WorldGI.NativeExtent] image=1920x1080 desc=1920x1080\n[Pipeline] render=1920x1080\n"
                      "[WorldBounceReference] grid=30x17 cosine_samples=256 ok", file=stdout)
            else:
                width, height = 1280, 720
                print("[TestModularPipeline] Loaded 2 meshes\n[TestModularPipeline] Added 2 proxies\n"
                      "[MetalSponza] device=Test\n[P1] sc_on_demand requested=1 effective=0 atlas_ledger_live=6 ok\n"
                      "[TestModularPipeline] Vulkan-reference sunset IBL wired\n" f"[TestModularPipeline] Loaded 1 lights from {lights}\n[Pipeline] render=1280x720\n"
                      "[WorldBounceReference] grid=20x12 cosine_samples=256 ok", file=stdout)
            print(f"[OfflineSDFMerger] Loaded cache: {env['PRIMAL_SDF_CACHE_PATH']}", file=stdout)
            if images:
                self.assertNotIn("PRIMAL_P1_CYCLES", env)
                self.assertNotIn("SPONZA_TIMING_ONLY", env)
                self.assertEqual(env["SPONZA_CAPTURE_FRAME"], "120" if backend == "vulkan" else "121")
                path = Path(env["SPONZA_CAPTURE"])
                changed = ((problem == "difference" and name == "both") or
                           (problem == "control_drift" and sample == "A-2") or
                           (problem == "equal_drift" and sample in ("A-3", "SC")))
                payload = b"\x02" if changed else b"\x01"
                if problem != "missing" and not (problem == "missing_control" and sample == "A-3"):
                    raw = bytearray(3 * width * height)
                    raw[-1] = payload[0]
                    if problem == "corrupt_patch" and name == "SC":
                        for y in range(20, 32):
                            for x in range(20, 32):
                                off = (y * width + x) * 3
                                raw[off] = raw[off + 1] = raw[off + 2] = 200
                    path.write_bytes(f"P6\n{width} {height}\n255\n".encode() + bytes(raw))
                print((f"[DEBUG] Frame 120 captured to {path} ({width}x{height})" if backend == "vulkan"
                       else f"[SponzaCapture] saved {path}"), file=stdout)
            elif recovery:
                for key in ("PRIMAL_P1_CYCLES", "SPONZA_CAPTURE", "SPONZA_CAPTURE_FRAME",
                            "PRIMAL_SC_WARMUP_FRAMES", "SC_INDIRECT"):
                    self.assertNotIn(key, env)
                self.assertEqual(env["PRIMAL_SC_RADIOSITY_STRIDE"], "4")
            else:
                self.assertEqual(env["PRIMAL_P1_CYCLES"], "1")
                self.assertNotIn("SPONZA_CAPTURE", env)
                self.assertNotIn("SPONZA_CAPTURE_FRAME", env)
            print(problem, file=stdout)
            write_trace(trace_file, trace(backend, 0 if images else 1, name, recovery=recovery))
            return subprocess.CompletedProcess(command, 0)

        mode = ["--indirect-recovery"] if recovery else ["--images"] if images else ["--cycles", "1"]
        argv = ["--binary", str(binary), "--backend", backend, "--asset-dir", str(self.root),
                "--shader-root", str(self.root), "--out", str(target)] + mode
        if stable:
            argv.append("--stable-order")
        if visual_gate is not None:
            argv += ["--visual-gate", visual_gate]
        if repeats is not None:
            argv += ["--image-repeats", str(repeats)]
        with patch.object(stress.native, "git", side_effect=["a" * 40, ""]), \
             patch.object(stress.native, "shader_inputs", return_value={"shader": "1" * 64}), \
             patch.object(stress.native, "digest", side_effect=digest), \
             patch.dict(os.environ, PRIMAL_P1_PAGE_DRAW="1", PRIMAL_P1_CYCLES="9", SPONZA_TIMING_ONLY="1",
                        PRIMAL_P1_STABLE_COMPACTION="1", PRIMAL_DDGI_VARIANCE_FENCED="stale",
                        PRIMAL_P1_INDIRECT_RECOVERY="1", PRIMAL_SC_WARMUP_FRAMES="0", SC_INDIRECT="0",
                        SPONZA_CAPTURE="stale", SPONZA_CAPTURE_FRAME="4"), \
             patch.object(stress.subprocess, "run", side_effect=fake_host) as host, \
             redirect_stderr(io.StringIO()), redirect_stdout(io.StringIO()):
            code = stress.main(argv)
        self.assertEqual(host.call_count, (repeats or 1) + 3 if images else 1)
        self.assertFalse((target / "v5-sdf.cache").exists())
        report = json.loads((target / "report.json").read_text())
        self.assertFalse(report["p1_signed_off"])
        return code, report

    def test_stable_order_is_explicit_supplemental_image_evidence(self):
        for backend in ("vulkan", "metal"):
            code, report = self.run_fixture(backend, backend, images=True, stable=True)
            self.assertEqual(code, 0)
            self.assertEqual(report["scope"], "native_sponza_rgb8_stable_order_v1")
            self.assertIn("--stable-order", report["rerun_command"])
            self.assertEqual(report["order_profile"], stress.stable_order_profile(backend))
            history = report["runs"]["both"]["order_evidence"]["ddgi_history"]
            if backend == "vulkan":
                self.assertEqual((history["frames"], history["certificates"]), (121, 116))
            else:
                self.assertEqual(history, "unmeasured")
                self.assertEqual(report["status"], "fallback_observed")
        code, report = self.run_fixture("vulkan", "drift", True, "history_drift", stable=True)
        self.assertEqual((code, report["status"]), (1, "failed"))
        self.assertIn("DDGI history changed", report["reason"])
        code, report = self.run_fixture("metal", "pixel", True, "difference", stable=True)
        self.assertEqual((code, report["status"]), (1, "differences_observed"))
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            stress.main(["--backend", "metal", "--binary", "stub", "--out", str(self.root), "--stable-order"])

    def test_stable_order_rejects_malformed_audit_and_wrong_source(self):
        text = stable_log("vulkan")
        for before, after in (
            ("stage6_compact_stable", "stage6_compact_visible_list"),
            ("group=64", "group=32"), ("[CPU_STALL_AUDIT] ", ""),
            ('"submit_ok": 1', '"submit_ok": 0'), ('"overflow": false', '"overflow": true'),
            ('"volume": "Near"', '"volume": "Far"'), ('"variance_skip": 5', '"variance_skip": 0'),
            ('"updates": 220', '"updates": 219'), ('"variance_fenced": 1', '"variance_fenced": 0'),
            ('"ready": 1', '"ready": 0'), ('"list_ok": 1', '"list_ok": 0'),
            ('"gi_frame": 0', '"gi_frame": 1'), ('"age_hash": 4', '"age_hash": 0, "age_hash": 4'),
            ('"variance_accepted": 1', '"variance_accepted": 0'),
            ('"map_ok": 1', '"map_ok": 0'), ('"copy_completion": "certified"', '"copy_completion": "unknown"'),
            ('"ring_recorded_native": 3', '"ring_recorded_native": 4'),
            ('"variance_completed_serial": 2', '"variance_completed_serial": 1'),
            ("source-certified", "source-miss"), ("source_frame=3 ", "source_frame=2 "),
            ("source_ticket=4 ", "source_ticket=5 "), ("source_slot=0 ", "source_slot=1 "),
            ("source_native=3 ", "source_native=2 "), ("scene_epoch=2 ", "scene_epoch=1 "),
            ("completion_serial=2 ", "completion_serial=3 "), ("source_digest=911 ", "source_digest=912 "),
            ("generation=3 ", "generation=1 "), ("ring_ready=true", "ring_ready=false"),
            ("source_mismatch=false", "source_mismatch=true"),
        ):
            altered = text.replace(before, after, 1)
            self.assertNotEqual(text, altered)
            with self.subTest(before=before), self.assertRaises(ValueError):
                stress.stable_order_evidence(altered, "vulkan")
        for extra in (text.splitlines()[0], next(x for x in text.splitlines() if "source-certified" in x),
                      "falling back to the legacy N-2 ring map"):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                stress.stable_order_evidence(text + "\n" + extra, "vulkan")

    def test_process_modes_and_log_failures(self):
        for backend in ("vulkan", "metal"):
            code, report = self.run_fixture(backend, backend)
            self.assertEqual(code, 0)
            self.assertEqual(report["status"], "observed" if backend == "vulkan" else "fallback_observed")
            code, report = self.run_fixture(backend, backend + "-images", True)
            self.assertEqual(code, 0)
            self.assertEqual(report["image_repeats"], 1)
            self.assertEqual(report["A_vs_A_rgb8"], {})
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

    def test_recovery_reopens_twice_with_cold_then_warm_resolves(self):
        code, report = self.run_fixture("vulkan", "recovery", recovery=True)
        self.assertEqual((code, report["status"]), (0, "observed"))
        self.assertEqual((report["frames"], report["warmup"], report["cycles"]), (153, 120, None))
        self.assertIn("--indirect-recovery", report["rerun_command"])
        run = report["runs"]["both"]
        self.assertEqual((run["last_ticket"], run["completed_ticket"]), (153, 153))
        self.assertEqual(run["dispatches"], dict(trace=24, resolve=24, reconstruct=24, cold_resolve=3, warm_resolve=21))
        self.assertEqual([g["first_ticket"] for g in run["generations"]], [121, 132, 143])
        self.assertEqual(len({h for g in run["generations"] for h in g["handles"]}), 18)
        self.assertEqual(run["indirect_payload_readback"], "unmeasured")
        code, report = self.run_fixture("vulkan", "recovery-bad", problem="VUID-vkCmdDispatch-123", recovery=True)
        self.assertEqual((code, report["status"]), (1, "failed"))

    def test_three_independent_baselines_keep_the_same_workload(self):
        code, report = self.run_fixture("vulkan", "triplicate", True, repeats=3)
        self.assertEqual((code, report["image_repeats"]), (0, 3))
        self.assertIn("--images --image-repeats 3", report["rerun_command"])
        self.assertEqual(list(report["runs"]), ["A", "A-2", "A-3", "SC", "Nanite", "both"])
        self.assertEqual(list(report["A_vs_A_rgb8"]), ["A-2", "A-3"])
        self.assertEqual(set(report["candidate_vs_A_rgb8"]), {"SC", "Nanite", "both"})
        self.assertTrue(all(e["different_pixels"] == 0 for e in report["A_vs_A_rgb8"].values()))
        controls = [r for r in report["runs"].values() if r["case"] == "A"]
        for key in ("PRIMAL_P1_TRACE", "SPONZA_CAPTURE"):
            self.assertEqual(len({r["environment"][key] for r in controls}), 3)
        envs = [{k: v for k, v in r["environment"].items() if k not in ("PRIMAL_P1_TRACE", "SPONZA_CAPTURE")}
                for r in controls]
        self.assertEqual(envs, [envs[0]] * 3)

    def test_control_drift_does_not_allow_a_candidate_difference(self):
        code, report = self.run_fixture("metal", "control", True, "control_drift", 3)
        self.assertEqual((code, report["status"]), (1, "differences_observed"))
        self.assertEqual(report["A_vs_A_rgb8"]["A-2"]["different_pixels"], 1)
        self.assertEqual(report["A_vs_A_rgb8"]["A-3"]["different_pixels"], 0)
        self.assertTrue(all(e["different_pixels"] == 0 for e in report["candidate_vs_A_rgb8"].values()))
        code, report = self.run_fixture("metal", "both-drift", True, "equal_drift", 3)
        self.assertEqual((code, report["status"]), (1, "differences_observed"))
        self.assertEqual(report["A_vs_A_rgb8"]["A-3"], report["candidate_vs_A_rgb8"]["SC"])
        self.assertEqual(report["candidate_vs_A_rgb8"]["SC"]["max_abs"], 1)
        code, report = self.run_fixture("metal", "incomplete", True, "missing_control", 3)
        self.assertEqual((code, report["status"]), (1, "failed"))
        self.assertEqual(report["runs"]["A-3"]["status"], "failed")
        self.assertNotIn("candidate_vs_A_rgb8", report)

    def test_perceptual_visual_gate_tolerates_jitter_and_rejects_corrupt_patch(self):
        code, report = self.run_fixture("metal", "perceptual-jitter", True, "equal_drift", 3,
                                        visual_gate="perceptual")
        self.assertEqual((code, report["status"]), (0, "fallback_observed"))
        self.assertEqual(report["scope"], "native_sponza_rgb8_perceptual_v1")
        self.assertEqual(report["visual_gate"]["mode"], "perceptual")
        self.assertTrue(report["visual_gate"]["candidates"]["SC"]["passed"])
        self.assertEqual(report["candidate_vs_A_rgb8"]["SC"]["max_abs"], 1)

        code, report = self.run_fixture("metal", "perceptual-corrupt", True, "corrupt_patch", 3,
                                        visual_gate="perceptual")
        self.assertEqual((code, report["status"]), (1, "differences_observed"))
        self.assertFalse(report["visual_gate"]["candidates"]["SC"]["passed"])
        self.assertIn("max_outlier_blob", " ".join(report["visual_gate"]["candidates"]["SC"]["failures"]))

        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            stress.main(["--binary", str(self.root / "b"), "--backend", "metal", "--out", str(self.root / "bad-vg"),
                         "--images", "--stable-order", "--visual-gate", "perceptual"])


if __name__ == "__main__":
    unittest.main()
