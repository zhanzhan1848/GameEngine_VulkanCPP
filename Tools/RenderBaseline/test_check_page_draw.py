from contextlib import redirect_stderr, redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from Tools.RenderBaseline.test_p1_info_queue import queue_log
from unittest.mock import patch

from Tools.RenderBaseline import check_page_draw as pages
from Tools.RenderBaseline.check_page_draw import verify


def fixture(backend="d3d12"):
    lines = [f"[P1PageDevice] backend={backend} hardware=1 adapter=GPU",
             "[TestGPUCulling] visibility_buffer_ non-zero u32s: 392/4096"]
    if backend == "vulkan":
        lines[:1] = ["[VulkanDevice] Picked physical device: GPU",
                     "[VulkanDevice] Initialized with validation layers enabled."]
    if backend == "d3d12":
        lines += ["[D3D12:init] stage 1.2 debug layer enabled", "[D3D12:init] FL=c100 adapter=hw)", queue_log()]
    for variant in range(3):
        span = variant == 2
        prefix = "[P1NaniteSpan] pages=3 page_size=64" if span else "[P1Nanite]"
        for i in range(5):
            gen = 1 + (i == 4)
            lines.append(f"{prefix} lazy={int(variant > 0)} empty_bytes={0 if variant else 268435456} step={i} "
                         f"generation={gen} page={4 if span else 1} offset={256 if span else 262144} bytes=192 "
                         f"source_digest=45 readback_digest={87 if i == 2 else 45} upload={5 if i == 4 else 1} "
                         f"draw={i+1} visible={0 if i == 2 else 392} albedo_equal={int(i != 2)} "
                         f"allocations={gen * (3 if span else 1)}")
    lines.append("[P1PageDetach] generation=2 upload=5 draw=6 release=6 completed=6 pool_bytes=512 "
                 "retained_bytes=512 remaining=0 readback_digest=45 visible=392 albedo_equal=1")
    lines.append("[P1PageDrain] variants=3 draws=15 live=0 retiring=0 detach_draws=1")
    name = {"d3d12": "TestD3D12NanitePageDraw", "metal": "TestMetalNanitePageDraw",
            "vulkan": "TestVulkanNaniteSmoke"}[backend]
    return "\n".join(lines + [f"1/1 Test #120: {name} ........  Passed  0.6 sec"])


class NativePages(unittest.TestCase):
    def test_all_backends(self):
        for api in ("metal", "d3d12", "vulkan"):
            verify(fixture(api), 0, api, "GPU")

    def test_vulkan_requires_validation_device_and_detached_draw(self):
        log = fixture("vulkan")
        for bad in (log.replace("validation layers enabled", "validation disabled"),
                    log.replace("Picked physical device: GPU", "Picked physical device: other"),
                    log + "\n[Vulkan validation] ERROR", log.replace("release=6", "release=5"),
                    log.replace("TestVulkanNaniteSmoke", "TestMetalNanitePageDraw"),
                    log.replace("1/1 Test", "2/3 Test")):
            with self.assertRaises(ValueError):
                verify(bad, 0, "vulkan", "GPU")
        with self.assertRaises(ValueError):
            verify(log.replace("device: GPU", "device: llvmpipe"), 0, "vulkan", "llvmpipe")

    def test_rejects_missing_work_or_diagnostics(self):
        for old, new in (("denied=0", "denied=8"), ("Passed", "Skipped"), ("hardware=1", "hardware=0"),
                         ("adapter=GPU", "adapter=WARP"), ("live=0", "live=1"), ("[P1NaniteSpan]", ""),
                         ("page_size=64", "page_size=128"), ("offset=256 ", "offset=0 "),
                         ("allocations=6", "allocations=4"), ("visible=0", "visible=392"),
                         ("albedo_equal=0", "albedo_equal=1"), ("upload=5", "upload=4"),
                         ("draw=5", "draw=4"), ("readback_digest=45", "readback_digest=87")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                verify(fixture().replace(old, new), 0, "d3d12", "GPU")

    def test_detach_tracks_real_last_use_and_payload(self):
        text = fixture()
        marker = "[P1PageDetach]"
        head, _, tail = text.partition(marker)
        for old, new in (("draw=6", "draw=5"), ("release=6", "release=5"), ("completed=6", "completed=7"),
                         ("pool_bytes=512", "pool_bytes=256"), ("retained_bytes=512", "retained_bytes=0"),
                         ("generation=2", "generation=1"), ("remaining=0", "remaining=1"),
                         ("readback_digest=45", "readback_digest=87"), ("visible=392", "visible=0"),
                         ("upload=5", "upload=6"), ("albedo_equal=1", "albedo_equal=0"),
                         ("detach_draws=1", "detach_draws=0"), ("detach_draws=1", "detach_draws=10"),
                         ("release=6", "release=6 release=6")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                verify(head + marker + tail.replace(old, new), 0, "d3d12", "GPU")
        for bad in (head + tail, head + marker * 2 + tail, text.replace(marker, "").replace(
                "[P1PageDrain]", "[P1PageDrain]" + marker)):
            with self.assertRaises(ValueError):
                verify(bad, 0, "d3d12", "GPU")

    def test_rejects_failed_process_and_gpu_errors(self):
        with self.assertRaises(ValueError):
            verify(fixture(), 1, "d3d12", "GPU")
        for line in ("[MetalEncoderError]", "GPU page fault", "failed assertion", "write skipped"):
            with self.subTest(line=line), self.assertRaises(ValueError):
                verify(fixture("metal") + "\n" + line, 0, "metal", "GPU")


class PageReport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.binary = self.root / "page test"
        self.binary.write_bytes(b"test bytes")
        self.log = self.root / "ctest.log"
        self.log.write_bytes((f"120: Test command: {self.binary}\r\n" + fixture("vulkan")).encode())
        self.base = [str(self.log), "--backend", "vulkan", "--adapter", "GPU", "--exit-code", "0"]
        self.source = dict(sha="a" * 40, tracked_changes=[], untracked_sources=[],
                           worktree_dirty=True, worktree_status=["?? ci-out/"])
        self.options = ["--binary", str(self.binary), "--expected-sha", self.source["sha"]]

    def report(self, folder, **changes):
        out = self.root / folder
        with patch.object(pages.native, "source_status", return_value={**self.source, **changes}), \
                redirect_stdout(io.StringIO()) as stdout:
            code = pages.main(self.base + self.options + ["--out", str(out)])
        report = json.loads((out / "report.json").read_text(encoding="utf-8"))
        self.assertEqual(json.loads(stdout.getvalue()), report)
        self.assertEqual(code, int(report["status"] != "observed"))
        return report

    def test_cli_legacy_and_partial_options(self):
        with patch.object(pages.native, "source_status") as status, redirect_stdout(io.StringIO()):
            self.assertEqual(pages.main(self.base), 0)
            status.assert_not_called()
        flags = self.options + ["--out", str(self.root)]
        for i in range(0, len(flags), 2):
            for partial in (flags[i:i + 2], flags[:i] + flags[i + 2:]):
                with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as exit_code:
                    pages.main(self.base + partial)
                self.assertEqual(exit_code.exception.code, 2)

    def test_observed_report_binds_log_binary_and_head(self):
        report = self.report("ok")
        self.assertEqual(report, dict(self.source, status="observed", adapter="GPU", backend="vulkan",
                                     exit_code=0, verified_page_draws=15, verified_detached_draws=1,
                                     log_sha256=hashlib.sha256(self.log.read_bytes()).hexdigest(),
                                     binary_sha256=hashlib.sha256(self.binary.read_bytes()).hexdigest()))

    def test_rejects_wrong_revision_and_changed_inputs(self):
        for key, value in (("sha", "b" * 40), ("tracked_changes", ["Engine/file.cpp"]),
                           ("untracked_sources", ["EngineTest/input.h"])):
            with self.subTest(key=key):
                self.assertEqual(self.report(key, **{key: value})["status"], "failed")
        self.options[-1] = "a" * 7
        self.assertEqual(self.report("short", sha="a" * 7)["status"], "failed")

    def test_rejects_mismatched_command_and_failed_test(self):
        self.base[-1] = "1"
        self.assertEqual(self.report("exit")["status"], "failed")
        self.base[-1] = "0"
        other = self.root / "another"
        other.write_bytes(self.binary.read_bytes())
        self.options[1] = str(other)
        self.assertEqual(self.report("binary")["status"], "failed")
        self.log.write_bytes(fixture("vulkan").encode())
        self.assertEqual(self.report("missing-command")["status"], "failed")
