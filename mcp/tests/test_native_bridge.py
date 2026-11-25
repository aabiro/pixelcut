"""Tests for NativeBridgeBackend (Unix socket JSON-RPC 2.0 + 256-bit token auth + real --mcp-daemon integration)."""

from __future__ import annotations

import base64
import io
import json
import os
import socket
import threading
from pathlib import Path

import pytest
from PIL import Image

from pixelcut_mcp.backend.native import NativeBridgeBackend, discover_running_instances
from pixelcut_mcp.config import RuntimeConfig
from pixelcut_mcp.security import generate_token


def _start_mock_bridge(sock_path: Path, expected_token: str) -> tuple[socket.socket, threading.Thread, threading.Event]:
    stop_ev = threading.Event()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(sock_path))
    os.chmod(sock_path, 0o600)
    srv.listen(2)
    srv.settimeout(0.2)

    def _serve():
        while not stop_ev.is_set():
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            authed = False
            buf = bytearray()
            with conn:
                conn.settimeout(1.0)
                while not stop_ev.is_set():
                    try:
                        chunk = conn.recv(4096)
                    except socket.timeout:
                        continue
                    except OSError:
                        break
                    if not chunk:
                        break
                    buf.extend(chunk)
                    while (nl := buf.find(b"\n")) >= 0:
                        line = bytes(buf[:nl])
                        del buf[: nl + 1]
                        req = json.loads(line.decode("utf-8"))
                        rid = req.get("id")
                        method = req.get("method")
                        params = req.get("params") or {}
                        if method == "auth.hello":
                            if params.get("token") == expected_token:
                                authed = True
                                resp = {"jsonrpc": "2.0", "id": rid, "result": {"authenticated": True, "mode": "gui"}}
                            else:
                                resp = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32001, "message": "Invalid token"}}
                        elif not authed:
                            resp = {"jsonrpc": "2.0", "id": rid, "error": {"code": -32001, "message": "Auth required"}}
                        elif method == "editor.status":
                            resp = {"jsonrpc": "2.0", "id": rid, "result": {"connected": True, "brand": "pixelcut", "clip_count": 3}}
                        else:
                            resp = {"jsonrpc": "2.0", "id": rid, "result": {"ok": True, "echo": method}}
                        conn.sendall((json.dumps(resp) + "\n").encode("utf-8"))
        srv.close()

    t = threading.Thread(target=_serve, daemon=True)
    t.start()
    return srv, t, stop_ev


def test_native_bridge_token_auth_and_discovery(tmp_path: Path):
    sock_path = tmp_path / "mock-pixelcut.sock"
    inst_dir = tmp_path / "instances"
    inst_dir.mkdir()
    tok = generate_token()
    _, t, stop_ev = _start_mock_bridge(sock_path, tok)

    try:
        # Bad token must be rejected
        with pytest.raises((PermissionError, RuntimeError)):
            NativeBridgeBackend(str(sock_path), "bad-token")

        # Stale PID discovery record should be pruned; live PID should be discovered
        (inst_dir / "9999999.json").write_text(json.dumps({"pid": 9999999, "socket": "/nonexistent.sock", "token": "x"}))
        (inst_dir / f"{os.getpid()}.json").write_text(
            json.dumps({"pid": os.getpid(), "socket": str(sock_path), "token": tok, "mode": "gui"})
        )
        found = discover_running_instances(inst_dir, prune_stale=True)
        assert len(found) == 1
        assert not (inst_dir / "9999999.json").exists()

        client = NativeBridgeBackend.connect_existing(inst_dir)
        assert client is not None
        assert client.mode == "native-gui"
        st = client.status()
        assert st["connected"] is True and st["clip_count"] == 3
        client.close()
    finally:
        stop_ev.set()
        t.join(timeout=2)


@pytest.mark.skipif(not os.environ.get("PIXELCUT_PIXELCUT_BIN"), reason="Set PIXELCUT_PIXELCUT_BIN to run live C++ --mcp-daemon E2E test")
def test_real_cpp_mcp_daemon_e2e():
    """Spawns the real compiled C++ `pixelcut --mcp-daemon` binary and exercises live MLT editing + PNG preview over IPC."""
    cfg = RuntimeConfig.discover()
    daemon = NativeBridgeBackend.spawn_headless_daemon(cfg)
    try:
        assert daemon.mode == "native-headless"
        st = daemon.status()
        assert st["connected"] is True
        assert st["brand"] == "pixelcut"

        tx = daemon.call("transaction.execute", {
            "label": "Python MCP -> C++ MLT test",
            "ops": [
                {"method": "bin.create_color_clip", "params": {"color": "#3366ff", "duration_frames": 60, "name": "Blue"}, "as": "blue"},
                {"method": "clip.insert", "params": {"bin_id": "$ref:blue.bin_id", "track_id": "V1", "position_frame": 0}},
            ],
        })
        assert tx["ok"] is True
        assert tx["duration_frames"] == 60

        prev = daemon.call("preview.frame", {"frame": 10, "max_width": 320})
        assert prev["ok"] is True
        img = Image.open(io.BytesIO(base64.b64decode(prev["image_base64"]))).convert("RGB")
        r, g, b = img.getpixel((img.width // 2, img.height // 2))
        assert b > r + 100, f"Expected blue frame from C++ MLT tractor, got RGB=({r},{g},{b})"

        daemon.call("editor.undo", {"steps": 1})
        assert daemon.status()["clip_count"] == 0
    finally:
        daemon.close()
