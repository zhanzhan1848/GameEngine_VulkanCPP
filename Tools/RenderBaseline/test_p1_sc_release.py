"""CPU-only tests of Windows Vulkan atlas lifetime replay."""
from __future__ import annotations

from collections import defaultdict
from contextlib import redirect_stdout
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from Tools.RenderBaseline import check_p1_sc_release as check
from Tools.RenderBaseline.test_p1_stress import write_trace
from Tools.RenderBaseline.test_p1_windows_sponza import ADAPTER, LOG, SETTINGS, sample_trace

SHA = "1" * 40
OTHER = "[VmaLifetime] create block=100 offset=64 bytes=16 block_bytes=4096 dedicated=0 name=unrelated buffer"
NAMES = ("SurfaceCache_Lighting_NoDirect_0", "SurfaceCache_Lighting_NoDirect_1",
         "SurfaceCache_Lighting_NoDirect_2", "SurfaceCache_IndirectOut_0",
         "SurfaceCache_IndirectOut_1", "SurfaceCache_IndirectOut_2")


def recording():
    rows = sample_trace(cycles=20)
    events, slots = defaultdict(list), defaultdict(int)
    backing, allocations, last = {}, {}, {}
    for e in rows:
        if e.get("owner") != "sc":
            continue
        key, gen, kind = e["id"], e["generation"], e["kind"]
        if kind in (3, 4):
            e["slot"] = (e["ticket"] - 1) % 3
        if kind == 0:
            # The Windows host opens/closes before submitting its one-based ticket.
            e["frame"] -= 1
            slot = slots[gen]
            slots[gen] += 1
            block = 100 + slot + 6 * ((gen - 1) % 2)
            e["vma_block_id"] = block
            backing[key] = (gen << 32) | block
            allocations[key] = (f"block={block} offset=0 bytes=33554432 block_bytes=33554432 "
                                f"dedicated=1 name={NAMES[slot]}")
            events[e["frame"]].append("[PRIMAL:INFO][RHI] [VmaLifetime] create " + allocations[key])
        elif kind == 4:
            e["frame"] -= 1
            last[key] = e["ticket"]
        elif kind == 5:
            if e["ticket"] == last[key]:
                e["frame"] = last[key]
            events[e["frame"]].extend((
                "[VmaLifetime] release " + allocations[key],
                f"[P1SCRelease] handle={backing[key]} last_use={last[key]} completed={e['ticket']}"))
        e["rhi_backing"] = backing[key] ^ (1 << 63)
    log = [OTHER, OTHER.replace("create", "release")]
    for frame in range(328):
        log.extend(events[frame])
        log.append(f"[FRAME_TIMING] frame={frame} slot={frame % 3} timing_only=1 fence_valid=1 acquire_ok=1 "
                   f"fence_serial={frame + 1} render_cpu_ms=1 submit_ms=1 begin_ms=1 fence_ms=1 acquire_ms=1 endframe_ms=1")
    log.append(OTHER)
    return rows, log


class TestSCRelease(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.folder = self.root / "stress"
        self.folder.mkdir()
        self.trace = self.folder / "p1.jsonl"
        self.rows, self.log = recording()
        write_trace(self.trace, self.rows)

    def replay(self, lines):
        return check.verify(self.trace, "\n".join(lines))

    def test_twenty_cycles_with_reused_memory_and_slot_numbers(self):
        r = self.replay(self.log)
        self.assertEqual(r["status"], "observed")
        self.assertEqual(r["cycles_with_in_flight_reopen"], 20)
        self.assertEqual(r["reused_sc_block_ids"], 468)
        self.assertEqual(r["peak_live_sc_block_bytes"], 384 * 1024 * 1024)
        for k in ("ledger_retirements", "vma_creates", "vma_release_calls", "synchronous_returns"):
            self.assertEqual(r[k], 480)

    def test_no_evidence_of_return_is_only_an_observation(self):
        old = [s for s in self.log if "[P1SCRelease]" not in s]
        for lines, coverage in ((old, 480), ([s for s in old if "[VmaLifetime]" not in s], 0)):
            r = self.replay(lines)
            self.assertEqual(r["status"], "insufficient")
            self.assertEqual(r["vma_release_calls"], coverage)
            self.assertEqual(r["synchronous_returns"], 0)

    def test_allocation_mismatch_and_live_alias(self):
        index = next(i for i, s in enumerate(self.log) if "release block=100 offset=0" in s)
        for old, new in (("block=100", "block=106"), ("offset=0", "offset=16"), ("bytes=33554432", "bytes=1"),
                         ("block_bytes=33554432", "block_bytes=64"), ("dedicated=1", "dedicated=0"),
                         ("NoDirect_0", "NoDirect_1"), ("offset=", "missing=")):
            lines = self.log.copy()
            lines[index] = lines[index].replace(old, new, 1)
            with self.subTest(old=old), self.assertRaises(ValueError):
                self.replay(lines)
        for index in (2, index):
            lines = self.log.copy()
            lines.insert(index, OTHER)
            with self.subTest(position=index), self.assertRaisesRegex(ValueError, "live SC|overlapping"):
                self.replay(lines)

    def test_missing_duplicate_and_wrong_generation_or_ticket(self):
        index = next(i for i, s in enumerate(self.log) if "[P1SCRelease]" in s)
        marker = self.log[index]
        for replacement in ([], [marker, marker], [marker.replace("handle=4294967396", "handle=12884901988")],
                            [marker.replace("last_use=9", "last_use=8")], [marker.replace("completed=10", "completed=11")],
                            [marker + " completed=10"]):
            with self.subTest(replacement=replacement), self.assertRaises(ValueError):
                self.replay(self.log[:index] + replacement + self.log[index + 1:])
        for tag in ("release block=100 offset=0", "[FRAME_TIMING] frame=36 ", "[P1SCRelease]"):
            lines = self.log.copy()
            del lines[max(i for i, s in enumerate(lines) if tag in s)]
            with self.subTest(missing=tag), self.assertRaises(ValueError):
                self.replay(lines)

    def test_frame_evidence_must_match_submission(self):
        index = next(i for i, s in enumerate(self.log) if "[FRAME_TIMING] frame=8 " in s)
        for before, after in (("slot=2", "slot=1"), ("fence_valid=1", "fence_valid=0"), ("acquire_ok=1", "acquire_ok=0")):
            lines = self.log.copy()
            lines[index] = lines[index].replace(before, after)
            with self.subTest(field=before), self.assertRaises(ValueError):
                self.replay(lines)

    def test_no_extra_gc_window_or_early_destroy(self):
        start = next(i for i, s in enumerate(self.log) if "release block=100 offset=0" in s)
        for frame in (10, 14):
            lines = self.log.copy()
            pair = lines[start:start + 2]
            del lines[start:start + 2]
            index = next(i for i, s in enumerate(lines) if f"[FRAME_TIMING] frame={frame} " in s)
            lines[index:index] = pair
            with self.subTest(frame=frame), self.assertRaises(ValueError):
                self.replay(lines)
        first = next(e for e in self.rows if e.get("owner") == "sc" and e["kind"] == 5)
        first["frame"] += 3
        write_trace(self.trace, self.rows)
        with self.assertRaisesRegex(ValueError, "first eligible completion"):
            self.replay(self.log)

    def test_invalid_binding_or_incomplete_cycles(self):
        first = next(e for e in self.rows if e.get("owner") == "sc")
        first["vma_dedicated"] = 0
        write_trace(self.trace, self.rows)
        with self.assertRaisesRegex(ValueError, "dedicated"):
            self.replay(self.log)
        write_trace(self.trace, sample_trace(cycles=19))
        with self.assertRaises(ValueError):
            self.replay(self.log)

    def receipt(self, lines, **overrides):
        env = dict(SETTINGS, RHI_TEST_PLATFORM="vulkan", PRIMAL_P1_CYCLES="20", PRIMAL_P1_SC="1",
                   PRIMAL_P1_NANITE="1", PRIMAL_FRAME_TIMING="1", SPONZA_TIMING_ONLY="1",
                   PRIMAL_P1_SHARE_LINEAR_MAPS="1", PRIMAL_P1_VMA_EVENTS="1",
                   PRIMAL_P1_VULKAN_COMPLETED_SC_RELEASE="1")
        env["SPONZA_MAX_FRAMES"] = "328"
        env.update(overrides)
        text = LOG.replace("120", "328") + "\n".join(lines)
        log = self.folder / "render.log"
        log.write_text(text, encoding="utf-8")
        (self.folder / "exit-code.txt").write_text("0")
        run = dict(case="both", frames=328, status="observed", returncode=0, adapter_samples=[dict(name=ADAPTER)],
                   scene=check.win.scene(text, env, ADAPTER)[0], environment=env)
        for path in (log, self.trace):
            run[path.name + "_sha256"] = check.stress.native.digest(path)
        (self.folder / "run.json").write_text(json.dumps(run))
        report = dict(scope="windows_vulkan_sponza_owner_lifecycle", phase="P1", sha=SHA,
                      tracked_changes=[], untracked_sources=[], profile="sponza_shared_linear_maps_1080p",
                      status="failed", runs=dict(stress=run))
        (self.root / "report.json").write_text(json.dumps(report))

    def test_bound_to_raw_capture_and_separate_from_gates(self):
        self.receipt(self.log)
        result = check.analyze(self.root, SHA)
        self.assertEqual(result["status"], "observed")
        self.assertEqual(result["source_report_status"], "failed")
        self.assertFalse(result["driver_budget_verified"])
        self.assertFalse(result["p1_signed_off"])
        with self.assertRaisesRegex(ValueError, "revision"):
            check.analyze(self.root, "2" * 40)
        with (self.folder / "render.log").open("a") as dest:
            dest.write("changed")
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            check.analyze(self.root, SHA)
        self.receipt(self.log, PRIMAL_P1_VULKAN_COMPLETED_SC_RELEASE="0")
        with self.assertRaisesRegex(ValueError, "switches"):
            check.analyze(self.root, SHA)

    def test_insufficient_cli_fails_closed(self):
        self.receipt([line for line in self.log if "[P1SCRelease]" not in line])
        output = io.StringIO()
        with patch("sys.argv", ["check", str(self.root), "--expected-sha", SHA]), redirect_stdout(output):
            self.assertNotEqual(check.main(), 0)
        self.assertEqual(json.loads(output.getvalue())["status"], "insufficient")


if __name__ == "__main__":
    unittest.main()
