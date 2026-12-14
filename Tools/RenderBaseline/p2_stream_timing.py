#!/usr/bin/env python3
"""P2 dense geometry streaming timing plan and Release-only entry (no sync readback).

Does not rewrite p0_burst.py. P2.0 freezes the trigger sequence and report shape;
actual G-batch streaming consumer evidence is required from P2.2 onward.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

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
)
from Tools.RenderBaseline import p2_receipt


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


def parse_frame_intervals(log: str, *, expected_frames: int) -> List[float]:
    import re
    rows = re.findall(r"\[FRAME_TIMING\] ([^\r\n]+)", log)
    if len(rows) != expected_frames:
        raise ValueError(f"expected {expected_frames} FRAME_TIMING rows, got {len(rows)}")
    intervals: List[float] = []
    for i, line in enumerate(rows):
        fields = dict(part.split("=", 1) for part in line.split() if "=" in part)
        if int(fields.get("frame", -1)) != i:
            raise ValueError(f"frame index mismatch at {i}")
        ms = float(fields["interval_ms"])
        if not math.isfinite(ms) or ms < 0:
            raise ValueError(f"invalid interval_ms at frame {i}")
        intervals.append(ms)
    return intervals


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


def build_timing_env(
    *,
    g_requested: bool,
    u_requested: bool,
    adapter: str,
    audit_path: Path,
) -> Dict[str, str]:
    env = os.environ.copy()
    switches = build_switch_state(g_requested=g_requested, u_requested=u_requested)
    env.update({
        "SPONZA_MAX_FRAMES": str(DENSE_STREAM_TOTAL_FRAMES),
        "SPONZA_CAM_SCRIPT": "1",
        "PRIMAL_P2_GEOMETRY_BATCH": str(switches["g_requested"]),
        "PRIMAL_P2_DYNAMIC_UBO": str(switches["u_requested"]),
        "PRIMAL_P2_DENSE_STREAM": "1",
        "PRIMAL_P2_DENSE_STREAM_INTERVAL": str(DENSE_STREAM_INTERVAL),
        "PRIMAL_VK_UPLOAD_AUDIT": str(audit_path),
        # Release timing: host must not enable validation layers.
        "VK_INSTANCE_LAYERS": "",
        "VK_LAYER_PATH": env.get("VK_LAYER_PATH", ""),
        "PRIMAL_ADAPTER_NAME": adapter,
    })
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
    if platform.system() == "Darwin" and "Release" not in str(args.binary):
        print("warning: binary path does not look like ReleaseVulkan tree", file=sys.stderr)
    audit = args.out / "upload_audit.jsonl"
    env = build_timing_env(
        g_requested=bool(args.g), u_requested=bool(args.u),
        adapter=args.adapter, audit_path=audit)
    log_path = args.out / "sponza_dense_stream.log"
    with log_path.open("w", encoding="utf-8") as logf:
        proc = subprocess.run(
            [str(args.binary)],
            env=env,
            stdout=logf,
            stderr=subprocess.STDOUT,
            cwd=str(args.binary.parent),
            check=False,
        )
    report = dry_run_report(
        sha=sha, g_requested=bool(args.g), u_requested=bool(args.u), adapter=args.adapter)
    report["run"]["exit_code"] = proc.returncode
    report["run"]["command"] = str(args.binary)
    report["run"]["build_type"] = "Release"
    report["run"]["validation_enabled"] = False
    report["run"]["sync_validation_enabled"] = False
    if proc.returncode == 0:
        try:
            intervals = parse_frame_intervals(
                log_path.read_text(encoding="utf-8", errors="replace"),
                expected_frames=DENSE_STREAM_TOTAL_FRAMES,
            )
            metrics = event_aligned_metrics(intervals, DENSE_STREAM_TRIGGER_FRAMES)
            report["summary"].update(metrics)
            report["summary"]["workload"] = "dense_stream_timing_live"
            report["legacy_a_group_ref"] = "p2_stream_timing:live_release"
        except ValueError as exc:
            report["summary"]["parse_error"] = str(exc)
            report["summary"]["sample_count"] = 0
            report.pop("legacy_a_group_ref", None)
    else:
        report["summary"]["sample_count"] = 0
        report.pop("legacy_a_group_ref", None)
    (args.out / "p2_report.json").write_text(
        json.dumps(report, indent=2) + "\n", encoding="utf-8")
    verdict = p2_receipt.accept_report(report, expected_sha=sha)
    (args.out / "p2_verdict.json").write_text(
        json.dumps(verdict, indent=2) + "\n", encoding="utf-8")
    return 0 if verdict["status"] == "passed" and proc.returncode == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
