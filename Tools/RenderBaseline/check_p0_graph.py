"""Validate a single opt-in native StandardRenderPipeline recording, offline.
A submit receipt is not a GPU completion receipt. Only a matching capture.json
and payloads can establish successful diagnostic readback.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

INVALID = (1 << 64) - 1
PLATFORMS = {"d3d12": 1, "vulkan": 2, "metal": 3}
IMPORTED, OUTPUT, TRANSIENT = 1, 2, 4
TEXTURE, BUFFER, R16F, SRV, UAV = 1, 2, 9, 9, 13


def require(condition, message):
    if not condition:
        raise ValueError(message)


def integer(n, what, low=0, high=INVALID):
    require(type(n) is int and low <= n <= high, what)
    return n


def handle(n):
    return integer(n, "invalid handle", high=INVALID-1)


def unique(pairs):
    out = dict(pairs)
    require(len(out) == len(pairs), "duplicate key")
    return out


def logical(resource):
    kind = resource["kind"]
    if kind == BUFFER and "buffer_bytes" in resource:
        return integer(resource["buffer_bytes"], "buffer bytes") or None
    if kind != TEXTURE or "shape" not in resource:
        return None
    w, h, d, mips, layers = [integer(v, "shape") for v in resource["shape"]]
    bpp = integer(resource["pixel_bytes"], "pixel size")
    if not (w and h and d and 1 <= mips <= 32 and layers and bpp):
        return None
    return bpp * layers * sum(max(1, w >> m)*max(1, h >> m)*max(1, d >> m) for m in range(mips))


def memory(resource):
    native = resource["native"]
    if native is None:
        return None
    if resource["kind"] == TEXTURE:
        integer(native["object"], "native identity", 1)
    else:
        require(native["object"] is None, "unsupported native buffer identity")
        integer(native["allocation"], "allocation identity", 1)
    if "block" not in native:
        return None
    integer(native["block"], "block", 1)
    size = integer(native["bytes"], "allocation", 1)
    alignment = native["alignment"]
    if resource["kind"] == TEXTURE:
        integer(alignment, "alignment", 1)
    else:
        require(alignment is None, "unsupported native buffer alignment")
    offset = integer(native["offset"], "offset")
    integer(native["memory_type"], "memory type")
    require((alignment is None or offset % alignment == 0) and offset + size <= integer(native["block_bytes"], "block bytes", 1),
            "allocation range")
    return native


def identity(row):
    return integer(row["kind"], "pool class", 1, 2), handle(row["handle"])


def replay_pool(graph, resources, previous):
    pool, blocks, ranges = {}, {}, {}
    allocated = known = unknown = 0
    for p in graph["pool"]:
        key = identity(p)
        require(key not in pool, "duplicate pool object")
        pool[key] = p
        known += logical(p) or 0
        data = memory(p)
        if not data:
            unknown += 1
            continue
        block, size = data["block"], data["block_bytes"]
        require(blocks.setdefault(block, (size, data["memory_type"])) == (size, data["memory_type"]), "block conflict")
        start, end = data["offset"], data["offset"] + data["bytes"]
        for a, b in ranges.setdefault(block, []):
            require(end <= a or b <= start, "overlapping object allocations")
        ranges[block].append((start, end))
        allocated += data["bytes"]
    seen = set(previous)
    for key in graph["evicted"]:
        require(tuple(key) in seen, "missing or repeated eviction")
        seen.remove(tuple(key))
    for key in seen:
        require(key in pool, "lost pool object")
        a, b = previous[key]["native"], pool[key]["native"]
        require((a is None) == (b is None), "inconsistent native coverage")
        if a and b:
            require(a["object"] == b["object"] and a.get("allocation") == b.get("allocation"),
                    "object changed without retirement")
    scheduled, released, hits = set(), {}, 0
    for rid, reuse in graph["assignments"]:
        resource = resources[rid]
        key = identity(resource)
        require(key in pool and rid not in scheduled and resource["first"] > released.get(key, 0),
                "missing assignment or overlapping lifetime")
        require(integer(reuse, "reuse", 0, 1) == int(key in seen), "inconsistent pool hit")
        require((resource["flags"] & TRANSIENT) and not resource["flags"] & IMPORTED, "nontransient pooled")
        require(resource["native"] == pool[key]["native"] and logical(resource) == logical(pool[key]),
                "physical assignment mismatch")
        require(pool[key]["last_used"] == graph["graph_frame"], "wrong pool age")
        released[key] = resource["last"]
        scheduled.add(rid)
        seen.add(key)
        hits += reuse
    require(seen == set(pool), "unexplained pool growth")
    require(scheduled == {i for i, row in resources.items() if row["flags"] & TRANSIENT and row["first"]},
            "missing transient")
    return pool, dict(objects=len(pool), hits=hits, creates=len(scheduled)-hits, evictions=len(graph["evicted"]),
                      logical_known_bytes=known, unknown_logical=sum(logical(p) is None for p in pool.values()),
                      known_allocation_bytes=allocated, unknown_allocations=unknown,
                      unique_referenced_block_bytes=sum(v[0] for v in blocks.values()) if blocks else None)


def verify_graph(g):
    passes = g["passes"]
    resources = {r["id"]: r for r in g["resources"]}
    require(passes and list(resources) == list(range(1, len(g["resources"])+1)), "resource sequence")
    uses = {rid: [] for rid in resources}
    for i, p in enumerate(passes, 1):
        require(p["name"] and isinstance(p["name"], str), "pass name")
        for rid, state in p["read"] + p["write"]:
            integer(state, "declared state", 0, 19)
            uses[rid].append(i)
        for _, before, after in p["pre_barriers"]:
            integer(before, "barrier source", 0, 19)
            integer(after, "barrier dest", 0, 19)
    live, transient, exports = [0]*len(passes), [0]*len(passes), []
    missing = 0
    for rid, row in resources.items():
        interval = uses[rid]
        first, last = (interval[0], interval[-1]) if interval else (0, 0)
        require((first, last) == (row["first"], row["last"]), "incorrect access interval")
        if not interval:
            continue
        if row["flags"] & OUTPUT:
            exports.append(rid)
        memory(row)
        size = logical(row)
        if size is None:
            missing += 1
            continue
        for i in range(first-1, last):
            live[i] += size
            if row["flags"] & TRANSIENT:
                transient[i] += size
    return resources, dict(declared_known_peak_bytes=max(live), transient_known_peak_bytes=max(transient),
                           unknown_active_resources=missing, marked_output_ids=exports)


def ssao(g, resources, previous):
    stages = {}
    expected = {"deferred": ("DeferredLighting", 7), "fusion": ("FusionIndirect", 4),
                "trace": ("LumenSSAO", 2), "filter": ("LumenSSAO", 3)}
    for b in g["bindings"]:
        name = b["stage"]
        pass_name, binding = expected[name]
        require(name not in stages and b["binding"] == binding and
                g["passes"][integer(b["pass"], "pass", 1, len(g["passes"]))-1]["name"] == pass_name,
                "unexpected binding")
        handle(b["set"])
        handle(b["texture"])
        integer(b["slot"], "descriptor slot", 0, 2)
        stages[name] = b
    require("deferred" in stages, "expected real GBuffer/Deferred draw")
    gate = g["gate"]
    count = sum(p["name"] == "LumenSSAO" for p in g["passes"])
    if gate != "added":
        require(gate in ("disabled", "not_needed") and g["enabled"] == int(gate == "not_needed"),
                "unreached or uninitialized SSAO")
        require(not count and not g["map_mask"] and not g["ssao_barriers"] and
                not ({"trace", "filter"} & stages.keys()), "unexpected SSAO work")
        require(all(b["texture"] != g["held_filter"] for b in stages.values()), "skipped filter still bound")
        return dict(gate=gate)
    require(g["enabled"] == 1 and count == 1 and g["map_mask"] == 7, "SSAO activation or map failure")
    a, b = stages["trace"], stages["filter"]
    index = a["pass"]
    require(index == b["pass"] and a["slot"] == b["slot"] and a["set"] != b["set"] and
            list(stages).index("trace") < list(stages).index("filter"), "SSAO order or sets")
    require(a["texture"] == b["source"] != b["texture"] == g["held_filter"] and
            a["source"] == INVALID and a["globals"] == b["globals"] and
            len({handle(a["params"]), handle(b["params"]), handle(a["globals"])}) == 3, "descriptor data")
    require(g["ssao_barriers"] == [[a["texture"], UAV, SRV], [b["texture"], UAV, SRV]], "manual transitions")
    p = g["passes"][index-1]
    require(len(p["write"]) == 2 and len(p["read"]) == 2, "SSAO graph shape")
    images = []
    for label, stage, (rid, state) in zip(("Trace", "Filter"), (a, b), p["write"]):
        row = resources[rid]
        require(row["name"] == "LumenSSAO_"+label and row["flags"] & IMPORTED and row["kind"] == TEXTURE
                and row["format"] == R16F and row["resolved"] and row["pixel_bytes"] == 2 and state == UAV
                and stage["texture"] == row["handle"] and logical(row), "R16F export")
        if g["platform"] == PLATFORMS["vulkan"]:
            require(memory(row) and row["native"]["bytes"] >= logical(row), "missing SSAO VMA allocation")
        require(stage["groups"] == [(x+7)//8 for x in row["shape"][:2]], "dispatch extent")
        images.append(row)
    trace, filtered = images
    require(trace["shape"][:2] == [v//2 for v in filtered["shape"][:2]], "half resolution")
    if memory(trace) and memory(filtered):
        x, y = trace["native"], filtered["native"]
        require(x["object"] != y["object"] and (x["block"] != y["block"] or
                x["offset"] + x["bytes"] <= y["offset"] or y["offset"] + y["bytes"] <= x["offset"]),
                "SSAO allocation overlap")
    sources = []
    for key, (rid, state) in zip(("normal", "depth"), p["read"]):
        row = resources[rid]
        require(state == SRV and handle(row["handle"]) == a[key] == b[key] and row["resolved"], "GBuffer binding")
        sources.append(row["shape"][:2])
    d = stages["deferred"]
    require(d["texture"] == filtered["handle"] and
            (d["pass"] < index if g["entry"] == "rwcb" else d["pass"] > index), "Deferred ordering")
    prior = d["pass"] < index
    same = (previous and previous.get("filter_handle") == filtered["handle"] and
            previous.get("filter") == filtered["shape"][:2])
    readers = [v["pass"] for k, v in stages.items()
               if k in ("deferred", "fusion") and v["texture"] == filtered["handle"]]
    first, last = min(filtered["first"], *readers), max(filtered["last"], *readers)
    return dict(gate=gate, trace=trace["shape"][:2], filter=filtered["shape"][:2], source_extents=sources,
                directions=integer(g["directions"], "directions", 1), samples=integer(g["samples"], "samples", 1),
                kernel=integer(g["kernel"], "kernel"),
                filter_handle=filtered["handle"], descriptor_slot=a["slot"], descriptor_slot_matches_host=a["slot"] == g["slot"],
                declared=[filtered["first"], filtered["last"]], with_observed_bindings=[first, last],
                export_bytes=logical(filtered), extra_interval_bytes=logical(filtered) if
                first < filtered["first"] or last > filtered["last"] else 0,
                deferred_input=("prior_submission_same_handle" if same else "prior_contents_unknown") if prior else "current_recording",
                fusion_input=("filter" if stages["fusion"]["texture"] == filtered["handle"] else "fallback")
                if "fusion" in stages else "absent")


def diagnostic(g, root):
    ordinal = g["capture_ordinal"]
    if not ordinal:
        require(not g["copies"], "unexpected debug copy")
        return dict(staging_bytes=0)
    require(root is not None and g["gate"] == "added", "missing debug capture root or SSAO")
    folder = root / f"frame-{ordinal}"
    doc = json.loads((folder/"capture.json").read_bytes(), object_pairs_hook=unique)
    require(doc["complete"] is True and doc["completion_checked"] is True and doc["ordinal"] == ordinal
            and doc["engine_frame"] == g["frame"], "debug capture incomplete")
    copies = [v for v in g["copies"] if v["pass"] == "LumenSSAO"]
    rows = [v for v in doc["resources"] if v["pass"] == "LumenSSAO"]
    require(len(rows) == len(copies) == 2 and {x["name"] for x in copies} == {"LumenSSAO_Trace", "LumenSSAO_Filter"},
            "need both debug outputs")
    checksums = {}
    for item, row in zip(copies, rows):
        resource = g["resources"][integer(item["id"], "debug id", 1, len(g["resources"]))-1]
        require(item["status"] == "pending" and row["status"] == "captured" and
                item["name"] == row["name"] == resource["name"] and item["id"] == row["index"] and
                item["version"] == row["version"] == resource["version"] and
                item["source"] == row["physical"] == resource["handle"] and
                0 < item["bytes"] == row["bytes"] == logical(resource) <= item["staging_bytes"], "copy identity")
        handle(item["staging"])
        require(re.fullmatch(r"pass-\d+-resource-\d+-v\d+\.raw", row["file"]), "capture file")
        data = (folder/row["file"]).read_bytes()
        require(len(data) == item["bytes"], "short readback")
        checksums[item["name"]] = hashlib.sha256(data).hexdigest()
    return dict(staging_bytes=sum(x["staging_bytes"] for x in copies), sha256=checksums)


def check(events, frames, entry, platform, expected, capture_root=None, require_resize=False):
    require(frames > 0 and len(events) == 2 * frames, "incomplete graph/submit sequence")
    rows, pool, serials = [], {}, {}
    previous = None
    active, observed_sizes, changes = 0, [], []
    for n in range(frames):
        g, s = events[n*2:n*2+2]
        require(g["schema"] == 1 and g["event"] == "graph" and s["event"] == "submit" and
                g["seq"] == s["seq"] == n+1 and g["entry"] == entry and g["platform"] == PLATFORMS[platform]
                and s["slot"] == integer(g["slot"], "host slot", 0, 2) and s["submitted"] == 1, "recording identity")
        if n:
            require(g["frame"] == previous["frame"] + 1 and g["graph_frame"] == previous["graph_frame"] + 1,
                    "frame gap or unexpected graph reset")
        if entry == "rwcb":
            handle(s["fence"])
            require(g["slot_published"] == 1 and g["slot_serial"] > serials.get(g["slot"], 0),
                    "missing/repeated frame slot witness")
            serials[g["slot"]] = g["slot_serial"]
        resources, peaks = verify_graph(g)
        pool, usage = replay_pool(g, resources, pool)
        ao = ssao(g, resources, rows[-1]["ssao"] if rows else None)
        if ao["gate"] == "added":
            active += 1
            if observed_sizes and ao["filter"] != observed_sizes[-1]:
                changes.append(g["frame"])
            observed_sizes.append(ao["filter"])
        rows.append(dict(frame=g["frame"], slot=g["slot"], slot_published=g["slot_published"],
                         compile_ns=integer(g["compile_ns"], "compile_ns"), encode_ns=integer(g["encode_ns"], "encode_ns"),
                         viewport_changed=g["viewport_changed"], render=g["render"], target=g["target"],
                         pool=usage, ssao=ao, diagnostic=diagnostic(g, capture_root), **peaks))
        previous = g
    gates = {row["ssao"]["gate"] for row in rows}
    require((expected == "active" and active == frames) or (expected == "mixed" and 0 < active < frames) or
            (expected in ("disabled", "not_needed") and gates == {expected}), "unexpected SSAO coverage")
    if capture_root is not None:
        require(any(r["diagnostic"]["staging_bytes"] for r in rows), "no completed dual readback")
    if require_resize:
        require(changes and all(r["render"] == r["ssao"]["filter"] and
                all(extent == r["render"] for extent in r["ssao"]["source_extents"]) for r in rows
                if r["ssao"]["gate"] == "added"), "viewport change without a matching physical resize")
    return dict(scope="instrumented native RG recording and submitted commands", platform=platform,
                entry=entry, active_frames=active, observed_filter_size_changes=changes,
                peak_known_logical_bytes=max(r["declared_known_peak_bytes"] for r in rows),
                peak_pool_objects=max(r["pool"]["objects"] for r in rows),
                peak_known_pool_allocation_bytes=max(r["pool"]["known_allocation_bytes"] for r in rows),
                frames=rows)


def vulkan_run(log, adapter, frames):
    require(adapter and not re.search(r"swiftshader|lavapipe|llvmpipe|software", adapter, re.I),
            "expected a physical adapter")
    require(re.findall(r"\[VulkanDevice\] Picked physical device: ([^\r\n]+)", log) == [adapter] and
            log.count("[VulkanDevice] Debug messenger initialized.") == 1 and
            log.count("[VulkanDevice] Initialized with validation layers enabled.") == 1 and
            not re.search(r"validation disabled|debug messenger setup failed|validation requested but|"
                          r"\[Vulkan validation\]\s+ERROR|device (?:lost|removed|hung)", log, re.I),
            "unverified Vulkan device or validation layer")
    driver = re.findall(r"\[VulkanDevice\] Driver: ([^\r\n]+)", log)
    require(len(driver) == 1 and re.search(r"\bdriver_version=[1-9]\d*\b", driver[0]),
            "expected driver identity")
    drain = f"[P0GraphDrain] submitted_frames={frames} idle=1 platform=2"
    require(log.count("[P0GraphDrain]") == 1 and log.count(drain) == 1 and
            re.findall(r"clean exit at frame (\d+)", log) == [str(frames)] and
            log.index(drain) < log.index("clean exit at frame"), "missing final device drain")
    return dict(adapter=adapter, driver=driver[0], validation_enabled=True, device_drain=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("trace", type=Path)
    p.add_argument("--log", type=Path, required=True)
    p.add_argument("--exit-code", type=int, required=True)
    p.add_argument("--entry", choices=("rwcb", "render"), required=True)
    p.add_argument("--platform", choices=PLATFORMS, required=True)
    p.add_argument("--frames", type=int, required=True)
    p.add_argument("--expected", choices=("active", "disabled", "not_needed", "mixed"), required=True)
    p.add_argument("--capture-root", type=Path)
    p.add_argument("--adapter", help="exact hardware adapter for the Vulkan Sponza host")
    p.add_argument("--require-resize", action="store_true")
    args = p.parse_args()
    try:
        log = args.log.read_bytes()
        require(log.strip() and args.exit_code == 0 and not re.search(rb"VUID-|validation error|VK_ERROR_|device[_ ](?:lost|hung|removed)|"
                 rb"GPU fault|D3D12 ERROR|assertion failed|\[P0Graph\]|\[LUMEN_COMPARE\] readback failed", log, re.I),
                "process or native diagnostic failed")
        trace = args.trace.read_bytes()
        events = [json.loads(line, object_pairs_hook=unique) for line in trace.splitlines()]
        report = check(events, args.frames, args.entry, args.platform, args.expected, args.capture_root, args.require_resize)
        if args.platform == "vulkan":
            report["vulkan"] = vulkan_run(log.decode("utf-8", errors="replace"), args.adapter, args.frames)
        print(json.dumps(dict(report, trace_sha256=hashlib.sha256(trace).hexdigest(),
                              log_sha256=hashlib.sha256(log).hexdigest()), indent=2))
    except (OSError, KeyError, ValueError, TypeError, IndexError, OverflowError) as error:
        print(f"P0 graph evidence rejected: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
