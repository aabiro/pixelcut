"""Native IPC client talking JSON-RPC 2.0 over QLocalServer Unix socket / Windows named pipe to the in-tree C++ PixelCut bridge."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import time
from pathlib import Path
from typing import Any, Optional

from ..config import RuntimeConfig
from .base import EditorBackend


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def discover_running_instances(instances_dir: Path, prune_stale: bool = True) -> list[dict[str, Any]]:
    """Inspect ~/.local/share/pixelcut/instances/*.json for live GUI or headless daemon instances."""
    live: list[dict[str, Any]] = []
    if not instances_dir.is_dir():
        return live
    for f in sorted(instances_dir.glob("*.json")):
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
            pid = int(data.get("pid", 0))
            sock_path = data.get("socket", "")
            alive = _pid_alive(pid) and (not sock_path or Path(sock_path).exists() or sock_path.startswith("\\\\.\\pipe\\"))
            if alive:
                data["record_file"] = str(f)
                live.append(data)
            elif prune_stale:
                f.unlink(missing_ok=True)
        except Exception:
            continue
    # Prefer live GUI instances before headless daemons
    live.sort(key=lambda x: (0 if x.get("mode") == "gui" else 1, -int(x.get("started_at_epoch", 0))))
    return live


class NativeBridgeBackend(EditorBackend):
    """JSON-RPC 2.0 client for the embedded C++ src/mcp/McpServer inside PixelCut."""

    def __init__(
        self,
        socket_path: str,
        token: str,
        instance_mode: str = "gui",
        pid: int = 0,
        owned_process: Optional[subprocess.Popen] = None,
        timeout_sec: float = 120.0,
    ):
        self.socket_path = socket_path
        self.token = token
        self._instance_mode = instance_mode
        self.pid = pid
        self._owned_process = owned_process
        self.timeout_sec = timeout_sec
        self._sock: Optional[socket.socket] = None
        self._recv_buf = bytearray()
        self._req_id = 0
        self._connect_and_auth()

    @property
    def mode(self) -> str:
        return f"native-{self._instance_mode}"

    def _connect_and_auth(self) -> None:
        if not hasattr(socket, "AF_UNIX"):
            raise RuntimeError("Unix domain sockets unavailable on this platform.")
        s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        s.settimeout(self.timeout_sec)
        s.connect(self.socket_path)
        self._sock = s
        hello = self.call("auth.hello", {"token": self.token})
        if not hello.get("authenticated"):
            self.close()
            raise PermissionError("MCP bridge rejected authentication token.")

    def _send_line(self, payload: dict[str, Any]) -> None:
        assert self._sock is not None
        raw = (json.dumps(payload, separators=(",", ":")) + "\n").encode("utf-8")
        self._sock.sendall(raw)

    def _read_message(self) -> dict[str, Any]:
        assert self._sock is not None
        while True:
            nl = self._recv_buf.find(b"\n")
            if nl >= 0:
                line = bytes(self._recv_buf[:nl])
                del self._recv_buf[: nl + 1]
                if not line.strip():
                    continue
                return json.loads(line.decode("utf-8"))
            chunk = self._sock.recv(65536)
            if not chunk:
                raise ConnectionError("PixelCut native MCP bridge closed the socket.")
            self._recv_buf.extend(chunk)

    def call(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        if self._sock is None:
            self._connect_and_auth()
        self._req_id += 1
        req_id = self._req_id
        self._send_line({
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params or {},
        })
        while True:
            msg = self._read_message()
            # Ignore async notifications while waiting for matching request id
            if "id" not in msg or msg["id"] is None:
                continue
            if msg["id"] != req_id:
                continue
            if "error" in msg and msg["error"]:
                err = msg["error"]
                raise RuntimeError(f"PixelCut C++ RPC error ({err.get('code')}): {err.get('message')}")
            result = msg.get("result")
            return result if isinstance(result, dict) else {"result": result}

    def status(self) -> dict[str, Any]:
        st = self.call("editor.status", {})
        st["mode"] = self.mode
        st["socket"] = self.socket_path
        st["pid"] = self.pid
        return st

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None
        if self._owned_process is not None:
            try:
                self._owned_process.terminate()
                self._owned_process.wait(timeout=5)
            except Exception:
                self._owned_process.kill()
            self._owned_process = None

    @classmethod
    def connect_existing(cls, instances_dir: Path, pid: Optional[int] = None) -> Optional["NativeBridgeBackend"]:
        instances = discover_running_instances(instances_dir)
        if pid is not None:
            instances = [i for i in instances if int(i.get("pid", 0)) == pid]
        for inst in instances:
            try:
                return cls(
                    socket_path=inst["socket"],
                    token=inst["token"],
                    instance_mode=inst.get("mode", "gui"),
                    pid=int(inst.get("pid", 0)),
                )
            except Exception:
                continue
        return None

    @classmethod
    def spawn_headless_daemon(cls, config: RuntimeConfig, startup_timeout: float = 20.0) -> "NativeBridgeBackend":
        if not config.pixelcut_bin:
            raise FileNotFoundError("Compiled pixelcut binary not found for --mcp-daemon.")
        sock_path = str(config.runtime_dir / f"mcp-daemon-{os.getpid()}-{int(time.time())}.sock")
        env = os.environ.copy()
        env.setdefault("QT_QPA_PLATFORM", "offscreen")
        proc = subprocess.Popen(
            [config.pixelcut_bin, "--mcp-daemon", "--mcp-socket", sock_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env,
        )
        deadline = time.monotonic() + startup_timeout
        assert proc.stdout is not None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                err = proc.stderr.read() if proc.stderr else ""
                raise RuntimeError(f"pixelcut --mcp-daemon exited early ({proc.returncode}): {err[-1000:]}")
            line = proc.stdout.readline()
            if not line:
                time.sleep(0.05)
                continue
            line = line.strip()
            if line.startswith("{") and '"mcp_ready"' in line:
                handshake = json.loads(line)
                return cls(
                    socket_path=handshake["socket"],
                    token=handshake["token"],
                    instance_mode="headless",
                    pid=int(handshake.get("pid", proc.pid)),
                    owned_process=proc,
                )
        proc.terminate()
        raise TimeoutError(f"Timed out waiting for pixelcut --mcp-daemon handshake after {startup_timeout}s.")
