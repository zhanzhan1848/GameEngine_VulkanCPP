"""Check the shipped offline entry point. Houdini and a display are not required."""
import argparse
from collections import Counter
import json
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest

parser = argparse.ArgumentParser()
parser.add_argument("--engine", type=Path, required=True)
parser.add_argument("--converter", type=Path)
args = parser.parse_args()
ENGINE = args.engine.resolve()
CASES = Path(__file__).resolve().parent / "cases"


class FluidWorkflow(unittest.TestCase):
    def invoke(self, case, frame, *extra, success=True):
        p = subprocess.run([ENGINE, "fluid", "--case", case, "--frame", str(frame), *extra],
                           capture_output=True, text=True, timeout=90)
        reply = json.loads(p.stdout)
        self.assertEqual(reply["ok"], success, reply)
        self.assertEqual(p.returncode == 0, success, reply)
        return reply["data" if success else "error"]

    def test_native_bake_and_replay(self):
        for preset in ("smoke", "pour", "float", "ocean"):
            with self.subTest(preset=preset), tempfile.TemporaryDirectory() as directory:
                baked = Path(directory) / "baked.pcache"
                case = CASES / (preset + ".fluid")
                first = self.invoke(case, 0)
                last = self.invoke(case, 300, "--out", baked)
                self.assertEqual(last["seconds"], 10)
                self.assertNotEqual(first["points"], last["points"])
                if preset in ("smoke", "pour"):
                    self.assertLessEqual(last["massErrorFraction"], .01)
                    self.assertEqual(first["count"], last["count"])
                if preset == "float":
                    self.assertLessEqual(abs(last["submergedFraction"] / last["densityRatio"] - 1), .05)
                replay = Path(directory) / "replay.fluid"
                replay.write_text(json.dumps(dict(schemaVersion=1,id="replay",preset="points",
                                                  cache=baked.name, fps=30)), encoding="utf-8")
                for n, expected in [(0, first), (1, self.invoke(case, 1)), (300, last)]:
                    got = self.invoke(replay, n)
                    self.assertEqual(expected["points"], got["points"])
                    self.assertEqual(got["frames"], 301)
                self.assertEqual(self.invoke(replay, 301, success=False)["code"], "CACHE_ERROR")

    def test_free_surface_does_not_explode(self):
        case = CASES / "pour.fluid"
        initial = self.invoke(case, 0)["points"]
        after = self.invoke(case, 4)["points"]
        # The block is still above the basin, moving at 0.7 m/s for 4/30 s.
        # Keep its horizontal span bounded until it contacts an obstacle.
        width = lambda points: max(p[0] for p in points) - min(p[0] for p in points)
        self.assertLess(width(after), width(initial) + 0.12)

    def test_exported_water_is_a_closed_indexed_surface(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "水面.obj"
            result = self.invoke(CASES / "water-release.fluid", 14, "--out", path)
            vertices, normals, faces = [], [], []
            for line in path.read_text().splitlines():
                fields = line.split()
                if fields[0] == "v":
                    vertices.append(tuple(map(float, fields[1:])))
                elif fields[0] == "vn":
                    normals.append(tuple(map(float, fields[1:])))
                elif fields[0] == "f":
                    faces.append(tuple(int(item.split("/")[0]) for item in fields[1:]))
            self.assertEqual(len(vertices), result["surfaceVertices"])
            self.assertEqual(len(normals), len(vertices))
            self.assertEqual(len(faces), result["surfaceTriangles"])
            self.assertGreater(len(faces), 100)
            edges = Counter()
            for a,b,c in faces:
                self.assertEqual(len({a,b,c}), 3)
                self.assertGreaterEqual(min(a,b,c), 1)
                self.assertLessEqual(max(a,b,c), len(vertices))
                edges.update([(a,b), (b,c), (c,a)])
            self.assertTrue(all(count == 1 and edges[b,a] == 1 for (a,b), count in edges.items()))

    def test_volume_burst_bakes_actual_evolving_density(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "密度.pgrid"
            case = CASES / "explosion.fluid"
            initial = self.invoke(case, 0)
            frame = self.invoke(case, 12, "--out", path)
            self.assertGreater(frame["peakDensityKgPerM3"], 0)
            self.assertGreaterEqual(len(frame["resolution"]), 3)
            self.assertNotEqual(frame["values"], initial["values"])
            replay = Path(directory) / "slice.fluid"
            replay.write_text(json.dumps(dict(schemaVersion=1, id="density", preset="grid",
                fps=30, cache=path.name, fieldName="density", fieldUnit="kg/m3")))
            read = self.invoke(replay, 0)
            self.assertEqual(read["values"], frame["values"])
            self.assertEqual(read["points"], frame["points"])
            self.assertEqual(self.invoke(case, 0, "--out", path.with_suffix(".pcache"), success=False)["code"],
                             "INVALID_PARAMS")

    def test_gap_scale_axis_and_rejected_case(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path/"two.pcache").write_bytes(struct.pack("<4sIIII6f", b"PCH1",2,1,4,6, 100,200,300,400,500,600))
            case = dict(schemaVersion=1,id="坐标",preset="points",cache="two.pcache",fps=24,
                        metersPerUnit=.01,upAxis="Z")
            doc = path / "coordinates.fluid"
            doc.write_text(json.dumps(case))
            self.assertEqual(self.invoke(doc,4)["points"],[[1,3,-2]])
            self.assertEqual(self.invoke(doc,6)["points"],[[4,6,-5]])
            self.assertEqual(self.invoke(doc,5,success=False)["code"],"CACHE_ERROR")
            for changes in [dict(schemaVersion=2), dict(metersPerUnit=-1), dict(upAxis="X")]:
                doc.write_text(json.dumps(case | changes))
                self.invoke(doc,4,success=False)

    @unittest.skipUnless(args.converter, "Optional Alembic/VDB converter unavailable")
    def test_external_grid_and_points(self):
        convert = args.converter.resolve()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            def run(*command):
                subprocess.run([convert,*command],cwd=path,check=True,capture_output=True,timeout=30)
            run("--make-test-abc","source.abc")
            run("alembic","--in","source.abc","--object","/parent/inherited/pts","--fps","24","--out","points.pcache")
            run("--make-test-vdb","source.vdb")
            run("vdb","source.vdb","--grid","wind","--out","wind.pgrid")
            doc=path/"import.fluid"
            doc.write_text(json.dumps(dict(schemaVersion=1,id="abc",preset="points",cache="points.pcache",fps=24)))
            self.assertEqual(self.invoke(doc,0)["points"], [[10,1,0],[12,1,0],[10,1,2]])
            self.assertEqual(self.invoke(doc,1,success=False)["code"], "CACHE_ERROR")
            self.assertEqual(self.invoke(doc,2)["points"], [[20,2,0],[22,2,0],[20,2,2]])
            run("alembic","--in","source.abc","--object","/parent/detached/pts","--fps","24","--out","points.pcache")
            self.assertEqual(self.invoke(doc,2)["points"], [[0,1,3],[1,1,3],[0,1,5]])
            doc.write_text(json.dumps(dict(schemaVersion=1,id="vdb",preset="grid",cache="wind.pgrid",
                                           fieldName="velocity",fieldUnit="m/s")))
            grid=self.invoke(doc,0)
            self.assertEqual(grid["component"],"magnitude")
            self.assertTrue(grid["values"])
            self.assertGreater(max(grid["values"]),0)
            self.assertEqual(len(grid["values"]),len(grid["points"]))


if __name__=="__main__":
    unittest.main(argv=[__file__])
