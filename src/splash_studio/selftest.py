"""``--self-test DATEI``: läuft die gebaute EXE vollständig?

PyInstaller vergisst leicht etwas, das man erst beim Benutzen merkt (Schriften, Codecs,
nachgeladene Module). ``AUTOBUILD.py`` startet die EXE deshalb einmal damit und liest den Bericht.
"""

from __future__ import annotations

import tempfile
import traceback
from pathlib import Path


def _run(folder: Path) -> list[str]:
    import cv2
    import numpy as np
    from PIL import Image, ImageFont
    from PyQt6.QtCore import QSettings, Qt
    from PyQt6.QtGui import QIcon, QImageReader
    from qt_splash import SplashProject, SurfaceTrack, load_overlay, save_project

    from splash_studio import tracking
    from splash_studio.bake import Look, TextContent, TextSpec
    from splash_studio.bake.fonts import FONT_DIR
    from splash_studio.bake.settings import with_settings
    from splash_studio.build_info import ICON_FILE
    from splash_studio.export import export
    from splash_studio.gui.settings import StudioSettings
    from splash_studio.gui.window import MainWindow

    passed = []
    fonts = sorted(FONT_DIR.rglob("*.ttf"))
    assert len(fonts) >= 9, f"nur {len(fonts)} Schriften in {FONT_DIR}"
    for font in fonts:
        ImageFont.truetype(str(font), 20)
    passed.append(f"{len(fonts)} Schriften")
    assert not QIcon(str(ICON_FILE)).isNull() and QImageReader(str(ICON_FILE)).canRead(), "Icon fehlt"
    passed.append("Icon")

    size, count = (320, 220), 12
    clip = folder / "probe ä.mp4"
    writer = cv2.VideoWriter(str(clip), cv2.CAP_FFMPEG, cv2.VideoWriter_fourcc(*"mp4v"), 30, size)
    assert writer.isOpened(), "FFmpeg für MP4 fehlt"
    noise = np.random.default_rng(3).normal(0, 8, (120, 220, 1))
    for _ in range(count):
        frame = np.full((size[1], size[0], 3), 45, np.float32)
        frame[45:165, 40:260] = np.float32((80, 165, 205)) + noise
        writer.write(np.clip(frame, 0, 255).astype(np.uint8))
    writer.release()
    stack = tracking.load_frames(clip)
    assert len(stack) == count, f"MP4: {len(stack)} statt {count} Frames"
    corners = np.array([(40, 45), (260, 45), (260, 165), (40, 165)], float)
    tracking.smooth_quads(tracking.track_corners(stack.gray, {0: corners}).quads, 2, {0: corners})
    passed.append("MP4 lesen und Fläche verfolgen")

    quad = tuple((x / size[0], y / size[1]) for x, y in corners)
    project = SplashProject(clip.name, size, SurfaceTrack(frame_count=count, quads=(quad,) * count))
    project = with_settings(project, TextSpec(), Look(technique="print", color="#20140a"))
    save_project(project, folder / "probe.splash.json")
    options = {"fps": 30, "quality": 80, "lossless": False, "method": 0, "loop": 0, "max_size": 0}
    result = export(clip, project, folder / "ziel", "probe", options, overlay_content=TextContent("Studio", "1.0"))
    with Image.open(result.files[0]) as video:
        assert video.size == size, "WebP hat die falsche Größe"
    assert QImageReader(str(result.files[0])).canRead(), "Qt liest kein WebP"
    load_overlay(result.files[-1])
    passed.append("Export mit gerechnetem Text")

    window = MainWindow(assets_dir=folder / "leer", work_dir=folder / "work",
                        settings=StudioSettings(QSettings(str(folder / "test.ini"), QSettings.Format.IniFormat)))
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    window.show()
    window.close()
    passed.append("Fenster")
    return passed


def run(report: Path) -> int:
    """Schreibt den Bericht (die EXE hat keine Konsole). 0 = alles in Ordnung."""
    try:
        with tempfile.TemporaryDirectory(prefix="splash_selftest_", ignore_cleanup_errors=True) as folder:
            text, code = "OK: " + ", ".join(_run(Path(folder))), 0
    except Exception:  # noqa: BLE001 – der Bericht soll jeden Fehler zeigen
        text, code = "FEHLER\n" + traceback.format_exc(), 1
    report.write_text(text, encoding="utf-8")
    return code
