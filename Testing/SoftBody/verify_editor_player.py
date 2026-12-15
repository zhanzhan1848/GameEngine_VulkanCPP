#!/usr/bin/env python3
"""SB3 A02–A04 lite — SoftBody editor CLI + optional Player package check.

SoftBody SB workflow re-enable tip: keep path filters hitting SoftBody SB0/SB1.

Uses live editor socket via `scripts/primal.sh` (stdout JSON). When the editor
or EngineDLL Soft exports are unavailable, exits 2 with status NOT_RUN /
missing evidence — never synthesizes a PASS from mocks.

Usage:
  ./scripts/primal.sh editor.ping   # editor must be up for full A02
  python3 Testing/SoftBody/verify_editor_player.py
  python3 Testing/SoftBody/verify_editor_player.py --require-editor
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PRIMAL = ROOT / "scripts" / "primal.sh"

# softbody <nx ny width height density rest_plane fix_flags
#          damping friction vradius gfactor iters wx wy wz>  — 15 floats
SOFTBODY_LINE = "softbody 8 8 1.0 1.0 0.3 0 1 0.1 0.2 0.005 1.0 5 0 0 0"
SOFT_FALLBACK_LINE = "soft_fallback 0"


def find_player() -> Path | None:
    candidates = [
        ROOT / "Darwin" / "Debug" / "PrimalPlayer",
        ROOT / "Darwin" / "DebugEditor" / "PrimalPlayer",
        ROOT / "Darwin" / "SB1-Metal" / "artifacts" / "Debug" / "PrimalPlayer",
        ROOT / "Darwin" / "SB0-Metal" / "artifacts" / "Debug" / "PrimalPlayer",
        ROOT / "WASM" / "PrimalPlayer",
    ]
    env = os.environ.get("PRIMAL_PLAYER")
    if env:
        candidates.insert(0, Path(env))
    for p in candidates:
        if p.is_file():
            return p
    # Last resort: any Darwin/*/PrimalPlayer or artifacts/Debug/PrimalPlayer
    for p in ROOT.glob("Darwin/**/PrimalPlayer"):
        if p.is_file():
            return p
    return None


def write_soft_package(root: Path) -> Path:
    scene = root / "cloth.primalrun"
    scene.write_text(
        "# primal-runtime-scene v2\n"
        'scene "SoftCloth"\n'
        "entity\n"
        'name "Cloth"\n'
        "pos 0 1 0\n"
        f"{SOFTBODY_LINE}\n"
        f"{SOFT_FALLBACK_LINE}\n"
        "end\n",
        encoding="utf-8",
    )
    world = root / "project.primalworld"
    world.write_text(
        "# primal-runtime-world v1\n"
        "project softbody-verify\n"
        "entry SoftCloth\n"
        f'scene SoftCloth "{scene.name}"\n',
        encoding="utf-8",
    )
    # Validate softbody line contract offline (15 numeric fields after key).
    parts = SOFTBODY_LINE.split()
    if parts[0] != "softbody" or len(parts) != 16:
        raise ValueError(f"softbody line must be key + 15 fields, got {parts!r}")
    for tok in parts[1:]:
        float(tok)
    # A04: soft_fallback marker must be explicit (never imply live solve success).
    fb = SOFT_FALLBACK_LINE.split()
    if fb[0] != "soft_fallback" or len(fb) != 2 or int(fb[1]) not in (0, 1, 2):
        raise ValueError(f"soft_fallback line invalid: {SOFT_FALLBACK_LINE!r}")
    return world


def run_primal(*args: str) -> tuple[int, dict | None, str]:
    env = os.environ.copy()
    cmd = [str(PRIMAL), *args]
    proc = subprocess.run(
        cmd, cwd=str(ROOT), capture_output=True, text=True, env=env, timeout=60
    )
    raw = (proc.stdout or "").strip()
    data = None
    if raw:
        try:
            data = json.loads(raw.splitlines()[-1])
        except json.JSONDecodeError:
            data = None
    return proc.returncode, data, (proc.stderr or "").strip()


def result(status: str, **extra) -> int:
    payload = {"caseId": "softbody.verify_editor_player", "status": status, **extra}
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    if status == "PASS":
        return 0
    if status in ("NOT_RUN", "BLOCKED", "OUT_OF_SCOPE"):
        return 2
    return 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--require-editor",
        action="store_true",
        help="Fail (not NOT_RUN) when editor.ping fails",
    )
    ap.add_argument(
        "--skip-player",
        action="store_true",
        help="Skip independent Player package probe (A03)",
    )
    ap.add_argument(
        "--package-only",
        action="store_true",
        help="Only write/validate softbody package layout (no editor/Player)",
    )
    args = ap.parse_args()

    if args.package_only:
        with tempfile.TemporaryDirectory(prefix="softbody-pkg-") as tmp:
            world = write_soft_package(Path(tmp))
            return result(
                "PASS",
                phase="A03_package_layout_offline",
                world=str(world),
                softbody_line=SOFTBODY_LINE,
            )

    if not PRIMAL.is_file():
        return result("BLOCKED", reason="scripts/primal.sh missing")

    rc, ping, err = run_primal("editor.ping")
    if rc != 0:
        msg = "editor not running (editor.ping failed)"
        if args.require_editor:
            return result("FAIL", reason=msg, stderr=err)
        return result("NOT_RUN", reason=msg, missing_evidence=["live_editor"])

    # Caps without world
    rc, caps, err = run_primal("sim.soft.capabilities")
    if rc != 0 or not isinstance(caps, dict):
        return result(
            "NOT_RUN",
            reason="sim.soft.capabilities unavailable",
            missing_evidence=["soft_abi_exports"],
            stderr=err,
        )

    available = bool(caps.get("available"))
    notes = {"capabilities": caps}

    # Document path: create entity + SoftBody + undo (A02 lite; no native required).
    # primal client: verb then optional JSON object string.
    rc, created, err = run_primal(
        "entity.create",
        json.dumps({"kind": "Empty", "name": "SoftVerifyCloth"}),
    )
    if rc != 0 or not isinstance(created, dict):
        return result("FAIL", reason="entity.create failed", stderr=err, notes=notes)

    guid = (
        created.get("entityGuid")
        or created.get("entity_guid")
        or created.get("guid")
    )
    if not guid:
        return result("FAIL", reason="entity.create missing entityGuid", data=created)

    rc, _add, err = run_primal(
        "sim.soft.add",
        json.dumps({"entityGuid": guid, "preset": "hanging_sheet"}),
    )
    if rc != 0:
        return result("FAIL", reason="sim.soft.add failed", stderr=err, entityGuid=guid)

    rc, status, err = run_primal(
        "sim.soft.status", json.dumps({"entityGuid": guid})
    )
    if rc != 0 or not isinstance(status, dict) or not status.get("configured"):
        return result(
            "FAIL",
            reason="sim.soft.status not configured after add",
            stderr=err,
            status=status,
        )

    rc, _undo, err = run_primal("editor.undo", "{}")
    if rc != 0:
        return result("FAIL", reason="editor.undo after soft.add failed", stderr=err)

    rc, status2, err = run_primal(
        "sim.soft.status", json.dumps({"entityGuid": guid})
    )
    if isinstance(status2, dict) and status2.get("configured"):
        return result(
            "FAIL",
            reason="SoftBody still configured after undo of sim.soft.add",
            status=status2,
        )

    notes["a02_cli_undo"] = "PASS"
    if not available:
        notes["native_soft"] = "engine_not_loaded_or_caps_false"
        # Document undo path proved; native materialize/Player still missing.
        return result(
            "NOT_RUN",
            reason="SoftBody caps unavailable; document A02 lite ok, native A03 blocked",
            missing_evidence=["soft_native_create", "player_package"],
            notes=notes,
            entityGuid=guid,
        )

    if args.skip_player:
        return result("PASS", phase="A02_cli_undo_native_caps", notes=notes, entityGuid=guid)

    # A03 Player: packaged softbody line + optional headless Player.
    player = find_player()
    if player is None:
        with tempfile.TemporaryDirectory(prefix="softbody-pkg-") as tmp:
            world = write_soft_package(Path(tmp))
            notes["package_world"] = str(world)
            notes["package_layout"] = "PASS"
        return result(
            "NOT_RUN",
            reason="PrimalPlayer binary missing; A02 CLI undo + package layout ok",
            missing_evidence=["player_binary"],
            notes=notes,
            entityGuid=guid,
        )

    with tempfile.TemporaryDirectory(prefix="softbody-a03-") as tmp:
        world = write_soft_package(Path(tmp))
        try:
            proc = subprocess.run(
                [
                    str(player),
                    "--world",
                    str(world),
                    "--headless",
                    "--logic-steps",
                    "30",
                ],
                cwd=tmp,
                capture_output=True,
                text=True,
                timeout=120,
            )
        except FileNotFoundError:
            return result(
                "NOT_RUN",
                reason="PrimalPlayer failed to start",
                missing_evidence=["player_exec"],
                notes=notes,
            )
        notes["player"] = str(player)
        notes["player_exit"] = proc.returncode
        notes["player_stderr_tail"] = (proc.stderr or "")[-800:]
        if proc.returncode != 0:
            return result(
                "FAIL",
                reason="Player softbody headless exited non-zero",
                notes=notes,
            )

    return result("PASS", phase="A02_cli_undo_and_A03_player_headless", notes=notes)


if __name__ == "__main__":
    sys.exit(main())
