#!/usr/bin/env python3
"""Build P2 Windows GPU receipt from real ctest logs + adapter probe (no placeholders)."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline import p2_schema, run_p2_matrix
from Tools.RenderBaseline.schema import MetricStatus, build_metric

_REQUIRED_TESTS = (
    "UnitP2GeometryPagePool",
    "UnitP2GeometryLoadBatch",
    "UnitP2DynamicUbo",
    "TestVulkanStagingUpload",
    "TestVulkanP2StreamDraw",
    "TestVulkanP2DynamicUbo",
)


def _fp(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()[:16]


def parse_adapter(probe_text: str) -> Dict[str, str]:
    adapter = "unknown"
    driver = "unknown"
    # UnitVulkanOffscreenSmoke / VulkanDevice lines
    m = re.search(r"Picked physical device:\s*([^\r\n]+)", probe_text)
    if m:
        adapter = m.group(1).strip()
    m = re.search(r'"adapter"\s*:\s*"([^"]+)"', probe_text)
    if m:
        adapter = m.group(1).strip()
    m = re.search(r"Driver:\s*([^\r\n]+)", probe_text)
    if m:
        driver = m.group(1).strip()
    m = re.search(r'"driver"\s*:\s*"([^"]+)"', probe_text)
    if m:
        driver = m.group(1).strip()
    return {"adapter": adapter, "driver": driver}


def non_coherent_evidence(text: str) -> bool:
    """True only when logs prove a real HOST_VISIBLE && !HOST_COHERENT flush+readback passed."""
    # Prefer the structured probe line emitted by TestVulkanStagingUpload.
    m = re.search(
        r"\[P2NonCoherent\]\s+status=verified\b[^\r\n]*memory_property_flags=(0x[0-9a-fA-F]+|\d+)",
        text,
    )
    if m:
        flags = int(m.group(1), 0)
        # VK_MEMORY_PROPERTY_HOST_VISIBLE_BIT = 0x2, VK_MEMORY_PROPERTY_HOST_COHERENT_BIT = 0x4
        return bool(flags & 0x2) and not bool(flags & 0x4)
    # Reject explicit negative probe reports.
    if re.search(r"\[P2NonCoherent\]\s+status=(unavailable|skipped|failed)\b", text):
        return False
    return False


def parse_staging_budget_telemetry(text: str) -> Dict[str, Optional[int]]:
    """Extract real allocated staging pool bytes, ring high-water, and physical peak bytes."""
    allocated: Optional[int] = None
    high_water: Optional[int] = None
    physical_peak: Optional[int] = None
    for m in re.finditer(r"staging_total_bytes=(\d+)", text):
        val = int(m.group(1))
        allocated = val if allocated is None else max(allocated, val)
    for m in re.finditer(r"staging_high_water_bytes=(\d+)", text):
        val = int(m.group(1))
        high_water = val if high_water is None else max(high_water, val)
    for m in re.finditer(r"staging_physical_peak_bytes=(\d+)", text):
        val = int(m.group(1))
        physical_peak = val if physical_peak is None else max(physical_peak, val)
    return {
        "staging_allocated_bytes": allocated,
        "staging_high_water_bytes": high_water,
        "staging_physical_peak_bytes": physical_peak,
    }


def parse_non_coherent_probe(text: str) -> Dict[str, Any]:
    m = re.search(r"\[P2NonCoherent\]\s+([^\r\n]+)", text)
    if not m:
        return {"status": "unobserved", "non_coherent_heap_count": None, "memory_property_flags": None}
    fields: Dict[str, str] = {}
    for part in m.group(1).split():
        if "=" in part:
            k, v = part.split("=", 1)
            fields[k] = v
    heap_count = int(fields["non_coherent_heap_count"]) if "non_coherent_heap_count" in fields and fields["non_coherent_heap_count"].isdigit() else None
    flags = int(fields["memory_property_flags"], 0) if "memory_property_flags" in fields else None
    return {
        "status": fields.get("status", "unobserved"),
        "non_coherent_heap_count": heap_count,
        "memory_property_flags": flags,
    }


def load_test_results(results_dir: Path) -> Dict[str, bool]:
    out: Dict[str, bool] = {}
    summary = results_dir / "ctest-summary.json"
    if summary.is_file():
        data = json.loads(summary.read_text(encoding="utf-8-sig"))
        for name, ok in data.get("tests", {}).items():
            out[name] = bool(ok)
    for name in _REQUIRED_TESTS:
        log = results_dir / f"{name}.log"
        if name in out:
            continue
        if not log.is_file():
            out[name] = False
            continue
        text = log.read_text(encoding="utf-8-sig", errors="replace")
        out[name] = bool(re.search(rf"{re.escape(name)}[^\n]*Passed|{re.escape(name)}:\s*OK|ALL PASSED", text))
    return out


def build_receipt(
    *,
    sha: str,
    results_dir: Path,
    probe_path: Optional[Path],
    run_id: str = "",
    timing_measurements: Optional[Dict[str, Dict[str, Any]]] = None,
    timing_matrix: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    probe_text = ""
    if probe_path and probe_path.is_file():
        probe_text = probe_path.read_text(encoding="utf-8-sig", errors="replace")
    adapter_info = parse_adapter(probe_text)
    tests = load_test_results(results_dir)
    log_chunks: list[str] = []
    for n in _REQUIRED_TESTS:
        for suffix in (".log", ".stdout.log"):
            path = results_dir / f"{n}{suffix}"
            if path.is_file():
                log_chunks.append(path.read_text(encoding="utf-8-sig", errors="replace"))
    bundle = results_dir / "probe-bundle.log"
    if bundle.is_file():
        log_chunks.append(bundle.read_text(encoding="utf-8-sig", errors="replace"))
    log_chunks.append(probe_text)
    all_logs = "\n".join(log_chunks)
    have_nc = non_coherent_evidence(all_logs)
    nc_probe = parse_non_coherent_probe(all_logs)
    staging_telemetry = parse_staging_budget_telemetry(all_logs)
    budget_mib = p2_schema.device_staging_budget_mib(adapter=adapter_info["adapter"])
    budget_bytes = budget_mib * 1024 * 1024

    timing_matrix_invalid_reasons: list[str] = []
    timing_samples_present = False
    if timing_matrix is not None:
        tm_peak = timing_matrix.get("max_physical_staging_peak_bytes")
        if isinstance(tm_peak, int) and tm_peak > 0:
            cur_peak = staging_telemetry["staging_physical_peak_bytes"]
            staging_telemetry["staging_physical_peak_bytes"] = (
                tm_peak if cur_peak is None else max(cur_peak, tm_peak)
            )
        if timing_matrix.get("sha") != sha:
            timing_matrix_invalid_reasons.append(f"timing_matrix_sha_mismatch:{timing_matrix.get('sha')}")
        if timing_matrix.get("all_verdicts_passed") is not True:
            timing_matrix_invalid_reasons.append("timing_matrix_verdicts_failed")
        if timing_matrix.get("all_validation_off") is not True:
            timing_matrix_invalid_reasons.append("timing_matrix_validation_enabled")
        comparisons = timing_matrix.get("comparisons") or {}
        for cfg in ("G", "U", "G+U"):
            div = (comparisons.get(cfg) or {}).get("gpu_p95_diversion") or {}
            if not div or div.get("p2_introduces_regression") is not False:
                timing_matrix_invalid_reasons.append(f"timing_matrix_regression:{cfg}")
        cfg_meas = timing_matrix.get("config_measurements") or {}
        if set(run_p2_matrix.CONFIGS).issubset(cfg_meas.keys()):
            if (
                timing_matrix.get("sha") == sha
                and timing_matrix.get("all_verdicts_passed") is True
                and timing_matrix.get("all_validation_off") is True
            ):
                timing_measurements = cfg_meas
                timing_samples_present = True
        elif not timing_matrix_invalid_reasons:
            timing_matrix_invalid_reasons.append("timing_matrix_missing_configs")

    budget_exceeded = (
        staging_telemetry["staging_allocated_bytes"] is not None
        and staging_telemetry["staging_allocated_bytes"] > budget_bytes
    ) or (
        staging_telemetry["staging_high_water_bytes"] is not None
        and staging_telemetry["staging_high_water_bytes"] > budget_bytes
    ) or (
        staging_telemetry["staging_physical_peak_bytes"] is not None
        and staging_telemetry["staging_physical_peak_bytes"] > budget_bytes
    )

    nc_probe_failed = nc_probe.get("status") in ("allocation_failed", "quarantined", "failed")
    failed = [n for n, ok in tests.items() if not ok]
    unit_hardware_ok = (
        not failed
        and not budget_exceeded
        and not nc_probe_failed
        and adapter_info["adapter"] not in ("", "unknown", "pending_hardware")
    )
    hardware_ok = unit_hardware_ok and not timing_matrix_invalid_reasons

    pending = run_p2_matrix.pending_markers_for_adapter(
        adapter_info["adapter"], have_non_coherent_evidence=have_nc)
    # If we actually executed on Windows hardware successfully, drop the windows pending tag.
    if unit_hardware_ok and "pending_windows_gtx1060" in pending:
        # Keep marker only when adapter is clearly not a discrete Windows GPU.
        name = adapter_info["adapter"].lower()
        if any(k in name for k in ("nvidia", "geforce", "radeon", "intel", "1060", "rtx", "gtx")):
            pending = [p for p in pending if p != "pending_windows_gtx1060"]

    # Never claim A/G/U/G+U Release timing was measured from unit/pilot ctests alone.
    measured = sorted(timing_measurements.keys()) if ((unit_hardware_ok or timing_samples_present) and timing_measurements) else []
    if set(run_p2_matrix.CONFIGS) - set(measured) and "pending_release_timing_samples" not in pending:
        pending.append("pending_release_timing_samples")
    if not have_nc and "pending_non_coherent" not in pending:
        pending.append("pending_non_coherent")

    matrix = run_p2_matrix.build_matrix(
        sha=sha,
        dirty=False,
        adapter=adapter_info["adapter"],
        driver=adapter_info["driver"],
        have_non_coherent_evidence=have_nc,
        measured_configs=measured,
        measurements=timing_measurements,
    )
    matrix["pending"] = pending
    matrix["windows_tests"] = tests
    matrix["non_coherent_evidence"] = have_nc
    matrix["non_coherent_probe"] = nc_probe
    matrix["staging_budget_mib"] = budget_mib
    matrix["staging_telemetry"] = staging_telemetry

    matrix_ok = matrix["aggregate"]["status"] == "passed"
    status = "passed" if (hardware_ok and matrix_ok) else "failed"
    fp_src = results_dir / "ctest-summary.json"
    fp = _fp(fp_src) if fp_src.is_file() else "sha256:" + hashlib.sha256(
        json.dumps(tests, sort_keys=True).encode()).hexdigest()[:16]

    have_release_timing = bool(measured) and matrix_ok
    metrics = [
        build_metric(
            metric="p2_release_timing_or_skip_reason",
            unit="count",
            source="p2_windows_receipt.py",
            sample_count=len(measured) if have_release_timing else 0,
            statistic="count",
            value=float(len(measured)) if have_release_timing else None,
            status=(
                MetricStatus.OK if have_release_timing
                else (MetricStatus.INVALID_SAMPLE if not hardware_ok else MetricStatus.NOT_INSTRUMENTED)
            ),
            reason=(
                "" if have_release_timing
                else (
                    f"failed_tests={failed}; budget_exceeded={budget_exceeded}; pending={pending}"
                    if not hardware_ok
                    else "pending_release_timing_samples"
                )
            ),
        ),
        build_metric(
            metric="p2_windows_required_tests_passed",
            unit="count",
            source="ctest",
            sample_count=len(_REQUIRED_TESTS),
            statistic="count",
            value=float(sum(1 for n in _REQUIRED_TESTS if tests.get(n))),
            status=MetricStatus.OK if not failed else MetricStatus.INVALID_SAMPLE,
        ),
        build_metric(
            metric="p2_staging_budget_ok",
            unit="count",
            source="p2_windows_receipt.py",
            sample_count=1 if staging_telemetry["staging_allocated_bytes"] is not None else 0,
            statistic="count",
            value=0.0 if budget_exceeded else (1.0 if staging_telemetry["staging_allocated_bytes"] is not None else None),
            status=(
                MetricStatus.INVALID_SAMPLE if budget_exceeded
                else (MetricStatus.OK if staging_telemetry["staging_allocated_bytes"] is not None else MetricStatus.NOT_INSTRUMENTED)
            ),
            reason=(
                f"staging_budget_exceeded: allocated={staging_telemetry['staging_allocated_bytes']} > {budget_bytes}"
                if budget_exceeded
                else ("" if staging_telemetry["staging_allocated_bytes"] is not None else "staging_bytes_unobserved")
            ),
        ),
    ]
    if not have_nc or "pending_non_coherent" in pending:
        nc_status = (
            MetricStatus.INVALID_SAMPLE
            if nc_probe_failed
            else (
                MetricStatus.UNSUPPORTED
                if nc_probe.get("status") == "unavailable"
                else MetricStatus.NOT_INSTRUMENTED
            )
        )
        metrics.append(build_metric(
            metric="p2_non_coherent_status",
            unit="count",
            source="p2_windows_receipt.py",
            sample_count=1,
            statistic="count",
            value=0.0,
            status=nc_status,
            reason=(
                f"non_coherent_probe_{nc_probe.get('status')}"
                if nc_probe_failed
                else (
                    f"non_coherent_heap_unavailable (heaps={nc_probe.get('non_coherent_heap_count')})"
                    if nc_status == MetricStatus.UNSUPPORTED
                    else "pending_non_coherent"
                )
            ),
        ))
    else:
        metrics.append(build_metric(
            metric="p2_non_coherent_status",
            unit="count",
            source="p2_windows_receipt.py",
            sample_count=1,
            statistic="count",
            value=1.0,
            status=MetricStatus.OK,
        ))

    return {
        "schema_version": "1.0.0",
        "receipt_type": "run",
        "job": "p2-windows-gpu",
        "status": status,
        "identity": {
            "phase": "P2",
            "sha": sha,
            "os": "windows",
            "backend": "vulkan",
            "adapter": adapter_info["adapter"],
            "driver": adapter_info["driver"],
            "scene": "p2_windows_unit_and_gpu_pilots",
            "tier": "high",
            "workload": "unit_p2_and_vulkan_p2_pilots",
            "run_id": run_id,
            "input_fingerprint": fp,
            "artifact_fingerprint": fp,
            "features": ["p2_windows_gpu", "real_ctest"],
            "resolution": "n/a",
        },
        "metrics": metrics,
        "pending": pending,
        "matrix": matrix,
        "failed_tests": failed,
        "budget_exceeded": budget_exceeded,
        "timing_matrix_invalid_reasons": timing_matrix_invalid_reasons,
        "timing_matrix_summary": (
            {
                "total_runs": timing_matrix.get("total_runs"),
                "aa_calibration": timing_matrix.get("aa_calibration"),
                "comparisons": timing_matrix.get("comparisons"),
                "max_physical_staging_peak_bytes": timing_matrix.get("max_physical_staging_peak_bytes"),
                "share_linear_maps": timing_matrix.get("share_linear_maps"),
            }
            if timing_matrix is not None else None
        ),
        "non_coherent_probe": nc_probe,
        "staging_telemetry": staging_telemetry,
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Emit P2 Windows GPU receipt")
    parser.add_argument("--sha", required=True)
    parser.add_argument("--results", type=Path, required=True)
    parser.add_argument("--probe", type=Path, default=None)
    parser.add_argument("--timing-matrix", type=Path, default=None,
                        help="Optional matrix_summary.json emitted by run_p2_release_matrix.py")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--run-id", default="")
    args = parser.parse_args(argv)
    timing_matrix = None
    if args.timing_matrix is not None and args.timing_matrix.is_file():
        timing_matrix = json.loads(args.timing_matrix.read_text(encoding="utf-8-sig"))
    receipt = build_receipt(
        sha=args.sha,
        results_dir=args.results,
        probe_path=args.probe,
        run_id=args.run_id,
        timing_matrix=timing_matrix,
    )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    (args.out.parent / "p2_matrix.json").write_text(
        json.dumps(receipt["matrix"], indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"status": receipt["status"], "adapter": receipt["identity"]["adapter"],
                      "pending": receipt["pending"], "failed": receipt["failed_tests"]}))
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
