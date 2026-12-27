"""Alle Schrifttechniken: Katalog, passende Farben je Untergrund, Vorschläge und wie sie gemalt werden.

Jede Technik ist eine Funktion ``Paint → Bild``. ``Paint`` hält alles für einen Frame bereit:
die echten Pixel, die Schrift als Maske, Relief-Licht und das Licht des Frames. Gemalt wird im
Bildausschnitt; was zur Schrift gehört (Verläufe, Fäden, Punktraster), entsteht einmal auf der
Leinwand (``textures``) und wird wie die Schrift auf die Fläche abgebildet. Leuchten und Schatten
rechnet der Ausschnitt selbst: Sie dürfen über den Rand der Fläche hinausgehen.

Neue Technik: Funktion schreiben, in ``CATALOG`` eintragen, in ``RANKING`` einsortieren.
"""

from __future__ import annotations

import colorsys
import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

LUMA = np.float32([0.299, 0.587, 0.114])
GROUPS = {"simple": "Einfach & Grafik", "light": "Licht & Leuchten", "material": "Material & Handwerk"}
ANIMATIONS: dict[str, str] = {
    "none": "keine",
    "flicker": "Flackern (Neon)",
    "pulse": "Pulsieren",
    "sweep": "Lichtstreif",
    "write": "Schreibt sich ein",
}
#: Untergründe, wie ``analysis.suggest`` sie unterscheidet
MATERIALS = {
    "warm_metal": "glänzendes Metall, warm (Messing/Gold)",
    "cool_metal": "glänzendes Metall (Silber/Chrom/Glas)",
    "wood": "holzfarbene Fläche",
    "light": "matte helle Fläche (Karton, Papier)",
    "colored": "kräftig farbige Fläche",
    "dark": "dunkle matte Fläche",
}
RANKING: dict[str, tuple[str, ...]] = {
    "warm_metal": ("engrave_filled", "laser", "enamel", "engrave", "backlit", "emboss", "plain"),
    "cool_metal": ("engrave", "engrave_filled", "laser", "gold", "enamel", "backlit", "neon"),
    "wood": ("burn", "engrave_filled", "gold", "spray", "stamp", "chalk", "plain"),
    "light": ("print", "foil", "deboss", "ink", "stamp", "sticker", "plain"),
    "colored": ("sticker", "screenprint", "outline", "foil", "stitch", "shadow", "plain"),
    "dark": ("foil", "neon", "glow", "chalk", "gold", "led", "plain"),
}


@dataclass
class Paint:
    """Ein Frame: Bildausschnitt, Schrift und Licht (alle Felder in Pixeln des Ausschnitts)."""

    base: np.ndarray            # (h, w, 3) echte Pixel, 0..1
    warp: Callable[..., np.ndarray]   # Leinwand-Bild → Ausschnitt
    textures: dict[str, np.ndarray]
    mask: np.ndarray            # (h, w, 1) Schrift × Deckkraft
    shade: np.ndarray           # (h, w) Relief: > 0 dem Licht zugewandt
    slope: np.ndarray           # (h, w) Neigung längs der Schrifthöhe, −1..1
    gain: np.ndarray            # (h, w, 1) Licht des Frames relativ zum Mittel
    light: np.ndarray           # Richtung zum Licht
    color: np.ndarray
    color2: np.ndarray
    depth: float
    gloss: float
    size: float                 # Größe des Effekts in px (Schein, Schatten, Kontur)
    opacity: float
    phase: float                # 0..1 im Durchlauf

    def texture(self, name: str) -> np.ndarray:
        return self.warp(self.textures[name])[..., None]

    @property
    def lit(self) -> np.ndarray:
        return np.clip(self.shade, 0, 1)[..., None]

    @property
    def dark(self) -> np.ndarray:
        return np.clip(-self.shade, 0, 1)[..., None]


def mix(a, b, m):  # noqa: ANN001, ANN201
    return a * (1 - m) + b * m


def screen(a, b):  # noqa: ANN001, ANN201
    return 1 - (1 - a) * (1 - np.clip(b, 0, 1))


def blur(image: np.ndarray, sigma: float) -> np.ndarray:
    if sigma <= 0.05:
        return image
    out = cv2.GaussianBlur(image, (0, 0), sigma)
    return out[..., None] if image.ndim == 3 and out.ndim == 2 else out


def _fade(shape: tuple[int, ...]) -> np.ndarray:
    """1 innen, 0 am Rand des Ausschnitts – damit ein großer Schein nicht hart abbricht."""
    h, w = shape[:2]
    y = np.minimum(np.arange(h) + 0.5, h - np.arange(h) - 0.5) / max(0.12 * h, 1)
    x = np.minimum(np.arange(w) + 0.5, w - np.arange(w) - 0.5) / max(0.12 * w, 1)
    return np.clip(np.minimum(y[:, None], x[None]), 0, 1).astype(np.float32)[..., None]


def _halo(p: Paint, mask: np.ndarray, size: float) -> np.ndarray:
    """Weicher Schein um ``mask``: enger, heller Kern und weites Auslaufen."""
    near, far = blur(mask, 0.35 * size), blur(mask, 1.1 * size)
    return np.clip(0.75 * near + 0.75 * far, 0, 1) * _fade(p.base.shape)


def _shadow(p: Paint, mask: np.ndarray, distance: float, strength: float) -> np.ndarray:
    """Schatten von ``mask`` auf der Fläche, dem Licht abgewandt."""
    side = p.light[:2] / max(float(np.hypot(*p.light[:2])), 1e-3)
    move = np.float32([[1, 0, -side[0] * distance], [0, 1, -side[1] * distance]])
    moved = cv2.warpAffine(mask, move, (mask.shape[1], mask.shape[0]))
    moved = moved if moved.ndim == 3 else moved[..., None]
    return p.base * (1 - strength * blur(moved, max(0.4 * distance, 0.4)))


# --- Einfach und Grafik ---------------------------------------------------------------

def _plain(p: Paint) -> np.ndarray:
    return mix(p.base, p.color, p.mask)


def _outline(p: Paint) -> np.ndarray:
    return mix(mix(p.base, p.color2, p.texture("wide") * p.opacity), p.color, p.mask)


def _shadowed(p: Paint) -> np.ndarray:
    return mix(_shadow(p, p.mask, p.size, 0.75), p.color, p.mask)


def _gradient(p: Paint) -> np.ndarray:
    t = np.clip(p.texture("ramp"), 0, 1)
    return mix(p.base, mix(p.color, p.color2, t), p.mask)


def _banner(p: Paint) -> np.ndarray:
    return mix(mix(p.base, p.color2, p.texture("panel") * p.opacity), p.color, p.texture("solid"))


def _glass(p: Paint) -> np.ndarray:
    panel = p.texture("panel")
    frosted = blur(p.base, max(2.0, p.size))
    edge = np.clip(panel - blur(panel, max(1.0, 0.15 * p.size)), 0, 1)
    out = mix(p.base, mix(frosted, p.color2, 0.35 * p.opacity), panel)
    return mix(screen(out, 0.9 * edge), p.color, p.texture("solid"))


# --- Licht und Leuchten ---------------------------------------------------------------

def _neon(p: Paint) -> np.ndarray:
    halo = _halo(p, p.mask, p.size) * (0.5 + 0.5 * p.gloss)
    out = p.base * (1 - 0.35 * np.clip(halo, 0, 1))            # Umgebung tritt zurück
    out = screen(out, p.color * halo)
    tube = mix(p.color, np.float32([1, 1, 1]), 0.85 * np.clip(p.texture("core") * 1.3, 0, 1))
    return mix(out, tube, p.mask)


def _glow(p: Paint) -> np.ndarray:
    out = screen(p.base, p.color2 * _halo(p, p.mask, p.size) * (0.6 + 0.8 * p.gloss))
    return mix(out, p.color, p.mask)


def _led(p: Paint) -> np.ndarray:
    dots, lamps, panel = p.texture("dots"), p.texture("lamps"), p.texture("panel")
    out = mix(p.base, p.color2 * (0.8 + 0.2 * p.gain), panel * 0.94)
    out = screen(out, p.color * 0.07 * dots * panel)              # ausgeschaltete Lämpchen
    out = screen(out, p.color * _halo(p, lamps, 0.6 * p.size) * 0.5 * (0.5 + p.gloss))
    return mix(out, screen(p.color, 0.25), np.clip(lamps, 0, 1) * p.opacity)


def _hologram(p: Paint) -> np.ndarray:
    t = np.clip(p.texture("ramp"), 0, 1)
    wave = 0.5 + 0.5 * np.sin(2 * math.pi * (1.5 * p.texture("across") + t * 0.6 + p.phase))
    tint = mix(p.color, p.color2, wave)
    lines = 0.72 + 0.28 * np.sin(p.texture("scan") * 2 * math.pi)
    step = max(1, int(round(0.08 * p.size)))
    split = np.concatenate([np.roll(p.mask, -step, 1), p.mask, np.roll(p.mask, step, 1)], axis=2)
    out = screen(p.base * (1 - 0.35 * p.mask), tint * _halo(p, p.mask, p.size) * 0.45)
    return screen(out, tint * split * lines * (0.7 + 0.5 * p.gloss))


def _molten(p: Paint) -> np.ndarray:
    heat = np.clip(0.35 + 0.75 * p.texture("core") + 0.35 * (p.texture("cloud") - 0.5)
                   + 0.06 * math.sin(2 * math.pi * p.phase), 0, 1)
    stops = np.stack([0.35 * p.color, p.color, mix(p.color, np.float32([1, 0.85, 0.3]), 0.75), np.float32([1, 0.97, 0.8])])
    ramp = np.concatenate([np.interp(heat, (0, 0.4, 0.72, 1), stops[:, c]) for c in range(3)], axis=2).astype(np.float32)
    out = screen(p.base, p.color * _halo(p, p.mask, p.size) * (0.4 + 0.7 * p.gloss))
    return mix(out, ramp, p.mask)


def _backlit(p: Paint) -> np.ndarray:
    out = p.base * (1 - 0.25 * blur(p.mask, 2 * p.size))
    out = screen(out, p.color2 * _halo(p, p.mask, p.size) * (0.8 + 0.8 * p.gloss))
    face = p.color * (0.85 + 0.15 * p.gain) * (1 - 0.5 * p.depth * p.dark) + 0.35 * p.depth * p.lit
    return mix(out, np.clip(face, 0, 1), p.mask)


# --- Material und Handwerk -------------------------------------------------------------

def _laser(p: Paint) -> np.ndarray:
    fine = 0.85 + 0.3 * p.texture("grain")
    etched = mix(blur(p.base, 1.5), p.color, 0.72) * np.clip(p.gain, 0.6, 1.4) * fine
    out = mix(p.base, etched, p.mask)
    return screen(out * (1 - 0.35 * p.depth * p.dark), 0.35 * p.depth * p.lit)


def _metal(p: Paint, stops: tuple[float, ...], levels: tuple[float, ...]) -> np.ndarray:
    """Polierte, erhabene Buchstaben: spiegeln Himmel und Boden mit einer harten Horizontlinie."""
    t = np.clip(p.texture("ramp"), 0, 1)
    look = np.clip(t + 0.45 * p.slope[..., None] + 0.25 * (p.gain - 1), 0, 1)
    level = np.interp(look, stops, levels).astype(np.float32)
    face = p.color * level * np.clip(p.gain, 0.6, 1.5) + np.clip(level - 0.85, 0, 1) * 1.6 * p.gloss
    face = screen(face * (1 - 0.55 * p.depth * p.dark), 0.7 * p.depth * p.lit)
    return mix(_shadow(p, p.mask, 1.2 * p.size, 0.75), np.clip(face, 0, 1), p.mask)


def _chrome(p: Paint) -> np.ndarray:
    return _metal(p, (0, 0.42, 0.5, 0.56, 1), (1.0, 0.62, 0.16, 0.45, 1.0))


def _gold(p: Paint) -> np.ndarray:
    return _metal(p, (0, 0.4, 0.52, 0.62, 1), (1.12, 0.85, 0.48, 0.75, 1.1))


def _enamel(p: Paint) -> np.ndarray:
    out = mix(_shadow(p, p.texture("wide"), 0.4 * p.size, 0.45),
              np.clip(p.color2 * p.gain * (1 - 0.4 * p.dark) + 0.5 * p.lit, 0, 1), p.texture("wide"))
    shine = np.clip(1 - np.abs(p.texture("ramp") - 0.28) / 0.13, 0, 1) * p.texture("core")
    face = screen(p.color * (0.9 + 0.1 * p.gain), 0.55 * p.gloss * shine + 0.25 * p.depth * p.lit)
    return mix(out, face, p.mask)


def _burn(p: Paint) -> np.ndarray:
    scorch = np.clip(blur(p.mask, 0.5 * p.size) * 0.55, 0, 1) * (0.7 + 0.6 * p.texture("cloud"))
    out = p.base * (1 - np.clip(scorch, 0, 1) * (1 - np.float32([0.62, 0.42, 0.26])))
    deep = p.color * (0.7 + 0.6 * p.texture("cloud")) + 0.22 * p.base
    out = mix(out, deep, p.mask)
    return screen(out * (1 - 0.5 * p.depth * p.dark), 0.2 * p.depth * p.lit)


def _stone(p: Paint) -> np.ndarray:
    rough = 0.8 + 0.4 * p.texture("grain")
    out = mix(p.base, blur(p.base, 1.5) * p.color * 0.75 * rough, p.mask)
    out = out * (1 - np.clip(0.75 * p.depth * p.dark, 0, 0.85))
    return screen(out, 0.75 * p.depth * p.lit * rough)


def _stitch(p: Paint) -> np.ndarray:
    thread = p.texture("thread")
    face = p.color * (0.55 + 0.55 * thread) * (0.7 + 0.3 * p.gain)
    face = screen(face * (1 - 0.6 * p.depth * p.dark), 0.3 * p.depth * p.lit + 0.18 * p.gloss * thread ** 4)
    return mix(_shadow(p, p.texture("solid"), 0.35 * p.size, 0.6), face, p.mask)


def _sticker(p: Paint) -> np.ndarray:
    border = p.texture("wide")
    out = mix(_shadow(p, border, 0.5 * p.size, 0.5), p.color2 * (0.88 + 0.12 * p.gain), border * p.opacity)
    out = mix(out, p.color * (0.9 + 0.1 * p.gain), p.mask)
    return screen(out, 0.16 * p.gloss * border * np.clip(1 - np.abs(p.texture("across") * 1.5 - p.texture("ramp")), 0, 1))


def _screenprint(p: Paint) -> np.ndarray:
    ink = np.clip(p.mask * (1.12 - 0.3 * (p.texture("grain") > 0.86)), 0, 1)
    return mix(p.base, p.color * np.clip(0.35 + 0.65 * p.gain, 0, 1.4) * (0.94 + 0.1 * p.texture("cloud")), ink)


def _stamp(p: Paint) -> np.ndarray:
    patchy = np.clip(2.6 * p.texture("cloud") - 0.35, 0.12, 1) * np.where(p.texture("grain") > 0.84, 0.35, 1.0)
    rim = np.clip(p.mask - p.texture("core"), 0, 1)
    ink = np.clip(p.mask * patchy + 0.45 * rim * p.opacity, 0, 1)
    return p.base * (1 - ink * (1 - p.color))


def _chalk(p: Paint) -> np.ndarray:
    dust = np.clip((p.texture("grain") * 0.75 + p.texture("cloud") * 0.6 - 0.34) * 2.4, 0, 1)
    out = screen(p.base, p.color * 0.10 * blur(p.mask, 0.6 * p.size))
    return mix(out, p.color * np.clip(0.6 + 0.4 * p.gain, 0, 1.3), p.mask * dust)


def _spray(p: Paint) -> np.ndarray:
    soft = np.clip(1.25 * blur(p.mask, 0.12 * p.size), 0, 1)
    mist = np.clip(blur(p.mask, 0.9 * p.size), 0, 1)
    speckle = (p.texture("grain") > 0.80 - 0.30 * mist) * np.clip(1.8 * mist, 0, 1)
    paint = np.clip(np.maximum(soft, 0.75 * speckle) + 0.18 * mist, 0, 1) * p.opacity
    return mix(p.base, p.color * np.clip(0.4 + 0.6 * p.gain, 0, 1.3), paint)


def _ink(p: Paint) -> np.ndarray:
    flow = np.clip(0.62 + 0.55 * p.texture("cloud") + 0.25 * (p.mask - p.texture("core")), 0, 1)
    return p.base * (1 - p.mask * flow * (1 - p.color))


@dataclass(frozen=True)
class Technique:
    id: str
    name: str
    group: str
    hint: str
    params: tuple[str, ...]                       # welche Regler etwas bewirken
    paint: Callable[[Paint], np.ndarray] | None = None   # None: in render.py (Relief der Fläche selbst)
    labels: tuple[tuple[str, str], ...] = ()      # andere Beschriftung der Regler
    raised: bool = False                          # Relief erhaben statt vertieft
    fonts: tuple[str, ...] = ("montserrat",)      # Schriften, die dazu passen

    def label(self, param: str) -> str | None:
        return dict(self.labels).get(param)


_RELIEF = ("depth", "bevel", "light")
CLASSIC, MODERN = ("cinzel", "marcellus"), ("montserrat", "bebasneue")
CATALOG: dict[str, Technique] = {t.id: t for t in (
    Technique("plain", "Nur Schrift", "simple", "Normale Schrift ohne Effekt, folgt der Fläche",
              ("color", "opacity"), _plain, fonts=MODERN),
    Technique("outline", "Kontur", "simple", "Schrift mit andersfarbigem Rand, überall lesbar",
              ("color", "color2", "size", "opacity"), _outline, (("color2", "Konturfarbe"), ("size", "Konturbreite")), fonts=MODERN),
    Technique("shadow", "Schlagschatten", "simple", "Schwebt leicht über der Fläche",
              ("color", "size", "opacity", "light"), _shadowed, (("size", "Schattenabstand"),), fonts=MODERN),
    Technique("gradient", "Farbverlauf", "simple", "Verlauf von oben nach unten in jeder Zeile",
              ("color", "color2", "opacity"), _gradient, (("color", "Farbe oben"), ("color2", "Farbe unten")), fonts=MODERN),
    Technique("banner", "Farbbalken", "simple", "Schrift auf einem farbigen Feld",
              ("color", "color2", "opacity"), _banner, (("color2", "Balkenfarbe"), ("opacity", "Deckkraft Balken")), fonts=MODERN),
    Technique("glass", "Milchglas", "simple", "Schrift auf mattiertem, durchscheinendem Glas",
              ("color", "color2", "size", "opacity"), _glass,
              (("color2", "Glasfarbe"), ("size", "Mattierung"), ("opacity", "Tönung")), fonts=MODERN),
    Technique("neon", "Neonröhre", "light", "Leuchtende Röhre mit weißem Kern, strahlt auf die Umgebung ab",
              ("color", "size", "opacity", "gloss"), _neon, (("size", "Schein"), ("gloss", "Leuchtkraft")), fonts=("pacifico", "montserrat")),
    Technique("glow", "Neon-Glow", "light", "Flache Schrift mit farbigem Lichtschein",
              ("color", "color2", "size", "opacity", "gloss"), _glow,
              (("color2", "Lichtfarbe"), ("size", "Schein"), ("gloss", "Leuchtkraft")), fonts=("orbitron", "montserrat")),
    Technique("led", "LED-Anzeige", "light", "Punktraster auf dunkler Tafel",
              ("color", "color2", "size", "opacity", "gloss"), _led,
              (("color2", "Tafelfarbe"), ("size", "Schein"), ("gloss", "Leuchtkraft")), fonts=("montserrat", "bebasneue")),
    Technique("hologram", "Hologramm", "light", "Durchscheinend, schillernd, mit Bildzeilen",
              ("color", "color2", "size", "opacity", "gloss"), _hologram,
              (("color2", "Zweite Farbe"), ("size", "Schein"), ("gloss", "Leuchtkraft")), fonts=("orbitron", "montserrat")),
    Technique("molten", "Glühendes Metall", "light", "Innen weißglühend, außen rot",
              ("color", "size", "opacity", "gloss"), _molten, (("size", "Schein"), ("gloss", "Leuchtkraft")), fonts=("bebasneue", "cinzel")),
    Technique("backlit", "Hinterleuchtet", "light", "Buchstaben mit Licht dahinter, wie an einer Fassade",
              ("color", "color2", "size", "opacity", "gloss", *_RELIEF), _backlit,
              (("color2", "Lichtfarbe"), ("size", "Schein"), ("gloss", "Leuchtkraft")), raised=True, fonts=MODERN),
    Technique("engrave", "Gravur, blank", "material", "Rille mit Licht- und Schattenkante", ("depth", "bevel", "light"), fonts=CLASSIC),
    Technique("engrave_filled", "Gravur, gefüllt", "material", "Rille mit Lack ausgelegt",
              ("color", "opacity", "gloss", *_RELIEF), fonts=CLASSIC),
    Technique("laser", "Laser / Ätzung", "material", "Feine, matte Beschriftung auf Metall und Glas",
              ("color", "opacity", *_RELIEF), _laser, fonts=("montserrat", "marcellus")),
    Technique("chrome", "Chrom", "material", "Polierte Buchstaben mit Horizontlinie",
              ("color", "size", "opacity", "gloss", *_RELIEF), _chrome, (("size", "Schattenabstand"),), True, ("bebasneue", "montserrat")),
    Technique("gold", "Goldbuchstaben", "material", "Erhabene, polierte Goldbuchstaben",
              ("color", "size", "opacity", "gloss", *_RELIEF), _gold, (("size", "Schattenabstand"),), True, CLASSIC),
    Technique("enamel", "Emaille", "material", "Glänzender Lack mit Metallrand",
              ("color", "color2", "size", "opacity", "gloss", *_RELIEF), _enamel,
              (("color2", "Randfarbe"), ("size", "Randbreite")), True, ("montserrat", "bebasneue")),
    Technique("print", "Druck", "material", "Druckfarbe, Struktur und Licht der Fläche bleiben", ("color", "opacity"),
              fonts=("ebgaramond", "montserrat")),
    Technique("screenprint", "Siebdruck", "material", "Deckende Farbe, auch hell auf dunkel", ("color", "opacity"), _screenprint, fonts=MODERN),
    Technique("sticker", "Aufkleber", "material", "Ausgeschnitten mit Rand, leicht abgehoben",
              ("color", "color2", "size", "opacity", "gloss", "light"), _sticker,
              (("color2", "Randfarbe"), ("size", "Randbreite")), fonts=("bebasneue", "pacifico")),
    Technique("stamp", "Stempel", "material", "Ungleichmäßige Stempelfarbe", ("color", "opacity"), _stamp, fonts=("allertastencil", "bebasneue")),
    Technique("ink", "Tinte / Handschrift", "material", "Wie mit der Feder geschrieben – passt zu Schreibschriften",
              ("color", "opacity"), _ink, fonts=("caveat", "ebgaramond")),
    Technique("chalk", "Kreide", "material", "Körniger Strich mit Kreidestaub", ("color", "size", "opacity"), _chalk,
              (("size", "Staub"),), fonts=("caveat",)),
    Technique("spray", "Sprühfarbe", "material", "Weiche Kanten und Sprühnebel", ("color", "size", "opacity"), _spray,
              (("size", "Sprühnebel"),), fonts=("allertastencil", "bebasneue")),
    Technique("deboss", "Prägung, vertieft", "material", "In Karton oder Leder gedrückt, ohne Farbe", _RELIEF, fonts=("marcellus", "cinzel")),
    Technique("emboss", "Prägung, erhaben", "material", "Aus der Fläche gewölbt, ohne Farbe", _RELIEF, raised=True, fonts=CLASSIC),
    Technique("foil", "Heißfolie", "material", "Metallfolie, glänzt mit dem Licht des Frames",
              ("color", "opacity", "gloss", *_RELIEF), fonts=("marcellus", "ebgaramond")),
    Technique("burn", "Holzbrand", "material", "Eingebrannt mit versengtem Rand", ("color", "size", "opacity", *_RELIEF), _burn,
              (("size", "Versengter Rand"),), fonts=("cinzel", "caveat")),
    Technique("stone", "In Stein gemeißelt", "material", "Tiefe, raue Rille mit harten Schatten",
              ("color", "opacity", *_RELIEF), _stone, (("color", "Rillengrund"),), fonts=CLASSIC),
    Technique("stitch", "Stickerei", "material", "Glänzende Fäden, leicht erhaben",
              ("color", "size", "opacity", "gloss", *_RELIEF), _stitch, (("size", "Schattenabstand"),), True, ("montserrat", "pacifico")),
)}
TECHNIQUES: dict[str, str] = {t.id: t.name for t in CATALOG.values()}


# --- Texturen auf der Leinwand ----------------------------------------------------------

def _noise(size: tuple[int, int], grain: float, seed: int) -> np.ndarray:
    """Gleichmäßiges Rauschen 0..1 mit Korngröße ``grain`` (px)."""
    w, h = size
    small = max(2, int(math.ceil(w / grain))), max(2, int(math.ceil(h / grain)))
    values = np.random.default_rng(seed).random((small[1], small[0]), dtype=np.float32)
    return cv2.resize(values, (w, h), interpolation=cv2.INTER_LINEAR)


def textures(technique: str, layout, size: float, seed: int, animation: str) -> dict[str, np.ndarray]:  # noqa: ANN001
    """Was die Technik auf der Leinwand braucht. ``size``: Effektgröße in Leinwand-px."""
    w, h = layout.size
    mask, title = layout.mask, max(layout.title_px, 4.0)
    body = max(layout.body_px(), 4.0)
    ys, xs = np.mgrid[0:h, 0:w].astype(np.float32)
    if not np.allclose(layout.transform, np.eye(3)):      # gedreht/gekippt: Koordinaten der geraden Schrift
        inverse = np.linalg.inv(layout.transform)
        z = inverse[2, 0] * xs + inverse[2, 1] * ys + inverse[2, 2]
        z = np.where(np.abs(z) > 1e-6, z, 1e-6)
        xs, ys = ((inverse[0, 0] * xs + inverse[0, 1] * ys + inverse[0, 2]) / z,
                  (inverse[1, 0] * xs + inverse[1, 1] * ys + inverse[1, 2]) / z)
    boxes = [line.box for line in layout.lines] or [(0, 0, w, h)]
    x0, x1 = min(b[0] for b in boxes), max(b[2] for b in boxes)
    y0, y1 = boxes[0][1], boxes[-1][3]

    def solid() -> np.ndarray:
        return cv2.GaussianBlur(mask, (0, 0), 0.6)

    def wide() -> np.ndarray:
        r = max(1, int(round(size)))
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * r + 1, 2 * r + 1))
        return cv2.GaussianBlur(cv2.dilate(mask, kernel), (0, 0), 0.8)

    def core() -> np.ndarray:
        distance = cv2.distanceTransform((mask > 0.5).astype(np.uint8), cv2.DIST_L2, 5)
        local = cv2.dilate(distance, np.ones((3, 3), np.uint8), iterations=max(1, int(0.05 * title)))
        return cv2.GaussianBlur(np.clip(distance / np.maximum(local, 1.0), 0, 1), (0, 0), max(0.6, 0.008 * title)) * mask

    def ramp() -> np.ndarray:
        """0..1 über die sichtbare Höhe jeder Zeile."""
        out = np.zeros((h, w), np.float32)
        for index, (_, top, _, bottom) in enumerate(boxes):
            low = top + 0.22 * (bottom - top)
            t = (ys - low) / max(0.6 * (bottom - top), 1)
            out = t if index == 0 else np.where(ys >= (top + boxes[index - 1][3]) / 2, t, out)
        return np.clip(out, 0, 1)

    def panel() -> np.ndarray:
        pad_x, pad_y, r = 0.38 * title, 0.16 * title, 0.18 * title
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        dx = np.abs(xs - cx) - ((x1 - x0) / 2 + pad_x - r)
        dy = np.abs(ys - cy) - ((y1 - y0) / 2 + pad_y - r)
        distance = np.hypot(np.maximum(dx, 0), np.maximum(dy, 0)) + np.minimum(np.maximum(dx, dy), 0) - r
        return np.clip(0.5 - distance / 2, 0, 1)

    pitch = max(3.0, body / 10)

    def dots() -> np.ndarray:
        d = np.hypot(np.mod(xs - x0, pitch) / pitch - 0.5, np.mod(ys - y0, pitch) / pitch - 0.5)
        return np.clip((0.46 - d) * 8, 0, 1)

    def lamps() -> np.ndarray:
        average = cv2.blur(mask, (max(1, int(pitch)),) * 2)
        cx, cy = (np.floor((xs - x0) / pitch) + 0.5) * pitch + x0, (np.floor((ys - y0) / pitch) + 0.5) * pitch + y0
        t = np.float32(layout.transform)
        z = t[2, 0] * cx + t[2, 1] * cy + t[2, 2]
        on = cv2.remap(average, (t[0, 0] * cx + t[0, 1] * cy + t[0, 2]) / z,
                       (t[1, 0] * cx + t[1, 1] * cy + t[1, 2]) / z, cv2.INTER_LINEAR)
        return dots() * np.clip((on - 0.35) * 6, 0, 1)

    def thread() -> np.ndarray:
        period = max(3.0, title / 22)
        wobble = 0.6 * _noise((w, h), 4 * period, seed)
        return 0.5 + 0.5 * np.sin(2 * math.pi * ((xs + 0.35 * ys) / period + wobble))

    def order() -> np.ndarray:
        """Wann ein Punkt beim Einschreiben an der Reihe ist: Zeile für Zeile, links nach rechts."""
        out, total = np.zeros((h, w), np.float32), sum(b[2] - b[0] for b in boxes) or 1
        before = 0.0
        for index, (left, top, right, _) in enumerate(boxes):
            t = (before + np.clip(xs - left, 0, right - left)) / total
            out = t if index == 0 else np.where(ys >= (top + boxes[index - 1][3]) / 2, t, out)
            before += right - left
        return out

    makers: dict[str, Callable[[], np.ndarray]] = {
        "solid": solid, "wide": wide, "core": core, "ramp": ramp, "panel": panel, "dots": dots, "lamps": lamps,
        "thread": thread, "order": order,
        "across": lambda: np.clip((xs - x0) / max(x1 - x0, 1), 0, 1),
        "scan": lambda: ys / max(3.0, body / 7),
        "grain": lambda: _noise((w, h), max(1.5, title / 45), seed + 1),
        "cloud": lambda: 0.6 * _noise((w, h), title / 3, seed + 2) + 0.4 * _noise((w, h), title / 9, seed + 3),
    }
    needs = {"outline": ("wide",), "gradient": ("ramp",), "banner": ("panel", "solid"), "glass": ("panel", "solid"),
             "neon": ("core",), "led": ("dots", "lamps", "panel"), "hologram": ("ramp", "across", "scan"),
             "molten": ("core", "cloud"), "laser": ("grain",), "chrome": ("ramp",), "gold": ("ramp",),
             "enamel": ("wide", "core", "ramp"), "burn": ("cloud",), "stone": ("grain",), "stitch": ("thread", "solid"),
             "sticker": ("wide", "across", "ramp"), "screenprint": ("grain", "cloud"), "stamp": ("grain", "cloud", "core"),
             "chalk": ("grain", "cloud"), "spray": ("grain",), "ink": ("cloud", "core")}.get(technique, ())
    extra = {"sweep": ("across",), "write": ("order",)}.get(animation, ())
    return {name: makers[name]().astype(np.float32) for name in dict.fromkeys((*needs, *extra))}


def strength(animation: str, phase: float, seed: int) -> float:
    """Helligkeit des ganzen Effekts bei Flackern und Pulsieren, ``phase`` 0..1 im Durchlauf."""
    if animation == "pulse":
        return 0.72 + 0.28 * math.cos(2 * math.pi * phase)
    if animation == "flicker":
        rng = np.random.default_rng(seed * 7919)
        level = 1.0
        for start, length, low in zip(rng.uniform(0.02, 0.92, 7), rng.uniform(0.008, 0.03, 7), rng.uniform(0.12, 0.6, 7)):
            if start <= phase < start + length:
                level = min(level, float(low))
        return level
    return 1.0


# --- Farben und Vorschläge ---------------------------------------------------------------

def surface_colour(analysis) -> np.ndarray:  # noqa: ANN001 – SurfaceAnalysis
    return np.median(analysis.clean.reshape(-1, 3), axis=0)


def material_of(analysis, glossy: bool) -> str:  # noqa: ANN001
    hue, sat, val = colorsys.rgb_to_hsv(*(float(c) for c in surface_colour(analysis)))
    warm = 0.05 <= hue <= 0.17 and sat >= 0.3
    if glossy:
        return "warm_metal" if warm else "cool_metal"
    if 0.03 <= hue <= 0.12 and sat >= 0.35 and 0.2 <= val < 0.62:
        return "wood"
    if val < 0.4:
        return "dark"
    return "colored" if sat >= 0.5 and not warm else "light"


def _hex(rgb) -> str:  # noqa: ANN001
    return "#" + "".join(f"{int(round(float(np.clip(c, 0, 1)) * 255)):02x}" for c in rgb)


def adapted(technique: str, analysis) -> dict[str, Any]:  # noqa: ANN001 – SurfaceAnalysis
    """Startwerte der Technik, auf Farbe und Helligkeit der Fläche abgestimmt (Felder von ``Look``)."""
    rgb = surface_colour(analysis)
    hue, sat, _ = colorsys.rgb_to_hsv(*(float(c) for c in rgb))
    bright = float(rgb @ LUMA) >= 0.42
    clean = analysis.clean.reshape(-1, 3)
    lum = clean @ LUMA
    shade = clean[lum <= np.percentile(lum, 10)].mean(axis=0) * 0.25     # dunkler Ton der Fläche selbst
    ink, paper = (_hex(shade) if bright else "#f4efe4"), ("#f7f3ea" if bright else "#15120e")
    warm = sat >= 0.2 and (hue <= 0.19 or hue >= 0.92)
    light = "#12d8ff" if warm else "#ff3d9a"                             # kühl auf warm, warm auf kühl
    accent = _hex(colorsys.hsv_to_rgb((hue + 0.5) % 1, 0.75, 0.55 if bright else 0.95)) if sat >= 0.15 else "#c0392b"
    values: dict[str, dict[str, Any]] = {
        "plain": {"color": ink, "opacity": 1.0},
        "outline": {"color": ink, "color2": paper, "size": 0.05, "opacity": 1.0},
        "shadow": {"color": "#fffaf0" if not bright else ink, "size": 0.08, "opacity": 1.0},
        "gradient": {"color": accent, "color2": ink, "opacity": 1.0},
        "banner": {"color": "#f7f3ea", "color2": "#15120e" if bright else accent, "opacity": 0.85},
        "glass": {"color": "#111417", "color2": "#ffffff", "size": 0.12, "opacity": 0.9},
        "neon": {"color": light, "size": 0.35, "gloss": 0.9, "opacity": 1.0},
        "glow": {"color": "#ffffff", "color2": light, "size": 0.35, "gloss": 0.7, "opacity": 1.0},
        "led": {"color": "#ff5a1f", "color2": "#0c0d0f", "size": 0.12, "gloss": 0.6, "opacity": 1.0},
        "hologram": {"color": "#35e0ff", "color2": "#c86bff", "size": 0.3, "gloss": 0.8, "opacity": 0.9},
        "molten": {"color": "#ff4a0a", "size": 0.3, "gloss": 0.8, "opacity": 1.0},
        "backlit": {"color": "#1b1b1e", "color2": "#fff0c8" if not bright else light, "size": 0.28, "gloss": 0.8, "opacity": 1.0},
        "laser": {"color": _hex(shade * 1.6) if bright else "#e9edf0", "opacity": 0.9, "depth": 0.5},
        "chrome": {"color": "#e9eef4", "size": 0.05, "gloss": 0.7, "opacity": 1.0, "bevel": 0.035},
        "gold": {"color": "#ffd05a" if warm else "#eab63f", "size": 0.06, "gloss": 0.6, "opacity": 1.0, "bevel": 0.035},
        "enamel": {"color": "#12347d" if warm else "#a3162a", "color2": "#d9b45a", "size": 0.03, "gloss": 0.7, "opacity": 1.0},
        "print": {"color": _hex(shade * 1.2) if bright else "#0b0b0b", "opacity": 0.92},
        "screenprint": {"color": ink, "opacity": 0.95},
        "sticker": {"color": accent if bright else "#c0392b", "color2": "#fbfaf6", "size": 0.09, "opacity": 1.0},
        "stamp": {"color": "#9c1c22" if bright else "#0b0b0b", "opacity": 0.9},
        "ink": {"color": "#16244f" if bright else "#050505", "opacity": 0.95},
        "chalk": {"color": "#f6f4ec" if not bright else "#3a3a3c", "size": 0.12, "opacity": 0.95},
        "spray": {"color": accent, "size": 0.14, "opacity": 0.95},
        "foil": {"color": "#c8ccd2" if warm else "#d4af37", "opacity": 0.92},
        "burn": {"color": "#1d0d05", "size": 0.12, "opacity": 0.92, "depth": 0.7},
        "stone": {"color": "#8a8580", "opacity": 0.9, "depth": 1.0, "bevel": 0.06},
        "stitch": {"color": "#f1ece0" if not bright else accent, "size": 0.05, "gloss": 0.6, "opacity": 1.0},
        "engrave_filled": {"color": _hex(shade)},
    }
    return values.get(technique, {})
