"""Cook a diffuse HDR sky fixture or check its measured centre receiver.

The ceiling of the window case has a 2 m square aperture at y=2 m. The
independent double-precision area integral is cos(receiver)*cos(window)/r².
"""
import argparse
import json
import math
from pathlib import Path
import subprocess

from two_room import write_geometry


SKY = (1.0, .5, .25)


def window_integral(n):
    delta = 2/n
    total = 0.0
    for i in range(n):
        for j in range(n):
            x, z = -1 + (i+.5)*delta, -1 + (j+.5)*delta
            total += 4/(4+x*x+z*z)**2
    return total*delta**2


def cook(root, case, cooker):
    root.mkdir(parents=True, exist_ok=False)
    boxes = [('receiver', (-3,-.12,-3), (3,0,3), 'grey')]
    if case != 'open':
        boxes += [('north', (-3.12,0,3), (3.12,2.12,3.12), 'black'),
                  ('south', (-3.12,0,-3.12), (3.12,2.12,-3), 'black'),
                  ('west', (-3.12,0,-3), (-3,2.12,3), 'black'),
                  ('east', (3,0,-3), (3.12,2.12,3), 'black')]
    if case == 'closed':
        boxes.append(('ceiling', (-3,2,-3), (3,2.12,3), 'black'))
    if case == 'window':
        # Box thickness extends away from the room. Bevel-free plates end at
        # y=2 so the aperture seen from the origin is defined by their far edge.
        for name, x0,z0,x1,z1 in [('left',-3,-3,-1,3),('right',1,-3,3,3),
                                  ('front',-1,-3,1,-1),('back',-1,1,1,3)]:
            boxes.append((name, (x0,1.95,z0),(x1,2,z1),'black'))
    write_geometry(root, boxes, 'red')
    sky = root/'textures/hdr/sunset.hdr'
    sky.parent.mkdir(parents=True)
    sky.write_bytes(b'#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 32 +X 64\n'
                    + (bytes((2,2,0,64))+b''.join(bytes((192,c)) for c in (128,64,32,129)))*32)
    for file in ('lights.txt','empty-lights.txt'):
        (root/file).write_text('world-lights-v1\n')
    aperture = {'open': math.pi,'closed':0.,'window':window_integral(256)}[case]
    if case == 'window' and abs(window_integral(128)-aperture) > .0001:
        raise ValueError('Aperture quadrature did not converge')
    reference = dict(case=case, sky=SKY, receiver=(0,0,0), solid_angle_cosine_integral=aperture,
                     incident=[c*aperture for c in SKY], fully_open=[c*math.pi for c in SKY])
    (root/'reference.json').write_text(json.dumps(reference,indent=2)+'\n')
    subprocess.run([cooker.resolve(),'--pipeline','rooms.gltf','rooms.model','--no-lod','--no-remesh','--gi-data'],cwd=root,check=True)


def measure(root, capture, frame):
    from check_receivers import Frame
    ref=json.loads((root/'reference.json').read_text())
    data=Frame(capture,frame)
    info=json.loads((capture/'fixture-capture.json').read_text())
    if info['validation_errors']:
        raise ValueError('Vulkan validation reported errors')
    header,lamp_count,geometry_ready,_ = data.read('SurfaceCache.WorldLights','table','<4I')
    if header & 0xffff != 2 or not header >> 16 or lamp_count or geometry_ready != 1:
        raise ValueError(f'Invalid world-light table for the pure sky fixture: {header,lamp_count,geometry_ready}')
    engine=json.loads(next((capture/'final').glob('*/capture.json')).read_text())['engine_reported']
    w,h=engine['passes']['render']
    pixel=(w//2,h//2)
    light=data.read('DeferredLighting','DeferredOutput','<4e',pixel)[:3]
    depth,=data.read('GI.GBuffer','depth','<f',pixel)
    from check_receivers import transform
    camera=engine['camera']
    pos=transform(transform((*ref['receiver'],1),camera['view']),camera['projection'])
    ndc=[x/pos[3] for x in pos[:3]]
    if max(abs(ndc[0])*w,abs(ndc[1])*h)>2 or abs(ndc[2]-depth)>.0005:
        raise ValueError('Camera samples a different surface')
    errors=[abs(a-b)/scale for a,b,scale in zip(light,ref['incident'],ref['fully_open'])]
    return dict(frame=frame,sky_samples=header >> 16,reference=ref['incident'],measured=light,screen=pixel,absolute_error_over_open=errors,
                passed=max(errors)<=(.01 if ref['case']=='closed' else .05))


if __name__ == '__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('scene',type=Path)
    group=p.add_mutually_exclusive_group(required=True)
    group.add_argument('--cook',type=Path)
    group.add_argument('--check',type=Path)
    p.add_argument('--case',choices=('open','window','closed'),default='open')
    p.add_argument('--frame',type=int,nargs='+',default=[12])
    a=p.parse_args()
    if a.cook:
        cook(a.scene,a.case,a.cook)
    else:
        samples=[measure(a.scene,a.check,frame) for frame in a.frame]
        print(json.dumps(samples,indent=2,allow_nan=False))
        raise SystemExit(0 if all(s['passed'] for s in samples) else 1)
