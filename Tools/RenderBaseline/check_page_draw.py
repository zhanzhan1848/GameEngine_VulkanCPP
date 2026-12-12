#!/usr/bin/env python3
"""Validate a single native CTest page draw, including restored GPU pixels."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess

if __package__:
    from . import run_p1_native as native
    from .p1_receipt import _nanite_error, nanite_draw_error
else:
    import run_p1_native as native
    from p1_receipt import _nanite_error, nanite_draw_error


def verify(log: str, exit_code: int, backend: str, adapter: str) -> None:
    tests = {"metal": "TestMetalNanitePageDraw", "d3d12": "TestD3D12NanitePageDraw",
             "vulkan": "TestVulkanNaniteSmoke"}
    if type(exit_code) is not int or exit_code or backend not in tests:
        raise ValueError("native page test failed")
    matches = re.findall(r"^1/1 Test\s+#\d+:\s+(\w+)\s+\.+\s+Passed\b", log, re.M)
    if matches != [tests[backend]]:
        raise ValueError("expected one successful native page test")
    devices = re.findall(r"\[P1PageDevice\] backend=(\w+) hardware=1 adapter=([^\r\n]+)", log)
    if not adapter or devices != ([] if backend == "vulkan" else [(backend, adapter)]):
        raise ValueError("page draw adapter did not match")
    if backend == "d3d12" and ("[D3D12:init] stage 1.2 debug layer enabled" not in log or
            len(re.findall(r"\[P1InfoQueue\] before_filters denied=0 discarded=0 stored=\d+", log)) != 1):
        raise ValueError("missing D3D12 validation or incomplete InfoQueue")
    if re.search(r"severity=(?:ERROR|CORRUPTION)|validation error|device (?:lost|removed|hung)|"
                 r"GPU (?:page )?fault|storage filter denied|message count limit dropped|"
                 r"\[Metal(?:CB|EncoderError)\]|MTLCommandBufferErrorDomain|"
                 r"\[(?:error|fatal)\]|DXGI_ERROR_|InfoQueue validation failed|"
                 r"write skipped|adapter=WARP|ShaderValidationError|failed assertion", log, re.I):
        raise ValueError("GPU or validation failure")
    if log.count("[P1PageDrain] variants=3 draws=15 live=0 retiring=0") != 1:
        raise ValueError("no confirmed final drain")
    if backend == "vulkan":
        if re.search(r"llvmpipe|lavapipe|swiftshader|software|basic render|warp", adapter, re.I):
            raise ValueError("expected a hardware Vulkan adapter")
        error = _nanite_error(log, {"adapter": adapter})
    else:
        error = nanite_draw_error(log, require_span=True)
    if error:
        raise ValueError(error)


def check_command(log: str, binary: Path, backend: str) -> None:
    """Match CTest -V's native executable and backend option before hashing it."""
    commands = re.findall(r"^\s*\d+: Test command: ([^\r\n]+)", log, re.M)
    if len(commands) != 1:
        raise ValueError("expected one CTest command")
    command = commands[0].strip()
    if backend != "vulkan":
        command, count = re.subn(rf'\s+(?:"--{backend}-pages"|--{backend}-pages)$', "", command)
        if not count:
            raise ValueError("wrong page test command option")
    executable = Path(command.strip('"'))
    if not executable.is_absolute() or executable.resolve() != binary.resolve():
        raise ValueError("binary differs from the recorded CTest command")
    if not binary.is_file() or not binary.stat().st_size:
        raise ValueError("missing or empty page test binary")


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("log", type=Path)
    p.add_argument("--exit-code", type=int, required=True)
    p.add_argument("--backend", choices=("d3d12", "metal", "vulkan"), required=True)
    p.add_argument("--adapter", required=True)
    p.add_argument("--binary", type=Path, help="Native executable recorded by CTest -V")
    p.add_argument("--expected-sha", help="Full Git revision of the source checkout")
    p.add_argument("--out", type=Path, help="Directory for a new report.json")
    args = p.parse_args(argv)
    supplied = [v is not None for v in (args.binary, args.expected_sha, args.out)]
    if any(supplied) and not all(supplied):
        p.error("--binary, --expected-sha and --out must be provided together")
    if args.out is not None:
        args.out.mkdir(parents=True, exist_ok=True)
        report = args.out / "report.json"
        if report.exists() or report.is_symlink():
            p.error("report.json already exists")
    result = dict(backend=args.backend, adapter=args.adapter, exit_code=args.exit_code, status="failed")
    try:
        raw = args.log.read_bytes()
        result["log_sha256"] = hashlib.sha256(raw).hexdigest()
        log = raw.decode("utf-8-sig", errors="replace")
        if args.out is not None:
            result.update(native.source_status())
            if not re.fullmatch("[a-f0-9]{40}", args.expected_sha) or result["sha"] != args.expected_sha:
                raise ValueError("source revision mismatch")
            if result["tracked_changes"] or result["untracked_sources"]:
                raise ValueError("source checkout contains tracked changes or untracked sources")
            check_command(log, args.binary, args.backend)
            result["binary_sha256"] = native.digest(args.binary)
        verify(log, args.exit_code, args.backend, args.adapter)
        result.update(status="observed", verified_page_draws=15, verified_detached_draws=1)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        result["reason"] = str(error)
    if args.out is not None:
        native.write_json(report, result)
    print(json.dumps(result))
    return int(result["status"] != "observed")


if __name__ == "__main__":
    raise SystemExit(main())
