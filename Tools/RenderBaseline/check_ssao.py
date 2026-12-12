"""Offline audit for the P0 pass-level SSAO fixture. Never launches a GPU.
Pass a complete combined stdout/stderr log from one process, its exit code, and
optionally a dump prefix. GPU timestamps remain diagnostic and may be unavailable.
"""
import argparse
import hashlib
import json
import math
from pathlib import Path
import re
import struct
import sys

STAGES = ("trace", "filter")
CASES = ("cold_off", "flat", "cavity", "cavity", "cavity", "hot_off", "restored")
MASK = (1 << 64) - 1


def require(condition, what):
    if not condition:
        raise ValueError(what)


def decimal(value, what):
    require(isinstance(value, str) and re.fullmatch(r"0|[1-9][0-9]{0,19}", value)
            and int(value) <= MASK, what)
    return int(value)


def natural(value, what, minimum=0):
    require(type(value) is int and minimum <= value <= MASK, what)
    return value


def number(value, what):
    require(type(value) in (int, float) and math.isfinite(value), what)
    return value


def unique_keys(pairs):
    value = dict(pairs)
    require(len(value) == len(pairs), "duplicate JSON key")
    return value


def fnv(data):
    digest = 14695981039346656037
    for byte in data:
        digest = ((digest ^ byte) * 1099511628211) & MASK
    return str(digest)


def read_dump(row, stage, prefix):
    payload = Path(f"{prefix}-{row['side']}-{stage}.r16f").read_bytes()
    extent = row[stage]["side"]
    require(len(payload) == 2 * extent**2 and fnv(payload) == row[stage+"_hash"], stage+" payload")
    pixels = struct.unpack(f"<{extent**2}e", payload)
    require(all(0.09991455078125 <= p <= 1.0 for p in pixels)
            and all(p == 1.0 for p in pixels[:extent**2//8]), stage+" invalid AO or sky")
    roi = range(extent//2-extent//32+1, extent//2+extent//32)
    mean = sum(pixels[y*extent+x] for y in roi for x in roi) / len(roi)**2
    require(math.isclose(mean, row[stage+"_center"], abs_tol=1e-6)
            and sum(p < 0.99 for p in pixels) == row[stage+"_darker"], stage+" ROI/dark count")
    return hashlib.sha256(payload).hexdigest()


def gpu_valid(row, stage):
    q = row[stage+"_gpu"]
    bits, period = natural(row["timestamp_bits"], "bits"), number(row["period_ns"], "period")
    require(row["gpu_source"] == "bottom_of_pipe" and bits <= 64, "timestamp source")
    begin, end = decimal(q["start"], "query start"), decimal(q["end"], "query end")
    require(natural(q["available"], "available") <= 1 and type(q["vk_result"]) is int, "query result")
    if q["status"] != "ok":
        require(q["status"] in ("unsupported", "invalid_sample") and q["ms"] is None
                and isinstance(q["reason"], str) and q["reason"], "invalid clock must have null ms")
        return False
    mask = (1 << bits) - 1
    elapsed_ns = ((end & mask) - (begin & mask)) * period
    bound = row["submit_through_fence_ns"]
    require(q["available"] and q["vk_result"] == 0 and bits and period > 0
            and 0 < elapsed_ns <= bound * 1.00002 < (1 << bits)*period
            and math.isclose(number(q["ms"], "GPU ms"), elapsed_ns*1e-6, rel_tol=2e-5),
            stage+" unverified GPU duration")
    return True


def check_storage(row):
    blocks = {}
    for stage in STAGES:
        t = row[stage]
        extent = row["side"] // (2 if stage == "trace" else 1)
        require(decimal(t["handle"], "handle") < MASK and decimal(t["image"], "image") > 0
                and decimal(t["block"], "block") > 0, "invalid handle")
        require(t["format"] == "R16F" and natural(t["side"], "extent") == extent
                and natural(t["logical_bytes"], "logical bytes") == 2*extent**2, stage+" texture")
        natural(t["memory_type"], "VMA memory type")
        size = natural(t["allocation_bytes"], "allocation bytes", t["logical_bytes"])
        block = natural(t["block_bytes"], "block bytes", size)
        align = natural(t["alignment"], "alignment", 1)
        offset = natural(t["offset"], "offset")
        require(offset % align == 0 and offset + size <= block, stage+" allocation range")
        require(blocks.setdefault(t["block"], block) == block, "conflicting VkDeviceMemory sizes")
    a, b = row["trace"], row["filter"]
    require(a["image"] != b["image"] and a["handle"] != b["handle"], "shared image")
    if a["block"] == b["block"]:
        require(a["memory_type"] == b["memory_type"] and
                (a["offset"] + a["allocation_bytes"] <= b["offset"] or
                 b["offset"] + b["allocation_bytes"] <= a["offset"]), "overlapping ranges")
    require(natural(row["unique_backing_bytes"], "unique blocks") == sum(blocks.values())
            <= row["vma_block_bytes"] and a["allocation_bytes"] + b["allocation_bytes"] <= row["vma_bytes"],
            "allocation and block accounting")


def check(log, exit_code, adapter, prefix=None):
    require(exit_code == 0, "process failed")
    require(not re.search(r"validation error|VUID-|VK_ERROR_|device[_ ]lost|GPU fault|"
                          r"segmentation fault|assertion failed|\[Vulkan\]\s*\[ERROR\]", log, re.I),
            "error or validation diagnostic")
    require(re.findall(r"Picked physical device: ([^\r\n]+)", log) == [adapter] and
            not re.search(r"llvmpipe|swiftshader|lavapipe|software|basic render", adapter, re.I),
            "expected one matching hardware adapter")
    driver = re.findall(r"\[VulkanDevice\] Driver: (driver_id=\d+ api_version=\d+ driver_version=\d+ "
                        r"vendor_id=\d+ device_id=\d+[^\r\n]*)", log)
    require(len(driver) == 1 and log.count("[VulkanDevice] Initialized with validation layers enabled.") == 1
            and log.count("[P0SSAODevice] hardware=1 directions=6 samples=3 kernel=2") == 1, "device/config")
    require(log.count("SSAO_SignalControls...") == log.count("SSAO_Baseline...") == 1 and
            re.search(r"通过: 2 \(100(?:\.0+)?%\)", log) and "所有测试都通过了!" in log, "test terminal")
    events = re.findall(r"\[P0SSAO(Drain)?\] ([^\r\n]+)", log)
    require(len(events) == 24 and log.count("[P0SSAO]") == 21 and log.count("[P0SSAODrain]") == 3,
            "expected 21 rows and 3 drain markers")
    payloads, digests, samples, generations = {}, {}, dict.fromkeys(STAGES, 0), []
    for gen, side in enumerate((256, 128, 256)):
        rows = []
        for i, case in enumerate(CASES):
            drain, data = events[gen*8+i]
            require(not drain, "premature drain")
            row = json.loads(data, object_pairs_hook=unique_keys)
            rows.append(row)
            slot = (0,0,0,1,2,0,0)[i]
            active = i not in (0,5)
            require(row["case"] == case, "case order")
            for k, expected in dict(generation=gen, side=side, slot=slot, passes=int(active),
                                    dispatches=2*active, pool_objects=0, init_textures=2*(i==1),
                                    init_buffers=9*(i==1), texture_creates=0, buffer_creates=0).items():
                require(natural(row[k], k) == expected, f"{gen}/{case}: {k}")
            for k in ("compile_ns", "encode_ns", "submit_through_fence_ns", "vma_allocations",
                      "vma_bytes", "vma_block_bytes"):
                natural(row[k], k, 0 if k in ("compile_ns", "encode_ns") else 1)
            require(row["vma_bytes"] <= row["vma_block_bytes"], "VMA bytes")
            if i:
                check_storage(row)
                require(all(row[k] == rows[1][k] for k in STAGES), "unexpected texture recreation")
            if not active:
                require(row["retained"] is bool(i) and not any(k.startswith(("trace_", "filter_")) for k in row)
                        and (i or all(k not in row for k in (*STAGES, "unique_backing_bytes"))), "off evidence")
                continue
            require(natural(row["rg_imported_writes"], "RG writes") == 2 and
                    row["rg_first_last"] == "LumenSSAO" and row["trace_sampled_by_filter"] is True, "RG edge")
            for stage in STAGES:
                samples[stage] += int(gpu_valid(row, stage))
                mean = number(row[stage+"_center"], "ROI")
                dark = natural(row[stage+"_darker"], "dark pixels")
                require(0.0999 <= mean <= 1 and dark <= row[stage]["side"]**2 and
                        (mean > .995 if case == "flat" else mean < .98 and dark), stage+" control")
                require(decimal(row[stage+"_set"], "set") < MASK, "invalid descriptor set")
                digest = row[stage+"_hash"]
                decimal(digest, "checksum")
                key = f"{side}-{stage}-{'flat' if i == 1 else 'cavity'}"
                require(digests.setdefault(key, digest) == digest, "slot or restored hash changed")
                if i == 2 and gen < 2 and prefix is not None:
                    payloads[key] = read_dump(row, stage, prefix)
            require(row["trace_set"] != row["filter_set"], "shared trace/filter descriptor set")
        for stage in STAGES:
            sets = [rows[i][stage+"_set"] for i in (1,2,3,4,6)]
            require(sets[0] == sets[1] == sets[4] and len(set(sets)) == 3, "descriptor slots")
            require(rows[1][stage+"_hash"] != rows[2][stage+"_hash"], "control checksum")
        drain, data = events[gen*8+7]
        flow = re.fullmatch(rf"generation={gen} live_bytes=(\d+) retained_block_bytes=(\d+)\s*", data)
        require(drain and flow and int(flow[1]) <= int(flow[2]), "drain")
        generations.append(dict(side=side, live_after_drain=int(flow[1]), retained_blocks_after_drain=int(flow[2]),
                                output_allocated_bytes=sum(rows[1][stage]["allocation_bytes"] for stage in STAGES),
                                shared_or_dedicated_blocks_bytes=rows[1]["unique_backing_bytes"]))
    require(len({g["live_after_drain"] for g in generations}) == 1, "VMA live bytes drift")
    return dict(scope="P0 Vulkan isolated serial pass, instrumented", adapter=adapter, driver=driver[0],
                functional_complete=True, dump_sha256=payloads, fnv1a64=digests, extents=generations,
                diagnostic_query_samples=samples, all_queries_readable=all(n == 15 for n in samples.values()))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("log", type=Path)
    parser.add_argument("--exit-code", required=True, type=int)
    parser.add_argument("--adapter", required=True)
    parser.add_argument("--dump-prefix", type=Path)
    args = parser.parse_args()
    try:
        data = args.log.read_bytes()
        result = check(data.decode("utf-8"), args.exit_code, args.adapter, args.dump_prefix)
        print(json.dumps(dict(result, log_sha256=hashlib.sha256(data).hexdigest()), indent=2))
    except (ValueError, OSError, KeyError, TypeError, OverflowError) as exc:
        print(f"SSAO evidence rejected: {exc}", file=sys.stderr)
        sys.exit(1)
