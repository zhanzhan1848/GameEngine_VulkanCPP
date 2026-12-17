"""Build the native fluid fixtures and run their CPU reference tests."""
import argparse
from collections import deque
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[2]
TARGET = "TestFluidEffectsGpu"
CPU_CASES = ("Gas", "Liquid", "OceanMesh")
SHADERS = ("FluidComposite", "GasStep", "PbfStep", "PbfLargeStep",
           "SmokeVolumeStep", "OceanSample", "CoupledSphereStep")
BACKENDS = {"Windows": ("D3D12", "Vulkan"), "Darwin": ("Metal", "Vulkan", "Dawn"),
            "Linux": ("Vulkan",)}


def find_shader_tool(name, env, override=None):
    if override and env.get(override):
        candidate = shutil.which(env[override])
    else:
        candidate = shutil.which(name)
        if not candidate and env.get("VULKAN_SDK"):
            candidate = shutil.which(name, path=str(Path(env["VULKAN_SDK"]) / "bin"))
    if not candidate:
        raise ValueError(f"Required shader tool {name} was not found")
    return Path(candidate).resolve().as_posix()


def build_options(system, backends, config, env):
    supported = BACKENDS.get(system, ())
    if not set(backends).issubset(supported):
        raise ValueError(f"{system} supports these CI backends: {', '.join(supported)}")
    # These fixtures dispatch engine RHI shaders. Jolt's optional GPU hair
    # shaders would add unrelated offline Metal and DX12 compiler dependencies.
    options = ["-DBUILD_CONTENT_TOOLS=OFF", "-DBUILD_VTBAKE=OFF", "-DPRIMAL_BUILD_PLAYER=OFF",
               "-DDISABLE_PARTICLE_SYSTEM=OFF", "-DPRIMAL_ISOLATED_OUTPUTS=ON",
               "-DJPH_USE_MTL=OFF", "-DJPH_USE_DX12=OFF"]
    for backend, option in (("D3D12", "ENABLE_D3D12"), ("Vulkan", "ENABLE_VULKAN"),
                            ("Dawn", "ENABLE_WEBGPU")):
        options.append(f"-D{option}={'ON' if backend in backends else 'OFF'}")
    if system == "Windows":
        for key in ("CC", "CXX", "CFLAGS", "CXXFLAGS", "LDFLAGS", "CPPFLAGS", "_CL_",
                    "_LINK_", "CMAKE_GENERATOR", "CMAKE_TOOLCHAIN_FILE", "VCPKG_ROOT"):
            env.pop(key, None)
        options.extend(["-G", "Visual Studio 17 2022", "-A", "x64"])
        if env.get("PRIMAL_CI_SDK_MODULES"):
            modules = env["PRIMAL_CI_SDK_MODULES"].replace("\\", "/")
            options.append(f"-DCMAKE_MODULE_PATH={modules}")
        if env.get("PRIMAL_CI_OFFLINE_DEPS"):
            deps = Path(env["PRIMAL_CI_OFFLINE_DEPS"]).resolve()
            for option, directory, marker in (
                ("PRIMAL_D3D12_AGILITY_SDK_DIR", "agility-sdk", "build/native/include/d3d12.h"),
                ("PRIMAL_ZLIB_SOURCE_DIR", "zlib-src", "CMakeLists.txt"),
            ):
                if (deps / directory / marker).is_file():
                    options.append(f"-D{option}={(deps / directory).as_posix()}")
    else:
        options.append(f"-DCMAKE_BUILD_TYPE={config}")
    if "D3D12" in backends:
        dxc = find_shader_tool("dxc", env, "D3D12_DXC")
        options.extend([f"-DPRIMAL_D3D12_MIRROR_DXC={dxc}",
                        f"-DPRIMAL_D3D12_MIRROR_PYTHON={Path(sys.executable).as_posix()}"])
    if "Vulkan" in backends:
        for tool, option in (("glslangValidator", "PRIMAL_GLSLANG_VALIDATOR"),
                             ("spirv-val", "PRIMAL_SPIRV_VAL")):
            options.append(f"-D{option}={find_shader_tool(tool, env)}")
    if "Dawn" in backends:
        if not (ROOT / "third_party/dawn/CMakeLists.txt").is_file():
            raise ValueError("Missing pinned Dawn source at third_party/dawn")
        options.append("-DDAWN_FETCH_DEPENDENCIES=ON")
        for option in ("BUILD_SHARED_LIBS", "DAWN_BUILD_TESTS", "DAWN_BUILD_SAMPLES",
                       "DAWN_BUILD_PROTOBUF", "DAWN_USE_GLFW", "DAWN_ENABLE_VULKAN",
                       "DAWN_ENABLE_DESKTOP_GL", "DAWN_ENABLE_OPENGLES", "TINT_BUILD_TESTS",
                       "TINT_BUILD_SPV_READER", "TINT_BUILD_SPV_WRITER", "TINT_BUILD_GLSL_WRITER",
                       "TINT_BUILD_HLSL_WRITER"):
            options.append(f"-D{option}=OFF")
    return options


def run(argv, log, env):
    print(f"{log.name}: {json.dumps(argv)}", flush=True)
    with log.open("ab") as stream:
        stream.write((json.dumps(argv) + "\n").encode())
        stream.flush()
        subprocess.run(argv, cwd=ROOT, env=env, stdout=stream, stderr=subprocess.STDOUT, check=True)


def print_failure_log(log):
    # A parallel build may finish printing successful compile commands long
    # after the real error. Keep the first diagnostics as well as the tail.
    error_line = re.compile(r"\b(?:error(?:\s+[a-z]+\d+)?:|cmake error\b|fatal:|"
                            r"undefined references?\b|undefined symbols?\b|no rule to make target)",
                            re.IGNORECASE)
    diagnostics = {}
    tail = deque(maxlen=35)
    context_end = 0
    first_error = None
    with log.open(encoding="utf-8", errors="replace") as stream:
        for number, line in enumerate(stream, start=1):
            line = line.rstrip()[:1800]
            tail.append((number, line))
            if len(diagnostics) >= 24:
                continue
            if error_line.search(line):
                context_end = number + 2
                if first_error is None:
                    first_error = number
            if number <= context_end:
                diagnostics[number] = line
    for number, line in sorted({**diagnostics, **dict(tail)}.items()):
        print(f"[{log.name}:{number}] {line}")
    if tail and os.environ.get("GITHUB_ACTIONS") == "true":
        annotation = tail[-1][1]
        if first_error is not None:
            annotation = " ".join(diagnostics[n].strip() for n in range(first_error, first_error + 3)
                                  if n in diagnostics and diagnostics[n].strip())
        escaped = annotation.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
        print(f"::error title=Fluid {log.stem} failed::{escaped}")


def verify_products(system, backends, build, config):
    binary = {"Windows": build / "bin" / config / (TARGET + ".exe"),
              "Darwin": build / "artifacts" / config / TARGET,
              "Linux": ROOT / "Linux" / config / TARGET}[system]
    if not binary.is_file() or binary.stat().st_size == 0 or not os.access(binary, os.X_OK):
        raise ValueError(f"Expected built executable at {binary}")
    for backend, directory, extension, signature, header_size in (
        ("Vulkan", build / "Engine/Graphics/Vulkan/Shaders/Fluid", ".comp.spv", b"\x03\x02\x23\x07", 20),
        ("D3D12", ROOT / "EngineTest/shaders/d3d12/Fluid", ".comp.cso", b"DXBC", 32),
    ):
        if backend in backends:
            for name in SHADERS:
                shader = directory / (name + extension)
                with shader.open("rb") as stream:
                    if stream.read(4) != signature or shader.stat().st_size <= header_size:
                        raise ValueError(f"Invalid {backend} shader at {shader}")
    return binary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--backends", nargs="+", required=True, choices=("D3D12", "Vulkan", "Metal", "Dawn"))
    parser.add_argument("--config", choices=("Debug", "Release", "RelWithDebInfo", "MinSizeRel"), default="Release")
    parser.add_argument("--jobs", type=int, default=4)
    args = parser.parse_args(argv)
    if args.jobs < 1:
        parser.error("--jobs must be positive")
    build = args.build_dir.resolve()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    marker = output / "binary-path.txt"
    marker.unlink(missing_ok=True)
    configure_log, build_log = output / "configure.log", output / "build.log"
    cpu_log = output / "cpu-tests.log"
    configure_log.write_bytes(b"")
    build_log.write_bytes(b"")
    cpu_log.write_bytes(b"")
    log = configure_log
    try:
        env = os.environ.copy()
        system = platform.system()
        options = build_options(system, args.backends, args.config, env)
        run(["cmake", "-S", str(ROOT), "-B", str(build), *options], log, env)
        log = build_log
        cpu_targets = [f"TestFluid{case}" for case in CPU_CASES]
        run(["cmake", "--build", str(build), "--config", args.config, "--target", TARGET, *cpu_targets,
             "--parallel", str(args.jobs)], log, env)
        binary = verify_products(system, args.backends, build, args.config)
        log = cpu_log
        failed = []
        for case in CPU_CASES:
            test = f"UnitFluid{case}"
            try:
                run(["ctest", "--test-dir", str(build), "-C", args.config, "-R", f"^{test}$",
                     "--output-on-failure", "--no-tests=error"], log, env)
            except subprocess.CalledProcessError:
                failed.append(test)
        if failed:
            raise ValueError(f"CPU fluid reference tests failed: {', '.join(failed)}")
        marker.write_text(str(binary) + "\n", encoding="utf-8")
        print(binary)
        return 0
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        with log.open("a", encoding="utf-8") as stream:
            print(f"FAILED: {error}", file=stream)
        print_failure_log(log)
        print(f"Fluid build failed: {error} (see {log})", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
