"""Compile a Vulkan material-emission GBuffer fragment from its host's base shader."""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent


def surface_fragment(source):
    insertions = {
        "@location(3) velocity: vec2<f32>,": "@location(4) emission: vec4<f32>,",
        "let scaled_uv = fract(in.uv * mat.uv_scale);": """
    let record = surface_record(in.material_id);
    if (!surface_covered(record, scaled_uv)) { discard; }
    out.emission = vec4<f32>(surface_emission(record, scaled_uv, dot(in.normal, geomN) >= 0.0), 1.0);"""
    }
    for anchor, addition in insertions.items():
        if source.count(anchor) != 1:
            raise ValueError(f"Expected exactly one shader insertion point {anchor!r}")
        source = source.replace(anchor, anchor + "\n    " + addition)
    return source + "\n" + (ROOT / "WorldSurfaceMaterial.wgsl").read_text()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        variant = Path(directory) / "draw.wgsl"
        variant.write_text(surface_fragment((ROOT / "GPUDrivenDraw.wgsl").read_text()))
        out = ROOT / "GPUDrivenDrawSurface.spv"
        subprocess.run(["naga", str(variant), str(out)], check=True)
        subprocess.run(["spirv-val", str(out)], check=True)
