"""SplashScreenStudio als eigenständiges Programm: Bibliothek, Schritt „Video“, Einstellungen, Aussehen."""

import time

import pytest

Image = pytest.importorskip("PIL.Image")
pytest.importorskip("cv2")

from PyQt6.QtGui import QPalette  # noqa: E402
from PyQt6.QtWidgets import QApplication  # noqa: E402

from splash_studio.gui.settings import StudioSettings  # noqa: E402
from splash_studio.gui.theme import ACCENT, dark_palette  # noqa: E402
from splash_studio.gui.window import MainWindow  # noqa: E402


def _window(qtbot, assets_dir, *, size=(1300, 850), **kwargs) -> MainWindow:
    win = MainWindow(assets_dir=assets_dir, **kwargs)
    qtbot.addWidget(win)
    if size is not None:
        win.resize(*size)
    win.show()
    qtbot.waitExposed(win)
    return win


def _wait(condition, seconds: float = 30) -> bool:
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    return condition()


@pytest.fixture
def frames(tmp_path):
    """PNG-Sequenz wie aus dem Renderer: ein Rechteck, das wandert."""
    folder = tmp_path / "pngraw"
    folder.mkdir()
    for i in range(6):
        image = Image.new("RGBA", (96, 64), (20, 20, 25, 255))
        for x in range(20 + 3 * i, 60 + 3 * i):
            for y in range(20, 44):
                image.putpixel((x, y), (205, 165, 80, 255))
        image.save(folder / f"render_{i:04d}.png")
    return folder


def test_dark_palette_uses_the_accent():
    palette = dark_palette()
    assert palette.color(QPalette.ColorRole.Highlight).name() == ACCENT
    assert palette.color(QPalette.ColorRole.Window).lightness() < 50


def test_empty_library_starts_with_the_video_step(qtbot, tmp_path):
    win = _window(qtbot, tmp_path / "leer")
    assert win.library == []
    assert win.tabs.currentWidget() is win.video_panel
    assert [win.tabs.tabText(i) for i in range(win.tabs.count())] == ["Video", "Fläche", "Text & Look", "Splash"]


def test_video_step_converts_and_opens_the_result(qtbot, tmp_path, frames, dialogs):
    win = _window(qtbot, tmp_path / "leer")
    target = tmp_path / "program" / "assets" / "splashvid" / "clip.webp"
    panel = win.video_panel
    panel.set_source(frames)
    panel.set_target(target)
    panel.method_spin.setValue(0)
    panel._start_conversion()
    assert _wait(lambda: win.model.media_path == target)
    assert win.model.frame_count == 6
    assert target.parent in win.library                          # Zielordner kommt in die Bibliothek
    assert win.tabs.currentWidget() is win.surface_panel          # weiter mit der Fläche
    assert "Video fertig" in win.last_status or "clip.webp" in win.last_status
    assert dialogs.calls == []                                    # im Studio keine Meldung zwischendurch


def test_library_is_remembered(qtbot, tmp_path, frames):
    first_folder, second_folder = tmp_path / "a", tmp_path / "b"
    for folder in (first_folder, second_folder):
        folder.mkdir()
        Image.new("RGBA", (40, 30), (200, 0, 0, 255)).save(folder / f"bild_{folder.name}.png")
    win = _window(qtbot, first_folder)
    win.add_library_folder(second_folder)
    assert win.media_list.count() == 2
    labels = sorted(win.media_list.item(i).text() for i in range(win.media_list.count()))
    assert labels == ["a/bild_a.png", "b/bild_b.png"]
    assert StudioSettings().library_folders() == [first_folder, second_folder]

    other = _window(qtbot, tmp_path / "egal")                     # gemerkte Ordner statt Vorgabe
    assert other.library == [first_folder, second_folder]
    other.media_list.setCurrentRow(0)
    other.remove_library_folder()
    assert other.library == [second_folder]
    assert first_folder.exists()                                  # Dateien bleiben


def test_window_size_is_remembered(qtbot, tmp_path):
    win = _window(qtbot, tmp_path)
    win.close()
    settings = StudioSettings()
    assert settings.blob("geometry") is not None and settings.blob("splitter") is not None
    again = _window(qtbot, tmp_path, size=None)                   # stellt beides wieder her, ohne Fehler
    assert again.isVisible()


def test_status_line_shows_long_messages(qtbot, tmp_path):
    win = _window(qtbot, tmp_path)
    win.show_status("Fläche verfolgt in 0,1 s · alles sicher")
    assert win.status.text() == "Fläche verfolgt in 0,1 s · alles sicher"
    win.show_status("Achtung", level="warning")
    assert win.status.level() == "warning"
