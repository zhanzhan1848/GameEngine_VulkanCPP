"""Validate P3 SSAO evidence and replay conservative single-queue texture intervals."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path
import re
from statistics import median


TRACE = "LumenSSAO_Trace"
FILTER = "LumenSSAO_Filter"
SRV, UAV = 9, 13  # ResourceState values in graph audit schema 1.
THRESHOLD = 32 * 1024**2
U64_MAX = 2**64 - 1


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def check_validation(path):
    content = path.read_text(errors="replace")
    require(not re.search(r"SYNC-HAZARD|VUID-|Validation Error|断言失败", content), str(path))
    return content


def fixture_rows(path, tag):
    return [json.loads(line.split(tag, 1)[1]) for line in check_validation(path).splitlines() if tag in line]


def check_lifetime(path, expected=None):
    """Check one graph's graphics timeline against fences and physical objects."""
    submissions = {}
    latest_slot = {}
    latest_use = {}
    retired, released = {}, set()
    graph_id = None
    submitted = completed = max_pending = max_at_retirement = 0
    for line in path.read_text(errors="replace").splitlines():
        if "[P3RG] event=" not in line:
            continue
        fields = dict(token.split("=", 1) for token in line.split("[P3RG] ", 1)[1].split())
        require(graph_id is None or fields["graph"] == graph_id, "mixed graphics timelines")
        graph_id = fields["graph"]
        event = fields["event"]
        if event == "submit":
            ticket, slot, serial, pending = (int(fields[k]) for k in ("ticket", "slot", "slot_serial", "pending"))
            require(ticket > 0 and 0 <= slot < 3 and 0 <= serial <= U64_MAX, "invalid submit identity")
            require(ticket == submitted + 1 or ticket == submitted > completed, "out-of-order submit")
            if ticket > submitted:
                require(latest_slot.get(slot, 0) <= completed, "descriptor slot reused before completion")
                latest_slot[slot] = ticket
            submitted = ticket
            require(pending == submitted - completed, "incorrect in-flight depth")
            max_pending = max(max_pending, pending)
            previous_slot, previous_serial, objects = submissions.setdefault(ticket, (slot, serial, set()))
            require((slot, serial) == (previous_slot, previous_serial), "inconsistent submit slot or serial")
            if "object" in fields:
                obj = int(fields["object"])
                require(obj not in objects and obj not in released and obj not in retired and
                        latest_use.get(obj, 0) <= completed, "object reused before completion")
                objects.add(obj)
                latest_use[obj] = ticket
        elif event == "complete":
            ticket, source = int(fields["ticket"]), fields["source"]
            require(completed < ticket <= submitted, "completion without a pending submit")
            if source == "slot_fence":
                slot, serial, _ = submissions[ticket]
                require(int(fields["slot"]) == slot and int(fields["slot_serial"]) > serial,
                        "completion has no newer fence witness for its slot")
            else:
                require(source == "confirmed_wait" and ticket == submitted, "unknown or incomplete wait proof")
            completed = ticket
        elif event in {"retire", "release"}:
            obj, last = int(fields["object"]), int(fields["last_ticket"])
            require(obj not in released and latest_use.get(obj, 0) <= last <= submitted, "incorrect last-use ticket")
            if event == "retire":
                require(obj not in retired, "object retired twice")
                retired[obj] = last
                max_at_retirement = max(max_at_retirement, submitted - completed)
            else:
                require(last == retired.get(obj, latest_use.get(obj, 0)) and
                        last <= completed == int(fields["completed_ticket"]), "release before confirmed completion")
                released.add(obj)
        else:
            raise ValueError("unknown lifetime event: " + event)

    require(submitted > 0 and completed == submitted, "missing confirmed completion for final submission")
    if expected is not None:
        require(len(expected) == len(submissions), "tracked submission count does not match the production graph")
        for ticket, (slot, serial, handle) in enumerate(expected, 1):
            actual_slot, actual_serial, objects = submissions[ticket]
            require((slot, serial) == (actual_slot, actual_serial) and
                    (not objects if handle is None else handle in objects),
                    "tracked submit does not match the graph binding, slot or serial")
    return {"submitted": submitted, "completed": completed, "max_pending": max_pending,
            "max_pending_at_retirement": max_at_retirement, "released_objects": len(released)}


def check_fixture(baseline, candidate, prefix_a, prefix_b):
    old = fixture_rows(baseline, "[P0SSAO] ")
    new = fixture_rows(candidate, "[P3SSAOFixtureV1] ")
    require(len(old) == len(new) == 28, "expected four complete seven-step extents")
    cases = ("cold_off", "flat", "cavity", "cavity", "cavity", "hot_off", "restored")
    slots = (0, 0, 0, 1, 2, 0, 0)
    digests = []
    for side_index, side in enumerate((256, 128, 256, 254)):
        for index, (case, slot) in enumerate(zip(cases, slots)):
            offset = side_index * len(cases) + index
            a, b = old[offset], new[offset]
            for row in (a, b):
                require((row["generation"], row["side"], row["case"], row["slot"])
                        == (side_index, side, case, slot), f"fixture mismatch at {offset}")
            active = case not in {"cold_off", "hot_off"}
            require((a["passes"], b["passes"]) == ((1, 2) if active else (0, 0)), f"passes at {offset}")
            require(a["dispatches"] == b["dispatches"] == (2 if active else 0), f"dispatches at {offset}")
            require(b["pool_objects"] == int(case != "cold_off"), f"pool size at {offset}")
            require(b["init_textures"] == int(case == "flat"), f"candidate persistent allocations at {offset}")
            require(b["texture_creates"] == int(case == "flat"), f"candidate Trace allocations at {offset}")
            if not active:
                continue
            require(b["rg_imported_writes"] == 1 and b["rg_first_last"] == f"{TRACE}/{FILTER}"
                    and b["trace_sampled_by_filter"], f"topology at {offset}")
            require(a["trace_hash"] == b["trace_hash"] and a["filter_hash"] == b["filter_hash"],
                    f"R16F hash mismatch at {offset}")
            suffix = f"-{side_index}-{index}.r16f"
            original = Path(f"{prefix_a}{suffix}").read_bytes()
            split = Path(f"{prefix_b}{suffix}").read_bytes()
            trace_bytes = 2 * (side // 2)**2
            require(len(split) == trace_bytes + 2 * side**2 and original == split,
                    f"R16F payload mismatch at {offset}")
            digests.append({"generation": side_index, "case": case, "slot": slot,
                            "trace_sha256": sha256(split[:trace_bytes]).hexdigest(),
                            "filter_sha256": sha256(split[trace_bytes:]).hexdigest()})
    pressure = "[P3SSAOPressureV1] resize_pending=2 max_pending=3 fallback=1"
    require(pressure in candidate.read_text(errors="replace"), "missing resize or fallback execution")
    lifetime = check_lifetime(candidate)
    require(lifetime["max_pending_at_retirement"] >= 2 and lifetime["max_pending"] >= 3,
            "resize does not overlap two objects awaiting completion")
    return {"schema": 1, "bit_exact": True, "comparisons": digests, "lifetime": lifetime}


def read_graphs(path):
    graphs, submits = {}, {}
    for line in path.read_text().splitlines():
        event = json.loads(line)
        if event["event"] == "graph":
            require(event["schema"] == 1, "unsupported graph audit schema")
        table = graphs if event["event"] == "graph" else submits if event["event"] == "submit" else None
        if table is not None:
            seq = event["seq"]
            require(seq not in table, f"repeated {event['event']} sequence {seq}")
            table[seq] = event
    require(graphs and graphs.keys() == submits.keys(), "graph and submit receipts do not match")
    for seq, graph in graphs.items():
        receipt = submits[seq]
        require(receipt["slot"] == graph["slot"] and receipt["submitted"],
                f"missing confirmed submission for graph {seq}")
    return list(graphs.values())


def check_candidate(graph):
    passes = graph["passes"]
    names = [p["name"] for p in passes]
    require(names.count(TRACE) == names.count(FILTER) == 1, "split passes missing or duplicated")
    producer, consumer = names.index(TRACE) + 1, names.index(FILTER) + 1
    require(producer < consumer and "LumenSSAO" not in names, "incorrect or mixed SSAO topology")
    resources = {r["name"]: r for r in graph["resources"]}
    trace, filt = resources[TRACE], resources[FILTER]
    require(trace["flags"] & 4 and not trace["flags"] & 3 and filt["flags"] & 1, "incorrect ownership")
    require((trace["first"], trace["last"]) == (producer, consumer), "Trace lifetime does not cover Filter")
    trace_write = passes[producer - 1]["write"]
    require(trace_write == [[trace["id"], UAV]], "missing Trace UAV write")
    trace_reads = [edge for edge in passes[consumer - 1]["read"] if edge[0] == trace["id"]]
    require(trace_reads == [[trace["id"], SRV]], "missing, repeated or incorrect Trace read")
    require(passes[consumer - 1]["write"] == [[filt["id"], UAV]], "missing Filter UAV write")
    bindings = {row["stage"]: row for row in graph["bindings"]}
    require(len(bindings) == len(graph["bindings"]), "duplicate descriptor binding receipt")
    t, f = bindings["trace"], bindings["filter"]
    require((t["binding"], f["binding"]) == (2, 3)
            and t["texture"] == trace["handle"] == f["source"]
            and f["texture"] == filt["handle"]
            and (t["pass"], f["pass"]) == (producer, consumer)
            and t["slot"] == f["slot"] == graph["slot"], "descriptor or slot mismatch")
    require(graph["map_mask"] == 7 and t["globals"] == f["globals"] < U64_MAX and
            t["set"] != f["set"] and t["params"] != f["params"], "stale or missing SSAO constants")
    require(t["normal"] == f["normal"] and t["depth"] == f["depth"], "G-buffer changed between stages")
    handles = {r["id"]: r["handle"] for r in graph["resources"]}
    for row, resource in ((t, trace), (f, filt)):
        read_handles = {handles[rid] for rid, state in passes[row["pass"] - 1]["read"] if state == SRV}
        require({row["normal"], row["depth"]} <= read_handles, "missing G-buffer read declaration")
        require(row["groups"] == [(n + 7) // 8 for n in resource["shape"][:2]], "partial dispatch coverage")
    require(any(barrier[0] == trace["handle"] and barrier[1] == trace_write[0][1]
                and barrier[2] == trace_reads[0][1] and barrier[1] != barrier[2]
                for barrier in passes[consumer - 1]["pre_barriers"]),
            "missing Trace transition")
    for copy in graph["copies"]:
        if copy["name"] in {TRACE, FILTER}:
            expected = resources[copy["name"]]
            require(copy["pass"] == copy["name"] and copy["source"] == expected["handle"],
                    "capture copied an unrelated texture")
    return trace


def align_up(value, alignment):
    require(0 < alignment <= U64_MAX and alignment & (alignment - 1) == 0, "invalid native alignment")
    return (value + alignment - 1) & -alignment


def layout(intervals):
    """Pack a known, compatible group. Intervals with a common pass overlap."""
    placed = []
    for resource in sorted(intervals, key=lambda r: (r["first"], -r["native"]["requirements_bytes"], r["id"])):
        native = resource["native"]
        start, size = resource["first"], native["requirements_bytes"]
        live = sorted((p for p in placed if p["last"] >= start), key=lambda p: p["offset"])
        choices = []
        tail = 0
        for chunk in live:
            offset = align_up(tail, native["alignment"])
            if chunk["offset"] >= offset + size:
                choices.append((chunk["offset"] - offset - size, offset))
            tail = max(tail, chunk["offset"] + chunk["bytes"])
        offset = min(choices)[1] if choices else align_up(tail, native["alignment"])
        require(0 < size <= U64_MAX and offset <= U64_MAX - size, "native layout overflow")
        placed.append({"id": resource["id"], "first": start, "last": resource["last"],
                       "offset": offset, "bytes": size})
    return placed


def consumer_sources(graph, previous_filter):
    passes = [p["name"] for p in graph["passes"]]
    bindings = {b["stage"]: b for b in graph["bindings"]}
    current = graph["held_filter"]
    producer = bindings["filter"]["pass"]
    sources = {}
    if "DeferredLighting" in passes:
        binding = bindings["deferred"]
        require(binding["binding"] == 7 and binding["slot"] == graph["slot"], "incorrect Deferred binding")
        ssao_reads = graph["passes"][binding["pass"] - 1]["read"]
        filter_id = next(r["id"] for r in graph["resources"] if r["name"] == FILTER)
        if graph["entry"] == "render":
            require(binding["pass"] > producer and binding["texture"] == current
                    and any(r[0] == filter_id for r in ssao_reads), "Deferred must use current Filter on render")
            sources["deferred"] = "current_recording"
        else:
            require(graph["entry"] == "rwcb" and binding["pass"] < producer, "incorrect Deferred recording order")
            if previous_filter == current:
                require(binding["texture"] == current and any(r[0] == filter_id for r in ssao_reads),
                        "Deferred lost its previously submitted Filter")
                sources["deferred"] = "previous_submission"
            else:
                sources["deferred"] = "previous_source_unknown" if binding["texture"] == current else "fallback"
    if "fusion" in bindings:
        binding = bindings["fusion"]
        filter_id = next(r["id"] for r in graph["resources"] if r["name"] == FILTER)
        require(binding["binding"] == 4 and binding["slot"] == graph["slot"] and
                binding["texture"] == current and binding["pass"] > producer and
                [filter_id, SRV] in graph["passes"][binding["pass"] - 1]["read"],
                "incorrect or undeclared Fusion Filter binding")
        sources["fusion"] = "current_recording"
    return sources


def logical_peak(resources):
    deltas = defaultdict(int)
    unknown = []
    for resource in resources:
        size = resource.get("buffer_bytes")
        if size is None and resource.get("pixel_bytes"):
            width, height, depth, mips, layers = resource["shape"]
            size = resource["pixel_bytes"] * layers * sum(
                max(1, width >> mip) * max(1, height >> mip) * max(1, depth >> mip) for mip in range(mips))
        if size is None:
            unknown.append(resource["name"])
            continue
        deltas[resource["first"]] += size
        deltas[resource["last"] + 1] -= size
    peak = live = 0
    for index in sorted(deltas):
        live += deltas[index]
        peak = max(peak, live)
    return {"known_bytes": peak, "size_unknown": unknown}


def capture_payloads(root, graph, copies):
    path = root / f"frame-{graph['capture_ordinal']}" / "capture.json"
    manifest = json.loads(path.read_text())
    require(manifest["schema"] == 1 and manifest["complete"] and manifest["completion_checked"] and
            manifest["engine_frame"] == graph["frame"], "capture lacks completion or frame provenance")
    payloads = {}
    for copy in copies:
        matching = [r for r in manifest["resources"] if
                    (r["pass"], r["name"], r["index"], r["version"], r["physical"])
                    == (copy["pass"], copy["name"], copy["id"], copy["version"], copy["source"])]
        require(len(matching) == 1, "capture manifest does not match graph copy")
        row = matching[0]
        file = Path(row["file"])
        require(file == Path(file.name) and row["status"] == "captured" and row["bpp"] == 2,
                "missing R16F capture payload")
        payload = (path.parent / file).read_bytes()
        require(len(payload) == row["bytes"] == copy["bytes"], "incomplete capture payload")
        payloads[row["name"]] = sha256(payload).hexdigest()
    return payloads


def replay(path, candidate, entry=None, require_capture=False, capture_root=None, run_log=None):
    result = []
    expected = []
    previous_filter = {}
    captured = False
    for graph in read_graphs(path):
        if graph["gate"] != "added":
            continue
        require(entry is None or graph["entry"] == entry, "unexpected graph entry")
        trace = check_candidate(graph) if candidate else None
        if trace is not None:
            expected.append((graph["slot"], graph["slot_serial"], trace["handle"]))
        sources = consumer_sources(graph, previous_filter.get(graph["entry"])) if candidate else {}
        previous_filter[graph["entry"]] = graph["held_filter"]
        captures = [c for c in graph["copies"] if c["name"] in {TRACE, FILTER}]
        payloads = {}
        if captures:
            require(sorted(c["name"] for c in captures) == sorted((TRACE, FILTER)) and
                    all(c["status"] == "pending" and c["bytes"] > 0 for c in captures),
                    "incomplete Trace and Filter capture")
            captured = True
            if capture_root is not None:
                payloads = capture_payloads(capture_root, graph, captures)
        allocated = {r["handle"]: r for r in graph["pool"]}
        aliases, groups, rejected, imports = defaultdict(list), defaultdict(list), {}, {}
        for r in graph["resources"]:
            if not r["first"]:
                continue
            if r["flags"] & 1:
                imports[r["name"]] = "external_lifetime_unproven"
                continue
            if not r["flags"] & 4:
                continue
            require(r["handle"] in allocated, "active transient missing from the physical pool")
            aliases[r["handle"]].append(r)
            mem = r.get("native")
            if graph["platform"] != 2 and not mem:
                reason = "pending_native_memory_bridge"
            elif r is not trace:
                reason = "full_initialization_not_proven"
            elif not mem or not mem.get("requirements_bytes") or not mem.get("memory_type_bits"):
                reason = "native_requirements_unknown"
            elif mem["dedicated_required"] or mem["dedicated_allocation"]:
                reason = "dedicated_memory"
            else:
                require(mem["memory_type_bits"] & (1 << mem["memory_type"]), "incompatible native memory type")
                groups[(mem["memory_type"], r["texture_type"], r["usage"])].append(r)
                continue
            rejected[r["name"]] = reason

        for entries in aliases.values():
            ordered = sorted(entries, key=lambda r: r["first"])
            for previous, following in zip(ordered, ordered[1:]):
                require(previous["last"] < following["first"], "illegal overlapping object-pool lifetimes")

        physical = [r["native"] for r in allocated.values() if r.get("native")]
        blocks = {m["block"]: m["block_bytes"] for m in physical if m.get("block")}
        ideal = []
        for key, resources in groups.items():
            placements = layout(resources)
            baseline = {r["handle"]: r["native"]["bytes"] for r in resources}
            high_water = max((r["offset"] + r["bytes"] for r in placements), default=0)
            ideal.append({"group": key, "placements": placements, "object_pool_bytes": sum(baseline.values()),
                          "packed_high_water_bytes": high_water})
        result.append({"seq": graph["seq"], "entry": graph["entry"], "slot": graph["slot"],
                       "consumer_sources": sources, "captured": bool(captures), "capture_sha256": payloads,
                       "existing_transient": {"observed_backing_bytes": sum(blocks.values()),
                                              "logical_active_peak": logical_peak(r for items in aliases.values() for r in items),
                                              "isolated_committed_peak_bytes": None,
                                              "native_placements": ideal, "excluded": rejected},
                       "imported_upper_bound": {"object_pool_savings_bytes": None,
                                                "additional_alias_savings_bytes": None, "excluded": imports}})
    require(result, "no active SSAO production graphs")
    require(not (require_capture or capture_root is not None) or captured, "no SSAO capture was recorded")
    lifetime = None
    if candidate:
        require(run_log is not None, "candidate replay requires a graphics lifetime log")
        check_validation(run_log)
        lifetime = check_lifetime(run_log, expected)
    return {"schema": 1, "alias_threshold_bytes": THRESHOLD, "admitted": False, "lifetime": lifetime,
            "reason": "missing_two_round_isolated_committed_evidence", "graphs": result}


def check_switch(path, log, capture_root):
    """Check the fixed PRIMAL_P3_SSAO_SWITCH sequence on the production host."""
    check_validation(log)
    graphs = read_graphs(path)
    require(len(graphs) >= 13 and [g["frame"] for g in graphs] == list(range(len(graphs))),
            "incomplete production switch window")
    expected = []
    previous_filter = None
    captures = {}
    for graph in graphs:
        frame = graph["frame"]
        require(graph["entry"] == "rwcb", "unexpected production entry for SSAO switch")
        names = [row["name"] for row in graph["passes"]]
        bindings = {row["stage"]: row for row in graph["bindings"]}
        copies = [row for row in graph["copies"] if row["name"] in {TRACE, FILTER}]
        if frame in (3, 4):
            require(graph["gate"] == "disabled" and not {TRACE, FILTER, "LumenSSAO"}.intersection(names)
                    and not {"trace", "filter"}.intersection(bindings)
                    and not any(row["name"] == TRACE for row in graph["resources"]),
                    "suspended frame allocated or dispatched SSAO")
            previous_filter = None
        elif frame < 8:
            require(graph["gate"] == "added", "split SSAO gate failed to open")
            trace = check_candidate(graph)
            sources = consumer_sources(graph, previous_filter)
            if previous_filter is None:
                require(sources.get("deferred") == "fallback", "Deferred sampled stale SSAO after suspension")
            previous_filter = graph["held_filter"]
            expected.append((graph["slot"], graph["slot_serial"], trace["handle"]))
        else:
            require(graph["gate"] == "added" and names.count("LumenSSAO") == 1
                    and TRACE not in names and FILTER not in names, "legacy fallback did not take effect")
            trace = next(row for row in graph["resources"] if row["name"] == TRACE)
            filt = next(row for row in graph["resources"] if row["name"] == FILTER)
            require(trace["flags"] & 1 and filt["flags"] & 1
                    and bindings["trace"]["texture"] == trace["handle"] == bindings["filter"]["source"]
                    and bindings["filter"]["texture"] == filt["handle"],
                    "legacy fallback used a mixed descriptor binding")
            expected.append((graph["slot"], graph["slot_serial"], None))
        if frame == 5:
            require(graph["capture_ordinal"] == 6 and
                    sorted(row["name"] for row in copies) == sorted((TRACE, FILTER)), "missing diagnostic capture")
            captures = capture_payloads(capture_root, graph, copies)
        else:
            require(not copies, "SSAO capture leaked outside the requested frame")
    lifetime = check_lifetime(log, expected)
    require(lifetime["max_pending"] >= 3 and lifetime["released_objects"] > 0,
            "switch did not exercise three pending submissions and pooled Trace retirement")
    return {"schema": 1, "frames": len(graphs), "suspended_frames": [3, 4], "fallback_frame": 8,
            "lifetime": lifetime, "capture_sha256": captures}


def read_gbuffer_pressure(log):
    submissions, switches = {}, {}
    slots = {}
    drained = None
    for line in log.splitlines():
        if "[P3GBuffer] event=" not in line:
            continue
        fields = dict(token.split("=", 1) for token in line.split("[P3GBuffer] ", 1)[1].split())
        event = fields.pop("event")
        row = {key: int(value) for key, value in fields.items()}
        require(drained is None, "G-buffer work after the final drain")
        if event == "submit":
            frame, slot = row["frame"], row["slot"]
            require(frame == len(submissions) and 0 <= slot < 3 and row["serial"] > 0
                    and 0 <= row["fence"] < (1 << 64) - 1,
                    "missing frame or invalid production submit")
            if slot in slots:
                prior = slots[slot]
                require(row["serial"] > prior["serial"] and row["fence"] == prior["fence"],
                        "slot fence or serial changed unexpectedly")
            slots[slot] = submissions[frame] = row
        elif event == "switch":
            frame, slot = row["frame"], row["slot"]
            pending, native = row["pending_mask"], row["native_pending_mask"]
            require(frame == len(submissions) and frame not in switches and 0 <= slot < 3
                    and 0 <= pending < 8 and not pending & (1 << slot) and not native & ~pending
                    and native.bit_count() >= 2, "resize without two native pending graphics fences")
            require(all(i in slots and slots[i]["frame"] < frame for i in range(3) if pending & (1 << i)),
                    "native pending mask credits a slot without a real submit")
            switches[frame] = row
        elif event == "drained":
            drained = row
        else:
            raise ValueError("unknown G-buffer pressure event")
    require(len(switches) == 2 and drained == {"last_switch": max(switches)},
            "missing shrink, restore or final drain")
    return submissions, switches


def check_gbuffer_pressure(path, log, capture_root=None):
    content = check_validation(log)
    submits, switches = read_gbuffer_pressure(content)
    graphs = read_graphs(path)
    require(len(graphs) == len(submits) and len(graphs) >= max(switches) + 5,
            "pressure graph lacks confirmed frames after the restore")
    expected, captures, retired_filters = [], {}, []
    initial_gbuffer = previous_gbuffer = previous_filter = None
    for frame, graph in enumerate(graphs):
        submit = submits[frame]
        require(graph["frame"] == frame and graph["entry"] == "rwcb" and graph["platform"] == 2
                and graph["gate"] == "added" and graph["slot_published"]
                and (graph["slot"], graph["slot_serial"]) == (submit["slot"], submit["serial"]),
                "production graph does not match the native submit")
        trace = check_candidate(graph)
        expected.append((graph["slot"], graph["slot_serial"], trace["handle"]))
        stages = {row["stage"]: row for row in graph["bindings"]}
        normal, depth = (stages["trace"][key] for key in ("normal", "depth"))
        physical = {row["handle"]: row for row in graph["resources"]}
        require(normal != depth and physical[normal]["shape"][:2] == physical[depth]["shape"][:2] == graph["render"],
                "graph did not consume the resized physical G-buffer")
        require(trace["shape"][:2] == [d // 2 for d in graph["render"]],
                "Trace extent did not follow the physical G-buffer")
        filt = graph["held_filter"]
        require(physical[filt]["shape"][:2] == graph["render"], "Filter extent did not follow the physical G-buffer")
        current = (normal, depth, *graph["render"])
        sources = consumer_sources(graph, previous_filter)
        if frame in switches:
            row = switches[frame]
            require((row["normal"], row["depth"], row["width"], row["height"]) == current
                    and row["slot"] == graph["slot"] and current != previous_gbuffer
                    and normal != previous_gbuffer[0] and depth != previous_gbuffer[1]
                    and filt != previous_filter and sources.get("deferred") == "fallback",
                    "resize reused stale attachments or sampled the previous Filter")
            retired_filters.append(previous_filter)
        elif frame:
            require(current == previous_gbuffer and filt == previous_filter,
                    "G-buffer or Filter replaced outside a witnessed swap")
        else:
            initial_gbuffer = current
        copies = [row for row in graph["copies"] if row["name"] in {TRACE, FILTER}]
        if copies:
            require(capture_root is not None and len(copies) == 2, "unexpected or incomplete resize capture")
            captures[str(frame)] = capture_payloads(capture_root, graph, copies)
        previous_gbuffer, previous_filter = current, filt
    require(previous_gbuffer == initial_gbuffer, "original G-buffer was not restored")
    require(bool(captures) == (capture_root is not None), "capture evidence mismatch")
    lifetime = check_lifetime(log, expected)
    released = {int(value) for value in re.findall(r"event=release graph=\S+ object=(\d+) ", content)}
    require(lifetime["max_pending"] >= 3 and lifetime["max_pending_at_retirement"] >= 2
            and set(retired_filters) <= released, "old Filters were not safely released after overlapping submissions")
    return {"schema": 1, "frames": len(graphs), "switches": list(switches.values()), "lifetime": lifetime,
            "retired_filters": retired_filters, "captures": captures}



def graph_cpu_window(content, start_frame, frames):
    """Read one wall-clock compile/encode pair per completed production frame."""
    require(start_frame >= 0 and frames > 0, "invalid graph CPU sample window")
    expected = range(start_frame, start_frame + frames)
    records = {}
    for line in content.splitlines():
        tag = "[RG_CPU_TIMING] "
        if tag not in line:
            continue
        payload = line.split(tag, 1)[1]
        row = re.fullmatch(
            r"frame=(\d+) compile_count=(\d+) encode_count=(\d+) compile_ns=(\d+) encode_ns=(\d+) "
            r"compile_thread_ns=(-?\d+) encode_thread_ns=(-?\d+)", payload)
        require(row is not None, "malformed graph CPU timing record")
        frame, compile_count, encode_count, compile_ns, encode_ns, _, _ = map(int, row.groups())
        if frame not in expected:
            continue
        require(frame not in records and compile_count == encode_count == 1 and compile_ns > 0 and encode_ns > 0,
                f"invalid compile or encode receipt on frame {frame}")
        records[frame] = (compile_ns + encode_ns) / 1_000_000
    require(len(records) == frames, f"graph CPU window has {len(records)}/{frames} frames")
    ordered = sorted(records.values())
    return {"samples": frames, "median": median(ordered), "p95": ordered[(95 * frames + 99) // 100 - 1],
            "p99": ordered[(99 * frames + 99) // 100 - 1], "worst": ordered[-1]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    fixtures = sub.add_parser("fixtures")
    fixtures.add_argument("baseline", type=Path)
    fixtures.add_argument("candidate", type=Path)
    fixtures.add_argument("--prefix-a", required=True)
    fixtures.add_argument("--prefix-b", required=True)
    prod = sub.add_parser("replay")
    prod.add_argument("graph", type=Path)
    prod.add_argument("--candidate", action="store_true")
    prod.add_argument("--entry", choices=("render", "rwcb"))
    prod.add_argument("--require-capture", action="store_true")
    prod.add_argument("--capture-root", type=Path)
    prod.add_argument("--run-log", type=Path, help="Required for candidate graphics completion receipts")
    switch = sub.add_parser("switch")
    switch.add_argument("graph", type=Path)
    switch.add_argument("--run-log", type=Path, required=True)
    switch.add_argument("--capture-root", type=Path, required=True)
    pressure = sub.add_parser("gbuffer-pressure")
    pressure.add_argument("graph", type=Path)
    pressure.add_argument("--run-log", type=Path, required=True)
    pressure.add_argument("--capture-root", type=Path)
    cpu = sub.add_parser("cpu-window")
    cpu.add_argument("run_log", type=Path)
    cpu.add_argument("--start-frame", type=int, required=True)
    cpu.add_argument("--frames", type=int, required=True)
    args = parser.parse_args()
    try:
        if args.command == "fixtures":
            result = check_fixture(args.baseline, args.candidate, args.prefix_a, args.prefix_b)
        elif args.command == "switch":
            result = check_switch(args.graph, args.run_log, args.capture_root)
        elif args.command == "gbuffer-pressure":
            result = check_gbuffer_pressure(args.graph, args.run_log, args.capture_root)
        elif args.command == "cpu-window":
            result = graph_cpu_window(check_validation(args.run_log), args.start_frame, args.frames)
        else:
            result = replay(args.graph, args.candidate, args.entry, args.require_capture, args.capture_root, args.run_log)
    except (ValueError, KeyError, TypeError, StopIteration, OSError) as exc:
        parser.exit(1, f"P3 evidence rejected: {exc}\n")
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
