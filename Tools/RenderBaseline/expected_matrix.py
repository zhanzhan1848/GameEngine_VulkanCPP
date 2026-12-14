"""Expected platform matrix generator and macOS runner inventory classifier."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from Tools.RenderBaseline.schema import SCHEMA_VERSION

VALID_BASELINE_PHASES = ("P0", "P1", "P2", "both", "all")


def normalize_baseline_phase(phase: str | None) -> str:
    """Normalize workflow/local phase input to P0 | P1 | P2 | both | all."""
    if phase is None:
        return "both"
    value = str(phase).strip()
    if not value:
        return "both"
    if value not in VALID_BASELINE_PHASES:
        raise ValueError(f"baseline_phase must be one of {VALID_BASELINE_PHASES}, got {phase!r}")
    return value


def phase_includes_p0(phase: str | None) -> bool:
    return normalize_baseline_phase(phase) in ("P0", "both", "all")


def phase_includes_p1(phase: str | None) -> bool:
    return normalize_baseline_phase(phase) in ("P1", "both", "all")


def phase_includes_p2(phase: str | None) -> bool:
    return normalize_baseline_phase(phase) in ("P2", "all")


def classify_macos_runner_inventory(
    runners: Optional[List[Dict[str, Any]]],
    *,
    api_ok: bool,
) -> str:
    """Classify macOS self-hosted runner availability per P0 §4 rules.

    Returns one of: 'routed', 'skipped_no_runner', 'skipped_busy', 'inventory_unavailable'.
    """
    if not api_ok or runners is None:
        return "inventory_unavailable"

    matching = []
    for r in runners:
        os_name = str(r.get("os", "")).lower()
        labels = {str(lbl.get("name", "")).lower() for lbl in r.get("labels", [])}
        if os_name == "macos" and "self-hosted" in labels and "macos" in labels:
            matching.append(r)

    online = [r for r in matching if str(r.get("status", "")).lower() == "online"]
    if not online:
        return "skipped_no_runner"

    idle = [r for r in online if not bool(r.get("busy", False))]
    if not idle:
        return "skipped_busy"

    return "routed"


def _p0_jobs(
    *,
    macos_route_status: str,
    windows_gpu_available: bool,
    webgpu_browser_available: bool,
) -> List[Dict[str, Any]]:
    return [
        {
            "job": "prepare",
            "phase": "P0",
            "required": True,
            "routed": True,
            "route_status": "routed",
            "expected_os": "linux",
            "expected_adapter_kind": "none",
            "required_evidence": ["manifest_baseline_count"],
            "qualification_status": "qualified",
            "aa_status": "not_applicable",
            "reason": "Fixed SHA, schema/parser validation, P1-P7 manifest check, and expected matrix generation",
        },
        {
            "job": "windows-gpu",
            "phase": "P0",
            "required": bool(windows_gpu_available),
            "routed": bool(windows_gpu_available),
            "route_status": "routed" if windows_gpu_available else "skipped_no_runner",
            "expected_os": "windows",
            "expected_adapter_kind": "hardware",
            "required_evidence": ["d3d12_gpu_ms"],
            "qualification_status": "pending_aa" if windows_gpu_available else "pending_runner",
            "aa_status": "pending_aa",
            "reason": "Self-hosted Windows X64 GPU running Vulkan and D3D12 serially with D3D12 timestamp verification",
        },
        {
            "job": "linux-vulkan",
            "phase": "P0",
            "required": True,
            "routed": True,
            "route_status": "routed",
            "expected_os": "linux",
            "expected_adapter_kind": "software",
            "required_evidence": ["cpp_unit_tests_passed", "lavapipe_offscreen_pixels_verified"],
            "qualification_status": "software_only",
            "aa_status": "not_applicable_software",
            "reason": "Hosted Ubuntu lavapipe offscreen correctness and data-path validation",
        },
        {
            "job": "webgpu-browser",
            "phase": "P0",
            "required": bool(webgpu_browser_available),
            "routed": bool(webgpu_browser_available),
            "route_status": "routed" if webgpu_browser_available else "skipped_not_requested",
            "expected_os": "windows",
            "expected_adapter_kind": "hardware",
            "required_evidence": ["mode12_tiers_verified"],
            "qualification_status": "pending_aa" if webgpu_browser_available else "pending_runner",
            "aa_status": "pending_aa",
            "reason": "Self-hosted Windows D3D12 Chrome WebGPU mode 12 (high/balanced/constrained) and mode 11 Sponza hardware gate",
        },
        {
            "job": "macos-gpu",
            "phase": "P0",
            "required": macos_route_status == "routed",
            "routed": macos_route_status == "routed",
            "route_status": macos_route_status,
            "expected_os": "macos",
            "expected_adapter_kind": "hardware",
            "required_evidence": ["metal_encoder_unit_tests_passed"],
            "qualification_status": "pending_aa" if macos_route_status == "routed" else "pending_runner",
            "aa_status": "pending_aa",
            "reason": "Conditional self-hosted macOS runner for Metal, MoltenVK, and Dawn Native",
        },
    ]


def _p1_jobs(
    *,
    macos_route_status: str,
    windows_gpu_available: bool,
    webgpu_browser_available: bool,
) -> List[Dict[str, Any]]:
    return [
        {
            "job": "p1-prepare",
            "phase": "P1",
            "required": True,
            "routed": True,
            "route_status": "routed",
            "expected_os": "linux",
            "expected_adapter_kind": "none",
            "required_evidence": ["p1_model_fault_tests_passed"],
            "qualification_status": "qualified",
            "aa_status": "not_applicable",
            "reason": "P1 schema/aggregator fault cases and lifecycle model unit gates on fixed SHA",
        },
        {
            "job": "p1-linux-vulkan",
            "phase": "P1",
            "required": True,
            "routed": True,
            "route_status": "routed",
            "expected_os": "linux",
            "expected_adapter_kind": "software",
            "required_evidence": ["p1_lifecycle_unit_passed", "lavapipe_offscreen_pixels_verified"],
            "qualification_status": "software_only",
            "aa_status": "not_applicable_software",
            "reason": "Hosted Ubuntu lavapipe path for P1 lifecycle model + offscreen readback reachability",
        },
        {
            "job": "p1-windows-gpu",
            "phase": "P1",
            "required": bool(windows_gpu_available),
            "routed": bool(windows_gpu_available),
            "route_status": "routed" if windows_gpu_available else "skipped_not_requested",
            "expected_os": "windows",
            "expected_adapter_kind": "hardware",
            "required_evidence": ["p1_lifecycle_unit_passed", "d3d12_gpu_ms", "vulkan_offscreen_pixels_verified",
                                  "p1_nanite_steps_verified", "p1_sc_recoveries_verified"],
            "qualification_status": "pending_aa" if windows_gpu_available else "pending_runner",
            "aa_status": "pending_aa",
            "reason": "Windows lifecycle tests, D3D12 timestamps, Vulkan offscreen, Nanite page draws and SC recovery readbacks",
        },
        {
            "job": "p1-webgpu-browser",
            "phase": "P1",
            "required": bool(webgpu_browser_available),
            "routed": bool(webgpu_browser_available),
            "route_status": "routed" if webgpu_browser_available else "skipped_not_requested",
            "expected_os": "windows",
            "expected_adapter_kind": "hardware",
            "required_evidence": ["p1_shared_regression_verified", "mode12_tiers_verified", "mode11_sponza_verified"],
            "qualification_status": "pending_aa" if webgpu_browser_available else "pending_runner",
            "aa_status": "pending_aa",
            "reason": "Self-hosted Windows Chrome WebGPU shared regression for P1 (reuses run_webgpu_browser)",
        },
        {
            "job": "p1-macos-gpu",
            "phase": "P1",
            "required": macos_route_status == "routed",
            "routed": macos_route_status == "routed",
            "route_status": macos_route_status,
            "expected_os": "macos",
            "expected_adapter_kind": "none",
            "required_evidence": ["p1_lifecycle_unit_passed"],
            "qualification_status": "model_only" if macos_route_status == "routed" else "pending_runner",
            "aa_status": "not_applicable",
            "reason": "Conditional self-hosted macOS CPU lifecycle model",
        },
    ]


def _p2_jobs(
    *,
    macos_route_status: str,
    windows_gpu_available: bool,
) -> List[Dict[str, Any]]:
    return [
        {
            "job": "p2-prepare",
            "phase": "P2",
            "required": True,
            "routed": True,
            "route_status": "routed",
            "expected_os": "linux",
            "expected_adapter_kind": "none",
            "required_evidence": ["p2_schema_fault_tests_passed", "dense_stream_plan_frozen"],
            "qualification_status": "qualified",
            "aa_status": "not_applicable",
            "reason": "P2.0 schema/parser fault injection and dense-stream plan freeze on fixed SHA",
        },
        {
            "job": "p2-linux-software",
            "phase": "P2",
            "required": True,
            "routed": True,
            "route_status": "routed",
            "expected_os": "linux",
            "expected_adapter_kind": "none",
            "required_evidence": ["p2_local_dry_run_passed"],
            "qualification_status": "software_only",
            "aa_status": "not_applicable_software",
            "reason": "Hosted Ubuntu dry-run of dual-tree contract, A-group wrapper, and fault inject",
        },
        {
            "job": "p2-windows-gpu",
            "phase": "P2",
            "required": bool(windows_gpu_available),
            "routed": bool(windows_gpu_available),
            "route_status": "routed" if windows_gpu_available else "skipped_not_requested",
            "expected_os": "windows",
            "expected_adapter_kind": "hardware",
            "required_evidence": ["p2_release_timing_or_skip_reason"],
            "qualification_status": "pending_aa" if windows_gpu_available else "pending_runner",
            "aa_status": "pending_aa",
            "reason": "Optional Windows discrete GPU Release timing / non-coherent path (gated)",
        },
        {
            "job": "p2-macos-gpu",
            "phase": "P2",
            "required": macos_route_status == "routed",
            "routed": macos_route_status == "routed",
            "route_status": macos_route_status,
            "expected_os": "macos",
            "expected_adapter_kind": "hardware",
            "required_evidence": ["p2_debug_a_or_skip_reason"],
            "qualification_status": "pending_aa" if macos_route_status == "routed" else "pending_runner",
            "aa_status": "pending_aa",
            "reason": "Conditional self-hosted macOS MoltenVK Debug+Validation A-group",
        },
        {
            "job": "p2-aggregate",
            "phase": "P2",
            "required": True,
            "routed": True,
            "route_status": "routed",
            "expected_os": "linux",
            "expected_adapter_kind": "none",
            "required_evidence": ["p2_software_jobs_passed"],
            "qualification_status": "qualified",
            "aa_status": "not_applicable",
            "reason": "Require prepare+linux-software; optional hardware may honest-pending",
        },
    ]


def build_expected_matrix(
    *,
    sha: str,
    macos_route_status: str = "skipped_no_runner",
    windows_gpu_available: bool = True,
    webgpu_browser_available: bool = True,
    baseline_phase: str = "P0",
    run_id: str = "",
) -> Dict[str, Any]:
    """Build expected-matrix.json describing required/optional jobs, required real-scene evidence, and qualification.

    baseline_phase defaults to P0 so existing P0 callers keep a P0-only matrix.
    CI push/dispatch that wants P1 software+optional hardware should pass baseline_phase='both' or 'P1'.
    Pass 'P2' or 'all' to include P2.0 freeze jobs.
    """
    phase = normalize_baseline_phase(baseline_phase)
    jobs: List[Dict[str, Any]] = []
    if phase_includes_p0(phase):
        jobs.extend(
            _p0_jobs(
                macos_route_status=macos_route_status,
                windows_gpu_available=windows_gpu_available,
                webgpu_browser_available=webgpu_browser_available,
            )
        )
    if phase_includes_p1(phase):
        jobs.extend(
            _p1_jobs(
                macos_route_status=macos_route_status,
                windows_gpu_available=windows_gpu_available,
                webgpu_browser_available=webgpu_browser_available,
            )
        )
    if phase_includes_p2(phase):
        jobs.extend(
            _p2_jobs(
                macos_route_status=macos_route_status,
                windows_gpu_available=windows_gpu_available,
            )
        )
    return {
        "schema_version": SCHEMA_VERSION,
        "phase": phase,
        "sha": sha,
        **({"run_id": run_id} if run_id else {}),
        "jobs": jobs,
    }
