"""Cook equivalent analytic, emissive-mesh and explicitly paired rectangle sources, then compare irradiance."""
import argparse
import copy
import json
import math
from pathlib import Path
import statistics
import subprocess

from check_receivers import Frame, rectangle_irradiance, transform
from two_room import BOXES, write_geometry


ROOT = Path(__file__).resolve().parent
CENTER = (-1.5, 1.5, 1.9)
CASES = ("analytic", "mesh", "paired")


def cook(dest, case, cooker):
    dest.mkdir(parents=True, exist_ok=False)
    box = ("rectangle_display", (-2.25, 1.25, -.101), (-.75, 1.75, -.1), "black")
    boxes = [item for item in BOXES if item[0] != "door"]
    write_geometry(dest, boxes if case == "analytic" else [*boxes, box], "red")
    if case != "analytic":
        # Keep only the two +Z-facing triangles. This avoids a second emitter
        # on the rear face and gives exactly the analytic lamp's 0.75 m² area.
        gltf = json.loads((dest/"rooms.gltf").read_text())
        primitive = gltf["meshes"][-1]["primitives"][0]
        ix = gltf["accessors"][primitive["indices"]]
        assert ix["count"] == 36 and ix["componentType"] == 5123
        ix.update(byteOffset=30*2, count=6, min=[20], max=[23])
        material = copy.deepcopy(gltf["materials"][primitive["material"]])
        material.update(name="rectangle_display_material", emissiveFactor=[1, 1, 1],
                        extensions={"KHR_materials_emissive_strength": {"emissiveStrength": 100.}})
        primitive["material"] = len(gltf["materials"])
        gltf["materials"].append(material)
        gltf["extensionsUsed"] = ["KHR_materials_emissive_strength"]
        (dest/"rooms.gltf").write_text(json.dumps(gltf))
    empty = "world-lights-v1\n"
    lights = (ROOT/"rectangle-lights.txt").read_text()
    if case == "mesh":
        lights = empty
    elif case == "paired":
        # Explicitly independent, coincident sources. Turning shadowing off
        # on the analytic light deliberately removes its mesh-endpoint ambiguity.
        fields = lights.splitlines()[1].split()
        fields[15] = "0"  # Shadow flag after the two cone cosines.
        (dest/"independent-lights.txt").write_text("world-lights-v1\n"+" ".join(fields)+"\n")
        lights = lights.rstrip() + " display=rectangle_display\n"
    (dest/"lights.txt").write_text(lights)
    (dest/"empty-lights.txt").write_text(empty)
    hdr = dest/"textures/hdr/sunset.hdr"
    hdr.parent.mkdir(parents=True)
    hdr.write_bytes(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n-Y 32 +X 64\n"
                    + (bytes((2, 2, 0, 64)) + bytes((192, 0))*4)*32)
    (dest/"reference.json").write_text(json.dumps(dict(case=case, receiver=CENTER))+"\n")
    subprocess.run([cooker.resolve(), "--pipeline", "rooms.gltf", "rooms.model",
                    "--no-lod", "--no-remesh", "--gi-data"], cwd=dest, check=True)


def compare(runs, independent=None):
    measured = {}
    reference = rectangle_irradiance(CENTER, 256)
    if abs(reference-rectangle_irradiance(CENTER, 128)) > .001:
        raise ValueError("Rectangle reference did not converge")
    cases = list(zip(CASES, runs))
    if independent:
        cases.append(("independent", independent))
    for case, root in cases:
        receipt = json.loads((root/"fixture-capture.json").read_text())
        if receipt["validation_errors"]:
            raise ValueError(f"{case} has Vulkan validation errors")
        run = json.loads((root/"run.json").read_text())
        asset = Path(run["environment"]["PRIMAL_TEST_ASSET_DIR"])
        if json.loads((asset/"reference.json").read_text())["case"] != ("paired" if case == "independent" else case):
            raise ValueError(f"Expected {case} fixture")
        camera = json.loads(next((root/"final").glob("*/capture.json")).read_text())["engine_reported"]
        w, h = camera["passes"]["render"]
        camera = camera["camera"]
        clip = transform(transform((*CENTER, 1), camera["view"]), camera["projection"])
        ndc = [v/clip[3] for v in clip[:3]]
        x, y = math.floor((1+ndc[0])*w/2), math.floor((1-ndc[1])*h/2)
        values = []
        for f in receipt["sample_frames"]:
            frame = Frame(root, f)
            for yy in range(y-1, y+2):
                for xx in range(x-1, x+2):
                    depth, = frame.read("GI.GBuffer", "depth", "<f", (xx, yy))
                    if abs(depth-ndc[2]) > 2e-5:
                        raise ValueError(f"{case} receiver does not lie on the red wall")
                    values.append(frame.read("DeferredLighting", "DeferredOutput", "<4e", (xx, yy))[:3])
        measured[case] = list(map(statistics.mean, zip(*values)))
    errors = {case: max(abs(v/(reference*(2 if case == "independent" else 1))-1) for v in rgb)
              for case, rgb in measured.items()}
    spread = max((max(ch)-min(ch))/reference for ch in zip(*(measured[case] for case in CASES)))
    return dict(reference_lux=reference, measured_lux=measured, relative_errors=errors,
                pairwise_max_over_reference=spread, passed=max(spread,*errors.values()) <= .05)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(required=True, dest="command")
    c = sub.add_parser("cook")
    c.add_argument("root", type=Path)
    c.add_argument("--cooker", type=Path, required=True)
    c = sub.add_parser("compare")
    c.add_argument("runs", type=Path, nargs=3, metavar="RUN",
                   help="analytic, mesh and paired run_room.py captures at camera -1.5,1.5,0.5,0,90")
    c.add_argument("--independent", type=Path, help="same mesh with a separate shadow-disabled rectangle, expecting twice the irradiance")
    args = p.parse_args()
    if args.command == "cook":
        for case in CASES:
            cook(args.root/case, case, args.cooker)
    else:
        result = compare(args.runs, args.independent)
        print(json.dumps(result, indent=2, allow_nan=False))
        raise SystemExit(0 if result["passed"] else 1)
