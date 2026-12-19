"""Compare Vulkan full traversal and WLG1 on the cooked two-room panel.

Use a fresh output directory. Add --counts 65 257 --layouts sparse --audit
for the two late-marker cases, or --negative-controls to exercise input errors
and deliberate truncation. The probes are correctness samples, not timings.
"""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import random
import struct
import subprocess
import sys

from check_receivers import Frame

MARKER = (1 << 22) | 7002  # id::new_generation(7002), as in UnitWorldLightGrid
SEEDS = (0, 17, 31, 53)
SCREEN, CARD = (960, 540), (699, 190)
HEADER, RECORD = struct.Struct("<4I"), struct.Struct("<16f4I8f")
FIRST = 6  # all sources, followed by individual lights in the sweep


def lamps(count, layout, seed):
    if count < 1:
        raise ValueError("a marker fixture requires at least one light")
    rows = []
    for i in range(count - 1):
        if layout == "sparse":
            x, y, z, r = 20 + (i % 16)*2, 1 + (i//16) % 4, -.5 + (i//64)*2, .6
        else:
            x, y, z, r = -1.5, 1.5, -.1, 8
        # Backward spots occupy the same cells as the point but miss the panel.
        spot = layout == "overlapping-marker"
        rows.append([8000+i, 2 if spot else 1, x, y, z, 0, 0, -1 if spot else 1,
                     0, 1-i%2, i%2, 100/(count-1), r, .99 if spot else 1, .9 if spot else 0, 0])
    rows.append([MARKER, 1, -1.5, 1.5, -.1, 0, 0, 1, 1, 0, 0, 100, 8, 1, 0, 1])
    if seed:
        random.Random(seed).shuffle(rows)
    return "world-lights-v1\n" + "".join(" ".join(map(str, row)) + "\n" for row in rows)


def verify_table(raw, lines):
    """Check the actual SC-bound records, independently of input order or host logs."""
    expected = sorted((line.split() for line in lines), key=lambda row: int(row[0]))
    if len(raw) != HEADER.size + len(expected)*RECORD.size:
        raise ValueError("truncated or substituted world-light table")
    version, count, _, pages = HEADER.unpack_from(raw)
    if version != 2 or count != len(expected):
        raise ValueError(f"unexpected version/sky or light count: {version}, {count}")
    ids = []
    for record, fields in zip(RECORD.iter_unpack(raw[HEADER.size:]), expected):
        uid, kind = map(int, fields[:2])
        if record[16:20] != (uid, kind, int(fields[15]), 1) or (ids and uid == ids[-1]):
            raise ValueError(f"wrong UID/order, type, shadow flag or units at record {len(ids)}")
        x, y, z, dx, dy, dz, r, g, b, flux, radius, inner, outer = map(float, fields[2:15])
        intensity = flux
        if kind == 1:
            intensity /= 4*math.pi
        elif kind == 2:
            solid_angle = math.pi*(2-inner-outer)
            intensity = flux/solid_angle if solid_angle > 0 else 0
        elif kind == 3:
            width, height, two_sided, nits = map(float, fields[16:20])
            if not nits:
                intensity /= math.pi * width * height * (1 + two_sided)
            if not math.isclose(record[23], width*height, rel_tol=1e-5) or record[27] != two_sided:
                raise ValueError(f"wrong area or sidedness at record {len(ids)} (UID {uid})")
        values = (x, y, z, radius, r, g, b, intensity, dx, dy, dz, outer, inner)
        if not all(math.isclose(a, b, rel_tol=1e-5) for a, b in zip(record, values)):
            raise ValueError(f"wrong light payload at record {len(ids)} (UID {uid})")
        ids.append(uid)
    return dict(count=count, shadow_pages=pages, marker_index=ids.index(MARKER) if MARKER in ids else None,
                sha256=hashlib.sha256(raw).hexdigest())


def run_capture(args, name, source, grid, capacity=32, sweep=0, audit=False, reject=False):
    out = args.output / name
    passes = "DeferredLighting,SurfaceCache.LightEval,SurfaceCache.DirectReference,SurfaceCache.WorldLights"
    if grid:
        passes += ",SurfaceCache.LightCandidates"
    if audit:
        passes += ",WorldLight.Audit"
    env = dict(os.environ, PRIMAL_LIGHTING_DEBUG="world_irradiance", PRIMAL_VK_LIGHT_GRID=str(int(grid)),
               PRIMAL_VK_LIGHT_CELL_CAPACITY=str(capacity), PRIMAL_VK_WORLD_SKY_SAMPLES="0",
               PRIMAL_LIGHT_SHADOW_PAGES=str(args.shadow_pages))
    env.pop("PRIMAL_TEST_LIGHT_TRAJECTORY", None)
    env.pop("PRIMAL_TEST_SINGLE_SOURCE_FRAME", None)
    env.pop("PRIMAL_P4_LIGHT_AUDIT", None)
    cmd = [sys.executable, str(Path(__file__).with_name("run_room.py")), str(args.scene), str(out),
           "--binary", str(args.binary), "--frame", str(FIRST+sweep), "--native-1080", "--passes", passes,
           "--camera=-1.5,1.5,-1.3,0,90", "--lights", str(source)]
    for label, (x, y) in (("DeferredLighting/DeferredOutput", SCREEN),
                          ("SurfaceCache.LightEval/lighting", CARD),
                          ("SurfaceCache.DirectReference/without_direct", CARD)):
        cmd += ["--texture-roi", f"{label}@{x},{y},1,1"]
    if sweep:
        env["PRIMAL_TEST_SINGLE_SOURCE_FRAME"] = str(FIRST+1)
        cmd += ["--sample-frames", *map(str, range(FIRST, FIRST+sweep))]
    if audit:
        env["PRIMAL_P4_LIGHT_AUDIT"] = "1"
    with (args.output / (name + ".log")).open("x") as log:
        result = subprocess.run(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, check=not reject)
    if reject:
        marker = f"[WorldLightFixture] invalid light list {source.resolve()}"
        if not result.returncode or not any(marker in f.read_text(errors="replace") for f in out.glob("final/*/render.log")):
            raise ValueError(f"missing explicit fixture rejection for {name}")
    elif json.loads((out / "fixture-capture.json").read_text())["validation_errors"]:
        raise ValueError(f"Vulkan validation errors in {out}")
    return out


def sample(frame, lines):
    size = frame.resources["SurfaceCache.WorldLights", "table"]["bytes"]
    raw, = frame.read("SurfaceCache.WorldLights", "table", f"{size}s")
    table = verify_table(raw, lines)
    screen = frame.read("DeferredLighting", "DeferredOutput", "<4e", SCREEN)[:3]
    # Remove the history-dependent indirect contribution from card radiance.
    total = frame.read("SurfaceCache.LightEval", "lighting", "<4e", CARD)
    indirect = frame.read("SurfaceCache.DirectReference", "without_direct", "<4e", CARD)
    card = [a-b for a, b in zip(total[:3], indirect[:3])]
    if not all(map(math.isfinite, (*card, *screen))):
        raise ValueError(f"invalid linear sample in {frame.directory}")
    return dict(screen=screen, card=card, table=table)


def capture(args, name, source, grid, capacity, audit=False):
    out = run_capture(args, name, source, grid, capacity, audit=audit)
    frame = Frame(out, FIRST)
    lines = source.read_text().splitlines()[1:]
    row = sample(frame, lines)
    if grid:
        counts = frame.read("SurfaceCache.LightCandidates", "counts", "<20I")
        if counts[:4] != (0x574c4731, 8, capacity, row["table"]["count"]) or not counts[15]:
            raise ValueError("missing WLG1 table or SC queries")
        row.update(overflow_cells=counts[11], peak_list=counts[12], entries=counts[13], queries=counts[15],
                   fallback_queries=counts[16], analytic_tests=counts[17])
    if audit:
        from p4_audit import read_audit
        ids = sorted(int(line.split()[0]) for line in lines)
        row["audit"] = read_audit(frame, visible_uids=ids)
        for consumer, xy in (("deferred", SCREEN), ("surface", CARD)):
            data = row["audit"].get(consumer, {})
            probe = next((p for p in data.get("probes", []) if (p["x"], p["y"]) == xy), None)
            if not probe or data["visible_count"] != row["table"]["count"] or probe["shaded"].count(MARKER) != 1:
                raise ValueError(f"missing sample, truncated table or incorrect marker count at {consumer} {xy}")
    return row


def negative_controls(args):
    report = {}
    valid = lamps(1, "sparse", 0)
    for name, text in (("empty-file", ""), ("malformed", "world-lights-v1\n7002 1\n"),
                       ("duplicate", valid + valid.splitlines(keepends=True)[1])):
        source = args.output / (name + ".txt")
        source.write_text(text)
        run_capture(args, name, source, False, reject=True)
        report[name] = "rejected"
    for keep in (0, 64, 256):
        # Header only is legal darkness. Removing the sorted tail from 65/257
        # lights must lose the red signal, even when every retained UID is valid.
        name = f"without-marker-{keep}"
        source = args.output / (name + ".txt")
        source.write_text("\n".join(lamps(keep+1, "sparse", 0).splitlines()[:-1]) + "\n")
        row = capture(args, name, source, False, 32)
        if max(abs(value) for key in ("screen", "card") for value in row[key]) > .001:
            raise ValueError(f"unexpected light with marker removed: {name}")
        report[name] = row
    (args.output / "negative-controls.json").write_text(json.dumps(report, indent=2) + "\n")


def relative_error(rgb, reference):
    return max(abs(a-b)/max(.001, abs(b)) for a, b in zip(rgb, reference))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("scene", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--binary", type=Path, required=True)
    p.add_argument("--counts", type=int, nargs="+", default=[1, 8, 64, 65, 256])
    p.add_argument("--layouts", nargs="+", choices=["sparse", "dense"], default=["sparse", "dense"])
    p.add_argument("--seeds", type=int, nargs="+", help="default 0/17/31/53 for 65 and 257, 0 otherwise")
    p.add_argument("--shadow-pages", type=int, choices=(0, 6, 16), default=0)
    p.add_argument("--audit", action="store_true", help="require the actual shaded UID at both panel probes")
    p.add_argument("--negative-controls", action="store_true")
    args = p.parse_args()
    args.output.mkdir(exist_ok=True, parents=True)
    if args.negative_controls:
        negative_controls(args)
    results = []
    for count in args.counts:
        for layout in args.layouts:
            for seed in args.seeds or (SEEDS if count in (65, 257) else [0]):
                base = f"{layout}-{count}-{seed}"
                source = args.output / (base + ".txt")
                source.write_text(lamps(count, layout, seed))
                full = capture(args, base+"-full", source, False, 32, args.audit)
                for cap in ([32, 1] if seed == 0 and count in (65, 256) else [32]):
                    grid = capture(args, base+f"-grid-{cap}", source, True, cap, args.audit)
                    if args.audit:
                        from p4_audit import compare_audits
                        grid["compared_probes"] = compare_audits(full["audit"], grid["audit"])
                    error = max(relative_error(grid[key], full[key]) for key in ("screen", "card"))
                    reference = [100/(16*math.pi), 0, 0]
                    if layout == "dense" and count > 1:
                        reference[1] = reference[0]*(count//2)/(count-1)
                        reference[2] = reference[0]*((count-1)//2)/(count-1)
                    oracle = relative_error(grid["screen"], reference)
                    passed = (error <= .02 and oracle <= .02 and full["table"] == grid["table"]
                              and grid["table"]["marker_index"] == count-1 and grid["card"][0] > .001)
                    if layout == "dense" and count > cap:
                        passed &= grid["fallback_queries"] > 0 and grid["overflow_cells"] > 0
                    results.append(dict(case=base, capacity=cap, shadow_pages_requested=args.shadow_pages,
                                        full=full, grid=grid, relative_error=error, oracle_error=oracle, passed=passed))
                    (args.output / "results.json").write_text(json.dumps(results, indent=2) + "\n")
                    print(base, cap, error, oracle, grid["fallback_queries"], passed, flush=True)
                    if not passed:
                        raise ValueError("Grid or reference mismatch")


if __name__ == "__main__":
    main()
