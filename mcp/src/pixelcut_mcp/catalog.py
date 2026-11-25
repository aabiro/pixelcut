"""Dynamic catalog loader reading Kdenlive's native XML effects, transitions, profiles, render presets, and LUTs."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional


@dataclass
class AssetParameter:
    name: str
    param_type: str
    display_name: str
    default: Optional[str] = None
    min_val: Optional[str] = None
    max_val: Optional[str] = None
    factor: Optional[str] = None
    suffix: Optional[str] = None
    comment: str = ""
    paramlist: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        d: dict[str, Any] = {
            "name": self.name,
            "type": self.param_type,
            "display_name": self.display_name,
        }
        if self.default is not None:
            d["default"] = self.default
        if self.min_val is not None:
            d["min"] = self.min_val
        if self.max_val is not None:
            d["max"] = self.max_val
        if self.factor is not None:
            d["factor"] = self.factor
        if self.suffix:
            d["suffix"] = self.suffix
        if self.comment:
            d["comment"] = self.comment
        if self.paramlist:
            d["choices"] = self.paramlist
        return d


@dataclass
class CatalogAsset:
    asset_id: str
    mlt_tag: str
    name: str
    description: str
    asset_type: str  # video, audio, videotransition, audiotransition, custom
    category: str
    source_file: str
    parameters: list[AssetParameter] = field(default_factory=list)

    def to_summary(self) -> dict[str, Any]:
        return {
            "id": self.asset_id,
            "mlt_tag": self.mlt_tag,
            "name": self.name,
            "description": self.description,
            "type": self.asset_type,
            "category": self.category,
            "param_count": len(self.parameters),
        }

    def to_schema(self) -> dict[str, Any]:
        d = self.to_summary()
        d["parameters"] = [p.to_dict() for p in self.parameters]
        return d


@dataclass
class RenderPreset:
    name: str
    group: str
    group_id: str
    extension: str
    args: str
    media_type: str
    default_quality: Optional[str] = None
    default_bitrate: Optional[str] = None
    default_audio_bitrate: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "group": self.group,
            "group_id": self.group_id,
            "extension": self.extension,
            "media_type": self.media_type,
            "args": self.args,
            "default_quality": self.default_quality,
            "default_bitrate": self.default_bitrate,
            "default_audio_bitrate": self.default_audio_bitrate,
        }


@dataclass
class VideoProfile:
    profile_id: str
    description: str
    width: int
    height: int
    fps_num: int
    fps_den: int
    progressive: bool = True
    sample_aspect_num: int = 1
    sample_aspect_den: int = 1
    display_aspect_num: int = 16
    display_aspect_den: int = 9
    colorspace: int = 709

    @property
    def fps(self) -> float:
        return self.fps_num / max(self.fps_den, 1)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.profile_id,
            "description": self.description,
            "width": self.width,
            "height": self.height,
            "fps": round(self.fps, 4),
            "fps_num": self.fps_num,
            "fps_den": self.fps_den,
            "progressive": self.progressive,
            "display_aspect": f"{self.display_aspect_num}:{self.display_aspect_den}",
            "colorspace": self.colorspace,
        }


BUILTIN_PROFILES: dict[str, VideoProfile] = {
    "atsc_1080p_30": VideoProfile("atsc_1080p_30", "HD 1080p 30 fps", 1920, 1080, 30, 1, True, 1, 1, 16, 9, 709),
    "atsc_1080p_2997": VideoProfile("atsc_1080p_2997", "HD 1080p 29.97 fps", 1920, 1080, 30000, 1001, True, 1, 1, 16, 9, 709),
    "atsc_1080p_24": VideoProfile("atsc_1080p_24", "HD 1080p 24 fps", 1920, 1080, 24, 1, True, 1, 1, 16, 9, 709),
    "atsc_1080p_2398": VideoProfile("atsc_1080p_2398", "HD 1080p 23.98 fps", 1920, 1080, 24000, 1001, True, 1, 1, 16, 9, 709),
    "atsc_1080p_25": VideoProfile("atsc_1080p_25", "HD 1080p 25 fps", 1920, 1080, 25, 1, True, 1, 1, 16, 9, 709),
    "atsc_1080p_60": VideoProfile("atsc_1080p_60", "HD 1080p 60 fps", 1920, 1080, 60, 1, True, 1, 1, 16, 9, 709),
    "atsc_720p_30": VideoProfile("atsc_720p_30", "HD 720p 30 fps", 1280, 720, 30, 1, True, 1, 1, 16, 9, 709),
    "uhd_2160p_30": VideoProfile("uhd_2160p_30", "4K UHD 2160p 30 fps", 3840, 2160, 30, 1, True, 1, 1, 16, 9, 709),
    "uhd_2160p_24": VideoProfile("uhd_2160p_24", "4K UHD 2160p 24 fps", 3840, 2160, 24, 1, True, 1, 1, 16, 9, 709),
    "uhd_2160p_60": VideoProfile("uhd_2160p_60", "4K UHD 2160p 60 fps", 3840, 2160, 60, 1, True, 1, 1, 16, 9, 709),
    "vertical_1080p_30": VideoProfile("vertical_1080p_30", "Vertical HD 1080x1920 30 fps", 1080, 1920, 30, 1, True, 1, 1, 9, 16, 709),
    "vertical_1080p_60": VideoProfile("vertical_1080p_60", "Vertical HD 1080x1920 60 fps", 1080, 1920, 60, 1, True, 1, 1, 9, 16, 709),
    "square_1080p_30": VideoProfile("square_1080p_30", "Square 1080x1080 30 fps", 1080, 1080, 30, 1, True, 1, 1, 1, 1, 709),
}


def _strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def _child_text(elem: ET.Element, child_name: str) -> str:
    for child in elem:
        if _strip_ns(child.tag) == child_name and child.text:
            return child.text.strip()
    return ""


class KdenliveCatalog:
    """Indexes Kdenlive's XML effect/transition schemas, export presets, profiles, and LUTs."""

    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.effects: dict[str, CatalogAsset] = {}
        self.transitions: dict[str, CatalogAsset] = {}
        self.render_presets: dict[str, RenderPreset] = {}
        self.profiles: dict[str, VideoProfile] = dict(BUILTIN_PROFILES)
        self.luts: list[dict[str, str]] = []
        self._load_all()

    def _load_all(self) -> None:
        self._load_assets(self.data_dir / "effects", self.effects, default_type="video")
        self._load_assets(self.data_dir / "transitions", self.transitions, default_type="videotransition")
        self._load_render_presets(self.data_dir / "profiles.xml")
        self._load_profiles(self.data_dir / "profiles")
        self._load_luts(self.data_dir / "luts")

    def _load_assets(self, root_dir: Path, target: dict[str, CatalogAsset], default_type: str) -> None:
        if not root_dir.is_dir():
            return
        for xml_path in sorted(root_dir.rglob("*.xml")):
            try:
                tree = ET.parse(xml_path)
                root = tree.getroot()
            except Exception:
                continue
            tag_name = _strip_ns(root.tag)
            if tag_name not in ("effect", "transition"):
                continue
            asset_id = root.attrib.get("id") or root.attrib.get("tag") or xml_path.stem
            mlt_tag = root.attrib.get("tag") or asset_id
            name = _child_text(root, "name") or asset_id
            desc = _child_text(root, "description")
            asset_type = root.attrib.get("type", default_type)
            rel_parent = xml_path.parent.relative_to(root_dir)
            category = str(rel_parent) if str(rel_parent) != "." else "core"

            params: list[AssetParameter] = []
            for child in root:
                if _strip_ns(child.tag) != "parameter":
                    continue
                p_name = child.attrib.get("name", "")
                if not p_name:
                    continue
                plist_raw = child.attrib.get("paramlist", "")
                plist = [x for x in plist_raw.split(";") if x] if plist_raw else []
                params.append(
                    AssetParameter(
                        name=p_name,
                        param_type=child.attrib.get("type", "constant"),
                        display_name=_child_text(child, "name") or p_name,
                        default=child.attrib.get("default"),
                        min_val=child.attrib.get("min"),
                        max_val=child.attrib.get("max"),
                        factor=child.attrib.get("factor"),
                        suffix=child.attrib.get("suffix"),
                        comment=_child_text(child, "comment"),
                        paramlist=plist,
                    )
                )

            target[asset_id] = CatalogAsset(
                asset_id=asset_id,
                mlt_tag=mlt_tag,
                name=name,
                description=desc,
                asset_type=asset_type,
                category=category,
                source_file=str(xml_path),
                parameters=params,
            )

    def _load_render_presets(self, profiles_xml: Path) -> None:
        if not profiles_xml.is_file():
            return
        try:
            root = ET.parse(profiles_xml).getroot()
        except Exception:
            return
        for grp in root.findall("group"):
            grp_name = _child_text(grp, "name") or grp.attrib.get("id", "general")
            grp_id = grp.attrib.get("id", "general")
            media_type = grp.attrib.get("type", "av")
            for prof in grp.findall("profile"):
                name = prof.attrib.get("name")
                if not name:
                    continue
                self.render_presets[name] = RenderPreset(
                    name=name,
                    group=grp_name,
                    group_id=grp_id,
                    extension=prof.attrib.get("extension", "mp4"),
                    args=prof.attrib.get("args", ""),
                    media_type=media_type,
                    default_quality=prof.attrib.get("defaultquality"),
                    default_bitrate=prof.attrib.get("defaultbitrate"),
                    default_audio_bitrate=prof.attrib.get("defaultaudiobitrate"),
                )

    def _load_profiles(self, profiles_dir: Path) -> None:
        if not profiles_dir.is_dir():
            return
        for pfile in sorted(profiles_dir.iterdir()):
            if not pfile.is_file() or pfile.name == "CMakeLists.txt":
                continue
            kv: dict[str, str] = {}
            try:
                for line in pfile.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = line.strip()
                    if not line or line.startswith("#") or "=" not in line:
                        continue
                    k, v = line.split("=", 1)
                    kv[k.strip()] = v.strip()
                if "width" in kv and "height" in kv:
                    self.profiles[pfile.name] = VideoProfile(
                        profile_id=pfile.name,
                        description=kv.get("description", pfile.name),
                        width=int(kv["width"]),
                        height=int(kv["height"]),
                        fps_num=int(kv.get("frame_rate_num", "30")),
                        fps_den=int(kv.get("frame_rate_den", "1")),
                        progressive=kv.get("progressive", "1") == "1",
                        sample_aspect_num=int(kv.get("sample_aspect_num", "1")),
                        sample_aspect_den=int(kv.get("sample_aspect_den", "1")),
                        display_aspect_num=int(kv.get("display_aspect_num", "16")),
                        display_aspect_den=int(kv.get("display_aspect_den", "9")),
                        colorspace=int(kv.get("colorspace", "709")),
                    )
            except Exception:
                continue

    def _load_luts(self, luts_dir: Path) -> None:
        if not luts_dir.is_dir():
            return
        for lut in sorted(luts_dir.iterdir()):
            if lut.suffix.lower() in (".cube", ".3dl", ".dat", ".m3d"):
                self.luts.append({"name": lut.stem, "filename": lut.name, "path": str(lut.resolve())})

    def search_effects(
        self,
        query: str = "",
        asset_type: Optional[str] = None,
        category: Optional[str] = None,
        limit: int = 25,
    ) -> list[dict[str, Any]]:
        tokens = [t for t in query.lower().split() if t]
        scored: list[tuple[int, CatalogAsset]] = []
        for asset in self.effects.values():
            if asset_type and asset_type.lower() not in asset.asset_type.lower():
                continue
            if category and category.lower() not in asset.category.lower():
                continue
            if not tokens:
                scored.append((1, asset))
                continue
            haystack = f"{asset.asset_id} {asset.mlt_tag} {asset.name} {asset.description} {asset.category}".lower()
            score = sum(
                3 if t in asset.asset_id.lower() or t in asset.name.lower() else (1 if t in haystack else 0)
                for t in tokens
            )
            if score > 0:
                scored.append((score, asset))
        scored.sort(key=lambda x: (-x[0], x[1].name.lower()))
        return [a.to_summary() for _, a in scored[:limit]]

    def get_effect_schema(self, effect_id: str) -> Optional[dict[str, Any]]:
        if effect_id in self.effects:
            return self.effects[effect_id].to_schema()
        low = effect_id.lower()
        for asset in self.effects.values():
            if asset.asset_id.lower() == low or asset.mlt_tag.lower() == low:
                return asset.to_schema()
        return None

    def search_transitions(self, query: str = "", limit: int = 25) -> list[dict[str, Any]]:
        tokens = [t for t in query.lower().split() if t]
        scored: list[tuple[int, CatalogAsset]] = []
        for asset in self.transitions.values():
            if not tokens:
                scored.append((1, asset))
                continue
            haystack = f"{asset.asset_id} {asset.mlt_tag} {asset.name} {asset.description}".lower()
            score = sum(2 if t in asset.name.lower() or t in asset.asset_id.lower() else (1 if t in haystack else 0) for t in tokens)
            if score > 0:
                scored.append((score, asset))
        scored.sort(key=lambda x: (-x[0], x[1].name.lower()))
        return [a.to_schema() for _, a in scored[:limit]]

    def resolve_profile(self, profile_id: str) -> VideoProfile:
        if profile_id in self.profiles:
            return self.profiles[profile_id]
        aliases = {
            "1080p": "atsc_1080p_30",
            "1080p30": "atsc_1080p_30",
            "1080p24": "atsc_1080p_24",
            "1080p60": "atsc_1080p_60",
            "4k": "uhd_2160p_30",
            "4k30": "uhd_2160p_30",
            "4k24": "uhd_2160p_24",
            "vertical": "vertical_1080p_30",
            "9:16": "vertical_1080p_30",
            "16:9": "atsc_1080p_30",
            "square": "square_1080p_30",
            "1:1": "square_1080p_30",
        }
        mapped = aliases.get(profile_id.lower().strip())
        if mapped and mapped in self.profiles:
            return self.profiles[mapped]
        raise KeyError(f"Unknown profile '{profile_id}'. Example profiles: {', '.join(sorted(BUILTIN_PROFILES))}")
