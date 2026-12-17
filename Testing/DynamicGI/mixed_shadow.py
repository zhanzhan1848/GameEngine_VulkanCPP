"""Check real raster, BVH and overflow paths against linear irradiance through a masked door."""
import argparse
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

from check_receivers import Frame
from check_surface_material import check_mask


def write_sources(path):
    # The first point owns six red shadow pages. The second point sends green
    # and blue through software visibility. Together they reproduce a white
    # 120-lumen source at this receiver. Overlapping backward spots make the
    # grid overflow without changing the panel's independently known flux.
    lines = ["world-lights-v1",
             "7002 1 1 .8 -.1 0 0 1 1 0 0 120 0 1 0 1",
             "7003 1 1 .8 -.1 0 0 1 0 1 1 120 0 1 0 1"]
    for i in range(63):
        lines.append(f"{8000+i} 2 1 .8 -.1 0 0 -1 1 0 0 1 8 .99 .9 0")
    path.write_text("\n".join(lines) + "\n")


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("scene", type=Path, help="surface_material.py mask fixture")
    p.add_argument("output", type=Path)
    p.add_argument("--binary", required=True, type=Path)
    args = p.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    source = args.output / "lights.txt"
    write_sources(source)
    results = {}
    for name, pages, indexed in (("full", 0, False), ("mixed", 6, True)):
        out = args.output / name
        if not (out / "fixture-capture.json").exists():
            passes = "DeferredLighting,SurfaceCache.WorldLights"
            if indexed:
                passes += ",SurfaceCache.LightCandidates"
            cmd = [sys.executable, str(Path(__file__).with_name("run_room.py")), str(args.scene), str(out),
                   "--binary", str(args.binary), "--lights", str(source), "--frame", "8",
                   "--passes", passes, "--camera=-1.5,1.5,-1.3,0,90",
                   "--texture-roi", "DeferredLighting/DeferredOutput@0,0,1280,720"]
            env = dict(os.environ, PRIMAL_LIGHTING_DEBUG="world_irradiance", PRIMAL_VK_LIGHT_CELL_CAPACITY="1",
                       PRIMAL_VK_LIGHT_SHADOW_PAGES=str(pages), PRIMAL_VK_LIGHT_GRID=str(int(indexed)))
            with (args.output / (name + ".log")).open("w") as log:
                subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, check=True)
        assert json.loads((out / "fixture-capture.json").read_text())["validation_errors"] == 0
        view = Frame(out, 8)
        camera = json.loads(next(out.glob("final/*/capture.json")).read_text())["engine_reported"]["camera"]
        oracle = check_mask(view, camera, False)
        assert oracle["passed"], oracle
        header = view.read("SurfaceCache.WorldLights", "table", "<4I")
        assert header[1:] == (65, 1, pages), header
        results[name] = {"oracle": oracle, "table": header}
        if indexed:
            owners = []
            raw = view.read("SurfaceCache.WorldLights", "local_shadow_views", f"{80*6}s")[0]
            for face in range(6):
                record = struct.unpack_from("<4I", raw, face*80 + 64)
                assert record == (0, 7002, face, 1), record
                owners.append(record)
            counters = view.read("SurfaceCache.LightCandidates", "counts", "<20I")
            assert counters[16] and counters[18] and counters[19] and not counters[7], counters
            results[name].update(owners=owners, fallback_queries=counters[16], raster_decisions=counters[18],
                                 bvh_queries=counters[19], unknown_queries=counters[7])
    (args.output / "results.json").write_text(json.dumps(results, indent=2) + "\n")


if __name__ == "__main__":
    main()
