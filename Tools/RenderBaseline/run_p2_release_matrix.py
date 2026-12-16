#!/usr/bin/env python3
"""Cross-platform P2 Release A/A + 2-round A/B/B/A Sponza timing matrix runner.

Executes 14 live Release runs (Validation OFF, no sync readback, 120 warmup + 600 steady-state
frames, 13 post-warmup dense-stream triggers per run) on the same binary & SHA:
  - A/A calibration: aa_A1, aa_A2
  - G vs A (2-round A/B/B/A): G_r1_A, G_r1_B, G_r2_B, G_r2_A
  - U vs A (2-round A/B/B/A): U_r1_A, U_r1_B, U_r2_B, U_r2_A
  - G+U vs A (2-round A/B/B/A): GU_r1_A, GU_r1_B, GU_r2_B, GU_r2_A

Emits matrix_summary.json with raw per-run rows, §5.4 baseline diversion analysis,
and config_measurements ready for p2_windows_receipt.py / run_p2_matrix.py.
"""

from __future__ import annotations

import argparse
import json
import re
import statistics
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_REPO_ROOT = Path(__file__).resolve().parents[2]
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from Tools.RenderBaseline import p2_baseline, p2_schema

def build_schedule(abba_rounds: int = 2) -> List[Tuple[str, str, int, int]]:
    """Build A/A (2 runs) + abba_rounds full A/B/B/A rounds per candidate {G, U, G+U}."""
    rounds = max(1, int(abba_rounds))
    sched: List[Tuple[str, str, int, int]] = [
        ("AA", "aa_A1", 0, 0),
        ("AA", "aa_A2", 0, 0),
    ]
    for cfg, prefix, g_val, u_val in (("G", "G", 1, 0), ("U", "U", 0, 1), ("G+U", "GU", 1, 1)):
        for r in range(1, rounds + 1):
            sched.extend([
                (cfg, f"{prefix}_r{r}_A1", 0, 0),
                (cfg, f"{prefix}_r{r}_B1", g_val, u_val),
                (cfg, f"{prefix}_r{r}_B2", g_val, u_val),
                (cfg, f"{prefix}_r{r}_A2", 0, 0),
            ])
    return sched


def _run_one(
    *,
    group: str,
    label: str,
    g: int,
    u: int,
    sha: str,
    binary: Path,
    asset_dir: Path,
    shader_root: Path,
    out_root: Path,
    warmup: int,
    frames: int,
    drain_frames: int,
    share_linear_maps: bool,
) -> Tuple[Dict[str, Any], Dict[str, Any]]:
    out_dir = out_root / label
    out_dir.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    cmd = [
        sys.executable,
        "-B",
        str(_REPO_ROOT / "Tools/RenderBaseline/p2_stream_timing.py"),
        "--out", str(out_dir),
        "--sha", sha,
        "--binary", str(binary),
        "--asset-dir", str(asset_dir),
        "--shader-root", str(shader_root),
        "--g", str(g),
        "--u", str(u),
        "--warmup", str(warmup),
        "--frames", str(frames),
        "--drain-frames", str(drain_frames),
    ]
    if share_linear_maps:
        cmd.append("--share-linear-maps")
    proc = subprocess.run(cmd, cwd=str(_REPO_ROOT), capture_output=True, text=True, check=False)
    elapsed = time.monotonic() - t0
    report_path = out_dir / "p2_report.json"
    verdict_path = out_dir / "p2_verdict.json"
    log_path = out_dir / "sponza_dense_stream.log"
    report = json.loads(report_path.read_text(encoding="utf-8")) if report_path.is_file() else {}
    verdict = json.loads(verdict_path.read_text(encoding="utf-8")) if verdict_path.is_file() else {
        "status": "rejected",
        "rejection_reasons": [f"missing_verdict_rc={proc.returncode}"],
    }
    log_text = log_path.read_text(encoding="utf-8", errors="replace") if log_path.is_file() else ""
    bm = re.search(
        r"\[VulkanStagingAllocator\]\s+batch_complete\s+borrowed_ring=(\d+)\s+batch_bytes=(\d+)",
        log_text,
    )
    s = report.get("summary", {})
    b = report.get("budget", {})
    r = report.get("run", {})
    row = {
        "group": group,
        "label": label,
        "g": g,
        "u": u,
        "g_effective": r.get("g_effective"),
        "u_effective": r.get("u_effective"),
        "sha": r.get("sha"),
        "dirty": r.get("dirty"),
        "adapter": r.get("adapter"),
        "driver": r.get("driver"),
        "validation_enabled": r.get("validation_enabled"),
        "exit_code": proc.returncode,
        "verdict": verdict.get("status", "rejected"),
        "rejection_reasons": verdict.get("rejection_reasons", []),
        "elapsed_s": round(elapsed, 2),
        "sample_count": s.get("sample_count"),
        "steady_triggers_completed": s.get("steady_state_triggers_completed"),
        "window_p95_ms": s.get("window_p95_ms"),
        "window_p99_ms": s.get("window_p99_ms"),
        "worst_frame_ms": s.get("worst_frame_ms"),
        "event_aligned_peak_ms": s.get("event_aligned_peak_ms"),
        "stutter_over_33_33_count": s.get("stutter_over_33_33_count"),
        "cpu_p95_ms": s.get("cpu_p95_ms"),
        "gpu_p95_ms": s.get("gpu_p95_ms"),
        "gpu_valid_samples": s.get("gpu_valid_samples"),
        "long_tail_gt_900_count": s.get("long_tail_gt_900_count"),
        "geometry_queue_wait_ns": s.get("geometry_queue_wait_ns"),
        "startup_geometry_ns": s.get("startup_geometry_ns"),
        "batch_submits": s.get("batch_submits"),
        "staging_mib": b.get("staging_mib"),
        "staging_allocated_bytes": b.get("staging_allocated_bytes"),
        "staging_physical_peak_bytes": b.get("staging_physical_peak_bytes"),
        "in_flight_high_water_bytes": s.get("in_flight_high_water_bytes"),
        "borrowed_ring": int(bm.group(1)) if bm else None,
        "batch_bytes": int(bm.group(2)) if bm else None,
        "binary_digest": r.get("binary_digest"),
        "shader_digest": r.get("shader_digest"),
        "asset_digest": r.get("asset_digest"),
    }
    gpu_val = row["gpu_p95_ms"] if isinstance(row["gpu_p95_ms"], (int, float)) else -1.0
    win_val = row["window_p95_ms"] if isinstance(row["window_p95_ms"], (int, float)) else -1.0
    cpu_val = row["cpu_p95_ms"] if isinstance(row["cpu_p95_ms"], (int, float)) else -1.0
    print(
        f"[{label:7s}] g={g} u={u} verdict={row['verdict']} dirty={row['dirty']} "
        f"val={row['validation_enabled']} gpu_p95={gpu_val:.3f}ms "
        f"win_p95={win_val:.3f}ms cpu_p95={cpu_val:.3f}ms "
        f"wait_ns={row['geometry_queue_wait_ns']} peak_mib={(row['staging_physical_peak_bytes'] or 0)/(1<<20):.1f} "
        f"borrow={row['borrowed_ring']} lt900={row['long_tail_gt_900_count']} ({elapsed:.1f}s)",
        flush=True,
    )
    if row["verdict"] != "passed":
        print(f"  stderr/reasons: {row['rejection_reasons']} stderr={proc.stderr.strip()[:240]}", flush=True)
    return row, report


def _mean_or_zero(rows: List[Dict[str, Any]], key: str) -> float:
    vals = [float(r[key]) for r in rows if isinstance(r.get(key), (int, float))]
    return statistics.mean(vals) if vals else 0.0


def _build_config_measurement(
    cfg: str,
    reports: List[Dict[str, Any]],
    rows: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """Build a run_p2_matrix.build_config_report-compatible measurement block from real runs."""
    base = reports[0]
    req_batch = list(base.get("request_batch", []))
    completion = list(base.get("completion", []))
    summary = dict(base.get("summary", {}))
    summary["sample_count"] = sum(int(r.get("sample_count") or 0) for r in rows)
    summary["window_p95_ms"] = _mean_or_zero(rows, "window_p95_ms")
    summary["window_p99_ms"] = _mean_or_zero(rows, "window_p99_ms")
    summary["worst_frame_ms"] = max((float(r.get("worst_frame_ms") or 0.0) for r in rows), default=0.0)
    summary["cpu_p95_ms"] = _mean_or_zero(rows, "cpu_p95_ms")
    summary["gpu_p95_ms"] = _mean_or_zero(rows, "gpu_p95_ms")
    summary["geometry_queue_wait_ns"] = int(round(_mean_or_zero(rows, "geometry_queue_wait_ns")))
    summary["startup_geometry_ns"] = int(round(_mean_or_zero(rows, "startup_geometry_ns")))
    summary["long_tail_gt_900_count"] = max((int(r.get("long_tail_gt_900_count") or 0) for r in rows), default=0)
    summary["run_labels"] = [r["label"] for r in rows]
    summary["matrix_config"] = cfg
    budget = dict(base.get("budget", {}))
    peaks = [int(r["staging_physical_peak_bytes"]) for r in rows if r.get("staging_physical_peak_bytes") is not None]
    if peaks:
        budget["staging_physical_peak_bytes"] = max(peaks)
    allocs = [int(r["staging_allocated_bytes"]) for r in rows if r.get("staging_allocated_bytes") is not None]
    if allocs:
        budget["staging_allocated_bytes"] = max(allocs)
    return {
        "run": dict(base.get("run", {})),
        "budget": budget,
        "request_batch": req_batch,
        "completion": completion,
        "summary": summary,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run P2 Release A/A + 2-round A/B/B/A Sponza matrix")
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--asset-dir", type=Path, required=True)
    parser.add_argument("--shader-root", type=Path, default=_REPO_ROOT)
    parser.add_argument("--sha", default="")
    parser.add_argument("--warmup", type=int, default=120)
    parser.add_argument("--frames", type=int, default=720)
    parser.add_argument("--drain-frames", type=int, default=8,
                        help="Trailing frames to flush delayed GPU timestamp readbacks for exact [warmup, frames)")
    parser.add_argument("--abba-rounds", type=int, default=2,
                        help="Full A/B/B/A rounds per candidate {G, U, G+U} (P2 §5.1 default: 2)")
    parser.add_argument("--prewarm-frames", type=int, default=0,
                        help="Optional untimed A-config thermal prewarm run before aa_A1 (e.g. 240)")
    parser.add_argument("--share-linear-maps", action="store_true", default=False)
    args = parser.parse_args(argv)

    sha = args.sha or subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=str(_REPO_ROOT), text=True
    ).strip()
    binary = args.binary.resolve()
    asset_dir = args.asset_dir.resolve()
    shader_root = args.shader_root.resolve()
    out_root = args.out.resolve()
    out_root.mkdir(parents=True, exist_ok=True)

    if args.prewarm_frames > 0:
        print(f"[prewarm] untimed thermal stabilization run ({args.prewarm_frames} frames)...", flush=True)
        _run_one(
            group="PREWARM",
            label="prewarm_A",
            g=0,
            u=0,
            sha=sha,
            binary=binary,
            asset_dir=asset_dir,
            shader_root=shader_root,
            out_root=out_root,
            warmup=min(60, args.prewarm_frames // 2),
            frames=args.prewarm_frames,
            drain_frames=0,
            share_linear_maps=bool(args.share_linear_maps),
        )

    schedule = build_schedule(args.abba_rounds)
    rows: List[Dict[str, Any]] = []
    reports_by_label: Dict[str, Dict[str, Any]] = {}
    for group, label, g, u in schedule:
        row, rep = _run_one(
            group=group,
            label=label,
            g=g,
            u=u,
            sha=sha,
            binary=binary,
            asset_dir=asset_dir,
            shader_root=shader_root,
            out_root=out_root,
            warmup=args.warmup,
            frames=args.frames,
            drain_frames=args.drain_frames,
            share_linear_maps=bool(args.share_linear_maps),
        )
        rows.append(row)
        reports_by_label[label] = rep

    by_label = {r["label"]: r for r in rows}
    aa1, aa2 = by_label["aa_A1"], by_label["aa_A2"]
    adapter = next((r["adapter"] for r in rows if r.get("adapter") and r["adapter"] != "unknown"), "unknown")
    driver = next((r["driver"] for r in rows if r.get("driver") and r["driver"] != "unknown"), "unknown")
    budget_mib = p2_schema.device_staging_budget_mib(adapter=adapter)
    budget_bytes = budget_mib * 1024 * 1024

    all_passed = all(r["verdict"] == "passed" and r["exit_code"] == 0 for r in rows)
    comparisons: Dict[str, Any] = {}
    if all_passed:
        for cfg in ("G", "U", "G+U"):
            a_runs = [r for r in rows if r["group"] == cfg and r["g"] == 0 and r["u"] == 0]
            b_runs = [r for r in rows if r["group"] == cfg and (r["g"] != 0 or r["u"] != 0)]
            a_gpu = _mean_or_zero(a_runs, "gpu_p95_ms")
            b_gpu = _mean_or_zero(b_runs, "gpu_p95_ms")
            a_win = _mean_or_zero(a_runs, "window_p95_ms")
            b_win = _mean_or_zero(b_runs, "window_p95_ms")
            a_cpu = _mean_or_zero(a_runs, "cpu_p95_ms")
            b_cpu = _mean_or_zero(b_runs, "cpu_p95_ms")
            a_wait = _mean_or_zero(a_runs, "geometry_queue_wait_ns")
            b_wait = _mean_or_zero(b_runs, "geometry_queue_wait_ns")
            a_geom = _mean_or_zero(a_runs, "startup_geometry_ns")
            b_geom = _mean_or_zero(b_runs, "startup_geometry_ns")
            a_lt = max(int(r.get("long_tail_gt_900_count") or 0) for r in a_runs)
            b_lt = max(int(r.get("long_tail_gt_900_count") or 0) for r in b_runs)

            comparisons[cfg] = {
                "gpu_p95_diversion": p2_baseline.evaluate_baseline_diversion(
                    a_gpu_p95_ms=a_gpu,
                    b_gpu_p95_ms=b_gpu,
                    aa_a1_ms=float(aa1["gpu_p95_ms"]),
                    aa_a2_ms=float(aa2["gpu_p95_ms"]),
                    a_long_tail_gt_900=a_lt,
                    b_long_tail_gt_900=b_lt,
                ),
                "window_p95_diversion": p2_baseline.evaluate_baseline_diversion(
                    a_gpu_p95_ms=a_win,
                    b_gpu_p95_ms=b_win,
                    aa_a1_ms=float(aa1["window_p95_ms"]),
                    aa_a2_ms=float(aa2["window_p95_ms"]),
                    a_long_tail_gt_900=a_lt,
                    b_long_tail_gt_900=b_lt,
                ),
                "cpu_p95_a_ms": a_cpu,
                "cpu_p95_b_ms": b_cpu,
                "cpu_p95_delta_ms": b_cpu - a_cpu,
                "geometry_queue_wait_a_ns": a_wait,
                "geometry_queue_wait_b_ns": b_wait,
                "geometry_queue_wait_improvement": p2_baseline.relative_improvement(a_wait, b_wait),
                "startup_geometry_a_ns": a_geom,
                "startup_geometry_b_ns": b_geom,
                "startup_geometry_improvement": p2_baseline.relative_improvement(a_geom, b_geom),
                "a_runs": [r["label"] for r in a_runs],
                "b_runs": [r["label"] for r in b_runs],
            }

    config_measurements: Dict[str, Any] = {}
    if all_passed:
        config_measurements["A"] = _build_config_measurement(
            "A", [reports_by_label["aa_A1"], reports_by_label["aa_A2"]], [aa1, aa2]
        )
        for cfg in ("G", "U", "G+U"):
            b_rows = [r for r in rows if r["group"] == cfg and (r["g"] != 0 or r["u"] != 0)]
            config_measurements[cfg] = _build_config_measurement(
                cfg, [reports_by_label[r["label"]] for r in b_rows], b_rows
            )

    max_peak = max((int(r["staging_physical_peak_bytes"] or 0) for r in rows), default=0)
    min_gpu_samples = min((int(r["gpu_valid_samples"] or 0) for r in rows), default=0)
    summary = {
        "sha": sha,
        "adapter": adapter,
        "driver": driver,
        "build_type": "Release",
        "validation_enabled": False,
        "share_linear_maps": bool(args.share_linear_maps),
        "thermal_prewarm_frames": int(args.prewarm_frames),
        "abba_rounds": max(1, int(args.abba_rounds)),
        "drain_frames": max(0, int(args.drain_frames)),
        "warmup_frames": args.warmup,
        "total_frames": args.frames,
        "steady_state_frames": max(0, args.frames - args.warmup),
        "min_gpu_valid_samples": min_gpu_samples,
        "total_runs": len(rows),
        "all_verdicts_passed": all_passed,
        "all_clean_dirty_false": all(r["dirty"] is False for r in rows),
        "all_validation_off": all(r["validation_enabled"] is False for r in rows),
        "staging_budget_mib": budget_mib,
        "max_physical_staging_peak_bytes": max_peak,
        "physical_staging_within_budget": (max_peak > 0 and max_peak <= budget_bytes),
        "aa_calibration": {
            "a1_gpu_p95_ms": aa1.get("gpu_p95_ms"),
            "a2_gpu_p95_ms": aa2.get("gpu_p95_ms"),
            "gpu_p95_swing_ms": (
                p2_baseline.aa_swing_ms(aa1["gpu_p95_ms"], aa2["gpu_p95_ms"])
                if all_passed else None
            ),
            "a1_window_p95_ms": aa1.get("window_p95_ms"),
            "a2_window_p95_ms": aa2.get("window_p95_ms"),
            "window_p95_swing_ms": (
                p2_baseline.aa_swing_ms(aa1["window_p95_ms"], aa2["window_p95_ms"])
                if all_passed else None
            ),
        },
        "comparisons": comparisons,
        "config_measurements": config_measurements,
        "runs": rows,
    }
    out_file = out_root / "matrix_summary.json"
    out_file.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {out_file} (all_passed={all_passed}, max_peak_mib={max_peak/(1<<20):.1f}/{budget_mib})", flush=True)
    return 0 if (all_passed and summary["physical_staging_within_budget"]) else 1


if __name__ == "__main__":
    raise SystemExit(main())
