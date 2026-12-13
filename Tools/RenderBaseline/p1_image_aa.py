#!/usr/bin/env python3
"""Freeze six independent static Sponza A captures before a separate A/SC/Nanite/both run.

Supports two visual gate modes:
- ``perceptual`` (default for production mode): layered SSIM + 64x64 worst-tile SSIM +
  P99 error + RMSE + connected outlier-blob gate calibrated against A/A with physical
  sanity bounds. Immune to sub-perceptual GI/TAA single-pixel jitter while catching real
  P1 resource bugs (missing tiles, uninitialized patches, dark/corrupt frames).
- ``strict-aa`` (legacy / diagnostic ``--stable-order`` mode): raw RGB8 max-envelope gate.
"""
from __future__ import annotations

import argparse
import itertools
import json
import platform
from pathlib import Path
import re
import subprocess
import sys
import time

if __package__:
    from . import p1_visual_gate as visual_gate, run_p1_native as native, run_p1_stress as stress
else:
    import p1_visual_gate as visual_gate
    import run_p1_native as native
    import run_p1_stress as stress

FRAMES = stress.IMAGE_WARMUP + 1
CONTROLS = {f"control-{i}": "A" for i in range(1, 7)}
BLIND = {case: case for case in native.CASES}
EXE = {"metal": "TestModularPipeline", "vulkan": "TestVulkanSponzaRenderGraph"}
SCOPE = "P1_static_V5_RGB8_AA_v1"
PERCEPTUAL_SCOPE = "P1_static_V5_RGB8_perceptual_v2"
STABLE_SCOPE = "P1_static_V5_RGB8_AA_stable_order_v1"
GATE_MODES = ("perceptual", "strict-aa")
PASSING_STATUSES = frozenset({"within_perceptual_gate", "within_aa_only"})


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read(path):
    def unique(items):
        result = dict(items)
        require(len(result) == len(items), f"duplicate fields in {path}")
        return result
    return json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique)


def create(path, data):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def config(backend, binary, out, *, stable_order=False, gate="perceptual"):
    return argparse.Namespace(backend=backend, binary=binary, out=out, images=True, timeout=600,
                              frames=FRAMES, stable_order=stable_order, gate=gate,
                              asset_dir=native.ROOT / "EngineTest/assets", shader_root=native.ROOT)


def resolve_gate(gate, *, stable_order=False, scope=None):
    if stable_order:
        if gate == "perceptual":
            raise ValueError("--stable-order is deterministic diagnostic mode and requires --gate strict-aa")
        return "strict-aa"
    if scope is not None:
        inferred = {PERCEPTUAL_SCOPE: "perceptual", SCOPE: "strict-aa"}.get(scope)
        if inferred is None:
            raise ValueError(f"unsupported calibration scope: {scope}")
        if gate is not None and gate != inferred:
            raise ValueError(f"gate {gate} does not match calibration scope {scope}")
        return inferred
    if gate is None:
        return "perceptual"
    if gate not in GATE_MODES:
        raise ValueError(f"unsupported gate mode: {gate}")
    return gate


def order_profile(backend):
    profile = stress.stable_order_profile(backend)
    profile["script_sha256"][Path(__file__).name] = native.digest(Path(__file__))
    return profile


def check_profile(args, frozen):
    if args.stable_order:
        require(frozen.get("order_profile") == order_profile(args.backend), "different stable order profile or scripts")
        return STABLE_SCOPE
    require("order_profile" not in frozen, "unexpected stable order calibration")
    gate = getattr(args, "gate", "perceptual")
    if gate == "perceptual":
        return PERCEPTUAL_SCOPE
    if gate == "strict-aa":
        return SCOPE
    raise ValueError(f"unsupported gate mode: {gate}")


def inputs(args):
    require(args.binary.name == EXE[args.backend], "unexpected test host")
    require(not native.git("status", "--porcelain", "--untracked-files=normal"), "dirty checkout")
    manifest = native.ROOT / "asset-manifests/sponza.json"
    assets = {}
    for item in read(manifest)["assets"]:
        if "vulkan-default" not in item["groups"]:
            continue
        rel = Path(item["path"]).relative_to("EngineTest/assets")
        if rel.suffix == ".model" and rel.name != "Sponza.model":
            continue
        require(".." not in rel.parts and str(rel) not in assets, "invalid asset list")
        assets[str(rel)] = native.digest(args.asset_dir / rel)
        require(assets[str(rel)] == item["sha256"], f"asset mismatch: {rel}")
    require(len(assets) == 78 and {"Sponza.model", "Sponza_global_sdf.v3.cache",
                                  "textures/hdr/sunset.hdr"} <= assets.keys(), "incomplete asset manifest")
    shaders = native.shader_inputs(args.shader_root, args.backend)
    require(shaders, "empty shader inventory")
    fixed = dict(backend=args.backend, binary=str(args.binary), binary_sha256=native.digest(args.binary),
                 sha=native.git("rev-parse", "HEAD"), host=platform.platform(), assets=assets,
                 manifest_sha256=native.digest(manifest), lights_sha256=native.digest(native.V5_SUN),
                 shaders=shaders, frames=FRAMES, warmup=stress.IMAGE_WARMUP)
    if args.stable_order:
        fixed["order_profile"] = order_profile(args.backend)
    return fixed


def observation(args, case, sample):
    folder = args.out / sample
    path = folder / "run.json"
    run = read(path)
    env = stress.settings_for(args, case, folder)
    trace, log, ppm = folder / "p1.jsonl", folder / "render.log", folder / "frame.ppm"
    require(not folder.is_symlink() and all(not f.is_symlink() and f.stat().st_nlink == 1
                                           for f in (trace, log, ppm, path)), "linked evidence")
    fallback = args.backend == "metal" and native.CASES[case][0]
    require(run["case"] == case and run["sample"] == sample and run["environment"] == env
            and run["command"] == [str(args.binary)] and run["cwd"] == str(args.shader_root)
            and run["log"] == str(log) and run["trace"] == str(trace) and run["returncode"] == 0
            and run["status"] == ("fallback_observed" if fallback else "observed")
            and run["sc_fallback"] is fallback, f"{sample}: wrong process, environment or policy")
    for f in (trace, log):
        require(native.digest(f) == run[f.name + "_sha256"], f"{sample}: {f.name} changed")
    summary = native.read_trace(trace, case, FRAMES)
    require(all(run[key] == value for key, value in summary.items()), "ledger differs from run")
    count = 0
    for row in stress.checked_snapshots(trace):
        require(row["event"] != "cycle_drained", "unexpected cycle")
        if row["event"] == "submitted":
            count += 1
            stress.check_policy(row, args.backend, *native.CASES[case])
            require((row["frame"], row["ticket"], row["cycle"], row["debug_view"]) == (count, count, 0, 0),
                    "wrong frame or diagnostic settings")
    require(count == FRAMES, "incomplete capture")
    text = log.read_text(encoding="utf-8", errors="replace")
    require(not stress.FAILURE.search(text), "renderer error")
    scene = native.scene_observation(text, args.backend)
    scene["v5"] = native.v5_observation(text, args.backend, env)
    require(scene == run["scene"] and scene["adapter"] and scene["meshes"] == scene["proxies"] == 393
            and not re.search(r"llvmpipe|lavapipe|swiftshader|software", scene["adapter"], re.I), "wrong scene or GPU")
    if args.stable_order:
        evidence = stress.stable_order_evidence(text, args.backend)
        require(run.get("order_evidence") == evidence, f"{sample}: stable order evidence changed")
        # Compare the full history across the six controls, the four blind
        # captures and the two groups, using the existing scene equality checks.
        scene["order_evidence"] = evidence
    extent = scene["v5"]["render_extent"]
    markers = ["clean exit at frame 121", "[TAA] depth reprojection active", "GI content-ready at frame 0"]
    if args.backend == "vulkan":
        markers += ["[VulkanDevice] Initialized with validation layers enabled.", "[VulkanDevice] Driver:",
                    f"[DEBUG] Frame 120 captured to {ppm} ({extent})",
                    "Textures: diffuse 392 loaded / 1 fallback; normal 392 / 1; ORM 374 / 19"]
        require(re.findall(r"\[FIXED_DT\] frame (\d+) dt=(\S+)", text) ==
                [(str(i), "0.016") for i in range(FRAMES)], "wrong timestep")
    else:
        markers += ["Metal API Validation Enabled", "meshes=393 albedo=392 normal=392 orm=374", f"saved {ppm}"]
    if fallback:
        markers.append("[P1] sc_on_demand requested=1 effective=0 atlas_ledger_live=6 ")
    prefixes = ("[SunContract] ", "[DDGI_GATHER_BASE]", "[DDGI_GATHER_RESOLUTION]",
                "[LumenDDGI] Initialized (grid", "[LumenDDGI] RaySampleMode", "[WorldBounceReference]")
    for marker in [*markers, *prefixes]:
        require(marker in text, f"{sample}: missing {marker}")
    scene["contract"] = [line for line in text.splitlines() if line.startswith(prefixes + ("[VulkanDevice] Driver:",))]
    require(run["image"] == dict(path=str(ppm), format="P6 RGB8", submitted_frame=FRAMES,
                                  extent=extent, sha256=native.digest(ppm)), "wrong readback")
    return scene, fallback, native.digest(path), stress.read_ppm(ppm, extent)


def capture(args, plan, frozen_inputs, calibration_sha=None):
    scope = check_profile(args, frozen_inputs)
    args.out.mkdir(parents=True, exist_ok=False)
    cache = args.out / "v5-sdf.cache"
    model = frozen_inputs["assets"]["Sponza.model"]
    sdf = frozen_inputs["assets"]["Sponza_global_sdf.v3.cache"]
    create(args.out / "plan.json", dict(scope=scope, calibration_sha256=calibration_sha, plan=plan,
                                        inputs=frozen_inputs, start_ns=time.time_ns()))
    native.prepare_v5_assets(args.asset_dir, cache, dict(model_sha256=model))
    try:
        for sample, case in plan.items():
            run = stress.collect(args, case, sample)
            print(sample, run["status"], flush=True)
            require(run["status"] in ("observed", "fallback_observed"), run.get("reason", "failed capture"))
            require(native.digest(cache) == sdf and inputs(args) == frozen_inputs, "source or workload changed")
    finally:
        if cache.is_file() and native.digest(cache) == sdf:
            cache.unlink()


def replay(out, plan, calibration_sha=None, *, stable_order=False, gate=None):
    path = out / "plan.json"
    intent = read(path)
    frozen = intent["inputs"]
    resolved_gate = resolve_gate(gate, stable_order=stable_order, scope=intent.get("scope"))
    args = config(frozen["backend"], Path(frozen["binary"]), out, stable_order=stable_order, gate=resolved_gate)
    scope = check_profile(args, frozen)
    require(intent["scope"] == scope and list(intent["plan"].items()) == list(plan.items())
            and intent["calibration_sha256"] == calibration_sha, "capture plan changed")
    require({p.name for p in out.iterdir() if p.is_dir()} == plan.keys(), "mixed sample sets")
    receipt = dict(scope=scope, plan_sha256=native.digest(path), p1_signed_off=False,
                   backend=args.backend, sha=frozen["sha"], sc_fallback_samples=[],
                   linear_hdr="unmeasured", physical_quality="unmeasured", run_sha256={})
    images = {}
    for sample, case in plan.items():
        scene, fallback, sha, images[sample] = observation(args, case, sample)
        if fallback:
            receipt["sc_fallback_samples"].append(sample)
        require(scene == receipt.setdefault("scene", scene), "device, camera or workload changed")
        receipt["run_sha256"][sample] = sha
    return intent, receipt, images


def envelope(images, *, extent=None, gate="strict-aa"):
    require(list(images) == list(CONTROLS), "need six independent A controls")
    if gate == "perceptual":
        require(extent is not None, "perceptual gate requires image extent")
        width, height = visual_gate.parse_extent(extent)
        pairs = {
            f"{a}/{b}": visual_gate.perceptual_metrics(images[a], images[b], width, height)
            for a, b in itertools.combinations(images, 2)
        }
        cal = visual_gate.calibrate_gate(pairs)
        return dict(
            gate_mode="perceptual",
            pairs=pairs,
            limits=cal["thresholds"],
            aa_envelope=cal["aa_envelope"],
            aa_sane=cal["aa_sane"],
            aa_violations=cal["aa_violations"],
            policy=cal["policy"],
        )
    require(gate == "strict-aa", f"unsupported gate mode: {gate}")
    pairs = {f"{a}/{b}": stress.rgb_error(images[a], images[b]) for a, b in itertools.combinations(images, 2)}
    limits = {key: max(pair[key] for pair in pairs.values()) for key in next(iter(pairs.values()))}
    return dict(pairs=pairs, limits=limits)


def measure(controls, blind, limits, *, extent=None, gate="strict-aa", aa_sane=True):
    require(list(blind) == list(BLIND), "incomplete blind set")
    if gate == "perceptual":
        require(extent is not None, "perceptual gate requires image extent")
        width, height = visual_gate.parse_extent(extent)

        def compare_perceptual(image):
            delta = visual_gate.perceptual_metrics(blind["A"], image, width, height)
            verdict = visual_gate.evaluate_gate(delta, limits)
            return dict(
                delta=delta,
                exact=delta["different_pixels"] == 0,
                within_gate=verdict["passed"],
                failures=verdict["failures"],
            )

        drift = {k: compare_perceptual(v) for k, v in controls.items()}
        candidates = {k: compare_perceptual(v) for k, v in blind.items() if k != "A"}
        status = "within_perceptual_gate"
        if not aa_sane:
            status = "control_unstable"
        elif not all(row["within_gate"] for row in drift.values()):
            status = "control_drift"
        elif not all(row["within_gate"] for row in candidates.values()):
            status = "outside_perceptual_gate"
        return dict(
            status=status,
            gate_mode="perceptual",
            aa_sane=aa_sane,
            fresh_A_vs_controls=drift,
            candidates_vs_fresh_A=candidates,
            limits=limits,
        )

    require(gate == "strict-aa", f"unsupported gate mode: {gate}")

    def compare(image):
        delta = stress.rgb_error(blind["A"], image)
        return dict(delta=delta, exact=delta["different_pixels"] == 0,
                    within_aa=all(value <= limits[key] for key, value in delta.items()))
    drift = {k: compare(v) for k, v in controls.items()}
    candidates = {k: compare(v) for k, v in blind.items() if k != "A"}
    status = "within_aa_only"
    if not all(row["within_aa"] for row in drift.values()):
        status = "control_drift"
    elif not all(row["within_aa"] for row in candidates.values()):
        status = "outside_aa"
    return dict(status=status, fresh_A_vs_controls=drift, candidates_vs_fresh_A=candidates, limits=limits)


def load_freeze(path, sha, *, stable_order=False, gate=None):
    require(path.name == "freeze.json" and native.digest(path) == sha, "wrong calibration digest")
    frozen = read(path)
    resolved_gate = resolve_gate(gate, stable_order=stable_order, scope=frozen.get("scope"))
    intent, receipt, images = replay(path.parent, CONTROLS, stable_order=stable_order, gate=resolved_gate)
    require(intent["start_ns"] < frozen["frozen_ns"], "invalid calibration order")
    extent = receipt["scene"]["v5"]["render_extent"]
    derived = envelope(images, extent=extent, gate=resolved_gate)
    require(frozen == dict(receipt, **derived, frozen_ns=frozen["frozen_ns"]), "calibration mismatch")
    return intent["inputs"], frozen, images


def compare_blind(out, path, sha, fixed, frozen, controls, *, record=False, stable_order=False, gate=None):
    resolved_gate = resolve_gate(gate, stable_order=stable_order, scope=frozen.get("scope"))
    intent, receipt, images = replay(out, BLIND, sha, stable_order=stable_order, gate=resolved_gate)
    require(intent["inputs"] == fixed and receipt["scene"] == frozen["scene"], "different platform or workload")
    require(intent["start_ns"] > frozen["frozen_ns"] and native.digest(path) == sha,
            "blind captures must follow the frozen calibration")
    extent = receipt["scene"]["v5"]["render_extent"]
    measured = measure(
        controls,
        images,
        frozen["limits"],
        extent=extent,
        gate=resolved_gate,
        aa_sane=frozen.get("aa_sane", True),
    )
    report = dict(receipt, calibration_sha256=sha, **measured)
    if record:
        create(out / "report.json", report)
    else:
        require(read(out / "report.json") == report, "blind report mismatch")
    return report


def replay_blind(out, path, sha, *, stable_order=False, gate=None):
    """Re-derive all limits and observations without starting a host or writing reports."""
    path, out = path.resolve(), out.resolve()
    require(not (out == path.parent or path.parent in out.parents or out in path.parents), "overlapping directories")
    fixed, frozen, controls = load_freeze(path, sha, stable_order=stable_order, gate=gate)
    return fixed, compare_blind(out, path, sha, fixed, frozen, controls, stable_order=stable_order, gate=gate)


def execute(args):
    out = args.out.resolve()
    if args.mode == "calibrate":
        resolved_gate = resolve_gate(args.gate, stable_order=args.stable_order)
        cfg = config(args.backend, args.binary.resolve(), out, stable_order=args.stable_order, gate=resolved_gate)
        capture(cfg, CONTROLS, inputs(cfg))
        _, receipt, images = replay(out, CONTROLS, stable_order=args.stable_order, gate=resolved_gate)
        extent = receipt["scene"]["v5"]["render_extent"]
        derived = envelope(images, extent=extent, gate=resolved_gate)
        path = out / "freeze.json"
        create(path, dict(receipt, **derived, frozen_ns=time.time_ns()))
        print("calibration", path, "sha256", native.digest(path), flush=True)
        return 0
    path = args.calibration.resolve()
    fixed, frozen, controls = load_freeze(path, args.sha256, stable_order=args.stable_order, gate=args.gate)
    resolved_gate = resolve_gate(args.gate, stable_order=args.stable_order, scope=frozen.get("scope"))
    require(not (out == path.parent or path.parent in out.parents or out in path.parents), "overlapping directories")
    if args.mode == "verify":
        cfg = config(fixed["backend"], args.binary.resolve(), out, stable_order=args.stable_order, gate=resolved_gate)
        require(inputs(cfg) == fixed, "different binary, checkout, assets or shader inputs")
        capture(cfg, BLIND, fixed, args.sha256)
    report = compare_blind(out, path, args.sha256, fixed, frozen, controls,
                           record=args.mode == "verify", stable_order=args.stable_order, gate=resolved_gate)
    print(report["status"], report["candidates_vs_fresh_A"])
    return int(report["status"] not in PASSING_STATUSES)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    for mode in ("calibrate", "verify", "replay"):
        p = sub.add_parser(mode)
        p.add_argument("--out", required=True, type=Path)
        p.add_argument("--stable-order", action="store_true",
                       help="Use the independent deterministic compaction diagnostic profile (implies --gate strict-aa)")
        p.add_argument("--gate", choices=GATE_MODES, default=None,
                       help="Visual acceptance gate: 'perceptual' (default for production) or 'strict-aa' (legacy/diagnostic)")
        if mode != "replay":
            p.add_argument("--binary", required=True, type=Path)
        if mode == "calibrate":
            p.add_argument("--backend", required=True, choices=EXE)
        else:
            p.add_argument("--calibration", required=True, type=Path)
            p.add_argument("--sha256", required=True)
    try:
        return execute(parser.parse_args(argv))
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print(f"invalid measurement: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
