"""Synthetic, isolated parser regressions. These are never capture evidence."""
import json
from pathlib import Path
import tempfile
import unittest
if __package__:
    from .check_ssao import CASES, STAGES, check, fnv
else:
    from check_ssao import CASES, STAGES, check, fnv


def mock_log(prefix):
    lines = [
        "[VulkanDevice] Picked physical device: Synthetic Test Adapter",
        "[VulkanDevice] Driver: driver_id=5 api_version=1 driver_version=2 vendor_id=3 device_id=4",
        "[VulkanDevice] Initialized with validation layers enabled.",
        "[P0SSAODevice] hardware=1 directions=6 samples=3 kernel=2",
        "SSAO_SignalControls...",
        "SSAO_Baseline...",
    ]
    for gen, side in enumerate((256,128,256)):
        sample = {}
        for scale, stage in enumerate(STAGES):
            size = (side//2 if scale == 0 else side)**2
            raw = b"\x00\x3c" * (size//8) + b"\x00\x38" * (7*size//8)
            Path(f"{prefix}-{side}-{stage}.r16f").write_bytes(raw)
            sample[stage] = (fnv(raw), 7*size//8)
        for i, case in enumerate(CASES):
            slot = (0,0,0,1,2,0,0)[i]
            active = i not in (0,5)
            row = dict(case=case, generation=gen, side=side, slot=slot, init_textures=2*(i==1),
                       init_buffers=9*(i==1), compile_ns=10, encode_ns=20, pool_objects=0,
                       passes=int(active), dispatches=2*active, submit_through_fence_ns=2000,
                       texture_creates=0, buffer_creates=0, vma_allocations=15 if i else 4,
                       vma_bytes=2**19 if i else 2**17, vma_block_bytes=2**20)
            if i:
                for j, stage in enumerate(STAGES):
                    d = side if j else side//2
                    row[stage] = dict(handle=str(j), image=str(j+9), block="55", offset=j*2**16,
                                      allocation_bytes=2*d*d, block_bytes=2**20, alignment=256,
                                      memory_type=4, side=d, format="R16F", logical_bytes=2*d*d)
                row["unique_backing_bytes"] = 2**20
            if active:
                row.update(timestamp_bits=32, period_ns=1, gpu_source="bottom_of_pipe", rg_imported_writes=2,
                           rg_first_last="LumenSSAO", trace_sampled_by_filter=True)
                for j, stage in enumerate(STAGES):
                    row[stage+"_gpu"] = dict(start=str(j*100), end=str(j*100+50),
                                             available=1, vk_result=0, ms=5e-5, status="ok")
                    row[stage+"_set"] = str(3*j+slot)
                    row[stage+"_hash"] = "18" if i == 1 else sample[stage][0]
                    row[stage+"_center"] = 1.0 if i == 1 else .5
                    row[stage+"_darker"] = 0 if i == 1 else sample[stage][1]
            else:
                row["retained"] = bool(i)
            lines.append("[P0SSAO] " + json.dumps(row))
        lines.append(f"[P0SSAODrain] generation={gen} live_bytes=0 retained_block_bytes=1048576")
    lines.append("通过: 2 (100%) 所有测试都通过了!")
    return "\n".join(lines)


class Checks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        cls.prefix = Path(cls.tmp.name)/"synthetic"
        cls.log = mock_log(cls.prefix)
        cls.adapter = "Synthetic Test Adapter"

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_sample(self):
        result = check(self.log, 0, self.adapter, self.prefix)
        self.assertTrue(result["all_queries_readable"])
        self.assertEqual(len(result["dump_sha256"]), 4)

    def test_payload(self):
        path = Path(str(self.prefix)+"-256-trace.r16f")
        data = path.read_bytes()
        try:
            path.write_bytes(data[:-1])
            with self.assertRaises(ValueError):
                check(self.log, 0, self.adapter, self.prefix)
        finally:
            path.write_bytes(data)

    def test_bad_evidence(self):
        for old, new in [
            ("[P0SSAO] ", "[omitted] "), ('"case": "cold_off"', '"case": "hot_off"'),
            ('"retained": false', '"retained": 0'), ('"generation": 0', '"generation": 0, "generation": 0'),
            ('"texture_creates": 0', '"texture_creates": 1'), ('"buffer_creates": 0', '"buffer_creates": false'),
            ('"trace_center": 0.5', '"trace_center": 1.0'), ('"offset": 65536', '"offset": 0'),
            ('"init_buffers": 9', '"init_buffers": 8'), ('"image": "10"', '"image": "9"'),
            ('"trace_set": "1"', '"trace_set": "0"'), ('"trace_sampled_by_filter": true', '"trace_sampled_by_filter": 1'),
            ('"available": 1', '"available": 0'), ('"status": "ok"', '"status": "unsupported"'),
            ('"ms": 5e-05', '"ms": 0.001'), ('"end": "50"', '"end": "0"'),
            ('"unique_backing_bytes": 1048576', '"unique_backing_bytes": 2097152'),
            ("live_bytes=0", "live_bytes=1"), ("hardware=1", "hardware=0"),
            ("所有测试都通过了!", "device lost"), ("Initialized with validation layers enabled.", ""),
        ]:
            with self.subTest(old=old, new=new):
                self.assertIn(old, self.log)
                with self.assertRaises(ValueError):
                    check(self.log.replace(old,new,1), 0, self.adapter)

    def test_terminal(self):
        for text, code, adapter in ((self.log, 1, self.adapter), (self.log, 0, "Other"),
                                    (self.log+"\nValidation Error", 0, self.adapter),
                                    (self.log+"\nVUID-foo", 0, self.adapter),
                                    (self.log+"\nVK_ERROR_DEVICE_LOST", 0, self.adapter)):
            with self.assertRaises(ValueError):
                check(text, code, adapter)

    def test_missing_query(self):
        self.assertIn('"ms": 5e-05, "status": "ok"', self.log)
        result = check(self.log.replace('"ms": 5e-05, "status": "ok"',
                       '"ms": null, "status": "invalid_sample", "reason": "zero_ticks"').replace(
                       '"end": "50"', '"end": "0"').replace('"end": "150"', '"end": "100"'), 0, self.adapter)
        self.assertFalse(result["all_queries_readable"])
        self.assertEqual(result["diagnostic_query_samples"], {"trace": 0, "filter": 0})


if __name__ == "__main__":
    unittest.main()
