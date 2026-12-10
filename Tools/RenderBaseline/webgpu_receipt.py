#!/usr/bin/env python3
"""Build a validated P0 webgpu-browser receipt from Chrome verify_webgpu_browser.mjs output."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline.schema import SCHEMA_VERSION, MetricStatus, build_metric

EXPECTED_MODE12_SPP = {
    "high": 256,
    "balanced": 128,
    "constrained": 64,
}


def _collect_timing_metric(runs: Dict[str, Any], key: str, metric_name: str, reason_if_missing: str) -> Dict[str, Any]:
    vals = []
    for run in runs.values():
        timings = run.get("timings") if isinstance(run, dict) else None
        if isinstance(timings, dict) and isinstance(timings.get(key), (int, float)):
            vals.append(float(timings[key]))
    if vals:
        vals.sort()
        p95 = vals[int(round(0.95 * (len(vals) - 1)))]
        return build_metric(
            metric=metric_name,
            unit="ms",
            source="verify_webgpu_browser.mjs",
            sample_count=len(vals),
            statistic="p95",
            value=p95,
            status=MetricStatus.OK,
        )
    return build_metric(
        metric=metric_name,
        unit="ms",
        source="verify_webgpu_browser.mjs",
        sample_count=0,
        statistic="p95",
        value=None,
        status=MetricStatus.UNSUPPORTED,
        reason=reason_if_missing,
    )


def _validate_run_evidence(runs: Dict[str, Any]) -> tuple[int, int, List[str]]:
    errors: List[str] = []
    verified_mode12_tiers: set[str] = set()
    verified_mode11_count = 0

    for run_key, run in runs.items():
        if not isinstance(run, dict):
            errors.append(f"{run_key}: run record is not a dict")
            continue
        session = run.get("sessionState") or {}
        if session.get("visibilityState") != "visible":
            errors.append(f"{run_key}: visibilityState='{session.get('visibilityState')}' (expected 'visible')")
            continue
        cw = int(session.get("canvasWidth") or 0)
        ch = int(session.get("canvasHeight") or 0)
        if cw <= 0 or ch <= 0:
            errors.append(f"{run_key}: invalid canvas size {cw}x{ch}")
            continue
        val_errors = run.get("validationErrors") or []
        if val_errors:
            errors.append(f"{run_key}: {len(val_errors)} WebGPU validation error(s)")
            continue
        report = run.get("report") or {}
        if report.get("passed") is not True:
            errors.append(f"{run_key}: report.passed is not true")
            continue

        mode = int(run.get("mode", -1))
        tier = str(run.get("tier", ""))
        if mode == 12:
            expected_spp = EXPECTED_MODE12_SPP.get(tier)
            actual_spp = run.get("actualSpp")
            if actual_spp is None:
                actual_spp = report.get("spp")
            if actual_spp is None and isinstance(report.get("config"), dict):
                actual_spp = report["config"].get("bounceSamples")
            if expected_spp is not None and actual_spp != expected_spp:
                errors.append(f"{run_key}: expected spp={expected_spp}, got {actual_spp}")
                continue
            if tier in EXPECTED_MODE12_SPP:
                verified_mode12_tiers.add(tier)
        elif mode == 11:
            verified_mode11_count += 1

    if len(verified_mode12_tiers) < len(EXPECTED_MODE12_SPP):
        missing = sorted(set(EXPECTED_MODE12_SPP) - verified_mode12_tiers)
        errors.append(f"mode 12 missing verified tiers: {', '.join(missing)}")
    if verified_mode11_count < 1:
        errors.append("mode 11 Sponza has no verified runs")

    return len(verified_mode12_tiers), verified_mode11_count, errors


def build_webgpu_browser_receipt(
    *,
    summary: Optional[Dict[str, Any]],
    wasm_manifest: Optional[Dict[str, Any]],
    sha: str,
    run_id: str,
    chrome_exit_code: int = 0,
    os_name: str = "linux",
) -> Dict[str, Any]:
    artifact_fp = "sha256:missing-wasm-bundle"
    manifest_sha_ok = False
    if isinstance(wasm_manifest, dict):
        artifact_fp = str(wasm_manifest.get("artifact_fingerprint") or "sha256:wasm-bundle")
        manifest_sha_ok = str(wasm_manifest.get("sha") or "") == sha

    failure_reasons: List[str] = []
    if not isinstance(wasm_manifest, dict):
        failure_reasons.append("Same-SHA WASM deploy bundle manifest unavailable")
    elif not manifest_sha_ok:
        failure_reasons.append(
            f"WASM deploy bundle SHA mismatch: expected '{sha}', got '{wasm_manifest.get('sha')}'"
        )

    if chrome_exit_code != 0:
        failure_reasons.append(f"verify_webgpu_browser.mjs exited with code {chrome_exit_code}")

    if not isinstance(summary, dict):
        failure_reasons.append("browser-webgpu-summary.json missing or unreadable")

    # Determine status strictly from real capability boundary (no false passes)
    adapter_name = "none"
    adapter_kind = "none"
    limits: Dict[str, Any] = {}
    features = ["mode12_256_128_64_spp", "mode11_sponza"]
    metrics: List[Dict[str, Any]] = []
    fallback = "none"
    status = "failed"
    resolution = "1440x900"

    if isinstance(summary, dict):
        browser_adapter = summary.get("browserAdapter") if isinstance(summary.get("browserAdapter"), dict) else {}
        if isinstance(browser_adapter.get("limits"), dict):
            limits = browser_adapter["limits"]
        if summary.get("adapterKind"):
            adapter_kind = str(summary["adapterKind"])
        if summary.get("adapterName"):
            adapter_name = str(summary["adapterName"])
        if chrome_exit_code != 0 and summary.get("reason"):
            failure_reasons.append(str(summary["reason"]))

    if not failure_reasons and summary is not None:
        summary_status = str(summary.get("status", "failed"))
        if summary_status in ("unavailable", "unsupported"):
            reason = str(summary.get("reason") or "navigator.gpu.requestAdapter() returned null")
            status = "unavailable"
            if summary_status == "unavailable" and adapter_kind == "none":
                adapter_kind = "none"
                adapter_name = "none"
                fallback = "no_webgpu_adapter"
            else:
                fallback = "capability_unsupported"
            metrics = [
                build_metric(
                    metric="mode12_tiers_verified",
                    unit="count",
                    source="verify_webgpu_browser.mjs",
                    sample_count=0,
                    statistic="count",
                    value=None,
                    status=MetricStatus.UNSUPPORTED,
                    reason=reason,
                ),
                build_metric(
                    metric="mode11_sponza_verified",
                    unit="count",
                    source="verify_webgpu_browser.mjs",
                    sample_count=0,
                    statistic="count",
                    value=None,
                    status=MetricStatus.UNSUPPORTED,
                    reason=reason,
                ),
            ]
        elif summary_status == "passed" and summary.get("passed") is True:
            runs = summary.get("runs") if isinstance(summary.get("runs"), dict) else {}
            m12_count, m11_count, run_errors = _validate_run_evidence(runs)
            browser_adapter = summary.get("browserAdapter") if isinstance(summary.get("browserAdapter"), dict) else {}
            limits = browser_adapter.get("limits") if isinstance(browser_adapter.get("limits"), dict) else {}
            if browser_adapter.get("hasTimestampQuery"):
                features.append("timestamp-query")
            adapter_kind = str(summary.get("adapterKind") or "software")
            adapter_name = str(summary.get("adapterName") or browser_adapter.get("info", {}).get("description") or "unknown")
            first_run = next(iter(runs.values()), {}) if runs else {}
            sess = first_run.get("sessionState") if isinstance(first_run, dict) else {}
            if isinstance(sess, dict) and sess.get("canvasWidth") and sess.get("canvasHeight"):
                resolution = f"{int(sess['canvasWidth'])}x{int(sess['canvasHeight'])}"

            max_storage_textures = limits.get("maxStorageTexturesPerShaderStage")
            low_storage_fallback = (
                (isinstance(max_storage_textures, (int, float)) and int(max_storage_textures) < 8)
                or any(
                    isinstance(r, dict)
                    and isinstance(r.get("report"), dict)
                    and (
                        r["report"].get("capabilityFallback") is True
                        or r["report"].get("storageTextures8SlotSupported") is False
                    )
                    for r in runs.values()
                )
            )

            if run_errors:
                failure_reasons.extend(run_errors)
            else:
                status = "passed"
                if adapter_kind == "software":
                    fallback = "software_only_low_storage_textures" if low_storage_fallback else "software_only"
                elif low_storage_fallback:
                    fallback = "capability_unsupported_low_storage_textures"
                else:
                    fallback = "none"
                metrics = [
                    build_metric(
                        metric="mode12_tiers_verified",
                        unit="count",
                        source="verify_webgpu_browser.mjs",
                        sample_count=m12_count,
                        statistic="count",
                        value=float(m12_count),
                        status=MetricStatus.OK,
                    ),
                    build_metric(
                        metric="mode11_sponza_verified",
                        unit="count",
                        source="verify_webgpu_browser.mjs",
                        sample_count=m11_count,
                        statistic="count",
                        value=float(m11_count),
                        status=MetricStatus.OK,
                    ),
                    _collect_timing_metric(runs, "rafMs", "browser_raf_ms", "rAF timing not reported"),
                    _collect_timing_metric(runs, "cpuMs", "browser_cpu_ms", "CPU timing not reported"),
                    _collect_timing_metric(
                        runs,
                        "gpuMs",
                        "browser_gpu_ms",
                        "WebGPU timestamp-query unavailable on adapter",
                    ),
                ]
        else:
            failure_reasons.append(f"verify_webgpu_browser.mjs reported status='{summary_status}'")

    if failure_reasons:
        status = "failed"
        reason_str = "; ".join(failure_reasons)
        fallback = "verification_failed"
        metrics = [
            build_metric(
                metric="mode12_tiers_verified",
                unit="count",
                source="verify_webgpu_browser.mjs",
                sample_count=0,
                statistic="count",
                value=None,
                status=MetricStatus.INVALID_SAMPLE,
                reason=reason_str,
            ),
            build_metric(
                metric="mode11_sponza_verified",
                unit="count",
                source="verify_webgpu_browser.mjs",
                sample_count=0,
                statistic="count",
                value=None,
                status=MetricStatus.INVALID_SAMPLE,
                reason=reason_str,
            ),
        ]

    return {
        "schema_version": SCHEMA_VERSION,
        "receipt_type": "run",
        "job": "webgpu-browser",
        "status": status,
        "identity": {
            "phase": "P0",
            "sha": sha,
            "os": os_name,
            "backend": "webgpu",
            "adapter": adapter_name,
            "adapter_kind": adapter_kind,
            "driver": str((summary or {}).get("userAgent") or "chrome-headless"),
            "scene": "mode12_three_tiers_and_mode11_sponza",
            "tier": "high,balanced,constrained",
            "workload": "webgpu_browser_mode12_mode11",
            "run_id": run_id,
            "input_fingerprint": artifact_fp,
            "artifact_fingerprint": artifact_fp,
            "features": features,
            "limits": limits,
            "fallback": fallback,
            "resolution": resolution,
        },
        "metrics": metrics,
        "rerun_command": "node Testing/DynamicGI/verify_webgpu_browser.mjs <wasm_deploy_dir> /tmp/webgpu-out high,balanced,constrained 12,11",
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Emit P0 webgpu-browser receipt from verify_webgpu_browser.mjs summary.")
    parser.add_argument("--summary", required=True, help="Path to browser-webgpu-summary.json")
    parser.add_argument("--wasm-manifest", required=True, help="Path to wasm-bundle-manifest.json")
    parser.add_argument("--sha", required=True, help="Expected git SHA")
    parser.add_argument("--run-id", required=True, help="CI run ID")
    parser.add_argument("--chrome-exit-code", type=int, default=0, help="Exit code of verify_webgpu_browser.mjs")
    parser.add_argument("--os", default="linux", help="Runner OS")
    parser.add_argument("--out", required=True, help="Output receipt JSON path")
    args = parser.parse_args(argv)

    summary_path = Path(args.summary)
    summary = None
    if summary_path.exists():
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
        except Exception:
            summary = None

    manifest_path = Path(args.wasm_manifest)
    wasm_manifest = None
    if manifest_path.exists():
        try:
            wasm_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception:
            wasm_manifest = None

    receipt = build_webgpu_browser_receipt(
        summary=summary,
        wasm_manifest=wasm_manifest,
        sha=args.sha,
        run_id=args.run_id,
        chrome_exit_code=args.chrome_exit_code,
        os_name=args.os,
    )
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
