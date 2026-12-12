#!/usr/bin/env python3
"""Discard one recorded Vulkan SC frame before Submit. Intentional host exit, no GPU drain claim."""

from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

if __package__:
    from . import run_p1_stress as stress
else:
    import run_p1_stress as stress

native = stress.native
WARMUP = stress.RECOVERY_WARMUP


def verify_trace(trace: Path) -> dict:
    # The normal success reader requires a full drain. This run deliberately
    # ends with six created handles and no LastUseSubmit for the failed frame.
    rows = [json.loads(line) for line in trace.read_text(encoding="utf-8").splitlines()]
    if not rows or rows[0].get("event") != "initialized" or rows[-1].get("event") != "submit_failed":
        raise ValueError("missing initialization or terminal failed-submit snapshot")
    submitted = completed = 0
    handles, backings = set(), set()
    for i, row in enumerate(rows):
        where = f"trace row {i + 1}"
        native._check_counts(row, ("ticket", "frame"), where)
        if row.get("phase") != "P1":
            raise ValueError(f"{where}: wrong phase")
        event = row.get("event")
        if event == "resource":
            native._check_counts(row, ("kind", "id", "rhi_backing", "bytes", "generation", "slot"), where)
            if (submitted != WARMUP or row["frame"] != WARMUP or row.get("owner") != "sc" or
                    row.get("queue") != "graphics" or row["slot"] >= 3 or
                    row["kind"] != 0 or row["ticket"] or row["generation"] != 1 or
                    row["bytes"] != stress.SC_BYTES // 6 or not row["id"] or row["id"] in handles or
                    not 0 < row["rhi_backing"] < (1 << 64) - 1 or row["rhi_backing"] in backings):
                raise ValueError(f"{where}: expected a unique allocation without a last-use ticket")
            handles.add(row["id"])
            backings.add(row["rhi_backing"])
            continue
        native._check_counts(row, ("completed_ticket", "debug_view", "cycle", "step"), where)
        if event == "submitted" and submitted < WARMUP:
            counts = row["indirect_dispatches"]
            native._check_counts(counts, stress.DISPATCH_COUNTS, where)
            if any(counts[key] for key in stress.DISPATCH_COUNTS):
                raise ValueError(f"{where}: unexpected dispatch before activation")
            submitted += 1
        elif event == "completed" and completed < row["completed_ticket"] <= submitted:
            completed = row["completed_ticket"]
        elif event == "submit_failed" and i == len(rows) - 1 and submitted == WARMUP:
            if row.get("can_record") is not False or len(handles) != 6:
                raise ValueError("discard did not invalidate the active SC recording")
        elif event != "initialized" or i:
            raise ValueError(f"{where}: unexpected lifecycle event {event}")
        frame = submitted + int(event in ("completed", "submit_failed"))
        activation = frame == WARMUP + 1
        if ((row["frame"], row["ticket"], row["completed_ticket"]) != (frame, submitted, completed) or
                (row["cycle"], row["step"], row["debug_view"]) !=
                (int(activation), 0, stress.SC_INDIRECT if activation else 0)):
            raise ValueError(f"{where}: unexpected ticket, completion or diagnostic view")
        for owner in native.OWNERS:
            stats = row[owner]
            native._check_counts(stats, native.COUNTERS, where)
            if (stats["retiring_handles"] or stats["retiring_bytes"] or stats["create_failures"] or
                    stats["peak_in_flight_bytes"] < stats["live_bytes"]):
                raise ValueError(f"{where}: inconsistent {owner} before discard")
        stress.check_policy(row, "vulkan", True, True, indirect=activation)
    return dict(submitted=submitted, completed=completed, unsubmitted_atlas_handles=len(handles))


def verify_log(output: str, mode: str, code: int) -> dict:
    before = 0 if mode == "first" else WARMUP
    failure = stress.FAILURE.search(output)
    if code != 7 or failure:
        raise ValueError(f"exit {code}, unexpected failure {failure[0] if failure else 'none'}")
    # Keep the total order of Present, timing, discard and rejection. Two
    # separate lists would accept a timing record emitted after the discard.
    rejection = "Discarded Vulkan Surface Cache recording requires pipeline recreation"
    markers = re.findall(r"\[P1Discard\] [^\r\n]+|\[FRAME_TIMING\] frame=\d+\b|" + re.escape(rejection), output)
    expected = []
    for frame in range(before):
        expected.extend((f"[P1Discard] present frame={frame}", f"[FRAME_TIMING] frame={frame}"))
    expected.extend((f"[P1Discard] before_submit frame={before} ticket={before} generation_clear={int(mode == 'activation')}",
                     rejection))
    if mode == "first":
        expected.append("[P1Discard] rejected ticket=0 can_record=0")
    if (markers != expected or output.count("[FRAME_TIMING]") != before or
            output.count("[P1Discard]") != before + 1 + int(mode == "first")):
        raise ValueError("missing discard, attempted additional Present, or incorrect recording state")
    return dict(discard_frame=before, prior_presents=before, can_record=False,
                validation_warnings=stress.validation_evidence(output))


def settings_for(args, mode: str) -> dict:
    settings = stress.settings_for(args, "A" if mode == "first" else "both", args.out / mode)
    settings["PRIMAL_P1_TEST_DISCARD"] = mode
    if mode == "first":
        del settings["PRIMAL_P1_TRACE"], settings["PRIMAL_P1_INDIRECT_RECOVERY"]
    return settings


def collect(args, mode: str) -> dict:
    folder = args.out / mode
    folder.mkdir()
    log, trace = folder / "render.log", folder / "p1.jsonl"
    settings = settings_for(args, mode)
    env = {k: v for k, v in os.environ.items() if not k.startswith((
        "LUMEN_COMPARE_", "PRIMAL_", "DDGI_", "SPGI_", "SPONZA_", "GI_", "SC_", "RHI_TEST_",
        "FROXEL", "SSR", "MODULAR_CAPTURE_", "SDF_", "OFFLINE_SDF_"))}
    run = dict(command=[str(args.binary)], cwd=str(args.shader_root), environment=settings, status="failed")
    try:
        with log.open("w", encoding="utf-8") as stream:
            process = subprocess.run(run["command"], cwd=args.shader_root, env=env | settings,
                                     stdout=stream, stderr=subprocess.STDOUT, timeout=args.timeout)
        run["returncode"] = process.returncode
        output = log.read_text(encoding="utf-8", errors="replace")
        run.update(verify_log(output, mode, process.returncode))
        scene = run["scene"] = native.scene_observation(output, "vulkan")
        if not scene["adapter"]:
            raise ValueError("missing Vulkan device")
        scene["v5"] = native.v5_observation(output, "vulkan", settings)
        if mode == "activation":
            run.update(verify_trace(trace))
        elif trace.exists():
            raise ValueError("unexpected trace on the normal host path")
        run["status"] = "observed"
    except (OSError, ValueError, KeyError, TypeError, AttributeError, subprocess.TimeoutExpired) as exc:
        run["reason"] = str(exc)
    for file in (log, trace):
        if file.is_file():
            run[file.name + "_sha256"] = native.digest(file)
    native.write_json(folder / "run.json", run)
    return run


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("binary", "asset-dir", "shader-root", "out"):
        parser.add_argument("--" + name, required=True, type=lambda s: Path(s).resolve())
    parser.add_argument("--timeout", type=int, default=300)
    parser.set_defaults(images=False, indirect_recovery=True, frames=stress.RECOVERY_FRAMES, backend="vulkan")
    args = parser.parse_args(argv)
    args.out.mkdir(parents=True, exist_ok=False)
    cache = args.out / "v5-sdf.cache"
    report = dict(phase="P1", backend="vulkan", scope="before_submit_discard", status="failed",
                  p1_signed_off=False, gpu_drain="unmeasured", runs={})
    try:
        report.update(native.source_status(), binary_sha256=native.digest(args.binary),
                      model_sha256=native.digest(args.asset_dir / "Sponza.model"))
        shaders = native.shader_inputs(args.shader_root, "vulkan")
        if not shaders:
            raise ValueError("missing shader inventory")
        native.write_json(args.out / "shader-inputs.json", shaders)
        report["shader_inputs_sha256"] = native.digest(args.out / "shader-inputs.json")
        native.prepare_v5_assets(args.asset_dir, cache, report)
        for mode in ("first", "activation"):
            run = report["runs"][mode] = collect(args, mode)
            print(mode, run["status"], run.get("reason", ""), flush=True)
            native.write_json(args.out / "report.json", report)
            if native.digest(cache) != report["sdf_sha256"]:
                raise ValueError("host modified its isolated SDF cache")
        if all(r["status"] == "observed" for r in report["runs"].values()):
            report["status"] = "observed"
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        report["reason"] = str(exc)
        print(str(exc), file=sys.stderr)
    if cache.is_file() and native.digest(cache) == report.get("sdf_sha256"):
        cache.unlink()
    native.write_json(args.out / "report.json", report)
    return 0 if report["status"] == "observed" else 1


if __name__ == "__main__":
    sys.exit(main())
