"""Synthetic evidence only. No graphics device is opened by these tests."""
from __future__ import annotations

from contextlib import redirect_stderr, redirect_stdout
import io
import json
import os
import re
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from Tools.RenderBaseline import p1_sc_readback as roi
from Tools.RenderBaseline import run_p1_stress as stress
from Tools.RenderBaseline.test_p1_stress import trace, write_trace


def _tile(ticket, first):
    # Each 8x8 ROI begins on phase zero. Give refreshed columns unique
    # radiance and leave the other columns untouched until first refreshed.
    data = bytearray()
    for x in range(64):
        refreshed = ticket - (ticket - 1 - x) % 4
        data.extend(struct.pack("<4e", refreshed, 0, 0, 1) if refreshed >= first else bytes(8))
    return bytes(data)


def _fixture(folder, *, tile_at=_tile):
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
                       ("previous", first + 3 + (ticket - 2) % 3, ticket - 1 if row["step"] > 2 else 0),
                       ("tile-output", 2000 + (ticket - 1) % 3, ticket)]
            if row["step"] > 2:
                entries.append(("tile-previous", 2000 + (ticket - 2) % 3, ticket - 1))
        directory = folder / "roi" / f"frame-{ticket}"
        directory.mkdir(parents=True)
        items = []
        for role, handle, value in entries:
            tile = role.startswith("tile-")
            scale = 8 if tile else 1
            side = 64 // scale
            for j, (x, y) in enumerate(roi.REGIONS):
                name = f"pass-{len(items) + 1}-resource-0-v0.raw"
                file = directory / name
                if (tile, value) in cache:
                    os.link(cache[tile, value], file)
                else:
                    cache[tile, value] = file
                    file.write_bytes(tile_at(value, ticket - row["step"] + 2) if tile else
                                     struct.pack("<4e", value, 0, 0, int(bool(value))) + bytes(roi.SIZE - 8))
                items.append(dict(name=f"{role}.{j}", file=name, physical=handle, status="captured",
                                  source_x=x // scale, source_y=y // scale, source_offset=0,
                                  width=side, height=side, depth=1, bpp=8, format=55, bytes=side * side * 8,
                                  **{"pass": "P1.SCRecovery"}))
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
            windows = set(env["LUMEN_COMPARE_TEXTURE_ROIS"].split(";"))
            self.assertEqual(len(windows), 40)
            self.assertIn("P1.SCRecovery/tile-previous.3@248,248,8,8", windows)
            self.assertIn("P1.SCRecovery/tile-output.1@80,48,8,8", windows)
            self.assertEqual(env["PRIMAL_SC_RADIOSITY_STRIDE"], "4")
            folder = Path(env["PRIMAL_P1_TRACE"]).parent
            self.assertEqual(Path(env["LUMEN_COMPARE_DIR"]), folder / "roi")
            self.assertNotIn("PRIMAL_P1_TILE_EMA", env)
            stdout.write("[SurfaceCache] Initialized (atlas: 2048x2048, page: 32, max_cards: 4096)\n")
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
        self.assertTrue(evidence["tile_carry_observed"])
        self.assertFalse(evidence["tile_history_consumption_verified"])
        self.assertFalse(evidence["refreshed_ema_verified"])
        self.assertEqual(evidence["refresh_stride"], 4)
        self.assertEqual([g["clear"]["ticket"] for g in evidence["generations"]], [121, 132, 143])
        for group in evidence["generations"]:
            self.assertEqual([r["cold"] for r in group["reconstruct"]], [True] + [False] * 7)
            cold, *warm = group["reconstruct"]
            self.assertNotIn("tile-previous", cold["physical"])
            self.assertEqual(cold["tile"]["reset_from_old_slot"], 0 if group["generation"] == 1 else 192)
            self.assertTrue(all(r["tile"]["lit_carry"] > 0 for r in warm))
            self.assertTrue(any(r["tile"]["distinct_carry"] > 0 for r in warm))

    def test_tile_history_rejections(self):
        _fixture(self.root)
        groups = stress.read_recovery_trace(self.root / "p1.jsonl")["generations"]
        for ticket, role, field, value, error in [
                (123, "tile-output.0", "name", "tile-previous.0", "unexpected observation"),
                (123, "tile-output.0", "physical", -1, "invalid tile identity"),
                (123, "tile-output.1", "physical", 2000, "binding"),
                (123, "tile-output.1", "source_x", 640, "ROI"),
                (123, "tile-output.0", "width", 64, "ROI"),
                (124, "tile-previous.0", "physical", 2001, "binding"),
                (124, "tile-previous.0", "status", "map_failed", "binding"),
                (124, "tile-previous.0", "omit", None, "missing ROI"),
                (125, "tile-previous.0", "payload", _tile(123, 123), "N-1 tile bytes"),
                (126, "tile-output.0", "payload", _tile(123, 123), "tile carry differs"),
                (134, "tile-output.0", "payload", _tile(128, 123), "nonzero cold tile"),
                (134, "tile-output.0", "physical", 2002, "binding"),
                (135, "tile-previous.0", "payload", _tile(128, 123), "N-1 tile bytes"),
                (135, "tile-output.0", "payload", _tile(129, 123), "tile carry differs"),
                (145, "tile-output.0", "payload", bytes(511), "byte count")]:
            with self.subTest(ticket=ticket, field=field, role=role):
                path = self.root / "roi" / f"frame-{ticket}" / "capture.json"
                saved = path.read_bytes()
                meta = json.loads(saved)
                item = next(i for i in meta["resources"] if i["name"] == role)
                if field == "payload":
                    item["file"] = "pass-100-resource-0-v0.raw"
                    (path.parent / item["file"]).write_bytes(value)
                elif field == "omit":
                    meta["resources"].remove(item)
                else:
                    item[field] = value
                stress.native.write_json(path, meta)
                try:
                    with self.assertRaisesRegex(ValueError, error):
                        roi.check(self.root, groups)
                finally:
                    path.write_bytes(saved)

    def test_carry_requires_positive_distinguishable_history(self):
        black = bytes(512)
        with self.assertRaisesRegex(ValueError, "no lit tile carry"):
            roi._tile_carry(124, _tile(124, 124), black, None, None)
        with self.assertRaisesRegex(ValueError, "no distinguishable cold tile reset"):
            roi._tile_carry(134, _tile(134, 134), None, None, black)
        a, b = _tile(127, 123), _tile(126, 123)
        for older, old_slot in [(None, None), (b, black), (black, b)]:
            carry = roi._tile_carry(127, a, b, older, old_slot)
            self.assertGreater(carry["lit_carry"], 0)
            self.assertEqual(carry["distinct_carry"], 0)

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


class HistoryShaderGuards(unittest.TestCase):
    """Check the three PC sources and the mirrored Metal fixture, without opening a device."""

    def shaders(self, name):
        root = Path(__file__).resolve().parents[2]
        engine = root / "Engine/Graphics"
        sources = (
            engine / f"Vulkan/shaders/Lumen/{name}.comp",
            engine / f"RHI/Platforms/D3D12/Shaders/Lumen/{name}.comp.hlsl",
            engine / f"Metal/shaders/Lumen/{name}.metal",
        )
        self.assertEqual(sources[-1].read_bytes(), (root / f"EngineTest/shaders/Lumen/{name}.metal").read_bytes())
        for path in sources:
            lines = path.read_text(encoding="utf-8").splitlines()
            yield path.suffix, "".join("".join(line.split("//")[0].split()) for line in lines)

    def test_resolve_guards_carry_growth_and_blend(self):
        for suffix, code in self.shaders("SurfaceCacheIndirectResolve"):
            with self.subTest(suffix=suffix):
                self.assertRegex(code, r"hasHistory=[\w.]+\.frame_index>=2u&&tw>0\.0f?;")
                # Every fetch is immediately inside its guard. A ternary can be flattened.
                previous = r"(?:texelFetch\(prev_(?:tile_grid|indirect_out),|prev_(?:tile_grid|indirect_out)\.(?:read|Load)\()"
                fetches = re.findall(r"if\(([^{};]*)\)\{[^{};]*?=" + previous, code)
                expected = ["tileWasValid&&hasHistory", "hasHistory"]
                if suffix != ".metal":
                    growth = r"[\w.]+\.recon_enabled!=0u&&[\w.]+\.tile_growth_cap>0\.0f?&&currentEstimateValid&&tileWasValid&&hasHistory"
                    self.assertRegex(fetches[0], "^" + growth + "$")
                    expected *= 2
                    fetches = fetches[1:]
                self.assertEqual(fetches, expected)
                self.assertEqual(len(re.findall(previous, code)), 2 if suffix == ".metal" else 5)

    def test_feedback_does_not_read_a_cold_lighting_slot(self):
        for suffix, code in self.shaders("SurfaceCacheLightEval"):
            with self.subTest(suffix=suffix):
                read = r"(?:imageLoad\(prev_lighting_atlas,|prev_lighting_atlas(?:\[(?!\[)|\.read\())"
                self.assertEqual(len(re.findall(read, code)), 1)
                self.assertRegex(code, r"if\([\w.]+\.sc_params\.indirect_temporal_weight>0\.0f?&&"
                                       r"[\w.]+\.radiosity_solo==0u\)\{prev_light=" + read)
                self.assertRegex(code, r"if\([\w.]+\.radiosity_gate\.x!=0u\)\{(?:float4|vec4)tileSample=")


    def test_cold_nonrefresh_cannot_republish_a_stale_validity_bit(self):
        for suffix, code in self.shaders("SurfaceCacheIndirectResolve"):
            with self.subTest(suffix=suffix):
                self.assertRegex(code, r"elseif\(tileWasValid&&[\w.]+\.temporal_weight<=0\.0f?\)\{?"
                                       r"(?:atomicAnd|tile_valid\.InterlockedAnd|atomic_fetch_and_explicit)\([^;]*,~tvBit[,)]")
