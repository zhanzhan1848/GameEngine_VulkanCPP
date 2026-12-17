"""Read the actual world-light storage buffer for the same package through both native frame entries."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import tempfile


HEADER = struct.Struct('<4I')
RECORD = struct.Struct('<16f4I8f')
BASE = '''# primal-runtime-scene v2
entity
name "camera"
pos 0 0 -5
camera 0 52 0.1 80 1
end
entity
name "receiver"
builtin box
end
'''
LIGHTS = '''entity
name "sun"
rot 0.2 0.3 0
light 0 12 0.1 0.2 0.4 0 0 0 1 v2_rad_half 1 1
end
entity
name "point"
pos 0 1 -2.5
light 1 400 1 0.5 0.25 9 0 0 1 v2_rad_half 0 1
end
entity
name "spot"
pos 0 0 -3
light 2 220 0.2 1 0.3 7 0.3 0.5 1 v2_rad_half 1 1
end
entity
name "rectangle"
pos 0 1 -2
light 3 96 0.25 0.5 1 6 0 0 1 v3_rect 1 1.5 0.5 1 1
end
'''


def capture(exe, package, external, directory, backend='vulkan'):
    directory.mkdir(parents=True)
    env = dict(os.environ, LUMEN_COMPARE_DIR=str(directory), LUMEN_COMPARE_FRAMES='2,6',
               LUMEN_COMPARE_PASSES='SurfaceCache.WorldLights', PRIMAL_VK_WORLD_SKY_SAMPLES='0',
               PRIMAL_VK_LIGHT_SHADOW_PAGES='0', PRIMAL_TEST_PLAYER_GRAPH_ENTRY='external' if external else 'internal')
    log = directory / 'player.log'
    with log.open('w') as stream:
        subprocess.run([exe, '--backend', backend, '--world-gi', '--offscreen', '--debug', '--scene', package,
                        '--width', '128', '--height', '96', '--dryrun', '6'],
                       env=env, stdout=stream, stderr=subprocess.STDOUT, timeout=90, check=True)
    content = log.read_text(errors='replace')
    if backend == 'vulkan':
        if 'Initialized with validation layers enabled' not in content:
            raise ValueError(f'Vulkan validation was disabled in {log}')
        if '[Vulkan validation] ERROR:' in content or 'Validation Error' in content or '[WorldLights] in-flight slot' in content:
            raise ValueError(f'Vulkan error or failed frame retirement in {log}')
    elif '[WorldLights] in-flight slot' in content or f'[player] active RHI backend={backend}' not in content:
        raise ValueError(f'{backend} error or unexpected backend in {log}')
    snapshots = []
    for frame in (2, 6):
        frame_dir = directory / f'frame-{frame}'
        meta = json.loads((frame_dir / 'capture.json').read_text())
        if not meta['complete'] or not meta['completion_checked']:
            raise ValueError(f'GPU did not complete the readback in {frame_dir}')
        resource, = [r for r in meta['resources'] if (r['pass'], r['name']) == ('SurfaceCache.WorldLights','table')]
        raw = (frame_dir / resource['file']).read_bytes()
        header = HEADER.unpack_from(raw)
        if (header[0], header[2], header[3]) != (2, 1, 0) or len(raw) != HEADER.size + header[1]*RECORD.size:
            raise ValueError(f'Invalid GPU snapshot header {header} from {log}')
        snapshots.append(raw)
    if snapshots[0] != snapshots[1]:
        raise ValueError(f'Static light records changed after slot reuse in {log}')
    return snapshots[0]


def verify(exe, root, backend='vulkan'):
    results = {}
    for name, lights in (('mixed',LIGHTS), ('empty','')):
        package = root / (name + '.primalrun')
        package.write_bytes((BASE + lights).encode('utf-8'))
        normal = capture(exe, package, False, root / name / 'render', backend)
        borrowed = capture(exe, package, True, root / name / 'external', backend)
        if normal != borrowed:
            raise ValueError(f'The two native graph entries produced different GPU records for {package}')
        records = list(RECORD.iter_unpack(normal[HEADER.size:]))
        if len(records) != (4 if lights else 0):
            raise ValueError('Unexpected light count')
        if lights:
            identities = [(row[16], row[17], row[18], row[19]) for row in records]
            if [v[1:] for v in identities] != [(0,1,1),(1,0,1),(2,1,1),(3,1,1)]:
                raise ValueError(f'Incorrect light types, shadow flags, or units: {identities}')
            if len(set(row[16] for row in records)) != 4:
                raise ValueError('Duplicate stable IDs')
            amplitudes = [12, 400/(4*math.pi), 220/(math.pi*(2-math.cos(.3)-math.cos(.5))), 96]
            if any(not math.isclose(row[7], expected, rel_tol=1e-5) for row, expected in zip(records, amplitudes)):
                raise ValueError(f'Incorrect packed photometry: {[row[7] for row in records]}')
        results[name] = dict(package_sha256=hashlib.sha256(package.read_bytes()).hexdigest(),
                             snapshot_sha256=hashlib.sha256(normal).hexdigest(), bytes=len(normal),
                             header=HEADER.unpack_from(normal), records=records, frames=[2,6], compared_entries=2)
    return results


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('player', type=Path)
    parser.add_argument('--evidence', type=Path)
    parser.add_argument('--backend', choices=('vulkan', 'metal', 'd3d12'), default='vulkan')
    args = parser.parse_args()
    if args.evidence:
        args.evidence.mkdir(parents=True, exist_ok=True)
        print(json.dumps(verify(args.player.resolve(), args.evidence.resolve(), args.backend), indent=2))
    else:
        with tempfile.TemporaryDirectory() as temp:
            print(json.dumps(verify(args.player.resolve(), Path(temp), args.backend)))
