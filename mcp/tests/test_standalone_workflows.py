"""End-to-end workflow tests proving all 3 natural-language user editing prompts on real generated videos."""

from __future__ import annotations

import base64
import io
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image

from pixelcut_mcp.config import RuntimeConfig
from pixelcut_mcp.server import EditorSessionManager


def _make_clip(ffmpeg: str, out: Path, lavfi_video: str, duration: float, freq: int = 440) -> Path:
    subprocess.run(
        [
            ffmpeg, "-y", "-hide_banner", "-v", "error",
            "-f", "lavfi", "-i", lavfi_video,
            "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={duration}",
            "-t", str(duration),
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest",
            str(out),
        ],
        check=True,
    )
    return out


def _decode_rgb(b64_png: str) -> np.ndarray:
    img = Image.open(io.BytesIO(base64.b64decode(b64_png))).convert("RGB")
    return np.asarray(img, dtype=np.float32)


def test_workflow_1_best_20s_three_act_cut_and_atomic_undo(tmp_path: Path):
    """Prompt 1: 'take the best 20 sec cut you can of this ensure it has a beginning middle end'."""
    cfg = RuntimeConfig.discover()
    session = EditorSessionManager(RuntimeConfig(**{**cfg.__dict__, "backend_preference": "standalone"}))
    src = _make_clip(session.perception.ffmpeg, tmp_path / "raw_30s.mp4", "testsrc2=s=640x360:r=30:d=30", 30.0)

    session.rpc("project.new", {"name": "Best 20s Cut", "profile_id": "atsc_720p_30"})
    imp = session.rpc("bin.import_media", {"paths": [str(src)]})
    bid = imp["imported"][0]["id"]

    analysis = session.perception.analyze_footage(src, detect_scenes=False, target_segment_sec=5.0)
    assert len(analysis["segments"]) >= 5

    # Assemble 3-act 20s cut atomically: Beginning (5s) + Middle (10s) + End (5s)
    plan = session.rpc("transaction.execute", {
        "label": "Assemble 20s 3-act highlight cut",
        "ops": [
            {"method": "clip.insert", "params": {"bin_id": bid, "track_id": "V1", "in_sec": 0.0, "out_sec": 5.0}, "as": "act1"},
            {"method": "clip.insert", "params": {"bin_id": bid, "track_id": "V1", "in_sec": 10.0, "out_sec": 20.0}, "as": "act2"},
            {"method": "clip.insert", "params": {"bin_id": bid, "track_id": "V1", "in_sec": 25.0, "out_sec": 30.0}, "as": "act3"},
            {"method": "fade.apply", "params": {"clip_id": "$ref:act3.clip_id", "fade_type": "fade_to_black", "duration_sec": 1.0}},
            {"method": "timeline.set_zone", "params": {"in_sec": 0.0, "out_sec": 20.0}},
        ],
    })
    assert plan["ok"]
    assert abs(plan["duration_sec"] - 20.0) < 0.1

    # Save valid .kdenlive XML and verify round-trip
    proj_path = tmp_path / "best_20s.kdenlive"
    saved = session.rpc("project.save", {"path": str(proj_path)})
    assert proj_path.is_file() and saved["size_bytes"] > 500
    assert "<mlt" in proj_path.read_text(encoding="utf-8")

    # Render deliverable MP4
    out_mp4 = tmp_path / "best_20s_out.mp4"
    rendered = session.rpc("render.start", {"output_path": str(out_mp4), "wait": True})
    assert rendered["status"] == "completed"
    assert abs(rendered["probe"]["duration_sec"] - 20.0) < 0.25

    # Verify ONE undo reverts the entire 5-step atomic transaction!
    session.rpc("editor.undo", {"steps": 1})
    assert session.rpc("timeline.active")["duration_frames"] == 0
    session.rpc("editor.redo", {"steps": 1})
    assert abs(session.rpc("timeline.active")["duration_sec"] - 20.0) < 0.1


def test_workflow_2_intro_fade_to_black_and_multicam_stitch(tmp_path: Path):
    """Prompt 2: 'Put a beginning scene with a fade out to black before stitching the best parts of camera angle 1 and 3'."""
    cfg = RuntimeConfig.discover()
    session = EditorSessionManager(RuntimeConfig(**{**cfg.__dict__, "backend_preference": "standalone"}))
    ff = session.perception.ffmpeg

    intro = _make_clip(ff, tmp_path / "intro.mp4", "color=c=0xFFE066:s=640x360:r=30:d=3", 3.0, freq=330)
    cam1 = _make_clip(ff, tmp_path / "cam1.mp4", "color=c=0xE63946:s=640x360:r=30:d=6", 6.0, freq=440)
    cam3 = _make_clip(ff, tmp_path / "cam3.mp4", "color=c=0x1D3557:s=640x360:r=30:d=6", 6.0, freq=440)

    session.rpc("project.new", {"name": "Multicam Intro + Stitch", "profile_id": "atsc_720p_30"})
    imp = session.rpc("bin.import_media", {"paths": [str(intro), str(cam1), str(cam3)]})
    b_intro, b_cam1, b_cam3 = [x["id"] for x in imp["imported"]]

    session.rpc("transaction.execute", {
        "label": "Intro fade-to-black + Cam 1 & Cam 3 stitch",
        "ops": [
            {"method": "bin.set_tags", "params": {"bin_id": b_intro, "tags": ["intro"]}},
            {"method": "bin.set_tags", "params": {"bin_id": b_cam1, "tags": ["cam1"]}},
            {"method": "bin.set_tags", "params": {"bin_id": b_cam3, "tags": ["cam3"]}},
            {"method": "clip.insert", "params": {"bin_id": b_intro, "track_id": "V1", "position_sec": 0.0}, "as": "intro_clip"},
            {"method": "fade.apply", "params": {"clip_id": "$ref:intro_clip.clip_id", "fade_type": "fade_to_black", "duration_sec": 1.0}},
            {"method": "multicam.cut_sequence", "params": {
                "start_sec": 3.2,
                "master_audio_bin_id": b_cam1,
                "cuts": [
                    {"bin_id": b_cam1, "in_sec": 0.0, "out_sec": 2.0},
                    {"bin_id": b_cam3, "in_sec": 2.0, "out_sec": 4.0},
                    {"bin_id": b_cam1, "in_sec": 4.0, "out_sec": 6.0},
                ],
            }},
        ],
    })

    # Verify visual frames across the timeline!
    f_intro_bright = _decode_rgb(session.rpc("preview.frame", {"timecode": "00:00:00.500"})["image_base64"])
    f_black_gap = _decode_rgb(session.rpc("preview.frame", {"timecode": "00:00:03.050"})["image_base64"])
    f_cam1 = _decode_rgb(session.rpc("preview.frame", {"timecode": "00:00:04.000"})["image_base64"])
    f_cam3 = _decode_rgb(session.rpc("preview.frame", {"timecode": "00:00:06.000"})["image_base64"])

    assert float(np.mean(f_intro_bright)) > 120.0, "Intro should start bright"
    assert float(np.mean(f_black_gap)) < 15.0, "Fade-to-black + black breath should be dark"
    # Cam 1 is red-dominant; Cam 3 is blue-dominant
    assert float(np.mean(f_cam1[:, :, 0])) > float(np.mean(f_cam1[:, :, 2])) + 80
    assert float(np.mean(f_cam3[:, :, 2])) > float(np.mean(f_cam3[:, :, 0])) + 30


def test_workflow_3_black_and_white_film_noir_style(tmp_path: Path):
    """Prompt 3: 'make this video in black and white film noir style'."""
    cfg = RuntimeConfig.discover()
    session = EditorSessionManager(RuntimeConfig(**{**cfg.__dict__, "backend_preference": "standalone"}))
    src = _make_clip(session.perception.ffmpeg, tmp_path / "color_scene.mp4", "smptebars=s=640x360:r=30:d=4", 4.0)

    session.rpc("project.new", {"name": "Film Noir Grade", "profile_id": "atsc_720p_30"})
    bid = session.rpc("bin.import_media", {"paths": [str(src)]})["imported"][0]["id"]
    session.rpc("clip.insert", {"bin_id": bid, "track_id": "V1"})

    before_rgb = _decode_rgb(session.rpc("preview.frame", {"timecode": "00:00:01.000"})["image_base64"])
    before_chroma = float(np.mean(np.abs(before_rgb[:, :, 0] - before_rgb[:, :, 2])))
    assert before_chroma > 35.0, f"Baseline SMPTE bars should be colorful, got chroma={before_chroma}"

    # Apply Film Noir style recipe to master timeline
    applied = session.rpc("effect.apply_style_recipe", {"style": "film_noir", "target_type": "master"})
    assert applied["ok"] and len(applied["applied_effects"]) == 4

    after_rgb = _decode_rgb(session.rpc("preview.frame", {"timecode": "00:00:01.000"})["image_base64"])
    after_chroma = float(np.mean(np.abs(after_rgb[:, :, 0] - after_rgb[:, :, 2])))
    assert after_chroma < 3.5, f"Film Noir frame must be monochrome, got chroma spread={after_chroma}"

    # Verify vignette darkened corners relative to center
    h, w, _ = after_rgb.shape
    center_luma = float(np.mean(after_rgb[h // 3 : 2 * h // 3, w // 3 : 2 * w // 3]))
    corner_luma = float(np.mean(after_rgb[: h // 8, : w // 8]))
    assert corner_luma < center_luma, f"Expected vignette to darken corners ({corner_luma}) vs center ({center_luma})"

    # Verify full render succeeds
    out = tmp_path / "noir_out.mp4"
    res = session.rpc("render.start", {"output_path": str(out), "wait": True})
    assert res["status"] == "completed" and out.is_file()
