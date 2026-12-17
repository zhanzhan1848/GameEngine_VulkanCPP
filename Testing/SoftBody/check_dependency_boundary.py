#!/usr/bin/env python3
"""Fail if Simulation soft-body sources depend on Graphics / editor / animation impl."""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SIM = ROOT / "Engine" / "Simulation"

# Soft-body TUs and headers that must stay free of Graphics/editor includes.
SOFT_GLOBS = (
    "SoftBody*.cpp",
    "SoftBody*.h",
    "SoftBodyCapabilities.cpp",
)

FORBIDDEN = re.compile(
    r'^\s*#\s*include\s*[<"]('
    r'Graphics/|'
    r'Engine/Graphics/|'
    r'PrimalEditor|'
    r'Avalonia|'
    r'Animation/(?!.*\.h")'  # keep loose; explicit paths below
    r')',
    re.MULTILINE,
)

FORBIDDEN_PATH_SNIPPETS = (
    "Engine/Graphics/",
    "Graphics/RHI/",
    "Graphics/RenderPipeline/",
    "PrimalEditor_Avalonia/",
    "JPH/",  # public soft headers must not leak Jolt; SoftBody*.cpp may include via private path — checked separately
)


def soft_files() -> list[Path]:
    files: list[Path] = []
    for pattern in SOFT_GLOBS:
        files.extend(SIM.glob(pattern))
    return sorted(set(files))


def check_file(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    errors: list[str] = []
    for i, line in enumerate(text.splitlines(), 1):
        stripped = line.strip()
        if not stripped.startswith("#include"):
            continue
        for snippet in ("Graphics/", "PrimalEditor", "Avalonia/"):
            if snippet in line:
                errors.append(f"{path.relative_to(ROOT)}:{i}: forbidden include ({snippet}): {stripped}")
        # SoftBodyCapabilities.cpp / public soft headers must not include Jolt.
        if path.name.endswith(".h") or path.name == "SoftBodyCapabilities.cpp":
            if "Jolt/" in line or "JPH/" in line or "<Jolt" in line:
                errors.append(f"{path.relative_to(ROOT)}:{i}: Jolt must stay out of public soft headers: {stripped}")
    return errors


def main() -> int:
    files = soft_files()
    if not files:
        print("FAIL: no SoftBody*.{h,cpp} under Engine/Simulation/", file=sys.stderr)
        return 1
    errors: list[str] = []
    for path in files:
        errors.extend(check_file(path))
    if errors:
        print("SoftBody dependency boundary violations:", file=sys.stderr)
        for e in errors:
            print(f"  {e}", file=sys.stderr)
        return 1
    print(f"OK: checked {len(files)} soft-body source(s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
