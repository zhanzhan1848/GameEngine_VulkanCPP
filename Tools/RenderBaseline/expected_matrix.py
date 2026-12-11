"""Expected platform matrix generator and macOS runner inventory classifier."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from Tools.RenderBaseline.schema import SCHEMA_VERSION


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


def build_expected_matrix(
    *,
    sha: str,
    macos_route_status: str = "skipped_no_runner",
    windows_gpu_available: bool = True,
    webgpu_browser_available: bool = True,
) -> Dict[str, Any]:
    """Build expected-matrix.json describing required/optional jobs, required real-scene evidence, and qualification."""
    return {
        "schema_version": SCHEMA_VERSION,
        "phase": "P0",
        "sha": sha,
        "jobs": [
            {
                "job": "prepare",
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
        ],
    }
