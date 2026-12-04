"""Measure hard-shadow edges and cube/spot page boundaries in physical shadow texels."""
import argparse
import json
import math
import os
from pathlib import Path
import struct
import subprocess
import sys

from check_receivers import Frame
from two_room import BOXES, write_geometry


EYE = (-1.5, 1.5, -1.3)
LIGHT = (1., .8, -.1)
WALL = 1.9
SIDE = 256
FOV = math.radians(18)
YAW = math.radians(-63)
AXIS = (math.sin(YAW), 0., math.cos(YAW))
CAMERA = '-1.5,1.5,-1.3,0,90'
W, H = 1280, 720


def prepare(scene, cook):
    if (scene / 'rooms.model').exists():
        return
    subprocess.run([sys.executable, str(Path(__file__).with_name('two_room.py')), str(scene), '--closed'], check=True)
    # Real solid blocker with the same near-Z silhouette as the cutout reference.
    boxes = [(name, (-.08,0,1) if name == 'door' else low, high, material)
             for name,low,high,material in BOXES]
    write_geometry(scene, boxes, 'red')
    subprocess.run([cook.resolve(),'--pipeline','rooms.gltf','rooms.model','--no-lod','--no-remesh','--gi-data'],
                   cwd=scene, check=True)


def capture(args, name, scene, spot=False):
    run = args.output / name
    if (run / 'fixture-capture.json').exists():
        return run
    source = args.output / ('spot.txt' if spot else 'point.txt')
    if spot:
        cosine = math.cos(FOV)
        flux = 100 * 2 * math.pi * (1-cosine)
        row = f'7002 2 1 .8 -.1 {AXIS[0]} 0 {AXIS[2]} 1 1 1 {flux} 0 {cosine} {cosine} 1'
    else:
        row = '7002 1 1 .8 -.1 0 0 1 1 1 1 120 0 1 0 1'
    source.write_text('world-lights-v1\n'+row+'\n')
    args_ = [sys.executable, str(Path(__file__).with_name('run_room.py')), str(scene), str(run),
             '--binary', str(args.binary), '--lights', str(source), '--camera='+CAMERA,
             '--frame', '8', '--passes', 'DeferredLighting,SurfaceCache.WorldLights',
             '--texture-roi', 'DeferredLighting/DeferredOutput@0,0,1280,720']
    env = dict(os.environ, PRIMAL_LIGHTING_DEBUG='world_irradiance', PRIMAL_VK_LIGHT_SHADOW_PAGES='1' if spot else '6')
    with (args.output/(name+'.log')).open('w') as log:
        subprocess.run(args_,check=True,env=env,stdout=log,stderr=subprocess.STDOUT)
    return run


class Profile:
    def __init__(self, run):
        meta = json.loads((run/'fixture-capture.json').read_text())
        assert meta['validation_errors'] == 0 and meta['camera'] == CAMERA
        engine = json.loads(next(run.glob('final/*/capture.json')).read_text())['engine_reported']
        projection = engine['camera']['projection']
        self.fx, self.fy = projection[0][0], projection[1][1]
        view = Frame(run,8)
        resource = view.resources['DeferredLighting','DeferredOutput']
        assert (resource['width'],resource['height'],resource['bpp'])==(W,H,8)
        self.image = view.read('DeferredLighting','DeferredOutput',f'{W*H*8}s')[0]
        header = view.read('SurfaceCache.WorldLights','table','<4I')
        assert header[1:3] == (1,1) and header[3] in (1,6)
        raw = view.read('SurfaceCache.WorldLights','local_shadow_views',f'{80*header[3]}s')[0]
        self.views = {}
        for page in struct.iter_unpack('<16f4I', raw):
            assert page[-4] == 0 and page[-3] in (7001,7002) and page[-1] == (1 if header[3]==6 else 2)
            self.views[page[-2]] = page[:16]
        assert len(self.views) == header[3]

    def samples(self, axis, fixed, low, high):
        # Invert the recorded camera view/projection onto the plane z=1.9 m.
        distance = WALL-EYE[2]
        sx = lambda x: int((1-(x-EYE[0])*self.fx/distance)*W/2)
        sy = lambda y: int((1-(y-EYE[1])*self.fy/distance)*H/2)
        samples = []
        for i in range(W if axis == 0 else H):
            px,py = (i,sy(fixed)) if axis == 0 else (sx(fixed),i)
            world = (EYE[0]-(2*(px+.5)/W-1)*distance/self.fx,
                     EYE[1]+(1-2*(py+.5)/H)*distance/self.fy,WALL)
            if low<=world[axis]<=high:
                rgb = struct.unpack_from('<3e',self.image,8*(W*py+px))
                samples.append((world, rgb))
        return sorted(samples, key=lambda s:s[0][axis])


def projected(page, point):
    x,y,z,w = (sum(page[4*c+r]*v for c,v in enumerate((*point,1.))) for r in range(4))
    return ((1+x/w)*SIDE/2, (1-y/w)*SIDE/2)


def open_flux(p, spot=False):
    return (100 if spot else 120/(4*math.pi)) * (WALL-LIGHT[2]) / math.dist(LIGHT,p)**3


def crosses_mask(p):
    # On the authored -X face U=z/2; on +X it is y/2.4. The 64-texel
    # binary half-mask with linear repeat crosses cutoff 0.5 at U=0.5.
    ends = [tuple(p[i]+(LIGHT[i]-p[i])*(x-p[0])/(LIGHT[0]-p[0]) for i in range(3)) for x in (-.08,.08)]
    return ends[0][2] < 1. and ends[1][1] < 1.2


def crosses_solid(p):
    # The maximum segment Z inside x=[-.08,.08] occurs at the -X face.
    t = (-.08-p[0])/(LIGHT[0]-p[0])
    return p[2]+t*(LIGHT[2]-p[2]) < 1.


def in_spot(p):
    ray = tuple(a-b for a,b in zip(p,LIGHT))
    return sum(a*b for a,b in zip(ray,AXIS)) >= math.cos(FOV)*math.hypot(*ray)


def edge(profile, y, kind):
    is_spot = kind=='spot'
    allowed = {'spot':in_spot,'solid':crosses_solid,'mask':crosses_mask}[kind]
    samples = profile.samples(0, y, -1.35, -.65)
    points = [p for p,_ in samples]
    expected = [allowed(p) for p in points]
    actual = [min(rgb) > .5*open_flux(p,is_spot) for p,rgb in samples]
    def change(values):
        transitions = [i for i in range(1,len(values)) if values[i]!=values[i-1]]
        assert len(transitions)==1, (kind,y,transitions)
        return transitions[0]
    i, j = change(expected), change(actual)
    lo,hi = points[i-1][0],points[i][0]
    for _ in range(40):
        mid=(lo+hi)*.5
        if allowed((mid,points[i][1],WALL))==expected[i-1]: lo=mid
        else: hi=mid
    reference=((lo+hi)*.5,points[i][1],WALL)
    measured=((points[j-1][0]+points[j][0])*.5,points[i][1],WALL)
    face = 0 if is_spot else (1 if LIGHT[0]-reference[0]>WALL-LIGHT[2] else 4)
    page = profile.views[face]
    spacing = abs(points[1][0]-points[0][0])
    # Include half of the binary pixel transition and one full pixel of
    # possible camera jitter in the uncertainty bound (the receipt is unjittered).
    extent = spacing * 1.5
    deviations = [math.dist(projected(page,reference),projected(page,(measured[0]+d,measured[1],WALL)))
                  for d in (-extent,0,extent)]
    blocked, flat = [], []
    for (p,rgb),lit in zip(samples,expected):
        if math.dist(projected(page,p),projected(page,reference)) < 6: continue
        value = open_flux(p,is_spot)
        if lit: flat.extend(abs(channel/value-1) for channel in rgb)
        else: blocked.extend(channel/value for channel in rgb)
    result = dict(y=points[i][1],face=face,independent_world_x=reference[0],measured_world_x=measured[0],
                  reference_page_xy=projected(page,reference),measured_page_xy=projected(page,measured),
                  pixel_world_width=spacing,displacement_texels=deviations[1],upper_bound_texels=max(deviations),
                  max_flat_error=max(flat),max_dark_ratio=max(blocked),pixels=len(samples),
                  profile=[dict(world=p, measured_rgb=rgb, reference_lux=open_flux(p,is_spot) if lit else 0.)
                           for (p,rgb),lit in zip(samples,expected)])
    assert max(deviations)<=2 and max(flat)<=.02 and max(blocked)<=.01, result
    return result


def seam(profile, axis, fixed, expected_faces):
    centre = -1. if axis==0 else 2.8
    samples = profile.samples(axis,fixed,centre-.09,centre+.09)
    sides = {f:[] for f in expected_faces}
    for p,rgb in samples:
        d = [a-b for a,b in zip(p,LIGHT)]
        major = max(range(3),key=lambda i:abs(d[i]))
        face = 2*major + int(d[major]<0)
        assert face in sides
        uv = projected(profile.views[face],p)
        distance = min(*uv,SIDE-uv[0],SIDE-uv[1])
        normalized = [v/open_flux(p) for v in rgb]
        assert max(abs(v-1) for v in normalized)<=.02, (face,p,normalized)
        sides[face].append((distance,normalized[0],p,rgb,open_flux(p)))
    result = []
    for face,rows in sides.items():
        inside = [r for r in rows if r[0] < 2]
        interior = [r for r in rows if r[0] >= 3]
        assert inside and interior, (face,rows)
        result.append(dict(face=face,pixels=len(rows),guard_pixels=len(inside),interior_pixels=len(interior),
                           min_edge_distance=min(r[0] for r in rows),min_normalized=min(r[1] for r in rows),
                           max_normalized=max(r[1] for r in rows),
                           profile=[dict(edge_distance_texels=d,world=p,measured_rgb=rgb,reference_lux=flux)
                                    for d,_,p,rgb,flux in rows]))
    adjacent = [min(rows, key=lambda v:v[0])[1] for rows in sides.values()]
    jump = abs(adjacent[0]-adjacent[1])
    assert jump <= .02, jump
    return dict(sides=result, adjacent_normalized=adjacent, normalized_jump=jump)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('open_scene',type=Path)
    p.add_argument('mask_capture',type=Path,help='frame-8 mask atlas capture from check_surface_material')
    p.add_argument('output',type=Path)
    p.add_argument('--binary',type=Path,required=True)
    p.add_argument('--cook',type=Path,required=True)
    args=p.parse_args()
    args.output.mkdir(parents=True,exist_ok=True)
    mask = Profile(args.mask_capture)
    result = {"mask_edges":[edge(mask,y,'mask') for y in (.45,.8,1.05)]}
    (args.output/'results.json').write_text(json.dumps(result,indent=2)+'\n')
    solid=args.output/'solid-scene'
    prepare(solid,args.cook)
    for kind,scene in [('open',args.open_scene),('solid',solid),('spot',args.open_scene)]:
        data=Profile(capture(args,kind,scene,spot=kind=='spot'))
        if kind=='open':
            result['cube_xz']=seam(data,0,.8,(1,4))
            result['cube_yz']=seam(data,1,-.7,(2,4))
        else:
            result[kind+'_edges']=[edge(data,y,kind) for y in ((.65,.8,.95) if kind=='spot' else (.45,.8,1.05))]
            if kind=='spot':
                middle=result['spot_edges'][1]
                uv=middle['reference_page_xy']
                assert min(*uv,SIDE-uv[0],SIDE-uv[1]) < .1, middle
                eligible=[]
                for p,rgb in data.samples(0,.8,-1.1,-1):
                    u,v=projected(data.views[0],p)
                    edge_distance=min(u,v,SIDE-u,SIDE-v)
                    if .3<=edge_distance<=2. and in_spot(p):
                        eligible.append(min(rgb)/open_flux(p,True))
                assert eligible and max(abs(r-1) for r in eligible)<.02,eligible
                result['spot_lit_guard_normalized']=eligible
        (args.output/'results.json').write_text(json.dumps(result,indent=2)+'\n')


if __name__=='__main__':
    main()
