#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
# Build PixelCut (personalized Kdenlive v26.08.3 + embedded MCP C++ bridge) for macOS Apple Silicon (arm64).
# Targets an external volume by default (e.g. /Volumes/MICRON_250GB) so the internal SSD stays clear.

set -euo pipefail

CRAFT_ROOT="${CRAFT_ROOT:-/Volumes/MICRON_250GB/CraftRoot}"
SRC_DIR="${SRC_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
BUILD_DIR="${BUILD_DIR:-/Volumes/MICRON_250GB/pixelcut-build}"
INSTALL_DIR="${INSTALL_DIR:-/Volumes/MICRON_250GB/Applications}"
JOBS="${JOBS:-$(sysctl -n hw.ncpu 2>/dev/null || echo 8)}"

echo "=== PixelCut macOS arm64 Build ==="
echo "Source:      ${SRC_DIR}"
echo "Craft root:  ${CRAFT_ROOT}"
echo "Build dir:   ${BUILD_DIR}"
echo "Install dir: ${INSTALL_DIR}"

if [ ! -d "${CRAFT_ROOT}" ]; then
  cat <<EOF
[!] CraftRoot not found at ${CRAFT_ROOT}.
    Bootstrap KDE Craft onto the external volume first:
      mkdir -p "${CRAFT_ROOT}"
      curl -sSf https://raw.githubusercontent.com/KDE/craft/master/setup/CraftBootstrap.py -o /tmp/CraftBootstrap.py
      python3 /tmp/CraftBootstrap.py --prefix "${CRAFT_ROOT}" --branch release/26.08
      source "${CRAFT_ROOT}/craft/craftenv.sh"
      craft --install-deps kdenlive
EOF
  exit 1
fi

# shellcheck disable=SC1091
source "${CRAFT_ROOT}/craft/craftenv.sh"

cmake -S "${SRC_DIR}" -B "${BUILD_DIR}" -G Ninja \
  -DCMAKE_BUILD_TYPE=RelWithDebInfo \
  -DCMAKE_PREFIX_PATH="${CRAFT_ROOT}" \
  -DCMAKE_INSTALL_PREFIX="${INSTALL_DIR}" \
  -DRELEASE_BUILD=ON \
  -DBUILD_MCP_BRIDGE=ON \
  -DBUILD_TESTING=ON \
  -DUSE_DBUS=OFF \
  -DBUILD_RUN_QMLLINT=OFF

cmake --build "${BUILD_DIR}" -j "${JOBS}"
echo "[+] Build succeeded. Running headless MCP C++ tests..."
QT_QPA_PLATFORM=offscreen ctest --test-dir "${BUILD_DIR}" -R "mcp" --output-on-failure || true
echo "[+] To install app bundle: cmake --install ${BUILD_DIR}"
