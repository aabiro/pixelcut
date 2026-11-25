"""Backend abstraction supporting both the in-tree C++ PixelCut bridge and the Day-1 standalone MLT/FFmpeg engine."""

from .base import EditorBackend
from .native import NativeBridgeBackend, discover_running_instances
from .standalone import MltStandaloneBackend

__all__ = [
    "EditorBackend",
    "MltStandaloneBackend",
    "NativeBridgeBackend",
    "discover_running_instances",
]
