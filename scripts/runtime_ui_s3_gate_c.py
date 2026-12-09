#!/usr/bin/env python3
"""runtime-ui S3/T3.4 门禁 C 采样（本地，需 PrimalEditor_Avalonia 运行且 UI Designer 已打开目标文档）。

指标（每项 3 次预热丢弃 + 20 次采样；p95 取最近秩）：
  drag_nudge    画布拖拽代理：ui.node.set 改 offset（与 UiDesignerViewModel.NudgeSelectedOffset
                 同路径：RebuildTree + RequestPreview 原生栅格），预算 p95 ≤ 33 ms
  edit_text     常规编辑：ui.node.set 改 text（同一 Designer 同步路径），预算 p95 ≤ 200 ms
  theme_switch  主题切换代理：ui.preview.capture 交替 themePath（原生加载主题 + 栅格 + PNG 写出），
                 预算 p95 ≤ 200 ms（含 PNG 编码，偏保守）
  validate      ui.validate（单文档），预算 p95 ≤ 200 ms

耗时口径：meta.execMs（编辑器 UI 线程执行时间）为主指标；meta.queueMs 为排队；wall 为客户端端到端。

用法：
  python3 scripts/runtime_ui_s3_gate_c.py [--fixture PATH] [--out PATH]
"""
import argparse
import json
import math
import os
import statistics
import subprocess
import sys
import time

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
PRIMAL = os.path.join(ROOT, "scripts", "primal.sh")
WARMUP = 3
SAMPLES = 20
BUDGET_MS = {"drag_nudge": 33.0, "edit_text": 200.0, "theme_switch": 200.0, "validate": 200.0}


def call(verb, args):
    t0 = time.perf_counter()
    proc = subprocess.run([PRIMAL, verb, json.dumps(args)], capture_output=True, text=True)
    wall_ms = (time.perf_counter() - t0) * 1000.0
    try:
        resp = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise SystemExit(f"[gate-c] {verb}: 非 JSON 输出: {exc}\n{proc.stdout}\n{proc.stderr}")
    if not resp.get("ok"):
        raise SystemExit(f"[gate-c] {verb} 失败: {resp.get('error')}")
    meta = resp.get("meta") or {}
    return {"exec": float(meta.get("execMs", 0.0)), "queue": float(meta.get("queueMs", 0.0)), "wall": wall_ms}


def p95_nearest_rank(values):
    xs = sorted(values)
    return xs[max(0, math.ceil(0.95 * len(xs)) - 1)]


def run_metric(name, make_call, out_dir):
    for i in range(WARMUP):
        make_call(-1 - i)
    rows = [make_call(i) for i in range(SAMPLES)]
    execs = [r["exec"] for r in rows]
    walls = [r["wall"] for r in rows]
    queues = [r["queue"] for r in rows]
    stat = {
        "n": SAMPLES,
        "exec_p50_ms": round(statistics.median(execs), 2),
        "exec_p95_ms": round(p95_nearest_rank(execs), 2),
        "exec_max_ms": round(max(execs), 2),
        "queue_p95_ms": round(p95_nearest_rank(queues), 2),
        "wall_p95_ms": round(p95_nearest_rank(walls), 2),
        "budget_p95_ms": BUDGET_MS[name],
    }
    stat["pass"] = stat["exec_p95_ms"] <= BUDGET_MS[name]
    return stat


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fixture", default=os.path.join(ROOT, "Testing/RuntimeUI/fixtures/hud_s2_game.pui.json"))
    ap.add_argument("--out", default=os.path.join(ROOT, "Testing/RuntimeUI/out/gate_c_s3.json"))
    ap.add_argument("--node", default="menuAttack", help="拖拽目标节点（需含 offset 属性）")
    ap.add_argument("--text-node", default="hpText", help="编辑目标节点（需含 text 属性）")
    args = ap.parse_args()

    if subprocess.run([PRIMAL, "editor.ping"], capture_output=True).returncode != 0:
        print("[gate-c] 编辑器未运行", file=sys.stderr)
        return 5
    call("ui.doc.open", {"path": os.path.abspath(args.fixture)})

    themes = [
        os.path.join(ROOT, "Testing/RuntimeUI/themes/game_dark_hud.ptheme.json"),
        os.path.join(ROOT, "Testing/RuntimeUI/themes/industrial_dark.ptheme.json"),
    ]
    out_dir = os.path.join(ROOT, "Testing/RuntimeUI/out")
    os.makedirs(out_dir, exist_ok=True)
    capture_png = os.path.join(out_dir, "gate_c_theme_switch.png")

    def drag(i):
        # 每次位移都不同，保证每帧都产生真实改动
        return call("ui.node.set", {
            "id": args.node,
            "propertiesJson": json.dumps({"offset": f"{100 + i},-96"}),
        })

    def edit(i):
        return call("ui.node.set", {
            "id": args.text_node,
            "propertiesJson": json.dumps({"text": f"HP {100 + i}"}),
        })

    def theme(i):
        idx = 0 if i % 2 == 0 else 1
        return call("ui.preview.capture", {
            "path": capture_png, "width": 1280, "height": 720, "themePath": themes[idx],
        })

    def validate(_i):
        return call("ui.validate", {})

    results = {
        "drag_nudge": run_metric("drag_nudge", drag, out_dir),
        "edit_text": run_metric("edit_text", edit, out_dir),
        "theme_switch": run_metric("theme_switch", theme, out_dir),
        "validate": run_metric("validate", validate, out_dir),
    }

    print(f"{'metric':<14} {'n':>3} {'exec_p50':>9} {'exec_p95':>9} {'exec_max':>9} {'queue_p95':>10} {'wall_p95':>9} {'budget':>7}  verdict")
    for name, s in results.items():
        verdict = "PASS" if s["pass"] else "FAIL"
        print(f"{name:<14} {s['n']:>3} {s['exec_p50_ms']:>9} {s['exec_p95_ms']:>9} {s['exec_max_ms']:>9} "
              f"{s['queue_p95_ms']:>10} {s['wall_p95_ms']:>9} {s['budget_p95_ms']:>7}  {verdict}")

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump({"build": "DebugEditor", "warmup": WARMUP, "samples": SAMPLES,
                   "metrics": results}, f, ensure_ascii=False, indent=2)
    print(f"[gate-c] wrote {args.out}")
    return 0 if all(s["pass"] for s in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
