#!/usr/bin/env bash
# Cursor Cloud Agents install — Linux toolchain only for GameEngine_VulkanCPP.
# Idempotent. Do NOT cmake --build / make the engine here (Linux source gates
# are incomplete; a full build would fail the environment snapshot).
set -euo pipefail

export DEBIAN_FRONTEND=noninteractive

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$REPO_ROOT"

echo "[cloud-install] repo root: $REPO_ROOT"

sudo apt-get update
# NOTE: package is glslc / libshaderc-dev — NOT "shaderc" (does not exist on Ubuntu).
# libvulkan-volk-dev is zeux/volk; do NOT confuse with libvolk-dev (GNU Radio VOLK).
sudo apt-get install -y --no-install-recommends \
  build-essential \
  g++-14 \
  libstdc++-14-dev \
  clang \
  cmake \
  ninja-build \
  pkg-config \
  git \
  libc6-dev \
  libvulkan-dev \
  vulkan-tools \
  vulkan-validationlayers \
  mesa-vulkan-drivers \
  glslc \
  libshaderc-dev \
  glslang-tools \
  libvulkan-volk-dev \
  libx11-dev \
  libxext-dev \
  libxrandr-dev \
  libxi-dev \
  libxinerama-dev \
  libxcursor-dev \
  libwayland-dev

# Align g++ default with GCC 14 + matching libstdc++ headers (fixes Clang/GCC
# 13↔14 -lstdc++ / include_next mismatches seen on the default cloud image).
if [[ -x /usr/bin/g++-14 ]]; then
  sudo update-alternatives --install /usr/bin/g++ g++ /usr/bin/g++-14 140
  sudo update-alternatives --set g++ /usr/bin/g++-14 || true
fi
if [[ -x /usr/bin/gcc-14 ]]; then
  sudo update-alternatives --install /usr/bin/gcc gcc /usr/bin/gcc-14 140
  sudo update-alternatives --set gcc /usr/bin/gcc-14 || true
fi
# Prefer g++ as the system c++ driver when alternatives exist.
if [[ -x /usr/bin/g++ ]]; then
  sudo update-alternatives --install /usr/bin/c++ c++ /usr/bin/g++ 100 || true
fi

# Debian/Ubuntu ship volk as /usr/include/volk.h; engine includes <volk/volk.h>.
if [[ -f /usr/include/volk.h ]]; then
  sudo mkdir -p /usr/include/volk
  sudo ln -sfn ../volk.h /usr/include/volk/volk.h
  if [[ -f /usr/include/volk.c ]]; then
    sudo ln -sfn ../volk.c /usr/include/volk/volk.c
  fi
fi

# Premake binary is checked in without +x; scripts dir may appear later.
if [[ -f Premake/premake5 ]]; then
  chmod +x Premake/premake5
fi
if [[ -f GenerateProjectFiles.sh ]]; then
  chmod +x GenerateProjectFiles.sh
fi
if [[ -d Premake/scripts ]]; then
  find Premake/scripts -type f -exec chmod +x {} +
fi

echo "[cloud-install] toolchain probes"
g++ --version | head -n 1
echo '#include <cstdlib>
int main() { return 0; }' > /tmp/cloud-install-probe.cpp
g++ -x c++ /tmp/cloud-install-probe.cpp -fsyntax-only
command -v glslc >/dev/null
glslc --version | head -n 1
test -f /usr/include/volk/volk.h
command -v vulkaninfo >/dev/null

# Optional lavapipe software ICD smoke (headless; do not require DISPLAY).
# Ubuntu 24.04 ships lvp_icd.json; some distros use lvp_icd.x86_64.json.
LVP_ICD=""
for candidate in \
  /usr/share/vulkan/icd.d/lvp_icd.json \
  /usr/share/vulkan/icd.d/lvp_icd.x86_64.json
do
  if [[ -f "$candidate" ]]; then
    LVP_ICD="$candidate"
    break
  fi
done
if [[ -n "$LVP_ICD" ]]; then
  echo "[cloud-install] lavapipe ICD present: $LVP_ICD"
  # Unset DISPLAY so vulkaninfo uses headless lavapipe instead of broken X11.
  mkdir -p /tmp/cloud-install-xdg
  env -u DISPLAY \
    XDG_RUNTIME_DIR=/tmp/cloud-install-xdg \
    VK_ICD_FILENAMES="$LVP_ICD" \
    vulkaninfo --summary >/tmp/cloud-install-vulkaninfo.txt 2>&1 \
    || echo "[cloud-install] vulkaninfo summary skipped (non-fatal)"
else
  echo "[cloud-install] WARNING: lavapipe ICD not found"
fi

echo "[cloud-install] OK — packages + probes only; engine build intentionally skipped"
