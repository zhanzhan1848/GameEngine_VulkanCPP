"""Drive the two-room host from wlg1_cpu.py --fixtures, with zero-based source frames.

The text schedule references hash-named world-lights-v1 files beside the initial
light file. IDs and all other authored fields live in those files exactly once.
The synthetic receiver bounds and camera from the CPU benchmark do not apply.
"""

import json
from pathlib import Path

if __package__:
    from . import wlg1_cpu
else:
    import wlg1_cpu


PHASES = {
    "warmup": (0, 120),
    "fixed_camera": (120, 360),
    "cut": (360, 361),
    "cut_settle": (361, 420),
    "translate": (420, 540),
    "fast_yaw": (540, 570),
    "fast_travel": (570, 586),
    "settled": (586, 720),
    "drain": (720, 728),
}


def camera(frame):
    """World metres and pitch/yaw degrees. Travel out to the sparse lamps and back."""
    if frame < 360:
        return -1.5, 1.5, -1.3, 0, 90
    if frame < 540:
        # Cut to the other room, then move across the open doorway.
        return 1.5 - max(0, frame - 419) * .025, 1.5, 1.0, -15, 90
    yaw = 90 + 6 * min(frame - 539, 30)
    step = max(0, 8 - abs(frame - 577))
    return -1.5 + step * (21.5 / 8), 1.5, 1.0, -15, yaw


def snapshot(frame):
    # Frames 3 and 4 of the CPU seed have identical lights. Ping-pong between
    # all seven distinct positions. Hold the last snapshot across all camera tests.
    tick = min(frame, 359) % 12
    return (0, 1, 2, 3, 5, 6, 7, 6, 5, 3, 2, 1)[tick]


def id_hash(path):
    ids = sorted(int(row.split()[0]) for row in path.read_text().splitlines()[1:])
    h = 0xcbf29ce484222325
    for uid in ids:
        for byte in uid.to_bytes(4, "little"):
            h = ((h ^ byte) * 0x100000001b3) & 0xffffffffffffffff
    return str(h)


def prepare_case(cpu_out, key, out, frames=728):
    """Return the replay inputs for (count, layout, motion, shadow_mode)."""
    cpu_out = Path(cpu_out).resolve()
    directory = cpu_out / "frames"
    report = json.loads((cpu_out / "report.json").read_text())
    source = directory / "frames.jsonl"
    if report["status"] != "observed" or wlg1_cpu.sha(source) != report["frames_sha256"]:
        raise ValueError("incomplete or changed WLG1 CPU input")
    rows = [row for row in map(json.loads, source.read_text().splitlines())
            if tuple(row[k] for k in wlg1_cpu.FIELDS) == key]
    if len(rows) != 8 or not rows[0]["fixture"]:
        raise ValueError(f"missing {key} in wlg1_cpu.py --fixtures output")
    fixtures = {}
    for row in rows:
        digest = row["record_fnv64"]
        if digest in fixtures:
            continue
        name = row["fixture"]
        if name != digest + ".txt" or wlg1_cpu.sha(directory / name) != report["fixtures"].get(name):
            raise ValueError(f"changed light fixture {name}")
        fixtures[digest] = report["fixtures"][name]

    case_id = "-".join(map(str, key))
    records = [rows[snapshot(f)]["record_fnv64"] for f in range(frames)]
    lights = directory / rows[0]["fixture"]
    trajectory = Path(out).resolve() / (case_id + ".txt")
    trajectory.parent.mkdir(parents=True, exist_ok=True)
    with trajectory.open("w", encoding="ascii", newline="\n") as stream:
        print("world-light-trajectory-v1", file=stream)
        for f, digest in enumerate(records):
            print(f, digest, *(format(v, ".9g") for v in camera(f)), file=stream)
    return dict(id=case_id, lights=str(lights), trajectory=str(trajectory),
                trajectory_sha256=wlg1_cpu.sha(trajectory), seed_sha256=report["trajectory_sha256"],
                record_fnv64=records, id_fnv64=id_hash(lights), fixtures=fixtures,
                shadow_flags=rows[0]["shadow_flags"],
                phases={k: [a, min(b, frames)] for k, (a, b) in PHASES.items() if a < frames})
