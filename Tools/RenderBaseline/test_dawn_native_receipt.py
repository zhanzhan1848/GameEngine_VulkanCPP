"""CPU-only checks for one native Dawn Sponza session."""

import hashlib
import json
from pathlib import Path
import tempfile
import unittest

from Tools.RenderBaseline.dawn_native_receipt import build_dawn_native_receipt, main


def _records():
    def atlas(handle):
        return dict(handle=str(handle), width=2048, height=2048, format="rgba16f", logicalBytes=33554432)

    rows = []
    for frame in range(90, 105):
        slot = frame % 3
        w, h = (960, 540) if 93 <= frame <= 101 else (1280, 720)
        ddgi, spgi = ("20", "21") if 96 <= frame <= 98 else ("19", "19")
        rows.append(dict(frame=frame, slot=slot, width=w, height=h, world="19", ddgi=ddgi, spgi=spgi,
                         indirectActive=True, noDirect=atlas(slot + 1), indirect=atlas(slot + 4), event="frame",
                         requestedWidth=w, requestedHeight=h, clientWidth=w, clientHeight=h,
                         clientUnit="appkit_points", sizeFallback="none"))
    rows.append(dict(event="complete", framesRendered=108, observations=15, displayFallbackFrames=0,
                     tier="Balanced", bounceSamples=128, internalWidth=2560, internalHeight=1440,
                     validationErrorCount=0, deviceLost=False, status="observed",
                     adapter="Apple M3", adapterType="integrated_gpu", nativeBackend="metal", softwareAdapter=False))
    return rows


def _log(rows, prefix=""):
    return ("\n".join([
        "[DawnSponza] Loaded 393 meshes", "[DawnSponza] Bind groups: 393 OK, 0 FAILED",
        "World GI multi-light active: lights=5 tier=Balanced bounce=128spp",
        "[DawnSponza] Initialized. Rendering Sponza at 2560x1440",
        *(prefix + json.dumps(row) for row in rows),
        "clean bounded exit at frame 108", "",
    ])).encode()


class DawnNativeReceiptTests(unittest.TestCase):
    def test_native_frames_and_cli(self):
        with tempfile.TemporaryDirectory() as root:
            source, dest = Path(root) / "native.log", Path(root) / "result.json"
            for prefix in ("", "[P1Dawn] ", "[PRIMAL:INFO][P1Dawn] "):
                raw = _log(_records(), prefix)
                source.write_bytes(raw)
                argv = ["--log", str(source), "--out", str(dest), "--exit-code"]
                self.assertEqual(main(argv + ["0"]), 0)
                report = json.loads(dest.read_bytes())
                self.assertEqual(report["status"], "observed")
                self.assertEqual(report["log_sha256"], hashlib.sha256(raw).hexdigest())
                self.assertTrue(report["hardware_verified"] and report["lifecycle_verified"])
                self.assertFalse(report["p1_signed_off"])
                self.assertEqual(report["atlas_logical_bytes"], 6 * 2048 * 2048 * 8)
                self.assertEqual(report["frames"], _records()[:-1])
                self.assertNotIn("canvasWidth", report["frames"][0])
            self.assertEqual(main(argv + ["7"]), 1)
            self.assertEqual(json.loads(dest.read_bytes())["status"], "failed")

    def test_older_observations_do_not_establish_hardware(self):
        rows = _records()
        for item in rows[:-1]:
            item.pop("event")
        for key in ("adapter", "adapterType", "nativeBackend", "softwareAdapter"):
            rows[-1].pop(key)
        report = build_dawn_native_receipt(_log(rows), exit_code=0)
        self.assertTrue(report["lifecycle_verified"])
        self.assertFalse(report["hardware_verified"])
        self.assertEqual(report["status"], "hardware_unverified")

    def test_incomplete_wrong_or_aliased_lifecycle(self):
        for change in (
            lambda rows: rows.pop(),
            lambda rows: rows.pop(2),
            lambda rows: rows.append(rows[-1]),
            lambda rows: rows[1].update(frame=92),
            lambda rows: rows[3].update(slot=1),
            lambda rows: rows[8].update(indirectActive=False),
            lambda rows: rows[4].update(width=1280),
            lambda rows: rows[12].update(clientWidth=960),
            lambda rows: rows[7].update(requestedHeight=720),
            lambda rows: rows[6].update(ddgi="19"),
            lambda rows: rows[9].update(spgi="21"),
            lambda rows: rows[10].update(world="44", spgi="44", ddgi="44"),
            lambda rows: rows[7]["noDirect"].update(handle="99"),
            lambda rows: rows[3]["indirect"].update(logicalBytes=0),
            lambda rows: rows[2].update(sizeFallback="native_backbuffer_extent_mismatch"),
            lambda rows: [r["indirect"].update(handle=r["noDirect"]["handle"]) for r in rows[:-1]],
        ):
            rows = _records()
            change(rows)
            report = build_dawn_native_receipt(_log(rows), exit_code=0)
            self.assertEqual(report["status"], "failed", change)

    def test_reject_wrong_terminal_software_and_device_errors(self):
        for edits in (dict(tier="High"), dict(bounceSamples=64), dict(internalWidth=1280),
                      dict(observations=14), dict(framesRendered=105), dict(deviceLost=True),
                      dict(validationErrorCount=1), dict(validationErrorCount=False),
                      dict(status="display_fallback"), dict(displayFallbackFrames=1),
                      dict(softwareAdapter=True), dict(adapter="unknown"), dict(adapterType="cpu"),
                      dict(adapter="Google SwiftShader"), dict(nativeBackend="unknown")):
            rows = _records()
            rows[-1].update(edits)
            self.assertEqual(build_dawn_native_receipt(_log(rows), exit_code=0)["status"], "failed", edits)
        raw = _log(_records())
        for broken in (raw + b"[DawnDevice] Device error (Validation): bad descriptor",
                       raw + b"[DawnDevice] Device lost (Destroyed)", raw + b"GPU fault",
                       raw.replace(b"Loaded 393 meshes", b"Loaded 0 meshes"),
                       raw.replace(b"clean bounded exit", b"aborted"),
                       raw.replace(b'"event": "complete"', b'"event":"unknown","event":"complete"'),
                       raw + b"{broken"):
            self.assertEqual(build_dawn_native_receipt(broken, exit_code=0)["status"], "failed")


if __name__ == "__main__":
    unittest.main()
