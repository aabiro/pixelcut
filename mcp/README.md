# PixelCut MCP Server (`pixelcut-mcp`)

Full-parity **Model Context Protocol (MCP)** server and multimodal video perception engine for **PixelCut** (our personalized Kdenlive `v26.08.3` fork).

Designed for zero custom UI — works directly from **Claude Desktop**, **Claude Code**, **Gemini CLI / Antigravity**, **VS Code / GitHub Copilot**, **Cursor**, **ChatGPT**, and **Grok**.

## Quick Start

```bash
cd mcp
uv venv && uv pip install -e ".[dev]"

# Verify binaries, indexed Kdenlive XML effect catalog, and active backend
uv run pixelcut-mcp doctor
```

Optional local Whisper speech-to-text:
```bash
uv pip install -e ".[whisper]"
```

## Connecting Your AI Clients

Print (or auto-merge with `--write`) the exact configuration for any client:

```bash
uv run pixelcut-mcp install-client claude-desktop
uv run pixelcut-mcp install-client claude-code
uv run pixelcut-mcp install-client gemini
uv run pixelcut-mcp install-client antigravity
uv run pixelcut-mcp install-client vscode
uv run pixelcut-mcp install-client cursor
uv run pixelcut-mcp install-client chatgpt
uv run pixelcut-mcp install-client grok
```

### Streamable HTTP Mode (ChatGPT / Grok / Remote IDE)

```bash
uv run pixelcut-mcp --transport http --host 127.0.0.1 --port 38421 --bearer-token "$PIXELCUT_MCP_TOKEN"
```

Exposes `http://127.0.0.1:38421/mcp` with strict `Origin` header validation and constant-time Bearer token auth.

## Backend Modes

- **`native-gui`**: Automatically attaches over `0600` Unix socket + 256-bit token auth to a running PixelCut GUI window (edits appear live on screen and group into single `Cmd+Z` `DocUndoStack` macros).
- **`native-headless`**: Auto-spawns `pixelcut --mcp-daemon` (`QT_QPA_PLATFORM=offscreen`) using the exact compiled C++ `kdenliveLib` + MLT engine.
- **`standalone-mlt`**: Day-1 zero-compile fallback driving FFmpeg/MLT directly and emitting lossless Kdenlive `.kdenlive` project files + full MP4 renders.

## Example Natural-Language Prompts

- *"Take the best 20 sec cut you can of `/path/to/clip.mp4`, ensure it has a beginning, middle, and end."*
- *"Put a beginning scene with a fade out to black before stitching the best parts of camera angle 1 and 3."*
- *"Make this video in black and white film noir style and show me a before/after frame."*
