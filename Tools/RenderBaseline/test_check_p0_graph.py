"""No GPU data. Synthetic counterexamples for the offline main-graph checker."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

if __package__:
    from .check_p0_graph import check, INVALID, vulkan_run
else:
    from check_p0_graph import check, INVALID, vulkan_run


class NativeGraphLog(unittest.TestCase):
    def test_vulkan_requires_real_session_and_completion(self):
        log = "\n".join(["[VulkanDevice] Debug messenger initialized.",
                         "[VulkanDevice] Picked physical device: GPU",
                         "[VulkanDevice] Driver: driver_version=234",
                         "[VulkanDevice] Initialized with validation layers enabled.",
                         "[P0GraphDrain] submitted_frames=8 idle=1 platform=2",
                         "[SponzaRun] SPONZA_MAX_FRAMES=8 reached — clean exit at frame 8"])
        self.assertTrue(vulkan_run(log, "GPU", 8)["device_drain"])
        for bad in ["unrelated log", log.replace("GPU", "other"), log.replace("enabled", "disabled"),
                    log.replace("driver_version=234", "driver_version=0"), log.replace("idle=1", "idle=0"),
                    log.replace("frames=8", "frames=7"), log + "\n[Vulkan validation] ERROR",
                    log + "\n[P0GraphDrain] submitted_frames=7 idle=1 platform=2"]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                vulkan_run(bad, "GPU", 8)


def fixture(entry="rwcb", frame=0, side=16):
    slot = frame % 3
    early = entry == "rwcb"
    dispatch = 2 if early else 1
    draw = 3-dispatch
    passes = [
        dict(name="DeferredLighting", type=0, read=[], write=[], pre_barriers=[]),
        dict(name="LumenSSAO", type=1, read=[[1, 9], [2, 9]], write=[[3, 13], [4, 13]], pre_barriers=[]),
        dict(name="FusionIndirect", type=0, read=[[4, 9]], write=[[5, 10]], pre_barriers=[[14, 13, 9]])]
    if not early:
        passes[:2] = reversed(passes[:2])

    def resource(idx, name, start, end, width=side):
        return dict(id=idx, name=name, version=0, kind=1, flags=4 if idx == 5 else 1,
                    handle=10+idx, resolved=1, format=9, pixel_bytes=2, shape=[width, width, 1, 1, 1],
                    first=start, last=end, native=dict(object=100+idx, block=200, offset=4096*idx,
                    alignment=256, bytes=4096, memory_type=1, block_bytes=32768, tracked_mip0_layout=5))

    resources = [resource(1, "N", dispatch, dispatch), resource(2, "D", dispatch, dispatch),
                 resource(3, "LumenSSAO_Trace", dispatch, dispatch, side//2),
                 resource(4, "LumenSSAO_Filter", dispatch, 3), resource(5, "scratch", 3, 3)]
    bindings = [dict(stage="deferred", binding=7, slot=slot, texture=14, set=1, **{"pass": draw}),
                dict(stage="trace", binding=2, slot=slot, texture=13, source=INVALID, set=10+slot,
                     normal=11, depth=12, globals=3, params=4, groups=[(side//2+7)//8]*2, **{"pass": dispatch}),
                dict(stage="filter", binding=3, slot=slot, texture=14, source=13, set=20+slot,
                     normal=11, depth=12, globals=3, params=5, groups=[(side+7)//8]*2, **{"pass": dispatch}),
                dict(stage="fusion", binding=4, slot=slot, texture=14, set=2, **{"pass": 3})]
    bindings.sort(key=lambda b: b["pass"])
    g = dict(schema=1, event="graph", frame=frame, seq=frame+1, graph_frame=frame+1, entry=entry,
             platform=2, slot=slot, slot_serial=1+frame//3, slot_published=1, gate="added", held_filter=14,
             enabled=1, directions=6, samples=3, kernel=2, viewport_changed=0, render=[side]*2, target=[side]*2, compile_ns=12, encode_ns=24,
             passes=passes, resources=resources, bindings=bindings, copies=[], capture_ordinal=0,
             pool=[dict(deepcopy(resources[-1]), last_used=frame+1)], assignments=[[5, int(frame > 0)]],
             evicted=[], map_mask=7, ssao_barriers=[[13, 13, 9], [14, 13, 9]])
    return [g, dict(event="submit", seq=frame+1, slot=slot, fence=7, submitted=1)]


class Tests(unittest.TestCase):
    def test_conditioned_inputs_and_history(self):
        events = sum((fixture(frame=i) for i in range(4)), [])
        result = check(events, 4, "rwcb", "vulkan", "active")
        self.assertEqual(result["frames"][0]["ssao"]["deferred_input"], "prior_contents_unknown")
        self.assertEqual(result["frames"][1]["ssao"]["deferred_input"], "prior_submission_same_handle")
        self.assertEqual(result["frames"][1]["ssao"]["extra_interval_bytes"], 512)
        self.assertEqual(result["frames"][3]["pool"]["hits"], 1)
        self.assertEqual(result["peak_known_logical_bytes"], 1664)
        self.assertEqual(result["peak_known_pool_allocation_bytes"], 4096)
        self.assertEqual(check(fixture("render"), 1, "render", "vulkan", "active")["frames"][0]
                         ["ssao"]["deferred_input"], "current_recording")

    def test_unknown_backing_and_skipped(self):
        events = fixture()
        g = events[0]
        g["platform"] = 3
        for obj in g["resources"] + g["pool"]:
            obj["native"] = None
        g.update(enabled=1, gate="not_needed", map_mask=0, ssao_barriers=[], resources=[],
                 pool=[], assignments=[], bindings=g["bindings"][:1], passes=g["passes"][:1])
        g["bindings"][0]["texture"] = 44
        report = check(events, 1, "rwcb", "metal", "not_needed")
        self.assertIsNone(report["frames"][0]["pool"]["unique_referenced_block_bytes"])
        with self.assertRaises(ValueError):
            check(events, 1, "rwcb", "metal", "active")
        g["bindings"][0]["texture"] = 14
        with self.assertRaises(ValueError):
            check(events, 1, "rwcb", "metal", "not_needed")

    def test_buffer_projection_and_unknown_alignment(self):
        events = fixture()
        g = events[0]
        for obj in [g["resources"][-1], g["pool"][-1]]:
            obj.update(kind=2, buffer_bytes=64)
            obj["native"].update(object=None, allocation=734, alignment=None)
        out = check(events, 1, "rwcb", "vulkan", "active")
        self.assertEqual(out["frames"][0]["pool"]["known_allocation_bytes"], 4096)
        g["resources"][-1]["native"]["alignment"] = 256
        with self.assertRaises(ValueError):
            check(events, 1, "rwcb", "vulkan", "active")

    def test_rejections(self):
        for path, value in [
            ((1, "submitted"), 0), ((0, "slot_published"), 0), ((0, "gate"), "not_needed"),
            ((0, "bindings", 2, "source"), 17), ((0, "bindings", 0, "texture"), 13),
            ((0, "ssao_barriers", 0, 2), 13), ((0, "bindings", 1, "groups"), [8, 8]),
            ((0, "bindings", 1, "set"), 20), ((0, "map_mask"), 6),
            ((0, "resources", 2, "last"), 3), ((0, "resources", 2, "native", "offset"), 16384),
            ((0, "resources", 2, "native", "alignment"), 511), ((0, "assignments", 0, 1), 1),
            ((0, "resources", 4, "flags"), 1), ((0, "pool"), []), ((0, "passes", 1, "read"), [])]:
            events = fixture()
            obj = events
            for key in path[:-1]:
                obj = obj[key]
            obj[path[-1]] = value
            with self.subTest(path=path), self.assertRaises(ValueError):
                check(events, 1, "rwcb", "vulkan", "active")

    def test_physical_resize(self):
        events = fixture() + fixture(frame=1)
        events[2].update(viewport_changed=1, render=[32, 32])
        with self.assertRaises(ValueError):
            check(events, 2, "rwcb", "vulkan", "active", require_resize=True)
        events[2:] = fixture(frame=1, side=32)
        events[2]["evicted"] = [[1, 15]]
        events[2]["assignments"][0][1] = 0
        result = check(events, 2, "rwcb", "vulkan", "active", require_resize=True)
        self.assertEqual(result["observed_filter_size_changes"], [1])

    def test_staged_export(self):
        events = fixture()
        g = events[0]
        g["capture_ordinal"] = 1
        with TemporaryDirectory() as root:
            folder = Path(root)/"frame-1"
            folder.mkdir()
            doc = dict(ordinal=1, engine_frame=0, complete=True, completion_checked=True, resources=[])
            for r in g["resources"][2:4]:
                size = 2*r["shape"][0]**2
                row = dict(name=r["name"], version=0, bytes=size, **{"pass": "LumenSSAO"})
                g["copies"].append(dict(row, status="pending", id=r["id"], source=r["handle"],
                                        staging=r["id"]+40, staging_bytes=size))
                filename = f"pass-2-resource-{r['id']}-v0.raw"
                doc["resources"].append(dict(row, status="captured", index=r["id"], physical=r["handle"], file=filename))
                (folder/filename).write_bytes(bytes(size))
            (folder/"capture.json").write_text(json.dumps(doc))
            report = check(events, 1, "rwcb", "vulkan", "active", Path(root))
            self.assertEqual(report["frames"][0]["diagnostic"]["staging_bytes"], 640)
            (folder/filename).write_bytes(b"")
            with self.assertRaises(ValueError):
                check(events, 1, "rwcb", "vulkan", "active", Path(root))


if __name__ == "__main__":
    unittest.main()
