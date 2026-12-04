"""Exercise the Vulkan world-light grid against all-source shading on a cooked two-room scene."""
import argparse
import json
import math
import os
import random
import struct
import subprocess
import sys
from pathlib import Path

from check_receivers import Frame


def lamps(count, layout, seed):
    # The final input light is the sole red light seen by the centre of the panel.
    # Sparse lights occupy distant nonoverlapping cells. Dense point lights share
    # the marker's attenuation sphere and add calibrated green/blue energy.
    rows=[]
    for i in range(count-1):
        if layout=="sparse":
            x=20+(i%16)*2
            y=1+(i//16)%4
            z=-.5+(i//64)*2
            r=.6
        else:
            x,y,z,r=-1.5,1.5,-.1,8
        rows.append([8000+i,1,x,y,z,0,0,1,0,int(i%2==0),int(i%2!=0),100/max(count-1,1),r,1,0,0])
    rows.append([7002,1,-1.5,1.5,-.1,0,0,1,1,0,0,100,8,1,0,1])
    if seed: random.Random(seed).shuffle(rows)
    return "world-lights-v1\n"+"".join(" ".join(map(str,row))+"\n" for row in rows)


def capture(args, name, source, grid, capacity):
    out=args.output/name
    if not (out/"fixture-capture.json").exists():
        passes="DeferredLighting,SurfaceCache.LightEval"
        if grid: passes+=",SurfaceCache.LightCandidates"
        env=dict(os.environ,PRIMAL_LIGHTING_DEBUG="world_irradiance",PRIMAL_VK_LIGHT_GRID=str(int(grid)),
                 PRIMAL_VK_LIGHT_CELL_CAPACITY=str(capacity))
        cmd=[sys.executable,str(Path(__file__).with_name("run_room.py")),str(args.scene),str(out),
             "--binary",str(args.binary),"--frame","6","--passes",passes,
             "--camera=-1.5,1.5,-1.3,0,90","--lights",str(source),
             "--texture-roi","DeferredLighting/DeferredOutput@639,359,2,2",
             "--texture-roi","SurfaceCache.LightEval/lighting@698,189,2,2"]
        with (args.output/(name+".log")).open("w") as log:
            subprocess.run(cmd,env=env,stdout=log,stderr=subprocess.STDOUT,check=True)
    f=Frame(out,6)
    row={"screen":f.read("DeferredLighting","DeferredOutput","<4e",(640,360))[:3],
         "card":f.read("SurfaceCache.LightEval","lighting","<4e",(699,190))[:3]}
    if grid:
        counts=f.read("SurfaceCache.LightCandidates","counts","<20I")
        row.update(overflow_cells=counts[11],peak_list=counts[12],entries=counts[13],queries=counts[15],
                   fallback_queries=counts[16],analytic_tests=counts[17])
        assert counts[0]==0x574c4731 and counts[15]>0
    assert json.loads((out/"fixture-capture.json").read_text())["validation_errors"]==0
    return row


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("scene",type=Path)
    p.add_argument("output",type=Path)
    p.add_argument("--binary",type=Path,required=True)
    p.add_argument("--counts",type=int,nargs="+",default=[1,8,64,65,256])
    args=p.parse_args()
    args.output.mkdir(exist_ok=True,parents=True)
    results=[]
    for count in args.counts:
        for layout in ("sparse","dense"):
            for seed in ([0,17,31,53] if count==65 else [0]):
                base=f"{layout}-{count}-{seed}"
                source=args.output/(base+".txt")
                source.write_text(lamps(count,layout,seed))
                full=capture(args,base+"-full",source,False,32)
                for cap in ([32,1] if seed==0 and count in (65,256) else [32]):
                    grid=capture(args,base+f"-grid-{cap}",source,True,cap)
                    error=max(abs(a-b)/max(.001,abs(a)) for key in ("screen","card")
                              for a,b in zip(full[key],grid[key]))
                    reference=[100/(16*math.pi),0,0]
                    if layout=="dense" and count>1:
                        reference[1]=reference[0]*((count-1+1)//2)/(count-1)
                        reference[2]=reference[0]*((count-1)//2)/(count-1)
                    oracle=max(abs(a-b)/max(.001,abs(b)) for a,b in zip(grid["screen"],reference))
                    passed=error<=.02 and oracle<=.02
                    if layout=="dense" and count>cap: passed &= grid["fallback_queries"]>0 and grid["overflow_cells"]>0
                    results.append(dict(case=base,capacity=cap,full=full,grid=grid,relative_error=error,oracle_error=oracle,passed=passed))
                    (args.output/"results.json").write_text(json.dumps(results,indent=2)+"\n")
                    print(base,cap,error,oracle,grid["fallback_queries"],passed,flush=True)
                    if not passed: raise ValueError("Grid or reference mismatch")


if __name__=="__main__":
    main()
