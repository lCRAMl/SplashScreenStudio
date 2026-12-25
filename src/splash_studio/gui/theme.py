"""Farbschema: Fusion mit dunkler Palette – dieselben Farben wie APIImageGenerator & Co.

Die Bedienelemente aus QtControlsPyRS zeichnen sich selbst und holen ihre
Farben aus der Palette; ein Stylesheet wirkt auf sie nicht. Erst die Palette
setzen, dann die Fenster bauen.
"""

from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QPalette
from PyQt6.QtWidgets import QApplication, QStyleFactory

#: Signalfarbe – QPalette.Highlight und die Halo-Widgets (siehe controls.py)
ACCENT = "#5a8cff"


def dark_palette() -> QPalette:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(30, 30, 30))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(224, 224, 224))
    palette.setColor(QPalette.ColorRole.Base, QColor(25, 25, 25))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(35, 35, 35))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(45, 45, 45))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(224, 224, 224))
    palette.setColor(QPalette.ColorRole.Text, QColor(224, 224, 224))
    palette.setColor(QPalette.ColorRole.Button, QColor(45, 45, 45))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(224, 224, 224))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(130, 130, 130))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(ACCENT))
    palette.setColor(QPalette.ColorRole.HighlightedText, Qt.GlobalColor.black)
    palette.setColor(QPalette.ColorRole.Link, QColor(ACCENT))
    for role, color in ((QPalette.ColorRole.Button, QColor(35, 35, 35)),
                        (QPalette.ColorRole.ButtonText, QColor(120, 120, 120)),
                        (QPalette.ColorRole.WindowText, QColor(120, 120, 120)),
                        (QPalette.ColorRole.Text, QColor(120, 120, 120))):
        palette.setColor(QPalette.ColorGroup.Disabled, role, color)
    return palette


def apply_theme(app: QApplication) -> None:
    """Fusion und dunkle Palette – vor dem Bau der Fenster aufrufen."""
    app.setStyle(QStyleFactory.create("Fusion"))
    app.setPalette(dark_palette())
