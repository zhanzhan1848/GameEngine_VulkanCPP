"""Synthetic readback controls. No device or package export required."""
import json
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

if __package__:
    from . import capture_three_room as capture
else:
    import capture_three_room as capture


def fake_target(directory, fault):
    records = []
    def add(name, code, raw, region=(956,536,8,8)):
        x,y,w,h = region
        target = directory / f"{len(records)}.raw"
        target.write_bytes(raw)
        stage,label = name.split("/")
        records.append({"pass":stage,"name":label,"format":code,"status":"captured","file":target.name,
                        "source_x":x,"source_y":y,"width":w,"height":h,"bytes":len(raw)})
    for label in capture.LAYERS.values():
        add(label,55,b"\0"*512)
    if fault == "conflict":
        add(capture.LAYERS["direct"],55,b"\1"*512)
    add("GI.GBuffer/normal",32,(b"\0"*4 if fault=="normal" else bytes((128,255,127,255)))*64)
    add("GI.GBuffer/albedo",32,(b"\0"*4 if fault=="material" else bytes((128,128,128,255)))*64)
    add("GI.GBuffer/depth",78,struct.pack("<f",1 if fault=="depth" else .922)*64)
    add("WorldBounceReference/WorldBounceIrradiance",55,
        struct.pack("<4e",0,0,0,int(fault!="coverage"))*4,(14,8,2,2))
    spot = (2,1,1,0, *capture.three_room.SOURCE,0, 1,1,1,0 if fault=="spot" else 100, 0,0,1,
            capture.three_room.room.C_OUT,capture.three_room.room.C_IN,.005,0,0, 31,2,1,1, *([0]*8))
    add("SurfaceCache.WorldLights/table",0,struct.pack("<4I16f4I8f",*spot),(0,0,0,0))
    (directory/"capture.json").write_text(json.dumps(dict(ordinal=33,complete=True,resources=records)))


class ThreeRoomReadback(unittest.TestCase):
    def test_valid_black_has_geometry_and_ray_coverage(self):
        with TemporaryDirectory() as tmp, patch.object(capture, "FRAMES", range(33,34)):
            d=Path(tmp)/"frame-33"
            d.mkdir()
            fake_target(d,None)
            self.assertEqual(capture.validate_inputs(Path(tmp),"target")["valid_receiver_frames"],1)
            for fault in ("normal","material","depth","coverage","spot","conflict"):
                fake_target(d,fault)
                with self.subTest(fault=fault), self.assertRaises(ValueError):
                    capture.validate_inputs(Path(tmp),"target")

    def test_no_missing_frames(self):
        with self.assertRaises(ValueError):
            capture.summarize({f: ((0,0,0),0) for f in range(33,96)})

    def test_tiny_signal_cannot_be_hidden_by_relay_threshold(self):
        dark = dict(peak_abs=[0,0,0], mean=[0,0,0])
        result = dict(layers=dict(direct=dark,indirect=dict(dark),composite=dark))
        ref = dict(fine=dict(target_two=[.000263,0,0]))
        capture.verify("target",result,ref)
        result["layers"]["indirect"]["peak_abs"] = [.00001,0,0]
        with self.assertRaises(ValueError):
            capture.verify("target",result,ref)


if __name__ == "__main__":
    unittest.main()
