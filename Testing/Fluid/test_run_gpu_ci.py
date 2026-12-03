import csv
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import run_gpu_ci as ci


def fixture_output(device="Physical GPU", backend="Dawn", adapter="hardware"):
    marker = "Dawn/WebGPU" if backend == "Dawn" else backend
    lines = [f"[FluidTest] {marker}", f"[FluidEffects] adapter={adapter}"]
    metrics = " ".join(key + "=1" for key in ci.METRICS)
    for case in ci.CASES:
        count, cells = (0, 10) if case.startswith("explosion") else (10, 0)
        lines.append(f'[FluidEffects] case={case} device="{device}" frames=65 count={count} cells={cells} {metrics}')
    return lines


class FluidCiTests(unittest.TestCase):
    def test_requires_selected_hardware_backend_and_all_eight_scenes(self):
        lines = fixture_output()
        rows, adapters, errors = ci.read_measurements(lines, "Dawn", 65)
        self.assertEqual((len(rows), adapters, errors), (8, ["hardware"], []))
        for bad_lines in (
            lines[:-1], lines + [lines[-1]], lines[1:],
            [lines[0], "[FluidEffects] adapter=software", *lines[2:]],
            [lines[0], "[FluidEffects] adapter=unknown", *lines[2:]],
            [*lines[:-1], lines[-1].replace("frames=65", "frames=5")],
            [*lines[:-1], lines[-1].replace("maxM=1", "maxM=nan")],
            [*lines[:-1], lines[-1].replace("count=10", "count=0")],
            [*lines[:-1], lines[-1].replace("gpuP95ms=1", "gpuP95ms=0")],
        ):
            with self.subTest(lines=bad_lines):
                self.assertTrue(ci.read_measurements(bad_lines, "Dawn", 65)[2])
        self.assertTrue(ci.read_measurements(lines, "Metal", 65)[2])

    def test_hosted_metal_and_software_vulkan_are_separate_from_hardware(self):
        for backend, adapter, policy, accepted in (
            ("Metal", "virtual", "hardware", False),
            ("Metal", "virtual", "metal-hosted", True),
            ("Metal", "hardware", "metal-hosted", True),
            ("Metal", "software", "metal-hosted", False),
            ("Metal", "unknown", "metal-hosted", False),
            ("Vulkan", "virtual", "metal-hosted", False),
            ("Vulkan", "software", "software", True),
            ("Vulkan", "hardware", "software", False),
            ("Vulkan", "virtual", "software", False),
            ("Vulkan", "unknown", "software", False),
            ("Dawn", "software", "software", False),
        ):
            with self.subTest(backend=backend, adapter=adapter, policy=policy):
                lines = fixture_output(backend=backend, adapter=adapter)
                self.assertEqual(not ci.read_measurements(lines, backend, 65, policy)[2], accepted)

    def test_launch_environment_raw_csv_summary_and_native_failure(self):
        device = 'GPU, "Alpha" | <test>'
        data = "\n".join(fixture_output(device, "Metal", "virtual")).encode("utf-8")
        return_code = 0

        def native(command, *, cwd, env, stdout, stderr, timeout):
            self.assertEqual(cwd, ci.ROOT)
            self.assertEqual((env["PRIMAL_FLUID_TEST_RHI"], env["PRIMAL_FLUID_TEST_FRAMES"]), ("Metal", "65"))
            self.assertNotIn("PRIMAL_FLUID_TEST_CASE", env)
            self.assertNotIn("PRIMAL_SHADER_ROOT", env)
            stdout.write(data)
            return subprocess.CompletedProcess(command, return_code)

        with tempfile.TemporaryDirectory() as temp:
            output = Path(temp) / "metal"
            summary = Path(temp) / "github-summary.md"
            with patch.dict(os.environ, {"PRIMAL_FLUID_TEST_CASE": "fountain",
                                         "PRIMAL_SHADER_ROOT": "/previous/checkout", "GITHUB_STEP_SUMMARY": str(summary)}), \
                 patch.object(ci.platform, "platform", return_value="Test OS"), \
                 patch.object(subprocess, "check_output", return_value="123456\n"), patch.object(subprocess, "run", native):
                self.assertEqual(ci.run(Path(sys.executable), "Metal", 65, output, 30, "metal-hosted"), 0)
                self.assertEqual((output / "run.log").read_bytes(), data)
                with (output / "measurements.csv").open(encoding="utf-8", newline="") as f:
                    rows = list(csv.DictReader(f))
                self.assertEqual((len(rows), rows[0]["device"], rows[0]["status"]), (8, device, "PASS"))
                self.assertEqual((rows[0]["adapter_policy"], rows[0]["adapter"]), ("metal-hosted", "virtual"))
                self.assertIn("observed adapter <code>virtual</code>", summary.read_text(encoding="utf-8"))
                self.assertIn("&#124; &lt;test&gt;", summary.read_text(encoding="utf-8"))
                return_code = 9
                self.assertEqual(ci.run(Path(sys.executable), "Metal", 65, output, 30, "metal-hosted"), 1)
                metadata = json.loads((output / "metadata.json").read_text(encoding="utf-8"))
                self.assertEqual((metadata["status"], metadata["returncode"]), ("FAIL", 9))
                self.assertEqual((metadata["adapter_policy"], metadata["adapter"]), ("metal-hosted", "virtual"))
                self.assertEqual(ci.run(Path(temp) / "missing", "Metal", 65, output, 30, "metal-hosted"), 1)
                self.assertNotIn(device, (output / "run.log").read_text(encoding="utf-8"))
                with (output / "measurements.csv").open(encoding="utf-8") as f:
                    self.assertEqual(list(csv.DictReader(f)), [])


if __name__ == "__main__":
    unittest.main()
