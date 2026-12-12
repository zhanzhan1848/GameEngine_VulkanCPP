"""Audit PRIMAL_P0_VT_REPLAY=1 TestVTSVTRuntime logs, including the known root alias."""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import sys

DWELL = 12
MAIN = ((2,0,1), (2,0,2), (2,2,2), (0,2,2), (2,2,2), (2,0,2), (0,2,2), (2,2,2), (2,0,1))
ALIAS = ((0,0,1), (3,3,1))
STORAGE = ("image", "block", "format", "side", "memory_type", "offset", "requirements", "alignment",
           "allocation_bytes", "block_bytes")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def unique(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "duplicate JSON key")
    return obj


def ordinal(value):
    require(type(value) is int and value >= 0, "invalid counter")
    return value


def decimal(value):
    require(isinstance(value, str) and re.fullmatch(r"[1-9][0-9]{0,19}", value)
            and int(value) < 1 << 64, "invalid object or FNV64")
    return value


def distribution(values):
    ordered = sorted(values)
    return {"count": len(values), **{f"p{q}": ordered[math.ceil(q*len(values)/100)-1] if ordered else None
                                    for q in (50, 95, 99)}}


def route(data, name, poses):
    alias = name == "alias"
    points = ["root", "low", "end", "released"] if alias else ["root", "low", "high", "end", "released"]
    allocations = [r for r in data if r["kind"] == "allocation"]
    rows = [r for r in data if r["kind"] == "sample"]
    require(len(rows) == len(poses)*DWELL and len(rows)+len(allocations) == len(data)
            and [a["point"] for a in allocations] == points, "incomplete route")
    expected_order = ["root"]
    for i in range(len(rows)):
        expected_order.append("sample")
        if i in (DWELL-1, 3*DWELL-1, len(rows)-1):
            expected_order.append("low" if i == DWELL-1 else "high" if i == 3*DWELL-1 else "end")
    require([r.get("point", r["kind"]) for r in data] == expected_order+["released"], "allocation order")
    base, water = {}, {}
    for a in allocations:
        for key in STORAGE:
            value = decimal(a[key]) if key in ("image", "block") else ordinal(a[key])
            require(base.setdefault(key, value) == value, "atlas storage changed")
        require(a["format"] in (62, 80) and a["side"] == 512 and a["alignment"] and
                not a["offset"] % a["alignment"] and a["allocation_bytes"] >= a["requirements"] >=
                512*512*(8 if a["format"] == 62 else 16)//16 and
                a["offset"] + a["allocation_bytes"] <= a["block_bytes"], "VMA allocation")
        used = ordinal(a["used"])
        require(ordinal(a["capacity"]) == 9 and ordinal(a["registered"]) == int(a["point"] != "released")
                and used == ordinal(a["resident"]) <= 9, "atlas counts")
        water[a["point"]] = dict(used=used, free_slots=9-used)
    expected = [1,2,3,0] if alias else [1,2,9,9,0]
    require([water[p]["used"] for p in points] == expected, "low/high/release occupancy")

    first_root = rows[0]["slots"][0]
    old, ever, seen, previous = {}, set(), set(), set()
    checksums, feedback, open_misses = {}, {}, {}
    misses, revisits, publications = [], [], []
    requests = hits = fallback = wrong = reloads = evictions = 0
    prior_end = 0
    for f, row in enumerate(rows):
        x, y, side = poses[f//DWELL]
        require(tuple(ordinal(row[k]) for k in ("frame","x","y","pages")) == (f,x,y,side), "trajectory")
        start, end = (ordinal(row[k]) for k in ("start_ns","readback_completed_ns"))
        require(prior_end <= start < end, "timestamp order")
        prior_end = end
        slots = row["slots"]
        require(len(slots) == 16 and all(type(s) is int and -1 <= s < 9 for s in slots), "slot range")
        assigned = [s for s in slots if s >= 0]
        require(first_root >= 0 and slots[0] >= 0 and len(set(assigned)) == len(assigned), "root or reused slot")
        replaced = slots[0] != first_root
        if replaced:
            require(alias and first_root not in assigned, "unexpected root overwrite")
        visible = {p: s for p, s in enumerate(slots) if s >= 0 and (p or replaced)}
        require(ordinal(row["used"]) == ordinal(row["resident"]) == len(visible)+1 <= 9 and
                ordinal(row["capacity"]) == 9, "CPU/GPU residency")
        if f:
            added, removed = visible.keys() - old.keys(), old.keys() - visible.keys()
            require(len(added) == rows[f-1]["uploads"] and len(removed) == rows[f-1]["evictions"] and
                    all(visible[p] == old[p] for p in visible.keys() & old.keys()), "unexplained PT change")
            reloads += len(ever & added)
            if added or removed:
                publications.append(dict(frame=f, published=sorted(added), reloaded=sorted(ever & added),
                                         evicted=sorted(removed), free_slots=9-len(assigned)-int(replaced)))
        else:
            require(not visible, "initial table is not root-only")
        old = visible
        ever.update(visible)
        pages = [(y+j)*4 + x+i for j in range(side) for i in range(side)]
        demand = sum(1 << p for p in pages)
        hit_mask = sum(1 << p for p in pages if p in visible)
        missing = demand ^ hit_mask
        require(ordinal(row["demand"]) == demand and ordinal(row["correct"]) == hit_mask and
                ordinal(row["root_pattern"]) == (0 if replaced else missing) and
                ordinal(row["wrong_page_zero"]) == (missing if replaced else 0), "GPU sampled wrong page")
        require(ordinal(row["feedback_processed"]) == len(pages) and ordinal(row["hits"]) == hit_mask.bit_count()
                and ordinal(row["uploads"]) <= 4 and ordinal(row["evictions"]) <= row["uploads"], "feedback counters")
        require(feedback.setdefault(demand, decimal(row["feedback_hash"])) == row["feedback_hash"]
                and isinstance(row["sample_hashes"], list) and len(row["sample_hashes"]) == len(pages),
                "feedback or samples")
        pending = ordinal(row["pending_counter"])
        if f % DWELL >= DWELL-2:
            require(not pending and not missing and not row["uploads"] and not row["evictions"], "unresolved visit")
        requests += len(pages)
        hits += row["hits"]
        fallback += row["root_pattern"].bit_count()
        wrong += row["wrong_page_zero"].bit_count()
        evictions += row["evictions"]
        for p, value in zip(pages, row["sample_hashes"]):
            decimal(value)
            if alias and p == 15:
                # Both control views sample the same 256x256 fractional UVs with
                # nearest filtering. The missing page must really return page 0,
                # and its own pixels must replace that payload on publication.
                page_zero = checksums.get("0@256")
                require(page_zero is not None and (value == page_zero) == (p not in visible),
                        "alias payload or recovery")
            if p not in visible:
                open_misses.setdefault(p, (f,start))
                continue
            key = f"{p}@{256//side}"
            require(checksums.setdefault(key, value) == value, "payload changed on revisit")
            if p in open_misses:
                launch, t = open_misses.pop(p)
                misses.append(dict(page=p, request_frame=launch, first_correct_frame=f,
                                   frames=f-launch, serial_ns=end-t))
            if p in seen and p not in previous and not any(
                    r["page"] == p and r["visit"] == f//DWELL for r in revisits):
                revisits.append(dict(visit=f//DWELL, page=p, first_correct_frame=f, frames=f%DWELL,
                                     serial_ns=end-rows[f-f%DWELL]["start_ns"]))
        if f % DWELL == DWELL-1:
            require(not open_misses, "unresolved miss")
            previous = set(pages)
            seen.update(previous)
    if alias:
        require(ever == {0,15} and wrong and not evictions and replaced, "missing independent alias witness")
    else:
        require(ever == set(range(16)) - {0,1,4,5} and reloads and evictions and not wrong and
                any(2 in r["reloaded"] for r in publications) and rows[-1]["correct"] == 1 << 2,
                "missing return after eviction")
    return dict(storage=base, occupancy=water, deduplicated_requests=requests, hits=hits, hit_rate=hits/requests,
                feedback_words=len(rows)*256*256, evictions=evictions, reloads=reloads, uploads_excluding_root=sum(r["uploads"] for r in rows),
                root_pattern_frames=sum(bool(r["root_pattern"]) for r in rows),
                root_pattern_page_frames=fallback, wrong_page_zero_frames=wrong, sampled_fnv64=checksums,
                publications=publications, misses=misses, revisits=revisits,
                miss_frames=distribution([e["frames"] for e in misses]),
                miss_serial_ns=distribution([e["serial_ns"] for e in misses]),
                revisit_frames=distribution([e["frames"] for e in revisits]),
                revisit_serial_ns=distribution([e["serial_ns"] for e in revisits]))


def check(log, code, adapter):
    require(code == 0 and log.count("P0FixedAtlasReplay...") == 1 and "所有测试都通过了!" in log and
            re.search(r"通过: 1 \(100(?:\.0+)?%\)", log) and not re.search(
                r"VUID-|validation error|VK_ERROR_|\bERROR\b|device[_ ]lost|GPU fault|TIMEOUT|assertion failed", log, re.I),
            "test, validation or GPU failure")
    require(log.count("[P0VTLimit]") == 1 and log.rfind("[P0VT]") < log.find("[P0VTLimit]") and
            re.findall(r"\[P0VTLimit\] ([^\r\n]*)", log) == ["known_alias_observed=1 full_correctness=0"],
            "alias control terminal")
    drivers = re.findall(r"\[VulkanDevice\] Driver: ([^\r\n]+)", log)
    require(re.findall(r"Picked physical device: ([^\r\n]+)", log) == [adapter] and
            not re.search(r"llvmpipe|lavapipe|swiftshader|software|basic render", adapter, re.I) and
            len(drivers) == 1 and re.search(r"driver_version=\d+ vendor_id=\d+ device_id=\d+", drivers[0]) and
            log.count("[VulkanDevice] Debug messenger initialized.") == 1 and
            log.count("[VulkanDevice] Initialized with validation layers enabled.") == 1, "hardware identity or validation")
    data = [json.loads(s, object_pairs_hook=unique) for s in re.findall(r"\[P0VT\] ([^\r\n]+)", log)]
    split = 1 + len(MAIN) * DWELL + 5
    total = split + len(ALIAS) * DWELL + 4
    require(len(data) == log.count("[P0VT]") == total and data[0]["kind"] == "input" and
            data[0]["rgba_hash"] == "13418476893006734117" and decimal(data[0]["vtex_hash"]), "input or record count")
    require([r["route"] for r in data[1:]] == ["main"]*(split-1) + ["alias"]*(total-split), "route order")
    require(ordinal(data[0]["device_type"]) in (1, 2) and all(
        re.findall(rf"\b{key}=(\d+)", drivers[0]) == [str(ordinal(data[0][key]))]
        for key in ("vendor_id", "device_id", "driver_version")), "device changed")
    return dict(scope="P0 Vulkan fixed atlas, serial UV replay with a cleared table",
                adapter=adapter, driver=drivers[0], input=data[0], main=route(data[1:split], "main", MAIN),
                alias_control=route(data[split:], "alias", ALIAS), status="known_alias_observed",
                full_correctness=False, p6_signed_off=False,
                unavailable=["physical_display_latency", "in_flight_overlap", "driver_residency",
                             "independent_physical_block_return", "production_camera_visibility"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("--adapter", required=True)
    parser.add_argument("--exit-code", required=True, type=int)
    args = parser.parse_args()
    try:
        raw = args.log.read_bytes()
        print(json.dumps(check(raw.decode("utf-8"), args.exit_code, args.adapter) |
                         {"log_sha256": hashlib.sha256(raw).hexdigest()}, indent=2))
    except (ValueError, KeyError, TypeError, IndexError, OSError) as e:
        sys.exit(f"VT replay rejected: {e}")
