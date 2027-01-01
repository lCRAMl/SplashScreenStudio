"""Ansichten des Studios: Frame mit Fläche (Zoom, Ecken ziehen) und Zeitleiste."""

from __future__ import annotations

import numpy as np
from PyQt6.QtCore import QPointF, QRectF, Qt, pyqtSignal
from PyQt6.QtGui import (
    QBrush,
    QColor,
    QImage,
    QMouseEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QPixmap,
    QPolygonF,
    QWheelEvent,
)
from PyQt6.QtWidgets import QWidget

from splash_studio import tracking as core
from qt_splash import quad_point
from qt_splash.project import is_convex

from .model import StudioModel

COLOR_OK = QColor("#3fb950")
COLOR_LOW = QColor("#f85149")
COLOR_KEY = QColor("#f2cc60")
COLOR_HIDDEN = QColor("#ff9f43")
COLOR_SURFACE = QColor("#58a6ff")
COLOR_ANCHOR = QColor("#ff7ad9")
COLOR_BEND = QColor("#39d3c3")
DRAG_START_PX = 4      # so weit muss die Maus wandern, bevor sich die ganze Fläche bewegt
HANDLE_PX = 9          # Fangradius der Ecken in Bildschirm-Pixeln


def _diamond(center: QPointF, r: float) -> QPolygonF:
    x, y = center.x(), center.y()
    return QPolygonF([QPointF(x, y - r), QPointF(x + r, y), QPointF(x, y + r), QPointF(x - r, y)])


class FrameView(QWidget):
    """Frame mit Fläche, Keyframes, Textanker, gerechnetem Text und Text-Zone.

    Maus: vier Klicks setzen eine Fläche (Reihenfolge egal), Ecken ziehen verschiebt
    sie, in der Fläche ziehen verschiebt die ganze Fläche (beides wird Keyframe),
    die Rauten in der Mitte von Ober- und Unterkante ziehen die Krümmung,
    Umschalt + Ziehen setzt den Anker des Laufzeit-Texts, Mausrad zoomt um den
    Mauszeiger, rechte Taste verschiebt den Ausschnitt.

    ``mode`` ist der Schritt des Studios: Die Fläche lässt sich nur in „surface“
    ändern, in „look“ gibt es stattdessen Griffe für Zone, Drehung, Größe und Licht.
    """

    message = pyqtSignal(str)
    curvature_dragged = pyqtSignal()
    zone_changed = pyqtSignal(object)      # (u0, v0, u1, v1) beim Ziehen der Zone
    look_dragged = pyqtSignal(object)      # {"rotation": …, "max_size": …, "light_from": …, "light_height": …}

    def __init__(self, model: StudioModel) -> None:
        super().__init__()
        self.model = model
        self.zoom = 1.0                   # 1 = ganzes Bild passt hinein
        self.pan = QPointF(0, 0)          # Verschiebung in Bildschirm-Pixeln
        self._drag: tuple[str, int] | None = None
        self._before: np.ndarray | None = None          # Fläche vor dem Ziehen (zum Zurücknehmen)
        self._was_key = False
        self._press = QPointF(0, 0)                      # wo das Ziehen begann
        self._moved = False
        self._was_flat = False
        self.mode = "surface"                            # source, surface, look, finish
        self.zone: tuple[float, float, float, float] | None = None
        self.look_values: dict[str, float] = {"rotation": 0.0, "max_size": 0.3, "light_from": 0.0, "light_height": 45.0}
        self.light_used = True                           # wirkt das Licht bei dieser Technik?
        self.text_box: tuple[float, float, float, float] | None = None   # Text ungedreht, 0..1 auf der Fläche
        self.text_size: float | None = None              # tatsächliche Schriftgröße, sonst max_size
        self._zone_before: tuple[float, float, float, float] | None = None
        self._size_before = (0.0, 1.0)                   # Schriftgröße und Abstand zur Mitte beim Anfassen
        self.show_preview = True
        self._preview: tuple[int, QImage, tuple[int, int]] | None = None   # Frame, Bild, Ursprung
        self._pan_start: tuple[QPointF, QPointF] | None = None
        self.setMinimumSize(360, 260)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        tile = QPixmap(16, 16)
        tile.fill(QColor("#3a3a3a"))
        painter = QPainter(tile)
        painter.fillRect(0, 0, 8, 8, QColor("#2c2c2c"))
        painter.fillRect(8, 8, 8, 8, QColor("#2c2c2c"))
        painter.end()
        self._checker = QBrush(tile)
        model.changed.connect(self.update)

    @property
    def look_mode(self) -> bool:
        return self.mode == "look"

    def set_mode(self, mode: str) -> None:
        self.mode, self._drag = mode, None
        self.update()

    def set_look(self, spec, look, *, light_used: bool) -> None:  # noqa: ANN001 – TextSpec, Look
        """Werte, die sich im Bild ziehen lassen."""
        self.zone, self.light_used = spec.area, light_used
        self.look_values = {"rotation": spec.rotation, "max_size": spec.max_size,
                            "light_from": look.light_from, "light_height": look.light_height}
        self.update()

    # --- Geometrie ----------------------------------------------------------

    def image_rect(self) -> QRectF:
        w, h = self.model.source_size
        area = QRectF(self.rect()).adjusted(12, 12, -12, -12)
        scale = max(1e-6, min(area.width() / w, area.height() / h)) * self.zoom
        center = area.center() + self.pan
        return QRectF(center.x() - w * scale / 2, center.y() - h * scale / 2, w * scale, h * scale)

    def scale(self) -> float:
        return self.image_rect().width() / self.model.source_size[0]

    def to_view(self, point) -> QPointF:
        rect, s = self.image_rect(), self.scale()
        return QPointF(rect.x() + float(point[0]) * s, rect.y() + float(point[1]) * s)

    def to_source(self, pos: QPointF, *, clamp: bool = True) -> tuple[float, float]:
        rect, s = self.image_rect(), self.scale()
        x = (pos.x() - rect.x()) / s
        y = (pos.y() - rect.y()) / s
        if not clamp:
            return x, y
        w, h = self.model.source_size
        return min(max(x, 0.0), w - 1.0), min(max(y, 0.0), h - 1.0)

    def fit(self) -> None:
        self.zoom, self.pan = 1.0, QPointF(0, 0)
        self.update()

    def zoom_at(self, factor: float, pos: QPointF) -> None:
        """Zoomt so, dass der Bildpunkt unter ``pos`` dort bleibt."""
        before = self.to_source(pos, clamp=False)
        self.zoom = float(np.clip(self.zoom * factor, 1.0, 24.0))
        after = self.to_view(before)
        self.pan += pos - after
        if self.zoom == 1.0:
            self.pan = QPointF(0, 0)
        self.update()

    def corner_at(self, pos: QPointF) -> int | None:
        quad = self.model.quad(self.model.current)
        if quad is None or self.mode != "surface" or self.model.collects_corners():
            return None
        distances = [np.hypot(*(np.array([p.x(), p.y()]) - [pos.x(), pos.y()]))
                     for p in (self.to_view(c) for c in quad)]
        best = int(np.argmin(distances))
        return best if distances[best] <= HANDLE_PX else None

    def set_preview(self, frame: int, rgba: np.ndarray | None, origin: tuple[int, int] = (0, 0)) -> None:
        """Gerechneten Ausschnitt für ``frame`` zeigen (None = keiner)."""
        if rgba is None:
            self._preview = None
        else:
            h, w = rgba.shape[:2]
            image = QImage(np.ascontiguousarray(rgba).data, w, h, 4 * w, QImage.Format.Format_RGBA8888).copy()
            self._preview = (frame, image, origin)
        self.update()

    def has_preview(self) -> bool:
        return self._preview is not None and self._preview[0] == self.model.current

    def zone_points(self) -> list[QPointF] | None:
        """Ecken der Text-Zone in der Ansicht (bei gebogener Fläche auf dem Zylinder)."""
        if self.zone is None:
            return None
        u0, v0, u1, v1 = self.zone
        points = self.model.uv_to_image(self.model.current, np.array([(u0, v0), (u1, v0), (u1, v1), (u0, v1)]))
        return None if points is None else [self.to_view(p) for p in points]

    def outline(self, u0: float, v0: float, u1: float, v1: float, steps: int = 24) -> QPolygonF | None:
        """Rand eines Rechtecks in Flächen-Koordinaten – auf gebogener Fläche als Kurve."""
        s = np.linspace(0, 1, steps)
        top = np.stack([u0 + (u1 - u0) * s, np.full(steps, v0)], axis=1)
        right = np.stack([np.full(steps, u1), v0 + (v1 - v0) * s], axis=1)
        bottom = top[::-1].copy()
        bottom[:, 1] = v1
        left = right[::-1].copy()
        left[:, 0] = u0
        points = self.model.uv_to_image(self.model.current, np.concatenate([top, right, bottom, left]))
        return None if points is None else QPolygonF([self.to_view(p) for p in points])

    def _grid_lines(self) -> list[QPolygonF]:
        """Hilfslinien auf gebogener Fläche: Zum Einpassen müssen sie den Kanten des Schilds folgen."""
        lines = []
        s = np.linspace(0, 1, 24)
        for u in (0.25, 0.5, 0.75):
            pts = self.model.uv_to_image(self.model.current, np.stack([np.full_like(s, u), s], axis=1))
            if pts is not None:
                lines.append(QPolygonF([self.to_view(p) for p in pts]))
        for v in (0.25, 0.5, 0.75):
            pts = self.model.uv_to_image(self.model.current, np.stack([s, np.full_like(s, v)], axis=1))
            if pts is not None:
                lines.append(QPolygonF([self.to_view(p) for p in pts]))
        return lines

    def zone_handle_at(self, pos: QPointF) -> int | None:
        if not self.look_mode:
            return None
        points = self.zone_points()
        if points is None:
            return None
        distances = [np.hypot(p.x() - pos.x(), p.y() - pos.y()) for p in points]
        best = int(np.argmin(distances))
        return best if distances[best] <= HANDLE_PX else None

    # Griffe für Schrift und Licht: Um die Mitte der Zone gilt eine lineare Näherung der Fläche.

    def _zone_frame(self) -> tuple[np.ndarray, np.ndarray] | None:
        """Mitte der Zone in der Ansicht und 2×2-Matrix Flächenhöhen → Ansicht."""
        geometry = self.model.geometry()
        if self.zone is None or geometry is None or self.model.quad(self.model.current) is None:
            return None
        u, v = (self.zone[0] + self.zone[2]) / 2, (self.zone[1] + self.zone[3]) / 2
        d = 0.01
        pts = self.model.uv_to_image(self.model.current, np.array([(u, v), (u + d, v), (u, v + d)]))
        if pts is None:
            return None
        c, x, y = (np.array([p.x(), p.y()]) for p in map(self.to_view, pts))
        matrix = np.stack([(x - c) / (d * geometry[0]), (y - c) / d], axis=1)
        return (c, matrix) if abs(np.linalg.det(matrix)) > 1e-6 else None

    def _light_radius(self) -> float:
        points = self.zone_points() or []
        center = self._zone_frame()[0]
        far = max((np.hypot(p.x() - center[0], p.y() - center[1]) for p in points), default=60.0)
        return float(min(far + 50, max(70.0, 0.45 * min(self.width(), self.height()))))

    def look_handles(self) -> dict[str, QPointF]:
        """Griffe in Schritt 3: ``rotation``, ``size`` und ``light`` (in Ansichts-Koordinaten)."""
        frame = self._zone_frame() if self.look_mode else None
        if frame is None:
            return {}
        center, matrix = frame
        aspect = self.model.geometry()[0]
        u0, v0, u1, v1 = self.zone
        angle = np.radians(self.look_values["rotation"])
        turn = np.array([[np.cos(angle), -np.sin(angle)], [np.sin(angle), np.cos(angle)]])
        up = matrix @ turn @ np.array([0.0, -1.0])
        length = float(np.hypot(*up))
        box = self.text_box or (u0 + (u1 - u0) * 0.2, v0 + (v1 - v0) * 0.2, u1 - (u1 - u0) * 0.2, v1 - (v1 - v0) * 0.2)
        corner = np.array([(box[2] - (u0 + u1) / 2) * aspect, box[3] - (v0 + v1) / 2])
        handles = {
            "rotation": center + up / length * (length * (v1 - v0) / 2 + 26),
            "size": center + matrix @ turn @ corner,
        }
        if self.light_used:
            a, height = np.radians(self.look_values["light_from"]), np.radians(self.look_values["light_height"])
            handles["light"] = center + self._light_radius() * np.cos(height) * np.array([np.sin(a), -np.cos(a)])
        margin = HANDLE_PX
        return {name: QPointF(float(np.clip(p[0], margin, self.width() - margin)),
                              float(np.clip(p[1], margin, self.height() - margin))) for name, p in handles.items()}

    def look_handle_at(self, pos: QPointF) -> str | None:
        distances = {name: np.hypot(p.x() - pos.x(), p.y() - pos.y()) for name, p in self.look_handles().items()}
        name = min(distances, key=distances.get, default=None)
        return name if name is not None and distances[name] <= HANDLE_PX + 2 else None

    def inside_zone(self, pos: QPointF) -> bool:
        points = self.zone_points() if self.look_mode else None
        return points is not None and QPolygonF(points).containsPoint(pos, Qt.FillRule.OddEvenFill)

    def bend_points(self) -> list[QPointF] | None:
        """Griffe der Krümmung: Mitte der Oberkante und der Unterkante."""
        if self.mode != "surface" or self.model.collects_corners():
            return None
        points = self.model.uv_to_image(self.model.current, np.array([(0.5, 0.0), (0.5, 1.0)]))
        return None if points is None else [self.to_view(p) for p in points]

    def bend_handle_at(self, pos: QPointF) -> int | None:
        for i, p in enumerate(self.bend_points() or []):
            if np.hypot(p.x() - pos.x(), p.y() - pos.y()) <= HANDLE_PX:
                return i
        return None

    def inside_surface(self, pos: QPointF) -> bool:
        """Liegt der Mauszeiger in der Fläche (dann lässt sie sich als Ganzes ziehen)?"""
        quad = self.model.quad(self.model.current)
        if quad is None or self.mode != "surface" or self.model.collects_corners():
            return False
        return QPolygonF([self.to_view(p) for p in quad]).containsPoint(pos, Qt.FillRule.OddEvenFill)

    def anchor_view(self) -> QPointF | None:
        quad = self.model.quad(self.model.current)
        if quad is None:
            return None
        u, v = self.model.anchor or (0.5, 0.5)
        return self.to_view(quad_point([tuple(p) for p in quad], u, v))

    # --- Zeichnen -----------------------------------------------------------

    def paintEvent(self, event: QPaintEvent | None) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#1e1e1e"))
        model = self.model
        if model.frames is None:
            painter.setPen(QColor("#9a9a9a"))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter,
                             "PNG-Ordner oder Video rechts öffnen – oder hierher ziehen")
            return
        rect = self.image_rect()
        painter.fillRect(rect.intersected(QRectF(self.rect())), self._checker)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self.zoom < 3)
        painter.drawImage(rect, model.frames.display[model.current])
        if self.show_preview and self.has_preview():
            _, image, (ox, oy) = self._preview
            s = self.scale()
            painter.drawImage(QRectF(rect.x() + ox * s, rect.y() + oy * s, image.width() * s, image.height() * s), image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        quad = model.quad(model.current)
        if quad is not None and not model.collecting:
            if self.look_mode:
                self._paint_look(painter, quad)
            elif self.mode == "surface":
                self._paint_surface(painter, quad)
            elif self.mode == "finish" and not (self.show_preview and self.has_preview()):
                self._paint_anchor(painter)
        if self.mode != "surface":
            return
        self._paint_pending(painter)
        if model.collects_corners() and not model.pending:
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRectF(self.rect()).adjusted(0, 16, 0, 0),
                             Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter,
                             "Klicke die vier Ecken der Fläche an – Reihenfolge egal")

    def _paint_surface(self, painter: QPainter, quad: np.ndarray) -> None:
        model = self.model
        is_key = model.current in model.keyframes
        conf = model.confidence(model.current)
        color = COLOR_SURFACE if conf is None or conf >= core.LOW_CONFIDENCE else COLOR_LOW
        points = [self.to_view(p) for p in quad]
        fill = QColor(color)
        fill.setAlpha(28)
        painter.setPen(QPen(color, 1.6))
        painter.setBrush(fill)
        curved = model.shape.curved
        outline = self.outline(0, 0, 1, 1) if curved else None
        painter.drawPolygon(outline if outline is not None else QPolygonF(points))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if curved:
            painter.setPen(QPen(QColor(color.red(), color.green(), color.blue(), 150), 1, Qt.PenStyle.DashLine))
            for line in self._grid_lines():
                painter.drawPolyline(line)

        # Fangbereich der Vorlage um jede Ecke (wie groß der Ausschnitt fürs Tracking ist)
        r = model.radius * self.scale()
        painter.setPen(QPen(QColor(255, 255, 255, 120 if is_key else 50), 1, Qt.PenStyle.DashLine))
        for i, p in enumerate(points):
            if i not in model.hidden:
                painter.drawRect(QRectF(p.x() - r, p.y() - r, 2 * r, 2 * r))

        for i, p in enumerate(points):
            painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
            painter.setBrush(COLOR_KEY if is_key else color)
            label = str(i + 1)
            if i in model.hidden:         # hohl und gestrichelt: hier wird nichts gesucht
                painter.setPen(QPen(COLOR_HIDDEN, 2, Qt.PenStyle.DotLine))
                painter.setBrush(QColor(0, 0, 0, 90))
                label += " verdeckt"
            painter.drawEllipse(p, 5, 5)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRectF(p.x() + 6, p.y() - 18, 90, 16), Qt.AlignmentFlag.AlignLeft, label)
        for p in self.bend_points() or []:
            painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
            painter.setBrush(COLOR_BEND)
            painter.drawPolygon(_diamond(p, 7))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        if self._drag is not None and self._drag[0] == "bend":
            p = self.bend_points()[self._drag[1]]
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QPointF(p.x() + 12, p.y() - 8), f"{model.shape.curvature:.0f}°")

        self._paint_anchor(painter)

    def _paint_anchor(self, painter: QPainter) -> None:
        anchor = self.anchor_view()
        if anchor is not None:
            painter.setPen(QPen(COLOR_ANCHOR, 1.5))
            painter.drawLine(QPointF(anchor.x() - 9, anchor.y()), QPointF(anchor.x() + 9, anchor.y()))
            painter.drawLine(QPointF(anchor.x(), anchor.y() - 9), QPointF(anchor.x(), anchor.y() + 9))

    def _paint_look(self, painter: QPainter, quad: np.ndarray) -> None:
        """Schritt „Text“: Fläche dezent, Zone mit Ecken, dazu die Griffe für Drehung, Größe und Licht."""
        painter.setPen(QPen(QColor(88, 166, 255, 110), 1))
        plate = self.outline(0, 0, 1, 1) if self.model.shape.curved else None
        painter.drawPolygon(plate if plate is not None else QPolygonF([self.to_view(p) for p in quad]))
        points = self.zone_points()
        if points is None:
            return
        painter.setPen(QPen(COLOR_ANCHOR, 1.2, Qt.PenStyle.DashLine))
        zone = self.outline(*self.zone) if self.model.shape.curved else None
        painter.drawPolygon(zone if zone is not None else QPolygonF(points))
        painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
        painter.setBrush(COLOR_ANCHOR)
        for p in points:
            painter.drawRect(QRectF(p.x() - 4, p.y() - 4, 8, 8))
        self._paint_handles(painter)
        painter.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_handles(self, painter: QPainter) -> None:
        handles, frame = self.look_handles(), self._zone_frame()
        if not handles:
            return
        center = QPointF(*frame[0])
        dark = QPen(QColor(0, 0, 0, 200), 1)
        for name, color in (("rotation", COLOR_ANCHOR), ("light", COLOR_KEY)):
            if name in handles:
                line = QColor(color)
                line.setAlpha(110)
                painter.setPen(QPen(line, 1, Qt.PenStyle.DotLine))
                painter.drawLine(center, handles[name])
        painter.setPen(dark)
        painter.setBrush(COLOR_ANCHOR)
        painter.drawEllipse(handles["rotation"], 7, 7)
        painter.setBrush(QColor("#ffffff"))
        x, y = handles["size"].x(), handles["size"].y()
        painter.drawPolygon(QPolygonF([QPointF(x + 7, y - 7), QPointF(x + 7, y + 7), QPointF(x - 7, y + 7)]))
        if "light" in handles:
            sun = handles["light"]
            painter.setPen(QPen(COLOR_KEY, 2))
            for a in np.linspace(0, 2 * np.pi, 8, endpoint=False):
                d = QPointF(float(np.cos(a)), float(np.sin(a)))
                painter.drawLine(sun + d * 8, sun + d * 12)
            painter.setPen(dark)
            painter.setBrush(COLOR_KEY)
            painter.drawEllipse(sun, 6, 6)
        kind = self._drag[0] if self._drag is not None else ""
        if kind in handles:
            v = self.look_values
            text = {"rotation": f"{v['rotation']:.0f}°", "size": f"{v['max_size']:.2f}",
                    "light": f"von {v['light_from']:.0f}°, Höhe {v['light_height']:.0f}°"}[kind]
            painter.setPen(QColor("#ffffff"))
            painter.drawText(handles[kind] + QPointF(14, -10), text)

    def _paint_pending(self, painter: QPainter) -> None:
        pending = [self.to_view(p) for p in self.model.pending]
        if not pending:
            return
        painter.setPen(QPen(COLOR_KEY, 1.4, Qt.PenStyle.DashLine))
        for a, b in zip(pending, pending[1:]):
            painter.drawLine(a, b)
        for i, p in enumerate(pending):
            painter.setPen(QPen(QColor(0, 0, 0, 200), 1))
            painter.setBrush(COLOR_KEY)
            painter.drawEllipse(p, 5, 5)
            painter.setPen(QColor("#ffffff"))
            painter.drawText(QRectF(p.x() + 6, p.y() - 18, 20, 16), Qt.AlignmentFlag.AlignLeft, str(i + 1))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QColor("#ffffff"))
        painter.drawText(QRectF(self.rect()).adjusted(0, 16, 0, 0),
                         Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignHCenter, f"Ecke {len(pending) + 1} von 4")

    # --- Maus ---------------------------------------------------------------

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        if event is None or self.model.frames is None:
            return
        self.zoom_at(1.25 if event.angleDelta().y() > 0 else 0.8, event.position())

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        model = self.model
        if event is None or model.frames is None:
            return
        pos = event.position()
        if event.button() == Qt.MouseButton.RightButton:
            self._pan_start = (pos, QPointF(self.pan))
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if self.mode == "source":
            return
        if not self.look_mode and event.modifiers() & Qt.KeyboardModifier.ShiftModifier and model.quad(model.current) is not None:
            self._drag = ("anchor", -1)
            self._move_anchor(pos)
            return
        zone_handle = self.zone_handle_at(pos)
        if zone_handle is not None:
            self._drag = ("zone", zone_handle)
            return
        handle = self.look_handle_at(pos)
        if handle is not None:
            self._drag = (handle, -1)
            center = self._zone_frame()[0]
            size = self.look_values["max_size"]
            self._size_before = (min(size, self.text_size or size),
                                 max(8.0, float(np.hypot(pos.x() - center[0], pos.y() - center[1]))))
            return
        if self.inside_zone(pos):
            self._drag, self._press, self._zone_before = ("zone_move", -1), pos, self.zone
            return
        if self.mode != "surface":
            return
        corner = self.corner_at(pos)
        if corner is not None:
            self._drag = ("corner", corner)
            self._before = model.quad(model.current).copy()
            self._was_key = model.current in model.keyframes
            return
        bend = self.bend_handle_at(pos)
        if bend is not None:
            self._drag, self._press = ("bend", bend), pos - self.bend_points()[bend]   # Versatz zum Griff
            self._was_flat = not model.shape.curved
            return
        if self.inside_surface(pos):
            self._drag, self._press, self._moved = ("surface", -1), pos, False
            self._before = model.quad(model.current).copy()
            return
        if model.collects_corners():
            try:
                model.add_pending_corner(self.to_source(pos))
            except ValueError as exc:
                self.message.emit(str(exc))

    def mouseMoveEvent(self, event: QMouseEvent | None) -> None:
        if event is None or self.model.frames is None:
            return
        pos = event.position()
        if self._pan_start is not None:
            start, pan = self._pan_start
            self.pan = pan + (pos - start)
            self.update()
            return
        if self._drag is not None:
            kind, corner = self._drag
            if kind == "corner":
                self.model.move_corner(self.model.current, corner, self.to_source(pos), final=False)
            elif kind == "zone":
                self._move_zone(corner, pos)
            elif kind == "zone_move":
                self._shift_zone(pos)
            elif kind in ("rotation", "size", "light"):
                self._drag_look(kind, pos, snap=bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier))
            elif kind == "bend":
                self._bend(corner, pos)
            elif kind == "surface":
                self._move_surface(pos)
            else:
                self._move_anchor(pos)
            return
        if self.corner_at(pos) is not None or self.zone_handle_at(pos) is not None:
            cursor = Qt.CursorShape.SizeAllCursor
        elif self.bend_handle_at(pos) is not None:
            cursor = Qt.CursorShape.SizeVerCursor
        elif self.look_handle_at(pos) is not None:
            cursor = Qt.CursorShape.PointingHandCursor
        elif self.inside_surface(pos) or self.inside_zone(pos):
            cursor = Qt.CursorShape.OpenHandCursor
        else:
            cursor = Qt.CursorShape.CrossCursor if self.mode == "surface" else Qt.CursorShape.ArrowCursor
        self.setCursor(cursor)

    def mouseReleaseEvent(self, event: QMouseEvent | None) -> None:
        if event is None:
            return
        if event.button() == Qt.MouseButton.RightButton:
            self._pan_start = None
            self.setCursor(Qt.CursorShape.CrossCursor if self.mode == "surface" else Qt.CursorShape.ArrowCursor)
            return
        if self._drag is not None and self._drag[0] == "corner":
            model = self.model
            quad = model.quad(model.current).copy()
            quad[self._drag[1]] = self.to_source(event.position())
            if is_convex([tuple(p) for p in quad]):
                model.move_corner(model.current, self._drag[1], tuple(quad[self._drag[1]]), final=True)
            else:
                # Über Kreuz gezogen: zurücknehmen statt einen ungültigen Keyframe zu speichern
                if self._was_key:
                    model.set_keyframe(model.current, self._before, final=False)
                else:
                    model.remove_keyframe(model.current)
                self.message.emit("Ecke zurückgesetzt: so wäre die Fläche kein gültiges Viereck")
        elif self._drag is not None and self._drag[0] == "surface" and self._moved:
            self.model.set_keyframe(self.model.current, self.model.quad(self.model.current))   # jetzt verfolgen
        self._drag = None
        self._before = None
        self.update()

    def _move_surface(self, pos: QPointF) -> None:
        """Ganze Fläche verschieben; bleibt mit allen Ecken im Bild."""
        delta = pos - self._press
        if not self._moved and np.hypot(delta.x(), delta.y()) < DRAG_START_PX:
            return
        self._moved = True
        shift = np.array([delta.x(), delta.y()]) / self.scale()
        limit = np.array(self.model.source_size, dtype=float) - 1
        low = np.minimum(-self._before.min(axis=0), 0)
        high = np.maximum(limit - self._before.max(axis=0), 0)
        self.model.set_keyframe(self.model.current, self._before + np.clip(shift, low, high), final=False)

    def _bend(self, handle: int, pos: QPointF) -> None:
        model = self.model
        bow = model.bow_towards(model.current, float(handle), self.to_source(pos - self._press, clamp=False))
        if bow is not None:
            self.curvature_dragged.emit()
            model.set_bow(model.current, bow, derive=self._was_flat)

    def _move_zone(self, handle: int, pos: QPointF) -> None:
        """Zonen-Ecke ziehen: (0) oben links, (1) oben rechts, (2) unten rechts, (3) unten links."""
        quad = self.model.quad(self.model.current)
        if quad is None or self.zone is None:
            return
        point = self.to_source(pos, clamp=False)
        uv = self.model.image_to_uv(self.model.current, point)
        u, v = uv if uv is not None else core.to_surface(quad, point)   # neben der gebogenen Fläche: flach genähert
        u, v = float(np.clip(u, 0, 1)), float(np.clip(v, 0, 1))
        u0, v0, u1, v1 = self.zone
        gap = 0.05
        if handle in (0, 3):
            u0 = min(u, u1 - gap)
        else:
            u1 = max(u, u0 + gap)
        if handle in (0, 1):
            v0 = min(v, v1 - gap)
        else:
            v1 = max(v, v0 + gap)
        self.zone = (round(u0, 3), round(v0, 3), round(u1, 3), round(v1, 3))
        self.zone_changed.emit(self.zone)
        self.update()

    def _shift_zone(self, pos: QPointF) -> None:
        """Ganze Zone verschieben; sie bleibt auf der Fläche."""
        frame = self._zone_frame()
        if frame is None or self._zone_before is None:
            return
        delta = pos - self._press
        du, dv = np.linalg.solve(frame[1], np.array([delta.x(), delta.y()])) / (self.model.geometry()[0], 1.0)
        u0, v0, u1, v1 = self._zone_before
        du, dv = float(np.clip(du, -u0, 1 - u1)), float(np.clip(dv, -v0, 1 - v1))
        zone = (round(u0 + du, 3), round(v0 + dv, 3), round(u1 + du, 3), round(v1 + dv, 3))
        if zone != self.zone:
            self.zone = zone
            self.zone_changed.emit(zone)
            self.update()

    def _drag_look(self, kind: str, pos: QPointF, *, snap: bool) -> None:
        """Drehung, Größe oder Licht am Griff ziehen. Umschalt rastet Winkel auf 15° ein."""
        frame = self._zone_frame()
        if frame is None:
            return
        delta = np.array([pos.x(), pos.y()]) - frame[0]
        distance = float(np.hypot(*delta))
        if kind == "rotation":
            x, y = np.linalg.solve(frame[1], delta)
            angle = float(np.degrees(np.arctan2(x, -y)))
            angle = round(angle / 15) * 15 if snap else 0.0 if abs(angle) < 1.5 else round(angle, 1)
            values = {"rotation": angle}
        elif kind == "size":
            size, start = self._size_before
            values = {"max_size": round(float(np.clip(size * distance / start, 0.03, 0.8)), 3)}
        else:
            angle = float(np.degrees(np.arctan2(delta[0], -delta[1]))) % 360
            angle = round(angle / 15) * 15 % 360 if snap else round(angle) % 360
            height = np.degrees(np.arccos(np.clip(distance / self._light_radius(), 0, 1)))
            values = {"light_from": angle, "light_height": int(np.clip(round(height), 1, 90))}
        self.look_values.update(values)
        self.look_dragged.emit(values)
        self.update()

    def _move_anchor(self, pos: QPointF) -> None:
        quad = self.model.quad(self.model.current)
        if quad is not None:
            self.model.set_anchor(core.to_surface(quad, self.to_source(pos)))


class Timeline(QWidget):
    """Frames als Balken (Farbe = schlechteste Ecke), Keyframes als Rauten; Klick springt, Mausrad blättert."""

    frame_selected = pyqtSignal(int)
    _MARGIN = 10

    def __init__(self, model: StudioModel) -> None:
        super().__init__()
        self.model = model
        self.setMinimumHeight(58)
        model.changed.connect(self.update)

    def _cell(self) -> float:
        return (self.width() - 2 * self._MARGIN) / max(1, self.model.frame_count)

    def frame_at(self, x: float) -> int:
        return int(max(0, min(self.model.frame_count - 1, (x - self._MARGIN) // self._cell())))

    def x_of(self, frame: int) -> float:
        return self._MARGIN + (frame + 0.5) * self._cell()

    def paintEvent(self, event: QPaintEvent | None) -> None:
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#252525"))
        model = self.model
        n = model.frame_count
        if n == 0:
            return
        cell = self._cell()
        top, bottom = 16.0, self.height() - 18.0
        has_surface = model.quads() is not None
        for i in range(n):
            conf = model.confidence(i)
            if conf is None:
                color = QColor("#4a5a70") if has_surface else QColor("#3a3a3a")
            elif conf >= core.LOW_CONFIDENCE:
                color = COLOR_OK
            else:
                color = COLOR_LOW
            painter.fillRect(QRectF(self._MARGIN + i * cell, top, max(1.0, cell - 1), bottom - top), color)
        painter.setPen(QColor("#9a9a9a"))
        step = 10 if cell * 10 >= 28 else 50
        for i in range(0, n, step):
            painter.drawText(QRectF(self._MARGIN + i * cell - 20, bottom + 1, 40, 16), Qt.AlignmentFlag.AlignCenter, str(i))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor(0, 0, 0, 180), 1))
        painter.setBrush(COLOR_KEY)
        for frame in model.keyframes:
            painter.drawPolygon(_diamond(QPointF(self.x_of(frame), 8), 6))
        painter.setPen(QPen(QColor("#ffffff"), 2))
        x = self.x_of(model.current)
        painter.drawLine(QPointF(x, 2), QPointF(x, bottom))

    def mousePressEvent(self, event: QMouseEvent | None) -> None:
        if event is not None and event.buttons() & Qt.MouseButton.LeftButton and self.model.frame_count:
            self.frame_selected.emit(self.frame_at(event.position().x()))

    mouseMoveEvent = mousePressEvent

    def wheelEvent(self, event: QWheelEvent | None) -> None:
        if event is not None and self.model.frame_count and event.angleDelta().y():
            self.frame_selected.emit(self.model.current + (-1 if event.angleDelta().y() > 0 else 1))
