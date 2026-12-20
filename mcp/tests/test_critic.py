"""The critic card, the brief on the project, and a real model answering the shipped prompt."""

from __future__ import annotations

import json
import subprocess
import urllib.request
from pathlib import Path

import pytest

from pixelcut_mcp.config import RuntimeConfig
from pixelcut_mcp.critic import accept_line, parse_card, refuse_card, write_card
from pixelcut_mcp.director import assemble, drop_span, hold_span, screen
from pixelcut_mcp.prompts import REQUIRED, critic_prompt, load
from pixelcut_mcp.server import EditorSessionManager


def test_prompt_collection_asks_for_the_contract():
    for name, needles in REQUIRED.items():
        text = load(name)
        for needle in needles:
            assert needle in text, name


def test_parse_card_rejects_a_fourth_line():
    raw = json.dumps({"lines": [
        {"action": "trim", "guide": "beginning", "because": "short"},
        {"action": "hold", "guide": "middle", "because": "pause"},
        {"action": "in the way", "guide": "end", "because": "dark"},
        {"action": "trim", "guide": "end", "because": "again"},
    ]})
    with pytest.raises(ValueError):
        parse_card(raw)


def test_brief_roundtrips_through_the_project_file(tmp_path: Path):
    session = _session()
    source = _clip(session, tmp_path)
    project = tmp_path / "brief.kdenlive"
    assemble(session, str(source), target_seconds=6, project_path=str(project), name="Lobby", tone="dry comedy", detect_scenes=False, profile_id="atsc_720p_30")
    assert "pixelcut_brief" in project.read_text(encoding="utf-8")
    reopened = EditorSessionManager(session.config)
    opened = reopened.rpc("project.open", {"path": str(project)})
    brief = opened["state"]["brief"]
    assert brief["tone"] == "dry comedy"
    assert brief["music_off_the_line"] is True
    assert brief["target_seconds"] == 6


def test_refuse_leaves_the_cut_and_accept_trims_it(tmp_path: Path):
    session = _session()
    source = _clip(session, tmp_path)
    assemble(session, str(source), target_seconds=6, project_path=str(tmp_path / "cut.kdenlive"), detect_scenes=False, profile_id="atsc_720p_30")
    notes = screen(session)["notes"]
    before = session.rpc("timeline.active")["duration_sec"]

    def fake(_prompt: str) -> str:
        return json.dumps({"lines": [{"action": "trim", "guide": "middle", "because": "it carries half the reel"}]})

    write_card(session, notes, complete=fake)
    assert "pixelcut_critic" in (tmp_path / "cut.kdenlive").read_text(encoding="utf-8")
    refused = refuse_card(session)
    assert refused["changed"] is False
    assert session.rpc("timeline.active")["duration_sec"] == before

    write_card(session, notes, complete=fake)
    accepted = accept_line(session, 0)
    assert accepted["changed"] is True
    assert accepted["duration_sec"] < before
    session.rpc("editor.undo", {"steps": 1})
    assert abs(session.rpc("timeline.active")["duration_sec"] - before) < 0.05


def test_qwen_answers_the_critic_prompt_about_the_real_problem():
    try:
        urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=2)
    except Exception as exc:
        if __import__("os").environ.get("PIXELCUT_REQUIRE_INFERENCE") == "1":
            raise
        pytest.skip(f"Ollama is not answering: {exc}")
    notes = [
        {"role": "beginning", "duration_sec": 0.3, "flags": ["very short"]},
        {"role": "middle", "duration_sec": 8.0, "flags": ["dark"]},
        {"role": "end", "duration_sec": 2.0, "flags": []},
    ]
    prompt = critic_prompt(notes)
    from pixelcut_mcp.critic import ask_ollama

    card = parse_card(ask_ollama(prompt, model="qwen2.5:7b"))
    assert len(card) <= 3
    assert card
    named = {(line["action"], line["guide"]) for line in card}
    assert ("trim", "beginning") in named or ("in the way", "middle") in named


def test_hold_and_drop_are_one_undo_each(tmp_path: Path):
    session = _session()
    source = _clip(session, tmp_path)
    assemble(session, str(source), target_seconds=6, project_path=str(tmp_path / "house.kdenlive"), detect_scenes=False, profile_id="atsc_720p_30")
    screen(session)
    before = session.rpc("timeline.active")["duration_sec"]

    held = hold_span(session, "beginning", extra_sec=0.5)
    assert held["changed"] is True
    assert held["duration_sec"] > before
    session.rpc("editor.undo", {"steps": 1})
    assert abs(session.rpc("timeline.active")["duration_sec"] - before) < 0.05

    dropped = drop_span(session, "middle")
    assert dropped["changed"] is True
    assert dropped["duration_sec"] < before
    session.rpc("editor.undo", {"steps": 1})
    assert abs(session.rpc("timeline.active")["duration_sec"] - before) < 0.05


def test_installed_kdenlive_melt_loads_the_three_act_cut(tmp_path: Path):
    melt = Path("/Volumes/MICRON_250GB/Applications/kdenlive.app/Contents/MacOS/melt")
    if not melt.is_file():
        pytest.skip("Kdenlive 26.08.3 is not mounted at /Volumes/MICRON_250GB/Applications")
    session = _session()
    source = _clip(session, tmp_path)
    project = tmp_path / "tonight.kdenlive"
    laid = assemble(
        session, str(source), target_seconds=6, project_path=str(project),
        name="Tonight", tone="dry comedy", detect_scenes=False, profile_id="atsc_720p_30",
    )
    screen(session)
    loaded = subprocess.run([str(melt), str(project), "-consumer", "xml", "-silent"], capture_output=True, text=True, check=True)
    # 6.0s at 30 fps is 180 frames. MLT's inclusive out is the last frame, 179.
    assert 'out="179"' in loaded.stdout
    assert laid["duration_sec"] == 6.0
    assert "dry comedy" in project.read_text(encoding="utf-8")
    assert "beginning" in project.read_text(encoding="utf-8")


def test_premiere_of_the_locked_cut(tmp_path: Path):
    session = _session()
    source = _clip(session, tmp_path)
    project = tmp_path / "premiere.kdenlive"
    assemble(session, str(source), target_seconds=6, project_path=str(project), tone="closeup", detect_scenes=False, profile_id="atsc_720p_30")
    screen(session)
    out = tmp_path / "premiere.mp4"
    rendered = session.rpc("render.start", {"output_path": str(out), "wait": True})
    assert rendered["status"] == "completed"
    assert out.is_file()
    assert rendered["probe"]["duration_sec"] > 1


def _session() -> EditorSessionManager:
    cfg = RuntimeConfig.discover()
    return EditorSessionManager(RuntimeConfig(**{**cfg.__dict__, "backend_preference": "standalone"}))


def _clip(session: EditorSessionManager, folder: Path) -> Path:
    source = folder / "source.mp4"
    subprocess.run(
        [
            session.perception.ffmpeg, "-y", "-hide_banner", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=8",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=8",
            "-t", "8", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", str(source),
        ],
        check=True,
    )
    return source
