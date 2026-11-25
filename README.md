# PixelCut (Personalized Kdenlive v26.08.3 Fork + Full-Parity MCP Server)

**PixelCut** is a standalone, personalized fork of **Kdenlive `v26.08.3`** (upstream `.git` and KDE CI stripped; GPL-3.0 `COPYING` and `LICENSES/` retained) extended with a **two-layer Model Context Protocol (MCP)** automation engine so any AI client — **Claude Desktop**, **Claude Code**, **Gemini CLI / Antigravity**, **VS Code / GitHub Copilot**, **Cursor**, **ChatGPT**, and **Grok** — can control every editing capability via natural language.

## Architecture

1. **In-Tree C++ Automation Bridge (`src/mcp/`, linked into `kdenliveLib`)**
   - Cross-platform `QLocalServer` JSON-RPC 2.0 server (`0600` Unix socket / named pipe + 256-bit random session token).
   - Drives Kdenlive's live C++ models directly (`ProjectManager`, `KdenliveDoc`, `ProjectItemModel`, `TimelineItemModel`, `TimelineFunctions`, `EffectStackModel`, `EffectsRepository`, `TransitionsRepository`, `RenderRequest`, `SubtitleModel`, `MarkerListModel`, and direct `Mlt::Tractor` WYSIWYG frame grabs).
   - Groups multi-step AI edit plans (`transaction.execute`) into atomic `DocUndoStack` macros (1 `Cmd+Z` / `Ctrl+Z` undoes the entire edit; mid-batch failures roll back cleanly).
   - Supports both **Live GUI Mode** (default when running `pixelcut`) and **Headless Daemon Mode** (`pixelcut --mcp-daemon`).
2. **Cross-Client MCP Server & Multimodal Video Perception Engine (`mcp/`)**
   - Speaks official MCP (`mcp 2.x`) over **`stdio`** and **Streamable HTTP** (`127.0.0.1:38421/mcp` with `Origin` and Bearer token hardening).
   - Gives vision LLMs eyes & ears on footage via `media_probe`, `media_analyze_footage`, local Whisper transcription, sub-frame FFT audio cross-correlation multicam sync, and timecoded JPEG contact sheets returned as MCP `ImageContent`.
   - Includes a Day-1 `MltStandaloneBackend` that works immediately with FFmpeg/MLT even before compiling the C++ app.

## Building the Personalized C++ Editor

### Linux (Reproducible Docker Qt6/KF6/MLT 7.38+ Container)

```bash
docker build -t pixelcut-dev -f docker/Dockerfile.dev .
docker run --rm -v "$PWD":/workspace -w /workspace pixelcut-dev bash -lc '
  cmake -S /workspace -B /workspace/build-linux -G Ninja \
    -DRELEASE_BUILD=ON -DBUILD_MCP_BRIDGE=ON -DUSE_DBUS=OFF -DBUILD_RUN_QMLLINT=OFF
  cmake --build /workspace/build-linux --target kdenlive kdenlive_render mcptest -j "$(nproc)"
  QT_QPA_PLATFORM=offscreen ctest --test-dir /workspace/build-linux -R mcptest --output-on-failure
'
```

### macOS Apple Silicon (`arm64`)

```bash
./packaging/macos/build_macos_arm64.sh
```

## Running the MCP Server

See [mcp/README.md](mcp/README.md) for quick-start commands and one-command client installation (`pixelcut-mcp install-client <client>`).

## License

GNU General Public License v3.0 (`COPYING`, `LICENSES/`), derived from KDE Kdenlive `v26.08.3`.
