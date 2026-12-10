#!/usr/bin/env python3
"""character-animation S3-B4.5：LLM/Agent 纯 CLI 双向交接闭环脚本 + 证据包。

全程不手改任何 .panim.json / .prig.json，仅通过 `primal` CLI 与运行中的编辑器交互：
  1. editor.ping         — 确认编辑器在线且原生 EngineDLL 已加载
  2. rig.profile.set / rig.inspect — 登记并校验语义骨骼
  3. anim.layer.add / anim.event.add / anim.ik.add / anim.ik.key.add
                         — 生成动作草稿（故意打一个穿地 IK 目标 y = -1.0）
  4. anim.validate       — 运动学自检，断言检出穿地违例（ok=false, groundPenetration>0）
  5. anim.ik.key.add     — 纯 CLI 修正 IK 目标到安全高度（y = 0.8），再 validate → ok=true
  6. anim.export_gltf    — 烘焙导出标准 glTF 2.0（hero_draft.gltf）
  7. 模拟外部动画师精修   — 复制为 hero_edited.gltf 并把 joint_tip 改名为 tip_renamed
  8. anim.reimport.check — 重导入对账，断言 ok=false、missingJoints=[joint_tip]、
                           extraNodes=[tip_renamed]、layerRepairs 非空（图层未清零）
  9. anim.reimport.repair— 写入改名映射，断言 ok=true、layers/events 保持原样、
                           jointRenames 落盘，再次 reimport.check → ok=true

用法：
  # 本地对着运行中的编辑器跑完整闭环并产出证据包：
  python3 Testing/CharacterAnimation/e2e_cli_roundtrip.py --evidence-dir /tmp/b45_evidence

  # 无编辑器（CI 契约门禁）：校验夹具存在且脚本引用的 verb 均在 schema 快照中：
  python3 Testing/CharacterAnimation/e2e_cli_roundtrip.py --self-check
"""
import argparse
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent.parent
FIXTURES = HERE / "fixtures"
SCHEMA_SNAPSHOT = REPO_ROOT / "Testing" / "CliSchema" / "editor-schema-snapshot.json"

REQUIRED_VERBS = [
    "editor.ping",
    "rig.profile.set",
    "rig.inspect",
    "anim.layer.add",
    "anim.event.add",
    "anim.ik.add",
    "anim.ik.key.add",
    "anim.validate",
    "anim.export_gltf",
    "anim.reimport.check",
    "anim.reimport.repair",
]


def default_primal_cmd() -> list[str]:
    if platform.system() == "Windows":
        for cfg in ("DebugEditor", "Debug", "ReleaseEditor", "Release"):
            exe = REPO_ROOT / "Windows" / "PrimalCli" / cfg / "primal.exe"
            if exe.is_file():
                return [str(exe)]
        return ["primal.exe"]
    sh = REPO_ROOT / "scripts" / "primal.sh"
    if sh.is_file():
        return ["bash", str(sh)]
    return ["primal"]


def run_self_check() -> int:
    missing = [f for f in ("bar.skel", "bar.anims", "bar.prig.json") if not (FIXTURES / f).is_file()]
    if missing:
        print(f"FAIL: missing fixtures: {missing}", file=sys.stderr)
        return 1
    if not SCHEMA_SNAPSHOT.is_file():
        print(f"FAIL: missing schema snapshot: {SCHEMA_SNAPSHOT}", file=sys.stderr)
        return 1
    snap = json.loads(SCHEMA_SNAPSHOT.read_text(encoding="utf-8"))
    verbs = {c["verb"] for c in snap.get("commands", [])}
    absent = [v for v in REQUIRED_VERBS if v not in verbs]
    if absent:
        print(f"FAIL: required verbs absent from schema snapshot: {absent}", file=sys.stderr)
        return 1
    print(f"SELF-CHECK PASS: {len(REQUIRED_VERBS)} verbs verified against {SCHEMA_SNAPSHOT.name}, fixtures intact.")
    return 0


class CliRunner:
    def __init__(self, primal_cmd: list[str], transcript_path: Path):
        self.primal_cmd = primal_cmd
        self.transcript_path = transcript_path
        self.records: list[dict] = []

    def call(self, step: str, verb: str, params: dict | None = None, expect_ok: bool = True) -> dict:
        cmd = list(self.primal_cmd) + [verb]
        if params is not None:
            cmd.append(json.dumps(params, ensure_ascii=False))
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        stdout = proc.stdout.strip()
        stderr = proc.stderr.strip()
        try:
            payload = json.loads(stdout) if stdout else {}
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"[{step}] {verb}: non-JSON stdout (rc={proc.returncode}): {stdout[:300]} | stderr={stderr[:300]}"
            ) from exc

        record = {
            "step": step,
            "verb": verb,
            "params": params or {},
            "exitCode": proc.returncode,
            "ok": payload.get("ok"),
            "response": payload,
        }
        self.records.append(record)
        with self.transcript_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")

        if expect_ok and (proc.returncode != 0 or not payload.get("ok")):
            err = payload.get("error") or {}
            raise RuntimeError(
                f"[{step}] {verb} failed (rc={proc.returncode}): {err.get('code')} {err.get('message')} | stderr={stderr}"
            )
        return payload.get("data", {})


def simulate_animator_rename(src_gltf: Path, dst_gltf: Path, old_name: str, new_name: str) -> None:
    doc = json.loads(src_gltf.read_text(encoding="utf-8"))
    renamed = 0
    for node in doc.get("nodes", []):
        if node.get("name") == old_name:
            node["name"] = new_name
            renamed += 1
    if renamed != 1:
        raise RuntimeError(f"expected 1 node named '{old_name}' in {src_gltf}, found {renamed}")
    dst_gltf.write_text(json.dumps(doc, indent=2, ensure_ascii=False), encoding="utf-8")


def run_roundtrip(primal_cmd: list[str], work_dir: Path) -> dict:
    work_dir.mkdir(parents=True, exist_ok=True)
    transcript = work_dir / "transcript.jsonl"
    if transcript.exists():
        transcript.unlink()

    cli = CliRunner(primal_cmd, transcript)

    # 准备只读源资产副本到工作目录
    skel = work_dir / "bar.skel"
    anims = work_dir / "bar.anims"
    rig = work_dir / "bar.prig.json"
    layers = work_dir / "hero.panim.json"
    draft_gltf = work_dir / "hero_draft.gltf"
    edited_gltf = work_dir / "hero_edited.gltf"

    shutil.copy2(FIXTURES / "bar.skel", skel)
    shutil.copy2(FIXTURES / "bar.anims", anims)
    shutil.copy2(FIXTURES / "bar.prig.json", rig)

    # 1. 编辑器连通性（轮询等待项目与原生引擎就绪，避免刚启动时 project=null）
    import time
    ping = {}
    deadline = time.monotonic() + 20.0
    while True:
        ping = cli.call("1_ping", "editor.ping")
        if ping.get("pong") and ping.get("engineLoaded") and ping.get("project"):
            break
        if time.monotonic() >= deadline:
            raise RuntimeError(f"editor.ping not ready within 20s: {ping}")
        time.sleep(0.5)

    # 2. RigProfile 语义骨骼登记与检视
    cli.call("2a_rig_set", "rig.profile.set", {
        "path": str(rig), "alias": "hand_r", "joint": "joint_tip",
    })
    rig_info = cli.call("2b_rig_inspect", "rig.inspect", {"path": str(rig)})
    if rig_info.get("semanticJoints", {}).get("hand_r") != "joint_tip":
        raise RuntimeError(f"rig.inspect missing hand_r alias: {rig_info}")

    # 3. 纯 CLI 生成动作草稿（FK 分层 + 事件 + 故意穿地的 IK 目标）
    cli.call("3a_layer_add", "anim.layer.add", {
        "path": str(layers), "name": "tip_fk", "clipIndex": 0,
        "mode": "override", "weight": 0.5, "mask": "joint_tip",
    })
    cli.call("3b_event_add", "anim.event.add", {
        "path": str(layers), "time": 0.25, "name": "hand_apex",
    })
    cli.call("3c_ik_add", "anim.ik.add", {
        "path": str(layers), "name": "arm_reach", "chain": "arm", "weight": 1.0,
    })
    # 故意把 IK 目标放到地面以下（y = -1.0）触发穿地违例
    cli.call("3d_ik_key_bad", "anim.ik.key.add", {
        "path": str(layers), "layer": "arm_reach", "time": 0.0,
        "x": 0.0, "y": -1.0, "z": 0.0, "weight": 1.0,
    })

    # 4. 自检：必须检出穿地违例
    val_bad = cli.call("4_validate_bad", "anim.validate", {
        "path": str(layers), "rigPath": str(rig),
        "skeletonPath": str(skel), "animsPath": str(anims),
        "clipIndex": 0, "fps": 30.0, "groundY": -0.005,
    })
    kin_bad = val_bad.get("kinematic") or {}
    bad_ground = (kin_bad.get("counts") or {}).get("groundPenetration", 0)
    if val_bad.get("ok") is not False or bad_ground <= 0:
        raise RuntimeError(f"expected ground penetration violation, got: {val_bad}")

    # 5. 纯 CLI 修正：把 IK 目标改回地面之上且在骨长球面上（(0.6, 0.8, 0)，|t|=1.0），再自检应通过
    cli.call("5a_ik_key_fix", "anim.ik.key.add", {
        "path": str(layers), "layer": "arm_reach", "time": 0.0,
        "x": 0.6, "y": 0.8, "z": 0.0, "weight": 1.0,
    })
    val_ok = cli.call("5b_validate_ok", "anim.validate", {
        "path": str(layers), "rigPath": str(rig),
        "skeletonPath": str(skel), "animsPath": str(anims),
        "clipIndex": 0, "fps": 30.0, "groundY": -0.005,
    })
    kin_ok = val_ok.get("kinematic") or {}
    if val_ok.get("ok") is not True or (kin_ok.get("counts") or {}).get("total", -1) != 0:
        raise RuntimeError(f"expected clean validation after fix, got: {val_ok}")

    # 6. 烘焙导出 glTF 2.0
    exp = cli.call("6_export_gltf", "anim.export_gltf", {
        "skeletonPath": str(skel), "animsPath": str(anims),
        "outPath": str(draft_gltf), "clipIndex": 0,
        "layersPath": str(layers), "rigPath": str(rig), "fps": 30.0,
    })
    if not draft_gltf.is_file() or draft_gltf.stat().st_size == 0:
        raise RuntimeError(f"export_gltf did not write non-empty file: {exp}")

    # 7. 模拟外部动画师精修：把 joint_tip 改名为 tip_renamed
    simulate_animator_rename(draft_gltf, edited_gltf, "joint_tip", "tip_renamed")

    # 记录修复前分层文件的 layers 与 events
    doc_before = json.loads(layers.read_text(encoding="utf-8"))

    # 8. 重导入对账：必须检出失配且保留图层
    chk_before = cli.call("8_reimport_check_before", "anim.reimport.check", {
        "skeletonPath": str(skel), "gltfPath": str(edited_gltf), "layersPath": str(layers),
    })
    rep_before = chk_before.get("report") or {}
    if chk_before.get("ok") is not False:
        raise RuntimeError(f"expected reimport check failure on renamed glTF: {chk_before}")
    if "joint_tip" not in rep_before.get("missingJoints", []):
        raise RuntimeError(f"expected joint_tip in missingJoints: {rep_before}")
    if "tip_renamed" not in rep_before.get("extraNodes", []):
        raise RuntimeError(f"expected tip_renamed in extraNodes: {rep_before}")
    if not rep_before.get("layerRepairs"):
        raise RuntimeError(f"expected non-empty layerRepairs: {rep_before}")

    # 9. 冲突修复 + 校验保层保事件 + 二次对账通过
    repaired = cli.call("9a_reimport_repair", "anim.reimport.repair", {
        "skeletonPath": str(skel), "gltfPath": str(edited_gltf), "layersPath": str(layers),
        "renamesJson": json.dumps({"joint_tip": "tip_renamed"}),
    })
    if repaired.get("ok") is not True:
        raise RuntimeError(f"expected repair ok=true: {repaired}")

    doc_after = json.loads(layers.read_text(encoding="utf-8"))
    if doc_after.get("layers") != doc_before.get("layers"):
        raise RuntimeError("layers were modified by reimport.repair")
    if doc_after.get("events") != doc_before.get("events"):
        raise RuntimeError("events were modified by reimport.repair")
    if doc_after.get("jointRenames", {}).get("joint_tip") != "tip_renamed":
        raise RuntimeError(f"jointRenames not persisted: {doc_after}")

    chk_after = cli.call("9b_reimport_check_after", "anim.reimport.check", {
        "skeletonPath": str(skel), "gltfPath": str(edited_gltf), "layersPath": str(layers),
    })
    if chk_after.get("ok") is not True:
        raise RuntimeError(f"expected reimport check ok=true after repair: {chk_after}")

    summary = {
        "status": "PASS",
        "steps": len(cli.records),
        "editorSchemaVersion": ping.get("schemaVersion"),
        "badValidateGroundViolations": bad_ground,
        "fixedValidateTotalViolations": (kin_ok.get("counts") or {}).get("total", 0),
        "exportedBytes": draft_gltf.stat().st_size,
        "beforeMissingJoints": rep_before.get("missingJoints"),
        "beforeExtraNodes": rep_before.get("extraNodes"),
        "beforeLayerRepairs": rep_before.get("layerRepairs"),
        "afterOk": chk_after.get("ok"),
        "layersPreserved": True,
        "eventsPreserved": True,
        "jointRenames": doc_after.get("jointRenames"),
        "artifacts": {
            "transcript": str(transcript),
            "layers": str(layers),
            "rig": str(rig),
            "draftGltf": str(draft_gltf),
            "editedGltf": str(edited_gltf),
        },
    }
    (work_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    return summary


def main() -> int:
    parser = argparse.ArgumentParser(description="B4.5 pure-CLI character animation roundtrip E2E")
    parser.add_argument("--self-check", action="store_true", help="verify fixtures & schema verbs without editor")
    parser.add_argument("--primal", default="", help="path to primal CLI executable (default: repo primal.sh / primal.exe)")
    parser.add_argument("--evidence-dir", default="", help="directory to store evidence pack (default: temp dir)")
    args = parser.parse_args()

    if args.self_check:
        return run_self_check()

    primal_cmd = [args.primal] if args.primal else default_primal_cmd()
    if args.evidence_dir:
        work_dir = Path(args.evidence_dir).resolve()
        summary = run_roundtrip(primal_cmd, work_dir)
    else:
        with tempfile.TemporaryDirectory(prefix="primal-b45-") as tmp:
            summary = run_roundtrip(primal_cmd, Path(tmp))

    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
