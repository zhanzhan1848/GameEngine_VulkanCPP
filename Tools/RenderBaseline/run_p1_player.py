#!/usr/bin/env python3
"""Run the existing World GI Player gates with opt-in P1 ownership observations."""

from __future__ import annotations

import argparse
from collections import Counter
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

if __package__:
    from . import run_p1_native as native
    from .run_p1_stress import FAILURE, SC_BYTES, POOL_BYTES, SC_INDIRECT, WARMUP, STEPS, cycle_case, rollback_summary
else:
    import run_p1_native as native
    from run_p1_stress import FAILURE, SC_BYTES, POOL_BYTES, SC_INDIRECT, WARMUP, STEPS, cycle_case, rollback_summary

DYNAMIC_GI = native.ROOT / "Testing/DynamicGI"
SCRIPTS = {"lights": "player_graph_lights.py", "room": "player_bounce_room.py", "door": "player_door_response.py"}
POSES = ("onscreen", "offscreen", "sealed", "panel")
ENTRIES = ("internal", "external")
FRAMES = {"lights": 6, "room": 40, "door": 115}
EVENTS = ("initialized", "first_completed", "before_shutdown", "drained")
API = {"vulkan": "Vulkan", "metal": "Metal", "d3d12": "D3D12"}


# DllMain and several RHI probes use the error channel even for routine
# tracing. Recognize only known instrumentation or documented optional
# fallbacks. Check the actual payload for device/validation failures first.
PROBE = re.compile(
    r"Library is being (?:un)?loaded\.|Memory leak check (?:enabled|completed)\.|"
    r"\[\d+/t=\d+\]|\d+|(?:kernel|fragment|vertex)Main|"
    r"\[(?:TEXBIND|BIND\d+BIG|DDGI_ALLOC|DDGI_EXEC|DDGI_IRR|BLUR_USE|BLUR_P\d|FUSION_\w+|SHADOW_TEX|"
    r"SDF_INIT|SDF_VOX|ProbeSpheres|SC-DIAG|SC_P\d|Mode\d+|GATHER_CB|BLACK_TEX|RG-TSdbg)\] .*|"
    r"\[MetalBuffer\] (?:Tracked buf opts=|updateDataImpl used ).*|\[MetalTexture\] UAV texture tracked:.*|"
    r"\[MetalBarrier\] Compute memoryBarrier.*|\[MetalDevice\] RM addr=.* registered buffer .*|"
    r"\[LumenDDGI\] (?:Dumped resolved source|RaySampleMode =|ProbePositionBuffer filled:).*|"
    r"\[SurfaceCache\] .+ card-view capture ENABLED .*|\[GIGather\] path = .*|"
    r"\[TAA\] depth reprojection active .*|\[SSR\] (?:Execute frame=|AddSSRPass first call|LoadShader ).*|"
    r"\[MetalShader\] Available functions:")
OPTIONAL_METAL = re.compile(
    r"\[MetalCore\] (?:shader::initialize failed; continuing without legacy engine shaders\.|"
    r"(?:fx|prepass|taa|ssgi)::initialize failed; pass disabled\. \(shader blob missing function or PSO descriptor invalid\))|"
    r"\[MetalTAA\] create_pipeline: missing shader \(vs=NULL fs=NULL\)|"
    r"\[MetalSSAO\] pipeline state unavailable; SSAO pass disabled\.|"
    r"\[PlanarReflection\] Failed to open Engine/Graphics/Metal/shaders/MirrorComposite\.metal|"
    r"\[StandardRenderPipeline\] PlanarReflection init failed — mirror disabled|"
    r"\[TAA\] depth reprojection inactive —|prevDepth invalid|; using velocity fallback|"
    r"\[MetalShader\] Failed to find entry point: ssr_(?:trace|composite)|"
    r"\[SSR\] (?:Shader empty: SSRTemporal(?: \(path=Engine/Graphics/Metal/shaders/SSRTemporal.metal\))?|"
    r"Shader compilation failed — aborting pipeline creation \(will not retry this session\)|"
    r"Execute abort: trace pipeline INVALID)|"
    r"\[MetalDescSet\] UPDATE SKIP: write binding=[67] type=8 — no match in layout bindings:|"
    r"\[PIPELINE_DIAG\] FRAGMENT shader is NULL! handle=4294967295|"
    r"\[MetalCommandBuffer\] Dispatch skipped — zero threadgroups \(0,1,1\)")


def inspect_diagnostics(log: str, backend: str) -> tuple[dict, list[str]]:
    probes, optional, failures = Counter(), Counter(), Counter()
    lines = log.splitlines()
    for index, line in enumerate(lines):
        engine = re.match(r"\[PRIMAL:ERROR\]\[(Engine|RHI|Render)\]\s*(.*)", line)
        message = engine[2].strip() if engine else line
        if (FAILURE.search(message) or re.search(r"\[WorldLights\] in-flight slot|rendering failed|"
                r"Graphics submission or lifetime tracking failed|segmentation fault|double-free|"
                r"validation failed|Detected GPU crash|DXGI_ERROR_\w+|MetalFenceTimeout", message, re.I)):
            failures[message] += 1
        elif backend == "vulkan" and "[Vulkan validation] WARN:" in message and not engine:
            optional[message.split("[Vulkan validation] ", 1)[1]] += 1
        elif engine:
            if (backend == "metal" and message == "[MetalShader] Failed to create library from binary: Invalid library file"
                    and index + 1 < len(lines) and "[MetalShader] Compiling from source..." in lines[index + 1]):
                probes["MSL source retry"] += 1
            elif backend == "metal" and OPTIONAL_METAL.fullmatch(message):
                optional[message] += 1
            elif not message or (PROBE.fullmatch(message) and not re.search(
                    r"\b(fail\w*|abort\w*|invalid|missing|timeout)\b", message, re.I)):
                probes[message.partition(" ")[0] if message.startswith("[") else "trace fragments"] += 1
            else:
                failures[message] += 1
    return ({"trace_counts": dict(probes), "other_diagnostics": dict(optional)},
            [f"{count}x {message}" for message, count in failures.items()])


def audit_player_log(path: Path, backend: str, case: str, entry: str, suite: str, cycles: int = 0) -> dict:
    log = path.read_text(encoding="utf-8", errors="replace")
    diagnostics, unmet = inspect_diagnostics(log, backend)
    adapters = re.findall(r"\[P1PlayerDevice\] hardware=1 adapter=([^\r\n]+)", log)
    adapter = adapters[0].strip() if len(adapters) == 1 else ""
    if not adapter or log.count("[P1PlayerDevice]") != 1:
        unmet.append("missing or ambiguous Player hardware identity")
    if backend == "d3d12" and not native.d3d12_validation_complete(log):
        unmet.append("missing D3D12 hardware validation or incomplete InfoQueue")
    if cycles and (case != "both" or suite != "room" or cycles != 20):
        raise ValueError("cycling requires 20 combined-policy room rounds")
    frames = FRAMES[suite] + (WARMUP + STEPS * cycles if cycles else 0)
    markers = [f"[player] active RHI backend={backend}", f"[player] world GI ready: {API[backend]} deferred,",
               f"[player] record summary: frames=2 rendered={frames} " if suite == "room" else
               f"[player] dryrun complete: {frames} frames"]
    if backend == "vulkan":
        markers.append("Initialized with validation layers enabled")
    if suite != "lights":
        markers.append("[WorldBounceReference] grid=30x17 cosine_samples=256 ")
    unmet.extend("missing " + marker for marker in markers if marker not in log)
    lines = re.findall(r"\[P1Player\] ([^\r\n]+)", log)
    expected_events = [(EVENTS[0], 0), (EVENTS[1], 1)]
    expected_events.extend(("switch_completed", WARMUP + index + 1) for index in range(STEPS * cycles))
    expected_events.extend((event, frames) for event in EVENTS[2:])
    if len(lines) != len(expected_events):
        unmet.append("incomplete or duplicated P1 Player evidence")
    generation = 0
    observations = {}
    fallback = None
    peaks = {"sc": 0, "nanite": 0}
    switches = []
    for text, (event, frame) in zip(lines, expected_events):
        step = (frame - WARMUP - 1) % STEPS if event == "switch_completed" else None
        sc, nanite = native.CASES[cycle_case(step) if cycles else case]
        fields = re.findall(r"(\w+)=([^\s]+)", text)
        row = dict(fields)
        if len(fields) != len(row) or row.get("event") != event or row.get("entry") != ("none" if not frame else entry):
            unmet.append(f"unexpected {entry} {event} receipt")
        row = {k: int(v) if re.fullmatch(r"[0-9]+", v) else v for k, v in fields if k not in ("entry", "event")}
        expected = dict(frame=frame, submitted=frame, completed=frame, failed=0, sc_requested=int(sc),
                        nanite_requested=int(nanite), nanite_effective=int(nanite))
        unmet.extend(f"{event}: expected {k}={v}" for k, v in expected.items() if row.get(k) != v)
        if row.get("sc_effective") not in (0, 1) or row["sc_effective"] > int(sc):
            unmet.append(f"{event}: invalid SC switch")
        if fallback is None:
            fallback = sc and row.get("sc_effective") == 0
            if backend == "metal" and sc and not fallback:
                unmet.append("Metal incorrectly claimed SC deferral")
            if fallback and "[P1] sc_on_demand requested=1 effective=0 atlas_ledger_live=6 " not in log:
                unmet.append("no explicit legacy SC fallback")
        if cycles:
            if step in (4, 10):
                generation += 1
            # The manager is destroyed by the final shutdown. Its last
            # independent counter is sampled immediately before that call.
            if event != "drained" and row.get("pool_generation") != generation:
                unmet.append(f"{event} frame {frame}: wrong Nanite pool generation")
            base = observations.get("initialized", row).get("scale_ppm")
            if type(base) is not int or not base or row.get("scale_ppm") != (round(.75 * base) if step == 6 else base):
                unmet.append(f"{event} frame {frame}: wrong render scale")
            if row.get("debug_view") != (SC_INDIRECT if step in (0, 2) else 0):
                unmet.append(f"{event} frame {frame}: wrong diagnostic")
        if row.get("sc_effective") != int(sc and not fallback and step != 6):
            unmet.append(f"{event}: SC policy changed mid-run")
        for owner, size, count in (("sc", SC_BYTES, 6), ("nanite", POOL_BYTES, 1)):
            keys = tuple(owner + "_" + key for key in
                         ("live", "bytes", "retiring", "retiring_bytes", "peak_bytes", "failures"))
            try:
                native._check_counts(row, keys, event)
            except ValueError as exc:
                unmet.append(str(exc))
                continue
            live, used, retiring, pending, peak, failures = (row[k] for k in keys)
            if retiring or pending or failures or peak < max(used, peaks[owner]):
                unmet.append(f"{event}: {owner} failed, not drained or inconsistent peak")
            peaks[owner] = peak
            # A WorldLights diagnostic can require the whole atlas group even
            # with SC deferral enabled. A fallback must retain all six.
            if event == "drained" or (owner == "nanite" and nanite) or (owner == "sc" and step == 6):
                allowed = (0,)
            elif owner == "sc" and row.get("sc_effective"):
                allowed = (0,) if event == "initialized" else (count,) if step in (0, 2) else (0, count)
            else:
                allowed = (count,)
            if live not in allowed or used != (size if live else 0) or (owner == "nanite" and nanite and peak and (not cycles or frame < WARMUP + 5)):
                unmet.append(f"unexpected {owner} allocation at {event}")
        if step is not None:
            switches.append(row)
        else:
            observations[event] = row
    if cycles:
        # Offscreen Player waits on every submission. Only the Sponza host
        # can establish cross-frame in-flight overlap.
        observations["completed_switches"] = switches
        if peaks["nanite"] != POOL_BYTES or peaks["sc"] != SC_BYTES:
            unmet.append("synchronous owner peak is not exactly one generation")
        if fallback and backend != "metal":
            unmet.append("SC fallback cannot verify independent policy changes on this backend")
        if not unmet:
            observations["rollback"] = rollback_summary(switches)
    return {"entry": entry, "adapter": adapter, "sc_fallback": fallback, "snapshots": observations, "diagnostics": diagnostics,
            "log": str(path), "log_sha256": native.digest(path), "unmet": unmet}


def read_player_log(path: Path, backend: str, case: str, entry: str, suite: str) -> dict:
    result = audit_player_log(path, backend, case, entry, suite)
    if result["unmet"]:
        raise ValueError(f"{path}: " + " | ".join(result["unmet"]))
    return result


def package_hashes(root: Path, suites) -> dict:
    result = {}
    for suite in suites:
        if suite == "lights":
            continue
        folder = root / "door" if suite == "door" else root
        reference = folder / "reference.json"
        result[reference.relative_to(root).as_posix()] = native.digest(reference)
        for pose in (("offscreen",) if suite == "door" else POSES):
            world = folder / (pose + "-world")
            if not (world / "project.primalworld").is_file():
                raise ValueError(f"missing portable package {world}")
            for file in sorted(world.rglob("*")):
                if file.is_file():
                    result[file.relative_to(root).as_posix()] = native.digest(file)
    return result


def clean_environment() -> dict:
    return {k: v for k, v in os.environ.items()
            if not k.startswith(("PRIMAL_", "LUMEN_COMPARE_", "RHI_TEST_", "DDGI_", "SPGI_", "GI_",
                                 "SPONZA_", "SC_", "FROXEL", "SSR", "SDF_", "OFFLINE_SDF_"))}


def prepare_packages(args: argparse.Namespace, suites) -> dict:
    """Use the same layout as the windows-parity dynamic-gi-room-inputs artifact."""
    root = args.out / "inputs"
    if args.rooms:
        for relative in package_hashes(args.rooms, suites):
            target = root / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(args.rooms / relative, target)
    elif args.exporter:
        for suite in suites:
            if suite == "lights":
                continue
            folder = root / "door" if suite == "door" else root
            with (args.out / (suite + "-export.log")).open("wb") as stream:
                subprocess.run([sys.executable, str(DYNAMIC_GI / SCRIPTS[suite]), str(folder),
                                "--exporter", str(args.exporter)], cwd=native.ROOT,
                               env={**clean_environment(), "PYTHONUTF8": "1"},
                               stdout=stream, stderr=subprocess.STDOUT, check=True)
    result = package_hashes(root, suites)
    if args.rooms and result != package_hashes(args.rooms, suites):
        raise ValueError("input copy changed the portable packages")
    return result


def jobs(args: argparse.Namespace):
    for name in native.CASES if args.case == "all" else [args.case]:
        for suite in SCRIPTS if args.suite == "all" else [args.suite]:
            # player_graph_lights.verify is intrinsically a paired check.
            for entry in (["paired"] if suite == "lights" else ENTRIES if args.entry == "all" else [args.entry]):
                yield name, suite, entry


def rerun(args: argparse.Namespace, name: str, suite: str, entry: str) -> list[str]:
    command = [sys.executable, str(Path(__file__).resolve()), "--binary", str(args.binary),
               "--backend", args.backend, "--shader-root", str(args.shader_root), "--case", name,
               "--suite", suite, "--entry", "all" if entry == "paired" else entry,
               "--out", str(args.out) + f"-rerun-{name}-{suite}-{entry}"]
    if args.room_cycles and name in ("all", "both") and suite in ("all", "room"):
        command += ["--room-cycles", str(args.room_cycles)]
    if suite != "lights":
        command += ["--rooms", str(args.out / "inputs")]
    return command


def run_gate(args: argparse.Namespace, name: str, suite: str, entry: str) -> dict:
    cycles = args.room_cycles if suite == "room" and name == "both" else 0
    label = f"{name}-{suite}-{entry}"
    directory = args.out / label
    directory.mkdir()
    inputs = args.out / "inputs"
    command = [sys.executable, str(DYNAMIC_GI / SCRIPTS[suite])]
    sc, nanite = native.CASES[name]
    settings = dict(PRIMAL_P1_PLAYER="1", PRIMAL_P1_SC=str(int(sc)), PRIMAL_P1_NANITE=str(int(nanite)),
                    PRIMAL_SHADER_ROOT=str(args.shader_root), PYTHONUTF8="1")
    if args.backend == "d3d12":
        settings.update(PRIMAL_D3D12_VALIDATION="1", PRIMAL_D3D12_ERROR_LOG="1", PRIMAL_P1_D3D12_EXACT_NANITE="1",
                        PRIMAL_P1_D3D12_TWIN_AUDIT="1")
        if name == "A" and suite == "room":
            settings.update(PRIMAL_D3D12_UPLOAD_TRACE="1", PRIMAL_D3D12_FRAME_TRACE="1")
    if suite == "lights":
        command += [str(args.binary), "--evidence", str(directory / "lights")]
    else:
        settings.update(PRIMAL_TEST_PLAYER_GRAPH_ENTRY=entry, PRIMAL_GI_VIS_DIVISOR="4", PRIMAL_SC_RADIOSITY_STRIDE="4")
        base = inputs if suite == "room" else inputs / "door"
        command += [str(base), "--player", str(args.binary), "--run-name", label]
        if suite == "room":
            command += ["--bounce-samples", "256", "--spacing", "64"]
            if cycles:
                command += ["--p1-room-cycles", str(cycles)]
    command += ["--backend", args.backend]
    result = {"case": name, "suite": suite, "entry": entry, "command": command,
              "environment": settings, "rerun_argv": rerun(args, name, suite, entry),
              "status": "failed", "players": {}, "unmet": []}
    if suite == "lights":
        paths = {f"{package}-{route}": (directory / "lights" / package /
                                         ("render" if route == "internal" else "external"), route)
                 for package in ("mixed", "empty") for route in ENTRIES}
    elif suite == "room":
        paths = {pose: (inputs / (pose + "-" + label), entry) for pose in POSES}
    else:
        paths = {"door": (inputs / "door" / label, entry)}
    output, errors = directory / "result.json", directory / "stderr.log"
    try:
        # The source scripts own their per-Player timeouts and quality gates.
        with output.open("wb") as stdout, errors.open("wb") as stderr:
            p = subprocess.run(command, cwd=native.ROOT, env={**clean_environment(), **settings},
                               stdout=stdout, stderr=stderr)
        result["returncode"] = p.returncode
        if p.returncode:
            raise ValueError(f"{SCRIPTS[suite]} returned {p.returncode}, see {errors}")
        data = json.loads(output.read_text(encoding="utf-8"))
        if suite == "lights":
            for package in ("mixed", "empty"):
                item = data[package]
                source = directory / "lights" / (package + ".primalrun")
                if (item["package_sha256"] != native.digest(source) or item["compared_entries"] != 2
                        or item["frames"] != [2, 6] or not re.fullmatch("[a-f0-9]{64}", item["snapshot_sha256"])):
                    raise ValueError(f"incomplete {package} light-table evidence")
            result["light_tables"] = {key: {k: data[key][k] for k in ("package_sha256", "snapshot_sha256")}
                                      for key in ("mixed", "empty")}
        elif suite == "room":
            witness = json.loads((inputs / (label + "-measurements.json")).read_text(encoding="utf-8"))
            if data != witness["measured"] or set(data) != set(POSES) or witness["reference"] != json.loads(
                    (inputs / "reference.json").read_text(encoding="utf-8")):
                raise ValueError("missing or inconsistent static room measurements")
            result["measurements"] = data
        else:
            path = inputs / "door" / label
            witness = json.loads((path / "door-response.json").read_text(encoding="utf-8"))
            checks = ("open_before_close", "direct_zero_every_frame", "close_settled_within_32", "reopen_settled_within_32")
            if (data != witness["transitions"] or set(data) != {"close", "reopen"}
                    or [row["frame"] for row in witness["frames"]] != list(range(1, FRAMES[suite] + 1))
                    or not all(witness["checks"].get(key) is True for key in checks)):
                raise ValueError("door gate did not confirm all 115 frames and both transitions")
            result.update(transitions=data, checks=witness["checks"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        result["unmet"].append(str(exc))
    # Inspect every log, even if the original gate exited early. Preserve its
    # failure and list unexecuted routes instead of hiding them behind it.
    for key, (path, route) in paths.items():
        try:
            player = audit_player_log(path / "player.log", args.backend, name, route, suite, cycles)
            result["players"][key] = player
            result["unmet"].extend(f"{key}: {issue}" for issue in player["unmet"])
        except (OSError, ValueError) as exc:
            result["unmet"].append(f"{key}: {exc}")
    states = {r["sc_fallback"] for r in result["players"].values()}
    if len(states) > 1:
        result["unmet"].append("inconsistent SC fallback between players")
    if result["unmet"]:
        result["reason"] = " | ".join(result["unmet"])
    else:
        result["status"] = "fallback_observed" if True in states else "observed"
    if output.exists():
        result["result_sha256"] = native.digest(output)
    native.write_json(directory / "run.json", result)
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", "--player", type=Path, required=True)
    parser.add_argument("--backend", choices=API, required=True)
    parser.add_argument("--out", type=Path, required=True, help="New or empty evidence directory")
    parser.add_argument("--shader-root", type=Path, default=os.environ.get("PRIMAL_SHADER_ROOT"))
    parser.add_argument("--case", choices=[*native.CASES, "all"], default="all")
    parser.add_argument("--suite", choices=[*SCRIPTS, "all"], default="all")
    parser.add_argument("--entry", choices=[*ENTRIES, "all"], default="all",
                        help="Room and door graph route. The light table always verifies both.")
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--rooms", type=Path, help="Existing dynamic-gi-room-inputs directory including door/")
    source.add_argument("--exporter", type=Path, help="PrimalBuild executable for one shared export")
    parser.add_argument("--room-cycles", type=int, choices=(20,), default=0,
                        help="Exercise both switches for 20 rounds before measuring the combined room cases")
    args = parser.parse_args(argv)
    if args.room_cycles and (args.case not in ("both", "all") or args.suite not in ("room", "all")):
        parser.error("--room-cycles requires the combined room cases")
    if args.suite != "lights" and not (args.rooms or args.exporter):
        parser.error("supply --rooms or --exporter for the static and dynamic room gates")
    if args.shader_root is None:
        args.shader_root = args.binary.parent if os.name == "nt" and args.backend == "vulkan" else native.ROOT
    for key in ("binary", "out", "shader_root", "rooms", "exporter"):
        if getattr(args, key) is not None:
            setattr(args, key, getattr(args, key).resolve())
    if args.out.exists() and (not args.out.is_dir() or any(args.out.iterdir())):
        parser.error("--out must be new or empty")
    args.out.mkdir(parents=True, exist_ok=True)
    suites = list(SCRIPTS) if args.suite == "all" else [args.suite]
    report = {"phase": "P1", "scope": "native_player_world_gi", "backend": args.backend, "room_cycles": args.room_cycles,
              "p1_signed_off": False, "performance": "unmeasured", "physical_release": "unmeasured",
              "rerun_argv": rerun(args, args.case, args.suite, args.entry), "runs": {}, "status": "failed"}
    try:
        report.update(native.source_status())
        report["binary_sha256"] = native.digest(args.binary)
        report["engine_libraries"] = {p.name: native.digest(p) for p in args.binary.parent.iterdir()
                                      if p.name.lower() in ("enginedll.dll", "primalengine.dll", "libenginedll.dylib",
                                                            "libprimalengine.dylib", "libenginedll.so")}
        if args.backend == "d3d12":
            shaders = {file.relative_to(args.shader_root).as_posix(): native.digest(file) for file in
                       sorted((args.shader_root / "EngineTest/shaders/d3d12").rglob("*.cso"))}
        else:
            shaders = native.shader_inputs(args.shader_root, args.backend)
        if not shaders:
            raise ValueError(f"no {args.backend} shader inputs found under {args.shader_root}")
        native.write_json(args.out / "shader-inputs.json", shaders)
        report["shader_inputs_sha256"] = native.digest(args.out / "shader-inputs.json")
        report["gate_sha256"] = {script: native.digest(DYNAMIC_GI / script) for script in SCRIPTS.values()}
        if args.exporter and args.suite != "lights":
            report["exporter_sha256"] = native.digest(args.exporter)
        report["packages"] = prepare_packages(args, suites)
        expected_lights = None
        for name, suite, entry in jobs(args):
            key = f"{name}-{suite}-{entry}"
            run = report["runs"][key] = run_gate(args, name, suite, entry)
            print(key, run["status"], run.get("reason", ""), flush=True)
            native.write_json(args.out / "report.json", report)
            if package_hashes(args.out / "inputs", suites) != report["packages"]:
                raise ValueError(f"{key} changed the shared room inputs")
            if "light_tables" in run:
                if expected_lights is not None and expected_lights != run["light_tables"]:
                    raise ValueError(f"{key} changed a light package or a GPU table compared with the first case")
                expected_lights = run["light_tables"]
        adapters = {p["adapter"] for run in report["runs"].values() for p in run["players"].values()}
        if len(adapters) != 1 or not all(adapters):
            raise ValueError("inconsistent or absent Player adapters")
        report["adapter"] = adapters.pop()
        states = {run["status"] for run in report["runs"].values()}
        if states and states <= {"observed", "fallback_observed"}:
            report["status"] = "fallback_observed" if "fallback_observed" in states else "observed"
    except (ValueError, OSError, subprocess.CalledProcessError) as exc:
        report["reason"] = str(exc)
        print(str(exc), file=sys.stderr)
    native.write_json(args.out / "report.json", report)
    return 0 if report["status"] in ("observed", "fallback_observed") else 1


if __name__ == "__main__":
    sys.exit(main())
