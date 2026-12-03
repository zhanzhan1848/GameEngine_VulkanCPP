"""Check final Vulkan Player output for a physically lit untextured surface and two cameras."""
import argparse
import json
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib


def rgba(path):
    png = path.read_bytes()
    assert png.startswith(b'\x89PNG\r\n\x1a\n')
    data = bytearray()
    offset = 8
    while offset < len(png):
        length, kind = struct.unpack_from('>I4s', png, offset)
        payload = png[offset + 8:offset + 8 + length]
        if kind == b'IHDR':
            width, height, bits, color = struct.unpack_from('>IIBB', payload)
            assert (width, height, bits, color) == (128, 96, 8, 6)
        if kind == b'IDAT':
            data.extend(payload)
        offset += length + 12
    raw = zlib.decompress(data)
    stride = 1 + width * 4
    assert len(raw) == stride * height
    # The Player's PNG encoder emits unfiltered RGBA8 scanlines.
    assert all(raw[row * stride] == 0 for row in range(height))
    pixels = b''.join(raw[y * stride + 1:(y + 1) * stride] for y in range(height))
    assert all(a == 255 for a in pixels[3::4])
    return pixels


def capture(exe, dest, name, rgb, yaw):
    scene = dest / (name + '.primalrun')
    camera_x, camera_z = -5 * math.sin(yaw), -5 * math.cos(yaw)
    scene.write_text(f'''# primal-runtime-scene v2
entity
name "camera"
pos {camera_x} 0 {camera_z}
rot 0 {yaw} 0
camera 0 52 0.1 80 1
end
entity
name "untextured receiver"
builtin box
end
entity
name "point"
pos 0 0 -2.5
light 1 1000 {rgb} 8 0 0 1 v2_rad_half 1 1
end
''')
    with (dest / (name + '.log')).open('w') as log:
        subprocess.run([exe, '--world-gi', '--offscreen', '--scene', scene, '--width', '128',
                        '--height', '96', '--record', dest / name, '--record-frames', '2',
                        '--record-every', '4'], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120)
    image = rgba(dest / name / 'frame_0001.png')
    cx = 4 * (48 * 128 + 64)
    return list(image[cx:cx + 4])


def check(exe, dest):
    for name, yaw in (('front', 0), ('turn', math.radians(30))):
        dark = capture(exe, dest, name + '-empty', '0 0 0', yaw)
        red = capture(exe, dest, name + '-red', '1 0 0', yaw)
        blue = capture(exe, dest, name + '-blue', '0 0 1', yaw)
        print(json.dumps(dict(camera=name, dark=dark, red=red, blue=blue)), flush=True)
        assert red[0] > dark[0] + 20 and red[0] > red[2] + 20
        assert blue[2] > dark[2] + 20 and blue[2] > blue[0] + 20


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('player', type=Path)
    parser.add_argument('--evidence', type=Path)
    args = parser.parse_args()
    if args.evidence:
        args.evidence.mkdir(parents=True, exist_ok=True)
        check(args.player.resolve(), args.evidence.resolve())
    else:
        with tempfile.TemporaryDirectory() as directory:
            check(args.player.resolve(), Path(directory))
