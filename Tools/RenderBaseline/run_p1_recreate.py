#!/usr/bin/env python3
"""Observe V5 -> legacy GI -> V5 with three pipelines on one Vulkan device.

This is a drained reconstruction test with a fixed swapchain. It does not
measure GPU performance, physical reclamation, in-flight swaps or full quality.
"""
from __future__ import annotations

import argparse
import json
import math
import os
from pathlib import Path
import re
import struct
import subprocess
import sys

if __package__:
    from . import p1_visual_gate as visual_gate, run_p1_native as native, run_p1_stress as stress
else:
    import p1_visual_gate as visual_gate
    import run_p1_native as native
    import run_p1_stress as stress

RECREATE_SCOPE = "drained_device_preserving_pipeline_recreation"
RECREATE_PERCEPTUAL_SCOPE = "drained_device_preserving_pipeline_recreation_perceptual_v1"
LINEAR_ENERGY_CHANNELS = (
    ("DeferredLighting/DeferredOutput", "direct"),
    ("FusionIndirect/FusionIndirect", "indirect"),
    ("FusionComposite/FusionOutput", "composite"),
)

FRAMES = 123
EXTENTS = ((1920, 1080), (1280, 720), (1920, 1080))
COMMON = {name: (480, 270, 640, 360) for name in (
    "DeferredLighting/DeferredOutput", "FusionIndirect/FusionIndirect", "FusionComposite/FusionOutput")}
WORLD = {"WorldBounceReference/WorldBounceIrradiance": (0, 0, 30, 17),
         "WorldBounceReconstruct/WorldBounceReconstructed": (0, 0, 480, 270)}
LEGACY = {"P1SC/indirect": (0, 0, 2048, 2048)}
IDENTITY = ("device", "queue", "meshes", "proxies", "materials", "meshlets")
COUNTS = ("trace", "resolve", "reconstruct")


def check_stages(log: str, scene: dict) -> list[dict]:
    # Keep the exact order. A repeated final marker cannot fill a missing stage.
    rows = []
    start = 0
    for match in re.finditer(r"\[P1Recreate\] ([^\r\n]+)", log):
        generation = len(rows)
        if generation >= len(EXTENTS):
            raise ValueError("extra generation")
        width, height = EXTENTS[generation]
        stage = json.loads(match[1])
        world = generation != 1
        expected = dict(generation=generation, world=int(world), frames=FRAMES, completed=FRAMES,
                        gb_width=width, gb_height=height, output_width=width, output_height=height)
        if not isinstance(stage, dict):
            raise ValueError("invalid generation witness")
        native._check_counts(stage, tuple(expected) + IDENTITY + COUNTS, f"generation {generation}")
        if any(stage[k] != v for k, v in expected.items()):
            raise ValueError(f"generation {generation} has the wrong mode, size or completion")
        if (any(not stage[k] or (rows and rows[0][k] != stage[k]) for k in IDENTITY)
                or any(stage[k] != scene[k] for k in ("meshes", "proxies"))):
            raise ValueError(f"device, queue or scene changed in generation {generation}")
        part = log[start:match.start()]
        draws = re.findall(r"\[P1RecreateFusion\] ([^\r\n]+)", part)
        if len(draws) != 1:
            raise ValueError(f"missing or repeated fusion draw in generation {generation}")
        stage["fusion_draw"] = json.loads(draws[0])
        if stage["fusion_draw"].get("ordinal") != (generation + 1) * FRAMES:
            raise ValueError("fusion draw belongs to another generation")
        if (part.count("[WorldBounceReference] grid=") != int(world) or
                (world and "[WorldBounceReference] grid=30x17 cosine_samples=256 material=owner_card direct=world_snapshot" not in part)):
            raise ValueError(f"unexpected world estimator in generation {generation}")
        if not world and (not all(stage[k] for k in COUNTS) or "[SC_SHADOW] dispatching" not in part):
            raise ValueError("legacy Surface Cache did not shade and reconstruct")
        rows.append(stage)
        start = match.end()
    if (len(rows) != len(EXTENTS) or "clean exit at frame 369" not in log[start:] or
            "[P1RecreateFusion]" in log[start:]):
        raise ValueError("missing generation or terminal host marker")
    return rows


def read_stage_trace(path: Path, generation: int, case: str) -> dict:
    summary = native.read_trace(path, case, FRAMES)
    legacy = generation == 1
    candidate = case == "both"
    fallback = legacy and candidate
    if summary["sc_fallback"] != fallback or summary["last_ticket"] != FRAMES:
        raise ValueError(f"wrong policy or ticket in generation {generation}")
    events = []
    submit = 0
    for row in stress.checked_snapshots(path, events):
        if row["event"] == "cycle_drained":
            raise ValueError("unexpected in-flight script")
        if row["event"] == "submitted":
            submit += 1
            if (row["ticket"], row["frame"], row.get("cycle"), row.get("debug_view")) != (submit, submit, 0, 0):
                raise ValueError("unexpected frame, ticket or debug view")
            # Legacy always needs the six baseline atlases even with the SC
            # candidate requested. The empty Nanite workload remains independent.
            if fallback:
                if row["sc"]["live_handles"] != 6 or row["sc"]["live_bytes"] != stress.SC_BYTES:
                    raise ValueError("missing legacy atlas group")
                native._check_counts(row, native.PAGE_COUNTERS, "legacy empty pool")
                if row["nanite"]["live_handles"] or any(row[k] for k in native.PAGE_COUNTERS[:-1]):
                    raise ValueError("unexpected legacy Nanite workload")
            else:
                stress.check_policy(row, "vulkan", candidate, candidate)
    textures = {}
    for event in events:
        if event["owner"] != "sc":
            continue
        if event["bytes"] != stress.SC_BYTES // 6 or not event["rhi_backing"]:
            raise ValueError("missing SC texture allocation")
        textures.setdefault(event["id"], []).append((event["kind"], event["ticket"]))
    expected = [(0, 0)] + [(3, i) for i in range(1, FRAMES + 1)] + [(4, FRAMES), (5, FRAMES)]
    # The host's pre-frame UpdateSettings can replace all six initial
    # textures before first use. Keep those retirements distinct from the
    # six textures that must cover every real graphics submission.
    active = sum(h == expected for h in textures.values())
    unused = sum(h == [(0, 0), (4, 0), (5, 0)] for h in textures.values())
    if (active != (6 if legacy or not candidate else 0) or active + unused != len(textures) or
            unused not in (0, active)):
        raise ValueError("incomplete SC allocation, retention or release")
    if legacy:
        summary["indirect_out"] = legacy_indirect(events)
    summary.update(sha256=native.digest(path), submitted_sc_textures=active, unused_sc_textures=unused)
    return summary


def legacy_indirect(events: list[dict]) -> dict:
    # Sync creates NoDirect[0..2], then Indirect[0..2]. Submitted retains
    # the six IDs in the same order. Select only the group used by this
    # submission, excluding any group retired before its first use.
    last = [r for r in events if r["owner"] == "sc" and r["kind"] == 3 and r["ticket"] == FRAMES]
    ids = [r["id"] for r in last]
    created = [r for r in events if r["owner"] == "sc" and r["kind"] == 0 and r["id"] in ids]
    slot = (FRAMES - 1) % 3
    if (len(ids) != 6 or ids != sorted(set(ids)) or ids != [r["id"] for r in created] or
            len({r["generation"] for r in last}) != 1 or len({r["rhi_backing"] for r in last}) != 6 or
            any(r["frame"] != FRAMES or r["slot"] != slot or
                r["rhi_backing"] != c["rhi_backing"] or r["generation"] != c["generation"]
                for r, c in zip(last, created, strict=True))):
        raise ValueError("wrong final SC generation, texture order or submission slot")
    texture = last[3 + slot]
    # SurfaceCacheOptionalAtlases uses bit 63 to separate texture and buffer namespaces.
    physical = texture["rhi_backing"] ^ (1 << 63)
    if not 0 < physical < (1 << 64) - 1:
        raise ValueError("invalid legacy SC texture")
    return dict(ticket=FRAMES, slot=slot, id=texture["id"], generation=texture["generation"],
                rhi_backing=texture["rhi_backing"], physical=physical)


def linear_rgb(path: Path, count: int) -> dict:
    raw = path.read_bytes()
    if len(raw) != count * 8:
        raise ValueError(f"wrong linear readback length for {path.name}")
    lit = 0
    peak = 0.0
    for r, g, b, a in struct.iter_unpack("<4e", raw):
        if not (math.isfinite(r) and math.isfinite(g) and math.isfinite(b) and math.isfinite(a)):
            raise ValueError(f"non-finite linear readback {path.name}")
        value = max(r, g, b)
        if value > 0:
            lit += 1
            peak = max(value, peak)
    if not lit:
        raise ValueError(f"black linear readback {path.name}")
    return dict(positive_rgb_pixels=lit, peak=peak, sha256=native.digest(path))


def check_bridge(row: dict, ordinal: int, queue: int) -> dict:
    native._check_counts(row, ("native_frame", "ordinal", "slot", "command_handle", "submitted_command_handle",
                               "signal_fence_handle", "graphics_queue_before", "graphics_queue_after",
                               "command_queue_family", "graphics_queue_family"), "capture submission")
    if (row["native_frame"] != FRAMES - 1 or row["ordinal"] != ordinal or row["slot"] != (FRAMES - 1) % 3
            or row["graphics_queue_before"] != queue or row["graphics_queue_after"] != queue
            or row["command_handle"] != row["submitted_command_handle"]
            or row["command_queue_family"] != row["graphics_queue_family"]
            or row["graphics_queue_family"] == 0xffffffff
            or not all(row.get(key) is True for key in
                       ("command_end_ok", "frame_submit_ok", "drain_ok", "same_graphics_queue_by_implementation"))):
        raise ValueError("readback and submitted frame lack matching completion evidence")
    return row


def check_world(directory: Path, work: dict, images: dict, draw: dict, submission: dict) -> dict:
    # The shader writes one state per 30x17 receiver group. An active group
    # can be fully reused on a mature frame. Do not infer a fresh ray count.
    native._check_counts(work, ("bytes", "physical", "source_offset"), "receiver work")
    if (work["status"] != "captured" or work["bytes"] != 510 * 4 or work["source_offset"] or
            not work["physical"] or not re.fullmatch(r"slice-\d+\.raw", work["file"])):
        raise ValueError("invalid receiver work readback")
    path = directory / work["file"]
    raw = path.read_bytes()
    if len(raw) != 510 * 4:
        raise ValueError("incomplete receiver work")
    states = struct.unpack("<510I", raw)
    irradiance = directory / images["WorldBounceReference/WorldBounceIrradiance"]["file"]
    if (set(states) - {0, 1, 2} or not any(states) or
            any(not state and any(rgba) for state, rgba in
                zip(states, struct.iter_unpack("<4e", irradiance.read_bytes()), strict=True))):
        raise ValueError("invalid or inactive world-bounce receivers")
    bindings = check_fusion(directory, images, draw, submission)
    reconstructed = images["WorldBounceReconstruct/WorldBounceReconstructed"]["physical"]
    if (draw["mode"] != 2 or draw["ssgi"] != draw["black"] or draw["spgi"] != draw["black"] or
            draw["ddgi"] != reconstructed or
            reconstructed in (draw["black"], draw["output"], images["DeferredLighting/DeferredOutput"]["physical"])):
        raise ValueError("wrong V5 receiver or mode")
    return dict(file=work["file"], sha256=native.digest(path), physical=work["physical"],
                inactive=states.count(0), traced=states.count(1), reused=states.count(2),
                composite_inputs=bindings)


def check_fusion(directory: Path, images: dict, draw: dict, submission: dict) -> list[dict]:
    # All three pipelines must submit this exact draw and bind its output
    # at binding 1 of the composite, alongside the captured primary input.
    native._check_counts(draw, ("ordinal", "frame", "slot", "cmd", "black", "ssgi", "spgi", "ddgi",
                                "count", "output"), "fusion draw")
    indirect = images["FusionIndirect/FusionIndirect"]["physical"]
    primary = images["DeferredLighting/DeferredOutput"]["physical"]
    if (draw["ordinal"] != submission["ordinal"] or draw["frame"] != submission["native_frame"] or
            draw["cmd"] != submission["submitted_command_handle"] or draw["slot"] != submission["slot"] or
            draw["count"] != 7 or type(draw.get("gain")) not in (int, float) or draw["gain"] != 1 or
            type(draw.get("mode")) not in (int, float) or draw["mode"] not in (1, 2) or
            draw["output"] != indirect or len({draw["black"], indirect, primary}) != 3):
        raise ValueError("wrong fusion command, parameters or output")
    composite = json.loads((directory / "environment-composite-inputs.json").read_text(encoding="utf-8"))
    bindings = composite["bindings"]
    native._check_counts(composite, ("frame", "black_resource"), "composite inputs")
    for binding in bindings:
        native._check_counts(binding, ("binding", "resource"), "composite binding")
    if (composite["frame"] != draw["frame"] or composite["black_resource"] != draw["black"] or
            [b["binding"] for b in bindings] != list(range(12)) or
            [b["resource"] for b in bindings[:2]] != [primary, indirect]):
        raise ValueError("wrong composite inputs")
    return bindings[:2]


def check_legacy(directory: Path, images: dict, draw: dict, submission: dict, atlas: dict) -> dict:
    # This matches the SC readback to the submitted generation. Legacy
    # FusionIndirect does not sample the SC atlas directly.
    bindings = check_fusion(directory, images, draw, submission)
    if (atlas["ticket"] != submission["native_frame"] + 1 or atlas["slot"] != submission["slot"] or
            atlas["physical"] != images["P1SC/indirect"]["physical"]):
        raise ValueError("legacy SC readback is not the submitted indirect output")
    return dict(indirect_out=atlas, composite_inputs=bindings)


def read_linear(folder: Path, generation: int) -> dict:
    ordinal = (generation + 1) * FRAMES
    directory = folder / f"frame-{ordinal}"
    meta = json.loads((directory / "capture.json").read_text(encoding="utf-8"))
    if (meta.get("complete") is not True or meta.get("completion_checked") is not True or
            meta.get("ordinal") != ordinal or meta.get("engine_frame") != FRAMES - 1):
        raise ValueError(f"incomplete capture or wrong frame identity at {ordinal}")
    expected = COMMON | (LEGACY if generation == 1 else WORLD)
    result, files = {}, set()
    work = None
    for item in meta["resources"]:
        key = item["pass"] + "/" + item["name"]
        file = item["file"]
        if key == "WorldBounce.Work/receivers":
            if generation == 1 or work is not None:
                raise ValueError("unexpected receiver work")
            work = item
            continue
        if (key not in expected or key in result or file in files or not re.fullmatch(r"pass-\d+-resource-\d+-v\d+\.raw", file)
                or item["status"] != "captured" or not item["physical"]):
            raise ValueError(f"missing or duplicate producer, file or handle for {key}")
        x, y, w, h = expected[key]
        shape = dict(width=w, height=h, source_x=x, source_y=y, depth=1, bytes=w*h*8, bpp=8, format=55)
        native._check_counts(item, tuple(shape) + ("physical",), key)
        if any(item[k] != v for k, v in shape.items()):
            raise ValueError(f"wrong texture, ROI or format for {key}")
        result[key] = dict(file=file, physical=item["physical"], **linear_rgb(directory / file, w*h))
        files.add(file)
    if result.keys() != expected.keys():
        raise ValueError(f"incorrect producer set at {ordinal}: {sorted(result)}")
    if generation != 1:
        if work is None:
            raise ValueError("missing GPU receiver work")
        result["work"] = work
    return result


def linear_mean_luma(path: Path, count: int) -> float:
    raw = path.read_bytes()
    if len(raw) != count * 8:
        raise ValueError(f"wrong linear readback length for {path.name}")
    total = 0.0
    for r, g, b, a in struct.iter_unpack("<4e", raw):
        if not (math.isfinite(r) and math.isfinite(g) and math.isfinite(b) and math.isfinite(a)):
            raise ValueError(f"non-finite linear readback {path.name}")
        if r < 0.0 or g < 0.0 or b < 0.0:
            raise ValueError(f"negative linear radiance in {path.name}")
        total += 0.2126 * r + 0.7152 * g + 0.0722 * b
    return total / count


def observe(report: dict, out: Path, adapter: str, *, visual_gate_mode: str | None = None) -> None:
    gate_mode = visual_gate_mode or report.get("visual_gate_mode") or (
        "perceptual" if report.get("scope") == RECREATE_PERCEPTUAL_SCOPE else "exact"
    )
    if gate_mode not in ("exact", "perceptual"):
        raise ValueError(f"unsupported visual gate mode: {gate_mode}")
    text = (out / "render.log").read_text(encoding="utf-8", errors="replace")
    failure = stress.FAILURE.search(text)
    if failure or "[VulkanDevice] Initialized with validation layers enabled." not in text:
        raise ValueError(f"render failure: {failure[0]}" if failure else "Vulkan validation inactive")
    scene = report["scene"] = native.scene_observation(text, "vulkan")
    if (scene["adapter"] != adapter or re.search("swiftshader|llvmpipe|lavapipe|software", adapter, re.I) or
            (scene["meshes"], scene["proxies"]) != (393, 393)):
        raise ValueError("unexpected adapter or Sponza scene")
    scene["v5"] = native.v5_observation(text, "vulkan", report["environment"])
    stages = report["stages"] = check_stages(text, scene)
    outer = []
    for generation, stage in enumerate(stages):
        ordinal = (generation + 1) * FRAMES
        stage["ledger"] = read_stage_trace(out / f"ledger.{generation}.jsonl", generation, report["case"])
        if stage["ledger"]["sc_fallback"] and "[P1] sc_on_demand requested=1 effective=0 atlas_ledger_live=6 " not in text:
            raise ValueError("missing explicit SC fallback")
        receipt = out / "linear" / f"frame-{ordinal}" / "bridge-command-receipt.json"
        stage["submission"] = check_bridge(json.loads(receipt.read_text(encoding="utf-8")), ordinal, stage["queue"])
        stage["linear"] = read_linear(out / "linear", generation)
        if generation != 1:
            stage["world_consumer"] = check_world(receipt.parent, stage["linear"].pop("work"), stage["linear"],
                                                  stage["fusion_draw"], stage["submission"])
        else:
            stage["legacy_capture"] = check_legacy(receipt.parent, stage["linear"], stage["fusion_draw"],
                                                   stage["submission"], stage["ledger"]["indirect_out"])
        image = out / f"reference_{ordinal - 1}.ppm"
        extent = f"{stage['output_width']}x{stage['output_height']}"
        if f"[DEBUG] Frame {ordinal - 1} captured to {image.as_posix()} ({extent})" not in text.replace("\\", "/"):
            raise ValueError("missing host readback confirmation")
        pixels = stress.read_ppm(image, extent)
        stage["rgb8_sha256"] = native.digest(image)
        if generation != 1:
            outer.append(pixels)
    report["restored_linear_identical"] = {
        key: stages[0]["linear"][key]["sha256"] == stages[2]["linear"][key]["sha256"]
        for key in stages[0]["linear"]}
    if gate_mode == "perceptual":
        w, h = EXTENTS[0]
        report["restored_rgb8"] = visual_gate.perceptual_metrics(outer[0], outer[1], w, h)
        zero_ref = {
            "ssim": 1.0, "worst_tile_ssim": 1.0, "p99_abs": 0, "rmse": 0.0,
            "outlier_ratio": 0.0, "max_outlier_blob": 0, "max_abs": 0, "different_pixels": 0,
        }
        thresholds = visual_gate.calibrate_gate({"self": zero_ref})["thresholds"]
        rgb8_verdict = visual_gate.evaluate_gate(report["restored_rgb8"], thresholds)
        ref_roi, cand_roi = {}, {}
        for producer, channel in LINEAR_ENERGY_CHANNELS:
            _, _, rw, rh = COMMON[producer]
            count = rw * rh
            ref_path = out / "linear" / f"frame-{FRAMES}" / stages[0]["linear"][producer]["file"]
            cand_path = out / "linear" / f"frame-{3 * FRAMES}" / stages[2]["linear"][producer]["file"]
            ref_roi[channel] = linear_mean_luma(ref_path, count)
            cand_roi[channel] = linear_mean_luma(cand_path, count)
        linear_verdict = visual_gate.evaluate_linear_energy({"roi": ref_roi}, {"roi": cand_roi})
        report["visual_gate"] = {
            "mode": "perceptual",
            "thresholds": thresholds,
            "rgb8": rgb8_verdict,
            "linear_energy": linear_verdict,
        }
        report["status"] = (
            "observed" if (rgb8_verdict["passed"] and linear_verdict["passed"]) else "needs_image_review"
        )
    else:
        report["restored_rgb8"] = stress.rgb_error(*outer)
        report["status"] = ("observed" if report["restored_rgb8"]["different_pixels"] == 0 and
                            all(report["restored_linear_identical"].values()) else "needs_image_review")


def settings_for(args: argparse.Namespace) -> dict:
    outputs = COMMON | WORLD | LEGACY
    s = native.V5_VULKAN.copy()
    for observer in ("SPONZA_TIMING_ONLY", "PRIMAL_FRAME_TIMING", "PRIMAL_VK_PASS_TIMESTAMP_AUDIT",
                     "PRIMAL_VK_BOUNCE_TIMESTAMPS", "PRIMAL_VK_PRESENT_TIMING"):
        s.pop(observer, None)
    sc, nanite = native.CASES[args.case]
    s.update(PRIMAL_P1_RECREATE="1", PRIMAL_P1_TRACE=str(args.out / "ledger"),
             PRIMAL_P1_SC=str(int(sc)), PRIMAL_P1_NANITE=str(int(nanite)), RHI_TEST_PLATFORM="vulkan",
             PRIMAL_TEST_MODEL="Sponza.model", PRIMAL_TEST_ASSET_DIR=str(args.asset_dir),
             PRIMAL_SHADER_ROOT=str(args.shader_root), PRIMAL_TEST_LIGHT_FILE=str(native.V5_SUN),
             PRIMAL_SDF_CACHE_PATH=str(args.out / "v5-sdf.cache"), SPONZA_MAX_FRAMES="369",
             SPGI_CAM_LOCK="1", PRIMAL_FIXED_DT="0.016",
             SPONZA_CAPTURE_DIR=str(args.out), SPONZA_CAPTURE_FRAMES="122,245,368",
             LUMEN_COMPARE_DIR=str(args.out / "linear"), LUMEN_COMPARE_FRAMES="123,246,369",
             LUMEN_COMPARE_PREP_VIEWS="0", LUMEN_COMPARE_RAW_STARTUP="1",
             LUMEN_COMPARE_PASSES="WorldBounce.Work," + ",".join(k.split("/")[0] for k in outputs),
             LUMEN_COMPARE_TEXTURE_ROIS=";".join(k + "@" + ",".join(map(str, v)) for k, v in outputs.items()))
    return s


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", required=True, type=Path)
    parser.add_argument("--asset-dir", type=Path, default=native.ROOT / "EngineTest/assets")
    parser.add_argument("--shader-root", type=Path, default=native.ROOT)
    parser.add_argument("--case", choices=("A", "both"), default="both")
    parser.add_argument("--adapter", required=True, help="Exact physical name printed by the Vulkan host")
    parser.add_argument("--out", type=Path, required=True, help="New or empty directory")
    parser.add_argument("--timeout", type=int, default=600)
    parser.add_argument("--visual-gate", choices=("exact", "perceptual"), default="exact",
                        help="Visual acceptance gate for restored Stage 0 vs Stage 2: 'exact' or 'perceptual'")
    args = parser.parse_args(argv)
    for key in ("out", "binary", "asset_dir", "shader_root"):
        setattr(args, key, getattr(args, key).resolve())
    out = args.out
    if args.timeout <= 0 or not args.adapter.strip() or (out.exists() and (not out.is_dir() or any(out.iterdir()))):
        parser.error("require positive timeout, exact adapter and a new or empty --out")
    out.mkdir(parents=True, exist_ok=True)
    settings = settings_for(args)
    scope = RECREATE_PERCEPTUAL_SCOPE if args.visual_gate == "perceptual" else RECREATE_SCOPE
    report = dict(status="failed", phase="P1", scope=scope,
                  case=args.case, backend="vulkan", expected_adapter=args.adapter,
                  frames_per_pipeline=FRAMES, swapchain_resize=False, performance="unmeasured",
                  physical_release="unmeasured", quality_signed_off=False, p1_signed_off=False,
                  command=[str(args.binary)], cwd=str(args.shader_root), environment=settings, returncode=None)
    if args.visual_gate == "perceptual":
        report["visual_gate_mode"] = "perceptual"
    cache = Path(settings["PRIMAL_SDF_CACHE_PATH"])
    log = out / "render.log"
    try:
        report["sha"] = native.git("rev-parse", "HEAD")
        report["worktree_dirty"] = bool(native.git("status", "--porcelain", "--untracked-files=normal"))
        report["binary_sha256"] = native.digest(args.binary)
        report["model_sha256"] = native.digest(args.asset_dir / "Sponza.model")
        native.prepare_v5_assets(args.asset_dir, cache, report)
        shaders = native.shader_inputs(args.shader_root, "vulkan")
        if not shaders:
            raise ValueError("missing Vulkan SPIR-V inputs")
        native.write_json(out / "shader-inputs.json", shaders)
        report["shader_inputs_sha256"] = native.digest(out / "shader-inputs.json")
        env = {k: v for k, v in os.environ.items() if not k.startswith((
            "PRIMAL_", "LUMEN_COMPARE_", "DDGI_", "SPGI_", "SPONZA_", "GI_", "SC_", "RHI_TEST_",
            "FROXEL", "SSR", "SDF_", "OFFLINE_SDF_", "ENV_SAH_", "MODULAR_CAPTURE_"))}
        native.write_json(out / "report.json", report)
        with log.open("wb") as stream:
            run = subprocess.run(report["command"], env=env | settings, cwd=args.shader_root,
                                 stdout=stream, stderr=subprocess.STDOUT, timeout=args.timeout)
        report["returncode"] = run.returncode
        if run.returncode:
            raise ValueError(f"host exited with code {run.returncode}")
        if native.digest(cache) != report["sdf_sha256"]:
            raise ValueError("SDF cache modified during run")
        cache.unlink()  # Verified isolated copy. The original remains in the asset directory.
        observe(report, out, args.adapter)
    except (OSError, ValueError, TypeError, KeyError, AttributeError, subprocess.SubprocessError) as err:
        report.update(status="failed", reason=str(err))
    finally:
        if log.is_file():
            report["log_sha256"] = native.digest(log)
        native.write_json(out / "report.json", report)
    print(report["status"], report.get("reason", ""), out / "report.json")
    return 0 if report["status"] == "observed" else 1


if __name__ == "__main__":
    sys.exit(main())
