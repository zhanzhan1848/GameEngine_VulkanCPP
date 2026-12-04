"""Check final Vulkan Player output for a physically lit untextured surface and two cameras."""
import argparse
import json
import math
import os
from pathlib import Path
import struct
import shutil
import subprocess
import sys
import tempfile
import zlib


def rgba(path, expected_size=(128, 96)):
    png = path.read_bytes()
    assert png.startswith(b'\x89PNG\r\n\x1a\n')
    data = bytearray()
    offset = 8
    while offset < len(png):
        length, kind = struct.unpack_from('>I4s', png, offset)
        payload = png[offset + 8:offset + 8 + length]
        if kind == b'IHDR':
            width, height, bits, color = struct.unpack_from('>IIBB', payload)
            assert (width, height) == expected_size and (bits, color) == (8, 6)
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


def capture(exe, dest, name, rgb, yaw, *, rectangle=None, rotation=0.):
    scene = dest / (name + '.primalrun')
    camera_x, camera_z = -5 * math.sin(yaw), -5 * math.cos(yaw)
    lamp = f'light 1 1000 {rgb} 8 0 0 1 v2_rad_half 1 1'
    if rectangle is not None:
        lamp = f'light 3 200 {rgb} 8 0 0 1 v3_rect 1 1.5 0.5 {int(rectangle)} 1'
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
rot 0 {rotation} 0
{lamp}
end
''')
    log_path = dest / (name + '.log')
    with log_path.open('w+b') as log:
        try:
            subprocess.run([exe, '--world-gi', '--offscreen', '--scene', scene, '--width', '128',
                            '--height', '96', '--fixed', '--record', dest / name, '--record-frames', '2',
                            '--record-every', '4'], stdout=log, stderr=subprocess.STDOUT, check=True, timeout=120,
                           env=dict(os.environ, PRIMAL_TONE_ADAPT="0", PRIMAL_TONE_EV="0"))
            image = rgba(dest / name / 'frame_0001.png')
        except Exception:
            # CTest records this stream before TemporaryDirectory removes the case.
            print(f"Player capture failed for {name}", file=sys.stderr, flush=True)
            log.seek(0)
            shutil.copyfileobj(log, sys.stderr.buffer)
            sys.stderr.buffer.flush()
            raise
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
    front = capture(exe, dest, 'rectangle-front', '1 0 0', 0, rectangle=False)
    back = capture(exe, dest, 'rectangle-back', '1 0 0', 0, rectangle=False, rotation=math.pi)
    two = capture(exe, dest, 'rectangle-both', '1 0 0', 0, rectangle=True, rotation=math.pi)
    print(json.dumps(dict(rectangle_front=front, back=back, both=two)), flush=True)
    assert min(front[0], two[0]) > back[0] + 15
    # Quantitative fixed-nit equality is checked before tone mapping in the
    # photometry GPU test. A red emitter adds red relative to both neutral channels.
    assert min(front[0] - max(front[1:3]), two[0] - max(two[1:3])) > 20
    assert back[0] - min(back[1:3]) < 15
    assert abs(front[0] - two[0]) <= 8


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
