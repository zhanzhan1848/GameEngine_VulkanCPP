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


ATLAS = "Lumen/SurfaceCacheAtlasInit.comp.cso"
CD = "; cd texture byte r/o T0 t5 1\n"
UAV = "; output UAV byte r/w U0 u6 1\n"


HEAP = ("[D3D12DescriptorHeaps] heaps ready: cbvSrvUav=131072 (persistent 8192, per-slot 40960), "
        "stableTables=1, sampler=2048 (persistent 512, per-slot 512), rtv=256, dsv=64, gen=1\n")


def exact_log(views=((1, 5, 1, 0),)):
    psos = sorted({pso for pso, *_ in views})
    lines = [f"[P1Twin] shader pso={pso} stage=CS bytes=64 fnv64={pso}" for pso in psos]
    for pso, binding, offset, image in views:
        lines.append(f"[P1Twin] exact pso={pso} space=0 binding={binding} offset={offset} image={image} "
                     "uses=3 first_fence=2 last_fence=3")
    lines.append(f"[P1Twin] end version=2 stages={len(psos)} rows=0 missing=0 observed=0 accesses=0 "
                 f"submitted=2 invalid=0 exact_rows={len(views)} exact_uses={3*len(views)}")
    return HEAP + "\n".join(lines) + "\n"


def reflect(name=ATLAS, table=CD + UAV):
    def resolve_cs(stage, size, fingerprint):
        product, rows = (ATLAS, CD + UAV) if fingerprint == 1 else (name, table)
        return product, audit.dump_bindings(HEADER + rows + ";\n")
    return resolve_cs


class TestExactReads(unittest.TestCase):
    def test_positive_evidence_required(self):
        result = audit.inspect(exact_log(), reflect(), require_exact=True)
        self.assertEqual(result["status"], "observed")
        self.assertEqual(result["rows"], [])
        self.assertTrue(result["exact"][0]["declared"])
        self.assertEqual(result["exact"][0]["product"], ATLAS)
        self.assertEqual(audit.inspect(LOG, resolve, require_exact=True)["status"], "failed")
        for version in ("version=1", "version=2"):
            end = f"[P1Twin] end {version} stages=0 rows=0 missing=0 observed=0 accesses=0 submitted=0 invalid=0"
            if version == "version=2":
                end += " exact_rows=0 exact_uses=0"
            self.assertEqual(audit.inspect(end, reflect())["status"], "failed")
        for name, rows in (("Other.comp.cso", CD), (ATLAS, UAV), (ATLAS, CD.replace("t5", "t4"))):
            self.assertEqual(audit.inspect(exact_log([(2, 5, 1, 0)]), reflect(name, rows))["status"], "failed")

    def test_exact_requires_one_real_stable_heap_initialization(self):
        for prefix in ("", "[PRIMAL:INFO][RHI] ", "79: "):
            text = (prefix + exact_log()).replace("\n", "\r\n")
            self.assertEqual(audit.inspect(text, reflect())["status"], "observed")
        body = exact_log().removeprefix(HEAP)
        old = HEAP.replace("stableTables=1, ", "")
        disabled = HEAP.replace("stableTables=1", "stableTables=0")
        for init in ("", old, disabled, HEAP + HEAP, disabled + HEAP, HEAP + old, HEAP + HEAP[:40] + "\n",
                     old + "stableTables=1\n", "echo " + HEAP, HEAP.replace("stableTables=1", "stableTables=10"),
                     HEAP.replace("stableTables=1", "unstableTables=1"), HEAP.replace("gen=1", "gen=2"),
                     HEAP.replace("stableTables=1", "stableTables=1, stableTables=0")):
            with self.subTest(init=init):
                result = audit.inspect(init + body, reflect())
                self.assertEqual(result["status"], "failed")
                self.assertIn("stableTables=1", " ".join(result["issues"]))
        self.assertEqual(audit.inspect(body + HEAP, reflect())["status"], "failed")
        self.assertEqual(audit.inspect(old + LOG, resolve)["status"], "observed")

    def test_strict_cli_checks_every_log(self):
        with TemporaryDirectory() as tmp, patch.object(audit, "Products") as ctor:
            root = Path(tmp)
            (root / "player.log").write_text(LOG)
            (root / "render.log").write_text(exact_log())
            products = ctor.return_value
            products.version, products.sha, products.reflections = "dxc", "abc", {}
            products.resolve = lambda *args: resolve(*args) if args[2] == 401 else reflect()(*args)
            for strict in (False, True):
                output = root / f"{strict}.json"
                args = ["--log", str(root), "--out", str(output)] + (["--require-exact"] if strict else [])
                self.assertEqual(audit.main(args), int(strict))
                report = json.loads(output.read_text())
                self.assertEqual(report["status"], "failed" if strict else "observed")
                self.assertEqual(report["logs"][str((root / "render.log").resolve())]["status"], "observed")

    def test_reject_bad_exact_accounting(self):
        log = exact_log()
        for old, new in (("version=2", "version=1"), ("version=2", "version=3"), (" exact_uses=3", ""),
                         ("exact_rows=1", "exact_rows=2"), ("exact_uses=3", "exact_uses=2"),
                         ("stages=1", "stages=0"), ("stage=CS", "stage=VS"), ("space=0", "space=1"),
                         ("exact pso=1", "exact pso=2"), ("image=0", "image=2"), ("uses=3", "uses=0"),
                         ("uses=3", "uses=1"), ("first_fence=2", "first_fence=0"),
                         ("first_fence=2", "first_fence=4"), ("last_fence=3", f"last_fence={2**64-1}"),
                         ("offset=1", f"offset={2**32-1}"), ("binding=5", f"binding={2**32-1}")):
            with self.subTest(old=old, new=new), self.assertRaises(ValueError):
                audit.inspect(log.replace(old, new), reflect())
        for other in ((1, 5, 1, 0), (1, 5, 2, 1), (1, 6, 1, 0)):
            with self.subTest(other), self.assertRaises(ValueError):
                audit.inspect(exact_log([(1, 5, 1, 0), other]), reflect())

    def test_reject_any_skipped_write(self):
        log = exact_log()
        for old, new in (("invalid=0", "invalid=1"), ("missing=0", "missing=1"), ("submitted=2", "submitted=0")):
            self.assertEqual(audit.inspect(log.replace(old, new), reflect())["status"], "failed")
        log = log.replace("[P1Twin] end", LOG.splitlines()[1] + "\n[P1Twin] end")
        log = log.replace("rows=0 missing=0 observed=0 accesses=0", "rows=1 missing=1 observed=1 accesses=3")
        result = audit.inspect(log, reflect())
        self.assertEqual(result["status"], "failed")
        self.assertIn("skipped descriptor writes in exact mode", result["issues"])

    def test_scalar_read_shape_and_uav_conflicts(self):
        image = "; tex texture f32 2d T1 t5 1\n"
        log = exact_log([(1, 5, 1, 0), (2, 5, 3, 1)])
        for dim in ("2d", "3d", "2darray", "cube"):
            result = audit.inspect(log, reflect("Image.cso", image.replace("2d", dim)))
            self.assertEqual(result["status"], "observed")
        for table, flag in ((CD, 1), (image, 0), (CD.replace("byte", "struct"), 0),
                            (CD.replace("r/o", "buf"), 0), (CD.replace("t5", "t5,space1"), 0),
                            (CD.replace("t5 1", "t4 2"), 0), (CD + UAV.replace("u6 1", "u4 2"), 0),
                            (image.replace("2d", "unknown"), 1), (image.replace("f32", "byte"), 1)):
            with self.subTest(table):
                result = audit.inspect(log.replace("image=1", f"image={flag}"), reflect("Other.cso", table))
                self.assertEqual(result["status"], "failed")
                self.assertTrue(result["exact"][1]["problems"])

    def test_only_known_optimized_reads(self):
        for shader, binding, image in (("DDGIGIGather", 3, 1), ("DDGIGIGather", 7, 0),
                                       ("DDGITraceFinalize", 5, 0), ("SurfaceCacheIndirectResolve", 2, 1),
                                       ("SurfaceCacheLightEval_world", 6, 0), ("SurfaceCacheLightEval_world", 15, 0),
                                       ("SurfaceCacheLightEval_world_atlas", 6, 0),
                                       ("SurfaceCacheLightEval_world_atlas", 15, 0), ("WRCTraceFinalize", 6, 0)):
            with self.subTest(shader=shader, binding=binding):
                name = f"Lumen/{shader}.comp.cso"
                other = UAV.replace("u6", "u16")
                log = exact_log([(1, 5, 1, 0), (2, binding, 3, image)])
                result = audit.inspect(log, reflect(name, other))
                self.assertEqual(result["status"], "observed")
                self.assertFalse(result["exact"][1]["declared"])
                for product, table in ((name + ".other", other), (name, UAV.replace("u6", f"u{binding}")),
                                       (name, ""), (name, CD.replace("t5 1", f"t{binding} 2")),
                                       (name, CD.replace("t5", f"t{binding},space1"))):
                    self.assertEqual(audit.inspect(log, reflect(product, table))["status"], "failed")
                wrong = exact_log([(1, 5, 1, 0), (2, binding, 3, 1 - image)])
                self.assertEqual(audit.inspect(wrong, reflect(name, other))["status"], "failed")

    def test_nanite_shared_layout_and_resolve(self):
        from Tools.RenderBaseline import d3d12_page_audit as page
        for name in page.LAYOUT:
            inputs = [(2, int(key[1:]), offset, int(key[0] == "T"))
                      for offset, key in enumerate(page.LAYOUT[name].split(","))
                      if key[0] in "tT" and (name != page.RESOLVE or key == "t4")]
            table = (UAV.replace("u6", "u1") if name in page.CULL else "; input texture f32 2d T0 t0 1\n")
            log = exact_log([(1, 5, 1, 0)] + inputs)
            with self.subTest(name=name):
                self.assertEqual(audit.inspect(log, reflect(name, table))["status"], "observed")
                with self.assertRaises(ValueError):
                    audit.inspect(log.replace(f"offset={inputs[0][2]} ", "offset=99 "), reflect(name, table))
                with self.assertRaises(ValueError):
                    audit.inspect(log, reflect(name, table + "; clash UAV byte r/w U1 u0 1\n"))
                if name in page.CULL:
                    with self.assertRaises(ValueError):
                        audit.inspect(exact_log([(1, 5, 1, 0)] + inputs[1:]), reflect(name, table))


if __name__ == "__main__":
    unittest.main()
