"""Multimodal Video Perception Engine for PixelCut MCP.

Provides vision/audio intelligence for any LLM client:
- media_probe: full ffprobe metadata (streams, fps, duration, codecs, timecode)
- media_analyze_footage: shot/scene boundaries + Laplacian sharpness, motion energy,
  audio RMS/loudness, silence detection, and optional Whisper transcription
- multicam_sync_angles: sub-frame FFT audio cross-correlation & timecode alignment
- media_extract_contact_sheet: compact timecoded tiled JPEG contact sheets
  returned directly to LLMs as MCP ImageContent
"""

from __future__ import annotations

import base64
import io
import json
import math
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import numpy as np
from PIL import Image, ImageDraw, ImageFont


def format_timecode(seconds: float) -> str:
    """Format seconds as HH:MM:SS.mmm."""
    seconds = max(0.0, float(seconds))
    hrs = int(seconds // 3600)
    mins = int((seconds % 3600) // 60)
    secs = seconds % 60.0
    return f"{hrs:02d}:{mins:02d}:{secs:06.3f}"


def parse_timecode(value: str | int | float, fps: float = 30.0) -> float:
    """Parse seconds, frame count, or HH:MM:SS(.mmm/:ff) string into seconds."""
    if isinstance(value, (int, float)):
        return max(0.0, float(value))
    s = str(value).strip()
    if not s:
        return 0.0
    if s.endswith("f"):
        return max(0.0, float(s[:-1]) / max(fps, 1e-6))
    if s.endswith("s"):
        return max(0.0, float(s[:-1]))
    parts = s.split(":")
    if len(parts) == 1:
        return max(0.0, float(parts[0]))
    if len(parts) == 2:
        return max(0.0, int(parts[0]) * 60.0 + float(parts[1]))
    if len(parts) == 3:
        return max(0.0, int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + float(parts[2]))
    if len(parts) == 4:
        return max(
            0.0,
            int(parts[0]) * 3600.0 + int(parts[1]) * 60.0 + int(parts[2]) + int(parts[3]) / max(fps, 1e-6),
        )
    raise ValueError(f"Unrecognized timecode format: '{value}'")


def _parse_fps(rate_str: str) -> float:
    if not rate_str or rate_str == "0/0":
        return 30.0
    if "/" in rate_str:
        num, den = rate_str.split("/", 1)
        d = float(den)
        return float(num) / d if d else 30.0
    return float(rate_str)


@dataclass
class ShotSegment:
    index: int
    start_sec: float
    end_sec: float
    duration_sec: float
    midpoint_sec: float
    sharpness_score: float = 0.0
    motion_score: float = 0.0
    audio_rms_db: float = -60.0
    brightness: float = 0.5
    overall_score: float = 0.0
    transcript: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = {
            "index": self.index,
            "start_sec": round(self.start_sec, 3),
            "end_sec": round(self.end_sec, 3),
            "start_tc": format_timecode(self.start_sec),
            "end_tc": format_timecode(self.end_sec),
            "duration_sec": round(self.duration_sec, 3),
            "midpoint_sec": round(self.midpoint_sec, 3),
            "midpoint_tc": format_timecode(self.midpoint_sec),
            "sharpness_score": round(self.sharpness_score, 3),
            "motion_score": round(self.motion_score, 3),
            "audio_rms_db": round(self.audio_rms_db, 2),
            "brightness": round(self.brightness, 3),
            "overall_score": round(self.overall_score, 3),
        }
        if self.transcript:
            d["transcript"] = self.transcript
        return d


class VideoPerceptionEngine:
    """Runs FFmpeg/FFprobe/NumPy/Pillow/Whisper analysis locally without blowing LLM context."""

    def __init__(self, ffmpeg_bin: Optional[str], ffprobe_bin: Optional[str]):
        self.ffmpeg = ffmpeg_bin or "ffmpeg"
        self.ffprobe = ffprobe_bin or "ffprobe"

    def probe(self, media_path: str | Path) -> dict[str, Any]:
        p = Path(media_path).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Media file not found: {p}")

        cmd = [
            self.ffprobe,
            "-v", "error",
            "-print_format", "json",
            "-show_format",
            "-show_streams",
            str(p),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=45)
        raw = json.loads(res.stdout)
        fmt = raw.get("format", {})
        streams = raw.get("streams", [])

        v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
        a_streams = [s for s in streams if s.get("codec_type") == "audio"]
        duration = float(fmt.get("duration") or (v_stream or {}).get("duration") or 0.0)

        fps = 30.0
        width = 0
        height = 0
        v_codec = None
        pix_fmt = None
        timecode = fmt.get("tags", {}).get("timecode")
        if v_stream:
            fps = _parse_fps(v_stream.get("avg_frame_rate") or v_stream.get("r_frame_rate") or "30/1")
            width = int(v_stream.get("width") or 0)
            height = int(v_stream.get("height") or 0)
            v_codec = v_stream.get("codec_name")
            pix_fmt = v_stream.get("pix_fmt")
            if not timecode:
                timecode = v_stream.get("tags", {}).get("timecode")

        return {
            "path": str(p),
            "filename": p.name,
            "size_bytes": int(fmt.get("size") or p.stat().st_size),
            "duration_sec": round(duration, 4),
            "duration_tc": format_timecode(duration),
            "format_name": fmt.get("format_name", ""),
            "bit_rate": int(fmt.get("bit_rate") or 0),
            "has_video": v_stream is not None,
            "has_audio": len(a_streams) > 0,
            "width": width,
            "height": height,
            "fps": round(fps, 4),
            "frame_count": int((v_stream or {}).get("nb_frames") or round(duration * fps)),
            "video_codec": v_codec,
            "pix_fmt": pix_fmt,
            "audio_streams": [
                {
                    "index": s.get("index"),
                    "codec": s.get("codec_name"),
                    "channels": int(s.get("channels") or 0),
                    "sample_rate": int(s.get("sample_rate") or 0),
                }
                for s in a_streams
            ],
            "timecode": timecode,
        }

    def detect_scenes(self, media_path: str | Path, threshold: float = 0.28) -> list[float]:
        """Return scene-cut timestamps in seconds using ffmpeg's scdet / scene filter."""
        p = Path(media_path).expanduser().resolve()
        cmd = [
            self.ffmpeg,
            "-hide_banner",
            "-i", str(p),
            "-vf", f"select='gt(scene,{threshold})',showinfo",
            "-f", "null",
            "-",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=900)
        cuts: list[float] = []
        for match in re.finditer(r"pts_time:([0-9]+(?:\.[0-9]+)?)", res.stderr):
            t = float(match.group(1))
            if not cuts or (t - cuts[-1]) >= 0.4:
                cuts.append(t)
        return cuts

    def extract_pcm_mono(self, media_path: str | Path, sample_rate: int = 8000, max_seconds: Optional[float] = None) -> np.ndarray:
        """Decode mono float32 PCM audio via ffmpeg for waveform energy & multicam FFT sync."""
        p = Path(media_path).expanduser().resolve()
        cmd = [self.ffmpeg, "-hide_banner", "-v", "error", "-i", str(p)]
        if max_seconds is not None:
            cmd += ["-t", str(max_seconds)]
        cmd += ["-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "f32le", "pipe:1"]
        res = subprocess.run(cmd, capture_output=True, check=True, timeout=600)
        if not res.stdout:
            raise ValueError("The audio decoder returned no samples.")
        return np.frombuffer(res.stdout, dtype=np.float32).copy()

    def sample_frame_metrics(self, media_path: str | Path, timestamps: list[float], thumb_w: int = 160, thumb_h: int = 90) -> list[dict[str, float]]:
        """Extract low-res RGB thumbnails at timestamps and compute Laplacian sharpness, brightness, and frame diff motion."""
        p = Path(media_path).expanduser().resolve()
        metrics: list[dict[str, float]] = []
        prev_gray: Optional[np.ndarray] = None

        for ts in timestamps:
            cmd = [
                self.ffmpeg,
                "-hide_banner",
                "-v", "error",
                "-ss", f"{max(0.0, ts):.3f}",
                "-i", str(p),
                "-frames:v", "1",
                "-vf", f"scale={thumb_w}:{thumb_h}:force_original_aspect_ratio=decrease,pad={thumb_w}:{thumb_h}:(ow-iw)/2:(oh-ih)/2",
                "-f", "rawvideo",
                "-pix_fmt", "rgb24",
                "pipe:1",
            ]
            res = subprocess.run(cmd, capture_output=True, check=True, timeout=60)
            expected = thumb_w * thumb_h * 3
            if len(res.stdout) != expected:
                raise ValueError(f"Could not decode a complete video frame at {ts:.3f}s.")

            arr = np.frombuffer(res.stdout[:expected], dtype=np.uint8).reshape((thumb_h, thumb_w, 3)).astype(np.float32) / 255.0
            gray = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]

            # 2D discrete Laplacian variance as sharpness proxy
            lap = (
                -4.0 * gray[1:-1, 1:-1]
                + gray[:-2, 1:-1]
                + gray[2:, 1:-1]
                + gray[1:-1, :-2]
                + gray[1:-1, 2:]
            )
            sharpness = float(np.var(lap) * 1000.0)
            brightness = float(np.mean(gray))
            motion = float(np.mean(np.abs(gray - prev_gray))) if prev_gray is not None else 0.0
            prev_gray = gray
            metrics.append({"sharpness": sharpness, "brightness": brightness, "motion": motion})

        return metrics

    def transcribe(
        self,
        media_path: str | Path,
        model_size: str = "base",
        language: Optional[str] = None,
    ) -> dict[str, Any]:
        """Transcribe speech with faster-whisper if installed, or whisper CLI if available."""
        p = Path(media_path).expanduser().resolve()
        if not p.is_file():
            raise FileNotFoundError(f"Media file not found: {p}")

        try:
            from faster_whisper import WhisperModel  # type: ignore

            model = WhisperModel(model_size, device="auto", compute_type="int8")
            segments_iter, info = model.transcribe(str(p), language=language, vad_filter=True)
            segments = []
            for seg in segments_iter:
                segments.append(
                    {
                        "start_sec": round(float(seg.start), 3),
                        "end_sec": round(float(seg.end), 3),
                        "start_tc": format_timecode(seg.start),
                        "end_tc": format_timecode(seg.end),
                        "text": seg.text.strip(),
                    }
                )
            return {
                "engine": "faster-whisper",
                "model": model_size,
                "language": getattr(info, "language", language or "unknown"),
                "segments": segments,
                "full_text": " ".join(s["text"] for s in segments),
            }
        except ImportError:
            pass

        # Fallback: check system whisper CLI
        import shutil

        whisper_cli = shutil.which("whisper")
        if whisper_cli:
            with tempfile.TemporaryDirectory(prefix="pixelcut-whisper-") as td:
                cmd = [whisper_cli, str(p), "--model", model_size, "--output_format", "json", "--output_dir", td]
                if language:
                    cmd += ["--language", language]
                subprocess.run(cmd, capture_output=True, text=True, check=True, timeout=900)
                json_file = Path(td) / f"{p.stem}.json"
                if json_file.is_file():
                    data = json.loads(json_file.read_text(encoding="utf-8"))
                    segs = [
                        {
                            "start_sec": round(float(s["start"]), 3),
                            "end_sec": round(float(s["end"]), 3),
                            "start_tc": format_timecode(s["start"]),
                            "end_tc": format_timecode(s["end"]),
                            "text": str(s.get("text", "")).strip(),
                        }
                        for s in data.get("segments", [])
                    ]
                    return {
                        "engine": "whisper-cli",
                        "model": model_size,
                        "language": data.get("language", language or "unknown"),
                        "segments": segs,
                        "full_text": data.get("text", "").strip(),
                    }

        return {
            "engine": "unavailable",
            "model": model_size,
            "language": language or "unknown",
            "segments": [],
            "full_text": "",
            "note": "Install faster-whisper (`uv pip install 'pixelcut-mcp[whisper]'`) to enable local speech transcription.",
        }

    def analyze_footage(
        self,
        media_path: str | Path,
        detect_scenes: bool = True,
        scene_threshold: float = 0.28,
        audio_energy: bool = True,
        sharpness_motion: bool = True,
        transcribe: bool = False,
        target_segment_sec: float = 4.0,
        max_segments: int = 30,
    ) -> dict[str, Any]:
        """Full multimodal footage analysis returning ranked candidate shots for highlight/narrative cutting."""
        info = self.probe(media_path)
        duration = float(info["duration_sec"])
        if duration <= 0.0:
            return {"probe": info, "segments": [], "recommended_arc": {}}

        boundaries = [0.0]
        if detect_scenes and info["has_video"]:
            cuts = self.detect_scenes(media_path, threshold=scene_threshold)
            boundaries.extend(t for t in cuts if 0.25 < t < duration - 0.25)
        boundaries.append(duration)
        boundaries = sorted(set(round(b, 3) for b in boundaries))

        # If a single continuous shot is very long, subdivide into candidate beats so LLM can pick highlights
        refined: list[tuple[float, float]] = []
        for s, e in zip(boundaries[:-1], boundaries[1:]):
            seg_len = e - s
            if seg_len < 0.2:
                continue
            if seg_len > max(target_segment_sec * 2.2, 8.0):
                n_chunks = max(2, int(math.ceil(seg_len / max(target_segment_sec, 2.0))))
                step = seg_len / n_chunks
                for i in range(n_chunks):
                    refined.append((s + i * step, min(e, s + (i + 1) * step)))
            else:
                refined.append((s, e))

        # Cap total evaluated segments evenly if huge file
        if len(refined) > max_segments:
            idxs = np.linspace(0, len(refined) - 1, max_segments).astype(int)
            refined = [refined[i] for i in idxs]

        pcm = np.zeros(0, dtype=np.float32)
        sr = 8000
        if audio_energy and info["has_audio"]:
            pcm = self.extract_pcm_mono(media_path, sample_rate=sr)

        midpoints = [(s + e) / 2.0 for s, e in refined]
        visual_metrics = (
            self.sample_frame_metrics(media_path, midpoints)
            if (sharpness_motion and info["has_video"])
            else [{"sharpness": 0.0, "brightness": 0.5, "motion": 0.0} for _ in refined]
        )

        transcript_data: Optional[dict[str, Any]] = None
        if transcribe and info["has_audio"]:
            transcript_data = self.transcribe(media_path)

        segments: list[ShotSegment] = []
        for i, ((s, e), vm) in enumerate(zip(refined, visual_metrics)):
            rms_db = -60.0
            if pcm.size > 0:
                i0 = max(0, int(s * sr))
                i1 = min(pcm.size, int(e * sr))
                if i1 > i0:
                    rms = float(np.sqrt(np.mean(np.square(pcm[i0:i1])) + 1e-12))
                    rms_db = max(-60.0, 20.0 * math.log10(rms))

            seg_text = ""
            if transcript_data and transcript_data.get("segments"):
                overlapping = [
                    t["text"]
                    for t in transcript_data["segments"]
                    if t["end_sec"] > s and t["start_sec"] < e
                ]
                seg_text = " ".join(overlapping).strip()

            segments.append(
                ShotSegment(
                    index=i,
                    start_sec=s,
                    end_sec=e,
                    duration_sec=e - s,
                    midpoint_sec=(s + e) / 2.0,
                    sharpness_score=vm["sharpness"],
                    motion_score=vm["motion"],
                    audio_rms_db=rms_db,
                    brightness=vm["brightness"],
                    transcript=seg_text,
                )
            )

        # Normalize & compute composite interest score
        max_sharp = max((seg.sharpness_score for seg in segments), default=1.0) or 1.0
        max_motion = max((seg.motion_score for seg in segments), default=1.0) or 1.0
        for seg in segments:
            sharp_n = seg.sharpness_score / max_sharp
            motion_n = seg.motion_score / max_motion
            # Penalize pure black/overexposed frames
            exposure_n = 1.0 - min(1.0, abs(seg.brightness - 0.45) * 2.0)
            audio_n = max(0.0, min(1.0, (seg.audio_rms_db + 50.0) / 45.0))
            speech_bonus = 0.15 if seg.transcript else 0.0
            seg.overall_score = 0.35 * sharp_n + 0.25 * motion_n + 0.20 * exposure_n + 0.20 * audio_n + speech_bonus

        # Suggest a 3-act narrative arc (beginning / middle / end)
        n = len(segments)
        third = max(1, n // 3)
        beg = max(segments[:third], key=lambda x: x.overall_score) if segments else None
        mid_pool = segments[third : max(third + 1, 2 * third)] or segments
        mid = sorted(mid_pool, key=lambda x: -x.overall_score)[:3]
        end_pool = segments[max(1, 2 * third) :] or segments
        end = max(end_pool, key=lambda x: x.overall_score) if end_pool else None

        return {
            "probe": info,
            "scene_count": len(segments),
            "segments": [seg.to_dict() for seg in segments],
            "top_segments": [s.index for s in sorted(segments, key=lambda x: -x.overall_score)[:6]],
            "suggested_arc": {
                "beginning": beg.to_dict() if beg else None,
                "middle": [m.to_dict() for m in mid],
                "end": end.to_dict() if end else None,
            },
            "transcript": transcript_data,
        }

    def sync_audio_offsets(
        self,
        media_paths: list[str | Path],
        reference_index: int = 0,
        sample_rate: int = 8000,
        max_analyze_sec: float = 120.0,
    ) -> dict[str, Any]:
        """Compute sub-frame time offsets across camera angles via FFT audio cross-correlation."""
        if len(media_paths) < 2:
            raise ValueError("multicam sync requires at least 2 media files.")
        ref_path = Path(media_paths[reference_index]).expanduser().resolve()
        ref_pcm = self.extract_pcm_mono(ref_path, sample_rate=sample_rate, max_seconds=max_analyze_sec)
        if ref_pcm.size == 0:
            raise RuntimeError(f"Reference clip '{ref_path}' has no readable audio stream for audio_xcorr sync.")

        ref_pcm = ref_pcm - float(np.mean(ref_pcm))
        ref_norm = float(np.linalg.norm(ref_pcm)) + 1e-12

        results = []
        for idx, mp in enumerate(media_paths):
            p = Path(mp).expanduser().resolve()
            if idx == reference_index:
                results.append(
                    {
                        "index": idx,
                        "path": str(p),
                        "offset_sec": 0.0,
                        "confidence": 1.0,
                        "is_reference": True,
                    }
                )
                continue

            sig = self.extract_pcm_mono(p, sample_rate=sample_rate, max_seconds=max_analyze_sec)
            if sig.size == 0:
                results.append(
                    {
                        "index": idx,
                        "path": str(p),
                        "offset_sec": 0.0,
                        "confidence": 0.0,
                        "is_reference": False,
                        "warning": "No audio stream detected; defaulting to 0.0s offset.",
                    }
                )
                continue

            sig = sig - float(np.mean(sig))
            sig_norm = float(np.linalg.norm(sig)) + 1e-12

            # Linear cross-correlation via zero-padded FFT
            n_fft = 1 << (ref_pcm.size + sig.size - 1).bit_length()
            f_ref = np.fft.rfft(ref_pcm, n=n_fft)
            f_sig = np.fft.rfft(sig, n=n_fft)
            corr = np.fft.irfft(f_ref * np.conj(f_sig), n=n_fft)

            # Rearrange lags: positive lag means sig starts AFTER ref (place sig at +offset_sec on timeline)
            max_idx = int(np.argmax(corr))
            lag_samples = max_idx if max_idx < n_fft // 2 else max_idx - n_fft
            offset_sec = float(lag_samples) / float(sample_rate)
            peak_val = float(corr[max_idx])
            confidence = max(0.0, min(1.0, peak_val / (ref_norm * sig_norm)))

            results.append(
                {
                    "index": idx,
                    "path": str(p),
                    "offset_sec": round(offset_sec, 4),
                    "confidence": round(confidence, 4),
                    "is_reference": False,
                }
            )

        # Normalize timeline start positions so all angles start >= 0.0s
        min_off = min(r["offset_sec"] for r in results)
        for r in results:
            r["timeline_start_sec"] = round(r["offset_sec"] - min_off, 4)

        return {
            "method": "audio_xcorr_fft",
            "sample_rate": sample_rate,
            "reference_path": str(ref_path),
            "angles": results,
        }

    def extract_contact_sheet(
        self,
        media_path: str | Path,
        timestamps: Optional[list[float]] = None,
        count: int = 12,
        cols: int = 4,
        tile_width: int = 384,
        tile_height: int = 216,
        jpeg_quality: int = 82,
    ) -> dict[str, Any]:
        """Build a compact tiled JPEG contact sheet with burned-in HH:MM:SS.mmm timecodes."""
        p = Path(media_path).expanduser().resolve()
        info = self.probe(p)
        duration = max(0.1, float(info["duration_sec"]))

        if not timestamps:
            n = max(1, min(count, 25))
            if n == 1:
                timestamps = [duration * 0.5]
            else:
                margin = min(0.5, duration * 0.05)
                timestamps = list(np.linspace(margin, max(margin, duration - margin), n))
        else:
            timestamps = [max(0.0, min(duration - 0.01, float(t))) for t in timestamps[:25]]

        cols = max(1, min(cols, len(timestamps)))
        rows = math.ceil(len(timestamps) / cols)
        sheet = Image.new("RGB", (cols * tile_width, rows * tile_height), color=(18, 18, 20))
        draw = ImageDraw.Draw(sheet)
        font = ImageFont.load_default()

        extracted: list[dict[str, Any]] = []
        for idx, ts in enumerate(timestamps):
            r = idx // cols
            c = idx % cols
            x0 = c * tile_width
            y0 = r * tile_height

            cmd = [
                self.ffmpeg,
                "-hide_banner",
                "-v", "error",
                "-ss", f"{ts:.3f}",
                "-i", str(p),
                "-frames:v", "1",
                "-vf", f"scale={tile_width}:{tile_height}:force_original_aspect_ratio=decrease,pad={tile_width}:{tile_height}:(ow-iw)/2:(oh-ih)/2:color=black",
                "-f", "image2pipe",
                "-vcodec", "png",
                "pipe:1",
            ]
            res = subprocess.run(cmd, capture_output=True, check=True, timeout=60)
            if not res.stdout:
                raise ValueError(f"No contact sheet frame at {ts:.3f}s.")
            tile = Image.open(io.BytesIO(res.stdout)).convert("RGB")
            sheet.paste(tile, (x0, y0))

            label = f"#{idx + 1}  {format_timecode(ts)}"
            # Dark semi-opaque pill header on tile
            draw.rectangle([x0 + 4, y0 + 4, x0 + 150, y0 + 22], fill=(0, 0, 0))
            draw.text((x0 + 8, y0 + 8), label, fill=(255, 240, 120), font=font)
            draw.rectangle([x0, y0, x0 + tile_width - 1, y0 + tile_height - 1], outline=(55, 55, 62), width=1)
            extracted.append({"tile": idx + 1, "timestamp_sec": round(ts, 3), "timecode": format_timecode(ts)})

        buf = io.BytesIO()
        sheet.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
        raw_bytes = buf.getvalue()
        return {
            "mime_type": "image/jpeg",
            "width": sheet.width,
            "height": sheet.height,
            "size_bytes": len(raw_bytes),
            "image_base64": base64.b64encode(raw_bytes).decode("ascii"),
            "tiles": extracted,
            "source_path": str(p),
            "source_duration_sec": round(duration, 3),
        }
