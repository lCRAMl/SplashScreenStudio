"""Form der Fläche: flach oder Zylinderstück (gebogenes Schild) – Abbildung in jedem Frame.

Gerechnet wird auf einer Leinwand in Flächen-Koordinaten: die *abgewickelte*
Fläche in px, (0, 0) = erste Ecke, (Breite, Höhe) = dritte Ecke.

**Flach** ist die Abbildung eine Homographie aus den vier Ecken (wie bisher).

**Gebogen** (``curvature`` ≠ 0, Achse senkrecht wie bei einem runden Sockel):
Die vier Ecken eines Zylinderstücks liegen in einer Ebene – der Sehne. Aus deren
Homographie und der Brennweite ergibt sich pro Frame die Lage der Sehne im Raum;
das Schild wölbt sich davor (konvex, ``curvature`` > 0) oder dahinter (hohl, < 0).
Ein Punkt der abgewickelten Fläche wird über den Zylinder ins Bild projiziert;
umgekehrt schneidet der Sehstrahl jedes Pixels den Zylinder (geschlossen gelöst).
Die Ecken bleiben dabei exakt dort, wo das Tracking sie gefunden hat.

Wie stark sich Ober- und Unterkante im Bild biegen, hängt an der Neigung der Sehne. Die
steckt in der Perspektive der vier Ecken nur schwach: Halbe Pixel können sie umkehren.
``bow`` gibt den sichtbaren Bogen deshalb direkt vor (im Bild gemessen oder gezogen);
ohne ``bow`` folgt er wie beschrieben aus der Perspektive.

Die Brennweite wird aus den Vierecken geschätzt: Die Seiten eines Rechtecks
stehen im Raum senkrecht aufeinander, das legt bei bekanntem Bildmittelpunkt die
Brennweite fest – je deutlicher die Perspektive, desto genauer.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

MAX_CURVATURE = 300.0     # Grad – mehr als fast ein ganzer Zylinder ist kein Schild mehr
MIN_SUGGESTED_BOW = 0.018  # darunter gilt die Fläche als flach: so genau klickt niemand die Ecken
MAX_BOW = 0.6             # Bogen höchstens so hoch (× Sehnenlänge)
FLAT_BELOW = 0.5          # Grad – darunter wird flach gerechnet
OUTSIDE = -1e5            # Ziel-Koordinate für Pixel, die nicht auf der Fläche liegen


@dataclass(frozen=True)
class SurfaceShape:
    """Form der Fläche – Abschnitt ``shape`` im Splash-Projekt."""

    curvature: float = 0.0       # Grad, die das Schild um den Zylinder läuft; 0 = flach, < 0 = hohl
    focal: float = 0.0           # Brennweite in px des Videos; 0 = aus den Vierecken geschätzt
    # sichtbarer Bogen: (Frame, Anteil der Sehnenlänge), > 0 zur Oberkante hin; leer = aus der Perspektive
    bow: tuple[tuple[int, float], ...] = ()

    def __post_init__(self) -> None:
        if not abs(self.curvature) <= MAX_CURVATURE:
            raise ValueError(f"curvature muss zwischen −{MAX_CURVATURE:.0f} und {MAX_CURVATURE:.0f} Grad liegen")
        if self.focal < 0:
            raise ValueError("focal darf nicht negativ sein (0 = automatisch)")
        if not all(math.isfinite(b) and abs(b) <= MAX_BOW for _, b in self.bow):
            raise ValueError(f"bow muss zwischen −{MAX_BOW} und {MAX_BOW} liegen")

    @property
    def curved(self) -> bool:
        return abs(self.curvature) >= FLAT_BELOW

    @property
    def half_angle(self) -> float:
        """φ: halber Bogen in Bogenmaß."""
        return math.radians(abs(self.curvature)) / 2

    @property
    def sign(self) -> float:
        return 1.0 if self.curvature >= 0 else -1.0

    def bow_at(self, frame: int) -> float | None:
        """Bogen in ``frame``, zwischen den Stützstellen linear; None = aus der Perspektive."""
        if not self.bow:
            return None
        points = sorted(self.bow)
        return float(np.interp(frame, [f for f, _ in points], [b for _, b in points]))

    def unrolled_aspect(self, chord_aspect: float) -> float:
        """Abgewickelte Breite/Höhe aus dem Verhältnis der Sehne (Abstand der Ecken)."""
        if not self.curved:
            return chord_aspect
        phi = self.half_angle
        return chord_aspect * phi / math.sin(phi)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"curvature": self.curvature, "focal": self.focal}
        if self.bow:
            data["bow"] = [[f, b] for f, b in self.bow]
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> SurfaceShape:
        if not data:
            return cls()
        return cls(float(data.get("curvature", 0.0)), float(data.get("focal", 0.0)),
                   tuple((int(f), float(b)) for f, b in data.get("bow") or ()))


def canvas_corners(size: tuple[float, float]) -> np.ndarray:
    w, h = size
    return np.float32([(0, 0), (w, 0), (w, h), (0, h)])


def estimate_focal(quads: Sequence[np.ndarray], frame_size: tuple[int, int]) -> float:
    """Brennweite (px) aus Vierecken, die im Raum Rechtecke sind; Bildmitte = Hauptpunkt.

    Für jedes Viereck folgt sie aus der Bedingung, dass die beiden Seiten senkrecht
    aufeinander stehen – unabhängig vom Seitenverhältnis. Fast frontal gesehene
    Frames sagen nichts aus; genommen wird der Median der brauchbaren, ohne
    brauchbare die Bilddiagonale (Normalobjektiv).
    """
    width, height = frame_size
    diagonal = math.hypot(width, height)
    shift = np.array([[1, 0, -width / 2], [0, 1, -height / 2], [0, 0, 1]], dtype=float)
    unit = np.float32([(0, 0), (1, 0), (1, 1), (0, 1)])
    values = []
    for quad in quads:
        h = shift @ cv2.getPerspectiveTransform(unit, np.float32(quad)).astype(float)
        h1, h2 = h[:, 0], h[:, 1]
        denominator = h1[2] * h2[2]
        if abs(denominator) < 1e-14:
            continue
        f2 = -(h1[0] * h2[0] + h1[1] * h2[1]) / denominator
        if f2 > 0:
            f = math.sqrt(f2)
            if 0.3 * diagonal <= f <= 10 * diagonal:
                values.append(f)
    return float(np.median(values)) if values else diagonal


def metric_aspect(quads: Sequence[np.ndarray], focal: float, frame_size: tuple[int, int]) -> float:
    """Seitenverhältnis (Breite/Höhe) des Rechtecks hinter den Vierecken, perspektivisch richtig.

    Mit bekannter Brennweite sind die Spalten von K⁻¹·H (Einheitsquadrat → Bild)
    die Seiten des Rechtecks im Raum, bis auf einen gemeinsamen Faktor.
    """
    K_inv = np.linalg.inv(np.array([[focal, 0, frame_size[0] / 2], [0, focal, frame_size[1] / 2], [0, 0, 1]]))
    unit = np.float32([(0, 0), (1, 0), (1, 1), (0, 1)])
    ratios = []
    for quad in quads:
        m = K_inv @ cv2.getPerspectiveTransform(unit, np.float32(quad)).astype(float)
        ratios.append(np.linalg.norm(m[:, 0]) / max(np.linalg.norm(m[:, 1]), 1e-12))
    return float(np.median(ratios)) if ratios else 1.0


def upright(points: np.ndarray) -> np.ndarray:
    """Vier Punkte in beliebiger Reihenfolge → oben links, oben rechts, unten rechts, unten links.

    Umlauf im Uhrzeigersinn (sonst wäre der Text gespiegelt und die Wölbung ginge nach hinten);
    „oben“ ist so gewählt, dass die Schrift möglichst waagerecht von links nach rechts läuft.
    """
    points = np.asarray(points, dtype=float)
    offset = points - points.mean(axis=0)
    ring = points[np.argsort(np.arctan2(offset[:, 1], offset[:, 0]))]     # y nach unten: im Uhrzeigersinn

    def level(quad: np.ndarray) -> float:
        reading = quad[1] - quad[0] + quad[2] - quad[3]
        return float(reading[0] / max(np.hypot(*reading), 1e-9))

    return max((np.roll(ring, -k, axis=0) for k in range(4)), key=level)


def is_mirrored(quad: np.ndarray) -> bool:
    """Laufen die Ecken gegen den Uhrzeigersinn (Text erschiene gespiegelt)?"""
    x, y = np.asarray(quad, dtype=float).T
    return float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y)) < 0


def curvature_for_bow(bow: float, lean: float = math.radians(20)) -> float:
    """Krümmung (Grad, konvex) zu einem sichtbaren Bogen, wenn die Fläche um ``lean`` geneigt ist."""
    half = 2 * math.atan(2 * abs(bow) / max(math.sin(abs(lean)), 1e-3))
    return min(round(math.degrees(2 * half)), 150.0)


def estimate_shape(gray: Sequence[np.ndarray], quads: Sequence[np.ndarray], frames: Sequence[int],
                   frame_size: tuple[int, int], *, focal: float, aspect: float) -> SurfaceShape | None:
    """Bogen und Krümmung aus dem Bild; None = keine durchgehenden Kanten erkennbar.

    Jeder Frame wird mit verschiedenen Bögen abgewickelt, etwas über Ober- und Unterkante hinaus.
    Stimmt der Bogen, liegen Schildkanten und Ringe des Sockels waagerecht: Das Zeilenmittel
    der senkrechten Helligkeitsänderung wird dann groß im Verhältnis zur gesamten Änderung.
    Die Krümmung wird danach am Bild und an der Neigung laut Perspektive bestimmt. Ob ein Schild gewölbt
    oder hohl ist, zeigt der Bogen nicht – angenommen wird gewölbt.
    ``frames``: Nummern der Frames, ``aspect``: Seitenverhältnis der Sehne (``metric_aspect``).
    """
    trial = SurfaceShape(75.0)
    u, v = np.meshgrid(np.linspace(0.04, 0.96, 120), np.linspace(-0.2, 1.2, 141))

    def score(image: np.ndarray, quad: np.ndarray, shape: SurfaceShape, bow: float) -> float:
        size = (shape.unrolled_aspect(aspect) * 100, 100.0)
        warp = frame_warp(quad, size, shape, focal=focal, frame_size=frame_size, bow=bow)
        pts = warp.forward(np.stack([u * size[0], v * size[1]], axis=-1)).astype(np.float32)
        rows = cv2.remap(image, pts[..., 0], pts[..., 1], cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        change = np.clip(np.diff(rows, axis=0), -12, 12)          # einzelne harte Kanten nicht überbewerten
        return float((change.mean(axis=1) ** 2).sum() / ((change ** 2).mean(axis=1).sum() + 1e-6))

    found = []
    for image, quad, frame in zip(gray, quads, frames):
        image = cv2.GaussianBlur(image, (0, 0), 1).astype(np.float32)
        steps = np.linspace(-0.3, 0.3, 31)
        scores = np.array([score(image, quad, trial, b) for b in steps])
        k = int(np.argmax(scores))
        if 0 < k < len(steps) - 1 and scores[k] >= 0.15 and scores[k] >= 1.3 * np.median(scores):
            size = (trial.unrolled_aspect(aspect) * 100, 100.0)
            seen = frame_warp(quad, size, trial, focal=focal, frame_size=frame_size).bow
            found.append((int(frame), image, quad, float(steps[k]), seen))
    if len(found) < max(1, len(gray) / 3):
        return None
    bow, seen = (float(np.median([abs(f[i]) for f in found])) for i in (3, 4))
    lean = math.asin(min(2 * seen / math.tan(trial.half_angle / 2), 1.0))
    if bow < MIN_SUGGESTED_BOW:
        return SurfaceShape()             # Kanten gerade
    # Krümmung: je stärker, desto weiter wölben sich Ober- und Unterkante auseinander. Am Bild
    # prüfen; passen mehrere etwa gleich gut, gilt die, die der Perspektive am nächsten kommt.
    expected = curvature_for_bow(bow, lean if lean > math.radians(5) else math.radians(20))
    around = np.linspace(-0.03, 0.03, 7)
    fits = {}
    for c in range(30, 151, 20):
        candidate = SurfaceShape(float(c))
        fits[c] = float(np.mean([max(score(f[1], f[2], candidate, f[3] + b) for b in around) for f in found]))
    good = [c for c, fit in fits.items() if fit >= 0.985 * max(fits.values())]
    shape = SurfaceShape(float(np.clip(expected, min(good), max(good))))
    bows = []
    for _, image, quad, coarse, _ in found:
        fine = coarse + np.linspace(-0.03, 0.03, 13)
        bows.append(float(fine[int(np.argmax([score(image, quad, shape, b) for b in fine]))]))
    if abs(float(np.median(bows))) < MIN_SUGGESTED_BOW:
        return SurfaceShape()             # fein gemessen doch gerade
    smooth = [float(np.median(bows[max(0, i - 1):i + 2])) if 0 < i < len(bows) - 1 else b for i, b in enumerate(bows)]
    return SurfaceShape(shape.curvature, bow=tuple((f[0], round(b, 4)) for f, b in zip(found, smooth)))


class SurfaceWarp:
    """Abbildung Leinwand ↔ Bildausschnitt für einen Frame.

    ``quad``: Ecken im Frame (px, absolut), ``origin``: obere linke Ecke des
    Ausschnitts, ``crop_size``: (Breite, Höhe) des Ausschnitts, ``size``: Leinwand,
    auf die sich die Geometrie bezieht. Bilder anderer Größe mit demselben
    Seitenverhältnis (z. B. die Analyse-Leinwand) werden passend skaliert.
    """

    def __init__(
        self,
        quad: np.ndarray,
        origin: tuple[int, int],
        crop_size: tuple[int, int],
        size: tuple[int, int],
        shape: SurfaceShape,
        *,
        focal: float,
        frame_size: tuple[int, int],
        bow: float | None = None,
    ) -> None:
        self.quad = np.asarray(quad, dtype=float)
        self.origin = np.asarray(origin, dtype=float)
        self.crop_size = crop_size
        self.size = (float(size[0]), float(size[1]))
        self.shape = shape
        self.curved = shape.curved
        local = self.quad - self.origin
        self.H = cv2.getPerspectiveTransform(canvas_corners(self.size), np.float32(local)).astype(float)
        self._inverse: tuple[np.ndarray, np.ndarray] | None = None
        if self.curved:
            self._setup_cylinder(focal, frame_size)
            self._setup_bow(focal, bow)

    # -- Zylinder -------------------------------------------------------------------

    def _setup_cylinder(self, focal: float, frame_size: tuple[int, int]) -> None:
        width, height = self.size
        phi = self.shape.half_angle
        self.phi, self.sigma = phi, self.shape.sign
        self.radius = width / (2 * phi)                      # abgewickelte Breite = Bogenlänge
        self.chord = 2 * self.radius * math.sin(phi)
        self.axis_x = self.chord / 2
        self.axis_z = self.sigma * self.radius * math.cos(phi)
        self.K = np.array([[focal, 0, frame_size[0] / 2], [0, focal, frame_size[1] / 2], [0, 0, 1]], dtype=float)
        self.K_inv = np.linalg.inv(self.K)
        chord_corners = np.float32([(0, 0), (self.chord, 0), (self.chord, height), (0, height)])
        Hc = cv2.getPerspectiveTransform(chord_corners, np.float32(self.quad)).astype(float)
        A = self.K_inv @ Hc
        scale = (np.linalg.norm(A[:, 0]) + np.linalg.norm(A[:, 1])) / 2
        A = A / scale
        if (A @ np.array([self.chord / 2, height / 2, 1.0]))[2] < 0:   # Fläche liegt vor der Kamera
            A = -A
        self.A = A
        r1 = A[:, 0] / np.linalg.norm(A[:, 0])
        r2 = A[:, 1] - (A[:, 1] @ r1) * r1
        r2 /= np.linalg.norm(r2)
        self.r3 = np.cross(r1, r2)                           # Normale der Sehne, von der Kamera weg

    def _setup_bow(self, focal: float, bow: float | None) -> None:
        """Bogen im Bild messen (``self.bow``) und, falls vorgegeben, die Wölbung danach ausrichten.

        Die Wölbung schiebt die Mitte der Sehne im Bild. Der Anteil längs der Seiten ist der
        Bogen: Er wird ersetzt, der Anteil quer dazu bleibt. ``r3`` wird passend geneigt.
        """
        height = self.size[1]
        centre = self.A @ np.array([self.chord / 2, height / 2, 1.0])
        depth = self.axis_z - self.sigma * self.radius       # z der Mitte, < 0 = vor der Sehne

        def image(point: np.ndarray) -> np.ndarray:
            return self._project(point) + self.origin

        ends = image(np.array([self.A @ np.array([x, y, 1.0]) for x, y in
                               ((0, height / 2), (self.chord, height / 2), (self.chord / 2, height), (self.chord / 2, 0))]))
        across, up = ends[1] - ends[0], ends[3] - ends[2]
        length = float(np.hypot(*across))
        axes = np.stack([across / length, up / np.hypot(*up)], axis=1)
        shift = np.linalg.solve(axes, image(centre + depth * self.r3) - image(centre))
        self.bow = float(shift[1] / length)
        if bow is None:
            return
        target = axes @ np.array([shift[0], bow * length])
        view = centre / np.linalg.norm(centre)
        along = float(self.r3 @ view)
        for _ in range(4):                # Neigung und Tiefe hängen voneinander ab
            z = centre[2] + depth * along * view[2]
            lean = np.array([*(target * z / (focal * depth)), 0.0])
            along = math.sqrt(max(1.0 - float(lean @ lean), 0.01))
        self.r3 = along * view + lean
        self.bow = bow

    def _cylinder_points(self, u: np.ndarray, y: np.ndarray) -> np.ndarray:
        """Leinwand (u 0..1 quer, y in px) → Kamera-Koordinaten (…, 3)."""
        theta = (2 * u - 1) * self.phi
        x = self.axis_x + self.radius * np.sin(theta)
        z = self.axis_z - self.sigma * self.radius * np.cos(theta)
        plane = np.stack([x, y, np.ones_like(x)], axis=-1) @ self.A.T
        return plane + z[..., None] * self.r3

    def _project(self, camera: np.ndarray) -> np.ndarray:
        image = camera @ self.K.T
        return image[..., :2] / image[..., 2:3] - self.origin

    # -- Abbildungen ----------------------------------------------------------------

    def forward(self, points: np.ndarray) -> np.ndarray:
        """Leinwand-Punkte (…, 2) → Ausschnitt (px)."""
        points = np.asarray(points, dtype=float)
        if not self.curved:
            flat = points.reshape(-1, 1, 2).astype(np.float32)
            return cv2.perspectiveTransform(flat, self.H).reshape(points.shape).astype(float)
        return self._project(self._cylinder_points(points[..., 0] / self.size[0], points[..., 1]))

    def inverse(self, points: np.ndarray) -> np.ndarray:
        """Punkte im Ausschnitt (…, 2) → Leinwand; außerhalb der Fläche ``OUTSIDE``."""
        points = np.asarray(points, dtype=float)
        if not self.curved:
            flat = points.reshape(-1, 1, 2).astype(np.float32)
            return cv2.perspectiveTransform(flat, np.linalg.inv(self.H)).reshape(points.shape).astype(float)
        full = points + self.origin
        d = np.concatenate([full, np.ones(full.shape[:-1] + (1,))], axis=-1) @ self.K_inv.T
        a1, a2, a3, r3 = self.A[:, 0], self.A[:, 1], self.A[:, 2], self.r3
        # λ·d = a1·x + a2·y + a3 + z·r3: mit n = d × a2 fallen λ und y heraus → Gerade in (x, z)
        n = np.cross(d, a2)
        alpha, beta, gamma = n @ a1, n @ r3, -(n @ a3)
        norm2 = np.maximum(alpha * alpha + beta * beta, 1e-18)
        px, pz = alpha * gamma / norm2, beta * gamma / norm2      # Fußpunkt der Geraden
        dx, dz = beta, -alpha                                     # Richtung der Geraden
        ox, oz = px - self.axis_x, pz - self.axis_z
        qa = dx * dx + dz * dz
        qb = 2 * (dx * ox + dz * oz)
        qc = ox * ox + oz * oz - self.radius ** 2
        disc = qb * qb - 4 * qa * qc
        root = np.sqrt(np.maximum(disc, 0))
        best_depth = np.full(d.shape[:-1], np.inf)
        result = np.full(points.shape, OUTSIDE)
        for s in ((-qb - root) / (2 * qa), (-qb + root) / (2 * qa)):
            x, z = px + s * dx, pz + s * dz
            theta = np.arctan2(x - self.axis_x, self.sigma * (self.axis_z - z))
            # y und Tiefe λ aus λ·d − y·a2 = a1·x + a3 + z·r3 (kleinste Quadrate, 2 × 2)
            q = x[..., None] * a1 + a3 + z[..., None] * r3
            dd, da, aa = (d * d).sum(-1), d @ a2, a2 @ a2
            dq, aq = (d * q).sum(-1), q @ a2
            det = dd * aa - da * da
            depth = (dq * aa - da * aq) / np.where(np.abs(det) > 1e-18, det, 1e-18)
            y = (da * dq - dd * aq) / np.where(np.abs(det) > 1e-18, det, 1e-18)
            ok = (disc >= 0) & (np.abs(theta) <= self.phi * 1.02) & (depth > 0) & (depth < best_depth)
            best_depth = np.where(ok, depth, best_depth)
            u = (theta / self.phi + 1) / 2
            result[..., 0] = np.where(ok, u * self.size[0], result[..., 0])
            result[..., 1] = np.where(ok, y, result[..., 1])
        return result

    def _inverse_maps(self) -> tuple[np.ndarray, np.ndarray]:
        if self._inverse is None:
            w, h = self.crop_size
            ys, xs = np.mgrid[0:h, 0:w].astype(float)
            canvas = self.inverse(np.stack([xs, ys], axis=-1))
            self._inverse = canvas[..., 0].astype(np.float32), canvas[..., 1].astype(np.float32)
        return self._inverse

    def to_crop(self, image: np.ndarray, border: float = 0.0, *, nearest: bool = False) -> np.ndarray:
        """Bild auf der Leinwand (beliebige Größe, gleiches Seitenverhältnis) → in den Ausschnitt."""
        ih, iw = image.shape[:2]
        sx, sy = iw / self.size[0], ih / self.size[1]
        flags = cv2.INTER_NEAREST if nearest else cv2.INTER_LINEAR
        if not self.curved:
            H = self.H @ np.diag([1 / sx, 1 / sy, 1.0])
            return cv2.warpPerspective(image, H, self.crop_size, flags=flags, borderValue=border)
        mx, my = self._inverse_maps()
        return cv2.remap(image, mx * sx, my * sy, flags, borderMode=cv2.BORDER_CONSTANT, borderValue=border)

    def from_crop(self, image: np.ndarray, size: tuple[int, int], border: Any = 0) -> np.ndarray:
        """Ausschnitt → Leinwand der Größe ``size`` (entzerrt bzw. abgewickelt)."""
        w, h = size
        sx, sy = w / self.size[0], h / self.size[1]
        if not self.curved:
            H = self.H @ np.diag([1 / sx, 1 / sy, 1.0])
            return cv2.warpPerspective(image, np.linalg.inv(H), size, flags=cv2.INTER_LINEAR, borderValue=border)
        ys, xs = np.mgrid[0:h, 0:w].astype(float)
        pts = self.forward(np.stack([xs / sx, ys / sy], axis=-1))    # wie warpPerspective: Pixel i ↔ i/s
        return cv2.remap(image, pts[..., 0].astype(np.float32), pts[..., 1].astype(np.float32),
                         cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT, borderValue=border)

    def direction(self) -> float:
        """Winkel der Leinwand-x-Achse in der Flächenmitte im Bild (Bogenmaß)."""
        cx, cy = self.size[0] / 2, self.size[1] / 2
        p0, p1 = self.forward(np.array([[cx, cy], [cx + 1, cy]]))
        return math.atan2(float(p1[1] - p0[1]), float(p1[0] - p0[0]))


def frame_warp(quad: np.ndarray, size: tuple[int, int], shape: SurfaceShape, *, focal: float,
               frame_size: tuple[int, int], bow: float | None = None) -> SurfaceWarp:
    """Abbildung für den ganzen Frame (Ausschnitt = Frame), z. B. zum Zeichnen im Studio."""
    return SurfaceWarp(quad, (0, 0), frame_size, size, shape, focal=focal, frame_size=frame_size, bow=bow)
