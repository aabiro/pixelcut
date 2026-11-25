"""Tests for VideoPerceptionEngine: probe, scene detection, multicam FFT audio sync, contact sheet."""

from __future__ import annotations

import base64
import io
import subprocess
from pathlib import Path

from PIL import Image

from pixelcut_mcp.config import RuntimeConfig
from pixelcut_mcp.perception import VideoPerceptionEngine


def _gen_multiscene_clip(out_path: Path, ffmpeg: str) -> None:
    """Create a 12-second 3-scene colorful clip with tone audio."""
    cmd = [
        ffmpeg, "-y", "-hide_banner", "-v", "error",
        "-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=4",
        "-f", "lavfi", "-i", "smptebars=s=640x360:r=30:d=4",
        "-f", "lavfi", "-i", "mandelbrot=s=640x360:r=30",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=12",
        "-filter_complex",
        "[2:v]trim=duration=4,setpts=PTS-STARTPTS[v2];"
        "[0:v][1:v][v2]concat=n=3:v=1:a=0,format=yuv420p[vout]",
        "-map", "[vout]", "-map", "3:a",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
        str(out_path),
    ]
    subprocess.run(cmd, check=True)


def test_probe_analyze_and_contact_sheet(tmp_path: Path):
    cfg = RuntimeConfig.discover()
    eng = VideoPerceptionEngine(cfg.ffmpeg_bin, cfg.ffprobe_bin)
    vid = tmp_path / "multiscene.mp4"
    _gen_multiscene_clip(vid, eng.ffmpeg)

    probe = eng.probe(vid)
    assert probe["width"] == 640 and probe["height"] == 360
    assert 11.5 <= probe["duration_sec"] <= 12.5
    assert probe["has_video"] and probe["has_audio"]

    analysis = eng.analyze_footage(vid, detect_scenes=True, scene_threshold=0.25)
    assert analysis["scene_count"] >= 3
    assert analysis["suggested_arc"]["beginning"] is not None
    assert analysis["suggested_arc"]["end"] is not None

    sheet = eng.extract_contact_sheet(vid, count=6, cols=3)
    assert sheet["mime_type"] == "image/jpeg"
    assert len(sheet["tiles"]) == 6
    img = Image.open(io.BytesIO(base64.b64decode(sheet["image_base64"])))
    assert img.size == (3 * 384, 2 * 216)


def test_multicam_audio_fft_sync(tmp_path: Path):
    """Create 2 camera clips sharing an identical impulse/chirp audio track shifted by exactly +0.75s."""
    cfg = RuntimeConfig.discover()
    eng = VideoPerceptionEngine(cfg.ffmpeg_bin, cfg.ffprobe_bin)

    # Generate a sharp distinctive audio signal (short burst at t=2.0s + t=4.2s)
    master_wav = tmp_path / "master.wav"
    subprocess.run(
        [
            eng.ffmpeg, "-y", "-hide_banner", "-v", "error",
            "-f", "lavfi",
            "-i", "aevalsrc='(sin(2*PI*880*t)*exp(-40*(t-2.0)*(t-2.0)) + sin(2*PI*1320*t)*exp(-40*(t-3.7)*(t-3.7)))':s=16000:d=6",
            str(master_wav),
        ],
        check=True,
    )

    cam1 = tmp_path / "cam1.mp4"
    cam3 = tmp_path / "cam3.mp4"

    # Cam 1 starts at master t=0.0s (duration 5s)
    subprocess.run(
        [
            eng.ffmpeg, "-y", "-hide_banner", "-v", "error",
            "-f", "lavfi", "-i", "color=c=red:s=320x180:r=30:d=5",
            "-i", str(master_wav), "-t", "5",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
            str(cam1),
        ],
        check=True,
    )
    # Cam 3 starts 0.75s AFTER Cam 1 (trimmed from master t=0.75s)
    subprocess.run(
        [
            eng.ffmpeg, "-y", "-hide_banner", "-v", "error",
            "-f", "lavfi", "-i", "color=c=blue:s=320x180:r=30:d=4.5",
            "-ss", "0.75", "-i", str(master_wav), "-t", "4.5",
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest",
            str(cam3),
        ],
        check=True,
    )

    sync = eng.sync_audio_offsets([cam1, cam3], reference_index=0)
    cam3_angle = sync["angles"][1]
    assert abs(cam3_angle["offset_sec"] - 0.75) < 0.05, f"Expected ~0.75s offset, got {cam3_angle}"
    assert cam3_angle["confidence"] > 0.5
