"""Compare Vulkan screen irradiance and card diffuse radiance at the red panel.

Capture the open two-room fixture with PRIMAL_LIGHTING_DEBUG=world_irradiance,
the red-panel camera (-1.5,1.5,-1.3,0,90) and the passes listed in REQUIRED.
The only dependencies are Python and the original or SHA-archived capture.
"""
import argparse
import gzip
import json
import math
import struct
from pathlib import Path

from two_room import BOXES, irradiance


REQUIRED = ('GI.GBuffer', 'DeferredLighting', 'SurfaceCache.Policy',
            'SurfaceCache.LightEval', 'SurfaceCache.DirectReference')
CARD = struct.Struct('<8f8I')
CENTRE = (-1.5, 1.5, 1.9)


class Frame:
    def __init__(self, run, frame):
        self.run = run
        self.directory = run / f'frame-{frame}'
        report = json.loads((self.directory / 'capture.json').read_text())
        if not report['complete']:
            raise ValueError('Incomplete GPU capture')
        self.resources = {(r['pass'], r['name']): r for r in report['resources']
                          if r['status'] == 'captured'}
        manifest = run / 'raw-manifest.json'
        self.archive = {r['path']: r['object'] for r in json.loads(manifest.read_text())['files']} if manifest.exists() else {}

    def read(self, group, name, fmt, xy=None):
        r = self.resources[group, name]
        size = struct.calcsize(fmt)
        offset = 0
        if xy is not None:
            x, y = xy[0] - r['source_x'], xy[1] - r['source_y']
            if size != r['bpp'] or not 0 <= x < r['width'] or not 0 <= y < r['height']:
                raise ValueError(f'Invalid sample {group}.{name} at {xy}')
            offset = (r['width'] * y + x) * size
        source = self.directory / r['file']
        stream = source.open('rb') if source.exists() else gzip.open(self.run / self.archive[str(source.relative_to(self.run))], 'rb')
        with stream:
            stream.seek(offset)
            return struct.unpack(fmt, stream.read(size))


def transform(v, columns):
    return [sum(a*b for a, b in zip(v, row)) for row in zip(*columns)]


def rectangle_irradiance(point, side):
    # Independent double-precision integration of the white 100 nit lamp in
    # rectangle-lights.txt. The panel and the emitter are parallel, 2 m apart.
    dz = point[2] + .1
    total = 0.
    for u in range(side):
        dx = -1.5 + 1.5*((u+.5)/side-.5) - point[0]
        for v in range(side):
            dy = 1.5 + .5*((v+.5)/side-.5) - point[1]
            total += dz*dz / (dx*dx + dy*dy + dz*dz)**2
    return 100.*.75*total/(side*side)


def check(run, frame, surface, rectangle=False):
    data = Frame(run, frame)
    case = json.loads((run / 'fixture-capture.json').read_text())
    if case['validation_errors'] or set(REQUIRED) - set(case['actual_passes']):
        raise ValueError('Missing passes or Vulkan validation errors')
    policy = json.loads((data.directory / 'surface-policy.json').read_text())
    card_bytes = data.read('SurfaceCache.Policy', 'cards', f"{policy['card_count'] * CARD.size}s")[0]
    wall_index = next(i for i, box in enumerate(BOXES) if box[0] == 'red_wall')
    candidates = []
    for index, card in enumerate(CARD.iter_unpack(card_bytes)):
        cx, cy, cz, _, ex, ey, _, _, axis_dir, res, left, top, owner, *_ = card
        # Front face has an inward-facing +Z capture ray.
        if owner != wall_index or axis_dir != 0x102 or not res:
            continue
        u = int(((CENTRE[0] - cx)/(2*ex) + .5)*res)
        v = int(((CENTRE[1] - cy)/(2*ey) + .5)*res)
        if not 0 <= u < res or not 0 <= v < res:
            continue
        xy = (left + u, top + v)
        rgba = data.read('SurfaceCache.LightEval', 'albedo', '4B', xy)
        depth, = data.read('SurfaceCache.LightEval', 'depth', '<f', xy)
        world = (cx + ((u+.5)/res-.5)*2*ex, cy + ((v+.5)/res-.5)*2*ey, cz+depth)
        if depth >= 0 and rgba[3] & 128 and abs(world[2]-CENTRE[2]) < .001:
            candidates.append((math.dist(world, CENTRE), index, world, xy, rgba))
    if not candidates:
        raise ValueError('No qualified front-facing card at the authored red wall')
    _, index, world, xy, rgba = min(candidates)
    engine = json.loads(next((run/'final').glob('*/capture.json')).read_text())['engine_reported']
    camera = engine['camera']
    clip = transform(transform((*world, 1), camera['view']), camera['projection'])
    ndc = [v/clip[3] for v in clip[:3]]
    gbuffer = data.resources['GI.GBuffer', 'depth']
    w, h = engine['passes']['render']
    pixel = (math.floor((1+ndc[0])*w/2), math.floor((1-ndc[1])*h/2))
    screen_depth, = data.read('GI.GBuffer', 'depth', '<f', pixel)
    if abs(screen_depth-ndc[2]) > 2e-5:
        raise ValueError('Screen and card geometry do not coincide')
    screen_rgba = data.read('GI.GBuffer', 'albedo', '4B', pixel)
    if gbuffer['format'] == 78 and data.resources['GI.GBuffer', 'albedo']['format'] == 32:
        screen_rgb = screen_rgba[2::-1]  # BGRA8_UNORM
    else:
        raise ValueError('Unexpected GBuffer format')
    metallic, roughness, _, _ = data.read('GI.GBuffer', 'orm', '4B', pixel)
    if surface in ('metal', 'mirror'):
        if metallic != 255 or (surface == 'mirror' and roughness > 11):
            raise ValueError(f'Expected {surface}, measured metallic={metallic}, roughness={roughness}')
    elif metallic != 0:
        raise ValueError(f'Expected dielectric, measured metallic={metallic}')
    if surface != 'red' and screen_rgb != (255, 255, 255):
        raise ValueError(f'Expected white base color in the GBuffer, got {screen_rgb}')
    if tuple(rgba[:3]) != tuple(round(c*(1-metallic/255)) for c in screen_rgb):
        raise ValueError('Screen and card sample different materials')
    screen_e = data.read('DeferredLighting', 'DeferredOutput', '<4e', pixel)[:3]
    rho = [c/255 for c in rgba[:3]]
    if rectangle:
        ref = rectangle_irradiance(world, 256)
        if abs(rectangle_irradiance(world, 128) - ref) > .001:
            raise ValueError("Rectangle reference failed to converge")
    else:
        ref = irradiance(world, (0, 0, -1), True)
    full = data.read('SurfaceCache.LightEval', 'lighting', '<4e', xy)
    excluded = data.read('SurfaceCache.DirectReference', 'without_direct', '<4e', xy)
    lo = [a-b for a,b in zip(full[:3], excluded[:3])]
    sc_e = [l*math.pi/r for l, r in zip(lo, rho)] if all(rho) else None
    lo_ref = [r*ref/math.pi for r in rho]
    def relative_error(measured, reference):
        return max(abs(x/y-1) for x,y in zip(measured, reference))

    errors = {'screen_incident': relative_error(screen_e, [ref]*3)}
    if sc_e is not None:
        errors.update(card_incident=relative_error(sc_e, [ref]*3), card_diffuse=relative_error(lo, lo_ref))
        passed = errors['card_incident'] <= .02 and errors['card_diffuse'] <= .03
    else:
        errors['metal_to_white'] = max(abs(c) for c in lo)/(ref/math.pi)
        passed = errors['metal_to_white'] <= .01
    return {'surface': surface, 'world': world, 'screen_pixel': pixel, 'card_index': index, 'atlas_texel': xy,
            'screen_depth': screen_depth, 'projected_depth': ndc[2], 'linear_reflectance': rho,
            'gbuffer_metallic': metallic/255, 'gbuffer_roughness': roughness/255,
            'reference_lux': ref, 'screen_lux': screen_e, 'card_lux': sc_e, 'card_direct_lo': lo,
            'reference_direct_lo': lo_ref, 'max_relative_errors': errors,
            'passed': errors['screen_incident'] <= .02 and passed}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture', type=Path)
    parser.add_argument('--frame', type=int, default=48)
    parser.add_argument('--surface', choices=('red', 'white', 'metal', 'mirror'), default='red')
    parser.add_argument('--rectangle', action='store_true', help='use the source in rectangle-lights.txt')
    opts = parser.parse_args()
    result = check(opts.capture, opts.frame, opts.surface, opts.rectangle)
    print(json.dumps(result, indent=2, allow_nan=False))
    raise SystemExit(0 if result['passed'] else 1)
