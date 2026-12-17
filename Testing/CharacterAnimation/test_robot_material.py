"""Check the actual cooked TEXR bytes without downloading the Meshy sources."""

from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
from prepare_default_play import cook_texture
from PIL import Image


class RobotMaterialTest(unittest.TestCase):
    def test_robot_only_inverts_v_and_cooks_satin_maps(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "rows.ppm"
            output = source.with_suffix(".texture")
            # A black top half, a neutral bottom half and one distinctive
            # last texel catch both an omitted V flip and a reversed U axis.
            source.write_bytes(b"P6\n16 16\n255\n" + bytes(128 * 3) +
                               bytes([184]) * (127 * 3) + bytes([37, 0, 255]))
            for slot, first, last in (
                (None, (0, 0, 0), (0, 0, 0)),
                ("normal", (184, 184, 184), (37, 0, 255)),
                ("albedo", (159, 180, 194), (50, 32, 251)),
                ("orm", (184, 192, 40), (37, 85, 56)),
            ):
                with self.subTest(slot=slot):
                    cook_texture(source, output, robot_slot=slot)
                    data = output.read_bytes()
                    self.assertEqual(data[:4], b"TEXR")
                    offset = 40 + struct.unpack_from("<I", data, 8)[0]
                    width, height, layers, flags, levels, fmt, size = struct.unpack_from("<7I", data, offset)
                    self.assertFalse(flags & 0x80)
                    self.assertEqual((width, height, layers, levels), (16, 16, 1, 5 if slot else 1))
                    self.assertEqual(fmt, 29 if slot == "albedo" else 28)
                    pixels = zlib.decompress(data[offset + 28:offset + 28 + size])
                    self.assertEqual(pixels[16:20], bytes((*first, 255)))
                    self.assertEqual(pixels[76:80], bytes((*last, 255)))
                    pos = 0
                    for level in range(levels):
                        side = 16 >> level
                        self.assertEqual(struct.unpack_from("<4I", pixels, pos),
                                         (side, side, side * 4, side * side * 4))
                        pos += 16 + side * side * 4
                    self.assertEqual(pos, len(pixels))

    def test_leaf_alpha_requires_an_explicit_tag_and_round_trips(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "leaf.png"
            output = source.with_suffix(".texture")
            image = Image.new("RGBA", (16, 16), (10, 40, 25, 255))
            image.putpixel((0, 0), (10, 40, 25, 0))
            image.save(source)
            for clipped in (False, True):
                cook_texture(source, output, alpha_clip=clipped)
                data = output.read_bytes()
                offset = 40 + struct.unpack_from("<I", data, 8)[0]
                self.assertEqual(struct.unpack_from("<3I", data, offset + 12), (0x102 if clipped else 2, 1, 28))
                self.assertEqual(zlib.decompress(data[offset + 28:])[16:], image.tobytes())

    def test_lamp_mask_preserves_color_and_filters_separately(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "lamp.ppm"
            output = source.with_suffix(".texture")
            source.write_bytes(b"P6\n16 16\n255\n" + bytes(16 * 16 * 3))
            mask = bytearray(16 * 16)
            mask[-16] = 255  # Top left after the V flip.
            with patch("robot_play_emission.robot_emission_mask", return_value=mask):
                cook_texture(source, output, robot_slot="albedo", robot_mesh=Path("robot.glb"))
            data = output.read_bytes()
            offset = 40 + struct.unpack_from("<I", data, 8)[0]
            self.assertEqual(struct.unpack_from("<3I", data, offset + 12), (0x80, 5, 29))
            pixels = zlib.decompress(data[offset + 28:])
            self.assertEqual(pixels[16:24], bytes((76, 245, 255, 0, 22, 32, 45, 255)))
            second = 16 + 16 * 16 * 4 + 16
            self.assertGreater(pixels[second + 2], 45)
            self.assertEqual(pixels[second + 3], 191)


if __name__ == "__main__":
    unittest.main()
