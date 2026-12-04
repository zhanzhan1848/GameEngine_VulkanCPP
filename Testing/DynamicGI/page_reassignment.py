"""Check the physical Surface Cache addresses when removing and reinserting the red wall.

Run run_room.py twice with the same --remove-mesh red_wall event and return.
Capture one SurfaceCache.LightEval and DirectReference texel in each run: use
the qualified red-wall address from before removal and its address after return.
Both runs also sample a fixed FusionIndirect receiver and the GPU card table.
"""
import argparse
import json
import math
from pathlib import Path
import statistics

from check_receivers import CARD, Frame
from response import samples
from two_room import irradiance


def physical_card(data, xy, policy):
    cards, = data.read('SurfaceCache.Policy','cards',f"{policy['card_count']*CARD.size}s")
    x,y = xy
    found = [c for c in CARD.iter_unpack(cards)
             if c[10]<=x<c[10]+c[9] and c[11]<=y<c[11]+c[9]]
    if len(found)!=1:
        raise ValueError(f'Physical texel {xy} has {len(found)} owners')
    c, = found
    return dict(epoch=policy['allocation_epoch'],owner=c[12],axis=c[8],center=c[:3],
                extent=c[4:7],resolution=c[9],origin=c[10:12])


def read(run):
    receipt=json.loads((run/'fixture-capture.json').read_text())
    engine=json.loads(next((run/'final').glob('*/capture.json')).read_text())['engine_reported']
    if (receipt.get('removed_mesh')!='red_wall' or receipt['validation_errors'] or
            receipt['bounce_samples']!=128 or engine['passes']['render']!=[1920,1080]):
        raise ValueError(f'Incorrect native capture {run}')
    frames=receipt['sample_frames']
    if frames!=list(range(frames[0],frames[-1]+1)):
        raise ValueError('Step capture must be continuous')
    events=receipt['steps']
    if len(events)!=2 or events[0]['restored'] or not events[1]['restored']:
        raise ValueError('Missing remove / restore events')
    xy=None
    direct={}
    cards={}
    albedo={}
    work={}
    for f in frames:
        data=Frame(run,f)
        attr=data.resources['SurfaceCache.LightEval','lighting']
        if attr['width']!=1 or attr['height']!=1:
            raise ValueError('Expected one physical card texel')
        pos=(attr['source_x'],attr['source_y'])
        if xy is not None and xy!=pos: raise ValueError('Physical probe moved during the run')
        xy=pos
        full=data.read('SurfaceCache.LightEval','lighting','<4e',xy)
        baseline=data.read('SurfaceCache.DirectReference','without_direct','<4e',xy)
        albedo[f]=data.read('SurfaceCache.LightEval','albedo','4B',xy)
        policy = json.loads((data.directory / 'surface-policy.json').read_text())
        cards[f] = physical_card(data, xy, policy)
        word_count = data.resources['WorldBounce.Work', 'receivers']['bytes'] // 4
        states = data.read('WorldBounce.Work', 'receivers', f'<{word_count}I')
        if set(states) - {0, 1, 2}:
            raise ValueError(f'Invalid receiver state at frame {f}')
        work[f] = dict(dispatch_cards=policy['dispatch_cards'], dispatch_texels=policy['dispatch_texels'],
                       receivers_traced=states.count(1), receivers_reused=states.count(2),
                       receivers_inactive=states.count(0))
        m=json.loads((data.directory/'capture.json').read_text())
        direct[f]=([a-b for a,b in zip(full[:3],baseline[:3])],m['elapsed_seconds'])
    return xy,cards,albedo,direct,events,work


def step_response(rows, initial, target, start, end):
    channel = max(range(3), key=lambda i: abs(initial[i] - target[i]))
    amplitude = abs(initial[channel] - target[channel])
    good = [abs(rows[n][0][channel] - target[channel]) <= .1 * amplitude for n in range(start,end+1)]
    first = next((k for k in range(len(good)-2) if all(good[k:k+3])), None)
    return dict(t90_frames=first, wall_ms=None if first is None else 1000*(rows[start+first][1]-rows[start][1]),
                stayed_in_band=first is not None and all(good[first:]))


def verify(old,new,scene):
    ox,oc,oa,od,events,old_work=read(old)
    nx,nc,na,nd,new_events,work=read(new)
    if ox==nx or events!=new_events: raise ValueError('Need distinct physical addresses and the same event')
    off,on=[e['frame'] for e in events]
    oldcard=oc[off-1]
    newcard=nc[max(nc)]
    if oldcard['axis']!=258 or any(oldcard[k]!=newcard[k] for k in ('center','extent','axis','resolution')):
        raise ValueError('Red-wall world-space geometry differs across the address change')
    for i in (0,1):
        if ox[i]-oldcard['origin'][i]!=nx[i]-newcard['origin'][i]:
            raise ValueError('New physical texel samples a different local point')
    if oc[off]['center']==oldcard['center'] or not (oldcard['epoch']<oc[off]['epoch']<newcard['epoch']):
        raise ValueError('Old physical address was not reassigned in a newer allocation')
    first=Frame(old,off-1)
    d,=first.read('SurfaceCache.LightEval','depth','<f',ox)
    u,v=[(a-b+.5)/oldcard['resolution']-.5 for a,b in zip(ox,oldcard['origin'])]
    cx,cy,cz=oldcard['center']
    world=(cx+2*u*oldcard['extent'][0],cy+2*v*oldcard['extent'][1],cz+d)
    if abs(world[2]-1.9)>.001: raise ValueError(f'Expected qualified red-wall depth, got {world}')
    albedo=oa[off-1]
    if not albedo[3]&128 or na[max(na)]!=albedo:
        raise ValueError('New card did not recover the qualified material')
    reference=[irradiance(world,(0,0,-1),True)*rho/(255*math.pi) for rho in albedo[:3]]
    indirect=json.loads((scene/'reference.json').read_text())['receiver_one_bounce_Lo_96']['corner']
    zero=[0.,0.,0.]
    card_off=step_response(od,reference,zero,off,on-1)
    card_on=step_response(nd,zero,reference,on,max(nd))
    fusion=samples(new,'FusionIndirect/FusionIndirect')
    fusion_off=step_response(fusion,indirect,zero,off,on-1)
    fusion_on=step_response(fusion,zero,indirect,on,max(fusion))
    stale=max(abs(c) for n in od if n>=off for c in od[n][0])
    final=list(map(statistics.mean,zip(*(fusion[n][0] for n in range(max(fusion)-15,max(fusion)+1)))))
    direct_mean=list(map(statistics.mean,zip(*(nd[n][0] for n in range(max(nd)-15,max(nd)+1)))))
    passed=(all(x['stayed_in_band'] and x['t90_frames']<=budget
                for x,budget in [(card_off,8),(card_on,8),(fusion_off,32),(fusion_on,32)])
            and all(work[n]['receivers_traced'] > 0 and old_work[n]['receivers_traced'] > 0 for n in (off,on))
            and stale<=.01*max(reference)
            and all(abs(a-b)<=.03*b for a,b in zip(direct_mean,reference))
            and all(abs(a-b)<=max(.1*b,.01*max(indirect)) for a,b in zip(final,indirect)))
    return dict(render=[1920,1080],samples=128,events=events,world=world,
                old_address=ox,new_address=nx,previous_card=oldcard,reassigned_card=oc[off],restored_card=newcard,
                validation_errors=[0,0],work=work,
                card_reference=reference,card_stable=direct_mean,max_old_address_after_removal=stale,
                indirect_reference=indirect,indirect_stable=final,card_remove=card_off,card_restore=card_on,
                indirect_remove=fusion_off,indirect_restore=fusion_on,passed=passed)


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('old',type=Path);p.add_argument('new',type=Path);p.add_argument('scene',type=Path)
    a=p.parse_args()
    verdict=verify(a.old,a.new,a.scene)
    print(json.dumps(verdict,indent=2,allow_nan=False))
    raise SystemExit(0 if verdict['passed'] else 1)
