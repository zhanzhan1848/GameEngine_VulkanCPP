#!/usr/bin/env python3
"""Build the Vulkan environment visibility trace variants."""
import hashlib
from pathlib import Path
import subprocess
import tempfile


def build(output_name, define, *, touch_if_unchanged=False):
    shaders = Path(__file__).resolve().parents[1] / 'Engine/Graphics/Vulkan/shaders/Lumen'
    with tempfile.TemporaryDirectory(prefix="primal-env-trace-") as tmp:
        output = Path(tmp) / output_name
        subprocess.run(['glslangValidator', '--quiet', '-V', '-I' + str(shaders), define,
                        '--source-entrypoint', 'main', '-e', 'main',
                        str(shaders / 'EnvironmentVisibility.comp'), '-o', str(output)], check=True)
        subprocess.run(['spirv-val', '--target-env', 'vulkan1.2', str(output)], check=True)
        data = output.read_bytes()
        dest = shaders / output_name
        if touch_if_unchanged and dest.exists() and dest.read_bytes() == data:
            dest.touch()
        else:
            dest.write_bytes(data)
        print(output_name, hashlib.sha256(data).hexdigest())


if __name__ == '__main__':
    build('EnvironmentVisibility_trace_pair.comp.spv', '-DENV_VIS_PAIR=1', touch_if_unchanged=True)
