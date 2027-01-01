"""Zustand des Splash Studios: Medium, Frames, Fläche (Keyframes + Tracking), Projekt-Abschnitte.

Ecken in Pixeln des Mediums, Reihenfolge oben links, oben rechts, unten rechts,
unten links. Ins Projekt (``*.splash.json``) gehen sie relativ zur Bildgröße.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
from PyQt6.QtCore import QObject, pyqtSignal

from splash_studio import tracking as core
from qt_splash import (
    ProjectError,
    SplashProject,
    TrackData,
    TrackError,
    load_project,
    load_track,
    project_path,
    sidecar_path,
)
from qt_splash.project import is_convex, quad_point

from splash_studio.bake.surface import (
    OUTSIDE,
    SurfaceShape,
    curvature_for_bow,
    estimate_focal,
    frame_warp,
    is_mirrored,
    metric_aspect,
    upright,
)


class InvalidSurface(ValueError):
    """Die Fläche ist in einigen Frames kein gültiges Viereck."""

    def __init__(self, frames: list[int], message: str) -> None:
        super().__init__(message)
        self.frames = frames


class ProjectMismatch(ProjectError):
    """Projekt gehört zu einem anderen Stand des Mediums (andere Frames oder anderes Format)."""

    def __init__(self, project: SplashProject, message: str) -> None:
        super().__init__(message)
        self.project = project


EDITOR_SECTION = "editor"
MAX_DRAG_BOW = 0.4               # × Sehnenlänge – so weit lässt sich der Bogen ziehen


class StudioModel(QObject):
    """Alles, was gespeichert wird oder die Ansichten zeigen."""

    changed = pyqtSignal()           # Frame, Fläche, Tracking
    tracking_needed = pyqtSignal()   # Keyframes geändert → neu verfolgen
    dirty_changed = pyqtSignal(bool)
    corners_placed = pyqtSignal()    # vier Ecken angeklickt

    def __init__(self) -> None:
        super().__init__()
        self.media_path: Path | None = None
        self.frames: core.FrameStack | None = None
        self.current = 0
        self.keyframes: dict[int, np.ndarray] = {}        # Frame → (4, 2)
        self.result: core.QuadTrackResult | None = None    # Rohdaten des Trackings
        self.stored: np.ndarray | None = None              # geglättete Ecken aus der Datei, bis neu getrackt ist
        self.smoothing = 3
        self.radius = core.CORNER_RADIUS
        self.search = core.CORNER_SEARCH
        self.hidden: frozenset[int] = frozenset()          # verdeckte Ecken: berechnen statt suchen
        self.anchor: tuple[float, float] | None = None     # Anker des Laufzeit-Texts (u, v); None = noch offen
        self.sections: dict[str, Any] = {}                 # weitere Projekt-Abschnitte (text, look …)
        self.legacy_track: TrackData | None = None         # alte .track.json: Textposition übernehmen
        self.pending: list[tuple[float, float]] = []       # Ecken, die gerade angeklickt werden
        self.collecting = False                            # nächste vier Klicks = neue Fläche
        self.dirty = False
        self.surface_version = 0                           # zählt jede Änderung der Fläche (für die Analyse)
        self.preview_text: dict[str, Any] = {}             # Beispieltext der Vorschau (Abschnitt editor)
        self.splash_config: dict[str, Any] = {}            # Werte aus Schritt 4 (Abschnitt editor)
        self.replaces_foreign = False                      # neben dem Medium liegt ein Projekt, das nicht passt
        self._smoothed: np.ndarray | None = None
        self._geometry: tuple[int, float, float] | None = None   # (surface_version, Seitenverhältnis, Brennweite)

    # -- Abfragen -------------------------------------------------------------------

    @property
    def frame_count(self) -> int:
        return len(self.frames) if self.frames is not None else 0

    @property
    def source_size(self) -> tuple[int, int]:
        return self.frames.source_size if self.frames is not None else (1, 1)

    def quads(self) -> np.ndarray | None:
        """Ecken aller Frames (geglättet, Keyframes exakt) oder None, solange nichts getrackt ist."""
        if self._smoothed is None:
            if self.result is not None:
                keys = {k: q for k, q in self.keyframes.items()}
                self._smoothed = core.smooth_quads(self.result.quads, self.smoothing, keys)
            elif self.stored is not None:
                self._smoothed = self.stored
        return self._smoothed

    def quad(self, frame: int) -> np.ndarray | None:
        if frame in self.keyframes:
            return self.keyframes[frame]
        quads = self.quads()
        return None if quads is None else quads[frame]

    def confidence(self, frame: int) -> float | None:
        quad = self.quad(frame)
        if quad is not None and not is_convex([tuple(p) for p in quad]):
            return 0.0                    # ungültige Fläche zählt wie verloren, auch im Keyframe
        if frame in self.keyframes:
            return 1.0
        return None if self.result is None else float(self.result.confidence[frame].min())

    def invalid_frames(self) -> list[int]:
        """Frames, in denen die Fläche kein gültiges Viereck ist (überschlagen, entartet)."""
        quads = self.quads()
        if quads is None:
            return []
        return [i for i, q in enumerate(quads) if not is_convex([tuple(p) for p in q])]

    def low_confidence_frames(self) -> list[int]:
        """Unsichere oder ungültige Frames – dort sollte man nachschauen."""
        bad = set(self.invalid_frames())
        if self.result is not None:
            bad |= {i for i in range(self.frame_count) if self.confidence(i) < core.LOW_CONFIDENCE}
        return sorted(bad)

    def complete(self) -> bool:
        """Für jeden Frame ein Viereck – erst dann lässt sich speichern."""
        quads = self.quads()
        return quads is not None and len(quads) == self.frame_count

    # -- Ändern ---------------------------------------------------------------------

    def load(self, frames: core.FrameStack, media_path: Path) -> None:
        self.frames, self.media_path = frames, media_path
        self.current = 0
        self.keyframes, self.result, self.stored, self._smoothed = {}, None, None, None
        self.anchor, self.sections, self.pending, self.collecting = None, {}, [], False
        self.preview_text, self.splash_config, self.replaces_foreign = {}, {}, False
        self.surface_version += 1
        self.smoothing, self.radius, self.search = 3, core.CORNER_RADIUS, core.CORNER_SEARCH
        self.hidden = frozenset()
        self.legacy_track = self._read_legacy_track(media_path)
        self._set_dirty(False)
        self.changed.emit()

    def set_frame(self, frame: int) -> None:
        frame = max(0, min(self.frame_count - 1, frame))
        if frame != self.current:
            self.current = frame
            self.pending, self.collecting = [], False
            self.changed.emit()

    def collects_corners(self) -> bool:
        """Zählen Klicks im aktuellen Frame als neue Ecken?"""
        return self.collecting or bool(self.pending) or self.quad(self.current) is None

    def start_collecting(self) -> None:
        self.collecting, self.pending = True, []
        self.changed.emit()

    def cancel_collecting(self) -> None:
        if self.collecting or self.pending:
            self.collecting, self.pending = False, []
            self.changed.emit()

    def add_pending_corner(self, point: tuple[float, float]) -> bool:
        """Ecke beim Anklicken sammeln; True, sobald vier beisammen sind (→ Keyframe)."""
        self.pending.append(point)
        if len(self.pending) == 4:
            quad = np.array(self.pending, dtype=float)
            self.pending, self.collecting = [], False
            quad = self._ordered(quad)
            if not is_convex([tuple(p) for p in quad]):
                self.changed.emit()
                raise ValueError("Die vier Ecken ergeben kein gültiges Viereck – eine liegt zwischen den anderen")
            self.set_keyframe(self.current, quad)
            self.corners_placed.emit()
            return True
        self.changed.emit()
        return False

    def _ordered(self, quad: np.ndarray) -> np.ndarray:
        """Angeklickte Ecken sortieren: wie die vorhandene Fläche, sonst aufrecht (Reihenfolge egal)."""
        quad = upright(quad)
        others = [k for k in self.keyframes if k != self.current]
        known = self.quad(self.current)
        if known is None and others:      # noch nicht verfolgt: nächster Keyframe
            known = self.keyframes[min(others, key=lambda k: abs(k - self.current))]
        if known is None or not (others or self.stored is not None):
            return quad                   # einziger Keyframe wird ersetzt: neu ausrichten
        if is_mirrored(known):
            quad = quad[::-1]
        shape = known - known.mean(axis=0)
        return min((np.roll(quad, -k, axis=0) for k in range(4)),
                   key=lambda q: float(((q - q.mean(axis=0) - shape) ** 2).sum()))

    def pin_keyframe(self, frame: int) -> bool:
        """Fläche, wie sie in ``frame`` liegt, als Keyframe festhalten."""
        quad = self.quad(frame)
        if quad is None or frame in self.keyframes:
            return False
        self.set_keyframe(frame, quad)
        return True

    def mirrored(self) -> bool:
        quad = self.quad(self.current)
        return quad is not None and is_mirrored(quad)

    def turn_surface(self) -> bool:
        """Oberkante der Fläche um eine Seite weiterdrehen; eine gespiegelte Fläche wird aufgerichtet."""
        quad = self.quad(self.current)
        if quad is None:
            return False
        if is_mirrored(quad):
            target = upright(quad)
            order = [int(np.argmin(((quad - p) ** 2).sum(axis=1))) for p in target]
            shape = self.shape            # vorn und hinten tauschen: Wölbung im Bild behalten
            if shape.curved:
                flip = {(3, 2, 1, 0): -1, (1, 0, 3, 2): 1}.get(tuple(order), 0)      # sonst: andere Achse
                bows = tuple((f, flip * b) for f, b in shape.bow) if flip else ()
                self.sections["shape"] = SurfaceShape(-shape.curvature, shape.focal, bows).to_dict()
        else:
            order = [1, 2, 3, 0]
            focal = self.shape.focal      # die Krümmungsachse dreht mit: alte Wölbung passt nicht mehr
            self.sections.pop("shape", None)
            if focal:
                self.sections["shape"] = SurfaceShape(0.0, focal).to_dict()
        if self.anchor is not None:       # Anker bleibt an derselben Stelle im Bild
            self.anchor = core.to_surface(quad[order], quad_point([tuple(p) for p in quad], *self.anchor))
        self.keyframes = {k: q[order] for k, q in self.keyframes.items()}
        self.hidden = frozenset(order.index(c) for c in self.hidden)
        if self.stored is not None:
            self.stored = self.stored[:, order]
        if self.result is not None:
            self.result = replace(self.result, quads=self.result.quads[:, order],
                                  confidence=self.result.confidence[:, order])
        self._touch(tracking=bool(self.keyframes))
        return True

    def set_keyframe(self, frame: int, quad: np.ndarray, *, final: bool = True) -> None:
        self.keyframes[frame] = np.asarray(quad, dtype=float).copy()
        if self.anchor is None:
            self.anchor = self._anchor_from_legacy(frame, self.keyframes[frame])
        self._touch(tracking=final)

    def move_corner(self, frame: int, corner: int, point: tuple[float, float], *, final: bool = True) -> None:
        quad = self.quad(frame)
        if quad is None:
            return
        quad = quad.copy()
        quad[corner] = point
        self.set_keyframe(frame, quad, final=final)

    def remove_keyframe(self, frame: int) -> bool:
        if frame not in self.keyframes:
            return False
        del self.keyframes[frame]
        if not self.keyframes:
            self.result = self.stored = None
        self._touch(tracking=bool(self.keyframes))
        return True

    def clear_keyframes(self) -> None:
        self.keyframes, self.result, self.stored, self.pending = {}, None, None, []
        self.collecting, self.hidden = False, frozenset()
        self._touch()

    def set_result(self, result: core.QuadTrackResult | None) -> None:
        self.result = result
        if result is not None:
            self.stored = None
        self._smoothed = None
        self.surface_version += 1
        self.changed.emit()

    def set_smoothing(self, strength: int) -> None:
        if strength != self.smoothing:
            self.smoothing = strength
            self._touch()

    def set_tracking_options(self, radius: int, search: int) -> None:
        if (radius, search) != (self.radius, self.search):
            self.radius, self.search = radius, search
            self._touch(tracking=bool(self.keyframes))

    def set_hidden(self, corner: int, hidden: bool) -> None:
        """Ecke (0–3) als verdeckt markieren: wird aus dem sichtbaren Rest der Fläche berechnet."""
        changed = self.hidden | {corner} if hidden else self.hidden - {corner}
        if changed != self.hidden:
            self.hidden = changed
            self._touch(tracking=bool(self.keyframes))

    def set_anchor(self, anchor: tuple[float, float]) -> None:
        self.anchor = (float(anchor[0]), float(anchor[1]))
        self._touch(surface=False)

    def set_section(self, name: str, data: dict[str, Any]) -> None:
        """Projekt-Abschnitt (text, look …) ändern, ohne die Fläche anzufassen."""
        if self.sections.get(name) != data:
            self.sections[name] = data
            self._set_dirty(True)

    # -- Form der Fläche -------------------------------------------------------------

    @property
    def shape(self) -> SurfaceShape:
        try:
            return SurfaceShape.from_dict(self.sections.get("shape"))
        except (TypeError, ValueError):
            return SurfaceShape()

    def set_shape(self, shape: SurfaceShape) -> None:
        """Krümmung/Brennweite ändern – zählt als Änderung der Fläche (Analyse läuft neu)."""
        data = shape.to_dict() if (shape.curved or shape.focal or shape.bow) else None
        if data == self.sections.get("shape"):
            return
        if data is None:
            self.sections.pop("shape", None)
        else:
            self.sections["shape"] = data
        self._touch()

    def geometry(self) -> tuple[float, float] | None:
        """(abgewickeltes Seitenverhältnis, Brennweite) aus allen Frames; None ohne Fläche."""
        quads = self.quads()
        if quads is None:
            return None
        if self._geometry is None or self._geometry[0] != self.surface_version:
            from splash_studio.bake.analysis import surface_aspect

            shape = self.shape
            focal = shape.focal or estimate_focal(quads, self.source_size)
            chord = metric_aspect(quads, focal, self.source_size) if shape.curved else surface_aspect(quads)
            self._geometry = (self.surface_version, shape.unrolled_aspect(chord), focal)
        return self._geometry[1], self._geometry[2]

    def bow_towards(self, frame: int, v: float, point: tuple[float, float]) -> float | None:
        """Bogen, mit dem die Mitte der Linie ``v`` (0 = Oberkante, 1 = Unterkante) auf Höhe von ``point`` liegt."""
        quad, geometry = self.quad(frame), self.geometry()
        if quad is None or geometry is None:
            return None
        shape = self.shape if self.shape.curved else SurfaceShape(75.0)
        size = (geometry[0] * 100, 100.0)

        def middle(bow: float) -> np.ndarray:
            warp = frame_warp(quad, size, shape, focal=geometry[1], frame_size=self.source_size, bow=bow)
            return warp.forward(np.array([size[0] / 2, v * size[1]]))

        bow = 0.0
        for _ in range(3):                # fast linear: Newton mit Differenzen
            here = middle(bow)
            step = (middle(bow + 0.01) - here) / 0.01
            bow = float(np.clip(bow + (np.asarray(point) - here) @ step / max(step @ step, 1e-9),
                                -MAX_DRAG_BOW, MAX_DRAG_BOW))
        return bow

    def set_bow(self, frame: int, bow: float, *, derive: bool) -> None:
        """Bogen in ``frame`` setzen; die übrigen Frames wandern gleich weit mit.

        ``derive``: Krümmung aus dem Bogen ableiten (die Fläche war vorher flach).
        """
        shape = self.shape
        if shape.bow and shape.curved:
            delta = bow - shape.bow_at(frame)
            bows = tuple((f, round(float(np.clip(b + delta, -MAX_DRAG_BOW, MAX_DRAG_BOW)), 4)) for f, b in shape.bow)
        else:
            bows = ((frame, round(bow, 4)),)
        curvature = curvature_for_bow(bow) if derive else shape.curvature
        self.set_shape(SurfaceShape(curvature, shape.focal, bows))

    def _warp(self, frame: int):  # noqa: ANN202 – SurfaceWarp | None
        quad, geometry = self.quad(frame), self.geometry()
        if quad is None or geometry is None:
            return None
        aspect, focal = geometry
        return frame_warp(quad, (aspect * 100.0, 100.0), self.shape, focal=focal,
                          frame_size=self.source_size, bow=self.shape.bow_at(frame))

    def uv_to_image(self, frame: int, uv: np.ndarray) -> np.ndarray | None:
        """Flächen-Koordinaten (…, 2; 0..1, bei gebogener Fläche abgewickelt) → Bildpunkte (px)."""
        uv = np.asarray(uv, dtype=float)
        quad = self.quad(frame)
        if quad is None:
            return None
        if not self.shape.curved:
            corners = [tuple(p) for p in quad]
            return np.array([quad_point(corners, u, v) for u, v in uv.reshape(-1, 2)]).reshape(uv.shape)
        warp = self._warp(frame)
        if warp is None:
            return None
        return warp.forward(uv * warp.size)

    def image_to_uv(self, frame: int, point: tuple[float, float]) -> tuple[float, float] | None:
        """Bildpunkt → Flächen-Koordinaten; None, wenn er nicht auf der (gebogenen) Fläche liegt."""
        quad = self.quad(frame)
        if quad is None:
            return None
        if not self.shape.curved:
            return core.to_surface(quad, point)
        warp = self._warp(frame)
        canvas = warp.inverse(np.array([point], dtype=float))[0]
        if canvas[0] <= OUTSIDE / 2:
            return None
        return float(canvas[0] / warp.size[0]), float(canvas[1] / warp.size[1])

    def set_preview_text(self, sample: dict[str, Any]) -> None:
        if sample != self.preview_text:
            self.preview_text = dict(sample)
            self._set_dirty(True)

    def set_splash_config(self, data: dict[str, Any]) -> None:
        if data != self.splash_config:
            self.splash_config = dict(data)
            self._set_dirty(True)

    def mark_saved(self) -> None:
        self.replaces_foreign = False
        self._set_dirty(False)

    # -- Projekt --------------------------------------------------------------------

    def project_file(self) -> Path | None:
        return project_path(self.media_path) if self.media_path is not None else None

    def to_project(self) -> SplashProject:
        """:raises ValueError: wenn noch nicht für jeden Frame ein Viereck da ist."""
        quads = self.quads()
        if self.media_path is None or quads is None:
            raise ValueError("Erst die vier Ecken setzen und verfolgen lassen")
        invalid = self.invalid_frames()
        if invalid:
            shown = ", ".join(map(str, invalid[:10])) + (" …" if len(invalid) > 10 else "")
            raise InvalidSurface(invalid, f"In Frame {shown} ist die Fläche kein gültiges Viereck "
                                          "(überschlagen) – dort die Ecken nachziehen.")
        sections = {**self.sections, EDITOR_SECTION: {
            "tool": "splash_studio", "radius": self.radius, "search": self.search,
            "hidden_corners": sorted(self.hidden),
            "preview_text": self.preview_text, "splash_config": self.splash_config,
        }}
        return core.build_project(
            self.media_path, self.source_size, quads, self.keyframes,
            smoothing=self.smoothing, anchor=self.anchor or (0.5, 0.5), sections=sections,
        )

    def restore(self, project: SplashProject) -> None:
        """Projekt zum geladenen Medium übernehmen; gleiches Bild in anderer Größe wird umgerechnet.

        :raises ProjectMismatch: andere Frames oder anderes Seitenverhältnis.
        """
        if project.frame_count != self.frame_count:
            raise ProjectMismatch(project, f"Projekt hat {project.frame_count} Frames, das Medium {self.frame_count}")
        w, h = self.source_size
        old_w, old_h = project.source_size
        if abs((w / h) / (old_w / old_h) - 1) > 0.01:
            raise ProjectMismatch(project, f"Projekt ist für {old_w}×{old_h} px, das Medium hat {w}×{h} px")
        resized = (w, h) != (old_w, old_h)
        scale = np.array([w, h], dtype=float)
        self.keyframes = {k: np.array(q, dtype=float) * scale for k, q in project.surface.keyframes.items()}
        self.stored = np.array(project.surface.quads, dtype=float) * scale
        self.result, self._smoothed = None, None
        self.smoothing = project.surface.smoothing
        self.anchor = tuple(project.anchor)
        sections = dict(project.sections)
        editor = sections.pop(EDITOR_SECTION, {}) or {}
        self.radius = int(editor.get("radius", core.CORNER_RADIUS))
        self.search = int(editor.get("search", core.CORNER_SEARCH))
        self.hidden = frozenset(c for c in editor.get("hidden_corners") or () if c in (0, 1, 2, 3))
        self.preview_text = dict(editor.get("preview_text") or {})
        self.splash_config = dict(editor.get("splash_config") or {})
        self.sections = sections
        if resized and self.shape.focal:
            self.sections["shape"] = replace(self.shape, focal=self.shape.focal * w / old_w).to_dict()
        self.surface_version += 1
        self._set_dirty(resized)
        self.changed.emit()

    def adopt_settings(self, project: SplashProject) -> None:
        """Aus einem Projekt, dessen Fläche nicht passt, Text und Look übernehmen."""
        self.sections.update({k: project.sections[k] for k in ("text", "look") if k in project.sections})
        editor = project.sections.get(EDITOR_SECTION) or {}
        self.preview_text = dict(editor.get("preview_text") or {})
        self.splash_config = dict(editor.get("splash_config") or {})
        self._set_dirty(True)
        self.changed.emit()

    def load_project_file(self) -> SplashProject | None:
        """Projekt neben dem Medium, falls vorhanden. :raises ProjectError: beschädigt oder passt nicht."""
        path = self.project_file()
        if path is None or not path.is_file():
            return None
        self.replaces_foreign = True      # bis es wirklich übernommen ist: beim Speichern sichern
        project = load_project(path)
        self.restore(project)
        self.replaces_foreign = False
        return project

    # -- intern ---------------------------------------------------------------------

    def _read_legacy_track(self, media: Path) -> TrackData | None:
        path = sidecar_path(media)
        if not path.is_file():
            return None
        try:
            track = load_track(path)
        except TrackError:
            return None
        return track if track.frame_count == self.frame_count else None

    def _anchor_from_legacy(self, frame: int, quad: np.ndarray) -> tuple[float, float] | None:
        """Textposition der alten .track.json in Flächen-Koordinaten – steht dann wie bisher."""
        if self.legacy_track is None:
            return None
        x, y = self.legacy_track.anchor(frame)
        w, h = self.source_size
        return core.to_surface(quad, (x * w, y * h))

    def _touch(self, *, tracking: bool = False, surface: bool = True) -> None:
        self._smoothed = None
        if surface:
            self.surface_version += 1
        self._set_dirty(True)
        self.changed.emit()
        if tracking:
            self.tracking_needed.emit()

    def _set_dirty(self, dirty: bool) -> None:
        if dirty != self.dirty:
            self.dirty = dirty
            self.dirty_changed.emit(dirty)


def anchor_text(anchor: tuple[float, float] | None) -> str:
    return "Mitte der Fläche" if anchor is None else f"u={anchor[0]:.3f}, v={anchor[1]:.3f}"
