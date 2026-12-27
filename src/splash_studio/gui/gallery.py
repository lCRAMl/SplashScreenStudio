"""Galerie der Schrifttechniken: kleine Vorschau auf der eigenen Fläche, Passendes zuerst."""

from __future__ import annotations

import numpy as np
from PyQt6.QtCore import QSize, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QIcon, QImage, QPixmap
from PyQt6.QtWidgets import QButtonGroup, QHBoxLayout, QListView, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from splash_studio.bake.techniques import CATALOG, GROUPS

from . import controls

THUMB = QSize(108, 62)         # drei nebeneinander
SUGGESTED, ALL = "suggested", "all"


class TechniqueGallery(QWidget):
    chosen = pyqtSignal(str)

    def __init__(self) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        row.setSpacing(3)
        self._filters = QButtonGroup(self)
        self.buttons: dict[str, controls.ToggleButton] = {}
        for key, text in ((SUGGESTED, "Passend"), (ALL, "Alle"), ("simple", "Einfach"), ("light", "Licht"), ("material", "Material")):
            button = controls.ToggleButton(text)
            button.setToolTip({SUGGESTED: "Vorschläge für deinen Untergrund", ALL: "Alle Techniken"}.get(key) or GROUPS[key])
            button.clicked.connect(lambda _=False, k=key: self.show_group(k))
            self._filters.addButton(button)
            self.buttons[key] = button
            row.addWidget(button)
        layout.addLayout(row)
        self.list = QListWidget()
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setIconSize(THUMB)
        self.list.setGridSize(QSize(THUMB.width() + 8, THUMB.height() + 26))
        self.list.setUniformItemSizes(True)
        self.list.setFixedHeight(3 * (THUMB.height() + 26) + 8)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        controls.halo_scrollbars(self.list)
        self.list.itemClicked.connect(lambda item: self.chosen.emit(item.data(Qt.ItemDataRole.UserRole)))
        layout.addWidget(self.list)
        blank = QPixmap(THUMB)
        blank.fill(QColor("#2a2a2a"))
        self._blank = QIcon(blank)
        self._icons: dict[str, QIcon] = {}
        self._ranking: tuple[str, ...] = ()
        self._current = ""
        self.group = ALL
        self.show_group(ALL)

    def ids(self) -> list[str]:
        return [self.list.item(i).data(Qt.ItemDataRole.UserRole) for i in range(self.list.count())]

    def show_group(self, group: str) -> None:
        self.group = group
        self.buttons[group].setChecked(True)
        if group == SUGGESTED:
            keys = list(self._ranking) or list(CATALOG)
        else:
            keys = [k for k, t in CATALOG.items() if group in (ALL, t.group)]
        self.list.clear()
        for key in keys:
            technique = CATALOG[key]
            star = "★ " if key in self._ranking[:3] else ""
            item = QListWidgetItem(self._icons.get(key, self._blank), star + technique.name)
            item.setData(Qt.ItemDataRole.UserRole, key)
            item.setToolTip(f"{technique.name}: {technique.hint}" + ("\nEmpfohlen für diesen Untergrund" if star else ""))
            item.setTextAlignment(Qt.AlignmentFlag.AlignHCenter)
            self.list.addItem(item)
        self.list.scrollToTop()
        self.select(self._current)

    def set_ranking(self, ranking: tuple[str, ...]) -> None:
        first = not self._ranking and bool(ranking)
        self._ranking = tuple(ranking)
        self.buttons[SUGGESTED].setEnabled(bool(ranking))
        self.show_group(SUGGESTED if first else ALL if not ranking else self.group)

    def select(self, technique: str) -> None:
        self._current = technique
        self.list.blockSignals(True)
        self.list.setCurrentItem(None)
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == technique:
                self.list.setCurrentRow(i)
        self.list.blockSignals(False)

    def clear_thumbnails(self) -> None:
        self._icons = {}
        self.show_group(self.group)

    def set_thumbnail(self, technique: str, rgb: np.ndarray) -> None:
        h, w = rgb.shape[:2]
        image = QImage(np.ascontiguousarray(rgb).data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
        pixmap = QPixmap.fromImage(image).scaled(THUMB, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                                                 Qt.TransformationMode.SmoothTransformation)
        pixmap = pixmap.copy((pixmap.width() - THUMB.width()) // 2, (pixmap.height() - THUMB.height()) // 2,
                             THUMB.width(), THUMB.height())
        self._icons[technique] = QIcon(pixmap)
        for i in range(self.list.count()):
            if self.list.item(i).data(Qt.ItemDataRole.UserRole) == technique:
                self.list.item(i).setIcon(self._icons[technique])
