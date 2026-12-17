#!/usr/bin/env python3
"""Measure a visible editor's Jolt free fall through the public sim.* socket commands."""
import argparse
import json
import math
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "Testing/RuntimeClockS0"))
from editor_fixture import private_editor, stage, write_json
from editor_e2e import close_editor


def require(condition, message):
    if not condition:
        raise ValueError(message)


def recv_exact(client, size):
    data = bytearray()
    while len(data) < size:
        chunk = client.recv(size - len(data))
        if not chunk:
            raise RuntimeError("editor closed its CLI connection")
        data.extend(chunk)
    return data


class Editor:
    def __init__(self, path, ledger):
        self.path = str(path)
        self.ledger = ledger
        self.serial = 0

    def command(self, verb, **params):
        self.serial += 1
        request = {"id": str(self.serial), "verb": verb, "params": params}
        payload = json.dumps(request).encode()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(20)
            client.connect(self.path)
            start = time.monotonic()
            client.sendall(struct.pack("<I", len(payload)) + payload)
            size, = struct.unpack("<I", recv_exact(client, 4))
            require(0 < size <= 8 * 1024 * 1024, f"bad RPC response size {size}")
            reply = json.loads(recv_exact(client, size))
            end = time.monotonic()
        self.ledger.write(json.dumps(dict(request=request, reply=reply, start=start, end=end)) + "\n")
        self.ledger.flush()
        require(reply.get("id") == request["id"] and reply.get("ok") is True, f"{verb}: {reply}")
        self.last_interval = start, end
        return reply["data"]

    def ball(self, name, x):
        guid = self.command("entity.create", kind="Sphere", name=name, position=[x, 60, 4])["entityGuid"]
        self.command("sim.body.add", entityGuid=guid, shape="sphere", mode="dynamic", half="0.25", mass=1)
        status = self.command("sim.body.status", entityGuid=guid)
        if not status["materialized"]:
            world = self.command("sim.status")
            require(world["initialized"] and not world["running"], f"{name}: wrong physics world {world}")
            created = self.command("sim.materialize")["created"]
            status = self.command("sim.body.status", entityGuid=guid)
            require(status["materialized"], f"{name}: body missing after sim.materialize (created={created})")
        require(abs(self.y(guid) - 60) < 1e-4, f"{name}: wrong initial position")
        return guid

    def y(self, guid):
        body = self.command("sim.body.status", entityGuid=guid)
        require(body["materialized"] and len(body["position"]) == 3 and
                all(map(math.isfinite, body["position"])), f"invalid Jolt body: {body}")
        return body["position"][1]


def verify(api):
    # Cold physics initialization intentionally happens before creating either body.
    require(api.command("sim.play")["running"], "physics failed to start")
    require(api.command("sim.pause")["running"] is False, "physics failed to pause")
    world = api.command("sim.status")
    require(world["initialized"] and world["running"] is False, f"wrong paused world {world}")
    reference = api.ball("ManualReference", 30)
    manual = {0: api.y(reference)}
    for at in (1, 48, 60, 72, 120):
        increment = at - max(manual)
        answer = api.command("sim.step", frames=increment)
        require(answer["stepped_frames"] == increment and answer["running"] is False,
                f"unexpected step acknowledgement {answer}")
        manual[at] = api.y(reference)
    drop = {n: manual[0] - y for n, y in manual.items()}
    require(0.0008 < drop[1] < 0.006 and 4.0 < drop[60] < 5.7 and
            drop[1] < drop[48] < drop[60] < drop[72] < drop[120], f"manual free fall failed: {drop}")
    timed = api.ball("TimedFall", 34)
    initial = api.y(timed)
    time.sleep(0.18)
    require(abs(api.y(timed) - initial) < 1e-5, "paused body moved before timed run")
    api.command("sim.play")
    play_start, play_end = api.last_interval
    time.sleep(max(0, play_end + 1.0 - time.monotonic()))
    api.command("sim.pause")
    pause_start, pause_end = api.last_interval
    lo, hi = pause_start - play_end, pause_end - play_start
    require(0.97 <= lo <= hi <= 1.12, f"RPC scheduling makes timing ambiguous: {lo}..{hi}s")
    y = api.y(timed)
    timed_drop = initial - y
    time.sleep(0.20)
    require(abs(api.y(timed) - y) < 1e-5, "paused body continued to advance")
    require(drop[48] <= timed_drop <= drop[72],
            f"{lo:.3f}..{hi:.3f}s free fall {timed_drop:.5f}m, outside 48..72 manual steps {drop}")
    require(api.command("sim.status")["running"] is False, "timed run was not paused")
    require(api.command("scene.save")["saved"], "could not save private fixture")
    return dict(manual_y_m=manual, manual_fall_m=drop, timed_fall_m=timed_drop,
                wall_seconds_bounds=[lo, hi], acceptable_steps=[48, 72])


def rotating_door(project):
    scene_path = next((project.parent / "Scenes").glob("*.scene"))
    scene = json.loads(scene_path.read_text())
    door, handle = scene["Entities"][2], scene["Entities"][0]
    for entity, name, x, scale_x in ((door, "Door", 3, 2), (handle, "Handle", 1, 1)):
        entity["Name"] = name
        pose = entity["Components"][0]["Data"]
        pose.update(PositionX=x, PositionY=0, PositionZ=0, ScaleX=scale_x, ScaleY=1, ScaleZ=1)
        entity["Components"] = [c for c in entity["Components"] if c["$type"] != "gameplayRules"]
    handle["ParentEntityGuid"] = door["EntityGuid"]
    handle["InheritParentTransform"] = True
    handle["Components"].append({"$type": "collider", "Data": {"HalfX": .1, "HalfY": .1, "HalfZ": .1}})
    scene["Entities"] = [door, handle, *scene["Entities"][3:]]
    write_json(scene_path, scene)
    scripts = project.parent / "Content/Scripts"
    # Each pose lasts thirty ticks, so the socket observer can sample a running editor.
    (scripts / "door.lua").write_text("""local M = {}
function M:update(dt)
    local quarter = math.min(4, 1 + math.floor((state.engine.frame - 1) / 30))
    entity.set_rotation(0, 0, quarter * math.pi / 4)
end
return M
""")
    (scripts / "mover_probe.lua").write_text("return {}\n")
    return handle["EntityGuid"]


def verify_door(api, handle):
    api.command("sim.play")
    api.command("sim.materialize")
    require(api.command("sim.body.status", entityGuid=handle)["materialized"], "missing static handle")
    require(api.command("run.launch", mode="surface")["launched"], "surface play failed")
    samples = []
    try:
        for tick in range(1, 5):
            angle = tick * math.pi / 4
            expected = (3 + 2 * math.cos(angle), 2 * math.sin(angle), 0)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                status = api.command("sim.body.status", entityGuid=handle)
                if status["materialized"] and math.dist(status["position"], expected) < 1e-4:
                    samples.append(status["position"])
                    break
                time.sleep(.02)
            else:
                raise ValueError(f"door pose {tick}: expected Jolt center {expected}, observed {status}")
    finally:
        api.command("run.stop")
    return {"static_collider_centers_m": samples}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--editor", type=Path, default=ROOT / "Darwin/PrimalEditor_Avalonia/DebugEditor/PrimalEditor_Avalonia")
    parser.add_argument("--timeout", type=int, default=120)
    parser.add_argument("--door-hierarchy", action="store_true", help="check a rotating door with a static child collider")
    args = parser.parse_args()
    out = args.output.resolve()
    out.mkdir(parents=True, exist_ok=False)
    project, _ = stage("door", out)
    handle = rotating_door(project) if args.door_hierarchy else None
    prefs = out / "preferences"
    for part in ("config", "data", "cache", "Library/Application Support", "Library/Preferences"):
        (prefs / part).mkdir(parents=True)
    env = dict(os.environ, PRIMAL_OPEN_PROJECT=str(project), PRIMAL_REPO_ROOT=str(ROOT), PRIMAL_SHADER_ROOT=str(ROOT),
               XDG_CONFIG_HOME=str(prefs / "config"), XDG_DATA_HOME=str(prefs / "data"), XDG_CACHE_HOME=str(prefs / "cache"),
               CFFIXED_USER_HOME=str(prefs), DOTNET_CLI_HOME=str(prefs))
    report = {}
    try:
        with tempfile.TemporaryDirectory(prefix="sim-clock-editor-") as runtime, (out / "editor.log").open("wb") as log, \
                (out / "commands.jsonl").open("w") as ledger:
            app = private_editor(args.editor.resolve(strict=True), Path(runtime))
            proc = subprocess.Popen([app], cwd=runtime, env=env, stdout=log, stderr=subprocess.STDOUT)
            paths = [base / ".primal" / f"editor-{proc.pid}.sock" for base in (Path.home(), prefs)]
            try:
                deadline = time.monotonic() + args.timeout
                err = ""
                while time.monotonic() < deadline:
                    require(proc.poll() is None, f"editor exited {proc.returncode}")
                    path = next((p for p in paths if p.is_socket()), None)
                    if path:
                        try:
                            api = Editor(path, ledger)
                            status = api.command("editor.ping")
                            if status.get("pid") == proc.pid and status.get("project") == "ClockS0" and status.get("scene") == "Door" and status.get("engineInitialized"):
                                image = api.command("editor.screenshot", path=str(out / "viewport.png"))
                                require(image["bytes"] > 0 and image["width"] > 0 and image["height"] > 0, "empty viewport")
                                break
                        except (ValueError, OSError) as exc:
                            err = str(exc)
                    time.sleep(0.2)
                else:
                    raise RuntimeError(f"private editor viewport did not become ready: {err}")
                report.update(pid=proc.pid, socket=str(path), viewport=image)
                report.update(verify_door(api, handle) if handle else verify(api))
            finally:
                shutdown = close_editor(proc, out)
                report["shutdown"] = shutdown
                text = (out / "editor.log").read_text(errors="replace")
                duplicates = [line for line in text.splitlines()
                              if "PassThroughMTKView is implemented in both" in line]
                report["duplicate_native_images"] = duplicates
                for path in paths:
                    if path.is_socket():
                        path.unlink()
            require(not duplicates, "multiple native EngineDLL images were mapped into the private editor")
            require(shutdown.get("request_exit") == 0 and shutdown["exit_code"] == 0 and "error" not in shutdown,
                    f"editor shutdown failed: {shutdown}")
        report["passed"] = True
    except Exception as exc:
        report.update(passed=False, error=str(exc))
        raise
    finally:
        write_json(out / "summary.json", report)
        print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
