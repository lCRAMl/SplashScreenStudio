"""MP4 als Vorlage: Frames, Zeiten und Farben lesen – ohne Transparenz, dafür klein.

Ein MP4 ist wie ein PNG-Ordner nur die Vorlage: ``qt_splash`` spielt es nicht ab, das WebP
entsteht erst beim Export. Gelesen wird mit OpenCV (FFmpeg). OpenCV rechnet die Farben immer
nach BT.601 um; HD-Videos sind aber fast immer BT.709, deshalb wird hier nachkorrigiert.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

import cv2
import numpy as np

VIDEO_SUFFIXES = frozenset({".mp4"})
MAX_BYTES = 8 * 1024**3        # alle Frames als RGBA; so viel braucht der Export in Originalgröße
FALLBACK_FPS = 30.0

T = TypeVar("T")


@dataclass(frozen=True)
class VideoInfo:
    width: int
    height: int
    frames: int                # laut Datei; genau weiß man es erst nach dem Lesen
    fps: float

    @property
    def duration_ms(self) -> int:
        return round(self.frames * 1000 / self.fps)


def is_video(media: Path) -> bool:
    return media.suffix.lower() in VIDEO_SUFFIXES and not media.is_dir()


def needs_encoding(media: Path) -> bool:
    """PNG-Ordner oder MP4: Daraus macht erst der Export das Video für qt_splash."""
    return media.is_dir() or is_video(media)


def _open(path: Path) -> cv2.VideoCapture:
    if not path.is_file():
        raise ValueError(f"Datei nicht gefunden: {path}")
    capture = cv2.VideoCapture(str(path), cv2.CAP_FFMPEG)
    if not capture.isOpened():
        raise ValueError(f"Video nicht lesbar (beschädigt oder unbekannter Codec): {path}")
    return capture


def _fps(capture: cv2.VideoCapture) -> float:
    fps = capture.get(cv2.CAP_PROP_FPS)
    return fps if 0 < fps < 1000 else FALLBACK_FPS


def video_info(path: Path) -> VideoInfo:
    """:raises ValueError: Datei fehlt oder ist nicht lesbar."""
    capture = _open(path)
    try:
        ok, frame = capture.read()          # Größe aus dem Bild: Handyvideos sind oft gedreht gespeichert
        if not ok:
            raise ValueError(f"Video enthält kein lesbares Bild: {path}")
        frames = max(1, int(capture.get(cv2.CAP_PROP_FRAME_COUNT)))
        return VideoInfo(frame.shape[1], frame.shape[0], frames, _fps(capture))
    finally:
        capture.release()


def check_length(info: VideoInfo) -> None:
    """:raises ValueError: So viele Frames passen nicht sinnvoll in den Speicher."""
    limit = MAX_BYTES // (info.width * info.height * 4)
    if info.frames > limit:
        raise ValueError(
            f"Das Video ist zu lang für einen Splash: {info.frames} Frames mit {info.width}×{info.height} px. "
            f"In dieser Größe gehen höchstens {limit} Frames (etwa {int(limit / info.fps)} s) – "
            "bitte vorher kürzen oder verkleinern."
        )


# ------------------------------------------------------------------- Farben

def _matrix_code(path: Path) -> int | None:
    """Farbmatrix aus der ``colr``-Box im MP4 (1 = BT.709, 5/6 = BT.601), None = keine Angabe."""
    with path.open("rb") as file:
        end = os.fstat(file.fileno()).st_size
        position = 0
        while position + 8 <= end:
            file.seek(position)
            head = file.read(16)
            size, kind = int.from_bytes(head[:4], "big"), head[4:8]
            if size == 1:
                size = int.from_bytes(head[8:16], "big")
            elif size == 0:
                size = end - position
            if size < 8:
                return None
            if kind == b"moov":
                file.seek(position)
                data = file.read(min(size, 64 * 1024**2))
                found = data.find(b"colrnclx")
                code = int.from_bytes(data[found + 12:found + 14], "big") if found >= 0 else 2
                return None if code == 2 else code
            position += size
    return None


def _yuv_from_rgb(kr: float, kb: float) -> np.ndarray:
    luma = np.array([kr, 1 - kr - kb, kb])
    return np.stack([luma, (np.array([0, 0, 1]) - luma) / (2 * (1 - kb)), (np.array([1, 0, 0]) - luma) / (2 * (1 - kr))])


# RGB, das OpenCV mit BT.601 aus BT.709-Daten gerechnet hat → richtiges RGB
_FIX_709 = np.linalg.inv(_yuv_from_rgb(0.2126, 0.0722)) @ _yuv_from_rgb(0.299, 0.114)


def _is_bt709(path: Path, width: int, height: int) -> bool:
    code = _matrix_code(path)
    if code is None:                        # ohne Angabe wie Videoplayer: HD ist BT.709
        return max(width, height) >= 1280 or min(width, height) >= 720
    return code == 1


# ------------------------------------------------------------------- Frames

def read_video(path: Path) -> Iterator[tuple[np.ndarray, float]]:
    """Alle Frames als RGB (h, w, 3) uint8 mit ihrem Zeitpunkt in ms, ab 0.

    :raises ValueError: Datei fehlt oder ist nicht lesbar.
    """
    capture = _open(path)
    try:
        period = 1000 / _fps(capture)
        start = previous = None
        fix = None
        while True:
            ok, frame = capture.read()
            if not ok:
                break
            stamp = capture.get(cv2.CAP_PROP_POS_MSEC)
            if start is None:
                start = stamp
                fix = _FIX_709 if _is_bt709(path, frame.shape[1], frame.shape[0]) else None
            time_ms = stamp - start
            if previous is not None and time_ms <= previous:      # Datei ohne brauchbare Zeiten
                time_ms = previous + period
            previous = time_ms
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            yield (rgb if fix is None else cv2.transform(rgb, fix)), time_ms
        if start is None:
            raise ValueError(f"Video enthält kein lesbares Bild: {path}")
    finally:
        capture.release()


def resample(frames: Iterable[tuple[T, float]], source_fps: float, fps: float) -> Iterator[tuple[int, T]]:
    """(Nummer, Frame) für gleichmäßige ``fps``; das Tempo bleibt, überzählige Frames fallen weg.

    Bei schwankender Bildrate (Handy, Bildschirmaufnahme) kommt ein lange stehender Frame mehrfach.
    """
    if round(source_fps) == fps:
        fps = source_fps                    # 29,97 als 30: kein Frame doppelt
    step, period = 1000 / fps, 1000 / source_fps
    tolerance = min(step, period) / 4       # gerundete Zeiten in der Datei
    count, held, end = 0, None, 0.0
    for index, (frame, time_ms) in enumerate(frames):
        while held is not None and count * step < time_ms - tolerance:
            yield held
            count += 1
        held, end = (index, frame), time_ms + period
    while held is not None and count * step < end - tolerance:
        yield held
        count += 1


def write_playable(path: Path, folder: Path, *, progress: Callable[[int, int], None] | None = None,
                   cancelled: Callable[[], bool] = lambda: False) -> bool:
    """Frames für die Splash-Vorschau: ein Ordner, den ``qt_splash`` abspielt. False = abgebrochen.

    Die Dateien heißen .png, enthalten aber JPEG (Qt erkennt den Inhalt): ein Vielfaches
    schneller geschrieben und gelesen, das zählt bei voller Größe und 30 Bildern pro Sekunde.
    """
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob("*.png"):
        old.unlink()
    total = video_info(path).frames
    options = [cv2.IMWRITE_JPEG_QUALITY, 95, cv2.IMWRITE_JPEG_SAMPLING_FACTOR, cv2.IMWRITE_JPEG_SAMPLING_FACTOR_444]

    def write(index: int, rgb: np.ndarray) -> None:
        data = cv2.imencode(".jpg", cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR), options)[1]
        (folder / f"{index:06d}.png").write_bytes(data.tobytes())

    with ThreadPoolExecutor(max_workers=4) as pool:
        jobs = []
        for index, (rgb, _time) in enumerate(read_video(path)):
            if cancelled():
                return False
            jobs.append(pool.submit(write, index, rgb))
            if len(jobs) > 8:
                jobs.pop(0).result()        # höchstens ein paar Frames gleichzeitig im Speicher
            if progress is not None:
                progress(index + 1, max(total, index + 1))
        for job in jobs:
            job.result()
    return True
