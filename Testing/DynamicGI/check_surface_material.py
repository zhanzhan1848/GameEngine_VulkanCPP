"""Compare glTF material emission and alpha-shadow capture with a CPU ray/UV oracle."""
import argparse
import json
import math
from pathlib import Path

from check_receivers import Frame, transform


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
    return {"screen": samples, "passed": all(s["rgb"]==s["expected"] for s in samples)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path)
    parser.add_argument("kind", choices=("mask","opaque-door","emission"))
    parser.add_argument("--frame", type=int, default=8)
    args=parser.parse_args()
    frame=Frame(args.capture,args.frame)
    receipt=json.loads((args.capture/"fixture-capture.json").read_text())
    if receipt["validation_errors"]:
        raise ValueError("Vulkan capture reported validation errors")
    camera=json.loads(next((args.capture/"final").glob("*/capture.json")).read_text())["engine_reported"]["camera"]
    result=check_emission(frame,camera) if args.kind=="emission" else check_mask(frame,camera,args.kind=="opaque-door")
    print(json.dumps(result,indent=2))
    raise SystemExit(0 if result["passed"] else 1)


if __name__ == "__main__":
    main()
