import time

import pytest

Image = pytest.importorskip("PIL.Image")

from splash_studio import convert as conv  # noqa: E402


def _quiet(_line: str) -> None:
    pass


@pytest.fixture
def frames_folder(tmp_path):
    folder = tmp_path / "frames"
    folder.mkdir()
    for i in range(12):
        image = Image.new("RGBA", (64, 48), (0, 0, 0, 0))
        for x in range(i * 4, i * 4 + 10):
            for y in range(10, 30):
                image.putpixel((x % 64, y), (200, i * 20, 80, 255))
        image.save(folder / f"frame_{i}.png")
    return folder


def test_encoding_progress_per_frame(frames_folder, tmp_path):
    # Sichert ab, dass Pillow vor jedem Frame seek() aufruft – sonst stünde der Balken still.
    events = []
    dst = tmp_path / "out.webp"
    conv.convert(str(frames_folder), str(dst), method=0, log=_quiet,
                 progress=lambda *e: events.append(e))

    encoding = [current for phase, current, total in events if phase == "encoding"]
    assert encoding == list(range(13))
    assert all(total == 12 for phase, _, total in events if phase in ("loading", "encoding"))
    assert events[-1] == ("done", 1, 1)

    with Image.open(dst) as result:
        assert result.n_frames == 12
    assert not (tmp_path / "out.webp.tmp").exists()


def test_hooks_are_removed_after_save(frames_folder, tmp_path, monkeypatch):
    seen = []
    original = conv._unhook_frame_seek

    def spy(frames):
        original(frames)
        seen.extend("seek" in frame.__dict__ for frame in frames)

    monkeypatch.setattr(conv, "_unhook_frame_seek", spy)
    conv.convert(str(frames_folder), str(tmp_path / "out.webp"), method=0, log=_quiet)
    assert seen and not any(seen)


def test_cancel_during_encoding_keeps_old_file(frames_folder, tmp_path):
    dst = tmp_path / "out.webp"
    dst.write_bytes(b"alt")
    stop = False

    def progress(phase, current, _total):
        nonlocal stop
        if phase == "encoding" and current >= 3:
            stop = True

    with pytest.raises(conv.ConversionCancelled):
        conv.convert(str(frames_folder), str(dst), method=0, log=_quiet,
                     progress=progress, should_cancel=lambda: stop)

    assert dst.read_bytes() == b"alt"
    assert not (tmp_path / "out.webp.tmp").exists()


def test_cancel_during_loading(frames_folder, tmp_path):
    events = []
    dst = tmp_path / "out.webp"
    with pytest.raises(conv.ConversionCancelled):
        conv.convert(str(frames_folder), str(dst), log=_quiet,
                     progress=lambda *e: events.append(e), should_cancel=lambda: True)
    assert not any(phase == "encoding" for phase, _, _ in events)
    assert not dst.exists()


def test_failed_save_keeps_old_file(frames_folder, tmp_path, monkeypatch):
    dst = tmp_path / "out.webp"
    dst.write_bytes(b"alt")

    def broken_replace(_src, _dst):
        raise PermissionError("Datei gesperrt")

    monkeypatch.setattr(conv.os, "replace", broken_replace)
    with pytest.raises(PermissionError):
        conv.convert(str(frames_folder), str(dst), method=0, log=_quiet)
    assert dst.read_bytes() == b"alt"
    assert not (tmp_path / "out.webp.tmp").exists()


def test_eta_needs_a_few_frames():
    eta = conv.EtaEstimator(total=10, start=0.0, min_frames=3)
    assert eta.remaining(0.5) is None
    eta.update(1, 1.0)
    eta.update(2, 2.0)
    assert eta.remaining(2.0) is None
    eta.update(3, 3.0)
    assert eta.remaining(3.0) == pytest.approx(7.0)


def test_eta_counts_down_between_frames():
    eta = conv.EtaEstimator(total=10, start=0.0, min_frames=1)
    for i in range(1, 4):
        eta.update(i, float(i))  # 1 s pro Frame
    assert eta.remaining(3.4) == pytest.approx(6.6)
    # Laufender Frame dauert länger als üblich: nicht unter die Zeit der übrigen Frames
    assert eta.remaining(5.0) == pytest.approx(6.0)


def test_eta_follows_recent_frames():
    eta = conv.EtaEstimator(total=100, start=0.0, window=10)
    now = 0.0
    for i in range(1, 51):
        now += 1.0
        eta.update(i, now)
    for i in range(51, 71):
        now += 2.0
        eta.update(i, now)
    assert eta.seconds_per_frame() == pytest.approx(2.0)
    assert eta.remaining(now) == pytest.approx(60.0)


def test_eta_ignores_stale_updates():
    eta = conv.EtaEstimator(total=5, start=0.0, min_frames=1)
    eta.update(2, 2.0)
    eta.update(1, 3.0)
    eta.update(2, 4.0)
    assert eta.done == 2
    assert eta.seconds_per_frame() == pytest.approx(1.0)


def test_eta_done_is_zero():
    eta = conv.EtaEstimator(total=2, start=0.0)
    eta.update(2, 1.0)
    assert eta.remaining(1.0) == 0.0


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "0:00"), (5.9, "0:05"), (65, "1:05"), (3600, "1:00:00"), (3725, "1:02:05"), (-3, "0:00")],
)
def test_format_duration(seconds, text):
    assert conv.format_duration(seconds) == text


def test_eta_details():
    eta = conv.EtaEstimator(total=10, start=0.0, min_frames=4)
    assert eta.last_frame_seconds() is None
    assert eta.average_seconds_per_frame() is None
    assert eta.frames_until_estimate() == 4
    eta.update(1, 1.0)
    eta.update(2, 4.0)
    assert eta.last_frame_seconds() == pytest.approx(3.0)
    assert eta.average_seconds_per_frame() == pytest.approx(2.0)
    assert eta.window_frames == 2
    assert eta.last_update == 4.0
    assert eta.frames_until_estimate() == 2


def test_convert_logs_milestones_and_durations(frames_folder, tmp_path):
    lines = []
    conv.convert(str(frames_folder), str(tmp_path / "out.webp"), method=0, log=lines.append)
    text = "\n".join(lines)
    assert "12 Frames geladen in" in text
    assert "64×48 px" in text
    assert "  Encodiert  6/12 Frames ( 50 %)" in text
    assert "Encodiert in " in text
    for caption in ("Laden       :", "Encodieren  :", "Gesamt      :"):
        assert caption in text


def test_encoding_status_is_verbose(qtbot, monkeypatch):
    clock = {"now": 100.0}
    monkeypatch.setattr(conv.time, "monotonic", lambda: clock["now"])
    window = conv.MainWindow()
    qtbot.addWidget(window)
    panel = window.panel
    panel._started_at = 95.0
    panel._settings_text = "verlustfrei, Method 6, 30 fps, Loop endlos"
    status = panel._status

    panel._on_progress("encoding", 0, 40)
    assert panel.progress_bar.format() == (
        "Schritt 2/2 · Encodiere 0/40 Frames · 0 % · Restzeit ab Frame 18 … · vergangen 0:00"
    )
    assert "wird ab Frame 18 geschätzt (noch 18 Frames)" in status["remaining"].text()
    assert status["finish"].text() == "–"

    for done in range(1, 21):
        clock["now"] += 1.0  # 1 s pro Frame
        panel._on_progress("encoding", done, 40)
    clock["now"] += 0.5  # Frame 21 läuft seit 0,5 s
    panel._refresh_status()

    assert panel.progress_bar.format() == (
        "Schritt 2/2 · Encodiere 20/40 Frames · 50 % · noch ~0:20 · vergangen 0:20"
    )
    assert window.windowTitle().startswith("50 % · noch ~0:20 · Encodiere")
    assert status["phase"].text() == (
        "2/2 · Encodieren als animiertes WebP (verlustfrei, Method 6, 30 fps, Loop endlos)"
    )
    assert status["progress"].text() == "20 von 40 Frames encodiert (50,0 %) · 20 übrig"
    assert status["frame"].text() == (
        "Frame 21 von 40 wird encodiert, seit 0,5 s · letzter Frame brauchte 1,0 s"
    )
    assert status["speed"].text() == (
        "1,00 s/Frame · 1,00 Frames/s (Mittel der letzten 20 Frames) · seit Start 1,00 s/Frame"
    )
    assert status["elapsed"].text() == "Encodieren 0:20 · gesamt 0:25"
    assert status["remaining"].text() == "~0:20 für 20 Frames · Encodieren dauert insgesamt ~0:40"
    assert status["finish"].text().startswith("ca. ")
    assert status["finish"].text().endswith(" Uhr")


def test_phase_summaries_and_done(qtbot, monkeypatch):
    clock = {"now": 0.0}
    monkeypatch.setattr(conv.time, "monotonic", lambda: clock["now"])
    window = conv.MainWindow()
    qtbot.addWidget(window)
    panel = window.panel

    panel._on_progress("loading", 0, 10)
    assert panel.progress_bar.format().startswith("Schritt 1/2 · Lade 0/10 Frames")
    clock["now"] = 2.0
    panel._on_progress("loading", 10, 10)
    panel._on_progress("encoding", 0, 10)
    assert panel._status["completed"].text() == "Laden: 10 Frames in 2,0 s (5,0 Frames/s)"

    clock["now"] = 22.0
    panel._on_progress("encoding", 10, 10)
    panel._on_progress("done", 1, 1)
    assert panel._status["completed"].text().splitlines() == [
        "Laden: 10 Frames in 2,0 s (5,0 Frames/s)",
        "Encodieren: 10 Frames in 0:20 (2,00 s/Frame · 0,50 Frames/s)",
    ]
    assert panel._status["phase"].text() == "Fertig, WebP geschrieben"
    assert panel._status["progress"].text() == "10 von 10 Frames encodiert (100 %)"
    assert panel._status["remaining"].text() == "–"


def test_gui_conversion_runs_to_end(qtbot, frames_folder, tmp_path, dialogs):
    window = conv.MainWindow()
    qtbot.addWidget(window)
    panel = window.panel
    panel.src_edit.setText(str(frames_folder))
    panel.dst_edit.setText(str(tmp_path / "gui.webp"))
    panel.method_spin.setValue(0)

    panel._start_conversion()
    assert panel.cancel_btn.isEnabled()
    qtbot.waitUntil(lambda: panel.convert_btn.isEnabled(), timeout=30_000)

    assert panel.progress_bar.format().startswith("Fertig · Gesamtdauer")
    assert panel._status["phase"].text() == "Fertig, WebP geschrieben"
    assert "Encodieren: 12 Frames in" in panel._status["completed"].text()
    assert window.windowTitle() == conv.WINDOW_TITLE
    assert not panel.cancel_btn.isEnabled()
    assert (tmp_path / "gui.webp").exists()


def test_gui_cancel(qtbot, tmp_path, monkeypatch, dialogs):
    # Echte Frames wären zu schnell fertig; der Ersatz läuft, bis der Abbruch ankommt.
    def fake_convert(*_args, progress, should_cancel, **_kwargs):
        progress("encoding", 0, 10)
        deadline = time.monotonic() + 10
        while not should_cancel():
            if time.monotonic() > deadline:
                raise RuntimeError("Abbruch kam nicht an")
            time.sleep(0.01)
        raise conv.ConversionCancelled

    monkeypatch.setattr(conv, "convert", fake_convert)
    window = conv.MainWindow()
    qtbot.addWidget(window)
    panel = window.panel
    panel.dst_edit.setText(str(tmp_path / "gui.webp"))

    panel._start_conversion()
    panel._cancel_conversion()
    assert not panel.cancel_btn.isEnabled()
    assert panel.cancel_btn.text() == "Breche ab …"
    qtbot.waitUntil(lambda: panel.convert_btn.isEnabled(), timeout=15_000)

    assert panel.progress_bar.format() == "Abgebrochen"
    assert panel._status["phase"].text() == "Abgebrochen, die Ziel-Datei wurde nicht verändert"
    assert "Abgebrochen, die Ziel-Datei wurde nicht verändert." in panel.log_edit.toPlainText()
    assert not panel.cancel_btn.isEnabled()
    assert panel.cancel_btn.text() == "Abbrechen"


def test_scaled_size():
    assert conv.scaled_size((1440, 1440), 0) == (1440, 1440)
    assert conv.scaled_size((1440, 1440), 960) == (960, 960)
    assert conv.scaled_size((960, 1280), 640) == (480, 640)
    assert conv.scaled_size((64, 48), 100) == (64, 48)            # nie vergrößern


def test_max_size_shrinks_frames_and_keeps_transparency(frames_folder, tmp_path):
    lines = []
    dst = tmp_path / "small.webp"
    conv.convert(str(frames_folder), str(dst), method=0, log=lines.append, max_size=32)
    with Image.open(dst) as result:
        assert result.size == (32, 24)
        assert result.n_frames == 12
        alpha = result.convert("RGBA").getchannel("A")
        assert alpha.getextrema() == (0, 255)                     # Transparenz bleibt
    assert "32×24 px (verkleinert von 64×48)" in "\n".join(lines)


def test_panel_suggests_target_and_remembers_options(qtbot, frames_folder, tmp_path):
    from splash_studio.gui.settings import StudioSettings

    settings = StudioSettings()
    panel = conv.ConvertPanel(settings, popups=False)
    qtbot.addWidget(panel)
    panel.set_source(frames_folder)
    assert panel.dst_edit.text() == str(frames_folder.parent / "frames.webp")
    assert panel.src_info.text().startswith("12 PNGs · 64×48 px")
    panel.dst_edit.setText(str(tmp_path / "eigen.webp"))
    panel.dst_edit.textEdited.emit(panel.dst_edit.text())        # wie getippt
    panel.set_source(tmp_path)                                    # Ziel bleibt, wie man es gesetzt hat
    assert panel.dst_edit.text() == str(tmp_path / "eigen.webp")

    panel.set_source(frames_folder)
    panel.size_spin.setValue(32)
    panel.fps_spin.setValue(24)
    panel.method_spin.setValue(0)
    with qtbot.waitSignal(panel.converted, timeout=30_000) as done:
        panel._start_conversion()
    assert done.args == [tmp_path / "eigen.webp"]
    again = conv.ConvertPanel(StudioSettings(), popups=False)
    qtbot.addWidget(again)
    assert (again.size_spin.value(), again.fps_spin.value(), again.method_spin.value()) == (32, 24, 0)
    assert again.src_edit.text() == str(frames_folder)
