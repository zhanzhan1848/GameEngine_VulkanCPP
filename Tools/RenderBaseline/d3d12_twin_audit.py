#!/usr/bin/env python3
"""Match opt-in descriptor diagnostics against the exact DXC products used by actual PSOs.

This is a shader-binding diagnostic. It never authorizes skipped descriptors, uninitialized
heap contents or a visual pass. A nonzero exit retains the complete per-log findings.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Tools.RenderBaseline.run_p1_windows_sponza import dxil_inputs
from scripts import build_d3d12_shaders as dxil
from scripts.d3d12_reflection_contract import run

FIELDS = {
    "shader": "pso stage bytes fnv64",
    "row": "pso space binding element count offset peer uav twin image paired stale layout uses first set generation base owner epoch",
    "end": "version stages rows missing observed accesses submitted invalid",
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def dump_bindings(text):
    # Same DXC -dumpbin table as scripts/d3d12_reflection_contract.py. For a negative
    # claim every row must be decoded, including array length and nonzero register spaces.
    lines = [line.strip() for line in text.splitlines()]
    require(lines.count("; Resource Bindings:") == 1, "missing or repeated DXC resource table")
    start = lines.index("; Resource Bindings:") + 1
    require(len(lines) > start + 3 and lines[start] == ";" and
            lines[start+1].split() == "; Name Type Format Dim ID HLSL Bind Count".split() and
            re.fullmatch(r";(?:\s+-+){7}", lines[start+2]), "unknown DXC binding header")
    entries = []
    for line in lines[start+3:]:
        if line == ";":
            return entries
        # DXC's fixed-width Format column can touch the preceding Type for UNORM UAVs.
        line = re.sub(r"^(;\s*\S+\s+UAV)((?:unorm|snorm)_f32)\s+", r"\1 \2 ", line)
        match = re.fullmatch(r";\s*(\S+)\s+(cbuffer|sampler|texture|UAV)\s+(\S+)\s+(\S+)\s+"
                             r"(CB|S|T|U)\d+\s+(cb|t|u|s)(\d+)(?:,space(\d+))?\s+(\d+)", line)
        require(match, f"unparsed DXC resource row {line[:160]}")
        name, kind, fmt, dim, rid, letter, lower, space, count = match.groups()
        expected = {"cbuffer": "cb", "sampler": "s", "texture": "t"}.get(kind, "u")
        lo, n, space = int(lower), int(count), int(space or 0)
        require(rid.lower() == letter == expected and n > 0 and lo+n <= 2**32, "invalid DXC resource range")
        require(not any(e["letter"] == letter and e["space"] == space and
                        lo < e["first"] + e["count"] and e["first"] < lo+n for e in entries),
                "overlapping DXC resource ranges")
        entries.append(dict(name=name, letter=letter, space=space, first=lo, count=n, format=fmt, dim=dim))
    raise ValueError("truncated DXC resource table")


class Products:
    def __init__(self, folder):
        self.folder = folder.resolve()
        require(self.folder == self.folder.parents[2] / "EngineTest/shaders/d3d12", "use the engine shader directory")
        raw = (self.folder / dxil.MANIFEST).read_bytes()
        manifest = json.loads(raw)
        self.version = dxil.compiler_version()
        require(manifest["manifest_version"] == 2 and self.version and
                self.version == manifest["tools"]["dxc"], "DXC version differs from shader manifest")
        self.sha = dxil.digest(raw)
        self.index = {}
        self.reflections = {}
        # Verifies all source recipes, artifact SHA256, profile and DXIL magic.
        artifacts = dxil_inputs(self.folder.parents[2])
        require(len(artifacts) == len(manifest["shaders"]), "duplicate manifest records")
        for name, item in artifacts.items():
            key = item["stage"], item["bytes"], item["fnv64"]
            self.index.setdefault(key, []).append((name, item["sha256"]))

    def resolve(self, stage, size, fingerprint):
        matches = self.index.get((stage, size, fingerprint), [])
        require(matches and len({sha for name, sha in matches}) == 1,
                f"unknown or ambiguous {stage} bytecode {size}/{fingerprint}")
        name, sha = matches[0]
        if name not in self.reflections:
            file = self.folder / name
            require(dxil.digest(file.read_bytes()) == sha, f"changed product {name}")
            code, text = run([dxil.compiler(), "-dumpbin", str(file)])
            require(code == 0 and dxil.digest(file.read_bytes()) == sha, f"reflection failed or product changed {name}")
            self.reflections[name] = dict(stage=stage, sha256=sha, bytes=size, fnv64=fingerprint,
                                          dump_sha256=dxil.digest(text.encode()), bindings=dump_bindings(text))
        return name, self.reflections[name]["bindings"]


def parse_lines(text):
    records = []
    for line in text.splitlines():
        if "[P1Twin]" not in line:
            continue
        parts = line.split("[P1Twin]", 1)[1].split()
        require(parts and parts[0] in FIELDS, "unknown diagnostic record")
        tag = parts[0]
        fields = FIELDS[tag].split()
        require(len(fields) == len(parts)-1, "truncated or repeated fields")
        row = {}
        for field, pair in zip(fields, parts[1:]):
            key, _, value = pair.partition("=")
            require(field == key and re.fullmatch(r"(?:CS|VS|PS|HS|DS|GS)" if key == "stage" else r"\d+", value),
                    f"invalid {field}")
            row[field] = value if field == "stage" else int(value)
        records.append((tag, row))
    require(records and records[-1][0] == "end" and sum(tag == "end" for tag, _ in records) == 1,
            "missing or duplicate final report")
    return records


def inspect(text, resolve):
    records = parse_lines(text)
    end = records[-1][1]
    stages, rows, seen, issues = {}, [], set(), []
    for tag, r in records[:-1]:
        require(r["pso"] > 0, "invalid PSO")
        if tag == "shader":
            program = stages.setdefault(r["pso"], {})
            require(r["stage"] not in program, "duplicate PSO stage")
            program[r["stage"]] = resolve(r["stage"], r["bytes"], r["fnv64"])
            continue
        identity = tuple(r[k] for k in FIELDS["row"].split()[:13])
        require(identity not in seen, "duplicate aggregate row")
        seen.add(identity)
        require(r["generation"] and r["element"] < r["count"] and 0 <= r["first"] <= r["uses"] and
                r["uses"] > 0 and r["binding"] + r["count"] <= 2**32 and
                all(r[k] in (0, 1) for k in ("uav", "twin", "image", "paired", "stale", "layout")),
                "inconsistent descriptor row")
        program = stages.get(r["pso"], {})
        require(set(program) == {"CS"} or "VS" in program and "CS" not in program, "unknown PSO stages")
        letter = "u" if r["uav"] else "t"
        register = r["binding"] + r["element"]
        matches = [dict(product=file, **e) for file, entries in program.values() for e in entries
                   if e["space"] == r["space"] and e["first"] <= register < e["first"] + e["count"]]
        missing = [e for e in matches if e["letter"] == letter]
        peer = [e for e in matches if e["letter"] == ("t" if r["uav"] else "u")]
        problems = []
        if not r["paired"] or r["peer"] == r["offset"]:
            problems.append("opposite view was not written by this request")
        if not r["layout"]:
            problems.append("unknown layout or stale epoch")
        if r["stale"]:
            problems.append("previous descriptor remains in skipped slot")
        if missing:
            problems.append("shader declares skipped register")
        dims = {"1d", "1darray", "2d", "2darray", "2dMS", "2dMSarray", "3d", "cube", "cubearray"} if r["image"] else {"r/o", "r/w", "buf"}
        if any(e["dim"] not in dims for e in peer):
            problems.append("opposite resource class unknown or mismatched")
        rows.append(dict(**r, products=[p[0] for p in program.values()], missing_access=missing, peer_access=peer,
                         problems=problems))
    require(end["version"] == 1 and end["rows"] == len(rows) and
            end["stages"] == sum(map(len, stages.values())) and {r["pso"] for r in rows} == set(stages) and
            end["accesses"] == sum(r["uses"] for r in rows) and
            end["observed"] == sum(r["first"] for r in rows) <= end["missing"], "incomplete audit accounting")
    if not rows or not end["missing"] or not end["submitted"]:
        issues.append("no submitted descriptor evidence")
    if end["invalid"]:
        issues.append("unknown, stale, unsupported or unsubmitted descriptor state")
    if end["observed"] != end["missing"]:
        issues.append("some skipped writes have no matching draw or dispatch")
    if any(row["problems"] for row in rows):
        issues.append("unresolved descriptor rows")
    return dict(status="failed" if issues else "observed", counts=end, issues=issues, rows=rows)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--shader-dir", type=Path, default=dxil.DEFAULT_OUT)
    parser.add_argument("--log", type=Path, action="append", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.out.exists():
        parser.error("--out must be new")
    report = dict(status="failed", scope="diagnostic_only", logs={})
    try:
        files = []
        for path in args.log:
            selected = sorted(p for p in path.rglob("*.log") if p.name in ("player.log", "render.log")) if path.is_dir() else [path]
            require(selected, f"no diagnostic inputs in {path}")
            files.extend(p.resolve() for p in selected)
        require(len(files) == len(set(files)), "duplicate input")
        products = Products(args.shader_dir)
        report.update(dxc=products.version, manifest_sha256=products.sha, products=products.reflections)
        for path in files:
            entry = report["logs"][str(path)] = dict(status="failed")
            try:
                raw = path.read_bytes()
                entry.update(sha256=dxil.digest(raw))
                entry.update(inspect(raw.decode(errors="replace"), products.resolve))
            except (ValueError, OSError, KeyError) as e:
                entry["error"] = str(e)
        if all(entry["status"] == "observed" for entry in report["logs"].values()):
            report["status"] = "observed"
    except (ValueError, OSError, KeyError, IndexError, TypeError, subprocess.SubprocessError) as e:
        report["error"] = str(e)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, indent=2)
        stream.write("\n")
    print(f"D3D12 twin diagnostic {report['status']}: {args.out}")
    return int(report["status"] != "observed")


if __name__ == "__main__":
    raise SystemExit(main())
