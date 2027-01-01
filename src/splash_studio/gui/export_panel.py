"""Schritt „Fertigstellen“: Video-Einstellungen, Projekt speichern, für ein Programm exportieren."""

from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt, QUrl, pyqtSignal
from PyQt6.QtGui import QDesktopServices
from PyQt6.QtWidgets import QFileDialog, QHBoxLayout, QLabel, QProgressBar, QVBoxLayout, QWidget

from splash_studio.convert import describe_sequence, describe_video, scaled_size
from splash_studio.export import ExportResult, targets
from splash_studio.video import is_video, needs_encoding, video_info

from . import controls
from .settings import StudioSettings


def _note(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet("color: #8b949e;")
    return label


def _size(count: int) -> str:
    return f"{count / 1e6:.1f} MB".replace(".", ",") if count >= 1e6 else f"{max(1, round(count / 1e3))} KB"


class ExportPanel(QWidget):
    save_requested = pyqtSignal()
    export_requested = pyqtSignal(bool)      # True = nur das Video
    cancel_requested = pyqtSignal()

    def __init__(self, settings: StudioSettings) -> None:
        super().__init__()
        self.settings = settings
        self._media: Path | None = None
        self._size = (0, 0)
        self._folder: Path | None = None
        self.source_fps: int | None = None       # Bildrate des MP4, sonst None
        options = settings.converter_options()
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        video = controls.GroupBox("Video")
        box = QVBoxLayout(video)
        self.video_info = QLabel("–")
        self.video_info.setWordWrap(True)
        box.addWidget(self.video_info)
        self.options_box = QWidget()
        form = controls.form(self.options_box)
        form.setContentsMargins(0, 0, 0, 0)
        self.size_spin = controls.SpinBox()
        self.size_spin.setRange(0, 4096)
        self.size_spin.setSingleStep(16)
        self.size_spin.setSuffix(" px")
        self.size_spin.setSpecialValueText("Originalgröße")
        self.size_spin.setToolTip("Längste Seite; größere Bilder werden verkleinert")
        self.fps_spin = controls.SpinBox()
        self.fps_spin.setRange(1, 120)
        self.lossless_check = controls.CheckBox("verlustfrei (größere Datei)")
        self.quality_spin = controls.SpinBox()
        self.quality_spin.setRange(0, 100)
        self.quality_spin.setToolTip("85–92 sieht meist aus wie verlustfrei")
        self.method_spin = controls.SpinBox()
        self.method_spin.setRange(0, 6)
        self.method_spin.setToolTip("0 = schnell, 4 = empfohlen, 6 = etwa 5 % kleiner, aber viel langsamer")
        self.loop_spin = controls.SpinBox()
        self.loop_spin.setRange(0, 999)
        self.loop_spin.setSpecialValueText("endlos")
        for spin, key, default in ((self.size_spin, "max_size", 0), (self.fps_spin, "fps", 30),
                                   (self.quality_spin, "quality", 80), (self.method_spin, "method", 4),
                                   (self.loop_spin, "loop", 0)):
            spin.setDefault(default)
            spin.setValue(int(options[key]))
        self.lossless_check.toggled.connect(lambda on: self.quality_spin.setEnabled(not on))
        self.lossless_check.setChecked(bool(options["lossless"]))
        form.addRow("Längste Seite:", self.size_spin)
        form.addRow("Bilder pro Sekunde:", self.fps_spin)
        form.addRow("", self.lossless_check)
        form.addRow("Qualität:", self.quality_spin)
        form.addRow("Kompression:", self.method_spin)
        form.addRow("Wiederholungen:", self.loop_spin)
        box.addWidget(self.options_box)
        self.size_spin.valueChanged.connect(self._show_info)
        self.fps_spin.valueChanged.connect(self._show_info)
        root.addWidget(video)

        out = controls.GroupBox("Speichern und exportieren")
        box = QVBoxLayout(out)
        self.save_btn = controls.Button("Projekt speichern (Strg+S)")
        self.save_btn.clicked.connect(self.save_requested)
        box.addWidget(self.save_btn)
        self.project_label = _note("–")
        box.addWidget(self.project_label)
        form = controls.form()
        self.folder_edit = controls.LineEdit(settings.last_dir("export"))
        self.folder_edit.setPlaceholderText("Zielordner")
        browse = controls.Button("Ordner …")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.folder_edit, 1)
        row.addWidget(browse)
        self.name_edit = controls.LineEdit("")
        self.name_edit.setPlaceholderText("Name der Dateien, z. B. splash")
        self.overlay_check = controls.CheckBox("gerechneten Text (Overlay) mitgeben")
        self.overlay_check.setToolTip("Für den AUTOBUILD nicht nötig: Er rechnet den Text mit der echten Version selbst.\n"
                                      "Mitgegeben zeigt er den Beispieltext aus Schritt 3.")
        form.addRow("Zielordner:", row)
        form.addRow("Name:", self.name_edit)
        form.addRow("", self.overlay_check)
        box.addLayout(form)
        self.files_label = _note("–")
        box.addWidget(self.files_label)
        self.export_btn = controls.BusyButton("Alles für den AUTOBUILD exportieren")
        self.export_btn.setBusyText("Exportiere …")
        self.export_btn.clicked.connect(lambda: self.export_requested.emit(False))
        box.addWidget(self.export_btn)
        row = QHBoxLayout()
        self.video_btn = controls.Button("Nur Video konvertieren")
        self.video_btn.setToolTip("Schreibt nur das WebP in den Zielordner")
        self.video_btn.clicked.connect(lambda: self.export_requested.emit(True))
        self.cancel_btn = controls.Button("Abbrechen")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self.cancel_requested)
        row.addWidget(self.video_btn, 1)
        row.addWidget(self.cancel_btn)
        box.addLayout(row)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        box.addWidget(self.progress)
        self.result_label = QLabel("")
        self.result_label.setWordWrap(True)
        self.result_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.result_label.setVisible(False)
        box.addWidget(self.result_label)
        self.open_btn = controls.Button("Ordner öffnen")
        self.open_btn.setVisible(False)
        self.open_btn.clicked.connect(self._open_folder)
        box.addWidget(self.open_btn)
        root.addWidget(out)

        for edit in (self.folder_edit, self.name_edit):
            edit.textChanged.connect(self._show_files)
        self.overlay_check.toggled.connect(self._show_files)
        self.set_media(None, (0, 0))

    # -- Werte -----------------------------------------------------------------------

    def set_media(self, media: Path | None, size: tuple[int, int]) -> None:
        self._media, self._size = media, size
        self.name_edit.setText("" if media is None else media.name if media.is_dir() else media.stem)
        sequence = media is not None and needs_encoding(media)
        self._set_source_fps(media)
        self.options_box.setVisible(sequence)
        self.video_btn.setVisible(sequence)
        for button in (self.export_btn, self.video_btn, self.save_btn):
            button.setEnabled(media is not None)
        self.result_label.setVisible(False)
        self.open_btn.setVisible(False)
        self._sequence = "" if not sequence else describe_video(media) if is_video(media) else describe_sequence(media)
        self._show_info()
        self._show_files()

    def _set_source_fps(self, media: Path | None) -> None:
        """Ein MP4 bringt seine Bildrate mit (mehr geht nicht); danach gilt wieder die gemerkte."""
        fps = None
        if media is not None and is_video(media):
            try:
                fps = max(1, round(video_info(media).fps))
            except ValueError:
                pass
        if fps is not None:
            self.fps_spin.setRange(1, fps)
            self.fps_spin.setValue(fps)
            self.fps_spin.setToolTip("Weniger Bilder pro Sekunde machen die Datei kleiner, das Tempo bleibt gleich")
        elif self.source_fps is not None:
            self.fps_spin.setRange(1, 120)
            self.fps_spin.setValue(int(self.settings.converter_options()["fps"]))
            self.fps_spin.setToolTip("")
        self.source_fps = fps

    def options(self) -> dict:
        return {"fps": self.fps_spin.value(), "quality": self.quality_spin.value(),
                "lossless": self.lossless_check.isChecked(), "method": self.method_spin.value(),
                "loop": self.loop_spin.value(), "max_size": self.size_spin.value()}

    def folder(self) -> Path | None:
        text = self.folder_edit.text().strip()
        return Path(text) if text else None

    def targets(self, *, video_only: bool = False) -> list[Path]:
        """:raises ValueError: Ordner oder Name fehlt."""
        folder = self.folder()
        if self._media is None or folder is None:
            raise ValueError("Zielordner fehlt")
        return targets(self._media, folder, self.name_edit.text(), project=not video_only,
                       overlay=self.overlay_check.isChecked() and not video_only)

    def remember(self) -> None:
        options = self.options()
        if self.source_fps is not None:         # gilt nur für dieses MP4
            options["fps"] = self.settings.converter_options()["fps"]
        self.settings.set_converter_options(options)
        self.settings.set_last_dir("export", self.folder_edit.text().strip())

    # -- Ablauf ----------------------------------------------------------------------

    def set_running(self, running: bool) -> None:
        for widget in (self.export_btn, self.video_btn, self.options_box, self.folder_edit, self.name_edit, self.overlay_check):
            widget.setEnabled(not running)
        self.cancel_btn.setEnabled(running)
        self.progress.setVisible(running)
        self.export_btn.start_busy() if running else self.export_btn.stop_busy()
        if running:
            self.result_label.setVisible(False)
            self.open_btn.setVisible(False)

    def show_progress(self, stage: str, done: int, total: int) -> None:
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(done)
        self.progress.setFormat(f"{stage} {done}/{total}" if total > 1 else stage)

    def show_result(self, result: ExportResult) -> None:
        self._folder = result.folder
        lines = [f"✓ {path.name} ({_size(path.stat().st_size)})" for path in result.files]
        self.show_message("\n".join([f"Fertig in {result.folder}:", *lines, *result.notes]))
        self.open_btn.setVisible(True)

    def show_message(self, text: str) -> None:
        self.result_label.setText(text)
        self.result_label.setVisible(True)

    # -- intern ----------------------------------------------------------------------

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Zielordner wählen", self.folder_edit.text())
        if folder:
            self.folder_edit.setText(folder)

    def _open_folder(self) -> None:
        if self._folder is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._folder)))

    def _show_info(self, *_: object) -> None:
        if self._media is None:
            self.video_info.setText("Noch kein Medium geöffnet")
        elif needs_encoding(self._media):
            w, h = scaled_size(self._size, self.size_spin.value())
            self.video_info.setText(f"{self._sequence}\nwird zu einem animierten WebP mit {w}×{h} px")
        else:
            self.video_info.setText(f"{self._media.name} ist schon ein fertiges Video und wird unverändert kopiert.")

    def _show_files(self, *_: object) -> None:
        try:
            self.files_label.setText("Es entstehen: " + ", ".join(p.name for p in self.targets()))
        except ValueError as exc:
            self.files_label.setText(f"{exc} – z. B. assets\\splashvid deines Programms")
