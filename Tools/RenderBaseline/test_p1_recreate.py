"""CPU-only rejection tests for the optional three-pipeline Vulkan observer."""
import argparse
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest import mock

if __package__:
    from . import run_p1_recreate as recreate
else:
    import run_p1_recreate as recreate


class RecreateTests(unittest.TestCase):
    scene = {"meshes": 393, "proxies": 393}

    def stages(self, change=None):
        lines = []
        for i, (w, h) in enumerate(recreate.EXTENTS):
            stage = dict(generation=i, world=int(i != 1), frames=123, completed=123,
                         gb_width=w, gb_height=h, output_width=w, output_height=h, device=17,
                         queue=21, meshlets=2772, materials=390, trace=3, resolve=3,
                         reconstruct=3, **self.scene)
            if change and i == change[0]:
                stage.update(change[1])
            lines.append("[SC_SHADOW] dispatching" if i == 1 else
                         "[WorldBounceReference] grid=30x17 cosine_samples=256 material=owner_card direct=world_snapshot")
            lines.append("[P1RecreateFusion] " + json.dumps(dict(ordinal=(i + 1) * 123)))
            lines.append("[P1Recreate] " + json.dumps(stage))
        return "\n".join(lines) + "\nclean exit at frame 369"

    def test_stage_identity(self):
        self.assertEqual(len(recreate.check_stages(self.stages(), self.scene)), 3)
        for bad in ({"world": 1}, {"generation": 2}, {"gb_width": 1920}, {"output_height": 1080},
                    {"completed": 122}, {"trace": 0}, {"resolve": False}, {"reconstruct": -1},
                    {"device": 88}, {"queue": 24}, {"meshlets": 0}, {"proxies": 392}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                recreate.check_stages(self.stages((1, bad)), self.scene)

    def test_missing_world_or_shadow_or_terminal(self):
        for token in ("[SC_SHADOW]", "clean exit", "[WorldBounceReference]"):
            with self.subTest(token=token), self.assertRaises(ValueError):
                recreate.check_stages(self.stages().replace(token, ""), self.scene)
        with self.assertRaises(ValueError):
            recreate.check_stages(self.stages() + "\n" + self.stages(), self.scene)

    def test_queue_and_frame_command(self):
        bridge = dict(native_frame=122, ordinal=246, slot=2, command_handle=0, submitted_command_handle=0,
                      signal_fence_handle=4, graphics_queue_before=21, graphics_queue_after=21, graphics_queue_family=0,
                      command_queue_family=0, frame_submit_ok=True, drain_ok=True, command_end_ok=True,
                      same_graphics_queue_by_implementation=True)
        self.assertEqual(recreate.check_bridge(bridge, 246, 21), bridge)
        for bad in ({"command_handle": 2}, {"command_queue_family": 4}, {"graphics_queue_after": 0},
                    {"native_frame": 245}, {"ordinal": 123}, {"slot": 1}, {"drain_ok": False},
                    {"frame_submit_ok": 1}, {"command_end_ok": False}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                recreate.check_bridge(bridge | bad, 246, 21)

    def test_real_rgb_required_and_exact_output_set(self):
        with tempfile.TemporaryDirectory() as root, mock.patch.object(recreate, "COMMON", {}), \
                mock.patch.object(recreate, "LEGACY", {"P1SC/indirect": (0, 0, 1, 1)}):
            folder = Path(root) / "frame-246"
            folder.mkdir()
            raw = folder / "pass-12-resource-17-v0.raw"
            entry = dict(name="indirect", file=raw.name, physical=123, source_x=0, source_y=0, width=1, height=1,
                         bpp=8, depth=1, format=55, bytes=8, status="captured", **{"pass": "P1SC"})
            meta = dict(complete=True, completion_checked=True, ordinal=246, engine_frame=122, resources=[entry])
            output = folder / "capture.json"
            output.write_text(json.dumps(meta))
            raw.write_bytes(struct.pack("<4e", 1, 0, 0, 1))
            self.assertEqual(recreate.read_linear(Path(root), 1)["P1SC/indirect"]["positive_rgb_pixels"], 1)
            for replacement in ({"resources": [entry, entry]}, {"resources": []}, {"complete": 1},
                                {"engine_frame": 245}, {"completion_checked": False},
                                {"resources": [entry | {"format": 4}]}, {"resources": [entry | {"source_y": 1}]}):
                output.write_text(json.dumps(meta | replacement))
                with self.assertRaises(ValueError):
                    recreate.read_linear(Path(root), 1)
            output.write_text(json.dumps(meta))
            for bad in (b"\xff", struct.pack("<4e", 0, 0, 0, 1), struct.pack("<4e", 1, float("nan"), 0, 1)):
                raw.write_bytes(bad)
                with self.assertRaises(ValueError):
                    recreate.read_linear(Path(root), 1)

    def test_fusion_draw_must_belong_to_this_generation(self):
        for bad in ("", '[P1RecreateFusion] {"ordinal": 123}',
                    '[P1RecreateFusion] {"ordinal": 369}\n[P1RecreateFusion] {"ordinal": 369}'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                recreate.check_stages(self.stages().replace('[P1RecreateFusion] {"ordinal": 369}', bad), self.scene)

    def test_world_work_and_actual_draw_chain(self):
        with tempfile.TemporaryDirectory() as base:
            folder = Path(base)
            work = dict(status="captured", file="slice-3.raw", source_offset=0, physical=88, bytes=2040)
            images = {"WorldBounceReference/WorldBounceIrradiance": dict(file="grid.raw", physical=12),
                      "WorldBounceReconstruct/WorldBounceReconstructed": dict(physical=13),
                      "FusionIndirect/FusionIndirect": dict(physical=14),
                      "DeferredLighting/DeferredOutput": dict(physical=15)}
            (folder / "grid.raw").write_bytes(struct.pack("<4e", 1, 0, 0, 1) + bytes(509 * 8))
            draw = dict(ordinal=369, frame=122, cmd=0, slot=2, count=7, mode=2, gain=1,
                        black=1, ssgi=1, ddgi=13, spgi=1, output=14)
            submission = dict(ordinal=369, native_frame=122, submitted_command_handle=0, slot=2)
            bindings = [dict(binding=i, resource=15 - i) for i in range(12)]
            composite = folder / "environment-composite-inputs.json"
            inputs = dict(frame=122, black_resource=1, bindings=bindings)
            composite.write_text(json.dumps(inputs))
            path = folder / work["file"]
            for payload in (bytes(2040), bytes(1), struct.pack("<I", 3) + bytes(2036),
                            bytes(4) + struct.pack("<I", 1) + bytes(2032)):
                path.write_bytes(payload)
                with self.assertRaises(ValueError):
                    recreate.check_world(folder, work, images, draw, submission)
            for state in (1, 2):
                path.write_bytes(struct.pack("<I", state) + bytes(2036))
                result = recreate.check_world(folder, work, images, draw, submission)
                self.assertEqual((result["inactive"], result["traced"], result["reused"]), (509, 2-state, state-1))
            for bad in (dict(ddgi=1), dict(ddgi=12), dict(cmd=1), dict(slot=0), dict(ordinal=123),
                        dict(ssgi=10), dict(spgi=13), dict(output=13), dict(mode=1), dict(gain=0), dict(count=6)):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    recreate.check_world(folder, work, images, draw | bad, submission)
            for bad in (dict(frame=0), dict(black_resource=3), dict(bindings=bindings[::-1]),
                        dict(bindings=[bindings[0], dict(binding=1, resource=13), *bindings[2:]])):
                composite.write_text(json.dumps(inputs | bad))
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    recreate.check_world(folder, work, images, draw, submission)

    @staticmethod
    def atlas_events():
        # The first six textures were released unused. Backings for the
        # second group are deliberately in descending physical handle order.
        initial = [dict(owner="sc", id=i + 1, generation=1, rhi_backing=(1 << 63) ^ (10 + i),
                        frame=0, slot=0, kind=0, ticket=0) for i in range(6)]
        active = [r | dict(id=r["id"] + 6, generation=2, rhi_backing=(1 << 63) ^ (200 - i))
                  for i, r in enumerate(initial)]
        return (initial + [r | dict(kind=k) for k in (4, 5) for r in initial] + active +
                [r | dict(frame=123, slot=2, kind=3, ticket=123) for r in active])

    def test_legacy_sc_final_ticket(self):
        events = self.atlas_events()
        atlas = recreate.legacy_indirect(events)
        self.assertEqual(atlas, dict(ticket=123, slot=2, id=12, generation=2, physical=195,
                                     rhi_backing=(1 << 63) ^ 195))
        for bad in (dict(slot=1), dict(ticket=122), dict(frame=122), dict(generation=1),
                    dict(id=6), dict(id=11), dict(rhi_backing=(1 << 63) ^ 196)):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                recreate.legacy_indirect(events[:-1] + [events[-1] | bad])
        for bad in (events[:-1], events + [events[-1]], events[:-2] + events[-2:][::-1],
                    events[:22] + events[22:24][::-1] + events[24:]):
            with self.assertRaises(ValueError):
                recreate.legacy_indirect(bad)

    def test_legacy_fusion_and_indirect_identity(self):
        with tempfile.TemporaryDirectory() as base:
            folder = Path(base)
            atlas = recreate.legacy_indirect(self.atlas_events())
            images = {"P1SC/indirect": dict(physical=195), "FusionIndirect/FusionIndirect": dict(physical=14),
                      "DeferredLighting/DeferredOutput": dict(physical=15)}
            draw = dict(ordinal=246, frame=122, cmd=0, slot=2, count=7, mode=1, gain=1,
                        black=1, ssgi=1, ddgi=13, spgi=12, output=14)
            submission = dict(ordinal=246, native_frame=122, submitted_command_handle=0, slot=2)
            bindings = [dict(binding=i, resource=15 - i) for i in range(12)]
            composite = folder / "environment-composite-inputs.json"
            inputs = dict(frame=122, black_resource=1, bindings=bindings)
            composite.write_text(json.dumps(inputs))
            result = recreate.check_legacy(folder, images, draw, submission, atlas)
            self.assertEqual(result, dict(indirect_out=atlas, composite_inputs=bindings[:2]))
            for bad in (dict(frame=245), dict(slot=1), dict(cmd=4), dict(cmd=False), dict(ordinal=123),
                        dict(count=6), dict(mode=True), dict(gain=0), dict(output=13)):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    recreate.check_legacy(folder, images, draw | bad, submission, atlas)
            # NoDirect[2], Indirect[1], the initial group and an unknown handle.
            for physical in (198, 196, 15, 9999):
                with self.subTest(physical=physical), self.assertRaises(ValueError):
                    recreate.check_legacy(folder, images | {"P1SC/indirect": dict(physical=physical)},
                                          draw, submission, atlas)
            for bad in (dict(slot=1), dict(ticket=122)):
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    recreate.check_legacy(folder, images, draw, submission, atlas | bad)
            for bad in (dict(frame=245), dict(black_resource=4), dict(bindings=bindings[::-1]),
                        dict(bindings=[bindings[0], dict(binding=1, resource=13), *bindings[2:]])):
                composite.write_text(json.dumps(inputs | bad))
                with self.subTest(bad=bad), self.assertRaises(ValueError):
                    recreate.check_legacy(folder, images, draw, submission, atlas)

    def test_observer_does_not_force_legacy_allocation(self):
        args = argparse.Namespace(out=Path("."), case="both", asset_dir=Path("."), shader_root=Path("."))
        env = recreate.settings_for(args)
        self.assertNotIn("SurfaceCache.", env["LUMEN_COMPARE_PASSES"])
        self.assertIn("WorldBounce.Work", env["LUMEN_COMPARE_PASSES"].split(","))
        self.assertNotIn("SPONZA_TIMING_ONLY", env)
        self.assertEqual(env["PRIMAL_VK_WORLD_BOUNCE_SAMPLES"], "256")
        self.assertEqual(env["SPONZA_CAPTURE_FRAMES"], "122,245,368")
        self.assertEqual(env["LUMEN_COMPARE_FRAMES"], "123,246,369")

    def test_linear_mean_luma_checks_finite_and_non_negative(self):
        with tempfile.TemporaryDirectory() as base:
            p = Path(base) / "roi.raw"
            p.write_bytes(struct.pack("<4e", 1.0, 2.0, 3.0, 1.0) + struct.pack("<4e", 0.5, 0.5, 0.5, 1.0))
            expected = ((0.2126 * 1.0 + 0.7152 * 2.0 + 0.0722 * 3.0) + 0.5) / 2.0
            self.assertAlmostEqual(recreate.linear_mean_luma(p, 2), expected, places=3)
            for bad in (
                struct.pack("<4e", -0.1, 0.0, 0.0, 1.0),
                struct.pack("<4e", float("nan"), 0.0, 0.0, 1.0),
                struct.pack("<4e", float("inf"), 0.0, 0.0, 1.0),
            ):
                p.write_bytes(bad)
                with self.assertRaises(ValueError):
                    recreate.linear_mean_luma(p, 1)


if __name__ == "__main__":
    unittest.main()
