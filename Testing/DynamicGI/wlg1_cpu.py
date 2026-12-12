#!/usr/bin/env python3
"""Collect the WLG1 CPU baseline from UnitWorldLightGrid.

Use a Release build. Run twice with different output directories and use
--replay FIRST on the second run to require the same trajectory and WLG1 bytes.
--fixtures emits world-lights-v1 snapshots accepted by run_room.py --lights.
The CPU receiver bounds are synthetic. Reusing the lights in a rendered scene
does not imply identical geometry, visibility or GPU work.
"""

from __future__ import annotations

import argparse
from collections import defaultdict
import hashlib
import json
import math
from pathlib import Path
import platform
import subprocess

COUNTS = (1, 8, 64, 65, 256, 1000, 10000)
FIELDS = ("count", "layout", "motion", "shadow_mode")
ROOT = Path(__file__).resolve().parents[2]


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def percentile(values: list[int], q: int) -> int:
    return sorted(values)[math.ceil(len(values) * q / 100) - 1]


def check_fixture(path: Path, row: dict) -> None:
    lines = path.read_text(encoding="ascii").splitlines()
    if len(lines) != row["count"] + 1 or lines[0] != "world-lights-v1":
        raise ValueError(f"missing lights in {path}")
    seen = set()
    shadows = 0
    for line in lines[1:]:
        values = line.split()
        uid = int(values[0])
        if (len(values) != 16 or values[1] != "1" or not 0 <= uid < 0xffffffff or uid in seen
                or not all(math.isfinite(float(v)) for v in values[2:]) or float(values[12]) <= 0
                or values[15] not in ("0", "1")):
            raise ValueError(f"malformed world-lights-v1 point or UID in {path}")
        seen.add(uid)
        shadows += int(values[15])
    if shadows != row["shadow_flags"]:
        raise ValueError(f"authored shadow flags changed in {path}")


def inspect(directory: Path, samples: int, fixtures: bool):
    groups = defaultdict(list)
    inputs, schedule = {}, []
    for line in (directory / "frames.jsonl").read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        key = tuple(row[k] for k in FIELDS)
        n, layout, motion, shadow = key
        frame = row["frame"]
        moved = (n + 3) // 4 if frame not in (0, 4) and motion == "moving" else 0
        if (frame != len(groups[key]) or row["moved"] != moved or row["camera_cut"] != (frame == 4)
                or row["records_changed"] != (not frame or bool(moved))
                or row["shadow_flags"] != (1 if shadow == "single" else 1 + (n + 2) // 4)
                or row["capacity"] != 32 or row["cells"] != 512 or row["outside_queries"] != 2
                or row["full_tests"] != n * (row["in_grid_queries"] + 2)
                or not 0 <= row["supported"] <= row["candidate_tests"] <= row["full_tests"]
                or not 0 <= row["overflow_cells"] <= row["overflow_queries"] <= row["in_grid_queries"]
                or row["record_bytes"] != n * 112 or row["grid_bytes"] != 4 * (1044 + row["entries"])
                or (layout == "dense" and n > 32 and not row["overflow_queries"])
                or len(row["build_ns"]) != samples or any(type(t) is not int or t <= 0 for t in row["build_ns"])):
            raise ValueError(f"invalid measurement or workload in {key}, frame {frame}")
        if frame:
            previous = groups[key][-1]
            if ((row["record_fnv64"] != previous["record_fnv64"]) != bool(moved)
                    or (not moved and row["grid_fnv64"] != previous["grid_fnv64"])
                    or (row["camera"] != previous["camera"]) != (frame == 4)):
                raise ValueError(f"invalid camera cut or snapshot change in {key}, frame {frame}")
        if fixtures:
            name = row["fixture"]
            if name != str(int(row["record_fnv64"])) + ".txt":
                raise ValueError(f"unexpected snapshot name in {key}")
            if name not in inputs:
                check_fixture(directory / name, row)
                inputs[name] = sha(directory / name)
        schedule.append({k: v for k, v in row.items() if k not in ("build_ns", "fixture")})
        groups[key].append(row)
    expected = {(n, layout, motion, shadow) for n in COUNTS for layout in ("sparse", "dense")
                for motion in ("static", "moving") for shadow in ("single", "multi")
                if n != 1 or shadow == "single"}
    if set(groups) != expected or any(len(v) != 8 for v in groups.values()):
        raise ValueError("incomplete 52-case WLG1 trajectory")
    return groups, inputs, hashlib.sha256(json.dumps(schedule, sort_keys=True).encode()).hexdigest()


def metrics(groups, revision: str):
    for key, frames in groups.items():
        base = dict(phase="P0", sha=revision, os=platform.system(), backend="cpu",
                    adapter=platform.processor() or platform.machine(), driver=None,
                    scene="synthetic_world_lights_v1", tier="WLG1", workload=dict(zip(FIELDS, key)))
        ns = [t for row in frames for t in row["build_ns"]]
        for q in (50, 95, 99):
            yield dict(base, metric="forced_build_cpu", unit="ms", source="BuildWorldLightGrid steady_clock",
                       sample_count=len(ns), statistic=f"P{q}", value=percentile(ns, q) / 1e6,
                       status="observed", reason=None)
        for metric, unit in (("upload_cpu", "ms"), ("deferred_gpu", "ms"), ("surface_cache_gpu", "ms"),
                             ("shadow_gpu", "ms"), ("whole_frame_gpu", "ms"), ("visibility_queries", "count"),
                             ("shadow_pages_rendered", "count"), ("radiance_relative_error", "ratio")):
            yield dict(base, metric=metric, unit=unit, source="CPU fixture", sample_count=0, statistic=None,
                       value=None, status="not_instrumented", reason="No RHI submission, shading or readback")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--samples", default=13, type=int, help="measured rebuilds per frame (1..256)")
    parser.add_argument("--fixtures", action="store_true")
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--source-root", type=Path, default=ROOT)
    args = parser.parse_args()
    root, out = args.source_root.resolve(), args.output.resolve()
    revision = subprocess.check_output(["git", "-C", str(root), "rev-parse", "HEAD"], text=True).strip()
    out.mkdir(parents=True)
    command = [str(args.binary.resolve()), str(out / "frames"), str(args.samples)]
    if args.fixtures:
        command.append("--fixtures")
    files = ("WorldLightGrid.h", "WorldLightSnapshot.h")
    report = dict(status="failed", sha=revision, binary_sha256=sha(args.binary), command=command,
                  engine_headers={name: sha(root / "Engine/Graphics/Scene" / name) for name in files},
                  source_sha256=sha(ROOT / "EngineTest/UnitTests/Graphics/TestWorldLightGrid.cpp"),
                  coverage="analytic support UIDs on synthetic receivers, no mesh emitters or visibility",
                  sampling="one validation build then repeated forced builds per frame, excluding packing and cache checks",
                  one_light_multi_shadow="unsupported", perf_signed_off=False)
    try:
        with (out / "host.log").open("wb") as log:
            subprocess.run(command, stdout=log, stderr=subprocess.STDOUT, check=True, timeout=600)
        groups, inputs, schedule = inspect(out / "frames", args.samples, args.fixtures)
        report.update(trajectory_sha256=schedule, cases=len(groups), frames=8*len(groups), fixtures=inputs)
        if args.replay:
            first = json.loads((args.replay / "report.json").read_text(encoding="utf-8"))
            if first.get("status") != "observed" or first.get("trajectory_sha256") != schedule:
                raise ValueError("different trajectory, candidate table or support result on replay")
            report["replayed"] = str(args.replay)
        with (out / "metrics.jsonl").open("w", encoding="utf-8") as stream:
            for item in metrics(groups, revision):
                stream.write(json.dumps(item) + "\n")
        report.update(status="observed", metrics_sha256=sha(out / "metrics.jsonl"),
                      frames_sha256=sha(out / "frames/frames.jsonl"))
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        report["reason"] = str(exc)
        raise
    finally:
        (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
