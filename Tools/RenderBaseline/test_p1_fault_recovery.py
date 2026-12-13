"""Negative fixtures for the native failure paths. No hardware needed."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from Tools.RenderBaseline import p1_fault_recovery as fault
from Tools.RenderBaseline import test_p1_stress as traces

VK = """[VulkanDevice] Initialized with validation layers enabled.
[VulkanDevice] Picked physical device: GPU
[Part26] Loaded 393 meshes from Sponza.model
[SnapshotRebind] instances=393 clusterRefs=2278 staging=ok gpuBuffer=ok clusterStaging=ok
Offscreen graphics submission or wait failed
[P1SnapshotRetry] deferred=1 instances=393 clusters=2278 epoch=1
[P1WaitRecovery] submitted=1 completed=1 wait_injected=1 draws=5 can_record=1 released=1
[SnapshotRebind] instances=393 clusterRefs=2278 staging=ok gpuBuffer=ok clusterStaging=ok
[P1WaitRecovery] submitted=2 completed=2 wait_injected=0 draws=5 can_record=1 released=1
[P1WaitRecovery] frame=2 lit_rgb_pixels=700
"""
METAL = """Metal API Validation Enabled
[MetalSponza] device=GPU
[TestModularPipeline] Loaded 393 meshes
[TestModularPipeline] Added 393 proxies
[P1MetalShadow] frame=119 ticket=120 slots=3 bytes=100663296 positive_mask=7 copy_completed=1
[SurfaceCache] shadow constants unavailable
[P1MetalShadow] frame=120 ticket=121 slots=3 bytes=100663296 positive_mask=0 copy_completed=1
[P1MetalShadow] frame=121 ticket=122 slots=3 bytes=100663296 positive_mask=2 copy_completed=1
[MetalSponza] clean exit at frame 122
"""


class FaultReplay(unittest.TestCase):
    def test_resolve_instrumentation_is_explicit(self):
        marker = "[P1.SCRecovery] shader=SurfaceCacheIndirectResolve_p1 binding=17 offset=64 bytes=16384"
        init = "[SurfaceCache] Initialized (atlas: 2048x2048, page: 32, max_cards: 4096)"
        pair = marker + "\n" + init
        fault.stress.check_resolve_variant(pair, True)
        fault.stress.check_resolve_variant(pair + "\n" + pair, True)
        fault.stress.check_resolve_variant(init, False)
        for log, required in ((pair, False), ("", True), (pair.replace("17 ", "15 "), True),
                              (marker + "\n" + pair, True), (init + "\n" + pair, True)):
            with self.assertRaises(ValueError):
                fault.stress.check_resolve_variant(log, required)

    def test_wait_completion_and_recovery(self):
        self.assertEqual(fault.observe("vulkan", VK, "GPU", None)["draws"], [5, 5])
        for key, value in (("completed=1", "completed=0"), ("wait_injected=1", "wait_injected=0"),
                           ("draws=5", "draws=0"), ("released=1", "released=0"), ("GPU", "software"),
                           ("validation layers enabled", "no validation"), ("=700", "=0"),
                           ("=700", "=921601"), ("=700", "=700\n[VulkanDevice] Double-free texture handle=552"),
                           ("=700", "=700\nVUID-test"), ("=700", "=700\n[P1WaitRecovery] duplicate")):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                fault.observe("vulkan", VK.replace(key, value), "GPU", None)

    def test_wait_rejects_early_rebind_and_stale_snapshot(self):
        lines = VK.splitlines()
        for before, after in ((3, 4), (4, 5), (5, 6), (6, 7), (7, 8)):
            changed = lines.copy()
            changed[before], changed[after] = changed[after], changed[before]
            with self.subTest(before=before), self.assertRaises(ValueError):
                fault.observe("vulkan", "\n".join(changed), "GPU", None)
        for key in ("deferred=1", "instances=393", "clusters=2278", "epoch=1", "clusterStaging=ok"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                fault.observe("vulkan", VK.replace(key, key+"0"), "GPU", None)

    def test_shadow_rejects_stale_slots_and_missing_drain(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(traces.stress, "IMAGE_WARMUP", 121):
            path = Path(folder) / "p1.jsonl"
            rows = traces.trace("metal", 0, "A")
            traces.write_trace(path, rows)
            self.assertEqual(fault.observe("metal", METAL, "GPU", path)["positive_masks"], [7, 0, 2])
            for key, value in (("mask=0", "mask=1"), ("mask=2", "mask=6"), ("mask=2", "mask=1"),
                               ("mask=2", "mask=4"), ("mask=7", "mask=1"),
                               ("completed=1", "completed=0"), ("bytes=100663296", "bytes=33554432"),
                               ("ticket=121", "ticket=122"), ("shadow constants unavailable", "other failure"),
                               ("Metal API Validation Enabled", "unvalidated")):
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    fault.observe("metal", METAL.replace(key, value), "GPU", path)
            traces.write_trace(path, rows[:-1])
            with self.assertRaisesRegex(ValueError, "missing Metal drain"):
                fault.observe("metal", METAL, "GPU", path)
