"""Independent SoftBody record parser / hasher (SB0 reference path).

Does not import engine bindings. Used by validators and future replay tools.
"""

from __future__ import annotations

import hashlib
import json
import struct
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, MutableMapping, Sequence, Tuple, Union

MAGIC = "PSREC1"
FORMAT_VERSION = 1
BINARY_MAGIC = b"PSREC1\0\0"  # exactly 8 bytes for header field
HEADER_STRUCT = struct.Struct("<8sIIIIIIIIIII")  # magic8, format, flags, counts...


class SoftBodyRecordError(ValueError):
    """Raised when a record fails structural or content checks."""


def _canonical_payload_for_hash(record: Mapping[str, Any]) -> bytes:
    payload = {k: v for k, v in record.items() if k != "content_sha256"}
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")


def compute_content_sha256(record: Mapping[str, Any]) -> str:
    return hashlib.sha256(_canonical_payload_for_hash(record)).hexdigest()


def attach_content_hash(record: MutableMapping[str, Any]) -> str:
    digest = compute_content_sha256(record)
    record["content_sha256"] = digest
    return digest


def validate_record(record: Mapping[str, Any], *, require_hash: bool = True) -> None:
    if record.get("magic") != MAGIC:
        raise SoftBodyRecordError(f"bad magic: {record.get('magic')!r}")
    if record.get("format_version") != FORMAT_VERSION:
        raise SoftBodyRecordError(f"bad format_version: {record.get('format_version')!r}")
    if record.get("endian") != "little":
        raise SoftBodyRecordError("endian must be little")
    units = record.get("units")
    if not isinstance(units, Mapping):
        raise SoftBodyRecordError("units missing")
    for key, expected in (
        ("length", "m"),
        ("mass", "kg"),
        ("time", "s"),
        ("angle", "rad"),
        ("up", "Y"),
    ):
        if units.get(key) != expected:
            raise SoftBodyRecordError(f"units.{key} must be {expected!r}")

    vc = int(record["vertex_count"])
    tc = int(record["triangle_count"])
    if vc < 0 or tc < 0:
        raise SoftBodyRecordError("negative counts")

    positions = record.get("positions_xyz_m")
    if not isinstance(positions, Sequence):
        raise SoftBodyRecordError("positions_xyz_m missing")
    if len(positions) != 3 * vc:
        raise SoftBodyRecordError(
            f"positions length {len(positions)} != 3*vertex_count ({3 * vc})"
        )
    for i, v in enumerate(positions):
        if not isinstance(v, (int, float)) or v != v or abs(v) == float("inf"):
            raise SoftBodyRecordError(f"non-finite position at index {i}")

    triangles = record.get("triangles")
    if triangles is not None:
        if not isinstance(triangles, Sequence):
            raise SoftBodyRecordError("triangles must be a sequence")
        if len(triangles) != 3 * tc:
            raise SoftBodyRecordError(
                f"triangles length {len(triangles)} != 3*triangle_count ({3 * tc})"
            )
        for i, idx in enumerate(triangles):
            if not isinstance(idx, int) or idx < 0 or idx >= vc:
                raise SoftBodyRecordError(f"triangle index out of range at {i}: {idx}")

    if require_hash:
        digest = record.get("content_sha256")
        if not isinstance(digest, str) or len(digest) != 64:
            raise SoftBodyRecordError("content_sha256 missing or malformed")
        expected = compute_content_sha256(record)
        if digest != expected:
            raise SoftBodyRecordError(
                f"content_sha256 mismatch: got {digest}, expected {expected}"
            )


def load_json_record(path: Union[str, Path]) -> Dict[str, Any]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise SoftBodyRecordError("JSON root must be an object")
    validate_record(data)
    return data


def write_json_record(path: Union[str, Path], record: Mapping[str, Any]) -> None:
    mutable = dict(record)
    attach_content_hash(mutable)
    validate_record(mutable)
    Path(path).write_text(
        json.dumps(mutable, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def _binary_payload_digest(header: bytes, pos: bytes, tri: bytes) -> bytes:
    return hashlib.sha256(header + pos + tri).digest()


def pack_binary_v1(record: Mapping[str, Any]) -> bytes:
    """Minimal little-endian pack for CI round-trip (positions + optional triangles).

    Trailer hash covers header+positions[+triangles] only (not the JSON
    content_sha256), so binary packs stay self-authenticating without requiring
    every JSON-only metadata field to be reconstructed.
    """
    validate_record(record, require_hash=True)
    vc = int(record["vertex_count"])
    tc = int(record["triangle_count"])
    flags = 1 if "triangles" in record and record["triangles"] is not None else 0
    header = HEADER_STRUCT.pack(
        BINARY_MAGIC,
        FORMAT_VERSION,
        flags,
        int(record["world_generation"]),
        int(record["soft_id"]) & 0xFFFFFFFF,
        int(record["topology_version"]),
        int(record["reset_epoch"]),
        int(record["physics_step"]),
        vc,
        tc,
        int(record["iterations"]),
        0,
    )
    pos = struct.pack(f"<{3 * vc}f", *[float(x) for x in record["positions_xyz_m"]])
    tri = b""
    if flags:
        tri = struct.pack(f"<{3 * tc}I", *[int(x) for x in record["triangles"]])
    digest = _binary_payload_digest(header, pos, tri)
    return header + pos + tri + digest


def unpack_binary_v1(blob: bytes, meta: Mapping[str, Any]) -> Dict[str, Any]:
    """Decode binary positions using companion metadata (fixture/units/etc.)."""
    if len(blob) < HEADER_STRUCT.size + 32:
        raise SoftBodyRecordError("binary truncated before header/hash")
    unpacked = HEADER_STRUCT.unpack_from(blob, 0)
    magic = unpacked[0]
    if magic != BINARY_MAGIC:
        raise SoftBodyRecordError(f"bad binary magic: {magic!r}")
    format_version = unpacked[1]
    if format_version != FORMAT_VERSION:
        raise SoftBodyRecordError(f"bad binary format_version: {format_version}")
    flags = unpacked[2]
    vc = unpacked[8]
    tc = unpacked[9]
    iterations = unpacked[10]
    offset = HEADER_STRUCT.size
    pos_bytes = 3 * vc * 4
    if len(blob) < offset + pos_bytes + 32:
        raise SoftBodyRecordError("binary truncated in positions")
    header = blob[: HEADER_STRUCT.size]
    pos = blob[offset : offset + pos_bytes]
    positions = list(struct.unpack_from(f"<{3 * vc}f", blob, offset))
    offset += pos_bytes
    triangles: List[int] | None = None
    tri = b""
    if flags & 1:
        tri_bytes = 3 * tc * 4
        if len(blob) < offset + tri_bytes + 32:
            raise SoftBodyRecordError("binary truncated in triangles")
        tri = blob[offset : offset + tri_bytes]
        triangles = list(struct.unpack_from(f"<{3 * tc}I", blob, offset))
        offset += tri_bytes
    digest = blob[offset : offset + 32]
    if len(blob) != offset + 32:
        raise SoftBodyRecordError("binary has trailing garbage")
    expected = _binary_payload_digest(header, pos, tri)
    if digest != expected:
        raise SoftBodyRecordError("binary payload digest mismatch")

    record: Dict[str, Any] = {
        "magic": MAGIC,
        "format_version": FORMAT_VERSION,
        "endian": "little",
        "units": dict(meta["units"]),
        "fixture_id": meta["fixture_id"],
        "seed": meta.get("seed", 42),
        "fixed_dt": meta.get("fixed_dt", 1.0 / 60.0),
        "gravity_mps2": list(meta.get("gravity_mps2", [0.0, -9.81, 0.0])),
        "iterations": iterations,
        "world_generation": unpacked[3],
        "soft_id": unpacked[4],
        "topology_version": unpacked[5],
        "reset_epoch": unpacked[6],
        "physics_step": unpacked[7],
        "vertex_count": vc,
        "triangle_count": tc,
        "positions_xyz_m": positions,
    }
    if triangles is not None:
        record["triangles"] = triangles
    # Optional JSON-only companions for a complete logical record after decode.
    for key in (
        "wind_world_mps",
        "owner_world_matrix_row_major",
        "aabb_world_min_m",
        "aabb_world_max_m",
    ):
        if key in meta:
            value = meta[key]
            record[key] = list(value) if isinstance(value, list) else value
    # Positions were f32-quantized; recompute JSON content hash for the decoded record.
    validate_record(record, require_hash=False)
    attach_content_hash(record)
    validate_record(record, require_hash=True)
    return record
