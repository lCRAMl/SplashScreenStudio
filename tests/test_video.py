"""MP4 als Vorlage: lesen, Farben, Bildrate, Export und Vorschau im Studio."""

import struct
import time
from dataclasses import replace

import numpy as np
import pytest

cv2 = pytest.importorskip("cv2")
pytest.importorskip("scipy")
Image = pytest.importorskip("PIL.Image")

from PyQt6.QtWidgets import QApplication  # noqa: E402

from qt_splash import load_project, project_path, save_project  # noqa: E402
from splash_studio import tracking as core  # noqa: E402
from splash_studio import video  # noqa: E402
from splash_studio.app import main  # noqa: E402
from splash_studio.bake import BakeError, Look, TextContent, TextSpec, read_frames  # noqa: E402
from splash_studio.bake.overlay import bake_overlay  # noqa: E402
from splash_studio.bake.settings import with_settings  # noqa: E402
from splash_studio.export import export, targets  # noqa: E402
from splash_studio.gui.media import find_media  # noqa: E402
from splash_studio.gui.window import MainWindow  # noqa: E402
from test_bake import make_video  # noqa: E402

N = 12
OPTIONS = {"fps": 30, "quality": 90, "lossless": False, "method": 0, "loop": 0, "max_size": 0}


def write_mp4(path, frames, fps=30.0):
    h, w = frames[0].shape[:2]
    writer = cv2.VideoWriter(str(path), cv2.CAP_FFMPEG, cv2.VideoWriter_fourcc(*"mp4v"), fps, (w, h))
    assert writer.isOpened()
    for frame in frames:
        writer.write(cv2.cvtColor(np.ascontiguousarray(frame[..., :3]), cv2.COLOR_RGB2BGR))
    writer.release()
    return path


@pytest.fixture
def clip(tmp_path):
    """MP4 mit Umlauten im Namen und das passende, noch nicht gespeicherte Projekt."""
    webp, project, _ = make_video(tmp_path / "quelle.webp", n=N, logo=True)
    folder = tmp_path / "Vorlagen"
    folder.mkdir()
    path = write_mp4(folder / "Größe ä.mp4", list(read_frames(webp)))
    project = with_settings(replace(project, media=path.name), TextSpec(), Look(technique="plain"))
    return path, project


def test_all_readers_see_the_same_frames(qapp, clip):  # noqa: ARG001
    path, project = clip
    info = video.video_info(path)
    assert (info.width, info.height) == project.source_size and info.frames == N and info.fps == pytest.approx(30)
    frames = list(read_frames(path))
    stack = core.load_frames(path)
    assert len(frames) == len(stack) == N and stack.source_size == project.source_size
    assert set(stack.delays_ms) == {33}
    assert frames[0].shape[2] == 4 and (frames[0][..., 3] == 255).all()
    with Image.open(path.parents[1] / "quelle.webp") as image:
        original = np.asarray(image.convert("RGB")).astype(float)
    assert np.abs(frames[0][..., :3] - original).mean() < 4
    assert find_media(path.parent) == [path]


def test_broken_and_too_long_files_are_explained(qapp, tmp_path, clip, monkeypatch):  # noqa: ARG001
    broken = tmp_path / "kaputt.mp4"
    broken.write_bytes(b"kein Video")
    with pytest.raises(ValueError, match="nicht lesbar"):
        core.load_frames(broken)
    with pytest.raises(BakeError):
        list(read_frames(broken))
    monkeypatch.setattr(video, "MAX_BYTES", 320 * 240 * 4 * 5)
    with pytest.raises(ValueError, match="höchstens 5 Frames"):
        core.load_frames(clip[0])
    with pytest.raises(SystemExit, match="WebP"):
        main([str(clip[0]), "--no-gui"])


def _box(kind, payload):
    return struct.pack(">I4s", 8 + len(payload), kind) + payload


@pytest.mark.parametrize(("code", "expected"), [(1, True), (6, False), (2, None), (None, None)])
def test_colour_matrix_from_the_file(tmp_path, code, expected):
    colr = b"" if code is None else _box(b"colr", b"nclx" + struct.pack(">HHHB", 1, 1, code, 0))
    path = tmp_path / "farbe.mp4"
    path.write_bytes(_box(b"ftyp", b"isom") + _box(b"mdat", bytes(100)) + _box(b"moov", b"xx" + colr))
    assert video._is_bt709(path, 640, 480) is bool(expected)
    assert video._is_bt709(path, 1920, 1080) is (True if expected is None else expected)


def test_bt709_colours_are_corrected():
    seen = np.array([[[185, 35, 20]]], np.uint8)               # so liest OpenCV (200, 50, 20) aus einem HD-Video
    assert np.abs(cv2.transform(seen, video._FIX_709)[0, 0].astype(int) - (200, 50, 20)).max() <= 3
    grey = np.full((1, 1, 3), 128, np.uint8)
    assert (cv2.transform(grey, video._FIX_709) == 128).all()


def _picked(times, source, fps):
    return [index for index, _ in video.resample([(None, t) for t in times], source, fps)]


def test_resampling_keeps_the_speed():
    sixty = [i * 1000 / 60 for i in range(60)]
    assert _picked(sixty, 60, 60) == list(range(60))
    assert _picked(sixty, 60, 30) == list(range(0, 60, 2))
    assert len(_picked(sixty, 60, 24)) == 24
    ntsc = [i * 1001 / 30 for i in range(300)]
    assert _picked(ntsc, 30000 / 1001, 30) == list(range(300))
    assert _picked([round(i * 1000 / 30) for i in range(90)], 30, 30) == list(range(90))   # gerundete Zeiten
    assert _picked([0, 100, 400, 500], 10, 10) == [0, 1, 1, 1, 2, 3]                        # schwankende Bildrate


def test_export_becomes_webp_with_matching_project(clip, tmp_path):
    path, project = clip
    out = tmp_path / "programm"
    result = export(path, project, out, "Start.mp4", OPTIONS)
    assert [p.name for p in result.files] == ["Start.webp", "Start.splash.json"]
    with Image.open(out / "Start.webp") as image:
        assert image.n_frames == N and image.size == project.source_size
    saved = load_project(out / "Start.splash.json")
    assert saved.media == "Start.webp" and saved.frame_count == N
    assert bake_overlay(out / "Start.splash.json", TextContent("Studio"), tmp_path / "build",
                        media=out / "Start.webp").frames == N     # genau das tut der AUTOBUILD


def test_fewer_fps_drop_frames_from_video_and_project(clip, tmp_path):
    path, project = clip
    quads = project.surface.quads
    project = replace(project, surface=replace(project.surface, keyframes={0: quads[0], 5: quads[5]}))
    result = export(path, project, tmp_path / "out", "halb", {**OPTIONS, "fps": 15, "max_size": 160})
    with Image.open(result.files[0]) as image:
        assert image.n_frames == N // 2 and image.size == (160, 120)
        image.seek(1)
        image.load()
        assert image.info["duration"] == 67
    saved = load_project(result.files[1])
    assert np.allclose(saved.surface.quads, quads[::2], atol=1e-5)
    assert np.allclose(saved.surface.keyframes[2], quads[4], atol=1e-5)     # Frame 5 fehlt: Lage in Frame 4
    assert "entfallen" in " ".join(result.notes)


def test_export_never_overwrites_the_project_of_the_mp4(clip):
    path, project = clip
    own = save_project(project, project_path(path))
    before = own.read_bytes()
    with pytest.raises(ValueError, match="anderen Namen"):
        targets(path, path.parent, path.stem)
    with pytest.raises(ValueError, match="anderen Namen"):
        export(path, project, path.parent, path.stem, OPTIONS)
    assert own.read_bytes() == before and not path.with_suffix(".webp").exists()
    assert targets(path, path.parent, path.stem, project=False) == [path.with_suffix(".webp")]


# --- Studio ------------------------------------------------------------------------

@pytest.fixture
def window(qtbot, tmp_path):
    win = MainWindow(assets_dir=tmp_path / "leer", work_dir=tmp_path / "work")
    qtbot.addWidget(win)
    win.show()
    return win


def _wait(condition, seconds=30):
    deadline = time.monotonic() + seconds
    while not condition() and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)
    assert condition()


def test_studio_from_mp4_to_export(window, clip, png_sequence, tmp_path):
    path, project = clip
    slow = write_mp4(tmp_path / "langsam.mp4", list(read_frames(path)), fps=24)
    save_project(project, project_path(path))
    panel = window.export_panel
    remembered = panel.fps_spin.value()
    window.open_media(slow)
    _wait(lambda: window.model.media_path == slow)
    assert panel.fps_spin.value() == 24 and not window.model.dirty

    window.open_media(path)
    _wait(lambda: window.model.media_path == path)
    assert not window.model.dirty and window.model.quads() is not None
    assert panel.fps_spin.value() == 30 and not panel.options_box.isHidden()
    assert "WebP" in panel.video_info.text() and "MP4" in window.splash_panel._media_info.kind

    window.show_splash()                                         # Laufzeit-Text
    _wait(lambda: window.splash_panel.splash is not None)
    frames = window.work_dir(path) / "frames"
    assert len(list(frames.glob("*.png"))) == N
    source = window.splash_panel.splash._source
    assert source.frame_count() == N and not source.current_image().isNull()
    window.splash_panel.close_splash()
    window.test_run()                                            # wie AUTOBUILD
    _wait(lambda: window.splash_panel.splash is not None)
    window.splash_panel.close_splash()

    panel.folder_edit.setText(str(tmp_path / "ziel"))
    panel.name_edit.setText("splash")
    panel.fps_spin.setValue(15)
    window.export()
    assert window.wait_for_export(), panel.result_label.text()
    assert load_project(tmp_path / "ziel" / "splash.splash.json").frame_count == N // 2

    window.model.dirty = False
    window.open_media(png_sequence)
    _wait(lambda: window.model.media_path == png_sequence)
    assert panel.fps_spin.value() == remembered                  # 15 galt nur für das MP4
    assert not frames.exists()


def test_closing_removes_the_preview_frames(window, clip):
    path, _ = clip
    window.open_media(path)
    _wait(lambda: window.model.media_path == path)
    window.show_splash()
    _wait(lambda: window.splash_panel.splash is not None)
    window.model.dirty = False
    window.close()
    assert not (window.work_dir(path) / "frames").exists()
