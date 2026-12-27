"""Schrittleiste oben im Studio: wo man ist, was erledigt ist und was noch fehlt."""

from __future__ import annotations

from PyQt6.QtCore import QRectF, QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPalette, QPen
from PyQt6.QtWidgets import QHBoxLayout, QPushButton, QSizePolicy, QWidget

DONE, OPEN, WARN = "done", "open", "warn"
COLORS = {DONE: QColor("#3fb950"), OPEN: QColor("#8b949e"), WARN: QColor("#f2cc60")}


class _Step(QPushButton):
    def __init__(self, number: int, title: str) -> None:
        super().__init__()
        self.number, self.title, self.state, self.hint = number, title, OPEN, ""
        self.setCheckable(True)
        self.setAutoExclusive(True)
        self.setFixedHeight(50)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setAccessibleName(f"Schritt {number}: {title}")

    def sizeHint(self) -> QSize:  # noqa: N802
        return QSize(190, 50)

    def paintEvent(self, event) -> None:  # noqa: ANN001, N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        palette = self.palette()
        accent, rect = palette.color(QPalette.ColorRole.Highlight), QRectF(self.rect())
        back = QColor(accent if self.isChecked() else palette.color(QPalette.ColorRole.Button))
        back.setAlpha(55 if self.isChecked() else 150 if self.underMouse() else 80)
        painter.fillRect(rect, back)
        if self.isChecked():
            painter.fillRect(QRectF(0, rect.height() - 3, rect.width(), 3), accent)
        circle = QRectF(12, 12, 26, 26)
        color = COLORS[self.state]
        painter.setPen(QPen(color, 1.6))
        painter.setBrush(color if self.state == DONE else Qt.BrushStyle.NoBrush)
        painter.drawEllipse(circle)
        font = self.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor("#10261a") if self.state == DONE else color)
        painter.drawText(circle, Qt.AlignmentFlag.AlignCenter, "✓" if self.state == DONE else str(self.number))
        painter.setPen(palette.color(QPalette.ColorRole.WindowText))
        width = int(rect.width()) - 56
        painter.drawText(QRectF(48, 6, width, 20), Qt.AlignmentFlag.AlignVCenter, f"{self.number}  {self.title}")
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(COLORS[WARN] if self.state == WARN else COLORS[OPEN])
        hint = painter.fontMetrics().elidedText(self.hint, Qt.TextElideMode.ElideRight, width)
        painter.drawText(QRectF(48, 25, width, 18), Qt.AlignmentFlag.AlignVCenter, hint)


class StepBar(QWidget):
    step_selected = pyqtSignal(int)

    def __init__(self, titles: list[str]) -> None:
        super().__init__()
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)
        self.steps = [_Step(i + 1, title) for i, title in enumerate(titles)]
        for i, step in enumerate(self.steps):
            step.clicked.connect(lambda _=False, n=i: self.step_selected.emit(n))
            layout.addWidget(step, 1)

    def set_current(self, index: int) -> None:
        self.steps[index].setChecked(True)

    def set_state(self, index: int, state: str, hint: str) -> None:
        step = self.steps[index]
        if (step.state, step.hint) != (state, hint):
            step.state, step.hint = state, hint
            step.setToolTip(hint)
            step.update()
