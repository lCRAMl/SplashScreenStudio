"""Was sich das Studio zwischen zwei Starts merkt.

INI-Datei im Benutzerprofil (``%APPDATA%\\SplashScreenStudio\\SplashScreenStudio.ini``):
Ordner der Bibliothek, Optionen und zuletzt benutzte Ordner des Converters,
Fenstergröße und Aufteilung. Die Einstellungen des Splash (SplashConfig) und
der Fläche gehören ins Splash-Projekt bzw. werden als Config-Code kopiert.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PyQt6.QtCore import QByteArray, QSettings

ORGANIZATION = "SplashScreenStudio"
APPLICATION = "SplashScreenStudio"

#: Optionen des Converters mit Standardwerten (siehe splash_studio.convert)
CONVERTER_DEFAULTS: dict[str, Any] = {
    "fps": 30,
    "quality": 80,
    "lossless": True,
    "method": 6,
    "loop": 0,
    "max_size": 0,           # längste Seite in px, 0 = Originalgröße
}


class StudioSettings:
    def __init__(self, store: QSettings | None = None) -> None:
        self._store = store or QSettings(
            QSettings.Format.IniFormat, QSettings.Scope.UserScope, ORGANIZATION, APPLICATION
        )

    # -- Bibliothek ---------------------------------------------------------------

    def library_folders(self) -> list[Path]:
        raw = self._store.value("library/folders", [])
        if isinstance(raw, str):              # QSettings liefert eine einzelne Zeile als str
            raw = [raw]
        return [Path(p) for p in raw or [] if p]

    def set_library_folders(self, folders: list[Path]) -> None:
        self._store.setValue("library/folders", [str(p) for p in folders])

    # -- Converter ----------------------------------------------------------------

    def converter_options(self) -> dict[str, Any]:
        options = {}
        for key, default in CONVERTER_DEFAULTS.items():
            value = self._store.value(f"converter/{key}", default)
            if isinstance(default, bool):
                value = value if isinstance(value, bool) else str(value).lower() in ("true", "1", "yes")
            else:
                try:
                    value = type(default)(value)
                except (TypeError, ValueError):
                    value = default
            options[key] = value
        return options

    def set_converter_options(self, options: dict[str, Any]) -> None:
        for key in CONVERTER_DEFAULTS:
            if key in options:
                self._store.setValue(f"converter/{key}", options[key])

    def last_dir(self, name: str) -> str:
        return str(self._store.value(f"dirs/{name}", "") or "")

    def set_last_dir(self, name: str, folder: str | Path) -> None:
        self._store.setValue(f"dirs/{name}", str(folder))

    # -- Fenster ------------------------------------------------------------------

    def blob(self, name: str) -> QByteArray | None:
        value = self._store.value(f"window/{name}")
        return value if isinstance(value, QByteArray) and not value.isEmpty() else None

    def set_blob(self, name: str, value: QByteArray) -> None:
        self._store.setValue(f"window/{name}", value)

    def sync(self) -> None:
        self._store.sync()
