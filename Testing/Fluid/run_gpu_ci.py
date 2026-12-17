"""Run and report the engine's CPU/GPU fluid comparison on a classified graphics adapter."""
import argparse
import csv
import hashlib
import html
import json
import math
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
BACKENDS = ("D3D12", "Vulkan", "Metal", "Dawn")
ADAPTER_POLICIES = {
    "hardware": {backend: ("hardware",) for backend in BACKENDS},
    "metal-hosted": {"Metal": ("hardware", "virtual")},
    "software": {"Vulkan": ("software",)},
}
CASES = ("water-release", "explosion", "explosion-trails", "explosion-cluster",
         "fountain", "ocean", "coupled", "dam-break")
METRICS = ("positionRmsM", "maxM", "oceanNormalMax", "oceanVelocityMaxMps", "centerMaxM",
           "massRel", "densityL1Rel", "opticalL1Rel", "sphereM", "impulseResidualNs",
           "cpuP50ms", "cpuP95ms", "gpuP50ms", "gpuP95ms")
FIELDS = ("frames", "count", "cells") + METRICS
CASE_LINE = re.compile(r'^\[FluidEffects\] case=(\S+) device="(.+)"\s+(frames=.+)$')


def read_measurements(log, backend, frames, adapter_policy="hardware"):
    rows = {}
    devices = set()
    rhi_markers = []
    adapters = []
    errors = []
    for line in log:
        line = line.strip()
        if line.startswith("[FluidTest] "):
            rhi_markers.append(line.split(" ", 1)[1])
        elif line.startswith("[FluidEffects] adapter="):
            adapters.append(line.split("=", 1)[1])
        elif line.startswith("[FluidEffects] case="):
            try:
                match = CASE_LINE.fullmatch(line)
                if not match:
                    raise ValueError("malformed case record")
                case, device, values = match.groups()
                if case not in CASES or case in rows:
                    raise ValueError(f"unexpected or duplicate case {case!r}")
                attrs = {}
                for token in values.split():
                    k, v = token.split("=", 1)
                    if k in attrs:
                        raise ValueError(f"{case}: duplicate {k}")
                    attrs[k] = v
                for k in FIELDS:
                    if k not in attrs:
                        raise ValueError(f"{case}: missing {k}")
                    value = float(attrs[k]) if k in METRICS else int(attrs[k])
                    if not math.isfinite(value) or value < 0:
                        raise ValueError(f"{case}: invalid {k}")
                if int(attrs["frames"]) != frames:
                    raise ValueError(f"{case}: measured {attrs['frames']} frames, requested {frames}")
                sample_field = "cells" if case.startswith("explosion") else "count"
                if int(attrs[sample_field]) == 0:
                    raise ValueError(f"{case}: empty {sample_field}")
                for side in ("cpu", "gpu"):
                    if float(attrs[side + "P95ms"]) < float(attrs[side + "P50ms"]):
                        raise ValueError(f"{case}: inconsistent {side} timing quantiles")
                rows[case] = {"case": case, "device": device, **{k: attrs[k] for k in FIELDS}}
                devices.add(device)
            except (ValueError, OverflowError) as error:
                errors.append(str(error))

    expected_marker = "Dawn/WebGPU" if backend == "Dawn" else backend
    if rhi_markers != [expected_marker]:
        errors.append(f"expected one {expected_marker} execution; observed {rhi_markers}")
    allowed = ADAPTER_POLICIES[adapter_policy].get(backend, ())
    if len(adapters) != 1 or adapters[0] not in allowed:
        errors.append(f"{backend} adapter policy {adapter_policy}: expected one of {allowed}; observed {adapters}")
    if len(devices) > 1:
        errors.append("adapter changed between scenes")
    missing = [case for case in CASES if case not in rows]
    if missing:
        errors.append("missing cases: " + ", ".join(missing))
    return [rows[case] for case in CASES if case in rows], adapters, errors


def md_value(value):
    return html.escape(str(value)).replace("|", "&#124;").replace("\n", " ").replace("\r", " ")


def write_reports(output, meta, rows):
    (output / "metadata.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    with (output / "measurements.csv").open("w", newline="", encoding="utf-8") as csv_file:
        run_fields = ("status", "commit", "backend", "adapter_policy", "adapter")
        fields = [*run_fields, "case", "device", *FIELDS]
        writer = csv.DictWriter(csv_file, fieldnames=fields)
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, **{k: meta[k] for k in run_fields}})

    lines = [f"### Fluid CPU/GPU · {meta['backend']} · {meta['status']}", "",
             f"Adapter policy <code>{md_value(meta['adapter_policy'])}</code>, "
             f"observed adapter <code>{md_value(meta['adapter'])}</code>.", "",
             f"Commit <code>{md_value(meta['commit'])}</code> on <code>{md_value(meta['runner'])}</code>, "
             f"requested {meta['frames']} frames per scene. Timings include simulation, GPU readback and sampling.",
             ""]
    if rows:
        lines.extend([f"Observed device <code>{md_value(rows[0]['device'])}</code>.", "",
                      "| Scene | CPU P50 / P95 ms | GPU P50 / P95 ms | Position RMS / max m | "
                      "Optical L1 (relative) | Sphere max m | Impulse residual N·s |",
                      "|---|---:|---:|---:|---:|---:|---:|"])
        for r in rows:
            lines.append("| {case} | {cpuP50ms} / {cpuP95ms} | {gpuP50ms} / {gpuP95ms} | "
                         "{positionRmsM} / {maxM} | {opticalL1Rel} | {sphereM} | {impulseResidualNs} |".format(**r))
    if meta["errors"]:
        lines.append("")
        lines.extend("- <code>" + md_value(error) + "</code>" for error in meta["errors"])
    report = "\n".join(lines) + "\n"
    (output / "report.md").write_text(report, encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as target:
            target.write(report + "\n")


def run(binary, backend, frames, output, timeout, adapter_policy="hardware"):
    output.mkdir(parents=True, exist_ok=True)
    # All four files belong to this invocation, even when launch fails. Dedicated
    # per-run output directories also preserve evidence if CI interrupts a job.
    for filename in ("metadata.json", "measurements.csv", "report.md"):
        target = output / filename
        if target.exists():
            target.unlink()
    binary = binary.resolve()
    meta = {"backend": backend, "adapter_policy": adapter_policy, "frames": frames, "runner": os.environ.get("RUNNER_NAME") or platform.node(),
            "os": platform.platform(), "architecture": platform.machine(), "commit": None,
            "binary": str(binary), "binary_sha256": None, "returncode": None, "errors": []}
    log_path = output / "run.log"
    start = time.monotonic()
    with log_path.open("wb") as log:
        try:
            meta["commit"] = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
            digest = hashlib.sha256()
            with binary.open("rb") as executable:
                for chunk in iter(lambda: executable.read(1024 * 1024), b""):
                    digest.update(chunk)
            meta["binary_sha256"] = digest.hexdigest()
            env = os.environ.copy()
            env.pop("PRIMAL_FLUID_TEST_CASE", None)
            # ShaderRegistry resolves this build's generated assets and checkout.
            env.pop("PRIMAL_SHADER_ROOT", None)
            env.update(PRIMAL_FLUID_TEST_RHI=backend, PRIMAL_FLUID_TEST_FRAMES=str(frames))
            print(f"Running {backend}: {len(CASES)} fluid scenes, {frames} frames per scene", flush=True)
            result = subprocess.run([str(binary)], cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT,
                                    timeout=timeout)
            meta["returncode"] = result.returncode
            if result.returncode:
                meta["errors"].append(f"test executable exited with {result.returncode}")
        except (OSError, subprocess.SubprocessError) as error:
            meta["errors"].append(str(error))
            log.write(("\n[fluid-ci] " + str(error) + "\n").encode("utf-8", errors="replace"))
    meta["wall_seconds"] = round(time.monotonic() - start, 3)
    with log_path.open(encoding="utf-8", errors="replace") as log:
        rows, adapters, errors = read_measurements(log, backend, frames, adapter_policy)
    meta["adapter"] = adapters[0] if len(adapters) == 1 else "unverified"
    meta["adapter_observations"] = adapters
    meta["devices"] = sorted({row["device"] for row in rows})
    meta["errors"].extend(errors)
    meta["status"] = "FAIL" if meta["errors"] else "PASS"
    write_reports(output, meta, rows)
    print(f"{meta['status']}: {len(rows)}/{len(CASES)} scene records; {output / 'report.md'}")
    return 1 if meta["errors"] else 0


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--binary", type=Path, required=True)
    cli.add_argument("--backend", choices=BACKENDS, required=True)
    cli.add_argument("--adapter-policy", choices=ADAPTER_POLICIES, default="hardware",
                     help="hardware on any backend, hosted Metal with a hardware or virtual adapter, or software Vulkan")
    cli.add_argument("--frames", type=int, default=65)
    cli.add_argument("--output", type=Path, required=True)
    cli.add_argument("--timeout", type=int, default=1800, help="timeout in seconds")
    args = cli.parse_args()
    if not 2 <= args.frames <= 1800 or args.timeout < 1:
        cli.error("frames must be in 2..1800 and timeout must be positive")
    if args.backend not in ADAPTER_POLICIES[args.adapter_policy]:
        cli.error(f"adapter policy {args.adapter_policy} does not support {args.backend}")
    sys.exit(run(args.binary, args.backend, args.frames, args.output, args.timeout, args.adapter_policy))
