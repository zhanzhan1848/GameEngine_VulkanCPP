#!/usr/bin/env python3
"""Collect/replay the desktop native wait and missing-shadow-data fault fixtures."""
from __future__ import annotations

import argparse
import os
from pathlib import Path
import re
import subprocess
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Tools.RenderBaseline import p1_history_replay as history, run_p1_stress as stress

native = stress.native
SIGNED_MODEL = "4d8ec3c64b7975310e2b3926a78ce0b189eee1e7f2fe8ade19a570117c5d3dbc"
BINARY = {"vulkan": "TestVulkanStandardPipelineSmoke", "metal": "TestModularPipeline"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def settings(api, root, assets, folder):
    options = dict(RHI_TEST_PLATFORM=api, PRIMAL_SHADER_ROOT=str(root), PRIMAL_TEST_ASSET_DIR=str(assets))
    if api == "metal":
        options.update(PRIMAL_P1_TEST_METAL_SHADOW_UPLOAD="1", PRIMAL_P1_TRACE=str(folder / "p1.jsonl"),
                       SPONZA_MAX_FRAMES="122", PRIMAL_METAL_VALIDATE="1", MTL_DEBUG_LAYER="1",
                       SPGI_CAM_LOCK="1", PRIMAL_SDF_CACHE_PATH=str(folder / "sdf.cache"))
    return options


def observe(api, text, adapter, trace):
    require(not stress.FAILURE.search(text) and not re.search(
        r"Double-free|assertion failed|segmentation fault|validation disabled|fault address", text, re.I),
        "native validation or lifetime failure")
    if api == "vulkan":
        warnings = stress.validation_evidence(text)
        require(re.findall(r"^\[VulkanDevice\] Picked physical device: (.+)$", text, re.M) == [adapter]
                and "[Part26] Loaded 393 meshes" in text, "Vulkan adapter or fixture")
        tags = ("Offscreen graphics submission or wait failed", "[P1WaitRecovery]",
                "[SnapshotRebind]", "[P1SnapshotRetry]")
        markers = [line for line in text.splitlines() if any(tag in line for tag in tags)]
        rebind = "[SnapshotRebind] instances=393 clusterRefs=2278 staging=ok gpuBuffer=ok clusterStaging=ok"
        require(len(markers) == 7 and markers[0] == markers[4] == rebind and markers[1] == tags[0] and
                markers[2] == "[P1SnapshotRetry] deferred=1 instances=393 clusters=2278 epoch=1",
                "missing or reordered wait failure, preserved snapshot or full retry")
        draws = []
        for i, marker in enumerate((markers[3], markers[5]), 1):
            m = re.fullmatch(rf"\[P1WaitRecovery\] submitted={i} completed={i} wait_injected={2-i} "
                             r"draws=([1-9]\d*) can_record=1 released=1", marker)
            require(m, "unconfirmed wait, release or next submission")
            draws.append(int(m[1]))
        m = re.fullmatch(r"\[P1WaitRecovery\] frame=2 lit_rgb_pixels=(\d+)", markers[6])
        require(m and 0 < int(m[1]) <= 1280 * 720, "no valid second-frame readback")
        return dict(draws=draws, lit_rgb_pixels=int(m[1]), validation_warnings=len(warnings))

    require(api == "metal" and "Metal API Validation Enabled" in text and
            native.scene_observation(text, api) == dict(meshes=393, proxies=393, adapter=adapter),
            "Metal validation, adapter or fixture")
    markers = [line for line in text.splitlines() if "[P1MetalShadow]" in line or
               "shadow constants unavailable" in line or "clean exit at frame" in line]
    require(len(markers) == 5 and markers[1] == "[SurfaceCache] shadow constants unavailable"
            and markers[-1] == "[MetalSponza] clean exit at frame 122", "unexpected Metal failure sequence")
    masks = []
    for frame, idx, allowed in ((119, 0, (7,)), (120, 2, (0,)), (121, 3, (2,))):
        m = re.fullmatch(rf"\[P1MetalShadow\] frame={frame} ticket={frame+1} slots=3 bytes=100663296 "
                         r"positive_mask=(\d+) copy_completed=1", markers[idx])
        require(m and int(m[1]) in allowed, "shadow atlas content or stale ring slot")
        masks.append(int(m[1]))
    submitted = 0
    last = None
    for row in stress.checked_snapshots(trace):
        if row["event"] == "submitted":
            submitted += 1
            stress.check_policy(row, api, False, False)
            require(row["ticket"] == row["frame"] == submitted and row["debug_view"] == 0,
                    "unexpected Metal submission")
        require(row["event"] in ("initialized", "submitted", "completed", "drained") and last != "drained",
                "unexpected Metal event")
        last = row["event"]
        if last == "drained":
            require(submitted == row["ticket"] == row["completed_ticket"] == 122, "incomplete Metal drain")
    require(last == "drained", "missing Metal drain")
    return dict(positive_masks=masks, submitted=submitted)


def verify(root, report, api, adapter):
    env = report["environment"]
    require(report["phase"] == "P1" and report["scope"] == "native_fault_recovery" and
            report["backend"] == api and report["adapter"] == adapter and report["returncode"] == 0 and
            report["p1_signed_off"] is False, "native fault report identity")
    expected = settings(api, Path(report["cwd"]), Path(env["PRIMAL_TEST_ASSET_DIR"]), Path(report["output"]))
    require(expected == env and Path(report["command"][0]).name == BINARY[api] and
            report["command"][1:] == (["--p1-wait-recovery"] if api == "vulkan" else []), "wrong probe")
    log, trace = root / "render.log", root / "p1.jsonl"
    require(native.digest(log) == report["log_sha256"], "native fault log mismatch")
    if api == "metal":
        require(report["model_sha256"] == history.MODEL and report["sdf_sha256"] == history.SDF and
                native.digest(trace) == report["trace_sha256"], "Metal inputs or trace")
    else:
        require(report["model_sha256"] == SIGNED_MODEL, "signed v3 model")
    return observe(api, log.read_text(encoding="utf-8", errors="replace"), adapter, trace)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=BINARY, required=True)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--asset-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--adapter", required=True)
    args = parser.parse_args()
    api, exe, assets, out = args.backend, args.binary.resolve(), args.asset_dir.resolve(), args.out.resolve()
    require(exe.name == BINARY[api], "wrong executable")
    out.mkdir(parents=True, exist_ok=False)
    root, log, cache = native.ROOT, out / "render.log", out / "sdf.cache"
    cmd = [str(exe)] + (["--p1-wait-recovery"] if api == "vulkan" else [])
    options = settings(api, root, assets, out)
    model = assets / ("Sponza.model" if api == "metal" else "Sponza_pipeline_signed_v3.model")
    report = dict(native.source_status(), phase="P1", scope="native_fault_recovery", backend=api,
                  adapter=args.adapter, p1_signed_off=False, status="failed", environment=options,
                  output=str(out), cwd=str(root), command=cmd, returncode=None)
    try:
        require(not report["worktree_dirty"], "dirty checkout")
        report.update(binary_sha256=native.digest(exe), model_sha256=native.digest(model))
        inventory = native.shader_inputs(root, api)
        require(inventory, "missing shader inventory")
        native.write_json(out / "shader-inputs.json", inventory)
        report.update(shader_inputs_sha256=native.digest(out / "shader-inputs.json"))
        if api == "metal":
            native.prepare_v5_assets(assets, cache, report)
            # Only the SDF and model are used here. No V5 sun file is bound.
            report.pop("lights_sha256")
        env = {k: v for k, v in os.environ.items() if not k.startswith((
            "PRIMAL_", "TAA_", "SPONZA_", "GI_", "DDGI_", "SC_", "SPGI_", "LUMEN_", "SSR_",
            "OFFLINE_SDF_", "RHI_TEST_", "MODULAR_CAPTURE_", "VK_", "MTL_"))}
        with log.open("xb") as stream:
            report["returncode"] = subprocess.run(cmd, cwd=root, env=env | options, timeout=310,
                                                  stdout=stream, stderr=subprocess.STDOUT).returncode
        report.update(log_sha256=native.digest(log))
        if api == "metal":
            require(native.digest(cache) == report["sdf_sha256"], "SDF was rebuilt")
            cache.unlink()
            report.update(trace_sha256=native.digest(out / "p1.jsonl"))
        require(native.digest(exe) == report["binary_sha256"] and native.digest(model) == report["model_sha256"]
                and inventory == native.shader_inputs(root, api) and
                all(report[k] == v for k, v in native.source_status().items()), "inputs changed")
        report.update(observation=verify(out, report, api, args.adapter), status="observed")
    except (KeyError, ValueError, OSError, subprocess.SubprocessError) as exc:
        report.update(reason=str(exc))
    finally:
        native.write_json(out / "report.json", report)
    print(report["status"], report.get("reason", report.get("observation")))
    return int(report["status"] != "observed")


if __name__ == "__main__":
    sys.exit(main())
