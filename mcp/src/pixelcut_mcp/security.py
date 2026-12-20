"""Security guardrails for PixelCut MCP transports and filesystem access."""

from __future__ import annotations

import hmac
import os
import secrets
import tempfile
from pathlib import Path
from typing import Iterable, Optional
from urllib.parse import urlparse

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse

LOCAL_ORIGINS = {
    "http://localhost",
    "https://localhost",
    "http://127.0.0.1",
    "https://127.0.0.1",
    "http://[::1]",
    "https://[::1]",
}


def generate_token(nbytes: int = 32) -> str:
    """Generate a cryptographically secure 256-bit hex token."""
    return secrets.token_hex(nbytes)


def is_allowed_origin(origin: Optional[str], extra_allowed: Iterable[str] = ()) -> bool:
    """Validate Origin header to prevent DNS rebinding against local MCP HTTP servers."""
    if not origin:
        # Non-browser clients (CLI, curl, IDE stdio/http adapters) typically omit Origin
        return True
    origin_norm = origin.rstrip("/")
    if origin_norm in set(extra_allowed):
        return True
    parsed = urlparse(origin_norm)
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    return host in ("localhost", "127.0.0.1", "::1")


def constant_time_token_match(provided: Optional[str], expected: str) -> bool:
    if not provided or not expected:
        return False
    return hmac.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))


class LocalHttpSecurityMiddleware(BaseHTTPMiddleware):
    """Enforces Origin validation and optional Bearer token authentication on Streamable HTTP."""

    def __init__(self, app, bearer_token: Optional[str] = None, allowed_origins: Iterable[str] = ()):
        super().__init__(app)
        self.bearer_token = bearer_token
        self.allowed_origins = tuple(o.rstrip("/") for o in allowed_origins)

    async def dispatch(self, request: Request, call_next):
        origin = request.headers.get("origin")
        if not is_allowed_origin(origin, self.allowed_origins):
            return JSONResponse(
                {"error": "forbidden_origin", "detail": f"Origin '{origin}' is not allowed."},
                status_code=403,
            )

        if self.bearer_token:
            auth = request.headers.get("authorization", "")
            token = auth[7:].strip() if auth.lower().startswith("bearer ") else None
            if not constant_time_token_match(token, self.bearer_token):
                return JSONResponse(
                    {"error": "unauthorized", "detail": "Missing or invalid Bearer token."},
                    status_code=401,
                    headers={"WWW-Authenticate": "Bearer"},
                )
        return await call_next(request)


def ensure_non_destructive_output_path(path: Path, source_media_paths: Iterable[Path]) -> Path:
    """Guarantee an export/save path will never overwrite an imported source media file."""
    resolved = path.expanduser().resolve()
    sources = {p.expanduser().resolve() for p in source_media_paths if p}
    if resolved in sources or (resolved.exists() and any(p.exists() and resolved.samefile(p) for p in sources)):
        raise ValueError(
            f"Refusing to overwrite source media file '{resolved}'. Choose a distinct output path."
        )
    return resolved


def create_timestamped_backup(project_path: Path) -> Optional[Path]:
    """Create a non-destructive backup copy before overwriting an existing .kdenlive file."""
    import datetime
    import shutil

    if not project_path.is_file():
        return None
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = project_path.with_name(f"{project_path.stem}.backup-{stamp}{project_path.suffix}")
    with project_path.open("rb") as source, backup.open("xb") as target:
        shutil.copyfileobj(source, target)
    return backup


def atomic_write_text(path: Path, text: str, *, replace: bool = False) -> None:
    """Publish only fully flushed bytes, on the same filesystem as the target."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent, prefix=".pixelcut-") as directory:
        staged = Path(directory) / path.name
        with staged.open("x", encoding="utf-8") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        if replace:
            os.replace(staged, path)
        else:
            os.link(staged, path)
