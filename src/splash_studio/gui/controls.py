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
from PyQt6.QtWidgets import QAbstractScrollArea, QFormLayout, QWidget
from qt_controls_pyrs import (
    COMPACT_SPACING,
    COMPACT_SPACING_X,
    CompactButton,
    CompactCheckBox,
    CompactDoubleSpinBox,
    CompactDropdown,
    CompactGroupBox,
    CompactLineEdit,
    CompactSpinBox,
    GlowButton,
    HaloMessageBox,
    HaloScrollBar,
    HaloSlider,
    HaloTabWidget,
    StatusBar,
    compact_combo,
)

from .theme import ACCENT

HEIGHT = 28          # Höhe aller Leisten, wie in PicPromptEditor


class Tabs(HaloTabWidget):
    """Die Schritte rechts: Video, Fläche, Text & Look, Splash."""

    HEIGHT = 34
    PAD = 12
    SLIDE_MS = 300
    BLUR = 6
    ACCENT = ACCENT


class Button(CompactButton):
    HEIGHT = HEIGHT
    UPPERCASE = False   # Beschriftung so, wie sie geschrieben ist


class BusyButton(GlowButton):
    """Knopf für lange Aufgaben (Konvertieren, Testlauf): leuchtet, solange sie läuft."""

    RADIUS = 0


class Dropdown(CompactDropdown):
    HEIGHT = HEIGHT
    SORTED = False
    RADIUS = 0
    HIGHLIGHT = ACCENT


class LineEdit(CompactLineEdit):
    HEIGHT = HEIGHT
    RADIUS = 0


class SpinBox(CompactSpinBox):
    HEIGHT = HEIGHT
    RADIUS = 0


class DoubleSpinBox(CompactDoubleSpinBox):
    HEIGHT = HEIGHT
    RADIUS = 0


class CheckBox(CompactCheckBox):
    RADIUS = 0
    ACCENT = ACCENT


class GroupBox(CompactGroupBox):
    pass


class Slider(HaloSlider):
    """Schieberegler; die Farbe kommt aus QPalette.Highlight."""


class Status(StatusBar):
    """Statuszeile unten; schwebt über einem Platzhalter im Layout und klappt lange Meldungen auf."""


def form(parent: QWidget | None = None) -> QFormLayout:
    """Formular mit den dichten Abständen der Sammlung."""
    layout = QFormLayout(parent) if parent is not None else QFormLayout()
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
