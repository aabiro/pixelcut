"""Tests for MCP protocol surface (tools, resources, prompts), client installer, and security guardrails."""

from __future__ import annotations

import pytest
from starlette.applications import Starlette
from starlette.responses import JSONResponse
from starlette.routing import Route
from starlette.testclient import TestClient

from pixelcut_mcp.client_installer import generate_client_snippet
from pixelcut_mcp.config import RuntimeConfig
from pixelcut_mcp.security import LocalHttpSecurityMiddleware, ensure_non_destructive_output_path, is_allowed_origin
from pixelcut_mcp.server import create_mcp_server


@pytest.mark.asyncio
async def test_mcp_surface_counts_and_cap():
    cfg = RuntimeConfig.discover()
    mcp, _ = create_mcp_server(RuntimeConfig(**{**cfg.__dict__, "backend_preference": "standalone"}))
    tools = await mcp.list_tools()
    resources = await mcp.list_resources()
    prompts = await mcp.list_prompts()

    # Well under OpenAI/Copilot's 128-tool cap while providing full 11-domain parity
    assert 50 <= len(tools) <= 95, f"Tool count out of range: {len(tools)}"
    assert len(resources) == 9
    assert len(prompts) == 4

    tool_names = {t.name for t in tools}
    for required in (
        "editor_status",
        "timeline_execute_plan",
        "media_analyze_footage",
        "media_extract_contact_sheet",
        "multicam_sync_angles",
        "multicam_cut_sequence",
        "fade_apply",
        "effect_apply_style_recipe",
        "timeline_preview_frame",
        "render_start",
    ):
        assert required in tool_names


def test_http_security_middleware_origin_and_bearer():
    assert is_allowed_origin(None)
    assert is_allowed_origin("http://localhost:3000")
    assert is_allowed_origin("http://127.0.0.1:38421")
    assert not is_allowed_origin("https://evil.example.com")

    async def ok_endpoint(request):
        return JSONResponse({"ok": True})

    app = Starlette(routes=[Route("/mcp", ok_endpoint, methods=["POST", "GET"])])
    app.add_middleware(LocalHttpSecurityMiddleware, bearer_token="secret-token-123")
    client = TestClient(app)

    # Bad origin -> 403
    r = client.get("/mcp", headers={"Origin": "https://attacker.invalid", "Authorization": "Bearer secret-token-123"})
    assert r.status_code == 403

    # Missing/wrong token -> 401
    r = client.get("/mcp", headers={"Origin": "http://127.0.0.1:38421"})
    assert r.status_code == 401
    r = client.get("/mcp", headers={"Authorization": "Bearer wrong"})
    assert r.status_code == 401

    # Valid loopback origin + Bearer token -> 200
    r = client.get("/mcp", headers={"Origin": "http://localhost:5173", "Authorization": "Bearer secret-token-123"})
    assert r.status_code == 200 and r.json()["ok"] is True


def test_non_destructive_output_guard(tmp_path):
    src = tmp_path / "camera_raw.mp4"
    src.write_bytes(b"raw")
    with pytest.raises(ValueError, match="Refusing to overwrite source media file"):
        ensure_non_destructive_output_path(src, [src])
    safe = ensure_non_destructive_output_path(tmp_path / "final_export.mp4", [src])
    assert safe.name == "final_export.mp4"


def test_client_installer_all_clients():
    for c in ("claude-desktop", "claude-code", "gemini", "antigravity", "vscode", "cursor", "chatgpt", "grok"):
        snip = generate_client_snippet(c)
        assert snip["client"] in (c, "vscode")
        assert snip["transport"] in ("stdio", "streamable-http")


@pytest.mark.asyncio
async def test_mcp_stdio_end_to_end_handshake():
    """Spawn the real `pixelcut-mcp` CLI over stdio and verify live MCP initialize + tools/list + tool call."""
    import json
    import sys

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    server_params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "pixelcut_mcp.cli", "--backend", "standalone"],
    )
    async with stdio_client(server_params) as (read, write):
        async with ClientSession(read, write) as client:
            init = await client.initialize()
            assert init.server_info.name == "pixelcut-mcp"

            tools_resp = await client.list_tools()
            assert len(tools_resp.tools) >= 70

            res_resp = await client.list_resources()
            assert any(str(r.uri) == "editor://timeline/active" for r in res_resp.resources)

            prompts_resp = await client.list_prompts()
            prompt_names = {p.name for p in prompts_resp.prompts}
            assert {"best-highlight-cut", "multicam-scene-stitch", "film-noir-grade", "dialogue-rough-cut"}.issubset(prompt_names)

            call_resp = await client.call_tool("editor_status", {})
            assert not call_resp.is_error
            payload = json.loads(call_resp.content[0].text)
            assert payload["connected"] is True
            assert payload["brand"] == "pixelcut"


def test_mcp_streamable_http_app_security_and_route():
    """Verify real MCPServer.streamable_http_app() mounted with Origin + Bearer middleware."""
    from pixelcut_mcp.security import LocalHttpSecurityMiddleware

    cfg = RuntimeConfig.discover()
    mcp, _ = create_mcp_server(RuntimeConfig(**{**cfg.__dict__, "backend_preference": "standalone"}))
    app = mcp.streamable_http_app(streamable_http_path="/mcp", host="127.0.0.1")
    app.add_middleware(LocalHttpSecurityMiddleware, bearer_token="tok-xyz")

    with TestClient(app) as client:
        # Reject untrusted browser origin
        r_bad_origin = client.post(
            "/mcp",
            headers={"Origin": "https://evil.example", "Authorization": "Bearer tok-xyz"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert r_bad_origin.status_code == 403

        # Reject missing bearer token
        r_no_auth = client.post(
            "/mcp",
            headers={"Origin": "http://127.0.0.1:38421"},
            json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
        )
        assert r_no_auth.status_code == 401
