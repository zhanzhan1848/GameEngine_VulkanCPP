#!/usr/bin/env python3
"""P2.4 same-SHA A/G/U/G+U matrix harness with honest pending hardware markers."""

from __future__ import annotations

import argparse
import json
import platform
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline import p2_baseline, p2_receipt
from Tools.RenderBaseline.p2_schema import P2_PHASE, P2_SCHEMA_VERSION, build_switch_state

CONFIGS = ("A", "G", "U", "G+U")
POLICY_PATH = Path("Tools/RenderBaseline/fixtures/p2_default_policy.json")


def _git_sha() -> str:
    try:
        return subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return "unknown"


def _git_dirty() -> bool:
    try:
        out = subprocess.check_output(["git", "status", "--porcelain"], text=True)
        return bool(out.strip())
    except Exception:
        return True


def load_default_policy(path: Path = POLICY_PATH) -> Dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def config_switches(config: str) -> Dict[str, int]:
    if config == "A":
        return build_switch_state(g_requested=False, u_requested=False)
    if config == "G":
        return build_switch_state(g_requested=True, u_requested=False, g_implemented=True)
    if config == "U":
        return build_switch_state(g_requested=False, u_requested=True, u_implemented=True)
    if config == "G+U":
        return build_switch_state(g_requested=True, u_requested=True, g_implemented=True, u_implemented=True)
    raise ValueError(f"unknown config {config!r}")


def timing_schedule() -> Dict[str, Any]:
    return {
        "build_type": "Release",
        "validation_enabled": False,
        "sync_validation_enabled": False,
        "aa_pairs": 2,
        "abba_rounds": 2,
        "sequence": ["A", "A", "A", "B", "B", "A", "A", "B", "B", "A"],
        "configs": list(CONFIGS),
        "note": "B is the candidate under test (G, U, or G+U). Samples may be pending.",
    }


def pending_markers_for_adapter(adapter: str, *, have_non_coherent_evidence: bool) -> List[str]:
    pending: List[str] = []
    name = (adapter or "").lower()
    if "1060" in name or "windows" in name or platform.system().lower() == "windows":
        if "apple" not in name and "m4" not in name:
            pending.append("pending_windows_gtx1060")
    if not have_non_coherent_evidence:
        # Never waive non-coherent evidence on any OS (including Windows).
        pending.append("pending_non_coherent")
    return pending


def build_config_report(
    *,
    sha: str,
    dirty: bool,
    config: str,
    adapter: str,
    driver: str,
    command: str,
    exit_code: int = 0,
    sample_count: int = 1,
    pending: Optional[Sequence[str]] = None,
    measured: bool = False,
    measurement: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    switches = config_switches(config)
    # Dry-run / pending: do not claim live effective on hardware we did not run.
    if not measured:
        switches = {
            **switches,
            "g_effective": 0,
            "u_effective": 0,
        }
    pending_list = list(pending or [])
    legacy_ref: Optional[str] = None if measured else f"p2_matrix:{config}:dry_run"
    report = p2_receipt.build_minimal_a_group_report(
        sha=sha,
        build_type="Release",
        validation_enabled=False,
        sync_validation_enabled=False,
        g_requested=bool(switches["g_requested"]),
        u_requested=bool(switches["u_requested"]),
        adapter=adapter,
        driver=driver,
        trajectory="v5_motion_600_matrix",
        command=command,
        exit_code=exit_code,
        legacy_a_group_ref=legacy_ref,
        discrete_6gb=("1060" in adapter.lower()),
    )
    if legacy_ref is None:
        report.pop("legacy_a_group_ref", None)
    report["run"]["dirty"] = dirty
    report["run"]["g_effective"] = switches["g_effective"]
    report["run"]["u_effective"] = switches["u_effective"]
    report["run"]["matrix_config"] = config
    report["summary"]["workload"] = f"matrix_{config}"
    report["summary"]["sample_count"] = sample_count
    if measurement:
        if "run" in measurement and isinstance(measurement["run"], dict):
            report["run"].update(measurement["run"])
        if "budget" in measurement and isinstance(measurement["budget"], dict):
            report["budget"].update(measurement["budget"])
        if "request_batch" in measurement and isinstance(measurement["request_batch"], list):
            report["request_batch"] = measurement["request_batch"]
        if "completion" in measurement and isinstance(measurement["completion"], list):
            report["completion"] = measurement["completion"]
        if "summary" in measurement and isinstance(measurement["summary"], dict):
            report["summary"].update(measurement["summary"])
    report["pending"] = pending_list
    report["measured"] = measured
    report["timing_schedule"] = timing_schedule()
    return report


def build_matrix(
    *,
    sha: str,
    dirty: bool,
    adapter: str,
    driver: str,
    have_non_coherent_evidence: bool = False,
    measured_configs: Optional[Sequence[str]] = None,
    measurements: Optional[Dict[str, Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    measured_set = set(measured_configs or ())
    meas_map = measurements or {}
    pending_base = pending_markers_for_adapter(
        adapter, have_non_coherent_evidence=have_non_coherent_evidence)
    if set(CONFIGS) - measured_set and "pending_release_timing_samples" not in pending_base:
        pending_base.append("pending_release_timing_samples")
    policy = load_default_policy()
    reports = []
    for config in CONFIGS:
        measured = config in measured_set
        pending = [p for p in pending_base if p != "pending_release_timing_samples"]
        if not measured:
            pending.append("pending_release_timing_samples")
        cfg_meas = meas_map.get(config)
        reports.append(
            build_config_report(
                sha=sha,
                dirty=dirty,
                config=config,
                adapter=adapter,
                driver=driver,
                command=f"run_p2_matrix:{config}",
                measured=measured,
                pending=pending,
                sample_count=(
                    int(cfg_meas["summary"]["sample_count"])
                    if (cfg_meas and isinstance(cfg_meas.get("summary"), dict)
                        and isinstance(cfg_meas["summary"].get("sample_count"), int))
                    else (0 if measured else 1)
                ),
                measurement=cfg_meas,
            )
        )
    # Keep dry-run reports acceptable: sample_count stays 1 via legacy_a_group_ref.
    agg = p2_receipt.aggregate_p2_reports(reports, expected_sha=sha)
    diversion_example = p2_baseline.evaluate_baseline_diversion(
        a_gpu_p95_ms=33.34,
        b_gpu_p95_ms=33.40,
        aa_a1_ms=33.20,
        aa_a2_ms=33.50,
        a_long_tail_gt_900=1,
        b_long_tail_gt_900=1,
    )
    return {
        "schema_version": P2_SCHEMA_VERSION,
        "phase": P2_PHASE,
        "milestone": "P2.4",
        "sha": sha,
        "dirty": dirty,
        "adapter": adapter,
        "driver": driver,
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "default_policy": policy,
        "pending": pending_base,
        "aggregate": agg,
        "reports": reports,
        "baseline_diversion_example": diversion_example,
        "honesty": {
            "unified_memory_cannot_sign_non_coherent": True,
            "windows_gtx1060_required_for_discrete_signoff": True,
            "fake_hardware_forbidden": True,
        },
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="P2.4 same-SHA matrix dry-run / receipt builder")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--sha", default=None)
    parser.add_argument("--adapter", default="Apple M4 Pro")
    parser.add_argument("--driver", default="MoltenVK")
    parser.add_argument("--non-coherent-evidence", action="store_true")
    parser.add_argument("--measured", default="", help="Comma list of measured configs among A,G,U,G+U")
    args = parser.parse_args(argv)

    sha = args.sha or _git_sha()
    dirty = _git_dirty()
    measured = [c.strip() for c in args.measured.split(",") if c.strip()]
    for c in measured:
        if c not in CONFIGS:
            print(f"unknown measured config {c}", file=sys.stderr)
            return 2

    matrix = build_matrix(
        sha=sha,
        dirty=dirty,
        adapter=args.adapter,
        driver=args.driver,
        have_non_coherent_evidence=args.non_coherent_evidence,
        measured_configs=measured,
    )
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / "p2_matrix.json").write_text(json.dumps(matrix, indent=2) + "\n", encoding="utf-8")
    (args.out / "p2_default_policy.json").write_text(
        json.dumps(matrix["default_policy"], indent=2) + "\n", encoding="utf-8")
    summary = {
        "status": matrix["aggregate"]["status"],
        "sha": sha,
        "pending": matrix["pending"],
        "configs": [r["run"]["matrix_config"] for r in matrix["reports"]],
    }
    (args.out / "p2_matrix_summary.json").write_text(
        json.dumps(summary, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary))
    return 0 if summary["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
