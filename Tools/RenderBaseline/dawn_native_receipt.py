#!/usr/bin/env python3
"""Audit one completed TestDawnSponza native output/Fusion lifecycle log."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from Tools.RenderBaseline.p1_receipt import _dawn_lifecycle_error
from Tools.RenderBaseline.run_p1_native import write_json
from Tools.RenderBaseline.webgpu_receipt import EXPECTED_MODE12_SPP, _is_software_adapter


_FAULT = re.compile(
    r"\[PRIMAL:(?:ERROR|FATAL)\]|\[DawnDevice\] Device error|device[ _-](?:lost|removed|hung)|"
    r"validation (?:error|failed|disabled)|uncaptured error|GPU (?:page )?fault|VK_ERROR_DEVICE_LOST|"
    r"DXGI_ERROR_DEVICE_\w+|out of (?:device )?memory|segmentation fault|[1-9]\d* FAILED\b", re.I)
_WORLD = re.compile(r"World GI multi-light active: lights=[1-9]\d* tier=(\w+) bounce=(\d+)spp")
_EXIT = re.compile(r"clean bounded exit at frame (\d+)")


def _unique_object(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError(f"duplicate JSON field {k}")
        result[k] = v
    return result


def _invalid_number(value):
    raise ValueError(f"invalid JSON number {value}")


def _parse(text: str, report: dict) -> None:
    frames = report["frames"]
    for number, line in enumerate(text.splitlines(), 1):
        if _FAULT.search(line):
            raise ValueError(f"Dawn diagnostic at line {number}: {line[:180]}")
        # ConsoleSink may emit either bare JSON or a category-prefixed line.
        prefix, tag, payload = line.partition("[P1Dawn]")
        if not tag:
            if not line.lstrip().startswith("{"):
                continue
            payload = line
        elif prefix.strip() not in ("", "[PRIMAL:INFO]"):
            raise ValueError(f"unexpected P1Dawn prefix at line {number}")
        row = json.loads(payload, object_pairs_hook=_unique_object, parse_constant=_invalid_number)
        if not isinstance(row, dict) or "terminal" in report:
            raise ValueError(f"unexpected record at line {number}")
        if row.get("event") == "complete":
            report["terminal"] = row
        elif row.get("event") == "frame" or ("event" not in row and "frame" in row):
            frames.append(row)
        else:
            raise ValueError(f"unrecognized Dawn observation at line {number}")

    terminal = report.get("terminal")
    if not terminal or len(frames) != 15:
        raise ValueError("expected fifteen native observations and one terminal record")
    for field, count in (("framesRendered", 108), ("observations", len(frames)),
                         ("validationErrorCount", 0), ("displayFallbackFrames", 0)):
        if type(terminal.get(field)) is not int or terminal[field] != count:
            raise ValueError(f"unexpected terminal {field}")
    if terminal.get("deviceLost") is not False or terminal.get("status") != "observed":
        raise ValueError("native lifecycle lost its device, failed or used a display fallback")
    exits = _EXIT.findall(text)
    if (len(exits) != 1 or int(exits[0]) < terminal["framesRendered"]
            or text.rfind("clean bounded exit") < text.rfind("}")):
        raise ValueError("missing clean bounded exit after terminal")
    world = _WORLD.findall(text)
    if (len(world) != 1 or world[0][0] != terminal.get("tier")
            or int(world[0][1]) != terminal.get("bounceSamples")
            or EXPECTED_MODE12_SPP.get(world[0][0].lower()) != terminal.get("bounceSamples")
            or not re.search(r"\[DawnSponza\] Loaded [1-9]\d* meshes", text)
            or "[DawnSponza] Initialized. Rendering Sponza at 2560x1440" not in text):
        raise ValueError("missing Sponza scene or mismatched World GI tier and sample count")

    # Adapt the measured window extent only for the shared validator. Preserve
    # the original client units and the physical texture sizes in the receipt.
    checks = []
    for row in frames:
        if (row.get("sizeFallback") != "none" or row.get("clientUnit") not in ("appkit_points", "window_units")
                or row["clientUnit"] != frames[0]["clientUnit"]
                or (row.get("requestedWidth"), row.get("requestedHeight")) != (row.get("width"), row.get("height"))):
            raise ValueError(f"unverified native surface at frame {row.get('frame')}")
        checks.append(dict(row, canvasWidth=row.get("clientWidth"), canvasHeight=row.get("clientHeight")))
    failure = _dawn_lifecycle_error(dict(
        terminal, width=frames[-1].get("width"), height=frames[-1].get("height"),
        p1Lifecycle={"scope": "mode11-output-and-fusion", "frames": checks}))
    if failure:
        raise ValueError(failure)
    targets = {row[k]["handle"]: row[k]["logicalBytes"] for row in frames for k in ("noDirect", "indirect")}
    report["atlas_handles"] = len(targets)
    report["atlas_logical_bytes"] = sum(targets.values())
    report["lifecycle_verified"] = True

    if not any(k in terminal for k in ("adapter", "adapterType", "softwareAdapter", "nativeBackend")):
        report["status"] = "hardware_unverified"
        raise ValueError("native adapter identity missing from this recording")
    name = terminal.get("adapter")
    if (not isinstance(name, str) or name.strip().lower() in ("", "none", "unknown", "n/a")
            or terminal.get("adapterType") not in ("integrated_gpu", "discrete_gpu")
            or terminal.get("nativeBackend") not in ("metal", "vulkan", "d3d12")
            or terminal.get("softwareAdapter") is not False or _is_software_adapter("", name, {})):
        raise ValueError("missing or non-hardware Dawn adapter")
    report.update(status="observed", hardware_verified=True)


def build_dawn_native_receipt(raw: bytes, *, exit_code: int) -> dict:
    report = dict(phase="P1", scope="dawn_native_sponza_output_and_fusion", p1_signed_off=False,
                  status="failed", lifecycle_verified=False, hardware_verified=False, exit_code=exit_code,
                  log_sha256=hashlib.sha256(raw).hexdigest(), frames=[])
    try:
        if type(exit_code) is not int or exit_code != 0:
            raise ValueError(f"TestDawnSponza exited with {exit_code}")
        _parse(raw.decode("utf-8-sig"), report)
    except ValueError as error:
        report["reason"] = str(error)
    return report


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--log", type=Path, required=True)
    parser.add_argument("--exit-code", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.log.resolve() == args.out.resolve():
        parser.error("receipt must be separate from the source log")
    report = build_dawn_native_receipt(args.log.read_bytes(), exit_code=args.exit_code)
    report["log"] = str(args.log.resolve())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    write_json(args.out, report)
    print(report["status"], report.get("reason", args.out))
    return 0 if report["status"] == "observed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
