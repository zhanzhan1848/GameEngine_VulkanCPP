"""Sweep every individual Vulkan input source, then compare their sum to simultaneous lighting."""
import argparse
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys

from check_receivers import Frame
from light_scale import lamps


def input_lights(count, layout, seed):
    if layout != 'overlapping-marker':
        return lamps(count, layout, seed)
    # Every cone intersects the same grid cells. Only the final input points
    # toward the panel; every other emitter points away and has a finite cone.
    rows = lamps(count, 'dense', 0).splitlines()[1:]
    for i in range(len(rows) - 1):
        parts = rows[i].split()
        parts[1], parts[7], parts[13], parts[14] = '2', '-1', '.99', '.9'
        rows[i] = ' '.join(parts)
    if seed:
        random.Random(seed).shuffle(rows)
    return 'world-lights-v1\n' + '\n'.join(rows) + '\n'


def check(args, count, layout, seed):
    name = f'{layout}-{count}-{seed}'
    source = args.output / (name + '.txt')
    source.write_text(input_lights(count, layout, seed))
    run = args.output / name
    first = 7
    last = first + count - 1
    if not (run / 'fixture-capture.json').exists():
        cmd = [sys.executable, str(Path(__file__).with_name('run_room.py')), str(args.scene), str(run),
               '--binary', str(args.binary), '--lights', str(source), '--camera=-1.5,1.5,-1.3,0,90',
               '--frame', str(last), '--sample-frames', *map(str, range(first - 1, last)),
               '--passes', 'DeferredLighting,SurfaceCache.LightEval',
               '--texture-roi', 'DeferredLighting/DeferredOutput@640,360,1,1',
               '--texture-roi', 'SurfaceCache.LightEval/lighting@699,190,1,1']
        env = dict(os.environ, PRIMAL_LIGHTING_DEBUG='world_irradiance', PRIMAL_TEST_SINGLE_SOURCE_FRAME=str(first),
                   PRIMAL_VK_LIGHT_GRID='1', PRIMAL_VK_LIGHT_CELL_CAPACITY='32')
        with (args.output / (name+'.log')).open('w') as log:
            subprocess.run(cmd, check=True, env=env, stdout=log, stderr=subprocess.STDOUT)
    log = next(run.glob('final/*/render.log')).read_text()
    submitted = [tuple(map(int,m)) for m in re.findall(r'\[WorldLightFixture\] single_source=(\d+) entity=(\d+)', log)]
    expected = [(i,int(row.split()[0])) for i,row in enumerate(source.read_text().splitlines()[1:])]
    assert submitted == expected, 'Did not render every specified input individually'
    assert json.loads((run/'fixture-capture.json').read_text())['validation_errors'] == 0
    probes = [('DeferredLighting','DeferredOutput',(640,360)), ('SurfaceCache.LightEval','lighting',(699,190))]
    results = {}
    for group, texture, xy in probes:
        def rgb(frame):
            return Frame(run, frame).read(group, texture, '<4e', xy)[:3]
        combined = rgb(first - 1)
        single = [rgb(frame) for frame in range(first, last+1)]
        summed = [sum(channel) for channel in zip(*single)]
        relative_error = max(abs(a-b)/max(.001,abs(b)) for a,b in zip(summed, combined))
        assert relative_error <= .02, (group, summed, combined, relative_error)
        emitting = [eid for (_,eid), colour in zip(submitted,single) if max(colour) > .001]
        if layout != 'dense':
            assert emitting == [7002] and combined[0] > .1 and max(combined[1:]) == 0, (group, emitting, combined)
        results[group] = dict(combined=combined, sum_individual=summed, error=relative_error, emitting_ids=emitting)
    return dict(count=count, layout=layout, seed=seed, observed_sources=len(submitted), probes=results)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('scene', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--binary', type=Path, required=True)
    p.add_argument('--counts', nargs='+', type=int, default=[1,8,64,65,256])
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    rows = []
    for count in args.counts:
        groups = [(layout,0) for layout in ('sparse','dense')]
        if count == 65:
            groups.extend(('overlapping-marker', seed) for seed in (0,17,31,53))
        for layout, seed in groups:
            rows.append(check(args, count, layout, seed))
            (args.output/'results.json').write_text(json.dumps(rows, indent=2)+'\n')
            print(count, layout, seed, rows[-1]['probes']['DeferredLighting']['error'], flush=True)


if __name__ == '__main__':
    main()
