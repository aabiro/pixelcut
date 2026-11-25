"""Curated multi-effect cinematic & grading recipes mapped to Kdenlive/MLT & FFmpeg filters."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class RecipeEffectStep:
    effect_id: str
    params: dict[str, Any] = field(default_factory=dict)
    ffmpeg_filter: str = ""
    description: str = ""


@dataclass(frozen=True)
class StyleRecipe:
    name: str
    title: str
    description: str
    steps: list[RecipeEffectStep]


STYLE_RECIPES: dict[str, StyleRecipe] = {
    "film_noir": StyleRecipe(
        name="film_noir",
        title="Black & White Film Noir",
        description=(
            "Authentic 1940s monochrome cinema look: red-weighted panchromatic B&W channel mix "
            "(dramatic sky/skin separation), chiaroscuro high-contrast S-curve with rich shadows, "
            "soft theatrical vignette, and subtle 35mm temporal luma grain."
        ),
        steps=[
            RecipeEffectStep(
                effect_id="avfilter.colorchannelmixer",
                params={
                    "av.rr": 0.42, "av.rg": 0.48, "av.rb": 0.10,
                    "av.gr": 0.42, "av.gg": 0.48, "av.gb": 0.10,
                    "av.br": 0.42, "av.bg": 0.48, "av.bb": 0.10,
                },
                ffmpeg_filter="colorchannelmixer=.42:.48:.10:0:.42:.48:.10:0:.42:.48:.10",
                description="Panchromatic black-and-white channel mix",
            ),
            RecipeEffectStep(
                effect_id="avfilter.eq",
                params={"av.contrast": 1.42, "av.brightness": -0.05, "av.gamma": 0.90, "av.saturation": 0.0},
                ffmpeg_filter="eq=contrast=1.42:brightness=-0.05:gamma=0.90:saturation=0",
                description="Chiaroscuro high-contrast S-curve and deep blacks",
            ),
            RecipeEffectStep(
                effect_id="vignette",
                params={"radius": 0.48, "smooth": 0.65, "opacity": 0.0, "mode": 1},
                ffmpeg_filter="vignette=angle=PI/3.5:mode=forward",
                description="Soft theatrical vignette drawing focus to subject",
            ),
            RecipeEffectStep(
                effect_id="avfilter.noise",
                params={"av.alls": 9, "av.allf": "t+u"},
                ffmpeg_filter="noise=alls=9:allf=t+u",
                description="Subtle 35mm monochrome film grain",
            ),
        ],
    ),
    "film_noir_heavy": StyleRecipe(
        name="film_noir_heavy",
        title="Hard-Boiled High-Contrast Film Noir",
        description="Extreme chiaroscuro B&W with deeply crushed blacks, hard highlights, strong vignette, and heavier 35mm grain.",
        steps=[
            RecipeEffectStep(
                effect_id="avfilter.colorchannelmixer",
                params={
                    "av.rr": 0.50, "av.rg": 0.42, "av.rb": 0.08,
                    "av.gr": 0.50, "av.gg": 0.42, "av.gb": 0.08,
                    "av.br": 0.50, "av.bg": 0.42, "av.bb": 0.08,
                },
                ffmpeg_filter="colorchannelmixer=.50:.42:.08:0:.50:.42:.08:0:.50:.42:.08",
                description="Red-filter panchromatic B&W for maximum dramatic contrast",
            ),
            RecipeEffectStep(
                effect_id="avfilter.eq",
                params={"av.contrast": 1.65, "av.brightness": -0.08, "av.gamma": 0.84, "av.saturation": 0.0},
                ffmpeg_filter="eq=contrast=1.65:brightness=-0.08:gamma=0.84:saturation=0",
                description="Deep chiaroscuro blacks and bright specular highlights",
            ),
            RecipeEffectStep(
                effect_id="vignette",
                params={"radius": 0.42, "smooth": 0.55, "opacity": 0.0, "mode": 1},
                ffmpeg_filter="vignette=angle=PI/3.0:mode=forward",
                description="Strong spotlight vignette",
            ),
            RecipeEffectStep(
                effect_id="avfilter.noise",
                params={"av.alls": 14, "av.allf": "t+u"},
                ffmpeg_filter="noise=alls=14:allf=t+u",
                description="Pronounced classic silver-halide grain",
            ),
        ],
    ),
    "cinematic_teal_orange": StyleRecipe(
        name="cinematic_teal_orange",
        title="Cinematic Teal & Orange",
        description="Modern blockbuster color grade: cool teal shadows, warm golden highlights, gentle contrast punch, and subtle vignette.",
        steps=[
            RecipeEffectStep(
                effect_id="avfilter.colorbalance",
                params={"av.rs": -0.08, "av.bs": 0.12, "av.rh": 0.10, "av.bh": -0.08},
                ffmpeg_filter="colorbalance=rs=-0.08:bs=0.12:rh=0.10:bh=-0.08",
                description="Split-tone cool teal shadows and warm orange highlights",
            ),
            RecipeEffectStep(
                effect_id="avfilter.eq",
                params={"av.contrast": 1.14, "av.saturation": 1.12, "av.gamma": 0.96},
                ffmpeg_filter="eq=contrast=1.14:saturation=1.12:gamma=0.96",
                description="Filmic contrast and restrained saturation boost",
            ),
            RecipeEffectStep(
                effect_id="vignette",
                params={"radius": 0.55, "smooth": 0.75, "opacity": 0.0, "mode": 1},
                ffmpeg_filter="vignette=angle=PI/4.5:mode=forward",
                description="Subtle cinematic edge falloff",
            ),
        ],
    ),
    "vintage_vhs": StyleRecipe(
        name="vintage_vhs",
        title="Retro 90s VHS / Camcorder",
        description="Desaturated warm analog tape look with soft unsharp glow, lifted blacks, and analog noise.",
        steps=[
            RecipeEffectStep(
                effect_id="avfilter.eq",
                params={"av.contrast": 0.92, "av.brightness": 0.03, "av.saturation": 0.78, "av.gamma": 1.06},
                ffmpeg_filter="eq=contrast=0.92:brightness=0.03:saturation=0.78:gamma=1.06",
                description="Lifted analog blacks and muted VHS chroma",
            ),
            RecipeEffectStep(
                effect_id="avfilter.noise",
                params={"av.alls": 16, "av.allf": "t"},
                ffmpeg_filter="noise=alls=16:allf=t",
                description="Analog magnetic tape noise",
            ),
            RecipeEffectStep(
                effect_id="vignette",
                params={"radius": 0.52, "smooth": 0.7, "opacity": 0.0, "mode": 1},
                ffmpeg_filter="vignette=angle=PI/4:mode=forward",
                description="Camcorder lens vignetting",
            ),
        ],
    ),
    "warm_golden_hour": StyleRecipe(
        name="warm_golden_hour",
        title="Warm Golden Hour",
        description="Sun-drenched amber highlights, gentle contrast, and rich natural skin tones.",
        steps=[
            RecipeEffectStep(
                effect_id="avfilter.colorbalance",
                params={"av.rm": 0.07, "av.gm": 0.03, "av.bm": -0.09, "av.rh": 0.09, "av.bh": -0.07},
                ffmpeg_filter="colorbalance=rm=0.07:gm=0.03:bm=-0.09:rh=0.09:bh=-0.07",
                description="Golden hour amber warmth",
            ),
            RecipeEffectStep(
                effect_id="avfilter.eq",
                params={"av.contrast": 1.08, "av.saturation": 1.15, "av.gamma": 1.03},
                ffmpeg_filter="eq=contrast=1.08:saturation=1.15:gamma=1.03",
                description="Soft sunlit glow",
            ),
        ],
    ),
    "punchy_documentary": StyleRecipe(
        name="punchy_documentary",
        title="Clean Punchy Documentary",
        description="Crisp micro-contrast, balanced exposure, subtle sharpness, and true-to-life color.",
        steps=[
            RecipeEffectStep(
                effect_id="avfilter.eq",
                params={"av.contrast": 1.10, "av.saturation": 1.08, "av.gamma": 0.98},
                ffmpeg_filter="eq=contrast=1.10:saturation=1.08:gamma=0.98",
                description="Clean documentary contrast",
            ),
            RecipeEffectStep(
                effect_id="avfilter.unsharp",
                params={"av.lx": 5, "av.ly": 5, "av.la": 0.45},
                ffmpeg_filter="unsharp=5:5:0.45:5:5:0.0",
                description="Subtle luma detail sharpening",
            ),
        ],
    ),
}


def resolve_recipe(style_name: str) -> StyleRecipe:
    key = style_name.strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "noir": "film_noir",
        "bw_noir": "film_noir",
        "black_and_white_film_noir": "film_noir",
        "film_noire": "film_noir",
        "heavy_noir": "film_noir_heavy",
        "teal_orange": "cinematic_teal_orange",
        "blockbuster": "cinematic_teal_orange",
        "vhs": "vintage_vhs",
        "retro": "vintage_vhs",
        "golden_hour": "warm_golden_hour",
        "warm": "warm_golden_hour",
        "doc": "punchy_documentary",
        "documentary": "punchy_documentary",
    }
    key = aliases.get(key, key)
    if key not in STYLE_RECIPES:
        available = ", ".join(sorted(STYLE_RECIPES.keys()))
        raise KeyError(f"Unknown style recipe '{style_name}'. Available recipes: {available}")
    return STYLE_RECIPES[key]
