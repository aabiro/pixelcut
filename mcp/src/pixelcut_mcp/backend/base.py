"""Shared backend interface and atomic undo stack."""

from __future__ import annotations

import copy
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Optional


@dataclass
class UndoEntry:
    label: str
    before: dict[str, Any]
    after: dict[str, Any]


class SnapshotUndoStack:
    """Deterministic atomic undo/redo stack for standalone backend transactions."""

    def __init__(self, max_entries: int = 200):
        self.max_entries = max_entries
        self._stack: list[UndoEntry] = []
        self._cursor: int = 0

    def push(self, label: str, before: dict[str, Any], after: dict[str, Any]) -> None:
        del self._stack[self._cursor :]
        self._stack.append(UndoEntry(label=label, before=copy.deepcopy(before), after=copy.deepcopy(after)))
        if len(self._stack) > self.max_entries:
            self._stack.pop(0)
        self._cursor = len(self._stack)

    def can_undo(self) -> bool:
        return self._cursor > 0

    def can_redo(self) -> bool:
        return self._cursor < len(self._stack)

    def undo(self) -> tuple[str, dict[str, Any]]:
        if not self.can_undo():
            raise RuntimeError("Nothing to undo.")
        self._cursor -= 1
        entry = self._stack[self._cursor]
        return entry.label, copy.deepcopy(entry.before)

    def redo(self) -> tuple[str, dict[str, Any]]:
        if not self.can_redo():
            raise RuntimeError("Nothing to redo.")
        entry = self._stack[self._cursor]
        self._cursor += 1
        return entry.label, copy.deepcopy(entry.after)

    def history(self) -> dict[str, Any]:
        return {
            "index": self._cursor,
            "count": len(self._stack),
            "can_undo": self.can_undo(),
            "can_redo": self.can_redo(),
            "entries": [
                {"index": i + 1, "label": e.label, "applied": i < self._cursor}
                for i, e in enumerate(self._stack)
            ],
        }

    def clear(self) -> None:
        self._stack.clear()
        self._cursor = 0


class EditorBackend(ABC):
    """Unified backend protocol implemented by both NativeBridgeBackend (C++ IPC) and MltStandaloneBackend."""

    @property
    @abstractmethod
    def mode(self) -> str:
        """Return 'native-gui', 'native-headless', or 'standalone-mlt'."""

    @abstractmethod
    def status(self) -> dict[str, Any]:
        ...

    @abstractmethod
    def call(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        """Dispatch a domain RPC method and return a structured JSON-serializable dict."""
