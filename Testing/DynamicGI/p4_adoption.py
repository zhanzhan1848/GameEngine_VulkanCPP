"""Evaluate the frozen P4.3 timing series. Run p4_adoption.py OUT after p4_compare.py.

Times are milliseconds. This report decides the four-trajectory performance
condition only. Physical present, other devices and common V5 checks stay separate.
"""
import argparse
import json
from pathlib import Path

if __package__:
    from .p4_compare import ORDER, FIXTURES, baseline, bench, write
else:
    from p4_compare import ORDER, FIXTURES, baseline, bench, write


def window_values(item):
    pan = item["phases"]["translate"]
    return dict(cpu=item["host"]["cpu_ms"]["build_plus_upload"]["p95"],
                gpu=item["gpu_ms"]["FrameCommandBuffer"]["p95"],
                frame_cpu=item["frame_cpu_ms"]["p95"],
                present=item["present_ms"]["p95"] if item["present_ms"] else None,
                pan_cpu=pan["host"]["cpu_ms"]["build_plus_upload"]["p95"],
                pan_gpu=pan["gpu_ms"]["p95"])


def compare_metric(aa, abba):
    if None in aa + abba:
        return None
    a = (abba[0] + abba[3]) / 2
    b = (abba[1] + abba[2]) / 2
    return dict(a_ms=a, b_ms=b, aa_ms=abs(aa[0]-aa[1]), gain_ms=a-b,
                gain_pct=100*(a-b)/a if a else None, worst_ms=max(abba),
                worst_position=("A1", "B1", "B2", "A2")[abba.index(max(abba))])


def compare_round(aa, abba):
    result = {key: compare_metric([row[key] for row in aa], [row[key] for row in abba]) for key in aa[0]}
    cpu, gpu, pan = result["cpu"], result["gpu"], result["pan_gpu"]
    result["cpu_benefit"] = cpu["gain_ms"] >= .20 * cpu["a_ms"] and cpu["gain_ms"] > cpu["aa_ms"]
    result["gpu_benefit"] = gpu["gain_ms"] >= .10 * gpu["a_ms"] and gpu["gain_ms"] > gpu["aa_ms"]
    result["gpu_guard"] = -gpu["gain_ms"] <= max(.015 * gpu["a_ms"], gpu["aa_ms"])
    result["cpu_guard"] = -cpu["gain_ms"] <= max(.25, cpu["aa_ms"])
    result["pan_cpu_guard"] = result["pan_cpu"]["b_ms"] <= .25
    result["pan_gpu_guard"] = -pan["gain_ms"] <= max(.015 * pan["a_ms"], pan["aa_ms"])
    return result


def verdict(rounds):
    cpu = all(r["cpu_benefit"] and r["gpu_guard"] for r in rounds)
    gpu = all(r["gpu_benefit"] and r["cpu_guard"] for r in rounds)
    pan = all(r["pan_cpu_guard"] and r["pan_gpu_guard"] for r in rounds)
    return dict(cpu_route=cpu, gpu_route=gpu, pan_guard=pan, qualifies=(cpu or gpu) and pan)


def upload_stats(rows):
    full = [r["upload_ns"] / 1e6 for r in rows if r["written"] == r["grid_bytes"]]
    partial = sum(0 < r["written"] < r["grid_bytes"] for r in rows)
    return dict(full=len(full), partial=partial, no_write=len(rows)-len(full)-partial,
                full_upload_ms=bench.distribution(full) if full else None,
                grid_bytes_written=sum(r["written"] for r in rows),
                main_bytes_written=sum(r["table_bytes"]+r["meta_bytes"] for r in rows),
                peak_requested_grid_bytes=max(r["reserved"] for r in rows),
                peak_retired_bytes=max(r["retired_bytes"] for r in rows))


def analyze_case(folder, target, plan):
    items = [json.loads((folder / (label+".json")).read_text()) for label in ORDER]
    identity = items[0]["identity"]
    if (identity["trajectory_sha256"] != target["trajectory_sha256"] or
            any(identity[key] != plan[key] for key in ("binary_sha256", "model_sha256", "sdf_sha256"))):
        raise ValueError(f"{folder.name} has changed inputs")
    windows = {}
    for label, item in zip(ORDER, items):
        if (item["path"] != ("wlg2" if "b" in label else "wlg1") or item["label"] != label
                or item["identity"] != identity or item["other_processes"]):
            raise ValueError(f"{folder.name}/{label} has different bindings, workload or process overlap")
        directory = folder / item["directory"]
        rows = [json.loads(line) for line in (directory / "lights.jsonl").read_text().splitlines()]
        measured = [r for r in rows if 120 <= r["frame"] < 720]
        transitions = {}
        for phase in ("cut", "fast_travel"):
            a, b = baseline.p4_trajectory.PHASES[phase]
            segment = item["phases"][phase]
            transitions[phase] = dict(cpu_p99_ms=segment["host"]["cpu_ms"]["build_plus_upload"]["p99"],
                                      gpu_p99_ms=segment["gpu_ms"]["p99"],
                                      **upload_stats([r for r in measured if a <= r["frame"] < b]))
        windows[label] = dict(directory=item["directory"], path=item["path"], present_status=item["present_status"],
                              p95=window_values(item), uploads=upload_stats(measured), transitions=transitions)
    samples = [w["p95"] for w in windows.values()]
    rounds = [compare_round(samples[:2], samples[i:i+4]) for i in (2, 6)]
    return dict(identity=identity, windows=windows, rounds=rounds, **verdict(rounds))


def analyze(root):
    plan = json.loads((root / "plan.json").read_text())
    freeze = FIXTURES / "p4_targets.json"
    if bench.digest(freeze) != plan["targets_sha256"]:
        raise ValueError("target list changed")
    cases = {}
    for key, target in plan["frozen"]["targets"].items():
        cases[key] = analyze_case(root / key, target, plan)
    result = dict(scope="WLG2 large-world performance only", unit="ms", cases=cases,
                  all_targets_qualify=all(c["qualifies"] for c in cases.values()))
    write(root / "comparison.json", result)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    report = analyze(parser.parse_args().output)
    for key, case in report["cases"].items():
        print(key, "qualifies" if case["qualifies"] else "retain WLG1")
