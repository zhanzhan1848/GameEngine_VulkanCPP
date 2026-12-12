"""Synthetic tile EMA receipts for the Vulkan SC recovery readback. No GPU needed."""
from __future__ import annotations

import json
from pathlib import Path
import struct
import tempfile
import unittest

from Tools.RenderBaseline import p1_sc_readback as roi, run_p1_stress as stress
from Tools.RenderBaseline.test_p1_sc_readback import _fixture


def _float(value):
    return struct.unpack("<f", struct.pack("<f", value))[0]


def _half(value):
    return struct.unpack("<e", struct.pack("<e", value))[0]


def _frames(first, constant_phase=False):
    """Independent scalar scene. The four windows see identical inputs, at different indices."""
    previous = [(0., False)] * 64
    for ticket in range(first, first + 8):
        warm = ticket != first
        weight = _float(.9) if warm else 0.
        tiles, records = bytearray(), bytearray()
        for i, (p, valid) in enumerate(previous):
            active = i % 4 == (ticket - 1) % 4
            rays = 32 if active else 0
            # Include empty traces and a refreshed tile without sufficient valid hits.
            if i == 63:
                rays = 0
            hits = 3 if active and valid and i == 11 else rays
            estimate = hits >= 4
            raw = (8. if valid else 1.) if estimate else 0.
            if constant_phase and estimate and valid and i % 4 == (first - 1) % 4:
                raw = p
            carry, blend = valid and not estimate, warm and estimate
            growth = valid and estimate
            incident = min(raw, _float(p + _float(p / 2 + _float(.02)))) if growth else raw
            mixed = _float(incident * (1 - weight) + p * weight)
            result = p if carry else mixed
            used = carry or blend
            history = (p, 0., 0.) if used else (-1.,) * 3
            flags = sum(int(flag) << bit for bit, flag in enumerate(
                (active, valid, estimate, warm, growth, carry, blend)))
            previous[i] = _half(result), estimate or carry
            tiles.extend(struct.pack("<4e", result, 0., 0., float(estimate or carry)))
            records.extend(struct.pack("<5I11f", ticket, i, rays, hits, flags, weight, .5,
                                       raw, 0., 0., *history, result, 0., 0.))
        payload = bytearray()
        for x, y in ((0, 0), (80, 48), (156, 104), (248, 248)):
            for i in range(64):
                probe = (y + i // 8) * 256 + x + i % 8
                struct.pack_into("<I", records, i * 64 + 4, probe)
            payload.extend(records)
        yield ticket, (bytes(tiles), bytes(payload))


class TileEMA(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def capture(self, constant_phase=False):
        frames = dict(pair for first in (123, 134, 145) for pair in _frames(first, constant_phase))
        _fixture(self.root, tile_at=lambda ticket, first: frames[ticket][0])
        self.groups = stress.read_recovery_trace(self.root / "p1.jsonl")["generations"]
        for ticket, (_, payload) in frames.items():
            folder = self.root / "roi" / f"frame-{ticket}"
            (folder / "slice-17.raw").write_bytes(payload)
            path = folder / "capture.json"
            meta = json.loads(path.read_bytes())
            meta["resources"].append(dict(name="tile-ema", physical=3040, status="captured",
                                          width=0, height=0, depth=1, format=0, bpp=0, bytes=16384,
                                          index=0, version=0, source_x=0, source_y=0, source_offset=64,
                                          file="slice-17.raw", **{"pass": "P1.SCRecovery"}))
            stress.native.write_json(path, meta)

    def test_replay_and_opt_in(self):
        self.capture()
        settings = {}
        roi.configure(settings, self.root, 120, 10, 3, ema=True)
        self.assertEqual(settings["PRIMAL_P1_TILE_EMA"], "1")
        self.assertEqual(len(settings["LUMEN_COMPARE_TEXTURE_ROIS"].split(";")), 40)
        with self.assertRaisesRegex(ValueError, "unexpected"):
            roi.check(self.root, self.groups)
        receipt = roi.check(self.root, self.groups, ema=True)
        self.assertTrue(receipt["refreshed_ema_verified"])
        self.assertTrue(receipt["tile_history_consumption_verified"])
        self.assertFalse(receipt["full_atlas_verified"])
        self.assertEqual(receipt["schema"], 3)
        for group in receipt["generations"]:
            frames = group["reconstruct"]
            self.assertEqual(len(frames), 8)
            self.assertTrue(all("tile-ema" in r["raw_sha256"] for r in frames))
            self.assertEqual(frames[0]["ema"]["mix_fetches"], 0)
            self.assertEqual(frames[0]["ema"]["carry_fetches"], 0)
            self.assertEqual(sum(r["ema"]["rounding"]["rtz_only"] for r in frames), 0)
            self.assertGreater(sum(r["ema"]["rounding"]["rne_only"] for r in frames), 0)
            self.assertGreater(sum(r["ema"]["clamped_tiles"] for r in frames), 0)
            self.assertEqual({r["tile"]["phase"] for r in frames if r["ema"]["distinct_mix"]}, set(range(4)))

    def test_rtz_and_storage_drift(self):
        value = _float(1.0008)
        record = struct.pack("<5I11f", 123, 2, 32, 30, 5, 0., .5, value, 0., 0., -1., -1., -1., value, 0., 0.)
        for stored, mode in ((1., "rtz_only"), (_half(value), "rne_only"), (1.002, None)):
            with self.subTest(stored=stored):
                def run():
                    output = struct.pack("<4e", stored, 0., 0., 1.)
                    return roi.p1_tile_ema.check_frame(123, [2], 4, record, output, None)
                if mode:
                    self.assertEqual(run()["rounding"], {"both": 2, "rne_only": int(mode == "rne_only"),
                                                        "rtz_only": int(mode == "rtz_only")})
                else:
                    with self.assertRaisesRegex(ValueError, "half storage"):
                        run()

    def test_no_distinguishable_mix(self):
        self.capture(constant_phase=True)
        with self.assertRaisesRegex(ValueError, "distinguishable warm EMA"):
            roi.check(self.root, self.groups, ema=True)

    def test_slice_identity_and_layout(self):
        self.capture()
        folder = self.root / "roi/frame-124"
        path = folder / "capture.json"
        saved = path.read_bytes()
        for key, value in (("source_offset", 0), ("index", 3), ("bytes", 16380), ("format", 55),
                           ("physical", 3041), ("physical", -1), ("file", "../slice-17.raw"),
                           ("status", "map_failed"), ("pass", "Other"), ("omit", None), ("duplicate", None)):
            with self.subTest(key=key):
                meta = json.loads(saved)
                items = meta["resources"]
                if key == "omit":
                    items.pop()
                elif key == "duplicate":
                    items.append(items[-1])
                else:
                    items[-1][key] = value
                stress.native.write_json(path, meta)
                with self.assertRaises(ValueError):
                    roi.check(self.root, self.groups, ema=True)
        path.write_bytes(saved)
        (folder / "slice-17.raw").write_bytes(bytes(16380))
        with self.assertRaisesRegex(ValueError, "byte count"):
            roi.check(self.root, self.groups, ema=True)
        with self.assertRaises(ValueError):
            roi.check(self.root, self.groups[:1], ema=True)

    def test_reject_record_mutations(self):
        self.capture()
        # Ticket 123 is cold, with tile 2 active. Ticket 124 carries tile
        # 2 and first updates tile 3. Ticket 127 refreshes a warm tile 2.
        for ticket, i, word, value in (
                (123, 0, 0, 124), (123, 64, 1, 0), (123, 0, 2, 1), (123, 2, 2, 31),
                (123, 2, 3, 33), (123, 2, 4, 13), (123, 2, 5, .9), (123, 2, 6, .1),
                (123, 0, 7, 9.), (123, 2, 7, float("inf")), (123, 0, 10, 0.),
                (124, 2, 4, 10), (124, 2, 10, .5), (124, 3, 4, 13), (124, 3, 10, 1.),
                (127, 2, 4, 111), (127, 2, 4, 95 | 128), (127, 2, 4, 95 | 256),
                (127, 2, 5, .5), (127, 2, 6, .25), (127, 2, 7, 1.), (127, 2, 10, .8),
                (127, 2, 13, 1.), (127, 2, 13, 1.52), (127, 2, 13, 1.7),
                (127, 2, 13, float("nan")), (127, 1, 13, -1.)):
            with self.subTest(ticket=ticket, i=i, word=word):
                file = self.root / "roi" / f"frame-{ticket}/slice-17.raw"
                saved = file.read_bytes()
                data = bytearray(saved)
                struct.pack_into("<I" if word < 5 else "<f", data, 64 * i + word * 4, value)
                file.write_bytes(data)
                try:
                    with self.assertRaises(ValueError):
                        roi.check(self.root, self.groups, ema=True)
                finally:
                    file.write_bytes(saved)
