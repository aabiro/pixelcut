"""The director lays a brief onto a PixelCut timeline.

It reads the shots `media_analyze_footage` already scored and writes a
beginning, a middle, and an end as one undoable plan. A quiet span after a
line can be held. The result is the same `.kdenlive` project the window opens.
"""

from __future__ import annotations

import base64
import io
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


def plan_acts(
    analysis: dict[str, Any],
    target_seconds: float,
    hold_pauses: bool = True,
    max_pause_sec: float = 2.0,
    silence_db: float = -42.0,
) -> list[dict[str, Any]]:
    """Choose three source spans that play forward and fit `target_seconds`."""
    segments = list(analysis.get("segments") or [])
    if not segments:
        raise ValueError("No shots to cut.")
    duration = float(analysis.get("probe", {}).get("duration_sec") or segments[-1]["end_sec"])
    if duration <= 0.0:
        raise ValueError("The footage has no duration.")
    target = min(float(target_seconds), duration)
    if target <= 0.0:
        raise ValueError("The brief needs a length greater than zero.")

    chosen = _choose_acts(analysis, duration)
    shares = (0.25, 0.50, 0.25)
    windows: list[dict[str, Any]] = []
    for seg, share in zip(chosen, shares):
        take = min(seg["end_sec"] - seg["start_sec"], target * share)
        in_s, out_s = _window(seg, take)
        windows.append({"role": seg["role"], "in_sec": in_s, "out_sec": out_s})

    if hold_pauses:
        for index, act in enumerate(windows[:-1]):
            ceiling = windows[index + 1]["in_sec"]
            act["out_sec"] = _extend_into_pause(
                segments, act["out_sec"], ceiling, max_pause_sec, silence_db,
            )

    acts: list[dict[str, Any]] = []
    cursor = 0.0
    for act in windows:
        in_s = max(act["in_sec"], cursor)
        out_s = act["out_sec"]
        if out_s - in_s < 0.1:
            continue
        acts.append({
            "role": act["role"],
            "in_sec": round(in_s, 3),
            "out_sec": round(out_s, 3),
        })
        cursor = out_s
    if not acts:
        raise ValueError("The brief produced an empty cut.")
    return acts


def cutting_room_floor(acts: list[dict[str, Any]], duration_sec: float) -> list[dict[str, float]]:
    """Source ranges the cut did not use. They stay on the floor."""
    spans = sorted((float(act["in_sec"]), float(act["out_sec"])) for act in acts)
    scraps: list[dict[str, float]] = []
    cursor = 0.0
    for start, end in spans:
        if start - cursor >= 0.05:
            scraps.append({"in_sec": round(cursor, 3), "out_sec": round(start, 3)})
        cursor = max(cursor, end)
    if float(duration_sec) - cursor >= 0.05:
        scraps.append({"in_sec": round(cursor, 3), "out_sec": round(float(duration_sec), 3)})
    return scraps


def assemble(
    session: Any,
    path: str,
    target_seconds: float = 20.0,
    project_path: str | None = None,
    name: str = "PixelCut",
    hold_pauses: bool = True,
    max_pause_sec: float = 2.0,
    profile_id: str = "atsc_1080p_30",
    detect_scenes: bool = True,
    tone: str = "",
) -> dict[str, Any]:
    """Open a project, lay the three-act plan, and save a `.kdenlive` file."""
    source = Path(path).expanduser().resolve()
    if not source.is_file():
        raise FileNotFoundError(f"Media file not found: {source}")
    destination = Path(project_path).expanduser().resolve() if project_path else source.with_suffix(".kdenlive")
    if destination.suffix.lower() != ".kdenlive":
        destination = destination.with_suffix(".kdenlive")

    session.rpc("project.new", {"name": name, "profile_id": profile_id})
    session.rpc("project.set_brief", {
        "title": name,
        "tone": tone,
        "target_seconds": target_seconds,
        "their_words": True,
        "music_off_the_line": True,
        "hold_pauses": hold_pauses,
        "max_pause_sec": max_pause_sec,
    })
    imported = session.rpc("bin.import_media", {"paths": [str(source)]})
    bin_id = imported["imported"][0]["id"]
    analysis = session.perception.analyze_footage(
        source,
        detect_scenes=detect_scenes,
        transcribe=False,
    )
    acts = plan_acts(
        analysis,
        target_seconds=target_seconds,
        hold_pauses=hold_pauses,
        max_pause_sec=max_pause_sec,
    )
    ops: list[dict[str, Any]] = []
    for index, act in enumerate(acts):
        ops.append({
            "method": "clip.insert",
            "params": {
                "bin_id": bin_id,
                "track_id": "V1",
                "in_sec": act["in_sec"],
                "out_sec": act["out_sec"],
            },
            "as": f"act{index + 1}",
        })
    last = f"act{len(acts)}"
    last_len = acts[-1]["out_sec"] - acts[-1]["in_sec"]
    fade = min(1.0, max(0.2, last_len / 3.0))
    ops.append({
        "method": "fade.apply",
        "params": {"clip_id": f"$ref:{last}.clip_id", "fade_type": "fade_to_black", "duration_sec": round(fade, 3)},
    })
    planned = sum(act["out_sec"] - act["in_sec"] for act in acts)
    source_duration = float(analysis.get("probe", {}).get("duration_sec") or acts[-1]["out_sec"])
    floor = cutting_room_floor(acts, source_duration)
    session.rpc("project.set_floor", {"scraps": floor})
    ops.append({"method": "timeline.set_zone", "params": {"in_sec": 0.0, "out_sec": round(planned, 3)}})
    label = f"Director: {name}"
    laid = session.rpc("transaction.execute", {"label": label, "ops": ops})
    saved = session.rpc("project.save", {"path": str(destination), "backup": False})
    return {
        "ok": True,
        "project_path": saved["path"],
        "duration_sec": laid.get("duration_sec"),
        "undo_label": label,
        "acts": acts,
        "floor": floor,
        "brief": {
            "source": str(source),
            "target_seconds": target_seconds,
            "hold_pauses": hold_pauses,
            "max_pause_sec": max_pause_sec,
            "tone": tone,
        },
    }


def screen(session: Any, save: bool = True) -> dict[str, Any]:
    """Mark each span and report what the frames actually show.

    The notes are measurements: length, brightness, sharpness. They do not decide
    whether the cut is funny or whether it should stay.
    """
    timeline = session.rpc("timeline.active")
    clips = sorted(
        (clip for clip in timeline.get("clips", []) if str(clip.get("track_id", "")).startswith("V")),
        key=lambda clip: float(clip["start_sec"]),
    )
    if not clips:
        raise ValueError("The timeline is empty.")
    roles = ("beginning", "middle", "end")
    notes: list[dict[str, Any]] = []
    ops: list[dict[str, Any]] = []
    for index, clip in enumerate(clips):
        role = roles[index] if index < len(roles) else f"span {index + 1}"
        start = float(clip["start_sec"])
        end = float(clip["end_sec"])
        mid = (start + end) / 2.0
        frame = session.rpc("preview.frame", {"timecode": f"{mid:.3f}", "max_width": 320})
        measured = measure_png(base64.b64decode(frame["image_base64"]))
        flags = _flags(float(clip["duration_sec"]), measured)
        notes.append({
            "role": role,
            "start_sec": round(start, 3),
            "end_sec": round(end, 3),
            "duration_sec": round(float(clip["duration_sec"]), 3),
            "midpoint_sec": round(mid, 3),
            "brightness": measured["brightness"],
            "sharpness": measured["sharpness"],
            "flags": flags,
        })
        already = any(guide.get("comment") == role for guide in timeline.get("guides", []))
        if not already:
            ops.append({
                "method": "guide.manage",
                "params": {"action": "add", "position_sec": round(start, 3), "comment": role},
            })
    if ops:
        session.rpc("transaction.execute", {"label": "Director: screening marks", "ops": ops})
    saved = None
    if save and session.rpc("project.state").get("project_path"):
        saved = session.rpc("project.save", {"backup": False})
    return {
        "ok": True,
        "notes": notes,
        "guides_added": len(ops),
        "project_path": None if saved is None else saved.get("path"),
        "verdict": "measured",
    }


def hold_span(session: Any, guide: str, extra_sec: float = 0.5) -> dict[str, Any]:
    """Lengthen one marked span by the quiet source still left on that clip, and push what follows."""
    timeline = session.rpc("timeline.active")
    clip = _clip_for_guide(timeline, guide)
    bin_item = _bin_item(session, clip["bin_id"])
    room = int(bin_item.get("duration_frames") or 0) - int(clip["out_frame"])
    extra = min(room, max(1, int(round(float(extra_sec) * float(timeline["fps"])))))
    if room < 1 or extra < 1:
        return {"ok": True, "changed": False, "guide": guide}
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
                "out_frame": int(member["out_frame"]) + extra,
                "shift_start": False,
            },
        })
    member_ids = {member["id"] for member in members}
    for later in timeline.get("clips", []):
        if later["id"] in member_ids:
            continue
        if int(later["start_frame"]) > int(clip["start_frame"]):
            ops.append({
                "method": "clip.move",
                "params": {
                    "clip_id": later["id"],
                    "position_frame": int(later["start_frame"]) + extra,
                    "move_group": False,
                },
            })
    before = float(timeline["duration_sec"])
    session.rpc("transaction.execute", {"label": f"Hold {guide}", "ops": ops})
    after = float(session.rpc("timeline.active")["duration_sec"])
    return {"ok": True, "changed": after > before + 0.02, "guide": guide, "duration_sec": after}


def drop_span(session: Any, guide: str) -> dict[str, Any]:
    """Lift one marked span off the timeline and close the gap. One undo puts it back."""
    timeline = session.rpc("timeline.active")
    clip = _clip_for_guide(timeline, guide)
    before = float(timeline["duration_sec"])
    group = clip.get("group_id")
    removed = {
        item["id"]
        for item in timeline.get("clips", [])
        if item["id"] == clip["id"] or (group and item.get("group_id") == group)
    }
    span = int(clip["out_frame"]) - int(clip["in_frame"])
    ops: list[dict[str, Any]] = [{
        "method": "clip.delete",
        "params": {"clip_id": clip["id"], "ripple": False, "delete_group": True},
    }]
    for later in timeline.get("clips", []):
        if later["id"] in removed:
            continue
        if int(later["start_frame"]) > int(clip["start_frame"]):
            ops.append({
                "method": "clip.move",
                "params": {
                    "clip_id": later["id"],
                    "position_frame": int(later["start_frame"]) - span,
                    "move_group": False,
                },
            })
    session.rpc("transaction.execute", {"label": f"Drop {guide}", "ops": ops})
    after = float(session.rpc("timeline.active")["duration_sec"])
    return {"ok": True, "changed": after < before - 0.02, "guide": guide, "duration_sec": after}


def _clip_for_guide(timeline: dict[str, Any], guide: str) -> dict[str, Any]:
    marks = [item for item in timeline.get("guides", []) if item.get("comment") == guide]
    if not marks:
        raise KeyError(f"No guide named {guide}.")
    sec = float(marks[0]["sec"])
    videos = [clip for clip in timeline.get("clips", []) if str(clip.get("track_id", "")).startswith("V")]
    if not videos:
        raise RuntimeError("The timeline has no picture.")
    return min(videos, key=lambda clip: abs(float(clip["start_sec"]) - sec))


def _bin_item(session: Any, bin_id: str) -> dict[str, Any]:
    listed = session.rpc("bin.list")
    for item in listed.get("items", []):
        if item.get("id") == bin_id:
            return item
    raise KeyError(f"Bin clip '{bin_id}' not found.")


def measure_png(raw: bytes) -> dict[str, float]:
    """Brightness is 0 to 1. Sharpness is the variance of neighboring pixels."""
    image = Image.open(io.BytesIO(raw)).convert("L")
    pixels = np.asarray(image, dtype=np.float32)
    if pixels.size == 0:
        return {"brightness": 0.0, "sharpness": 0.0}
    horizontal = np.diff(pixels, axis=1) if pixels.shape[1] > 1 else np.zeros((1, 1))
    vertical = np.diff(pixels, axis=0) if pixels.shape[0] > 1 else np.zeros((1, 1))
    return {
        "brightness": round(float(pixels.mean()) / 255.0, 3),
        "sharpness": round(float(np.var(horizontal) + np.var(vertical)), 3),
    }


def _flags(duration_sec: float, measured: dict[str, float]) -> list[str]:
    flags: list[str] = []
    if duration_sec < 0.4:
        flags.append("very short")
    if measured["brightness"] < 0.12:
        flags.append("dark")
    if measured["sharpness"] < 8.0:
        flags.append("soft")
    return flags


def _choose_acts(analysis: dict[str, Any], duration: float) -> list[dict[str, Any]]:
    arc = analysis.get("suggested_arc") or {}
    picks = [
        ("beginning", arc.get("beginning")),
        ("middle", (arc.get("middle") or [None])[0]),
        ("end", arc.get("end")),
    ]
    chosen: list[dict[str, Any]] = []
    seen: set[int] = set()
    for role, seg in picks:
        if not seg:
            continue
        index = int(seg["index"])
        if index in seen:
            continue
        seen.add(index)
        chosen.append({**seg, "role": role})
    if len(chosen) < 3:
        edges = (0.0, duration * 0.25, duration * 0.75, duration)
        return [
            {"role": role, "start_sec": edges[i], "end_sec": edges[i + 1], "index": -1}
            for i, role in enumerate(("beginning", "middle", "end"))
        ]
    chosen.sort(key=lambda seg: float(seg["start_sec"]))
    for seg, role in zip(chosen, ("beginning", "middle", "end")):
        seg["role"] = role
    return chosen


def _window(seg: dict[str, Any], take: float) -> tuple[float, float]:
    start = float(seg["start_sec"])
    end = float(seg["end_sec"])
    take = min(take, end - start)
    if seg["role"] == "end":
        return end - take, end
    if seg["role"] == "middle":
        mid = (start + end) / 2.0
        return mid - take / 2.0, mid + take / 2.0
    return start, start + take


def _extend_into_pause(
    segments: list[dict[str, Any]],
    out_sec: float,
    ceiling: float,
    max_pause_sec: float,
    silence_db: float,
) -> float:
    """Hold a quiet span that begins where the line ends, and stop before the next act."""
    if max_pause_sec <= 0.0:
        return out_sec
    limit = min(ceiling, out_sec + max_pause_sec)
    cursor = out_sec
    for seg in sorted(segments, key=lambda item: float(item["start_sec"])):
        start = float(seg["start_sec"])
        end = float(seg["end_sec"])
        if end <= cursor + 0.02:
            continue
        if start > cursor + 0.05:
            break
        if float(seg.get("audio_rms_db", 0.0)) > silence_db:
            break
        cursor = min(end, limit)
        if cursor >= limit:
            break
    return cursor
