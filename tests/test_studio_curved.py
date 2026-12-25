"""Gebogene Fläche, Drehen und Kippen im Studio."""

import math
import time

import numpy as np
import pytest

pytest.importorskip("cv2")
pytest.importorskip("PIL.Image")

from PyQt6.QtWidgets import QApplication  # noqa: E402
from qt_splash import load_project, project_path, save_project  # noqa: E402

from splash_studio.bake import Look, TextSpec  # noqa: E402
from splash_studio.bake.settings import with_settings  # noqa: E402
from splash_studio.gui.window import MainWindow  # noqa: E402
from test_bake_curved import CURVATURE, curved_video  # noqa: E402
from test_surface import FOCAL, SIZE, Scene  # noqa: E402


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
