#!/usr/bin/env python3
"""Build and verify P1 hardware smoke receipts. Neither job measures a candidate A/B."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any

_REPO_ROOT = str(Path(__file__).resolve().parents[2])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from Tools.RenderBaseline.schema import MetricStatus, build_metric
from Tools.RenderBaseline.webgpu_receipt import (
    EXPECTED_MODE12_SPP, MODE_STATUS_HARDWARE_VERIFIED, _engine_adapter_error,
    load_p1_browser_json, p1_mode11_queue_error,
)
from Tools.RenderBaseline.windows_gpu_receipt import build_windows_gpu_receipt

_MODEL_TESTS = {"UnitP1OnDemandLifecycle", "UnitRHIResourceLedger",
                "UnitD3D12DescriptorSlotPolicy", "UnitLumenPassLifetime", "UnitSurfaceCacheOptionalAtlases", "TestNaniteStreamingManager"}
_BROWSER_CASES = {(mode, tier) for mode in (11, 12) for tier in EXPECTED_MODE12_SPP}
_NANITE_FIELDS = set("lazy empty_bytes step generation page offset bytes source_digest "
                     "readback_digest upload draw visible albedo_equal allocations".split())
_SC_TEST = "TestVulkanSurfaceCacheOptionalAtlases"
_SC_ORDINALS = (2, 3)


def _fingerprint(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return "sha256:" + hashlib.sha256(encoded).hexdigest()


def _read_ctest(path: Path) -> list[str]:
    """CTest may return success for a skipped test or a partially matched regex."""
    try:
        cases = ET.parse(path).findall(".//testcase")
    except (ET.ParseError, OSError):
        return []
    return [case.get("name", "") for case in cases
            if case.get("status") == "run" and not any(
                case.find(tag) is not None for tag in ("skipped", "failure", "error"))]


def _read_json(path: Path) -> dict | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _read_log(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError):
        return ""


def _reject(receipt: dict, reason: str) -> None:
    receipt["status"] = "failed"
    receipt["metrics"].append(build_metric(
        metric="p1_smoke_evidence", unit="count", source="p1_receipt.py",
        sample_count=0, statistic="count", value=None,
        status=MetricStatus.INVALID_SAMPLE, reason=reason,
    ))


def _valid_count(metric: dict, expected: int) -> bool:
    return (metric.get("status") == "ok" and metric.get("sample_count") == expected
            and metric.get("value") == expected)


def _nanite_error(log: str, vk: dict) -> str:
    """Replay TestVulkanNaniteSmoke's three five-draw sequences from CTest -V."""
    if not isinstance(log, str) or not re.search(
            r"Test\s+#\d+:\s+TestVulkanNaniteSmoke\s+\.+\s+Passed\b", log):
        return "Missing or unsuccessful TestVulkanNaniteSmoke log"
    if ("[VulkanDevice] Initialized with validation layers enabled." not in log
            or re.search(r"validation disabled|validation requested but|debug messenger setup failed"
                         r"|\[Vulkan validation\]\s+ERROR|validation error|GPU fault|VK_ERROR_DEVICE_LOST"
                         r"|device (?:lost|removed|hung)|page fault", log, re.IGNORECASE)):
        return "Vulkan validation missing, validation error or GPU fault during Nanite smoke"
    devices = re.findall(r"\[VulkanDevice\] Picked physical device: ([^\r\n]+)", log)
    if not devices or any(d.strip() != vk.get("adapter") for d in devices):
        return "Nanite device differs from the Vulkan hardware probe"
    return nanite_draw_error(log, require_span=True)


def nanite_draw_error(log: str, *, require_span: bool = False) -> str:
    """Check actual page contents, draw tickets, mutation and restored pixels."""
    baseline = re.findall(r"\[TestGPUCulling\] visibility_buffer_ non-zero u32s: (\d{1,4})/4096\b", log)
    if len(baseline) != 1 or not 0 < int(baseline[0]) <= 4096:
        return "Missing or invalid baseline visibility readback"
    lines = [line.partition("[P1Nanite]")[2] for line in log.splitlines() if "[P1Nanite]" in line]
    if len(lines) != 10:
        return "Expected five eager and five on-demand Nanite page draws"
    if require_span:
        drain = "[P1PageDrain] variants=3 draws=15 live=0 retiring=0"
        if (log.count(drain) != 1 or log.rfind("[P1Nanite]") >= log.find("[P1NaniteSpan]") or
                log.rfind("[P1NaniteSpan]") >= log.find(drain)):
            return "Missing confirmed drain or misordered Nanite variants"
        spans = [line.partition("[P1NaniteSpan]")[2] for line in log.splitlines() if "[P1NaniteSpan]" in line]
        if len(spans) != 5:
            return "Incomplete multi-page draw sequence"
        lines.extend(spans)
    rows = []
    # TestVulkanNaniteSmoke uses NaniteStreamingConfig's default page geometry.
    page_size, pool_size = 256 * 1024, 256 * 1024 * 1024
    for index, line in enumerate(lines):
        variant, step = divmod(index, 5)
        lazy = int(variant > 0)
        label = f"Nanite lazy={lazy} step={step}"
        row = {}
        for field in line.split():
            key, _, value = field.partition("=")
            if key in row or not re.fullmatch(r"[0-9]{1,20}", value) or int(value) >= 2**64:
                return f"{label}: malformed or duplicate {key}"
            row[key] = int(value)
        pages = 1
        if variant == 2:
            pages = row.pop("pages", 0)
            page_size = row.pop("page_size", 0)
            if (pages < 2 or not page_size or pages * page_size != rows[0]["bytes"]
                    or (step and (pages, page_size) != span_geometry)):
                return f"{label}: inconsistent span or page size"
            span_geometry = pages, page_size
            pool_size = ((rows[0]["bytes"] + 255) // 256 + 1) * 256
        if row.keys() != _NANITE_FIELDS or (row["lazy"], row["step"]) != (lazy, step):
            return f"{label}: missing fields or incorrect order"
        if (row["empty_bytes"] != (0 if lazy else pool_size)
                or row["offset"] != row["page"] * page_size or not 0 < row["bytes"] <= pages * page_size
                or not row["offset"] or row["offset"] % 256
                or row["offset"] + row["bytes"] > pool_size):
            return f"{label}: invalid empty-pool size or payload range"
        if (row["draw"] != step + 1 or row["upload"] != (5 if step == 4 else 1)
                or row["generation"] != (2 if step == 4 else 1)
                or row["allocations"] != pages * (2 if step == 4 else 1)):
            return f"{label}: inconsistent draw, upload, generation or allocation count"
        if step in (1, 2, 3) and row["page"] != rows[-1]["page"]:
            return f"{label}: repeated draw changed page"
        if not row["source_digest"] or (rows and any(
                row[key] != rows[0][key] for key in ("bytes", "source_digest"))):
            return f"{label}: inconsistent source payload"
        if step == 2:
            if (row["readback_digest"] in (0, row["source_digest"]) or row["visible"]
                    or row["albedo_equal"] or (lazy and row["readback_digest"] != rows[2]["readback_digest"])):
                return f"{label}: corrupt-page negative control did not change the readback and image"
        elif (row["readback_digest"] != row["source_digest"]
              or row["visible"] != int(baseline[0]) or row["albedo_equal"] != 1):
            return f"{label}: page readback, visibility or albedo differs from baseline"
        rows.append(row)
    if require_span:
        # Separate lifetime draw. Keep the original 15-row payload matrix intact.
        marker = "[P1PageDetach]"
        if (log.count(marker) != 1 or not log.rfind("[P1NaniteSpan]") < log.find(marker) < log.find(drain)
                or not re.search(re.escape(drain) + r" detach_draws=1\r?$", log, re.M)):
            return "Missing detached page draw or invalid drain ordering"
        last = rows[-1]
        ticket = last["draw"] + 1
        values = {}
        for field in log.partition(marker)[2].splitlines()[0].split():
            key, _, value = field.partition("=")
            if key in values or not re.fullmatch(r"[0-9]{1,20}", value) or int(value) >= 2**64:
                return "Malformed detached page evidence"
            values[key] = int(value)
        if values.pop("retained_bytes", 0) < pool_size or values != dict(
                generation=last["generation"], upload=last["upload"], draw=ticket, release=ticket,
                completed=ticket, pool_bytes=pool_size, remaining=0, readback_digest=last["source_digest"],
                visible=last["visible"], albedo_equal=1):
            return "Detached page identity, completion or readback mismatch"
    return ""


def _sc_recovery_error(log: str, exit_code: int, vk: dict) -> str:
    """Replay the isolated CTest -V process, including its validation and readback evidence."""
    if type(exit_code) is not int or exit_code != 0 or not isinstance(log, str):
        return f"Missing or unsuccessful {_SC_TEST} process"
    results = re.findall(rf"^1/1 Test #(\d+): {_SC_TEST} \.+\s+Passed\b", log, re.MULTILINE)
    if len(results) != 1 or re.search(r"\*\*\*Failed|Not Run|Skipped|[1-9]\d* tests failed", log, re.I):
        return f"Expected exactly one successful {_SC_TEST}"
    if re.search(r"validation disabled|validation requested but|debug messenger setup failed"
                 r"|\[Vulkan validation\]\s+(?:WARN|ERROR)|validation error|VUID-|VK_ERROR_|GPU fault"
                 r"|device (?:lost|removed|hung)|page fault|Double-free", log, re.I):
        return "Vulkan validation or GPU failure during SC recovery"
    # Bind each line to the test number. Reject partial output, extra cases
    # and data spliced into a successful CTest log from another process.
    prefix = results[0] + ": "
    lines = [line.strip() for line in log.splitlines()]
    devices = [line for line in lines if "[VulkanDevice] Picked physical device:" in line]
    layers = [line for line in lines if "[VulkanDevice] Initialized" in line]
    messengers = [line for line in lines if "[VulkanDevice] Debug messenger" in line]
    drivers = [line for line in lines if "[VulkanDevice] Driver:" in line]
    if devices != [prefix + f"[VulkanDevice] Picked physical device: {vk.get('adapter')}"]:
        return "SC device differs from the Vulkan hardware probe"
    if layers != [prefix + "[VulkanDevice] Initialized with validation layers enabled."]:
        return "Missing or ambiguous SC validation enablement"
    if messengers != [prefix + "[VulkanDevice] Debug messenger initialized."]:
        return "Missing or ambiguous SC debug messenger initialization"
    driver = vk.get("driver_version")
    if (type(driver) is not int or not 0 <= driver < 2**32 or len(drivers) != 1
            or not drivers[0].startswith(prefix + "[VulkanDevice] Driver: ")
            or re.findall(r"\bdriver_version=(\S+)", drivers[0]) != [str(driver)]):
        return "SC driver differs from the Vulkan hardware probe"
    # The fixture reports a case only after a real fence wait, all 14 RGBA16F
    # snapshots compare bit-for-bit, and every retired handle is reclaimed.
    markers = ("[SC recovery]", "[SC history]", "[SC slots]", "[WRC slots]")
    rows = [line for line in lines if any(marker in line for marker in markers)]
    expected = [
        prefix + f"[SC recovery] failAt={ordinal} rollback={ticket} cleared=6 "
        f"valid=128 rejected=128 completed={ticket} retiring=0"
        for ticket, ordinal in enumerate(_SC_ORDINALS, 1)
    ]
    # The same test now follows the rollback injections with two poisoned
    # history checks. An older executable lacks both markers despite passing.
    expected.extend(prefix + f"[SC history] resolve={mode} cold_mask=1 warm_mask=3 carry=1 invalid=2"
                    for mode in ("tile", "direct"))
    expected.extend((
        prefix + "[SC slots] rollback=2,3,5,6 legacy=2 slotted=6 submitted=4 completed=4 verified_pairs=6",
        prefix + "[WRC slots] frame=256 slot=2 before=0,1 completed=7,5 reset=0,1",
    ))
    passed = log.index(f"1/1 Test #{results[0]}: {_SC_TEST} ")
    if rows != expected or log.index(expected[-1]) >= passed:
        return "Missing or invalid SC rollback, history, light slot contents or probe readback"
    return ""


def _windows_error(receipt: dict, metrics: dict) -> str:
    raw = receipt.get("probes")
    if not isinstance(raw, dict) or receipt["identity"].get("artifact_fingerprint") != _fingerprint(raw):
        return "Windows probe evidence is absent or its fingerprint differs"
    tests = raw.get("ctest_passed")
    if (not isinstance(tests, list) or not all(isinstance(name, str) for name in tests)
            or sorted(tests) != sorted(_MODEL_TESTS)
            or not _valid_count(metrics.get("p1_lifecycle_unit_passed", {}), len(tests))):
        return "CTest must execute and pass the lifecycle, ledger, SC and Nanite tests"
    d3d, vk = raw.get("d3d12"), raw.get("vulkan")
    for name, probe in (("D3D12", d3d), ("Vulkan", vk)):
        if (not isinstance(probe, dict) or probe.get("pass") is not True
                or probe.get("adapter_kind") != "hardware"
                or str(probe.get("adapter") or "").strip().lower() in ("", "none", "unknown")):
            return f"{name} hardware probe missing or failed"
    if (vk.get("device_type") not in ("discrete_gpu", "integrated_gpu")
            or vk.get("pixels_verified") != 4096 or vk.get("non_black_pixels") != 4096
            or not _valid_count(metrics.get("vulkan_offscreen_pixels_verified", {}), 4096)):
        return "Vulkan must verify the full 64x64 hardware readback"
    if error := _nanite_error(raw.get("nanite_log"), vk):
        return error
    if not _valid_count(metrics.get("p1_nanite_steps_verified", {}), 15):
        return "Nanite verified count disagrees with eager and on-demand draws"
    if error := _sc_recovery_error(raw.get("sc_recovery_log"), raw.get("sc_recovery_exit_code"), vk):
        return error
    recoveries = metrics.get("p1_sc_recoveries_verified", {})
    if (not _valid_count(recoveries, len(_SC_ORDINALS)) or recoveries.get("source") != _SC_TEST):
        return "SC verified count or source disagrees with Vulkan recovery evidence"
    samples = d3d.get("samples_ms")
    freq = d3d.get("queue_frequency_hz")
    if (type(freq) is not int or freq <= 0 or not isinstance(samples, list) or not samples
            or len(samples) != d3d.get("sample_count")
            or any(type(v) not in (int, float) or not math.isfinite(v) or v < 0 for v in samples)):
        return "D3D12 timestamps require valid raw samples and frequency"
    # TestD3D12TimestampGpu uses llround for the nearest-rank index.
    p95 = sorted(samples)[int(0.95 * (len(samples) - 1) + 0.5)]
    timing = metrics.get("d3d12_gpu_ms", {})
    if (p95 <= 0 or p95 != d3d.get("p95_ms") or timing.get("value") != p95
            or timing.get("sample_count") != len(samples) or timing.get("status") != "ok"):
        return "D3D12 P95 disagrees with raw samples"
    return ""


def _dawn_lifecycle_error(observation: dict) -> str:
    """Recheck one continuous mode-11 run independently of the browser verdict."""
    proof = observation.get("p1Lifecycle")
    if (not isinstance(proof, dict) or proof.get("scope") != "mode11-output-and-fusion"
            or not isinstance(proof.get("frames"), list) or len(proof["frames"]) != 15
            or observation["framesRendered"] < 108
            or [observation.get(k) for k in ("width", "height", "internalWidth", "internalHeight")]
            != [1280, 720, 2560, 1440]):
        return "Missing P1 Sponza output and Fusion lifecycle"

    def handle(value):
        return (isinstance(value, str) and re.fullmatch(r"(0|[1-9][0-9]{0,19})", value)
                and int(value) < (1 << 64) - 1)

    slots, fusion = {}, set()
    world = None
    for i, row in enumerate(proof["frames"]):
        width, height = (960, 540) if 3 <= i < 12 else (1280, 720)
        if (not isinstance(row, dict) or type(row.get("frame")) is not int or row["frame"] != 90 + i
                or type(row.get("slot")) is not int or row["slot"] != i % 3
                or row.get("indirectActive") is not True
                or (row.get("width"), row.get("height")) != (width, height)
                or (row.get("canvasWidth"), row.get("canvasHeight")) != (width, height)):
            return f"Invalid P1 output resize, recovery or tile evidence at observation {i}"
        if i == 0:
            world = row.get("world")
        routes = (row.get("world"), row.get("ddgi"), row.get("spgi"))
        if (not all(handle(v) for v in routes) or routes[0] != world
                or len(set(routes)) != (3 if 6 <= i < 9 else 1)):
            return f"Missing P1 Fusion input switch or recovery at observation {i}"
        fusion.update(routes)
        for key in ("noDirect", "indirect"):
            atlas = row.get(key)
            if (not isinstance(atlas, dict) or not handle(atlas.get("handle"))
                    or atlas.get("format") != "rgba16f" or atlas.get("width") != 2048 or atlas.get("height") != 2048
                    or atlas.get("logicalBytes") != atlas["width"] * atlas["height"] * 8
                    or slots.setdefault((row["slot"], key), atlas["handle"]) != atlas["handle"]):
                return f"Invalid P1 {key} atlas at observation {i}"
    if len(set(slots.values())) != 6 or fusion.intersection(slots.values()):
        return "Aliased P1 Dawn textures"
    return ""


def _browser_error(receipt: dict, metrics: dict) -> str:
    identity = receipt["identity"]
    if (identity.get("diagnostic_config") or identity.get("fallback") != "none"
            or identity.get("adapter_kind") != "hardware"):
        return "P1 browser requires hardware without fallback or diagnostic overrides"
    files = identity.get("verified_wasm_files")
    artifact = identity.get("artifact_fingerprint")
    if (not isinstance(files, dict) or set(files) != {"wasm.html", "TestDawnWASM.js", "TestDawnWASM.wasm"}
            or any(not isinstance(item, dict) or type(item.get("bytes")) is not int or item["bytes"] <= 0
                   or not re.fullmatch("[0-9a-f]{64}", str(item.get("sha256"))) for item in files.values())
            or not re.fullmatch("sha256:[0-9a-f]{16}", str(artifact))
            or identity.get("input_fingerprint") != _fingerprint([identity.get("sha"), artifact, files])):
        return "Missing or mismatched P1 deployed WASM file evidence"
    configs = identity.get("verified_mode_configs")
    results = receipt.get("mode_results")
    if (not isinstance(configs, list) or not isinstance(results, dict)
            or len(configs) != len(_BROWSER_CASES) or len(results) != len(_BROWSER_CASES)):
        return "Expected three verified tiers in each of mode 12 and mode 11"
    remaining = _BROWSER_CASES.copy()
    devices = {}
    for config in configs:
        if not isinstance(config, dict):
            return "Invalid browser config"
        mode, tier = config.get("mode"), config.get("tier")
        if type(mode) is not int or not isinstance(tier, str) or (mode, tier) not in remaining:
            return "Duplicate or invalid browser mode/tier"
        remaining.remove((mode, tier))
        key = config.get("run_key")
        if key != f"mode{mode}_{tier}":
            return "Mismatched P1 mode and run key"
        devices[key] = dict(modeAdapter=config.get("mode_adapter"), engineAdapter=config.get("engine_adapter"))
        result = results.get(key) if isinstance(key, str) else None
        if (not isinstance(result, dict) or result.get("status") != MODE_STATUS_HARDWARE_VERIFIED
                or result.get("mode") != mode or result.get("tier") != tier
                or not re.fullmatch(r"[1-9]\d*x[1-9]\d*", str(config.get("resolution")))
                or str(config.get("reported_tier")).lower() != tier
                or config.get("reported_spp") != EXPECTED_MODE12_SPP[tier]
                or config.get("spp") != EXPECTED_MODE12_SPP[tier]):
            return f"Missing hardware report or wrong effective tier/spp for mode {mode} {tier}"
        adapter = config.get("mode_adapter")
        if (not isinstance(adapter, dict) or adapter.get("adapterKind") != "hardware"
                or adapter.get("isFallbackAdapter") is not False or not identity.get("adapter")
                or adapter.get("adapterName") != identity["adapter"]):
            return f"Missing or mismatched hardware probe for {key}"
        observed = config.get("observation")
        if not isinstance(observed, dict):
            return f"Missing engine observation for {key}"
        if mode == 11:
            final_frame = 108 if tier == "balanced" else 30
            if error := p1_mode11_queue_error(observed, tier):
                return f"{error} for {key}"
            if (observed.get("mode") != 11 or observed.get("scene") != "sponza"
                    or observed.get("worldGIEnabled") is not True
                    or str(observed.get("requestedTier")).lower() != tier
                    or config.get("resolution") != "1280x720"
                    or [observed.get(k) for k in ("width", "height", "internalWidth", "internalHeight")]
                    != [1280, 720, 2560, 1440]
                    or type(observed.get("framesRendered")) is not int or observed["framesRendered"] != final_frame
                    or type(observed.get("validationErrorCount")) is not int
                    or observed["validationErrorCount"] != 0 or observed.get("deviceLost") is not False):
                return f"Missing clean {final_frame}-frame Sponza report for {key}"
            if tier == "balanced":
                error = _dawn_lifecycle_error(observed)
                if error:
                    return error
        else:
            if (observed.get("mode", 12) != 12 or observed.get("multiShadowPages") != 7
                    or any(type(observed.get(field)) not in (int, float) or not math.isfinite(observed[field])
                           for field in ("cpuRefRed", "onscreenR", "offscreenR", "sealedR"))
                    or min(observed["cpuRefRed"], observed["onscreenR"], observed["offscreenR"]) <= 0
                    or observed["sealedR"] >= 1e-4):
                return f"Missing two-room radiance and shadow-page evidence for {key}"
    if error := _engine_adapter_error(dict(browserAdapter=identity.get("preflight_adapter"),
                                           adapterName=identity.get("adapter"), runs=devices)):
        return error
    for name, count in (("mode12_tiers_verified", 3), ("mode11_sponza_verified", 3),
                        ("p1_shared_regression_verified", len(_BROWSER_CASES))):
        if not _valid_count(metrics.get(name, {}), count):
            return f"{name} does not match the six real-scene reports"
    return ""


def hardware_smoke_error(receipt: dict) -> str:
    """Recheck hardware data at aggregation so substituting a count cannot pass."""
    metrics = {m["metric"]: m for m in receipt["metrics"]}
    if receipt["job"] == "p1-windows-gpu":
        return _windows_error(receipt, metrics)
    if receipt["job"] == "p1-webgpu-browser":
        return _browser_error(receipt, metrics)
    return ""


def build_p1_windows_gpu_receipt(
    *, sha: str, run_id: str, ctest_passed: list[str], ctest_rc: int,
    d3d12_data: dict | None, vulkan_data: dict | None, d3d12_rc: int, vulkan_rc: int,
    nanite_log: str, sc_recovery_log: str, sc_recovery_exit_code: int,
) -> dict:
    receipt = build_windows_gpu_receipt(
        sha=sha, run_id=run_id, d3d12_data=d3d12_data, vulkan_data=vulkan_data,
        ctest_exit_code=ctest_rc, unit_tests_passed=len(ctest_passed),
        d3d12_exit_code=d3d12_rc, vulkan_exit_code=vulkan_rc,
        rerun_command=(
            'ctest --test-dir C:/b/p1 -C Release -R "^(' + "|".join(sorted(_MODEL_TESTS)) + ')$" '
            '--no-tests=error --output-junit C:/b/p1/lifecycle.xml && '
            'ctest --test-dir C:/b/p1 -C Release -V -R "^TestVulkanNaniteSmoke$" --no-tests=error && '
            f'ctest --test-dir C:/b/p1 -C Release -V -R "^{_SC_TEST}$" --no-tests=error '
            '--output-log sc-recovery-gpu.log && '
            'C:/b/p1/Tests/UnitTests/Release/UnitD3D12TimestampGpu.exe --out d3d12-timestamp.json && '
            'C:/b/p1/Tests/UnitTests/Release/UnitVulkanOffscreenSmoke.exe --prefer-hardware'
        ),
    )
    receipt["job"] = "p1-windows-gpu"
    receipt["probes"] = {"ctest_passed": ctest_passed, "d3d12": d3d12_data,
                         "vulkan": vulkan_data, "nanite_log": nanite_log,
                         "sc_recovery_log": sc_recovery_log, "sc_recovery_exit_code": sc_recovery_exit_code}
    receipt["identity"].update(
        phase="P1", scene="p1_models_and_hardware_probes",
        input_fingerprint=_fingerprint([sha, receipt["rerun_command"]]),
        artifact_fingerprint=_fingerprint(receipt["probes"]),
    )
    for metric in receipt["metrics"]:
        if metric["metric"] == "cpp_unit_tests_passed":
            metric["metric"] = "p1_lifecycle_unit_passed"
    if not _nanite_error(nanite_log, vulkan_data or {}):
        steps = nanite_log.count("[P1Nanite]") + nanite_log.count("[P1NaniteSpan]")
        receipt["metrics"].append(build_metric(
            metric="p1_nanite_steps_verified", unit="count", source="TestVulkanNaniteSmoke",
            sample_count=steps, statistic="count", value=steps,
        ))
    if not _sc_recovery_error(sc_recovery_log, sc_recovery_exit_code, vulkan_data or {}):
        count = sc_recovery_log.count("[SC recovery]")
        receipt["metrics"].append(build_metric(
            metric="p1_sc_recoveries_verified", unit="count", source=_SC_TEST,
            sample_count=count, statistic="count", value=count,
        ))
    error = hardware_smoke_error(receipt)
    if error:
        _reject(receipt, error)
    return receipt


def retarget_webgpu_receipt_as_p1(webgpu_receipt: dict, *, sha: str, run_id: str) -> dict:
    """Reuse P0's browser parser but preserve and verify the source identity."""
    identity = dict(webgpu_receipt.get("identity") or {})
    data = dict(webgpu_receipt, job="p1-webgpu-browser", identity=identity,
                metrics=list(webgpu_receipt.get("metrics") or []))
    if (webgpu_receipt.get("job") != "webgpu-browser" or identity.get("phase") != "P0"
            or identity.get("sha") != sha or identity.get("run_id") != run_id
            or identity.get("os") != "windows" or identity.get("backend") != "webgpu"):
        _reject(data, "WebGPU source job, SHA, run ID or platform mismatch")
        return data
    identity.update(phase="P1", scene="p1_shared_webgpu_regression",
                    workload="isolated_mode12_and_mode11_tiers_with_mode11_output_and_fusion_switch")
    data["rerun_command"] = (
        "$env:PRIMAL_WEBGPU_REQUIRE_HARDWARE='1'; $env:PRIMAL_WEBGPU_SPONZA_WORLD_GI='1'; "
        "$env:PRIMAL_WEBGPU_P1_LIFECYCLE='1'; node Testing/DynamicGI/verify_webgpu_browser.mjs "
        "out/wasm-deploy out/p1-webgpu-replay 'high,balanced,constrained' '12,11'"
    )
    if data.get("status") != "passed":
        _reject(data, "Source browser receipt did not pass")
        return data
    configs = identity.get("verified_mode_configs")
    count = len(configs) if isinstance(configs, list) else 0
    data["metrics"].append(build_metric(
        metric="p1_shared_regression_verified", unit="count", source="verify_webgpu_browser.mjs",
        sample_count=count, statistic="count", value=float(count),
    ))
    error = hardware_smoke_error(data)
    if error:
        _reject(data, error)
    return data


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Emit P1 CI smoke receipts")
    sub = parser.add_subparsers(dest="cmd", required=True)
    win = sub.add_parser("windows-gpu")
    win.add_argument("--ctest-junit", required=True, type=Path)
    win.add_argument("--ctest-exit-code", type=int, required=True)
    win.add_argument("--nanite-log", required=True, type=Path)
    win.add_argument("--sc-recovery-log", required=True, type=Path)
    win.add_argument("--sc-recovery-exit-code", required=True, type=int)
    win.add_argument("--d3d12-json", required=True, type=Path)
    win.add_argument("--vulkan-json", required=True, type=Path)
    win.add_argument("--d3d12-exit-code", type=int, required=True)
    win.add_argument("--vulkan-exit-code", type=int, required=True)
    web = sub.add_parser("webgpu-browser")
    web.add_argument("--from-receipt", required=True, type=Path)
    for command in (win, web):
        command.add_argument("--sha", required=True)
        command.add_argument("--run-id", required=True)
        command.add_argument("--out", required=True, type=Path)

    args = parser.parse_args(argv)
    if args.cmd == "windows-gpu":
        receipt = build_p1_windows_gpu_receipt(
            sha=args.sha, run_id=args.run_id,
            nanite_log=_read_log(args.nanite_log), sc_recovery_log=_read_log(args.sc_recovery_log),
            sc_recovery_exit_code=args.sc_recovery_exit_code,
            ctest_passed=_read_ctest(args.ctest_junit), ctest_rc=args.ctest_exit_code,
            d3d12_data=_read_json(args.d3d12_json), vulkan_data=_read_json(args.vulkan_json),
            d3d12_rc=args.d3d12_exit_code, vulkan_rc=args.vulkan_exit_code,
        )
    else:
        try:
            source = load_p1_browser_json(args.from_receipt.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            source = None
        if not isinstance(source, dict) or not source:
            print(f"Missing or invalid source receipt: {args.from_receipt}", file=sys.stderr)
            return 1
        receipt = retarget_webgpu_receipt_as_p1(source, sha=args.sha, run_id=args.run_id)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(receipt, indent=2) + "\n", encoding="utf-8")
    return 0 if receipt["status"] == "passed" else 1


if __name__ == "__main__":
    sys.exit(main())
