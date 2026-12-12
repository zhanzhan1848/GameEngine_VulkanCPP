"""CPU-only three-room contract checks. No exporter, Player or GPU required."""
import hashlib
import math
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

if __package__:
    from . import three_room as fixture
else:
    import three_room as fixture


class GeometryTests(unittest.TestCase):
    def test_visibility_requires_exact_surfaces_and_materials(self):
        scene = fixture.boxes()
        fixture.check_visibility(scene)
        index = next(i for i, item in enumerate(scene) if item[0] == "relay")
        name, lo, hi, color = scene[index]
        rest = scene[:index] + scene[index+1:]
        for bad in (rest, scene + [scene[index]],
                    scene[:index] + [(name, lo, hi, "black")] + scene[index+1:],
                    scene[:index] + [(name, (.4, *lo[1:]), hi, color)] + scene[index+1:],
                    scene + [("block", (-.31, 1.49, -.01), (-.29, 1.51, .01), "black")]):
            with self.subTest(count=len(bad)), self.assertRaisesRegex(ValueError, "geometry or material"):
                fixture.reference(bad, 1)
        with patch.dict(fixture.room.COLORS, black=(1, 0, 0)), self.assertRaises(ValueError):
            fixture.check_visibility(scene)
        with patch.dict(fixture.CAMERAS, relay=((1., 1.5, -.8), (1.1, 1.5, -3.))), self.assertRaises(ValueError):
            fixture.check_visibility(scene)

    def test_doubled_independent_runs_must_be_finite_positive_and_converged(self):
        def estimate(value):
            return {"relay_one": [1.]*3, "target_two": [1., value, 1.]}
        for coarse, fine in [(1.026, 1.), (1., 0.), (math.nan, 1.), (1., math.inf)]:
            with self.subTest(coarse=coarse, fine=fine), patch.object(
                    fixture, "integrate", side_effect=[estimate(coarse), estimate(fine)]) as integrate:
                with self.assertRaises(ValueError):
                    fixture.reference(fixture.boxes(), 64)
                self.assertEqual([call.args for call in integrate.call_args_list], [(64, 1848), (128, 72931)])

    def test_diffuse_radiance_scale(self):
        # Independent solid-angle quadrature over the spot's two cosine
        # intervals and a tensor-product area rule on the relay.
        rgb = fixture.integrate(2048, 1848)
        for key, expected in [("relay_one", .0483945639951), ("target_two", .000263335502861)]:
            with self.subTest(key=key):
                self.assertAlmostEqual(rgb[key][0] / expected, 1., delta=.025)


def synthetic_run(pose):
    # Match the v2 rows produced by PrimalBuild. Include the camera looking
    # back along -Z and non-axis-aligned floor views, plus native CRLF files.
    angles = {"panel": "0 0 0", "relay": "0 3.1415927 0",
              "sealed": "1.3352513 0 0", "target": "1.3352513 0 0"}
    rows = ["# primal-runtime-scene v2", 'scene "Rooms"',
            "env 0 0 0 0 0.7 0.75 0.8 10 200 0.01 0 0 0 0 0 2 1 0 0 0 0 0 0 0"]

    def add(name, pos, component, scale=(1, 1, 1), rotation="0 0 0"):
        rows.extend(["entity", f"identity {fixture._identity(name)}", f'name "{name}"',
                     "pos " + " ".join(map(str, pos)), "rot " + rotation,
                     "scl " + " ".join(map(str, scale)), component, "end"])

    add("camera", fixture.CAMERAS[pose][0], "camera 0 60 0.1 1000 1", rotation=angles[pose])
    for name, lo, hi, color in fixture.boxes():
        add(name, [(a+b)/2 for a, b in zip(lo, hi)], f'builtin box\ntex 0 "_assets/{color}.texture"',
            [b-a for a, b in zip(lo, hi)])
    add("spot", (-1.6, 1.5, 1), "light 2 61.035484 1 1 1 0 0.34906584 0.5235988 1 v2_rad_half 1 1")
    return "\n".join(rows) + "\n"


def synthetic_texture(rgb):
    pixels = struct.pack("<4I", 16, 16, 64, 1024) + bytes((*rgb, 255))*256
    payload = zlib.compress(pixels, 1)
    return struct.pack("<4s16I", b"TEXR", 1, 0, 1, 2, 1, 0, 0, 0, 0, 16, 16, 1, 0, 1, 29,
                       len(payload)) + payload


def make_worlds(directory, mutate=None):
    scene_id = "d69a093e-3290-5daf-9d1a-5123b13f292f"
    run = f"scene-{scene_id}.primalrun"
    for pose in fixture.CAMERAS:
        world = directory / f"{pose}-world"
        scene = synthetic_run(pose)
        if pose == "panel":
            scene = scene.replace("\n", "\r\n")
        files = {f"_assets/{c}.texture": synthetic_texture(rgb) for c, rgb in fixture.room.COLORS.items()}
        files[run] = scene.encode()
        if mutate and pose == "relay":
            mutate(files, run)
        # Compute the content address *after* mutations. An internally
        # consistent bundle hash cannot prove the right payload was exported.
        bundle = hashlib.sha256(b"".join(
            k.encode() + b"\0" + hashlib.sha256(v).digest() for k, v in sorted(files.items()))).hexdigest()
        root = world / "data" / bundle
        (root / "_assets").mkdir(parents=True)
        for name, data in files.items():
            (root / name).write_bytes(data)
        (world / "project.primalworld").write_text(
            "# primal-runtime-world v1\nproject 90012bae-5a38-5dab-9dc8-18915382a0d9\n"
            f'entry {scene_id}\nscene {scene_id} "data/{bundle}/{run}"\n', encoding="utf-8")


class PackageTests(unittest.TestCase):
    def test_valid_files_and_stale_bundle_digest(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_worlds(root)
            hashes = fixture.validate_packages(root)
            self.assertEqual(len(hashes), 20)
            for name, digest in hashes.items():
                self.assertEqual(digest, hashlib.sha256((root / name).read_bytes()).hexdigest())
            run, = (root / "panel-world").glob("data/*/*.primalrun")
            run.write_bytes(run.read_bytes().replace(b"pos ", b"pos  ", 1))
            with self.assertRaisesRegex(ValueError, "content hash mismatch"):
                fixture.validate_packages(root)

    def test_each_runtime_contract(self):
        source = synthetic_run("relay")
        with tempfile.TemporaryDirectory() as tmp:
            run = Path(tmp) / "synthetic.primalrun"
            for before, after in [
                    ("env 0 0 0 0", "env 0 0 0 1"), ("rot 0 3.1415927 0", "rot 0 0 0"),
                    ("camera 0 60", "camera 0 55"), ("camera 0 60", "camera 1 60"),
                    ('name "relay"', 'name "target"'), ("identity ", "identity 1"),
                    ("pos -1.6 1.5 1", "pos -1.6 1.5 nan"), ("scl 8.0", "scl 7.9"),
                    ("builtin box", "builtin sphere"), ("tex 0", "tex 1"),
                    ("light 2", "light 1"), ("61.035484", "100"), ("0.34906584", "20"),
                    ("0.5235988", "30"), ("v2_rad_half 1 1", "v2_rad_half 1 0"),
                    ("v2_rad_half 1 1", "v2_rad_half 0 1"), ("light 2", "light 2 1\nlight 2")]:
                with self.subTest(before=before, after=after):
                    self.assertIn(before, source)
                    run.write_text(source.replace(before, after, 1), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "expected"):
                        fixture._validate_runtime(run, "relay", fixture.boxes())

    def test_rehashed_wrong_color_or_texture(self):
        def swap(files, run):
            files[run] = files[run].replace(b"grey.texture", b"black.texture", 1)
        def paint(files, run):
            files["_assets/grey.texture"] = files["_assets/red.texture"]
        def corrupt(files, run):
            files["_assets/grey.texture"] = b"malformed"
        for mutate, reason in [(swap, "expected"), (paint, "TEXR pixels"), (corrupt, "TEXR header")]:
            with self.subTest(reason=reason), tempfile.TemporaryDirectory() as tmp:
                make_worlds(Path(tmp), mutate)
                with self.assertRaisesRegex(ValueError, reason):
                    fixture.validate_packages(tmp)

    def test_wrong_entry_and_missing_world(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            make_worlds(root)
            manifest = root / "target-world/project.primalworld"
            manifest.write_bytes(manifest.read_bytes().replace(b'"data/', b'"../data/'))
            with self.assertRaisesRegex(ValueError, "wrong entry"):
                fixture.validate_packages(root)
            (root / "target-world").rename(root / "hidden")
            with self.assertRaisesRegex(ValueError, "one portable world"):
                fixture.validate_packages(root)


if __name__ == "__main__":
    unittest.main()
