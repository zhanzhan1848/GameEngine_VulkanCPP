"""Compare cached and redrawn Vulkan spot shadow pages across light and door motion."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

from check_receivers import Frame


FRAMES = (6, 7, 8, 9, 10, 11, 12)


def capture(scene, output, binary, moving_door, reuse, source, moved):
    name = ('door' if moving_door else 'light') + ('-reuse' if reuse else '-full')
    run = output / name
    if not (run / 'fixture-capture.json').exists():
        cmd = [sys.executable, str(Path(__file__).with_name('run_room.py')), str(scene), str(run),
               '--binary', str(binary), '--frame', '12', '--sample-frames', *map(str, FRAMES[:-1]),
               '--lights', str(source), '--passes', 'SurfaceCache.WorldLights,DeferredLighting',
               '--camera=-1.5,1.5,-1.3,0,90', '--step-frame', '8', '--return-frame', '11',
               '--texture-roi', 'DeferredLighting/DeferredOutput@512,232,256,256']
        cmd += ['--door-height', '3'] if moving_door else ['--step-lights', str(moved)]
        env = dict(os.environ, PRIMAL_VK_LIGHT_SHADOW_PAGES='2', PRIMAL_VK_SHADOW_PAGE_REUSE=str(int(reuse)),
                   PRIMAL_LIGHTING_DEBUG='world_irradiance')
        with (output / (name + '.log')).open('w') as log:
            subprocess.run(cmd, check=True, env=env, stdout=log, stderr=subprocess.STDOUT)
    assert json.loads((run / 'fixture-capture.json').read_text())['validation_errors'] == 0
    # capture.py runs each sampled prefix as one process and also saves the receipt from the
    # final, uninterrupted process. Use only that process for cache lifecycle assertions.
    log = next(run.glob('final/*/render.log')).read_text()
    pages = [tuple(map(int, m)) for m in re.findall(r'\[WorldShadowPages\] slot=(\d+) views=(\d+) dirty=(\d+) reused=(\d+)', log)]
    images = []
    for frame in FRAMES:
        view = Frame(run, frame)
        image = view.resources['DeferredLighting', 'DeferredOutput']
        data = view.read('DeferredLighting', 'DeferredOutput', f"{image['bytes']}s")[0]
        images.append(hashlib.sha256(data).hexdigest())
    return dict(pages=pages, images=images)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('scene', type=Path, help='closed two-room fixture with a movable door')
    p.add_argument('output', type=Path)
    p.add_argument('--binary', type=Path, required=True)
    args = p.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    original = args.output / 'initial-lights.txt'
    moved = args.output / 'moved-lights.txt'
    static = '7002 2 -1.5 1.5 -0.1 0 0 1 0 1 0 61.03548 8 .9396926 .8660254 1\n'
    dynamic = '7003 2 {x} 1.5 -0.1 0 0 1 1 0 0 61.03548 8 .9396926 .8660254 1\n'
    for path, x in ((original, -1.65), (moved, -.75)):
        path.write_text('world-lights-v1\n' + static + dynamic.format(x=x))
    results = {}
    for door in (False, True):
        baseline, cached = (capture(args.scene, args.output, args.binary, door, reuse, original, moved) for reuse in (False, True))
        expected_dirty = [0, 0] + ([2, 2, 2, 2, 2] if door else [1, 1, 1, 1, 1])
        assert baseline['images'] == cached['images'], 'Cached direct lighting differs from full redraw'
        assert all(p[1:] == (2, 2, 0) for p in baseline['pages'])
        assert [p[2] for p in cached['pages']] == expected_dirty, cached['pages']
        assert all(p[1] == 2 and p[2] + p[3] == 2 for p in cached['pages'])
        if not door:
            assert cached['images'][0] != cached['images'][2], 'Moving light had no effect'
        results['door' if door else 'light'] = dict(baseline=baseline, cached=cached)
    (args.output / 'results.json').write_text(json.dumps(results, indent=2) + '\n')


if __name__ == '__main__':
    main()
