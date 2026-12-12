"""Replay the 16-word records emitted only by the Vulkan P1 resolve diagnostic."""
from __future__ import annotations

import math
import struct

NAME = "tile-ema"
RECORD = struct.Struct("<5I11f")
# Binding 17 reserves the first 16 words for the existing lookup counters.
OFFSET = 16 * 4


def _float(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _half_values(value):
    """RNE and RTZ conversions of a non-negative shader value."""
    if not 0 <= value <= 65504:
        raise ValueError("invalid tile value for half storage")
    encoded = struct.pack("<e", value)
    nearest = struct.unpack("<e", encoded)[0]
    truncated = nearest
    if nearest > value:
        # Non-negative half encodings are ordered, including subnormals.
        lower = struct.unpack("<H", encoded)[0] - 1
        truncated = struct.unpack("<e", struct.pack("<H", lower))[0]
    return nearest, truncated


def _rounding(value, stored):
    nearest, truncated = _half_values(value)
    if stored == nearest:
        return "both" if nearest == truncated else "rne_only"
    if stored == truncated:
        return "rtz_only"
    raise ValueError("tile output matches neither RNE nor RTZ half storage")


def _matches_mix(result, incident, previous, weight):
    # GLSL mix may contract either multiply with the addition or lower to
    # x + (y-x)*a. Check the finite set of float32 results, not a colour epsilon.
    a, b = incident * (1 - weight), previous * weight
    delta = _float(previous - incident)
    return result in (_float(_float(a) + _float(b)), _float(a + _float(b)), _float(_float(a) + b),
                      _float(incident + weight * delta), _float(incident + _float(weight * delta)))


def check_frame(ticket, probes, stride, payload, output, previous):
    """Probes are in ROI order. The caller has pinned and compared the N-1 texture."""
    warm = previous is not None
    if (len(payload) != len(probes) * RECORD.size or len(output) != len(probes) * 8 or
            (warm and len(previous) != len(output))):
        raise ValueError(f"ticket {ticket}: incomplete tile EMA coverage")
    stats = dict(records=len(probes), estimates=0, cap_fetches=0, clamped_tiles=0,
                 carry_fetches=0, mix_fetches=0, distinct_mix=0,
                 rounding=dict(both=0, rne_only=0, rtz_only=0))
    for i, (probe, record) in enumerate(zip(probes, RECORD.iter_unpack(payload))):
        stamp, index, current, measured, flags, tw, cap = record[:7]
        raw, fetched, result = record[7:10], record[10:13], record[13:16]
        where = f"ticket {ticket}, probe {probe}"
        refreshed = probe % stride == (ticket - 1) % stride
        if (stamp != ticket or index != probe or measured > current or current > (32 if refreshed else 0)
                or tw != (_float(.9) if warm else 0.) or cap != .5):
            raise ValueError(f"{where}: wrong clock, location, ray counts or resolve constants")
        if not all(math.isfinite(v) and v >= 0 for v in raw + result):
            raise ValueError(f"{where}: invalid incident or tile radiance")
        estimate = refreshed and current == 32 and measured >= 4
        if not estimate and any(raw):
            raise ValueError(f"{where}: nonzero invalid ray estimate")

        prior = struct.unpack_from("<4e", previous, i * 8) if warm else None
        stored = struct.unpack_from("<4e", output, i * 8)
        # The cold dispatch may see old validity bits. It must ignore them
        # and cold-reset inactive tiles before the next frame can use them.
        was_valid = bool(prior[3]) if warm else bool(flags & 2)
        growth = warm and estimate and was_valid
        carry = warm and not estimate and was_valid
        mix = warm and estimate
        expected = sum(int(bit) << j for j, bit in enumerate(
            (refreshed, was_valid, estimate, warm, growth, carry, mix)))
        # Also rejects a mismatch between cap and mix fetches (bit 7).
        if flags != expected or stored[3] != float(estimate or carry):
            raise ValueError(f"{where}: inconsistent validity or history branches")
        if fetched != (prior[:3] if carry or mix else (-1.,) * 3):
            raise ValueError(f"{where}: binding 15 sample differs from N-1 or an unexpected fetch occurred")

        clamped = distinct = False
        for channel, (source, hist, value, half) in enumerate(zip(raw, fetched, result, stored)):
            if growth:
                limit = _float(hist + _float(hist * cap + _float(.02)))
                clamped |= source > limit
                source = min(source, limit)
            if mix:
                if not _matches_mix(value, source, hist, tw):
                    raise ValueError(f"{where}, channel {channel}: tile EMA or growth limit mismatch")
                # A diagnostic value by itself is not a witness. The real
                # texture must also differ from carry and direct overwriting.
                if growth and half != hist and source <= 65504:
                    distinct |= half not in _half_values(source)
            elif value != (hist if carry else source):
                raise ValueError(f"{where}, channel {channel}: cold or carry mismatch")
            stats["rounding"][_rounding(value, half)] += 1
        stats["estimates"] += estimate
        stats["cap_fetches"] += growth
        stats["clamped_tiles"] += clamped
        stats["carry_fetches"] += carry
        stats["mix_fetches"] += mix
        stats["distinct_mix"] += distinct
    return stats
