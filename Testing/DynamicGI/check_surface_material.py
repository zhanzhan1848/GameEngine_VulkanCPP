"""Compare glTF material emission and alpha-shadow capture with a CPU ray/UV oracle."""
import argparse
import json
import math
from pathlib import Path

from check_receivers import CARD, Frame, transform
from two_room import BOXES, occluded


def sample_pixel(frame, camera, p, resource="DeferredOutput"):
    h = transform(transform((*p, 1), camera["view"]), camera["projection"])
    desc = frame.resources["DeferredLighting", resource]
    pixel = (math.floor((1+h[0]/h[3])*desc["width"]/2),
             math.floor((1-h[1]/h[3])*desc["height"]/2))
    return frame.read("DeferredLighting", resource, "<4e", pixel)[:3]


def check_mask(frame, camera, opaque):
    light = (1, 0.8, -0.1)
    errors, blocked = [], []
    for y in (.45, .85, 1.55, 2.3):
        for x in (-2.65, -2.3, -1.7, -1.2, -.7, -.3):
            p = (x, y, 1.9)
            d = [a-b for a, b in zip(light, p)]
            # The glTF generator maps U to Z on the -X face and Y on +X.
            near_z = (p[2] + d[2]*(-.08-x)/d[0])/2
            far_y = (p[1] + d[1]*(.08-x)/d[0])/2.4
            clear = not opaque and 0 < near_z < .5 and 0 < far_y < .5
            rgb = sample_pixel(frame, camera, p)
            reference = 120/(4*math.pi)*2/math.dist(p,light)**3
            if clear:
                errors.append(max(abs(channel/reference-1) for channel in rgb))
            else:
                blocked.append(max(rgb))
    passed = max(errors, default=0) <= .02 and max(blocked) == 0
    if not opaque:
        passed = passed and len(errors)==13 and len(blocked)==11
    return {"visible_count": len(errors), "blocked_count": len(blocked),
            "max_visible_relative_error": max(errors, default=0),
            "max_blocked_lux": max(blocked), "passed": passed}


def check_emission(frame, camera):
    samples = []
    for x in (-2.2,-.9):
        for y in (.75,2.25):
            p=(x,y,1.9)
            observed=sample_pixel(frame,camera,p)
            expected=(0.,0.,0.) if y<1.5 else (2.,1.,.5)
            samples.append({"world": p, "rgb": observed, "expected": expected})
    card_results=[]
    if ("SurfaceCache.Policy","cards") in frame.resources:
        count=json.loads((frame.directory/"surface-policy.json").read_text())["card_count"]
        for card in CARD.iter_unpack(frame.read("SurfaceCache.Policy","cards",f"{count*CARD.size}s")[0]):
            cx,cy,_,_,ex,ey,_,_,axis,res,left,top,owner,*_=card
            if owner!=6 or axis!=0x102: continue
            for item in samples:
                x,y,_=item["world"]
                xy=(left+int(((x-cx)/(2*ex)+.5)*res),top+int(((y-cy)/(2*ey)+.5)*res))
                emission=frame.read("SurfaceCache.LightEval","emissive","<4e",xy)[:3]
                lighting=frame.read("SurfaceCache.LightEval","lighting","<4e",xy)[:3]
                card_results.append(dict(xy=xy,emission=emission,lighting=lighting,expected=item["expected"]))
    return {"screen": samples,"card":card_results,
            "passed": all(s["rgb"]==s["expected"] for s in samples) and
                      all(s["emission"]==s["lighting"]==s["expected"] for s in card_results)}


def half_map(u):
    # GL repeat and bilinear interpolation, 64 texels with a hard midpoint.
    pos=u*64-.5
    p=math.floor(pos); frac=pos-p
    return (1-frac)*int(p%64>=32)+frac*int((p+1)%64>=32)


def integrate_emitter(point, small, side=96):
    low=(-1.63,1.36,1.9) if small else (-2.8,.1,1.9)
    high=(-1.37,1.64,1.909) if small else (-.2,2.9,1.99)
    boxes=[b for b in BOXES if b[0] not in ("door","red_wall")]
    total=0.
    for a in range(3):
        for sign in (-1,1):
            u,v=(a+1)%3,(a+2)%3
            if sign<0:u,v=v,u
            plane=low[a] if sign<0 else high[a]
            emission_cos=-sign*(plane-point[a])
            if emission_cos<=0:continue
            area=(high[u]-low[u])*(high[v]-low[v])
            for i in range(side):
                uu=(i+.5)/side; emitted=2*half_map(uu)
                if not emitted:continue
                for j in range(side):
                    p=list(low); p[a]=plane; p[u]+=uu*(high[u]-low[u]); p[v]+=(j+.5)/side*(high[v]-low[v])
                    if not small and occluded(point,p,boxes):continue
                    total+=emitted*emission_cos*(p[1]-point[1])*area/(side**2*math.dist(point,p)**4)
    return total


def check_transport(frame,camera,receipt,small):
    results=[]
    probes=[(-1.5,0.,.0),(-1.3,0.,.75),(-1.7,0.,.9),(-.75,0.,.2)] if small else [(1,0,-.25),(.5,0,.25),(1.4,0,.5)]
    for p in probes:
        if small:rgb=sample_pixel(frame,camera,p)
        else:
            size=frame.resources["WorldBounceReference","WorldBounceIrradiance"]
            w,h=size["width"],size["height"]
            hh=transform(transform((*p,1),camera["view"]),camera["projection"])
            ix,iy=int((1+hh[0]/hh[3])*w/2),int((1-hh[1]/hh[3])*h/2)
            rgb=frame.read("WorldBounceReference","WorldBounceIrradiance","<4e",(ix,iy))[:3]
            eye=list(map(float,receipt["camera"].split(",")[:3]))
            v=((2*(ix+.5)/w-1)/camera["projection"][0][0],
               (1-2*(iy+.5)/h)/camera["projection"][1][1],-1)
            d=[sum(v[j]*camera["view"][i][j] for j in range(3)) for i in range(3)]
            p=tuple(eye[i]-eye[1]/d[1]*d[i] for i in range(3))
        red=integrate_emitter(p,small)
        expected=(red,red/2,red/4)
        error=max(abs(a/b-1) for a,b in zip(rgb,expected))
        results.append(dict(world=p,measured=rgb,reference=expected,relative_error=error))
    return dict(receivers=results,passed=max(r["relative_error"] for r in results)<(.05 if small else .10))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("kind", choices=("mask","opaque-door","emission","compact","bounce"))
    parser.add_argument("--frame", type=int, default=8)
    args=parser.parse_args()
    frame=Frame(args.capture,args.frame)
    receipt=json.loads((args.capture/"fixture-capture.json").read_text())
    if receipt["validation_errors"]:
        raise ValueError("Vulkan capture reported validation errors")
    camera=json.loads(next((args.capture/"final").glob("*/capture.json")).read_text())["engine_reported"]["camera"]
    if args.kind=="emission":result=check_emission(frame,camera)
    elif args.kind in ("compact","bounce"):result=check_transport(frame,camera,receipt,args.kind=="compact")
    else:result=check_mask(frame,camera,args.kind=="opaque-door")
    print(json.dumps(result,indent=2))
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
