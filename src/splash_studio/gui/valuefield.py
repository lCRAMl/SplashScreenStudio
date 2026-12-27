"""Zahlenfeld zum Ziehen: Maus gedrückt halten und nach links oder rechts bewegen.

Klick (ohne Ziehen) oder Enter tippt den Wert ein, Umschalt zieht fein, Strg grob, ↑/↓ geht
schrittweise. Das Mausrad ändert den Wert nur, wenn das Feld angeklickt ist – sonst rollt die
Seite. Doppelklick auf den Namen daneben (``DragLabel``) setzt zurück. Dieselben Methoden wie
QSpinBox/QDoubleSpinBox, damit die Panels nicht wissen müssen, welches Feld sie haben.
"""

from __future__ import annotations

import re

from PyQt6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QKeyEvent, QMouseEvent, QPainter, QPalette, QPen, QWheelEvent
from PyQt6.QtWidgets import QLabel, QLineEdit, QSizePolicy, QWidget

START_PX = 3           # so weit ziehen, bis aus dem Klick ein Ziehen wird
MAX_BAR_STEPS = 2000   # größere Bereiche (z. B. Brennweite) haben keinen sinnvollen Balken
HINT = "Ziehen ändert (Umschalt fein, Strg grob) · Klick zum Eintippen · Doppelklick auf den Namen setzt zurück"


class _Field(QWidget):
    HEIGHT = 28

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._low, self._high, self._step, self._decimals = 0.0, 99.0, 1.0, 0
        self._value, self._default = 0.0, None
        self._suffix = self._special = ""
        self._wrap = False
        self._press: float | None = None
        self._last_x = self._exact = 0.0
        self._dragging = self._hover = False
        self._editor: QLineEdit | None = None
        self.setFixedHeight(self.HEIGHT)
        self.setMinimumWidth(52)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus | Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        super().setToolTip(HINT)

    # -- wie QDoubleSpinBox ----------------------------------------------------------

    def setRange(self, low: float, high: float) -> None:  # noqa: N802
        self._low, self._high = float(low), float(high)
        self.setValue(self._value)

    def minimum(self) -> float:
        return self._cast(self._low)

    def maximum(self) -> float:
        return self._cast(self._high)

    def setSingleStep(self, step: float) -> None:  # noqa: N802
        self._step = float(step)

    def setDecimals(self, decimals: int) -> None:  # noqa: N802
        self._decimals = decimals
        self.setValue(self._value)

    def setSuffix(self, suffix: str) -> None:  # noqa: N802
        self._suffix = suffix
        self.update()

    def setSpecialValueText(self, text: str) -> None:  # noqa: N802
        self._special = text
        self.update()

    def setWrapping(self, on: bool) -> None:  # noqa: N802
        self._wrap = on

    def setToolTip(self, text: str) -> None:  # noqa: N802
        super().setToolTip(f"{text}\n{HINT}" if text else HINT)

    def value(self):  # noqa: ANN201 – int oder float
        return self._cast(self._value)

    def setValue(self, value: float) -> None:  # noqa: N802
        value = float(value)
        if self._wrap and self._high > self._low:
            span = self._high - self._low + 10 ** -self._decimals
            value = self._low + (value - self._low) % span
        value = round(min(max(value, self._low), self._high), self._decimals)
        if value != self._value:
            self._value = value
            self.update()
            self.valueChanged.emit(self._cast(value))

    def text(self) -> str:
        if self._special and self._value == self._low:
            return self._special
        return f"{self._value:.{self._decimals}f}".replace(".", ",") + self._suffix

    def setDefault(self, value: float) -> None:  # noqa: N802
        """Wert, auf den ein Doppelklick auf den Namen zurücksetzt."""
        self._default = float(value)

    def reset(self) -> None:
        if self._default is not None:
            self.setValue(self._default)

    def _cast(self, value: float):  # noqa: ANN202
        return value

    # -- Ziehen ------------------------------------------------------------------------

    def begin_drag(self, x: float) -> None:
        self._press = self._last_x = x
        self._exact, self._dragging = self._value, False

    def drag_to(self, x: float, modifiers: Qt.KeyboardModifier) -> None:
        if self._press is None:
            return
        if not self._dragging:
            if abs(x - self._press) < START_PX:
                return
            self._dragging = True
        rate = self._per_pixel()
        if modifiers & Qt.KeyboardModifier.ShiftModifier:
            rate *= 0.1
        elif modifiers & Qt.KeyboardModifier.ControlModifier:
            rate *= 5
        self._exact += (x - self._last_x) * rate
        self._last_x = x
        if not self._wrap:
            self._exact = min(max(self._exact, self._low), self._high)
        self.setValue(self._exact)

    def end_drag(self) -> bool:
        """Beendet das Ziehen; False, wenn es nur ein Klick war."""
        dragged, self._press, self._dragging = self._dragging, None, False
        self.update()
        return dragged

    def _has_bar(self) -> bool:
        return 0 < (self._high - self._low) / max(self._step, 1e-9) <= MAX_BAR_STEPS and not self._wrap

    def _per_pixel(self) -> float:
        if self._has_bar() or self._wrap:
            return (self._high - self._low) / max(self.width(), 160)
        return self._step / 3

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        if event is not None and event.button() == Qt.MouseButton.LeftButton:
            self.begin_drag(event.globalPosition().x())

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:
        if event is not None:
            self.drag_to(event.globalPosition().x(), event.modifiers())

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        if event is not None and event.button() == Qt.MouseButton.LeftButton and self._press is not None:
            if not self.end_drag():
                self.start_editing()

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        if event is None or not self.hasFocus():
            if event is not None:
                event.ignore()                # Seite rollen statt Wert verstellen
            return
        self.setValue(self._value + (self._step if event.angleDelta().y() > 0 else -self._step))

    # -- Tippen ------------------------------------------------------------------------

    def start_editing(self, text: str | None = None) -> None:
        if self._editor is not None or not self.isEnabled():
            return
        editor = QLineEdit(self)
        editor.setAlignment(Qt.AlignmentFlag.AlignRight)
        editor.setGeometry(self.rect())
        editor.setText(text if text is not None else f"{self._value:.{self._decimals}f}".replace(".", ","))
        if text is None:
            editor.selectAll()
        editor.installEventFilter(self)
        editor.editingFinished.connect(self._commit)
        self._editor = editor
        editor.show()
        editor.setFocus()

    def _commit(self) -> None:
        editor, self._editor = self._editor, None
        if editor is None:
            return
        match = re.search(r"-?\d*[.,]?\d+", editor.text())
        editor.deleteLater()
        if match:
            self.setValue(float(match.group().replace(",", ".")))

    def eventFilter(self, watched, event) -> bool:  # noqa: ANN001, N802
        if watched is self._editor and event.type() in (QEvent.Type.ShortcutOverride, QEvent.Type.KeyPress) \
                and event.key() == Qt.Key.Key_Escape:
            event.accept()
            if event.type() == QEvent.Type.KeyPress:
                editor, self._editor = self._editor, None
                editor.deleteLater()
                self.setFocus()
            return True
        return super().eventFilter(watched, event)

    def keyPressEvent(self, event: QKeyEvent | None) -> None:
        if event is None:
            return
        steps = {Qt.Key.Key_Up: 1, Qt.Key.Key_Down: -1}
        if event.key() in steps:
            self.setValue(self._value + steps[event.key()] * self._step)
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.start_editing()
        elif event.text() and event.text() in "0123456789-,.":
            self.start_editing(event.text())
        else:
            super().keyPressEvent(event)

    # -- Zeichnen ----------------------------------------------------------------------

    def enterEvent(self, event) -> None:  # noqa: ANN001, N802
        self._hover = True
        self.update()

    def leaveEvent(self, event) -> None:  # noqa: ANN001, N802
        self._hover = False
        self.update()

    def resizeEvent(self, event) -> None:  # noqa: ANN001, N802
        if self._editor is not None:
            self._editor.setGeometry(self.rect())

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(110, self.HEIGHT)

    def paintEvent(self, event) -> None:  # noqa: ANN001, N802
        painter = QPainter(self)
        palette = self.palette()
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        painter.fillRect(rect, palette.color(QPalette.ColorRole.Base))
        accent = palette.color(QPalette.ColorRole.Highlight)
        if self.isEnabled() and self._has_bar():
            def x(value: float) -> float:
                return rect.left() + rect.width() * (value - self._low) / (self._high - self._low)

            zero = min(max(0.0, self._low), self._high)          # um 0 herum: Balken von der Mitte aus
            left, right = sorted((x(zero), x(self._value)))
            fill = QColor(accent)
            fill.setAlpha(120 if self._dragging else 85 if self._hover else 65)
            painter.fillRect(QRectF(left, rect.top(), right - left, rect.height()), fill)
            painter.setPen(QPen(accent, 2))
            at = min(max(x(self._value), rect.left() + 1), rect.right() - 1)
            painter.drawLine(QPointF(at, rect.top() + 1), QPointF(at, rect.bottom() - 1))
        active = self._dragging or self.hasFocus() or self._hover
        painter.setPen(QPen(accent if active and self.isEnabled() else QColor(95, 95, 95), 1))
        painter.drawRect(rect)
        group = QPalette.ColorGroup.Normal if self.isEnabled() else QPalette.ColorGroup.Disabled
        painter.setPen(palette.color(group, QPalette.ColorRole.Text))
        painter.drawText(rect.adjusted(6, 0, -8, 0), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self.text())
        if self._hover and self.isEnabled() and rect.width() > 110:
            painter.setPen(QColor(150, 150, 150))
            painter.drawText(rect.adjusted(6, 0, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, "◂ ▸")


class FloatField(_Field):
    valueChanged = pyqtSignal(float)  # noqa: N815

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._decimals = 2


class IntField(_Field):
    valueChanged = pyqtSignal(int)  # noqa: N815

    def _cast(self, value: float) -> int:
        return int(round(value))


class DragLabel(QLabel):
    """Name neben einem Zahlenfeld: Ziehen ändert den Wert, Doppelklick setzt ihn zurück."""

    def __init__(self, text: str, field: _Field) -> None:
        super().__init__(text)
        self.field = field
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setToolTip(field.toolTip())

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        if event is not None and event.button() == Qt.MouseButton.LeftButton and self.field.isEnabled():
            self.field.begin_drag(event.globalPosition().x())

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:
        if event is not None:
            self.field.drag_to(event.globalPosition().x(), event.modifiers())

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        self.field.end_drag()

    def mouseDoubleClickEvent(self, event: QMouseEvent | None) -> None:
        if self.field.isEnabled():
            self.field.reset()
