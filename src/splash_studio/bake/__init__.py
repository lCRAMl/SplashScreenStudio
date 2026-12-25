"""Text auf eine Fläche im Video rechnen (Gravur, Druck, Prägung, Folie).

Braucht numpy, OpenCV und Pillow (Abhängigkeiten von SplashScreenStudio). Der
Splash zur Laufzeit (``qt_splash``) braucht davon nichts: Er legt nur das hier
gerechnete Overlay über das Video.

Ablauf::

    crops = surface_crops(video, project)            # nur der Ausschnitt um die Fläche
    analysis = analyse(crops)                         # Licht, Schärfe, Rauschen …
    spec, look = suggested_settings(suggest(analysis))   # oder aus dem Projekt
    renderer = SurfaceRenderer(analysis, TextContent("App", "v1.0"), spec, look)
    for crop in crops:
        frame = renderer.render(crop)                 # fertige Pixel + Link-Fläche

Vorschau ohne GUI: ``python -m splash_studio.bake.preview <projekt>.splash.json``.
"""

from __future__ import annotations

try:
    import cv2  # noqa: F401
    import numpy  # noqa: F401
    import PIL  # noqa: F401
except ImportError as exc:  # pragma: no cover – nur ohne Extra
    raise ImportError(
        f"splash_studio.bake braucht numpy, OpenCV und Pillow: pip install numpy opencv-python Pillow ({exc.name} fehlt)"
    ) from exc

from .analysis import SurfaceAnalysis, Suggestions, analyse, free_area, suggest
from .fonts import FONTS, FontFace, load_font
from .frames import BakeError, FrameCrop, read_frames, surface_crops
from .render import TECHNIQUES, Look, RenderedFrame, SurfaceRenderer
from .settings import look, shape, suggested_settings, text_spec, with_settings
from .surface import SurfaceShape, SurfaceWarp, estimate_focal
from .text import TextContent, TextLayout, TextSpec, layout_text

__all__ = [
    "FONTS",
    "BakeError",
    "FontFace",
    "FrameCrop",
    "Look",
    "RenderedFrame",
    "Suggestions",
    "SurfaceAnalysis",
    "SurfaceRenderer",
    "SurfaceShape",
    "SurfaceWarp",
    "TECHNIQUES",
    "TextContent",
    "TextLayout",
    "TextSpec",
    "analyse",
    "estimate_focal",
    "free_area",
    "layout_text",
    "load_font",
    "look",
    "read_frames",
    "shape",
    "suggest",
    "suggested_settings",
    "surface_crops",
    "text_spec",
    "with_settings",
]
