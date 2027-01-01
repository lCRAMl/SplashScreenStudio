"""Letzter Schritt: Video und Splash-Projekt für ein Programm in einen Ordner schreiben.

Ergebnis ist, was der AUTOBUILD braucht: ``<name>.webp`` und ``<name>.splash.json``, auf Wunsch
dazu das gerechnete Text-Overlay. Aus einem PNG-Ordner oder MP4 wird dabei das WebP encodiert. Bilder
können kleiner sein als die Vorlage – das Projekt wird passend umgerechnet. WebP fasst gleiche
aufeinanderfolgende Frames zusammen; dann bekommt das Projekt genau die übrigen Frames.
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from PIL import Image
from qt_splash import SplashProject, project_path, save_project
from qt_splash.overlay import overlay_path

from splash_studio.convert import ConversionCancelled, convert
from splash_studio.video import is_video, needs_encoding

Progress = Callable[[str, int, int], None]


@dataclass
class ExportResult:
    folder: Path
    files: list[Path] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def clean_name(name: str) -> str:
    """Dateiname ohne Endung und ohne verbotene Zeichen. :raises ValueError: leer."""
    name = name.strip()
    for suffix in (".webp", ".mp4", ".splash.json"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)]
    name = "".join("_" if c in '<>:"/\\|?*' else c for c in name).strip(" .")
    if not name:
        raise ValueError("Name für die Dateien fehlt")
    return name


def video_target(media: Path, folder: Path, name: str) -> Path:
    return folder / f"{clean_name(name)}{'.webp' if needs_encoding(media) else media.suffix.lower()}"


def _same_path(a: Path, b: Path) -> bool:
    return os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


def targets(media: Path, folder: Path, name: str, *, project: bool = True, overlay: bool = False) -> list[Path]:
    """Dateien, die der Export schreibt.

    :raises ValueError: Das Projekt würde das der Vorlage überschreiben (MP4 im selben Ordner).
    """
    video = video_target(media, folder, name)
    files = [video]
    if project:
        if is_video(media) and _same_path(project_path(video), project_path(media)):
            raise ValueError("Neben dem MP4 bitte einen anderen Namen nehmen, sonst wird dessen Projekt überschrieben")
        files.append(project_path(video))
    if overlay:
        meta = overlay_path(video)
        files += [video.with_name(video.stem + ".overlay.webp"), meta]
    return files


def kept_frames(video: Path, total: int, delay_ms: int) -> list[int]:
    """Für jeden Frame im WebP die Nummer des ersten Quell-Frames, aus dem er entstanden ist."""
    with Image.open(video) as image:
        count = getattr(image, "n_frames", 1)
        if count == total:
            return list(range(total))
        first, position = [], 0
        for index in range(count):
            image.seek(index)
            image.load()
            first.append(position)
            position += max(1, round(image.info.get("duration", delay_ms) / delay_ms))
    if position != total:
        raise ValueError(f"Das Video hat {count} Frames, die Vorlage {total} – das Projekt passt nicht mehr dazu")
    return first


def fitted_project(project: SplashProject, video: Path, size: tuple[int, int], frames: list[int]) -> SplashProject:
    """Projekt für ein kleineres Video und/oder weniger Frames. Ecken sind relativ, die Brennweite nicht."""
    def new_index(old: int) -> int:
        return max(i for i, first in enumerate(frames) if first <= old)

    surface = project.surface

    def corners(old: int, quad):  # noqa: ANN001, ANN202 – fällt der Frame weg, gilt die Lage im übrigen
        kept = frames[new_index(old)]
        return quad if kept == old else surface.quads[kept]

    surface = replace(surface, frame_count=len(frames), quads=tuple(surface.quads[i] for i in frames),
                      keyframes={new_index(k): corners(k, q) for k, q in surface.keyframes.items()})
    sections = dict(project.sections)
    shape = dict(sections.get("shape") or {})
    if shape:
        if shape.get("focal"):
            shape["focal"] = shape["focal"] * size[0] / project.source_size[0]
        if shape.get("bow"):
            shape["bow"] = [[f, b] for f, b in {new_index(int(f)): b for f, b in shape["bow"]}.items()]
        sections["shape"] = shape
    return replace(project, media=video.name, source_size=size, surface=surface, sections=sections)


def export(
    media: Path,
    project: SplashProject | None,
    folder: Path,
    name: str,
    options: dict,
    *,
    overlay_content=None,  # noqa: ANN001 – TextContent
    log: Callable[[str], None] = lambda _text: None,
    progress: Progress | None = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> ExportResult:
    """``project=None``: nur das Video. ``overlay_content``: zusätzlich das Overlay mit diesem Text rechnen.

    :raises ConversionCancelled: abgebrochen – die Ziel-Dateien sind dann unverändert oder vollständig.
    """
    report = progress or (lambda _stage, _done, _total: None)
    targets(media, folder, name, project=project is not None)     # prüft den Namen, bevor etwas geschrieben wird
    folder.mkdir(parents=True, exist_ok=True)
    video = video_target(media, folder, name)
    result = ExportResult(folder)
    if needs_encoding(media):
        stages = {"loading": "PNGs laden" if media.is_dir() else "Video laden", "encoding": "Video encodieren"}
        chosen = convert(str(media), str(video), **options, log=log, should_cancel=cancelled,
                         progress=lambda phase, done, total: report(stages.get(phase, "Video fertig"), done, total))
    elif media != video and not (video.exists() and media.samefile(video)):
        report("Video kopieren", 0, 1)
        partial = video.with_name(video.name + ".tmp")
        shutil.copy2(media, partial)
        partial.replace(video)
    else:
        result.notes.append("Das Video liegt schon am Ziel und bleibt, wie es ist.")
    result.files.append(video)
    if project is None:
        return result

    if needs_encoding(media):
        with Image.open(video) as image:
            size = image.size
        if max(chosen) >= project.frame_count:
            raise ValueError(f"Die Vorlage hat mehr Frames als das Projekt ({project.frame_count}) – bitte neu öffnen")
        kept = kept_frames(video, len(chosen), int(round(1000 / options["fps"])))
        frames = [chosen[i] for i in kept]
        dropped = project.frame_count - len(set(chosen))
        if dropped:
            result.notes.append(f"{dropped} Frames entfallen durch {options['fps']} Bilder pro Sekunde, "
                                "das Projekt ist angepasst.")
        if len(kept) < len(chosen):
            result.notes.append(f"{len(chosen) - len(kept)} gleiche Frames hat WebP zusammengefasst, "
                                "das Projekt ist angepasst.")
        project = fitted_project(project, video, size, frames)
    else:
        project = replace(project, media=video.name)
    target = project_path(video)
    save_project(project, target)
    result.files.append(target)
    font = str((project.sections.get("text") or {}).get("font", ""))
    if Path(font).suffix:
        result.notes.append(f"Eigene Schrift: Der Build liest sie von {font} – Datei dort liegen lassen.")

    if overlay_content is not None:
        from splash_studio.bake.overlay import bake_overlay

        def baking(stage: str, done: int, total: int) -> None:
            if cancelled():
                raise ConversionCancelled
            report(f"Text rechnen: {stage}", done, total)

        baked = bake_overlay(target, overlay_content, folder, media=video, progress=baking)
        result.files += [baked.overlay, baked.metadata]
    return result
