#!/usr/bin/env python3
"""Generate SoftBody SB0 fixture manifests and golden step records."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from cloth_math import (
    DEFAULT_ITERATIONS,
    F0,
    F1,
    F2,
    FIXED_DT,
    GRAVITY,
    SEED,
    diagonal_split_triangles,
    free_sheet_positions,
    hanging_sheet_positions,
    k01_expected,
    net_positions,
    vertex_masses_from_triangles,
)
from reference_parse import attach_content_hash, pack_binary_v1, write_json_record

ROOT = Path(__file__).resolve().parent
FIXTURES = ROOT / "fixtures"
GOLDEN = ROOT / "golden"


def _base_meta(fixture_id: str) -> dict:
    return {
        "magic": "PSREC1",
        "format_version": 1,
        "endian": "little",
        "units": {
            "length": "m",
            "mass": "kg",
            "time": "s",
            "angle": "rad",
            "up": "Y",
        },
        "fixture_id": fixture_id,
        "seed": SEED,
        "fixed_dt": FIXED_DT,
        "gravity_mps2": list(GRAVITY),
        "iterations": DEFAULT_ITERATIONS,
        "world_generation": 1,
        "soft_id": 1,
        "topology_version": 1,
        "reset_epoch": 0,
        "physics_step": 0,
        "wind_world_mps": [0.0, 0.0, 0.0],
        "owner_world_matrix_row_major": [
            1, 0, 0, 0,
            0, 1, 0, 0,
            0, 0, 1, 0,
            0, 0, 0, 1,
        ],
    }


def make_rest_record(fixture_id: str, positions: list[float], triangles: list[int]) -> dict:
    vc = len(positions) // 3
    tc = len(triangles) // 3
    record = _base_meta(fixture_id)
    record.update(
        {
            "vertex_count": vc,
            "triangle_count": tc,
            "positions_xyz_m": positions,
            "triangles": triangles,
        }
    )
    xs = positions[0::3]
    ys = positions[1::3]
    zs = positions[2::3]
    record["aabb_world_min_m"] = [min(xs), min(ys), min(zs)]
    record["aabb_world_max_m"] = [max(xs), max(ys), max(zs)]
    attach_content_hash(record)
    return record


def generate_all(out_dir: Path | None = None) -> dict:
    fixtures_dir = out_dir / "fixtures" if out_dir else FIXTURES
    golden_dir = out_dir / "golden" if out_dir else GOLDEN
    fixtures_dir.mkdir(parents=True, exist_ok=True)
    golden_dir.mkdir(parents=True, exist_ok=True)

    specs = [
        ("F0", F0, free_sheet_positions(F0), diagonal_split_triangles(F0.nx, F0.ny)),
        ("F1", F1, hanging_sheet_positions(F1), diagonal_split_triangles(F1.nx, F1.ny)),
        ("F2", F2, net_positions(F2), diagonal_split_triangles(F2.nx, F2.ny)),
    ]

    manifest = {
        "format_version": 1,
        "jolt_commit": "e77f175595e64cb44218cc9d9d56fc365ad0e36a",
        "plan": "Docs/2026-12-14-soft-body-simulation-plan.md",
        "seed": SEED,
        "fixed_dt": FIXED_DT,
        "gravity_mps2": list(GRAVITY),
        "default_iterations": DEFAULT_ITERATIONS,
        "k01_expected": k01_expected(),
        "fixtures": {},
    }

    for fid, grid, positions, triangles in specs:
        masses = vertex_masses_from_triangles(positions, triangles, grid.area_density_kg_m2)
        total_mass = sum(masses)
        fixture_info = {
            "id": fid,
            "nx": grid.nx,
            "ny": grid.ny,
            "width_m": grid.width_m,
            "height_m": grid.height_m,
            "area_density_kg_m2": grid.area_density_kg_m2,
            "vertex_count": grid.vertex_count,
            "triangle_count": grid.triangle_count,
            "rest_area_m2": grid.rest_area_m2,
            "rest_mass_kg_formula": grid.rest_mass_kg,
            "rest_mass_kg_from_triangles": total_mass,
            "rest_record": (
                f"golden/{fid}_rest.json" if fid == "F0" else f"golden/{fid}_rest.meta.json"
            ),
            "rest_binary": f"golden/{fid}_rest.psrec",
        }
        manifest["fixtures"][fid] = fixture_info

        record = make_rest_record(fid, positions, triangles)
        bin_path = golden_dir / f"{fid}_rest.psrec"
        bin_path.write_bytes(pack_binary_v1(record))
        # Full JSON rest poses are only checked in for the tiny F0 fixture to
        # keep the repo small; F1/F2 ship binary + compact sidecar metadata.
        if fid == "F0":
            write_json_record(golden_dir / f"{fid}_rest.json", record)
        else:
            sidecar = {
                "fixture_id": fid,
                "vertex_count": record["vertex_count"],
                "triangle_count": record["triangle_count"],
                "physics_step": record["physics_step"],
                "iterations": record["iterations"],
                "units": record["units"],
                "seed": record["seed"],
                "fixed_dt": record["fixed_dt"],
                "gravity_mps2": record["gravity_mps2"],
                "world_generation": record["world_generation"],
                "soft_id": record["soft_id"],
                "topology_version": record["topology_version"],
                "reset_epoch": record["reset_epoch"],
                "content_sha256": record["content_sha256"],
                "binary": f"{fid}_rest.psrec",
            }
            (golden_dir / f"{fid}_rest.meta.json").write_text(
                json.dumps(sidecar, indent=2, sort_keys=True) + "\n", encoding="utf-8"
            )

        # Compact fixture descriptor for cooks / future C++ loaders.
        (fixtures_dir / f"{fid}.json").write_text(
            json.dumps(
                {
                    "fixture_id": fid,
                    "grid": {
                        "nx": grid.nx,
                        "ny": grid.ny,
                        "width_m": grid.width_m,
                        "height_m": grid.height_m,
                    },
                    "area_density_kg_m2": grid.area_density_kg_m2,
                    "vertex_count": grid.vertex_count,
                    "triangle_count": grid.triangle_count,
                    "rest_mass_kg": grid.rest_mass_kg,
                },
                indent=2,
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )

    # Synthetic three-frame pack for future SB2 replay tool smoke (SB0 schema only).
    synth = []
    for step, bend in ((0, 0.0), (1, 0.1), (2, 0.0)):
        positions = free_sheet_positions(F0)
        # Bend middle row in Z for a trivial non-flat second frame.
        if bend:
            for i in range(F0.nx):
                idx = (1 * F0.nx + i) * 3 + 2
                positions[idx] = bend
        rec = make_rest_record("SYNTH3", positions, diagonal_split_triangles(F0.nx, F0.ny))
        rec["physics_step"] = step
        attach_content_hash(rec)
        synth.append(rec)
    synth_path = golden_dir / "SYNTH3_frames.json"
    synth_path.write_text(json.dumps(synth, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    manifest["synth3"] = "golden/SYNTH3_frames.json"

    manifest_path = fixtures_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=None, help="Optional output root")
    args = parser.parse_args()
    manifest = generate_all(args.out)
    print(json.dumps({"ok": True, "fixtures": sorted(manifest["fixtures"].keys())}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
