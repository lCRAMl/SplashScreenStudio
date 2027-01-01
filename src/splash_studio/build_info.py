"""Version des laufenden Programms und Pfade, die in der EXE anders sind.

``AUTOBUILD.py`` schreibt die Werte bei jedem Build nach ``build_version.py``. Aus dem
Quellcode gestartet zählt die Datei nicht: Sie beschreibt den letzten Build, nicht den Stand.
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

from . import __version__

APP_NAME = "SplashScreenStudio"
ICON_FILE = Path(__file__).parent / "resources" / "splash_studio.ico"


@dataclass(frozen=True)
class BuildInfo:
    version: str            # z. B. "v0.1.0-12-g1ad09ab"
    build_time: str = ""    # leer ohne Build
    commit: str = ""
    commit_url: str = ""


def is_frozen() -> bool:
    """True in der EXE von PyInstaller."""
    return bool(getattr(sys, "frozen", False))


def load_build_info() -> BuildInfo:
    if is_frozen():
        try:
            from . import build_version as built
        except ImportError:
            pass
        else:
            return BuildInfo(built.VERSION, built.BUILD_TIME, built.COMMIT, built.COMMIT_URL)
    return BuildInfo(f"v{__version__} dev")


def program_dir() -> Path:
    """Ordner der EXE, im Quellcode der Projektordner."""
    return Path(sys.executable).parent if is_frozen() else Path(__file__).parents[2]
