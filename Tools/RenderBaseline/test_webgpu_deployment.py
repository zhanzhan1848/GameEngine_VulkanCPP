"""CPU-only P1 deployment integrity and engine GPU adapter checks."""

from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from Tools.RenderBaseline.test_render_baseline import _make_browser_summary
from Tools.RenderBaseline.webgpu_receipt import build_webgpu_browser_receipt, main, verify_wasm_bundle


class P1BrowserDeploymentTests(unittest.TestCase):
    SHA = "4a" * 20

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        files = {}
        combined = hashlib.sha256()
        for name in ("wasm.html", "TestDawnWASM.js", "TestDawnWASM.wasm"):
            data = name.encode()
            (self.root / name).write_bytes(data)
            combined.update(data)
            files[name] = dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest())
        self.manifest = dict(sha=self.SHA, files=files, artifact_fingerprint="sha256:" + combined.hexdigest()[:16])
        self.summary = _make_browser_summary(adapter_kind="hardware", adapter_name="Apple M4 Pro",
                                             qualification_status="hardware")
        for run in self.summary["runs"].values():
            run["modeAdapter"] = dict(adapterName=self.summary["adapterName"], adapterKind="hardware",
                                      isFallbackAdapter=False, info=deepcopy(self.summary["browserAdapter"]["info"]))
            run["engineAdapter"] = dict(deepcopy(run["modeAdapter"]), source="GPUAdapter.requestDevice")

    def test_before_and_after_execution(self):
        manifest = self.root / "wasm-bundle-manifest.json"
        summary = self.root / "summary.json"
        out = self.root / "receipt.json"
        manifest.write_text(json.dumps(self.manifest))
        summary.write_text(json.dumps(self.summary))
        base = ["--wasm-manifest", str(manifest), "--sha", self.SHA]
        emit = [*base, "--run-id", "123", "--summary", str(summary), "--p1", "--out", str(out)]
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            self.assertEqual(main([*base, "--verify-bundle-only"]), 0)
            self.assertEqual(main(emit), 0)
            identity = json.loads(out.read_bytes())["identity"]
            self.assertEqual(identity["verified_wasm_files"], self.manifest["files"])
            self.assertEqual(len(identity["verified_mode_configs"]), 6)
            for config in identity["verified_mode_configs"]:
                self.assertEqual(config["engine_adapter"]["source"], "GPUAdapter.requestDevice")
            for name in self.manifest["files"]:
                path = self.root / name
                data = path.read_bytes()
                path.write_bytes(b"x" * len(data))
                self.assertNotEqual(main([*base, "--verify-bundle-only"]), 0)
                self.assertNotEqual(main(emit), 0)
                self.assertEqual(json.loads(out.read_bytes())["status"], "failed")
                path.write_bytes(data)

    def test_reject_manifest_substitution(self):
        for change in (
            lambda m: m.update(sha="b" * 40),
            lambda m: m.update(artifact_fingerprint="sha256:0000000000000000"),
            lambda m: m["files"].pop("TestDawnWASM.js"),
            lambda m: m["files"]["wasm.html"].update(bytes=0),
            lambda m: m["files"]["TestDawnWASM.wasm"].update(sha256="b" * 64),
        ):
            manifest = deepcopy(self.manifest)
            change(manifest)
            with self.assertRaises(ValueError):
                verify_wasm_bundle(self.root, manifest, self.SHA)

    def test_preflight_alone_cannot_certify_a_rendering_device(self):
        for change in (
            lambda r: r.pop("engineAdapter"),
            lambda r: r["engineAdapter"].update(source="preflight"),
            lambda r: r["engineAdapter"].update(isFallbackAdapter=None),
            lambda r: r["engineAdapter"].update(isFallbackAdapter=True),
            lambda r: r["engineAdapter"].update(adapterKind="software"),
            lambda r: r["engineAdapter"]["info"].update(device="other"),
            lambda r: r["modeAdapter"]["info"].update(vendor="other"),
        ):
            summary = deepcopy(self.summary)
            change(summary["runs"]["mode12_constrained"])
            result = build_webgpu_browser_receipt(
                summary=summary, wasm_manifest=self.manifest, sha=self.SHA,
                run_id="123", p1_deploy_dir=self.root)
            self.assertEqual(result["status"], "failed", change)


if __name__ == "__main__":
    unittest.main()
