"""Run the frozen P4.3 large-world Vulkan timing windows in separate processes.

From the implementation checkout:
    python3 -B Testing/DynamicGI/p4_compare.py WORLD OUT --binary VK_SPONZA --seed SEED
Resume with the same arguments. Each completed window is immutable. A failed
process gets its own directory and can be retried without splicing frame ranges.
"""
import argparse
import json
from pathlib import Path
import subprocess
import time

if __package__:
    from . import p4_baseline as baseline
else:
    import p4_baseline as baseline

bench = baseline.bench
FIXTURES = bench.ROOT / "Tools/RenderBaseline/fixtures"
ORDER = ("aa1", "aa2", "r1a1", "r1b1", "r1b2", "r1a2", "r2a1", "r2b1", "r2b2", "r2a2")


def write(path, data):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, indent=2) + "\n")
    temp.replace(path)


def inputs(args):
    world = json.loads((FIXTURES / "p4_world.json").read_text())
    targets = FIXTURES / world["targets"]
    frozen = json.loads(targets.read_text())
    if (bench.digest(targets) != world["targets_sha256"]
            or bench.digest(args.scene / "rooms.bin") != world["scene"]["geometry_sha256"]
            or bench.digest(args.scene / "rooms.gltf") != world["scene"]["gltf_sha256"]):
        raise ValueError("P4.0 target list or world geometry changed")
    plan = dict(binary_sha256=bench.digest(args.binary), model_sha256=bench.digest(args.scene / "rooms.model"),
                sdf_sha256=bench.digest(args.scene / "rooms.sdf.cache"), targets_sha256=bench.digest(targets),
                frozen=frozen, order=ORDER, A="wlg1", B="wlg2", profile="frame")
    manifest = args.output / "plan.json"
    if manifest.exists() and json.loads(manifest.read_text()) != json.loads(json.dumps(plan)):
        raise ValueError("use a new output directory for different inputs")
    cases = {}
    for key, target in frozen["targets"].items():
        folder = args.output / key
        case = baseline.p4_trajectory.prepare_case(args.seed, baseline.CASES[key], folder, frozen["frames"])
        if (case["trajectory_sha256"] != target["trajectory_sha256"] or
                case["seed_sha256"] != frozen["seed_sha256"]):
            raise ValueError(f"unfrozen inputs for {key}")
        write(folder / "trajectory.json", case)
        cases[key] = case
    write(manifest, plan)
    return frozen, cases


def measure(args, case, pages, capacity, name, directory):
    candidate = "b" in name
    path = "wlg2" if candidate else "wlg1"
    command = [str(directory), "--binary", str(args.binary), "--scene", str(args.scene),
               "--lights", case["lights"], "--light-trajectory", case["trajectory"],
               "--mode", "256", "--spacing", "64", "--fixed-gi-scale", "1",
               "--profile", "frame", "--light-grid", "on", "--shadow-pages", str(pages),
               "--cell-capacity", str(capacity), "--trajectory-timeout", str(args.timeout),
               "--frames", str(len(case["record_fnv64"])), "--present-timing"]
    if candidate:
        command.append("--wlg2")
    print(time.strftime("%F %T"), "start", case["id"], directory.name, path, flush=True)
    bench.main(command)
    item = baseline.observe(directory, case, path, pages, capacity)
    rows = [json.loads(line) for line in (directory / "lights.jsonl").read_text().splitlines()]
    for row in rows:
        if not 120 <= row["frame"] < 720:
            continue
        if row["capacity"] != capacity or (candidate and
                (row["meta_bytes"] != 112 or row["snapshot"] != row["revision"])):
            raise ValueError(f"wrong capacity or main-table metadata at {row['frame']}")
    item.update(directory=directory.name, label=name)
    write(directory / "observation.json", item)
    print(time.strftime("%F %T"), "done", case["id"], directory.name, item["present_status"],
          "build+upload", item["host"]["cpu_ms"]["build_plus_upload"]["p95"],
          "gpu", item["gpu_ms"]["FrameCommandBuffer"]["p95"], flush=True)
    return item


def run(args):
    frozen, cases = inputs(args)
    for key, case in cases.items():
        folder = args.output / key
        pages = frozen["targets"][key]["shadow_pages"]
        for name in ORDER:
            selected = folder / (name + ".json")
            if selected.exists():
                continue
            for attempt in range(1, args.attempts + 1):
                directory = folder / (name if attempt == 1 else f"{name}-try{attempt}")
                if directory.exists():
                    continue
                try:
                    item = measure(args, case, pages, frozen["cell_capacity"], name, directory)
                except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
                    log = directory / "render.log"
                    progress = baseline.progress(log.read_text(errors="replace")) if log.exists() else {}
                    write(folder / (directory.name + "-failed.json"), dict(error=str(exc), **progress))
                    print(time.strftime("%F %T"), key, name, "invalid", exc, flush=True)
                    continue
                # Keep all intervals, including stalls. Retry only incomplete
                # measurements or known overlapping renderer processes.
                if (item["present_status"] == "invalid_sample" or item["other_processes"]) and attempt < args.attempts:
                    continue
                write(selected, item)
                break
            if not selected.exists():
                raise SystemExit(f"No complete window for {key}/{name}. Inspect the retained logs.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("scene", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--seed", type=Path, required=True)
    parser.add_argument("--timeout", type=int, default=4800, help="seconds per renderer process")
    parser.add_argument("--attempts", type=int, default=2, help="whole-window attempts for missing or invalid data")
    run(parser.parse_args())
