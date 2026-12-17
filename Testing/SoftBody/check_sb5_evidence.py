#!/usr/bin/env python3
"""SB5 evidence rollup: V01/V02 SoftBody CPU volume gates present; V03 deferred to SB2-G."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
REPO = ROOT.parent.parent


def collect_errors() -> list[str]:
    errors: list[str] = []
    rollup = json.loads((ROOT / "sb5_evidence_rollup.json").read_text(encoding="utf-8"))
    acceptance = json.loads((ROOT / "acceptance.json").read_text(encoding="utf-8"))
    workflow = (REPO / ".github/workflows/soft-body.yml").read_text(encoding="utf-8")
    status = (ROOT / "STATUS.md").read_text(encoding="utf-8")
    cmake = (REPO / "EngineTest/PhysicsTests/CMakeLists.txt").read_text(encoding="utf-8")

    for name in rollup["required_ctests"]:
        if name not in workflow:
            errors.append(f"missing_workflow_marker:{name}")
        target = name.replace("Unit", "Test", 1)
        if target not in cmake:
            errors.append(f"missing_cmake_target:{target}")

    cases = {c["id"]: c for c in acceptance.get("cases", []) if isinstance(c, dict) and "id" in c}
    for aid in rollup["required_acceptance_ids"]:
        case = cases.get(aid)
        if case is None:
            errors.append(f"missing_acceptance:{aid}")
            continue
        status_val = case.get("status", "NOT_RUN")
        if status_val not in ("IN_PROGRESS", "PASS", "LITE"):
            errors.append(f"acceptance_not_started:{aid}:{status_val}")

    for aid in rollup.get("deferred_to_sb2g", []):
        case = cases.get(aid)
        if case is None:
            errors.append(f"missing_deferred_acceptance:{aid}")

    if "Soft body PASS" not in status and "SoftBody Soft body PASS" not in status:
        errors.append("missing_status_soft_body_pass")

    if not (ROOT / "sb5_volume_checklist.md").is_file():
        errors.append("missing_sb5_checklist")

    for label in rollup.get("forbidden_device_labels", []):
        if label in rollup.get("devices", []):
            errors.append(f"forbidden_device:{label}")

    return errors


class TestSb5EvidenceRollup(unittest.TestCase):
    def test_rollup_clean(self) -> None:
        errs = collect_errors()
        self.assertEqual(errs, [], msg="; ".join(errs))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        errs = collect_errors()
        if errs:
            print("SB5 evidence rollup FAILED:")
            for e in errs:
                print(f"  {e}")
            sys.exit(1)
        print("SB5 evidence rollup OK")
        sys.exit(0)
    unittest.main()
