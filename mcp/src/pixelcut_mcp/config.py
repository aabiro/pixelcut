"""Runtime configuration and binary/data discovery for PixelCut MCP."""

from __future__ import annotations

import os
import platform
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from . import BRAND_SLUG


def _find_repo_root() -> Path:
    """Locate the PixelCut repo root containing data/effects/."""
    env_root = os.environ.get("PIXELCUT_ROOT")
    if env_root:
        p = Path(env_root).expanduser().resolve()
        if p.exists():
            return p
    # Walk up from this module
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / "data" / "effects").is_dir():
            return parent
    # Fallback to cwd or common install prefixes
    for candidate in (
        Path.cwd(),
        Path(f"/usr/share/{BRAND_SLUG}"),
        Path("/usr/local/share") / BRAND_SLUG,
        Path("/Volumes/MICRON_250GB/Applications/kdenlive.app/Contents/Resources"),
        Path("/Applications/kdenlive.app/Contents/Resources"),
        Path("/Applications/PixelCut.app/Contents/Resources"),
    ):
        if (candidate / "data" / "effects").is_dir() or (candidate / "effects").is_dir():
            return candidate
    return Path.cwd()


def _find_binary(name: str, extra_dirs: list[Path]) -> Optional[str]:
    env_key = f"PIXELCUT_{name.upper().replace('-', '_')}_BIN"
    if env_val := os.environ.get(env_key):
        if Path(env_val).is_file():
            return env_val
    for d in extra_dirs:
        cand = d / name
        if cand.is_file() and os.access(cand, os.X_OK):
            return str(cand)
    return shutil.which(name)


def _default_runtime_dir() -> Path:
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg:
        base = Path(xdg) / BRAND_SLUG
    else:
        uid = getattr(os, "getuid", lambda: 0)()
        base = Path(tempfile.gettempdir()) / f"{BRAND_SLUG}-{uid}"
    base.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(base, 0o700)
    except OSError:
        pass
    return base


def _default_instances_dir() -> Path:
    xdg_data = os.environ.get("XDG_DATA_HOME")
    if xdg_data:
        base = Path(xdg_data) / BRAND_SLUG / "instances"
    elif platform.system() == "Darwin":
        base = Path.home() / "Library" / "Application Support" / BRAND_SLUG / "instances"
    else:
        base = Path.home() / ".local" / "share" / BRAND_SLUG / "instances"
    base.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(base, 0o700)
    except OSError:
        pass
    return base


@dataclass(frozen=True)
class RuntimeConfig:
    repo_root: Path
    data_dir: Path
    runtime_dir: Path
    instances_dir: Path
    cache_dir: Path
    ffmpeg_bin: Optional[str]
    ffprobe_bin: Optional[str]
    melt_bin: Optional[str]
    pixelcut_bin: Optional[str]
    backend_preference: str  # "auto" | "native" | "standalone"

    @classmethod
    def discover(cls) -> "RuntimeConfig":
        repo_root = _find_repo_root()
        if (repo_root / "data" / "effects").is_dir():
            data_dir = repo_root / "data"
        else:
            data_dir = repo_root

        extra_bin_dirs = [
            repo_root / "build" / "bin",
            Path("/Volumes/MICRON_250GB/Applications/PixelCut.app/Contents/MacOS"),
            Path("/Volumes/MICRON_250GB/Applications/kdenlive.app/Contents/MacOS"),
            Path("/Applications/PixelCut.app/Contents/MacOS"),
            Path("/Applications/kdenlive.app/Contents/MacOS"),
            Path("/usr/local/bin"),
            Path("/opt/homebrew/bin"),
        ]

        pixelcut_bin = (
            _find_binary(BRAND_SLUG, extra_bin_dirs)
            or _find_binary("kdenlive", extra_bin_dirs)
        )
        cache_dir = Path(
            os.environ.get("PIXELCUT_CACHE_DIR", str(Path(tempfile.gettempdir()) / f"{BRAND_SLUG}-mcp-cache"))
        )
        cache_dir.mkdir(parents=True, exist_ok=True)

        return cls(
            repo_root=repo_root,
            data_dir=data_dir,
            runtime_dir=_default_runtime_dir(),
            instances_dir=_default_instances_dir(),
            cache_dir=cache_dir,
            ffmpeg_bin=_find_binary("ffmpeg", extra_bin_dirs),
            ffprobe_bin=_find_binary("ffprobe", extra_bin_dirs),
            melt_bin=_find_binary("melt", extra_bin_dirs) or _find_binary("melt-7", extra_bin_dirs),
            pixelcut_bin=pixelcut_bin,
            backend_preference=os.environ.get("PIXELCUT_BACKEND", "auto").lower(),
        )
