#!/usr/bin/env python3
"""Run P1 CPU models and parser regressions. Real-scene A/A and A/B require a GPU host."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]
_UNIT_ROOT = Path("EngineTest/UnitTests/RHI/Core")
_CASES = {
    "A_legacy_both_off": (
        "TestBaselineLegacyPolicyLedgerObservability",
        "TestNoConsumerStillAllocatesUnderLegacyPolicy",
        "TestSameLogicalResourceRebuildDistinguishesGenerations",
    ),
    "B1_sc_only": ("TestSCOnlyOnDemandFaultInjectionAndInFlightSwitch",),
    "B2_nanite_only": ("TestNaniteOnlyOnDemandPayloadAndSceneSwitch", "TestNaniteTwoConsecutiveOldPoolsWaiting"),
    "B3_combined_and_fallback": ("TestCombined20RoundTripsAndIndependentFallback",),
}


def run_cmd(cmd: list[str]) -> dict:
    try:
        result = subprocess.run(cmd, cwd=_REPO_ROOT, capture_output=True, text=True)
        return {"cmd": shlex.join(cmd), "returncode": result.returncode,
                "stdout": result.stdout.strip(), "stderr": result.stderr.strip()}
    except OSError as exc:
        return {"cmd": shlex.join(cmd), "returncode": 127, "stdout": "", "stderr": str(exc)}


def run_model(out_dir: Path, name: str, repeats: int) -> dict:
    binary = out_dir / f"Unit{name}"
    source = _UNIT_ROOT / f"Test{name}.cpp"
    compile_result = run_cmd([
        "clang++", "-std=c++20", "-DNDEBUG", "-I.", "-IEngine", "-IEngine/Common",
        str(source), "-o", str(binary),
    ])
    model = {"compile": compile_result, "runs": []}
    if compile_result["returncode"] == 0:
        model["binary_sha256"] = hashlib.sha256(binary.read_bytes()).hexdigest()
        model["runs"] = [run_cmd([str(binary)]) for _ in range(repeats)]
    return model


def model_coverage(runs: list[dict]) -> dict:
    """Require all model subtests in each process. Never infer a GPU draw or saved bytes."""
    coverage = {}
    for name, cases in _CASES.items():
        ok = len(runs) == 2 and all(
            run["returncode"] == 0
            and all(f"[PASS] {case}" in run["stdout"].splitlines() for case in cases)
            for run in runs
        )
        coverage[name] = {"tests": list(cases), "status": "covered_model" if ok else "failed"}
    return coverage


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Use a separate directory for each run")
    args = parser.parse_args(argv)
    out_dir = (args.out or Path(tempfile.mkdtemp(prefix="p1-local-"))).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    sha = run_cmd(["git", "rev-parse", "HEAD"])["stdout"]
    lifecycle = run_model(out_dir, "P1OnDemandLifecycle", 2)
    ledger = run_model(out_dir, "RHIResourceLedger", 1)
    py_tests = run_cmd([sys.executable, "-m", "unittest", "Tools/RenderBaseline/test_render_baseline.py",
                        "Testing/DynamicGI/test_bench_bounce.py", "Tools/RenderBaseline/test_p1_stress.py",
                        "Tools/RenderBaseline/test_p1_player.py", "Tools/RenderBaseline/test_dawn_native_receipt.py",
                        "Tools/RenderBaseline/test_webgpu_deployment.py",
                        "Testing/DynamicGI/sponza_reference_receivers/test_p1_receivers.py", "-v"])
    node_tests = run_cmd(["node", "--test", "Testing/DynamicGI/test_verify_webgpu_browser.mjs"])
    coverage = model_coverage(lifecycle["runs"])
    passed = (
        bool(sha)
        and all(case["status"] == "covered_model" for case in coverage.values())
        and len(ledger["runs"]) == 1
        and ledger["runs"][0]["returncode"] == 0
        and "[UnitRHIResourceLedger] ALL PASSED" in ledger["runs"][0]["stdout"]
        and py_tests["returncode"] == node_tests["returncode"] == 0
    )
    raw_log = out_dir / "unit_p1_lifecycle.log"
    raw_log.write_text("\n\n".join(
        f"{r['cmd']} rc={r['returncode']}\n{r['stdout']}\n{r['stderr']}"
        for model in (lifecycle, ledger) for r in [model["compile"], *model["runs"]]
    ), encoding="utf-8")
    metadata = {
        "phase": "P1", "sha": sha, "scope": "cpu_models_and_parser_regressions",
        "host": {"os": platform.system().lower(), "arch": platform.machine(), "release": platform.release()},
        "rerun_command": shlex.join([sys.executable, "Tools/RenderBaseline/run_p1_local.py", "--out", str(out_dir)]),
        "p1_signed_off": False, "aa_status": "pending_device_aa",
    }
    coverage_path = out_dir / "p1_legacy_baseline_coverage.json"
    rows = [
        {"row": name, **case, "raw_log": str(raw_log)} for name, case in coverage.items()
    ] + [
        {"row": name, "status": "pending_real_scene", "raw_log": None}
        for name in ("nanite_empty_working_set_legacy", "nanite_real_request_legacy",
                     "dual_room_legacy_aa", "sponza_legacy_aa")
    ]
    coverage_path.write_text(json.dumps({**metadata, "rows": rows}, indent=2) + "\n", encoding="utf-8")
    sample = {
        **metadata, "configurations": coverage, "lifecycle_model": lifecycle, "ledger_unit": ledger,
        "python_ci_gate_tests": py_tests, "node_webgpu_config_tests": node_tests,
        "all_passed": passed, "coverage_table": str(coverage_path),
    }
    sample_path = out_dir / "p1_local_samples.json"
    sample_path.write_text(json.dumps(sample, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {sample_path} (models and parser regressions passed={passed})")
    print(f"Wrote {coverage_path}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
