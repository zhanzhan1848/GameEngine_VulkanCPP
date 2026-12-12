"""CPU-only regressions for the opt-in D3D12 twin diagnostic."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

if __package__:
    from . import d3d12_twin_audit as audit
else:
    import d3d12_twin_audit as audit


HEADER = """; Resource Bindings:
;
; Name Type Format Dim ID HLSL Bind Count
; ----- ----- ---- ---- ---- ---- ----
"""
TABLE = HEADER + """; Input texture byte r/o T0 t7,space2 2
; Output UAVunorm_f32 2d U0 u8,space1 1
;
"""
LOG = """[PRIMAL:INFO][RHI.D3D12] [P1Twin] shader pso=1 stage=CS bytes=64 fnv64=401
[P1Twin] row pso=1 space=2 binding=7 element=1 count=2 offset=3 peer=1 uav=1 twin=0 image=0 paired=1 stale=0 layout=1 uses=3 first=1 set=11 generation=1 base=100 owner=1 epoch=3
[P1Twin] end version=1 stages=1 rows=1 missing=1 observed=1 accesses=3 submitted=2 invalid=0
"""


def resolve(stage, size, fingerprint):
    return "Pass.cso", audit.dump_bindings(TABLE)


class TestTwinAudit(unittest.TestCase):
    def test_array_space_and_natural_slot(self):
        result = audit.inspect(LOG, resolve)
        self.assertEqual(result["status"], "observed")
        row = result["rows"][0]
        self.assertEqual(row["missing_access"], [])
        self.assertEqual(row["peer_access"][0]["name"], "Input")
        self.assertEqual(audit.dump_bindings(TABLE)[1]["format"], "unorm_f32")

    def test_live_twin_and_natural_registers(self):
        tests = [LOG.replace("space=2", "space=1"),
                 LOG.replace("uav=1 twin=0", "uav=0 twin=1")]
        for text in tests:
            result = audit.inspect(text, resolve)
            self.assertEqual(result["status"], "failed")
            self.assertIn("shader declares skipped register", result["rows"][0]["problems"])

    def test_every_graphics_stage_checked(self):
        text = (LOG.replace("stage=CS", "stage=VS").replace("stages=1", "stages=2")
                .replace("space=2", "space=1"))
        text = "[P1Twin] shader pso=1 stage=PS bytes=23 fnv64=987\n" + text
        result = audit.inspect(text, lambda *args: resolve(*args) if args[0] == "PS" else ("vs.cso", []))
        self.assertEqual(result["status"], "failed")
        self.assertEqual(result["rows"][0]["missing_access"][0]["product"], "Pass.cso")

    def test_unknown_and_stale_never_accepted(self):
        for key, value in (("layout=1", "layout=0"), ("image=0", "image=1"), ("peer=1", "peer=3"),
                           ("stale=0", "stale=1"), ("paired=1", "paired=0"), ("invalid=0", "invalid=1"),
                           ("missing=1", "missing=2"), ("submitted=2", "submitted=0")):
            with self.subTest(key=key):
                self.assertEqual(audit.inspect(LOG.replace(key, value), resolve)["status"], "failed")

    def test_bad_accounting(self):
        for text in ("", LOG + LOG, LOG.replace("stages=1", "stages=2"), LOG.replace("uses=3", "uses=2"),
                     LOG.replace("element=1", "element=2"), LOG.replace("generation=1", "generation=0"),
                     LOG.replace("stage=CS", "stage=PS"), LOG.replace("twin=0 ", ""), LOG.split("\n", 1)[1]):
            with self.subTest(text=text), self.assertRaises(ValueError):
                audit.inspect(text, resolve)

    def test_reject_partial_or_ambiguous_reflection(self):
        for text in ("", TABLE + TABLE, TABLE.rstrip()[:-1], TABLE.replace("T0", "U0"),
                     TABLE.replace("UAVunorm_f32", "UAVunknownformat"),
                     TABLE.replace("t7,space2 2", "t7,space2 unbounded"),
                     TABLE.replace("; Output", "; Other texture byte r/o T1 t8,space2 1\n; Output")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                audit.dump_bindings(text)

    def test_unknown_and_ambiguous_artifacts(self):
        products = object.__new__(audit.Products)
        products.index = {("CS", 64, 401): [("a.cso", "aaa"), ("b.cso", "bbb")]}
        for key in (("CS", 64, 401), ("VS", 64, 401), ("CS", 64, 402)):
            with self.assertRaises(ValueError):
                products.resolve(*key)

    def test_reject_compiler_mismatch(self):
        with TemporaryDirectory() as tmp, patch.object(audit.dxil, "compiler_version", return_value="new"):
            folder = Path(tmp) / "EngineTest/shaders/d3d12"
            folder.mkdir(parents=True)
            (folder / audit.dxil.MANIFEST).write_text(json.dumps(dict(manifest_version=2, tools=dict(dxc="old"))))
            with self.assertRaisesRegex(ValueError, "DXC version"):
                audit.Products(folder)

    def test_keep_all_findings_on_failure(self):
        with TemporaryDirectory() as tmp, patch.object(audit, "Products") as ctor:
            root = Path(tmp)
            (root / "player.log").write_text(LOG)
            (root / "render.log").write_text(LOG.replace("stale=0", "stale=1"))
            output = root / "report.json"
            products = ctor.return_value
            products.version, products.sha, products.reflections = "dxc", "abc", {}
            products.resolve = resolve
            self.assertEqual(audit.main(["--log", str(root), "--out", str(output)]), 1)
            report = json.loads(output.read_text())
            self.assertEqual(report["status"], "failed")
            self.assertEqual({v["status"] for v in report["logs"].values()}, {"observed", "failed"})


if __name__ == "__main__":
    unittest.main()
