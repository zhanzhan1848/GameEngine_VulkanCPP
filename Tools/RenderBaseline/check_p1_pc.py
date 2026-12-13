#!/usr/bin/env python3
"""Offline P1 desktop evidence cross-check. Never grants sign-off or changes gates.

Manifest keys map to directories relative to the manifest or absolute paths:
metal-images, vulkan-images, metal-cycles, vulkan-cycles, recovery, ema (instrumented recovery), recreate-A,
recreate-both, legacy-history, discard, metal-shadow, vulkan-wait, player-metal, player-vulkan, win-player (p1-source.json + vulkan/
and d3d12/), win-scene (Vulkan root with sc-release.json + d3d12/), static, moving, sun, optional
repeat-<case>, optional player-world-shaders (legacy CMake comparison), metal-page, vulkan-page, d3d12-page and ci. Each page folder
needs page-draw.log and report.json with backend, adapter, exit_code, log_sha256,
sha, worktree_dirty and binary_sha256 captured at test time. CI needs run.json
(gh run view --json event,headBranch,headSha,databaseId,conclusion), the P1
expected-matrix.json, aggregate-report.json and original receipts under receipts/.
For each local API, <api>-aa contains cal/freeze.json and blind/report.json.
Supply <api>-aa-sha256 from the original pre-candidate freeze receipt.
Use trusted local captures. This checks consistency, not GitHub authenticity,
binary provenance, linear/reference quality, Windows timing or release readiness.
D3D12 Player and Sponza need dxil-manifest.json and twin-audit.json. The
D3D12 page fixture also needs page-audit.json for the same page-draw.log.
Replay checks serialized DXC tables against submissions without rerunning DXC.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import gzip
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import shutil
import sys
import tempfile

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from Testing.DynamicGI import verify_p1_timing as timing
from Tools.RenderBaseline import (aggregate, check_p1_sc_release, check_p1_switch_time, check_page_draw, expected_matrix,
                                  p1_fault_recovery as faults, p1_history_replay as history, p1_image_aa,
                                  p1_visual_gate as visual_gate,
                                  d3d12_page_audit as page, d3d12_twin_audit as twin, p1_sc_readback,
                                  run_p1_native as native, run_p1_player as player,
                                  run_p1_recreate as recreate, run_p1_stress as stress, run_p1_windows_sponza as win)
from Tools.RenderBaseline.webgpu_receipt import load_p1_browser_json

MAC = "Apple M4 Pro"
BRANCH = "feat/render-resource-spatial"
MODEL, SDF = history.MODEL, history.SDF


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def load(path):
    obj = load_p1_browser_json(path.read_text(encoding="utf-8"))
    json.dumps(obj, allow_nan=False)
    return obj


def match(actual, expected, label):
    require(json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True), label + " mismatch")


def verify_file(path, sha):
    require(native.digest(path) == sha, f"{path.name} SHA-256 mismatch")
    return path


@contextmanager
def captures(root, prefix):
    """Materialize only the archived raw files. Keep original log/PPM paths for observe()."""
    manifest = root / "raw-manifest.json"
    if not manifest.exists():
        yield root
        return
    with tempfile.TemporaryDirectory() as folder:
        tmp = Path(folder)
        for file in (root / prefix).rglob("*.json"):
            target = tmp / file.relative_to(root)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(file, target)
        if prefix == "both/roi":
            shutil.copyfile(root / "both/p1.jsonl", tmp / "both/p1.jsonl")
        for row in load(manifest)["files"]:
            name, sha, size = row["path"], row["sha256"], row["bytes"]
            require(re.fullmatch(prefix + r"/frame-\d+/[\w.-]+\.raw", name) and re.fullmatch("[a-f0-9]{64}", sha)
                    and row["object"] == f"objects/{sha}.gz" and 0 < size <= 33554432, "invalid raw archive entry")
            with gzip.open(root / row["object"]) as source, (tmp / name).open("xb") as out:
                require(out.write(source.read(size + 1)) == size, "raw length mismatch")
            verify_file(tmp / name, sha)

        class Overlay:
            def __truediv__(self, key):
                return (tmp if key == prefix.split("/")[0] else root) / key
        yield Overlay()


def manual(root, sha):
    run = load(root / "run.json")
    require(run["event"] == "workflow_dispatch" and run["headBranch"] == BRANCH and run["headSha"] == sha
            and run["conclusion"] == "success" and re.fullmatch("[1-9][0-9]*", str(run["databaseId"])), "manual CI identity")
    matrix = load(root / "expected-matrix.json")
    route = next((j["route_status"] for j in matrix["jobs"] if j["job"] == "p1-macos-gpu"), None)
    require(route in ("routed", "skipped_no_runner", "skipped_busy", "inventory_unavailable"), "invalid macOS matrix")
    match(matrix, expected_matrix.build_expected_matrix(sha=sha, baseline_phase="P1", run_id=str(run["databaseId"]),
                                                        macos_route_status=route), "full P1 hardware matrix")
    receipts = [load(p) for p in sorted((root / "receipts").rglob("*.json"))]
    match(sorted(r["job"] for r in receipts), sorted(j["job"] for j in matrix["jobs"] if j["routed"]), "CI jobs")
    replay = aggregate.aggregate_reports(matrix, receipts)
    require(replay["p1_hardware_smoke_passed"] and not replay["p1_signed_off"], "incomplete P1 hardware smoke")
    match(load(root / "aggregate-report.json"), replay, "manual aggregate replay")
    raw = next(r["probes"] for r in receipts if r["job"] == "p1-windows-gpu")
    require(all(win.GPU.fullmatch(raw[api]["adapter"]) for api in ("vulkan", "d3d12")), "wrong CI adapter")
    return dict(path=str(root), run_id=matrix["run_id"], aggregate_sha256=native.digest(root / "aggregate-report.json"))


def image(folder, api, case, run, log):
    trace = folder / "p1.jsonl"
    result = native.read_trace(trace, case, 121)
    for row in stress.checked_snapshots(trace):
        require(row["event"] != "cycle_drained", "unexpected switch")
        if row["event"] == "submitted":
            stress.check_policy(row, api, *native.CASES[case])
            require(row["cycle"] == row["debug_view"] == 0, "unexpected cycle or debug view")
    extent = "1920x1080" if api == "vulkan" else "1280x720"
    photo = run["image"]
    marker = f"[DEBUG] Frame 120 captured to {photo['path']} ({extent})" if api == "vulkan" else "saved " + photo["path"]
    require(marker in log and photo["submitted_frame"] == 121 and photo["extent"] == extent, "missing frame confirmation")
    return result, stress.read_ppm(verify_file(folder / "frame.ppm", photo["sha256"]), extent)


def page_reflections(products):
    # Compare only shared products. The serialized bindings and DXC dump digest
    # are observations from CI. Replaying them does not regenerate the dump.
    return {name: hashlib.sha256(json.dumps(product, sort_keys=True).encode()).hexdigest()
            for name, product in products.items() if name in page.SEQUENCE}


def replay_page(root, log, log_sha256):
    """Replay the page collector's serialized DXC tables and verify its complete dispatch list."""
    receipt = root / "page-audit.json"
    report = load(receipt)
    require(report.get("status") == "observed" and "error" not in report,
            f"D3D12 page audit failed: {report.get('error', 'unobserved')}")
    require(report["scope"] == "D3D12 Nanite page compute submissions" and
            report["log_sha256"] == log_sha256, "wrong D3D12 page audit scope or log SHA-256")
    require(re.fullmatch("[a-f0-9]{64}", report["manifest_sha256"]) and
            isinstance(report["compiler"], str) and report["compiler"].strip(), "invalid page DXC identity")
    products = report["reflections"]
    require(isinstance(products, dict) and set(products) == set(page.SEQUENCE), "incomplete or extra page reflections")
    index, inventory = {}, {}
    for name, product in products.items():
        stage, size, fingerprint, sha = (product[k] for k in ("stage", "bytes", "fnv64", "sha256"))
        require(stage == "CS" and type(size) is int and size > 0 and
                type(fingerprint) is int and 0 <= fingerprint < 2**64 and
                re.fullmatch("[a-f0-9]{64}", sha) and re.fullmatch("[a-f0-9]{64}", product["dump_sha256"]),
                f"invalid page DXIL identity for {name}")
        twin.validate_bindings(product["bindings"])
        index.setdefault((stage, size, fingerprint), []).append((name, sha))
        inventory[name] = dict(stage=stage, bytes=size, fnv64=fingerprint, sha256=sha)

    def resolve(stage, size, fingerprint):
        name, _ = twin.match_product(index, stage, size, fingerprint)
        return name, products[name]["bindings"]

    rows = page.inspect(log, resolve)
    match(rows, report["dispatches"], "D3D12 page dispatch replay")
    return dict(report_sha256=native.digest(receipt), log_sha256=log_sha256,
                manifest_sha256=report["manifest_sha256"], compiler=report["compiler"],
                shader_inputs=inventory, page_reflections=page_reflections(products),
                dispatches=len(rows), fences=len({row["fence"] for row in rows}),
                reflection_recomputed=False)


def record_twin_log(logs, root, path, original, env, psos=None):
    # Derive each expected path from the case matrix, never from the twin report.
    modes = ("EXACT_GI", "EXACT_NANITE", "TWIN_AUDIT", "STABLE_TABLES")
    require(all(env.get("PRIMAL_P1_D3D12_" + mode) == "1" for mode in modes) and
            env.get("PRIMAL_P1_D3D12_PAGE_AUDIT") != "1", "incorrect D3D12 exact audit mode")
    remote = PureWindowsPath(original)
    suffix = ("d3d12", *path.relative_to(root).parts)
    require(remote.is_absolute() and ".." not in remote.parts and remote.parts[-len(suffix):] == suffix and
            remote not in logs, "invalid or duplicate D3D12 evidence path")
    logs[remote] = path, psos


def replay_twin(root, logs, shaders):
    """Replay trusted serialized reflection. No independent DXC or GPU validation."""
    receipt = root / "twin-audit.json"
    report = load(receipt)
    require(report["status"] == "observed" and report["scope"] == "diagnostic_only", "failed D3D12 twin audit")
    manifest = load(verify_file(root / "dxil-manifest.json", report["manifest_sha256"]))
    require(manifest["manifest_version"] == 2 and report["dxc"] and report["dxc"] == manifest["tools"]["dxc"],
            "DXC version differs from manifest")
    recipes = {r["cso"]: r for r in manifest["shaders"]}
    require(recipes and len(recipes) == len(manifest["shaders"]) and recipes.keys() == shaders.keys(),
            "incomplete or duplicate DXIL manifest")
    index = {}
    for name, recipe in recipes.items():
        item = shaders[name]
        stage, size, fingerprint, sha = (item[k] for k in ("stage", "bytes", "fnv64", "sha256"))
        require(re.fullmatch(r"(vs|ps|cs|hs|ds|gs)_\d+_\d+", recipe["profile"]) and
                recipe["profile"].split("_")[0].upper() == stage and recipe["cso_sha256"] == sha and
                re.fullmatch("[a-f0-9]{64}", sha) and type(size) is int and size > 0 and
                type(fingerprint) is int and 0 <= fingerprint < 2**64, f"DXIL inventory mismatch for {name}")
        index.setdefault((stage, size, fingerprint), []).append((name, sha))
    recorded = {PureWindowsPath(name): row for name, row in report["logs"].items()}
    actual = {p for p in root.rglob("*.log") if p.name in ("player.log", "render.log")}
    require(logs and len(recorded) == len(report["logs"]) == len(actual) == len(logs) and
            logs.keys() == recorded.keys() and actual == {path for path, _ in logs.values()},
            "incomplete or extra D3D12 audit logs")
    products, used = report["products"], set()
    rows = uses = 0
    for remote, (path, psos) in logs.items():
        def resolve(stage, size, fingerprint):
            name, sha = twin.match_product(index, stage, size, fingerprint)
            require(psos is None or psos.get(name) == sha, f"no matching Sponza PSO for {name}")
            product = products[name]
            if name not in used:
                match({k: product[k] for k in ("stage", "bytes", "fnv64", "sha256")}, shaders[name], name)
                require(re.fullmatch("[a-f0-9]{64}", product["dump_sha256"]), "invalid DXC dump SHA-256")
                twin.validate_bindings(product["bindings"])
                used.add(name)
            return name, product["bindings"]

        raw = path.read_bytes()
        sha = hashlib.sha256(raw).hexdigest()
        require(sha == recorded[remote]["sha256"], f"{path} twin log SHA-256 mismatch")
        replay = twin.inspect(raw.decode(errors="replace"), resolve, require_exact=True)
        require(replay["status"] == "observed", f"{path} failed exact read replay: {replay['issues']}")
        match(recorded[remote], dict(replay, sha256=sha), f"{path} twin replay")
        rows += replay["counts"]["exact_rows"]
        uses += replay["counts"]["exact_uses"]
    require(used == set(products), "unreferenced DXIL reflection")
    return dict(report_sha256=native.digest(receipt), manifest_sha256=report["manifest_sha256"],
                compiler=report["dxc"], page_reflections=page_reflections(products),
                logs=len(logs), products=len(used), exact_rows=rows,
                exact_uses=uses, reflection_recomputed=False)


def player_job(root, api, label, case, suite, entry, run, windows, twin_logs):
    folder, inputs = root / label, root / "inputs"
    data = load(verify_file(folder / "result.json", run["result_sha256"]))
    require(not run["unmet"] and (run["suite"], run["entry"]) == (suite, entry), "incomplete Player job")
    if suite == "lights":
        paths = {f"{p}-{e}": (folder / "lights" / p / ("render" if e == "internal" else "external"), e)
                 for p in ("mixed", "empty") for e in player.ENTRIES}
        for key in ("mixed", "empty"):
            verify_file(folder / "lights" / (key + ".primalrun"), data[key]["package_sha256"])
            require(data[key]["compared_entries"] == 2 and data[key]["frames"] == [2, 6], "incomplete light comparison")
    elif suite == "room":
        paths = {pose: (inputs / (pose + "-" + label), entry) for pose in player.POSES}
        witness = load(inputs / (label + "-measurements.json"))
        match(witness["reference"], load(inputs / "reference.json"), "room reference")
        match(witness["measured"], data, "room measurements")
        require(set(data) == set(player.POSES), "missing room pose")
    else:
        paths = {"door": (inputs / "door" / label, entry)}
        witness = load(inputs / "door" / label / "door-response.json")
        match(witness["transitions"], data, "door measurements")
        require(set(data) == {"close", "reopen"} and [r["frame"] for r in witness["frames"]] == list(range(1, 116))
                and all(witness["checks"][k] is True for k in ("open_before_close", "direct_zero_every_frame",
                        "close_settled_within_32", "reopen_settled_within_32")), "incomplete door quality gate")
    require(set(run["players"]) == set(paths), "Player routes")
    for key, (path, route) in paths.items():
        path = path / "player.log"
        result = player.audit_player_log(path, api, case, route, suite, 20 if case == "both" and suite == "room" else 0)
        if api == "d3d12":
            record_twin_log(twin_logs, root, path, run["players"][key]["log"], run["environment"])
            log = path.read_text(encoding="utf-8", errors="replace")
            require("adapter=hw)" in log and "adapter=WARP" not in log and "debug layer enabled" in log,
                    "Player hardware or debug layer unavailable")
        if api == "vulkan":
            devices = re.findall(r"Picked physical device: ([^\r\n]+)", path.read_text(encoding="utf-8", errors="replace"))
            require(devices and all(win.GPU.fullmatch(d) if windows else d == MAC for d in devices), "Player adapter")
        require(not result["unmet"] and result["sc_fallback"] == (api == "metal" and native.CASES[case][0]),
                f"Player fallback or failed ledger {key}: {result['unmet']}")
        result["log"] = run["players"][key]["log"]  # Artifact relocation changes absolute paths.
        match(run["players"][key], result, f"Player {key}")


def clean_source(report, windows):
    # source_status() records git status --untracked-files=normal, which collapses
    # each untracked tree. Only dedicated Actions output directories are exempt.
    if not windows:
        return (report.get("worktree_dirty") is False and
                all(report.get(field, []) == [] for field in ("worktree_status", "tracked_changes", "untracked_sources")))
    status = report.get("worktree_status")
    caches = report.get("cmake_outputs", {})
    if (not isinstance(caches, dict) or not isinstance(status, list) or
            any(not native.WINDOWS_BUILD.fullmatch(name) or not isinstance(value, str) or
                not re.fullmatch("[a-f0-9]{64}", value) or f"?? {name}/" not in status
                for name, value in caches.items())):
        return False
    outputs = {"?? out/", "?? ci-out/", "?? bvh-out/", *(f"?? {name}/" for name in caches)}
    return (report.get("tracked_changes") == [] and report.get("untracked_sources") == [] and
            report.get("worktree_dirty") is bool(status) and
            all(isinstance(line, str) and line in outputs for line in status))


def vulkan_manifest(shaders):
    # bench_bounce.capture_window hashes paths relative to the Vulkan shader directory.
    prefix = "Engine/Graphics/Vulkan/shaders/"
    require(all(name.startswith(prefix) and name.endswith(".spv") and re.fullmatch("[a-f0-9]{64}", digest)
                for name, digest in shaders.items()), "invalid Vulkan shader inventory")
    relative = {name.removeprefix(prefix): digest for name, digest in shaders.items()}
    return hashlib.sha256(json.dumps(relative, sort_keys=True).encode()).hexdigest()


class Audit:
    def __init__(self, manifest, sha):
        require(re.fullmatch("[0-9a-f]{40}", sha), "expected a complete lowercase Git SHA")
        self.sha, self.base, self.paths = sha, manifest.parent, load(manifest)
        require(isinstance(self.paths, dict), "expected path mapping")
        self.gaps, self.inputs, self.identities, self.series = [], {}, {}, {}

    def gap(self, where, reason):
        self.gaps.append(dict(where=where, reason=str(reason)))

    @contextmanager
    def checking(self, where):
        try:
            yield
        except (KeyError, TypeError, OSError, ValueError, IndexError, AttributeError, EOFError, ArithmeticError) as exc:
            self.gap(where, f"{type(exc).__name__}: {exc}")

    def bind(self, key, value, where):
        if self.identities.setdefault(key, value) != value:
            self.gap(where, f"inconsistent {key}")

    def bind_dxil(self, proof, shaders, where):
        self.bind("DXC manifest", proof["manifest_sha256"], where)
        self.bind("DXC compiler", proof["compiler"], where)
        self.bind("D3D12 page shaders", {name: shaders[name] for name in set(page.SEQUENCE)}, where)
        for name, digest in proof["page_reflections"].items():
            self.bind(f"DXC reflection for {name}", digest, where)

    def group(self, key, api, role, sub=""):
        require(self.paths.get(key), f"missing {key} evidence")
        root = (self.base / self.paths[key] / sub).resolve()
        where = f"{key}/{api}" if key.startswith("win-") else key
        report = root / "report.json"
        r = load(report)
        self.inputs[where] = dict(path=str(root), report_sha256=native.digest(report), sha=r.get("sha"),
                                  binary_sha256=r.get("binary_sha256"), status=r.get("status"))
        if r.get("sha") != self.sha:
            self.gap(where, "SHA mismatch")
        windows = role == "windows" or (role == "player" and bool(sub)) or (role == "page" and api == "d3d12")
        if windows:
            self.inputs[where].update({key: r.get(key) for key in
                                       ("worktree_status", "worktree_dirty", "tracked_changes", "untracked_sources", "cmake_outputs")})
        if not clean_source(r, windows):
            self.gap(where, "dirty or missing clean-tree evidence")
        fallback = api == "metal" and role != "fault"
        if role not in ("timing", "page") and r.get("status") != ("fallback_observed" if fallback else "observed"):
            self.gap(where, f"collector status {r.get('status')}")
        require(role in ("windows", "timing") or r["backend"] == api, "wrong backend")
        require(re.fullmatch("[0-9a-f]{64}", r["binary_sha256"]), "invalid binary hash")
        if role == "page":
            raw = (root / "page-draw.log").read_bytes()
            require(hashlib.sha256(raw).hexdigest() == r["log_sha256"], "page-draw.log SHA-256 mismatch")
            log = raw.decode("utf-8-sig", errors="replace")
            require(win.GPU.fullmatch(r["adapter"]) if api == "d3d12" else r["adapter"] == MAC, "page adapter")
            require(r.get("status") == "observed", "collector rejected page draw")
            check_page_draw.verify(log, r["exit_code"], api, r["adapter"])
            if api == "d3d12":
                match(native.d3d12_validation(log), r["info_queue"], "page InfoQueue")
                proof = replay_page(root, log, r["log_sha256"])
                self.inputs[where]["page_audit"] = proof
                self.bind_dxil(proof, proof["shader_inputs"], where)
            return
        require(r["phase"] == "P1", "unexpected phase")
        scopes = dict(images=("native_sponza_rgb8", "native_sponza_rgb8_perceptual_v1"),
                      cycles=("native_sponza_switch_stress",),
                      recovery=("native_sponza_indirect_recovery_roi",),
                      ema=("native_sponza_indirect_recovery_roi_ema",),
                      recreate=(recreate.RECREATE_SCOPE, recreate.RECREATE_PERCEPTUAL_SCOPE))
        require(role not in scopes or r["scope"] in scopes[role], "unexpected scope")
        if role == "fault":
            match(faults.verify(root, r, api, MAC), r["observation"], "native fault replay")
            # The Vulkan offscreen smoke uses the signed-v3 model and a separate
            # executable. Both use the regular shader tree of their backend.
            if api == "metal":
                self.bind("metal Sponza binary", r["binary_sha256"], where)
        elif role not in ("windows", "player"):
            match([r[k + "_sha256"] for k in ("model", "lights", "sdf")], [MODEL, win.SUN_SHA, SDF], "V5 inputs")
            # Debug functional runs and Release timing runs use different executables.
            # Each group must be stable, with the same scene and shader inputs across both.
            self.bind(api + (" timing" if role == "timing" else "") + " Sponza binary", r["binary_sha256"], where)
        if role == "timing":
            self.bind("Vulkan SPIR-V", r["vulkan_shader_manifest_sha256"], where)
            name = key.removeprefix("repeat-")
            self.series[name] = timing.verify_series(root, self.sha, key) if name == key else timing.verify_series(root, self.sha, "sun", name)
            return
        shaders = load(verify_file(root / "shader-inputs.json", r["shader_inputs_sha256"]))
        require(isinstance(shaders, dict) and shaders, "missing shader inventory")
        if role == "windows":
            require(r["scope"] == f"windows_{api}_sponza_owner_lifecycle" and r["sun_sha256"] == win.SUN_SHA and
                    r["assets"]["EngineTest/assets/Sponza.model"] == MODEL and
                    r["assets"]["EngineTest/assets/Sponza_global_sdf.v3.cache"] == SDF, "Windows scene inputs")
            self.bind("Windows assets", r["assets"], where)
            self.bind("Windows Sponza binary", r["binary_sha256"], where)
            if api == "vulkan":
                release = check_p1_sc_release.analyze(root, self.sha)
                require(release["status"] == "observed", "unverified SC release")
                match(release, load(root / "sc-release.json"), "SC destruction replay")
                self.inputs[where]["sc_release"] = release
        elif role == "player":
            require(r["scope"] == "native_player_world_gi" and r["room_cycles"] == 20, "Player coverage")
            scene_key = "win-scene" if sub else api + "-images"
            require(self.paths.get(scene_key), f"missing {scene_key} for Player shader comparison")
            scene = (self.base / self.paths[scene_key]).resolve()
            if api == "d3d12":
                scene = scene / "d3d12"
            other = self.paths.get("player-world-shaders") if sub and api == "vulkan" else None
            self.inputs[where]["shader_cross_check"] = player.verify_player_shaders(
                root, scene, self.sha, api, windows=bool(sub),
                world_shaders=(self.base / other).resolve() if other else None)
            if api == "d3d12":
                # verify_player_shaders ties the deployed inventory and the DXC
                # build receipt to both audit manifests. Require a non-legacy build.
                require(self.inputs[where]["shader_cross_check"]["build"] == "dxil",
                        "missing Player DXC build receipt")
                shared = load(scene / "report.json")
                shaders = load(verify_file(scene / "shader-inputs.json", shared["shader_inputs_sha256"]))
            self.bind("Player packages", r["packages"], where)
            match(player.package_hashes(root / "inputs", player.SCRIPTS), r["packages"], "portable packages")
            if sub:
                self.bind("Windows Player binary", r["binary_sha256"], where)
                self.bind("Windows EngineDLL", r["engine_libraries"]["EngineDLL.dll"], where)
                source = load(root.parent / "p1-source.json")
                require(source["sha"] == r["sha"] and source["ref"] == "refs/heads/" + BRANCH, "Windows source")
                match(source["packages"], r["packages"], "Windows packages")
        else:
            self.bind(api + " Sponza shaders", r["shader_inputs_sha256"], where)
            if api == "vulkan":
                self.bind("Vulkan SPIR-V", vulkan_manifest(shaders), where)
        if role == "fault":
            return
        if role in ("history", "discard"):
            verify = history.verify_history if role == "history" else history.verify_discard
            self.inputs[where] = verify(root, self.sha, MAC)
            return
        if role == "recreate":
            verify_file(root / "render.log", r["log_sha256"])
            require(r["case"] == key.split("-")[1] and r["returncode"] == 0, "wrong recreate case or failed process")
            replay = dict(r)
            with captures(root, "linear") as overlay:
                recreate.observe(replay, overlay, MAC)
            match(replay, r, "recreation")
            require(replay["status"] == "observed", "restored RGB8 or linear differences")
            return
        self.replay_runs(r, root, api, role, where, shaders, bool(sub))

    def image_controls(self, api):
        key = api + "-aa"
        require(self.paths.get(key) and self.paths.get(key + "-sha256"), "missing frozen calibration or SHA-256")
        root = (self.base / self.paths[key]).resolve()
        digest = self.paths[key + "-sha256"]
        frozen, result = p1_image_aa.replay_blind(root / "blind", root / "cal/freeze.json", digest)
        require(frozen["sha"] == self.sha and frozen["backend"] == api and result["scene"]["adapter"] == MAC and
                frozen["assets"]["Sponza.model"] == MODEL and frozen["assets"]["Sponza_global_sdf.v3.cache"] == SDF
                and frozen["lights_sha256"] == win.SUN_SHA, "wrong A/A source, GPU or workload")
        self.bind(api + " Sponza binary", frozen["binary_sha256"], key)
        images = self.base / self.paths[api + "-images"]
        match(frozen["shaders"], load(images / "shader-inputs.json"), "A/A shader inputs")
        self.inputs[key] = dict(path=str(root), calibration_sha256=digest, status=result["status"],
                                gate_mode=result.get("gate_mode", "strict-aa"),
                                report_sha256=native.digest(root / "blind/report.json"), limits=result["limits"],
                                candidates=result["candidates_vs_fresh_A"], p1_signed_off=False)
        require(result["status"] in p1_image_aa.PASSING_STATUSES, result["status"])

    def adapter(self, run, where):
        samples = run["adapter_samples"]
        require(isinstance(samples, list) and samples, "missing adapter samples")
        for i, sample in enumerate(samples):
            require(sample["free_mib"] >= (win.RESERVE_MIB if i else win.START_FREE_MIB), "GPU headroom")
            win.adapter_sample(",".join(str(sample[k]) for k in ("name", "uuid", "driver", "total_mib", "free_mib")))
            self.bind("Windows GPU and driver", (sample["uuid"], sample["driver"]), where)
        return samples[0]["name"]

    def replay_recording_failures(self, r, root, shaders, where):
        failures = r["recording_failures"]
        require(set(failures) == set(win.RECORDING_FAILURES), "incomplete D3D12 rejection tests")
        control = r["runs"]["A"]
        for mode in win.RECORDING_FAILURES:
            folder, run = root / mode, failures[mode]
            match(load(folder / "run.json"), run, mode + " report")
            require(run["status"] == "observed" and run["case"] == "A" and run["recording_failure"] == mode
                    and run["submitted_to_device"] is (mode == "lost-receipt") and run["frames"] == 0
                    and run["returncode"] == 7 and (folder / "exit-code.txt").read_text().strip() == "7",
                    "unexpected D3D12 rejection or execution")
            env = run["environment"]
            expected = dict(control["environment"], PRIMAL_P1_TEST_D3D12_RECORDING=mode,
                            PRIMAL_P1_TRACE=env["PRIMAL_P1_TRACE"])
            match(env, expected, mode + " environment")
            log = verify_file(folder / "fault.log", run["fault.log_sha256"]).read_text(encoding="utf-8", errors="replace")
            scene, _ = win.scene(log, env, self.adapter(run, where), recording_failure=mode)
            match(win.scene_identity(scene), win.scene_identity(control["scene"]), "D3D12 control scene")
            match(scene, run["scene"], "D3D12 fault scene")
            match(win.verify_dxil(log, shaders), run["pso_matching_dxil_sha256"], "DXIL")
            for field, value in win.recording_trace(verify_file(folder / "p1.jsonl", run["p1.jsonl_sha256"]), scene["info_queue"]).items():
                match(value, run[field], mode + " " + field)

    def replay_runs(self, r, root, api, role, where, shaders, windows):
        jobs = {"both": ("both",)}
        if role == "player":
            jobs = {"-".join(t): t for t in player.jobs(argparse.Namespace(case="all", suite="all", entry="all"))}
        if role in ("images", "windows"):
            jobs = {case: (case,) for case in native.CASES}
            if role == "images":
                require(2 <= r["image_repeats"] <= len(r["runs"]) and r["frames"] == 121, "missing A/A control")
                jobs.update({f"A-{i}": ("A",) for i in range(2, r["image_repeats"] + 1)})
            else:
                jobs["stress"] = ("both",)
                win.check_matrix_budget(r["runs"]["both"], api)
                if api == "d3d12":
                    self.replay_recording_failures(r, root, shaders, where)
        require(set(jobs) == set(r["runs"]), "incomplete case matrix")
        twin_logs = {}
        image_pixels = {}
        for label, (case, *args) in jobs.items():
            folder, run = root / label, r["runs"][label]
            match(load(folder / "run.json"), run, label + " report")
            fallback = api == "metal" and native.CASES[case][0]
            status = "fallback_observed" if fallback else "observed"
            env = run["environment"]
            # A repeatable diagnostic run can explain drift but cannot stand
            # in for an unmodified PC acceptance run.
            diagnostics = {"PRIMAL_P1_STABLE_COMPACTION", "PRIMAL_DDGI_VARIANCE_FENCED",
                           "PRIMAL_DDGI_VARIANCE_FENCE_STRICT_EXPERIMENT", "PRIMAL_DDGI_HISTORY_CPU_AUDIT",
                           "DDGI_VARIANCE_FENCE_AUDIT", "PRIMAL_SC_LIGHT_DISPATCH_SLOTS",
                           "PRIMAL_VK_QUERY_NONBLOCKING", "PRIMAL_P1_SC_LIGHT_SLOTS"}
            require(diagnostics.isdisjoint(k.upper() for k in env), label + " diagnostic override in PC evidence")
            require(run["case"] == case and type(run["returncode"]) is int and run["returncode"] == 0 and run["status"] == status and
                    [env["PRIMAL_P1_SC"], env["PRIMAL_P1_NANITE"]] == [str(int(v)) for v in native.CASES[case]],
                    label + " unexpected fallback, policy or exit")
            if role == "player":
                player_job(root, api, label, case, *args, run, windows, twin_logs)
                continue
            log = verify_file(folder / "render.log", run["render.log_sha256"]).read_text(encoding="utf-8", errors="replace")
            trace = verify_file(folder / "p1.jsonl", run["p1.jsonl_sha256"])
            require(not stress.FAILURE.search(log) and run["sc_fallback"] is fallback, label + " fault or fallback")
            if role == "windows":
                require(env["RHI_TEST_PLATFORM"] == api and (folder / "exit-code.txt").read_text().strip() == "0",
                        "Windows API mismatch or process failure")
                scene, heap = win.scene(log, env, self.adapter(run, where))
                match(win.scene_identity(scene), win.scene_identity(r["runs"]["both"]["scene"]), "scene identity")
                result = win.inspect_trace(trace, case, heap, cycles=20 if label == "stress" else 0, backend=api,
                                           info_queue=scene.get("info_queue"))
                if api == "d3d12":
                    psos = win.verify_dxil(log, shaders)
                    match(psos, run["pso_matching_dxil_sha256"], "DXIL")
                    original = PureWindowsPath(env["PRIMAL_P1_TRACE"]).with_name("render.log")
                    record_twin_log(twin_logs, root, folder / "render.log", original, env, psos)
            else:
                if api == "vulkan":
                    require(log.count("[VulkanDevice] Picked physical device:") == 1 and
                            "[VulkanDevice] Initialized with validation layers enabled." in log, "Vulkan validation or device")
                scene = native.scene_observation(log, api)
                scene["v5"] = native.v5_observation(log, api, env)
                require(scene["adapter"] == MAC and scene["meshes"] == scene["proxies"] == 393, "device or scene mismatch")
                if fallback:
                    require("[P1] sc_on_demand requested=1 effective=0 atlas_ledger_live=6 " in log, "implicit SC fallback")
                if role == "images":
                    result, pixels = image(folder, api, case, run, log)
                    image_pixels[label] = pixels
                    if r["scope"] != "native_sponza_rgb8_perceptual_v1":
                        if label == "A":
                            reference = pixels
                        elif pixels != reference:
                            self.gap(where, label + " RGB8 differences vs A")
                elif role == "cycles":
                    result = stress.read_stress_trace(trace, api, 20)
                    if "sc_overlap" not in run:  # Older 16-step reports omitted this summary.
                        result.pop("sc_overlap")
                    if api == "vulkan":
                        measured = check_p1_switch_time.analyze(root)
                        require(measured["coverage"] == "complete" and measured["switch_timestamps"] and
                                measured["sc_overlap"]["status"] == "observed", "switch timing or SC overlap incomplete")
                else:
                    require(env.get("PRIMAL_P1_INDIRECT_RECOVERY") == "1" and
                            env.get("LUMEN_COMPARE_PASSES") == p1_sc_readback.PASS and
                            env.get("PRIMAL_P1_TILE_EMA") == ("1" if role == "ema" else None),
                            "incorrect SC readback mode")
                    stress.check_resolve_variant(log, role == "ema")
                    result = stress.read_recovery_trace(trace)
                    with captures(root, "both/roi") as overlay:
                        roi = p1_sc_readback.check(overlay / "both", result["generations"], ema=role == "ema")
                    receipt = run["indirect_payload_readback"]
                    match(roi, load(verify_file(folder / "indirect-roi.json", receipt["sha256"])), "SC GPU ROI")
                    result.pop("indirect_payload_readback")
            match(scene, run["scene"], "scene")
            match(result, {k: run[k] for k in result}, label + " ledger")
        if role == "images" and r["scope"] == "native_sponza_rgb8_perceptual_v1":
            extent = "1920x1080" if api == "vulkan" else "1280x720"
            width, height = visual_gate.parse_extent(extent)
            reference = image_pixels["A"]
            controls, candidates = {}, {}
            for label, (case, *_) in jobs.items():
                if label == "A":
                    continue
                target = controls if case == "A" else candidates
                target[label] = visual_gate.perceptual_metrics(reference, image_pixels[label], width, height)
            match(controls, r["A_vs_A_rgb8"], where + " A/A perceptual metrics")
            match(candidates, r["candidate_vs_A_rgb8"], where + " candidate perceptual metrics")
            cal = visual_gate.calibrate_gate(controls)
            thresholds, aa_sane, aa_violations = cal["thresholds"], cal["aa_sane"], cal["aa_violations"]
            control_verdicts = {k: visual_gate.evaluate_gate(v, thresholds) for k, v in controls.items()}
            candidate_verdicts = {k: visual_gate.evaluate_gate(v, thresholds) for k, v in candidates.items()}
            expected_gate = dict(mode="perceptual", thresholds=thresholds, aa_sane=aa_sane,
                                 aa_violations=aa_violations, controls=control_verdicts,
                                 candidates=candidate_verdicts)
            match(expected_gate, r["visual_gate"], where + " perceptual gate")
            if not aa_sane:
                self.gap(where, "A/A perceptual sanity failed: " + "; ".join(aa_violations))
            for group in (control_verdicts, candidate_verdicts):
                for label, verdict in group.items():
                    if not verdict["passed"]:
                        self.gap(where, f"{label} perceptual gate failed: {', '.join(verdict['failures'])}")
        if api == "d3d12":
            proof = replay_twin(root, twin_logs, shaders)
            self.inputs[where]["exact_reads"] = proof
            self.bind_dxil(proof, shaders, where)

    def run(self):
        with self.checking("ci"):
            require(self.paths.get("ci"), "missing manual CI evidence")
            self.inputs["ci"] = manual(self.base / self.paths["ci"], self.sha)
        for api in ("metal", "vulkan", "d3d12"):
            with self.checking(api + "-page"):
                self.group(api + "-page", api, "page")
            if api != "d3d12":
                for key, role in ((api + "-images", "images"), (api + "-cycles", "cycles"), ("player-" + api, "player")):
                    with self.checking(key):
                        self.group(key, api, role)
                with self.checking(api + "-aa"):
                    self.image_controls(api)
            if api != "metal":
                for key, role in (("win-player", "player"), ("win-scene", "windows")):
                    with self.checking(key + "/" + api):
                        self.group(key, api, role, api if key == "win-player" or api == "d3d12" else "")
        for key, api, role in (("legacy-history", "vulkan", "history"), ("discard", "vulkan", "discard"),
                               ("metal-shadow", "metal", "fault"), ("vulkan-wait", "vulkan", "fault")):
            with self.checking(key):
                self.group(key, api, role)
        for key in ("recovery", "ema", "recreate-A", "recreate-both", "static", "moving", "sun",
                    *("repeat-" + c for c in native.CASES if "repeat-" + c in self.paths)):
            with self.checking(key):
                role = key.split("-")[0]
                self.group(key, "vulkan", role if role in ("recovery", "ema", "recreate") else "timing")
        if {"static", "moving", "sun"} <= self.series.keys():
            with self.checking("timing"):
                status, gates = timing.decision(self.series)
                require(status == "within_limits", f"{status}: {gates}")
        return dict(scope="pc_cross_check_only", sha=self.sha, p1_signed_off=False, inputs=self.inputs, gaps=self.gaps,
                    outside_scope=["independent executable provenance", "Metal SC candidate (fallback only)",
                                   "reference and linear image approval", "independent DXIL bytecode and reflection verification",
                                   "Windows performance",
                                   "physical device identity for Metal and D3D12 Player", "release sign-off"])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        result = Audit(args.manifest, args.sha).run()
        with args.out.open("x", encoding="utf-8") as f:
            json.dump(result, f, indent=2)
    except (OSError, ValueError, TypeError) as exc:
        parser.error(str(exc))
    return int(bool(result["gaps"]))


if __name__ == "__main__":
    sys.exit(main())
