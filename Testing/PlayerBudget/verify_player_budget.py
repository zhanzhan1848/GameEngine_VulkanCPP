"""Compare required gameplay with and without opt-in material and sprite budgets."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import shutil
import sys
import uuid

root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(root / "scripts"))
from runtime_clock_s0_probe import prepare


def stage(case, folder, enabled):
    prepare(case, folder, 0, plain=True)
    package = folder / "scene.primalrun"
    text = package.read_text()
    # Each fixture mesh gets the same cooked texture, so bindings are distinct
    # while IO/upload must still use the shared-asset cache.
    text = text.replace("builtin box", 'builtin box\ntex 0 "surface.texture"')
    text = text.replace('name "Player"', 'name "Player"\npfx "spark.pfx_emitter"')
    if enabled:
        text = text.replace('scene "', 'visual_budget 500000 3 1 0\nscene "', 1)
    package.write_text(text)
    (folder / "surface.texture").write_bytes(struct.pack("<8I", 2, 2, 1, 0, 1, 28, 8, 16) + bytes((255, 40, 6, 255))*4)
    (folder / "spark.pfx_emitter").write_text(json.dumps({
        "name":"Spark", "blend":"alpha", "capacity":1024, "stages":{
            "spawn":[{"module":"SpawnRate", "rate":600}],
            "init":[{"module":"SetLifetime","min":1,"max":1}],
            "update":[{"module":"IntegrateVelocity"}]}}))
    return package


def slowest_frame(text, frames, enabled):
    reports = [ln for ln in text.splitlines() if "[VisualBudget] slowest_frame=" in ln]
    assert len(reports) == int(enabled), reports
    if not enabled:
        return None
    worst = {key: int(value) for key, value in re.findall(r"(\w+)=(-?\d+)", reports[0])}
    parts = [worst[key] for key in ("logic_us", "material_us", "render_present_us", "host_us")]
    assert all(part >= 0 for part in parts) and sum(parts) == worst["cpu_work_us"]
    assert worst["render_present_us"] > 0
    assert worst["cpu_work_us"] >= max(int(row["work_us"]) for row in frames)
    matching = [row for row in frames if int(row["frame"]) == worst["slowest_frame"]]
    if matching:
        row = matching[0]
        assert worst["material_batches"] == int(row["material_batches"])
        assert worst["deferred_batches"] == int(row["queued"])
        assert worst["sprites_omitted"] == int(row["sprites_omitted"])
    else:
        # Every deferred batch triggers a frame log until the queue is empty.
        assert worst["material_batches"] == worst["deferred_batches"] == 0
    return worst


def run(player, output, case, enabled, forward):
    package = stage(case, output, enabled)
    save_path = None
    if case == "door":
        # The Player resolves save:// relative to its deployed binary. Use a fresh
        # file per process so a pre-existing save cannot make this test pass.
        save_name = "budget-" + uuid.uuid4().hex + ".txt"
        door = output / "door.lua"
        door.write_text(door.read_text().replace("door_opened.txt", save_name))
        save_path = player.parent / "ScriptsSave" / save_name
    trace = output / "trace.csv"
    with (output / "player.log").open("wb") as log:
        subprocess.run([player, "--scene", package, "--offscreen", "--width", "128", "--height", "72",
                        "--dryrun", "150", "--mode", "0", "--editor-mode", str(int(forward)),
                        "--record", output / "captures", "--record-every", "149",
                        "--trace-out", trace], stdout=log, stderr=subprocess.STDOUT, timeout=180, check=True)
    if save_path:
        assert save_path.read_text() == "opened"
        save_path.replace(output / "opened.save")
    text = (output / "player.log").read_text(errors="replace")
    assert "bound world texture" in text and "texture import failed" not in text
    assert text.count("bound world texture") == 1
    assert re.search(r"pfx active=[1-9]", text)
    lines = [dict(re.findall(r"(\w+)=(\d+)", ln)) for ln in text.splitlines() if "[VisualBudget] frame=" in ln]
    if enabled:
        assert "[VisualBudget] owned_textures=1 released_textures=1" in text
        assert lines and int(lines[0]["queued"]) > 0
        assert max(int(line["material_batches"]) for line in lines) == 1
        assert any(line["queued"] == "0" and line["pressure"] == "0" for line in lines)
        if forward:
            assert any(int(line["sprites_omitted"]) > 0 for line in lines)
    else:
        assert not lines
    worst = slowest_frame(text, lines, enabled)
    if enabled:
        assert 1 <= worst["slowest_frame"] <= 150
    payload = trace.read_bytes()
    assert b"frames=150 " in payload.splitlines()[0]
    if case == "door":
        assert b"entity=Door|from=open|to=closed" in payload
        assert b"task=open_door|entity=Door" in payload
    else:
        assert b"entity=Guard|from=w1|to=w2" in payload
    return payload, lines, re.findall(r"pfx active=(\d+) capacity=(\d+)", text), worst


def check_retry(player, folder, deliver):
    # Use a missing first material with two ready peers. Supply the first
    # file after the loader actually reports its absence in the retry case.
    package = stage("door", folder, True)
    package.write_text(package.read_text().replace('tex 0 "surface.texture"', 'tex 0 "late.texture"', 1))
    with (folder / "player.log").open("w") as log, subprocess.Popen(
        [player, "--scene", package, "--offscreen", "--width", "128", "--height", "72",
         "--logic-steps", "30", "--render-hz", "30", "--mode", "0"],
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as proc:
        for line in proc.stdout:
            log.write(line)
            if deliver and "texture import failed:" in line and "late.texture" in line:
                shutil.copyfile(folder / "surface.texture", folder / "late.ready")
                (folder / "late.ready").replace(folder / "late.texture")
        assert proc.wait(timeout=30) == 0
    text = (folder / "player.log").read_text()
    attempts = sum("texture import failed:" in line and "late.texture" in line for line in text.splitlines())
    assert attempts == (1 if deliver else 3), attempts
    assert ("[VisualBudget] fallback" in text) == (not deliver)
    assert f"owned_textures={2 if deliver else 1} released_textures={2 if deliver else 1}" in text
    assert re.search(r"pressure=0 work_us=\d+ material_batches=0 queued=0", text)
    frames = [dict(re.findall(r"(\w+)=(\d+)", ln)) for ln in text.splitlines() if "[VisualBudget] frame=" in ln]
    return {"failed_attempts": attempts, "fallback": not deliver, "slowest_frame": slowest_frame(text, frames, True)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--player", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    result = {}
    for case, forward in (("door", False), ("g1", False), ("door", True)):
        tag = case + ("-forward" if forward else "")
        base, _, base_particles, _ = run(args.player.resolve(), output / (tag+"-baseline"), case, False, forward)
        budget, frames, budget_particles, worst = run(args.player.resolve(), output / (tag+"-budget"), case, True, forward)
        assert base_particles == budget_particles
        assert base == budget and len(base.splitlines()) > 2
        if forward:
            # The fixed forward fixture uses no temporal reconstruction. Its
            # recovered scene and sprite population must reproduce the same PNG.
            eager = output / (tag+"-baseline") / "captures"
            deferred = output / (tag+"-budget") / "captures"
            assert (eager/"frame_0000.png").read_bytes() != (deferred/"frame_0000.png").read_bytes()
            final_frame = (eager/"frame_0001.png").read_bytes()
            assert final_frame == (deferred/"frame_0001.png").read_bytes()
        result[tag] = {"trace_rows": len(base.splitlines())-1, "budget_frames": frames,
                       "particle_samples": budget_particles, "verified_save": case == "door", "slowest_frame": worst}
        if forward:
            result[tag]["recovered_png_sha256"] = hashlib.sha256(final_frame).hexdigest()
    for deliver, tag in ((True, "retry"), (False, "unavailable")):
        result[tag] = check_retry(args.player.resolve(), output / tag, deliver)
    (output / "result.json").write_text(json.dumps(result, indent=2)+"\n")


if __name__ == "__main__":
    main()
