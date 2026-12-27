"""Gebogene Fläche, Drehen und Kippen im Studio."""

import math
import time

import numpy as np
import pytest

pytest.importorskip("cv2")
Image = pytest.importorskip("PIL.Image")

from PyQt6.QtCore import QPointF, Qt  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402
from qt_splash import load_project, project_path, save_project  # noqa: E402

from splash_studio.bake import Look, TextSpec  # noqa: E402
from splash_studio.bake.settings import with_settings  # noqa: E402
from splash_studio.gui.window import MainWindow  # noqa: E402
from splash_studio.bake.surface import SurfaceShape, estimate_shape, frame_warp, metric_aspect  # noqa: E402
from test_bake_curved import CURVATURE, POSES, curved_video  # noqa: E402
from test_surface import FOCAL, FRAME, SIZE, Scene  # noqa: E402


@pytest.fixture
def window(qtbot, tmp_path):
    win = MainWindow(assets_dir=tmp_path)
    qtbot.addWidget(win)
    win.resize(1300, 850)
    win.show()
    qtbot.waitExposed(win)
    return win


@pytest.fixture
def plate(tmp_path):
    video, project = curved_video(tmp_path / "curved.webp")
    save_project(with_settings(project, TextSpec(), Look(technique="print", color="#20140a")), project_path(video))
    return video


def _open(win, path):
    win.open_media(path)
    deadline = time.monotonic() + 20
    while win.model.media_path != path and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert win.model.media_path == path


def test_curvature_field_changes_the_surface(qtbot, window, plate):
    _open(window, plate)
    version = window.model.surface_version
    assert not window.model.shape.curved
    window.curvature_spin.setValue(round(CURVATURE))
    assert window.model.shape.curvature == round(CURVATURE)
    assert window.model.surface_version > version                 # Analyse läuft neu
    assert window.model.dirty
    aspect, focal = window.model.geometry()
    assert focal == pytest.approx(FOCAL, rel=0.08)
    assert aspect == pytest.approx(SIZE[0] / SIZE[1], rel=0.06)
    assert "gebogen" in window.shape_label.text()


def test_curved_mapping_matches_the_plate(qtbot, window, plate):
    _open(window, plate)
    window.curvature_spin.setValue(CURVATURE)
    model = window.model
    scene = Scene(pitch=-0.55, yaw=0.30)                          # Pose von Frame 0
    u, v = np.meshgrid(np.linspace(0, 1, 5), np.linspace(0, 1, 5))
    got = model.uv_to_image(0, np.stack([u, v], axis=-1))
    assert np.abs(got - scene.image(u, v)).max() < 1.5            # Brennweite geschätzt, nicht exakt
    back = model.image_to_uv(0, tuple(got[2, 2]))
    assert back == pytest.approx((0.5, 0.5), abs=1e-3)
    assert model.image_to_uv(0, (2.0, 2.0)) is None               # neben dem Schild
    flat_window_outline = window.view.outline(0, 0, 1, 1)
    assert flat_window_outline is not None and flat_window_outline.count() == 96


def test_shape_rotation_and_tilt_are_saved(qtbot, window, plate, tmp_path):
    _open(window, plate)
    window.curvature_spin.setValue(90)
    window.focal_spin.setValue(1000)
    window.tabs.setCurrentWidget(window.look_panel)
    assert window.wait_for_preview(60_000)
    panel = window.look_panel
    panel.rotation.setValue(-4)
    panel.tilt.setValue(20)
    assert window._analysis.shape.curvature == 90 and window._analysis.focal == 1000
    assert window.save()
    project = load_project(project_path(plate))
    assert project.sections["shape"] == {"curvature": 90.0, "focal": 1000.0}
    assert (project.sections["text"]["rotation"], project.sections["text"]["tilt"]) == (-4.0, 20.0)

    other = MainWindow(assets_dir=tmp_path)
    qtbot.addWidget(other)
    _open(other, plate)
    assert other.curvature_spin.value() == 90 and other.focal_spin.value() == 1000
    assert other.look_panel.rotation.value() == -4 and other.look_panel.tilt.value() == 20


def test_flat_again_removes_the_shape(qtbot, window, plate):
    _open(window, plate)
    window.curvature_spin.setValue(60)
    window.curvature_spin.setValue(0)
    assert "shape" not in window.model.sections
    assert "flach" in window.shape_label.text()


def plate_frames(curvature, poses, noise=3):
    """Helles Schild mit sichtbaren Kanten um einen Sockel, dazu die wahren Ecken."""
    rng = np.random.default_rng(1)
    ys, xs = np.mgrid[0:FRAME[1], 0:FRAME[0]].astype(float)
    images, quads = [], []
    for pitch, yaw in poses:
        quad = Scene(pitch=pitch, yaw=yaw).quad()
        shape = SurfaceShape(curvature)
        size = (shape.unrolled_aspect(metric_aspect([quad], FOCAL, FRAME)) * 100, 100.0)
        canvas = frame_warp(quad, size, shape, focal=FOCAL, frame_size=FRAME).inverse(np.stack([xs, ys], axis=-1))
        on = (canvas[..., 0] >= 0) & (canvas[..., 0] <= size[0]) & (canvas[..., 1] >= 0) & (canvas[..., 1] <= 100)
        images.append(np.clip(np.where(on, 170, 42) + rng.normal(0, noise, on.shape), 0, 255).astype(np.uint8))
        quads.append(quad)
    return images, np.array(quads)


def true_bow(curvature, quad):
    return frame_warp(quad, (250, 100), SurfaceShape(curvature), focal=FOCAL, frame_size=FRAME).bow


def test_shape_is_suggested_after_the_first_corners(qtbot, window, tmp_path):
    poses = [(-0.55 + 0.004 * i, 0.30 - 0.004 * i) for i in range(12)]
    images, quads = plate_frames(100, poses)
    path = tmp_path / "edges.webp"
    pil = [Image.fromarray(i).convert("RGBA") for i in images]
    pil[0].save(path, save_all=True, append_images=pil[1:], duration=40, loop=0, lossless=True)
    _open(window, path)

    def click(quad):
        for p in quad:
            qtbot.mouseClick(window.view, Qt.MouseButton.LeftButton, pos=window.view.to_view(p).toPoint())

    click(quads[0][::-1])                                           # gegen den Uhrzeigersinn
    assert window.wait_for_curvature()
    shape = window.model.shape
    assert shape.curvature > 0
    assert shape.bow_at(0) == pytest.approx(true_bow(100, quads[0]), abs=0.02)
    window.curvature_spin.setValue(0)                               # von Hand: bleibt so
    window.start_new_quad()
    click(quads[0])
    assert window.wait_for_curvature() and not window.model.shape.curved


@pytest.mark.parametrize("handle", [0, 1])
@pytest.mark.parametrize("offset", [30, -30])
def test_bow_can_be_dragged_in_the_image(qtbot, window, plate, handle, offset):
    _open(window, plate)
    model, view = window.model, window.view
    keys = dict(model.keyframes)
    start = view.bend_points()[handle].toPoint()
    goal = start + QPointF(0, offset).toPoint()
    qtbot.mousePress(view, Qt.MouseButton.LeftButton, pos=start)
    qtbot.mouseMove(view, pos=goal)
    qtbot.mouseRelease(view, Qt.MouseButton.LeftButton, pos=goal)
    shape = model.shape
    assert shape.curvature > 0 and np.sign(shape.bow_at(0)) == -np.sign(offset)
    assert view.bend_points()[handle].y() == pytest.approx(goal.y(), abs=8)
    assert model.keyframes == keys
    window.curvature_spin.setValue(shape.curvature + 20)            # Grad ändern lässt den Bogen stehen
    assert model.shape.bow == shape.bow
    model.set_shape(SurfaceShape(80, bow=((0, 0.05), (5, 0.10))))
    model.set_bow(0, 0.08, derive=False)
    assert model.shape.bow == ((0, 0.08), (5, 0.13))                # übrige Frames wandern mit
    assert window.save()
    assert SurfaceShape.from_dict(load_project(project_path(plate)).sections["shape"]) == model.shape


@pytest.mark.parametrize("true", [100, 60, 0, -80])
def test_estimate_shape(true):
    images, quads = plate_frames(true, POSES)
    aspect = metric_aspect(quads, FOCAL, FRAME)
    rng = np.random.default_rng(2)
    for jitter in (0.0, 1.0):                                       # ungenau geklickt
        moved = quads + rng.normal(0, jitter, (1, 4, 2))
        shape = estimate_shape(images, moved, range(len(images)), FRAME, focal=FOCAL, aspect=aspect)
        if true == 0:
            assert not shape.curved or max(abs(b) for _, b in shape.bow) < 0.02
            continue
        if true < 0:                                                # hohl wird als gewölbt genähert: Richtung stimmt
            assert all(np.sign(shape.bow_at(i)) == np.sign(true_bow(true, q)) for i, q in enumerate(quads))
            continue
        for i, quad in enumerate(quads):
            assert shape.bow_at(i) == pytest.approx(true_bow(true, quad), abs=0.025)
        if not jitter:
            assert shape.curvature == pytest.approx(abs(true), abs=15)
    noise = [rng.integers(0, 255, image.shape).astype(np.uint8) for image in images]
    assert estimate_shape(noise, quads, range(len(images)), FRAME, focal=FOCAL, aspect=aspect) is None


@pytest.mark.parametrize("bow", [0.08, 0.0, -0.08])
def test_given_bow_is_exact_and_invertible(bow):
    quad = Scene().quad()
    warp = frame_warp(quad, (250, 100), SurfaceShape(100), focal=FOCAL, frame_size=FRAME, bow=bow)
    corners = warp.forward(np.array([(0, 0), (250, 0), (250, 100), (0, 100)], float))
    assert np.allclose(corners, quad, atol=0.01)
    across = quad[[1, 2]].mean(axis=0) - quad[[0, 3]].mean(axis=0)
    flat = frame_warp(quad, (250, 100), SurfaceShape(100), focal=FOCAL, frame_size=FRAME, bow=0.0)
    lift = (warp.forward(np.array([125.0, 50])) - flat.forward(np.array([125.0, 50])))[1]
    assert lift == pytest.approx(-bow * np.hypot(*across), abs=3)
    pts = np.array([(20.0, 10.0), (125.0, 50.0), (230.0, 90.0)])
    assert np.allclose(warp.inverse(warp.forward(pts)), pts, atol=1e-3)
