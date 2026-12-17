"""Check forward and reverse two-room spot motion against independent panel quadrature."""
import argparse
import hashlib
import json
import math
from pathlib import Path

from response import measure
from two_room import BOXES, C_IN, C_OUT, FLUX, reference


def physical_target(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"light file differs from the captured fixture: {path}")
    header, record = data.decode().splitlines()
    fields = list(map(float, record.split()))
    if (header != "world-lights-v1" or len(fields) != 16 or fields[1] != 2
            or fields[8:11] != [1, 1, 1] or not math.isclose(fields[11], FLUX)
            or fields[12] != 0 or not math.isclose(fields[13], C_IN)
            or not math.isclose(fields[14], C_OUT) or fields[15] != 1):
        raise ValueError("expected the calibrated shadowed white spot and distance window")
    source, direction = fields[2:5], fields[5:8]
    length = math.hypot(*direction)
    if not all(map(math.isfinite, source)) or not math.isclose(length, 1, rel_tol=1e-6):
        raise ValueError("invalid spotlight pose")
    boxes = [box for box in BOXES if box[0] != "door"]
    axis = [v / length for v in direction]
    return [reference(boxes, n, True, source=source, direction=axis)["corner"] for n in (96, 192)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="run_room.py offscreen floor receiver and reversible --step-lights")
    args = parser.parse_args()
    fixture = json.loads((args.run / "fixture-capture.json").read_text())
    env = json.loads((args.run / "run.json").read_text())["environment"]
    if (fixture["camera"] != "1,1,-0.251,-89.9427,90"
            or "FusionIndirect/FusionIndirect@956,536,8,8" not in fixture["texture_rois"]
            or fixture["validation_errors"] or fixture["door_height"] is not None
            or fixture["removed_mesh"] is not None or env.get("PRIMAL_TEST_STEP_CAMERA")):
        raise ValueError("expected the native 1080p corner receiver and only a light event")
    if env.get("PRIMAL_TEST_NATIVE_1080") != "1":
        raise ValueError("expected native 1080p")
    before = physical_target(Path(env["PRIMAL_TEST_LIGHT_FILE"]), fixture["lights_sha256"])
    after = physical_target(Path(env["PRIMAL_TEST_STEP_LIGHT_FILE"]), fixture["step_lights_sha256"])
    first, back = fixture["steps"]
    if first["restored"] or not back["restored"]:
        raise ValueError("expected one forward and one reverse event")
    channel = max(range(3), key=lambda c: abs(after[1][c] - before[1][c]))
    delta = abs(after[1][channel] - before[1][channel])
    if not delta or any(abs(low[channel] - high[channel]) >= .025 * delta for low, high in (before, after)):
        raise ValueError("independent quadrature uncertainty exceeds a quarter of the step tolerance")
    results = {}
    for name, old, new, start, end in (
        ("forward", before[1], after[1], first["frame"], back["frame"] - 1),
        ("reverse", after[1], before[1], back["frame"], fixture["frame"]),
    ):
        results[name] = measure(args.run, "FusionIndirect/FusionIndirect", old, (new, [0] * 3), start, end)
    print(json.dumps(results, indent=2))
    return 0 if all(r["stayed_in_band"] and r["t90_frames"] <= 32 for r in results.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
