"""Text in jeden Frame rechnen: Technik, Licht, Unschärfe, Rauschen, Verdeckung.

Die Schrift wird nie deckend aufgemalt, sondern verändert die echten Pixel der
Fläche: Rillen werden dunkler, Kanten fangen das Licht des jeweiligen Frames,
Druckfarbe nimmt Struktur und Licht der Fläche an. Danach bekommt die Änderung
dieselbe Unschärfe, Verwischung und Körnung wie das Video an dieser Stelle,
und wo etwas vor der Fläche liegt (Finger), bleibt das Original.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, fields
from typing import Any

import cv2
import numpy as np
from PyQt6.QtGui import QColor

from .analysis import LUMA, SurfaceAnalysis, motion_kernel
from .frames import FrameCrop
from .surface import SurfaceWarp
from .techniques import ANIMATIONS, CATALOG, TECHNIQUES, Paint, strength, textures
from .text import TextContent, TextLayout, TextSpec, canvas_size, layout_text

CANVAS_OVERSAMPLE = 3          # Leinwand = 3 × größte Flächenhöhe im Video
CANVAS_LIMITS = (256, 2048)


@dataclass(frozen=True)
class Look:
    """Wie die Schrift hergestellt ist – Abschnitt ``look`` im Splash-Projekt."""

    technique: str = "engrave_filled"
    color: str = "#120c06"         # Füllung, Druckfarbe bzw. Folie
    depth: float = 1.0             # Stärke von Relief, Licht- und Schattenkante
    bevel: float = 0.05            # Breite der Fase relativ zur Schriftgröße des Namens
    opacity: float = 0.92          # Deckkraft von Füllung, Druckfarbe, Folie
    gloss: float = 0.5             # Glanz von Füllung und Folie
    light_from: float = 315.0      # Grad: 0 = von oben, 90 = rechts, 180 = unten, 270 = links
    light_height: float = 50.0     # Grad über der Fläche
    focus: float = 0.0             # zusätzliche Unschärfe (σ, px) zur gemessenen
    motion_blur: float = 1.0       # × gemessene Verwischung
    grain: float = 1.0             # × gemessenes Rauschen
    occlusion: bool = True         # hinter Fingern & Co. verschwinden
    color2: str = "#ffffff"        # Rand, Verlauf, Balken oder Lichtfarbe – je nach Technik
    size: float = 0.1              # Größe des Effekts (Schein, Schatten, Rand) × Schriftgröße des Namens
    animation: str = "none"        # Bewegung über das Video, siehe techniques.ANIMATIONS
    speed: int = 1                 # so oft läuft sie pro Durchlauf des Videos (ganzzahlig: Schleife ohne Sprung)
    seed: int = 1                  # Körnung ist zufällig, aber bei jedem Build gleich

    def __post_init__(self) -> None:
        if self.technique not in TECHNIQUES:
            raise ValueError(f"technique muss eines von {list(TECHNIQUES)} sein, nicht {self.technique!r}")
        if not QColor(self.color).isValid():
            raise ValueError(f"color ist keine gültige Farbe: {self.color!r}")
        if not QColor(self.color2).isValid():
            raise ValueError(f"color2 ist keine gültige Farbe: {self.color2!r}")
        if self.animation not in ANIMATIONS:
            raise ValueError(f"animation muss eines von {list(ANIMATIONS)} sein, nicht {self.animation!r}")
        if self.speed < 1:
            raise ValueError("speed muss mindestens 1 sein")
        for name in ("size", "depth", "bevel", "opacity", "gloss", "focus", "motion_blur", "grain"):
            if getattr(self, name) < 0:
                raise ValueError(f"{name} darf nicht negativ sein")
        if self.opacity > 1:
            raise ValueError("opacity muss zwischen 0 und 1 liegen")
        if not 1 <= self.light_height <= 90:
            raise ValueError("light_height muss zwischen 1 und 90 Grad liegen")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any] | None) -> Look:
        if not data:
            return cls()
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in data.items() if k in known})

    def rgb(self, color: str | None = None) -> np.ndarray:
        c = QColor(color or self.color)
        return np.float32([c.redF(), c.greenF(), c.blueF()])


@dataclass
class RenderedFrame:
    index: int
    origin: tuple[int, int]        # Ausschnitt im Frame
    rgba: np.ndarray               # fertige Pixel des Ausschnitts (uint8)
    link_quad: np.ndarray | None   # (4, 2) Link-Zeile im Frame (px, absolut)
    occluded: float                # Anteil der Schrift hinter Verdeckungen (0..1)


def _blur(image: np.ndarray, sigma: float) -> np.ndarray:
    return cv2.GaussianBlur(image, (0, 0), sigma) if sigma > 0.05 else image


def _light_vector(light_from: float, height: float) -> np.ndarray:
    """Richtung zum Licht im Bild (x nach rechts, y nach unten, z zum Betrachter)."""
    a, e = math.radians(light_from), math.radians(height)
    return np.float32([math.cos(e) * math.sin(a), -math.cos(e) * math.cos(a), math.sin(e)])


class SurfaceRenderer:
    """Rechnet Text auf die Fläche, Frame für Frame. Ein Renderer pro Text und Look."""

    def __init__(self, analysis: SurfaceAnalysis, content: TextContent, spec: TextSpec, look: Look,
                 *, oversample: float = CANVAS_OVERSAMPLE) -> None:
        self.analysis, self.content, self.spec, self.look = analysis, content, spec, look
        height = int(np.clip(oversample * analysis.surface_px.max(), *CANVAS_LIMITS))
        self.size = canvas_size(analysis.aspect, height)
        self.layout: TextLayout = layout_text(content, spec, self.size)
        self._prepare()

    # -- einmal pro Text und Look -------------------------------------------------------

    def _prepare(self) -> None:
        look, mask = self.look, self.layout.mask
        bevel = max(1.0, look.bevel * max(self.layout.title_px, 1.0))
        sign = 1.0 if CATALOG[look.technique].raised else -1.0          # erhaben oder vertieft
        height = sign * cv2.GaussianBlur(mask, (0, 0), bevel)
        gx = cv2.Sobel(height, cv2.CV_32F, 1, 0, ksize=3)
        gy = cv2.Sobel(height, cv2.CV_32F, 0, 1, ksize=3)
        peak = float(np.abs(np.hypot(gx, gy)).max()) or 1.0
        self.gx, self.gy = gx / peak, gy / peak                      # Neigung, Flanke = 1
        self.groove = cv2.GaussianBlur(mask, (0, 0), 0.6 * bevel)    # Rillengrund
        core = cv2.erode(mask, np.ones((3, 3), np.uint8), iterations=max(1, int(bevel / 2)))
        self.core = cv2.GaussianBlur(core, (0, 0), max(0.5, bevel / 3))
        self.cover = cv2.GaussianBlur(mask, (0, 0), 0.6)              # Druck/Folie: Farbe läuft minimal aus
        median = np.median(self.analysis.clean.reshape(-1, 3), axis=0)
        self.tint = (0.5 + 0.5 * median / max(float(median.max()), 1e-3)).astype(np.float32)
        self.light = _light_vector(look.light_from, look.light_height)
        self.color, self.color2 = look.rgb(), look.rgb(look.color2)
        self.textures = textures(look.technique, self.layout, look.size * max(self.layout.title_px, 1.0),
                                 look.seed, look.animation)

    # -- pro Frame --------------------------------------------------------------------

    def render(self, crop: FrameCrop) -> RenderedFrame:
        a, look, i = self.analysis, self.look, crop.index
        h, w = crop.rgba.shape[:2]
        surface = a.warp(crop)              # flach: Homographie, gebogen: über den Zylinder
        # Verkleinern ohne Treppen: Leinwand vorher passend weichzeichnen
        scale = self.size[1] / max(a.surface_px[i], 1e-6)
        aa = 0.5 * math.sqrt(max(scale * scale - 1, 0.0))

        def warp(m: np.ndarray, border: float = 0.0) -> np.ndarray:
            return surface.to_crop(_blur(m, aa), border)

        gx, gy = warp(self.gx), warp(self.gy)
        # Drehung der Fläche im Bild: Richtung der Leinwand-x-Achse in der Flächenmitte
        theta = surface.direction()
        c, s = math.cos(theta), math.sin(theta)
        gx, gy = c * gx - s * gy, s * gx + c * gy
        k = 2.0 * look.depth
        nx, ny, nz = -gx * k, -gy * k, np.ones_like(gx)
        norm = np.sqrt(nx * nx + ny * ny + 1)
        shade = (nx * self.light[0] + ny * self.light[1] + nz * self.light[2]) / norm - self.light[2]

        gain = surface.to_crop(a.light[i], border=1.0)
        base = crop.rgba[..., :3].astype(np.float32) / 255
        phase = (i * look.speed / max(a.frame_count, 1)) % 1.0
        paint = CATALOG[look.technique].paint
        if paint is None:
            out = self._compose(base, warp, shade, gain)
        else:
            out = paint(Paint(
                base=base, warp=warp, textures=self.textures, mask=warp(self.cover)[..., None] * look.opacity,
                shade=shade, slope=warp(self.gy), gain=np.clip(gain, 0.2, 3.0)[..., None], light=self.light,
                color=self.color, color2=self.color2, depth=look.depth, gloss=look.gloss,
                size=max(look.size * self.layout.title_px / scale, 0.3), opacity=look.opacity, phase=phase,
            ))
            out = np.clip(out, 0, 1).astype(np.float32)
        effect = ((self._animate(out, warp, phase) - base) * self._visible(warp, phase)).astype(np.float32)
        effect = _blur(effect, math.hypot(float(a.blur_sigma[i]), look.focus))
        kernel = motion_kernel(a.motion[i], a.shutter * look.motion_blur)
        if kernel is not None:
            effect = cv2.filter2D(effect, cv2.CV_32F, kernel)
        touched = np.abs(effect).max(axis=2) > 0.5 / 255
        if look.grain > 0 and a.noise[i] > 0:
            rng = np.random.default_rng(look.seed * 100_003 + i)
            effect += (rng.normal(0, a.noise[i] * look.grain, (h, w)).astype(np.float32) * touched)[..., None]
        occluded = 0.0
        if look.occlusion:
            occ = occlusion_mask(crop, a.clean, surface, gain)
            text = touched.sum()
            occluded = float((occ * touched).sum() / text) if text else 0.0
            effect *= (1 - occ)[..., None]

        rgba = crop.rgba.copy()
        rgba[..., :3] = (np.clip(base + effect, 0, 1) * 255 + 0.5).astype(np.uint8)
        return RenderedFrame(i, crop.origin, rgba, self._link_quad(surface), occluded)

    def _animate(self, out: np.ndarray, warp, phase: float) -> np.ndarray:
        """Bewegung über das Video – ohne Animation unverändert."""
        look = self.look
        if look.animation == "sweep":
            position = -0.3 + 1.6 * phase
            band = np.exp(-(((warp(self.textures["across"]) - position) / 0.09) ** 2))
            return 1 - (1 - out) * (1 - 0.75 * (band * warp(self.cover))[..., None])
        return out

    def _visible(self, warp, phase: float) -> np.ndarray | float:
        """Wie viel von der Schrift gerade zu sehen ist (0..1)."""
        look = self.look
        if look.animation == "write":
            done = phase / 0.45                 # danach bleibt der Text stehen
            return np.clip((done * 1.04 - warp(self.textures["order"])) / 0.03, 0, 1)[..., None] if done < 1 else 1.0
        return strength(look.animation, phase, look.seed)

    def _compose(self, base: np.ndarray, warp, shade: np.ndarray, gain: np.ndarray) -> np.ndarray:
        look, t = self.look, self.look.technique
        d = look.depth
        lit = (np.clip(shade, 0, 1) * np.clip(gain, 0.3, 2.5))[..., None]
        dark = np.clip(-shade, 0, 1)[..., None]

        if t in ("engrave", "engrave_filled"):
            groove = warp(self.groove)[..., None]
            rough = cv2.GaussianBlur(base, (0, 0), 1.2)                 # rau geschnittener Rillengrund
            # blank: Rillengrund fast so hell wie die Fläche, nur matter; gefüllt: wird ohnehin übermalt
            out = base * (1 - groove) + rough * (1 - (0.34 if t == "engrave_filled" else 0.12) * d) * groove
            out = out * (1 - 1.5 * d * dark)
            out = 1 - (1 - out) * (1 - 1.9 * d * lit * self.tint)
            if t == "engrave_filled":
                core = warp(self.core)[..., None] * look.opacity
                lum = (base @ LUMA)[..., None]
                fill = self.color + 0.44 * look.gloss * base * lum     # Lack spiegelt etwas Licht
                out = out * (1 - core) + fill * core
            return out
        if t in ("deboss", "emboss"):
            out = base * (1 - (0.12 * d * warp(self.groove)[..., None] if t == "deboss" else 0))
            out = out * (1 - 1.0 * d * dark)
            return 1 - (1 - out) * (1 - 1.3 * d * lit * self.tint)
        cover = warp(self.cover)[..., None] * look.opacity
        if t == "print":
            return base * (1 - cover * (1 - self.color))               # Druckfarbe filtert das Licht
        # foil: Metall reagiert stärker auf das Licht des Frames als die Fläche
        g = np.clip(gain, 0.2, 3.0)[..., None]
        foil = self.color * g ** 1.5 + np.clip(g - 1.1, 0, None) * look.gloss
        out = base * (1 - cover) + foil * cover
        out = out * (1 - 0.55 * d * dark)
        return 1 - (1 - out) * (1 - 0.3 * d * lit)

    def _link_quad(self, surface: SurfaceWarp) -> np.ndarray | None:
        """Link-Zeile im Frame (px, absolut) – gedreht/gekippt wie die Schrift, über die Fläche abgebildet."""
        corners = self.layout.link_corners()
        if corners is None:
            return None
        canvas = corners * (surface.size[0] / self.size[0], surface.size[1] / self.size[1])
        return surface.forward(canvas) + surface.origin


HUE_LIMIT = 20.0        # Grad Farbton-Unterschied, ab dem etwas vor der Fläche liegt
MIN_CHROMA = 8.0        # darunter ist der Farbton nicht messbar (grau, sehr dunkel)
CHROMA_JUMP = 25.0      # weiße/graue Dinge auf farbiger Fläche (Fingernagel auf Goldkarte)


def occlusion_mask(crop: FrameCrop, clean: np.ndarray, surface: SurfaceWarp, gain: np.ndarray | None = None) -> np.ndarray:
    """Was im Frame vor der Fläche liegt (0..1).

    Licht und Spiegelungen ändern vor allem die Helligkeit und die Sättigung einer
    Fläche, kaum ihren Farbton; ein Finger ändert den Farbton. Deshalb zählt:

    - anderer Farbton (beide Farben kräftig genug, damit er messbar ist), oder
    - deutlich andere Sättigung, aber nur bei normalem Licht (``gain``) – sonst
      wäre jede Spiegelung auf Messing ein „Finger“.
    """
    h, w = crop.rgba.shape[:2]
    predicted = surface.to_crop(clean)
    ah, aw = clean.shape[:2]
    inside = surface.to_crop(np.ones((ah, aw), np.float32), nearest=True) > 0.5
    inside &= crop.rgba[..., 3] > 128
    if inside.sum() < 50:
        return np.zeros((h, w), np.float32)
    real = cv2.cvtColor(crop.rgba[..., :3].astype(np.float32) / 255, cv2.COLOR_RGB2Lab)
    pred = cv2.cvtColor(np.clip(predicted, 0, 1).astype(np.float32), cv2.COLOR_RGB2Lab)
    c_real, c_pred = np.hypot(real[..., 1], real[..., 2]), np.hypot(pred[..., 1], pred[..., 2])
    dot = real[..., 1] * pred[..., 1] + real[..., 2] * pred[..., 2]
    hue = np.degrees(np.arccos(np.clip(dot / np.maximum(c_real * c_pred, 1e-6), -1, 1)))
    other_hue = (c_real > MIN_CHROMA) & (c_pred > MIN_CHROMA) & (hue > HUE_LIMIT)
    normal_light = np.ones((h, w), bool) if gain is None else (gain > 0.75) & (gain < 1.3)
    other_chroma = (np.abs(c_real - c_pred) > CHROMA_JUMP) & normal_light
    occ = ((other_hue | other_chroma) & inside).astype(np.uint8)
    occ = cv2.morphologyEx(occ, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    occ = cv2.morphologyEx(occ, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    count, labels, stats, _ = cv2.connectedComponentsWithStats(occ)
    keep = np.zeros(count, bool)
    keep[1:] = stats[1:, cv2.CC_STAT_AREA] >= max(12, 0.003 * inside.sum())   # Einzelpixel sind Rauschen
    occ = keep[labels].astype(np.float32)
    return cv2.GaussianBlur(occ, (0, 0), 0.8)
