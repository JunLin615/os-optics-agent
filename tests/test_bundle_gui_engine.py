"""The packaged-GUI check's engine look (tools/oso_gui_check.py engine-classic): what makes the classic page's engine
frame count as the theme-capable engine the bundle ships, without a browser. The browser run itself is
tools/oso_gui_check.py on a built bundle (distribution.yml gui job)."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

import oso_gui_check  # noqa: E402


def classic_state(theme: str, **changes) -> dict:
    """A CLASSIC_STATE_JS reading of a classic page whose engine themes its own 3D scene in ``theme``."""
    state = {"pageTheme": theme, "path": "/audit", "frame": True, "sceneTheme": "engine", "engineTheme": theme,
             "applied": theme, "themeSupport": 1, "engineBackground": None, "loaded": True}
    state.update(changes)
    return state


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_the_theme_capable_engine_following_the_workbench_passes(theme):
    assert oso_gui_check.engine_classic_problems(classic_state(theme), theme) == []


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_an_engine_without_theme_support_fails_whatever_the_page_around_it_does(theme):
    """The published os-optics 0.17.0 viewer (no themeSupport): the Kit themes its panels and marks the engine
    document, but the engine never says its scene follows (viewer.js data-scene-theme "document")."""
    state = classic_state(theme, themeSupport=None, sceneTheme="document", applied=None)
    found = oso_gui_check.engine_classic_problems(state, theme)
    assert any("not the theme-capable engine" in p for p in found)
    assert any("data-os-optics-theme-applied" in p for p in found)


@pytest.mark.parametrize("theme, other", [("light", "dark"), ("dark", "light")])
def test_an_engine_scene_left_in_the_other_theme_fails(theme, other):
    for changes in ({"applied": other}, {"engineTheme": other}, {"pageTheme": other}):
        assert oso_gui_check.engine_classic_problems(classic_state(theme, **changes), theme), changes


def test_no_classic_page_or_no_engine_frame_fails():
    assert oso_gui_check.engine_classic_problems(None, "dark")
    assert oso_gui_check.engine_classic_problems(classic_state("dark", frame=False), "dark")

