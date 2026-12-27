"""Die Bedienelemente aus QtControlsPyRS, auf das Studio eingestellt.

Was hier von der Sammlung abweicht, steht an EINER Stelle statt an jeder
Fundstelle im Fenster – wie in APIImageGenerator (ui/controls.py) und
PicPromptEditor (app/gui/common/controls.py). Die Panels benutzen nur diese
Klassen; wer eine Höhe oder Farbe ändern will, ändert sie hier.

Die Formulare des Studios sind lang (Text & Look, Splash) – deshalb die
dichten ``Compact…``-Fassungen. Eckig (RADIUS 0) und mit derselben
Signalfarbe wie QPalette.Highlight (theme.ACCENT).
"""

from __future__ import annotations

from collections.abc import Iterable

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPainter
from PyQt6.QtWidgets import QAbstractScrollArea, QFormLayout, QVBoxLayout, QWidget
from qt_controls_pyrs import (
    COMPACT_SPACING,
    COMPACT_SPACING_X,
    CompactButton,
    CompactCheckBox,
    CompactDropdown,
    CompactGroupBox,
    CompactLineEdit,
    GlowButton,
    HaloMessageBox,
    HaloScrollBar,
    StatusBar,
    compact_combo,
)

from .theme import ACCENT
from .valuefield import DragLabel, FloatField, IntField

HEIGHT = 28          # Höhe aller Leisten, wie in PicPromptEditor


class Button(CompactButton):
    HEIGHT = HEIGHT
    UPPERCASE = False   # Beschriftung so, wie sie geschrieben ist


class ToggleButton(Button):
    """Einrastender Knopf, dem man ansieht, dass er an ist."""

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setCheckable(True)

    def paintEvent(self, event) -> None:  # noqa: ANN001, N802
        super().paintEvent(event)
        if self.isChecked():
            painter, color = QPainter(self), QColor(ACCENT)
            rect = self.rect().adjusted(self.ROOM, self.ROOM, -self.ROOM, -self.ROOM)
            painter.fillRect(rect.adjusted(0, rect.height() - 3, 0, 0), color)
            color.setAlpha(60)
            painter.fillRect(rect, color)


class BusyButton(GlowButton):
    """Knopf für die wichtigen, langen Aufgaben (Export, Testlauf): leuchtet, solange sie läuft."""

    RADIUS = 0

    def __init__(self, text: str) -> None:
        super().__init__(text)
        self.setMinimumHeight(HEIGHT + 6)


class Dropdown(CompactDropdown):
    HEIGHT = HEIGHT
    SORTED = False
    RADIUS = 0
    HIGHLIGHT = ACCENT


class LineEdit(CompactLineEdit):
    HEIGHT = HEIGHT
    RADIUS = 0


class SpinBox(IntField):
    """Ganze Zahl zum Ziehen, siehe valuefield.py."""

    HEIGHT = HEIGHT


class DoubleSpinBox(FloatField):
    HEIGHT = HEIGHT


class CheckBox(CompactCheckBox):
    RADIUS = 0
    ACCENT = ACCENT


class GroupBox(CompactGroupBox):
    pass


class Section(QWidget):
    """Aufklappbarer Bereich für alles, was man selten braucht."""

    def __init__(self, title: str, expanded: bool = False) -> None:
        super().__init__()
        self._title = title
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.header = Button("")
        self.header.setCheckable(True)
        self.header.toggled.connect(self._toggle)
        self.body = QWidget()
        layout.addWidget(self.header)
        layout.addWidget(self.body)
        self.header.setChecked(expanded)
        self._toggle(expanded)

    def _toggle(self, on: bool) -> None:
        self.header.setText(f"{'▾' if on else '▸'}  {self._title}")
        self.body.setVisible(on)

    def set_expanded(self, on: bool) -> None:
        self.header.setChecked(on)


class _Form(QFormLayout):
    """Formular; der Name neben einem Zahlenfeld lässt sich ziehen und doppelklicken."""

    def addRow(self, *args) -> None:  # noqa: ANN002, N802
        if len(args) == 2 and isinstance(args[0], str) and args[0] and isinstance(args[1], (IntField, FloatField)):
            args = (DragLabel(*args), args[1])
        super().addRow(*args)


class Status(StatusBar):
    """Statuszeile unten; schwebt über einem Platzhalter im Layout und klappt lange Meldungen auf."""


def form(parent: QWidget | None = None) -> QFormLayout:
    """Formular mit den dichten Abständen der Sammlung."""
    layout = _Form(parent) if parent is not None else _Form()
    layout.setVerticalSpacing(COMPACT_SPACING)
    layout.setHorizontalSpacing(COMPACT_SPACING_X)
    layout.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    return layout


def narrow(combo: Dropdown, min_chars: int = 10, tooltip: str = "") -> Dropdown:
    """Langer Eintrag zieht die Spalte nicht auf (compact_combo der Sammlung)."""
    compact_combo(combo, min_chars, tooltip)
    return combo


def halo_scrollbars(area: QAbstractScrollArea, *, horizontal: bool = False) -> None:
    """HaloScrollBar als Bildlaufleiste einer Fläche – vor dem Verbinden mit valueChanged aufrufen."""
    area.setVerticalScrollBar(HaloScrollBar(area))
    if horizontal:
        area.setHorizontalScrollBar(HaloScrollBar(area))


def ask(
    parent: QWidget | None,
    title: str,
    text: str,
    info: str = "",
    *,
    kind: str = "question",
    buttons: Iterable[tuple[str, str]] = (("yes", "Ja"), ("no", "Nein")),
    default: str | None = "no",
) -> str | None:
    """Rückfrage im Halo-Stil. Liefert den Schlüssel des Knopfes, None bei Abbruch."""
    return HaloMessageBox.ask(parent, title, text, info, kind=kind, buttons=tuple(buttons), default=default)


def inform(parent: QWidget | None, title: str, text: str, info: str = "", *, kind: str = "info") -> None:
    """Meldung mit einem Knopf OK (kind: info, warning, error)."""
    HaloMessageBox.ask(parent, title, text, info, kind=kind, buttons=(("ok", "OK"),), default="ok")
