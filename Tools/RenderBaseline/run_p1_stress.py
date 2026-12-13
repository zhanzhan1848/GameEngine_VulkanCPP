#!/usr/bin/env python3
"""Check P1 switch cycles, post-warmup indirect recovery or independent V5 RGB8 readbacks."""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

if __package__:
    from . import p1_sc_readback, p1_visual_gate as visual_gate
else:
    import p1_sc_readback
    import p1_visual_gate as visual_gate

if __package__:
    from . import run_p1_native as native
else:
    import run_p1_native as native

WARMUP, STEPS = 8, 16
ROLLBACK = {10: "SC", 11: "A", 12: "Nanite", 13: "both"}
IMAGE_WARMUP = 120
RECOVERY_WARMUP, RECOVERY_ON, RECOVERY_GENERATIONS = 120, 10, 3
RECOVERY_FRAMES = RECOVERY_WARMUP + RECOVERY_GENERATIONS * (RECOVERY_ON + 1)
DISPATCH_COUNTS = ("trace", "resolve", "reconstruct", "cold_resolve", "warm_resolve")
SC_INDIRECT = 21  # PassDebugView.h
SC_BYTES = 6 * 2048 * 2048 * 8
POOL_BYTES = 256 * 1024 * 1024
FAILURE = re.compile(
    r"\bVUID[-:]|\bERROR\b|VK_ERROR_\w+|device[ _-]*(lost|removed|hung)|"
    r"GPU (?:page )?fault|MTLCommandBufferErrorDomain|failed to wait|fence (?:wait )?timeout|"
    r"rebuild deferred|policy change failed|Surface Cache init failed|shutdown failed", re.I)


def validation_evidence(output: str) -> list[str]:
    if ("[VulkanDevice] Initialized with validation layers enabled." not in output or
            "validation disabled" in output or "debug messenger setup failed" in output):
        raise ValueError("missing active Vulkan validation")
    # Keep warnings attached to the run for baseline comparison. The
    # existing FAILURE check rejects validation errors and VUIDs.
    return [line for line in output.splitlines() if "[Vulkan validation] WARN" in line]


def checked_snapshots(path: Path, resources: list[dict] | None = None, *,
                      sc_reopens: dict[int, list[int]] | None = None):
    """Replay the engine's ledger independently of the aggregate counters."""
    live, retiring, seen = {}, {}, set()
    sc_backings, sc_slots, sc_uses = set(), {}, {}
    sc_created = Counter()
    retired_ticket = 0
    with path.open(encoding="utf-8") as source:
        for line, text in enumerate(source, 1):
            row = json.loads(text)
            where = f"line {line}"
            if not isinstance(row, dict) or row.get("phase") != "P1":
                raise ValueError(f"{where}: invalid phase or row")
            event = row.get("event")
            native._check_counts(row, ("frame", "ticket"), where)
            ticket = row["ticket"]
            if event == "resource":
                native._check_counts(row, ("kind", "id", "bytes", "generation", "rhi_backing", "slot"), where)
                owner, kind, key = row.get("owner"), row["kind"], row["id"]
                if (owner not in native.OWNERS or row.get("queue") != "graphics" or
                        not key or not row["generation"] or not row["bytes"]):
                    raise ValueError(f"{where}: invalid resource")
                identity = (owner, row["bytes"], row["generation"], row["rhi_backing"])
                # ResourceLedgerEventKind: CreateSucceeded, LastUseSubmit, LogicalRelease, RetireCompleted.
                if kind == 0 and key not in seen and ticket == 0:
                    if owner == "sc":
                        backing = row["rhi_backing"]
                        if (row["bytes"] != SC_BYTES // 6 or not 0 < backing < (1 << 64) - 1 or
                                backing in sc_backings):
                            raise ValueError(f"{where}: invalid or overlapping SC atlas backing")
                        sc_backings.add(backing)
                        sc_created[row["generation"]] += 1
                        if sc_created[row["generation"]] > 6:
                            raise ValueError(f"{where}: reused SC generation")
                    seen.add(key)
                    live[key] = (identity, 0)
                elif kind in (3, 4) and key in live and live[key][0] == identity and ticket >= live[key][1]:
                    if kind == 3:
                        if owner == "sc":
                            if key in sc_uses or ticket <= live[key][1] or row["slot"] >= 3:
                                raise ValueError(f"{where}: duplicate or invalid SC last-use submission")
                            sc_slots[key] = row["slot"]
                            sc_uses[key] = (row["frame"], ticket, row["slot"])
                        live[key] = (identity, ticket)
                    else:
                        # A never-submitted generation may be released at ticket zero.
                        # The release frame itself need not be the last-use frame.
                        if owner == "sc":
                            slot = sc_slots.pop(key, None)
                            if ticket != live[key][1] or (ticket and row["slot"] != slot):
                                raise ValueError(f"{where}: SC release does not match last-use ticket and slot")
                        del live[key]
                        retiring[key] = (identity, ticket)
                elif kind == 5 and key in retiring and retiring[key][0] == identity and ticket >= retiring[key][1]:
                    if owner == "sc":
                        sc_backings.remove(row["rhi_backing"])
                    del retiring[key]
                    retired_ticket = max(retired_ticket, ticket)
                else:
                    raise ValueError(f"{where}: invalid resource transition for {owner} handle {key}")
                if resources is not None:
                    resources.append(row)
                continue
            if event not in (*native.EVENTS, "cycle_drained"):
                raise ValueError(f"{where}: unexpected event {event}")
            native._check_counts(row, ("completed_ticket",), where)
            if retired_ticket > row["completed_ticket"]:
                raise ValueError(f"{where}: resources retired ahead of the completion timeline")
            if event == "submitted":
                # SurfaceCacheOptionalAtlases retains the whole generation with each
                # submit. This proves lifetime, not that every atlas was sampled.
                active = {key: identity[2] for key, (identity, _) in live.items() if identity[0] == "sc"}
                if sc_uses.keys() != active.keys():
                    raise ValueError(f"{where}: SC last-use records do not cover the live handles")
                if active:
                    generation = next(iter(active.values()))
                    slots = {slot for _, _, slot in sc_uses.values()}
                    if (len(active) != 6 or len(set(active.values())) != 1 or len(slots) != 1 or
                            any((f, t) != (row["frame"], ticket) for f, t, _ in sc_uses.values())):
                        raise ValueError(f"{where}: SC last-use records do not match the submitted generation")
                sc_uses.clear()
                if active and sc_reopens is not None:
                    # Require a full older generation whose last-use has not yet
                    # completed. A pending frame alone might have used no SC at all.
                    pending = Counter((identity[2], last) for identity, last in retiring.values()
                                      if identity[0] == "sc" and row["completed_ticket"] < last < ticket)
                    previous = sorted(last for (gen, last), n in pending.items()
                                      if n == 6 and gen != generation)
                    if previous:
                        sc_reopens[ticket] = previous
            elif sc_uses:
                raise ValueError(f"{where}: SC last-use records without a submission")
            for owner in native.OWNERS:
                stats = row.get(owner)
                if not isinstance(stats, dict):
                    raise ValueError(f"{where}: missing {owner} stats")
                native._check_counts(stats, native.COUNTERS, where)
                for state, objects in (("live", live), ("retiring", retiring)):
                    sizes = [identity[1] for identity, _ in objects.values() if identity[0] == owner]
                    if (len(sizes), sum(sizes)) != (stats[state + "_handles"], stats[state + "_bytes"]):
                        raise ValueError(f"{where}: {owner} {state} totals disagree with resource events")
                if stats["create_failures"] or stats["peak_in_flight_bytes"] < stats["live_bytes"] + stats["retiring_bytes"]:
                    raise ValueError(f"{where}: {owner} allocation failure or inconsistent peak")
            yield row
    if live or retiring or sc_uses:
        raise ValueError("live or retiring resources or unpaired submissions left after shutdown")
    if any(n != 6 for n in sc_created.values()):
        raise ValueError("incomplete SC atlas generation")


def check_policy(row: dict, backend: str, sc: bool, nanite: bool, step: int | None = None,
                 *, indirect: bool = False) -> None:
    low = step == 6
    effective = sc and backend in ("vulkan", "d3d12") and not low
    expected = dict(sc_requested=sc, nanite_requested=nanite, sc_effective=effective, nanite_effective=nanite)
    for key, value in expected.items():
        if row.get(key) is not value:
            raise ValueError(f"ticket {row['ticket']}: expected {key}={value}")
    atlas = not low and (not effective or step in (0, 2) or indirect)
    for owner, count, size in (("sc", 6 if atlas else 0, SC_BYTES if atlas else 0),
                               ("nanite", 0 if nanite else 1, 0 if nanite else POOL_BYTES)):
        stats = row[owner]
        if (stats["live_handles"], stats["live_bytes"]) != (count, size):
            raise ValueError(f"ticket {row['ticket']}: expected {count} live {owner} handles ({size} bytes)")
    native._check_counts(row, native.PAGE_COUNTERS, "empty Nanite workload")
    if any(row[key] for key in native.PAGE_COUNTERS[:-1]):
        raise ValueError("unexpected page workload in empty-pool run")


def cycle_case(step: int | None) -> str:
    return "A" if step == 4 else ROLLBACK.get(step, "both")


def rollback_summary(switches: list[dict]) -> dict:
    """Count only the four adjacent, single-policy changes after restoration."""
    counts = {case: 0 for case in ROLLBACK.values()}
    for step, case in ROLLBACK.items():
        for row in switches[step::STEPS]:
            if (row["sc_requested"], row["nanite_requested"]) != native.CASES[case]:
                raise ValueError(f"missing independent {case} rollback")
            counts[case] += 1
    return {"steps_per_cycle": STEPS, "requested": counts, "pool_generations": switches[-1]["pool_generation"]}


def check_pool_events(resources: list[dict], cycles: int) -> None:
    # Ledger transitions occur before the next frame is submitted. These empty
    # pools have no last-use ticket. The policy change drains the previous frame
    # before retirement. Switching only SC at step 11 must preserve the same pool.
    actual = [(r["kind"], r["frame"], r["ticket"], r["generation"], r["bytes"])
              for r in resources if r["owner"] == "nanite"]
    expected = []
    for cycle in range(cycles):
        base = WARMUP + cycle * STEPS
        for generation, (create, release) in enumerate(((4, 5), (10, 12)), 2 * cycle + 1):
            expected.extend(((0, base + create, 0, generation, POOL_BYTES),
                             (4, base + release, 0, generation, POOL_BYTES),
                             (5, base + release, base + release, generation, POOL_BYTES)))
    if actual != expected:
        raise ValueError("unexpected Nanite pool creation, generation or retirement evidence")


def read_stress_trace(path: Path, backend: str, cycles: int) -> dict:
    resources, reopens = [], {}
    rows = list(checked_snapshots(path, resources, sc_reopens=reopens))
    if not rows or rows[0]["event"] != "initialized" or rows[-1]["event"] != "drained":
        raise ValueError("missing initialization or final drain")
    submitted = completed = generation = 0
    rounds, samples = [], []
    initial_scale = rows[0].get("render_scale")
    if type(initial_scale) not in (int, float) or not (0 < initial_scale <= 4):
        raise ValueError("missing initial render scale")
    for index, row in enumerate(rows):
        event = row["event"]
        if event == "initialized":
            if index or row["frame"] or row.get("pool_generation") != 0:
                raise ValueError("unexpected initialization")
            check_policy(row, backend, True, True)
        elif event == "submitted":
            cycle, step = (0, None) if submitted < WARMUP else (1 + (submitted - WARMUP) // STEPS,
                                                                (submitted - WARMUP) % STEPS)
            submitted += 1
            native._check_counts(row, ("cycle", "step", "debug_view"), f"submission {submitted}")
            if (row["frame"] != submitted or row["cycle"] != cycle or row["step"] != (step or 0)
                    or cycle > cycles or (cycle and cycle != len(rounds) + 1)):
                raise ValueError(f"missing or misordered cycle, step or frame at submission {submitted}")
            check_policy(row, backend, *native.CASES[cycle_case(step)], step)
            scale = row.get("render_scale")
            if (type(scale) not in (int, float) or
                    not math.isclose(scale, initial_scale * (0.75 if step == 6 else 1), rel_tol=1e-5)):
                raise ValueError(f"unexpected render scale at submission {submitted}")
            if row["debug_view"] != (SC_INDIRECT if step in (0, 2) else 0):
                raise ValueError(f"unexpected debug view at submission {submitted}")
            if step in (4, 10):
                generation += 1
            if row["pool_generation"] != generation:
                raise ValueError(f"unexpected pool generation at submission {submitted}")
            if step in (4, 5, 10, 12) and row["completed_ticket"] != submitted - 1:
                raise ValueError(f"Nanite switch before completion at submission {submitted}")
            if cycle:
                samples.append(row)
        elif event == "completed":
            if not completed < row["completed_ticket"] <= submitted:
                raise ValueError("completion did not advance or exceeded submitted work")
            completed = row["completed_ticket"]
        elif event == "cycle_drained":
            cycle = len(rounds) + 1
            native._check_counts(row, ("cycle", "step"), "cycle drain")
            if (row["cycle"] != cycle or row["step"] != STEPS - 1 or len(samples) != STEPS or
                    row["frame"] != submitted or completed != submitted or row.get("pool_generation") != generation):
                raise ValueError(f"missing or incomplete cycle {cycle} drain")
            check_policy(row, backend, True, True)
            for owner in native.OWNERS:
                if row[owner]["retiring_handles"] or row[owner]["retiring_bytes"]:
                    raise ValueError(f"cycle {cycle}: {owner} still retiring")
            rounds.append({
                "cycle": cycle, "completed_ticket": completed, "pool_generation": generation,
                "drained": {owner: row[owner] for owner in native.OWNERS},
                "observed_max": {owner: {field: max(s[owner][field] for s in samples)
                                         for field in native.COUNTERS} for owner in native.OWNERS},
                "switches_with_pending_work": [s["step"] for s in samples
                                               if (s["step"] < 8 or s["step"] in ROLLBACK)
                                               and s["ticket"] - 1 > s["completed_ticket"]],
            })
            samples = []
        elif (index != len(rows) - 1 or row["frame"] != submitted or
              any(row[o][k] for o in native.OWNERS for k in native.COUNTERS[:4])):
            raise ValueError("unexpected final drain or residual resources")
        if row["ticket"] != submitted or row["completed_ticket"] != completed:
            raise ValueError(f"inconsistent submission or completion ticket at {event}")
    if not 1 <= cycles <= 20 or len(rounds) != cycles or completed != submitted or submitted != WARMUP + cycles * STEPS:
        raise ValueError("incomplete stress sequence")
    check_pool_events(resources, cycles)
    switches = [r for r in rows if r["event"] == "submitted" and r["cycle"]]
    witnesses = [dict(cycle=r["cycle"], step=r["step"], ticket=r["ticket"], completed=r["completed_ticket"],
                      retiring_last_use=reopens[r["ticket"]]) for r in switches if r["ticket"] in reopens]
    if backend == "vulkan" and cycles == 20 and not witnesses:
        raise ValueError("insufficient SC in-flight reopen coverage: 0/20 cycles")
    overlap = dict(status="fallback" if backend == "metal" else "observed" if witnesses else "insufficient",
                   cycles_observed=len({w["cycle"] for w in witnesses}), witnesses=witnesses)
    return {"cycles": rounds, "last_ticket": submitted, "completed_ticket": completed,
            "sc_overlap": overlap, "rollback": rollback_summary(switches),
            "sc_fallback": backend == "metal", "page_payload_readback": "unmeasured"}


def check_recovery_resources(events: list[dict], generations: list[dict]) -> None:
    """Require six fresh handles per generation, retained for every submitted draw."""
    by_handle = {}
    for event in events:
        if event["owner"] != "sc" or event["bytes"] != SC_BYTES // 6 or not event["rhi_backing"]:
            raise ValueError("unexpected resource in indirect recovery")
        by_handle.setdefault(event["id"], []).append(event)
    for handle, history in by_handle.items():
        generation = history[0]["generation"]
        if generation > len(generations):
            raise ValueError("unexpected SC generation")
        group = generations[generation - 1]
        first, last = group["first_ticket"], group["last_ticket"]
        expected = [(0, 0)] + [(3, ticket) for ticket in range(first, last + 1)] + [(4, last)]
        # checked_snapshots already required the matching RetireCompleted to
        # follow LogicalRelease and not run ahead of the completed timeline.
        if ([(e["kind"], e["ticket"]) for e in history[:-1]] != expected or history[-1]["kind"] != 5
                or history[0]["frame"] != first - 1 or history[-2]["frame"] != last):
            raise ValueError(f"SC handle {handle}: incomplete generation or last-use history")
        group["handles"].append(handle)
    if any(len(group["handles"]) != 6 for group in generations):
        raise ValueError("expected six fresh SC atlas handles per generation")


def read_recovery_trace(path: Path) -> dict:
    resources, generations = [], []
    rows = list(checked_snapshots(path, resources))
    if not rows or rows[0]["event"] != "initialized" or rows[-1]["event"] != "drained":
        raise ValueError("missing recovery initialization or final drain")
    submitted = completed = gi_frame = 0
    counts = dict.fromkeys(DISPATCH_COUNTS, 0)
    initial_scale = rows[0].get("render_scale")
    if type(initial_scale) not in (int, float) or not (0 < initial_scale <= 4):
        raise ValueError("missing initial render scale")
    for index, row in enumerate(rows):
        event = row["event"]
        if event == "initialized":
            if index or row["frame"]:
                raise ValueError("unexpected recovery initialization")
            check_policy(row, "vulkan", True, True)
        elif event == "submitted":
            generation, step = (0, 0) if submitted < RECOVERY_WARMUP else (
                1 + (submitted - RECOVERY_WARMUP) // (RECOVERY_ON + 1),
                (submitted - RECOVERY_WARMUP) % (RECOVERY_ON + 1))
            submitted += 1
            where = f"recovery ticket {submitted}"
            active = generation > 0 and step < RECOVERY_ON
            native._check_counts(row, ("cycle", "step", "debug_view", "gi_frame", "gi_warmup"), where)
            if (row["frame"] != submitted or row["cycle"] != generation or row["step"] != step or
                    row["debug_view"] != (SC_INDIRECT if active else 0) or row.get("render_scale") != initial_scale):
                raise ValueError(f"{where}: unexpected generation, step, view or scale")
            check_policy(row, "vulkan", True, True, indirect=active)
            if (row["pool_generation"] or row["gi_warmup"] != 90 or row["gi_frame"] > submitted - 1 or
                    ((gi_frame or row["gi_frame"]) and row["gi_frame"] != gi_frame + 1) or
                    (generation and row["gi_frame"] < row["gi_warmup"])):
                raise ValueError(f"{where}: changed pool, GI clock or production warmup")
            gi_frame = row["gi_frame"]
            current = row.get("indirect_dispatches")
            if not isinstance(current, dict):
                raise ValueError(f"{where}: missing indirect dispatch counts")
            native._check_counts(current, DISPATCH_COUNTS, where)
            delta = {key: current[key] - counts[key] for key in DISPATCH_COUNTS}
            # The lighting query reads N-2. The first resolve then starts a new
            # N-1 history with zero temporal weight, followed by warm resolves.
            dispatch = int(active and step >= 2)
            expected = (dispatch, dispatch, dispatch, int(active and step == 2), int(active and step > 2))
            if tuple(delta.values()) != expected:
                raise ValueError(f"{where}: unexpected indirect dispatch increment {delta}, expected {expected}")
            counts = current
            if active and not step:
                generations.append({"generation": generation, "first_ticket": submitted, "first_gi_frame": gi_frame,
                                    "last_ticket": submitted + RECOVERY_ON - 1, "handles": [],
                                    "retiring_at_open": row["sc"]["retiring_handles"],
                                    "dispatches": dict.fromkeys(DISPATCH_COUNTS, 0)})
            if active:
                for key in DISPATCH_COUNTS:
                    generations[-1]["dispatches"][key] += delta[key]
        elif event == "completed":
            if not completed < row["completed_ticket"] <= submitted:
                raise ValueError("recovery completion did not advance or exceeded submitted work")
            completed = row["completed_ticket"]
        elif (event != "drained" or index != len(rows) - 1 or row["frame"] != submitted or
              any(row[o][k] for o in native.OWNERS for k in native.COUNTERS[:4])):
            raise ValueError("unexpected recovery event, drain or residual resources")
        if row["ticket"] != submitted or row["completed_ticket"] != completed:
            raise ValueError(f"inconsistent recovery submission or completion ticket at {event}")
    if submitted != RECOVERY_FRAMES or completed != submitted or len(generations) != RECOVERY_GENERATIONS:
        raise ValueError("incomplete indirect recovery")
    check_recovery_resources(resources, generations)
    return {"generations": generations, "last_ticket": submitted, "completed_ticket": completed,
            "sc_fallback": False, "gi_warmup": 90, "dispatches": counts,
            "evidence": "nonzero dispatch commands recorded and submitted, graphics fences completed",
            "indirect_payload_readback": "unmeasured"}


def read_ppm(path: Path, extent: str) -> bytes:
    width, height = map(int, extent.split("x"))
    header = f"P6\n{width} {height}\n255\n".encode("ascii")
    with path.open("rb") as source:
        if source.read(len(header)) != header:
            raise ValueError(f"{path}: unexpected P6 header or image extent")
        pixels = source.read(width * height * 3 + 1)
    if len(pixels) != width * height * 3 or pixels == pixels[:3] * (width * height):
        raise ValueError(f"{path}: incomplete, oversized or uniform image")
    return pixels


def rgb_error(reference: bytes, candidate: bytes) -> dict:
    if not reference or len(reference) != len(candidate) or len(reference) % 3:
        raise ValueError("incompatible RGB8 payloads")
    different = peak = absolute = squared = 0
    if reference != candidate:
        for offset in range(0, len(reference), 3):
            a, b = reference[offset:offset + 3], candidate[offset:offset + 3]
            if a == b:
                continue
            different += 1
            for x, y in zip(a, b):
                delta = abs(x - y)
                peak = max(peak, delta)
                absolute += delta
                squared += delta * delta
    return {"different_pixels": different, "max_abs": peak, "mae": absolute / len(reference),
            "rmse": math.sqrt(squared / len(reference))}


def check_resolve_variant(log: str, ema: bool) -> None:
    prefix = "[P1.SCRecovery] shader="
    marker = prefix + "SurfaceCacheIndirectResolve_p1 binding=17 offset=64 bytes=16384"
    # The host can create a fresh pass when it publishes the scene. Each
    # successful initialization must select the requested resolve variant.
    init = "[SurfaceCache] Initialized (atlas: 2048x2048, page: 32, max_cards: 4096)"
    records = [line.strip() for line in log.splitlines()
               if prefix in line or "[SurfaceCache] Initialized (atlas:" in line]
    if not records or records != ([marker, init] if ema else [init]) * records.count(init):
        raise ValueError("wrong tile EMA shader variant or readback configuration")


def stable_order_settings(backend: str) -> dict:
    settings = {"PRIMAL_P1_STABLE_COMPACTION": "1"}
    if backend == "vulkan":
        settings.update(PRIMAL_DDGI_HISTORY_CPU_AUDIT="1", DDGI_VARIANCE_FENCE_AUDIT="1",
                        PRIMAL_DDGI_VARIANCE_FENCED="source-frame",
                        PRIMAL_DDGI_VARIANCE_FENCE_STRICT_EXPERIMENT="1")
    elif backend != "metal":
        raise ValueError("unsupported stable order backend")
    return settings


def stable_order_profile(backend: str) -> dict:
    scripts = (Path(__file__), Path(native.__file__))
    return dict(mode="stable_order_v1", environment=stable_order_settings(backend),
                script_sha256={path.name: native.digest(path) for path in scripts})


def stable_order_evidence(output: str, backend: str) -> dict:
    """Check the selected entry and independently join source tickets to native frame slots."""
    lines = output.splitlines()
    entries = [line for line in lines if "[P1Compaction]" in line]
    if entries != ["[P1Compaction] entry=stage6_compact_stable group=64 capacity=100000"]:
        raise ValueError("missing or unexpected stable compaction entry")
    result = dict(entry=entries[0], ddgi_history="unmeasured")
    if backend == "metal":
        return result
    if backend != "vulkan":
        raise ValueError("unsupported stable order backend")
    validation_evidence(output)

    def unique_fields(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("duplicate DDGI audit field")
        return fields

    frames = IMAGE_WARMUP + 1
    rows = [json.loads(line.removeprefix("[CPU_STALL_AUDIT] "), object_pairs_hook=unique_fields)
            for line in lines if line.startswith("[CPU_STALL_AUDIT]")]
    certs = [line for line in lines if "[DDGIVarianceFenceExperiment]" in line]
    if (len(rows) != frames or len(certs) != frames - 5 or
            "falling back to the legacy" in output or "status=source-miss" in output):
        raise ValueError("incomplete strict DDGI audit or legacy fallback")
    generation = None
    history = hashlib.sha256()
    for i, row in enumerate(rows):
        where = f"DDGI frame {i}"
        if not isinstance(row, dict):
            raise ValueError(f"{where}: malformed frame")
        checks = ("slot_completed", "begin_ok", "submit_called", "submit_ok", "frame_complete")
        native._check_counts(row, checks + ("frame", "slot", "slot_serial", "source_digest", "scene_epoch"), where)
        if (row["frame"] != i or row["slot"] != i % 3 or row["slot_serial"] != i // 3 + 1 or
                not all(row[k] == 1 for k in checks) or row.get("overflow") is not False or
                not row["source_digest"] or not row["scene_epoch"] or
                row.get("hash_schema") != "fnv1a64-le-u32-v1"):
            raise ValueError(f"{where}: wrong frame, slot, completion or scene")
        volumes = row.get("history")
        if (not isinstance(volumes, list) or len(volumes) != 1 or
                not isinstance(volumes[0], dict) or volumes[0].get("volume") != "Near"):
            raise ValueError(f"{where}: expected one Near history")
        near = volumes[0]
        native._check_counts(near, ("volume_frame", "gi_frame", "slot", "mode", "probe_count", "rays_per_probe",
                                    "updates", "budget", "list_ok", "seed_valid", "volume_uploaded", "scores_valid",
                                    "ready", "variance_fenced", "variance_accepted", "variance_confirmed",
                                    "variance_skip", "map_ok", "ring_slot", "ring_recorded", "ring_recorded_native",
                                    "variance_source_frame", "variance_source_native", "variance_source_ticket",
                                    "variance_completed_serial", "max_hash", "score_hash", "list_hash", "age_hash",
                                    "seed_hash"), where)
        if (near["volume_frame"] != i or near["gi_frame"] != i or near["slot"] != row["slot"] or
                not all(near[k] == 1 for k in ("list_ok", "seed_valid", "volume_uploaded", "variance_fenced")) or
                (near["mode"], near["probe_count"], near["rays_per_probe"]) != (7, 882, 128) or
                near["ready"] != int(i >= 5) or near["scores_valid"] != int(i >= 2) or
                near["updates"] != (0 if i < 2 else 220) or (i >= 2 and near["budget"] != 220)):
            raise ValueError(f"{where}: unexpected Near workload")
        history.update(json.dumps([row["scene_epoch"], row["source_digest"], near],
                                  sort_keys=True, separators=(",", ":"), allow_nan=False).encode())
        if i < 5:
            if (near["variance_accepted"] or near["variance_confirmed"] or near["map_ok"] or
                    near["variance_skip"] != (5 if i < 2 else 6)):
                raise ValueError(f"{where}: unexpected history during warmup")
            continue
        source = rows[i - 2]
        if (near["variance_accepted"] != 1 or near["variance_confirmed"] != 1 or near["map_ok"] != 1 or
                near.get("copy_completion") != "certified" or near["variance_skip"] != 0 or
                any(near[k] != i - 2 for k in ("variance_source_frame", "variance_source_native",
                                               "ring_recorded", "ring_recorded_native")) or
                near["variance_source_ticket"] != i - 1 or near["variance_completed_serial"] != source["slot_serial"] or
                near["ring_slot"] != source["slot"] or source["scene_epoch"] != row["scene_epoch"] or
                source["source_digest"] != row["source_digest"]):
            raise ValueError(f"{where}: invalid N-2 history")
        certificate = certs[i - 5]
        if generation is None:
            match = re.search(r" generation=([1-9]\d*) ", certificate)
            if not match:
                raise ValueError(f"{where}: missing source generation")
            generation = int(match[1])
        expected = (f"[DDGIVarianceFenceExperiment] volume='' frame={i} status=source-certified miss_streak=0 "
                    f"source_frame={i - 2} source_ticket={i - 1} source_native={i - 2} source_slot={source['slot']} "
                    f"completion_serial={source['slot_serial']} scene_epoch={source['scene_epoch']} "
                    f"source_digest={source['source_digest']} generation={generation} ring_ready=true source_mismatch=false")
        if certificate != expected:
            raise ValueError(f"{where}: source certificate mismatch")
    result["ddgi_history"] = dict(frames=frames, certificates=len(certs), generation=generation,
                                  near_sha256=history.hexdigest())
    return result


def settings_for(args: argparse.Namespace, name: str, folder: Path) -> dict:
    sc, nanite = native.CASES[name]
    settings = dict(native.V5_VULKAN if args.backend == "vulkan" else native.V5_METAL)
    settings.update(PRIMAL_P1_TRACE=str(folder / "p1.jsonl"), PRIMAL_P1_SC=str(int(sc)),
                    PRIMAL_P1_NANITE=str(int(nanite)), PRIMAL_TEST_MODEL="Sponza.model",
                    PRIMAL_TEST_ASSET_DIR=str(args.asset_dir), PRIMAL_SHADER_ROOT=str(args.shader_root),
                    PRIMAL_TEST_LIGHT_FILE=str(native.V5_SUN), PRIMAL_SDF_CACHE_PATH=str(args.out / "v5-sdf.cache"),
                    SPONZA_MAX_FRAMES=str(args.frames), SPGI_CAM_LOCK="1", PRIMAL_FIXED_DT="0.016")
    if args.backend == "vulkan":
        settings["RHI_TEST_PLATFORM"] = "vulkan"
    if getattr(args, "stable_order", False):
        if not args.images:
            raise ValueError("stable order requires an image capture")
        settings.update(stable_order_settings(args.backend))
    if args.images:
        settings.pop("SPONZA_TIMING_ONLY", None)
        # Vulkan checks frameCount_ before increment, Metal checks it after increment.
        settings.update(SPONZA_CAPTURE=str(folder / "frame.ppm"),
                        SPONZA_CAPTURE_FRAME=str(args.frames - int(args.backend == "vulkan")))
    elif args.indirect_recovery:
        settings["PRIMAL_P1_INDIRECT_RECOVERY"] = "1"
        if getattr(args, "indirect_readback", False):
            p1_sc_readback.configure(settings, folder, RECOVERY_WARMUP, RECOVERY_ON, RECOVERY_GENERATIONS,
                                     ema=getattr(args, "tile_ema", False))
    else:
        settings["PRIMAL_P1_CYCLES"] = str(args.cycles)
        if getattr(args, "switch_timestamps", False):
            settings.update(PRIMAL_P1_SWITCH_TIMESTAMPS="1", PRIMAL_VK_BOUNCE_TIMESTAMPS="1")
    return settings


def collect(args: argparse.Namespace, name: str, sample: str) -> dict:
    folder = args.out / sample
    folder.mkdir()
    trace, log, image = folder / "p1.jsonl", folder / "render.log", folder / "frame.ppm"
    settings = settings_for(args, name, folder)
    env = {key: val for key, val in os.environ.items()
           if not key.startswith(("LUMEN_COMPARE_", "PRIMAL_", "DDGI_", "SPGI_", "SPONZA_", "GI_", "SC_",
                                  "RHI_TEST_", "FROXEL", "SSR", "MODULAR_CAPTURE_", "SDF_", "OFFLINE_SDF_"))}
    run = {"case": name, "sample": sample, "command": [str(args.binary)], "cwd": str(args.shader_root), "environment": settings,
           "log": str(log), "trace": str(trace), "returncode": None, "status": "failed"}
    try:
        with log.open("w", encoding="utf-8") as stream:
            process = subprocess.run(run["command"], env=env | settings, cwd=args.shader_root,
                                     stdout=stream, stderr=subprocess.STDOUT, timeout=args.timeout)
        run["returncode"] = process.returncode
        if process.returncode:
            raise ValueError(f"host exited with code {process.returncode}")
        output = log.read_text(encoding="utf-8", errors="replace")
        failure = FAILURE.search(output)
        if failure:
            raise ValueError(f"render log contains {failure[0]}")
        scene = run["scene"] = native.scene_observation(output, args.backend)
        if not scene["adapter"]:
            raise ValueError("missing adapter identity")
        scene["v5"] = native.v5_observation(output, args.backend, settings)
        if args.images:
            if getattr(args, "stable_order", False):
                run["order_evidence"] = stable_order_evidence(output, args.backend)
            run.update(native.read_trace(trace, name, args.frames))
            for row in checked_snapshots(trace):
                if row["event"] == "cycle_drained":
                    raise ValueError("unexpected switching during image capture")
                if row["event"] == "submitted":
                    check_policy(row, args.backend, *native.CASES[name])
                    if row.get("cycle") != 0 or row.get("debug_view") != 0:
                        raise ValueError("unexpected debug view or cycle during image capture")
            extent = scene["v5"]["render_extent"]
            capture_frame = settings["SPONZA_CAPTURE_FRAME"]
            marker = (f"[DEBUG] Frame {capture_frame} captured to {image} ({extent})"
                      if args.backend == "vulkan" else f"saved {image}")
            if marker not in output:
                raise ValueError("missing host readback confirmation")
            read_ppm(image, extent)
            run["image"] = {"path": str(image), "extent": extent, "sha256": native.digest(image),
                            "submitted_frame": args.frames, "format": "P6 RGB8"}
        elif args.indirect_recovery:
            run.update(read_recovery_trace(trace))
            if getattr(args, "indirect_readback", False):
                check_resolve_variant(output, getattr(args, "tile_ema", False))
                receipt = folder / "indirect-roi.json"
                evidence = p1_sc_readback.check(folder, run["generations"], ema=getattr(args, "tile_ema", False))
                native.write_json(receipt, evidence)
                run["indirect_payload_readback"] = {"scope": evidence["scope"], "receipt": str(receipt),
                                                    "sha256": native.digest(receipt)}
        else:
            run.update(read_stress_trace(trace, args.backend, args.cycles))
        if run["sc_fallback"]:
            if "[P1] sc_on_demand requested=1 effective=0 atlas_ledger_live=6 " not in output:
                raise ValueError("missing explicit SC fallback evidence")
            run["status"] = "fallback_observed"
        else:
            run["status"] = "observed"
    except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
        run["reason"] = str(exc)
    for file in (log, trace):
        if file.is_file():
            run[file.name + "_sha256"] = native.digest(file)
    native.write_json(folder / "run.json", run)
    return run


def samples(args: argparse.Namespace):
    if not args.images:
        yield "both", "both"
        return
    for i in range(1, args.image_repeats + 1):
        yield "A", "A" if i == 1 else f"A-{i}"
    for case in native.CASES:
        if case != "A":
            yield case, case


def compare_images(runs: dict, *, visual_gate_mode: str = "exact") -> tuple[dict, dict]:
    baseline = runs["A"]
    extent = baseline["image"]["extent"]
    width, height = visual_gate.parse_extent(extent)
    reference = read_ppm(Path(baseline["image"]["path"]), extent)
    controls, candidates = {}, {}
    for name, run in runs.items():
        if run["scene"] != baseline["scene"]:
            raise ValueError(f"scene or adapter mismatch between A and {name}")
        if run.get("order_evidence") != baseline.get("order_evidence"):
            raise ValueError(f"stable compaction or DDGI history changed between A and {name}")
        if name != "A":
            errors = controls if run["case"] == "A" else candidates
            image = read_ppm(Path(run["image"]["path"]), extent)
            if visual_gate_mode == "perceptual":
                errors[name] = visual_gate.perceptual_metrics(reference, image, width, height)
            else:
                errors[name] = rgb_error(reference, image)
    return controls, candidates


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--backend", choices=("metal", "vulkan"), required=True)
    parser.add_argument("--asset-dir", type=Path, default=os.environ.get("PRIMAL_TEST_ASSET_DIR", native.ROOT / "EngineTest/assets"))
    parser.add_argument("--shader-root", type=Path, default=os.environ.get("PRIMAL_SHADER_ROOT", native.ROOT))
    parser.add_argument("--out", type=Path, required=True, help="New or empty evidence directory")
    parser.add_argument("--timeout", type=int, default=600, help="Per-host timeout in seconds")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--cycles", type=int, default=20, help="1–20 same-process round trips (default 20)")
    mode.add_argument("--images", action="store_true", help="Read back each policy after 120 warmup frames")
    mode.add_argument("--indirect-recovery", action="store_true",
                      help="Vulkan V5, reopen SC indirect lighting twice after 120 warmup frames")
    mode.add_argument("--indirect-readback", action="store_true",
                      help="Run the Vulkan indirect recovery profile with bounded SC atlas readback")
    parser.add_argument("--tile-ema", action="store_true",
                        help="Use the instrumented Vulkan resolve for --indirect-readback only")
    parser.add_argument("--stable-order", action="store_true",
                        help="Supplemental images with stable compaction and Vulkan N-2 source certification")
    parser.add_argument("--image-repeats", type=int, metavar="N",
                        help="Run N independent A processes with --images (default 1), then one per candidate")
    parser.add_argument("--visual-gate", choices=("exact", "perceptual"), default="exact",
                        help="Image acceptance gate for --images: 'exact' (legacy/diagnostic) or 'perceptual' (layered SSIM/tile/blob)")
    parser.add_argument("--switch-timestamps", action="store_true",
                        help="Vulkan only: audit GPU timestamps throughout all 20 functional switch cycles")
    args = parser.parse_args(argv)
    if args.stable_order and not args.images:
        parser.error("--stable-order requires --images")
    if args.visual_gate != "exact" and not args.images:
        parser.error("--visual-gate requires --images")
    if args.stable_order and args.visual_gate == "perceptual":
        parser.error("--stable-order is deterministic diagnostic mode and requires --visual-gate exact")
    if args.tile_ema and not args.indirect_readback:
        parser.error("--tile-ema requires --indirect-readback")
    if args.switch_timestamps and (args.backend != "vulkan" or args.cycles != 20 or args.images or
                                   args.indirect_recovery or args.indirect_readback):
        parser.error("--switch-timestamps requires Vulkan and the 20-cycle switch script")
    args.indirect_recovery = args.indirect_recovery or args.indirect_readback
    if args.indirect_recovery and args.backend != "vulkan":
        parser.error("--indirect-recovery needs Vulkan on-demand atlases, Metal retains legacy atlases")
    if args.image_repeats is not None and (not args.images or args.image_repeats < 1):
        parser.error("--image-repeats requires --images and a positive count")
    if args.images and args.image_repeats is None:
        args.image_repeats = 1
    if not 1 <= args.cycles <= 20 or args.timeout <= 0:
        parser.error("--cycles must be 1–20 and --timeout must be positive")
    if args.indirect_recovery:
        args.frames, warmup, scope = RECOVERY_FRAMES, RECOVERY_WARMUP, "native_sponza_indirect_recovery"
        rerun = ["--indirect-readback" if args.indirect_readback else "--indirect-recovery"]
        if args.indirect_readback:
            scope = "native_sponza_indirect_recovery_roi"
            if args.tile_ema:
                scope += "_ema"
                rerun.append("--tile-ema")
    elif args.images:
        args.frames, warmup, scope = IMAGE_WARMUP + 1, IMAGE_WARMUP, "native_sponza_rgb8"
        rerun = ["--images", "--image-repeats", str(args.image_repeats)]
        if args.visual_gate == "perceptual":
            scope = "native_sponza_rgb8_perceptual_v1"
            rerun += ["--visual-gate", "perceptual"]
        if args.stable_order:
            scope = "native_sponza_rgb8_stable_order_v1"
            rerun.append("--stable-order")
    else:
        args.frames, warmup, scope = WARMUP + STEPS * args.cycles, WARMUP, "native_sponza_switch_stress"
        rerun = ["--cycles", str(args.cycles)]
        if args.switch_timestamps:
            rerun.append("--switch-timestamps")
    for key in ("out", "binary", "asset_dir", "shader_root"):
        setattr(args, key, getattr(args, key).resolve())
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        parser.error("--out must be new or empty")
    args.out.mkdir(parents=True, exist_ok=True)
    report = {
        "phase": "P1", "profile": f"v5_static_{args.backend}", "backend": args.backend,
        "scope": scope, "frames": args.frames, "warmup": warmup,
        "cycles": None if args.images or args.indirect_recovery else args.cycles, "image_repeats": args.image_repeats,
        "p1_signed_off": False, "performance": "unmeasured",
        "quality": "final_rgb8_only" if args.images else "unmeasured", "physical_release": "unmeasured",
        "rerun_command": shlex.join([sys.executable, str(Path(__file__).resolve()), "--binary", str(args.binary),
            "--backend", args.backend, "--asset-dir", str(args.asset_dir), "--shader-root", str(args.shader_root),
            "--timeout", str(args.timeout), "--out", str(args.out) + "-rerun"] + rerun),
        "runs": {}, "status": "failed",
    }
    cache = args.out / "v5-sdf.cache"
    try:
        if args.stable_order:
            report["order_profile"] = stable_order_profile(args.backend)
        report["sha"] = native.git("rev-parse", "HEAD")
        report["worktree_dirty"] = bool(native.git("status", "--porcelain", "--untracked-files=normal"))
        report["binary_sha256"] = native.digest(args.binary)
        report["model_sha256"] = native.digest(args.asset_dir / "Sponza.model")
        native.prepare_v5_assets(args.asset_dir, cache, report)
        shaders = native.shader_inputs(args.shader_root, args.backend)
        if not shaders:
            raise ValueError("no shader inputs found at the selected shader root")
        shader_file = args.out / "shader-inputs.json"
        native.write_json(shader_file, shaders)
        report["shader_inputs_sha256"] = native.digest(shader_file)
        for name, sample in samples(args):
            run = report["runs"][sample] = collect(args, name, sample)
            print(f"{sample} {run['status']} {run.get('reason', '')}".rstrip(), flush=True)
            native.write_json(args.out / "report.json", report)
            if native.digest(cache) != report["sdf_sha256"]:
                raise ValueError("host modified the V5 SDF cache")
            if args.stable_order and report["order_profile"] != stable_order_profile(args.backend):
                raise ValueError("stable order profile changed during capture")
        states = {run["status"] for run in report["runs"].values()}
        if states <= {"observed", "fallback_observed"}:
            if args.images:
                controls, candidates = compare_images(report["runs"], visual_gate_mode=args.visual_gate)
                report["A_vs_A_rgb8"] = controls
                report["candidate_vs_A_rgb8"] = candidates
                if args.visual_gate == "perceptual":
                    if controls:
                        cal = visual_gate.calibrate_gate(controls)
                        thresholds, aa_sane, aa_violations = cal["thresholds"], cal["aa_sane"], cal["aa_violations"]
                    else:
                        zero_ref = {
                            "ssim": 1.0, "worst_tile_ssim": 1.0, "p99_abs": 0, "rmse": 0.0,
                            "outlier_ratio": 0.0, "max_outlier_blob": 0, "max_abs": 0, "different_pixels": 0,
                        }
                        cal = visual_gate.calibrate_gate({"self": zero_ref})
                        thresholds, aa_sane, aa_violations = cal["thresholds"], True, []
                    control_verdicts = {k: visual_gate.evaluate_gate(v, thresholds) for k, v in controls.items()}
                    candidate_verdicts = {k: visual_gate.evaluate_gate(v, thresholds) for k, v in candidates.items()}
                    report["visual_gate"] = {
                        "mode": "perceptual",
                        "thresholds": thresholds,
                        "aa_sane": aa_sane,
                        "aa_violations": aa_violations,
                        "controls": control_verdicts,
                        "candidates": candidate_verdicts,
                    }
                    if not aa_sane:
                        report["status"] = "differences_observed"
                        raise ValueError("A/A controls failed perceptual sanity bounds: " + "; ".join(aa_violations))
                    failed_controls = [f"{k}: {', '.join(v['failures'])}" for k, v in control_verdicts.items() if not v["passed"]]
                    failed_candidates = [f"{k}: {', '.join(v['failures'])}" for k, v in candidate_verdicts.items() if not v["passed"]]
                    if failed_controls or failed_candidates:
                        report["status"] = "differences_observed"
                        raise ValueError("final RGB8 failed perceptual gate: " + "; ".join(failed_controls + failed_candidates))
                else:
                    # Repeated A captures measure variation. They never relax the exact check.
                    if any(error["different_pixels"] for group in (controls, candidates) for error in group.values()):
                        report["status"] = "differences_observed"
                        raise ValueError("final RGB8 differs from A, no numerical tolerance assumed")
            report["status"] = "fallback_observed" if "fallback_observed" in states else "observed"
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        report["reason"] = str(exc)
        print(str(exc), file=sys.stderr)
    if cache.is_file() and native.digest(cache) == report["sdf_sha256"]:
        cache.unlink()
    native.write_json(args.out / "report.json", report)
    return 0 if report["status"] in ("observed", "fallback_observed") else 1


if __name__ == "__main__":
    sys.exit(main())
