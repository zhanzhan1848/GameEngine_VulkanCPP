"""CPU-only checks for the two-room replay driver."""

import json
from pathlib import Path
import tempfile
import unittest

from Testing.DynamicGI import p4_trajectory as replay


class TestP4Trajectory(unittest.TestCase):
    def test_camera_work_is_separate_from_light_motion(self):
        start, cut = replay.PHASES["fixed_camera"]
        self.assertGreaterEqual(start, 120)
        self.assertLess(cut, 720)
        self.assertEqual(len({replay.camera(f) for f in range(start, cut)}), 1)
        self.assertGreater(len({replay.snapshot(f) for f in range(start, cut)}), 2)
        self.assertNotEqual(replay.camera(cut - 1), replay.camera(cut))
        self.assertEqual(len({replay.snapshot(f) for f in range(cut - 1, 728)}), 1)
        travel, settled = replay.PHASES["fast_travel"]
        self.assertGreater(len({replay.camera(f) for f in range(travel, settled)}), 1)
        self.assertEqual(len({replay.camera(f) for f in range(settled, 728)}), 1)

    def test_static_replay_reuses_one_file_and_detects_changed_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            frames = root / "frames"
            frames.mkdir()
            lamp = frames / "123.txt"
            lamp.write_text("world-lights-v1\n4201306 1 -1 1 0 0 0 1 1 0 0 100 8 1 0 1\n")
            key = (1, "sparse", "static", "single")
            row = dict(zip(replay.wlg1_cpu.FIELDS, key), fixture=lamp.name, record_fnv64="123", shadow_flags=1)
            source = frames / "frames.jsonl"
            source.write_text("".join(json.dumps(dict(row, frame=f)) + "\n" for f in range(8)))
            report = dict(status="observed", frames_sha256=replay.wlg1_cpu.sha(source),
                          fixtures={lamp.name: replay.wlg1_cpu.sha(lamp)}, trajectory_sha256="seed")
            (root / "report.json").write_text(json.dumps(report))
            info = replay.prepare_case(root, key, root / "trajectory")
            lines = Path(info["trajectory"]).read_text().splitlines()[1:]
            self.assertEqual([line.split()[:2] for line in lines], [[str(f), "123"] for f in range(728)])
            lamp.write_text("world-lights-v1\n")
            with self.assertRaisesRegex(ValueError, "changed light fixture"):
                replay.prepare_case(root, key, root / "other")
