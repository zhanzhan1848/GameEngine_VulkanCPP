#!/usr/bin/env python3
"""Run each real editor surface Play fixture twice against the recorded macOS Player S0 baseline.

    python3 Testing/RuntimeClockS0/editor_e2e.py --output /tmp/s0-editor-runs

Requires a signed-in GUI session, a Metal-capable device, the built editor (including
its native engine/shaders), and the primal client. Output must be new or empty.
"""

import argparse
import csv
import json
import math
import os
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from compare_runs import KINDS, TASK_STATES, digest, match
from editor_fixture import BASELINES, CASES, ROOT, check_export, private_editor, probe, stage, write_json


COMPLETE = "PRIMAL_CLOCK_S0_EDITOR_COMPLETE"


def rows(path):
    with path.open(newline="") as source:
        return list(csv.DictReader(source, strict=True))


def verify(case, work, log_offset):
    baseline = json.loads((BASELINES / f"{case}.json").read_text())
    ticks, actor, prop = (baseline[k] for k in ("ticks", "actor", "lua_late_update_property"))
    expected_steps = rows(BASELINES / f"{case}.steps.csv")
    expected_ticks = list(range(1, ticks + 1))
    capture = work / "capture"
    marker = capture / "complete"
    if not marker.is_file() or marker.read_text().strip() != str(ticks):
        raise ValueError(f"{work.name}: missing or premature end-of-capture marker for T{ticks}")
    with (work / "editor.log").open("rb") as log:
        log.seek(log_offset)
        lines = log.read().decode(errors="replace").splitlines()
    if lines.count(COMPLETE) != 1:
        raise ValueError(f"{work.name}: expected one stdout capture marker, found {lines.count(COMPLETE)}")
    # Use the original observer's parser. Bound it by Play launch and the native
    # capture's final present, before a slow client gets a chance to send run.stop.
    lua_log = work / "play.log"
    lua_log.write_text("\n".join(lines[:lines.index(COMPLETE)]) + "\n")
    records = probe.read(lua_log, ticks)
    lua_events = [r for r in records if r["phase"] != "late_update"]
    match(lua_events, baseline["lua_events"], f"{case} Lua callbacks")
    late = {}
    for record in records:
        if record["phase"] != "late_update":
            continue
        key = (record["tick"], record["name"])
        if key in late or record["actor"] != actor or record["name"] not in ("machine", prop):
            raise ValueError(f"{case}: unexpected or repeated late_update {record}")
        late[key] = record["value"]

    states = rows(capture / "steps.csv")
    presents = rows(capture / "presents.csv")
    for name, field, data in (("native", "host_step", states), ("committed", "gameplay_frame", states),
                              ("present", "host_step", presents), ("Player baseline", "tick", expected_steps)):
        match([int(r[field]) for r in data], expected_ticks, f"{case} {name} ticks")
    native_events = []
    for i, record in enumerate(rows(capture / "events.csv")):
        tick, frame, kind, idx = (int(record[k]) for k in ("host_step", "trace_frame", "kind", "trace_index"))
        if idx != i or tick != frame + 1 or not 0 <= kind < len(KINDS):
            raise ValueError(f"{case}: invalid native trace cursor or step: {record}")
        native_events.append({"tick": tick, "kind": KINDS[kind], "detail": record["detail"]})
    match(native_events, baseline["native_trace"], f"{case} native events")

    actual_steps = []
    for tick, state, present, expected in zip(expected_ticks, states, presents, expected_steps, strict=True):
        if not math.isclose(float(state["dt_s"]), 1 / 60, rel_tol=0, abs_tol=1e-8):
            raise ValueError(f"{case} T{tick}: unexpected logical step duration {state['dt_s']}")
        if present["render_ok"] != "1" or present["blit_ok"] != "1":
            raise ValueError(f"{case} T{tick}: surface render or blit failed")
        actual = {"tick": str(tick), "native_entity": state["entity"], "native_machine": state["state"],
                  "task_id": state["task_id"], "native_task_state": TASK_STATES[state["task_state"]],
                  "lua_late_machine": late[tick, "machine"], f"lua_late_{prop}": late[tick, prop]}
        for axis in "xyz":
            actual[f"subject_{axis}"] = float(state[axis])
            actual[f"player_before_sequence_{axis}"] = float(state[f"player_{axis}"])
            actual[f"player_after_blit_{axis}"] = float(present[f"player_{axis}"])
        if actual.keys() != expected.keys():
            raise ValueError(f"{case}: compared field set differs from the Player baseline")
        for field, value in actual.items():
            # The native observer writes 9 significant digits. The editor writes
            # round-trippable .NET floats. Compare positions in world units.
            equal = (math.isclose(value, float(expected[field]), rel_tol=0, abs_tol=1e-5)
                     if isinstance(value, float) else value == expected[field])
            if not equal:
                raise ValueError(f"{case} T{tick} {field}: editor {value!r}, Player {expected[field]!r}")
        actual_steps.append(actual)
    # Includes the within-tick order of Lua hooks from different entities.
    match(digest(records), baseline["normalized_sha256"]["lua"], f"{case} full ordered Lua stream")
    with (work / "compared.steps.csv").open("w", newline="") as target:
        writer = csv.DictWriter(target, fieldnames=expected_steps[0].keys())
        writer.writeheader()
        writer.writerows(actual_steps)
    return {"ticks": ticks, "native_events": len(native_events), "lua_callbacks": len(lua_events),
            "steps_sha256": digest(actual_steps), "native_events_sha256": digest(native_events), "lua_sha256": digest(records)}


def close_editor(proc, work):
    status = {"pid": proc.pid, "method": "already exited"}
    try:
        if proc.poll() is None:
            status["method"] = "NSRunningApplication.terminate"
            script = """function run(args) {
                ObjC.import("AppKit");
                const app = $.NSRunningApplication.runningApplicationWithProcessIdentifier(Number(args[0]));
                if (!app.terminate) throw Error("AppKit rejected the quit request");
            }"""
            quit_request = subprocess.run(["/usr/bin/osascript", "-l", "JavaScript", "-e", script, str(proc.pid)],
                                          capture_output=True, text=True, timeout=10)
            status["request_exit"] = quit_request.returncode
            if quit_request.returncode:
                raise RuntimeError(quit_request.stderr.strip())
            proc.wait(timeout=20)
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as exc:
        status["error"] = str(exc)
    finally:
        if proc.poll() is None:
            status["cleanup"] = "SIGKILL after failed quit"
            proc.kill()
            proc.wait()
        status["exit_code"] = proc.returncode
        write_json(work / "shutdown.json", status)
    return status


def run_case(case, root, editor, client, timeout):
    work = root / f"{case}-host"
    work.mkdir()
    project, sequence = stage(case, work)
    case_name = CASES[case]
    baseline = json.loads((BASELINES / f"{case}.json").read_text())
    capture = work / "capture"
    prefs = work / "preferences"
    for folder in ("config", "data", "cache", "Library/Application Support", "Library/Preferences"):
        (prefs / folder).mkdir(parents=True)
    env = dict(os.environ, PRIMAL_OPEN_PROJECT=str(project), PRIMAL_REPO_ROOT=str(ROOT), PRIMAL_SHADER_ROOT=str(ROOT),
               PRIMAL_S0_EDITOR_OUT=str(capture), PRIMAL_S0_EDITOR_STEPS=str(baseline["ticks"]),
               PRIMAL_S0_EDITOR_ACTOR=baseline["actor"], PRIMAL_S0_EDITOR_TASK=baseline["task"],
               XDG_CONFIG_HOME=str(prefs / "config"), XDG_DATA_HOME=str(prefs / "data"),
               XDG_CACHE_HOME=str(prefs / "cache"), CFFIXED_USER_HOME=str(prefs), DOTNET_CLI_HOME=str(prefs))
    log_path = work / "editor.log"
    with tempfile.TemporaryDirectory(prefix="s0-editor-host-") as runtime, log_path.open("wb") as log, \
            (work / "commands.jsonl").open("w") as ledger:
        app = private_editor(editor, Path(runtime))
        proc = subprocess.Popen([app], cwd=runtime, env=env, stdout=log, stderr=subprocess.STDOUT)
        socket_paths = [base / ".primal" / f"editor-{proc.pid}.sock" for base in (Path.home(), prefs)]
        socket = None

        def check_alive():
            if proc.poll() is not None:
                raise RuntimeError(f"Editor exited early with status {proc.returncode}. See {log_path}")

        def invoke(verb, params=None, *, deadline=None, optional=False):
            check_alive()
            if deadline is None:
                deadline = time.monotonic() + timeout
            seconds = deadline - time.monotonic()
            if seconds <= 0:
                if optional:
                    return {}
                raise TimeoutError(f"{verb}: deadline expired")
            command = [str(client), verb, json.dumps(params or {}), "--socket", str(socket),
                       "--timeout", str(max(1, int(seconds * 1000)))]
            try:
                result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=seconds)
                code, stderr = result.returncode, result.stderr
                try:
                    envelope = json.loads(result.stdout)
                except ValueError:
                    envelope = {"stdout": result.stdout[-2000:]}
            except subprocess.TimeoutExpired:
                code, stderr, envelope = 124, f"CLI exceeded its {seconds:.1f}s deadline", {}
            ledger.write(json.dumps({"verb": verb, "params": params, "exit": code, "response": envelope,
                                     "stderr": stderr[-2000:]}, ensure_ascii=False) + "\n")
            ledger.flush()
            if code == 0 and envelope.get("ok") is True:
                return envelope["data"]
            if not optional:
                raise RuntimeError(f"{verb} exited {code}: {envelope} {stderr[-500:]}")
            return {}

        try:
            scene_guid = json.loads(project.read_text())["DefaultScene"]
            scene = json.loads((project.parent / "Scenes" / (scene_guid + ".scene")).read_text())
            expected_entities = {(e["Name"], e["EntityGuid"]) for e in scene["Entities"]}
            deadline = time.monotonic() + timeout
            # Cold Metal initialization can hold the main thread after the first
            # successful ping. Retry only read-only requests on the same PID.
            while time.monotonic() < deadline:
                check_alive()
                socket = next((s for s in socket_paths if s.is_socket()), None)
                read_deadline = min(deadline, time.monotonic() + 20)
                ping = invoke("editor.ping", deadline=read_deadline, optional=True) if socket else {}
                if (ping.get("pid") == proc.pid and ping.get("project") == "ClockS0"
                        and ping.get("scene") == case_name and ping.get("engineLoaded") and ping.get("engineInitialized")):
                    tree = invoke("scene.tree", deadline=min(deadline, time.monotonic() + 20), optional=True)
                    if (tree.get("sceneName") == case_name and tree.get("sceneGuid") == scene_guid
                            and tree.get("entityCount") == len(expected_entities)
                            and {(e["name"], e["entityGuid"]) for e in tree["entities"]} == expected_entities):
                        break
                time.sleep(min(0.25, max(0, deadline - time.monotonic())))
            else:
                raise RuntimeError(f"Timed out waiting for editor {proc.pid} to serve {case_name}. See {work / 'commands.jsonl'}")

            invoke("sequence.open", {"path": str(sequence)})
            exported = invoke("run.export", {"portable": True})
            check_export(work, Path(exported["path"]))
            passes = []
            for run in (1, 2):
                evidence = root / f"{case}-{run}"
                evidence.mkdir()
                capture.mkdir()
                print(f"Playing {evidence.name} in editor {proc.pid}", flush=True)
                log_offset = log_path.stat().st_size
                launched = invoke("run.launch", {"mode": "surface"})
                if not launched["launched"] or launched["mode"] != "surface" or launched["scene"] != case_name:
                    raise ValueError(f"{case}: incorrect Play response {launched}")
                deadline = time.monotonic() + timeout
                while not (capture / "complete").exists():
                    check_alive()
                    error = capture / "error.txt"
                    if error.is_file():
                        raise RuntimeError(f"{case}: surface capture failed: {error.read_text()}")
                    if time.monotonic() >= deadline:
                        raise RuntimeError(f"{case}: timed out waiting for {baseline['ticks']} surface steps. See {log_path}")
                    time.sleep(0.15)
                stopped = invoke("run.stop")
                if not stopped["stopped"] or stopped["what"] != "render-surface runtime preview":
                    raise ValueError(f"{case}: surface Play stopped before run.stop: {stopped}")
                capture.rename(evidence / "capture")
                with log_path.open("rb") as source, (evidence / "editor.log").open("wb") as snapshot:
                    source.seek(log_offset)
                    shutil.copyfileobj(source, snapshot)
                result = verify(case, evidence, 0)
                check_alive()
                write_json(evidence / "run.json", dict(result, pid=proc.pid, host_log_offset=log_offset, socket=str(socket)))
                passes.append(result)
            match(*passes, f"{case} repeated editor Play")
        finally:
            shutdown = close_editor(proc, work)
            # Editor has no quit CLI. Remove only the terminated child's PID socket.
            for path in socket_paths:
                if path.is_socket():
                    path.unlink()
    if shutdown.get("request_exit") != 0 or shutdown["exit_code"] != 0 or "error" in shutdown:
        raise RuntimeError(f"{case}: editor quit failed: {shutdown}")
    return passes


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--editor", type=Path, default=ROOT / "Darwin/PrimalEditor_Avalonia/DebugEditor/PrimalEditor_Avalonia")
    parser.add_argument("--cli", type=Path, default=ROOT / "Darwin/PrimalCli/DebugEditor/primal")
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cases", nargs="+", choices=CASES, default=list(CASES))
    parser.add_argument("--timeout", type=int, default=120, help="seconds per startup, one-shot RPC or capture")
    args = parser.parse_args()
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=True)
    if any(root.iterdir()):
        parser.error("--output must be empty")
    editor, client = args.editor.resolve(strict=True), args.cli.resolve(strict=True)
    summary = {}
    failures = {}
    for case in args.cases:
        try:
            passes = run_case(case, root, editor, client, args.timeout)
            summary[case] = passes
            print(f"{case}: both runs matched the Player baseline at all {passes[0]['ticks']} steps", flush=True)
        except (KeyError, OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
            failures[case] = str(exc)
            summary[case] = {"failure": str(exc)}
            print(f"{case}: {exc}", file=sys.stderr, flush=True)
        write_json(root / "summary.json", summary)
    if failures:
        raise RuntimeError(f"Failed cases: {', '.join(failures)}. See {root / 'summary.json'}")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError, RuntimeError, subprocess.TimeoutExpired) as exc:
        sys.exit(f"S0 editor E2E failed: {exc}")
