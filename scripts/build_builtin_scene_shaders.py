"""Regenerate native built-in scene pipelines from the WebGPU source."""
from argparse import ArgumentParser
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1] / "Engine/Graphics"
WGSL = ROOT / "Dawn/shaders/ForwardScene"
ENTRIES = {"DisplayHDR": "Illustration", "Monochrome": "Illustration", "Comic": "Illustration", "Anime": "Illustration",
           "DeferredMultiLight": "DeferredMultiLight"}


def compile_spirv(source, entry, target):
    run(["naga", "--compact", "--entry-point", entry, source, target], check=True)
    run(["spirv-val", "--target-env", "vulkan1.1", target], check=True)


def build_vulkan_multilight(target, naga="naga"):
    # The Vulkan shadow target holds the cascades in a D32 array.
    shader = (WGSL / "DeferredMultiLight.wgsl").read_text(encoding="utf-8")
    with TemporaryDirectory() as directory:
        variant = Path(directory) / "DeferredMultiLightArray.wgsl"
        variant.write_text(shader.replace("shadowMap: texture_depth_2d;", "shadowMap: texture_depth_2d_array;")
                           .replace("textureLoad(shadowMap, tap, 0)", "textureLoad(shadowMap, tap, 0, 0)"), encoding="utf-8")
        run([naga, "--compact", "--entry-point", "DeferredMultiLight", variant, target], check=True)


def generate(folder, check):
    for entry, module in ENTRIES.items():
        source = WGSL / (module + ".wgsl")
        spirv = folder / (entry + ".frag.spv")
        compile_spirv(source, entry, spirv)
        msl = folder / (entry + ".metal")
        hlsl = folder / (entry + ".frag.hlsl")
        run(["spirv-cross", spirv, "--msl", "--msl-decoration-binding",
             "--output", msl], check=True)
        run(["spirv-cross", spirv, "--hlsl", "--shader-model", "60",
             "--output", hlsl], check=True)
        artifacts = [(msl, "Metal/shaders/Forward"), (spirv, "Vulkan/shaders/Forward"),
                     (hlsl, "RHI/Platforms/D3D12/Shaders/Forward")]
        if entry == "DeferredMultiLight":
            # Blit.vert writes UV at r0 and SV_Position at r1. SPIRV-Cross
            # drops the unused UV and DXC otherwise assigns position to r0.
            position = "    float4 gl_FragCoord : SV_Position;"
            source_text = hlsl.read_text(encoding="utf-8")
            hlsl.write_text(source_text.replace(position, "    float2 unusedUV : TEXCOORD0;\n" + position), encoding="utf-8")
            array_spirv = folder / "DeferredMultiLightArray.frag.spv"
            build_vulkan_multilight(array_spirv)
            run(["spirv-val", "--target-env", "vulkan1.1", array_spirv], check=True)
            artifacts.append((array_spirv, "Vulkan/shaders/Forward"))
        for artifact, directory in artifacts:
            target = ROOT / directory / artifact.name
            data = artifact.read_bytes()
            if artifact.suffix == ".metal":
                # SPIRV-Cross versions differ on the trailing empty line.
                data = data.rstrip(b"\n") + b"\n"
            if target.is_file() and target.read_bytes() == data:
                continue
            if check:
                raise SystemExit(f"Stale built-in shader: {target}")
            target.write_bytes(data)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--vulkan-multilight", type=Path, metavar="SPV")
    args = parser.parse_args()
    if args.vulkan_multilight:
        build_vulkan_multilight(args.vulkan_multilight)
    else:
        with TemporaryDirectory() as directory:
            generate(Path(directory), args.check)
