"""Letzter Schritt: Video und Splash-Projekt für ein Programm in einen Ordner schreiben.

Ergebnis ist, was der AUTOBUILD braucht: ``<name>.webp`` und ``<name>.splash.json``, auf Wunsch
dazu das gerechnete Text-Overlay. Aus einem PNG-Ordner wird dabei das WebP encodiert. Bilder
können kleiner sein als die Vorlage – das Projekt wird passend umgerechnet. WebP fasst gleiche
aufeinanderfolgende Frames zusammen; dann bekommt das Projekt genau die übrigen Frames.
"""

from __future__ import annotations

import shutil
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

from PIL import Image
from qt_splash import SplashProject, project_path, save_project
from qt_splash.overlay import overlay_path

from splash_studio.convert import ConversionCancelled, convert

Progress = Callable[[str, int, int], None]


@dataclass
class ExportResult:
    folder: Path
    files: list[Path] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def clean_name(name: str) -> str:
    """Dateiname ohne Endung und ohne verbotene Zeichen. :raises ValueError: leer."""
    name = name.strip()
    for suffix in (".webp", ".splash.json"):
        if name.lower().endswith(suffix):
            name = name[: -len(suffix)]
    name = "".join("_" if c in '<>:"/\\|?*' else c for c in name).strip(" .")
    if not name:
        raise ValueError("Name für die Dateien fehlt")
    return name


def video_target(media: Path, folder: Path, name: str) -> Path:
    return folder / f"{clean_name(name)}{'.webp' if media.is_dir() else media.suffix.lower()}"


def targets(media: Path, folder: Path, name: str, *, project: bool = True, overlay: bool = False) -> list[Path]:
    """Dateien, die der Export schreibt."""
    video = video_target(media, folder, name)
    files = [video]
    if project:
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
    surface = replace(surface, frame_count=len(frames), quads=tuple(surface.quads[i] for i in frames),
                      keyframes={new_index(k): q for k, q in surface.keyframes.items()})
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
    folder.mkdir(parents=True, exist_ok=True)
    video = video_target(media, folder, name)
    result = ExportResult(folder)
    if media.is_dir():
        stages = {"loading": "PNGs laden", "encoding": "Video encodieren"}
        convert(str(media), str(video), **options, log=log, should_cancel=cancelled,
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

    if media.is_dir():
        with Image.open(video) as image:
            size = image.size
        frames = kept_frames(video, project.frame_count, int(round(1000 / options["fps"])))
        if len(frames) < project.frame_count:
            result.notes.append(f"{project.frame_count - len(frames)} gleiche Frames hat WebP zusammengefasst, "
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
