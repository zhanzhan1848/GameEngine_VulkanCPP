#!/usr/bin/env python3
"""Replay Windows Vulkan SC atlas destruction from a trusted P1 stress capture.

[VmaLifetime] release is printed before vmaDestroyImage. Only [P1SCRelease]
after the call and allocator Free, within the corresponding render frame,
can establish the synchronous path. Driver residency and P1 gates are separate.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Tools.RenderBaseline import check_p1_switch_time as timing, run_p1_stress as stress, run_p1_windows_sponza as win
from Tools.RenderBaseline.webgpu_receipt import load_p1_browser_json

NAMES = tuple(f"SurfaceCache_{group}_{slot}" for group in ("Lighting_NoDirect", "IndirectOut") for slot in range(3))
VMA = re.compile(r"\[VmaLifetime\] (create|release) block=(\d+) offset=(\d+) bytes=(\d+) "
                 r"block_bytes=(\d+) dedicated=([01]) name=(.*)$")
RETURN = re.compile(r"\[P1SCRelease\] handle=(\d+) last_use=(\d+) completed=(\d+)$")


def _ledger(path: Path, cpu: dict):
    result = stress.read_stress_trace(path, "vulkan", win.CYCLES)
    resources = []
    rows = list(stress.checked_snapshots(path, resources))
    # A completed snapshot records how many frames have already been submitted.
    # Its frame field may already refer to the next one-based submission.
    first = {}
    for row in rows:
        if row["event"] == "completed":
            for ticket in range(len(first) + 1, row["completed_ticket"] + 1):
                first[ticket] = row["ticket"], row["completed_ticket"]
    groups, names, releases, retired = Counter(), {}, {}, {}
    creates, order = [], []
    for e in resources:
        if e["owner"] != "sc":
            continue
        key, kind, gen = e["id"], e["kind"], e["generation"]
        if kind == 0:
            stress.native._check_counts(e, ("vma_block_id", "vma_offset", "vma_allocation_bytes",
                                            "vma_block_bytes", "vma_dedicated"), "SC binding")
            if (not 0 < e["vma_block_id"] < 1 << 64 or e["vma_offset"] or e["vma_dedicated"] != 1 or
                    not e["bytes"] <= e["vma_allocation_bytes"] == e["vma_block_bytes"] < 1 << 64):
                raise ValueError(f"SC id {key}: expected a dedicated VMA block")
            names[key] = NAMES[groups[gen]]
            groups[gen] += 1
            creates.append(e)
            order.append(("create", key))
        elif kind == 3:
            if e["slot"] != cpu[e["ticket"] - 1]["slot"]:
                raise ValueError(f"SC id {key}: submission used a different frame slot")
        elif kind == 4:
            if not e["ticket"] or e["frame"] != e["ticket"]:
                raise ValueError(f"SC id {key}: expected a switch immediately after last use")
            releases[key] = e["ticket"]
        elif kind == 5:
            last = releases[key]
            frame, completed = first[last]
            if (e["frame"], e["ticket"]) != (max(last, frame), completed):
                raise ValueError(f"SC id {key}: retirement differs from first eligible completion")
            retired[key] = e
            order.append(("release", key))
    starts = [stress.WARMUP + cycle * stress.STEPS + step for cycle in range(win.CYCLES)
              for step in (0, 2, 4, 11) for _ in NAMES]
    if [e["frame"] for e in creates] != starts or any(n != len(NAMES) for n in groups.values()):
        raise ValueError("incomplete SC generation schedule")
    return creates, names, releases, retired, order, result["sc_overlap"]["cycles_observed"]


def verify(trace: Path, log: str) -> dict:
    """Join each allocation occurrence, never treating VkDeviceMemory as a permanent identity."""
    # Reuse host fence/slot validation without requiring GPU timestamp queries.
    frame_log = "\n".join(line for line in log.splitlines() if "[FRAME_TIMING]" in line)
    cpu, _ = timing._timings(frame_log, win.STRESS_FRAMES, expanded=True)
    creates, names, releases, retired, order, overlap = _ledger(trace, cpu)
    blocks = {e["vma_block_id"] for e in creates}
    marked = "[P1SCRelease]" in log
    live, other = {}, defaultdict(set)
    pending = None
    frame = opened = closed = confirmed = peak = held = 0
    for number, line in enumerate(log.splitlines(), 1):
        where = f"render.log:{number}"
        tags = sum(line.count(t) for t in ("[VmaLifetime]", "[P1SCRelease]", "[FRAME_TIMING]"))
        if not tags:
            continue
        if tags != 1:
            raise ValueError(f"{where}: mixed diagnostic records")
        if "[FRAME_TIMING]" in line:
            if pending is not None:
                raise ValueError(f"{where}: SC destruction did not return before frame end")
            frame += 1
            continue
        if "[P1SCRelease]" in line:
            m = RETURN.search(line)
            if not m or pending is None or tuple(map(int, m.groups())) != pending:
                raise ValueError(f"{where}: missing or mismatched SC handle or completion ticket")
            pending = None
            confirmed += 1
            continue
        m = VMA.search(line)
        if not m:
            raise ValueError(f"{where}: malformed VMA record")
        action, name = m[1], m[7]
        block, offset, size, capacity, dedicated = map(int, m.groups()[1:6])
        if name not in NAMES:
            # Other buffers and images may suballocate a former SC address.
            # Track only those blocks and do not require unrelated teardown.
            if block in live:
                raise ValueError(f"{where}: another resource occupies a live SC block")
            if block in blocks:
                if action == "create":
                    other[block].add(offset)
                else:
                    other[block].discard(offset)
            continue
        if pending is not None:
            raise ValueError(f"{where}: SC operation before destruction returned")
        if action == "create":
            if opened >= len(creates) or block in live or other[block]:
                raise ValueError(f"{where}: extra or overlapping SC allocation")
            e = creates[opened]
            live[block] = e
            held += capacity
            peak = max(peak, held)
            opened += 1
        else:
            e = live.pop(block, None)
            if e is None:
                raise ValueError(f"{where}: release without a live SC block")
            held -= capacity
            closed += 1
        key = e["id"]
        if (block, offset, size, capacity, dedicated, name) != (
                e["vma_block_id"], e["vma_offset"], e["vma_allocation_bytes"],
                e["vma_block_bytes"], e["vma_dedicated"], names[key]):
            raise ValueError(f"{where}: SC id {key} allocation identity mismatch")
        if marked:
            expected_frame = (e if action == "create" else retired[key])["frame"]
            if order[opened + closed - 1] != (action, key) or frame != expected_frame:
                raise ValueError(f"{where}: SC id {key} out of order or outside frame {expected_frame}")
            if action == "release":
                pending = (e["rhi_backing"] ^ (1 << 63), releases[key], retired[key]["ticket"])
    if "[VmaLifetime]" in log and (opened != len(creates) or closed != opened or live):
        raise ValueError("incomplete SC allocation or release coverage")
    if marked and confirmed != len(creates):
        raise ValueError("incomplete SC destruction return coverage")
    return dict(status="observed" if marked else "insufficient", cycles=win.CYCLES,
                cycles_with_in_flight_reopen=overlap, ledger_retirements=len(retired),
                vma_creates=opened, vma_release_calls=closed, synchronous_returns=confirmed,
                peak_live_sc_block_bytes=peak if opened else None,
                reused_sc_block_ids=opened - len(blocks) if opened else None,
                missing=[] if marked else (["P1SCRelease"] if opened else ["VmaLifetime", "P1SCRelease"]))


def analyze(root: Path, expected_sha: str) -> dict:
    folder = root / "stress"
    report = load_p1_browser_json((root / "report.json").read_text(encoding="utf-8"))
    run = load_p1_browser_json((folder / "run.json").read_text(encoding="utf-8"))
    env = run["environment"]
    if (not re.fullmatch("[0-9a-f]{40}", expected_sha) or report["sha"] != expected_sha or
            report["tracked_changes"] != [] or report["untracked_sources"] != [] or
            report["scope"] != "windows_vulkan_sponza_owner_lifecycle" or report["phase"] != "P1" or
            report["profile"] != "sponza_shared_linear_maps_1080p" or report["runs"]["stress"] != run or
            run["case"] != "both" or run["frames"] != win.STRESS_FRAMES or
            type(run["returncode"]) is not int or run["returncode"] != 0 or
            (folder / "exit-code.txt").read_text().strip() != "0" or env["RHI_TEST_PLATFORM"] != "vulkan" or
            env["PRIMAL_P1_CYCLES"] != str(win.CYCLES) or env["SPONZA_MAX_FRAMES"] != str(win.STRESS_FRAMES) or
            any(env[key] != "1" for key in ("PRIMAL_P1_SC", "PRIMAL_P1_NANITE", "PRIMAL_FRAME_TIMING",
                                            "SPONZA_TIMING_ONLY", "PRIMAL_P1_SHARE_LINEAR_MAPS"))):
        raise ValueError("wrong revision, Windows Vulkan stress profile or unsuccessful host exit")
    trace, log = folder / "p1.jsonl", folder / "render.log"
    for path in (trace, log):
        if stress.native.digest(path) != run[path.name + "_sha256"]:
            raise ValueError(f"{path.name} SHA-256 mismatch")
    text = log.read_text(encoding="utf-8", errors="replace")
    scene, _ = win.scene(text, env, run["adapter_samples"][0]["name"])
    if scene != run["scene"]:
        raise ValueError("scene mismatch")
    warnings = stress.validation_evidence(text)
    result = verify(trace, text)
    if result["status"] == "observed" and any(env.get(k) != "1" for k in (
            "PRIMAL_P1_VMA_EVENTS", "PRIMAL_P1_VULKAN_COMPLETED_SC_RELEASE")):
        raise ValueError("missing SC release candidate switches")
    return dict(result, scope="windows_vulkan_stress_sc_release", sha=expected_sha,
                source_report_status=report["status"], source_stress_status=run["status"],
                validation_warnings=warnings, log_sha256=run["render.log_sha256"],
                trace_sha256=run["p1.jsonl_sha256"], driver_budget_verified=False, p1_signed_off=False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Windows Vulkan directory containing report.json and stress/")
    parser.add_argument("--expected-sha", required=True)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    try:
        result = analyze(args.root, args.expected_sha)
    except (OSError, ValueError, KeyError, IndexError, TypeError) as exc:
        result = dict(status="failed", reason=str(exc), p1_signed_off=False)
    text = json.dumps(result, indent=2, ensure_ascii=False)
    if args.out:
        with args.out.open("x", encoding="utf-8") as output:
            print(text, file=output)
    print(text)
    return 0 if result["status"] == "observed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
