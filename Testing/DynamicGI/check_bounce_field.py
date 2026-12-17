"""Compare predeclared screen regions against world-space panel quadrature and an independent GPU ray budget."""
import argparse
import json
import math
from pathlib import Path
import statistics

from response import samples
import two_room

# Native pixels in the offscreen floor view. The rightmost ray hits the dark vertical partition.
REGIONS = {"east": (400,540),"west": (1460,540),"toward_opening": (1280,300),
           "away_from_opening": (1280,920),"partition_edge": (1560,730),"partition": (1800,900)}
CAMERA = "1,1,-0.251,-89.9427,90"


def intersect_ray(origin, direction, boxes):
    best = None
    for name, low, high, material in boxes:
        near, far, normal = 0.0, math.inf, None
        for k, (lo, hi) in enumerate(zip(low, high)):
            if abs(direction[k]) < 1e-10:
                if not lo <= origin[k] <= hi:
                    near = math.inf
                    break
                continue
            t0, t1 = ((v-origin[k])/direction[k] for v in (lo,hi))
            a, b = min(t0,t1), max(t0,t1)
            if a > near:
                near,normal = a,(k,-1 if t0<t1 else 1)
            far = min(far,b)
        if near < far and normal and (best is None or near<best[0]):
            best = (near,name,material,normal)
    if best is None:
        raise ValueError("ray outside fixture")
    distance, name, material, normal = best
    return dict(name=name, material=material, normal=normal,
                position=[a+distance*v for a,v in zip(origin,direction)])


def oracle(camera, regions):
    # Capture serializes columns. View = [R,U,-F]^T times translation; use
    # the actual raster projection and measured pose, without a second camera model.
    view, proj = camera["view"], camera["projection"]
    eye = [-sum(view[axis][j]*view[3][j] for j in range(3)) for axis in range(3)]
    boxes = [b for b in two_room.BOXES if b[0]!="door"]
    receivers = {}
    regions_meta = {}
    for name, (cx,cy) in regions.items():
        witnesses = []
        for suffix, dx, dy in [("center",0,0),("top_left",-4,-4),("bottom_right",4,4)]:
            sx=(2*(cx+dx)/1920-1)/proj[0][0]
            sy=(1-2*(cy+dy)/1080)/proj[1][1]
            direction=[view[k][0]*sx+view[k][1]*sy-view[k][2] for k in range(3)]
            hit=intersect_ray(eye,direction,boxes)
            witnesses.append(hit)
            if hit["material"]=="grey" and hit["normal"]==(1,1):
                receivers[name+"."+suffix]=hit["position"]
            elif hit["material"]!="black":
                raise ValueError(f"unexpected receiver {name} {hit}")
        regions_meta[name]=witnesses
    original=two_room.RECEIVERS
    try:
        two_room.RECEIVERS=receivers
        low=two_room.reference(boxes,96,True)
        high=two_room.reference(boxes,192,True)
    finally:
        two_room.RECEIVERS=original
    zero=[0.0]*3
    return {name:dict(hit=witnesses[0],area96=low.get(name+".center",zero),
                      area192=high.get(name+".center",zero),
                      roi_corners192=[high.get(name+"."+key,zero) for key in ("top_left","bottom_right")])
            for name,witnesses in regions_meta.items()}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory",type=Path)
    parser.add_argument("--contract",type=Path,required=True,help="final/capture.json containing the camera used by the fixed pose")
    parser.add_argument("--candidate-directory",type=Path,help="use this directory for the candidate while retaining the original 2048-ray and sealed controls")
    parser.add_argument("--output",type=Path,help="path for the machine-readable comparison")
    parser.add_argument("--oracle-only",action="store_true")
    args=parser.parse_args()
    data=oracle(json.loads(args.contract.read_text())["engine_reported"]["camera"],REGIONS)
    args.directory.mkdir(exist_ok=True,parents=True)
    if not args.oracle_only:
        for name,ref in data.items():
            for mode in ("candidate","reference","sealed"):
                root=args.candidate_directory if mode=="candidate" and args.candidate_directory else args.directory
                run=root/(name+"-"+mode)
                rec=json.loads((run/"fixture-capture.json").read_text())
                if mode!="sealed" and rec["camera"]!=CAMERA:
                    raise ValueError("wrong view")
                means={}
                for key in ("FusionIndirect/FusionIndirect","DeferredLighting/DeferredOutput"):
                    source=samples(run,key)
                    rgb=[statistics.mean(c) for c in zip(*(v[0] for v in source.values()))]
                    channel_frames=list(zip(*(v[0] for v in source.values())))
                    if sorted(source) != list(range(28,92)):
                        raise ValueError(f"expected all 64 steady frames at {run}")
                    means[key]={"rgb":rgb,"samples":len(source),"sigma_rgb":list(map(statistics.pstdev,channel_frames)),
                                "peak_abs":max(abs(x) for frame_rgb,_ in source.values() for x in frame_rgb)}
                expected=ref["area192"] if mode!="sealed" else [0.,0.,0.]
                rgb=means["FusionIndirect/FusionIndirect"]["rgb"]
                peak=max(expected)
                measured_y=sum(a*b for a,b in zip(rgb,(.2126,.7152,.0722)))
                ref_y=sum(a*b for a,b in zip(expected,(.2126,.7152,.0722)))
                # Section 6.1 ties near-black absolute error to the calibrated open grey receiver.
                bright_gray_y=.2126*.0462281002966+.7152*.0008355764768+.0722*.0004046845398
                absolute_limit=.01*(ref_y if ref_y>0 else bright_gray_y)
                means["within_plan_tolerance"]=all(abs(a-b)<=max(.1*b,absolute_limit) for a,b in zip(rgb,expected)) and abs(measured_y-ref_y)<=max(.1*ref_y,absolute_limit)
                means["extra_zero_1e_5"]=max(rgb)<=1e-5 if peak==0 else None
                # This fixture exposes only indirect light at these pixels.
                means["direct_zero"]=means["DeferredLighting/DeferredOutput"]["peak_abs"]<=1e-5
                ref[mode]=means
    destination=args.output or args.directory/("oracle.json" if args.oracle_only else "result.json")
    destination.write_text(json.dumps(data,indent=2)+"\n")
    print(json.dumps({k:v["area192"] for k,v in data.items()}))


if __name__=="__main__":
    main()
