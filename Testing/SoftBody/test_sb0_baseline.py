#!/usr/bin/env python3
"""SB0: fixture math, record schema, intentional-corrupt validator failures."""

from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from cloth_math import F1, F2, k01_expected
from generate_inputs import generate_all
from reference_parse import (
    SoftBodyRecordError,
    load_json_record,
    pack_binary_v1,
    unpack_binary_v1,
    validate_record,
)

ROOT = Path(__file__).resolve().parent


class TestK01FixtureMath(unittest.TestCase):
    def test_f1_f2_counts_and_mass(self) -> None:
        expected = k01_expected()
        self.assertEqual(expected["F1"]["vertex_count"], 825)
        self.assertEqual(expected["F1"]["triangle_count"], 1536)
        self.assertAlmostEqual(expected["F1"]["rest_mass_kg"], 0.576, places=9)
        self.assertEqual(expected["F2"]["vertex_count"], 1089)
        self.assertEqual(expected["F2"]["triangle_count"], 2048)
        self.assertAlmostEqual(expected["F2"]["rest_mass_kg"], 0.768, places=9)
        self.assertEqual(F1.vertex_count, 825)
        self.assertEqual(F2.vertex_count, 1089)


class TestRecordRoundTrip(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.mkdtemp(prefix="softbody-sb0-")
        cls.manifest = generate_all(Path(cls._tmpdir))
        cls.golden = Path(cls._tmpdir) / "golden"

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls._tmpdir, ignore_errors=True)

    def test_json_and_binary_roundtrip_f0(self) -> None:
        record = load_json_record(self.golden / "F0_rest.json")
        blob = (self.golden / "F0_rest.psrec").read_bytes()
        self.assertEqual(blob, pack_binary_v1(record))
        meta = {
            "units": record["units"],
            "fixture_id": record["fixture_id"],
            "seed": record["seed"],
            "fixed_dt": record["fixed_dt"],
            "gravity_mps2": record["gravity_mps2"],
            "wind_world_mps": record.get("wind_world_mps"),
            "owner_world_matrix_row_major": record.get("owner_world_matrix_row_major"),
            "aabb_world_min_m": record.get("aabb_world_min_m"),
            "aabb_world_max_m": record.get("aabb_world_max_m"),
        }
        meta = {k: v for k, v in meta.items() if v is not None}
        decoded = unpack_binary_v1(blob, meta)
        self.assertEqual(decoded["vertex_count"], record["vertex_count"])
        self.assertEqual(decoded["triangles"], record["triangles"])

    def test_f1_f2_binary_sidecars(self) -> None:
        for fid, vc, tc in (("F1", 825, 1536), ("F2", 1089, 2048)):
            meta = json.loads((self.golden / f"{fid}_rest.meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["vertex_count"], vc)
            self.assertEqual(meta["triangle_count"], tc)
            blob = (self.golden / f"{fid}_rest.psrec").read_bytes()
            decoded = unpack_binary_v1(
                blob,
                {
                    "units": meta["units"],
                    "fixture_id": meta["fixture_id"],
                    "seed": meta["seed"],
                    "fixed_dt": meta["fixed_dt"],
                    "gravity_mps2": meta["gravity_mps2"],
                },
            )
            self.assertEqual(decoded["vertex_count"], vc)
            self.assertEqual(decoded["triangle_count"], tc)

    def test_synth3_frames_parse(self) -> None:
        frames = json.loads((self.golden / "SYNTH3_frames.json").read_text(encoding="utf-8"))
        self.assertEqual(len(frames), 3)
        for frame in frames:
            validate_record(frame)


class TestCorruptRecordsMustFail(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmpdir = tempfile.mkdtemp(prefix="softbody-sb0-bad-")
        generate_all(Path(cls._tmpdir))
        cls.good = load_json_record(Path(cls._tmpdir) / "golden" / "F0_rest.json")

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls._tmpdir, ignore_errors=True)

    def _assert_rejects(self, mutator) -> None:
        bad = copy.deepcopy(self.good)
        mutator(bad)
        with self.assertRaises(SoftBodyRecordError):
            validate_record(bad)

    def test_bad_magic(self) -> None:
        self._assert_rejects(lambda r: r.__setitem__("magic", "PSREC9"))

    def test_truncated_positions(self) -> None:
        def mutate(r):
            r["positions_xyz_m"] = r["positions_xyz_m"][:-1]

        self._assert_rejects(mutate)

    def test_index_oob(self) -> None:
        def mutate(r):
            r["triangles"] = list(r["triangles"])
            r["triangles"][0] = 10_000

        self._assert_rejects(mutate)

    def test_hash_tamper(self) -> None:
        def mutate(r):
            r["content_sha256"] = "0" * 64

        self._assert_rejects(mutate)

    def test_non_finite(self) -> None:
        def mutate(r):
            r["positions_xyz_m"] = list(r["positions_xyz_m"])
            r["positions_xyz_m"][1] = float("nan")

        self._assert_rejects(mutate)

    def test_binary_truncated(self) -> None:
        blob = pack_binary_v1(self.good)
        meta = {
            "units": self.good["units"],
            "fixture_id": self.good["fixture_id"],
            "seed": self.good["seed"],
            "fixed_dt": self.good["fixed_dt"],
            "gravity_mps2": self.good["gravity_mps2"],
        }
        with self.assertRaises(SoftBodyRecordError):
            unpack_binary_v1(blob[:20], meta)


class TestAcceptanceCatalog(unittest.TestCase):
    def test_catalog_lists_required_stages(self) -> None:
        catalog = json.loads((ROOT / "acceptance.json").read_text(encoding="utf-8"))
        self.assertEqual(catalog["format_version"], 2)
        stages = catalog["stages"]
        for key in ("SB0", "SB1", "SB2", "SB3", "SB4", "SB2-G", "SB5", "SB6", "SB7"):
            self.assertIn(key, stages)
        self.assertEqual(stages["SB1"], [
            "K01", "K02", "K03", "K04", "K05", "K06", "K07", "K08", "K09",
            "L01", "L02", "L03",
        ])
        self.assertEqual(stages["SB2"], ["R01"])


class TestBaselineMatrix(unittest.TestCase):
    def test_matrix_lists_existing_physics_ctests(self) -> None:
        matrix = json.loads((ROOT / "baseline_cpu_matrix.json").read_text(encoding="utf-8"))
        names = set(matrix["existing_physics_ctests"])
        for required in (
            "UnitPhysicsSimulation",
            "UnitPhysicsComponents",
            "UnitTestPhysicsJoints",
            "UnitTestPhysicsCharacter",
            "UnitHierarchyPhysics",
        ):
            self.assertIn(required, names)
        self.assertIn("soft_body_off", matrix["build_variants"])
        self.assertEqual(matrix["gpu_device_list"], "deferred_to_SB2-G")


if __name__ == "__main__":
    unittest.main(verbosity=2)
