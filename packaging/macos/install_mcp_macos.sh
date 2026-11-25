#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only OR LicenseRef-KDE-Accepted-GPL
# Install pixelcut-mcp on macOS targeting an external volume (/Volumes/MICRON_250GB by default)
# so the internal SSD stays clean, and configure Claude Desktop / Gemini / VS Code / Cursor.

set -euo pipefail

REPO_DIR="${REPO_DIR:-$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)}"
VENV_DIR="${VENV_DIR:-/Volumes/MICRON_250GB/pixelcut-mcp-venv}"
BIN_LINK="${BIN_LINK:-/usr/local/bin/pixelcut-mcp}"

echo "=== Installing pixelcut-mcp (venv: ${VENV_DIR}) ==="
if command -v uv >/dev/null 2>&1; then
  UV_CACHE_DIR="/Volumes/MICRON_250GB/.cache/uv" uv venv --python 3.12 "${VENV_DIR}"
  UV_CACHE_DIR="/Volumes/MICRON_250GB/.cache/uv" uv pip install --python "${VENV_DIR}/bin/python" -e "${REPO_DIR}/mcp"
else
  PY_BIN="$(command -v python3.12 || command -v python3.11 || command -v python3)"
  "${PY_BIN}" -m venv "${VENV_DIR}"
  "${VENV_DIR}/bin/pip" install --no-cache-dir -e "${REPO_DIR}/mcp"
fi

echo "[+] Verifying installation..."
PIXELCUT_ROOT="${REPO_DIR}" "${VENV_DIR}/bin/pixelcut-mcp" doctor
echo ""
echo "[+] To register with AI clients, run:"
echo "    PIXELCUT_ROOT=\"${REPO_DIR}\" ${VENV_DIR}/bin/pixelcut-mcp install-client claude-desktop --write"
echo "    PIXELCUT_ROOT=\"${REPO_DIR}\" ${VENV_DIR}/bin/pixelcut-mcp install-client gemini --write"
echo "    PIXELCUT_ROOT=\"${REPO_DIR}\" ${VENV_DIR}/bin/pixelcut-mcp install-client vscode --write"
