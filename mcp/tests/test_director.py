"""The director lays an analyzed arc onto a real `.kdenlive` timeline."""

from __future__ import annotations

import subprocess
from pathlib import Path

from pixelcut_mcp.config import RuntimeConfig
from pixelcut_mcp.director import cutting_room_floor, measure_png, plan_acts, screen
from pixelcut_mcp.server import EditorSessionManager


def _segment(index: int, start: float, end: float, rms: float) -> dict:
    return {
        "index": index,
        "start_sec": start,
        "end_sec": end,
        "audio_rms_db": rms,
        "overall_score": 1.0,
    }


def test_a_black_frame_is_flagged_dark_and_soft():
    from PIL import Image
    import io

    buf = io.BytesIO()
    Image.new("L", (32, 32), 0).save(buf, format="PNG")
    measured = measure_png(buf.getvalue())
    from pixelcut_mcp.director import _flags

    assert _flags(1.0, measured) == ["dark", "soft"]


def test_plan_holds_the_pause_between_acts():
    segments = [
        _segment(0, 0.0, 4.0, -12.0),
        _segment(1, 4.0, 6.5, -50.0),
        _segment(2, 6.5, 14.0, -12.0),
        _segment(3, 14.0, 20.0, -12.0),
    ]
    analysis = {
        "probe": {"duration_sec": 20.0},
        "segments": segments,
        "suggested_arc": {
            "beginning": segments[0],
            "middle": [segments[2]],
            "end": segments[3],
        },
    }
    acts = plan_acts(analysis, target_seconds=16.0, hold_pauses=True, max_pause_sec=2.0)
    beginning = next(act for act in acts if act["role"] == "beginning")
    assert beginning["in_sec"] == 0.0
    assert beginning["out_sec"] == 6.0
    assert acts[0]["out_sec"] <= acts[1]["in_sec"]


def test_unused_source_stays_on_the_cutting_room_floor():
    acts = [
        {"in_sec": 0.0, "out_sec": 1.5},
        {"in_sec": 2.5, "out_sec": 5.5},
        {"in_sec": 6.5, "out_sec": 8.0},
    ]
    assert cutting_room_floor(acts, 8.0) == [
        {"in_sec": 1.5, "out_sec": 2.5},
        {"in_sec": 5.5, "out_sec": 6.5},
    ]


def test_plan_plays_forward_when_the_arc_is_out_of_order():
    segments = [
        _segment(0, 0.0, 5.0, -12.0),
        _segment(1, 5.0, 15.0, -12.0),
        _segment(2, 15.0, 20.0, -12.0),
    ]
    analysis = {
        "probe": {"duration_sec": 20.0},
        "segments": segments,
        "suggested_arc": {
            "beginning": segments[2],
            "middle": [segments[0]],
            "end": segments[1],
        },
    }
    acts = plan_acts(analysis, target_seconds=20.0, hold_pauses=False)
    starts = [act["in_sec"] for act in acts]
    assert starts == sorted(starts)
    assert [act["role"] for act in acts] == ["beginning", "middle", "end"]


def test_director_assemble_saves_a_kdenlive_cut(tmp_path: Path):
    cfg = RuntimeConfig.discover()
    session = EditorSessionManager(RuntimeConfig(**{**cfg.__dict__, "backend_preference": "standalone"}))
    source = tmp_path / "reel.mp4"
    subprocess.run(
        [
            session.perception.ffmpeg, "-y", "-hide_banner", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=8",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=8",
            "-t", "8",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest",
            str(source),
        ],
        check=True,
    )
    project = tmp_path / "reel.kdenlive"
    from pixelcut_mcp.director import assemble

    result = assemble(
        session,
        str(source),
        target_seconds=6.0,
        project_path=str(project),
        name="Reel",
        hold_pauses=True,
        detect_scenes=False,
        profile_id="atsc_720p_30",
    )
    assert project.is_file()
    text = project.read_text(encoding="utf-8")
    assert "<mlt" in text
    assert abs(result["duration_sec"] - 6.0) < 0.35
    assert [act["role"] for act in result["acts"]] == ["beginning", "middle", "end"]

    out = tmp_path / "reel_cut.mp4"
    rendered = session.rpc("render.start", {"output_path": str(out), "wait": True})
    assert rendered["status"] == "completed"
    assert abs(rendered["probe"]["duration_sec"] - 6.0) < 0.4

    watched = screen(session)
    assert [note["role"] for note in watched["notes"]] == ["beginning", "middle", "end"]
    assert watched["verdict"] == "measured"
    assert "beginning" in project.read_text(encoding="utf-8")

    session.rpc("editor.undo", {"steps": 1})
    assert session.rpc("timeline.active")["guides"] == []
    assert abs(session.rpc("timeline.active")["duration_sec"] - 6.0) < 0.35

    session.rpc("editor.undo", {"steps": 1})
    assert session.rpc("timeline.active")["duration_frames"] == 0
