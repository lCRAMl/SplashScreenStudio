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

Die Brennweite wird aus den Vierecken geschätzt: Die Seiten eines Rechtecks
stehen im Raum senkrecht aufeinander, das legt bei bekanntem Bildmittelpunkt die
Brennweite fest – je deutlicher die Perspektive, desto genauer.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, fields
from typing import Any

import cv2
import numpy as np

MAX_CURVATURE = 300.0     # Grad – mehr als fast ein ganzer Zylinder ist kein Schild mehr
FLAT_BELOW = 0.5          # Grad – darunter wird flach gerechnet
OUTSIDE = -1e5            # Ziel-Koordinate für Pixel, die nicht auf der Fläche liegen


@dataclass(frozen=True)
class SurfaceShape:
    """Form der Fläche – Abschnitt ``shape`` im Splash-Projekt."""

    curvature: float = 0.0       # Grad, die das Schild um den Zylinder läuft; 0 = flach, < 0 = hohl
    focal: float = 0.0           # Brennweite in px des Videos; 0 = aus den Vierecken geschätzt

    def __post_init__(self) -> None:
        if not abs(self.curvature) <= MAX_CURVATURE:
            raise ValueError(f"curvature muss zwischen −{MAX_CURVATURE:.0f} und {MAX_CURVATURE:.0f} Grad liegen")
        if self.focal < 0:
            raise ValueError("focal darf nicht negativ sein (0 = automatisch)")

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

    def unrolled_aspect(self, chord_aspect: float) -> float:
        """Abgewickelte Breite/Höhe aus dem Verhältnis der Sehne (Abstand der Ecken)."""
        if not self.curved:
            return chord_aspect
        phi = self.half_angle
        return chord_aspect * phi / math.sin(phi)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> SurfaceShape:
        if not data:
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: float(v) for k, v in data.items() if k in known})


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
               frame_size: tuple[int, int]) -> SurfaceWarp:
    """Abbildung für den ganzen Frame (Ausschnitt = Frame), z. B. zum Zeichnen im Studio."""
    return SurfaceWarp(quad, (0, 0), frame_size, size, shape, focal=focal, frame_size=frame_size)
