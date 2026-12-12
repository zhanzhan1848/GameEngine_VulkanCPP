"""Bounded Vulkan SC observations. Run only after read_recovery_trace validates the full ledger."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import struct

PASS = "P1.SCRecovery"
# Fixed before the run. Include both ends of the 2048² atlas and two interior areas.
REGIONS = ((0, 0), (640, 384), (1248, 832), (1984, 1984))
SIDE = 64
SIZE = SIDE * SIDE * 8
CLEAR = tuple(f"clear-{i}" for i in range(6))
RECONSTRUCT = ("output", "previous")


def configure(settings: dict, folder: Path, warmup: int, active: int, generations: int) -> None:
    # Timing-only disables both Begin and Drain. Raw startup preserves the
    # original geometry publication schedule and does not add preparation views.
    settings.pop("SPONZA_TIMING_ONLY", None)
    frames = [warmup + 1 + g * (active + 1) + step for g in range(generations)
              for step in range(active) if step != 1]
    windows = [f"{PASS}/{role}.{i}@{x},{y},{SIDE},{SIDE}" for role in CLEAR + RECONSTRUCT
               for i, (x, y) in enumerate(REGIONS)]
    settings.update(LUMEN_COMPARE_DIR=str(folder / "roi"), LUMEN_COMPARE_RAW_STARTUP="1",
                    LUMEN_COMPARE_PASSES=PASS, LUMEN_COMPARE_FRAMES=",".join(map(str, frames)),
                    LUMEN_COMPARE_TEXTURE_ROIS=";".join(windows))


def _read_frame(root: Path, ticket: int, gi_frame: int, roles: dict[str, int]) -> tuple[dict, dict]:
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
    pending = {f"{role}.{i}": (handle, x, y) for role, handle in roles.items()
               for i, (x, y) in enumerate(REGIONS)}
    for item in capture["resources"]:
        if not isinstance(item, dict) or not isinstance(item.get("name"), str) or item["name"] not in pending:
            raise ValueError(f"ticket {ticket}: duplicate or unexpected observation")
        name, filename = item["name"], item.get("file")
        handle, x, y = pending.pop(name)
        # DataFormat::RGBA16_Float, tight rows after Drain.
        expected = dict(physical=handle, source_x=x, source_y=y, source_offset=0,
                        width=SIDE, height=SIDE, depth=1, format=55, bpp=8, bytes=SIZE)
        if (item.get("pass") != PASS or item.get("status") != "captured" or
                any(type(item.get(key)) is not int or item[key] != value for key, value in expected.items()) or
                not isinstance(filename, str) or not re.fullmatch(r"pass-\d+-resource-\d+-v\d+\.raw", filename)
                or filename in files):
            raise ValueError(f"ticket {ticket}: invalid {name} binding, format, ROI or file")
        files.add(filename)
        path = directory / filename
        if path.stat().st_size != SIZE:
            raise ValueError(f"ticket {ticket}: incorrect {name} byte count")
        raw[name] = path.read_bytes()
    if pending:
        raise ValueError(f"ticket {ticket}: missing ROI {next(iter(pending))}")
    data = {role: b"".join(raw[f"{role}.{i}"] for i in range(len(REGIONS))) for role in roles}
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


def check(folder: Path, groups: list[dict]) -> dict:
    """Correlate physical texture handles with the already checked per-ticket histories."""
    root = folder / "roi"
    events = [json.loads(line) for line in (folder / "p1.jsonl").read_text(encoding="utf-8").splitlines()]
    submitted = {row["ticket"]: row for row in events if row["event"] == "submitted"}
    created = {row["id"]: row for row in events if row["event"] == "resource" and row["kind"] == 0}
    frames, observed = set(), []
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
        for ticket in range(first + 2, last + 1):
            # DDGISlotsForFrame uses the absolute zero-based render frame.
            slot = (ticket - 1) % 3
            roles = dict(output=physical[3 + slot], previous=physical[3 + (slot + 2) % 3])
            data, receipt = _read_frame(root, ticket, submitted[ticket]["gi_frame"], roles)
            cold = previous is None
            if data["previous"] != (clear[CLEAR[3 + (slot + 2) % 3]] if cold else previous):
                raise ValueError(f"ticket {ticket}: stale or wrong N-1 atlas bytes")
            receipt.update(slot=slot, cold=cold, **_radiance(data["output"], ticket))
            previous = data["output"]
            frames.add(ticket)
            record["reconstruct"].append(receipt)
        observed.append(record)
    if {path.name for path in root.glob("frame-*")} != {f"frame-{t}" for t in frames}:
        raise ValueError("unexpected capture outside the recovery schedule")
    return dict(schema=1, scope="Vulkan SC RGBA16F ROI after clear and reconstruction, including bound N-1 atlas",
                regions=[[x, y, SIDE, SIDE] for x, y in REGIONS], generations=observed,
                full_atlas_verified=False, tile_history_consumption_verified=False, performance="unmeasured")
