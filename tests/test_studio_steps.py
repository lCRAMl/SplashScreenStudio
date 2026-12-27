"""Vier Schritte, Ziehfelder, Galerie, Griffe im Bild und Export aus dem Studio."""

import time
from dataclasses import replace

import numpy as np
import pytest

pytest.importorskip("cv2")
pytest.importorskip("scipy")
Image = pytest.importorskip("PIL.Image")

from PyQt6.QtCore import QPoint, Qt  # noqa: E402
from PyQt6.QtTest import QTest  # noqa: E402
from PyQt6.QtWidgets import QApplication, QFileDialog  # noqa: E402

from qt_splash import SplashProject, load_project, project_path, save_project  # noqa: E402
from splash_studio.bake import Look, TextSpec  # noqa: E402
from splash_studio.bake.fonts import FONTS  # noqa: E402
from splash_studio.bake.settings import with_settings  # noqa: E402
from splash_studio.gui import controls  # noqa: E402
from splash_studio.gui.steps import DONE, OPEN  # noqa: E402
from splash_studio.gui.window import MainWindow  # noqa: E402
from test_bake import make_video  # noqa: E402

NONE, SHIFT, CTRL = (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.ControlModifier)


@pytest.fixture
def window(qtbot, tmp_path):
    win = MainWindow(assets_dir=tmp_path / "leer", work_dir=tmp_path / "work")
    qtbot.addWidget(win)
    win.resize(1300, 850)
    win.show()
    qtbot.waitExposed(win)
    return win


@pytest.fixture
def sequence(tmp_path):
    """PNG-Ordner und das passende Projekt (noch nicht gespeichert)."""
    video, project, _ = make_video(tmp_path / "quelle.webp", n=6, logo=True)
    folder = tmp_path / "pngraw"
    folder.mkdir()
    with Image.open(video) as image:
        for i in range(6):
            image.seek(i)
            image.convert("RGBA").save(folder / f"f_{i:03d}.png")
    return folder, replace(project, media=folder.name)


def _wait(condition, seconds=20):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert condition()


def _open(win, path):
    win.open_media(path)
    _wait(lambda: win.model.media_path == path)


def _states(win):
    return [step.state for step in win.step_bar.steps]


# --- Ziehfelder --------------------------------------------------------------------

def test_dragging_changes_the_value(qtbot):
    field = controls.DoubleSpinBox()
    qtbot.addWidget(field)
    field.resize(200, 28)
    field.setRange(0, 10)
    field.setDecimals(2)
    field.setSingleStep(0.1)
    field.setDefault(5)
    field.setValue(5)
    seen = []
    field.valueChanged.connect(seen.append)
    field.begin_drag(100)
    field.drag_to(140, NONE)
    normal = field.value() - 5
    field.end_drag()
    assert normal > 0 and seen
    field.reset()
    assert field.value() == 5
    for modifier, compare in ((SHIFT, lambda d: 0 < d < normal), (CTRL, lambda d: d > normal)):
        field.begin_drag(100)
        field.drag_to(140, modifier)
        assert compare(field.value() - 5)
        field.end_drag()
        field.reset()
    field.begin_drag(100)
    field.drag_to(-5000, NONE)
    assert field.value() == 0                                    # bleibt im Bereich


def test_clicking_a_field_allows_typing(qtbot):
    field = controls.SpinBox()
    qtbot.addWidget(field)
    field.setRange(0, 200)
    field.setSuffix(" px")
    field.resize(160, 28)
    field.show()
    QTest.mouseClick(field, Qt.MouseButton.LeftButton, pos=QPoint(80, 14))
    editor = field._editor
    QTest.keyClicks(editor, "77")
    QTest.keyClick(editor, Qt.Key.Key_Return)
    assert field.value() == 77 and field.text() == "77 px"


# --- Schritte ----------------------------------------------------------------------

def test_steps_show_what_is_missing(qtbot, window, sequence):
    assert window.tabs.currentWidget() is window.source_panel
    assert _states(window) == [OPEN] * 4
    folder, project = sequence
    _open(window, folder)
    assert window.tabs.currentWidget() is window.surface_panel     # PNGs gehen ohne Umwandeln weiter
    assert _states(window) == [DONE, OPEN, OPEN, OPEN]
    assert "vier Ecken" in window.step_bar.steps[1].hint
    window.next_btn.click()
    assert window.tabs.currentWidget() is window.look_panel
    assert window.look_panel.notice.isVisible()
    assert "vier Ecken" in window.look_panel.notice_label.text()
    window.look_panel.surface_requested.emit()
    assert window.tabs.currentWidget() is window.surface_panel
    window.model.set_keyframe(0, np.array(project.surface.quads[0]) * project.source_size)
    assert window.wait_for_tracking()
    assert _states(window)[1] == DONE
    window.step_bar.steps[2].click()
    assert window.wait_for_preview()
    assert not window.look_panel.notice.isVisible()
    assert _states(window)[2] == DONE


def test_surface_cannot_be_changed_in_the_text_step(qtbot, window, sequence):
    folder, project = sequence
    save_project(project, project_path(folder))
    _open(window, folder)
    window.go_to_step(2)
    before = window.model.quad(0).copy()
    corner = window.view.to_view(before[0])
    assert window.view.corner_at(corner) is None and window.view.bend_points() is None


# --- Technik und Schrift -----------------------------------------------------------

def test_gallery_shows_all_techniques_on_the_own_surface(qtbot, window, sequence):
    folder, project = sequence
    save_project(project, project_path(folder))
    _open(window, folder)
    window.go_to_step(2)
    assert window.wait_for_preview()
    gallery, panel = window.look_panel.gallery, window.look_panel
    assert gallery.group == "suggested" and gallery.ids()[0] == window._suggestions.ranking[0]
    _wait(lambda: len(gallery._icons) == panel.technique.count())
    gallery.show_group("all")
    assert len(gallery.ids()) == panel.technique.count()
    gallery.chosen.emit("neon")
    assert panel.look().technique == "neon" == window.model.sections["look"]["technique"]
    assert panel.font_combo.currentData() == "pacifico"
    assert not panel._look_form.isRowVisible(panel.light_from) and panel._look_form.isRowVisible(panel.effect_size)
    panel.font_combo.setCurrentIndex(panel.font_combo.findData("caveat"))
    gallery.chosen.emit("gold")
    assert panel.font_combo.currentData() == "caveat"              # selbst gewählte Schrift bleibt
    assert panel._look_form.isRowVisible(panel.light_from)


def test_own_font_asks_only_once(window, monkeypatch):
    combo, answers, calls = window.look_panel.font_combo, [str(FONTS["caveat"].path), ""], []

    def dialog(*args, **kwargs):
        calls.append(1)
        return answers[len(calls) - 1], ""

    monkeypatch.setattr(QFileDialog, "getOpenFileName", staticmethod(dialog))
    combo.setCurrentIndex(combo.count() - 1)
    assert len(calls) == 1 and window.look_panel.spec().font == answers[0]
    combo.setCurrentIndex(combo.count() - 1)                       # abgebrochen: vorherige Schrift bleibt
    assert len(calls) == 2 and window.look_panel.spec().font == answers[0]


def test_handles_in_the_image_change_the_text(qtbot, window, sequence):
    folder, project = sequence
    save_project(with_settings(project, TextSpec(area=(0.2, 0.2, 0.8, 0.8)), Look(technique="engrave")), project_path(folder))
    _open(window, folder)
    window.go_to_step(2)
    assert window.wait_for_preview()
    view, panel = window.view, window.look_panel

    def drag(start, delta, modifier=NONE):
        end = start + delta
        QTest.mousePress(view, Qt.MouseButton.LeftButton, modifier, start)
        for pos in (start + delta / 2, end):
            QTest.mouseMove(view, pos)
            QApplication.processEvents()
        QTest.mouseRelease(view, Qt.MouseButton.LeftButton, modifier, end)

    assert set(view.look_handles()) == {"rotation", "size", "light"}
    drag(view.look_handles()["rotation"].toPoint(), QPoint(60, 15))
    assert 10 < panel.rotation.value() < 80                         # im Uhrzeigersinn
    panel.rotation.setValue(0)
    assert window.wait_for_preview()
    size = panel.max_size.value()
    handle, center = view.look_handles()["size"].toPoint(), view._zone_frame()[0]
    drag(handle, QPoint(int((center[0] - handle.x()) * 0.4), int((center[1] - handle.y()) * 0.4)))
    assert panel.max_size.value() < size
    light = panel.light_from.value()
    drag(view.look_handles()["light"].toPoint(), QPoint(70, 40))
    assert panel.light_from.value() != light
    area = panel.spec().area
    middle = QPoint(int(center[0]), int(center[1]))
    drag(middle, QPoint(25, 0))
    moved = panel.spec().area
    assert moved[0] > area[0] and moved[2] - moved[0] == pytest.approx(area[2] - area[0], abs=0.003)
    assert window.model.sections["text"]["area"] == pytest.approx(list(moved))


# --- Projekt -----------------------------------------------------------------------

def _foreign(project, folder, **changes):
    surface = replace(project.surface, frame_count=3, quads=project.surface.quads[:3])
    old = replace(with_settings(project, TextSpec(font="caveat"), Look(technique="chalk")), surface=surface, **changes)
    save_project(old, project_path(folder))
    return project_path(folder).read_bytes()


def test_text_and_look_survive_a_new_rendering(window, sequence, dialogs):
    folder, project = sequence
    old = _foreign(project, folder)
    dialogs.answer = "adopt"
    _open(window, folder)
    assert "3 Frames" in dialogs.texts("warning")[0]
    assert window.model.keyframes == {} and window.look_panel.look().technique == "chalk"
    window.model.set_keyframe(0, np.array(project.surface.quads[0]) * project.source_size)
    assert window.save()
    assert (folder.parent / "pngraw.splash.json.alt1").read_bytes() == old
    assert load_project(project_path(folder)).frame_count == 6
    assert window.save() and not (folder.parent / "pngraw.splash.json.alt2").exists()


def test_starting_over_ignores_the_old_project(window, sequence, dialogs):
    folder, project = sequence
    _foreign(project, folder)
    dialogs.answer = "new"
    _open(window, folder)
    assert "look" not in window.model.sections and not window.model.dirty


def test_same_picture_in_another_size_is_scaled(window, sequence, dialogs):
    folder, project = sequence
    project.sections["shape"] = {"curvature": 60.0, "focal": 800.0}
    save_project(replace(project, source_size=(640, 480)), project_path(folder))
    _open(window, folder)
    assert dialogs.calls == []
    assert window.model.quad(0) == pytest.approx(np.array(project.surface.quads[0]) * (320, 240), abs=0.01)
    assert window.model.shape.focal == 400 and window.model.dirty


def test_splash_settings_are_part_of_the_project(qtbot, window, sequence, tmp_path):
    folder, project = sequence
    save_project(project, project_path(folder))
    _open(window, folder)
    assert not window.model.dirty
    window.splash_panel.loop_count.setValue(3)
    window.splash_panel.alignment.setCurrentIndex(4)
    window.splash_panel.pos_x.setValue(0.25)
    assert window.model.dirty and window.save()
    other = MainWindow(assets_dir=tmp_path / "leer", work_dir=tmp_path / "work")
    qtbot.addWidget(other)
    other.show()
    _open(other, folder)
    assert other.splash_panel.current_config() == window.splash_panel.current_config()
    assert other.splash_panel.loop_count.value() == 3 and not other.model.dirty


# --- Fertigstellen -----------------------------------------------------------------

def test_export_from_the_studio(window, sequence, tmp_path, dialogs):
    folder, project = sequence
    save_project(with_settings(project, TextSpec(), Look(technique="plain")), project_path(folder))
    _open(window, folder)
    window.go_to_step(3)
    panel, out = window.export_panel, tmp_path / "programm"
    assert panel.options_box.isVisible() and "WebP" in panel.video_info.text()
    window.export()
    assert "Zielordner fehlt" in panel.result_label.text()
    panel.folder_edit.setText(str(out))
    panel.name_edit.setText("splash")
    panel.method_spin.setValue(0)
    assert "splash.webp, splash.splash.json" in panel.files_label.text()
    window.export()
    assert window.wait_for_export()
    QApplication.processEvents()
    assert sorted(p.name for p in out.iterdir()) == ["splash.splash.json", "splash.webp"]
    assert load_project(out / "splash.splash.json").sections["look"]["technique"] == "plain"
    assert panel.open_btn.isVisible() and _states(window) == [DONE] * 4
    stamp = (out / "splash.webp").stat().st_mtime_ns
    dialogs.answer = "no"
    window.export()                                                # überschreibt nicht ungefragt
    assert not window.export_running() and (out / "splash.webp").stat().st_mtime_ns == stamp
    assert "überschreiben" in dialogs.texts()[-1]


def test_export_says_what_is_missing(window, sequence, tmp_path, dialogs):
    folder, project = sequence
    _open(window, folder)
    window.export_panel.folder_edit.setText(str(tmp_path / "out"))
    window.go_to_step(3)
    window.export()
    assert "Fläche" in dialogs.texts("warning")[-1] and window.tabs.currentIndex() == 1
    window.export_panel.method_spin.setValue(0)
    window.export(True)                                            # nur das Video geht immer
    assert window.wait_for_export()
    assert [p.name for p in (tmp_path / "out").iterdir()] == ["pngraw.webp"]
