#!/usr/bin/env python3
"""Join Vulkan switch-cycle timings to submitted frames and report observable retirement costs."""
from __future__ import annotations

import argparse
from collections import Counter
import json
import math
from pathlib import Path
import re
import statistics
import sys

if __package__:
    from . import run_p1_stress as stress
else:
    import run_p1_stress as stress

native = stress.native
EVENTS = ("indirect_on", "indirect_off", "indirect_reopen", "indirect_close",
          "both_to_A", "A_to_both", "lower_quality", "restore_quality", "settle_1", "settle_2",
          "both_to_SC", "SC_to_A", "A_to_Nanite", "Nanite_to_both", "settle_3", "settle_4")
CYCLES = 20
CPU = ("render_cpu_ms", "submit_ms", "begin_ms", "fence_ms", "acquire_ms", "endframe_ms")
U64_MAX = (1 << 64) - 1


def _numbers(row, keys):
    for key in keys:
        raw = row.get(key, "")
        if not re.fullmatch(r"\d+", raw) or int(raw) > U64_MAX:
            raise ValueError(f"bad integer {key}")
        row[key] = int(raw)


def _milliseconds(value, field):
    amount = float(value)
    if not math.isfinite(amount) or amount < 0:
        raise ValueError(f"invalid {field}")
    return amount


def _timings(text: str, frames: int, expanded: bool):
    cpu, gpu, serials, bindings = {}, {}, {}, {}
    for line in text.splitlines():
        is_cpu = "[FRAME_TIMING]" in line
        if not is_cpu and "[VK_PASS_TIMESTAMP_AUDIT]" not in line:
            continue
        parts = re.findall(r"\b(\w+)=([^\s]+)", line)
        row = dict(parts)
        if len(row) != len(parts):
            raise ValueError("duplicate timing fields")
        if is_cpu:
            _numbers(row, ("frame", "slot", "fence_serial"))
            frame, slot = row["frame"], row["slot"]
            if (frame != len(cpu) or slot >= 3 or row["fence_serial"] <= serials.get(slot, 0) or
                    any(row.get(k) != "1" for k in ("timing_only", "fence_valid", "acquire_ok"))):
                raise ValueError(f"frame {frame}: invalid CPU record or host fence")
            serials[slot] = row["fence_serial"]
            cpu[frame] = dict(slot=slot, serial=row["fence_serial"],
                              **{key: _milliseconds(row[key], key) for key in CPU})
            continue
        if row.get("status") != "accepted" or "pass" not in row:
            raise ValueError(f"rejected timestamp: {line}")
        if row["pass"] != "FrameCommandBuffer":
            continue
        _numbers(row, ("source_frame", "read_frame", "slot", "graph", "occurrence", "begin_index", "end_index",
                       "ticket", "cmd", "fence", "pool", "generation", "device_generation", "recorded_serial",
                       "start_available", "end_available", "start_tick", "end_tick", "valid_bits"))
        frame, slot = row["source_frame"], row["slot"]
        if (frame in gpu or not (stress.WARMUP if expanded else 120) <= frame < frames or
                (row["graph"], row["occurrence"], row["begin_index"], row["end_index"]) != (0, 0, 0, 1) or
                row.get("vk_called") != "1" or row.get("vk_result") != "0" or
                not all(row[k] for k in ("start_available", "end_available", "ticket", "pool",
                                         "generation", "device_generation")) or U64_MAX in (row["cmd"], row["fence"])):
            raise ValueError(f"frame {frame}: invalid FrameCommandBuffer query")
        # Match PassTimestampTicket::Evaluate, including the valid-bit mask and
        # host upper bound. The log prints the period to nine significant digits.
        bits, period = row["valid_bits"], float(row["period_ns"])
        ns, bound = float(row["elapsed_ns"]), float(row["host_bound_ns"])
        if (not 1 <= bits <= 64 or not all(math.isfinite(x) and x > 0 for x in (ns, bound, period))
                or not ns <= bound + 0.0005 or bound >= (1 << bits) * period):
            raise ValueError(f"frame {frame}: invalid timestamp bounds")
        mask = (1 << bits) - 1
        ticks = (row["end_tick"] & mask) - (row["start_tick"] & mask)
        if ticks <= 0 or not math.isclose(ticks * period, ns, rel_tol=1e-8, abs_tol=.00051):
            raise ValueError(f"frame {frame}: timestamp duration mismatch")
        binding = (row["cmd"], row["pool"], row["fence"], row["device_generation"])
        if bindings.setdefault(slot, binding) != binding:
            raise ValueError(f"frame {frame}: slot binding changed")
        gpu[frame] = row
    if len(cpu) != frames:
        raise ValueError("missing FRAME_TIMING records")
    # This host owns a distinct command buffer, query pool and fence per
    # slot. RHI command and fence handles may legitimately be zero.
    for index, name in enumerate(("command buffer", "query pool", "fence")):
        if len({b[index] for b in bindings.values()}) != len(bindings):
            raise ValueError(f"{name} aliased across frame slots")
    if len({b[3] for b in bindings.values()}) > 1:
        raise ValueError("device recreation")
    generations, last_ticket = {}, 0
    for frame, q in sorted(gpu.items()):
        c, read, slot = cpu[frame], q["read_frame"], q["slot"]
        if ((slot, q["recorded_serial"]) != (c["slot"], c["serial"]) or
                q["ticket"] <= last_ticket or q["generation"] <= generations.get(slot, 0)):
            raise ValueError(f"frame {frame}: stale slot, ticket or query generation")
        generations[slot], last_ticket = q["generation"], q["ticket"]
        if "completion_basis" in q or "drain_ticket" in q:
            # Only the last three pending queries can use the final graphics
            # drain. The caller independently checks the matching cycle_drained.
            if (not expanded or frame < frames - 3 or read != frames - 1 or
                    q.get("completion_basis") != "p1_graphics_drain" or q.get("drain_ticket") != str(frames)
                    or q.get("completion_serial") != "unavailable"):
                raise ValueError(f"frame {frame}: invalid graphics drain witness")
        elif (read != frame + 3 or read >= frames or cpu[read]["slot"] != slot or
              q.get("completion_serial") != str(cpu[read]["serial"]) or cpu[read]["serial"] <= c["serial"]):
            raise ValueError(f"frame {frame}: missing same-slot fence completion")
    return cpu, gpu


def _legacy(rows):
    """The old 10-step script is historical context only, never a rollback pass."""
    completed = submitted = drains = 0
    scale = rows[0]["render_scale"]
    for row in rows:
        event = row["event"]
        if event == "submitted":
            cycle, step = (0, None) if submitted < 8 else (1 + (submitted - 8) // 10, (submitted - 8) % 10)
            submitted += 1
            stress.check_policy(row, "vulkan", step != 4, step != 4, step)
            if ((row["cycle"], row["step"], row["frame"]) != (cycle, step or 0, submitted) or
                    row["debug_view"] != (stress.SC_INDIRECT if step in (0, 2) else 0) or
                    not math.isclose(row["render_scale"], scale * (.75 if step == 6 else 1), rel_tol=1e-5) or
                    row["pool_generation"] != max(0, cycle - int((step or 0) < 4))):
                raise ValueError("invalid legacy cycle")
        elif event == "completed":
            if not completed < row["completed_ticket"] <= submitted:
                raise ValueError("invalid legacy completion")
            completed = row["completed_ticket"]
        elif event == "cycle_drained":
            drains += 1
            if ((row["cycle"], row["step"]) != (drains, 9) or completed != submitted or
                    submitted != 8 + drains * 10):
                raise ValueError("invalid legacy drain")
        elif not ((event == "initialized" and row is rows[0]) or (event == "drained" and row is rows[-1])):
            raise ValueError("unexpected legacy event")
        if (row["ticket"], row["completed_ticket"]) != (submitted, completed):
            raise ValueError("inconsistent legacy timeline")
    if drains != 20 or submitted != 208 or completed != submitted:
        raise ValueError("incomplete legacy trace")


def _retirement(trace, cpu):
    # Logical release and retire can be adjacent records in the same frame.
    # A snapshot-only maximum would miss those transient resources entirely.
    counters = {o: 0 for o in native.OWNERS}
    peaks = counters.copy()
    empty, result = {o: [] for o in counters}, []
    for line in trace.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["event"] == "resource":
            owner, kind = row["owner"], row["kind"]
            if kind == 3 and (row["frame"] != row["ticket"] or row["slot"] != cpu[row["ticket"] - 1]["slot"]):
                raise ValueError("last-use submit does not match host frame and slot")
            if kind in (4, 5):
                counters[owner] += row["bytes"] * (1 if kind == 4 else -1)
                peaks[owner] = max(peaks[owner], counters[owner])
                if not counters[owner]:
                    empty[owner].append(dict(ledger_frame=row["frame"], completion_ticket=row["ticket"]))
        elif row["event"] == "cycle_drained":
            if (any(counters.values()) or row["ticket"] != row["completed_ticket"] or
                    any(row[o][k] for o in counters for k in native.COUNTERS[:4])):
                raise ValueError("cycle drain has residual resources or work")
            result.append(dict(cycle=row["cycle"], drain_native_frame=row["ticket"] - 1,
                               completed_ticket=row["completed_ticket"], peak_retiring_bytes=peaks,
                               last_retirements_to_zero=empty))
            peaks, empty = counters.copy(), {o: [] for o in counters}
    return result


def _distribution(values):
    data = sorted(v for v in values if v is not None)
    if not data:
        return None
    return dict(samples=len(data), median=statistics.median(data),
                p95=data[math.ceil(.95 * len(data)) - 1], worst=data[-1])


def analyze(root: Path, legacy=False):
    folder = root / "both"
    trace, log = folder / "p1.jsonl", folder / "render.log"
    report = json.loads((root / "report.json").read_text(encoding="utf-8"))
    run = json.loads((folder / "run.json").read_text(encoding="utf-8"))
    steps = 10 if legacy else len(EVENTS)
    frames = stress.WARMUP + steps * CYCLES
    required = dict(status="observed", backend="vulkan", profile="v5_static_vulkan",
                    scope="native_sponza_switch_stress", phase="P1", warmup=8, cycles=20, frames=frames)
    cfg = run["environment"]
    expanded = cfg.get("PRIMAL_P1_SWITCH_TIMESTAMPS") == "1"
    if (any(report.get(k) != v for k, v in required.items()) or report["runs"] != {"both": run} or
            run["status"] != "observed" or run["returncode"] != 0 or run["case"] != "both" or
            run["completed_ticket"] != frames or run["last_ticket"] != frames or
            cfg["SPONZA_MAX_FRAMES"] != str(frames) or cfg["PRIMAL_P1_CYCLES"] != "20" or
            any(cfg[key] != "1" for key in ("PRIMAL_P1_SC", "PRIMAL_P1_NANITE", "PRIMAL_FRAME_TIMING",
                                             "SPONZA_TIMING_ONLY", "PRIMAL_VK_PASS_TIMESTAMP_AUDIT")) or
            cfg["PRIMAL_RG_TIMESTAMPS"] != "0" or cfg["PRIMAL_VK_BOUNCE_TIMESTAMPS"] not in ("1", "all") or
            (legacy and (expanded or "rollback" in run)) or
            any(native.digest(p) != run[p.name + "_sha256"] for p in (trace, log))):
        raise ValueError("expected matched Vulkan 20-cycle report, trace and log for the selected script")
    text = log.read_text(encoding="utf-8", errors="replace")
    if stress.FAILURE.search(text) or f"clean exit at frame {frames}" not in text:
        raise ValueError("render failure or incomplete run")
    rows = list(stress.checked_snapshots(trace))
    if rows[0]["event"] != "initialized" or rows[-1]["event"] != "drained":
        raise ValueError("missing initialization or final drain")
    overlap = None
    if legacy:
        _legacy(rows)
    else:
        validated = stress.read_stress_trace(trace, "vulkan", CYCLES)
        # Older 16-step receipts did not summarize overlaps. Always rebuild
        # them from the raw ledger, and check the summary when present.
        overlap = validated.pop("sc_overlap")
        if run.get("sc_overlap", overlap) != overlap or any(run[k] != v for k, v in validated.items()):
            raise ValueError("stress report does not match replay")
    cpu, gpu = _timings(text, frames, expanded)
    cycles = _retirement(trace, cpu)
    samples = []
    for row in rows:
        if row["event"] != "submitted" or not row["cycle"]:
            continue
        frame = row["ticket"] - 1
        q = gpu.get(frame)
        reason = None
        if q is None:
            reason = ("before_frame_120" if not expanded and frame < 120 else
                      "no_later_slot_read" if not expanded and frame >= frames - 3 else "missing_expected_query")
        sample = dict(cycle=row["cycle"], step=row["step"], event=EVENTS[row["step"]], native_frame=frame,
                      submitted_ticket=row["ticket"], completed_at_submit=row["completed_ticket"], **cpu[frame],
                      retiring_bytes_at_submit={o: row[o]["retiring_bytes"] for o in native.OWNERS},
                      gpu_ms=float(q["elapsed_ns"]) / 1e6 if q else None, gpu_missing=reason,
                      query_ticket=q["ticket"] if q else None, read_frame=q["read_frame"] if q else None,
                      completion_basis=q.get("completion_basis", "slot_fence") if q else None)
        samples.append(sample)
    groups = []
    for step, name in enumerate(EVENTS[:steps]):
        batch = samples[step::steps]
        groups.append(dict(step=step, event=name, total=len(batch), gpu_observed=sum(r["gpu_ms"] is not None for r in batch),
                           **{k: _distribution([r[k] for r in batch]) for k in (*CPU, "gpu_ms")},
                           peak_retiring_bytes_at_submit={o: max(r["retiring_bytes_at_submit"][o] for r in batch)
                                                          for o in native.OWNERS}))
    missing = Counter(s["gpu_missing"] for s in samples if s["gpu_missing"])
    return dict(schema=1, scope="legacy_10_step_only" if legacy else "switch_16_step",
                script_steps=steps, cycles=cycles, sc_overlap=overlap, events=samples, by_step=groups, gpu_observed=len(gpu),
                gpu_missing=dict(missing), coverage="partial" if missing else "complete",
                expected_queries_valid=not missing["missing_expected_query"],
                switch_timestamps=expanded, steady_state=False, p1_signed_off=False,
                timing_basis="host wall time including trace I/O, submit_ms includes cycle drains, GPU FrameCommandBuffer only",
                source={k: report[k] for k in ("sha", "binary_sha256", "shader_inputs_sha256")},
                evidence_sha256={p.name: native.digest(p) for p in (root / "report.json", folder / "run.json", trace, log)})


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="Output directory of run_p1_stress.py")
    parser.add_argument("--out", type=Path, required=True, help="New JSON receipt outside the raw input files")
    parser.add_argument("--legacy-10", action="store_true", help="Replay the historical 208-frame script only")
    args = parser.parse_args(argv)
    try:
        result = analyze(args.root, args.legacy_10)
        with args.out.open("x", encoding="utf-8") as out:
            json.dump(result, out, indent=2, allow_nan=False)
            out.write("\n")
        print(f"{result['scope']} {result['coverage']}: GPU {result['gpu_observed']}/{len(result['events'])}")
        return 0 if result["expected_queries_valid"] else 1
    except (OSError, ValueError, KeyError, TypeError, IndexError) as exc:
        print(f"switch timing rejected: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
