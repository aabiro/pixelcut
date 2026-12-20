"""The lobby critic writes a card. The timeline changes only when a line is accepted."""

from __future__ import annotations

import json
import urllib.request
from typing import Any

from .prompts import ACTIONS, critic_prompt

OLLAMA_URL = "http://127.0.0.1:11434/api/generate"
DEFAULT_MODEL = "qwen2.5:7b"


def parse_card(text: str) -> list[dict[str, str]]:
    """Accept only a card of at most three legal lines."""
    raw = text.strip()
    start = raw.find("{")
    end = raw.rfind("}")
    if start < 0 or end < start:
        raise ValueError("The critic did not return a card.")
    payload = json.loads(raw[start : end + 1])
    lines = payload.get("lines")
    if not isinstance(lines, list):
        raise ValueError("The card has no lines.")
    if len(lines) > 3:
        raise ValueError("The card has more than three lines.")
    parsed: list[dict[str, str]] = []
    for line in lines:
        action = str(line.get("action") or "").strip()
        guide = str(line.get("guide") or "").strip()
        because = str(line.get("because") or "").strip()
        if action not in ACTIONS:
            raise ValueError(f"Unknown action {action!r}.")
        if not guide:
            raise ValueError("A line needs a guide.")
        parsed.append({"action": action, "guide": guide, "because": because})
    return parsed


def ask_ollama(prompt: str, model: str = DEFAULT_MODEL, timeout: float = 180.0) -> str:
    body = json.dumps({
        "model": model,
        "prompt": prompt,
        "stream": False,
        "format": "json",
        "options": {"temperature": 0},
    }).encode()
    request = urllib.request.Request(OLLAMA_URL, data=body, headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode())
    reply = payload.get("response")
    if not isinstance(reply, str) or not reply.strip():
        raise RuntimeError("The model returned an empty card.")
    return reply


def write_card(session: Any, notes: list[dict], complete=None, model: str = DEFAULT_MODEL) -> dict[str, Any]:
    """Ask the critic. A pending card must be accepted or refused before another is written."""
    state = session.rpc("project.state")
    if state.get("critic_pending"):
        raise RuntimeError("Answer the card on the seat before asking for another.")
    guides = {str(note.get("role")) for note in notes}
    prompt = critic_prompt(notes)
    reply = ask_ollama(prompt, model=model) if complete is None else complete(prompt)
    lines = [line for line in parse_card(reply) if line["guide"] in guides]
    card = {"lines": lines[:3], "model": model if complete is None else "provided", "pending": True}
    session.rpc("project.set_critic", card)
    _save_if_open(session)
    return {"ok": True, "card": card, "prompt": prompt}


def refuse_card(session: Any) -> dict[str, Any]:
    before = session.rpc("timeline.active")["duration_frames"]
    session.rpc("project.answer_critic", {"accepted": False})
    _save_if_open(session)
    after = session.rpc("timeline.active")["duration_frames"]
    return {"ok": True, "changed": before != after, "duration_frames": after}


def accept_line(session: Any, index: int = 0) -> dict[str, Any]:
    card = session.rpc("project.state").get("critic_card") or {}
    lines = card.get("lines") or []
    if not lines:
        raise RuntimeError("There is no card to accept.")
    line = lines[index]
    before = session.rpc("timeline.active")["duration_sec"]
    _apply(session, line)
    session.rpc("project.answer_critic", {"accepted": True, "line": line})
    _save_if_open(session)
    after = session.rpc("timeline.active")["duration_sec"]
    return {"ok": True, "line": line, "duration_sec": after, "changed": abs(after - before) > 0.05}


def _save_if_open(session: Any) -> None:
    if session.rpc("project.state").get("project_path"):
        session.rpc("project.save", {"backup": False})


def _apply(session: Any, line: dict[str, str]) -> None:
    timeline = session.rpc("timeline.active")
    clip = _clip_for_guide(timeline, line["guide"])
    action = line["action"]
    if action == "in the way":
        session.rpc("transaction.execute", {
            "label": f"Critic: lift {line['guide']}",
            "ops": [{"method": "clip.delete", "params": {"clip_id": clip["id"], "ripple": True}}],
        })
        return
    if action == "trim":
        span = int(clip["out_frame"]) - int(clip["in_frame"])
        kept = max(int(float(timeline["fps"]) * 0.4), int(span * 0.7))
        removed = span - kept
        group = clip.get("group_id")
        members = [
            item for item in timeline.get("clips", [])
            if item["id"] == clip["id"] or (group and item.get("group_id") == group)
        ]
        ops: list[dict[str, Any]] = []
        for member in members:
            ops.append({
                "method": "clip.trim",
                "params": {
                    "clip_id": member["id"],
                    "out_frame": int(member["in_frame"]) + kept,
                    "shift_start": False,
                },
            })
        for later in timeline.get("clips", []):
            if later["id"] in {member["id"] for member in members}:
                continue
            if int(later["start_frame"]) > int(clip["start_frame"]):
                ops.append({
                    "method": "clip.move",
                    "params": {"clip_id": later["id"], "position_frame": int(later["start_frame"]) - removed, "move_group": False},
                })
        session.rpc("transaction.execute", {"label": f"Critic: trim {line['guide']}", "ops": ops})
        return
    # hold: keep the span. The accept is recorded and the picture stays.
    session.rpc("transaction.execute", {
        "label": f"Critic: hold {line['guide']}",
        "ops": [{"method": "guide.manage", "params": {"action": "add", "position_sec": clip["start_sec"], "comment": f"hold {line['guide']}"}}],
    })


def _clip_for_guide(timeline: dict[str, Any], guide: str) -> dict[str, Any]:
    marks = [item for item in timeline.get("guides", []) if item.get("comment") == guide]
    if not marks:
        raise KeyError(f"No guide named {guide}.")
    sec = float(marks[0]["sec"])
    videos = [clip for clip in timeline.get("clips", []) if str(clip.get("track_id", "")).startswith("V")]
    if not videos:
        raise RuntimeError("The timeline has no picture.")
    return min(videos, key=lambda clip: abs(float(clip["start_sec"]) - sec))
