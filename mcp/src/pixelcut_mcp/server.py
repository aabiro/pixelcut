"""FastMCP server exposing full PixelCut / Kdenlive video editing parity over MCP.

Supports:
- 11 editing domains (session/transactions, project/sequences, bin, tracks/multicam,
  timeline editing, effects/color/keyframes, transitions/mixes/fades, audio mixing,
  titles/subtitles, markers/guides/jobs, perception/preview/render)
- 9 live read-only MCP Resources (editor://*)
- 4 built-in editing Prompts (best-highlight-cut, multicam-scene-stitch, film-noir-grade, dialogue-rough-cut)
- Native MCP ImageContent responses for contact sheets & WYSIWYG timeline frame previews
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any, Optional

from mcp.server.mcpserver import MCPServer
from mcp.types import ImageContent, TextContent

from . import BRAND_DISPLAY_NAME, BRAND_SLUG
from .backend import EditorBackend, MltStandaloneBackend, NativeBridgeBackend, discover_running_instances
from .catalog import KdenliveCatalog
from .config import RuntimeConfig
from .critic import accept_line, refuse_card, write_card
from .director import assemble as director_assemble_cut
from .director import drop_span as director_drop_span
from .director import hold_span as director_hold_span
from .director import screen as director_screen_cut
from .perception import VideoPerceptionEngine
from .recipes import STYLE_RECIPES


class EditorSessionManager:
    """Manages active backend (NativeBridgeBackend live GUI / headless daemon, or MltStandaloneBackend)."""

    def __init__(self, config: RuntimeConfig):
        self.config = config
        self.catalog = KdenliveCatalog(config.data_dir)
        self.perception = VideoPerceptionEngine(config.ffmpeg_bin, config.ffprobe_bin)
        self.standalone = MltStandaloneBackend(config, self.catalog, self.perception)
        self.native: Optional[NativeBridgeBackend] = None
        self.active: EditorBackend = self.standalone

        if config.backend_preference in ("auto", "native"):
            self.try_attach_native(spawn_headless=(config.backend_preference == "native"))

    def try_attach_native(self, pid: Optional[int] = None, spawn_headless: bool = False) -> dict[str, Any]:
        inst = NativeBridgeBackend.connect_existing(self.config.instances_dir, pid=pid)
        if inst is not None:
            if self.native is not None:
                self.native.close()
            self.native = inst
            self.active = inst
            return {"connected": True, "mode": inst.mode, "pid": inst.pid, "socket": inst.socket_path}
        if spawn_headless and self.config.pixelcut_bin:
            inst = NativeBridgeBackend.spawn_headless_daemon(self.config)
            if self.native is not None:
                self.native.close()
            self.native = inst
            self.active = inst
            return {"connected": True, "mode": inst.mode, "pid": inst.pid, "socket": inst.socket_path}
        self.active = self.standalone
        return {
            "connected": True,
            "mode": self.standalone.mode,
            "note": "No live PixelCut C++ bridge detected; using standalone MLT/FFmpeg backend.",
        }

    def use_standalone(self) -> dict[str, Any]:
        if self.native is not None:
            self.native.close()
            self.native = None
        self.active = self.standalone
        return {"connected": True, "mode": self.standalone.mode}

    def rpc(self, method: str, params: Optional[dict[str, Any]] = None) -> dict[str, Any]:
        try:
            return self.active.call(method, params or {})
        except (ConnectionError, BrokenPipeError) as exc:
            # Automatic resilience if GUI was closed mid-session
            print(f"[{BRAND_SLUG}-mcp] Native bridge disconnected ({exc}); falling back to standalone backend.", file=sys.stderr)
            self.use_standalone()
            return self.active.call(method, params or {})


def _json_str(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)


def create_mcp_server(config: Optional[RuntimeConfig] = None) -> tuple[MCPServer, EditorSessionManager]:
    cfg = config or RuntimeConfig.discover()
    session = EditorSessionManager(cfg)

    mcp = MCPServer(
        name=f"{BRAND_SLUG}-mcp",
        title=f"{BRAND_DISPLAY_NAME} Video Editor MCP",
        instructions=(
            f"You are controlling {BRAND_DISPLAY_NAME}, a personalized Kdenlive v26.08.3 nonlinear video editor "
            "via the Model Context Protocol (MCP). You have full editorial parity across timelines, multicam sync, "
            "effects, color grading, keyframes, transitions, fades, audio mixing, titles, subtitles, and rendering.\n\n"
            "WORKFLOW BEST PRACTICES:\n"
            "1. For creative cutting ('best 20s cut', 'stitch best parts of cam 1 & 3'): FIRST call `media_analyze_footage` "
            "and `media_extract_contact_sheet` so you can visually inspect candidate shots with exact timestamps before cutting.\n"
            "2. Use `timeline_execute_plan` to group multi-step edits into ONE atomic undo transaction (1 Cmd+Z reverts everything).\n"
            "3. For styling/grading ('black and white film noir'): inspect a before frame with `timeline_preview_frame`, "
            "apply either `effect_apply_style_recipe` or individual effects discovered via `catalog_search_effects` + "
            "`catalog_get_effect_schema`, then inspect an after frame with `timeline_preview_frame` to visually verify the look.\n"
            "4. Never overwrite original source media files; save projects as `.kdenlive` and render to distinct output files."
        ),
    )

    # ══════════════════════════════════════════════════════════════════════
    # MCP RESOURCES (9 Live Read-Only Context Snapshots)
    # ══════════════════════════════════════════════════════════════════════

    @mcp.resource("editor://instances")
    def res_instances() -> str:
        return _json_str({
            "active_mode": session.active.mode,
            "native_instances": discover_running_instances(cfg.instances_dir),
            "standalone_available": True,
        })

    @mcp.resource("editor://project/state")
    def res_project_state() -> str:
        return _json_str(session.rpc("project.state"))

    @mcp.resource("editor://bin/tree")
    def res_bin_tree() -> str:
        return _json_str(session.rpc("bin.list"))

    @mcp.resource("editor://timeline/active")
    def res_timeline_active() -> str:
        return _json_str(session.rpc("timeline.active"))

    @mcp.resource("editor://catalog/effects")
    def res_catalog_effects() -> str:
        return _json_str({
            "count": len(session.catalog.effects),
            "style_recipes": {k: {"title": r.title, "description": r.description} for k, r in STYLE_RECIPES.items()},
            "effects": [a.to_summary() for a in sorted(session.catalog.effects.values(), key=lambda x: x.name.lower())],
        })

    @mcp.resource("editor://catalog/transitions")
    def res_catalog_transitions() -> str:
        return _json_str({
            "count": len(session.catalog.transitions),
            "transitions": [a.to_schema() for a in sorted(session.catalog.transitions.values(), key=lambda x: x.name.lower())],
        })

    @mcp.resource("editor://catalog/render-presets")
    def res_catalog_render_presets() -> str:
        return _json_str({
            "count": len(session.catalog.render_presets),
            "presets": [p.to_dict() for p in session.catalog.render_presets.values()],
        })

    @mcp.resource("editor://catalog/profiles")
    def res_catalog_profiles() -> str:
        return _json_str({
            "count": len(session.catalog.profiles),
            "profiles": [p.to_dict() for p in sorted(session.catalog.profiles.values(), key=lambda x: x.profile_id)],
        })

    @mcp.resource("editor://catalog/luts")
    def res_catalog_luts() -> str:
        return _json_str({"count": len(session.catalog.luts), "luts": session.catalog.luts})

    # ══════════════════════════════════════════════════════════════════════
    # MCP PROMPTS (4 Reusable Workflow Templates)
    # ══════════════════════════════════════════════════════════════════════

    @mcp.prompt("best-highlight-cut")
    def prompt_best_highlight_cut(media_path: str, target_seconds: int = 20, style_notes: str = "") -> str:
        return (
            f"Create the strongest {target_seconds}-second highlight cut from '{media_path}' with a clear "
            "beginning (hook/establishing shot), middle (peak action/story beats), and end (clean resolution).\n"
            f"{('Style notes: ' + style_notes) if style_notes else ''}\n"
            "Required steps:\n"
            "1. Import the file via `bin_import_media` and analyze it with `media_analyze_footage`.\n"
            "2. Call `media_extract_contact_sheet` using the candidate shot midpoints so you visually inspect each shot.\n"
            f"3. Select a 3-act sequence summing closely to {target_seconds}s (Beginning ~25%, Middle ~50%, End ~25%).\n"
            "4. Assemble atomically using `timeline_execute_plan` with clean transitions/fades and set the timeline zone.\n"
            "5. Verify start, mid-cut, and end frames via `timeline_preview_frame` before reporting or rendering."
        )

    @mcp.prompt("multicam-scene-stitch")
    def prompt_multicam_scene_stitch(
        intro_path: str,
        angle1_path: str,
        angle3_path: str,
        fade_duration_sec: float = 1.0,
    ) -> str:
        return (
            f"Build a sequence starting with an opening scene from '{intro_path}' that fades smoothly to black "
            f"({fade_duration_sec}s video + audio fade), then stitches the strongest moments of camera angle 1 "
            f"('{angle1_path}') and camera angle 3 ('{angle3_path}') with continuous audio.\n"
            "Required steps:\n"
            "1. Import all clips via `bin_import_media` and tag them (`intro`, `cam1`, `cam3`).\n"
            "2. Sync `cam1` and `cam3` via `multicam_sync_angles`.\n"
            "3. Analyze both angles with `media_analyze_footage` and visually inspect via `media_extract_contact_sheet`.\n"
            "4. Execute one atomic `timeline_execute_plan` placing the intro clip, applying `fade_apply(fade_to_black)` "
            "and a brief black breath, then stitching the best `cam1`/`cam3` cuts with `multicam_cut_sequence`.\n"
            "5. Visually confirm the mid-fade frame and angle cuts with `timeline_preview_frame`."
        )

    @mcp.prompt("film-noir-grade")
    def prompt_film_noir_grade(target_type: str = "master", target_id: str = "", heavy: bool = False) -> str:
        recipe = "film_noir_heavy" if heavy else "film_noir"
        return (
            f"Transform the {'active timeline' if target_type == 'master' else f'{target_type} {target_id}'} "
            "into an authentic black-and-white 1940s Film Noir look.\n"
            "Required steps:\n"
            "1. Capture 2-3 baseline frames using `timeline_preview_frame`.\n"
            f"2. Apply `effect_apply_style_recipe(style='{recipe}', target_type='{target_type}'"
            + (f", target_id='{target_id}'" if target_id else "")
            + ")` (or build a bespoke monochrome channel-mix + chiaroscuro contrast + vignette + 35mm grain stack).\n"
            "3. Capture after frames at the exact same timestamps via `timeline_preview_frame` to check shadow detail, "
            "highlight roll-off, vignette strength, and grain subtlety; fine-tune via `effect_update` if needed."
        )

    @mcp.prompt("dialogue-rough-cut")
    def prompt_dialogue_rough_cut(media_path: str, goal: str = "tight, engaging edit removing dead air and retakes") -> str:
        return (
            f"Create a dialogue-driven rough cut from '{media_path}' ({goal}).\n"
            "1. Import media with `bin_import_media` and transcribe via `subtitle_transcribe`.\n"
            "2. Review the timestamped transcript and `media_analyze_footage` audio RMS profile. "
            "Drop stumbles. Hold a silence when the brief marks that pause as the beat.\n"
            "3. Assemble the cleanest narrative cuts atomically using `timeline_execute_plan`.\n"
            "4. Optionally add clean captions and verify frames via `timeline_preview_frame`."
        )

    # ══════════════════════════════════════════════════════════════════════
    # DOMAIN 1: SESSION & ATOMIC TRANSACTIONS (6 tools)
    # ══════════════════════════════════════════════════════════════════════

    @mcp.tool()
    def editor_status() -> dict[str, Any]:
        """Get current PixelCut/Kdenlive session status, active backend mode, project profile, timeline duration, and indexed catalog counts."""
        return session.active.status()

    @mcp.tool()
    def editor_connect(mode: str = "auto", pid: Optional[int] = None, spawn_headless: bool = False) -> dict[str, Any]:
        """Connect to a live PixelCut GUI window, auto-spawn a headless `--mcp-daemon`, or switch to the standalone MLT backend."""
        m = mode.lower().strip()
        if m == "standalone":
            return session.use_standalone()
        return session.try_attach_native(pid=pid, spawn_headless=spawn_headless or m == "headless")

    @mcp.tool()
    def editor_undo(steps: int = 1) -> dict[str, Any]:
        """Undo the last N atomic edit operations (equivalent to Cmd+Z / Ctrl+Z)."""
        return session.rpc("editor.undo", {"steps": steps})

    @mcp.tool()
    def editor_redo(steps: int = 1) -> dict[str, Any]:
        """Redo the last N undone edit operations."""
        return session.rpc("editor.redo", {"steps": steps})

    @mcp.tool()
    def editor_history() -> dict[str, Any]:
        """Inspect the editor's undo/redo history stack."""
        return session.rpc("editor.history")

    @mcp.tool()
    def timeline_execute_plan(label: str, ops: list[dict[str, Any]]) -> dict[str, Any]:
        """Execute a multi-step list of editor RPC operations as ONE atomic undo transaction (rolls back completely if any step fails).

        Each item in `ops` has: {"method": "<rpc.name>", "params": {...}, "as": "<optional_alias>"}.
        Later steps may reference earlier outputs using `"$ref:alias.field"` (e.g., `"$ref:intro.clip_id"`).
        """
        return session.rpc("transaction.execute", {"label": label, "ops": ops})

    # ══════════════════════════════════════════════════════════════════════
    # DOMAIN 2: PROJECT & SEQUENCES (9 tools)
    # ══════════════════════════════════════════════════════════════════════

    @mcp.tool()
    def project_new(name: str = "Untitled PixelCut Project", profile_id: str = "atsc_1080p_30") -> dict[str, Any]:
        """Create a fresh empty project with the given video profile (e.g., 'atsc_1080p_30', 'uhd_2160p_24', 'vertical_1080p_30')."""
        return session.rpc("project.new", {"name": name, "profile_id": profile_id})

    @mcp.tool()
    def project_open(path: str) -> dict[str, Any]:
        """Open an existing `.kdenlive` project file."""
        return session.rpc("project.open", {"path": path})

    @mcp.tool()
    def project_save(path: Optional[str] = None, backup: bool = True) -> dict[str, Any]:
        """Save the current project as a valid Kdenlive `.kdenlive` XML file (creating a timestamped backup if overwriting)."""
        return session.rpc("project.save", {"path": path, "backup": backup})

    @mcp.tool()
    def project_set_profile(profile_id: str) -> dict[str, Any]:
        """Switch the project resolution/aspect-ratio/framerate profile (e.g. '16:9', '9:16', 'atsc_1080p_24', 'uhd_2160p_30')."""
        return session.rpc("project.set_profile", {"profile_id": profile_id})

    @mcp.tool()
    def sequence_create(name: str, video_tracks: int = 2, audio_tracks: int = 2, activate: bool = True) -> dict[str, Any]:
        """Create a new timeline sequence (for multi-cut drafts, alternate aspect ratios, or nested sequences)."""
        return session.rpc("sequence.create", {"name": name, "video_tracks": video_tracks, "audio_tracks": audio_tracks, "activate": activate})

    @mcp.tool()
    def sequence_list() -> dict[str, Any]:
        """List all sequences in the open project."""
        return session.rpc("sequence.list")

    @mcp.tool()
    def sequence_switch(sequence_id: str) -> dict[str, Any]:
        """Switch the active editing timeline to another sequence."""
        return session.rpc("sequence.switch", {"sequence_id": sequence_id})

    @mcp.tool()
    def project_otio_export(path: str) -> dict[str, Any]:
        """Export the active sequence to OpenTimelineIO (`.otio`) for interchange with Resolve, Premiere, or Final Cut."""
        return session.rpc("project.otio_export", {"path": path})

    @mcp.tool()
    def project_otio_import(path: str) -> dict[str, Any]:
        """Import tracks and clips from an OpenTimelineIO (`.otio`) timeline file."""
        return session.rpc("project.otio_import", {"path": path})

    # ══════════════════════════════════════════════════════════════════════
    # DOMAIN 3: BIN & MEDIA ASSETS (8 tools)
    # ══════════════════════════════════════════════════════════════════════

    @mcp.tool()
    def bin_import_media(paths: list[str], folder_id: str = "root", tags: Optional[list[str]] = None) -> dict[str, Any]:
        """Import one or more local video, audio, or image files into the Project Bin."""
        return session.rpc("bin.import_media", {"paths": paths, "folder_id": folder_id, "tags": tags or []})

    @mcp.tool()
    def bin_list(tag: Optional[str] = None, folder_id: Optional[str] = None) -> dict[str, Any]:
        """List all folders, media clips, color clips, titles, and subclips currently in the Project Bin."""
        return session.rpc("bin.list", {"tag": tag, "folder_id": folder_id})

    @mcp.tool()
    def bin_create_folder(name: str, parent_id: str = "root") -> dict[str, Any]:
        """Create a folder in the Project Bin to organize footage (e.g. 'Camera A', 'B-Roll', 'Music')."""
        return session.rpc("bin.create_folder", {"name": name, "parent_id": parent_id})

    @mcp.tool()
    def bin_create_subclip(
        bin_id: str,
        in_sec: Optional[float] = None,
        out_sec: Optional[float] = None,
        in_frame: Optional[int] = None,
        out_frame: Optional[int] = None,
        name: Optional[str] = None,
    ) -> dict[str, Any]:
        """Create a reusable trimmed subclip from an existing bin clip."""
        return session.rpc("bin.create_subclip", {
            "bin_id": bin_id, "in_sec": in_sec, "out_sec": out_sec,
            "in_frame": in_frame, "out_frame": out_frame, "name": name,
        })

    @mcp.tool()
    def bin_create_color_clip(color: str = "#000000", duration_sec: float = 3.0, name: Optional[str] = None) -> dict[str, Any]:
        """Create a solid color clip (e.g., '#000000' for black breaths/cards or '#FFFFFF' for flashes)."""
        return session.rpc("bin.create_color_clip", {"color": color, "duration_sec": duration_sec, "name": name})

    @mcp.tool()
    def bin_generate_proxy(bin_id: str, width: int = 960) -> dict[str, Any]:
        """Generate a lightweight edit proxy for a heavy 4K/high-bitrate bin clip."""
        return session.rpc("bin.generate_proxy", {"bin_id": bin_id, "width": width})

    @mcp.tool()
    def bin_set_tags(bin_id: str, tags: list[str]) -> dict[str, Any]:
        """Attach semantic tags to a bin clip (e.g. ['cam1', 'hero'], ['intro'], ['broll'])."""
        return session.rpc("bin.set_tags", {"bin_id": bin_id, "tags": tags})

    @mcp.tool()
    def bin_delete(bin_id: str) -> dict[str, Any]:
        """Remove a clip reference from the Project Bin (NEVER deletes original source files on disk)."""
        return session.rpc("bin.delete", {"bin_id": bin_id})

    # ══════════════════════════════════════════════════════════════════════
    # DOMAIN 4: TRACKS & MULTICAM (5 tools)
    # ══════════════════════════════════════════════════════════════════════

    @mcp.tool()
    def track_add(kind: str = "video", name: Optional[str] = None) -> dict[str, Any]:
        """Add a new video or audio track to the active timeline."""
        return session.rpc("track.add", {"kind": kind, "name": name})

    @mcp.tool()
    def track_remove(track_id: str) -> dict[str, Any]:
        """Remove a track from the active timeline."""
        return session.rpc("track.remove", {"track_id": track_id})

    @mcp.tool()
    def track_configure(
        track_id: str,
        name: Optional[str] = None,
        locked: Optional[bool] = None,
        hidden: Optional[bool] = None,
        muted: Optional[bool] = None,
        volume_db: Optional[float] = None,
        pan: Optional[float] = None,
    ) -> dict[str, Any]:
        """Update track properties: name, locked, hidden, muted, volume_db, or stereo pan."""
        return session.rpc("track.configure", {
            "track_id": track_id, "name": name, "locked": locked,
            "hidden": hidden, "muted": muted, "volume_db": volume_db, "pan": pan,
        })

    @mcp.tool()
    def multicam_sync_angles(
        bin_ids: list[str],
        reference_index: int = 0,
        place_on_timeline: bool = False,
    ) -> dict[str, Any]:
        """Synchronize multiple camera angles to sub-frame precision via FFT audio cross-correlation and optionally place them aligned on tracks."""
        return session.rpc("multicam.sync_angles", {
            "bin_ids": bin_ids, "reference_index": reference_index, "place_on_timeline": place_on_timeline,
        })

    @mcp.tool()
    def multicam_cut_sequence(
        cuts: list[dict[str, Any]],
        video_track_id: str = "V1",
        audio_track_id: str = "A1",
        master_audio_bin_id: Optional[str] = None,
        master_audio_in_sec: float = 0.0,
        start_sec: float = 0.0,
        audio_crossfade_frames: int = 4,
    ) -> dict[str, Any]:
        """Stitch a sequence of camera-angle cuts (`[{"bin_id": "...", "in_sec": 1.0, "out_sec": 4.5}, ...]`) onto the timeline with continuous master audio."""
        return session.rpc("multicam.cut_sequence", {
            "cuts": cuts,
            "video_track_id": video_track_id,
            "audio_track_id": audio_track_id,
            "master_audio_bin_id": master_audio_bin_id,
            "master_audio_in_sec": master_audio_in_sec,
            "start_sec": start_sec,
            "audio_crossfade_frames": audio_crossfade_frames,
        })

    # ══════════════════════════════════════════════════════════════════════
    # DOMAIN 5: TIMELINE EDITING (12 tools)
    # ══════════════════════════════════════════════════════════════════════

    @mcp.tool()
    def clip_insert(
        bin_id: str,
        track_id: str = "V1",
        position_sec: Optional[float] = None,
        in_sec: Optional[float] = None,
        out_sec: Optional[float] = None,
        include_audio: bool = True,
        audio_track_id: str = "A1",
        speed: float = 1.0,
    ) -> dict[str, Any]:
        """Insert a bin clip (or trimmed slice) onto a timeline track (appends at end of track if `position_sec` is omitted)."""
        params: dict[str, Any] = {
            "bin_id": bin_id, "track_id": track_id, "include_audio": include_audio,
            "audio_track_id": audio_track_id, "speed": speed,
        }
        if position_sec is not None:
            params["position_sec"] = position_sec
        if in_sec is not None:
            params["in_sec"] = in_sec
        if out_sec is not None:
            params["out_sec"] = out_sec
        return session.rpc("clip.insert", params)

    @mcp.tool()
    def clip_move(clip_id: str, position_sec: float, track_id: Optional[str] = None, move_group: bool = True) -> dict[str, Any]:
        """Move a clip (and optionally its linked A/V group) to a new timestamp and/or track."""
        return session.rpc("clip.move", {"clip_id": clip_id, "position_sec": position_sec, "track_id": track_id, "move_group": move_group})

    @mcp.tool()
    def clip_trim(
        clip_id: str,
        in_sec: Optional[float] = None,
        out_sec: Optional[float] = None,
        shift_start: bool = True,
    ) -> dict[str, Any]:
        """Trim a timeline clip's source in/out points."""
        params: dict[str, Any] = {"clip_id": clip_id, "shift_start": shift_start}
        if in_sec is not None:
            params["in_sec"] = in_sec
        if out_sec is not None:
            params["out_sec"] = out_sec
        return session.rpc("clip.trim", params)

    @mcp.tool()
    def clip_split(clip_id: str, position_sec: float) -> dict[str, Any]:
        """Razor-cut a timeline clip into left and right clips at the given timeline position."""
        return session.rpc("clip.split", {"clip_id": clip_id, "position_sec": position_sec})

    @mcp.tool()
    def clip_delete(clip_id: str, ripple: bool = False, delete_group: bool = True) -> dict[str, Any]:
        """Delete a clip from the timeline (with optional ripple close-gap)."""
        return session.rpc("clip.delete", {"clip_id": clip_id, "ripple": ripple, "delete_group": delete_group})

    @mcp.tool()
    def clip_set_speed(clip_id: str, speed: float, pitch_compensate: bool = True) -> dict[str, Any]:
        """Change playback speed of a timeline clip (e.g. 0.5 for slow-mo, 2.0 for timelapse, negative for reverse)."""
        return session.rpc("clip.set_speed", {"clip_id": clip_id, "speed": speed, "pitch_compensate": pitch_compensate})

    @mcp.tool()
    def clip_freeze_frame(clip_id: str, position_sec: float, duration_sec: float = 2.0) -> dict[str, Any]:
        """Freeze a video frame at `position_sec` and hold for `duration_sec`."""
        return session.rpc("clip.freeze_frame", {"clip_id": clip_id, "position_sec": position_sec, "duration_sec": duration_sec})

    @mcp.tool()
    def clip_group(clip_ids: list[str], ungroup: bool = False) -> dict[str, Any]:
        """Group or ungroup multiple timeline clips so they move/edit together."""
        return session.rpc("clip.group", {"clip_ids": clip_ids, "ungroup": ungroup})

    @mcp.tool()
    def clip_split_av(clip_id: str) -> dict[str, Any]:
        """Unlink a clip's video and audio streams to perform J-cuts and L-cuts."""
        return session.rpc("clip.split_av", {"clip_id": clip_id})

    @mcp.tool()
    def timeline_gap_edit(action: str, position_sec: float, duration_sec: float, track_id: Optional[str] = None) -> dict[str, Any]:
        """Insert or remove empty space (`action='insert'` or `'remove'`) across one track or all tracks starting at `position_sec`."""
        return session.rpc("timeline.gap_edit", {
            "action": action, "position_sec": position_sec, "duration_sec": duration_sec, "track_id": track_id,
        })

    @mcp.tool()
    def timeline_set_zone(in_sec: float, out_sec: float) -> dict[str, Any]:
        """Set the timeline In/Out zone (used for zone previews and selective rendering)."""
        return session.rpc("timeline.set_zone", {"in_sec": in_sec, "out_sec": out_sec})

    @mcp.tool()
    def timeline_seek(position_sec: float) -> dict[str, Any]:
        """Move the timeline playhead to `position_sec`."""
        return session.rpc("timeline.seek", {"position_sec": position_sec})

    # ══════════════════════════════════════════════════════════════════════
    # DOMAIN 6: EFFECTS, COLOR & KEYFRAMES (9 tools)
    # ══════════════════════════════════════════════════════════════════════

    @mcp.tool()
    def catalog_search_effects(
        query: str = "",
        asset_type: Optional[str] = None,
        category: Optional[str] = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Search all installed Kdenlive/MLT/Frei0r/avfilter/LADSPA effects dynamically by keyword."""
        return {
            "query": query,
            "matches": session.catalog.search_effects(query=query, asset_type=asset_type, category=category, limit=limit),
            "available_style_recipes": sorted(STYLE_RECIPES.keys()),
        }

    @mcp.tool()
    def catalog_get_effect_schema(effect_id: str) -> dict[str, Any]:
        """Get the complete parameter schema (names, types, defaults, min/max ranges) for any Kdenlive effect ID."""
        schema = session.catalog.get_effect_schema(effect_id)
        if not schema:
            raise KeyError(f"Effect '{effect_id}' not found in Kdenlive catalog.")
        return schema

    @mcp.tool()
    def effect_add(
        effect_id: str,
        target_type: str = "clip",
        target_id: Optional[str] = None,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Attach ANY Kdenlive/MLT/Frei0r/avfilter effect to a 'clip', 'track', 'bin' clip, or 'master' sequence."""
        return session.rpc("effect.add", {
            "effect_id": effect_id, "target_type": target_type, "target_id": target_id, "params": params or {},
        })

    @mcp.tool()
    def effect_update(
        effect_instance_id: str,
        params: Optional[dict[str, Any]] = None,
        enabled: Optional[bool] = None,
        target_type: str = "clip",
        target_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Update parameters or toggle enabled state on an existing effect instance."""
        return session.rpc("effect.update", {
            "effect_instance_id": effect_instance_id, "params": params or {},
            "enabled": enabled, "target_type": target_type, "target_id": target_id,
        })

    @mcp.tool()
    def effect_remove(effect_instance_id: str, target_type: str = "clip", target_id: Optional[str] = None) -> dict[str, Any]:
        """Remove an effect instance from a clip, track, bin item, or master output."""
        return session.rpc("effect.remove", {
            "effect_instance_id": effect_instance_id, "target_type": target_type, "target_id": target_id,
        })

    @mcp.tool()
    def effect_reorder(
        effect_instance_id: str,
        new_index: int,
        target_type: str = "clip",
        target_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Move an effect to a new position in its effect stack (controls processing order)."""
        return session.rpc("effect.reorder", {
            "effect_instance_id": effect_instance_id, "new_index": new_index,
            "target_type": target_type, "target_id": target_id,
        })

    @mcp.tool()
    def effect_set_keyframes(
        effect_instance_id: str,
        parameter: str,
        keyframes: list[dict[str, Any]],
        target_type: str = "clip",
        target_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """Animate any effect parameter over time. Each keyframe: `{"time_sec": 0.0, "value": 1.0, "interpolation": "linear|smooth|discrete"}`."""
        return session.rpc("effect.set_keyframes", {
            "effect_instance_id": effect_instance_id, "parameter": parameter,
            "keyframes": keyframes, "target_type": target_type, "target_id": target_id,
        })

    @mcp.tool()
    def effect_apply_lut(
        lut_path: str,
        target_type: str = "clip",
        target_id: Optional[str] = None,
        interp: str = "tetrahedral",
    ) -> dict[str, Any]:
        """Apply a `.cube` / `.3dl` color grading LUT (accepts either a full path or built-in LUT name like 'CINEMATIC' or 'TEAL_ORANGE')."""
        return session.rpc("effect.apply_lut", {
            "lut_path": lut_path, "target_type": target_type, "target_id": target_id, "interp": interp,
        })

    @mcp.tool()
    def effect_apply_style_recipe(
        style: str,
        target_type: str = "master",
        target_id: Optional[str] = None,
        intensity: float = 1.0,
    ) -> dict[str, Any]:
        """Apply a curated multi-effect cinematic look ('film_noir', 'film_noir_heavy', 'cinematic_teal_orange', 'vintage_vhs', 'warm_golden_hour', 'punchy_documentary') atomically."""
        return session.rpc("effect.apply_style_recipe", {
            "style": style, "target_type": target_type, "target_id": target_id, "intensity": intensity,
        })

    # ══════════════════════════════════════════════════════════════════════
    # DOMAIN 7: TRANSITIONS, MIXES & FADES (6 tools)
    # ══════════════════════════════════════════════════════════════════════

    @mcp.tool()
    def catalog_search_transitions(query: str = "", limit: int = 25) -> dict[str, Any]:
        """Search all installed Kdenlive transitions and compositions (dissolve, wipe, luma, qtblend, affine, screen, multiply, etc.)."""
        return {"query": query, "matches": session.catalog.search_transitions(query=query, limit=limit)}

    @mcp.tool()
    def mix_create(
        clip_a_id: str,
        clip_b_id: str,
        duration_sec: float = 0.5,
        transition_id: str = "luma",
    ) -> dict[str, Any]:
        """Create a same-track dissolve/wipe transition (mix) between two adjacent clips."""
        return session.rpc("mix.create", {
            "clip_a_id": clip_a_id, "clip_b_id": clip_b_id,
            "duration_sec": duration_sec, "transition_id": transition_id,
        })

    @mcp.tool()
    def mix_remove(mix_id: str) -> dict[str, Any]:
        """Remove a same-track mix transition."""
        return session.rpc("mix.remove", {"mix_id": mix_id})

    @mcp.tool()
    def composition_add(
        transition_id: str = "qtblend",
        a_track: str = "V1",
        b_track: str = "V2",
        start_sec: float = 0.0,
        duration_sec: float = 1.0,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Add a cross-track composition/transition (e.g., picture-in-picture via qtblend, blend modes, wipe)."""
        return session.rpc("composition.add", {
            "transition_id": transition_id, "a_track": a_track, "b_track": b_track,
            "start_sec": start_sec, "duration_sec": duration_sec, "params": params or {},
        })

    @mcp.tool()
    def composition_update(
        composition_id: str,
        start_sec: Optional[float] = None,
        duration_sec: Optional[float] = None,
        params: Optional[dict[str, Any]] = None,
    ) -> dict[str, Any]:
        """Modify timing or parameters of an existing cross-track composition."""
        return session.rpc("composition.update", {
            "composition_id": composition_id, "start_sec": start_sec,
            "duration_sec": duration_sec, "params": params or {},
        })

    @mcp.tool()
    def fade_apply(
        clip_id: str,
        fade_type: str = "fade_to_black",
        duration_sec: float = 1.0,
        include_audio: bool = True,
    ) -> dict[str, Any]:
        """Apply a video or audio fade (`fade_to_black`, `fade_from_black`, `fadein`, `fadeout`) to a timeline clip."""
        return session.rpc("fade.apply", {
            "clip_id": clip_id, "fade_type": fade_type,
            "duration_sec": duration_sec, "include_audio": include_audio,
        })

    # ══════════════════════════════════════════════════════════════════════
    # DOMAIN 8: AUDIO & MIXING (3 tools)
    # ══════════════════════════════════════════════════════════════════════

    @mcp.tool()
    def audio_set_track_mix(
        track_id: str,
        volume_db: Optional[float] = None,
        pan: Optional[float] = None,
        muted: Optional[bool] = None,
    ) -> dict[str, Any]:
        """Set audio track volume (in dB), stereo pan (-1.0..1.0), or mute state."""
        return session.rpc("audio.set_track_mix", {
            "track_id": track_id, "volume_db": volume_db, "pan": pan, "muted": muted,
        })

    @mcp.tool()
    def audio_normalize(
        target_lufs: float = -16.0,
        target_type: str = "track",
        target_id: str = "A1",
    ) -> dict[str, Any]:
        """Apply EBU R128 loudness normalization (`target_lufs` e.g. -14.0 for YouTube/web, -16.0 for broadcast)."""
        return session.rpc("audio.normalize", {
            "target_lufs": target_lufs, "target_type": target_type, "target_id": target_id,
        })

    @mcp.tool()
    def audio_duck_music(
        music_track_id: str = "A2",
        dialogue_track_id: str = "A1",
        duck_db: float = -14.0,
        attack_sec: float = 0.25,
        release_sec: float = 0.45,
    ) -> dict[str, Any]:
        """Automatically keyframe-duck background music under dialogue clips on another track."""
        return session.rpc("audio.duck_music", {
            "music_track_id": music_track_id, "dialogue_track_id": dialogue_track_id,
            "duck_db": duck_db, "attack_sec": attack_sec, "release_sec": release_sec,
        })

    # ══════════════════════════════════════════════════════════════════════
    # DOMAIN 9: TITLES & SUBTITLES (5 tools)
    # ══════════════════════════════════════════════════════════════════════

    @mcp.tool()
    def title_create(
        text: str,
        duration_sec: float = 4.0,
        font_family: str = "Sans Serif",
        font_size: int = 72,
        font_color: str = "255,255,255,255",
        background_color: str = "0,0,0,0",
        position: str = "center",
        insert_on_track: Optional[str] = None,
        position_sec: float = 0.0,
    ) -> dict[str, Any]:
        """Create a Kdenlive `.kdenlivetitle` graphic (intro card, lower third, credits) and optionally insert it onto the timeline."""
        return session.rpc("title.create", {
            "text": text, "duration_sec": duration_sec, "font_family": font_family,
            "font_size": font_size, "font_color": font_color, "background_color": background_color,
            "position": position, "insert_on_track": insert_on_track, "position_sec": position_sec,
        })

    @mcp.tool()
    def subtitle_transcribe(
        bin_id: Optional[str] = None,
        path: Optional[str] = None,
        model_size: str = "base",
        language: Optional[str] = None,
    ) -> dict[str, Any]:
        """Transcribe speech via Whisper into timestamped subtitle cues."""
        return session.rpc("subtitle.transcribe", {
            "bin_id": bin_id, "path": path, "model_size": model_size, "language": language,
        })

    @mcp.tool()
    def subtitle_import_export(action: str, path: str) -> dict[str, Any]:
        """Import or export subtitles as `.srt` (`action='import'` or `'export'`)."""
        return session.rpc("subtitle.import_export", {"action": action, "path": path})

    @mcp.tool()
    def subtitle_edit(
        action: str,
        subtitle_id: Optional[str] = None,
        start_sec: Optional[float] = None,
        end_sec: Optional[float] = None,
        text: Optional[str] = None,
    ) -> dict[str, Any]:
        """List, add, update, or remove subtitle entries (`action='list'|'add'|'update'|'remove'`)."""
        return session.rpc("subtitle.edit", {
            "action": action, "subtitle_id": subtitle_id,
            "start_sec": start_sec, "end_sec": end_sec, "text": text,
        })

    @mcp.tool()
    def subtitle_style(
        font: Optional[str] = None,
        font_size: Optional[int] = None,
        color: Optional[str] = None,
        outline_color: Optional[str] = None,
        outline: Optional[int] = None,
        position: Optional[str] = None,
    ) -> dict[str, Any]:
        """Configure global caption styling (font, size, fill/outline color, screen position)."""
        return session.rpc("subtitle.style", {
            "font": font, "font_size": font_size, "color": color,
            "outline_color": outline_color, "outline": outline, "position": position,
        })

    # ══════════════════════════════════════════════════════════════════════
    # DOMAIN 10: MARKERS, GUIDES & SMART JOBS (6 tools)
    # ══════════════════════════════════════════════════════════════════════

    @mcp.tool()
    def marker_manage(
        bin_id: str,
        action: str = "list",
        position_sec: Optional[float] = None,
        comment: str = "",
        category: int = 0,
        marker_id: Optional[str] = None,
        duration_sec: float = 0.0,
    ) -> dict[str, Any]:
        """List, add, or remove clip markers (including range markers) on a Project Bin clip."""
        return session.rpc("marker.manage", {
            "bin_id": bin_id, "action": action, "position_sec": position_sec,
            "comment": comment, "category": category, "marker_id": marker_id, "duration_sec": duration_sec,
        })

    @mcp.tool()
    def guide_manage(
        action: str = "list",
        position_sec: Optional[float] = None,
        comment: str = "",
        category: int = 0,
        guide_id: Optional[str] = None,
    ) -> dict[str, Any]:
        """List, add, or remove timeline guides (chapter markers, beat markers, edit notes)."""
        return session.rpc("guide.manage", {
            "action": action, "position_sec": position_sec, "comment": comment,
            "category": category, "guide_id": guide_id,
        })

    @mcp.tool()
    def job_scene_split(bin_id: str, threshold: float = 0.28, add_markers: bool = True) -> dict[str, Any]:
        """Run automatic shot/scene cut detection on a bin clip and optionally stamp markers at each scene change."""
        return session.rpc("job.scene_split", {"bin_id": bin_id, "threshold": threshold, "add_markers": add_markers})

    @mcp.tool()
    def job_stabilize(bin_id: str) -> dict[str, Any]:
        """Stabilize shaky handheld footage via vidstab/deshake."""
        return session.rpc("job.stabilize", {"bin_id": bin_id})

    @mcp.tool()
    def job_object_mask(bin_id: str, prompt_points: Optional[list[dict[str, float]]] = None, description: str = "") -> dict[str, Any]:
        """Trigger Kdenlive's built-in SAM2 object masking job on a clip."""
        return session.rpc("job.object_mask", {"bin_id": bin_id, "prompt_points": prompt_points or [], "description": description})

    @mcp.tool()
    def job_status(job_id: Optional[str] = None) -> dict[str, Any]:
        """Check status and progress of background analysis/stabilize/mask jobs."""
        return session.rpc("job.status", {"job_id": job_id})

    # ══════════════════════════════════════════════════════════════════════
    # DOMAIN 11: PERCEPTION, WYSIWYG PREVIEW & RENDER (8 tools)
    # ══════════════════════════════════════════════════════════════════════

    @mcp.tool()
    def media_probe(path: Optional[str] = None, bin_id: Optional[str] = None) -> dict[str, Any]:
        """Inspect a media file (or bin clip) via ffprobe: resolution, FPS, duration, video/audio codecs, streams, and timecode."""
        target = path
        if not target and bin_id:
            bl = session.rpc("bin.list")
            item = next((i for i in bl.get("items", []) if i["id"] == bin_id), None)
            if not item or not item.get("path"):
                raise KeyError(f"Bin clip '{bin_id}' not found.")
            target = item["path"]
        if not target:
            raise ValueError("Provide either 'path' or 'bin_id'.")
        return session.perception.probe(target)

    @mcp.tool()
    def media_analyze_footage(
        path: Optional[str] = None,
        bin_id: Optional[str] = None,
        detect_scenes: bool = True,
        scene_threshold: float = 0.28,
        audio_energy: bool = True,
        sharpness_motion: bool = True,
        transcribe: bool = False,
        target_segment_sec: float = 4.0,
    ) -> dict[str, Any]:
        """Analyze raw video footage for scene cuts, sharpness, motion activity, audio RMS energy, and optional speech transcript.

        Returns ranked candidate segments AND a suggested 3-act (beginning / middle / end) narrative arc.
        """
        target = path
        if not target and bin_id:
            bl = session.rpc("bin.list")
            item = next((i for i in bl.get("items", []) if i["id"] == bin_id), None)
            if not item or not item.get("path"):
                raise KeyError(f"Bin clip '{bin_id}' not found.")
            target = item["path"]
        if not target:
            raise ValueError("Provide either 'path' or 'bin_id'.")
        return session.perception.analyze_footage(
            target,
            detect_scenes=detect_scenes,
            scene_threshold=scene_threshold,
            audio_energy=audio_energy,
            sharpness_motion=sharpness_motion,
            transcribe=transcribe,
            target_segment_sec=target_segment_sec,
        )

    @mcp.tool()
    def director_assemble(
        path: str,
        target_seconds: float = 20.0,
        project_path: Optional[str] = None,
        name: str = "PixelCut",
        hold_pauses: bool = True,
        max_pause_sec: float = 2.0,
        profile_id: str = "atsc_1080p_30",
        detect_scenes: bool = True,
        tone: str = "",
    ) -> dict[str, Any]:
        """Lay a beginning, middle, and end from one file onto the timeline and save a `.kdenlive` project.

        The plan is one undo. Quiet spans after a line are held when `hold_pauses` is set, up to
        `max_pause_sec`, and they stop before the next act. The saved project is the file the PixelCut window opens.
        """
        return director_assemble_cut(
            session,
            path,
            target_seconds=target_seconds,
            project_path=project_path,
            name=name,
            hold_pauses=hold_pauses,
            max_pause_sec=max_pause_sec,
            profile_id=profile_id,
            detect_scenes=detect_scenes,
            tone=tone,
        )

    @mcp.tool()
    def director_screen(save: bool = True) -> dict[str, Any]:
        """Look at each span on the timeline and write a measured note plus a guide mark.

        Notes report length, brightness, and sharpness. A dark, soft, or very short span is flagged.
        The note does not decide whether the cut should stay.
        """
        return director_screen_cut(session, save=save)

    @mcp.tool()
    def director_critic(model: str = "qwen2.5:7b") -> dict[str, Any]:
        """Ask the lobby critic for a card of at most three lines. The timeline does not change."""
        notes = director_screen_cut(session, save=True)["notes"]
        card = write_card(session, notes, model=model)
        card.pop("prompt", None)
        return card

    @mcp.tool()
    def director_refuse() -> dict[str, Any]:
        """Refuse the card. The timeline stays as it is."""
        return refuse_card(session)

    @mcp.tool()
    def director_accept(index: int = 0) -> dict[str, Any]:
        """Accept one line of the card and apply that single change. One undo removes it."""
        return accept_line(session, index=index)

    @mcp.tool()
    def director_hold(guide: str = "beginning", extra_sec: float = 0.5) -> dict[str, Any]:
        """Hold the marked span a little longer, using source that was left on the clip. One undo."""
        return director_hold_span(session, guide, extra_sec=extra_sec)

    @mcp.tool()
    def director_drop(guide: str = "middle") -> dict[str, Any]:
        """Drop the marked span and close the gap. One undo puts it back."""
        return director_drop_span(session, guide)

    @mcp.tool()
    def media_extract_contact_sheet(
        path: Optional[str] = None,
        bin_id: Optional[str] = None,
        timestamps: Optional[list[float]] = None,
        count: int = 12,
        cols: int = 4,
    ) -> list[TextContent | ImageContent]:
        """Extract a compact tiled JPEG contact sheet with burned-in `HH:MM:SS.mmm` timecodes and return it directly as visual MCP ImageContent."""
        target = path
        if not target and bin_id:
            bl = session.rpc("bin.list")
            item = next((i for i in bl.get("items", []) if i["id"] == bin_id), None)
            if not item or not item.get("path"):
                raise KeyError(f"Bin clip '{bin_id}' not found.")
            target = item["path"]
        if not target:
            raise ValueError("Provide either 'path' or 'bin_id'.")
        sheet = session.perception.extract_contact_sheet(
            target, timestamps=timestamps, count=count, cols=cols
        )
        meta = {k: v for k, v in sheet.items() if k != "image_base64"}
        return [
            TextContent(type="text", text=_json_str(meta)),
            ImageContent(type="image", data=sheet["image_base64"], mimeType=sheet["mime_type"]),
        ]

    @mcp.tool()
    def timeline_preview_frame(
        timecode: Optional[str] = None,
        frame: Optional[int] = None,
        max_width: int = 960,
    ) -> list[TextContent | ImageContent]:
        """Render an exact WYSIWYG frame from the active timeline (with all active fades, grades, effects, and overlays) as MCP ImageContent."""
        res = session.rpc("preview.frame", {"timecode": timecode, "frame": frame, "max_width": max_width})
        meta = {k: v for k, v in res.items() if k != "image_base64"}
        return [
            TextContent(type="text", text=_json_str(meta)),
            ImageContent(type="image", data=res["image_base64"], mimeType=res["mime_type"]),
        ]

    @mcp.tool()
    def timeline_preview_clip(
        start: str | float = 0.0,
        end: Optional[str | float] = None,
        width: int = 854,
        output_path: Optional[str] = None,
    ) -> dict[str, Any]:
        """Render a fast low-res preview MP4 of a timeline range for motion/pacing QA."""
        return session.rpc("preview.clip", {"start": start, "end": end, "width": width, "output_path": output_path})

    @mcp.tool()
    def render_start(
        output_path: str,
        preset: str = "MP4-H264/AAC",
        start: Optional[str | float] = None,
        end: Optional[str | float] = None,
        crf: int = 20,
        wait: bool = True,
    ) -> dict[str, Any]:
        """Render the active timeline (or a time range) to a final deliverable video/audio file (non-destructive; refuses to overwrite source footage)."""
        return session.rpc("render.start", {
            "output_path": output_path, "preset": preset,
            "start": start, "end": end, "crf": crf, "wait": wait,
        })

    @mcp.tool()
    def render_status(render_id: Optional[str] = None) -> dict[str, Any]:
        """Check progress and output metadata of an ongoing or finished render job."""
        return session.rpc("render.status", {"render_id": render_id})

    @mcp.tool()
    def render_cancel(render_id: str) -> dict[str, Any]:
        """Cancel a running background render job."""
        return session.rpc("render.cancel", {"render_id": render_id})

    return mcp, session
