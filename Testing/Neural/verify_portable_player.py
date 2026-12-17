#!/usr/bin/env python3
"""Move both exported package types away from the source and open them in Player."""

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import uuid


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def run(work, label, command, success=True):
    result = subprocess.run(command, cwd=work, capture_output=True, text=True,
                            encoding="utf-8", errors="replace", timeout=90)
    output = result.stdout + result.stderr
    (work / (label + ".log")).write_text(output, encoding="utf-8")
    assert (result.returncode == 0) == success, output
    return output


def verify(work, builder, player, model):
    source = work / "authored project"
    owner, asset, scene = (uuid.uuid4() for _ in range(3))
    project = source / "Neural.primal"
    write_json(project, {"SchemaVersion": 2, "ProjectGuid": str(owner),
                         "Name": "Neural", "DefaultScene": str(scene), "Scenes": [str(scene)],
                         "BuildConfig": "DebugEditor",
                         "NeuralModel": {"AssetGuid": str(asset), "Revision": 1, "Required": True}})
    write_json(source / "Scenes" / (str(scene) + ".scene"),
               {"SchemaVersion": 2, "$id": str(scene), "Name": "Startup", "Entities": []})
    revision = source / "Content" / "Neural" / asset.hex / "r1"
    write_json(revision / "model.neural.json",
               {"SchemaVersion": 1, "ProjectGuid": str(owner), "AssetGuid": str(asset),
                "Revision": 1, "FormatVersion": 3, "FeatureSchema": "channel.xy.normalized.v1",
                "OutputSchema": "channel.velocity-pressure.normalized.v1",
                "Source": "Plane channel fixture", "License": "GPL-3.0-only",
                "PayloadSha256": hashlib.sha256(model.read_bytes()).hexdigest()})
    shutil.copyfile(model, revision / "weights.pnn")
    temporary_world = work / "export"
    run(work, "build", [*builder, project])
    run(work, "export", [*builder, project, "--export-world", temporary_world])
    standalone = work / "shipped scene"
    world = work / "shipped world"
    (source / ".Primal" / "Build").rename(standalone)
    temporary_world.rename(world)
    source.rename(work / "source removed from original path")
    scenes = list(standalone.glob("*.primalrun"))
    assert len(scenes) == 1, sorted(standalone.iterdir())

    def play(label, entry, path, success=True):
        command = [player, "--headless", entry, path, "--logic-steps", "2"]
        if entry == "--world":
            command.extend(["--save-dir", work / label])
        return run(work, label, command, success)

    for label, entry, path in (("scene", "--scene", scenes[0]),
                               ("world", "--world", world / "project.primalworld")):
        output = play(label, entry, path)
        assert f"neural model loaded: project={owner} asset={asset} revision=1 backend=CPU" in output, output
        assert "logic_steps=2 rendered_frames=0 rhi_device=0" in output, output

    packaged_weights, = standalone.rglob("weights.pnn")
    with packaged_weights.open("ab") as file:
        file.write(b"tampered")
    output = play("invalid", "--scene", scenes[0], success=False)
    assert "required neural model" in output and "headless complete:" not in output, output
    print("PASS: relocated native scene/world, two logic steps, tampered weights rejected")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--builder", type=Path, required=True)
    parser.add_argument("--player", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--work-dir", type=Path)
    args = parser.parse_args()
    builder = [args.builder.resolve()]
    if args.builder.suffix == ".dll":
        builder.insert(0, "dotnet")
    if args.work_dir:
        args.work_dir.mkdir(parents=True)
        verify(args.work_dir.resolve(), builder, args.player.resolve(), args.model.resolve())
    else:
        with tempfile.TemporaryDirectory(prefix="primal-neural-player-") as temporary:
            verify(Path(temporary), builder, args.player.resolve(), args.model.resolve())
