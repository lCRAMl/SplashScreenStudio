"""Verdeckte Ecken: Bilderrahmen hinter einer Person, die sich eigenständig bewegt."""

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
pytest.importorskip("scipy")

from PyQt6.QtCore import QPoint  # noqa: E402
from PyQt6.QtGui import QCursor  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from splash_studio import tracking as core  # noqa: E402
from splash_studio.gui.model import StudioModel  # noqa: E402
from splash_studio.gui.window import MainWindow  # noqa: E402

SIZE = (480, 360)


def picture_video(n=40, *, detail=True, both=False, zoom=0.25):
    """Gerahmtes Bild, Kamera schwenkt und zoomt; eine gemusterte Schulter verdeckt immer Ecke 3 (``both``: auch 4)."""
    rng = np.random.default_rng(5)
    art = np.full((200, 300), 140, np.float32)
    if detail:
        art = cv2.GaussianBlur(rng.integers(0, 255, art.shape).astype(np.float32), (0, 0), 3)
        art = np.clip((art - 127) * 4 + 127, 20, 235)
    cv2.rectangle(art, (0, 0), (299, 199), 235, 14)
    cv2.rectangle(art, (7, 7), (292, 192), 40, 2)
    cloth = np.clip((cv2.GaussianBlur(rng.integers(0, 255, (400, 600)).astype(np.float32), (0, 0), 2) - 127) * 5 + 90, 0, 255)
    wall = np.tile(np.linspace(90, 130, SIZE[0], dtype=np.float32), (SIZE[1], 1))
    source = np.float32([(0, 0), (299, 0), (299, 199), (0, 199)])
    frames, truth = [], []
    for i in range(n):
        t = i / (n - 1)
        scale = 0.9 + zoom * t
        center = np.array([220 + 30 * t, 160 - 12 * t])
        tilt = 0.06 + 0.06 * t
        corners = np.array([(-150, -100), (150, -100 * (1 - tilt)), (150, 100 * (1 - tilt)), (-150, 100)]) * scale + center
        warp = cv2.getPerspectiveTransform(source, np.float32(corners))
        frame = np.where(cv2.warpPerspective(np.ones_like(art), warp, SIZE) > 0.5, cv2.warpPerspective(art, warp, SIZE), wall)
        # Die Person schwankt unabhängig von der Kamera
        sway = np.array([14 * np.sin(5 * t), 8 * np.sin(8 * t)])
        shoulder = np.zeros(frame.shape, np.uint8)
        x, y = (corners[2] + (25, 45) + sway).astype(int)
        cv2.ellipse(shoulder, (int(x), int(y)), (95, 85), 0, 0, 360, 1, -1)
        if both:
            x, y = (corners[3] + (-10, 40) + sway).astype(int)
            cv2.ellipse(shoulder, (int(x), int(y)), (70, 70), 0, 0, 360, 1, -1)
        moved = np.roll(cloth, tuple(int(v) for v in sway[::-1]), axis=(0, 1))[:SIZE[1], :SIZE[0]]
        frame = np.where(shoulder > 0, moved, frame) + rng.normal(0, 1.5, frame.shape)
        frames.append(np.clip(frame, 0, 255).astype(np.uint8))
        truth.append(corners)
    return frames, np.array(truth)


def _error(quads, truth, corner):
    return np.linalg.norm(quads[:, corner] - truth[:, corner], axis=1).max()


def test_marked_corner_follows_the_picture_not_the_person():
    frames, truth = picture_video()
    plain = core.track_corners(frames, {0: truth[0]})
    assert _error(plain.quads, truth, 2) > 5                     # ohne Markierung läuft sie mit der Schulter
    result = core.track_corners(frames, {0: truth[0]}, hidden={2})
    assert max(_error(result.quads, truth, c) for c in range(4)) < 1.0
    assert result.confidence.min() > core.LOW_CONFIDENCE


def test_two_hidden_corners():
    frames, truth = picture_video(both=True)
    result = core.track_corners(frames, {20: truth[20]}, hidden={2, 3})
    assert max(_error(result.quads, truth, c) for c in range(4)) < 2.0


def test_plain_picture_falls_back_to_the_three_corners():
    frames, truth = picture_video(detail=False)
    result = core.track_corners(frames, {0: truth[0], 39: truth[39]}, hidden={2})
    assert max(_error(result.quads, truth, c) for c in range(4)) < 3.0
    assert np.array_equal(result.quads[39], truth[39])


def test_picture_gone_is_reported_as_unsure():
    frames, truth = picture_video(n=12)
    frames[6:] = [np.full_like(frames[0], 100) for _ in frames[6:]]
    result = core.track_corners(frames, {0: truth[0]}, hidden={2})
    assert result.confidence[:6].min() > core.LOW_CONFIDENCE and result.confidence[7:].max() < core.LOW_CONFIDENCE
    assert np.isfinite(result.quads).all()


def _stack(frames):
    from PyQt6.QtGui import QImage

    shown = [QImage(f.tobytes(), SIZE[0], SIZE[1], SIZE[0], QImage.Format.Format_Grayscale8).copy() for f in frames]
    return core.FrameStack(SIZE, shown, frames, [33] * len(frames))


def test_marks_are_saved_and_turn_with_the_surface(qapp, tmp_path):  # noqa: ARG001
    frames, truth = picture_video(n=4)
    model = StudioModel()
    model.load(_stack(frames), tmp_path / "v.webp")
    model.set_keyframe(0, truth[0])
    model.set_hidden(2, True)
    model.set_result(core.track_corners(frames, model.keyframes, hidden=model.hidden))
    project = model.to_project()
    marked = model.quad(0)[2].copy()
    model.turn_surface()
    (corner,) = model.hidden
    assert np.allclose(model.quad(0)[corner], marked)
    other = StudioModel()
    other.load(_stack(frames), tmp_path / "v.webp")
    other.restore(project)
    assert other.hidden == {2} and not other.dirty
    other.clear_keyframes()
    assert not other.hidden


def test_marking_in_the_studio(qtbot, tmp_path, monkeypatch):
    frames, truth = picture_video(n=10)
    win = MainWindow(assets_dir=tmp_path / "leer", work_dir=tmp_path / "work")
    qtbot.addWidget(win)
    win.resize(1300, 850)
    win.show()
    win._on_loaded(tmp_path / "v.webp", _stack(frames))
    win.model.set_keyframe(0, truth[0])
    assert win.wait_for_tracking()
    spot = win.view.to_view(win.model.quad(0)[2]).toPoint()
    monkeypatch.setattr(QCursor, "pos", staticmethod(lambda: win.view.mapToGlobal(spot)))
    win.toggle_hidden_corner()
    assert win.model.hidden == {2} and win.hidden_checks[2].isChecked()
    assert win.wait_for_tracking()
    QApplication.processEvents()
    assert _error(win.model.result.quads, truth, 2) < 1.0
    assert not win.view.grab().isNull()
    win.hidden_checks[2].setChecked(False)
    assert not win.model.hidden
    monkeypatch.setattr(QCursor, "pos", staticmethod(lambda: win.view.mapToGlobal(QPoint(2, 2))))
    win.toggle_hidden_corner()
    assert not win.model.hidden and "Maus auf eine Ecke" in win.last_status
    win.model.dirty = False


def test_full_size_video():
    """In Originalgröße sind die Details größer als der Ausschnitt um eine Ecke."""
    frames, truth = picture_video()
    large = [cv2.resize(f, None, fx=3.4, fy=3.4, interpolation=cv2.INTER_CUBIC) for f in frames]
    truth = (truth + 0.5) * 3.4 - 0.5
    result = core.track_corners(large, {0: truth[0]}, hidden={2})
    assert _error(result.quads, truth, 2) < 3.4
    assert result.confidence.min() > core.LOW_CONFIDENCE


@pytest.mark.parametrize("zoom", [1, 3.4])
def test_guessed_perspective_is_not_called_safe(zoom):
    """Ohne Details und mit kippender Fläche kann die vierte Ecke falsch sein – dann muss es rot werden."""
    frames, truth = picture_video(n=100, detail=False)
    frames = [cv2.resize(f, None, fx=zoom, fy=zoom, interpolation=cv2.INTER_CUBIC) for f in frames]
    truth = (truth + 0.5) * zoom - 0.5
    result = core.track_corners(frames, {0: truth[0]}, hidden={2})
    wrong = np.linalg.norm(result.quads[:, 2] - truth[:, 2], axis=1) > 6 * zoom
    assert wrong.any() and (result.confidence[wrong].min(axis=1) < core.LOW_CONFIDENCE).all()


def test_three_corners_are_enough_when_nothing_tilts():
    frames, truth = picture_video(detail=False)
    still = [np.roll(frames[0], i, axis=1) for i in range(12)]
    moved = np.array([truth[0] + (i, 0) for i in range(12)])
    result = core.track_corners(still, {0: moved[0]}, hidden={2})
    assert _error(result.quads, moved, 2) < 0.5 and result.confidence.min() > core.LOW_CONFIDENCE
