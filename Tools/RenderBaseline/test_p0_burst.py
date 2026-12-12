"""Synthetic, CPU-only negative controls for motion replay receipts."""
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

if __package__:
    from . import p0_burst as burst, test_p0_upload as fx
else:
    import p0_burst as burst
    import test_p0_upload as fx


def fixture(forced=False):
    count = 16
    guards = count * 128 + 8 * (64 + 1024)
    mode = "overflow" if forced else "normal"
    rows = []
    lines = [fx.DEVICE]
    for phase, start in enumerate((0, 120, 240, 300, 360)):
        lines.append(f"[CamScript] frame={start} phase={phase} (camera)")
    for frame in range(burst.TOTAL):
        stage = sum(frame >= i for i in (120, 240, 300, 360))
        lines.append(f"[FRAME_TIMING] frame={frame} slot={frame%3} phase={stage} timing_only=1 "
                     f"interval_ms={frame} fence_valid=1 fence_serial={frame//3+1} acquire_ok=1")
    lines.append(f"[P0Burst] source frame=60 meshes={count} diffuse_mesh=32 vertex_hash=41 pixel_hash=42 combined=43")
    for f, prime in zip(burst.FRAMES, (60, 220, 320)):
        row = fx.pair()[int(forced)]
        vertex = fx.group(count, burst.BIG, count, staged=count, submit=count, idle=count, is_buffer=True)
        vertex["vma_create"].update(calls=0, ns=0, max_ns=0)
        row.update(window=f"sponza_burst_{f}_{mode}", vertex=vertex, fixture_upload_ns=110,
                   geometry_ns=100, materials_ns=10, readback_bytes=burst.PAYLOAD+guards, readback_fnv1a64=43)
        rows.append(row)
        lines.append(f"[P0Burst] primed frame={prime} for={f}")
        lines.append(f"[P0Burst] verified frame={f} overflow={int(forced)} payload={burst.PAYLOAD} "
                     f"guards={guards} hash=43 verify_ns=101")
        lines.append(f"[P0Burst] submitted frame={f} draws=100 dispatches=16 ring_offset={row['high_water_bytes']}")
    settings = dict(PRIMAL_VK_UPLOAD_BURST=mode, SPONZA_CAM_SCRIPT="1", SPONZA_MAX_FRAMES=str(burst.TOTAL))
    return rows, "\n".join(lines), settings


def check(rows, log, settings, report):
    report.setdefault("workload", {"vertex": (393, 5165024, 393, 335424, [])})
    for row in rows:
        burst.audit.validate(row, log, "Fixture GPU", replay=True)
    return burst.receipts(rows, log, settings, report)


class TestBurst(unittest.TestCase):
    def test_both_modes(self):
        report = {}
        for force in (False, True):
            result = check(*fixture(force), report)
            self.assertEqual([r["frame"] for r in result], [180, 270, 360])
            self.assertEqual(result[0]["including_verification_cpu_interval_ms"], 181.0)
            self.assertEqual(result[0]["texture_queue_idle_ns"], int(force)*2)
            self.assertEqual(result[0]["texture_fence_ns"], int(not force))

    def test_launch_keeps_startup_and_motion_separate(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = SimpleNamespace(out=Path(tmp), timeout=2, adapter="Fixture GPU")
            report = dict(runs={})
            for mode in ("normal", "overflow"):
                rows, log, settings = fixture(mode == "overflow")
                startup = fx.startup()
                v = startup["vertex"]
                v.update(bytes=5165024, largest_bytes=335424,
                         request_sizes=[fx.bucket(14, 392, 4829600), fx.bucket(19, 1, 335424)])
                v["destination"][0]["vma_bytes"] = v["staging"][0]["vma_bytes"] = v["bytes"]
                log += "\n" + "\n".join(line for line in fx.SCENE[len(fx.DEVICE):].splitlines()
                                         if not line.startswith("[FRAME_TIMING]")).replace(
                    "SPONZA_MAX_FRAMES=1 reached — clean exit at frame 1",
                    f"SPONZA_MAX_FRAMES={burst.TOTAL} reached — clean exit at frame {burst.TOTAL}")

                def execute(command, env, cwd, stdout, **kwargs):
                    Path(env["PRIMAL_VK_UPLOAD_AUDIT"]).write_text(
                        "".join(json.dumps(row)+"\n" for row in [startup, *rows]))
                    stdout.write(log.encode())
                    return SimpleNamespace(returncode=0)

                with patch.object(burst.audit.subprocess, "run", side_effect=execute):
                    burst.audit.launch(args, report, mode, Path(__file__), Path(tmp),
                                       fx.SETTINGS | settings, "hit", replay=burst.receipts)
                self.assertEqual(len(report["runs"][mode]["replay"]), 3)

    def test_default_upload_excludes_replay(self):
        rows, log, settings = fixture()
        with self.assertRaises(ValueError):
            burst.audit.validate(rows[0], log, "Fixture GPU")

    def test_wrong_window_or_readback(self):
        for field in ("fixture_upload_ns", "readback_bytes", "readback_fnv1a64", "overflows",
                      "reserved_bytes", "pending_before_flush", "high_water_bytes", "errors"):
            rows, log, settings = fixture(True)
            rows[0][field] += 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                check(rows, log, settings, {})
        rows, log, settings = fixture()
        with self.assertRaises(ValueError):
            check(rows[:2], log, settings, {})
        with self.assertRaises(ValueError):
            check(rows[::-1], log, settings, {})

    def test_wrong_production_or_source_evidence(self):
        for before, after in (("submitted frame=360", "submitted frame=359"), ("fence_valid=1", "fence_valid=0"),
                              ("guards=10752", "guards=10751"), ("draws=100", "draws=0"),
                              ("frame=240 phase=2", "frame=240 phase=1"), ("for=180", "for=181"),
                              ("frame=180 slot=0", "frame=181 slot=0"), ("hash=43", "hash=99"),
                              ("verify_ns=101", "verify_ns=19999"), ("fence_serial=2", "fence_serial=1"),
                              ("[P0Burst] source", "[P0Burst] failed"), ("acquire_ok=1", "acquire_ok=0")):
            rows, log, settings = fixture()
            self.assertIn(before, log)
            with self.subTest(before=before), self.assertRaises(ValueError):
                check(rows, log.replace(before, after, 1), settings, {})

    def test_validate_both_directions_and_device(self):
        for group, field in (("vertex", "mapped_writes"), ("vertex", "staged_writes"),
                             ("ring", "coherent_mappings"), ("fallback", "coherent_mappings")):
            rows, log, settings = fixture(True)
            rows[1][group][field] ^= 1
            with self.subTest(field=field), self.assertRaises(ValueError):
                check(rows, log, settings, {})
        rows, log, settings = fixture()
        with self.assertRaises(ValueError):
            check(rows, log + "\nVUID-vkCmdCopyBuffer-srcBuffer-00118", settings, {})

    def test_only_reservation_changes(self):
        report = {}
        check(*fixture(), report)
        rows, log, settings = fixture(True)
        for before, after in (("vertex_hash=41", "vertex_hash=98"), ("diffuse_mesh=32", "diffuse_mesh=31"),
                              ("dispatches=16", "dispatches=15")):
            with self.subTest(field=before), self.assertRaises(ValueError):
                check(rows, log.replace(before, after), settings, report)


if __name__ == "__main__":
    unittest.main()
