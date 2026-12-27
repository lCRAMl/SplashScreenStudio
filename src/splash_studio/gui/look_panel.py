"""Schritt „Text“: Inhalt, Technik, Schrift und Zone – mit Vorschlägen aus der Analyse."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QColor
from PyQt6.QtWidgets import (
    QColorDialog,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from splash_studio.bake import FONTS, TECHNIQUES, Look, TextContent, TextSpec
from splash_studio.bake.techniques import ANIMATIONS, CATALOG, adapted
from splash_studio.bake.text import ALIGNS, VERTICALS

from . import controls
from .gallery import TechniqueGallery

ALIGN_NAMES = {"left": "links", "center": "mittig", "right": "rechts"}
VERTICAL_NAMES = {"top": "oben", "center": "Mitte", "bottom": "unten"}
CUSTOM_FONT = "__custom__"
DEFAULT_SAMPLE = {"name": "Gallery Downloader", "version": "v1.0.0", "line": "", "link": "Commit 0000000"}


def _spin(low: float, high: float, step: float, decimals: int = 2, suffix: str = "") -> controls.DoubleSpinBox:
    spin = controls.DoubleSpinBox()
    spin.setRange(low, high)
    spin.setSingleStep(step)
    spin.setDecimals(decimals)
    if suffix:
        spin.setSuffix(suffix)
    return spin


class ColorEdit(QWidget):
    changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.edit = controls.LineEdit()
        self.swatch = QPushButton()
        self.swatch.setFixedWidth(32)
        self.swatch.clicked.connect(self._pick)
        self.edit.textChanged.connect(self._update)
        self.edit.textChanged.connect(self.changed)
        layout.addWidget(self.edit, 1)
        layout.addWidget(self.swatch)

    def text(self) -> str:
        return self.edit.text().strip()

    def set_text(self, color: str) -> None:
        self.edit.setText(color)

    def _update(self) -> None:
        color = QColor(self.text())
        self.swatch.setStyleSheet(f"background-color: {color.name()};" if color.isValid() else "")

    def _pick(self) -> None:
        color = QColorDialog.getColor(QColor(self.text()), self, "Farbe wählen")
        if color.isValid():
            self.set_text(color.name())


class SampleText(QWidget):
    """Name, Version, Zusatzzeile, Link-Text – in Schritt 3 und in Schritt 4 dieselben Werte.

    Beim Build kommen sie aus der Build-Info; hier sind sie Beispiel für Vorschau und Testlauf.
    Eine leere Zusatzzeile steht für die Build-Zeit (Platzhalter = jetzt).
    """

    changed = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        form = controls.form(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.name_edit, self.version_edit = controls.LineEdit(), controls.LineEdit()
        self.line_edit, self.link_edit = controls.LineEdit(), controls.LineEdit()
        self.line_edit.setPlaceholderText(datetime.now().strftime("%Y-%m-%d %H:%M"))
        self.line_edit.setToolTip("Leer = Build-Zeit (hier: jetzt)")
        self._loading = False
        for label, edit in (("Name:", self.name_edit), ("Version:", self.version_edit),
                            ("Zusatzzeile:", self.line_edit), ("Link-Text:", self.link_edit)):
            edit.textChanged.connect(self._edited)
            form.addRow(label, edit)
        self.set_sample(DEFAULT_SAMPLE)

    def sample(self) -> dict[str, str]:
        return {"name": self.name_edit.text(), "version": self.version_edit.text(),
                "line": self.line_edit.text(), "link": self.link_edit.text()}

    def set_sample(self, sample: dict[str, Any] | None) -> None:
        """Werte setzen, ohne ``changed`` zu melden; fehlende Felder bekommen den Standard."""
        merged = {**DEFAULT_SAMPLE, **{k: str(v) for k, v in (sample or {}).items() if k in DEFAULT_SAMPLE}}
        if merged == self.sample():
            return
        self._loading = True
        try:
            self.name_edit.setText(merged["name"])
            self.version_edit.setText(merged["version"])
            self.line_edit.setText(merged["line"])
            self.link_edit.setText(merged["link"])
        finally:
            self._loading = False

    def content(self, version_format: str = "Version {version}") -> TextContent:
        """Der Text, wie ihn der Build rechnen würde. :raises ValueError: Versions-Format kaputt."""
        try:
            version_format.format(version="1.0")
        except (KeyError, IndexError, ValueError) as exc:
            raise ValueError(f"Versions-Format {version_format!r} geht nicht – Platzhalter ist {{version}}") from exc
        line = self.line_edit.text().strip() or self.line_edit.placeholderText()
        return TextContent(
            self.name_edit.text().strip() or "Programm",
            self.version_edit.text().strip() or None,
            (line,) if line else (),
            self.link_edit.text().strip() or None,
            version_format,
        )

    def _edited(self, *_: object) -> None:
        if not self._loading:
            self.changed.emit()


class LookPanel(QScrollArea):
    """Alle Einstellungen für den gerechneten Text. Meldet jede Änderung über ``settings_changed``."""

    settings_changed = pyqtSignal()
    content_changed = pyqtSignal()
    apply_suggestions = pyqtSignal()
    reanalyse = pyqtSignal()
    frame_requested = pyqtSignal(int)
    surface_requested = pyqtSignal()

    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFrameShape(QScrollArea.Shape.NoFrame)
        controls.halo_scrollbars(self)
        body = QWidget()
        self.setWidget(body)
        layout = QVBoxLayout(body)
        self._loading = False
        self._analysis = None
        self._seed = 1

        # --- Hinweis, solange die Fläche fehlt --------------------------------------
        self.notice = controls.GroupBox("Erst die Fläche")
        n_layout = QVBoxLayout(self.notice)
        self.notice_label = QLabel()
        self.notice_label.setWordWrap(True)
        n_layout.addWidget(self.notice_label)
        surface_btn = controls.Button("Zu Schritt 2: Fläche")
        surface_btn.clicked.connect(self.surface_requested)
        n_layout.addWidget(surface_btn)
        self.notice.setVisible(False)
        layout.addWidget(self.notice)

        # --- Beispieltext --------------------------------------------------------
        sample = controls.GroupBox("Text")
        sample.setToolTip("Beispiel für die Vorschau. Beim Build kommen Name, Version, Build-Zeit und Commit aus der Build-Info.")
        s_layout = QVBoxLayout(sample)
        self.sample_text = SampleText()
        self.sample_text.changed.connect(self.content_changed)
        self.name_edit, self.version_edit = self.sample_text.name_edit, self.sample_text.version_edit
        self.line_edit, self.link_edit = self.sample_text.line_edit, self.sample_text.link_edit
        s_layout.addWidget(self.sample_text)
        layout.addWidget(sample)

        # --- Technik ----------------------------------------------------------------
        look = controls.GroupBox("Technik")
        l_layout = QVBoxLayout(look)
        self.gallery = TechniqueGallery()
        self.gallery.chosen.connect(self._technique_chosen)
        l_layout.addWidget(self.gallery)
        self.technique = controls.Dropdown()          # hält die Auswahl, gewählt wird in der Galerie
        for key, name in TECHNIQUES.items():
            self.technique.addItem(name, key)
        self.technique.setParent(look)
        self.technique.hide()
        self.technique_hint = QLabel()
        self.technique_hint.setWordWrap(True)
        self.technique_hint.setStyleSheet("color: #8b949e;")
        l_layout.addWidget(self.technique_hint)
        l_form = self._look_form = controls.form()
        l_layout.addLayout(l_form)
        self.color, self.color2 = ColorEdit(), ColorEdit()
        self.effect_size = _spin(0, 1, 0.01, 2, " × Schrift")
        self.depth, self.bevel = _spin(0, 3, 0.1), _spin(0.005, 0.3, 0.005, 3)
        self.opacity, self.gloss = _spin(0, 1, 0.05), _spin(0, 2, 0.05)
        self.light_from = controls.SpinBox()
        self.light_from.setRange(0, 359)
        self.light_from.setWrapping(True)
        self.light_from.setSuffix("°")
        self.light_from.setToolTip("0° = oben, 90° = rechts, 180° = unten, 270° = links. Auch im Bild an der Sonne ziehen.")
        self.light_height = controls.SpinBox()
        self.light_height.setRange(1, 90)
        self.light_height.setSuffix("°")
        self._param_rows = {
            "color": (self.color, "Farbe"), "color2": (self.color2, "Zweite Farbe"),
            "size": (self.effect_size, "Größe des Effekts"), "opacity": (self.opacity, "Deckkraft"),
            "gloss": (self.gloss, "Glanz"), "depth": (self.depth, "Tiefe"), "bevel": (self.bevel, "Kantenbreite"),
            "light": (self.light_from, "Licht von"), "light_height": (self.light_height, "Lichthöhe"),
        }
        for widget, label in self._param_rows.values():
            l_form.addRow(label + ":", widget)
        self.animation = controls.Dropdown()
        for key, name in ANIMATIONS.items():
            self.animation.addItem(name, key)
        self.animation.setToolTip("Läuft über die Frames des Videos. Im fertigen Programm nur mit gerechnetem Text zu sehen.")
        self.speed = controls.SpinBox()
        self.speed.setRange(1, 20)
        self.speed.setSuffix(" × pro Durchlauf")
        l_form.addRow("Bewegung:", self.animation)
        l_form.addRow("Tempo:", self.speed)
        row = QHBoxLayout()
        self.adapt_btn = controls.Button("An die Fläche anpassen")
        self.adapt_btn.setToolTip("Farben und Werte dieser Technik neu auf Farbe und Helligkeit der Fläche abstimmen")
        self.adapt_btn.setEnabled(False)
        self.adapt_btn.clicked.connect(self._adapt)
        self.suggest_btn = controls.Button("Besten Vorschlag nehmen")
        self.suggest_btn.setToolTip("Technik, Farben, Schrift, Licht und Zone aus der Messung übernehmen")
        self.suggest_btn.setEnabled(False)
        self.suggest_btn.clicked.connect(self.apply_suggestions)
        row.addWidget(self.adapt_btn)
        row.addWidget(self.suggest_btn)
        l_layout.addLayout(row)
        layout.addWidget(look)

        # --- Schrift ----------------------------------------------------------------
        font = controls.GroupBox("Schrift")
        f_form = controls.form(font)
        self.font_combo = controls.Dropdown()
        for face in FONTS.values():
            self.font_combo.addItem(face.family, face.id)
            self.font_combo.setItemData(self.font_combo.count() - 1, face.description, Qt.ItemDataRole.ToolTipRole)
        self.font_combo.addItem("Eigene Schrift …", CUSTOM_FONT)
        self._last_font = self.font_combo.itemData(0)
        self._font_by_hand = False
        self.weight = controls.SpinBox()
        self.weight.setRange(100, 900)
        self.weight.setSingleStep(50)
        self.weight_auto = controls.CheckBox("Standard")
        weight_row = QHBoxLayout()
        weight_row.addWidget(self.weight, 1)
        weight_row.addWidget(self.weight_auto)
        self.uppercase = controls.CheckBox("GROSSBUCHSTABEN")
        self.max_size = _spin(0.03, 0.8, 0.01)
        self.max_size.setToolTip("Größe des Namens, höchstens × Flächenhöhe. Auch im Bild am Eckgriff ziehen.")
        self.body_scale = _spin(0.2, 1.5, 0.02)
        self.line_spacing = _spin(0.7, 2.5, 0.05)
        self.letter_spacing = _spin(-0.1, 0.5, 0.01)
        self.align, self.vertical = controls.Dropdown(), controls.Dropdown()
        for key in ALIGNS:
            self.align.addItem(ALIGN_NAMES[key], key)
        for key in VERTICALS:
            self.vertical.addItem(VERTICAL_NAMES[key], key)
        self.rotation, self.tilt = _spin(-180, 180, 1, 1, "°"), _spin(-80, 80, 1, 1, "°")
        self.rotation.setToolTip("Im Uhrzeigersinn um die Mitte der Zone. Auch im Bild am runden Griff ziehen.")
        self.tilt.setToolTip("In die Tiefe kippen: > 0 Oberkante weiter weg, wie liegende Schrift")
        f_form.addRow("Schrift:", self.font_combo)
        f_form.addRow("Stärke:", weight_row)
        f_form.addRow("", self.uppercase)
        f_form.addRow("Größe:", self.max_size)
        f_form.addRow("Übrige Zeilen:", self.body_scale)
        f_form.addRow("Zeilenabstand:", self.line_spacing)
        f_form.addRow("Buchstabenabstand:", self.letter_spacing)
        f_form.addRow("Ausrichtung:", self.align)
        f_form.addRow("Senkrecht:", self.vertical)
        f_form.addRow("Drehen:", self.rotation)
        f_form.addRow("Kippen:", self.tilt)
        handles = QLabel("Im Bild ziehen: Rahmen verschieben, Ecken = Platz, runder Griff = drehen, "
                         "weißes Dreieck = Größe, Sonne = Licht.")
        handles.setStyleSheet("color: #8b949e;")
        handles.setWordWrap(True)
        f_form.addRow(handles)
        layout.addWidget(font)

        # --- Feinabgleich ----------------------------------------------------------
        fine = controls.Section("Feinabgleich mit dem Video")
        x_form = controls.form(fine.body)
        self.focus, self.motion_blur, self.grain = _spin(0, 5, 0.1, 1, " px"), _spin(0, 3, 0.1), _spin(0, 5, 0.1)
        self.focus.setToolTip("Zusätzlich zur gemessenen Unschärfe des Videos")
        self.motion_blur.setToolTip("1 = wie im Video gemessen, 0 = keine Bewegungsunschärfe")
        self.grain.setToolTip("1 = wie im Video gemessen, 0 = kein Rauschen")
        self.occlusion = controls.CheckBox("hinter Fingern & Co. verschwinden")
        self.occlusion.setToolTip("Auf glänzendem Metall können Spiegelungen fälschlich als Verdeckung gelten.")
        self.area = [_spin(0, 1, 0.01, 3) for _ in range(4)]
        area_row = QHBoxLayout()
        for label, spin in zip(("links", "oben", "rechts", "unten"), self.area):
            spin.setToolTip(f"Zone {label} (0..1 auf der Fläche)")
            area_row.addWidget(spin)
        x_form.addRow("Unschärfe:", self.focus)
        x_form.addRow("Bewegungsunschärfe:", self.motion_blur)
        x_form.addRow("Körnung:", self.grain)
        x_form.addRow("", self.occlusion)
        x_form.addRow("Zone l/o/r/u:", area_row)
        layout.addWidget(fine)

        # --- Messung und Prüfen -----------------------------------------------------
        check = controls.GroupBox("Prüfen")
        c_layout = QVBoxLayout(check)
        self.check_label = QLabel("–")
        self.check_label.setWordWrap(True)
        c_layout.addWidget(self.check_label)
        layout.addWidget(check)
        details = controls.Section("Messung und kritische Frames")
        d_layout = QVBoxLayout(details.body)
        self.analysis_label = QLabel("Noch nicht analysiert – erst die Fläche vollständig verfolgen.")
        self.analysis_label.setWordWrap(True)
        d_layout.addWidget(self.analysis_label)
        self.reanalyse_btn = controls.Button("Neu messen")
        self.reanalyse_btn.clicked.connect(self.reanalyse)
        d_layout.addWidget(self.reanalyse_btn)
        self.critical_row = QVBoxLayout()
        d_layout.addLayout(self.critical_row)
        layout.addWidget(details)
        layout.addStretch(1)

        for spin, value in self._look_fields(Look()) + self._spec_fields(TextSpec()):
            spin.setDefault(value)
        for widget in (self.depth, self.bevel, self.opacity, self.gloss, self.focus, self.motion_blur, self.grain,
                       self.effect_size, self.max_size, self.body_scale, self.line_spacing, self.letter_spacing, *self.area,
                       self.rotation, self.tilt):
            widget.valueChanged.connect(self._edited)
        for widget in (self.light_from, self.light_height, self.weight, self.speed):
            widget.valueChanged.connect(self._edited)
        self.technique.currentIndexChanged.connect(self._show_params)
        for widget in (self.technique, self.animation, self.align, self.vertical):
            widget.currentIndexChanged.connect(self._edited)
        for widget in (self.occlusion, self.uppercase, self.weight_auto):
            widget.toggled.connect(self._edited)
        self.weight_auto.toggled.connect(lambda on: self.weight.setEnabled(not on))
        self.color.changed.connect(self._edited)
        self.color2.changed.connect(self._edited)
        self.animation.currentIndexChanged.connect(self._show_params)
        self.font_combo.currentIndexChanged.connect(self._font_chosen)
        for combo in (self.animation, self.font_combo, self.align, self.vertical):
            controls.narrow(combo, 8, combo.toolTip())
        for spin in self.area:
            spin.setMinimumWidth(52)
        self.set_settings(TextSpec(), Look())

    # -- Werte -----------------------------------------------------------------------

    def set_settings(self, spec: TextSpec, look: Look) -> None:
        self._loading = True
        try:
            self._select(self.technique, look.technique)
            self._seed = look.seed
            self._select(self.animation, look.animation)
            self.color.set_text(look.color)
            self.color2.set_text(look.color2)
            for spin, value in self._look_fields(look):
                spin.setValue(value)
            self.occlusion.setChecked(look.occlusion)
            if self.font_combo.findData(spec.font) < 0:
                self.font_combo.insertItem(self.font_combo.count() - 1, f"Datei: {Path(spec.font).name}", spec.font)
            self._select(self.font_combo, spec.font)
            self.weight_auto.setChecked(spec.weight is None)
            self.weight.setValue(spec.weight or FONTS.get(spec.font, FONTS["cinzel"]).default_weight)
            self.weight.setEnabled(spec.weight is not None)
            self.uppercase.setChecked(spec.uppercase)
            for spin, value in self._spec_fields(spec):
                spin.setValue(value)
            self._select(self.align, spec.align)
            self._select(self.vertical, spec.vertical)
            self._last_font = self.font_combo.currentData()
            self._show_params()
        finally:
            self._loading = False

    def _look_fields(self, look: Look) -> list[tuple[Any, float]]:
        return [(self.depth, look.depth), (self.bevel, look.bevel), (self.opacity, look.opacity), (self.gloss, look.gloss),
                (self.effect_size, look.size), (self.speed, look.speed), (self.focus, look.focus),
                (self.motion_blur, look.motion_blur), (self.grain, look.grain),
                (self.light_from, int(round(look.light_from)) % 360), (self.light_height, int(round(look.light_height)))]

    def _spec_fields(self, spec: TextSpec) -> list[tuple[Any, float]]:
        return [(self.max_size, spec.max_size), (self.body_scale, spec.body_scale), (self.line_spacing, spec.line_spacing),
                (self.letter_spacing, spec.letter_spacing), (self.rotation, spec.rotation), (self.tilt, spec.tilt),
                *zip(self.area, spec.area)]

    # -- Technik -----------------------------------------------------------------------

    def set_analysis(self, analysis, ranking: tuple[str, ...] = ()) -> None:  # noqa: ANN001 – SurfaceAnalysis | None
        """Gemessene Fläche: danach richten sich Vorschläge und Farben der Techniken."""
        self._analysis = analysis
        self.adapt_btn.setEnabled(analysis is not None)
        self.gallery.set_ranking(ranking)

    def _technique_chosen(self, technique: str) -> None:
        """In der Galerie angeklickt: Technik mit Werten übernehmen, die zur Fläche passen."""
        self._loading = True
        try:
            self._select(self.technique, technique)
            face = CATALOG[technique].fonts[0]
            if not self._font_by_hand and self.font_combo.currentData() in FONTS:
                self._select(self.font_combo, face)
                self._last_font = face
                self.weight_auto.setChecked(True)
            self._use_adapted()
        finally:
            self._loading = False
        self._edited()

    def _adapt(self) -> None:
        self._loading = True
        try:
            self._use_adapted()
        finally:
            self._loading = False
        self._edited()

    def _use_adapted(self) -> None:
        if self._analysis is None:
            return
        values = adapted(self.technique.currentData(), self._analysis)
        fresh = Look(**values)
        if "color" in values:
            self.color.set_text(fresh.color)
        if "color2" in values:
            self.color2.set_text(fresh.color2)
        for spin, value in ((self.depth, fresh.depth), (self.bevel, fresh.bevel), (self.opacity, fresh.opacity),
                            (self.gloss, fresh.gloss), (self.effect_size, fresh.size)):
            spin.setDefault(value)
            spin.setValue(value)

    def uses_light(self) -> bool:
        return "light" in CATALOG[self.technique.currentData()].params

    def _show_params(self, *_: object) -> None:
        """Nur Regler zeigen, die bei dieser Technik etwas bewirken."""
        technique = CATALOG[self.technique.currentData()]
        self.technique_hint.setText(f"{technique.name}: {technique.hint}")
        self.gallery.select(technique.id)
        for param, (widget, label) in self._param_rows.items():
            self._look_form.setRowVisible(widget, ("light" if param == "light_height" else param) in technique.params)
            self._look_form.labelForField(widget).setText((technique.label(param) or label) + ":")
        self._look_form.setRowVisible(self.speed, self.animation.currentData() != "none")

    def apply_drag(self, values: dict[str, Any]) -> None:
        """Werte vom Ziehen im Bild übernehmen (Drehung, Größe, Zone, Licht); meldet einmal."""
        fields = {"rotation": self.rotation, "max_size": self.max_size, "light_from": self.light_from,
                  "light_height": self.light_height}
        self._loading = True
        for name, value in values.items():
            if name == "area":
                for spin, v in zip(self.area, value):
                    spin.setValue(v)
            else:
                fields[name].setValue(value)
        self._loading = False
        self._edited()

    def set_notice(self, text: str) -> None:
        """Warum der Text noch nicht gerechnet werden kann (leer = alles da)."""
        self.notice_label.setText(text)
        self.notice.setVisible(bool(text))

    def spec(self) -> TextSpec:
        """:raises ValueError: bei unmöglichen Werten (z. B. Zone links > rechts)."""
        return TextSpec(
            font=self.font_combo.currentData(),
            weight=None if self.weight_auto.isChecked() else self.weight.value(),
            area=tuple(spin.value() for spin in self.area),
            max_size=self.max_size.value(), body_scale=self.body_scale.value(),
            line_spacing=self.line_spacing.value(), letter_spacing=self.letter_spacing.value(),
            align=self.align.currentData(), vertical=self.vertical.currentData(),
            uppercase=self.uppercase.isChecked(),
            rotation=self.rotation.value(), tilt=self.tilt.value(),
        )

    def look(self) -> Look:
        """:raises ValueError: bei unmöglichen Werten (z. B. keine gültige Farbe)."""
        return Look(
            technique=self.technique.currentData(), color=self.color.text(),
            depth=self.depth.value(), bevel=self.bevel.value(), opacity=self.opacity.value(),
            gloss=self.gloss.value(), light_from=float(self.light_from.value()),
            light_height=float(self.light_height.value()), focus=self.focus.value(),
            color2=self.color2.text(), size=self.effect_size.value(), animation=self.animation.currentData(),
            speed=self.speed.value(), seed=self._seed,
            motion_blur=self.motion_blur.value(), grain=self.grain.value(), occlusion=self.occlusion.isChecked(),
        )

    def set_area(self, area: tuple[float, float, float, float]) -> None:
        """Zone von außen (Ziehen im Bild) übernehmen, meldet einmal ``settings_changed``."""
        self.apply_drag({"area": area})

    def sample(self) -> dict[str, str]:
        return self.sample_text.sample()

    def set_sample(self, sample: dict[str, Any] | None) -> None:
        self.sample_text.set_sample(sample)

    def content(self, version_format: str = "Version {version}") -> TextContent:
        return self.sample_text.content(version_format)

    # -- Analyse und Prüfung ------------------------------------------------------------

    def set_analysis_text(self, text: str, *, suggestions: bool) -> None:
        self.analysis_label.setText(text)
        self.suggest_btn.setEnabled(suggestions)

    def set_critical_frames(self, frames: list[tuple[int, str]]) -> None:
        while self.critical_row.count():
            item = self.critical_row.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for frame, reason in frames:
            button = controls.Button(f"Frame {frame}: {reason}")
            button.clicked.connect(lambda _=False, f=frame: self.frame_requested.emit(f))
            self.critical_row.addWidget(button)

    def set_check_text(self, text: str) -> None:
        self.check_label.setText(text)

    # -- intern ------------------------------------------------------------------------

    @staticmethod
    def _select(combo: QComboBox, data: Any) -> None:
        index = combo.findData(data)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _font_chosen(self) -> None:
        combo = self.font_combo
        if combo.currentData() == CUSTOM_FONT:
            file, _ = QFileDialog.getOpenFileName(self, "Schrift wählen", "", "Schriften (*.ttf *.otf)")
            # Der neue Eintrag verschiebt „Eigene Schrift …“ – ohne blockSignals zählte das als neue Auswahl
            combo.blockSignals(True)
            if file and combo.findData(file) < 0:
                combo.insertItem(combo.count() - 1, f"Datei: {Path(file).name}", file)
            combo.setCurrentIndex(combo.findData(file or self._last_font))
            combo.blockSignals(False)
            if not file:
                return
        if not self._loading:
            self._font_by_hand = True
        self._last_font = combo.currentData()
        face = FONTS.get(self._last_font)
        self.weight_auto.setEnabled(face is not None and face.weights is not None)
        self._edited()

    def _edited(self, *_: object) -> None:
        if not self._loading:
            self.settings_changed.emit()


def critical_frame_reasons(analysis) -> list[tuple[int, str]]:  # noqa: ANN001 – SurfaceAnalysis
    """Frames, an denen sich Fehler zuerst zeigen, mit Grund – wie in der Vorschau-Kommandozeile."""
    light = analysis.light.reshape(analysis.frame_count, -1).mean(axis=1)
    found: dict[int, list[str]] = {}
    for frame, reason in (
        (int(np.argmin(analysis.surface_px)), "kleinste Fläche"),
        (int(np.argmax(analysis.surface_px)), "größte Fläche"),
        (int(np.argmax(np.linalg.norm(analysis.motion, axis=1))), "schnellste Bewegung"),
        (int(np.argmax(analysis.blur_equivalent)), "unschärfster"),
        (int(np.argmax(light)), "hellster"),
        (int(np.argmin(light)), "dunkelster"),
    ):
        found.setdefault(frame, []).append(reason)
    return [(frame, ", ".join(reasons)) for frame, reasons in sorted(found.items())]
