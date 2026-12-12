"""Synthetic evidence only. No graphics device is opened by these tests."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from Tools.RenderBaseline import p1_sc_readback as roi
from Tools.RenderBaseline import run_p1_stress as stress
from Tools.RenderBaseline.test_p1_stress import trace, write_trace


def _fixture(folder):
    rows = trace(recovery=True)
    for row in rows:
        if row["event"] == "resource":
            row["rhi_backing"] = (1 << 63) | (1000 + row["id"])
    write_trace(folder / "p1.jsonl", rows)
    cache = {}
    for row in rows:
        if row["event"] != "submitted" or not row["cycle"] or row["step"] in (1, 10):
            continue
        ticket = row["ticket"]
        first = 1001 + 6 * (row["cycle"] - 1)
        if row["step"] == 0:
            entries = [(f"clear-{i}", first + i, 0) for i in range(6)]
        else:
            entries = [("output", first + 3 + (ticket - 1) % 3, ticket),
                       ("previous", first + 3 + (ticket - 2) % 3, ticket - 1 if row["step"] > 2 else 0)]
        directory = folder / "roi" / f"frame-{ticket}"
        directory.mkdir(parents=True)
        items = []
        for role, handle, value in entries:
            for j, (x, y) in enumerate(roi.REGIONS):
                name = f"pass-{len(items) + 1}-resource-0-v0.raw"
                file = directory / name
                if value in cache:
                    os.link(cache[value], file)
                else:
                    cache[value] = file
                    file.write_bytes(struct.pack("<4e", value, 0, 0, int(bool(value))) + bytes(roi.SIZE - 8))
                items.append(dict(name=f"{role}.{j}", file=name, physical=handle, status="captured",
                                  source_x=x, source_y=y, source_offset=0, width=64, height=64, depth=1,
                                  bpp=8, format=55, bytes=32768, **{"pass": "P1.SCRecovery"}))
        stress.native.write_json(directory / "capture.json", dict(schema=1, engine="primal", ordinal=ticket,
                                 engine_frame=ticket - 1, gi_age_after_render=row["gi_frame"] + 1,
                                 complete=True, completion_checked=True, resources=items))


class TestReadback(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_mode_and_receipt(self):
        def fake_assets(asset_dir, cache, report):
            cache.write_bytes(b"sdf")
            report["sdf_sha256"] = stress.native.digest(cache)

        def fake_host(command, *, env, cwd, stdout, stderr, timeout):
            self.assertEqual(env["PRIMAL_P1_INDIRECT_RECOVERY"], "1")
            self.assertEqual(env["SPONZA_MAX_FRAMES"], "153")
            self.assertNotIn("SPONZA_TIMING_ONLY", env)
            self.assertNotIn("LUMEN_COMPARE_PREP_VIEWS", env)
            self.assertEqual(env["LUMEN_COMPARE_RAW_STARTUP"], "1")
            self.assertEqual(env["LUMEN_COMPARE_PASSES"], "P1.SCRecovery")
            self.assertEqual(list(map(int, env["LUMEN_COMPARE_FRAMES"].split(","))),
                             [first + step for first in (121, 132, 143) for step in (0, *range(2, 10))])
            self.assertEqual(len(set(env["LUMEN_COMPARE_TEXTURE_ROIS"].split(";"))), 32)
            folder = Path(env["PRIMAL_P1_TRACE"]).parent
            self.assertEqual(Path(env["LUMEN_COMPARE_DIR"]), folder / "roi")
            _fixture(folder)
            return subprocess.CompletedProcess(command, 0)

        out = self.root / "output"
        binary = self.root / "host"
        binary.write_bytes(b"fixture")
        (self.root / "Sponza.model").write_bytes(b"fixture")
        argv = ["--binary", str(binary), "--backend", "vulkan", "--asset-dir", str(self.root),
                "--shader-root", str(self.root), "--out", str(out), "--indirect-readback"]
        with patch.object(stress.native, "git", side_effect=["a" * 40, ""]), \
             patch.object(stress.native, "prepare_v5_assets", side_effect=fake_assets), \
             patch.object(stress.native, "shader_inputs", return_value={"shader": "1" * 64}), \
             patch.object(stress.native, "scene_observation", return_value={"adapter": "fixture"}), \
             patch.object(stress.native, "v5_observation", return_value={}), \
             patch.dict(os.environ, LUMEN_COMPARE_PASSES="SurfaceCache", LUMEN_COMPARE_PREP_VIEWS="5"), \
             patch.object(stress.subprocess, "run", side_effect=fake_host) as host, \
             redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(stress.main(argv), 0)
        self.assertEqual(host.call_count, 1)
        report = json.loads((out / "report.json").read_text())
        self.assertIn("--indirect-readback", report["rerun_command"])
        info = report["runs"]["both"]["indirect_payload_readback"]
        receipt = out / "both" / "indirect-roi.json"
        self.assertEqual(info["sha256"], stress.native.digest(receipt))
        evidence = json.loads(receipt.read_text())
        self.assertFalse(evidence["full_atlas_verified"])
        self.assertEqual([g["clear"]["ticket"] for g in evidence["generations"]], [121, 132, 143])
        for group in evidence["generations"]:
            self.assertEqual([r["cold"] for r in group["reconstruct"]], [True] + [False] * 7)

    def test_refuse_missing_invalid_and_stale_evidence(self):
        _fixture(self.root)
        groups = stress.read_recovery_trace(self.root / "p1.jsonl")["generations"]
        for ticket, field, value in [(121, "complete", False), (121, "completion_checked", False),
                                     (121, "ordinal", 120), (121, "gi_age_after_render", 121),
                                     (121, "engine_frame", 121), (121, "physical", 1002),
                                     (121, "source_x", 1), (121, "format", 54), (121, "status", "map_failed"),
                                     (121, "bytes", 1), (121, "file", "pass-2-resource-0-v0.raw"),
                                     (121, "name", "clear-0.1"), (121, "pass", "SurfaceCache.LightEval"),
                                     (121, "resources", []), (123, "physical", 1005), (132, "physical", 1001),
                                     (121, "nonzero", 1), (123, "previous", 1), (124, "previous", 1),
                                     (123, "short", 0), (123, "all_zero", 0)]:
            with self.subTest(ticket=ticket, field=field):
                path = self.root / "roi" / f"frame-{ticket}" / "capture.json"
                meta = json.loads(path.read_text())
                if field in meta:
                    meta[field] = value
                elif field in meta["resources"][0]:
                    meta["resources"][0][field] = value
                else:
                    # Never modify hard-linked fixture data in place.
                    payload = b"" if field == "short" else bytes([value]) * roi.SIZE
                    file = path.parent / "pass-100-resource-0-v0.raw"
                    file.write_bytes(payload)
                    if field == "all_zero":
                        for i in range(4):
                            target = file.with_name(f"pass-{100+i}-resource-0-v0.raw")
                            if i:
                                os.link(file, target)
                            meta["resources"][i]["file"] = target.name
                    else:
                        meta["resources"][4 if field == "previous" else 0]["file"] = file.name
                saved = path.read_bytes()
                stress.native.write_json(path, meta)
                with self.assertRaises(ValueError):
                    roi.check(self.root, groups)
                path.write_bytes(saved)
        (self.root / "roi" / "frame-121" / "pass-1-resource-0-v0.raw").unlink()
        with self.assertRaises(OSError):
            roi.check(self.root, groups)

    def test_rgba16f(self):
        for pixel in [(0, 0, 0, 1), (0, 0, 0, 0), (1, 0, 0, 0), (1, 0, 0, 0.5), (-1, 0, 0, 1),
                      (1, 0, float("nan"), 1), (1, 0, float("inf"), 1), (1, 0, 0, float("nan"))]:
            with self.subTest(pixel=pixel), self.assertRaises(ValueError):
                roi._radiance(struct.pack("<4e", *pixel), 123)
