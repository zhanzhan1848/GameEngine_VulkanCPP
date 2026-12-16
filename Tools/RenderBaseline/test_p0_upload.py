"""CPU-only receipt cases. None of these synthetic samples is hardware evidence."""
import unittest
from unittest import mock
from pathlib import Path
import tempfile

if __package__:
    from . import p0_upload as audit
else:
    import p0_upload as audit

DEVICE = """[VulkanDevice] Debug messenger initialized.
[VulkanDevice] Picked physical device: Fixture GPU
[VulkanDevice] Driver: driver_id=14 api_version=1 driver_version=4 vendor_id=2 device_id=3
[VulkanDevice] Initialized with validation layers enabled.
"""
CONTROL = DEVICE + """300-frame rolling max-abs-diff = 0
untouched-region mismatches: 0
overflow fallback max-abs-diff = 0
FlushBlocking mismatches: 0
SSIM vs Metal staged ref: 1
"""
SETTINGS = dict(PRIMAL_TEST_ASSET_DIR="/fixture", PRIMAL_TEST_MODEL="Sponza.model",
                PRIMAL_TEST_LIGHT_FILE="/sun", PRIMAL_SDF_CACHE_PATH="/cache", SPONZA_MAX_FRAMES="1")
SCENE = DEVICE + """model path: /fixture/Sponza.model (model=Sponza.model, source=env)
Loading HDR: /fixture/textures/hdr/sunset.hdr (source=env)
[Part37] IBL wired to pipeline
[Part30.4] Registered 393 materials
[WorldLightFixture] loaded lights=1 file=/sun
[WorldBounceReference] grid=30x17 cosine_samples=256 material=owner_card
[WorldGI.NativeExtent] image=1920x1080 desc=1920x1080
[Pipeline] render=1920x1080
[OfflineSDFMerger] Loaded cache: /cache
[Part30.4] Loaded 393 meshes from Sponza.model
[Part30.4] Scene proxies: 393
Textures: diffuse 392 loaded / 1 fallback; normal 392 / 1; ORM 374 / 19
[FRAME_TIMING] frame=0 slot=0
SPONZA_MAX_FRAMES=1 reached — clean exit at frame 1
"""


def bucket(power, n, size):
    return dict(upper_log2_bytes=power, requests=n, bytes=size)


def allocations(n, size, mapped, typ=0):
    return [dict(allocations=n, vma_bytes=size, mapped=mapped, memory_type=typ)] if n else []


def group(n=0, size=0, mapped=0, direct=0, staged=0, submit=0, idle=0, fence=0, is_buffer=False):
    result = dict(requests=n, bytes=size, largest_bytes=size // n if n else 0, mapped_allocations=mapped,
                  request_sizes=[bucket((size//n-1).bit_length(), n, size)] if n else [],
                  coherent_mappings=mapped, staged_writes=staged, mapped_writes=direct,
                  destination=allocations(n, size, direct if not submit else 0) if is_buffer else [],
                  staging=allocations(mapped, size, mapped) if submit else [])
    counts = (n if is_buffer else 0, staged, direct, n, n if is_buffer else 0, submit, idle, fence)
    for key, count in zip(audit.STEPS, counts):
        result[key] = dict(calls=count, ns=count, max_ns=int(bool(count)), errors=0, first_error=0)
    return result


def base(window):
    return dict(schema=3, memory_heaps=[dict(size_bytes=8 << 30, flags=1)],
                memory_types=[dict(heap=0, flags=7)], backend="vulkan", window=window, hang_diag=0, errors=0, device_type=1,
                vendor_id=2, device_id=3, driver_version=4, driver_heaps=None, budget_reason="VK_EXT_memory_budget unavailable",
                vma_block_bytes=64, vma_allocation_bytes=32, wall_ns=20000, **{g: group() for g in audit.GROUPS})


def startup(shared=False):
    row = base("sponza_init_to_first_end_frame")
    calls = 24 + (24 + 18 if shared else 392 + 374)
    row.update(sdf="hit", shared_linear=int(shared), diffuse_sources=24, texture_calls=calls, scene_ns=16000,
               geometry_ns=8000, decode_ns=800, materials_ns=6500, sdf_ns=1, init_ns=18000,
               vertex=group(393, 393*32, 393, staged=393, submit=393, idle=393, is_buffer=True),
               index=group(393, 393*8, 393, direct=393, is_buffer=True),
               texture=group(calls, calls*64, calls, direct=calls, submit=calls, fence=calls, is_buffer=True))
    return row


def pair():
    rows = [base("ring_normal"), base("ring_overflow")]
    a, b = 16384, 4*audit.MIB
    for force, row in enumerate(rows):
        spare = force * 12 * audit.MIB
        row.update(fixture_upload_ns=100, capacity_bytes=16*audit.MIB, reserved_bytes=spare, high_water_bytes=spare+a+(1-force)*b,
                   overflows=force, pending_before_flush=force, readback_bytes=a+b, readback_fnv1a64=3153422833977467685,
                   ring=group(2-force, a+(1-force)*b, 1, submit=1, idle=force, fence=1-force),
                   fallback=group(force, b*force, force, staged=force, submit=force, idle=force))
        row["ring"]["staging"] = allocations(1, 16*audit.MIB, 1)
        row["ring"]["largest_bytes"] = a if force else b
        row["ring"]["request_sizes"] = [bucket(14, 1, a)] + [bucket(22, 1, b)] * (1-force)
    return rows


class TestUpload(unittest.TestCase):
    def test_startup(self):
        row = startup()
        self.assertEqual(audit.validate(row, SCENE, "Fixture GPU"), (2, 3, 4, 1))
        summary = audit.startup(row, SCENE, SETTINGS, "hit")
        self.assertEqual(summary["wait_ns"], 393 + row["texture_calls"])
        self.assertIsNone(summary["first_physical_display_ns"])
        self.assertIsNone(summary["gpu_completed_mib_per_s"])

    def test_request_size_upper_bounds(self):
        g = dict(requests=100, bytes=50 + 45*4 + 4*5 + 9, largest_bytes=9, request_sizes=[
            bucket(0, 50, 50), bucket(2, 45, 45*4), bucket(3, 4, 4*5), bucket(4, 1, 9)])
        self.assertEqual(audit.size_bounds(g), {"p50": 1, "p95": 4, "p99": 8})
        self.assertEqual(audit.size_bounds(group()), {})
        self.assertEqual(audit.size_bounds(group(1, (1 << 63)+1))["p99"], 1 << 64)
        summary = audit.startup(startup(), SCENE, SETTINGS, "hit")
        self.assertEqual(summary["groups"]["vertex"]["request_size_upper_bounds_bytes"]["p95"], 32)

    def test_bad_bucket_evidence(self):
        for buckets in (None, [], [bucket(5, 394, 393*32)], [bucket(5, 393, 393*32-1)],
                        [bucket(5, 392, 392*32), bucket(5, 1, 32)], [bucket(6, 393, 393*32)],
                        [bucket(65, 393, 393*32)], [bucket(5, 393, 393*32), bucket(0, 0, 0)]):
            row = startup()
            row["vertex"]["request_sizes"] = buckets
            with self.subTest(buckets=buckets), self.assertRaises(ValueError):
                audit.validate(row, SCENE, "Fixture GPU")
        # Two requests of 17 bytes cannot contain the advertised 32-byte maximum.
        with self.assertRaises(ValueError):
            audit.size_bounds(dict(requests=2, bytes=34, largest_bytes=32, request_sizes=[bucket(5, 2, 34)]))
        rows = pair()
        rows[0]["ring"]["request_sizes"] = [bucket(21, 2, rows[0]["ring"]["bytes"])]
        with self.assertRaisesRegex(ValueError, "unexpected fixture distribution"):
            audit.staging(rows, CONTROL)

    def test_unified_visibility_does_not_imply_mapping(self):
        row = startup()
        audit.validate(row, SCENE, "Fixture GPU")
        # Identical host-visible memory type on UMA. Only the staging allocation is mapped.
        self.assertEqual(row["vertex"]["destination"][0]["mapped"], 0)
        self.assertEqual(row["vertex"]["staging"][0]["mapped"], 393)
        row["vertex"]["destination"], row["vertex"]["staging"] = row["vertex"]["staging"], row["vertex"]["destination"]
        with self.assertRaisesRegex(ValueError, "unexpected destination"):
            audit.validate(row, SCENE, "Fixture GPU")

    def test_discrete_heap_and_noncoherent_flushed_memory(self):
        row = startup(shared=True)
        log = SCENE + "[P1Sponza] normal_sources=24 orm_sources=18 format=RGBA8_UNorm shared_sampler=1"
        settings = SETTINGS | {"PRIMAL_P1_SHARE_LINEAR_MAPS": "1"}
        row.update(device_type=2, memory_heaps=[dict(size_bytes=6 << 30, flags=1), dict(size_bytes=8 << 30, flags=0)],
                   memory_types=[dict(heap=0, flags=1), dict(heap=1, flags=2)],
                   driver_heaps=[dict(index=i, budget_bytes=1 << 30, usage_bytes=1024) for i in (0, 1)])
        for name, role in (("index", "destination"), ("texture", "staging"), ("vertex", "staging")):
            row[name][role][0]["memory_type"] = 1
            row[name]["coherent_mappings"] = 0
        audit.validate(row, log, "Fixture GPU")
        audit.startup(row, log, settings, "hit")
        with self.assertRaises(ValueError):
            audit.startup(row, log.replace("normal_sources=24", "normal_sources=25"), settings, "hit")
        row["driver_heaps"][1]["index"] = 0
        with self.assertRaisesRegex(ValueError, "invalid driver budgets"):
            audit.validate(row, log, "Fixture GPU")

    def test_swapped_desktop_paths_fail_even_with_consistent_counts(self):
        row = startup()
        row["vertex"], row["index"] = row["index"], row["vertex"]
        with self.assertRaisesRegex(ValueError, "unexpected destination"):
            audit.validate(row, SCENE, "Fixture GPU")
        with self.assertRaisesRegex(ValueError, "unexpected desktop upload path"):
            audit.startup(row, SCENE, SETTINGS, "hit")

    def test_missing_or_inconsistent_placement(self):
        for field, value in (("memory_type", 1), ("mapped", 392), ("allocations", 394), ("vma_bytes", 1000)):
            row = startup()
            row["vertex"]["staging"][0][field] = value
            with self.subTest(field=field), self.assertRaises(ValueError):
                audit.validate(row, SCENE, "Fixture GPU")
        for key, value in (("schema", 1), ("memory_types", [dict(heap=0, flags=1)]),
                           ("memory_heaps", []), ("memory_types", [dict(heap=2, flags=7)])):
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit.validate(startup() | {key: value}, SCENE, "Fixture GPU")
        for name, role in (("index", "destination"), ("texture", "destination"), ("texture", "staging")):
            row = startup()
            row[name][role] = []
            with self.subTest(name=name, role=role), self.assertRaises(ValueError):
                audit.validate(row, SCENE, "Fixture GPU")
        row = pair()[0]
        row["ring"]["staging"][0]["vma_bytes"] = row["ring"]["bytes"]
        with self.assertRaisesRegex(ValueError, "allocation too small"):
            audit.validate(row, CONTROL, "Fixture GPU")

    def test_missing_upload_and_validation(self):
        row = startup()
        row["texture"] = group(4, 4000, 4, direct=4, submit=4, fence=4, is_buffer=True)
        row["texture_calls"] = 4
        with self.assertRaisesRegex(ValueError, "texture calls"):
            audit.startup(row, SCENE, SETTINGS, "hit")
        for log in (SCENE + "VUID-vkQueueSubmit-00001", SCENE.replace("Debug messenger initialized.", "silent")):
            with self.assertRaises(ValueError):
                audit.validate(startup(), log, "Fixture GPU")

    def test_staging(self):
        for row in pair():
            audit.validate(row, CONTROL, "Fixture GPU")
        audit.staging(pair(), CONTROL)

    def test_staging_6gb_discrete_8mib_ring(self):
        rows = pair()
        a, b = 16384, 4 * audit.MIB
        for force, row in enumerate(rows):
            spare = force * 4 * audit.MIB
            row.update(capacity_bytes=8 * audit.MIB, reserved_bytes=spare,
                       high_water_bytes=spare + a + (1 - force) * b)
            row["ring"]["staging"] = allocations(1, 8 * audit.MIB, 1)
            audit.validate(row, CONTROL, "Fixture GPU")
        audit.staging(rows, CONTROL)
        bad = pair()
        bad[0]["capacity_bytes"] = 12 * audit.MIB
        bad[0]["ring"]["staging"] = allocations(1, 12 * audit.MIB, 1)
        with self.assertRaisesRegex(ValueError, "capacity"):
            audit.staging(bad, CONTROL)

    def test_failures(self):
        for key, value in (("errors", 1), ("hang_diag", 1), ("device_type", 4), ("driver_version", 5),
                           ("budget_reason", ""), ("wall_ns", 2), ("vma_block_bytes", 0)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit.validate(startup() | {key: value}, SCENE, "Fixture GPU")
        for log in (SCENE+"GPU fault", SCENE+"Validation Error", SCENE.replace("enabled.", "disabled.")):
            with self.assertRaises(ValueError):
                audit.validate(startup(), log, "Fixture GPU")
        with self.assertRaises(ValueError):
            audit.validate(startup(), SCENE, "Other GPU")
        for step in audit.STEPS:
            row = startup()
            row["vertex"][step]["errors"] = 1
            with self.assertRaises(ValueError):
                audit.validate(row, SCENE, "Fixture GPU")

    def test_missing_startup_evidence(self):
        for key, value in (("sdf", "rebuilt"), ("shared_linear", 1), ("geometry_ns", 2), ("texture_calls", 6)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit.startup(startup() | {key: value}, SCENE, SETTINGS, "hit")
        for key, step in (("index", "flush"), ("vertex", "queue_wait_idle"), ("texture", "wait_for_fences")):
            row = startup()
            row[key][step] = group()[step]
            with self.assertRaises(ValueError):
                audit.startup(row, SCENE, SETTINGS, "hit")
        for marker in ("Loaded cache:", "source=env", "cosine_samples=256", "clean exit", "frame=0", "393 meshes"):
            with self.assertRaises(ValueError):
                audit.startup(startup(), SCENE.replace(marker, "absent"), SETTINGS, "hit")

    def test_missing_or_empty_overflow(self):
        for key in ("fixture_upload_ns", "pending_before_flush", "overflows", "readback_bytes", "readback_fnv1a64", "reserved_bytes"):
            rows = pair()
            rows[1][key] = 0
            with self.subTest(key=key), self.assertRaises(ValueError):
                audit.staging(rows, CONTROL)
        for key in ("ring", "fallback"):
            rows = pair()
            rows[1][key]["queue_wait_idle"] = group()["queue_wait_idle"]
            with self.assertRaises(ValueError):
                audit.staging(rows, CONTROL)
        rows = pair()
        rows[1]["ring"]["coherent_mappings"] = 0
        with self.assertRaises(ValueError):
            audit.staging(rows, CONTROL)
        with self.assertRaises(ValueError):
            audit.staging(pair(), CONTROL.replace("SSIM", "missing"))

    def test_multiconfig_staging_and_reference(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(audit.native, "ROOT", Path(tmp)):
            cwd = Path(tmp) / "Tests/UnitTests"
            ref = Path("ReferenceImages/P4c-F4/rolling_final_metal.png")
            for file in (cwd / "Assets" / ref, Path(tmp) / "EngineTest/assets" / ref):
                file.parent.mkdir(parents=True)
                file.write_bytes(b"fixture")
            for subdir in ("", "Release", "Debug"):
                run = {}
                self.assertEqual(audit.staging_directory(cwd / subdir / "TestVulkanStagingUpload.exe", run), cwd)
                self.assertEqual(run["staging_reference_sha256"], audit.native.digest(cwd / "Assets" / ref))
            (cwd / "Assets" / ref).write_bytes(b"stale")
            with self.assertRaisesRegex(ValueError, "reference differs"):
                audit.staging_directory(cwd / "Release/TestVulkanStagingUpload.exe", {})

    def test_broken_or_ambiguous_evidence(self):
        for raw in ('{"overflows":0,"overflows":1}', '{"metric":{"calls":23,"calls":1}}'):
            with self.assertRaisesRegex(ValueError, "duplicate"):
                audit.json.loads(raw, object_pairs_hook=audit.unique_fields)
        for key in ("overflows", "pending_before_flush"):
            rows = pair()
            rows[1][key] = True
            with self.assertRaises(ValueError):
                audit.staging(rows, CONTROL)
        rows = pair()
        rows[1]["fallback"]["staged_writes"] = True
        with self.assertRaises(ValueError):
            audit.staging(rows, CONTROL)
        for extra in ("FlushBlocking mismatches: 1", "SSIM vs Metal staged ref: 0.02"):
            with self.assertRaises(ValueError):
                audit.staging(pair(), CONTROL + extra)
        for step, name in (("queue_wait_idle", "vertex"), ("wait_for_fences", "texture")):
            row = startup()
            row[name][step].update(ns=0, max_ns=0)
            with self.assertRaisesRegex(ValueError, "waiting time"):
                audit.startup(row, SCENE, SETTINGS, "hit")
        with self.assertRaisesRegex(ValueError, "disabled budget"):
            audit.validate(startup() | {"budget_reason": "PRIMAL_VK_MEM_BUDGET_DIAG disabled"}, SCENE, "Fixture GPU")
        for marker in ("Registered 393 materials", "IBL wired to pipeline"):
            with self.assertRaises(ValueError):
                audit.startup(startup(), SCENE.replace(marker, "absent"), SETTINGS, "hit")

    def test_cold_hot_change_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            args = mock.Mock(out=folder, binary=folder/"host", pairs=1, shader_root=folder,
                             adapter="Fixture GPU", rebuild_sdf=True)
            def simulate(args, report, name, binary, cwd, settings, expected):
                cache = Path(settings["PRIMAL_SDF_CACHE_PATH"])
                self.assertEqual(cache.exists(), expected == "hit")
                cache.write_bytes(expected.encode())
            with mock.patch.object(audit, "prepare", return_value={}), mock.patch.object(audit, "launch", simulate):
                with self.assertRaisesRegex(ValueError, "cache changed"):
                    audit.collect_pairs(args, {})


if __name__ == "__main__":
    unittest.main()
