"""Bounded Vulkan SC observations. Run only after read_recovery_trace validates the full ledger."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import struct

if __package__:
    from . import p1_tile_ema
else:
    import p1_tile_ema

PASS = "P1.SCRecovery"
# Fixed before the run. Include both ends of the 2048² atlas and two interior areas.
REGIONS = ((0, 0), (640, 384), (1248, 832), (1984, 1984))
SIDE = 64
SIZE = SIDE * SIDE * 8
CLEAR = tuple(f"clear-{i}" for i in range(6))
RECONSTRUCT = ("output", "previous")
TILES = ("tile-output", "tile-previous")
TILE_SIZE, STRIDE = 8, 4  # Verified on the producer alongside the absolute frame clock.
TILE_REGIONS = tuple((x // TILE_SIZE, y // TILE_SIZE) for x, y in REGIONS)
TILE_SIDE = SIDE // TILE_SIZE
TILE_PROBES = tuple((y + dy) * (2048 // TILE_SIZE) + x + dx for x, y in TILE_REGIONS
                    for dy in range(TILE_SIDE) for dx in range(TILE_SIDE))


def _windows(role):
    regions, side = (TILE_REGIONS, TILE_SIDE) if role in TILES else (REGIONS, SIDE)
    for i, (x, y) in enumerate(regions):
        yield f"{role}.{i}", x, y, side


def configure(settings: dict, folder: Path, warmup: int, active: int, generations: int, *,
              ema: bool = False) -> None:
    if ema:
        settings["PRIMAL_P1_TILE_EMA"] = "1"
    # Timing-only disables both Begin and Drain. Raw startup preserves the
    # original geometry publication schedule and does not add preparation views.
    settings.pop("SPONZA_TIMING_ONLY", None)
    frames = [warmup + 1 + g * (active + 1) + step for g in range(generations)
              for step in range(active) if step != 1]
    windows = [f"{PASS}/{name}@{x},{y},{side},{side}" for role in CLEAR + RECONSTRUCT + TILES
               for name, x, y, side in _windows(role)]
    settings.update(LUMEN_COMPARE_DIR=str(folder / "roi"), LUMEN_COMPARE_RAW_STARTUP="1",
                    LUMEN_COMPARE_PASSES=PASS, LUMEN_COMPARE_FRAMES=",".join(map(str, frames)),
                    LUMEN_COMPARE_TEXTURE_ROIS=";".join(windows))


def _read_frame(root: Path, ticket: int, gi_frame: int, roles: dict[str, int | None], *,
                ema: bool = False) -> tuple[dict, dict]:
    directory = root / f"frame-{ticket}"
    metadata = (directory / "capture.json").read_bytes()
    capture = json.loads(metadata)
    if (not isinstance(capture, dict) or capture.get("engine") != "primal" or
            capture.get("schema") != 1 or capture.get("ordinal") != ticket or
            capture.get("engine_frame") != ticket - 1 or capture.get("gi_age_after_render") != gi_frame + 1 or
            capture.get("complete") is not True or capture.get("completion_checked") is not True or
            not isinstance(capture.get("resources"), list)):
        raise ValueError(f"ticket {ticket}: wrong capture clock or incomplete queue readback")
    files, raw = set(), {}
    pending = {name: (role, x, y, side) for role in roles for name, x, y, side in _windows(role)}
    if ema:
        pending[p1_tile_ema.NAME] = (p1_tile_ema.NAME, 0, 0, 0)
    for item in capture["resources"]:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or item["name"] not in pending:
            raise ValueError(f"ticket {ticket}: duplicate or unexpected observation")
        name, filename = item["name"], item.get("file")
        role, x, y, side = pending.pop(name)
        # Persistent tile textures are outside the optional atlas ledger.
        # Learn a slot only from its first output, then pin it across generations.
        if role == p1_tile_ema.NAME or (role == "tile-output" and roles[role] is None):
            handle = item.get("physical")
            if type(handle) is not int or not 0 <= handle < (1 << 64) - 1:
                raise ValueError(f"ticket {ticket}: invalid tile identity")
            roles[role] = handle
        if role == p1_tile_ema.NAME:
            size = len(TILE_PROBES) * p1_tile_ema.RECORD.size
            expected = dict(physical=roles[role], index=0, version=0, source_x=0, source_y=0,
                            source_offset=p1_tile_ema.OFFSET, width=0, height=0, depth=1, format=0, bpp=0, bytes=size)
            pattern = r"slice-[1-9]\d*\.raw"
        else:
            size = side * side * 8
            # DataFormat::RGBA16_Float, tight rows after Drain.
            expected = dict(physical=roles[role], source_x=x, source_y=y, source_offset=0,
                            width=side, height=side, depth=1, format=55, bpp=8, bytes=size)
            pattern = r"pass-\d+-resource-\d+-v\d+\.raw"
        if (item.get("pass") != PASS or item.get("status") != "captured" or
                any(type(item.get(key)) is not int or item[key] != value for key, value in expected.items()) or
                not isinstance(filename, str) or not re.fullmatch(pattern, filename)
                or filename in files):
            raise ValueError(f"ticket {ticket}: invalid {name} binding, format, ROI or file")
        files.add(filename)
        path = directory / filename
        if path.stat().st_size != size:
            raise ValueError(f"ticket {ticket}: incorrect {name} byte count")
        raw[name] = path.read_bytes()
    if pending:
        raise ValueError(f"ticket {ticket}: missing ROI {next(iter(pending))}")
    data = {role: raw[role] if role == p1_tile_ema.NAME else
            b"".join(raw[f"{role}.{i}"] for i in range(len(REGIONS))) for role in roles}
    return data, dict(ticket=ticket, gi_frame=gi_frame, physical=roles,
                      capture_sha256=hashlib.sha256(metadata).hexdigest(),
                      raw_sha256={key: hashlib.sha256(value).hexdigest() for key, value in raw.items()})


def _radiance(payload: bytes, ticket: int) -> dict:
    valid = lit = 0
    for r, g, b, a in struct.iter_unpack("<4e", payload):
        if (a not in (0, 1) or not all(math.isfinite(v) and v >= 0 for v in (r, g, b)) or
                (a == 0 and (r or g or b))):
            raise ValueError(f"ticket {ticket}: invalid reconstructed RGBA16F")
        valid += int(a)
        lit += int(max(r, g, b) > 0)
    if not lit:
        raise ValueError(f"ticket {ticket}: no positive valid radiance in the fixed windows")
    return dict(valid_pixels=valid, lit_pixels=lit)


def _tile_carry(ticket: int, output: bytes, previous: bytes | None, older: bytes | None,
                old_slot: bytes | None) -> dict:
    # Resolve.comp uses the linear probe index, independent of GI age.
    phase = (ticket - 1) % STRIDE
    carried = distinct = isolated = 0
    for offset in range(0, len(output), 8):
        probe = TILE_PROBES[offset // 8]
        if probe % STRIDE == phase:
            continue
        pixel = slice(offset, offset + 8)
        if previous is None:
            if any(output[pixel]):
                raise ValueError(f"ticket {ticket}: nonzero cold tile outside refresh phase")
            isolated += int(old_slot is not None and any(old_slot[pixel]))
            continue
        if output[pixel] != previous[pixel]:
            raise ValueError(f"ticket {ticket}: tile carry differs from N-1")
        if max(struct.unpack_from("<3e", output, offset)) > 0:
            carried += 1
            # At the same coordinate, neither a two-frame lag nor leaving
            # the rotating write slot untouched would produce these bytes.
            if older is not None and old_slot is not None and output[pixel] not in (older[pixel], old_slot[pixel]):
                distinct += 1
    if previous is not None and not carried:
        raise ValueError(f"ticket {ticket}: no lit tile carry")
    if previous is None and old_slot is not None and not isolated:
        raise ValueError(f"ticket {ticket}: no distinguishable cold tile reset")
    return dict(phase=phase, lit_carry=carried, distinct_carry=distinct, reset_from_old_slot=isolated)


def check(folder: Path, groups: list[dict], *, ema: bool = False) -> dict:
    """Correlate physical texture handles with the already checked per-ticket histories."""
    if ema and [g["generation"] for g in groups] != [1, 2, 3]:
        raise ValueError("expected three independent tile EMA generations")
    ema_buffer = None
    root = folder / "roi"
    events = [json.loads(line) for line in (folder / "p1.jsonl").read_text(encoding="utf-8").splitlines()]
    submitted = {row["ticket"]: row for row in events if row["event"] == "submitted"}
    created = {row["id"]: row for row in events if row["event"] == "resource" and row["kind"] == 0}
    frames, observed = set(), []
    tile_handles, slot_bytes = {}, {}
    atlas_handles = {row["rhi_backing"] ^ (1 << 63) for row in created.values()}
    for group in groups:
        generation, first, last = group["generation"], group["first_ticket"], group["last_ticket"]
        # Sync creates NoDirect[0..2] then Indirect[0..2]. The ledger uses
        # texture XOR bit 63 as its backing ID, not a VMA block or handleId.
        objects = [created[handle] for handle in group["handles"]]
        physical = [row["rhi_backing"] ^ (1 << 63) for row in objects]
        if (len(set(physical)) != 6 or any(row["generation"] != generation or row["frame"] != first - 1
                                           for row in objects)):
            raise ValueError(f"generation {generation}: wrong texture identities")
        clear, receipt = _read_frame(root, first, submitted[first]["gi_frame"], dict(zip(CLEAR, physical)))
        if any(any(data) for data in clear.values()):
            raise ValueError(f"generation {generation}: nonzero bytes immediately after clear")
        frames.add(first)
        record = dict(generation=generation, handles=group["handles"], clear=receipt, reconstruct=[])
        previous = None
        prior_tile = older_tile = None
        for ticket in range(first + 2, last + 1):
            # DDGISlotsForFrame uses the absolute zero-based render frame.
            slot = (ticket - 1) % 3
            roles = dict(output=physical[3 + slot], previous=physical[3 + (slot + 2) % 3])
            cold = previous is None
            roles["tile-output"] = tile_handles.get(slot)
            if not cold:
                roles["tile-previous"] = tile_handles[(slot + 2) % 3]
            data, receipt = _read_frame(root, ticket, submitted[ticket]["gi_frame"], roles, ema=ema)
            if data["previous"] != (clear[CLEAR[3 + (slot + 2) % 3]] if cold else previous):
                raise ValueError(f"ticket {ticket}: stale or wrong N-1 atlas bytes")
            receipt.update(slot=slot, cold=cold, **_radiance(data["output"], ticket))
            tile_handles[slot] = roles["tile-output"]
            if len(set(tile_handles.values())) != len(tile_handles) or tile_handles[slot] in atlas_handles:
                raise ValueError(f"ticket {ticket}: aliased tile slot")
            if data.get("tile-previous") != prior_tile:
                raise ValueError(f"ticket {ticket}: stale or wrong N-1 tile bytes")
            tile = data["tile-output"]
            receipt["tile"] = {**_radiance(tile, ticket),
                               **_tile_carry(ticket, tile, prior_tile, older_tile, slot_bytes.get(slot))}
            if ema:
                if ema_buffer is None:
                    ema_buffer = roles[p1_tile_ema.NAME]
                if roles[p1_tile_ema.NAME] != ema_buffer:
                    raise ValueError(f"ticket {ticket}: changed EMA buffer")
                receipt["ema"] = p1_tile_ema.check_frame(
                    ticket, TILE_PROBES, STRIDE, data[p1_tile_ema.NAME], tile, prior_tile)
            older_tile, prior_tile = prior_tile, tile
            slot_bytes[slot] = tile
            previous = data["output"]
            frames.add(ticket)
            record["reconstruct"].append(receipt)
        if not any(r["tile"]["distinct_carry"] for r in record["reconstruct"]):
            raise ValueError(f"generation {generation}: no lit carry distinct from N-2 and old write slot")
        if ema:
            samples = record["reconstruct"]
            phases = {r["tile"]["phase"] for r in samples if r["ema"]["distinct_mix"]}
            if len(samples) != 2 * STRIDE or phases != set(range(STRIDE)):
                raise ValueError(f"generation {generation}: missing distinguishable warm EMA at one or more phases")
        observed.append(record)
    if {path.name for path in root.glob("frame-*")} != {f"frame-{t}" for t in frames}:
        raise ValueError("unexpected capture outside the recovery schedule")
    scope = "Vulkan SC RGBA16F ROI after clear and reconstruction, bound N-1 atlas and tile carry"
    if ema:
        scope += ", diagnostic resolve binding 15 and tile EMA in the same fixed windows"
    return dict(schema=3 if ema else 2, scope=scope,
                regions=[[x, y, SIDE, SIDE] for x, y in REGIONS], generations=observed,
                tile_regions=[[x, y, TILE_SIDE, TILE_SIDE] for x, y in TILE_REGIONS], refresh_stride=STRIDE,
                tile_carry_observed=True, refreshed_ema_verified=ema,
                full_atlas_verified=False, tile_history_consumption_verified=ema, performance="unmeasured")
