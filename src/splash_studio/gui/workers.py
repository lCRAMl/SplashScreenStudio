"""Hintergrund-Arbeit des Studios: Frames laden, Fläche verfolgen, messen, rechnen."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

from splash_studio import tracking as core


class LoadWorker(QThread):
    progress = pyqtSignal(int, int)
    loaded = pyqtSignal(object, object)  # Pfad, FrameStack
    failed = pyqtSignal(str)

    def __init__(self, path: Path) -> None:
        super().__init__()
        self.path = path

    def run(self) -> None:
        try:
            stack = core.load_frames(self.path, progress=self.progress.emit, cancelled=self.isInterruptionRequested)
        except core.Cancelled:
            return
        except Exception as exc:  # noqa: BLE001 – Meldung an die Oberfläche
            self.failed.emit(str(exc))
            return
        self.loaded.emit(self.path, stack)


class TrackWorker(QThread):
    """Verfolgt die vier Ecken; ``generation`` verwirft Ergebnisse überholter Läufe."""

    progress = pyqtSignal(int, int)
    done = pyqtSignal(int, object)  # Generation, QuadTrackResult
    failed = pyqtSignal(str)

    def __init__(
        self, generation: int, gray: list[np.ndarray], keyframes: dict[int, np.ndarray], radius: int, search: int,
        hidden: frozenset[int] = frozenset(),
    ) -> None:
        super().__init__()
        self.generation = generation
        self._gray, self._keyframes = gray, {k: v.copy() for k, v in keyframes.items()}
        self._radius, self._search, self._hidden = radius, search, hidden

    def run(self) -> None:
        try:
            result = core.track_corners(
                self._gray, self._keyframes, radius=self._radius, search=self._search, hidden=self._hidden,
                progress=self.progress.emit, cancelled=self.isInterruptionRequested,
            )
        except core.Cancelled:
            return
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))
            return
        self.done.emit(self.generation, result)


class CurvatureWorker(QThread):
    """Schätzt Bogen und Krümmung der verfolgten Fläche aus einigen sicheren Frames."""

    done = pyqtSignal(int, object)       # Stand der Fläche, SurfaceShape oder None
    FRAMES = 13

    def __init__(self, version: int, gray: list[np.ndarray], quads: np.ndarray, usable: list[int],
                 frame_size: tuple[int, int], focal: float) -> None:
        super().__init__()
        self.version = version
        picked = np.unique(np.linspace(0, len(usable) - 1, self.FRAMES).round().astype(int)) if usable else []
        self._frames = [usable[i] for i in picked]
        self._gray = [gray[i] for i in self._frames]
        self._quads, self._frame_size, self._focal = quads.copy(), frame_size, focal

    def run(self) -> None:
        from splash_studio.bake.surface import estimate_shape, metric_aspect

        try:
            aspect = metric_aspect(self._quads, self._focal, self._frame_size)
            value = estimate_shape(self._gray, self._quads[self._frames], self._frames, self._frame_size,
                                   focal=self._focal, aspect=aspect)
        except Exception:  # noqa: BLE001 – entartete Vierecke: dann eben kein Vorschlag
            value = None
        self.done.emit(self.version, value)


class AnalysisWorker(QThread):
    """Liest die Ausschnitte um die Fläche und misst sie (Licht, Schärfe, Rauschen, Vorschläge)."""

    progress = pyqtSignal(int, int)
    done = pyqtSignal(int, object, object, object)  # Generation, Ausschnitte, Analyse, Vorschläge
    failed = pyqtSignal(int, str)

    def __init__(self, generation: int, media: Path, project) -> None:  # noqa: ANN001 – SplashProject
        super().__init__()
        self.generation, self._media, self._project = generation, media, project

    def run(self) -> None:
        from splash_studio.bake import analyse, suggest, surface_crops
        from splash_studio.bake.settings import shape

        try:
            crops = surface_crops(self._media, self._project)
            if self.isInterruptionRequested():
                return
            analysis = analyse(crops, shape=shape(self._project),
                               progress=lambda _stage, done, total: self.progress.emit(done, total))
            suggestions = suggest(analysis)
        except Exception as exc:  # noqa: BLE001 – Meldung an die Oberfläche
            self.failed.emit(self.generation, str(exc))
            return
        if not self.isInterruptionRequested():
            self.done.emit(self.generation, crops, analysis, suggestions)


class _Stopped(Exception):
    pass


class BakeWorker(QThread):
    """Rechnet das Overlay wie der Build: ``bake_overlay`` mit Projektdatei, Text und Zielordner."""

    progress = pyqtSignal(str, int, int)   # Schritt, erledigt, gesamt
    done = pyqtSignal(object)              # OverlayResult
    failed = pyqtSignal(str)

    def __init__(self, project_file: Path, media: Path, content, out_dir: Path) -> None:  # noqa: ANN001
        super().__init__()
        self._project_file, self._media, self._content, self._out_dir = project_file, media, content, out_dir

    def run(self) -> None:
        from splash_studio.bake.overlay import bake_overlay

        def progress(stage: str, done: int, total: int) -> None:
            if self.isInterruptionRequested():
                raise _Stopped
            self.progress.emit(stage, done, total)

        try:
            result = bake_overlay(self._project_file, self._content, self._out_dir, media=self._media,
                                  progress=progress)
        except _Stopped:
            return
        except Exception as exc:  # noqa: BLE001 – Meldung an die Oberfläche (BakeError & Co.)
            self.failed.emit(str(exc))
            return
        self.done.emit(result)


class PlayableWorker(QThread):
    """Bereitet ein MP4 für die Splash-Vorschau auf, siehe ``splash_studio.video.write_playable``."""

    progress = pyqtSignal(int, int)
    done = pyqtSignal()
    failed = pyqtSignal(str)

    def __init__(self, media: Path, folder: Path) -> None:
        super().__init__()
        self.media, self.folder = media, folder

    def run(self) -> None:
        from splash_studio.video import write_playable

        try:
            finished = write_playable(self.media, self.folder, progress=self.progress.emit,
                                      cancelled=self.isInterruptionRequested)
        except Exception as exc:  # noqa: BLE001 – Meldung an die Oberfläche
            self.failed.emit(str(exc))
            return
        if finished:
            self.done.emit()


class PreviewWorker(QThread):
    """Rechnet den Text in einen Frame. Der Renderer wird wiederverwendet, solange Text und Look gleich sind."""

    done = pyqtSignal(int, object, object)  # Generation, RenderedFrame, Renderer
    failed = pyqtSignal(int, str)

    def __init__(self, generation: int, crop, analysis, content, spec, look, renderer=None) -> None:  # noqa: ANN001
        super().__init__()
        self.generation = generation
        self._crop, self._analysis, self._content, self._spec, self._look = crop, analysis, content, spec, look
        self._renderer = renderer

    def run(self) -> None:
        from splash_studio.bake import SurfaceRenderer

        try:
            renderer = self._renderer
            same = renderer is not None and renderer.analysis is self._analysis and (
                (renderer.content, renderer.spec, renderer.look) == (self._content, self._spec, self._look))
            if not same:
                renderer = SurfaceRenderer(self._analysis, self._content, self._spec, self._look)
            rendered = renderer.render(self._crop)
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(self.generation, str(exc))
            return
        self.done.emit(self.generation, rendered, renderer)


THUMB_SURFACE_PX = 150      # Höhe der Fläche, mit der die Galerie-Bilder gerechnet werden


class ThumbWorker(QThread):
    """Galerie: jede Technik mit „Abc“ auf der eigenen Fläche, klein und deshalb schnell."""

    done = pyqtSignal(int, str, object)     # Generation, Technik, RGB-Bild

    def __init__(self, generation: int, crop, analysis, order: list[str]) -> None:  # noqa: ANN001
        super().__init__()
        self.generation = generation
        self._crop, self._analysis, self._order = crop, analysis, order

    def _small(self):  # noqa: ANN202 – (FrameCrop, SurfaceAnalysis)
        """Ausschnitt und Messwerte verkleinert, ohne Bewegung."""
        import cv2

        crop, analysis = self._crop, self._analysis
        factor = min(1.0, THUMB_SURFACE_PX / max(float(analysis.surface_px[crop.index]), 1.0))
        h, w = crop.rgba.shape[:2]
        size = max(8, round(w * factor)), max(8, round(h * factor))
        frame_size = analysis.frame_size if any(analysis.frame_size) else crop.frame_size
        scaled_frame = tuple(max(1, round(v * factor)) for v in frame_size)
        small = replace(crop, rgba=cv2.resize(crop.rgba, size, interpolation=cv2.INTER_AREA), quad=crop.quad * factor,
                        origin=tuple(v * factor for v in crop.origin), frame_size=scaled_frame)
        return small, replace(analysis, surface_px=analysis.surface_px * factor, blur_sigma=analysis.blur_sigma * 0,
                              motion=analysis.motion * 0, focal=analysis.focal * factor, frame_size=scaled_frame)

    def run(self) -> None:
        from splash_studio.bake import Look, SurfaceRenderer, TextContent, TextSpec
        from splash_studio.bake.techniques import CATALOG, adapted

        crop, analysis = self._small()
        low = np.floor(np.clip(crop.local_quad.min(axis=0), 0, None)).astype(int)
        high = np.ceil(crop.local_quad.max(axis=0)).astype(int)
        for technique in self._order:
            if self.isInterruptionRequested():
                return
            try:
                spec = TextSpec(font=CATALOG[technique].fonts[0], area=(0.08, 0.08, 0.92, 0.92), max_size=0.62)
                look = Look(technique=technique, **{**adapted(technique, analysis), "grain": 0.0, "occlusion": False})
                image = SurfaceRenderer(analysis, TextContent("Abc"), spec, look, oversample=1.5).render(crop).rgba
            except Exception:  # noqa: BLE001 – dann bleibt dieses eine Bild leer
                continue
            self.done.emit(self.generation, technique, image[low[1]:high[1], low[0]:high[0], :3].copy())


class ExportWorker(QThread):
    """Schreibt Video, Projekt und auf Wunsch das Overlay, siehe ``splash_studio.export``."""

    progress = pyqtSignal(str, int, int)
    log = pyqtSignal(str)
    done = pyqtSignal(object)               # ExportResult
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()

    def __init__(self, media: Path, project, folder: Path, name: str, options: dict, overlay_content) -> None:  # noqa: ANN001
        super().__init__()
        self._args = (media, project, folder, name, options)
        self._overlay_content = overlay_content

    def run(self) -> None:
        from splash_studio.convert import ConversionCancelled
        from splash_studio.export import export

        try:
            result = export(*self._args, overlay_content=self._overlay_content, log=self.log.emit,
                            progress=self.progress.emit, cancelled=self.isInterruptionRequested)
        except ConversionCancelled:
            self.cancelled.emit()
        except Exception as exc:  # noqa: BLE001 – Meldung an die Oberfläche
            self.failed.emit(str(exc))
        else:
            self.done.emit(result)
