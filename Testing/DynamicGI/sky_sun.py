"""Validate diffuse HDR visibility and separate analytic sun ownership on a real receiver."""
import argparse
import json
import math
from pathlib import Path
import os
import shutil

from check_receivers import CARD, Frame, transform
from player_environment import write_hdr

BASE = (.25,.125,.0625)
DISK = (4.25,2.125,1.0625)
CAP_ANGLE = math.pi/8


def fixture(template, root):
    # Mirror the immutable open geometry; new HDR inputs and GI cache get their own files.
    root.mkdir(parents=True)
    for file in template.iterdir():
        if file.is_file() and file.name != 'rooms.sdf.cache':
            try:
                os.link(file,root/file.name)
            except OSError:
                shutil.copyfile(file,root/file.name)
    write_hdr(root/'textures/hdr/sunset.hdr',BASE,DISK,8)
    write_hdr(root/'textures/hdr/diskless.hdr',BASE)
    sun = math.pi*(DISK[0]-BASE[0])*math.sin(CAP_ANGLE)**2
    (root/'sun.txt').write_text(f'world-lights-v1\n1 0 0 4 0 0 -1 0 1 .5 .25 {sun:.13f} 30 0 0 1\n')


def card_texel(data):
    policy = json.loads((data.directory/'surface-policy.json').read_text())
    raw, = data.read('SurfaceCache.Policy','cards',f"{policy['card_count']*CARD.size}s")
    candidates = []
    for index, card in enumerate(CARD.iter_unpack(raw)):
        cx,cy,cz,_,ex,_,ez,_,axis,res,left,top,owner,*_ = card
        if owner != 0 or axis != 1 or res == 0 or min(ex,ez)<=0:
            continue
        u=int((.5-cx/(2*ex))*res)
        v=int((.5-cz/(2*ez))*res)
        if 0<=u<res and 0<=v<res:
            x,z=cx+((u+.5)/res-.5)*2*ex, cz+((v+.5)/res-.5)*2*ez
            candidates.append((x*x+z*z,index,(left+u,top+v),x,cy,z))
    if not candidates:
        raise ValueError('Missing authored floor card')
    return min(candidates)[1:]


def aperture(x,z,n):
    step=2/n
    return sum(4/(4+(-1+(i+.5)*step-x)**2+(-1+(j+.5)*step-z)**2)**2
               for i in range(n) for j in range(n))*step**2


def measure(run, frame, mode):
    data=Frame(run,frame)
    info=json.loads((run/'fixture-capture.json').read_text())
    if info['validation_errors']:
        raise ValueError('Validation error in GPU capture')
    hdr, count, ready, _=data.read('SurfaceCache.WorldLights','table','<4I')
    if hdr>>16 != 512 or hdr & 65535 != 2 or ready!=1 or count!=int(mode in ('sun','double')):
        raise ValueError(f'Unexpected GI sky or sun binding {hdr,count,ready}')
    index,xy,x,cy,z=card_texel(data)
    depth,=data.read('SurfaceCache.LightEval','depth','<f',xy)
    world=(x,cy-depth,z)
    rgba=data.read('SurfaceCache.LightEval','albedo','4B',xy)
    if depth<0 or abs(world[1])>.002 or not rgba[3]&128 or min(rgba[:3])<=0:
        raise ValueError(f'Invalid floor card {world,rgba}')
    engine=json.loads(next((run/'final').glob('*/capture.json')).read_text())['engine_reported']
    cam=engine['camera']
    clip=transform(transform((*world,1),cam['view']),cam['projection'])
    ndc=[c/clip[3] for c in clip[:3]]
    w,h=engine['passes']['render']
    pixel=(math.floor((1+ndc[0])*w/2),math.floor((1-ndc[1])*h/2))
    view_depth,=data.read('GI.GBuffer','depth','<f',pixel)
    # The perspective sample is at the pixel center on this tilted plane.
    if abs(ndc[2]-view_depth)>.0005:
        raise ValueError(f'Screen and card depth differ at {pixel}: {ndc[2]}, {view_depth}')
    screen=data.read('DeferredLighting','DeferredOutput','<4e',pixel)[:3]
    full=data.read('SurfaceCache.LightEval','lighting','<4e',xy)
    excluded=data.read('SurfaceCache.DirectReference','without_direct','<4e',xy)
    card=[(a-b)*math.pi*255/c for a,b,c in zip(full,excluded,rgba[:3])]
    if mode in ('closed','window','open'):
        factor = {'closed':0.,'open':math.pi,'window':aperture(x,z,256)}[mode]
        source=(1.,.5,.25)
        expected=[l*factor for l in source]
    else:
        disk_count = {'disk':1,'diskless':0,'sun':1,'double':2}[mode]
        source=DISK
        factor=math.sin(CAP_ANGLE)**2
        expected=[math.pi*(base+disk_count*(bright-base)*factor) for base,bright in zip(BASE,DISK)]
    # The dark closed room has a separate 1%-of-open energy ceiling.
    scale=[max(e,math.pi*l if mode=='closed' else 1e-5) for e,l in zip(expected,source)]
    errors=[max(abs(a-e)/s for a,e,s in zip(measured,expected,scale)) for measured in (screen,card)]
    tolerance=.01 if mode=='closed' else .05
    return dict(mode=mode,frame=frame,world=world,card_index=index,atlas_texel=xy,screen_pixel=pixel,
                sky_samples=hdr>>16,analytic_lights=count,reference=expected,screen=screen,card=card,
                errors=errors,passed=max(errors)<=tolerance)


def check_specular(runs, frame):
    samples = []
    for run in runs:
        if json.loads((run/'fixture-capture.json').read_text())['validation_errors']:
            raise ValueError('Validation error in specular capture')
        data = Frame(run,frame)
        samples.append([data.read('DeferredLighting',name,'<4e',(160,90))[:3]
                        for name in ('EnvironmentSpecular','DeferredOutput')])
    disk, diskless, blue = samples
    passed = (disk[0] == diskless[0] and max(disk[0]) > .0005 and diskless[1][0] < .65*disk[1][0]
              and blue[0][2] > 10*blue[0][0] and diskless[0][0] > 2*diskless[0][2]
              and max(abs(a-b) for a,b in zip(blue[1],diskless[1])) < .002)
    return dict(disk=disk,diskless=diskless,blue=blue,order=['environment_specular','opaque_radiance'],passed=passed)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('root',type=Path)
    g=p.add_mutually_exclusive_group(required=True)
    g.add_argument('--template',type=Path)
    g.add_argument('--locate',type=int)
    g.add_argument('--check-specular',type=Path,nargs=2,metavar=('DISKLESS','BLUE'))
    g.add_argument('--mode',choices=('disk','diskless','sun','double','open','closed','window'))
    p.add_argument('--frame',type=int,default=12)
    a=p.parse_args()
    if a.template: fixture(a.template,a.root)
    elif a.locate: print(json.dumps(card_texel(Frame(a.root,a.locate))))
    else:
        result=(check_specular([a.root,*a.check_specular],a.frame) if a.check_specular
                else measure(a.root,a.frame,a.mode))
        print(json.dumps(result,indent=2))
        raise SystemExit(0 if result['passed'] else 1)
