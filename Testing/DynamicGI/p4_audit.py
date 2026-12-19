"""Decode WorldLight.Audit slices from a Vulkan LumenCompare frame.

PRIMAL_P4_LIGHT_AUDIT=1 selects the diagnostic shaders. Each active consumer
reports its own table and analytic candidate histogram. "shaded" records one
UID per light for which at least one worldLightSample succeeded, even for area
lights. Misses, history hits and mesh emitters do not invent analytic probes.
"""
import math
import struct


ROUTES = ("full", "in_grid", "overflow", "outside")
CONSUMERS = ("deferred", "surface", "bounce")


def _decode(words, expected):
    magic, count, queries, visible, readable = words[:5]
    header = 13 if magic == 0x574C4132 else 9
    stride = header + 2 * count
    if magic not in (0x574C4131, 0x574C4132) or len(words) != 272 + count + 16 * stride:
        raise ValueError("invalid world-light audit header or length")
    routes = dict(zip(ROUTES, words[5:9]))
    histogram = words[14:272]
    if sum(routes.values()) != queries or sum(histogram) != queries:
        raise ValueError("incomplete candidate query histogram")

    # Bin 257 aggregates all longer lists. WLG2 may merge global lights
    # with a full local slice, in which case the exact length is unknown.
    def percentile(q):
        target = math.ceil(q * queries)
        if not target:
            return None
        for n, frequency in enumerate(histogram):
            target -= frequency
            if target <= 0:
                if n == 257 and readable > visible and routes["in_grid"] and visible > 257:
                    return None
                return visible if n == 257 else n

    uids = list(words[272:272 + visible])
    if queries and (visible != count or readable < count or len(set(uids)) != count
                    or (expected is not None and uids != expected)):
        raise ValueError("truncated, duplicated or mismatched shader-visible light table")
    probes = []
    for offset in range(272 + count, len(words), stride):
        visits, x, y, path, route, n = words[offset:offset + 6]
        if not visits:
            continue
        if visits != 1 or route >= len(ROUTES) or n > visible:
            raise ValueError("ambiguous or invalid receiver probe")
        world = struct.unpack("<3f", struct.pack("<3I", *words[offset + 6:offset + 9]))
        entries = words[offset + header:offset + header + 2 * n]
        candidates, shaded = [], []
        previous = -1
        for uid, packed in zip(entries[::2], entries[1::2]):
            index = packed & 0x7fffffff
            if not previous < index < visible or uid != uids[index]:
                raise ValueError("incorrect or repeated candidate at receiver")
            previous = index
            candidates.append(uid)
            if packed >> 31:
                shaded.append(uid)
        if route != 1 and candidates != uids:
            raise ValueError("incomplete fallback traversal")
        probes.append(dict(x=x, y=y, path=path, world=world, route=ROUTES[route],
                           candidates=candidates, shaded=shaded))
        if header == 13:
            probes[-1]["linear_rgb"] = struct.unpack("<3f", struct.pack("<3I", *words[offset + 9:offset + 12]))
            probes[-1]["level"] = words[offset + 12]
    def visibility(i):
        carry = (words[12] >> (8*i)) & 255
        return (carry << 32) + words[9+i] if queries else None

    return dict(queries=queries, **routes, visible_count=visible if queries else None,
                readable_count=readable if queries else None, visible_uids=uids if queries else None,
                p50=percentile(.50), p95=percentile(.95), maximum=percentile(1),
                overflow_rate=routes["overflow"]/queries if queries else None,
                outside_rate=routes["outside"]/queries if queries else None,
                cached_or_projected=visibility(0), bvh_fallback=visibility(1), unknown_visibility=visibility(2),
                fallback_mask=words[13], probes=probes)


def read_audit(frame, visible_uids=None):
    """Read available consumers. A pass without a query has no visible UID sample."""
    result = {}
    for name in CONSUMERS:
        key = ("WorldLight.Audit", name)
        if key in frame.resources:
            size = frame.resources[key]["bytes"]
            result[name] = _decode(frame.read(*key, f"<{size // 4}I"), visible_uids)
    return result


def compare_audits(full, grid, *, allow_fallback=False, linear=None):
    """Compare actual shaded UIDs at common probes. Return matched counts for coverage."""
    matched = {}
    for name in CONSUMERS:
        a, b = full.get(name), grid.get(name)
        matched[name] = 0
        if not a or not b or not a["queries"] or not b["queries"]:
            continue
        if (a["visible_uids"] != b["visible_uids"] or a["full"] != a["queries"]
                or (b["full"] and not allow_fallback)):
            raise ValueError(f"{name} compared different tables or unexpected index paths")
        def receivers(data):
            return {(p["x"], p["y"], p["path"]): p for p in data["probes"]}
        reference, indexed = receivers(a), receivers(b)
        for key in reference.keys() & indexed.keys():
            # A pixel or path can hit different geometry in the two captures.
            if not all(math.isclose(a, b, abs_tol=1e-5) for a, b in
                       zip(reference[key]["world"], indexed[key]["world"])):
                continue
            if reference[key]["shaded"] != indexed[key]["shaded"]:
                raise ValueError(f"{name} shaded UID mismatch at {key}")
            if linear is not None and "linear_rgb" in reference[key] and "linear_rgb" in indexed[key]:
                samples = linear.setdefault(name, {"matched": 0, "max_relative": 0.0})
                for x, y in zip(reference[key]["linear_rgb"], indexed[key]["linear_rgb"]):
                    if not (math.isfinite(x) and math.isfinite(y)):
                        raise ValueError(f"{name} non-finite linear sample")
                    samples["max_relative"] = max(samples["max_relative"], abs(x-y)/max(.001, abs(x)))
                samples["matched"] += 1
            matched[name] += 1
    return matched
