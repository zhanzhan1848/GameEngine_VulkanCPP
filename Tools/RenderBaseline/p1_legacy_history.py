#!/usr/bin/env python3
"""Observe Vulkan legacy SC history gates and debug source selection across GI warmup."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import shlex
import subprocess
import sys

if __package__:
    from . import run_p1_stress as stress
else:
    import run_p1_stress as stress

native = stress.native
VIEWS = {"off": 0, "sc_indirect": stress.SC_INDIRECT, "sc_tile": 22, "sc_tile_aux": 23}
FRAMES, WARMUP = 121, 90
COUNTS = stress.DISPATCH_COUNTS + ("light_history_reads", "light_history_suppressed")


def read_trace(path: Path, view: str) -> dict:
    """Gate on GI age, but index the submitted three-deep ring by absolute render frame."""
    report = native.read_trace(path, "A", FRAMES)
    resources, window = [], []
    submitted = gi = 0
    for row in stress.checked_snapshots(path, resources):
        if row["event"] == "cycle_drained":
            raise ValueError("unexpected switch cycle")
        if row["event"] != "submitted":
            continue
        submitted += 1
        where = f"legacy ticket {submitted}"
        stress.check_policy(row, "vulkan", False, False)
        native._check_counts(row, ("cycle", "step", "debug_view", "gi_frame", "gi_warmup"), where)
        if (row["ticket"] != submitted or row["frame"] != submitted or row["cycle"] or row["step"] or
                row.get("world_lights") is not False or row.get("has_clear_set") is not False or
                row["debug_view"] != VIEWS[view] or row["gi_warmup"] != WARMUP):
            raise ValueError(f"{where}: wrong clock, lighting path, view or warmup")
        if row["gi_frame"] > submitted - 1 or ((gi or row["gi_frame"]) and row["gi_frame"] != gi + 1):
            raise ValueError(f"{where}: discontinuous GI age")
        gi = row["gi_frame"]
        counts = row.get("indirect_dispatches")
        if not isinstance(counts, dict):
            raise ValueError(f"{where}: missing dispatch counts")
        native._check_counts(counts, COUNTS, where)
        # Resolve can carry N-1 after the first dispatch. LightEval runs
        # *before* resolve and reads the write slot last populated at N-3.
        n = max(0, gi - WARMUP + 1)
        expected = (n, n, n, min(n, 1), max(0, n - 1), max(0, n - 3), min(n, 3))
        if tuple(counts[k] for k in COUNTS) != expected:
            raise ValueError(f"{where}, GI {gi}: wrong history gates {counts}, expected {expected}")
        # Graph construction precedes execution. Refuse unseeded resources
        # there, even if this frame is expected to write them later.
        slot = -2
        if view == "sc_tile_aux":
            slot = 3 if n > 1 else -1
        elif view != "off":
            slot = (submitted - 1) % 3 if n > 3 else -1
        actual = row.get("debug_slot")
        if type(actual) is not int or (actual != slot and not (gi == 0 and actual == -2)):
            raise ValueError(f"{where}, GI {gi}: debug slot {actual}, expected {slot}")
        if 89 <= gi <= 96:
            window.append(dict(ticket=submitted, gi_frame=gi, debug_slot=actual, **counts))
    if [r["gi_frame"] for r in window] != list(range(89, 97)):
        raise ValueError("incomplete GI 89–96 observation window")
    # The host may resize before its first submission. A generation that
    # never reached the queue then has no last-use records.
    generations = {r["generation"] for r in resources if r["owner"] == "sc" and r["kind"] == 3}
    if len(generations) != 1:
        raise ValueError("resident SC generation changed between submissions")
    return dict(report, sc_generation=generations.pop(), history_window=window, dispatches=counts)


def settings_for(args, view, cache):
    trace = args.out / view / "p1.jsonl"
    return dict(PRIMAL_P1_TRACE=str(trace), PRIMAL_P1_LEGACY_HISTORY="1",
                PRIMAL_P1_SC="0", PRIMAL_P1_NANITE="0", PRIMAL_PASS_DEBUG=view,
                PRIMAL_WORLD_LIGHTS="0", PRIMAL_VK_WORLD_LIGHTS="0", RHI_TEST_PLATFORM="vulkan",
                PRIMAL_TEST_MODEL="Sponza.model", PRIMAL_TEST_ASSET_DIR=str(args.asset_dir),
                PRIMAL_SHADER_ROOT=str(args.shader_root), PRIMAL_TEST_LIGHT_FILE=str(native.V5_SUN),
                PRIMAL_SDF_CACHE_PATH=str(cache), SPONZA_MAX_FRAMES=str(FRAMES), SPONZA_TIMING_ONLY="1",
                SPONZA_REFERENCE="1", SPGI_CAM_LOCK="1", PRIMAL_FIXED_DT="0.016",
                PRIMAL_SC_RADIOSITY_STRIDE="4", PRIMAL_SC_RADIOSITY_TILE="8", PRIMAL_SC_TILE_RECON="1")


def collect(args, view, cache):
    folder = args.out / view
    folder.mkdir()
    trace, log = folder / "p1.jsonl", folder / "render.log"
    env = {k: v for k, v in os.environ.items() if not k.startswith((
        "LUMEN_COMPARE_", "PRIMAL_", "DDGI_", "SPGI_", "SPONZA_", "GI_", "SC_", "RHI_TEST_",
        "FROXEL", "SSR", "MODULAR_CAPTURE_", "SDF_", "OFFLINE_SDF_"))}
    settings = settings_for(args, view, cache)
    run = dict(view=view, environment=settings, command=[str(args.binary)], cwd=str(args.shader_root),
               trace=str(trace), log=str(log), status="failed")
    try:
        with log.open("w", encoding="utf-8") as stream:
            result = subprocess.run(run["command"], cwd=args.shader_root, env=env | settings,
                                    stdout=stream, stderr=subprocess.STDOUT, timeout=args.timeout)
        run["returncode"] = result.returncode
        if result.returncode:
            raise ValueError(f"host exited with code {result.returncode}")
        output = log.read_text(encoding="utf-8", errors="replace")
        failure = stress.FAILURE.search(output)
        if failure:
            raise ValueError(f"render log contains {failure[0]}")
        run["validation_warnings"] = stress.validation_evidence(output)
        run["scene"] = native.scene_observation(output, "vulkan")
        if (not run["scene"]["adapter"] or f"[OfflineSDFMerger] Loaded cache: {cache}" not in output or
                f"[WorldLightFixture] loaded lights=1 file={native.V5_SUN}" not in output):
            raise ValueError("missing adapter, Sponza SDF or sun evidence")
        run.update(read_trace(trace, view), status="observed")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        run["reason"] = str(exc)
    for file in (log, trace):
        if file.is_file():
            run[file.name + "_sha256"] = native.digest(file)
    native.write_json(folder / "run.json", run)
    return run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--asset-dir", type=Path, default=os.environ.get("PRIMAL_TEST_ASSET_DIR", native.ROOT / "EngineTest/assets"))
    parser.add_argument("--shader-root", type=Path, default=os.environ.get("PRIMAL_SHADER_ROOT", native.ROOT))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--view", choices=("all", *VIEWS), default="all")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args(argv)
    for key in ("binary", "asset_dir", "shader_root", "out"):
        setattr(args, key, getattr(args, key).resolve())
    if args.timeout <= 0 or (args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir()))):
        parser.error("--timeout must be positive and --out must be new or empty")
    args.out.mkdir(parents=True, exist_ok=True)
    cache = args.out / "sponza-sdf.cache"
    views = list(VIEWS) if args.view == "all" else [args.view]
    report = dict(phase="P1", backend="vulkan", scope="legacy SC dispatch gates and debug source selection",
                  frames=FRAMES, views=views, p1_signed_off=False, shader_sampling_verified=False,
                  quality="unmeasured", performance="unmeasured", status="failed", runs={},
                  rerun_command=shlex.join([sys.executable, str(Path(__file__).resolve()), "--binary", str(args.binary),
                      "--asset-dir", str(args.asset_dir), "--shader-root", str(args.shader_root), "--view", args.view,
                      "--timeout", str(args.timeout), "--out", str(args.out) + "-rerun"]))
    try:
        report.update(native.source_status(), binary_sha256=native.digest(args.binary),
                      model_sha256=native.digest(args.asset_dir / "Sponza.model"))
        shaders = native.shader_inputs(args.shader_root, "vulkan")
        if not shaders or (args.view != "off" and any(
                f"Engine/Graphics/Vulkan/shaders/Debug/PassDebugView.{stage}.spv" not in shaders
                for stage in ("vert", "frag"))):
            raise ValueError("missing Vulkan shader inventory or requested debug shaders")
        native.write_json(args.out / "shader-inputs.json", shaders)
        report["shader_inputs_sha256"] = native.digest(args.out / "shader-inputs.json")
        native.prepare_v5_assets(args.asset_dir, cache, report)
        for view in views:
            run = report["runs"][view] = collect(args, view, cache)
            print(view, run["status"], run.get("reason", ""), flush=True)
            native.write_json(args.out / "report.json", report)
            if native.digest(cache) != report["sdf_sha256"]:
                raise ValueError("host modified the isolated SDF cache")
        if all(run["status"] == "observed" for run in report["runs"].values()):
            report["status"] = "observed"
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        report["reason"] = str(exc)
        print(str(exc), file=sys.stderr)
    if cache.is_file() and native.digest(cache) == report.get("sdf_sha256"):
        cache.unlink()
    native.write_json(args.out / "report.json", report)
    return int(report["status"] != "observed")


if __name__ == "__main__":
    raise SystemExit(main())
