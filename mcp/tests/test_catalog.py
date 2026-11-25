"""Tests for Kdenlive XML catalog indexing (effects, transitions, profiles, render presets, LUTs)."""

from pixelcut_mcp.catalog import KdenliveCatalog
from pixelcut_mcp.config import RuntimeConfig


def test_catalog_loads_kdenlive_assets():
    cfg = RuntimeConfig.discover()
    cat = KdenliveCatalog(cfg.data_dir)
    assert len(cat.effects) >= 150, f"Expected >=150 effects, got {len(cat.effects)}"
    assert len(cat.transitions) >= 10, f"Expected >=10 transitions, got {len(cat.transitions)}"
    assert len(cat.render_presets) >= 15, f"Expected >=15 render presets, got {len(cat.render_presets)}"
    assert len(cat.luts) >= 3, f"Expected built-in LUTs, got {len(cat.luts)}"


def test_catalog_search_and_schema():
    cfg = RuntimeConfig.discover()
    cat = KdenliveCatalog(cfg.data_dir)

    vignettes = cat.search_effects("vignette")
    assert any(e["id"] == "vignette" for e in vignettes)

    schema = cat.get_effect_schema("avfilter.colorchannelmixer")
    assert schema is not None
    param_names = {p["name"] for p in schema["parameters"]}
    assert {"av.rr", "av.rg", "av.rb"}.issubset(param_names)

    dissolves = cat.search_transitions("dissolve")
    assert any(t["id"] == "dissolve" for t in dissolves)

    prof = cat.resolve_profile("9:16")
    assert prof.width == 1080 and prof.height == 1920
