"""CPU-only checks for the P1 Player command matrix, logs and gate failures."""

from __future__ import annotations

from contextlib import nullcontext, redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from Tools.RenderBaseline.test_p1_info_queue import queue_log
from unittest.mock import patch

from Tools.RenderBaseline import run_p1_player as player


def log_text(backend="metal", case="both", entry="internal", suite="room"):
    sc, nanite = player.native.CASES[case]
    deferred = sc and backend != "metal"
    frames = {"room": 40, "door": 115, "lights": 6}[suite]
    lines = [f"[player] active RHI backend={backend}",
             f"[player] world GI ready: {player.API[backend]} deferred, surface cache, software BVH and bounce GI",
             "[player] record summary: frames=2 rendered=40 avgCaptureMs=1" if suite == "room"
             else f"[player] dryrun complete: {frames} frames",
             "[WorldBounceReference] grid=30x17 cosine_samples=256 ok"]
    lines.append("[P1PlayerDevice] hardware=1 adapter=Example GPU")
    if backend == "d3d12":
        lines += ["[D3D12:init] stage 1.2 debug layer enabled", "[D3D12:init] FL=c200 adapter=hw)",
                  "[D3D12:init] FL=c100 adapter=hw)", queue_log()]
    if backend == "vulkan":
        lines.append("Initialized with validation layers enabled.")
    if sc and not deferred:
        lines.append("[P1] sc_on_demand requested=1 effective=0 atlas_ledger_live=6 owner_live_handles=6")
    for event, frame in (("initialized", 0), ("first_completed", 1), ("before_shutdown", frames), ("drained", frames)):
        row = dict(event=event, entry=entry if frame else "none", frame=frame, submitted=frame, completed=frame,
                   failed=0, sc_requested=int(sc), sc_effective=int(deferred), nanite_requested=int(nanite),
                   nanite_effective=int(nanite))
        for owner, live, size in (("sc", 6, 201326592), ("nanite", 1, 268435456)):
            if (owner == "sc" and deferred) or (owner == "nanite" and nanite):
                live, size = 0, 0
            stats = dict(live=live, bytes=size, retiring=0, retiring_bytes=0, peak_bytes=size, failures=0)
            if event == "drained":
                stats.update(live=0, bytes=0)
            row.update({owner + "_" + k: v for k, v in stats.items()})
        lines.append("[P1Player] " + " ".join(f"{k}={v}" for k, v in row.items()))
    lines.extend(("[PRIMAL:INFO][Player] [P1PlayerExit] completed=asset_workers",
                  "[P1PlayerExit] completed=asset_system"))
    if backend == "vulkan":
        lines.extend(("[PRIMAL:INFO][RHI] [P1VulkanExit] completed=wait",
                      "[PRIMAL:INFO][RHI] [P1VulkanExit] completed=device",
                      "[PRIMAL:INFO][RHI] [P1VulkanExit] completed=messenger",
                      "[PRIMAL:INFO][RHI] [P1VulkanExit] begin=instance",
                      "[PRIMAL:INFO][RHI] [P1VulkanExit] completed=instance",
                      "[P1PlayerExit] completed=engine"))
    lines.append("[player] clean exit")
    return "\n".join(lines) + "\n"


def cycle_log(backend, entry, steps=16):
    last = 8 + 20 * steps
    end = last + 40
    lines = log_text(backend, entry=entry).replace("rendered=40", f"rendered={end}").splitlines()
    template = next(line for line in lines if "event=first_completed " in line)
    first = next(i for i, line in enumerate(lines) if "[P1Player]" in line)
    result = lines[:first]
    generation = 0
    events = [("initialized", 0), ("first_completed", 1)]
    events.extend(("switch_completed", frame) for frame in range(9, last + 1))
    events.extend([("before_shutdown", end), ("drained", end)])
    for event, frame in events:
        step = (frame - 9) % steps if 9 <= frame <= last else None
        sc, nanite = step not in (4, 11, 12), step not in (4, 10, 11)
        generation += int(step in (4, 10))
        atlas = step != 6 and event != "drained" and (backend == "metal" or not sc or step in (0, 2))
        data = dict(item.split("=", 1) for item in template.split()[1:])
        data.update(event=event, entry="none" if not frame else entry,
                    frame=frame, submitted=frame, completed=frame,
                    debug_view=21 if step in (0, 2) else 0,
                    scale_ppm=1500000 if step == 6 else 2000000,
                    sc_requested=int(sc), nanite_requested=int(nanite), nanite_effective=int(nanite),
                    sc_effective=int(sc and step != 6 and backend != "metal"),
                    sc_live=6 if atlas else 0, sc_bytes=player.SC_BYTES if atlas else 0,
                    nanite_live=int(not nanite), nanite_bytes=0 if nanite else player.POOL_BYTES,
                    sc_peak_bytes=player.SC_BYTES if frame >= 9 or backend == "metal" else 0,
                    nanite_peak_bytes=player.POOL_BYTES if generation else 0)
        if event != "drained" and steps == 16:
            data["pool_generation"] = generation
        result.append("[P1Player] " + " ".join(f"{k}={v}" for k, v in data.items()))
    result.extend(lines[first + len(player.EVENTS):])
    return "\n".join(result) + "\n"


def write_json(path, payload):
    path.write_text(json.dumps(payload), encoding="utf-8")


def packages(root, door):
    for pose in (("offscreen",) if door else player.POSES):
        world = root / (pose + "-world")
        world.mkdir(parents=True)
        (world / "project.primalworld").write_bytes((pose + str(door)).encode())
    write_json(root / "reference.json", {"corner": [1, 0, 0], "sealed": [0, 0, 0]})


class TestP1Player(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.player = self.root / "PrimalPlayer"
        self.player.write_bytes(b"test player")
        self.inputs = self.root / "rooms"
        packages(self.inputs, False)
        packages(self.inputs / "door", True)
        self.calls = []
        self.problem = ""

    def parse(self, log, backend="metal", case="both", entry="internal", suite="room"):
        path = self.root / "player.log"
        path.write_text(log, encoding="utf-8")
        return player.read_player_log(path, backend, case, entry, suite)

    def test_player_does_not_inherit_runner_vulkan_overrides(self):
        with patch.dict(os.environ, {"VK_ICD_FILENAMES": "software.json", "vk_layer_path": "stale",
                                     "VK_INSTANCE_LAYERS": "other", "PRIMAL_P1_SC": "1",
                                     "VULKAN_SDK": "installed"}, clear=True):
            self.assertEqual(player.clean_environment(), {"VULKAN_SDK": "installed"})

    def test_private_instance_fault_evidence(self):
        scratch = self.root / "faults"
        scratch.mkdir()
        sample = b"vkDestroyInstance c0000005 validation 000000000001cc02\n"
        known = scratch / "primal-instance-fault-12"
        known.write_bytes(sample)
        (scratch / "primal-instance-fault-42").write_bytes(sample.replace(
            b"validation 000000000001cc02", b"unknown 0000000000000000"))
        for key, bad in enumerate((sample.replace(b"validation", b"C:/host.dll"),
                                   sample.replace(b"validation", b"unknown"),
                                   sample.replace(b"00000000", b"00007fff"),
                                   sample.replace(b"c0000005", b"80000003"),
                                   sample + sample, sample.rstrip(), b"x" * 97)):
            (scratch / f"primal-instance-fault-{key}").write_bytes(bad)
        (scratch / "primal-instance-fault-shared").write_bytes(sample)
        self.assertEqual(player.instance_faults(scratch), [
            dict(site="vkDestroyInstance", exception="c0000005", module="validation", offset="000000000001cc02"),
            dict(site="vkDestroyInstance", exception="c0000005", module="unknown", offset=None)])

    def test_instance_trace_whitelist_and_multiple_calls(self):
        scratch = self.root / "traces"
        scratch.mkdir()
        def record(seq, row):
            (scratch / f"primal-instance-trace-1-{seq}").write_bytes(row)

        pack = player.INSTANCE_TRACE.pack
        record(1, pack(b"PKV1", 2, 1, 0, 0, 0))
        record(2, pack(b"PKV1", 2, 1, 1, 2, 0x1cc02))
        record(3, pack(b"PKV1", 1, 1, 2, 0, 0))
        record(4, pack(b"PKV1", 2, 2, 0, 0, 0))
        record(5, pack(b"PKV1", 2, 3, 0, 0, 0))
        record(6, pack(b"PKV1", 0, 3, 0, 0, 0))
        expected = player.instance_traces(scratch)
        self.assertEqual(len(expected), 6)
        self.assertEqual(expected[0], dict(site="vkDestroyInstance", observer="armed",
                                          entered=True, returned=True, first_chance=None))
        self.assertEqual(expected[1]["first_chance"], dict(exception="c0000005", thread="caller",
                                                          module="validation", offset="0001cc02"))
        self.assertEqual(expected[2]["first_chance"], dict(exception="c0000005", thread="other",
                                                          module="unknown", offset=None))
        self.assertFalse(expected[2]["returned"])
        self.assertEqual([t["observer"] for t in expected[3:5]], ["unavailable", "busy"])
        self.assertFalse(expected[5]["entered"])
        valid = pack(b"PKV1", 1, 1, 2, 3, 0x4a)
        record("shared", valid)
        record(0, valid)
        for seq, row in enumerate((b"", valid[:-1], valid + b"x", valid + valid, valid.replace(b"PKV1", b"path"),
                                   pack(b"PKV1", 3, 1, 1, 1, 1), pack(b"PKV1", 2, 9, 1, 1, 1),
                                   pack(b"PKV1", 1, 1, 3, 1, 1), pack(b"PKV1", 1, 2, 1, 1, 1),
                                   pack(b"PKV1", 1, 1, 2, 10, 1), pack(b"PKV1", 1, 1, 1, 0, 1),
                                   pack(b"PKV1", 1, 1, 0, 1, 1), pack(b"PKV1", 0, 1, 1, 1, 1)), 7):
            record(seq, row)
        self.assertEqual(player.instance_traces(scratch), expected)

    def test_private_exception_exports_only_safe_codes(self):
        scratch = self.root / "private"
        scratch.mkdir()
        header = b"signal=3221225477 addr=0x7ffd12345678\n"
        (scratch / "primal-crash-1").write_bytes(header + b"ENV=secret\n")
        (scratch / "primal-crash-2").write_bytes(header.replace(b"3221225477", b"1234567890"))
        (scratch / "primal-crash-3").write_bytes(b"error\n" + header)
        (scratch / "primal-crash-shared").write_bytes(header)
        self.assertEqual(player.collect_exit_evidence(scratch, self.root, "d3d12"),
                         ["Player unhandled exception snapshot"])
        self.assertEqual(json.loads((self.root / "crash-codes.json").read_text()),
                         {"exceptions": ["c0000005", "other"]})
        self.assertFalse((self.root / "crash").exists())

    def test_first_chance_av_and_incomplete_instance_have_different_verdicts(self):
        for case, stage, observer, expected in (("caught", 2, 1, 0), ("unfinished", 1, 1, 1),
                                                 ("no_observer", 2, 2, 0), ("not_removed", 2, 4, 1)):
            scratch = self.root / f"scratch-{case}"
            scratch.mkdir()
            thread = 0 if observer == 2 else 2
            (scratch / "primal-instance-trace-12-1").write_bytes(
                player.INSTANCE_TRACE.pack(b"PKV1", stage, observer, thread, 0, 0))
            with self.subTest(case=case), patch.object(player, "nullcontext", return_value=nullcontext(str(scratch))), \
                    patch.object(player.tempfile, "TemporaryDirectory", return_value=nullcontext(str(scratch))):
                code, result = self.run_fixture(case, "--suite", "lights", "--case", "both", backend="vulkan")
                self.assertEqual(code, expected, result)
                run = result["runs"]["both-lights-paired"]
                self.assertEqual(run["returncode"], 0)
                self.assertEqual(len(run["players"]), 4)
                self.assertEqual(bool(run["unmet"]), bool(expected))
                self.assertTrue((self.root / case / "both-lights-paired/instance-traces.json").exists())


    def test_hardware_and_validation_are_required(self):
        data = log_text("d3d12")
        self.assertEqual(self.parse(data, "d3d12")["adapter"], "Example GPU")
        for before, after in (("hardware=1", "hardware=0"), ("adapter=hw", "adapter=WARP"),
                              ("debug layer enabled", "debug layer disabled"), ("denied=0", "denied=8"),
                              ("discarded=0", "discarded=1"), ("[P1InfoQueue]", "missing")):
            with self.subTest(before), self.assertRaises(ValueError):
                self.parse(data.replace(before, after), "d3d12")
        for extra in ("[P1PlayerDevice] hardware=1 adapter=Example GPU", "severity=CORRUPTION",
                      "storage filter denied", "InfoQueue validation failed", "message count limit dropped"):
            with self.subTest(extra), self.assertRaises(ValueError):
                self.parse(data + "\n" + extra, "d3d12")

    def test_persistent_checkout_reports_source_changes_separately(self):
        with patch.object(player.native, "git", side_effect=[
                "?? out/", "Engine/private.cpp\nEngine/trace.log\nEngine/header.h\ncmake/CMakeLists.txt",
                "a" * 40, "Engine/another.cpp"]):
            report = player.native.source_status()
        self.assertTrue(report["worktree_dirty"])
        self.assertEqual(report["tracked_changes"], ["Engine/another.cpp"])
        self.assertEqual(report["untracked_sources"], ["Engine/private.cpp", "Engine/header.h", "cmake/CMakeLists.txt"])

    def test_policy_evidence(self):
        for backend in player.API:
            for case in player.native.CASES:
                for entry in player.ENTRIES:
                    receipt = self.parse(log_text(backend, case, entry), backend, case, entry)
                    self.assertEqual(receipt["sc_fallback"], backend == "metal" and case in ("SC", "both"))
                    self.assertEqual(receipt["snapshots"]["drained"]["completed"], 40)

    def test_exit_must_follow_drain_once(self):
        clean = "[player] clean exit"
        for backend in player.API:
            log = log_text(backend)
            missing = log.replace(clean, "")
            for invalid in (missing, missing + clean + " failed", log + clean, clean + "\n" + missing):
                with self.subTest(backend=backend, end=invalid[-54:]), self.assertRaisesRegex(ValueError, "shutdown marker"):
                    self.parse(invalid, backend)

    def test_owned_workers_must_stop_after_drain_before_assets(self):
        for backend in player.API:
            log = log_text(backend)
            stopped = "[P1PlayerExit] completed=asset_workers"
            released = "[P1PlayerExit] completed=asset_system"
            for wrong in (log.replace(stopped, ""), log.replace(released, ""), log + stopped,
                          log.replace(stopped, released).replace(released + "\n" + released, released + "\n" + stopped)):
                with self.subTest(backend=backend), self.assertRaisesRegex(ValueError, "shutdown marker"):
                    self.parse(wrong, backend)

    def test_vulkan_destroy_instance_must_complete_before_engine_exit(self):
        log = log_text("vulkan")
        wait, device, messenger, begin, instance, engine, clean = log.splitlines()[-7:]
        for marker in (wait, device, messenger, begin, instance):
            for invalid in (log.replace(marker, ""), log.replace(marker, marker + "\n" + marker)):
                with self.subTest(marker=marker), self.assertRaisesRegex(ValueError, "shutdown marker"):
                    self.parse(invalid, "vulkan")
        with self.assertRaisesRegex(ValueError, "shutdown marker"):
            self.parse(log.replace(wait, "[VulkanDevice] Shutdown wait failed: -4"), "vulkan")
        self.parse(log.replace(engine, "[PRIMAL:INFO][Player] " + engine), "vulkan")
        # A crash between messenger and instance destruction still leaves
        # a complete frame ledger, including the final drain receipt.
        for tail in ((messenger, begin), (begin, instance, engine, clean), (messenger, begin, engine, clean),
                     (messenger, begin, instance, clean), (messenger, begin, instance, engine, engine, clean),
                     (begin, instance, messenger, engine, clean), (messenger, begin, engine, instance, clean),
                     (messenger, begin, instance, clean, engine)):
            with self.subTest(tail=tail), self.assertRaisesRegex(ValueError, "shutdown marker"):
                self.parse(log[:log.index(messenger)] + "\n".join(tail) + "\n", "vulkan")

    def test_room_cycle_requires_all_fences_switches_and_restoration(self):
        path = self.root / "log"
        for backend in player.API:
            for entry in player.ENTRIES:
                with self.subTest(backend=backend, entry=entry):
                    path.write_text(cycle_log(backend, entry))
                    valid = player.audit_player_log(path, backend, "both", entry, "room", 20)
                    self.assertEqual(valid["unmet"], [])
                    self.assertEqual(len(valid["snapshots"]["completed_switches"]), 320)
                    self.assertEqual(valid["snapshots"]["drained"]["completed"], 368)
                    self.assertEqual(valid["snapshots"]["rollback"],
                                     dict(steps_per_cycle=16, pool_generations=40,
                                          requested=dict(SC=20, A=20, Nanite=20, both=20)))

    def test_room_cycle_rejects_old_receipts_and_independent_switch_failures(self):
        path = self.root / "log"
        def parse(value):
            path.write_text(value)
            return player.audit_player_log(path, "vulkan", "both", "internal", "room", 20)
        self.assertTrue(parse(cycle_log("vulkan", "internal", steps=10))["unmet"])
        text = cycle_log("vulkan", "internal")
        for frame, old, new in [
                (100, "completed=100 ", "completed=99 "), (9, "debug_view=21", "debug_view=0"),
                (15, "scale_ppm=1500000", "scale_ppm=2000000"), (13, "nanite_live=1", "nanite_live=0"),
                (368, "frame=368 ", "frame=40 "), (9, "sc_live=6", "sc_live=0"),
                (11, "sc_retiring=0", "sc_retiring=1"), (16, "scale_ppm=2000000", "scale_ppm=nan"),
                (19, "nanite_requested=0", "nanite_requested=1"), (19, "pool_generation=2", "pool_generation=1"),
                (20, "pool_generation=2", "pool_generation=3"), (20, "sc_effective=0", "sc_effective=1"),
                (21, "nanite_effective=1", "nanite_effective=0"), (22, "sc_requested=1", "sc_requested=0"),
                (23, "sc_retiring=0", "sc_retiring=1"), (24, "pool_generation=2", ""),
                (328, "pool_generation=40", "pool_generation=39")]:
            with self.subTest(frame=frame, old=old):
                line = next(s for s in text.splitlines() if f" frame={frame} " in s)
                self.assertIn(old, line)
                self.assertTrue(parse(text.replace(line, line.replace(old, new, 1), 1))["unmet"])
        self.assertTrue(parse("\n".join(s for s in text.splitlines() if " frame=87 " not in s))["unmet"])

    def test_failure_and_missing_workload(self):
        log = log_text()
        for old, new in (
            ("[P1] sc_on_demand", "[missing]"),
            ("[P1Player] event=initialized", "lost"),
            ("entry=internal", "entry=external"),
            ("submitted=40", "submitted=39"),
            ("completed=1", "completed=0"),
            ("failed=0", "failed=1"),
            ("sc_effective=0", "sc_effective=1"),
            ("nanite_requested=1", "nanite_requested=0"),
            ("nanite_effective=1", "nanite_effective=0"),
            ("nanite_peak_bytes=0", "nanite_peak_bytes=1"),
            ("sc_bytes=201326592", "sc_bytes=0"),
            ("sc_live=6", "sc_live=5"),
            ("sc_live=0", "sc_live=6"),
            ("sc_retiring_bytes=0", "sc_retiring_bytes=8"),
            ("nanite_retiring=0", ""),
            ("sc_failures=0", "sc_failures=1"),
            ("cosine_samples=256", "cosine_samples=32"),
            ("active RHI backend=metal", "active RHI backend=d3d12"),
            ("frames=2 rendered=40", "frames=1 rendered=1"),
        ):
            with self.subTest(old=old), self.assertRaises(ValueError):
                self.parse(log.replace(old, new, 1))
        for failure in ("VUID-vkCmdDraw-0001", "ERROR", "VK_ERROR_DEVICE_LOST", "Device removed",
                        "[WorldLights] in-flight slot", "MTLCommandBufferErrorDomain", log):
            with self.subTest(failure=failure[:20]), self.assertRaises(ValueError):
                self.parse(log + failure)
        with self.assertRaises(ValueError):
            self.parse(log_text("vulkan").replace("validation layers enabled", "disabled"), "vulkan")

    def test_vulkan_warning_visible_and_errors_still_fail(self):
        warning = "[PRIMAL:WARN][RHI] [Vulkan validation] WARN: unused shader output"
        result = self.parse(log_text("vulkan") + warning, "vulkan")
        self.assertEqual(result["diagnostics"]["other_diagnostics"], {"WARN: unused shader output": 1})
        for fault in ("[PRIMAL:ERROR][RG] [RG_TEX] unknown",
                      "[PRIMAL:ERROR][RHI] [Vulkan validation] ERROR: resource state",
                      warning + " VUID-vkCmdDraw-0001"):
            with self.subTest(fault=fault), self.assertRaises(ValueError):
                self.parse(log_text("vulkan") + fault, "vulkan")

    def test_metal_error_channel_is_scoped_and_diagnostics_are_visible(self):
        retry = "[PRIMAL:ERROR][RHI] [MetalShader] Failed to create library from binary: Invalid library file\n"
        source = "[PRIMAL:INFO][RHI] [MetalShader] Compiling from source... (size: 1024 bytes)\n"
        trace = ("[PRIMAL:ERROR][Engine] Library is being loaded.\n"
                 "[PRIMAL:ERROR][RHI] [MetalBuffer] Tracked buf opts=0x200 size=256 mem=3\n"
                 "[PRIMAL:ERROR][Render] [SSR] Execute abort: trace pipeline INVALID\n")
        result = self.parse(trace + retry + source + log_text())
        self.assertEqual(result["diagnostics"]["trace_counts"]["MSL source retry"], 1)
        self.assertEqual(result["diagnostics"]["other_diagnostics"],
                         {"[SSR] Execute abort: trace pipeline INVALID": 1})
        for line in (retry, "[PRIMAL:ERROR][RHI] [MetalShader] Library creation failed.",
                     "[PRIMAL:ERROR][Render] [SurfaceCache] lighting failed",
                     "[PRIMAL:ERROR][RHI] [MetalBuffer] Tracked buf opts=0x0 VK_ERROR_DEVICE_LOST",
                     "[PRIMAL:ERROR][RHI] [MetalDescSet] UPDATE SKIP: write binding=1 type=8",
                     "[PRIMAL:ERROR][Engine] unknown issue", "[PRIMAL:ERROR][RHI] MetalFenceTimeout"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                self.parse(log_text() + line)
        path = self.root / "faults.log"
        path.write_text("VUID-test-1\nDevice removed\n" + log_text().replace("completed=40", "completed=9"),
                        encoding="utf-8")
        errors = player.audit_player_log(path, "metal", "both", "internal", "room")["unmet"]
        self.assertEqual(len(errors), 4)
        self.assertIn("drained: expected completed=40", errors)

    def fake_command(self, command, *, cwd, env, stdout, stderr, **kwargs):
        self.calls.append(command)
        script = Path(command[1]).name
        if "--exporter" in command:
            packages(Path(command[2]), "door" in script)
            return subprocess.CompletedProcess(command, 0)
        self.assertNotIn("PRIMAL_WORLD_BOUNCE_SAMPLES", env)
        self.assertNotIn("PRIMAL_P1_PAGE_DRAW", env)
        self.assertEqual(env["PRIMAL_P1_PLAYER"], "1")
        self.assertEqual(env["PYTHONUTF8"], "1")
        backend = command[command.index("--backend") + 1]
        flags = tuple(env["PRIMAL_P1_" + k] == "1" for k in ("SC", "NANITE"))
        case = next(name for name, values in player.native.CASES.items() if values == flags)
        suite = next(name for name, path in player.SCRIPTS.items() if path == script)
        if self.problem == "host_failure":
            return subprocess.CompletedProcess(command, 1)

        def write_log(folder, route):
            folder.mkdir(parents=True, exist_ok=True)
            if "--p1-room-cycles" in command:
                self.assertEqual((case, suite, command[command.index("--p1-room-cycles") + 1]), ("both", "room", "20"))
                log = cycle_log(backend, route)
            else:
                log = log_text(backend, case, route, suite)
            (folder / "player.log").write_text(log, encoding="utf-8")

        if suite == "lights":
            self.assertNotIn("PRIMAL_TEST_PLAYER_GRAPH_ENTRY", env)
            target = Path(command[command.index("--evidence") + 1])
            data = {}
            for package in ("mixed", "empty"):
                write_log(target / package / "render", "internal")
                write_log(target / package / "external", "external")
                scene = target / (package + ".primalrun")
                scene.write_bytes(package.encode())
                different = self.problem == "table_changed" and case == "SC"
                data[package] = dict(compared_entries=2, frames=[2, 6], package_sha256=player.native.digest(scene),
                                     snapshot_sha256=("b" if different else "a") * 64)
        else:
            route = env["PRIMAL_TEST_PLAYER_GRAPH_ENTRY"]
            self.assertEqual(env["PRIMAL_GI_VIS_DIVISOR"], "4")
            self.assertEqual(env["PRIMAL_SC_RADIOSITY_STRIDE"], "4")
            target = Path(command[2])
            run = command[command.index("--run-name") + 1]
            if self.problem == "asset_changed":
                (target / "offscreen-world/project.primalworld").write_text("changed")
            if suite == "room":
                self.assertEqual(command[command.index("--bounce-samples") + 1], "256")
                self.assertEqual(command[command.index("--spacing") + 1], "64")
                data = {}
                for pose in player.POSES:
                    write_log(target / (pose + "-" + run), route)
                    data[pose] = {"direct": [1, 0, 0], "indirect": [1, 0, 0]}
                if self.problem == "missing_pose":
                    del data["sealed"]
                write_json(target / (run + "-measurements.json"),
                           dict(measured=data, reference=json.loads((target / "reference.json").read_text())))
            else:
                write_log(target / run, route)
                data = {"close": {"settled_frames": 1}, "reopen": {"settled_frames": 1}}
                checks = dict(open_before_close=True, direct_zero_every_frame=True, close_settled_within_32=True,
                              reopen_settled_within_32=self.problem != "door_failed")
                frames = range(1, 115 if self.problem == "missing_frame" else 116)
                write_json(target / run / "door-response.json",
                           dict(transitions=data, checks=checks, frames=[dict(frame=f) for f in frames]))
        stdout.write(json.dumps(data).encode())
        return subprocess.CompletedProcess(command, 0)

    def run_fixture(self, name, *extra, backend="metal"):
        out = self.root / name
        args = ["--binary", str(self.player), "--backend", backend, "--shader-root", str(self.root),
                "--out", str(out), *extra]
        with patch.object(player.native, "git", side_effect=["", "", "a" * 40, ""]), \
             patch.object(player.native, "shader_inputs", return_value={"source": "a" * 64}), \
             patch.dict(os.environ, PRIMAL_P1_PAGE_DRAW="1", PRIMAL_TEST_PLAYER_GRAPH_ENTRY="stale",
                        PRIMAL_WORLD_BOUNCE_SAMPLES="1"), \
             patch.object(player.subprocess, "run", side_effect=self.fake_command), \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            code = player.main(args)
        report = json.loads((out / "report.json").read_text())
        self.assertFalse(report["p1_signed_off"])
        return code, report

    def test_full_matrix_one_export_shared_packages(self):
        exporter = self.root / "PrimalBuild"
        exporter.write_bytes(b"exporter")
        code, result = self.run_fixture("full", "--exporter", str(exporter))
        self.assertEqual((code, result["status"]), (0, "fallback_observed"))
        self.assertEqual(sum("--exporter" in cmd for cmd in self.calls), 2)
        self.assertEqual(len(result["runs"]), 20)
        self.assertEqual(sum(len(run["players"]) for run in result["runs"].values()), 56)
        self.assertEqual(len(result["packages"]), 7)
        self.assertIn("--rooms", result["rerun_argv"])
        self.assertEqual(result["runs"]["both-door-external"]["players"]["door"]["entry"], "external")

    def test_opt_in_cycles_use_both_entries_and_only_the_combined_room(self):
        code, report = self.run_fixture("cycles", "--rooms", str(self.inputs), "--room-cycles", "20")
        self.assertEqual(code, 0)
        self.assertEqual(sum("--p1-room-cycles" in c for c in self.calls), 2)
        for entry in ("internal", "external"):
            players = report["runs"]["both-room-" + entry]["players"]
            self.assertEqual(set(players), set(player.POSES))
            for item in players.values():
                self.assertEqual(item["snapshots"]["rollback"]["pool_generations"], 40)
                self.assertEqual(item["snapshots"]["drained"]["completed"], 368)

    def test_isolated_debug_case_and_immutable_inputs(self):
        code, result = self.run_fixture("debug", "--rooms", str(self.inputs), "--suite", "door",
                                        "--case", "Nanite", "--entry", "external")
        self.assertEqual((code, result["status"]), (0, "observed"))
        self.assertEqual(list(result["runs"]), ["Nanite-door-external"])
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(len(result["packages"]), 2)
        self.assertFalse((self.inputs / "door/Nanite-door-external").exists())
        self.problem = "asset_changed"
        code, result = self.run_fixture("mutate", "--rooms", str(self.inputs), "--suite", "door",
                                        "--case", "both", "--entry", "internal")
        self.assertEqual(code, 1)
        self.assertIn("changed the shared room inputs", result["reason"])
        self.assertNotEqual((self.inputs / "door/offscreen-world/project.primalworld").read_bytes(), b"changed")

    def test_original_gates_are_mandatory(self):
        for suite, problem in (("lights", "host_failure"), ("lights", "table_changed"), ("room", "missing_pose"),
                               ("door", "door_failed"), ("door", "missing_frame")):
            self.problem = problem
            with self.subTest(problem=problem):
                args = [] if suite == "lights" else ["--rooms", str(self.inputs), "--case", "both"]
                code, result = self.run_fixture(problem, "--suite", suite, "--entry", "internal", *args)
                self.assertEqual((code, result["status"]), (1, "failed"))
                if problem == "host_failure":
                    self.assertEqual(len(result["runs"]["A-lights-paired"]["unmet"]), 5)

    def shader_fixture(self, api, shaders, shared, build, *, windows=False, scope=None):
        with patch.object(player, "_shader_inputs", return_value=shaders), \
             patch.object(player, "_build_inputs", return_value=build):
            code, report = self.run_fixture("player", "--suite", "lights", backend=api)
        self.assertEqual(code, 0)
        scene = self.root / "scene"
        scene.mkdir()
        write_json(scene / "shader-inputs.json", shared)
        if scope is None:
            scope = f"windows_{api}_sponza_owner_lifecycle" if windows else "native_sponza_rgb8"
        write_json(scene / "report.json", dict(phase="P1", backend=api, scope=scope, sha=report["sha"],
                   binary_sha256="b" * 64, shader_inputs_sha256=player.native.digest(scene / "shader-inputs.json")))
        root = self.root / "player"

        def check(**kwargs):
            return player.verify_player_shaders(root, scene, report["sha"], api, windows=windows, **kwargs)

        return root, scene, report, check

    def test_local_perceptual_scene_scope_is_accepted_and_wrong_scopes_rejected(self):
        shaders = {player.METAL_ROOT + name + ".metal": "a" * 64 for name in ("Forward/DeferredLighting_world",
                   "Lumen/WorldBounceReference", "Lumen/WorldBounceReconstruct", "Lumen/SurfaceCacheLightEval_world")}
        root, scene, report, check = self.shader_fixture(
            "metal", shaders, shaders, dict(kind="cmake_metal", metallib_sha256="b" * 64),
            scope="native_sponza_rgb8_perceptual_v1")
        self.assertEqual(check()["shared_products"], 4)
        scene_report = json.loads((scene / "report.json").read_text())
        for label, patch_fields in (
            ("stable_order_scope", {"scope": "native_sponza_rgb8_stable_order_v1"}),
            ("unknown_scope", {"scope": "native_sponza_other"}),
            ("wrong_sha", {"sha": "f" * 40}),
            ("wrong_backend", {"backend": "vulkan"}),
            ("same_binary", {"binary_sha256": report["binary_sha256"]}),
        ):
            with self.subTest(label):
                write_json(scene / "report.json", {**scene_report, **patch_fields})
                with self.assertRaisesRegex(ValueError, "distinct hosts"):
                    check()
        write_json(scene / "report.json", scene_report)
        self.assertEqual(check()["shared_products"], 4)

    def test_metal_scene_inputs_and_launches_are_independent(self):
        shaders = {player.METAL_ROOT + name + ".metal": "a" * 64 for name in ("Forward/DeferredLighting_world",
                   "Lumen/WorldBounceReference", "Lumen/WorldBounceReconstruct", "Lumen/SurfaceCacheLightEval_world")}
        root, scene, report, check = self.shader_fixture("metal", shaders, shaders,
                                                       dict(kind="cmake_metal", metallib_sha256="b" * 64))
        self.assertEqual(check()["shared_products"], 4)
        self.assertFalse(check()["runtime_binding_verified"])
        with self.assertRaisesRegex(ValueError, "distinct hosts"):
            player.verify_player_shaders(root, root, report["sha"], "metal")
        for field in ("command", "rerun_argv"):
            changed = json.loads(json.dumps(report))
            changed["runs"]["A-lights-paired"][field] = changed["runs"]["SC-lights-paired"][field]
            write_json(root / "report.json", changed)
            with self.subTest(field), self.assertRaisesRegex(ValueError, "command"):
                check()
        changed = json.loads(json.dumps(report))
        changed["runs"]["A-lights-paired"]["environment"]["PRIMAL_SHADER_ROOT"] = "different"
        write_json(root / "report.json", changed)
        with self.assertRaisesRegex(ValueError, "shader root"):
            check()
        # Re-sign every Player reference after changing one digest. Only the
        # separate Sponza evidence can reveal this consistent substitution.
        write_json(root / "shader-inputs.json", {**shaders, next(iter(shaders)): "c" * 64})
        report["shader_inputs_sha256"] = player.native.digest(root / "shader-inputs.json")
        for label, run in report["runs"].items():
            run["shader_inputs_sha256"] = report["shader_inputs_sha256"]
            write_json(root / label / "run.json", run)
        write_json(root / "report.json", report)
        with self.assertRaisesRegex(ValueError, "inventory mismatch"):
            check()
        (scene / "shader-inputs.json").unlink()
        with self.assertRaises(FileNotFoundError):
            check()

    def test_vulkan_world_products_require_independent_build(self):
        from Tools.RenderBaseline.run_p1_windows_sponza import REQUIRED_SHADERS
        shared = {player.VK_ROOT + k: "a" * 64 for k in REQUIRED_SHADERS}
        world = self.root / "world_shaders"
        for name in player.PLAYER_FRAGMENTS:
            path = world / name.removeprefix(player.VK_ROOT)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(name.encode())
        (world / "built.stamp").touch()
        products = player._world_products(world)
        root, _, report, check = self.shader_fixture("vulkan", shared | products, shared,
                                                     dict(kind="cmake_vulkan", products=products), windows=True)
        self.assertEqual(check()["build"], "cmake_vulkan")
        (root / "shader-build.json").unlink()
        with self.assertRaises(FileNotFoundError):
            check(world_shaders=world)
        del report["shader_build_sha256"]
        write_json(root / "report.json", report)
        with self.assertRaisesRegex(ValueError, "fingerprint"):
            check(world_shaders=world)
        for label, run in report["runs"].items():
            del run["shader_inputs_sha256"]
            write_json(root / label / "run.json", run)
        write_json(root / "report.json", report)
        with self.assertRaisesRegex(ValueError, "independent"):
            check()
        self.assertEqual(check(world_shaders=world)["build"], "external_cmake_comparison")
        path.write_bytes(b"stale CMake product")
        with self.assertRaisesRegex(ValueError, "inventory mismatch"):
            check(world_shaders=world)

    def test_d3d12_recipe_and_twin_audits_match_registered_cso_only(self):
        from Tools.RenderBaseline.run_p1_windows_sponza import REQUIRED_SHADERS
        shared = {k.removesuffix(".spv") + ".cso": dict(sha256="a" * 64) for k in REQUIRED_SHADERS}
        products = {player.DXIL_ROOT + k: v["sha256"] for k, v in shared.items()}
        orphan = player.DXIL_ROOT + "unlisted.cso"
        build = dict(kind="dxil", manifest_sha256="c" * 64, products=products)
        root, scene, _, check = self.shader_fixture("d3d12", products | {orphan: "b" * 64}, shared, build, windows=True)
        for folder in (root, scene):
            write_json(folder / "twin-audit.json", dict(manifest_sha256="c" * 64))
        result = check()
        self.assertEqual(result["unlisted_cso"], [orphan])
        self.assertEqual(result["shared_products"], len(products))
        write_json(scene / "twin-audit.json", dict(manifest_sha256="d" * 64))
        with self.assertRaisesRegex(ValueError, "twin audit"):
            check()

    def test_collector_rejects_shader_change_during_run(self):
        with patch.object(player, "_shader_inputs", side_effect=[{"x": "a" * 64}, {"x": "b" * 64}]):
            code, report = self.run_fixture("drift", "--case", "A", "--suite", "lights")
        self.assertEqual(code, 1)
        self.assertIn("changed the Player shader inputs", report["reason"])

    def test_requires_inputs_and_new_output(self):
        base = ["--binary", str(self.player), "--backend", "vulkan", "--out", str(self.root)]
        for extra in ([], ["--suite", "lights"], ["--exporter", "one", "--rooms", "two"]):
            with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                player.main(base + extra)


if __name__ == "__main__":
    unittest.main()
