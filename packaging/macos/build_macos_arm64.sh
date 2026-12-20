#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
# Build PixelCut (personalized Kdenlive v26.08.3 + embedded MCP C++ bridge) for macOS Apple Silicon (arm64).
# Targets an external volume by default (e.g. /Volumes/MICRON_250GB) so the internal SSD stays clear.

set -euo pipefail

# Hollywood is the nickname for this KDE Craft install. The files live in CraftRoot.
CRAFT_ROOT="${CRAFT_ROOT:-/Volumes/MICRON_250GB/Hollywood}"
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
      python3 /tmp/CraftBootstrap.py --prefix "${CRAFT_ROOT}" --branch master
      source "${CRAFT_ROOT}/craft/craftenv.sh"
      craft --install-deps kdenlive
EOF
  exit 1
fi

# shellcheck disable=SC1091
# craftenv.sh reads CRAFT_PYTHON_BIN before it is set.
set +u
source "${CRAFT_ROOT}/craft/craftenv.sh"
set -u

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
# A local Craft build runs directly from the build tree. MLT looks for
# plugins inside the macOS bundle, and Qt looks for app data in Resources.
bundle="${BUILD_DIR}/bin/pixelcut.app/Contents"
mkdir -p "$bundle/PlugIns" "$bundle/Resources/export"
link_build_resource() {
  if [[ ! -e "$1" ]]; then
    echo "Missing build resource: $1" >&2
    return 1
  fi
  if [[ -e "$2" || -L "$2" ]]; then
    if [[ ! "$1" -ef "$2" ]]; then
      echo "Preserving conflicting bundle resource: $2" >&2
      return 1
    fi
  else
    ln -s "$1" "$2"
  fi
}
link_build_resource "$CRAFT_ROOT/plugins/mlt" "$bundle/PlugIns/mlt"
link_build_resource "$CRAFT_ROOT/plugins/frei0r-1" "$bundle/PlugIns/frei0r-1"
link_build_resource "$CRAFT_ROOT/share/mlt" "$bundle/Resources/mlt"
link_build_resource "$BUILD_DIR/bin/kdenlive_render" "$bundle/MacOS/kdenlive_render"
link_build_resource "$SRC_DIR/data/profiles.xml" "$bundle/Resources/export/profiles.xml"
link_build_resource "$SRC_DIR/data/effects/templates" "$bundle/Resources/effect-templates"
for asset in effects transitions layouts; do
  link_build_resource "$SRC_DIR/data/$asset" "$bundle/Resources/$asset"
done
echo "[+] Build succeeded. Running headless MCP C++ tests..."
MLT_PROFILES_PATH="${CRAFT_ROOT}/share/mlt/profiles" MLT_REPOSITORY="${CRAFT_ROOT}/plugins/mlt" \
  MLT_DATA="${CRAFT_ROOT}/share/mlt" QT_QPA_PLATFORM=offscreen \
  ctest --test-dir "${BUILD_DIR}" -R "^mcptest$" --no-tests=error --output-on-failure
echo "[+] To install app bundle: cmake --install ${BUILD_DIR}"
