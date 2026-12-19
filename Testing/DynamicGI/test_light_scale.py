"""CPU checks for the two-room input and upload oracle. No GPU coverage."""
import math
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import light_scale as scale


def point_table(lines):
    """Synthetic std430 point records in the supplied order."""
    data = bytearray(struct.pack("<4I", 2, len(lines), 1, 0))
    for line in lines:
        v = list(map(float, line.split()))
        data.extend(struct.pack("<16f4I8f", *v[2:5], v[12], *v[8:11], v[11]/(4*math.pi),
                                *v[5:8], v[14], v[13], .005, 0, 0, int(v[0]), 1, int(v[15]), 1,
                                *([0]*8)))
    return data


class ScaleFixture(unittest.TestCase):
    def test_late_marker_survives_input_shuffles_and_detects_truncation(self):
        for count in (65, 257):
            lines = scale.lamps(count, "sparse", 0).splitlines()[1:]
            table = point_table(lines)
            self.assertEqual(int(lines[-1].split()[0]), (1 << 22) | 7002)
            for seed in (0, 17, 31, 53):
                shuffled = scale.lamps(count, "sparse", seed).splitlines()[1:]
                with self.subTest(count=count, seed=seed):
                    self.assertEqual(scale.verify_table(table, shuffled)["marker_index"], count-1)
                    with self.assertRaises(ValueError):
                        scale.verify_table(point_table(lines[:-1]), shuffled)

    def test_wrong_order_duplicate_and_wrong_snapshot(self):
        lines = scale.lamps(8, "sparse", 0).splitlines()[1:]
        dense = scale.lamps(8, "dense", 0).splitlines()[1:]
        for wrong in (lines[::-1], lines[:-1] + lines[:1], dense):
            with self.assertRaises(ValueError):
                scale.verify_table(point_table(wrong), lines)
        self.assertEqual(scale.verify_table(point_table([]), [])["count"], 0)

    def test_direct_card_excludes_history(self):
        class Frame:
            resources = {("SurfaceCache.WorldLights", "table"): {"bytes": 16}}

            def read(self, group, name, fmt, xy=None):
                return {"table": (point_table([]),), "DeferredOutput": (0, 0, 0, 1),
                        "lighting": (2, 1, 1, 1), "without_direct": (1, 1, 1, 1)}[name]

        self.assertEqual(scale.sample(Frame(), [])["card"], [1, 0, 0])


if __name__ == "__main__":
    unittest.main()
