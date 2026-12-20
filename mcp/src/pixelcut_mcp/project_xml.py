"""Native Kdenlive (.kdenlive) MLT XML serializer/deserializer, title XML, SRT/ASS subtitles, and OTIO interchange."""

from __future__ import annotations

import json
import re
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from xml.dom import minidom

from .catalog import VideoProfile


def frames_to_mlt_clock(frames: int, fps: float) -> str:
    sec = max(0.0, frames / max(fps, 1e-6))
    hrs = int(sec // 3600)
    mins = int((sec % 3600) // 60)
    rem = sec % 60.0
    return f"{hrs:02d}:{mins:02d}:{rem:06.3f}"


def generate_kdenlivetitle_xml(
    text: str,
    width: int = 1920,
    height: int = 1080,
    font_family: str = "Sans Serif",
    font_size: int = 72,
    font_color: str = "255,255,255,255",
    background_color: str = "0,0,0,0",
    align: str = "center",
    position: str = "center",
    duration_frames: int = 150,
) -> str:
    """Generate a valid Kdenlive .kdenlivetitle XML payload."""
    root = ET.Element("kdenlivetitle", {
        "duration": str(duration_frames),
        "LC_NUMERIC": "C",
        "width": str(width),
        "height": str(height),
        "out": str(max(0, duration_frames - 1)),
    })

    if position == "lower_third":
        x, y = int(width * 0.08), int(height * 0.78)
    elif position == "top":
        x, y = int(width * 0.1), int(height * 0.12)
    else:
        x, y = int(width * 0.1), int(height * 0.42)

    item = ET.SubElement(root, "item", {"type": "QGraphicsTextItem", "z-index": "0"})
    ET.SubElement(item, "position", {"x": str(x), "y": str(y)})
    content = ET.SubElement(item, "content", {
        "line-spacing": "0",
        "shadow": "1;#cc000000;3;3;3",
        "font-underline": "0",
        "box-height": str(int(font_size * 2.5)),
        "font": font_family,
        "letter-spacing": "0",
        "font-pixel-size": str(font_size),
        "font-italic": "0",
        "alignment": "4" if align == "center" else ("2" if align == "right" else "1"),
        "font-weight": "700",
        "box-width": str(int(width * 0.8)),
        "font-color": font_color,
    })
    content.text = text
    ET.SubElement(root, "startviewport", {"rect": f"0,0,{width},{height}"})
    ET.SubElement(root, "endviewport", {"rect": f"0,0,{width},{height}"})
    ET.SubElement(root, "background", {"color": background_color})
    return ET.tostring(root, encoding="unicode")


def serialize_kdenlive_project(state: dict[str, Any], profile: VideoProfile) -> str:
    """Emit a Kdenlive 26.08 / MLT 7 compatible .kdenlive XML document."""
    fps = profile.fps
    mlt = ET.Element("mlt", {
        "LC_NUMERIC": "C",
        "producer": "main_bin",
        "version": "7.38.0",
        "root": str(Path(state.get("project_path") or ".").parent),
    })

    ET.SubElement(mlt, "profile", {
        "description": profile.description,
        "width": str(profile.width),
        "height": str(profile.height),
        "progressive": "1" if profile.progressive else "0",
        "sample_aspect_num": str(profile.sample_aspect_num),
        "sample_aspect_den": str(profile.sample_aspect_den),
        "display_aspect_num": str(profile.display_aspect_num),
        "display_aspect_den": str(profile.display_aspect_den),
        "frame_rate_num": str(profile.fps_num),
        "frame_rate_den": str(profile.fps_den),
        "colorspace": str(profile.colorspace),
    })

    seq = state["sequences"][state["active_sequence_id"]]
    sequence_uuid = uuid.UUID(seq["uuid"])
    tractor_id = f"{{{sequence_uuid}}}"
    # MLT uses inclusive out points. The editor uses half-open frame ranges.
    seq_duration = max(1, int(seq["duration_frames"]))
    last_frame = frames_to_mlt_clock(seq_duration - 1, fps)

    # Each timeline producer must resolve to exactly one bin clip by control UUID.
    bin_items: dict[str, dict[str, Any]] = state.get("bin_items", {})
    bin_ids = {bid: str(i) for i, bid in enumerate(bin_items, start=2)}
    for bid, item in bin_items.items():
        if item.get("item_type") == "folder":
            continue
        p_id = f"producer_{bid}"
        dur_frames = max(1, int(item.get("duration_frames", int(fps * 5))))
        prod = ET.SubElement(mlt, "producer", {
            "id": p_id,
            "in": "00:00:00.000",
            "out": frames_to_mlt_clock(dur_frames - 1, fps),
        })
        ET.SubElement(prod, "property", {"name": "length"}).text = str(dur_frames)
        ET.SubElement(prod, "property", {"name": "kdenlive:id"}).text = bin_ids[bid]
        ET.SubElement(prod, "property", {"name": "kdenlive:control_uuid"}).text = f"{{{uuid.uuid5(sequence_uuid, bid)}}}"
        ET.SubElement(prod, "property", {"name": "kdenlive:folderid"}).text = "-1"
        ET.SubElement(prod, "property", {"name": "kdenlive:clipname"}).text = str(item.get("name", bid))

        if item.get("item_type") == "color":
            ET.SubElement(prod, "property", {"name": "mlt_service"}).text = "color"
            ET.SubElement(prod, "property", {"name": "resource"}).text = str(item.get("color", "#000000"))
        elif item.get("item_type") == "title":
            ET.SubElement(prod, "property", {"name": "mlt_service"}).text = "kdenlivetitle"
            ET.SubElement(prod, "property", {"name": "xmldata"}).text = str(item.get("xmldata", ""))
        else:
            ET.SubElement(prod, "property", {"name": "mlt_service"}).text = "avformat"
            ET.SubElement(prod, "property", {"name": "resource"}).text = str(item.get("path", ""))

        if item.get("tags"):
            ET.SubElement(prod, "property", {"name": "kdenlive:tags"}).text = ";".join(item["tags"])

        # Bin-level effects
        for eff in item.get("effects", []):
            _append_effect_filter(prod, eff)

    # main_bin playlist
    main_bin = ET.Element("playlist", {"id": "main_bin"})
    for key in ("uuid", "activetimeline", "opensequences"):
        ET.SubElement(main_bin, "property", {"name": f"kdenlive:docproperties.{key}"}).text = tractor_id
    ET.SubElement(main_bin, "property", {"name": "kdenlive:docproperties.documentid"}).text = str(sequence_uuid.int % 10**15)
    ET.SubElement(main_bin, "property", {"name": "kdenlive:docproperties.audioChannels"}).text = "2"
    ET.SubElement(main_bin, "property", {"name": "kdenlive:sequenceFolder"}).text = "-1"
    ET.SubElement(main_bin, "property", {"name": "xml_retain"}).text = "1"
    ET.SubElement(main_bin, "property", {"name": "kdenlive:docproperties.version"}).text = "1.1"
    ET.SubElement(main_bin, "property", {"name": "kdenlive:docproperties.kdenliveversion"}).text = "26.08.3"
    ET.SubElement(main_bin, "property", {"name": "kdenlive:docproperties.profile"}).text = profile.profile_id
    ET.SubElement(main_bin, "property", {"name": "kdenlive:docproperties.pixelcut_mcp"}).text = "1"
    if state.get("brief") is not None:
        ET.SubElement(main_bin, "property", {"name": "kdenlive:docproperties.pixelcut_brief"}).text = json.dumps(state["brief"])
    if state.get("floor") is not None:
        ET.SubElement(main_bin, "property", {"name": "kdenlive:docproperties.pixelcut_floor"}).text = json.dumps(state["floor"])
    if state.get("critic_card") is not None:
        ET.SubElement(main_bin, "property", {"name": "kdenlive:docproperties.pixelcut_critic"}).text = json.dumps(state["critic_card"])
    ET.SubElement(main_bin, "property", {"name": "kdenlive:docproperties.subtitles"}).text = json.dumps(state.get("subtitles", []))
    for bid, item in bin_items.items():
        if item.get("item_type") != "folder":
            ET.SubElement(main_bin, "entry", {"producer": f"producer_{bid}"})

    # Active sequence tracks + clips
    # Kdenlive orders tracks bottom up, with the A1/V1 pair at the boundary.
    tracks = [t for t in reversed(seq["tracks"]) if t["kind"] == "audio"]
    tracks.extend(t for t in seq["tracks"] if t["kind"] == "video")
    track_index = {track["id"]: index for index, track in enumerate(tracks)}
    clips = seq.get("clips", [])

    # Black background track
    black = ET.SubElement(mlt, "producer", {
        "id": "black_track",
        "in": "00:00:00.000",
        "out": last_frame,
    })
    ET.SubElement(black, "property", {"name": "resource"}).text = "black"
    ET.SubElement(black, "property", {"name": "mlt_service"}).text = "color"
    ET.SubElement(black, "property", {"name": "kdenlive:playlistid"}).text = "black_track"
    ET.SubElement(black, "property", {"name": "set.test_audio"}).text = "0"

    track_playlist_ids: list[tuple[dict[str, Any], str]] = []
    for trk in tracks:
        tid = trk["id"]
        pl_id = f"playlist_{tid}"
        pl = ET.SubElement(mlt, "playlist", {"id": pl_id})
        if trk["kind"] == "audio":
            ET.SubElement(pl, "property", {"name": "kdenlive:audio_track"}).text = "1"
        ET.SubElement(pl, "property", {"name": "kdenlive:track_name"}).text = trk.get("name", tid)

        trk_clips = sorted(
            [c for c in clips if c["track_id"] == tid],
            key=lambda c: int(c["start_frame"]),
        )
        cursor = 0
        for c in trk_clips:
            start_f = int(c["start_frame"])
            if start_f < cursor:
                raise ValueError(f"Overlapping clips on {tid} need a native mix track.")
            if start_f > cursor:
                ET.SubElement(pl, "blank", {"length": frames_to_mlt_clock(start_f - cursor, fps)})
            in_f = int(c["in_frame"])
            out_f = int(c["out_frame"])
            entry = ET.SubElement(pl, "entry", {
                "producer": f"producer_{c['bin_id']}",
                "in": frames_to_mlt_clock(in_f, fps),
                "out": frames_to_mlt_clock(out_f - 1, fps),
            })
            ET.SubElement(entry, "property", {"name": "kdenlive:id"}).text = bin_ids[c["bin_id"]]
            if abs(float(c.get("speed", 1.0)) - 1.0) > 1e-4:
                ET.SubElement(entry, "property", {"name": "warp_speed"}).text = str(c["speed"])
            for eff in c.get("effects", []):
                _append_effect_filter(entry, eff, (in_f, out_f))
            cursor = start_f + max(1, out_f - in_f)

        # Track-level effects & volume
        vol_db = float(trk.get("volume_db", 0.0))
        if trk["kind"] == "audio" and abs(vol_db) > 1e-4:
            flt = ET.SubElement(pl, "filter")
            ET.SubElement(flt, "property", {"name": "mlt_service"}).text = "volume"
            ET.SubElement(flt, "property", {"name": "level"}).text = f"{vol_db:.2f}"
        for eff in trk.get("effects", []):
            _append_effect_filter(pl, eff)

        # The native track model expects two playlists for each track (A/B mixes).
        alternate = ET.SubElement(mlt, "playlist", {"id": f"{pl_id}_mix"})
        track = ET.SubElement(mlt, "tractor", {"id": f"track_{tid}"})
        audio = trk["kind"] == "audio"
        if audio:
            for element in (alternate, track):
                ET.SubElement(element, "property", {"name": "kdenlive:audio_track"}).text = "1"
        ET.SubElement(track, "property", {"name": "kdenlive:track_name"}).text = trk.get("name", tid)
        ET.SubElement(track, "property", {"name": "kdenlive:timeline_active"}).text = "1"
        ET.SubElement(track, "property", {"name": "kdenlive:locked_track"}).text = str(int(bool(trk.get("locked"))))
        hide = "video" if audio else "audio"
        if trk.get("muted" if audio else "hidden"):
            hide = "both"
        for playlist in (pl, alternate):
            ET.SubElement(track, "track", {"producer": playlist.attrib["id"], "hide": hide})
        track_playlist_ids.append((trk, track.attrib["id"]))

    # Main sequence tractor
    tractor = ET.SubElement(mlt, "tractor", {
        "id": tractor_id,
        "in": "00:00:00.000",
        "out": last_frame,
    })
    ET.SubElement(tractor, "property", {"name": "kdenlive:uuid"}).text = tractor_id
    ET.SubElement(tractor, "property", {"name": "kdenlive:control_uuid"}).text = f"{{{uuid.uuid5(sequence_uuid, 'sequence')}}}"
    ET.SubElement(tractor, "property", {"name": "kdenlive:producer_type"}).text = "17"
    ET.SubElement(tractor, "property", {"name": "kdenlive:id"}).text = str(len(bin_ids) + 2)
    ET.SubElement(tractor, "property", {"name": "kdenlive:folderid"}).text = "-1"
    ET.SubElement(tractor, "property", {"name": "kdenlive:maxduration"}).text = str(seq_duration)
    ET.SubElement(tractor, "property", {"name": "kdenlive:duration"}).text = frames_to_mlt_clock(seq_duration, fps)
    groups: dict[str, list] = {}
    for clip in clips:
        if clip.get("group_id"):
            groups.setdefault(clip["group_id"], []).append(clip)
    group_data = []
    for members in groups.values():
        if len(members) < 2:
            continue
        pair = len(members) == 2 and any(c.get("audio_only") for c in members) and any(c.get("video_only") for c in members)
        group_data.append({
            "type": "AVSplit" if pair else "Normal",
            "children": [{"type": "Leaf", "leaf": "clip", "data": f"{track_index[c['track_id']]}:{c['start_frame']}"} for c in members],
        })
    guides = [{"pos": g["frame"], "type": g.get("category", 0), "comment": g["comment"]} for g in state.get("guides", [])]
    for key, value in {
        "documentuuid": tractor_id, "tracksCount": len(tracks), "tracks": len(tracks),
        "hasAudio": int(any(t["kind"] == "audio" for t in tracks)),
        "hasVideo": int(any(t["kind"] == "video" for t in tracks)),
        "activeTrack": track_index.get("V1", 0), "position": seq["playhead_frame"],
        "zonein": seq["zone_in"], "zoneout": seq["zone_out"],
        "guides": json.dumps(guides), "groups": json.dumps(group_data),
    }.items():
        ET.SubElement(tractor, "property", {"name": f"kdenlive:sequenceproperties.{key}"}).text = str(value)
    ET.SubElement(tractor, "property", {"name": "kdenlive:clipname"}).text = seq.get("name", "Sequence 1")
    ET.SubElement(tractor, "track", {"producer": "black_track"})

    for _, track_id in track_playlist_ids:
        ET.SubElement(tractor, "track", {"producer": track_id})

    for idx, (trk, _) in enumerate(track_playlist_ids, start=1):
        if trk["kind"] == "audio":
            tr = ET.SubElement(tractor, "transition", {"id": f"mix_audio_{idx}"})
            ET.SubElement(tr, "property", {"name": "a_track"}).text = "0"
            ET.SubElement(tr, "property", {"name": "b_track"}).text = str(idx)
            ET.SubElement(tr, "property", {"name": "mlt_service"}).text = "mix"
            ET.SubElement(tr, "property", {"name": "kdenlive_id"}).text = "mix"
            ET.SubElement(tr, "property", {"name": "internal_added"}).text = "237"
            ET.SubElement(tr, "property", {"name": "always_active"}).text = "1"
            ET.SubElement(tr, "property", {"name": "sum"}).text = "1"
            ET.SubElement(tr, "property", {"name": "accepts_blanks"}).text = "1"
        else:
            tr = ET.SubElement(tractor, "transition", {"id": f"blend_video_{idx}"})
            ET.SubElement(tr, "property", {"name": "a_track"}).text = "0"
            ET.SubElement(tr, "property", {"name": "b_track"}).text = str(idx)
            ET.SubElement(tr, "property", {"name": "mlt_service"}).text = "qtblend"
            ET.SubElement(tr, "property", {"name": "kdenlive_id"}).text = "qtblend"
            ET.SubElement(tr, "property", {"name": "internal_added"}).text = "237"
            ET.SubElement(tr, "property", {"name": "always_active"}).text = "1"
            ET.SubElement(tr, "property", {"name": "compositing"}).text = "0"

    # Cross-track compositions
    for comp in seq.get("compositions", []):
        tr = ET.SubElement(tractor, "transition", {
            "id": comp["id"],
            "in": frames_to_mlt_clock(int(comp["start_frame"]), fps),
            "out": frames_to_mlt_clock(int(comp["start_frame"]) + int(comp["duration_frames"]) - 1, fps),
        })
        ET.SubElement(tr, "property", {"name": "mlt_service"}).text = comp.get("transition_id", "luma")
        ET.SubElement(tr, "property", {"name": "a_track"}).text = str(comp.get("a_track_index", 0))
        ET.SubElement(tr, "property", {"name": "b_track"}).text = str(comp.get("b_track_index", 1))
        for k, v in comp.get("params", {}).items():
            ET.SubElement(tr, "property", {"name": str(k)}).text = str(v)

    # Master effects
    for eff in seq.get("master_effects", []):
        _append_effect_filter(tractor, eff)

    # Embed machine-readable PixelCut MCP sidecar state for lossless round-trip in standalone mode
    ET.SubElement(main_bin, "property", {"name": "pixelcut:mcp_state_json"}).text = json.dumps(state, allow_nan=False)
    ET.SubElement(main_bin, "entry", {"producer": tractor_id, "in": "0", "out": "0"})
    mlt.append(main_bin)
    project = ET.SubElement(mlt, "tractor", {"id": "project", "in": "0", "out": last_frame})
    ET.SubElement(project, "property", {"name": "kdenlive:projectTractor"}).text = "1"
    ET.SubElement(project, "track", {"producer": tractor_id, "in": "0", "out": last_frame})

    rough = ET.tostring(mlt, encoding="utf-8")
    return minidom.parseString(rough).toprettyxml(indent="  ")


def _append_effect_filter(parent: ET.Element, eff: dict[str, Any], bounds: tuple[int, int] | None = None) -> None:
    flt = ET.SubElement(parent, "filter", {"id": eff.get("id", "filter")})
    service = str(eff.get("mlt_service") or eff.get("effect_id"))
    ET.SubElement(flt, "property", {"name": "mlt_service"}).text = service
    effect_id = eff.get("effect_id") or service
    ET.SubElement(flt, "property", {"name": "kdenlive_id"}).text = effect_id
    if not eff.get("enabled", True):
        ET.SubElement(flt, "property", {"name": "disable"}).text = "1"
    if bounds and effect_id in {"fade_from_black", "fade_to_black", "fadein", "fadeout"}:
        start, end = bounds
        duration = min(end - start, max(1, int(eff["params"]["duration_frames"])))
        entering = effect_id in {"fade_from_black", "fadein"}
        first = start if entering else end - duration
        flt.attrib.update({"in": str(first), "out": str(first + duration - 1)})
        a, b = (0, 1) if entering else (1, 0)
        if service == "volume":
            ET.SubElement(flt, "property", {"name": "gain"}).text = str(a)
            ET.SubElement(flt, "property", {"name": "end"}).text = str(b)
        else:
            ET.SubElement(flt, "property", {"name": "level"}).text = f"0={a};-1={b}"
            ET.SubElement(flt, "property", {"name": "alpha"}).text = "1"
        return
    for k, v in eff.get("params", {}).items():
        ET.SubElement(flt, "property", {"name": str(k)}).text = str(v)
    for k, kf_str in eff.get("keyframes", {}).items():
        ET.SubElement(flt, "property", {"name": str(k)}).text = str(kf_str)


def deserialize_kdenlive_project(xml_path: Path) -> dict[str, Any]:
    """Load either a PixelCut-saved .kdenlive file or an arbitrary stock Kdenlive .kdenlive XML."""
    tree = ET.parse(xml_path)
    root = tree.getroot()

    # Check for lossless embedded MCP state first
    for prop in root.findall(".//playlist[@id='main_bin']/property"):
        if prop.attrib.get("name") == "pixelcut:mcp_state_json" and prop.text:
            state = json.loads(prop.text)
            state["project_path"] = str(xml_path.resolve())
            return state

    # Otherwise parse standard Kdenlive XML into structured state
    prof_el = root.find("profile")
    profile_id = "atsc_1080p_30"
    for prop in root.findall(".//playlist[@id='main_bin']/property"):
        if prop.attrib.get("name") == "kdenlive:docproperties.profile" and prop.text:
            profile_id = prop.text.strip()

    bin_items: dict[str, dict[str, Any]] = {}
    for prod in root.findall("producer") + root.findall("chain"):
        pid = prod.attrib.get("id", "")
        if pid == "black_track":
            continue
        props = {p.attrib.get("name", ""): (p.text or "") for p in prod.findall("property")}
        res = props.get("resource", "")
        if not res or res == "black":
            continue
        bid = props.get("kdenlive:id") or pid
        service = props.get("mlt_service", "avformat")
        item_type = "color" if service == "color" else ("title" if service == "kdenlivetitle" else "media")
        bin_items[bid] = {
            "id": bid,
            "name": props.get("kdenlive:clipname") or Path(res).name,
            "item_type": item_type,
            "path": res if item_type == "media" else "",
            "color": res if item_type == "color" else "",
            "xmldata": props.get("xmldata", ""),
            "duration_frames": int(props.get("length", "150")) if str(props.get("length", "")).isdigit() else 150,
            "tags": [t for t in props.get("kdenlive:tags", "").split(";") if t],
            "markers": [],
            "effects": [],
        }

    seq_id = "seq_1"
    return {
        "project_path": str(xml_path.resolve()),
        "profile_id": profile_id,
        "profile_override": {
            "width": int(prof_el.attrib.get("width", "1920")),
            "height": int(prof_el.attrib.get("height", "1080")),
            "fps_num": int(prof_el.attrib.get("frame_rate_num", "30")),
            "fps_den": int(prof_el.attrib.get("frame_rate_den", "1")),
        } if prof_el is not None else None,
        "bin_items": bin_items,
        "sequences": {
            seq_id: {
                "id": seq_id,
                "uuid": str(uuid.uuid4()),
                "name": "Sequence 1",
                "tracks": [
                    {"id": "V1", "name": "V1", "kind": "video", "locked": False, "hidden": False, "muted": False, "volume_db": 0.0, "pan": 0.0, "effects": []},
                    {"id": "A1", "name": "A1", "kind": "audio", "locked": False, "hidden": False, "muted": False, "volume_db": 0.0, "pan": 0.0, "effects": []},
                ],
                "clips": [],
                "mixes": [],
                "compositions": [],
                "master_effects": [],
                "duration_frames": 0,
                "zone_in": 0,
                "zone_out": 0,
                "playhead_frame": 0,
            }
        },
        "active_sequence_id": seq_id,
        "guides": [],
        "subtitles": [],
        "subtitle_style": {"font": "Sans", "font_size": 42, "color": "#FFFFFF", "outline": 2, "position": "bottom"},
    }


def export_srt(subtitles: list[dict[str, Any]]) -> str:
    """Serialize subtitle entries to standard SubRip (.srt) format."""
    def _srt_ts(sec: float) -> str:
        sec = max(0.0, sec)
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s = int(sec % 60)
        ms = int(round((sec - math.floor(sec)) * 1000))
        return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

    import math

    blocks = []
    for idx, sub in enumerate(sorted(subtitles, key=lambda x: x["start_sec"]), start=1):
        blocks.append(f"{idx}\n{_srt_ts(sub['start_sec'])} --> {_srt_ts(sub['end_sec'])}\n{sub['text']}\n")
    return "\n".join(blocks)


def parse_srt(srt_text: str) -> list[dict[str, Any]]:
    """Parse SubRip (.srt) text into structured subtitle items."""
    def _to_sec(ts: str) -> float:
        h, m, rest = ts.strip().split(":")
        s, ms = rest.replace(".", ",").split(",")
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0

    entries: list[dict[str, Any]] = []
    pattern = re.compile(
        r"(\d+)\s*\n(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*-->\s*(\d{2}:\d{2}:\d{2}[,.]\d{3})\s*\n(.*?)(?=\n\s*\n|\Z)",
        re.DOTALL,
    )
    for idx, m in enumerate(pattern.finditer(srt_text), start=1):
        entries.append(
            {
                "id": f"sub_{idx}",
                "start_sec": round(_to_sec(m.group(2)), 3),
                "end_sec": round(_to_sec(m.group(3)), 3),
                "text": m.group(4).strip(),
            }
        )
    return entries


def export_otio_json(state: dict[str, Any], profile: VideoProfile) -> dict[str, Any]:
    """Export active sequence as an OpenTimelineIO (.otio) JSON timeline."""
    fps = profile.fps
    seq = state["sequences"][state["active_sequence_id"]]
    bin_items = state["bin_items"]

    otio_tracks = []
    for trk in seq["tracks"]:
        children = []
        trk_clips = sorted([c for c in seq["clips"] if c["track_id"] == trk["id"]], key=lambda c: c["start_frame"])
        cursor = 0
        for c in trk_clips:
            if c["start_frame"] > cursor:
                children.append({
                    "OTIO_SCHEMA": "Gap.1",
                    "source_range": {
                        "OTIO_SCHEMA": "TimeRange.1",
                        "start_time": {"OTIO_SCHEMA": "RationalTime.1", "value": 0.0, "rate": fps},
                        "duration": {"OTIO_SCHEMA": "RationalTime.1", "value": float(c["start_frame"] - cursor), "rate": fps},
                    },
                })
            bitem = bin_items.get(c["bin_id"], {})
            dur = max(1, c["out_frame"] - c["in_frame"])
            children.append({
                "OTIO_SCHEMA": "Clip.2",
                "name": bitem.get("name", c["bin_id"]),
                "media_reference": {
                    "OTIO_SCHEMA": "ExternalReference.1",
                    "target_url": f"file://{bitem.get('path', '')}" if bitem.get("path") else "",
                },
                "source_range": {
                    "OTIO_SCHEMA": "TimeRange.1",
                    "start_time": {"OTIO_SCHEMA": "RationalTime.1", "value": float(c["in_frame"]), "rate": fps},
                    "duration": {"OTIO_SCHEMA": "RationalTime.1", "value": float(dur), "rate": fps},
                },
                "metadata": {"pixelcut": {"clip_id": c["id"], "effects": c.get("effects", [])}},
            })
            cursor = c["start_frame"] + dur

        otio_tracks.append({
            "OTIO_SCHEMA": "Track.1",
            "name": trk["name"],
            "kind": "Video" if trk["kind"] == "video" else "Audio",
            "children": children,
        })

    return {
        "OTIO_SCHEMA": "Timeline.1",
        "name": seq.get("name", "Sequence 1"),
        "global_start_time": {"OTIO_SCHEMA": "RationalTime.1", "value": 0.0, "rate": fps},
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "name": "tracks",
            "children": otio_tracks,
        },
    }
