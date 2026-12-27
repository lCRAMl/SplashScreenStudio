"""Alle Schrifttechniken und Bewegungen: rechnen, sichtbar sein, sich an die Fläche anpassen."""

import numpy as np
import pytest

pytest.importorskip("cv2")
pytest.importorskip("scipy")

from splash_studio.bake import TECHNIQUES, Look, SurfaceRenderer, TextContent, TextSpec, analyse, suggest, surface_crops  # noqa: E402
from splash_studio.bake.fonts import FONTS  # noqa: E402
from splash_studio.bake.settings import suggested_settings  # noqa: E402
from splash_studio.bake.techniques import ANIMATIONS, CATALOG, GROUPS, adapted  # noqa: E402
from test_bake import make_video  # noqa: E402

CONTENT = TextContent("Studio", "1.0")


@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    folder = tmp_path_factory.mktemp("techniken")
    result = {}
    for name, color in (("gold", (205, 165, 80)), ("dunkel", (38, 36, 44))):
        video, project, _ = make_video(folder / f"{name}.webp", n=6, color=color)
        crops = surface_crops(video, project)
        result[name] = crops, analyse(crops)
    return result


def test_catalog_is_complete():
    assert len(TECHNIQUES) >= 25 and "plain" in TECHNIQUES
    for technique in CATALOG.values():
        assert technique.group in GROUPS and technique.name and technique.hint
        assert set(technique.fonts) <= set(FONTS) and technique.fonts


@pytest.mark.parametrize("ground", ["gold", "dunkel"])
@pytest.mark.parametrize("technique", list(CATALOG))
def test_every_technique_is_visible_and_stays_near_the_plate(measured, ground, technique):
    crops, analysis = measured[ground]
    look = Look(technique=technique, **{**adapted(technique, analysis), "grain": 0.0, "occlusion": False})

    assert Look.from_dict(look.to_dict()) == look
    crop = crops[2]
    rgba = SurfaceRenderer(analysis, CONTENT, TextSpec(max_size=0.4), look).render(crop).rgba
    change = np.abs(rgba[..., :3].astype(int) - crop.rgba[..., :3]).max(axis=2)
    assert (change > 25).sum() > 150, "Schrift ist kaum zu sehen"
    assert (change > 25).mean() < 0.9
    assert np.array_equal(rgba[..., 3], crop.rgba[..., 3])


@pytest.mark.parametrize("animation", [a for a in ANIMATIONS if a != "none"])
def test_animations_change_over_the_video(measured, animation):
    crops, analysis = measured["dunkel"]
    base = {"technique": "neon", **adapted("neon", analysis), "grain": 0.0, "occlusion": False}
    spec = TextSpec(max_size=0.4)
    still = SurfaceRenderer(analysis, CONTENT, spec, Look(**base))
    moving = SurfaceRenderer(analysis, CONTENT, spec, Look(**base, animation=animation))
    differs = [not np.array_equal(still.render(c).rgba, moving.render(c).rgba) for c in crops]
    assert any(differs)
    again = SurfaceRenderer(analysis, CONTENT, spec, Look(**base, animation=animation))
    assert np.array_equal(again.render(crops[1]).rgba, moving.render(crops[1]).rgba)      # gleicher Build, gleiches Bild


def test_writing_starts_empty(measured):
    crops, analysis = measured["gold"]
    look = Look(technique="plain", **{**adapted("plain", analysis), "grain": 0.0, "occlusion": False}, animation="write")
    renderer = SurfaceRenderer(analysis, CONTENT, TextSpec(max_size=0.4), look)
    changed = [int((renderer.render(c).rgba != c.rgba).any(axis=2).sum()) for c in (crops[0], crops[1], crops[-1])]
    assert changed[0] < 0.1 * changed[-1] and changed[0] < changed[1] < changed[-1]


def test_suggestions_follow_the_ground(measured):
    gold, dark = (suggest(measured[name][1]) for name in ("gold", "dunkel"))
    for suggestion in (gold, dark):
        assert suggestion.ranking[0] == suggestion.technique
        assert len(set(suggestion.ranking)) == len(suggestion.ranking) >= 3
        assert suggested_settings(suggestion)[1].technique == suggestion.technique
    assert gold.ranking != dark.ranking
    assert any(CATALOG[t].group == "light" for t in dark.ranking[:3])       # auf Dunklem leuchtet es


def test_new_look_values_are_checked():
    for bad in ({"size": -1}, {"animation": "hüpfen"}, {"speed": 0}, {"color2": "kein Blau"}):
        with pytest.raises(ValueError):
            Look(**bad)
