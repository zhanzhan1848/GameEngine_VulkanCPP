"""Compile a WGSL test module with the engine's quoted shader includes."""

from pathlib import Path
import re
import subprocess
import sys
import tempfile


def expand(source):
    def include(match):
        return expand(source.parent / match[1])

    return re.sub(r'^#include\s*"([^"]+)"[^\n]*', include,
                  source.read_text(encoding="utf-8"), flags=re.MULTILINE)


def compile_shader(compiler, source, output):
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temporary:
        wgsl = Path(temporary) / source.name
        wgsl.write_text(expand(source), encoding="utf-8")
        module = wgsl.with_suffix(".spv")
        subprocess.run([compiler, wgsl, module], check=True)
        module.replace(output)


if __name__ == "__main__":
    compile_shader(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]))
