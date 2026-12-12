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


def sample_trace(pending=True, cycles=1):
    """Add VMA observations to the shared submission and retirement timeline."""
    rows = trace(cycles=cycles, pending=pending)
    for row in rows:
        if row["event"] == "resource":
            if row["kind"] == 0:
                row.update(vma_block_id=row["id"], vma_block_bytes=row["bytes"], vma_offset=0,
                           vma_allocation_bytes=row["bytes"], vma_dedicated=1)
        else:
            row.update(vma_total_block_bytes=4096 * win.MIB, vma_total_allocation_bytes=3584 * win.MIB,
                       vma_total_unused_bytes=512 * win.MIB,
                       driver_heaps=[dict(index=0, usage_bytes=4096 * win.MIB, budget_bytes=5600 * win.MIB)])
    return rows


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
        with self.assertRaisesRegex(ValueError, "SC last-use"):
            self.inspect([r for r in sample_trace() if r.get("kind") != 3])

    def test_independent_rollbacks_preserve_forty_in_flight_observations(self):
        self.assertEqual(win.STRESS_FRAMES, 328)
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "p1.jsonl"
            rows = sample_trace(cycles=20)
            write_trace(path, rows)
            result = win.inspect_trace(path, "both", 0, cycles=20)
            self.assertEqual(result["vma"]["confirmed_in_flight_switches"], 40)
            self.assertEqual(result["vma"]["creates"]["nanite"], 40)
            self.assertEqual(result["rollback"]["requested"], dict(SC=20, A=20, Nanite=20, both=20))
            with self.assertRaisesRegex(ValueError, "both policies"):
                win.inspect_trace(path, "A", 0, cycles=20)
            next(r for r in rows if r["event"] == "submitted" and r["frame"] == 325)["sc_requested"] = True
            write_trace(path, rows)
            with self.assertRaisesRegex(ValueError, "sc_requested"):
                win.inspect_trace(path, "both", 0, cycles=20)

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


    def test_d3d12_requires_one_validated_hardware_host(self):
        log = LOG.replace("[VulkanDevice] Picked physical device:", "[Part30.4] D3D12 device:").replace(
            "[VulkanDevice] Initialized with validation layers enabled.",
            "[D3D12:init] stage 1.2 debug layer enabled\n[D3D12:init] stage 3.1 D3D12CreateDevice (FL=0xc000, adapter=hw)\n"
            "[P1InfoQueue] before_filters denied=0 discarded=0 stored=8")
        log = "\n".join(line for line in log.splitlines() if "[VK-MEMBUDGET]" not in line)
        settings = dict(SETTINGS, RHI_TEST_PLATFORM="d3d12")
        result, heap = win.scene(log, settings, ADAPTER)
        self.assertEqual(result["adapter"], ADAPTER)
        self.assertIsNone(heap)
        for marker in ("adapter=hw)", "stage 1.2 debug", "D3D12 device:", "normal_sources=24", "cosine_samples=256"):
            with self.subTest(marker), self.assertRaises(ValueError):
                win.scene(log.replace(marker, "missing"), settings, ADAPTER)
        for error in ("id=690 severity=ERROR", "severity=CORRUPTION", "ID3D12InfoQueue unavailable",
                      "message count limit dropped", "storage filter denied", "DXGI_ERROR_DEVICE_HUNG",
                      "hr=0x80070057", "[D3D12Device] UAV write skipped", "[VulkanDevice] Picked physical device:", "[PRIMAL:ERROR][RHI] fault"):
            with self.subTest(error), self.assertRaises(ValueError):
                win.scene(log + "\n" + error, settings, ADAPTER)

    def test_d3d12_dxgi_and_owner_proof_without_vma(self):
        def fill(rows):
            for row in rows:
                for key in list(row):
                    if key.startswith("vma_") or key == "driver_heaps":
                        del row[key]
                if row["event"] != "resource":
                    row["dxgi"] = dict(vendor=0x10de, device=0x1c03, dedicated_bytes=6144 * win.MIB,
                                       local_budget=5500 * win.MIB, local_usage=3648 * win.MIB,
                                       local_allocated_bytes=3100 * win.MIB, local_block_bytes=3400 * win.MIB,
                                       info_queue_checked=True, denied=0, discarded=0)
            return rows

        def inspect(rows, case="both", cycles=1):
            with tempfile.TemporaryDirectory() as tmp:
                path = Path(tmp) / "p1.jsonl"
                write_trace(path, fill(rows))
                return win.inspect_trace(path, case, None, cycles=cycles, backend="d3d12")

        for name in win.native.CASES:
            result = inspect(trace(cycles=0, case=name), name, 0)
            self.assertNotIn("vma", result)
            self.assertIsNone(result["dxgi"]["per_owner_committed_bytes"])
            self.assertEqual(result["dxgi"]["observed_max_local_allocated_bytes"], 3100 * win.MIB)
            self.assertEqual(result["dxgi"]["observed_max_local_block_bytes"], 3400 * win.MIB)
        result = inspect(sample_trace())
        self.assertEqual(result["dxgi"]["confirmed_in_flight_switches"], 2)
        with self.assertRaisesRegex(ValueError, "pending fence"):
            inspect(sample_trace(False))
        for key, value in (("info_queue_checked", False), ("vendor", 0), ("device", 42),
                           ("denied", 1), ("discarded", 1), ("local_usage", 0),
                           ("local_allocated_bytes", True), ("local_block_bytes", 3099 * win.MIB),
                           ("dedicated_bytes", 1), ("local_budget", 4096 * win.MIB)):
            rows = fill([{"event": "initialized"}, {"event": "drained"}])
            rows[-1]["dxgi"][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                win.dxgi_observations(rows)

    def test_d3d12_disk_inventory_is_not_a_pso_receipt(self):
        entries, records = {}, []
        for i, path in enumerate(win.REQUIRED_SHADERS):
            stage = "PS" if ".frag." in path else "CS"
            entries[path[:-4] + ".cso"] = dict(stage=stage, bytes=32, fnv64=i, sha256=str(i))
            records.append(f"[P1DXIL] stage={stage} bytes=32 fnv64={i}")
        text = "\n".join(records)
        self.assertEqual(len(win.verify_dxil(text, entries)), len(entries))
        for bad in ("", "\n".join(records[:-1]), text.replace("PS", "CS"), text.replace("32", "31"),
                    text.replace("fnv64=2", "fnv64=0"), text + "\n[P1DXIL] corrupt"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                win.verify_dxil(bad, entries)


    def test_d3d12_matrix_requires_reserve_and_two_generations(self):
        limit = win.RESERVE_MIB * win.MIB + win.stress.POOL_BYTES + 2 * win.stress.SC_BYTES
        with self.assertRaisesRegex(ValueError, "margin"):
            win.check_matrix_budget({"dxgi": {"observed_min_driver_headroom_bytes": limit - 1}}, "d3d12")
        win.check_matrix_budget({"dxgi": {"observed_min_driver_headroom_bytes": limit}}, "d3d12")
        win.check_matrix_budget({"vma": {"observed_min_driver_headroom_bytes": limit - win.stress.SC_BYTES}}, "vulkan")


if __name__ == "__main__":
    unittest.main()
