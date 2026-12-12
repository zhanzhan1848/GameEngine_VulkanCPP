#!/usr/bin/env python3
"""Replay the opt-in D3D12 page fixture's submitted compute tables and DXIL.

This checks CPU-observed writes, dispatches and submit fences. The independent
check_page_draw gate is still required for GPU readback and completion.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Tools.RenderBaseline.d3d12_twin_audit import Products, dxil, parse_lines, require

COPY, MIP, RESOLVE = ("Nanite/" + name + ".cso" for name in ("HZBCopy", "HZBMip", "VisibilityBufferResolve"))
CULL = ["Nanite/GPUCullingPipeline.stage" + str(i) + "_" + name + ".cso" for i, name in enumerate((
    "reset_all_buffers", "instance_frustum_culling", "distance_small_object_culling", "lod_selection",
    "cluster_expansion", "occlusion_culling", "compact_visible_list", "build_indirect_commands"))]
# CPU host disables stages 2 and 3. The 256->8 fixture builds five HZB levels.
# One baseline resolve, fifteen payload draws and one detach draw.
SEQUENCE = [COPY] + [MIP] * 4 + [CULL[i] for i in (0, 1, 4, 5, 6, 7)] + [RESOLVE] * 17
# Ordered main descriptor slots. Upper case denotes an image view.
LAYOUT = {COPY: "T0,U1", MIP: "T0,U1", RESOLVE: "b3,T0,T1,t4,U2",
          **{x: "b2,t0,t3,T8,t11,t12,u1,u4,u5,u6,u7,u9" for x in CULL}}


def check_views(name, entries):
    allowed = set(LAYOUT[name].split(","))
    if name == RESOLVE:
        allowed.update(("s0", "s1"))
    active = set()
    for e in entries:
        kind = {"cb": "b", "t": "t", "u": "u", "s": "s"}[e["letter"]]
        if kind in ("t", "u"):
            if e["dim"] == "2d":
                kind = kind.upper()
            else:
                require(e["dim"] == ("r/o" if kind == "t" else "r/w") and e["format"] == "byte",
                        f"unexpected buffer class in {name}")
        key = kind + str(e["first"])
        require(e["space"] == 0 and e["count"] == 1 and key in allowed and key not in active,
                f"shader requires unknown, duplicate or incompatible view {key} in {name}")
        active.add(key)
    require(active, f"empty compute shader {name}")
    return active


def inspect(text, resolve):
    # No missing main view is legal in the page fixture. This deliberately
    # cannot be used for the v1 Player or Sponza diagnostics.
    records = parse_lines(text)
    require(records == [("end", dict(version=1, stages=0, rows=0, missing=0, observed=0,
                                     accesses=0, submitted=0, invalid=0))], "missing or invalid descriptor writes")
    lines = [s.partition("[P1PageCS] ")[2].strip() for s in text.splitlines() if "[P1PageCS]" in s]
    require(len(lines) == len(SEQUENCE)+1 and lines[-1] == f"end dispatches={len(SEQUENCE)}",
            "incomplete submitted CS trace")
    created = set()
    for n, fingerprint in re.findall(r"\[P1DXIL\] stage=CS bytes=(\d+) fnv64=(\d+)\b", text):
        created.add((int(n), int(fingerprint)))
    require(created and text.count("[P1DXIL] stage=CS") >= len(created), "missing successful CS PSOs")
    rows, programs, fences, generations = [], {}, [], []
    for line, expected in zip(lines, SEQUENCE):
        match = re.fullmatch(r"cs pso=(\d+) bytes=(\d+) fnv64=(\d+) generation=(\d+) samplers=(\d+) "
                             r"views=([btuTU\d,]+) fence=(\d+)", line)
        require(match, "malformed page dispatch")
        pso, size, fingerprint, generation, samplers = map(int, match.groups()[:5])
        views, fence = match[6], int(match[7])
        require(pso and generation and 0 < fence < 2**64-1 and (size, fingerprint) in created,
                "missing PSO, generation or actual submit")
        name, entries = resolve("CS", size, fingerprint)
        require(name == expected and programs.setdefault(pso, name) == name, f"unexpected dispatch for {expected}")
        require(views == LAYOUT[name] and samplers == (2 if name == RESOLVE else 0),
                f"missing, shifted or duplicate descriptor for {name}")
        check_views(name, entries)
        rows.append(dict(pso=pso, shader=name, views=views, generation=generation, fence=fence))
        fences.append(fence)
        generations.append(generation)
    require(len(set(generations[:5])) == 5 and len(set(generations[5:11])) == 1,
            "invalid HZB mip or culling table generations")
    require(len(set(fences[:12])) == 1 and all(a < b for a, b in zip(fences[11:], fences[12:])),
            "expected one baseline submission followed by sixteen separate draws")
    return rows


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shader-dir", type=Path, default=dxil.DEFAULT_OUT)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("--out must be new")
    result = dict(status="failed", scope="D3D12 Nanite page compute submissions")
    try:
        raw = args.log.read_bytes()
        result["log_sha256"] = dxil.digest(raw)
        products = Products(args.shader_dir)
        result.update(manifest_sha256=products.sha, compiler=products.version, reflections=products.reflections)
        result["dispatches"] = inspect(raw.decode(encoding="utf-8-sig", errors="replace"), products.resolve)
        result["status"] = "observed"
    except (ValueError, OSError, KeyError, TypeError, IndexError, subprocess.SubprocessError) as exc:
        result["error"] = str(exc)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(result, stream, indent=2)
        stream.write("\n")
    print(f"D3D12 page compute audit {result['status']} {args.out}")
    return int(result["status"] != "observed")


if __name__ == "__main__":
    raise SystemExit(main())
