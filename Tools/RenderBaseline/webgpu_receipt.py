#!/usr/bin/env python3
"""Build a validated P0 webgpu-browser receipt from Chrome verify_webgpu_browser.mjs output."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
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

MODE_STATUS_HARDWARE_VERIFIED = "hardware_verified"
MODE_STATUS_SOFTWARE_ONLY = "software_only"
MODE_STATUS_UNAVAILABLE = "unavailable"
MODE_STATUS_FAILED = "failed"
VALID_MODE_STATUSES = {
    MODE_STATUS_HARDWARE_VERIFIED,
    MODE_STATUS_SOFTWARE_ONLY,
    MODE_STATUS_UNAVAILABLE,
    MODE_STATUS_FAILED,
}

# Conservative default gate policy (owner-configurable):
# Every required mode run must reach at least `software_only` (`software_only` or `hardware_verified`).
# Any required mode in `unavailable` or `failed` fails the overall webgpu-browser gate.
# Keep conservative until owner explicitly decides to relax this constant.
REQUIRE_AT_LEAST_SOFTWARE_ONLY_FOR_ALL_REQUIRED_MODES = True
REQUIRED_MODE_MIN_STATUS = MODE_STATUS_SOFTWARE_ONLY

_SOFTWARE_ADAPTER_RE = re.compile(
    r"swiftshader|llvmpipe|lavapipe|software|basic render|warp|cpu",
    re.IGNORECASE,
)


def _is_software_adapter(adapter_kind: str, adapter_name: str, browser_adapter: Dict[str, Any]) -> bool:
    if adapter_kind.lower() == "software":
        return True
    if bool(browser_adapter.get("isFallbackAdapter")):
        return True
    info = browser_adapter.get("info") if isinstance(browser_adapter.get("info"), dict) else {}
    parts = [
        adapter_name,
        str(info.get("description") or ""),
        str(info.get("device") or ""),
        str(info.get("vendor") or ""),
        str(info.get("architecture") or ""),
    ]
    return bool(_SOFTWARE_ADAPTER_RE.search(" ".join(p for p in parts if p)))


def verify_wasm_bundle(root: Path, manifest: dict, sha: str) -> dict:
    """Recompute the exact three-file digest used by build-wasm, in build order."""
    if not isinstance(manifest, dict) or manifest.get("sha") != sha or not re.fullmatch("[0-9a-f]{40}", sha):
        raise ValueError("missing or wrong-revision WASM manifest")
    files = manifest.get("files")
    combined = hashlib.sha256()
    verified = {}
    for name in ("wasm.html", "TestDawnWASM.js", "TestDawnWASM.wasm"):
        entry = files.get(name) if isinstance(files, dict) else None
        path = root / name
        if not isinstance(entry, dict) or path.is_symlink() or not path.is_file():
            raise ValueError(f"missing deployed file or digest for {name}")
        digest, size = hashlib.sha256(), 0
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                size += len(block)
                digest.update(block)
                combined.update(block)
        if (size == 0 or type(entry.get("bytes")) is not int or entry["bytes"] != size
                or digest.hexdigest() != entry.get("sha256")):
            raise ValueError(f"WASM file size or SHA-256 mismatch for {name}")
        verified[name] = {"bytes": size, "sha256": digest.hexdigest()}
    if manifest.get("artifact_fingerprint") != "sha256:" + combined.hexdigest()[:16]:
        raise ValueError("deployed WASM bundle fingerprint mismatch")
    return verified


def load_p1_browser_json(text: str) -> dict:
    """A repeated mode, queue or counter key must not replace an earlier result."""
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("Duplicate key in P1 browser evidence")
        return result

    return json.loads(text, object_pairs_hook=unique)


def p1_mode11_queue_error(report: dict, tier: str) -> str:
    queue = report.get("p1Queue") if isinstance(report, dict) else None
    final_frame = 108 if tier == "balanced" else 30
    high = tier == "high"
    config = report.get("config") if isinstance(report, dict) else None
    if not isinstance(config, dict) or type(config.get("bounceSpacing")) is not int or config["bounceSpacing"] != 64:
        return "Expected mode 11 bounce spacing 64"
    if (type(report.get("framesRendered")) is not int or report["framesRendered"] != final_frame or
            not isinstance(queue, dict) or type(queue.get("completedFrame")) is not int
            or queue["completedFrame"] != final_frame or queue.get("bounceWarmup") is not high):
        return "Missing final queue completion or unexpected bounce warmup"
    # Each High frame covers 23 coarse tile rows in 12 batches, then reconstructs once.
    warm_frames = final_frame if high else 0
    for field, expected in (("bounceWorkgroupsCompleted", warm_frames * 40 * 23),
                            ("bounceTileRowsCompleted", warm_frames * 23),
                            ("bounceBatchesCompleted", warm_frames * ((23 + 1) // 2)),
                            ("bounceFramesCompleted", warm_frames)):
        if type(queue.get(field)) is not int or queue[field] != expected:
            return f"Expected {field}={expected}"
    return ""


def _engine_adapter_error(summary: dict) -> str:
    """Compare identity data observable in Chrome, without guessing a card model."""
    def identity(adapter):
        if not isinstance(adapter, dict) or adapter.get("isFallbackAdapter") is not False:
            return None
        info = adapter.get("info")
        if not isinstance(info, dict) or _is_software_adapter("", "", adapter):
            return None
        fields = tuple(info.get(key, "") for key in ("vendor", "architecture", "device", "description"))
        if any(not isinstance(value, str) for value in fields):
            return None
        vendor, arch, device, description = (value.strip() for value in fields)
        return fields if description or device or (vendor and arch) else None

    expected = identity(summary.get("browserAdapter"))
    runs = summary.get("runs")
    if not expected or not isinstance(runs, dict) or not runs:
        return "Missing P1 preflight GPU adapter identity or runs"
    for key, run in runs.items():
        if not isinstance(run, dict):
            return f"Invalid P1 browser run {key}"
        for field in ("modeAdapter", "engineAdapter"):
            adapter = run.get(field)
            if (identity(adapter) != expected or adapter.get("adapterKind") != "hardware"
                    or adapter.get("adapterName") != summary.get("adapterName")):
                return f"{key} {field} differs from preflight or is not verified hardware"
        if run["engineAdapter"].get("source") not in ("GPUDevice.adapterInfo", "GPUAdapter.requestDevice"):
            return f"{key} does not identify the adapter used for device creation"
    return ""


def _collect_timing_metric(runs: Dict[str, Any], key: str, metric_name: str, reason_if_missing: str,
                           missing_status: MetricStatus = MetricStatus.NOT_INSTRUMENTED) -> Dict[str, Any]:
    vals = []
    for run in runs.values():
        timings = run.get("timings") if isinstance(run, dict) else None
        value = timings.get(key) if isinstance(timings, dict) else None
        if value is None:
            continue
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            return build_metric(metric=metric_name, unit="ms", source="verify_webgpu_browser.mjs",
                                sample_count=0, statistic="p95", value=None, status=MetricStatus.INVALID_SAMPLE,
                                reason=f"Invalid browser timing for {key}")
        vals.append(float(value))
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
        status=missing_status,
        reason=reason_if_missing,
    )


def _browser_gpu_metric(runs: Dict[str, Any], adapter: Dict[str, Any]) -> Dict[str, Any]:
    # An adapter feature does not prove the device requested it or read a query.
    unsupported = adapter.get("hasTimestampQuery") is False
    return _collect_timing_metric(
        runs, "gpuMs", "browser_gpu_ms",
        "Adapter lacks timestamp-query" if unsupported else "No GPU timing reported by the browser run",
        MetricStatus.UNSUPPORTED if unsupported else MetricStatus.NOT_INSTRUMENTED,
    )


def _extract_run_spp(run: Dict[str, Any]) -> Optional[int]:
    report = run.get("report") if isinstance(run.get("report"), dict) else {}
    actual_spp = run.get("actualSpp")
    if actual_spp is None:
        actual_spp = report.get("spp")
    if actual_spp is None and isinstance(report.get("config"), dict):
        actual_spp = report["config"].get("bounceSamples")
    if isinstance(actual_spp, (int, float)):
        return int(actual_spp)
    return None


def _extract_run_resolution(run: Dict[str, Any]) -> Optional[str]:
    session = run.get("sessionState") if isinstance(run.get("sessionState"), dict) else {}
    cw = int(session.get("canvasWidth") or 0)
    ch = int(session.get("canvasHeight") or 0)
    if cw > 0 and ch > 0:
        return f"{cw}x{ch}"
    return None


def _collect_verified_mode_configs(passed_runs: Dict[str, Any]) -> List[Dict[str, Any]]:
    configs: List[Dict[str, Any]] = []
    for run_key, run in passed_runs.items():
        if not isinstance(run, dict):
            continue
        mode = run.get("mode")
        tier = run.get("tier")
        report = run.get("report") if isinstance(run.get("report"), dict) else {}
        config = report.get("config") if isinstance(report.get("config"), dict) else {}
        configs.append(
            {
                "run_key": run_key,
                "mode": int(mode) if isinstance(mode, (int, float)) else mode,
                "tier": str(tier) if tier is not None else "",
                "resolution": _extract_run_resolution(run) or "unknown",
                "spp": _extract_run_spp(run),
                # Preserve the engine response separately from URL/request labels.
                "reported_tier": report.get("tier"),
                "reported_spp": config.get("bounceSamples"),
                "mode_adapter": run.get("modeAdapter"),
                **({"engine_adapter": run["engineAdapter"]} if "engineAdapter" in run else {}),
                "observation": {key: report[key] for key in (
                    "mode", "scene", "framesRendered", "validationErrorCount", "deviceLost",
                    "requestedTier", "worldGIEnabled", "width", "height", "internalWidth", "internalHeight",
                    "p1Lifecycle", "p1Queue", "config",
                    "cpuRefRed", "onscreenR", "offscreenR", "sealedR", "multiShadowPages",
                ) if key in report},
            }
        )
    return configs


def _parse_diagnostic_config(summary: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    raw = summary.get("diagnosticConfig")
    if isinstance(raw, dict) and (raw.get("enabled") is True or raw.get("resolution") or raw.get("spp") is not None):
        note = str(raw.get("note") or "diagnostic config (not P0 spec)")
        return {
            "enabled": True,
            "resolution": str(raw.get("resolution") or ""),
            "spp": raw.get("spp"),
            "tiers": list(raw.get("tiers") or []),
            "modes": list(raw.get("modes") or []),
            "note": note,
        }
    return None


def _validate_single_run(run_key: str, run: Any) -> tuple[Optional[int], Optional[str], Optional[str]]:
    if not isinstance(run, dict):
        return None, None, f"{run_key}: run record is not a dict"
    session = run.get("sessionState") or {}
    if session.get("visibilityState") != "visible":
        return None, None, f"{run_key}: visibilityState='{session.get('visibilityState')}' (expected 'visible')"
    cw = int(session.get("canvasWidth") or 0)
    ch = int(session.get("canvasHeight") or 0)
    if cw <= 0 or ch <= 0:
        return None, None, f"{run_key}: invalid canvas size {cw}x{ch}"
    val_errors = run.get("validationErrors") or []
    if val_errors:
        return None, None, f"{run_key}: {len(val_errors)} WebGPU validation error(s)"
    report = run.get("report") or {}
    if report.get("passed") is not True:
        return None, None, f"{run_key}: report.passed is not true"

    mode = int(run.get("mode", -1))
    tier = str(run.get("tier", ""))
    if mode == 12:
        # Prefer per-run expectedSpp (supports diagnostic spp overrides); fall back to P0 tier table.
        expected_spp = run.get("expectedSpp")
        if expected_spp is None:
            expected_spp = EXPECTED_MODE12_SPP.get(tier)
        actual_spp = _extract_run_spp(run)
        if expected_spp is not None and actual_spp != int(expected_spp):
            return None, None, f"{run_key}: expected spp={expected_spp}, got {actual_spp}"
    return mode, tier, None


def _validate_run_evidence(runs: Dict[str, Any]) -> tuple[int, int, List[str]]:
    errors: List[str] = []
    verified_mode12_tiers: set[str] = set()
    verified_mode11_count = 0

    for run_key, run in runs.items():
        mode, tier, err = _validate_single_run(run_key, run)
        if err is not None:
            errors.append(err)
            continue
        if mode == 12 and tier in EXPECTED_MODE12_SPP:
            verified_mode12_tiers.add(tier)
        elif mode == 11:
            verified_mode11_count += 1

    if len(verified_mode12_tiers) < len(EXPECTED_MODE12_SPP):
        missing = sorted(set(EXPECTED_MODE12_SPP) - verified_mode12_tiers)
        errors.append(f"mode 12 missing verified tiers: {', '.join(missing)}")
    if verified_mode11_count < 1:
        errors.append("mode 11 Sponza has no verified runs")

    return len(verified_mode12_tiers), verified_mode11_count, errors


def _evaluate_mode_runs(
    runs: Dict[str, Any],
    *,
    is_software: bool,
) -> Dict[str, Any]:
    mode_results: Dict[str, Dict[str, Any]] = {}
    errors: List[str] = []
    unavailable_keys: List[str] = []
    failed_keys: List[str] = []
    verified_m12: set[str] = set()
    verified_m11 = 0
    passed_runs: Dict[str, Any] = {}
    boundary_count = 0

    for run_key, run in runs.items():
        if not isinstance(run, dict):
            errors.append(f"{run_key}: run record is not a dict")
            failed_keys.append(run_key)
            mode_results[run_key] = {"status": MODE_STATUS_FAILED, "reason": "run record is not a dict"}
            continue

        declared = run.get("status")
        sync_boundary = run.get("syncBoundary") if isinstance(run.get("syncBoundary"), dict) else {}
        is_boundary = bool(run.get("softwareBoundaryExceeded") is True or sync_boundary.get("exceeded") is True)
        val_errors = run.get("validationErrors") or []
        run_reason = str(run.get("reason") or run.get("failureReason") or sync_boundary.get("reason") or "")

        if declared is not None and declared not in VALID_MODE_STATUSES:
            errors.append(f"{run_key}: invalid mode status '{declared}'")
            failed_keys.append(run_key)
            mode_results[run_key] = {"status": MODE_STATUS_FAILED, "mode": run.get("mode"), "tier": run.get("tier"), "reason": f"invalid mode status '{declared}'"}
            continue

        if declared == MODE_STATUS_HARDWARE_VERIFIED:
            if is_software:
                err = f"{run_key}: software adapter cannot be marked '{MODE_STATUS_HARDWARE_VERIFIED}'"
                errors.append(err)
                failed_keys.append(run_key)
                mode_results[run_key] = {"status": MODE_STATUS_FAILED, "mode": run.get("mode"), "tier": run.get("tier"), "reason": err}
                continue
            mode, tier, err = _validate_single_run(run_key, run)
            if err is not None:
                errors.append(err)
                failed_keys.append(run_key)
                mode_results[run_key] = {"status": MODE_STATUS_FAILED, "mode": run.get("mode"), "tier": run.get("tier"), "reason": err}
                continue
            passed_runs[run_key] = run
            if mode == 12 and tier in EXPECTED_MODE12_SPP:
                verified_m12.add(tier)
            elif mode == 11:
                verified_m11 += 1
            mode_results[run_key] = {"status": MODE_STATUS_HARDWARE_VERIFIED, "mode": mode, "tier": tier, "reason": ""}
            continue

        if declared == MODE_STATUS_SOFTWARE_ONLY:
            if not is_software:
                err = f"{run_key}: hardware adapter cannot be marked '{MODE_STATUS_SOFTWARE_ONLY}'"
                errors.append(err)
                failed_keys.append(run_key)
                mode_results[run_key] = {"status": MODE_STATUS_FAILED, "mode": run.get("mode"), "tier": run.get("tier"), "reason": err}
                continue
            if val_errors:
                err = f"{run_key}: failed run with {len(val_errors)} WebGPU validation error(s) cannot be marked '{MODE_STATUS_SOFTWARE_ONLY}'"
                errors.append(err)
                failed_keys.append(run_key)
                mode_results[run_key] = {"status": MODE_STATUS_FAILED, "mode": run.get("mode"), "tier": run.get("tier"), "reason": err}
                continue
            if is_boundary:
                boundary_count += 1
                mode_results[run_key] = {
                    "status": MODE_STATUS_SOFTWARE_ONLY,
                    "mode": run.get("mode"),
                    "tier": run.get("tier"),
                    "reason": run_reason,
                    "sync_boundary": {"exceeded": True, "reason": str(sync_boundary.get("reason") or run_reason)},
                }
                continue
            mode, tier, err = _validate_single_run(run_key, run)
            if err is not None:
                err_msg = f"{run_key}: unverified run cannot be disguised as '{MODE_STATUS_SOFTWARE_ONLY}': {err}"
                errors.append(err_msg)
                failed_keys.append(run_key)
                mode_results[run_key] = {"status": MODE_STATUS_FAILED, "mode": run.get("mode"), "tier": run.get("tier"), "reason": err_msg}
                continue
            passed_runs[run_key] = run
            if mode == 12 and tier in EXPECTED_MODE12_SPP:
                verified_m12.add(tier)
            elif mode == 11:
                verified_m11 += 1
            mode_results[run_key] = {
                "status": MODE_STATUS_SOFTWARE_ONLY,
                "mode": mode,
                "tier": tier,
                "reason": "",
                "sync_boundary": {"exceeded": False, "reason": ""},
            }
            continue

        if declared == MODE_STATUS_UNAVAILABLE:
            unavailable_keys.append(run_key)
            mode_results[run_key] = {
                "status": MODE_STATUS_UNAVAILABLE,
                "mode": run.get("mode"),
                "tier": run.get("tier"),
                "reason": run_reason or "WebGPU adapter unavailable",
            }
            continue

        if declared == MODE_STATUS_FAILED:
            err = f"{run_key}: {run_reason or 'mode verification failed'}"
            errors.append(err)
            failed_keys.append(run_key)
            mode_results[run_key] = {
                "status": MODE_STATUS_FAILED,
                "mode": run.get("mode"),
                "tier": run.get("tier"),
                "reason": run_reason or "mode verification failed",
            }
            continue

        # Backward-compatible inference for legacy summaries without per-run `status`.
        if is_boundary:
            if not is_software:
                err = f"{run_key}: softwareBoundaryExceeded is forbidden on non-software adapter"
                errors.append(err)
                failed_keys.append(run_key)
                mode_results[run_key] = {"status": MODE_STATUS_FAILED, "mode": run.get("mode"), "tier": run.get("tier"), "reason": err}
            elif val_errors:
                err = f"{run_key}: {len(val_errors)} WebGPU validation error(s)"
                errors.append(err)
                failed_keys.append(run_key)
                mode_results[run_key] = {"status": MODE_STATUS_FAILED, "mode": run.get("mode"), "tier": run.get("tier"), "reason": err}
            else:
                boundary_count += 1
                mode_results[run_key] = {
                    "status": MODE_STATUS_SOFTWARE_ONLY,
                    "mode": run.get("mode"),
                    "tier": run.get("tier"),
                    "reason": run_reason,
                    "sync_boundary": {"exceeded": True, "reason": str(sync_boundary.get("reason") or run_reason)},
                }
            continue

        mode, tier, err = _validate_single_run(run_key, run)
        if err is not None:
            errors.append(err)
            failed_keys.append(run_key)
            mode_results[run_key] = {"status": MODE_STATUS_FAILED, "mode": run.get("mode"), "tier": run.get("tier"), "reason": err}
            continue
        passed_runs[run_key] = run
        if mode == 12 and tier in EXPECTED_MODE12_SPP:
            verified_m12.add(tier)
        elif mode == 11:
            verified_m11 += 1
        inferred_status = MODE_STATUS_SOFTWARE_ONLY if is_software else MODE_STATUS_HARDWARE_VERIFIED
        mode_results[run_key] = {
            "status": inferred_status,
            "mode": mode,
            "tier": tier,
            "reason": "",
        }

    return {
        "mode_results": mode_results,
        "errors": errors,
        "unavailable_keys": unavailable_keys,
        "failed_keys": failed_keys,
        "verified_m12": verified_m12,
        "verified_m11": verified_m11,
        "passed_runs": passed_runs,
        "boundary_count": boundary_count,
    }


def build_webgpu_browser_receipt(
    *,
    summary: Optional[Dict[str, Any]],
    wasm_manifest: Optional[Dict[str, Any]],
    sha: str,
    run_id: str,
    chrome_exit_code: int = 0,
    os_name: str = "linux",
    require_hardware: bool = False,
    p1_deploy_dir: Optional[Path] = None,
) -> Dict[str, Any]:
    artifact_fp = "sha256:missing-wasm-bundle"
    manifest_sha_ok = False
    if isinstance(wasm_manifest, dict):
        artifact_fp = str(wasm_manifest.get("artifact_fingerprint") or "sha256:wasm-bundle")
        manifest_sha_ok = str(wasm_manifest.get("sha") or "") == sha

    failure_reasons: List[str] = []
    verified_wasm_files = {}
    if p1_deploy_dir is not None:
        require_hardware = True
        try:
            verified_wasm_files = verify_wasm_bundle(p1_deploy_dir, wasm_manifest, sha)
        except (ValueError, OSError) as exc:
            failure_reasons.append(str(exc))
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
    mode_results: Dict[str, Dict[str, Any]] = {}
    asset_issues: List[Dict[str, Any]] = []
    verified_mode_configs: List[Dict[str, Any]] = []
    diagnostic_config: Optional[Dict[str, Any]] = None

    if isinstance(summary, dict):
        browser_adapter = summary.get("browserAdapter") if isinstance(summary.get("browserAdapter"), dict) else {}
        if isinstance(browser_adapter.get("limits"), dict):
            limits = browser_adapter["limits"]
        if summary.get("adapterKind"):
            adapter_kind = str(summary["adapterKind"])
        if summary.get("adapterName"):
            adapter_name = str(summary["adapterName"])
        if isinstance(summary.get("assetIssues"), list):
            asset_issues = [item for item in summary["assetIssues"] if isinstance(item, dict)]
        if chrome_exit_code != 0 and summary.get("reason"):
            failure_reasons.append(str(summary["reason"]))
        diagnostic_config = _parse_diagnostic_config(summary)

    if not failure_reasons and summary is not None:
        summary_status = str(summary.get("status", "failed"))
        runs = summary.get("runs") if isinstance(summary.get("runs"), dict) else {}
        browser_adapter = summary.get("browserAdapter") if isinstance(summary.get("browserAdapter"), dict) else {}
        raw_kind = str(summary.get("adapterKind") or "")
        inferred_name = str(summary.get("adapterName") or browser_adapter.get("info", {}).get("description") or adapter_name)
        is_software = _is_software_adapter(raw_kind, inferred_name, browser_adapter)

        if summary_status in ("unavailable", "unsupported"):
            if runs:
                eval_res = _evaluate_mode_runs(runs, is_software=is_software)
                mode_results = eval_res["mode_results"]
                if eval_res["errors"]:
                    failure_reasons.extend(eval_res["errors"])
                elif (
                    REQUIRE_AT_LEAST_SOFTWARE_ONLY_FOR_ALL_REQUIRED_MODES
                    and eval_res["unavailable_keys"]
                    and len(eval_res["unavailable_keys"]) < len(runs)
                ):
                    failure_reasons.append(
                        f"Conservative policy (REQUIRE_AT_LEAST_SOFTWARE_ONLY_FOR_ALL_REQUIRED_MODES=True): "
                        f"required mode(s) unavailable: {', '.join(eval_res['unavailable_keys'])} "
                        f"({summary.get('reason') or 'adapter unavailable'})"
                    )
            if require_hardware and not failure_reasons:
                reason = str(summary.get("reason") or "navigator.gpu.requestAdapter() returned null")
                failure_reasons.append(
                    f"Hardware WebGPU real-scene gate requires hardware adapter; got status='{summary_status}' ({reason})"
                )
            if not failure_reasons:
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
            limits = browser_adapter.get("limits") if isinstance(browser_adapter.get("limits"), dict) else {}
            if browser_adapter.get("hasTimestampQuery"):
                features.append("timestamp-query")
            adapter_name = str(summary.get("adapterName") or browser_adapter.get("info", {}).get("description") or "unknown")
            raw_kind = str(summary.get("adapterKind") or "software")
            is_software = _is_software_adapter(raw_kind, adapter_name, browser_adapter)
            adapter_kind = "software" if is_software else raw_kind

            eval_res = _evaluate_mode_runs(runs, is_software=is_software)
            mode_results = eval_res["mode_results"]
            run_errors = list(eval_res["errors"])
            if require_hardware and adapter_kind != "hardware":
                run_errors.append(
                    f"Hardware WebGPU real-scene gate rejects non-hardware adapter '{adapter_name}' "
                    f"(adapter_kind='{adapter_kind}'); software is diagnostic only and does not count for sign-off"
                )
            if REQUIRE_AT_LEAST_SOFTWARE_ONLY_FOR_ALL_REQUIRED_MODES and eval_res["unavailable_keys"]:
                run_errors.append(
                    f"required mode(s) below software_only (unavailable): {', '.join(eval_res['unavailable_keys'])}"
                )
            m12_count = len(eval_res["verified_m12"])
            m11_count = eval_res["verified_m11"]
            verified_mode_configs = _collect_verified_mode_configs(eval_res["passed_runs"])
            # Full P0 matrix is required unless this is an explicit diagnostic (small-res / single-tier) run
            # or hardware real-scene gate (requires at least one hardware-verified mode 12 tier).
            if require_hardware and not diagnostic_config:
                if m12_count < 1:
                    run_errors.append(
                        "Hardware WebGPU real-scene gate requires at least one mode 12 tier with a verified "
                        "hardware report (deviceInitialized alone is not acceptance evidence)"
                    )
            elif not diagnostic_config:
                if m12_count < len(EXPECTED_MODE12_SPP):
                    missing = sorted(set(EXPECTED_MODE12_SPP) - eval_res["verified_m12"])
                    run_errors.append(f"mode 12 missing verified tiers: {', '.join(missing)}")
                if m11_count < 1:
                    run_errors.append("mode 11 Sponza has no verified runs")
            elif m12_count + m11_count < 1:
                run_errors.append(
                    "diagnostic config requires at least one verified mode report "
                    "(deviceInitialized alone is not acceptance evidence)"
                )

            first_run = next(iter(eval_res["passed_runs"].values()), next(iter(runs.values()), {})) if runs else {}
            sess = first_run.get("sessionState") if isinstance(first_run, dict) else {}
            if isinstance(sess, dict) and sess.get("canvasWidth") and sess.get("canvasHeight"):
                resolution = f"{int(sess['canvasWidth'])}x{int(sess['canvasHeight'])}"
            elif diagnostic_config and diagnostic_config.get("resolution"):
                resolution = str(diagnostic_config["resolution"])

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
                if diagnostic_config:
                    features.append("diagnostic_not_p0_spec")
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
                    _browser_gpu_metric(runs, browser_adapter),
                ]
        elif summary_status == "software_compat" and summary.get("passed") is True:
            limits = browser_adapter.get("limits") if isinstance(browser_adapter.get("limits"), dict) else {}
            adapter_name = str(summary.get("adapterName") or browser_adapter.get("info", {}).get("description") or "unknown")
            raw_kind = str(summary.get("adapterKind") or "")
            if require_hardware:
                adapter_kind = "software" if _is_software_adapter(raw_kind, adapter_name, browser_adapter) else (raw_kind or "software")
                if runs:
                    eval_res = _evaluate_mode_runs(runs, is_software=(adapter_kind == "software"))
                    mode_results = eval_res["mode_results"]
                failure_reasons.append(
                    f"Hardware WebGPU real-scene gate rejects software_compat on '{adapter_name}'; "
                    "software adapter is diagnostic only and does not count for sign-off"
                )
            elif not _is_software_adapter(raw_kind, adapter_name, browser_adapter):
                failure_reasons.append(
                    f"software_compat status is forbidden for non-software adapter '{adapter_name}' (adapterKind='{raw_kind}')"
                )
            else:
                adapter_kind = "software"
                if summary.get("validationErrors"):
                    failure_reasons.append(f"software_compat reported {len(summary['validationErrors'])} WebGPU validation error(s)")
                eval_res = _evaluate_mode_runs(runs, is_software=True)
                mode_results = eval_res["mode_results"]
                failure_reasons.extend(eval_res["errors"])
                if REQUIRE_AT_LEAST_SOFTWARE_ONLY_FOR_ALL_REQUIRED_MODES and eval_res["unavailable_keys"]:
                    failure_reasons.append(
                        f"required mode(s) below software_only (unavailable): {', '.join(eval_res['unavailable_keys'])}"
                    )
                verified_m12 = eval_res["verified_m12"]
                verified_m11 = eval_res["verified_m11"]
                passed_runs = eval_res["passed_runs"]
                verified_mode_configs = _collect_verified_mode_configs(passed_runs)
                verified_count = len(verified_m12) + int(verified_m11)

                # Owner gate (2026-12): software_compat with zero verified mode reports must fail.
                # deviceInitialized alone is not acceptance evidence (run 48612589682 is not sign-off).
                if verified_count == 0:
                    failure_reasons.append(
                        "software_compat verified report count is 0; "
                        "at least one mode must produce a verified report "
                        "(deviceInitialized alone is not acceptance evidence)"
                    )

                if not failure_reasons:
                    first_passed = next(iter(passed_runs.values()), {}) if passed_runs else {}
                    sess = first_passed.get("sessionState") if isinstance(first_passed, dict) else {}
                    if isinstance(sess, dict) and sess.get("canvasWidth") and sess.get("canvasHeight"):
                        resolution = f"{int(sess['canvasWidth'])}x{int(sess['canvasHeight'])}"
                    elif diagnostic_config and diagnostic_config.get("resolution"):
                        resolution = str(diagnostic_config["resolution"])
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
                            for r in passed_runs.values()
                        )
                    )
                    boundary_reason = str(
                        summary.get("reason")
                        or (summary.get("softwareCompatibilityBoundary") or {}).get("reason")
                        or "Software adapter sync boundary exceeded on heavy tier"
                    )
                    status = "passed"
                    fallback = (
                        "software_only_sync_boundary_low_storage_textures"
                        if low_storage_fallback
                        else "software_only_sync_boundary"
                    )
                    features.append("software_compat_boundary")
                    if diagnostic_config:
                        features.append("diagnostic_not_p0_spec")
                    metrics = [
                        build_metric(
                            metric="mode12_tiers_verified",
                            unit="count",
                            source="verify_webgpu_browser.mjs",
                            sample_count=len(verified_m12),
                            statistic="count",
                            value=float(len(verified_m12)) if verified_m12 else None,
                            status=MetricStatus.OK if verified_m12 else MetricStatus.UNSUPPORTED,
                            reason="" if verified_m12 else boundary_reason,
                        ),
                        build_metric(
                            metric="mode11_sponza_verified",
                            unit="count",
                            source="verify_webgpu_browser.mjs",
                            sample_count=verified_m11,
                            statistic="count",
                            value=float(verified_m11) if verified_m11 > 0 else None,
                            status=MetricStatus.OK if verified_m11 > 0 else MetricStatus.UNSUPPORTED,
                            reason="" if verified_m11 > 0 else boundary_reason,
                        ),
                        build_metric(
                            metric="software_compat_verified",
                            unit="count",
                            source="verify_webgpu_browser.mjs",
                            sample_count=1,
                            statistic="count",
                            value=1.0,
                            status=MetricStatus.OK,
                        ),
                        _collect_timing_metric(passed_runs, "rafMs", "browser_raf_ms", boundary_reason),
                        _collect_timing_metric(passed_runs, "cpuMs", "browser_cpu_ms", boundary_reason),
                        _browser_gpu_metric(passed_runs, browser_adapter),
                    ]
        else:
            if runs:
                eval_res = _evaluate_mode_runs(runs, is_software=is_software)
                mode_results = eval_res["mode_results"]
            failure_reasons.append(f"verify_webgpu_browser.mjs reported status='{summary_status}'")

    if p1_deploy_dir is not None and not failure_reasons:
        if error := _engine_adapter_error(summary):
            failure_reasons.append(error)
        else:
            for tier in EXPECTED_MODE12_SPP:
                key = f"mode11_{tier}"
                run = runs.get(key, {})
                if error := p1_mode11_queue_error(run.get("report"), tier):
                    failure_reasons.append(f"{key}: {error}")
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

    scene = "mode12_three_tiers_and_mode11_sponza"
    tier_label = "high,balanced,constrained"
    workload = "webgpu_browser_mode12_mode11"
    rerun_command = (
        "node Testing/DynamicGI/verify_webgpu_browser.mjs "
        "<wasm_deploy_dir> /tmp/webgpu-out high,balanced,constrained 12,11"
    )
    if diagnostic_config:
        diag_tiers = diagnostic_config.get("tiers") or []
        diag_modes = diagnostic_config.get("modes") or []
        if diag_tiers:
            tier_label = ",".join(str(t) for t in diag_tiers)
        if diag_modes:
            scene = "diagnostic_" + "_".join(f"mode{m}" for m in diag_modes)
        workload = "webgpu_browser_diagnostic"
        diag_res = diagnostic_config.get("resolution") or resolution
        diag_spp = diagnostic_config.get("spp")
        spp_arg = "" if diag_spp is None else f" {diag_spp}"
        rerun_command = (
            "node Testing/DynamicGI/verify_webgpu_browser.mjs "
            f"<wasm_deploy_dir> /tmp/webgpu-diag {tier_label} "
            f"{','.join(str(m) for m in diag_modes) or '12'} {diag_res}{spp_arg}"
            "  # diagnostic config (not P0 spec)"
        )
        if not resolution or resolution == "1440x900":
            if diagnostic_config.get("resolution"):
                resolution = str(diagnostic_config["resolution"])

    identity: Dict[str, Any] = {
        "phase": "P0",
        "sha": sha,
        "os": os_name,
        "backend": "webgpu",
        "adapter": adapter_name,
        "adapter_kind": adapter_kind,
        "driver": str((summary or {}).get("userAgent") or "chrome-headless"),
        "scene": scene,
        "tier": tier_label,
        "workload": workload,
        "run_id": run_id,
        "input_fingerprint": artifact_fp,
        "artifact_fingerprint": artifact_fp,
        "features": features,
        "limits": limits,
        "fallback": fallback,
        "resolution": resolution,
        "verified_mode_configs": verified_mode_configs,
        "diagnostic_config": bool(diagnostic_config),
    }
    if diagnostic_config:
        identity["diagnostic"] = diagnostic_config
    if verified_wasm_files:
        identity["verified_wasm_files"] = verified_wasm_files
        identity["preflight_adapter"] = (summary or {}).get("browserAdapter") if isinstance(summary, dict) else None
        payload = json.dumps([sha, artifact_fp, verified_wasm_files], sort_keys=True, separators=(",", ":"))
        identity["input_fingerprint"] = "sha256:" + hashlib.sha256(payload.encode()).hexdigest()

    receipt: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "receipt_type": "run",
        "job": "webgpu-browser",
        "status": status,
        "identity": identity,
        "metrics": metrics,
        "rerun_command": rerun_command,
    }
    if mode_results:
        receipt["mode_results"] = mode_results
    if asset_issues:
        receipt["asset_issues"] = asset_issues
    return receipt


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Emit P0 webgpu-browser receipt from verify_webgpu_browser.mjs summary.")
    parser.add_argument("--summary", help="Path to browser-webgpu-summary.json")
    parser.add_argument("--verify-bundle-only", action="store_true", help="Verify deployment before running Chrome")
    parser.add_argument("--p1", action="store_true", help="Verify deployed files and the actual engine adapters")
    parser.add_argument("--wasm-manifest", required=True, help="Path to wasm-bundle-manifest.json")
    parser.add_argument("--sha", required=True, help="Expected git SHA")
    parser.add_argument("--run-id", help="CI run ID")
    parser.add_argument("--chrome-exit-code", type=int, default=0, help="Exit code of verify_webgpu_browser.mjs")
    parser.add_argument("--os", default="linux", help="Runner OS")
    parser.add_argument(
        "--require-hardware",
        action="store_true",
        help="Enforce hardware WebGPU real-scene gate (reject software adapters and require >=1 verified mode 12 tier)",
    )
    parser.add_argument("--out", help="Output receipt JSON path")
    args = parser.parse_args(argv)

    manifest_path = Path(args.wasm_manifest)
    try:
        wasm_manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        wasm_manifest = None
    if args.verify_bundle_only:
        try:
            files = verify_wasm_bundle(manifest_path.parent, wasm_manifest, args.sha)
        except (OSError, ValueError) as exc:
            print(str(exc), file=sys.stderr)
            return 1
        print(json.dumps(files, sort_keys=True))
        return 0
    if not (args.summary and args.run_id and args.out):
        parser.error("emitting a receipt requires --summary, --run-id and --out")
    summary_path = Path(args.summary)
    summary = None
    if summary_path.exists():
        try:
            text = summary_path.read_text(encoding="utf-8")
            summary = load_p1_browser_json(text) if args.p1 else json.loads(text)
        except Exception:
            summary = None

    receipt = build_webgpu_browser_receipt(
        summary=summary,
        wasm_manifest=wasm_manifest,
        sha=args.sha,
        run_id=args.run_id,
        chrome_exit_code=args.chrome_exit_code,
        os_name=args.os,
        require_hardware=args.require_hardware,
        p1_deploy_dir=manifest_path.parent if args.p1 else None,
    )
    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 1 if args.p1 and receipt["status"] != "passed" else 0


if __name__ == "__main__":
    sys.exit(main())
