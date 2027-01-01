"""Hauptfenster von SplashScreenStudio.

Vier Schritte, oben in der Leiste: 1 Quelle → 2 Fläche → 3 Text → 4 Fertigstellen. PNG-Ordner
gehen direkt durch alle Schritte; ein Video wird erst beim Export daraus.

Überall
    Strg+1 … Strg+4         Schritt wechseln
    Mausrad / rechte Taste  zoomen / Ausschnitt verschieben, F = einpassen
    ← / →, Pos1 / Ende      Frame wechseln, auch mit dem Mausrad auf der Zeitleiste
    Bild↑ / Bild↓           vorheriger / nächster Keyframe
    Leertaste               Abspielen / Anhalten
    Strg+O / Strg+S         Öffnen / Projekt speichern
    F5 / F6                 Splash ohne / mit gerechnetem Text zeigen

Schritt „Fläche“
    4 Klicks                Fläche im aktuellen Frame setzen, Reihenfolge egal
    In der Fläche ziehen    ganze Fläche verschieben – der Frame wird Keyframe
    Ecke ziehen             verschieben – der Frame wird Keyframe, das Tracking läuft neu
    Raute ziehen            Krümmung (Mitte der Ober- und Unterkante)
    K / Entf                Keyframe im aktuellen Frame setzen / löschen
    V                       Ecke unter der Maus ist verdeckt / wieder sichtbar
    Umschalt + Ziehen       Anker des Texts beim Start ohne Build (auch in Schritt 4)

Schritt „Text“
    Zone ziehen             Platz für den Text verschieben, an den Ecken ändern
    Runder Griff            Text drehen (Umschalt: 15°-Schritte)
    Weißes Dreieck          Schriftgröße
    Sonne                   Richtung und Höhe des Lichts
"""

from __future__ import annotations

import hashlib
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from PyQt6.QtCore import QPointF, Qt, QThread, QTimer
from PyQt6.QtGui import QAction, QCloseEvent, QCursor, QDragEnterEvent, QDropEvent, QKeySequence
from PyQt6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QProgressBar,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qt_splash import ProjectError, project_path, save_project
from qt_splash.tracking import sidecar_path

from splash_studio import tracking as core
from splash_studio.bake import TECHNIQUES, Look, TextContent, TextSpec, suggested_settings
from splash_studio.bake.settings import MIN_LEGIBLE_PX, legibility
from splash_studio.bake.surface import SurfaceShape
from splash_studio.build_info import load_build_info
from splash_studio.video import is_video, needs_encoding

from . import controls
from .export_panel import ExportPanel
from .look_panel import LookPanel, SampleText, critical_frame_reasons
from .media import ASSETS_DIR, absolute, find_media
from .model import InvalidSurface, ProjectMismatch, StudioModel, anchor_text
from .settings import StudioSettings
from .splash_panel import SplashPanel, config_from_dict, config_to_dict
from .steps import DONE, OPEN, WARN, StepBar
from .views import FrameView, Timeline
from .workers import (
    AnalysisWorker,
    BakeWorker,
    CurvatureWorker,
    ExportWorker,
    LoadWorker,
    PlayableWorker,
    PreviewWorker,
    ThumbWorker,
    TrackWorker,
)

TITLE = "SplashScreenStudio"
TRACK_DELAY_MS = 250
ANALYSIS_DELAY_MS = 400
PREVIEW_DELAY_MS = 60
WORK_DIR = Path(tempfile.gettempdir()) / "qt_splash_studio"   # Testlauf: Projekt-Stand und Overlay
STEPS = ["Quelle", "Fläche", "Text", "Fertigstellen"]
MODES = ["source", "surface", "look", "finish"]       # FrameView.mode je Schritt
HINT_STYLE = "color: #8b949e;"


def _hint(text: str) -> QLabel:
    label = QLabel(text)
    label.setWordWrap(True)
    label.setStyleSheet(HINT_STYLE)
    return label


def _inside(path: Path, folder: Path) -> bool:
    try:
        path.relative_to(folder)
    except ValueError:
        return False
    return True


class MainWindow(QMainWindow):
    def __init__(self, assets_dir: Path = ASSETS_DIR, work_dir: Path = WORK_DIR,
                 settings: StudioSettings | None = None) -> None:
        super().__init__()
        self.settings = settings or StudioSettings()
        self.assets_dir = assets_dir
        # Bibliothek: gemerkte Ordner; beim ersten Start die Werkstatt (assets/), falls vorhanden
        saved = [absolute(p) for p in self.settings.library_folders()]
        self.library: list[Path] = saved or ([absolute(assets_dir)] if assets_dir.is_dir() else [])
        self._extra_media: list[Path] = []      # außerhalb der Bibliothek geöffnet
        self.work_root = work_dir
        self._version = load_build_info().version
        self.show_after_load = False      # --show: Splash zeigen, sobald das Medium geladen ist
        self.last_status = ""
        self._bake_worker: BakeWorker | None = None
        self._export_worker: ExportWorker | None = None
        self._playable: tuple[Path, Path] | None = None       # MP4 und seine Bilder für die Splash-Vorschau
        self._playable_worker: PlayableWorker | None = None
        self._playable_then: Callable[[], None] | None = None
        self._exported: Path | None = None        # Ordner des letzten Exports dieses Mediums
        self._thumb_worker: ThumbWorker | None = None
        self._thumb_gen = 0
        self._loading_config = False
        self.model = StudioModel()
        self._load_worker: LoadWorker | None = None
        self._track_worker: TrackWorker | None = None
        self._old_workers: list[QThread] = []
        self._curvature_worker: CurvatureWorker | None = None
        self._suggest_curvature = False   # nach dem Verfolgen die Krümmung schätzen
        self._shape_touched = False       # Krümmung von Hand eingestellt: nichts mehr von selbst ändern
        self._generation = 0
        self._track_started = 0.0
        self._track_timer = QTimer(self, singleShot=True, interval=TRACK_DELAY_MS)
        self._track_timer.timeout.connect(self._start_tracking)
        self._play_timer = QTimer(self)
        self._play_timer.timeout.connect(self._play_tick)
        # Analyse und Vorschau (ab Schritt 3)
        self._crops = None
        self._analysis = None
        self._suggestions = None
        self._analysed_version = -1
        self._analysis_gen = 0
        self._analysis_worker: AnalysisWorker | None = None
        self._analysis_timer = QTimer(self, singleShot=True, interval=ANALYSIS_DELAY_MS)
        self._analysis_timer.timeout.connect(self._start_analysis)
        self._preview_gen = 0
        self._preview_worker: PreviewWorker | None = None
        self._renderer = None
        self._preview_timer = QTimer(self, singleShot=True, interval=PREVIEW_DELAY_MS)
        self._preview_timer.timeout.connect(self._start_preview)

        self.setAcceptDrops(True)
        self.resize(1440, 920)
        self._build_ui()
        self._build_actions()
        self._restore_window()
        self.model.changed.connect(self._refresh)
        self.model.changed.connect(self._schedule_preview)
        # Fläche geändert ohne neues Tracking (z. B. Krümmung): in Schritt 3 und 4 neu messen
        self.model.changed.connect(lambda: self.tracking_running() or self._ensure_analysis())
        self.model.tracking_needed.connect(self._schedule_tracking)
        self.model.corners_placed.connect(self._on_corners_placed)
        self.view.curvature_dragged.connect(self._shape_by_hand)
        self.model.dirty_changed.connect(lambda _: self._update_title())
        self.rescan_media()
        self._step_changed()
        self._refresh()
        self._update_title()

    # ---------------------------------------------------------------- Aufbau

    def _build_ui(self) -> None:
        self.view = FrameView(self.model)
        self.view.message.connect(self.show_status)
        self.timeline = Timeline(self.model)
        self.timeline.frame_selected.connect(self.model.set_frame)

        self.play_btn = controls.Button("▶")
        self.play_btn.setCheckable(True)
        self.play_btn.setFixedWidth(48)
        self.play_btn.toggled.connect(self._toggle_play)
        self.frame_label = QLabel("–")
        fit_btn = controls.Button("Einpassen (F)")
        fit_btn.clicked.connect(self.view.fit)
        self.preview_check = controls.CheckBox("Gerechneten Text zeigen")
        self.preview_check.setToolTip("Rechnet den Text in den aktuellen Frame, so wie es der Build tut")
        self.preview_check.setChecked(True)
        self.preview_check.toggled.connect(self._toggle_preview)
        player = QHBoxLayout()
        player.addWidget(self.play_btn)
        player.addWidget(self.frame_label, 1)
        player.addWidget(self.preview_check)
        player.addWidget(fit_btn)
        center = QWidget()
        center_layout = QVBoxLayout(center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.addWidget(self.view, 1)
        center_layout.addWidget(self.timeline)
        center_layout.addLayout(player)

        self.tabs = QStackedWidget()
        self.source_panel = self._build_source_panel()
        self.surface_panel = self._build_surface_panel()
        self.look_panel = LookPanel()
        self.look_panel.settings_changed.connect(self._settings_edited)
        self.look_panel.content_changed.connect(lambda: self._content_edited(self.look_panel.sample_text))
        self.look_panel.apply_suggestions.connect(self.apply_suggestions)
        self.look_panel.reanalyse.connect(lambda: self._ensure_analysis(force=True))
        self.look_panel.frame_requested.connect(self.model.set_frame)
        self.look_panel.surface_requested.connect(lambda: self.go_to_step(1))
        self.export_panel = ExportPanel(self.settings)
        self.export_panel.save_requested.connect(self.save)
        self.export_panel.export_requested.connect(self.export)
        self.export_panel.cancel_requested.connect(self.cancel_export)
        self.splash_panel = SplashPanel(self.export_panel)
        self.splash_panel.show_requested.connect(self.show_splash)
        self.splash_panel.test_run_requested.connect(self.test_run)
        self.splash_panel.content_changed.connect(lambda: self._content_edited(self.splash_panel.sample_text))
        self.splash_panel.config_changed.connect(self._config_edited)
        self.splash_panel.message.connect(self.show_status)
        # Tempo der PNGs: Vorschau und fertiges Video laufen gleich schnell
        self.export_panel.fps_spin.valueChanged.connect(self.splash_panel.png_fps.setValue)
        self.splash_panel.png_fps.valueChanged.connect(self.export_panel.fps_spin.setValue)
        for panel in (self.source_panel, self.surface_panel, self.look_panel, self.splash_panel):
            self.tabs.addWidget(panel)
        self.tabs.currentChanged.connect(self._step_changed)
        self.view.zone_changed.connect(self.look_panel.set_area)
        self.view.look_dragged.connect(self.look_panel.apply_drag)

        side = QWidget()
        side_layout = QVBoxLayout(side)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.addWidget(self.tabs, 1)
        row = QHBoxLayout()
        self.back_btn = controls.Button("‹ Zurück")
        self.back_btn.clicked.connect(lambda: self.go_to_step(self.tabs.currentIndex() - 1))
        self.next_btn = controls.Button("Weiter ›")
        self.next_btn.clicked.connect(lambda: self.go_to_step(self.tabs.currentIndex() + 1))
        row.addWidget(self.back_btn, 1)
        row.addWidget(self.next_btn, 2)
        side_layout.addLayout(row)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(center)
        self.splitter.addWidget(side)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setCollapsible(1, False)
        self.splitter.setSizes([980, 440])
        self.step_bar = StepBar(STEPS)
        self.step_bar.step_selected.connect(self.go_to_step)
        self.save_btn = controls.Button("Projekt speichern")
        self.save_btn.setToolTip("Strg+S – legt <Medium>.splash.json neben das Medium")
        self.save_btn.clicked.connect(self.save)
        header = QHBoxLayout()
        header.addWidget(self.step_bar, 1)
        header.addWidget(self.save_btn)

        # Statuszeile: schwebt über einem Platzhalter (wie in APIImageGenerator), daneben der Fortschritt
        root = QWidget()
        root_layout = QVBoxLayout(root)
        root_layout.setContentsMargins(6, 6, 6, 4)
        root_layout.addLayout(header)
        root_layout.addWidget(self.splitter, 1)
        bottom = QHBoxLayout()
        self.status_slot = QWidget()
        self.status_slot.setFixedHeight(22)
        bottom.addWidget(self.status_slot, 1)
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(220)
        self.progress.setMaximumHeight(18)
        self.progress.setVisible(False)
        bottom.addWidget(self.progress)
        root_layout.addLayout(bottom)
        self.setCentralWidget(root)
        self.status = controls.Status(self.status_slot, root)

    def _build_source_panel(self) -> QWidget:
        panel = QWidget()
        root = QVBoxLayout(panel)
        root.setContentsMargins(0, 0, 0, 0)
        source = controls.GroupBox("Womit möchtest du arbeiten?")
        layout = QVBoxLayout(source)
        for text, tip, slot in (
            ("PNG-Ordner öffnen …", "Ordner mit nummerierten PNG-Frames aus dem Renderer (Strg+Umschalt+O)", self.open_folder_dialog),
            ("Video oder Bild öffnen …", "MP4, animiertes WebP, GIF oder ein Einzelbild (Strg+O)", self.open_media_dialog),
        ):
            button = controls.Button(text)
            button.setToolTip(tip)
            button.clicked.connect(slot)
            layout.addWidget(button)
        layout.addWidget(_hint("PNG-Ordner und MP4 funktionieren direkt in allen Schritten. Du musst vorher nichts umwandeln: "
                               "Das WebP entsteht erst am Ende in Schritt 4. Ohne Transparenz ist MP4 die kleinere Vorlage."))
        self.media_info = QLabel("Noch nichts geöffnet")
        self.media_info.setWordWrap(True)
        layout.addWidget(self.media_info)
        root.addWidget(source)
        root.addWidget(self._build_library_panel(), 1)
        return panel

    def _build_library_panel(self) -> QWidget:
        panel = controls.GroupBox("Bibliothek (Doppelklick öffnet)")
        layout = QVBoxLayout(panel)
        self.media_list = QListWidget()
        controls.halo_scrollbars(self.media_list)
        self.media_list.itemActivated.connect(lambda item: self.open_media(item.data(Qt.ItemDataRole.UserRole)))
        self.media_list.itemDoubleClicked.connect(lambda item: self.open_media(item.data(Qt.ItemDataRole.UserRole)))
        layout.addWidget(self.media_list, 1)
        row = QHBoxLayout()
        add_btn = controls.Button("Ordner +")
        add_btn.setToolTip("Ordner zur Bibliothek hinzufügen, z. B. assets\\splashvid eines Programms")
        add_btn.clicked.connect(lambda: self.add_library_folder())
        remove_btn = controls.Button("Ordner –")
        remove_btn.setToolTip("Den Ordner des gewählten Mediums aus der Bibliothek nehmen (Dateien bleiben)")
        remove_btn.clicked.connect(self.remove_library_folder)
        rescan_btn = controls.Button("Neu einlesen")
        rescan_btn.clicked.connect(self.rescan_media)
        for button in (add_btn, remove_btn, rescan_btn):
            row.addWidget(button)
        layout.addLayout(row)
        self.library_label = _hint("–")
        layout.addWidget(self.library_label)
        return panel

    def _build_surface_panel(self) -> QWidget:
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.addWidget(_hint(
            "Klicke in einem gut sichtbaren Frame die vier Ecken der Fläche an, Reihenfolge egal. Danach verfolgt "
            "das Studio sie von selbst. Sitzt sie in einem Frame nicht: dorthin gehen (Mausrad auf der Zeitleiste) "
            "und eine Ecke oder die ganze Fläche ziehen – der Frame wird zum Keyframe."
        ))
        self.track_state = QLabel("–")
        self.track_state.setWordWrap(True)
        layout.addWidget(self.track_state)
        self.next_unsure_btn = controls.Button("Nächster unsicherer Frame")
        self.next_unsure_btn.clicked.connect(self.jump_to_unsure)
        layout.addWidget(self.next_unsure_btn)

        keys = controls.GroupBox("Keyframes")
        keys_layout = QVBoxLayout(keys)
        self.keys_label = QLabel("–")
        self.keys_label.setWordWrap(True)
        keys_layout.addWidget(self.keys_label)
        row = QHBoxLayout()
        self.pin_btn = controls.Button("Keyframe hier setzen (K)")
        self.pin_btn.setToolTip("Die Fläche, wie sie im aktuellen Frame liegt, als Keyframe festhalten")
        self.pin_btn.clicked.connect(self.pin_keyframe)
        self.turn_btn = controls.Button("Oben weiterdrehen")
        self.turn_btn.setToolTip("Die nächste Seite der Fläche wird oben: dreht Text und Krümmungsachse um 90°")
        self.turn_btn.clicked.connect(self.turn_surface)
        row.addWidget(self.pin_btn)
        row.addWidget(self.turn_btn)
        keys_layout.addLayout(row)
        row = QHBoxLayout()
        self.reset_btn = controls.Button("Ecken neu setzen")
        self.reset_btn.setToolTip("Im aktuellen Frame vier neue Ecken anklicken")
        self.reset_btn.clicked.connect(self.start_new_quad)
        self.delete_btn = controls.Button("Keyframe löschen")
        self.delete_btn.clicked.connect(self.delete_keyframe)
        row.addWidget(self.reset_btn)
        row.addWidget(self.delete_btn)
        keys_layout.addLayout(row)
        clear_btn = controls.Button("Alle Keyframes löschen")
        clear_btn.clicked.connect(self._clear_keyframes)
        keys_layout.addWidget(clear_btn)
        layout.addWidget(keys)

        hidden_box = controls.GroupBox("Verdeckte Ecken")
        hidden_layout = QVBoxLayout(hidden_box)
        row = QHBoxLayout()
        self.hidden_checks = []
        for corner in range(4):
            check = controls.CheckBox(f"Ecke {corner + 1}")
            check.setToolTip("Vor dieser Ecke steht etwas (Nummer wie im Bild). Sie wird nicht gesucht, sondern\n"
                             "aus dem sichtbaren Teil der Fläche berechnet. Kurz: Maus auf die Ecke, Taste V.")
            check.toggled.connect(lambda on, c=corner: self.model.set_hidden(c, on))
            self.hidden_checks.append(check)
            row.addWidget(check)
        hidden_layout.addLayout(row)
        hidden_layout.addWidget(_hint("Steht z. B. eine Schulter vor einer Ecke: Ecke dorthin setzen, wo sich die "
                                      "verlängerten Kanten treffen würden, und hier ankreuzen. Gilt für das ganze Video."))
        layout.addWidget(hidden_box)

        shape_box = controls.GroupBox("Form der Fläche")
        shape_form = controls.form(shape_box)
        self.curvature_spin = controls.DoubleSpinBox()
        self.curvature_spin.setRange(-300, 300)
        self.curvature_spin.setSingleStep(5)
        self.curvature_spin.setDecimals(0)
        self.curvature_spin.setSuffix(" °")
        self.curvature_spin.setToolTip(
            "Wie weit die Fläche um einen Zylinder läuft (Achse senkrecht, wie ein Schild um einen runden "
            "Sockel). 0 = flach, > 0 gewölbt zum Betrachter, < 0 hohl. Je stärker, desto schmaler "
            "wird die Schrift zu den Rändern. Den Bogen von Ober- und Unterkante im Bild an den Rauten ziehen."
        )
        self.focal_spin = controls.SpinBox()
        self.focal_spin.setRange(0, 50_000)
        self.focal_spin.setSingleStep(50)
        self.focal_spin.setSuffix(" px")
        self.focal_spin.setSpecialValueText("automatisch")
        self.focal_spin.setToolTip("Brennweite in Pixeln des Videos; automatisch = aus den Vierecken geschätzt")
        for spin in (self.curvature_spin, self.focal_spin):
            spin.valueChanged.connect(self._shape_edited)
        shape_form.addRow("Krümmung:", self.curvature_spin)
        shape_form.addRow("Brennweite:", self.focal_spin)
        self.shape_label = QLabel("–")
        self.shape_label.setWordWrap(True)
        shape_form.addRow("", self.shape_label)
        self.suggest_btn = controls.Button("Krümmung vorschlagen")
        self.suggest_btn.setToolTip("Aus dem Bild schätzen: Kanten der Fläche müssen abgewickelt gerade sein")
        self.suggest_btn.clicked.connect(self.suggest_curvature)
        shape_form.addRow("", self.suggest_btn)
        shape_form.addRow(_hint("Im Bild an den türkisen Rauten (Mitte der Ober- und Unterkante) ziehen, bis die "
                                "Linien den Kanten der Fläche folgen. Nach den ersten vier Ecken schlägt das "
                                "Studio die Krümmung selbst vor."))
        layout.addWidget(shape_box)

        track = controls.Section("Erweitert: Tracking")
        form = controls.form(track.body)
        self.smooth_slider = controls.SpinBox()
        self.smooth_slider.setRange(0, 12)
        self.smooth_slider.setSuffix(" Frames zu beiden Seiten")
        self.smooth_slider.setDefault(self.model.smoothing)
        self.smooth_slider.setValue(self.model.smoothing)
        self.smooth_slider.setToolTip("Mittelt die Bewegung der Ecken über Nachbar-Frames, gegen Zittern")
        self.smooth_slider.valueChanged.connect(self.model.set_smoothing)
        form.addRow("Glättung:", self.smooth_slider)
        self.radius_spin = controls.SpinBox()
        self.radius_spin.setRange(4, 60)
        self.search_spin = controls.SpinBox()
        self.search_spin.setRange(4, 120)
        for spin, value in ((self.radius_spin, self.model.radius), (self.search_spin, self.model.search)):
            spin.setSuffix(" px")
            spin.setDefault(value)
            spin.valueChanged.connect(self._apply_tracking_options)
        form.addRow("Vorlage um jede Ecke:", self.radius_spin)
        form.addRow("Suchbereich pro Frame:", self.search_spin)
        layout.addWidget(track)

        anchor = controls.Section("Erweitert: Text beim Start ohne Build")
        anchor_layout = QVBoxLayout(anchor.body)
        self.anchor_label = QLabel("–")
        self.anchor_label.setWordWrap(True)
        anchor_layout.addWidget(self.anchor_label)
        anchor_btn = controls.Button("Anker auf Flächenmitte")
        anchor_btn.clicked.connect(lambda: self.model.set_anchor((0.5, 0.5)))
        anchor_layout.addWidget(anchor_btn)
        layout.addWidget(anchor)
        layout.addStretch(1)

        panel = QScrollArea()
        panel.setWidgetResizable(True)
        panel.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        panel.setFrameShape(QScrollArea.Shape.NoFrame)
        controls.halo_scrollbars(panel)
        panel.setWidget(body)
        return panel

    def _build_actions(self) -> None:
        def add(text: str, shortcut, slot) -> QAction:
            action = QAction(text, self)
            action.setShortcut(QKeySequence(shortcut))
            action.triggered.connect(slot)
            self.addAction(action)
            return action

        add("Öffnen", QKeySequence.StandardKey.Open, self.open_media_dialog)
        add("PNG-Ordner öffnen", "Ctrl+Shift+O", self.open_folder_dialog)
        add("Speichern", QKeySequence.StandardKey.Save, self.save)
        add("Vorheriger Frame", "Left", lambda: self.model.set_frame(self.model.current - 1))
        add("Nächster Frame", "Right", lambda: self.model.set_frame(self.model.current + 1))
        add("Erster Frame", "Home", lambda: self.model.set_frame(0))
        add("Letzter Frame", "End", lambda: self.model.set_frame(self.model.frame_count - 1))
        add("Vorheriger Keyframe", "PgUp", lambda: self._jump_keyframe(-1))
        add("Nächster Keyframe", "PgDown", lambda: self._jump_keyframe(1))
        add("Abspielen", "Space", lambda: self.play_btn.toggle())
        add("Keyframe löschen", "Delete", self.delete_keyframe)
        add("Keyframe setzen", "K", self.pin_keyframe)
        add("Ecke verdeckt", "V", self.toggle_hidden_corner)
        add("Einpassen", "F", self.view.fit)
        add("Ecken anklicken abbrechen", "Escape", self.model.cancel_collecting)
        add("Splash ohne gerechneten Text zeigen", "F5", self.show_splash)
        add("Splash mit gerechnetem Text zeigen", "F6", self.test_run)
        for index, title in enumerate(STEPS):
            add(f"Schritt {index + 1}: {title}", f"Ctrl+{index + 1}", lambda _=False, n=index: self.go_to_step(n))

    def show_status(self, text: str, _timeout_ms: int = 0, level: str = "info") -> None:
        """Meldung in der Statuszeile; lange Meldungen klappen kurz auf."""
        self.last_status = text
        self.status.show_message(text, level)

    def _restore_window(self) -> None:
        geometry = self.settings.blob("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        splitter = self.settings.blob("columns")
        if splitter is not None:
            self.splitter.restoreState(splitter)

    # --------------------------------------------------------------- Schritte

    def go_to_step(self, index: int) -> None:
        self.tabs.setCurrentIndex(max(0, min(self.tabs.count() - 1, index)))
        self.step_bar.set_current(self.tabs.currentIndex())

    def _step_changed(self, *_: object) -> None:
        index = self.tabs.currentIndex()
        self.step_bar.set_current(index)
        self.view.set_mode(MODES[index])
        self.preview_check.setVisible(self.text_step_active())
        self.view.show_preview = self.text_step_active() and self.preview_check.isChecked()
        self.back_btn.setVisible(index > 0)
        self.next_btn.setVisible(index < len(STEPS) - 1)
        if index < len(STEPS) - 1:
            self.next_btn.setText(f"Weiter: {STEPS[index + 1]} ›")
        self._ensure_analysis()
        self._schedule_preview()

    def surface_state(self) -> tuple[str, str]:
        """Zustand und Hinweis zu Schritt 2."""
        model = self.model
        if model.frames is None:
            return OPEN, "erst ein Medium öffnen"
        if model.pending:
            return OPEN, f"Ecke {len(model.pending) + 1} von 4 anklicken"
        if self.tracking_running():
            return OPEN, "wird verfolgt …"
        if not model.complete():
            return OPEN, "vier Ecken im Bild anklicken"
        if model.invalid_frames():
            return WARN, f"Fläche in Frame {model.invalid_frames()[0]} überschlagen"
        unsure = len(model.low_confidence_frames())
        if unsure:
            return WARN, f"{unsure} unsichere Frames ansehen"
        return DONE, f"alle {model.frame_count} Frames verfolgt"

    def _update_steps(self) -> None:
        model, bar = self.model, self.step_bar
        loaded = model.frames is not None
        bar.set_state(0, DONE if loaded else OPEN,
                      f"{model.media_path.name} · {model.frame_count} Frames" if loaded else "PNG-Ordner oder Video öffnen")
        state, hint = self.surface_state()
        bar.set_state(1, state, hint)
        ready = loaded and model.complete() and not model.invalid_frames()
        if not ready:
            text_state = OPEN, "erst die Fläche festlegen" if loaded else "erst ein Medium öffnen"
        elif "look" in model.sections and "text" in model.sections:
            text_state = DONE, TECHNIQUES.get(self.look_panel.technique.currentData(), "")
        else:
            text_state = OPEN, "Technik und Text wählen"
        bar.set_state(2, *text_state)
        if not loaded:
            last = OPEN, "ansehen, speichern, exportieren"
        elif model.dirty:
            last = OPEN, "Änderungen nicht gespeichert"
        elif self._exported is not None:
            last = DONE, f"exportiert nach {self._exported.name}"
        else:
            last = OPEN, "ansehen und exportieren"
        bar.set_state(3, *last)
        self.save_btn.setEnabled(loaded)
        self.save_btn.setText("Projekt speichern *" if model.dirty else "Projekt speichern")
        self.look_panel.set_notice("" if ready else (
            f"Der Text wird auf die Fläche gerechnet, deshalb muss sie zuerst stehen. Es fehlt: {hint}."))

    # ------------------------------------------------------------- Bibliothek

    def add_library_folder(self, folder: Path | None = None) -> None:
        if folder is None:
            start = str(self.library[-1] if self.library else self.assets_dir)
            chosen = QFileDialog.getExistingDirectory(self, "Ordner zur Bibliothek hinzufügen", start)
            if not chosen:
                return
            folder = absolute(chosen)
        folder = absolute(folder)
        if folder not in self.library:
            self.library.append(folder)
            self.settings.set_library_folders(self.library)
        self.rescan_media()

    def remove_library_folder(self) -> None:
        item = self.media_list.currentItem()
        path = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        folder = next((f for f in self.library if path is not None and _inside(path, f)), None)
        if folder is None:
            self.show_status("Erst ein Medium aus dem Ordner wählen, der aus der Bibliothek soll")
            return
        self.library.remove(folder)
        self.settings.set_library_folders(self.library)
        self.rescan_media()
        self.show_status(f"Aus der Bibliothek genommen (Dateien bleiben): {folder}")

    def rescan_media(self) -> None:
        current = self.model.media_path
        self.media_list.clear()
        found: list[Path] = []
        for folder in self.library:
            for path in find_media(folder):
                if path not in found:
                    found.append(path)
                    self._add_media_item(path)
        for path in self._extra_media:
            if path not in found and path.exists():
                self._add_media_item(path)
        names = ", ".join(f.name or str(f) for f in self.library) or "keine – „Ordner +“"
        self.library_label.setText(f"Ordner: {names}")
        self.library_label.setToolTip("\n".join(str(f) for f in self.library))
        if current is not None:
            self._select_item(current)

    def _label(self, path: Path) -> str:
        for folder in self.library:
            if _inside(path, folder):
                rel = path.relative_to(folder)
                label = f"{folder.name}/{rel.as_posix()}" if len(self.library) > 1 else rel.as_posix()
                break
        else:
            label = str(path)
        return label + ("  (PNG-Sequenz)" if path.is_dir() else "")

    def _add_media_item(self, path: Path) -> QListWidgetItem:
        item = QListWidgetItem(self._label(path))
        item.setData(Qt.ItemDataRole.UserRole, path)
        item.setToolTip(str(path))
        self.media_list.addItem(item)
        return item

    def _select_item(self, path: Path) -> None:
        for i in range(self.media_list.count()):
            item = self.media_list.item(i)
            if item.data(Qt.ItemDataRole.UserRole) == path:
                self.media_list.setCurrentItem(item)
                return
        if not any(_inside(path, folder) for folder in self.library) and path not in self._extra_media:
            self._extra_media.append(path)
        self.media_list.setCurrentItem(self._add_media_item(path))

    def _dialog_dir(self) -> str:
        return str(self.library[0] if self.library else self.assets_dir)

    def open_media_dialog(self) -> None:
        file, _ = QFileDialog.getOpenFileName(
            self, "Medium öffnen", self._dialog_dir(), "Videos und Bilder (*.mp4 *.webp *.gif *.png *.jpg *.jpeg *.bmp)"
        )
        if file:
            self.open_media(absolute(file))

    def open_folder_dialog(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Ordner mit PNG-Frames öffnen", self._dialog_dir())
        if folder:
            self.open_media(absolute(folder))

    def open_media(self, path: Path) -> None:
        if path == self.model.media_path:
            self.go_to_step(max(1, self.tabs.currentIndex()))    # schon offen
            return
        if self.export_running():
            self.show_status("Erst den Export abwarten oder abbrechen", level="warning")
            return
        if not self._confirm_discard():
            return
        self.play_btn.setChecked(False)
        self._stop_tracking()
        if self._load_worker is not None:
            self._retire(self._load_worker)
        self._select_item(path)
        self.show_status(f"Lade {path.name} …")
        self.progress.setVisible(True)
        worker = LoadWorker(path)
        worker.progress.connect(self._on_progress)
        worker.loaded.connect(self._on_loaded)
        worker.failed.connect(self._on_load_failed)
        self._load_worker = worker
        worker.start()

    def _on_load_failed(self, message: str) -> None:
        self.progress.setVisible(False)
        controls.inform(self, TITLE, "Medium nicht lesbar.", message, kind="warning")

    def _on_loaded(self, path: Path, stack: core.FrameStack) -> None:
        self.progress.setVisible(False)
        self._forget_analysis()
        if self._playable is not None or self._playable_worker is not None:
            self.splash_panel.close_splash()
            self._forget_playable()
        self._suggest_curvature = self._shape_touched = False
        self.model.load(stack, path)
        self.view.fit()
        message = f"{path.name}: {len(stack)} Frames, {stack.source_size[0]}×{stack.source_size[1]} px"
        project = None
        try:
            project = self.model.load_project_file()
        except ProjectMismatch as exc:
            self._offer_settings(exc)
        except ProjectError as exc:
            controls.inform(self, TITLE, "Projektdatei beschädigt, sie wird nicht geladen.", str(exc), kind="warning")
        if project is not None:
            message += f" · Projekt geladen ({len(self.model.keyframes)} Keyframes)"
            if self.model.dirty:
                message += ", an die neue Bildgröße angepasst"
            self.smooth_slider.blockSignals(True)
            self.smooth_slider.setValue(self.model.smoothing)
            self.smooth_slider.blockSignals(False)
            if self.model.keyframes:
                self._schedule_tracking()     # Treffer-Qualität neu bestimmen
        elif self.model.legacy_track is not None:
            message += " · alte .track.json: deren Textposition wird übernommen"
        if self.model.mirrored():
            message += " · Fläche ist gespiegelt angelegt: „Oben weiterdrehen“ richtet sie auf"
        self._load_look_settings()
        self._exported = None
        self.splash_panel.set_media(path)
        self._loading_config = True       # die Bildrate des MP4 ist keine Änderung am Projekt
        try:
            self.export_panel.set_media(path, stack.source_size)
        finally:
            self._loading_config = False
        self._load_splash_config()
        if self.tabs.currentWidget() is self.source_panel:
            self.tabs.setCurrentWidget(self.surface_panel)   # nächster Schritt
        self.show_status(message)
        self._refresh()
        self._ensure_analysis()
        if self.show_after_load:
            self.show_after_load = False
            QTimer.singleShot(0, self.show_splash)

    def _offer_settings(self, mismatch: ProjectMismatch) -> None:
        """Projekt neben dem Medium passt nicht mehr: wenigstens Text und Look übernehmen?"""
        saved = mismatch.project
        info = (f"{mismatch}. Das Medium wurde wohl neu gerendert, die Fläche musst du neu setzen. "
                "Die alte Projektdatei bleibt beim Speichern als Sicherung erhalten.")
        if not {"text", "look"} & set(saved.sections):
            controls.inform(self, TITLE, "Projektdatei passt nicht zum Medium.", info, kind="warning")
            return
        answer = controls.ask(self, TITLE, "Projektdatei passt nicht zum Medium.", info, kind="warning",
                              buttons=(("adopt", "Schrift und Look übernehmen"), ("new", "Neu beginnen")), default="adopt")
        if answer == "adopt":
            self.model.adopt_settings(saved)

    def _load_splash_config(self) -> None:
        """Einstellungen aus Schritt 4 aus dem Projekt; ohne gelten die aktuellen weiter."""
        panel, model = self.splash_panel, self.model
        self._loading_config = True
        try:
            if model.splash_config:
                panel.apply_config(config_from_dict(model.splash_config))
            elif needs_encoding(model.media_path):
                panel.png_fps.setValue(self.export_panel.fps_spin.value())
        except (TypeError, ValueError) as exc:
            panel.log(f"Splash-Einstellungen im Projekt ungültig, sie bleiben wie eingestellt: {exc}")
        finally:
            self._loading_config = False

    def _config_edited(self) -> None:
        if self._loading_config or self.model.frames is None:
            return
        try:
            self.model.set_splash_config(config_to_dict(self.splash_panel.current_config()))
        except ValueError:
            pass                          # gerade halb getippt (z. B. Farbe) – gemeldet wird es beim Zeigen

    # -------------------------------------------------------------- Tracking

    def _schedule_tracking(self) -> None:
        if self.model.keyframes:
            self._track_timer.start()

    def _start_tracking(self) -> None:
        model = self.model
        if model.frames is None or not model.keyframes:
            return
        self._stop_tracking(keep_timer=True)
        self._generation += 1
        worker = TrackWorker(self._generation, model.frames.gray, model.keyframes, model.radius, model.search,
                             model.hidden)
        worker.progress.connect(self._on_progress)
        worker.done.connect(self._on_tracked)
        worker.failed.connect(lambda m: self.show_status(f"Tracking fehlgeschlagen: {m}", 8000))
        worker.finished.connect(lambda w=worker: self._on_worker_finished(w))
        self._track_worker = worker
        self._track_started = time.monotonic()
        self.progress.setVisible(True)
        worker.start()
        self._refresh()

    def _stop_tracking(self, *, keep_timer: bool = False) -> None:
        if not keep_timer:
            self._track_timer.stop()
        if self._track_worker is not None:
            self._retire(self._track_worker)
            self._track_worker = None

    def _retire(self, worker: QThread) -> None:
        """Läufer abbrechen, aber erst freigeben, wenn er wirklich fertig ist."""
        worker.requestInterruption()
        if worker.isRunning():
            self._old_workers.append(worker)
            worker.finished.connect(lambda w=worker: self._old_workers.remove(w) if w in self._old_workers else None)

    def _on_tracked(self, generation: int, result: core.QuadTrackResult) -> None:
        if generation != self._generation:
            return
        self.model.set_result(result)
        unsure = len(self.model.low_confidence_frames())
        seconds = time.monotonic() - self._track_started
        self.show_status(
            f"Fläche verfolgt in {seconds:.1f} s" + (f" · {unsure} unsichere Frames" if unsure else ""), 8000
        )
        if self._suggest_curvature:
            self.suggest_curvature()

    def _on_worker_finished(self, worker: TrackWorker) -> None:
        if worker is self._track_worker:
            self._track_worker = None
            self.progress.setVisible(False)
            self._refresh()
            self._ensure_analysis()

    def tracking_running(self) -> bool:
        return self._track_timer.isActive() or (self._track_worker is not None and self._track_worker.isRunning())

    def wait_for_tracking(self, timeout_ms: int = 20_000) -> bool:
        """Für Tests: wartet, bis die Fläche fertig verfolgt ist."""
        from PyQt6.QtWidgets import QApplication

        deadline = time.monotonic() + timeout_ms / 1000
        while self.tracking_running() and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        QApplication.processEvents()
        return not self.tracking_running()

    def _on_progress(self, done: int, total: int) -> None:
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(done)

    def _on_corners_placed(self) -> None:
        """Erste Fläche des Mediums: nach dem Verfolgen gleich die Krümmung vorschlagen."""
        if len(self.model.keyframes) == 1 and not self._shape_touched and not self.model.shape.curved:
            self._suggest_curvature = True

    def suggest_curvature(self) -> None:
        """Krümmung im Hintergrund aus dem Bild schätzen und eintragen."""
        model = self.model
        geometry = model.geometry()
        if geometry is None or not model.complete() or self.tracking_running() and not self._suggest_curvature:
            self.show_status("Krümmung vorschlagen: erst die Fläche vollständig verfolgen lassen")
            return
        self._suggest_curvature = False
        if self._curvature_worker is not None:
            self._retire(self._curvature_worker)
        unsure = set(model.low_confidence_frames())
        usable = [i for i in range(model.frame_count) if i not in unsure]
        worker = CurvatureWorker(model.surface_version, model.frames.gray, model.quads(), usable,
                                 model.source_size, geometry[1])
        worker.done.connect(self._on_curvature)
        self._curvature_worker = worker
        worker.start()

    def _on_curvature(self, version: int, shape: SurfaceShape | None) -> None:
        if version != self.model.surface_version:
            return                        # Fläche inzwischen geändert
        if shape is None:
            self.show_status("Krümmung nicht erkennbar (keine durchgehenden Kanten) – im Bild an den Rauten ziehen")
            return
        self.model.set_shape(replace(shape, focal=self.model.shape.focal))
        self.show_status(f"Krümmung vorgeschlagen: {shape.curvature:.0f}° – im Bild an den Rauten nachziehen"
                         if shape.curved else "Krümmung: Fläche wirkt flach – sonst im Bild an den Rauten ziehen")

    def wait_for_curvature(self, timeout_ms: int = 20_000) -> bool:
        """Für Tests: wartet auf Verfolgung und Krümmungs-Vorschlag."""
        from PyQt6.QtWidgets import QApplication

        deadline = time.monotonic() + timeout_ms / 1000
        while time.monotonic() < deadline:
            QApplication.processEvents()
            worker = self._curvature_worker
            if not (self.tracking_running() or self._suggest_curvature or (worker is not None and worker.isRunning())):
                QApplication.processEvents()
                return True
            time.sleep(0.01)
        return False

    def _shape_by_hand(self) -> None:
        self._shape_touched, self._suggest_curvature = True, False

    def _shape_edited(self) -> None:
        self._shape_by_hand()
        self.model.set_shape(replace(self.model.shape, curvature=self.curvature_spin.value(),
                                     focal=float(self.focal_spin.value())))

    def _apply_tracking_options(self) -> None:
        self.model.set_tracking_options(self.radius_spin.value(), self.search_spin.value())

    # ------------------------------------------------- Analyse und Vorschau

    def text_step_active(self) -> bool:
        """Schritt 3 oder 4: Dort ist der gerechnete Text zu sehen."""
        return self.tabs.currentWidget() in (self.look_panel, self.splash_panel)

    def _forget_analysis(self) -> None:
        if self._analysis_worker is not None:
            self._retire(self._analysis_worker)
            self._analysis_worker = None
        self._crops = self._analysis = self._suggestions = self._renderer = None
        self._analysed_version = -1
        if self._thumb_worker is not None:
            self._retire(self._thumb_worker)
            self._thumb_worker = None
        self._thumb_gen += 1
        self.view.text_box = self.view.text_size = None
        self.look_panel.set_analysis(None)
        self.look_panel.gallery.clear_thumbnails()
        self.view.set_preview(-1, None)
        self.look_panel.set_analysis_text("Noch nicht analysiert – erst die Fläche vollständig verfolgen.", suggestions=False)
        self.look_panel.set_critical_frames([])

    def _load_look_settings(self) -> None:
        """Einstellungen aus dem Projekt in Schritt 3; ohne Projekt-Einstellungen die Standardwerte."""
        try:
            spec = TextSpec.from_dict(self.model.sections.get("text"))
            look = Look.from_dict(self.model.sections.get("look"))
        except (TypeError, ValueError) as exc:
            self.show_status(f"Text-/Look-Einstellungen im Projekt ungültig, Standardwerte: {exc}", 8000)
            spec, look = TextSpec(), Look()
        self.look_panel.set_settings(spec, look)
        self.look_panel.set_sample(self.model.preview_text)
        self.splash_panel.sample_text.set_sample(self.model.preview_text)
        self.view.set_look(spec, look, light_used=self.look_panel.uses_light())

    def analysis_running(self) -> bool:
        return self._analysis_timer.isActive() or (
            self._analysis_worker is not None and self._analysis_worker.isRunning()
        )

    def _ensure_analysis(self, *, force: bool = False) -> None:
        """Fläche messen, sobald sie gebraucht wird und die Fläche sich geändert hat."""
        if self.model.frames is None or not (self.text_step_active() or force):
            return
        if not force and self._analysed_version == self.model.surface_version:
            return
        self._analysis_timer.start()

    def _start_analysis(self) -> None:
        model = self.model
        if self.tracking_running():
            return                        # nach dem Tracking geht es von selbst weiter
        try:
            project = model.to_project()
        except ValueError as exc:
            self.look_panel.set_analysis_text(f"Noch nicht möglich: {exc}", suggestions=False)
            return
        if self._analysis_worker is not None:
            self._retire(self._analysis_worker)
        self._analysis_gen += 1
        worker = AnalysisWorker(self._analysis_gen, model.media_path, project)
        worker.progress.connect(self._on_progress)
        worker.done.connect(lambda g, c, a, sug, v=model.surface_version: self._on_analysed(g, c, a, sug, v))
        worker.failed.connect(self._on_analysis_failed)
        worker.finished.connect(lambda: self.progress.setVisible(self.tracking_running()))
        self._analysis_worker = worker
        self.look_panel.set_analysis_text("Fläche wird gemessen …", suggestions=False)
        self.progress.setVisible(True)
        worker.start()

    def _on_analysis_failed(self, generation: int, message: str) -> None:
        if generation == self._analysis_gen:
            self.look_panel.set_analysis_text(f"Analyse fehlgeschlagen: {message}", suggestions=False)

    def _on_analysed(self, generation: int, crops, analysis, suggestions, version: int) -> None:  # noqa: ANN001
        if generation != self._analysis_gen:
            return
        self._crops, self._analysis, self._suggestions = crops, analysis, suggestions
        self._analysed_version = version
        self._renderer = None
        a, sug = analysis, suggestions
        lines = [
            f"{sug.material} · Seitenverhältnis {a.aspect:.2f} · Glanz {a.gloss:.2f}"
            + (f" · gebogen {a.shape.curvature:.0f}°, Brennweite {a.focal:.0f} px" if a.shape.curved else ""),
            f"Unschärfe {a.blur_equivalent.min():.1f}–{a.blur_equivalent.max():.1f} px · Verschluss {a.shutter:.2f}"
            f" · Rauschen bis {a.noise.max() * 255:.1f}/255",
            f"Vorschlag: {TECHNIQUES[sug.technique]}, Farbe {sug.color}, Schrift {sug.font}, Licht von {sug.light_from:.0f}°",
            *(f"Hinweis: {note}" for note in sug.notes),
        ]
        self.look_panel.set_analysis_text("\n".join(lines), suggestions=True)
        self.look_panel.set_critical_frames(critical_frame_reasons(analysis))
        self.look_panel.set_analysis(analysis, suggestions.ranking)
        self._start_thumbnails()
        if "look" not in self.model.sections and "text" not in self.model.sections:
            self.apply_suggestions()     # noch nichts eingestellt: mit den Vorschlägen beginnen
        self._schedule_preview()

    def _start_thumbnails(self) -> None:
        """Galerie mit Bildern auf der eigenen Fläche füllen, Vorschläge zuerst."""
        if self._thumb_worker is not None:
            self._retire(self._thumb_worker)
        self._thumb_gen += 1
        ranking = self._suggestions.ranking
        order = [*ranking, *(t for t in TECHNIQUES if t not in ranking)]
        worker = ThumbWorker(self._thumb_gen, self._crops[self._analysis.sharpest], self._analysis, order)
        worker.done.connect(self._on_thumbnail)
        self._thumb_worker = worker
        worker.start(QThread.Priority.LowPriority)

    def _on_thumbnail(self, generation: int, technique: str, image) -> None:  # noqa: ANN001
        if generation == self._thumb_gen:
            self.look_panel.gallery.set_thumbnail(technique, image)

    def apply_suggestions(self) -> None:
        if self._suggestions is None:
            return
        spec, look = suggested_settings(self._suggestions)
        self.look_panel.set_settings(spec, look)
        self._settings_edited()

    def _settings_edited(self) -> None:
        try:
            spec, look = self.look_panel.spec(), self.look_panel.look()
        except ValueError as exc:
            self.look_panel.set_check_text(f"Ungültige Einstellung: {exc}")
            return
        self.model.set_section("text", spec.to_dict())
        self.model.set_section("look", look.to_dict())
        self.view.set_look(spec, look, light_used=self.look_panel.uses_light())
        self._update_steps()
        self._schedule_preview()

    def _content_edited(self, source: SampleText) -> None:
        """Text in Schritt 3 oder 4 geändert: im anderen nachziehen, Vorschau neu."""
        sample = source.sample()
        for target in (self.look_panel.sample_text, self.splash_panel.sample_text):
            if target is not source:
                target.set_sample(sample)
        self.model.set_preview_text(sample)
        self._schedule_preview()

    def current_content(self) -> TextContent:
        """Der Text, den Vorschau und Testlauf einbrennen (mit dem Versions-Format des Splash).

        :raises ValueError: Versions-Format kaputt.
        """
        return self.splash_panel.content()

    def _toggle_preview(self, on: bool) -> None:
        self.view.show_preview = on and self.text_step_active()
        self.view.update()
        self._schedule_preview()

    def _schedule_preview(self) -> None:
        if self._analysis is not None and self.preview_check.isChecked() and self.text_step_active():
            self._preview_timer.start()

    def preview_running(self) -> bool:
        return self._preview_timer.isActive() or (self._preview_worker is not None and self._preview_worker.isRunning())

    def _start_preview(self) -> None:
        if self._analysis is None or self._crops is None or self.model.frames is None:
            return
        try:
            spec, look, content = self.look_panel.spec(), self.look_panel.look(), self.current_content()
        except ValueError as exc:
            self.look_panel.set_check_text(f"Ungültige Einstellung: {exc}")
            return
        if self._preview_worker is not None and self._preview_worker.isRunning():
            self._preview_timer.start()   # erst den laufenden Frame fertig rechnen lassen
            return
        frame = self.model.current
        self._preview_gen += 1
        worker = PreviewWorker(self._preview_gen, self._crops[frame], self._analysis,
                               content, spec, look, self._renderer)
        worker.done.connect(lambda g, r, ren, f=frame: self._on_preview(g, r, ren, f))
        worker.failed.connect(lambda g, m: self.look_panel.set_check_text(f"Vorschau fehlgeschlagen: {m}"))
        self._preview_worker = worker
        worker.start()

    def _on_preview(self, generation: int, rendered, renderer, frame: int) -> None:  # noqa: ANN001
        self._renderer = renderer
        if generation != self._preview_gen:
            return
        self.view.set_preview(frame, rendered.rgba, rendered.origin)
        smallest, worst = legibility(renderer.layout, self._analysis, renderer.size[1])
        notes = [f"Kleinste Versalhöhe {smallest:.1f} px (Frame {worst})"
                 + (" – zu klein, größer oder weniger Zeilen" if smallest < MIN_LEGIBLE_PX else "")]
        layout, (width, height) = renderer.layout, renderer.size
        self.view.text_size = layout.title_px * renderer.spec.title_scale / height
        if layout.lines:
            boxes = [line.box for line in layout.lines]
            self.view.text_box = (min(b[0] for b in boxes) / width, min(b[1] for b in boxes) / height,
                                  max(b[2] for b in boxes) / width, max(b[3] for b in boxes) / height)
        if layout.fits and self.view.text_size < 0.97 * renderer.spec.max_size:
            notes.append("Der Text füllt die Zone – für größere Schrift die Zone an den Ecken aufziehen")
        if not layout.fits:
            notes.append("Der Text passt selbst in kleinster Schrift nicht in die Zone")
        if renderer.look.occlusion:
            notes.append(f"In Frame {frame} verdeckt: {rendered.occluded:.0%}")
        if self._analysed_version != self.model.surface_version:
            notes.append("Fläche seit der Messung geändert – wird neu gemessen")
        self.look_panel.set_check_text("\n".join(notes))

    def wait_for_preview(self, timeout_ms: int = 30_000) -> bool:
        """Für Tests: wartet auf Analyse und Vorschau."""
        from PyQt6.QtWidgets import QApplication

        deadline = time.monotonic() + timeout_ms / 1000
        quiet = 0                         # mehrmals nacheinander ruhig: Signale zwischen den Schritten abwarten
        while quiet < 5 and time.monotonic() < deadline:
            QApplication.processEvents()
            busy = self.analysis_running() or self.preview_running() or self.tracking_running()
            quiet = 0 if busy else quiet + 1
            time.sleep(0.01)
        return quiet >= 5

    # ------------------------------------------------------ Splash testen

    def work_dir(self, media: Path) -> Path:
        """Arbeitsordner für Testläufe dieses Mediums; das Overlay darin dient zugleich als Cache."""
        digest = hashlib.sha1(str(media).lower().encode()).hexdigest()[:8]
        return self.work_root / f"{media.stem}-{digest}"

    def _write_work_project(self, project) -> Path:  # noqa: ANN001 – SplashProject
        """Aktuellen (auch ungespeicherten) Stand als Projekt in den Arbeitsordner schreiben."""
        media = self.model.media_path
        folder = self.work_dir(media)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / project_path(media).name
        save_project(project, path)
        return path

    def _runtime_text_info(self) -> str:
        """Wohin der Laufzeit-Text gehört – für die Medien-Infos in Schritt 4."""
        model = self.model
        if model.frames is None:
            return "–"
        if model.quads() is not None:
            return f"folgt der Fläche, Anker {anchor_text(model.anchor)}"
        if model.legacy_track is not None:
            return f"folgt dem Punkt aus {sidecar_path(model.media_path).name} (noch keine Fläche)"
        return "fest an text_position (keine Fläche)"

    def show_splash(self) -> None:
        """F5: wie beim Start aus dem Quellcode – Laufzeit-Text, folgt dem aktuellen Stand der Fläche."""
        panel = self.splash_panel
        media = self.model.media_path
        if not self._playable_ready(self.show_splash):
            return
        tracking = None
        if media is not None and not panel.no_media.isChecked():
            if self.tracking_running():
                self.wait_for_tracking()
            try:
                tracking = self._write_work_project(self.model.to_project())
            except InvalidSurface as exc:
                panel.log(f"Fläche ungültig, der Text folgt ihr nicht: {exc}")
            except ValueError:
                pass                      # noch keine Fläche: wie im Programm (Projekt/.track.json daneben)
            if tracking is None and is_video(media):      # neben den Vorschau-Bildern liegt nichts
                tracking = next((p for p in (project_path(media), sidecar_path(media)) if p.is_file()), None)
        panel.show_splash(media, tracking=tracking, label="Laufzeit-Text", **self._playable_args())

    # -- MP4 für die Splash-Vorschau

    def _playable_ready(self, then: Callable[[], None]) -> bool:
        """True: gleich zeigen. Sonst werden die Bilder des MP4 vorbereitet und danach ``then`` gerufen."""
        media = self.model.media_path
        if media is None or not is_video(media) or self.splash_panel.no_media.isChecked():
            return True
        if self._playable is not None and self._playable[0] == media:
            return True
        self._playable_then = then            # zuletzt gewünschte Vorschau
        if self._playable_worker is not None:
            return False
        worker = PlayableWorker(media, self.work_dir(media) / "frames")
        worker.progress.connect(self._on_playable_progress)
        worker.done.connect(lambda w=worker: self._on_playable(w))
        worker.failed.connect(lambda message: self.splash_panel.log(f"Vorschau nicht möglich: {message}"))
        worker.finished.connect(lambda w=worker: self._on_playable_finished(w))
        self._playable_worker = worker
        self.progress.setVisible(True)
        worker.start()
        return False

    def _playable_args(self) -> dict:
        if self._playable is None or self._playable[0] != self.model.media_path:
            return {}
        return {"frames": self._playable[1], "fps": self.export_panel.source_fps}

    def _on_playable_progress(self, done: int, total: int) -> None:
        self._on_progress(done, total)
        self.show_status(f"Video für die Vorschau vorbereiten {done}/{total}")

    def _on_playable(self, worker: PlayableWorker) -> None:
        if worker is self._playable_worker:
            self._playable = (worker.media, worker.folder)

    def _on_playable_finished(self, worker: PlayableWorker) -> None:
        if worker is not self._playable_worker:
            return                            # inzwischen ein anderes Medium offen
        self._playable_worker = None
        self.progress.setVisible(self.tracking_running() or self.analysis_running())
        if self._playable is not None and self._playable_then is not None:
            self._playable_then()

    def _forget_playable(self) -> None:
        """Vorschau-Bilder eines MP4 löschen – sie sind groß und schnell neu gemacht."""
        folders = [self._playable[1]] if self._playable is not None else []
        if self._playable_worker is not None:
            worker, self._playable_worker = self._playable_worker, None
            worker.requestInterruption()
            worker.wait()
            folders.append(worker.folder)
        self._playable = self._playable_then = None
        for folder in folders:
            shutil.rmtree(folder, ignore_errors=True)

    def bake_running(self) -> bool:
        return self._bake_worker is not None and self._bake_worker.isRunning()

    def test_run(self) -> None:
        """F6: Overlay mit dem aktuellen Text rechnen wie der Build, dann den Splash damit zeigen."""
        panel = self.splash_panel
        if self.bake_running():
            panel.log("Testlauf läuft schon …")
            return
        media = self.model.media_path
        if media is None:
            panel.log("Testlauf: erst ein Medium öffnen")
            return
        if not self._playable_ready(self.test_run):
            return
        if self.tracking_running():
            self.wait_for_tracking()
        try:
            project = self.model.to_project()
        except ValueError as exc:
            panel.log(f"Testlauf nicht möglich: {exc}")
            return
        if "text" not in project.sections or "look" not in project.sections:
            panel.log("Testlauf nicht möglich: Schrift und Look fehlen – in Schritt 3 einstellen")
            return
        try:
            content = self.current_content()
            panel.current_config()
            panel.current_link(content.link_text)
        except ValueError as exc:
            panel.log(f"Ungültige Einstellung: {exc}")
            return
        project_file = self._write_work_project(project)
        worker = BakeWorker(project_file, media, content, project_file.parent)
        worker.progress.connect(self._on_bake_progress)
        worker.done.connect(lambda result, m=media, p=project_file, c=content: self._on_baked(result, m, p, c))
        worker.failed.connect(self._on_bake_failed)
        worker.finished.connect(self._on_bake_finished)
        self._bake_worker = worker
        panel.test_btn.setEnabled(False)
        panel.test_btn.start_busy()
        self.progress.setVisible(True)
        panel.log(f"Testlauf: Overlay für „{content.program_name}“ in {project_file.parent}")
        worker.start()

    def _on_bake_progress(self, stage: str, done: int, total: int) -> None:
        self.progress.setMaximum(max(total, 1))
        self.progress.setValue(done)
        self.show_status(f"Testlauf: {stage}" + (f" {done}/{total}" if total > 1 else " …"))

    def _on_baked(self, result, media: Path, project_file: Path, content: TextContent) -> None:  # noqa: ANN001
        panel = self.splash_panel
        source = "aus dem Cache" if result.cached else f"gerechnet in {result.seconds:.1f} s"
        size = result.overlay.stat().st_size / 1e6
        panel.log(f"Overlay {result.overlay.name}: {result.frames} Frames, {result.box[0]}×{result.box[1]} px, "
                  f"{size:.1f} MB, {source}")
        self.show_status(f"Testlauf: Overlay {source}", 6000)
        if media != self.model.media_path:
            return                        # inzwischen ein anderes Medium offen
        if not panel.use_overlay.isChecked():
            panel.log("use_overlay ist aus – der Splash zeichnet den Text zur Laufzeit")
        panel.show_splash(media, tracking=project_file, overlay=result.metadata, content=content,
                          label="wie AUTOBUILD", **self._playable_args())

    def _on_bake_failed(self, message: str) -> None:
        self.splash_panel.log(f"Testlauf fehlgeschlagen: {message}")
        self.show_status(f"Testlauf fehlgeschlagen: {message}", 8000)

    def _on_bake_finished(self) -> None:
        self._bake_worker = None
        self.splash_panel.test_btn.setEnabled(True)
        self.splash_panel.test_btn.stop_busy()
        self.progress.setVisible(self.tracking_running() or self.analysis_running())

    def wait_for_bake(self, timeout_ms: int = 60_000) -> bool:
        """Für Tests: wartet, bis der Testlauf fertig gerechnet ist."""
        from PyQt6.QtWidgets import QApplication

        deadline = time.monotonic() + timeout_ms / 1000
        while self._bake_worker is not None and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        QApplication.processEvents()
        return self._bake_worker is None

    # -------------------------------------------------------------- Export

    def export_running(self) -> bool:
        return self._export_worker is not None

    def export(self, video_only: bool = False) -> None:
        """Schritt 4: Video und Projekt (auf Wunsch mit Overlay) in den gewählten Ordner schreiben."""
        panel, media = self.export_panel, self.model.media_path
        if media is None or self.export_running():
            return
        project = content = None
        if not video_only:
            if self.tracking_running():
                self.wait_for_tracking()
            try:
                project = self.model.to_project()
            except ValueError as exc:
                controls.inform(self, TITLE, "Es fehlt noch die Fläche.", str(exc), kind="warning")
                self.go_to_step(1)
                return
            if "text" not in project.sections or "look" not in project.sections:
                controls.inform(self, TITLE, "Es fehlen noch Schrift und Technik.",
                                "Wähle sie in Schritt 3, der Build braucht beides.", kind="warning")
                self.go_to_step(2)
                return
        try:
            targets = panel.targets(video_only=video_only)
            if panel.overlay_check.isChecked() and not video_only:
                content = self.current_content()
        except ValueError as exc:
            panel.show_message(f"Nicht exportiert: {exc}")
            return
        existing = [path.name for path in targets if path != media and path.exists()]
        if existing and controls.ask(self, TITLE, "Vorhandene Dateien überschreiben?",
                                     f"In {targets[0].parent}: {', '.join(existing)}", kind="warning") != "yes":
            return
        panel.remember()
        worker = ExportWorker(media, project, targets[0].parent, panel.name_edit.text(), panel.options(), content)
        worker.progress.connect(panel.show_progress)
        worker.log.connect(self.splash_panel.log)
        worker.done.connect(self._on_exported)
        worker.failed.connect(lambda message: panel.show_message(f"Export fehlgeschlagen: {message}"))
        worker.cancelled.connect(lambda: panel.show_message("Export abgebrochen"))
        worker.finished.connect(self._on_export_finished)
        self._export_worker = worker
        panel.set_running(True)
        self.show_status(f"Exportiere nach {targets[0].parent} …")
        worker.start()

    def cancel_export(self) -> None:
        if self._export_worker is not None:
            self._export_worker.requestInterruption()
            self.show_status("Export wird abgebrochen …")

    def _on_exported(self, result) -> None:  # noqa: ANN001 – ExportResult
        if len(result.files) > 1:
            self._exported = result.folder
        self.export_panel.show_result(result)
        self.show_status(f"Exportiert: {', '.join(path.name for path in result.files)}")
        self._update_steps()

    def _on_export_finished(self) -> None:
        self._export_worker = None
        self.export_panel.set_running(False)

    def wait_for_export(self, timeout_ms: int = 60_000) -> bool:
        """Für Tests: wartet, bis der Export fertig ist."""
        from PyQt6.QtWidgets import QApplication

        deadline = time.monotonic() + timeout_ms / 1000
        while self.export_running() and time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)
        return not self.export_running()

    # ---------------------------------------------------------- Bedienung

    def start_new_quad(self) -> None:
        """Die nächsten vier Klicks setzen im aktuellen Frame eine neue Fläche (Esc bricht ab)."""
        if self.model.frames is None:
            return
        self.model.start_collecting()
        self.view.setFocus()
        self.show_status("Vier Ecken anklicken, Reihenfolge egal – Esc bricht ab", 8000)

    def pin_keyframe(self) -> None:
        if self.model.pin_keyframe(self.model.current):
            self.show_status(f"Keyframe in Frame {self.model.current} gesetzt", 4000)

    def toggle_hidden_corner(self) -> None:
        """V: Die Ecke unter der Maus ist verdeckt bzw. wieder sichtbar."""
        corner = self.view.corner_at(QPointF(self.view.mapFromGlobal(QCursor.pos())))
        if corner is None:
            self.show_status("Maus auf eine Ecke halten und V drücken", 4000)
            return
        hidden = corner not in self.model.hidden
        self.model.set_hidden(corner, hidden)
        self.show_status(f"Ecke {corner + 1} " + ("ist verdeckt und wird berechnet" if hidden else "wird wieder gesucht"), 4000)

    def turn_surface(self) -> None:
        turned, curved = not self.model.mirrored(), self.model.shape.curved
        if self.model.turn_surface() and turned and curved:
            self._suggest_curvature = True    # andere Achse: neu schätzen

    def delete_keyframe(self) -> None:
        if self.model.remove_keyframe(self.model.current):
            self.show_status(f"Keyframe in Frame {self.model.current} gelöscht", 4000)

    def _clear_keyframes(self) -> None:
        if self.model.keyframes and controls.ask(self, TITLE, "Alle Keyframes löschen?") == "yes":
            self._stop_tracking()
            self.model.clear_keyframes()

    def _jump_keyframe(self, direction: int) -> None:
        keys = sorted(self.model.keyframes)
        current = self.model.current
        target = [k for k in keys if (k > current if direction > 0 else k < current)]
        if target:
            self.model.set_frame(target[0] if direction > 0 else target[-1])

    def jump_to_unsure(self) -> None:
        unsure = self.model.low_confidence_frames()
        later = [f for f in unsure if f > self.model.current]
        if unsure:
            self.model.set_frame((later or unsure)[0])

    def _toggle_play(self, playing: bool) -> None:
        self.play_btn.setText("⏸" if playing else "▶")
        if playing and self.model.frames is not None:
            delays = [d for d in self.model.frames.delays_ms if d > 0]
            self._play_timer.start(int(sum(delays) / len(delays)) if delays else 33)
        else:
            self._play_timer.stop()

    def _play_tick(self) -> None:
        if self.model.frame_count:
            self.model.set_frame((self.model.current + 1) % self.model.frame_count)

    # ------------------------------------------------------------- Speichern

    def save(self) -> bool:
        path = self.model.project_file()
        if path is None:
            return False
        if self.tracking_running():
            self.wait_for_tracking()
        try:
            project = self.model.to_project()
        except InvalidSurface as exc:
            self.model.set_frame(exc.frames[0])
            controls.inform(self, TITLE, "Nicht gespeichert.", str(exc), kind="warning")
            return False
        except ValueError as exc:
            controls.inform(self, TITLE, "Nicht gespeichert.", str(exc), kind="warning")
            return False
        note = ""
        if self.model.replaces_foreign and path.is_file():
            note = f" · altes Projekt gesichert als {self._back_up(path).name}"
        save_project(project, path)
        self.model.mark_saved()
        self.show_status(f"Gespeichert: {path}{note}", 6000)
        self._refresh()
        return True

    @staticmethod
    def _back_up(path: Path) -> Path:
        """Projekt eines anderen Renderings nicht überschreiben, sondern daneben aufheben."""
        number = 1
        while (backup := path.with_name(f"{path.name}.alt{number}")).exists():
            number += 1
        path.rename(backup)
        return backup

    def _confirm_discard(self) -> bool:
        if not self.model.dirty:
            return True
        answer = controls.ask(
            self, TITLE, "Ungespeicherte Änderungen am Projekt speichern?",
            buttons=(("save", "Speichern"), ("discard", "Verwerfen"), ("cancel", "Abbrechen")), default="save",
        )
        if answer == "save":
            return self.save()
        return answer == "discard"

    # --------------------------------------------------------------- Anzeige

    def _update_title(self) -> None:
        self._update_steps()
        name = self.model.media_path.name if self.model.media_path is not None else "kein Medium"
        self.setWindowTitle(f"{TITLE} – {name}{' *' if self.model.dirty else ''} – {self._version}")

    def _refresh(self) -> None:
        model = self.model
        loaded = model.frames is not None
        self.frame_label.setText(f"Frame {model.current} / {model.frame_count - 1}" if loaded else "–")
        if loaded:
            w, h = model.source_size
            self.media_info.setText(f"{model.media_path.name}\n{model.frame_count} Frames · {w}×{h} px")
        for corner, check in enumerate(self.hidden_checks):
            check.setChecked(corner in model.hidden)     # mit Signal: Das Kästchen zeichnet sich darüber neu
        keys = sorted(model.keyframes)
        self.keys_label.setText(
            f"{len(keys)} Keyframe(s): {', '.join(map(str, keys[:12]))}{' …' if len(keys) > 12 else ''}" if keys
            else "noch keine – vier Ecken anklicken"
        )
        self.delete_btn.setEnabled(model.current in model.keyframes)
        has_quad = model.quad(model.current) is not None
        self.pin_btn.setEnabled(has_quad and model.current not in model.keyframes)
        self.turn_btn.setEnabled(has_quad)
        self.suggest_btn.setEnabled(has_quad)
        for spin, value in ((self.radius_spin, model.radius), (self.search_spin, model.search)):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        unsure = model.low_confidence_frames()
        if self.tracking_running():
            state = "wird verfolgt …"
        elif model.result is not None:
            worst = float(model.result.confidence.min())
            state = f"alle Frames verfolgt, schlechtester Treffer {worst:.2f}"
            state += f" · {len(unsure)} unsicher" if unsure else " · alles sicher"
        elif model.stored is not None:
            state = "aus der Projektdatei"
        else:
            state = "Noch keine Fläche"
        self.track_state.setText(state)
        self.next_unsure_btn.setVisible(bool(unsure))
        shape = model.shape
        for spin, value in ((self.curvature_spin, shape.curvature), (self.focal_spin, int(round(shape.focal)))):
            if spin.value() != value:
                spin.blockSignals(True)
                spin.setValue(value)
                spin.blockSignals(False)
        geometry = model.geometry()
        if geometry is None:
            self.shape_label.setText("–")
        elif shape.curved:
            source = "vorgegeben" if shape.focal else "geschätzt"
            bow = shape.bow_at(model.current)
            arc = "Bogen aus der Perspektive" if bow is None else f"Bogen {bow * 100:+.1f} %"
            self.shape_label.setText(f"{arc} · gebogen, {'nach vorn gewölbt' if shape.curvature > 0 else 'hohl'} · abgewickelt {geometry[0]:.2f} : 1 · Brennweite {geometry[1]:.0f} px ({source})")
        else:
            self.shape_label.setText(f"flach · Seitenverhältnis {geometry[0]:.2f} : 1")
        self.anchor_label.setText(
            f"Anker: {anchor_text(model.anchor)} · Umschalt + Ziehen im Bild verschiebt ihn. "
            "Nur für den Start ohne Build; mit gerechnetem Overlay steht der Text auf der Fläche."
        )
        path = model.project_file()
        if path is not None:
            exists = "vorhanden" if path.is_file() else "neu"
            self.export_panel.project_label.setText(
                f"{path.name} neben dem Medium ({exists}). Enthält Fläche, Text, Technik und Splash-Einstellungen.")
        self.splash_panel.set_text_info(self._runtime_text_info())
        self._update_title()

    # ---------------------------------------------------------------- Events

    def dragEnterEvent(self, event: QDragEnterEvent | None) -> None:
        if event is not None and event.mimeData() is not None and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event: QDropEvent | None) -> None:
        if event is None or event.mimeData() is None:
            return
        paths = [absolute(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            self.open_media(paths[0])

    def closeEvent(self, event: QCloseEvent | None) -> None:
        if self.export_running() and controls.ask(
            self, TITLE, "Der Export läuft noch. Abbrechen und schließen?", kind="warning"
        ) != "yes" or not self._confirm_discard():
            if event is not None:
                event.ignore()
            return
        self.settings.set_blob("geometry", self.saveGeometry())
        self.settings.set_blob("columns", self.splitter.saveState())
        self.settings.sync()
        self._play_timer.stop()
        self._stop_tracking()
        self._analysis_timer.stop()
        self._preview_timer.stop()
        self.splash_panel.shutdown()
        self._forget_playable()
        for worker in [self._load_worker, self._track_worker, self._curvature_worker, self._analysis_worker, self._preview_worker,
                       self._bake_worker, self._export_worker, self._thumb_worker, *self._old_workers]:
            if worker is not None:
                worker.requestInterruption()
                worker.wait()
        super().closeEvent(event)
