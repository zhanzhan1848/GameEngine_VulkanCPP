"""Check the robot lamp bake with a small stand-in for the packed Meshy GLB."""

from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from robot_play_emission import robot_emission_mask


class RobotEmissionTest(unittest.TestCase):
    def test_lamps_follow_bind_positions_across_islands_and_leave_back_dark(self):
        # The lamp centres are inside the triangles, far from every vertex.
        # The last patch sits at the chest height but on the robot's back.
        width, height = 80, 64
        positions, uvs, indices = [], [], []
        patches = ((-.03, 1.6697, .085), (.03, 1.6697, .085),
                   (0, 1.3934, .122), (0, 1.3934, -.122))
        for number, (x, y, z) in enumerate(patches):
            for dx, dy in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                positions.extend((x + dx * .006, y + dy * .012, z))
                uvs.extend(((10.5 + 20 * number + 8 * dx) / width, (14.5 - 12 * dy) / height))
            indices.extend(4 * number + index for index in (0, 1, 2, 0, 2, 3))

        primitive = {"attributes": {"POSITION": 0, "TEXCOORD_0": 1}, "indices": 2}
        doc = {"meshes": [{"primitives": [primitive]}], "accessors": [], "bufferViews": []}
        data = bytearray()
        for component, kind, fmt, values in ((5126, "VEC3", "3f", positions),
                                             (5126, "VEC2", "2f", uvs),
                                             (5125, "SCALAR", "I", indices)):
            doc["accessors"].append({"bufferView": len(doc["bufferViews"]), "type": kind,
                                     "componentType": component, "count": len(values) * 4 // struct.calcsize(fmt)})
            doc["bufferViews"].append({"buffer": 0, "byteOffset": len(data)})
            data.extend(struct.pack("<" + fmt[-1] * len(values), *values))

        with patch("robot_play_emission.read_glb", return_value=(doc, data)):
            mask = robot_emission_mask(Path("fixture.glb"), width, height)
        self.assertEqual(len(mask), width * height)
        for col in (10, 30, 50):
            self.assertEqual(mask[14 * width + col], 255)
            self.assertEqual(mask[(height - 15) * width + col], 0)
        self.assertTrue(0 < mask[17 * width + 50] < 255)
        self.assertEqual(mask[20 * width + 50], 0)
        self.assertEqual(mask[14 * width + 70], 0)


if __name__ == "__main__":
    unittest.main()
