"""Tracking-Kern: Frames laden, Fläche verfolgen, glätten, Projekt bauen.

Ohne GUI-Widgets, damit er testbar bleibt. Benötigt ``pip install -e ".[tools]"``
(opencv-python, numpy, scipy). Benutzt vom Splash Studio und von
``make_splash_project.py``.

``track_corners()`` verfolgt die vier Ecken einer Fläche (z. B. die Schrauben
eines Schilds): Frame für Frame gesucht, gegen den Keyframe nachkorrigiert,
verdeckte Ecken aus den drei sichtbaren geschätzt. Zwischen zwei Keyframes wird
von beiden Seiten verfolgt und nach Abstand und Konfidenz überblendet. Details
am Abschnitt „Fläche“ weiter unten.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np
from PyQt6.QtCore import Qt
from PyQt6.QtGui import QColor, QImage, QImageReader, QPainter
from scipy.signal import savgol_filter

from qt_splash.project import Quad, SplashProject, SurfaceTrack
from qt_splash.sources import png_sequence_files
from splash_studio.video import check_length, is_video, read_video, video_info

Point = tuple[float, float]
Progress = Callable[[int, int], None]
IsCancelled = Callable[[], bool]

NEUTRAL_GRAY = 128             # Hintergrund für transparente Pixel beim Tracking
LOW_CONFIDENCE = 0.75          # darunter gilt ein Frame im Studio als unsicher


class Cancelled(Exception):
    """Der Vorgang wurde abgebrochen."""


@dataclass
class FrameStack:
    source_size: tuple[int, int]   # (Breite, Höhe) des Mediums
    display: list[QImage]          # Anzeige-Frames, ggf. verkleinert
    gray: list[np.ndarray]         # Graustufen in Originalgröße, Alpha auf Grau gelegt
    delays_ms: list[int]           # Anzeigedauer je Frame (0 = unbekannt)

    def __len__(self) -> int:
        return len(self.gray)


# ---------------------------------------------------------------------------
# Frames laden
# ---------------------------------------------------------------------------

def gray_array(image: QImage) -> np.ndarray:
    """QImage (beliebiges Format, mit Alpha) → Graustufen-Array, Transparenz auf neutralem Grau."""
    canvas = QImage(image.size(), QImage.Format.Format_RGB32)
    canvas.fill(QColor(NEUTRAL_GRAY, NEUTRAL_GRAY, NEUTRAL_GRAY))
    painter = QPainter(canvas)
    painter.drawImage(0, 0, image)
    painter.end()
    gray = canvas.convertToFormat(QImage.Format.Format_Grayscale8)
    bits = gray.constBits()
    bits.setsize(gray.sizeInBytes())
    rows = np.frombuffer(bits, np.uint8).reshape(gray.height(), gray.bytesPerLine())
    return rows[:, : gray.width()].copy()


def _read_images(path: Path) -> Iterator[tuple[QImage, int, int]]:
    """Liefert (Bild, Verzögerung in ms, Gesamtzahl) für Datei, MP4 oder PNG-Ordner."""
    if path.is_dir():
        files = png_sequence_files(path)
        if not files:
            raise ValueError(f"Keine PNG-Dateien im Ordner: {path}")
        for file in files:
            image = QImage(str(file))
            if image.isNull():
                raise ValueError(f"PNG nicht lesbar: {file}")
            yield image, 0, len(files)
        return
    if is_video(path):
        info = video_info(path)
        check_length(info)
        for index, (rgb, _time) in enumerate(read_video(path)):
            h, w = rgb.shape[:2]
            image = QImage(rgb.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()
            yield image, round(1000 / info.fps), max(info.frames, index + 1)
        return

    reader = QImageReader(str(path))
    animated = reader.supportsAnimation()
    total = max(reader.imageCount(), 1) if animated else 1
    index = 0
    while index < total or (animated and reader.imageCount() == 0):
        image = reader.read()
        if image.isNull():
            if index == 0:
                raise ValueError(f"Nicht lesbar ({reader.errorString()}): {path}")
            break
        yield image, reader.nextImageDelay(), max(total, index + 1)
        index += 1


def load_frames(
    path: Path,
    *,
    display_max: int = 960,
    with_display: bool = True,
    progress: Progress | None = None,
    cancelled: IsCancelled | None = None,
) -> FrameStack:
    """Alle Frames als Graustufen; ``with_display=False`` spart die Anzeige-Bilder (ohne GUI)."""
    display: list[QImage] = []
    gray: list[np.ndarray] = []
    delays: list[int] = []
    size: tuple[int, int] | None = None

    for image, delay, total in _read_images(path):
        if cancelled is not None and cancelled():
            raise Cancelled
        if size is None:
            size = (image.width(), image.height())
        elif (image.width(), image.height()) != size:
            image = image.scaled(*size, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.SmoothTransformation)

        gray.append(gray_array(image))
        if with_display:
            shown = image
            if max(size) > display_max:
                shown = image.scaled(
                    display_max, display_max,
                    Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation,
                )
            display.append(shown.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied))
        delays.append(delay)
        if progress is not None:
            progress(len(gray), total)

    assert size is not None
    return FrameStack(size, display, gray, delays)


# ---------------------------------------------------------------------------
# Keyframes: gemeinsamer Ablauf, Fortschritt, Glätten
# ---------------------------------------------------------------------------

Runner = Callable[[int, np.ndarray, Sequence[int]], tuple[np.ndarray, np.ndarray]]


def _valid_keys(keyframes: Mapping[int, object], n: int) -> list[int]:
    keys = sorted(k for k in keyframes if 0 <= k < n)
    if not keys:
        raise ValueError("Mindestens ein Keyframe nötig")
    return keys


def _step_count(n: int, keys: Sequence[int]) -> int:
    """Frames, die ein Durchlauf verfolgt (zwischen zwei Keyframes doppelt)."""
    return keys[0] + (n - 1 - keys[-1]) + 2 * sum(b - a - 1 for a, b in zip(keys, keys[1:]))


def _ticker(total: int, progress: Progress | None, cancelled: IsCancelled | None) -> Callable[[], None]:
    done = 0

    def tick() -> None:
        nonlocal done
        if cancelled is not None and cancelled():
            raise Cancelled
        done += 1
        if progress is not None:
            progress(done, total)

    return tick


def _track_between_keyframes(n: int, keyframes: Mapping[int, object], run: Runner) -> tuple[np.ndarray, np.ndarray]:
    """Ablauf über alle Keyframes.

    Vor dem ersten und nach dem letzten Keyframe wird in eine Richtung verfolgt,
    zwischen zwei Keyframes von beiden Seiten und nach Nähe × Konfidenz überblendet.
    ``run(key, value, frames)`` verfolgt ``value`` aus Frame ``key`` durch ``frames``.
    ``value`` hat beliebige Form, z. B. ein Viereck (4, 2); die Konfidenz hat die Form
    ohne die letzte Achse, also (4,).
    """
    keys = sorted(keyframes)
    shape = np.shape(keyframes[keys[0]])
    points = np.zeros((n, *shape))
    confidence = np.zeros((n, *shape[:-1]))
    for k in keys:
        points[k] = keyframes[k]
        confidence[k] = 1.0

    first, last = keys[0], keys[-1]
    if first > 0:
        frames = list(range(first - 1, -1, -1))
        points[frames], confidence[frames] = run(first, keyframes[first], frames)
    if last < n - 1:
        frames = list(range(last + 1, n))
        points[frames], confidence[frames] = run(last, keyframes[last], frames)

    for a, b in zip(keys, keys[1:]):
        if b - a < 2:
            continue
        frames = list(range(a + 1, b))
        fwd_p, fwd_c = run(a, keyframes[a], frames)
        bwd_p, bwd_c = run(b, keyframes[b], frames[::-1])
        bwd_p, bwd_c = bwd_p[::-1], bwd_c[::-1]
        # Nähe zum Keyframe × Konfidenz; ohne Konfidenz bleibt die lineare Überblendung
        t = ((np.array(frames) - a) / (b - a)).reshape((-1,) + (1,) * (fwd_c.ndim - 1))
        wa = (1 - t) * np.maximum(fwd_c, 1e-3)
        wb = t * np.maximum(bwd_c, 1e-3)
        norm = wa + wb
        points[frames] = (wa[..., None] * fwd_p + wb[..., None] * bwd_p) / norm[..., None]
        confidence[frames] = (wa * fwd_c + wb * bwd_c) / norm
    return points, confidence


def smooth(points: np.ndarray, strength: int, keyframes: Mapping[int, Point] | None = None) -> np.ndarray:
    """Glättet einen Pfad (n, 2) (Savitzky-Golay über ±``strength`` Frames).

    Keyframes bleiben exakt: Die Abweichung, die das Glätten an ihnen erzeugt,
    wird zwischen den Keyframes linear ausgeglichen.
    """
    n = len(points)
    result = np.asarray(points, dtype=float).copy()
    window = min(2 * strength + 1, n if n % 2 else n - 1)
    if strength > 0 and window >= 3:
        result = savgol_filter(result, window, polyorder=min(2, window - 1), axis=0, mode="interp")
    keys = sorted(k for k in (keyframes or {}) if 0 <= k < n)
    if keys:
        frames = np.arange(n)
        for axis in (0, 1):
            residual = [keyframes[k][axis] - result[k, axis] for k in keys]
            result[:, axis] += np.interp(frames, keys, residual)
    return result


# ---------------------------------------------------------------------------
# Fläche: vier Ecken, Frame für Frame
# ---------------------------------------------------------------------------
#
# Jeder Frame wird mit seinem Vorgänger verglichen, nicht nur mit der Vorlage des
# Keyframes. So bleibt eine Ecke auch dann gefunden, wenn die Fläche im Lauf des
# Videos deutlich größer wird, kippt oder sich dreht (beim Pokal-Video verlor der
# frühere Punkt-Tracker mit fester Keyframe-Vorlage die Schrauben nach ~5 Frames,
# dieser Weg hielt alle 145). Die Vorlage stammt immer aus dem letzten Frame, in dem
# die Ecke sicher gefunden wurde; ist sie kurz verdeckt, läuft die Vorhersage mit
# der Bewegung weiter. Die Feinsuche gegen den Keyframe verhindert Drift.

CORNER_RADIUS = 11   # Vorlage: (2·r+1)² Pixel um die Ecke
CORNER_SEARCH = 28   # Suchbereich um die vorhergesagte Position, in px
LOST_SCORE = 0.5     # darunter gilt die Ecke im Frame als nicht gefunden
REFINE_SEARCH = 3    # Feinsuche gegen den Keyframe: ±px um die grobe Position
REFINE_SCORE = 0.6   # darunter bleibt die grobe Position (z. B. Ecke stark verändert)

QuadPoints = Sequence[Point]   # vier Ecken: oben links, oben rechts, unten rechts, unten links


@dataclass
class QuadTrackResult:
    quads: np.ndarray        # (n, 4, 2) Pixel in Originalgröße
    confidence: np.ndarray   # (n, 4) 0..1 je Ecke, Keyframes = 1


def _subpixel_peak(res: np.ndarray, x: int, y: int) -> tuple[float, float]:
    """Maximum der Korrelation auf Bruchteile eines Pixels (Parabel durch die Nachbarn)."""
    def offset(a: float, b: float, c: float) -> float:
        d = a - 2 * b + c
        return 0.0 if abs(d) < 1e-9 else float(np.clip(0.5 * (a - c) / d, -0.5, 0.5))

    h, w = res.shape
    dx = offset(res[y, x - 1], res[y, x], res[y, x + 1]) if 0 < x < w - 1 else 0.0
    dy = offset(res[y - 1, x], res[y, x], res[y + 1, x]) if 0 < y < h - 1 else 0.0
    return x + dx, y + dy


def _match_corner(
    prev: np.ndarray, cur: np.ndarray, point: np.ndarray, predicted: np.ndarray, radius: int, search: int
) -> tuple[np.ndarray | None, float]:
    """Sucht den Ausschnitt um ``point`` aus ``prev`` in ``cur`` in der Nähe von ``predicted``."""
    h, w = prev.shape
    tx, ty = int(round(point[0])), int(round(point[1]))
    if not (radius <= tx < w - radius and radius <= ty < h - radius):
        return None, 0.0
    template = prev[ty - radius:ty + radius + 1, tx - radius:tx + radius + 1]
    if template.std() < 1.0:
        return None, 0.0  # einfarbig – nichts, woran man die Ecke erkennt
    px, py = int(round(predicted[0])), int(round(predicted[1]))
    x0, y0 = max(0, px - radius - search), max(0, py - radius - search)
    x1, y1 = min(w, px + radius + search + 1), min(h, py + radius + search + 1)
    window = cur[y0:y1, x0:x1]
    if window.shape[0] <= template.shape[0] or window.shape[1] <= template.shape[1]:
        return None, 0.0
    res = cv2.matchTemplate(window, template, cv2.TM_CCOEFF_NORMED)
    _, score, _, (mx, my) = cv2.minMaxLoc(res)
    sx, sy = _subpixel_peak(res, mx, my)
    found = np.array([x0 + sx + radius, y0 + sy + radius]) + (point - (tx, ty))
    return found, float(score)


def _find_from_key(
    key_image: np.ndarray, image: np.ndarray, warp: np.ndarray, target: np.ndarray, radius: int, search: int
) -> tuple[np.ndarray, float] | None:
    """Sucht die Stelle aus dem Keyframe um ``target`` (±``search`` px): (Versatz, Treffer) oder None.

    ``warp`` bildet den Keyframe auf ``image`` ab; der Ausschnitt wird damit so verformt, wie er
    hier aussehen sollte.
    """
    h, w = image.shape
    size = 2 * radius + 1
    tx, ty = int(round(target[0])), int(round(target[1]))
    x0, y0 = tx - radius - search, ty - radius - search
    if x0 < 0 or y0 < 0 or tx + radius + search + 1 > w or ty + radius + search + 1 > h:
        return None
    # Keyframe → Ausschnitt-Koordinaten: Pixel (radius, radius) liegt auf (tx, ty)
    shift = np.array([[1, 0, radius - tx], [0, 1, radius - ty], [0, 0, 1]], dtype=np.float64)
    template = cv2.warpPerspective(key_image, shift @ warp, (size, size), flags=cv2.INTER_LINEAR)
    if template.std() < 1.0:
        return None
    res = cv2.matchTemplate(image[y0:ty + radius + search + 1, x0:tx + radius + search + 1], template,
                            cv2.TM_CCOEFF_NORMED)
    _, score, _, (mx, my) = cv2.minMaxLoc(res)
    sx, sy = _subpixel_peak(res, mx, my)
    return np.array([sx - search, sy - search]), float(score)


def _refine_against_key(
    key_image: np.ndarray,
    key_quad: np.ndarray,
    image: np.ndarray,
    quad: np.ndarray,
    visible: np.ndarray,
    radius: int,
    *,
    search: int = REFINE_SEARCH,
    iterations: int = 2,
) -> np.ndarray:
    """Feinsuche jeder sichtbaren Ecke mit dem Ausschnitt aus dem Keyframe.

    Aus den vier (groben) Ecken ergibt sich die Verzerrung Keyframe → Frame. Mit
    ihr wird der Ausschnitt um jede Ecke aus dem Keyframe so verformt, wie er im
    Frame aussehen sollte, und dort fein gesucht. Die Referenz ist damit immer der
    Keyframe – Fehler addieren sich nicht von Frame zu Frame.
    """
    quad = quad.copy()
    for _ in range(iterations):
        warp = cv2.getPerspectiveTransform(np.float32(key_quad), np.float32(quad))
        for c in np.nonzero(visible)[0]:
            match = _find_from_key(key_image, image, warp, quad[c], radius, search)
            if match is not None and match[1] >= REFINE_SCORE:
                quad[c] += match[0]
    return quad


def _follow_quad(
    gray: Sequence[np.ndarray],
    key: int,
    key_quad: QuadPoints,
    frames: Sequence[int],
    radius: int,
    search: int,
    tick: Callable[[], None],
) -> tuple[np.ndarray, np.ndarray]:
    """Verfolgt ein Viereck aus Frame ``key`` Frame für Frame durch ``frames`` (eine Richtung)."""
    quads = np.empty((len(frames), 4, 2))
    confidence = np.zeros((len(frames), 4))
    key_quad = np.asarray(key_quad, dtype=float)
    ref_frame = [key] * 4                 # je Ecke: letzter Frame, in dem sie sicher gefunden wurde
    ref_point = key_quad.copy()
    last = key_quad.copy()
    velocity = np.zeros((4, 2))
    for i, frame in enumerate(frames):
        tick()
        predicted = last + velocity
        current = predicted.copy()
        score = np.zeros(4)
        for c in range(4):
            found, score[c] = _match_corner(
                gray[ref_frame[c]], gray[frame], ref_point[c], predicted[c], radius, search
            )
            if found is not None and score[c] >= LOST_SCORE:
                current[c] = found
        visible = score >= LOST_SCORE
        if visible.sum() == 3:
            # Die Fläche ist starr: verdeckte Ecke aus der Bewegung der drei sichtbaren
            moved = cv2.getAffineTransform(np.float32(last[visible]), np.float32(current[visible]))
            hidden = int(np.nonzero(~visible)[0][0])
            current[hidden] = moved @ (*last[hidden], 1.0)
        if visible.sum() >= 3:
            current = _refine_against_key(gray[key], key_quad, gray[frame], current, visible, radius)
        for c in np.nonzero(visible)[0]:
            ref_frame[c], ref_point[c] = frame, current[c]
        velocity = np.where(visible[:, None], 0.6 * velocity + 0.4 * (current - last), 0.8 * velocity)
        last = current
        quads[i] = current
        confidence[i] = np.maximum(score, 0.0)
    return quads, confidence


# ---------------------------------------------------------------------------
# Fläche mit verdeckten Ecken: alles verfolgen, was von ihr zu sehen ist
# ---------------------------------------------------------------------------
#
# Steht etwas vor einer Ecke (z. B. die Schulter einer Person vor einem Bilderrahmen),
# zeigt ihr Ausschnitt nicht die Fläche. Solche Ecken werden nicht gesucht. Die Lage
# kommt aus markanten Punkten der ganzen Fläche: In jedem Frame werden sie mit dem
# Ausschnitt aus dem Keyframe gesucht; was davor steht, passt nicht dazu und fällt weg.

PLANE_POINTS = 60            # markante Punkte auf der Fläche
PLANE_TOLERANCE = 1.5        # px (bei CORNER_RADIUS), die ein Punkt von der gemeinsamen Bewegung abweichen darf
PLANE_MIN_FULL = 12          # so viele Punkte braucht die volle Perspektive, sonst nur affin
PLANE_MIN = 6                # darunter zählen nur die sichtbaren Ecken
PLANE_MIN_AREA = 0.15        # so viel der Fläche müssen die Punkte für die volle Perspektive umspannen
PLANE_RADIUS = 0.03          # Ausschnitt je Punkt: Anteil der Flächengröße, mindestens wie bei den Ecken
THREE_POINT_LIMIT = 0.02     # so viel Verzerrung (Anteil der Größe) macht die vierte Ecke wertlos
HIDDEN_REACH = 0.3           # um eine verdeckte Ecke keine Punkte: Anteil der kürzeren Seite


def _project(warp: np.ndarray, points: np.ndarray) -> np.ndarray:
    return cv2.perspectiveTransform(np.asarray(points, dtype=np.float64).reshape(-1, 1, 2), warp).reshape(-1, 2)


def _plane_points(image: np.ndarray, quad: np.ndarray, hidden: np.ndarray, radius: int, zoom: float = 1.0) -> np.ndarray:
    """Markante Punkte der Fläche im Keyframe; die sichtbaren Ecken gehören dazu.

    ``zoom`` > 1: so viel kleiner wird gesucht, damit auch weiche, große Details zählen.
    """
    visible = quad[~hidden]
    if zoom > 1:
        image = cv2.resize(image, None, fx=1 / zoom, fy=1 / zoom, interpolation=cv2.INTER_AREA)
        quad, radius = (quad + 0.5) / zoom - 0.5, int(np.ceil(radius / zoom))
    h, w = image.shape
    mask = np.zeros(image.shape, np.uint8)
    cv2.fillConvexPoly(mask, np.round(quad).astype(np.int32), 255)
    for c in np.nonzero(hidden)[0]:
        side = min(np.linalg.norm(quad[c] - quad[(c + step) % 4]) for step in (1, -1))
        cv2.circle(mask, tuple(int(round(v)) for v in quad[c]), int(HIDDEN_REACH * side), 0, -1)
    mask[:radius], mask[h - radius:], mask[:, :radius], mask[:, w - radius:] = 0, 0, 0, 0
    distance = max(6.0, float(np.sqrt(np.count_nonzero(mask) / (2 * PLANE_POINTS))))
    found = cv2.goodFeaturesToTrack(image, PLANE_POINTS, 0.02, distance, mask=mask, blockSize=7)
    found = np.empty((0, 2)) if found is None else found.reshape(-1, 2).astype(float)
    textured = [p for p in found
                if image[int(p[1]) - radius:int(p[1]) + radius + 1, int(p[0]) - radius:int(p[0]) + radius + 1].std() > 4]
    textured = (np.array(textured, dtype=float).reshape(-1, 2) + 0.5) * zoom - 0.5
    return np.vstack([visible, textured])


def _fit_plane(
    key_image: np.ndarray, image: np.ndarray, points: np.ndarray, area: float, guess: np.ndarray, radius: int
) -> tuple[np.ndarray, np.ndarray, float] | None:
    """Abbildung Keyframe → Frame ab der Schätzung ``guess``: (Abbildung, passende Punkte, Güte 0..1)."""
    tolerance = PLANE_TOLERANCE * max(1.0, radius / CORNER_RADIUS)
    warp, fits, scores = guess, np.zeros(len(points), bool), np.zeros(len(points))
    for search in (2 * REFINE_SEARCH, REFINE_SEARCH):
        expected = _project(warp, points)
        found, scores = expected.copy(), np.zeros(len(points))
        for i, target in enumerate(expected):
            match = _find_from_key(key_image, image, warp, target, radius, search) if np.isfinite(target).all() else None
            if match is not None:
                found[i], scores[i] = target + match[0], match[1]
        good = np.nonzero(scores >= REFINE_SCORE)[0]
        if len(good) < PLANE_MIN:
            return None
        spread = cv2.contourArea(cv2.convexHull(points[good].astype(np.float32))) / max(area, 1.0)
        if len(good) >= PLANE_MIN_FULL and spread >= PLANE_MIN_AREA:
            fitted, inliers = cv2.findHomography(points[good], found[good], cv2.RANSAC, tolerance)
        else:
            moved, inliers = cv2.estimateAffine2D(expected[good], found[good], ransacReprojThreshold=tolerance)
            fitted = None if moved is None else np.vstack([moved, (0, 0, 1)]) @ warp
        if fitted is None or not np.isfinite(fitted).all():
            return None
        fits = np.zeros(len(points), bool)
        fits[good[inliers.ravel() > 0]] = True
        if fits.sum() < max(PLANE_MIN, len(good) / 2):
            return None
        warp = fitted
    return warp, fits, float(np.median(scores[fits])) * min(1.0, fits.sum() / PLANE_MIN_FULL + 0.25)


def _flow_guess(prev: np.ndarray, image: np.ndarray, points: np.ndarray, warp: np.ndarray, radius: int) -> np.ndarray | None:
    """Schätzung aus der Bewegung der Punkte seit dem letzten Frame (optischer Fluss, hin und zurück)."""
    start = _project(warp, points).astype(np.float32).reshape(-1, 1, 2)
    if len(start) < 3:
        return None
    window = {"winSize": (2 * radius + 1, 2 * radius + 1), "maxLevel": 3}
    there, ok, _ = cv2.calcOpticalFlowPyrLK(prev, image, start, None, **window)
    back, ok_back, _ = cv2.calcOpticalFlowPyrLK(image, prev, there, None, **window)
    good = (ok.ravel() > 0) & (ok_back.ravel() > 0) & (np.linalg.norm((back - start).reshape(-1, 2), axis=1) < 1)
    if good.sum() < 3:
        return None
    moved, _ = cv2.estimateAffine2D(start[good], there[good], ransacReprojThreshold=3.0)
    return None if moved is None else np.vstack([moved, (0, 0, 1)]) @ warp


def _three_point_trust(key_quad: np.ndarray, quad: np.ndarray, visible: np.ndarray) -> float:
    """1 = nur verschoben, gedreht, vergrößert; weniger, je mehr sich die drei Ecken verzerrt haben."""
    source, target = key_quad[visible], quad[visible]
    a, b = source - source.mean(axis=0), target - target.mean(axis=0)
    a, b = a[:, 0] + 1j * a[:, 1], b[:, 0] + 1j * b[:, 1]
    similar = a * (np.vdot(a, b) / np.vdot(a, a))
    return float(np.clip(1 - np.abs(b - similar).max() / np.abs(b).max() / THREE_POINT_LIMIT, 0, 1))


def _follow_plane(
    gray: Sequence[np.ndarray],
    key: int,
    key_quad: QuadPoints,
    frames: Sequence[int],
    radius: int,
    search: int,
    tick: Callable[[], None],
    hidden: frozenset[int],
) -> tuple[np.ndarray, np.ndarray]:
    """Wie ``_follow_quad``, wenn die Ecken ``hidden`` nicht zu sehen sind."""
    quads, confidence = np.empty((len(frames), 4, 2)), np.zeros((len(frames), 4))
    key_image, key_quad = gray[key], np.asarray(key_quad, dtype=float)
    covered = np.isin(np.arange(4), list(hidden))
    area = float(cv2.contourArea(key_quad.astype(np.float32)))
    reach = max(radius, int(round(PLANE_RADIUS * np.sqrt(area))))     # in großen Videos sind Details größer
    points = _plane_points(key_image, key_quad, covered, reach, reach / radius)
    seen = np.ones(len(points), bool)     # Punkte, die zuletzt zur Fläche passten
    warp, last, before = np.eye(3), key_quad.copy(), key
    ref_frame, ref_point = [key] * 4, key_quad.copy()
    velocity = np.zeros((4, 2))
    for i, frame in enumerate(frames):
        tick()
        image, predicted = gray[frame], last + velocity
        corners, score = predicted.copy(), np.zeros(4)
        for c in np.nonzero(~covered)[0]:
            found, score[c] = _match_corner(gray[ref_frame[c]], image, ref_point[c], predicted[c], radius, search)
            if found is not None and score[c] >= LOST_SCORE:
                corners[c] = found
        visible = score >= LOST_SCORE
        if visible.sum() == 3:
            moved = cv2.getAffineTransform(np.float32(last[visible]), np.float32(corners[visible]))
            lost = int(np.nonzero(~visible)[0][0])
            corners[lost] = moved @ (*last[lost], 1.0)

        # Zwei Schätzungen: aus den sichtbaren Ecken und aus der Bewegung der ganzen Fläche
        best = None
        guesses = [lambda: _flow_guess(gray[before], image, points[seen], warp, reach)]
        if visible.sum() == 3:
            guesses.insert(0, lambda: cv2.getPerspectiveTransform(np.float32(key_quad), np.float32(corners)))
        for guess in guesses:
            start = guess()
            plane = None if start is None else _fit_plane(key_image, image, points, area, start, reach)
            if plane is not None and (best is None or plane[1].sum() > best[1].sum()):
                best = plane
            if best is not None and best[1].sum() >= 0.8 * seen.sum():
                break                     # so gut wie im letzten Frame: die zweite Schätzung bringt nichts

        if best is not None:
            warp, seen, quality = best
            current = _project(warp, key_quad)
            confidence[i] = np.maximum(quality, 0.0)
            visible &= np.linalg.norm(corners - current, axis=1) < 2 * REFINE_SEARCH
            velocity = 0.6 * velocity + 0.4 * (current - last)
        elif visible.sum() == 3:          # zu wenig Details auf der Fläche: nur die drei Ecken
            current = _refine_against_key(key_image, key_quad, image, corners, visible, radius)
            # Die Feinsuche hat die drei sichtbaren verschoben, die verdeckte zieht mit
            moved = cv2.getAffineTransform(np.float32(last[visible]), np.float32(current[visible]))
            lost = int(np.nonzero(~visible)[0][0])
            current[lost] = moved @ (*last[lost], 1.0)
            warp = cv2.getPerspectiveTransform(np.float32(key_quad), np.float32(current))
            # Drei Punkte verraten keine Perspektive: Kippt die Fläche, ist die vierte Ecke nur geraten
            confidence[i] = np.where(visible, score, score[visible].min() * _three_point_trust(key_quad, current, visible))
            velocity = 0.6 * velocity + 0.4 * (current - last)
        else:                             # nichts Verlässliches: Bewegung läuft aus
            current = corners
            velocity = 0.8 * velocity
        for c in np.nonzero(visible)[0]:
            ref_frame[c], ref_point[c] = frame, current[c]
        last, before = current, frame
        quads[i] = current
    return quads, confidence


def track_corners(
    gray: Sequence[np.ndarray],
    keyframes: Mapping[int, QuadPoints],
    *,
    radius: int = CORNER_RADIUS,
    search: int = CORNER_SEARCH,
    progress: Progress | None = None,
    cancelled: IsCancelled | None = None,
    hidden: Collection[int] = (),
) -> QuadTrackResult:
    """Die vier Ecken einer Fläche über alle Frames, aus Keyframe-Vierecken (Pixel).

    ``hidden``: Ecken (0–3), vor denen etwas steht. Sie werden nicht gesucht, sondern aus dem
    sichtbaren Teil der Fläche berechnet; im Keyframe liegen sie dort, wo sie sein müssten.
    """
    n = len(gray)
    keys = _valid_keys(keyframes, n)
    for k in keys:
        if len(keyframes[k]) != 4:
            raise ValueError(f"Keyframe {k} braucht vier Ecken")
    tick = _ticker(_step_count(n, keys), progress, cancelled)
    quads, confidence = _track_between_keyframes(
        n, {k: np.asarray(keyframes[k], dtype=float) for k in keys},
        lambda key, quad, frames: (
            _follow_plane(gray, key, quad, frames, radius, search, tick, frozenset(hidden)) if hidden
            else _follow_quad(gray, key, quad, frames, radius, search, tick)
        ),
    )
    return QuadTrackResult(quads, confidence)


def smooth_quads(
    quads: np.ndarray, strength: int, keyframes: Mapping[int, QuadPoints] | None = None
) -> np.ndarray:
    """Glättet jede Ecke wie smooth(); Keyframe-Vierecke bleiben exakt."""
    result = np.asarray(quads, dtype=float).copy()
    for corner in range(4):
        corner_keys = {k: q[corner] for k, q in (keyframes or {}).items()}
        result[:, corner] = smooth(result[:, corner], strength, corner_keys)
    return result


def to_surface(quad: QuadPoints, point: Point) -> Point:
    """Bildpunkt → Flächen-Koordinaten (u, v) im Viereck ``quad`` (Umkehrung von quad_point)."""
    unit = np.float32([(0, 0), (1, 0), (1, 1), (0, 1)])
    h = cv2.getPerspectiveTransform(np.float32(quad), unit)
    u, v = cv2.perspectiveTransform(np.float32([[point]]), h)[0, 0]
    return float(u), float(v)


def build_project(
    media: Path,
    source_size: tuple[int, int],
    quads: np.ndarray,
    keyframes: Mapping[int, QuadPoints],
    *,
    smoothing: int = 0,
    anchor: Point = (0.5, 0.5),
    sections: Mapping[str, object] | None = None,
) -> SplashProject:
    """Pixel-Vierecke → Splash-Projekt (relativ zur Bildgröße)."""
    w, h = source_size

    def relative(quad: QuadPoints) -> Quad:
        return tuple((float(x) / w, float(y) / h) for x, y in quad)  # type: ignore[return-value]

    return SplashProject(
        media=media.name,
        source_size=(w, h),
        surface=SurfaceTrack(
            frame_count=len(quads),
            quads=tuple(relative(q) for q in quads),
            keyframes={k: relative(q) for k, q in keyframes.items()},
            smoothing=smoothing,
        ),
        anchor=anchor,
        sections=dict(sections or {}),
    )
