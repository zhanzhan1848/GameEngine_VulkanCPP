#!/usr/bin/env python3
"""Observe same-process P1 switch cycles or collect four independent V5 RGB8 readbacks."""

from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

if __package__:
    from . import run_p1_native as native
else:
    import run_p1_native as native

WARMUP, STEPS = 8, 10
IMAGE_WARMUP = 120
SC_INDIRECT = 21  # PassDebugView.h
SC_BYTES = 6 * 2048 * 2048 * 8
POOL_BYTES = 256 * 1024 * 1024
FAILURE = re.compile(
    r"\bVUID[-:]|\bERROR\b|VK_ERROR_\w+|device[ _-]*(lost|removed|hung)|"
    r"GPU (?:page )?fault|MTLCommandBufferErrorDomain|failed to wait|fence (?:wait )?timeout|"
    r"rebuild deferred|policy change failed|Surface Cache init failed|shutdown failed", re.I)


def checked_snapshots(path: Path):
    """Replay the engine's ledger independently of the aggregate counters."""
    live, retiring, seen = {}, {}, set()
    retired_ticket = 0
    with path.open(encoding="utf-8") as source:
        for line, text in enumerate(source, 1):
            row = json.loads(text)
            where = f"line {line}"
            if not isinstance(row, dict) or row.get("phase") != "P1":
                raise ValueError(f"{where}: invalid phase or row")
            event = row.get("event")
            native._check_counts(row, ("frame", "ticket"), where)
            ticket = row["ticket"]
            if event == "resource":
                native._check_counts(row, ("kind", "id", "bytes", "generation", "rhi_backing", "slot"), where)
                owner, kind, key = row.get("owner"), row["kind"], row["id"]
                if (owner not in native.OWNERS or row.get("queue") != "graphics" or
                        not key or not row["generation"] or not row["bytes"]):
                    raise ValueError(f"{where}: invalid resource")
                identity = (owner, row["bytes"], row["generation"], row["rhi_backing"])
                # ResourceLedgerEventKind: CreateSucceeded, LastUseSubmit, LogicalRelease, RetireCompleted.
                if kind == 0 and key not in seen and ticket == 0:
                    seen.add(key)
                    live[key] = (identity, 0)
                elif kind in (3, 4) and key in live and live[key][0] == identity and ticket >= live[key][1]:
                    if kind == 3:
                        live[key] = (identity, ticket)
                    else:
                        del live[key]
                        retiring[key] = (identity, ticket)
                elif kind == 5 and key in retiring and retiring[key][0] == identity and ticket >= retiring[key][1]:
                    del retiring[key]
                    retired_ticket = max(retired_ticket, ticket)
                else:
                    raise ValueError(f"{where}: invalid resource transition for {owner} handle {key}")
                continue
            if event not in (*native.EVENTS, "cycle_drained"):
                raise ValueError(f"{where}: unexpected event {event}")
            native._check_counts(row, ("completed_ticket",), where)
            if retired_ticket > row["completed_ticket"]:
                raise ValueError(f"{where}: resources retired ahead of the completion timeline")
            for owner in native.OWNERS:
                stats = row.get(owner)
                if not isinstance(stats, dict):
                    raise ValueError(f"{where}: missing {owner} stats")
                native._check_counts(stats, native.COUNTERS, where)
                for state, objects in (("live", live), ("retiring", retiring)):
                    sizes = [identity[1] for identity, _ in objects.values() if identity[0] == owner]
                    if (len(sizes), sum(sizes)) != (stats[state + "_handles"], stats[state + "_bytes"]):
                        raise ValueError(f"{where}: {owner} {state} totals disagree with resource events")
                if stats["create_failures"] or stats["peak_in_flight_bytes"] < stats["live_bytes"] + stats["retiring_bytes"]:
                    raise ValueError(f"{where}: {owner} allocation failure or inconsistent peak")
            yield row
    if live or retiring:
        raise ValueError("live or retiring resources left after shutdown")


def check_policy(row: dict, backend: str, sc: bool, nanite: bool, step: int | None = None) -> None:
    low = step == 6
    effective = sc and backend == "vulkan" and not low
    expected = dict(sc_requested=sc, nanite_requested=nanite, sc_effective=effective, nanite_effective=nanite)
    for key, value in expected.items():
        if row.get(key) is not value:
            raise ValueError(f"ticket {row['ticket']}: expected {key}={value}")
    atlas = not low and (not effective or step in (0, 2))
    for owner, count, size in (("sc", 6 if atlas else 0, SC_BYTES if atlas else 0),
                               ("nanite", 0 if nanite else 1, 0 if nanite else POOL_BYTES)):
        stats = row[owner]
        if (stats["live_handles"], stats["live_bytes"]) != (count, size):
            raise ValueError(f"ticket {row['ticket']}: expected {count} live {owner} handles ({size} bytes)")
    native._check_counts(row, native.PAGE_COUNTERS, "empty Nanite workload")
    if any(row[key] for key in native.PAGE_COUNTERS[:-1]):
        raise ValueError("unexpected page workload in empty-pool run")


def read_stress_trace(path: Path, backend: str, cycles: int) -> dict:
    rows = list(checked_snapshots(path))
    if not rows or rows[0]["event"] != "initialized" or rows[-1]["event"] != "drained":
        raise ValueError("missing initialization or final drain")
    submitted = completed = generation = 0
    rounds, samples = [], []
    initial_scale = rows[0].get("render_scale")
    if type(initial_scale) not in (int, float) or not (0 < initial_scale <= 4):
        raise ValueError("missing initial render scale")
    for index, row in enumerate(rows):
        event = row["event"]
        if event == "initialized":
            if index or row["frame"]:
                raise ValueError("unexpected initialization")
            check_policy(row, backend, True, True)
        elif event == "submitted":
            cycle, step = (0, None) if submitted < WARMUP else (1 + (submitted - WARMUP) // STEPS,
                                                                (submitted - WARMUP) % STEPS)
            submitted += 1
            native._check_counts(row, ("cycle", "step", "debug_view"), f"submission {submitted}")
            if (row["frame"] != submitted or row["cycle"] != cycle or row["step"] != (step or 0)
                    or cycle > cycles or (cycle and cycle != len(rounds) + 1)):
                raise ValueError(f"missing or misordered cycle, step or frame at submission {submitted}")
            check_policy(row, backend, step != 4, step != 4, step)
            scale = row.get("render_scale")
            if (type(scale) not in (int, float) or
                    not math.isclose(scale, initial_scale * (0.75 if step == 6 else 1), rel_tol=1e-5)):
                raise ValueError(f"unexpected render scale at submission {submitted}")
            if row["debug_view"] != (SC_INDIRECT if step in (0, 2) else 0):
                raise ValueError(f"unexpected debug view at submission {submitted}")
            if step == 4:
                generation += 1
            if row["pool_generation"] != generation:
                raise ValueError(f"unexpected pool generation at submission {submitted}")
            if cycle:
                samples.append(row)
        elif event == "completed":
            if not completed < row["completed_ticket"] <= submitted:
                raise ValueError("completion did not advance or exceeded submitted work")
            completed = row["completed_ticket"]
        elif event == "cycle_drained":
            cycle = len(rounds) + 1
            native._check_counts(row, ("cycle", "step"), "cycle drain")
            if (row["cycle"] != cycle or row["step"] != STEPS - 1 or len(samples) != STEPS or
                    row["frame"] != submitted or completed != submitted):
                raise ValueError(f"missing or incomplete cycle {cycle} drain")
            check_policy(row, backend, True, True)
            for owner in native.OWNERS:
                if row[owner]["retiring_handles"] or row[owner]["retiring_bytes"]:
                    raise ValueError(f"cycle {cycle}: {owner} still retiring")
            rounds.append({
                "cycle": cycle, "completed_ticket": completed, "pool_generation": generation,
                "drained": {owner: row[owner] for owner in native.OWNERS},
                "observed_max": {owner: {field: max(s[owner][field] for s in samples)
                                         for field in native.COUNTERS} for owner in native.OWNERS},
                "switches_with_pending_work": [s["step"] for s in samples[:8]
                                               if s["ticket"] - 1 > s["completed_ticket"]],
            })
            samples = []
        elif index != len(rows) - 1 or any(row[o][k] for o in native.OWNERS for k in native.COUNTERS[:4]):
            raise ValueError("unexpected final drain or residual resources")
        if row["ticket"] != submitted or row["completed_ticket"] != completed:
            raise ValueError(f"inconsistent submission or completion ticket at {event}")
    if len(rounds) != cycles or completed != submitted or submitted != WARMUP + cycles * STEPS:
        raise ValueError("incomplete stress sequence")
    return {"cycles": rounds, "last_ticket": submitted, "completed_ticket": completed,
            "sc_fallback": backend == "metal", "page_payload_readback": "unmeasured"}


def read_ppm(path: Path, extent: str) -> bytes:
    width, height = map(int, extent.split("x"))
    header = f"P6\n{width} {height}\n255\n".encode("ascii")
    with path.open("rb") as source:
        if source.read(len(header)) != header:
            raise ValueError(f"{path}: unexpected P6 header or image extent")
        pixels = source.read(width * height * 3 + 1)
    if len(pixels) != width * height * 3 or pixels == pixels[:3] * (width * height):
        raise ValueError(f"{path}: incomplete, oversized or uniform image")
    return pixels


def rgb_error(reference: bytes, candidate: bytes) -> dict:
    if not reference or len(reference) != len(candidate) or len(reference) % 3:
        raise ValueError("incompatible RGB8 payloads")
    different = peak = absolute = squared = 0
    if reference != candidate:
        for offset in range(0, len(reference), 3):
            a, b = reference[offset:offset + 3], candidate[offset:offset + 3]
            if a == b:
                continue
            different += 1
            for x, y in zip(a, b):
                delta = abs(x - y)
                peak = max(peak, delta)
                absolute += delta
                squared += delta * delta
    return {"different_pixels": different, "max_abs": peak, "mae": absolute / len(reference),
            "rmse": math.sqrt(squared / len(reference))}


def settings_for(args: argparse.Namespace, name: str, folder: Path) -> dict:
    sc, nanite = native.CASES[name]
    settings = dict(native.V5_VULKAN if args.backend == "vulkan" else native.V5_METAL)
    settings.update(PRIMAL_P1_TRACE=str(folder / "p1.jsonl"), PRIMAL_P1_SC=str(int(sc)),
                    PRIMAL_P1_NANITE=str(int(nanite)), PRIMAL_TEST_MODEL="Sponza.model",
                    PRIMAL_TEST_ASSET_DIR=str(args.asset_dir), PRIMAL_SHADER_ROOT=str(args.shader_root),
                    PRIMAL_TEST_LIGHT_FILE=str(native.V5_SUN), PRIMAL_SDF_CACHE_PATH=str(args.out / "v5-sdf.cache"),
                    SPONZA_MAX_FRAMES=str(args.frames), SPGI_CAM_LOCK="1", PRIMAL_FIXED_DT="0.016")
    if args.backend == "vulkan":
        settings["RHI_TEST_PLATFORM"] = "vulkan"
    if args.images:
        settings.pop("SPONZA_TIMING_ONLY", None)
        # Vulkan checks frameCount_ before increment, Metal checks it after increment.
        settings.update(SPONZA_CAPTURE=str(folder / "frame.ppm"),
                        SPONZA_CAPTURE_FRAME=str(args.frames - int(args.backend == "vulkan")))
    else:
        settings["PRIMAL_P1_CYCLES"] = str(args.cycles)
    return settings


def collect(args: argparse.Namespace, name: str) -> dict:
    folder = args.out / name
    folder.mkdir()
    trace, log, image = folder / "p1.jsonl", folder / "render.log", folder / "frame.ppm"
    settings = settings_for(args, name, folder)
    env = {key: val for key, val in os.environ.items()
           if not key.startswith(("LUMEN_COMPARE_", "PRIMAL_", "DDGI_", "SPGI_", "SPONZA_", "GI_", "SC_",
                                  "RHI_TEST_", "FROXEL", "SSR", "MODULAR_CAPTURE_", "SDF_", "OFFLINE_SDF_"))}
    run = {"case": name, "command": [str(args.binary)], "cwd": str(args.shader_root), "environment": settings,
           "log": str(log), "trace": str(trace), "returncode": None, "status": "failed"}
    try:
        with log.open("w", encoding="utf-8") as stream:
            process = subprocess.run(run["command"], env=env | settings, cwd=args.shader_root,
                                     stdout=stream, stderr=subprocess.STDOUT, timeout=args.timeout)
        run["returncode"] = process.returncode
        if process.returncode:
            raise ValueError(f"host exited with code {process.returncode}")
        output = log.read_text(encoding="utf-8", errors="replace")
        failure = FAILURE.search(output)
        if failure:
            raise ValueError(f"render log contains {failure[0]}")
        scene = run["scene"] = native.scene_observation(output, args.backend)
        if not scene["adapter"]:
            raise ValueError("missing adapter identity")
        scene["v5"] = native.v5_observation(output, args.backend, settings)
        if args.images:
            run.update(native.read_trace(trace, name, args.frames))
            for row in checked_snapshots(trace):
                if row["event"] == "cycle_drained":
                    raise ValueError("unexpected switching during image capture")
                if row["event"] == "submitted":
                    check_policy(row, args.backend, *native.CASES[name])
                    if row.get("cycle") != 0 or row.get("debug_view") != 0:
                        raise ValueError("unexpected debug view or cycle during image capture")
            extent = scene["v5"]["render_extent"]
            capture_frame = settings["SPONZA_CAPTURE_FRAME"]
            marker = (f"[DEBUG] Frame {capture_frame} captured to {image} ({extent})"
                      if args.backend == "vulkan" else f"saved {image}")
            if marker not in output:
                raise ValueError("missing host readback confirmation")
            read_ppm(image, extent)
            run["image"] = {"path": str(image), "extent": extent, "sha256": native.digest(image),
                            "submitted_frame": args.frames, "format": "P6 RGB8"}
        else:
            run.update(read_stress_trace(trace, args.backend, args.cycles))
        if run["sc_fallback"]:
            if "[P1] sc_on_demand requested=1 effective=0 atlas_ledger_live=6 " not in output:
                raise ValueError("missing explicit SC fallback evidence")
            run["status"] = "fallback_observed"
        else:
            run["status"] = "observed"
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        run["reason"] = str(exc)
    for file in (log, trace):
        if file.is_file():
            run[file.name + "_sha256"] = native.digest(file)
    native.write_json(folder / "run.json", run)
    return run


def compare_images(runs: dict) -> dict:
    baseline = runs["A"]
    extent = baseline["image"]["extent"]
    reference = read_ppm(Path(baseline["image"]["path"]), extent)
    errors = {}
    for name, run in runs.items():
        if run["scene"] != baseline["scene"]:
            raise ValueError(f"scene or adapter mismatch between A and {name}")
        if name != "A":
            errors[name] = rgb_error(reference, read_ppm(Path(run["image"]["path"]), extent))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--backend", choices=("metal", "vulkan"), required=True)
    parser.add_argument("--asset-dir", type=Path, default=os.environ.get("PRIMAL_TEST_ASSET_DIR", native.ROOT / "EngineTest/assets"))
    parser.add_argument("--shader-root", type=Path, default=os.environ.get("PRIMAL_SHADER_ROOT", native.ROOT))
    parser.add_argument("--out", type=Path, required=True, help="New or empty evidence directory")
    parser.add_argument("--timeout", type=int, default=600, help="Per-host timeout in seconds")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--cycles", type=int, default=20, help="1–20 same-process round trips (default 20)")
    mode.add_argument("--images", action="store_true", help="Four new processes with a readback after 120 warmup frames")
    args = parser.parse_args(argv)
    if not 1 <= args.cycles <= 20 or args.timeout <= 0:
        parser.error("--cycles must be 1–20 and --timeout must be positive")
    args.frames = IMAGE_WARMUP + 1 if args.images else WARMUP + STEPS * args.cycles
    for key in ("out", "binary", "asset_dir", "shader_root"):
        setattr(args, key, getattr(args, key).resolve())
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        parser.error("--out must be new or empty")
    args.out.mkdir(parents=True, exist_ok=True)
    report = {
        "phase": "P1", "profile": f"v5_static_{args.backend}", "backend": args.backend,
        "scope": "native_sponza_rgb8" if args.images else "native_sponza_switch_stress",
        "frames": args.frames, "warmup": IMAGE_WARMUP if args.images else WARMUP,
        "cycles": None if args.images else args.cycles, "p1_signed_off": False, "performance": "unmeasured",
        "quality": "final_rgb8_only" if args.images else "unmeasured", "physical_release": "unmeasured",
        "rerun_command": shlex.join([sys.executable, str(Path(__file__).resolve()), "--binary", str(args.binary),
            "--backend", args.backend, "--asset-dir", str(args.asset_dir), "--shader-root", str(args.shader_root),
            "--timeout", str(args.timeout), "--out", str(args.out) + "-rerun"] +
            (["--images"] if args.images else ["--cycles", str(args.cycles)])),
        "runs": {}, "status": "failed",
    }
    cache = args.out / "v5-sdf.cache"
    try:
        report["sha"] = native.git("rev-parse", "HEAD")
        report["worktree_dirty"] = bool(native.git("status", "--porcelain", "--untracked-files=normal"))
        report["binary_sha256"] = native.digest(args.binary)
        report["model_sha256"] = native.digest(args.asset_dir / "Sponza.model")
        native.prepare_v5_assets(args.asset_dir, cache, report)
        shaders = native.shader_inputs(args.shader_root, args.backend)
        if not shaders:
            raise ValueError("no shader inputs found at the selected shader root")
        shader_file = args.out / "shader-inputs.json"
        native.write_json(shader_file, shaders)
        report["shader_inputs_sha256"] = native.digest(shader_file)
        for name in (native.CASES if args.images else ["both"]):
            run = report["runs"][name] = collect(args, name)
            print(f"{name} {run['status']} {run.get('reason', '')}".rstrip(), flush=True)
            native.write_json(args.out / "report.json", report)
            if native.digest(cache) != report["sdf_sha256"]:
                raise ValueError("host modified the V5 SDF cache")
        states = {run["status"] for run in report["runs"].values()}
        if states <= {"observed", "fallback_observed"}:
            if args.images:
                errors = report["candidate_vs_A_rgb8"] = compare_images(report["runs"])
                if any(e["different_pixels"] for e in errors.values()):
                    report["status"] = "differences_observed"
                    raise ValueError("final RGB8 differs from A, no numerical tolerance assumed")
            report["status"] = "fallback_observed" if "fallback_observed" in states else "observed"
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        report["reason"] = str(exc)
        print(str(exc), file=sys.stderr)
    if cache.is_file() and native.digest(cache) == report["sdf_sha256"]:
        cache.unlink()
    native.write_json(args.out / "report.json", report)
    return 0 if report["status"] in ("observed", "fallback_observed") else 1


if __name__ == "__main__":
    sys.exit(main())
