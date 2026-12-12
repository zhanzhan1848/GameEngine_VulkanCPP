"""CPU-only checks for Windows Sponza receipts. No adapter or renderer is opened."""

from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from Tools.RenderBaseline import run_p1_windows_sponza as win
from Tools.RenderBaseline.test_p1_stress import trace, write_trace

ADAPTER = "NVIDIA GeForce GTX 1060 6GB"
SAMPLE = ADAPTER + ", GPU-12345678-1234-1234-1234-1234567890ab, 581.80, 6144, 4912"
SETTINGS = dict(PRIMAL_TEST_ASSET_DIR="D:/assets", PRIMAL_SDF_CACHE_PATH="D:/cache",
                PRIMAL_TEST_LIGHT_FILE="D:/sun.txt", SPONZA_MAX_FRAMES="120")
LOG = f"""[VulkanDevice] Picked physical device: {ADAPTER}
[VulkanDevice] Initialized with validation layers enabled.
[Pipeline] Render scale=2 logical=1920x1080 render=1920x1080
[WorldGI.NativeExtent] image=1920x1080 desc=1920x1080
[Part30.4] model path: D:/assets/Sponza.model (model=Sponza.model, source=env)
[Part30.4] Loaded 393 meshes from Sponza.model
[Part30.4] Textures: diffuse 392 loaded / 1 fallback; normal 392 / 1; ORM 374 / 19
[P1Sponza] normal_sources=24 orm_sources=18 format=RGBA8_UNorm shared_sampler=1
[Part30.4] Scene proxies: 393
[Part30.4] Registered 393 materials
[WorldLightFixture] loaded lights=1 file=D:/sun.txt
[OfflineSDFMerger] Loaded cache: D:/cache (108 MB)
[WorldBounceReference] grid=30x17 cosine_samples=256 material=owner_card
[Part37] Loading HDR: D:/assets/textures/hdr/sunset.hdr (source=env)
[Part37] IBL wired to pipeline
[VK-MEMBUDGET] init membudget ext=VK_EXT_memory_budget
[VK-MEMBUDGET] init membudget heap=0 used=100.0MB budget=5600.0MB (device-local) frame=0
[SponzaRun] SPONZA_MAX_FRAMES=120 reached - clean exit at frame 120
"""


def sample_trace(pending=True):
    """Delay completion of submissions 9 and 11 until their successor was submitted."""
    output, retire = [], []
    for row in trace():
        frame = row["frame"]
        if row["event"] == "resource":
            if row["kind"] == 0:
                row.update(vma_block_id=row["id"], vma_block_bytes=row["bytes"], vma_offset=0,
                           vma_allocation_bytes=row["bytes"], vma_dedicated=1)
                if pending and frame in (9, 11):
                    output.append(row)
                    row = dict(row, kind=3, ticket=frame)
            elif pending and row["kind"] == 5 and frame in (10, 12):
                retire.append(row)
                continue
        else:
            row.update(vma_total_block_bytes=4096 * win.MIB, vma_total_allocation_bytes=3584 * win.MIB,
                       vma_total_unused_bytes=512 * win.MIB,
                       driver_heaps=[dict(index=0, usage_bytes=4096 * win.MIB, budget_bytes=5600 * win.MIB)])
            if pending and row["event"] == "completed" and frame in (9, 11):
                continue
            if pending and row["event"] == "submitted" and frame in (10, 12):
                row["completed_ticket"] -= 1
                row["sc"].update(retiring_handles=6, retiring_bytes=win.stress.SC_BYTES,
                                 peak_in_flight_bytes=win.stress.SC_BYTES)
                output.extend([row, *retire])
                retire = []
                continue
        output.append(row)
    return output


class WindowsSponzaTest(unittest.TestCase):
    def inspect(self, rows):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "p1.jsonl"
            write_trace(path, rows)
            return win.inspect_trace(path, "both", 0, cycles=1)

    def test_adapter_and_memory(self):
        self.assertEqual(win.adapter_sample(SAMPLE)["total_mib"], 6144)
        for text in ("", SAMPLE + "\n" + SAMPLE, SAMPLE.replace("6144", "3072"),
                     SAMPLE.replace("4912", "N/A"), SAMPLE.replace(ADAPTER, "WARP")):
            with self.subTest(text=text), self.assertRaises(ValueError):
                win.adapter_sample(text)
        with patch.object(win.subprocess, "check_output", return_value=SAMPLE.replace("4912", "1200")):
            with self.assertRaisesRegex(ValueError, "headroom"):
                win.observe_adapter([], True)

    def test_scene_requires_real_hardware_and_staged_inputs(self):
        self.assertEqual(win.scene(LOG, SETTINGS, ADAPTER)[0]["proxies"], 393)
        for text in ("D:/assets", "Registered 393", "validation layers enabled", ADAPTER,
                     "source=env", "normal_sources=24", "ORM 374", "cosine_samples=256",
                     "Loaded cache:", "IBL wired", "device-local", "clean exit at frame 120"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                win.scene(LOG.replace(text, "missing"), SETTINGS, ADAPTER)
        for error in ("GPU fault", "Validation Error: problem", "VK_ERROR_DEVICE_LOST", "VUID-12345"):
            with self.subTest(error=error), self.assertRaises(ValueError):
                win.scene(LOG + error, SETTINGS, ADAPTER)

    def test_switches_require_last_use_and_pending_retirement(self):
        self.assertEqual(self.inspect(sample_trace())["vma"]["confirmed_in_flight_switches"], 2)
        with self.assertRaisesRegex(ValueError, "pending fence"):
            self.inspect(sample_trace(False))
        with self.assertRaisesRegex(ValueError, "pending fence"):
            self.inspect([r for r in sample_trace() if r.get("kind") != 3])

    def test_allocator_totals_and_heap_budget(self):
        for key, bad in (("driver_heaps", None), ("vma_total_block_bytes", 1), ("vma_total_unused_bytes", None),
                         ("driver_heaps", [dict(index=0, usage_bytes=1000, budget_bytes=999)])):
            rows = sample_trace()
            rows[0][key] = bad
            with self.subTest(key=key), self.assertRaises(ValueError):
                self.inspect(rows)

    def test_missing_or_overlapping_vma_bindings(self):
        for key, bad in (("vma_block_id", 0), ("vma_offset", 1), ("vma_dedicated", 2),
                         ("vma_allocation_bytes", 0), ("vma_block_id", 1)):
            rows = sample_trace()
            next(r for r in rows if r.get("kind") == 0 and r["id"] == 2)[key] = bad
            with self.subTest(key=key, bad=bad), self.assertRaises(ValueError):
                self.inspect(rows)


if __name__ == "__main__":
    unittest.main()
