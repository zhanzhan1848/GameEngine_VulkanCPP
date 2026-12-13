"""CPU-only checks for Windows Sponza receipts. No adapter or renderer is opened."""

from contextlib import redirect_stdout
from copy import deepcopy
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from Tools.RenderBaseline.test_p1_info_queue import queue_log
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


def d3d_log():
    log = LOG.replace("[VulkanDevice] Picked physical device:", "[Part30.4] D3D12 device:").replace(
        "[VulkanDevice] Initialized with validation layers enabled.",
        "[D3D12:init] stage 1.2 debug layer enabled\n[D3D12:init] stage 3.1 D3D12CreateDevice (FL=0xc000, adapter=hw)\n"
        "[D3D12SwapChain] create: factory=enumeration adapter_luid_match=1 hwnd=0x1 size=1920x1080 BufferCount=3\n"
        "[P1FrameHost] external=1 builtin_forward=0\n"
        + queue_log())
    log = "\n".join(line for line in log.splitlines() if "[VK-MEMBUDGET]" not in line)
    return log


def recording_rows(rebuild=False):
    rows = []
    for row in trace(backend="d3d12", cycles=0, case="A"):
        rows.append(row)
        if row["event"] == "initialized":
            break
    initial = rows[-1]
    initial["dxgi"] = dict(vendor=0x10de, device=0x1c03, dedicated_bytes=6144 * win.MIB,
                           local_budget=5500 * win.MIB, local_usage=3648 * win.MIB,
                           local_allocated_bytes=3100 * win.MIB, local_block_bytes=3400 * win.MIB,
                           info_queue_checked=True, denied=0, discarded=0)
    if rebuild:
        old = [row for row in rows if row.get("owner") == "sc"]
        rows.extend(dict(row, kind=kind) for kind in (4, 5) for row in old)
        rows.extend(dict(row, id=i + 10, generation=2) for i, row in enumerate(old))
    last = deepcopy(initial)
    last.update(event="submit_failed", frame=1, can_record=False)
    return rows + [last]


def fault_log(mode):
    return (d3d_log().split("[SponzaRun]")[0] +
            "[PRIMAL:ERROR][Render] Discarded D3D12 Surface Cache recording requires pipeline recreation\n"
            f"[P1Recording] mode={mode} ended=1 submitted={int(mode == 'lost-receipt')} idle=1 ticket=0 can_record=0\n")


def sample_trace(pending=True, cycles=1, case="both"):
    """Add VMA observations to the shared submission and retirement timeline."""
    rows = trace(cycles=cycles, pending=pending, case=case)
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

    def test_scene_identity_is_independent_of_drain_count(self):
        initial = dict(adapter=ADAPTER, proxies=393, info_queue=dict(checks=8, warnings=0))
        stress = dict(initial, info_queue=dict(checks=980, warnings=2))
        self.assertEqual(win.scene_identity(initial), win.scene_identity(stress))
        for key in ("adapter", "proxies"):
            self.assertNotEqual(win.scene_identity(initial), win.scene_identity(dict(stress, **{key: 0})))
        self.assertIn("info_queue", initial)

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
        log = d3d_log()
        settings = dict(SETTINGS, RHI_TEST_PLATFORM="d3d12", PRIMAL_P1_EXTERNAL_PIPELINE="1")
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

    def test_external_sponza_host_requires_real_frame_and_adapter_evidence(self):
        log = d3d_log()
        settings = dict(SETTINGS, RHI_TEST_PLATFORM="d3d12", PRIMAL_P1_EXTERNAL_PIPELINE="1")
        host = "[P1FrameHost] external=1 builtin_forward=0"
        for bad in (log.replace(host, ""), log.replace("builtin_forward=0", "builtin_forward=1"),
                    log.replace("adapter_luid_match=1", "adapter_luid_match=0"), log + "\n" + host,
                    log + "\n[D3D12SwapChain] QI hr=0x80004002",
                    log + "\n[D3D12CommandBuffer] InsertBarrier skipped: host-heap buffer",
                    *(log + f"\n[D3D12_VA] name='{name}' 2048x2048" for name in
                      ("ShadowDepthBuffer", "ShadowMapArray", "ShadowMapTempArray", "ShadowCubeMapArray"))):
            with self.assertRaises(ValueError):
                win.scene(bad, settings, ADAPTER)
        with self.assertRaises(ValueError):
            win.scene(log, dict(settings, PRIMAL_P1_EXTERNAL_PIPELINE="0"), ADAPTER)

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


    def test_d3d12_recording_log_requires_precise_failure_and_validation(self):
        for mode in win.RECORDING_FAILURES:
            settings = dict(SETTINGS, RHI_TEST_PLATFORM="d3d12", PRIMAL_P1_EXTERNAL_PIPELINE="1", PRIMAL_P1_TEST_D3D12_RECORDING=mode,
                            PRIMAL_P1_SC="0", PRIMAL_P1_NANITE="0", PRIMAL_P1_TRACE="p1.jsonl")
            log = fault_log(mode)

            def scene(text, env=settings):
                return win.scene(text, env, ADAPTER, recording_failure=mode)

            self.assertEqual(scene(log), scene(log.replace("[PRIMAL:ERROR][Render] ", "")))
            self.assertEqual(scene(log), win.scene(d3d_log(), settings, ADAPTER))
            with self.assertRaises(ValueError):
                win.scene(log, settings, ADAPTER)
            for key in ("PRIMAL_P1_SC", "PRIMAL_P1_NANITE", "PRIMAL_P1_CYCLES", "RHI_TEST_PLATFORM",
                        "PRIMAL_P1_TEST_D3D12_RECORDING"):
                with self.subTest(mode=mode, key=key), self.assertRaises(ValueError):
                    scene(log, dict(settings, **{key: "1"}))
            for marker in ("D3D12 device:", "adapter=hw)", "debug layer enabled", "before_filters", "denied=0",
                           "Discarded D3D12", "mode=" + mode, "ended=1", "submitted=", "idle=1", "ticket=0",
                           "can_record=0", "cosine_samples=256"):
                with self.subTest(mode=mode, marker=marker), self.assertRaises(ValueError):
                    scene(log.replace(marker, "bad"))
            for extra in ("[PRIMAL:ERROR][Render] another failure", "severity=CORRUPTION", "DXGI_ERROR_DEVICE_HUNG",
                          "out of memory", "[FRAME_TIMING] frame=0", "clean exit at frame 121", "[P1Recording]",
                          *log.splitlines()[-2:]):
                with self.subTest(mode=mode, extra=extra), self.assertRaises(ValueError):
                    scene(log + extra)

    def test_d3d12_recording_trace_rejects_progress_and_foreign_events(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "p1.jsonl"

            def check(rows):
                write_trace(path, rows)
                return win.recording_trace(path)

            clean = recording_rows()
            self.assertEqual(check(clean), check(recording_rows(rebuild=True)))
            self.assertFalse(check(clean)["can_record"])
            for event in ("submitted", "completed", "drained", "initialized", "cycle_drained"):
                with self.subTest(event), self.assertRaises(ValueError):
                    check(clean[:-1] + [dict(clean[-1], event=event)] + clean[-1:])
            for i, key, bad in ((-1, "ticket", 1), (-1, "completed_ticket", True), (-1, "can_record", True),
                                (-1, "can_record", 0), (-1, "frame", 2), (-2, "sc_effective", True),
                                (0, "kind", 3), (0, "ticket", 1), (0, "rhi_backing", 0),
                                (1, "id", clean[0]["id"]), (1, "rhi_backing", clean[0]["rhi_backing"])):
                rows = deepcopy(clean)
                rows[i][key] = bad
                with self.subTest(i=i, key=key), self.assertRaises(ValueError):
                    check(rows)
            for owner, key, bad in (("sc", "live_bytes", 1), ("sc", "live_handles", 5),
                                    ("dxgi", "info_queue_checked", False), ("dxgi", "discarded", 1),
                                    ("dxgi", "local_budget", 4096 * win.MIB)):
                rows = deepcopy(clean)
                rows[-1][owner][key] = bad
                with self.subTest(owner=owner, key=key), self.assertRaises(ValueError):
                    check(rows)
            for bad in ([], clean[1:], clean[:-1], clean + clean[:1], clean[:-2] + clean[-1:]):
                with self.assertRaises(ValueError):
                    check(bad)

    def test_d3d12_recording_collect_preserves_A_and_exit_evidence(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            cache = root / "Sponza_global_sdf.v3.cache"
            cache.write_bytes(b"fixture")
            entries, records = {}, []
            for i, path in enumerate(win.REQUIRED_SHADERS):
                stage = "PS" if ".frag." in path else "CS"
                entries[path[:-4] + ".cso"] = dict(stage=stage, bytes=32, fnv64=i, sha256=str(i))
                records.append(f"[P1DXIL] stage={stage} bytes=32 fnv64={i}")
            win.native.write_json(root / "shader-inputs.json", entries)
            first = dict(adapter_samples=[win.adapter_sample(SAMPLE)],
                         scene=win.scene(d3d_log(), dict(SETTINGS, RHI_TEST_PLATFORM="d3d12", PRIMAL_P1_EXTERNAL_PIPELINE="1"), ADAPTER)[0])
            report = dict(runs={"both": first},
                          assets={"EngineTest/assets/Sponza_global_sdf.v3.cache": win.native.digest(cache)})
            args = SimpleNamespace(out=root, binary=root / "fixture.exe", backend="d3d12", d3d12_matrix=True)

            def spawn(command, *, env, cwd, stdout, stderr):
                mode = env["PRIMAL_P1_TEST_D3D12_RECORDING"]
                text = fault_log(mode).replace("D:/assets", root.as_posix()).replace(
                    "D:/sun.txt", env["PRIMAL_TEST_LIGHT_FILE"]).replace("D:/cache", cache.as_posix())
                stdout.write(("\n".join(records) + "\n" + text).encode())
                write_trace(Path(env["PRIMAL_P1_TRACE"]), recording_rows())
                return SimpleNamespace(poll=lambda: code, returncode=code)

            with patch.object(win.subprocess, "check_output", return_value=SAMPLE), \
                    patch.object(win.subprocess, "Popen", side_effect=spawn):
                code = 7
                for mode in win.RECORDING_FAILURES:
                    run = win.collect(args, root, report, mode)
                    folder = root / mode
                    self.assertEqual(run["status"], "observed")
                    self.assertEqual(run["returncode"], code)
                    self.assertEqual(run["submitted_to_device"], mode == "lost-receipt")
                    self.assertFalse((folder / "render.log").exists())
                    for name in ("fault.log", "p1.jsonl"):
                        self.assertEqual(run[name + "_sha256"], win.native.digest(folder / name))
                    self.assertEqual(run, json.loads((folder / "run.json").read_text()))
                    self.assertEqual(run, report["recording_failures"][mode])
                    self.assertEqual(run["case"], "A")
                    self.assertEqual(run["frames"], 0)
                self.assertEqual(set(report["runs"]), {"both"})
                from Tools.RenderBaseline.check_p1_pc import Audit
                manifest = root / "pc.json"
                win.native.write_json(manifest, {})
                audit = Audit(manifest, "1" * 40)
                control = dict(report["recording_failures"]["discard"]["environment"])
                control.pop("PRIMAL_P1_TEST_D3D12_RECORDING")
                report["runs"]["A"] = dict(first, environment=control)
                audit.replay_recording_failures(report, root, entries, "faults")
                self.assertFalse(audit.gaps)
                control["PRIMAL_P1_NANITE"] = "1"
                with self.assertRaisesRegex(ValueError, "environment"):
                    audit.replay_recording_failures(report, root, entries, "faults")
                control["PRIMAL_P1_NANITE"] = "0"
                (root / "lost-receipt" / "fault.log").write_text("replaced")
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    audit.replay_recording_failures(report, root, entries, "faults")
                for code in (0, 2, 8):
                    args.out = root / str(code)
                    args.out.mkdir()
                    with self.assertRaisesRegex(ValueError, "expected 7"):
                        win.collect(args, root, report, "discard")

    def test_recording_injection_only_follows_complete_d3d12_matrix(self):
        order = ["both", "A", "SC", "Nanite", "stress"]
        for backend, matrix, expected in (("vulkan", False, order), ("d3d12", False, ["both"]),
                                          ("d3d12", True, order + ["discard", "lost-receipt"])):
            with self.subTest(backend=backend, matrix=matrix), tempfile.TemporaryDirectory() as temp:
                binary = Path(temp) / "TestVulkanSponzaRenderGraph.exe"
                binary.write_bytes(b"fixture")
                argv = ["test", "--binary", str(binary), "--out", str(Path(temp) / "results"),
                        "--expected-sha", "a" * 40, "--backend", backend] + (["--d3d12-matrix"] if matrix else [])

                def collect(args, scratch, report, sample):
                    if sample in win.native.CASES:
                        report["runs"][sample] = {}

                with patch.object(win.sys, "argv", argv), patch.object(win, "os", SimpleNamespace(name="nt")), \
                        patch.object(win.native, "source_status", return_value=dict(sha="a" * 40)), \
                        patch.object(win, "staged_inputs", return_value={}), \
                        patch.object(win.native, "compare_to_baseline", return_value={}), \
                        patch.object(win, "collect", side_effect=collect) as calls, redirect_stdout(io.StringIO()):
                    self.assertEqual(win.main(), 0)
                    self.assertEqual([call.args[-1] for call in calls.call_args_list], expected)

    def test_light_diagnostic_off_on_restored(self):
        from Tools.RenderBaseline.test_p1_light_slots import fixture
        from Tools.RenderBaseline.check_p1_pc import Audit

        for api in ("vulkan", "d3d12"):
            with self.subTest(api=api), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                binary = root / "TestVulkanSponzaRenderGraph.exe"
                binary.write_bytes(b"fixture")
                out = root / "results"
                source = dict(sha="a" * 40, tracked_changes=[], untracked_sources=[],
                              worktree_status=[], worktree_dirty=False)
                args = ["test", "--binary", str(binary), "--out", str(out), "--light-slots",
                        "--backend", api, "--expected-sha", source["sha"]]
                entries, records, launched = {}, [], []

                def stage(checkout, scratch, destination, backend):
                    assets = {}
                    for name in ["Sponza_global_sdf.v3.cache"] + [str(i) for i in range(77)]:
                        path = scratch / name
                        path.write_bytes(b"staged")
                        assets["EngineTest/assets/" + name] = win.native.digest(path)
                    (scratch / "sun.txt").write_bytes(win.native.V5_SUN.read_bytes().replace(b"\r\n", b"\n"))
                    manifest = checkout / "asset-manifests/sponza.json"
                    manifest.parent.mkdir()
                    manifest.write_text("{}", encoding="ascii")
                    for i, path in enumerate(win.REQUIRED_SHADERS):
                        if backend == "vulkan":
                            entries[str(i)] = win.native.digest(binary)
                            (checkout / str(i)).write_bytes(b"fixture")
                        else:
                            product = checkout / "EngineTest/shaders/d3d12" / (path[:-4] + ".cso")
                            product.parent.mkdir(parents=True, exist_ok=True)
                            product.write_bytes(str(i).encode())
                            shader = "PS" if ".frag." in path else "CS"
                            entries[path[:-4] + ".cso"] = dict(stage=shader, bytes=32, fnv64=i,
                                                               sha256=win.native.digest(product))
                            records.append(f"[P1DXIL] stage={shader} bytes=32 fnv64={i}")
                    inventory = destination / "shader-inputs.json"
                    win.native.write_json(inventory, entries)
                    return dict(assets=assets, manifest_sha256=win.native.digest(manifest), sun_sha256=win.SUN_SHA,
                                shader_inputs_sha256=win.native.digest(inventory))

                def launch(command, directory, env, samples, **kwargs):
                    label = directory.name
                    launched.append(label)
                    samples.append(win.adapter_sample(SAMPLE))
                    case = "both" if label == "both" else "Nanite"
                    self.assertEqual(env["PRIMAL_P1_SC"], str(int(label == "both")))
                    self.assertEqual(env["PRIMAL_P1_NANITE"], "1")
                    self.assertEqual(env.get("PRIMAL_SPGI_SC_NODIRECT"), None if label == "both" else "1")
                    self.assertEqual(env.get("PRIMAL_P1_SC_LIGHT_SLOTS"), "1" if label == "on" else None)
                    self.assertEqual(env["RHI_TEST_PLATFORM"], api)
                    if api == "d3d12":
                        for mode in ("STABLE_TABLES", "EXACT_GI", "EXACT_NANITE", "TWIN_AUDIT"):
                            self.assertEqual(env["PRIMAL_P1_D3D12_" + mode], "1")
                    text = (LOG if api == "vulkan" else d3d_log()).replace("120", "121")
                    text = text.replace("D:/assets", env["PRIMAL_TEST_ASSET_DIR"]).replace(
                        "D:/sun.txt", env["PRIMAL_TEST_LIGHT_FILE"]).replace("D:/cache", env["PRIMAL_SDF_CACHE_PATH"])
                    if label != "both":
                        text += "\n[SurfaceCache] LightEval dispatch: 3172352 texels, 436 cards, 12392 groups\n"
                    if label == "on":
                        text += "\n".join(fixture()[0])
                    rows = sample_trace(cycles=0, case=case)
                    if api == "d3d12":
                        dxgi = recording_rows()[-1]["dxgi"]
                        for row in rows:
                            if row["event"] != "resource":
                                row["dxgi"] = dxgi
                    write_trace(Path(env["PRIMAL_P1_TRACE"]), rows)
                    (directory / "render.log").write_text("\n".join([*records, text]), encoding="utf-8")
                    (directory / "exit-code.txt").write_text("0", encoding="ascii")

                with patch.object(win.sys, "argv", args), patch.object(win, "os", SimpleNamespace(name="nt")), \
                        patch.object(win.native, "ROOT", root), patch.object(win.native, "source_status", return_value=source), \
                        patch.object(win, "staged_inputs", side_effect=stage), patch.object(win, "launch", side_effect=launch), \
                        redirect_stdout(io.StringIO()):
                    self.assertEqual(win.main(), 0)
                self.assertEqual(launched, ["both", "off", "on", "restored"])
                report = json.loads((out / "report.json").read_text())
                self.assertTrue(report["diagnostic_only"])
                self.assertFalse(report["p1_signed_off"])
                self.assertNotIn("candidate_minus_A_observed_max", report)
                self.assertEqual(report["runs"]["on"]["light_slots"]["gpu_consumption"], "unmeasured")
                self.assertEqual(report["runs"]["on"]["light_slots"]["host_submissions"], 121)
                self.assertNotIn("light_slots", report["runs"]["restored"])
                if api == "d3d12":
                    self.assertIn("t17", report["light_binding_scope"])
                    self.assertIn("t6", report["light_binding_scope"])
                manifest = root / "matrix.json"
                win.native.write_json(manifest, {"win-scene": str(out)})
                with self.assertRaisesRegex(ValueError, "Windows scene inputs"):
                    Audit(manifest, source["sha"]).group("win-scene", api, "windows")

    def test_light_diagnostic_rejects_staged_input_changes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "asset-manifests"
            folder.mkdir()
            source = dict(sha="a" * 40, tracked_changes=[], untracked_sources=[])
            args = SimpleNamespace(out=root, backend="vulkan", binary=root / "binary")
            for path in [args.binary, folder / "sponza.json", root / "shader.spv", root / "sun.txt"]:
                path.write_bytes(b"fixture")
            fingerprint = win.native.digest(args.binary)
            assets = {}
            for i in range(78):
                (root / str(i)).write_bytes(b"fixture")
                assets["EngineTest/assets/" + str(i)] = fingerprint
            inventory = root / "shader-inputs.json"
            win.native.write_json(inventory, {"shader.spv": fingerprint})
            report = dict(source, binary_sha256=fingerprint, manifest_sha256=fingerprint,
                          assets=assets, shader_inputs_sha256=win.native.digest(inventory))
            with patch.object(win.native, "source_status", return_value=source), \
                    patch.object(win.native, "ROOT", root), patch.object(win, "SUN_SHA", fingerprint):
                win.check_light_inputs(args, root, report)
                for file in (args.binary, folder / "sponza.json", root / "77", root / "sun.txt",
                             inventory, root / "shader.spv"):
                    before = file.read_bytes()
                    file.write_bytes(b"changed")
                    with self.subTest(file=file), self.assertRaisesRegex(ValueError, "changed"):
                        win.check_light_inputs(args, root, report)
                    file.write_bytes(before)
                source["sha"] = "b" * 40
                with self.assertRaisesRegex(ValueError, "changed"):
                    win.check_light_inputs(args, root, report)

    def test_light_diagnostic_rejects_controls_and_mode_mixing(self):
        from contextlib import redirect_stderr
        from Tools.RenderBaseline.test_p1_light_slots import fixture

        args = SimpleNamespace(d3d12_matrix=False, light_slots=True, backend="vulkan")
        for runs in ({}, {"both": dict(status="failed")}, {"both": dict(status="observed")}):
            with self.assertRaisesRegex(ValueError, "preflight"):
                win.collect(args, None, {"runs": runs}, "on")
        argv = ["test", "--binary", "stub", "--out", "unused", "--expected-sha", "a" * 40,
                "--backend", "d3d12", "--d3d12-matrix", "--light-slots"]
        with patch.object(win.sys, "argv", argv), redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            win.main()
        log = "[SurfaceCache] LightEval dispatch: 3172352 texels, 436 cards, 12392 groups\n"
        baseline = dict(environment={"PRIMAL_P1_TRACE": "off", "RHI_TEST_PLATFORM": "vulkan"})
        win.check_light_sample("off", baseline, log, Path("off"), {})
        report = {"runs": {"off": baseline}}
        control = dict(environment=dict(baseline["environment"], PRIMAL_P1_TRACE="restored"))
        for bad in ("", log + log, log.replace("436", "437"), log.replace("12392", "1"),
                    log + fixture()[0][0]):
            with self.assertRaises(ValueError):
                win.check_light_sample("restored", control, bad, Path("restored"), report)
        control["environment"]["PRIMAL_P1_SC_LIGHT_SLOTS"] = "1"
        with self.assertRaisesRegex(ValueError, "settings"):
            win.check_light_sample("restored", control, log, Path("restored"), report)

    def test_d3d12_matrix_requires_reserve_and_two_generations(self):
        limit = win.RESERVE_MIB * win.MIB + win.stress.POOL_BYTES + 2 * win.stress.SC_BYTES
        with self.assertRaisesRegex(ValueError, "margin"):
            win.check_matrix_budget({"dxgi": {"observed_min_driver_headroom_bytes": limit - 1}}, "d3d12")
        win.check_matrix_budget({"dxgi": {"observed_min_driver_headroom_bytes": limit}}, "d3d12")
        win.check_matrix_budget({"vma": {"observed_min_driver_headroom_bytes": limit - win.stress.SC_BYTES}}, "vulkan")


if __name__ == "__main__":
    unittest.main()
