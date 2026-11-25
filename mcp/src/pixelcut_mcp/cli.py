"""Command-line entrypoint for `pixelcut-mcp` (stdio, Streamable HTTP, client installer, doctor)."""

from __future__ import annotations

import argparse
import json
import sys

import uvicorn
from starlette.middleware import Middleware

from . import BRAND_DISPLAY_NAME, BRAND_SLUG, __version__
from .client_installer import generate_client_snippet, merge_client_config
from .config import RuntimeConfig
from .security import LocalHttpSecurityMiddleware, generate_token
from .server import create_mcp_server


def _run_http(
    host: str,
    port: int,
    bearer_token: str | None,
    allowed_origins: list[str],
    cfg: RuntimeConfig,
) -> None:
    mcp, _ = create_mcp_server(cfg)
    # Bind strictly to loopback unless caller explicitly passes a bearer token
    if host not in ("127.0.0.1", "localhost", "::1") and not bearer_token:
        bearer_token = generate_token()
        print(
            f"[{BRAND_SLUG}-mcp] Non-loopback host '{host}' requested; auto-generated Bearer token: {bearer_token}",
            file=sys.stderr,
        )

    app = mcp.streamable_http_app(streamable_http_path="/mcp", host=host)
    app.add_middleware(
        LocalHttpSecurityMiddleware,
        bearer_token=bearer_token,
        allowed_origins=allowed_origins,
    )
    print(
        f"[{BRAND_SLUG}-mcp] Streamable HTTP MCP listening on http://{host}:{port}/mcp "
        f"(bearer_auth={'on' if bearer_token else 'off'})",
        file=sys.stderr,
    )
    uvicorn.run(app, host=host, port=port, log_level="warning")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog=f"{BRAND_SLUG}-mcp",
        description=f"{BRAND_DISPLAY_NAME} ({__version__}) — Full-parity video editing MCP server.",
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument(
        "--transport",
        choices=("stdio", "http"),
        default="stdio",
        help="MCP transport protocol (default: stdio for Claude/Gemini/VS Code/Cursor; http for Streamable HTTP).",
    )
    p.add_argument("--host", default="127.0.0.1", help="Bind host for Streamable HTTP (default: 127.0.0.1).")
    p.add_argument("--port", type=int, default=38421, help="Bind port for Streamable HTTP (default: 38421).")
    p.add_argument("--bearer-token", default=None, help="Require Authorization: Bearer <token> on HTTP requests.")
    p.add_argument("--allow-origin", action="append", default=[], help="Additional allowed Origin for HTTP CORS/DNS-rebinding check.")
    p.add_argument(
        "--backend",
        choices=("auto", "native", "standalone"),
        default=None,
        help="Override backend selection (auto prefers live GUI -> standalone; native spawns --mcp-daemon).",
    )

    sub = p.add_subparsers(dest="subcommand")

    inst = sub.add_parser("install-client", help="Generate or install MCP config for an AI client.")
    inst.add_argument(
        "client",
        choices=("claude-desktop", "claude-code", "gemini", "antigravity", "vscode", "copilot", "cursor", "chatgpt", "grok"),
    )
    inst.add_argument("--write", action="store_true", help="Write/merge into the client's config file on disk.")
    inst.add_argument("--port", type=int, default=38421, help="HTTP port for chatgpt/grok snippets.")

    sub.add_parser("doctor", help="Inspect detected binaries, data catalog counts, and running PixelCut instances.")
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    cfg = RuntimeConfig.discover()
    if args.backend:
        cfg = RuntimeConfig(**{**cfg.__dict__, "backend_preference": args.backend})

    if args.subcommand == "install-client":
        if args.write:
            out = merge_client_config(args.client)
        else:
            out = generate_client_snippet(args.client, http_port=args.port)
        print(json.dumps(out, indent=2))
        return 0

    if args.subcommand == "doctor":
        _, session = create_mcp_server(cfg)
        print(json.dumps({
            "version": __version__,
            "repo_root": str(cfg.repo_root),
            "data_dir": str(cfg.data_dir),
            "ffmpeg": cfg.ffmpeg_bin,
            "ffprobe": cfg.ffprobe_bin,
            "melt": cfg.melt_bin,
            "pixelcut_bin": cfg.pixelcut_bin,
            "status": session.active.status(),
        }, indent=2))
        return 0

    if args.transport == "http":
        _run_http(args.host, args.port, args.bearer_token, args.allow_origin, cfg)
        return 0

    mcp, _ = create_mcp_server(cfg)
    mcp.run(transport="stdio")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
