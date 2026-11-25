"""Client configuration generator for Claude Desktop, Claude Code, Gemini CLI/Antigravity, VS Code/Copilot, Cursor, ChatGPT, and Grok."""

from __future__ import annotations

import json
import platform
import shutil
import sys
from pathlib import Path
from typing import Any

from . import BRAND_SLUG


def _default_mcp_command() -> tuple[str, list[str]]:
    exe = shutil.which(f"{BRAND_SLUG}-mcp")
    if exe:
        return exe, []
    # Fallback to running directly via uv / current venv python
    return sys.executable, ["-m", "pixelcut_mcp.cli"]


def _client_config_path(client: str) -> Path | None:
    sys_name = platform.system()
    home = Path.home()
    if client == "claude-desktop":
        if sys_name == "Darwin":
            return home / "Library" / "Application Support" / "Claude" / "claude_desktop_config.json"
        if sys_name == "Windows":
            return home / "AppData" / "Roaming" / "Claude" / "claude_desktop_config.json"
        return home / ".config" / "Claude" / "claude_desktop_config.json"
    if client == "cursor":
        return home / ".cursor" / "mcp.json"
    if client == "gemini":
        return home / ".gemini" / "settings.json"
    if client == "antigravity":
        return home / ".gemini" / "antigravity" / "mcp_config.json"
    if client == "vscode":
        return Path.cwd() / ".vscode" / "mcp.json"
    return None


def generate_client_snippet(client: str, http_port: int = 38421, bearer_token: str | None = None) -> dict[str, Any]:
    """Return exact MCP configuration snippet + instructions for the requested AI client."""
    c = client.lower().strip()
    cmd, args = _default_mcp_command()

    if c in ("claude-desktop", "cursor", "gemini", "antigravity"):
        snippet = {
            "mcpServers": {
                BRAND_SLUG: {
                    "command": cmd,
                    "args": args,
                }
            }
        }
        return {
            "client": c,
            "transport": "stdio",
            "config_path": str(_client_config_path(c) or ""),
            "snippet": snippet,
        }

    if c == "claude-code":
        cmd_str = " ".join([cmd, *args])
        return {
            "client": "claude-code",
            "transport": "stdio",
            "cli_command": f"claude mcp add {BRAND_SLUG} -- {cmd_str}",
            "snippet": {"mcpServers": {BRAND_SLUG: {"command": cmd, "args": args}}},
        }

    if c in ("vscode", "copilot"):
        snippet = {
            "servers": {
                BRAND_SLUG: {
                    "type": "stdio",
                    "command": cmd,
                    "args": args,
                }
            }
        }
        return {
            "client": "vscode",
            "transport": "stdio",
            "config_path": str(_client_config_path("vscode")),
            "snippet": snippet,
        }

    if c in ("chatgpt", "grok", "http"):
        headers = {"Authorization": f"Bearer {bearer_token}"} if bearer_token else {}
        return {
            "client": c,
            "transport": "streamable-http",
            "start_server_command": f"{cmd} {' '.join(args)} --transport http --host 127.0.0.1 --port {http_port}".strip(),
            "endpoint_url": f"http://127.0.0.1:{http_port}/mcp",
            "headers": headers,
            "note": (
                "For remote web connectors (ChatGPT / Grok), expose 127.0.0.1:<port>/mcp securely via "
                "Tailscale Funnel or Cloudflare Tunnel with --bearer-token enabled."
            ),
        }

    raise ValueError(
        f"Unsupported client '{client}'. Choose one of: "
        "claude-desktop, claude-code, gemini, antigravity, vscode, cursor, chatgpt, grok."
    )


def merge_client_config(client: str) -> dict[str, Any]:
    """Safely merge PixelCut MCP entry into the client's JSON config file without clobbering existing servers."""
    info = generate_client_snippet(client)
    cfg_path_str = info.get("config_path")
    if not cfg_path_str:
        return {"written": False, **info}

    cfg_path = Path(cfg_path_str)
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    existing: dict[str, Any] = {}
    if cfg_path.is_file():
        existing = json.loads(cfg_path.read_text(encoding="utf-8"))

    snippet = info["snippet"]
    top_key = "servers" if "servers" in snippet else "mcpServers"
    existing.setdefault(top_key, {})
    existing[top_key][BRAND_SLUG] = snippet[top_key][BRAND_SLUG]
    cfg_path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
    return {"written": True, "path": str(cfg_path), **info}
