"""Text auf eine gebogene Fläche rechnen; Drehen und Kippen der Schrift."""

import math

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
Image = pytest.importorskip("PIL.Image")

from qt_splash import SplashProject, SurfaceTrack, load_overlay, save_project  # noqa: E402

from splash_studio.bake import (  # noqa: E402
    Look,
    SurfaceRenderer,
    SurfaceShape,
    TextContent,
    TextSpec,
    analyse,
    surface_crops,
)
from splash_studio.bake.overlay import bake_overlay, cache_key  # noqa: E402
from splash_studio.bake.settings import with_settings  # noqa: E402
from splash_studio.bake.surface import OUTSIDE, SurfaceWarp  # noqa: E402
from splash_studio.bake.text import layout_text  # noqa: E402
from test_surface import FOCAL, FRAME, PHI, SIZE, Scene  # noqa: E402

CURVATURE = math.degrees(2 * PHI)
CONTENT = TextContent("Gallery Downloader", "v2.9.7", ("2026-12-25 21:01",), "Commit 68dd390")
POSES = [(-0.55, 0.30), (-0.50, 0.15), (-0.45, 0.0), (-0.40, -0.15), (-0.35, -0.3), (-0.3, -0.4)]


def curved_video(path):
    """Messingschild um einen Sockel, zehn gleich breite Streifen, Kamera wandert."""
    rng = np.random.default_rng(4)
    frames, quads = [], []
    h, w = FRAME[1], FRAME[0]
    ys, xs = np.mgrid[0:h, 0:w].astype(float)
    for pitch, yaw in POSES:
        scene = Scene(pitch=pitch, yaw=yaw)
        warp = SurfaceWarp(scene.quad(), (0, 0), FRAME, SIZE, SurfaceShape(CURVATURE), focal=FOCAL, frame_size=FRAME)
        canvas = warp.inverse(np.stack([xs, ys], axis=-1))
        on = canvas[..., 0] > OUTSIDE / 2
        stripe = (canvas[..., 0] / SIZE[0] * 10).astype(int) % 2
        rgb = np.where(on[..., None], np.float32([205, 165, 80]) * (0.75 + 0.25 * stripe)[..., None],
                       np.float32([40, 40, 45]))
        rgb = np.clip(rgb + rng.normal(0, 3, rgb.shape), 0, 255)
        frames.append(Image.fromarray(np.dstack([rgb, np.full((h, w), 255)]).astype(np.uint8), "RGBA"))
        quads.append(scene.quad())
    frames[0].save(path, save_all=True, append_images=frames[1:], duration=40, loop=0, lossless=True)
    relative = tuple(tuple((float(x) / w, float(y) / h) for x, y in q) for q in quads)
    project = SplashProject(media=path.name, source_size=FRAME,
                            surface=SurfaceTrack(frame_count=len(quads), quads=relative))
    return path, project


@pytest.fixture
def curved(tmp_path):
    return curved_video(tmp_path / "curved.webp")


def _stripe_widths(clean: np.ndarray) -> np.ndarray:
    row = clean[clean.shape[0] // 2] @ np.float32([0.299, 0.587, 0.114])
    bright = row > (row.min() + row.max()) / 2
    edges = np.flatnonzero(np.diff(bright.astype(int)))
    return np.diff(edges)


def test_curved_analysis_unrolls_the_plate(curved):
    video, project = curved
    curved_project = with_settings(project, TextSpec(), Look(), SurfaceShape(CURVATURE))
    a = analyse(surface_crops(video, curved_project), shape=SurfaceShape(CURVATURE))
    assert a.focal == pytest.approx(FOCAL, rel=0.08)             # aus den Vierecken geschätzt
    assert a.aspect == pytest.approx(SIZE[0] / SIZE[1], rel=0.06)  # abgewickelt, nicht die Sehne
    widths = _stripe_widths(a.clean)
    assert np.ptp(widths[1:-1]) <= 3                             # Streifen wieder gleich breit
    flat = analyse(surface_crops(video, project))
    assert np.ptp(_stripe_widths(flat.clean)[1:-1]) > np.ptp(widths[1:-1])


def test_curved_render_and_link_follow_the_plate(curved):
    video, project = curved
    shape = SurfaceShape(CURVATURE)
    crops = surface_crops(video, with_settings(project, TextSpec(), Look(), shape))
    a = analyse(crops, shape=shape)
    renderer = SurfaceRenderer(a, CONTENT, TextSpec(), Look(technique="print", color="#20140a"))
    for crop in crops[:3]:
        frame = renderer.render(crop)
        changed = np.any(frame.rgba != crop.rgba, axis=2)
        assert changed.sum() > 200
        warp = a.warp(crop)
        ys, xs = np.nonzero(changed)
        canvas = warp.inverse(np.stack([xs, ys], axis=-1).astype(float))
        assert (canvas[:, 0] > OUTSIDE / 2).mean() > 0.97        # Schrift liegt auf dem Schild
        link = frame.link_quad - crop.origin
        back = warp.inverse(link)
        assert np.all(back[:, 0] > 0) and np.all(back[:, 1] > 0)


def test_rotation_and_tilt_of_the_text():
    size = (600, 200)
    upright = layout_text(CONTENT, TextSpec(), size)
    turned = layout_text(CONTENT, TextSpec(rotation=90), size)
    ys, xs = np.nonzero(upright.mask > 0.5)
    ys2, xs2 = np.nonzero(turned.mask > 0.5)
    assert np.ptp(xs) > np.ptp(ys)
    assert np.ptp(ys2) > np.ptp(xs2)                             # hochkant
    corners = turned.link_corners()
    edge = corners[1] - corners[0]
    assert abs(edge[0]) < 1e-6 * max(1, abs(edge[1])) + 1e-3 and edge[1] > 0   # Leserichtung nach unten

    tilted = layout_text(CONTENT, TextSpec(tilt=40), size)

    def band_width(mask, part):
        rows = np.flatnonzero((mask > 0.5).any(axis=1))
        band = rows[: len(rows) // 4] if part == "top" else rows[-len(rows) // 4:]
        return np.ptp(np.nonzero((mask[band] > 0.5).any(axis=0))[0])

    assert band_width(tilted.mask, "top") < 0.95 * band_width(upright.mask, "top")       # oben weiter weg
    assert band_width(tilted.mask, "bottom") > 1.03 * band_width(upright.mask, "bottom")  # unten näher
    with pytest.raises(ValueError):
        TextSpec(tilt=85)


def test_overlay_with_curved_shape(curved, tmp_path):
    video, project = curved
    shape = SurfaceShape(CURVATURE)
    project_file = save_project(with_settings(project, TextSpec(rotation=-3), Look(technique="print"), shape),
                                tmp_path / "curved.splash.json")
    result = bake_overlay(project_file, CONTENT, tmp_path / "out", media=video)
    data = load_overlay(result.metadata)
    assert data.frame_count == len(POSES) and all(q is not None for q in data.links)
    flat_key = cache_key(with_settings(project, TextSpec(rotation=-3), Look(technique="print")), video, CONTENT)
    curved_key = cache_key(with_settings(project, TextSpec(rotation=-3), Look(technique="print"), shape), video, CONTENT)
    assert flat_key != curved_key                                # Krümmung gehört zum Cache-Schlüssel
