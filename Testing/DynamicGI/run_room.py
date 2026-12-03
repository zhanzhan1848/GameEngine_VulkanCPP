"""Replay a cooked two_room.py fixture through the Vulkan production render graph."""
import argparse
import hashlib
import json
import os
import subprocess
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("scene", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--binary", type=Path, required=True)
    p.add_argument("--frame", type=int, default=48)
    p.add_argument("--passes", default="DeferredLighting")
    p.add_argument("--dark", action="store_true", help="submit an explicit empty light list")
    p.add_argument("--legacy", action="store_true", help="baseline legacy light consumers")
    p.add_argument("--camera", default="1.5,1.5,-1.4,-15,130")
    args = p.parse_args()
    scene = args.scene.resolve()
    out = args.output.resolve()
    if len(args.camera.split(",")) != 5 or args.frame < 2:
        p.error("expected a five-component camera and a frame of at least 2")
    for name in ("rooms.model", "reference.json", "lights.txt", "textures/hdr/sunset.hdr"):
        if not (scene / name).is_file():
            p.error(f"missing fixture input {name}")
    lamp_file = scene / "lights.txt"
    if args.dark:
        lamp_file = scene / "empty-lights.txt"
        if not lamp_file.is_file() or lamp_file.read_text() != "world-lights-v1\n":
            p.error("missing explicit empty fixture list")
    env = dict(os.environ, PRIMAL_TEST_ASSET_DIR=str(scene), PRIMAL_TEST_MODEL="rooms.model",
               PRIMAL_TEST_LIGHT_FILE=str(lamp_file), PRIMAL_SDF_CACHE_PATH=str(scene / "rooms.sdf.cache"),
               PRIMAL_VK_WORLD_LIGHTS="0" if args.legacy else "1", PRIMAL_GI_SKY_INTENSITY="0",
               PRIMAL_DIRECT_LIGHT="0,0,0", PRIMAL_DDGI_LIGHT="0,0,0", DDGI_RAY_SAMPLE="7",
               DDGI_MEASURED_GEOMETRY="1", PRIMAL_SC_OWNER_CARD_DIRECTORY="1", SPGI_DDGI_VISIBILITY="2",
               SPGI_CAM=args.camera, SPONZA_FIT_AUTO="1", SPONZA_FIT_SPACING="0.5",
               PRIMAL_TONE_ADAPT="0", PRIMAL_TONE_EV="0", PRIMAL_FIXED_DT="0.016",
               PRIMAL_RENDER_SCALE="0.5")
    env.pop("PRIMAL_SKY_IBL", None)
    cmd = [sys.executable, str(ROOT / "Tools/LumenCompare/capture.py"), "primal",
           "--output", str(out), "--binary", str(args.binary.resolve()), "--frames", str(args.frame),
           "--raw-startup", "--passes", args.passes, "--timeout", "240"]
    subprocess.run(cmd, cwd=ROOT, env=env, check=True)
    meta = json.loads((out / f"frame-{args.frame}/capture.json").read_text())
    names = {r["pass"] for r in meta["resources"] if r["status"] == "captured"}
    log = next(out.glob("final/*/render.log")).read_text(errors="replace")
    # Deferred logs the bound table at the draw; SC copies the bytes after dispatch.
    if "[Deferred.WorldLights] slot=" in log:
        names.add("Deferred.WorldLights")
    missing = [token for token in args.passes.split(",") if not any(token in n for n in names)]
    if not meta["complete"] or missing:
        raise ValueError(f"missing registered outputs {missing}")
    # Missing authored albedos or overlapping LOD geometry invalidate the oracle.
    expected_count = len(json.loads((scene / "rooms.gltf").read_text())["nodes"])
    if not re.search(rf"Textures: diffuse {expected_count} loaded / 0 fallback", log):
        raise ValueError("expected one textured base LOD per authored box")
    for marker in (f"[WorldLightFixture] loaded lights={len(lamp_file.read_text().splitlines())-1} ",
                   f"model path: {scene}/rooms.model", f"Loading HDR: {scene}/textures/hdr/sunset.hdr"):
        if marker not in log:
            raise ValueError(f"fixture input was not consumed: {marker}")
    manifest = {"reference_sha256": hashlib.sha256((scene / "reference.json").read_bytes()).hexdigest(),
                "lights_sha256": hashlib.sha256(lamp_file.read_bytes()).hexdigest(),
                "camera": args.camera, "frame": args.frame, "actual_passes": sorted(names),
                "validation_errors": log.count("[Vulkan validation] ERROR:")}
    (out / "fixture-capture.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest))


if __name__ == "__main__":
    main()
