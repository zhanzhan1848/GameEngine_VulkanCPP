"""Offline consistency checks for Vulkan legacy history and pre-submit discard captures.

Read only files in the supplied capture. Recorded absolute paths describe the original
invocation and may belong to a different checkout. The PC audit binds binary and shader
fingerprints to the other runs on the same build.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path, PurePosixPath
import re

from Tools.RenderBaseline import (p1_discard as discard, p1_legacy_history as legacy,
                                  run_p1_native as native, run_p1_stress as stress,
                                  run_p1_windows_sponza as win)
from Tools.RenderBaseline.webgpu_receipt import load_p1_browser_json

MODEL = "b0c1f2d5e583508aab922c6e4c2c38cf2a564f952709f45827ac10d4c4757390"
SDF = "0f00339ae8fc472a0f5b003bc060ab1f7a1b64e2c7d5b5e3d6b93146214ec581"
PREFIX = "Engine/Graphics/Vulkan/shaders/"
HISTORY_SHADERS = (
    "Debug/PassDebugView.vert.spv", "Debug/PassDebugView.frag.spv", "Lumen/SurfaceCacheLightEval.comp.spv",
    "Lumen/SurfaceCacheIndirectTrace.comp.spv", "Lumen/SurfaceCacheIndirectResolve.comp.spv",
    "Lumen/SurfaceCacheIndirectReconstruct.comp.spv",
)


def _object(text):
    obj = load_p1_browser_json(text)
    if not isinstance(obj, dict):
        raise ValueError("expected a JSON object")
    json.dumps(obj, allow_nan=False)
    return obj


def _match(value, expected, label):
    # JSON types matter: e.g. False must not stand in for a zero exit code.
    if json.dumps(value, sort_keys=True) != json.dumps(expected, sort_keys=True):
        raise ValueError(f"{label} mismatch")


def _metadata(folder, sha, history):
    if not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("expected full Git SHA")
    report = _object((folder / "report.json").read_text(encoding="utf-8"))
    required = dict(phase="P1", backend="vulkan", status="observed", sha=sha,
                    p1_signed_off=False, worktree_dirty=False, worktree_status=[],
                    tracked_changes=[], untracked_sources=[], model_sha256=MODEL,
                    sdf_sha256=SDF, lights_sha256=win.SUN_SHA)
    if history:
        required.update(scope="legacy SC dispatch gates and debug source selection",
                        views=list(legacy.VIEWS), frames=legacy.FRAMES, shader_sampling_verified=False,
                        quality="unmeasured", performance="unmeasured")
    else:
        required.update(scope="before_submit_discard", gpu_drain="unmeasured")
    for key, value in required.items():
        _match(report.get(key), value, key)
    if not re.fullmatch("[0-9a-f]{64}", report["binary_sha256"]):
        raise ValueError("invalid Vulkan binary hash")
    manifest = folder / "shader-inputs.json"
    _match(native.digest(manifest), report["shader_inputs_sha256"], manifest.name)
    shaders = _object(manifest.read_text(encoding="utf-8"))
    for name, digest in shaders.items():
        if (not name.startswith(PREFIX) or not name.endswith(".spv") or PurePosixPath(name).as_posix() != name or
                ".." in PurePosixPath(name).parts or not re.fullmatch("[0-9a-f]{64}", digest)):
            raise ValueError("invalid SPIR-V inventory")
    for name in HISTORY_SHADERS if history else win.REQUIRED_SHADERS:
        if PREFIX + name not in shaders:
            raise ValueError(f"missing {name}")
    return report


def _observe(folder, name, run, args, command, lights, adapter, history):
    _match(_object((folder / "run.json").read_text(encoding="utf-8")), run, f"{name} run.json")
    env = (legacy.settings_for(args, name, args.out / "sponza-sdf.cache")
           if history else discard.settings_for(args, name))
    env["PRIMAL_TEST_LIGHT_FILE"] = lights
    _match(run["environment"], env, f"{name} settings")
    log, trace = folder / "render.log", folder / "p1.jsonl"
    expected = dict(command=command, cwd=str(args.shader_root), environment=env, status="observed",
                    returncode=0 if history else 7)
    for path in (log, trace) if name != "first" else (log,):
        field = path.name + "_sha256"
        expected[field] = native.digest(path)
        _match(expected[field], run[field], f"{name} {path.name} SHA-256")
    if name == "first":
        if trace.exists():
            raise ValueError("unexpected ledger on normal first-frame path")
    else:
        # Reject ambiguous duplicate keys before passing records to the existing
        # lifecycle readers, which use json.loads on each line.
        with trace.open(encoding="utf-8") as stream:
            for line in stream:
                _object(line)
    output = log.read_text(encoding="utf-8", errors="replace")
    scene = native.scene_observation(output, "vulkan")
    _match(scene, dict(meshes=393, proxies=393, adapter=adapter), f"{name} scene")
    if (stress.FAILURE.search(output) or output.count("[VulkanDevice] Picked physical device:") != 1 or
            output.count("[WorldLightFixture] loaded lights=") != 1 or
            output.count("[OfflineSDFMerger] Loaded cache:") != 1 or
            f"[OfflineSDFMerger] Loaded cache: {env['PRIMAL_SDF_CACHE_PATH']}" not in output or
            f"[WorldLightFixture] loaded lights=1 file={lights}" not in output):
        raise ValueError(f"{name}: invalid device, SDF, sun or render failure")
    frames = legacy.FRAMES if history else (1 if name == "first" else discard.WARMUP + 1)
    _match(re.findall(r"\[FIXED_DT\] frame (\d+) dt=(\S+)", output),
           [(str(i), env["PRIMAL_FIXED_DT"]) for i in range(frames)], f"{name} frame clock")
    view = name if history else ("off" if name == "first" else "sc_indirect")
    _match(re.findall(r"\[Pipeline\] PassDebugView → (\S+)", output),
           [] if view == "off" else [view], f"{name} debug view")
    if history:
        if (f"SPONZA_MAX_FRAMES={frames} reached — clean exit at frame {frames}" not in output or
                "[P1Discard]" in output):
            raise ValueError(f"{name}: missing clean history exit")
        expected.update(view=name, trace=env["PRIMAL_P1_TRACE"], log=str(args.out / name / log.name),
                        validation_warnings=stress.validation_evidence(output))
        expected.update(legacy.read_trace(trace, name))
        summary = {key: expected[key] for key in ("last_ticket", "completed_ticket", "sc_generation", "dispatches")}
    else:
        scene["v5"] = native.v5_observation(output, "vulkan", env)
        expected.update(discard.verify_log(output, name, run["returncode"]))
        summary = {key: expected[key] for key in ("discard_frame", "prior_presents", "can_record")}
        if name == "activation":
            ledger = discard.verify_trace(trace)
            expected.update(ledger)
            summary.update(ledger)
    _match(run, dict(expected, scene=scene), f"{name} replay")
    return summary


def _verify(folder, sha, adapter, history):
    report = _metadata(folder, sha, history)
    runs = report["runs"]
    names = list(legacy.VIEWS) if history else ["first", "activation"]
    _match(sorted(runs), sorted(names), "run matrix")
    first = runs[names[0]]
    env, command = first["environment"], first["command"]
    lights = env["PRIMAL_TEST_LIGHT_FILE"]
    args = argparse.Namespace(asset_dir=PurePosixPath(report["sdf_source"]).parent,
                              shader_root=PurePosixPath(first["cwd"]),
                              out=PurePosixPath(env["PRIMAL_SDF_CACHE_PATH"]).parent, backend="vulkan",
                              frames=stress.RECOVERY_FRAMES, images=False, indirect_recovery=True)
    if (not adapter or not isinstance(command, list) or len(command) != 1 or
            PurePosixPath(command[0]).name != "TestVulkanSponzaRenderGraph" or
            not lights.endswith("/" + native.V5_SUN.relative_to(native.ROOT).as_posix()) or
            not all(PurePosixPath(p).is_absolute() for p in (args.out, args.asset_dir, args.shader_root, command[0], lights)) or
            report["sdf_source"] != str(args.asset_dir / "Sponza_global_sdf.v3.cache")):
        raise ValueError("invalid invocation or fixture paths")
    summaries = {name: _observe(folder / name, name, runs[name], args, command, lights, adapter, history)
                 for name in names}
    return dict(path=str(folder), report_sha256=native.digest(folder / "report.json"), sha=sha,
                binary_sha256=report["binary_sha256"], shader_inputs_sha256=report["shader_inputs_sha256"],
                status="observed", runs=summaries)


def verify_history(folder: Path, sha: str, adapter: str) -> dict:
    """Replay all four legacy debug views. No shader sample or image quality claim."""
    return _verify(folder, sha, adapter, history=True)


def verify_discard(folder: Path, sha: str, adapter: str) -> dict:
    """Verify both expected exit-7 paths, without treating a rejection as a drain."""
    return _verify(folder, sha, adapter, history=False)
