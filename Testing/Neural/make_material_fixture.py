#!/usr/bin/env python3
"""Generate a reproducible synthetic RGB clay-brick base color."""

import argparse
import math
from pathlib import Path
import struct


def write_fixture(output):
    width, height = 127, 95
    pixels = bytearray()
    for y in range(height):
        for x in range(width):
            course = y // 16
            brick_x = (x + 14 * (course % 2)) % 28
            brick_y = y % 16
            interior = min(brick_x, 27 - brick_x, brick_y, 15 - brick_y)
            blend = min(interior / 2, 1)
            grain = 2 * math.sin(x * 0.47 + y * 0.71) + 2 * math.cos(x * 0.13 - y * 0.24)
            tone = 12 * math.sin(x * 0.067 + course * 1.4) + 5 * math.cos(y * 0.11)
            rgb = [round(mortar * (1 - blend) + (clay + grain + tone) * blend)
                   for mortar, clay in ((155, 172), (148, 86), (136, 60))]
            pixels.extend(reversed(rgb))
    header = struct.pack("<BBBHHBHHHHBB", 0, 0, 2, 0, 0, 0, 0, 0, width, height, 24, 32)
    output.write_bytes(header + pixels)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    write_fixture(parser.parse_args().output)
