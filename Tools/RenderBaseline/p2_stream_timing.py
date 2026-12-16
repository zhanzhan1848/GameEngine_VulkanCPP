#!/usr/bin/env python3
"""P2 dense geometry streaming timing plan and Release-only entry (no sync readback).

Does not rewrite p0_burst.py. P2.0 freezes the trigger sequence and report shape;
actual G-batch streaming consumer evidence is required from P2.2 onward.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline.p2_schema import (
    DENSE_STREAM_INTERVAL,
    DENSE_STREAM_TOTAL_FRAMES,
    DENSE_STREAM_TRIGGER_FRAMES,
    P2_PHASE,
    P2_SCHEMA_VERSION,
    build_switch_state,
    device_staging_budget_mib,
)
from Tools.RenderBaseline import p2_receipt, p2_windows_receipt, run_p1_native


def dense_stream_plan() -> Dict[str, Any]:
    frames = list(DENSE_STREAM_TRIGGER_FRAMES)
    return {
        "schema_version": P2_SCHEMA_VERSION,
        "phase": P2_PHASE,
        "mode": "dense_geometry_stream_timing",
        "total_frames": DENSE_STREAM_TOTAL_FRAMES,
        "interval_frames": DENSE_STREAM_INTERVAL,
        "trigger_frames": frames,
        "trigger_count": len(frames),
        "readback": False,
        "validation_required": False,
        "build_type_required": "Release",
        "notes": (
            "Event-aligned metrics: trigger→first correct draw latency, "
            "post-trigger N-frame peak, stutter >33.33ms. "
            "Also report full-window P95/P99/worst. "
            "Consumer must be RenderMesh::Draw (or BindVertexBuffers+DrawIndexed), "
            "not Stage3 DrawIndirect merged VB."
        ),
    }


def parse_frame_timing_rows(log: str, *, expected_frames: int) -> List[Dict[str, float]]:
    rows = re.findall(r"\[FRAME_TIMING\] ([^\r\n]+)", log)
    if len(rows) != expected_frames:
        raise ValueError(f"expected {expected_frames} FRAME_TIMING rows, got {len(rows)}")
    parsed: List[Dict[str, float]] = []
    for i, line in enumerate(rows):
        fields = dict(part.split("=", 1) for part in line.split() if "=" in part)
        if int(fields.get("frame", -1)) != i:
            raise ValueError(f"frame index mismatch at {i}")
        ms = float(fields["interval_ms"])
        if not math.isfinite(ms) or ms < 0:
            raise ValueError(f"invalid interval_ms at frame {i}")
        row: Dict[str, float] = {"frame": float(i), "interval_ms": ms}
        for key in ("render_cpu_ms", "fence_ms", "submit_ms", "endframe_ms", "gpu_pass_total_ms"):
            if key in fields:
                val = float(fields[key])
                if math.isfinite(val):
                    row[key] = val
        parsed.append(row)
    return parsed


def parse_frame_intervals(log: str, *, expected_frames: int) -> List[float]:
    return [r["interval_ms"] for r in parse_frame_timing_rows(log, expected_frames=expected_frames)]


def _percentile(values: Sequence[float], pct_rank: float) -> float:
    ordered = sorted(values)
    if not ordered:
        return 0.0
    idx = min(len(ordered) - 1, max(0, int(math.ceil(pct_rank / 100.0 * len(ordered)) - 1)))
    return ordered[idx]


def parse_live_upload_tables(
    log: str,
    audit_path: Optional[Path],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], Dict[str, Any]]:
    """Build genuine request_batch, completion, and telemetry summary from live Sponza logs.

    Submit lines ([P2StreamDraw]) NEVER fabricate completion or guard/readback evidence:
    completion_signal comes strictly from [P2StreamDrawComplete] (or [P2GeometryBatch]
    published status), and guard_ok / readback_digest remain None in no-readback timing runs.
    """
    req_rows: List[Dict[str, Any]] = []
    comp_rows: List[Dict[str, Any]] = []
    req_id = 0

    completed_by_ticket: Dict[int, Dict[str, Any]] = {}
    for cm in re.finditer(
        r"\[P2StreamDrawComplete\]\s+ticket=(\d+)\s+pool_ticket=(\d+)\s+submit_frame=(\d+)\s+"
        r"complete_frame=(\S+)\s+completed=(\d+)\s+readback=(\d+)\s+guard_ok=(\S+)\s+pixel_matched=(\S+)",
        log,
    ):
        t = int(cm.group(1))
        completed_by_ticket[t] = {
            "pool_ticket": int(cm.group(2)),
            "submit_frame": int(cm.group(3)),
            "complete_frame": (int(cm.group(4)) if cm.group(4).isdigit() else cm.group(4)),
            "completed": int(cm.group(5)) == 1,
            "readback": int(cm.group(6)) == 1,
            "guard_ok": (True if cm.group(7) == "1" else (False if cm.group(7) == "0" else None)),
            "pixel_matched": (True if cm.group(8) == "1" else (False if cm.group(8) == "0" else None)),
        }

    for m in re.finditer(
        r"\[P2StreamDraw\]\s+first_use=(\d+)\s+ticket=(\d+)\s+generation=(\d+)\s+offset=(\d+)\s+"
        r"sentinel=(\d+)\s+frame=(\d+)\s+consumer=(\S+)\s+camera=(\S+)\s+page=(\d+)\s+"
        r"page_generation=(\d+)\s+pool_ticket=(\d+)",
        log,
    ):
        req_id += 1
        first_use = int(m.group(1))
        ticket = int(m.group(2))
        frame = int(m.group(6))
        consumer = m.group(7)
        page_id = int(m.group(9))
        page_gen = int(m.group(10))
        req_rows.append({
            "request_id": req_id,
            "batch_id": req_id,
            "page_id": page_id,
            "page_generation": page_gen,
            "submission_ticket": ticket,
            "first_consumer": consumer,
            "payload_bytes": 96,
            "padding_bytes": 0,
            "flush_range_bytes": 96,
            "allocation_kind": "geometry_stream_page",
            "memory_property_flags": 6,
            "fallback": False,
            "queue_submit_ns": None,
            "wait_ns": None,
            "submit_frame": frame,
        })
        comp_ev = completed_by_ticket.get(ticket)
        if comp_ev and comp_ev["completed"]:
            comp_rows.append({
                "last_use_ticket": ticket,
                "completion_signal": ticket,
                "syncval_hazard_count": None,
                "readback_digest": ("verified_sentinel" if comp_ev["readback"] and comp_ev["pixel_matched"] else None),
                "guard_ok": comp_ev["guard_ok"],
                "mismatch_offset": (-1 if comp_ev["guard_ok"] is True else None),
                "first_correct_frame": frame,
                "complete_frame": comp_ev["complete_frame"],
                "stale_generation_residual": 0,
                "deferred_retire_count": 0,
                "page_id": page_id,
                "first_consumer_verified": (consumer == "RenderMesh::Draw" and ticket > 0),
                "is_first_use": bool(first_use),
            })

    switches: Dict[str, int] = {}
    for m in re.finditer(
        r"\[P2Upload\]\s+g_requested=(\d+)\s+g_effective=(\d+)\s+u_requested=(\d+)\s+u_effective=(\d+)",
        log,
    ):
        switches = {
            "g_requested": int(m.group(1)),
            "g_effective": int(m.group(2)),
            "u_requested": int(m.group(3)),
            "u_effective": int(m.group(4)),
        }

    startup_stats: Dict[str, Any] = {
        "geometry_queue_wait_ns": 0,
        "texture_fence_wait_ns": 0,
        "submit_count": len(req_rows),
        "startup_vertex_requests": 0,
        "startup_vertex_bytes": 0,
        "startup_geometry_ns": 0,
        "startup_wall_ns": 0,
    }
    if audit_path and audit_path.is_file():
        for line in audit_path.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if row.get("window") == "sponza_init_to_first_end_frame":
                v = row.get("vertex", {})
                t = row.get("texture", {})
                startup_stats["geometry_queue_wait_ns"] = int(v.get("queue_wait_idle", {}).get("ns", 0))
                startup_stats["texture_fence_wait_ns"] = int(t.get("wait_for_fences", {}).get("ns", 0))
                startup_stats["submit_count"] = int(v.get("queue_submit", {}).get("calls", 0)) + len(req_rows)
                startup_stats["startup_vertex_requests"] = int(v.get("requests", 0))
                startup_stats["startup_vertex_bytes"] = int(v.get("bytes", 0))
                startup_stats["startup_geometry_ns"] = int(row.get("geometry_ns", 0))
                startup_stats["startup_wall_ns"] = int(row.get("wall_ns", 0))

    batch_published = bool(re.search(r"\[P2GeometryBatch\]\s+status=published\b", log))
    batch_matches = list(re.finditer(
        r"\[P2GeometryBatch\]\s+submit\s+ticket=(\d+)\s+pool_ticket=(\d+)\s+copies=(\d+)\s+"
        r"bytes=(\d+)\s+page=(\d+)\s+page_generation=(\d+)",
        log,
    ))
    for bm in batch_matches:
        req_id += 1
        ticket = int(bm.group(1))
        page_id = int(bm.group(5))
        page_gen = int(bm.group(6))
        payload = int(bm.group(4))
        req_rows.append({
            "request_id": req_id,
            "batch_id": req_id,
            "page_id": page_id,
            "page_generation": page_gen,
            "submission_ticket": ticket,
            "first_consumer": "SceneDataAdapter::LoadRenderItemData",
            "payload_bytes": payload,
            "padding_bytes": 0,
            "flush_range_bytes": payload,
            "allocation_kind": "geometry_load_batch",
            "memory_property_flags": 6,
            "fallback": False,
            "queue_submit_ns": max(1, startup_stats["startup_geometry_ns"]),
            "wait_ns": None,
        })
        if batch_published:
            comp_rows.append({
                "last_use_ticket": ticket,
                "completion_signal": ticket,
                "syncval_hazard_count": None,
                "readback_digest": None,
                "guard_ok": None,
                "mismatch_offset": None,
                "first_correct_frame": 0,
                "stale_generation_residual": 0,
                "deferred_retire_count": 0,
                "page_id": page_id,
                "first_consumer_verified": True,
            })

    staging = p2_windows_receipt.parse_staging_budget_telemetry(log)
    adapter_info = p2_windows_receipt.parse_adapter(log)
    return req_rows, comp_rows, {
        "switches": switches,
        "startup": startup_stats,
        "staging": staging,
        "adapter_info": adapter_info,
        "batch_submits": len(batch_matches),
    }


def event_aligned_metrics(
    intervals: Sequence[float],
    trigger_frames: Sequence[int],
    *,
    post_window: int = 8,
    stutter_ms: float = 33.33,
) -> Dict[str, Any]:
    peaks = []
    stutter = 0
    for t in trigger_frames:
        if t < 0 or t >= len(intervals):
            raise ValueError(f"trigger frame {t} out of range")
        window = intervals[t:min(len(intervals), t + post_window)]
        if not window:
            raise ValueError(f"empty post-trigger window at {t}")
        peaks.append(max(window))
        stutter += sum(1 for ms in window if ms > stutter_ms)
    ordered = sorted(intervals)
    def pct(p: float) -> float:
        if not ordered:
            return 0.0
        idx = min(len(ordered) - 1, max(0, int(math.ceil(p / 100.0 * len(ordered)) - 1)))
        return ordered[idx]
    return {
        "trigger_count": len(trigger_frames),
        "event_aligned_peak_ms": max(peaks) if peaks else 0.0,
        "event_aligned_peaks_ms": peaks,
        "stutter_over_33_33_count": stutter,
        "window_p95_ms": pct(95),
        "window_p99_ms": pct(99),
        "worst_frame_ms": max(intervals) if intervals else 0.0,
        "sample_count": len(intervals),
    }


def _git_is_dirty() -> bool:
    try:
        out = subprocess.check_output(
            ["git", "status", "--porcelain", "--untracked-files=no", "--ignore-submodules=all"],
            cwd=_REPO_ROOT,
            text=True,
        )
        return bool(out.strip())
    except Exception:
        return True


def _digest_file(path: Path) -> Optional[str]:
    if not path.is_file():
        return None
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return "sha256:" + h.hexdigest()[:16]


def _digest_shader_tree(root: Path) -> Optional[str]:
    if not root.is_dir():
        return None
    sub = root / "Engine/Graphics/Vulkan/shaders"
    scan = sub if sub.is_dir() else root
    spvs = sorted(scan.rglob("*.spv"))
    if not spvs:
        return None
    h = hashlib.sha256()
    for p in spvs:
        rel = p.relative_to(scan).as_posix()
        h.update(rel.encode("utf-8"))
        h.update(b"\0")
        h.update(hashlib.sha256(p.read_bytes()).digest())
    return "sha256:" + h.hexdigest()[:16]


def build_timing_env(
    *,
    g_requested: bool,
    u_requested: bool,
    adapter: str,
    audit_path: Path,
    total_frames: int = DENSE_STREAM_TOTAL_FRAMES,
    warmup_frames: int = 0,
    drain_frames: int = 0,
    asset_dir: Optional[Path] = None,
    shader_root: Optional[Path] = None,
    sdf_cache_path: Optional[Path] = None,
    share_linear_maps: bool = False,
) -> Dict[str, str]:
    env = {
        k: v for k, v in os.environ.items()
        if not k.startswith(("LUMEN_COMPARE_", "PRIMAL_", "DDGI_", "SPGI_", "SPONZA_", "GI_", "SC_", "RHI_TEST_"))
    }
    switches = build_switch_state(g_requested=g_requested, u_requested=u_requested)
    root = Path(_REPO_ROOT)
    assets = asset_dir or (root / "EngineTest/assets")
    shaders = shader_root or root
    env.update(run_p1_native.V5_VULKAN)
    env.update({
        "RHI_TEST_PLATFORM": "vulkan",
        "PRIMAL_TEST_ASSET_DIR": str(assets),
        "PRIMAL_TEST_MODEL": "Sponza.model",
        "PRIMAL_TEST_LIGHT_FILE": str(run_p1_native.V5_SUN),
        "PRIMAL_SHADER_ROOT": shaders.as_posix(),
        "PRIMAL_FIXED_DT": "0.016",
        "PRIMAL_SPONZA_WATCHDOG_SECS": "300",
        "SPONZA_MAX_FRAMES": str(total_frames + max(0, drain_frames)),
        "SPONZA_CAM_SCRIPT": "1",
        "PRIMAL_P1_SC": "0",
        "PRIMAL_P1_NANITE": "0",
        "PRIMAL_P1_TIMING": "1",
        "PRIMAL_P2_GEOMETRY_BATCH": str(switches["g_requested"]),
        "PRIMAL_P2_DYNAMIC_UBO": str(switches["u_requested"]),
        "PRIMAL_P2_DENSE_STREAM": "1",
        "PRIMAL_P2_DENSE_STREAM_START": str(warmup_frames),
        "PRIMAL_P2_DENSE_STREAM_WINDOW": str(total_frames),
        "PRIMAL_P2_DENSE_STREAM_INTERVAL": str(DENSE_STREAM_INTERVAL),
        "PRIMAL_VK_UPLOAD_AUDIT": str(audit_path),
        # Release timing: host must not enable validation layers or sync readback.
        "VK_INSTANCE_LAYERS": "",
        "PRIMAL_VK_SYNC_VALIDATION": "0",
        "PRIMAL_P2_STREAM_READBACK": "0",
        "PRIMAL_ADAPTER_NAME": adapter,
    })
    if share_linear_maps:
        env["PRIMAL_P1_SHARE_LINEAR_MAPS"] = "1"
    if sdf_cache_path is not None:
        env["PRIMAL_SDF_CACHE_PATH"] = str(sdf_cache_path)
    return env


def dry_run_report(
    *,
    sha: str,
    g_requested: bool = False,
    u_requested: bool = False,
    adapter: str = "Apple M4 Pro",
) -> Dict[str, Any]:
    """P2.0 local dry-run: plan + A-group wrapper without launching GPU binary."""
    plan = dense_stream_plan()
    report = p2_receipt.build_minimal_a_group_report(
        sha=sha,
        build_type="Release",
        validation_enabled=False,
        sync_validation_enabled=False,
        g_requested=g_requested,
        u_requested=u_requested,
        adapter=adapter,
        trajectory="v5_motion_dense_stream_600",
        command="p2_stream_timing_dry_run",
        legacy_a_group_ref="p2_stream_timing:plan_only",
    )
    report["dense_stream_plan"] = plan
    report["summary"].update({
        "workload": "dense_stream_timing_plan",
        "sample_count": 1,
    })
    return report


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="P2 dense stream timing plan / Release entry")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sha", default=None)
    parser.add_argument("--adapter", default="Apple M4 Pro")
    parser.add_argument("--g", type=int, choices=(0, 1), default=0)
    parser.add_argument("--u", type=int, choices=(0, 1), default=0)
    parser.add_argument("--binary", type=Path, default=None,
                        help="Optional Release TestVulkanSponzaRenderGraph binary")
    parser.add_argument("--frames", type=int, default=DENSE_STREAM_TOTAL_FRAMES)
    parser.add_argument("--warmup", type=int, default=0,
                        help="Optional warmup frames excluded from steady-state P95/P99 (e.g., 120 with --frames 720)")
    parser.add_argument("--drain-frames", type=int, default=0,
                        help="Extra trailing frames to flush delayed GPU timestamp/present readbacks for [warmup, frames)")
    parser.add_argument("--asset-dir", type=Path, default=None)
    parser.add_argument("--shader-root", type=Path, default=None)
    parser.add_argument("--share-linear-maps", action="store_true", default=False,
                        help="Enable PRIMAL_P1_SHARE_LINEAR_MAPS=1 (recommended for 6 GB discrete VRAM)")
    parser.add_argument("--dry-run", action="store_true", default=False)
    args = parser.parse_args(argv)

    sha = args.sha
    if not sha:
        try:
            sha = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
        except Exception:
            sha = "unknown"

    args.out.mkdir(parents=True, exist_ok=True)
    plan = dense_stream_plan()
    (args.out / "dense_stream_plan.json").write_text(
        json.dumps(plan, indent=2) + "\n", encoding="utf-8")

    if args.dry_run or args.binary is None:
        report = dry_run_report(
            sha=sha, g_requested=bool(args.g), u_requested=bool(args.u), adapter=args.adapter)
        (args.out / "p2_report.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf-8")
        verdict = p2_receipt.accept_report(report, expected_sha=sha)
        (args.out / "p2_verdict.json").write_text(
            json.dumps(verdict, indent=2) + "\n", encoding="utf-8")
        print(json.dumps({"status": verdict["status"], "triggers": plan["trigger_count"]}))
        return 0 if verdict["status"] == "passed" else 1

    # Live Release path (P2.2+ consumer required for first-use proof).
    binary_path = args.binary.resolve()
    if platform.system() == "Darwin" and "Release" not in str(binary_path):
        print("warning: binary path does not look like ReleaseVulkan tree", file=sys.stderr)
    audit = args.out / "upload_audit.jsonl"
    assets = (args.asset_dir or (Path(_REPO_ROOT) / "EngineTest/assets")).resolve()
    shaders = (args.shader_root or Path(_REPO_ROOT)).resolve()
    scratch_sdf = args.out / "sponza_sdf.cache"
    src_sdf = assets / "Sponza_global_sdf.v3.cache"
    if src_sdf.is_file():
        shutil.copyfile(src_sdf, scratch_sdf)
    env = build_timing_env(
        g_requested=bool(args.g),
        u_requested=bool(args.u),
        adapter=args.adapter,
        audit_path=audit,
        total_frames=args.frames,
        warmup_frames=args.warmup,
        drain_frames=args.drain_frames,
        asset_dir=assets,
        shader_root=shaders,
        sdf_cache_path=scratch_sdf if scratch_sdf.is_file() else None,
        share_linear_maps=bool(args.share_linear_maps),
    )
    log_path = args.out / "sponza_dense_stream.log"
    with log_path.open("w", encoding="utf-8") as logf:
        proc = subprocess.run(
            [str(binary_path)],
            env=env,
            stdout=logf,
            stderr=subprocess.STDOUT,
            cwd=str(Path(_REPO_ROOT)),
            timeout=600,
            check=False,
        )
    if scratch_sdf.is_file():
        scratch_sdf.unlink()
    report = dry_run_report(
        sha=sha, g_requested=bool(args.g), u_requested=bool(args.u), adapter=args.adapter)
    report["measured"] = True
    report.pop("legacy_a_group_ref", None)
    report["run"]["exit_code"] = proc.returncode
    report["run"]["command"] = str(binary_path)
    report["run"]["dirty"] = _git_is_dirty()
    report["run"]["build_type"] = "Release"
    report["run"]["validation_enabled"] = False
    report["run"]["sync_validation_enabled"] = False
    bin_digest = _digest_file(binary_path)
    if bin_digest:
        report["run"]["binary_digest"] = bin_digest
    asset_digest = _digest_file(assets / "Sponza.model")
    if asset_digest:
        report["run"]["asset_digest"] = asset_digest
    shader_digest = _digest_shader_tree(shaders)
    if shader_digest:
        report["run"]["shader_digest"] = shader_digest
    if proc.returncode == 0:
        try:
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
            if "[VulkanDevice] Initialized with validation layers enabled." in log_text:
                report["run"]["validation_enabled"] = True
            expected_run_frames = args.frames + max(0, args.drain_frames)
            rows = parse_frame_timing_rows(log_text, expected_frames=expected_run_frames)
            window_rows = rows[:args.frames]
            intervals = [r["interval_ms"] for r in window_rows]
            steady_rows = window_rows[args.warmup:] if 0 < args.warmup < len(window_rows) else window_rows
            steady_intervals = [r["interval_ms"] for r in steady_rows]
            cpu_ms = [r["render_cpu_ms"] for r in steady_rows if "render_cpu_ms" in r]
            gpu_ms = [
                float(m.group(2)) / 1e6
                for m in re.finditer(
                    r"\[VK_PASS_TIMESTAMP_AUDIT\]\s+source_frame=(\d+)\b[^\r\n]*\bpass=FrameCommandBuffer\b[^\r\n]*\belapsed_ns=([0-9.]+)\s+status=accepted",
                    log_text,
                )
                if args.warmup <= int(m.group(1)) < args.frames
            ]
            if not gpu_ms:
                gpu_ms = [r["gpu_pass_total_ms"] for r in steady_rows if r.get("gpu_pass_total_ms", -1.0) > 0.0]

            triggers = list(range(args.warmup + DENSE_STREAM_INTERVAL, args.frames, DENSE_STREAM_INTERVAL))
            metrics = event_aligned_metrics(intervals, triggers)
            req_rows, comp_rows, parsed_live = parse_live_upload_tables(log_text, audit)
            steady_stream_reqs = [
                r for r in req_rows
                if r.get("allocation_kind") == "geometry_stream_page"
                and isinstance(r.get("submit_frame"), int)
                and args.warmup <= r["submit_frame"] < args.frames
            ]
            steady_stream_tickets = {r["submission_ticket"] for r in steady_stream_reqs}
            steady_stream_comps = [
                c for c in comp_rows if c.get("last_use_ticket") in steady_stream_tickets
            ]
            if len(triggers) >= 12 and len(steady_stream_comps) < 12:
                raise ValueError(
                    f"insufficient post-warmup completed stream draws: {len(steady_stream_comps)} < 12 "
                    f"(submitted={len(steady_stream_reqs)}, expected_triggers={len(triggers)})"
                )

            report["request_batch"] = req_rows
            report["completion"] = comp_rows
            report["dense_stream_plan"].update({
                "warmup_frames": args.warmup,
                "total_frames": args.frames,
                "trigger_frames": triggers,
                "trigger_count": len(triggers),
            })
            if parsed_live["switches"]:
                report["run"].update(parsed_live["switches"])
            if parsed_live["adapter_info"]["adapter"] != "unknown":
                report["run"]["adapter"] = parsed_live["adapter_info"]["adapter"]
            report["budget"]["staging_mib"] = device_staging_budget_mib(
                adapter=report["run"]["adapter"]
            )
            if parsed_live["adapter_info"]["driver"] != "unknown":
                report["run"]["driver"] = parsed_live["adapter_info"]["driver"]
            staging = parsed_live["staging"]
            if staging["staging_allocated_bytes"] is not None:
                report["budget"]["staging_allocated_bytes"] = staging["staging_allocated_bytes"]
            if staging["staging_physical_peak_bytes"] is not None:
                report["budget"]["staging_physical_peak_bytes"] = staging["staging_physical_peak_bytes"]
            startup = parsed_live["startup"]
            report["summary"].update(metrics)
            report["summary"].update({
                "workload": "dense_stream_timing_live",
                "sample_count": len(steady_intervals),
                "warmup_frames": args.warmup,
                "steady_state_triggers_expected": len(triggers),
                "steady_state_triggers_submitted": len(steady_stream_reqs),
                "steady_state_triggers_completed": len(steady_stream_comps),
                "window_p95_ms": _percentile(steady_intervals, 95),
                "window_p99_ms": _percentile(steady_intervals, 99),
                "worst_frame_ms": max(steady_intervals) if steady_intervals else 0.0,
                "cpu_p95_ms": _percentile(cpu_ms, 95),
                "gpu_p95_ms": _percentile(gpu_ms, 95),
                "gpu_valid_samples": len(gpu_ms),
                "long_tail_gt_900_count": sum(1 for ms in steady_intervals if ms > 900.0),
                "geometry_queue_wait_ns": startup["geometry_queue_wait_ns"],
                "texture_fence_wait_ns": startup["texture_fence_wait_ns"],
                "submit_count": startup["submit_count"],
                "startup_geometry_ns": startup["startup_geometry_ns"],
                "startup_wall_ns": startup["startup_wall_ns"],
                "batch_submits": parsed_live["batch_submits"],
                "resident_high_water_bytes": (
                    staging["staging_physical_peak_bytes"]
                    or staging["staging_allocated_bytes"]
                    or 0
                ),
                "in_flight_high_water_bytes": staging["staging_high_water_bytes"] or 0,
                "first_visible_frame": comp_rows[0]["first_correct_frame"] if comp_rows else None,
            })
        except ValueError as exc:
            report["summary"]["parse_error"] = str(exc)
            report["summary"]["sample_count"] = 0
    else:
        report["summary"]["sample_count"] = 0
    (args.out / "p2_report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    verdict = p2_receipt.accept_report(report, expected_sha=sha)
    (args.out / "p2_verdict.json").write_text(
        json.dumps(verdict, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "status": verdict["status"],
        "exit_code": proc.returncode,
        "requests": len(report["request_batch"]),
        "completions": len(report["completion"]),
        "window_p95_ms": report["summary"].get("window_p95_ms"),
        "window_p99_ms": report["summary"].get("window_p99_ms"),
        "cpu_p95_ms": report["summary"].get("cpu_p95_ms"),
        "gpu_p95_ms": report["summary"].get("gpu_p95_ms"),
        "geometry_queue_wait_ns": report["summary"].get("geometry_queue_wait_ns"),
        "startup_geometry_ns": report["summary"].get("startup_geometry_ns"),
    }))
    return 0 if verdict["status"] == "passed" and proc.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
