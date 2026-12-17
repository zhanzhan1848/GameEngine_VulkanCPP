#!/usr/bin/env python3
"""SB4 P05 lite: SoftBody CPU evidence rollup gate.

Fails if required SoftBody CPU harnesses/acceptance/workflow markers are missing,
or if a forbidden software-device stub appears in the rollup. Graphics/window/editor
matrices remain deferred to SB2-G.
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent.parent


def load_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def collect_errors(*, inject_missing: str | None = None, inject_device: str | None = None) -> list[str]:
    errors: list[str] = []
    rollup = load_json(ROOT / "sb4_evidence_rollup.json")
    matrix = load_json(ROOT / "baseline_cpu_matrix.json")
    acceptance = load_json(ROOT / "acceptance.json")
    workflow = (REPO / ".github/workflows/soft-body.yml").read_text(encoding="utf-8")
    status = (ROOT / "STATUS.md").read_text(encoding="utf-8")

    sb4_ctests = set(matrix.get("planned_later_ctests", {}).get("SB4", []))
    for name in rollup["required_ctests"]:
        if name not in sb4_ctests:
            errors.append(f"missing_ctest:{name}")
        if name not in workflow:
            errors.append(f"missing_workflow_marker:{name}")

    for name in rollup["required_physics_regression_ctests"]:
        if name not in set(matrix.get("existing_physics_ctests", [])):
            errors.append(f"missing_physics_regression:{name}")
        if name not in workflow:
            errors.append(f"missing_physics_workflow:{name}")

    cases = {c["id"]: c for c in acceptance.get("cases", []) if isinstance(c, dict) and "id" in c}
    for aid in rollup["required_acceptance_ids"]:
        case = cases.get(aid)
        if case is None:
            errors.append(f"missing_acceptance:{aid}")
            continue
        status_val = case.get("status", "NOT_RUN")
        if aid == "P05":
            if status_val not in ("IN_PROGRESS", "PASS", "LITE"):
                errors.append(f"p05_status_not_started:{status_val}")
        elif status_val == "NOT_RUN":
            errors.append(f"acceptance_not_run:{aid}")

    if "SoftBody Soft body PASS" not in status and "Soft body PASS" not in status:
        errors.append("missing_status_soft_body_pass")

    devices = list(rollup.get("devices", []))
    if inject_device:
        devices.append(inject_device)
    for label in rollup.get("forbidden_device_labels", []):
        if label in devices:
            errors.append(f"forbidden_device:{label}")

    required = list(rollup["required_ctests"])
    if inject_missing:
        required.append(inject_missing)
        if inject_missing not in sb4_ctests:
            errors.append(f"missing_ctest:{inject_missing}")

    # SoftBody CPU checklist present
    if not (ROOT / "sb4_cpu_baseline.md").is_file():
        errors.append("missing_sb4_checklist")

    return errors


class TestSb4EvidenceRollup(unittest.TestCase):
    def test_required_softbody_cpu_evidence_present(self) -> None:
        errors = collect_errors()
        self.assertEqual(errors, [], msg="; ".join(errors))

    def test_missing_result_is_intercepted(self) -> None:
        errors = collect_errors(inject_missing="UnitSoftBodyCpuP99Missing")
        self.assertTrue(any(e.startswith("missing_ctest:") for e in errors))

    def test_software_device_stub_is_intercepted(self) -> None:
        errors = collect_errors(inject_device="software_device_stub")
        self.assertIn("forbidden_device:software_device_stub", errors)


if __name__ == "__main__":
    # CLI: default run unit tests; --check prints errors and exits 1 on gap.
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        errs = collect_errors()
        if errs:
            print("SB4 evidence gaps:")
            for e in errs:
                print(f"  - {e}")
            sys.exit(1)
        print("SB4 SoftBody CPU evidence rollup OK")
        sys.exit(0)
    unittest.main(verbosity=2)
