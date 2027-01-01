"""PNG-Sequenz (mit Alpha-Kanal) oder MP4 → ein animiertes WebP.

Behält die Transparenz, auf Wunsch verkleinert (längste Seite), mit Fortschritt
pro encodiertem Frame, Restzeit und Abbrechen. ``ConvertPanel`` ist die
Oberfläche dafür – im eigenen Fenster (``splash-convert``) und als Schritt
„Video“ im Studio.
"""

from __future__ import annotations

import io
import math
import os
import queue
import re
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from PIL import Image
from PyQt6.QtCore import QThread, QTimer, Qt, pyqtSignal as Signal
from PyQt6.QtGui import QCloseEvent
from PyQt6.QtWidgets import (
    QApplication,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QVBoxLayout,
    QWidget,
)

from . import webp
from .gui import controls
from .gui.settings import CONVERTER_DEFAULTS, StudioSettings
from .video import check_length, is_video, read_video, resample, video_info

# ───────────── Standardwerte ────────────────────────────────────────────────
FPS         = CONVERTER_DEFAULTS["fps"]        # Wiedergabe-FPS  (Frame-Delay = 1000/FPS ms)
QUALITY     = CONVERTER_DEFAULTS["quality"]    # 0–100  (85–92 ist meist optisch verlustfrei)
LOSSLESS    = CONVERTER_DEFAULTS["lossless"]   # True = verlustfrei (größer, aber pixelgenau)
METHOD      = CONVERTER_DEFAULTS["method"]     # 0–6  (6 = etwa 5 % kleiner als 4, aber oft 20-mal langsamer)
LOOP        = CONVERTER_DEFAULTS["loop"]       # 0 = Endlosschleife
MAX_SIZE    = CONVERTER_DEFAULTS["max_size"]   # längste Seite in px, 0 = Originalgröße
# ──────────────────────────────────────────────────────────────────────────────

ETA_WINDOW      = 40   # Restzeit aus der mittleren Dauer der letzten N Frames
# Restzeit erst nach einer vollen Keyframe-Periode zeigen (Pillow lossless: kmin 9,
# kmax 17). Davor encodiert WebP nur „billige“ Frames, gemessen lag die Schätzung
# dann bis zu 30 % zu niedrig; ab Frame 18 innerhalb von etwa ±7 %.
ETA_MIN_FRAMES  = 18
REFRESH_MS      = 500  # Anzeige zwischen zwei Frames weiterzählen
CHUNK_LOSSY     = 8    # Frames je Stück beim gleichzeitigen Encodieren
CHUNK_LOSSLESS  = 16
LOG_STEPS       = 10   # Fortschritt beim Encodieren alle 10 % ins Log


class ConversionCancelled(Exception):
    """convert() wurde über should_cancel abgebrochen."""


def _natural_sort_key(p: Path) -> list:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", p.name)]


def scaled_size(size: tuple[int, int], max_size: int) -> tuple[int, int]:
    """Größe mit höchstens ``max_size`` px an der längsten Seite (0 = unverändert)."""
    width, height = size
    if max_size <= 0 or max(width, height) <= max_size:
        return width, height
    scale = max_size / max(width, height)
    return max(1, round(width * scale)), max(1, round(height * scale))


def _load_frame(path: Path, max_size: int = 0) -> Image.Image:
    return _scaled(Image.open(path).convert("RGBA"), max_size)


def _scaled(image: Image.Image, max_size: int) -> Image.Image:
    target = scaled_size(image.size, max_size)
    if target != image.size:
        # vormultipliziert verkleinern: an transparenten Kanten keine Farbsäume
        image = image.convert("RGBa").resize(target, Image.Resampling.LANCZOS).convert("RGBA")
    return image


def _worker_count() -> int:
    return os.cpu_count() or 4


def _encoder_count() -> int:
    """Zwei Kerne bleiben frei, damit Studio und Rechner bedienbar sind."""
    return max(1, _worker_count() - 2)


def format_duration(seconds: float) -> str:
    """Sekunden als m:ss bzw. h:mm:ss (abgerundet)."""
    total = max(0, int(seconds))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def _decimal(value: float, digits: int = 2) -> str:
    """Zahl mit deutschem Dezimalkomma."""
    return f"{value:.{digits}f}".replace(".", ",")


def _short_seconds(seconds: float) -> str:
    """Kurze Dauer: unter einer Minute mit Zehntelsekunden, sonst m:ss."""
    if seconds < 60:
        return f"{_decimal(max(0.0, seconds), 1)} s"
    return format_duration(seconds)


def _speed_text(seconds_per_frame: float) -> str:
    frames_per_second = 1 / seconds_per_frame if seconds_per_frame > 0 else 0.0
    return f"{_decimal(seconds_per_frame)} s/Frame · {_decimal(frames_per_second)} Frames/s"


def _clock_after(seconds: float) -> str:
    """Uhrzeit in `seconds` Sekunden, mit Datum falls nicht mehr heute."""
    now = datetime.now()
    end = now + timedelta(seconds=seconds)
    if end.date() != now.date():
        return end.strftime("%d.%m. %H:%M:%S")
    return end.strftime("%H:%M:%S")


class EtaEstimator:
    """Schätzt die Restzeit aus den Zeitpunkten, zu denen Frames fertig wurden.

    Grundlage ist die mittlere Dauer der letzten `window` Frames. Das gleicht den
    Rhythmus des WebP-Encoders aus (zwischen zwei Keyframes werden einige Frames
    doppelt encodiert und dauern länger) und passt sich trotzdem an, wenn spätere
    Frames aufwendiger sind als die ersten.
    """

    def __init__(
        self,
        total: int,
        start: float,
        window: int = ETA_WINDOW,
        min_frames: int = ETA_MIN_FRAMES,
    ) -> None:
        self.total = total
        self.start = start
        self.done = 0
        self.min_frames = min(min_frames, total)
        self._stamps: deque[tuple[int, float]] = deque([(0, start)], maxlen=window + 1)

    def update(self, done: int, now: float) -> None:
        if done > self.done:
            self.done = done
            self._stamps.append((done, now))

    @property
    def last_update(self) -> float:
        """Zeitpunkt, zu dem zuletzt ein Frame fertig wurde (bzw. Start)."""
        return self._stamps[-1][1]

    @property
    def window_frames(self) -> int:
        """Über wie viele Frames seconds_per_frame() gemittelt ist."""
        return self._stamps[-1][0] - self._stamps[0][0]

    def frames_until_estimate(self) -> int:
        return max(0, self.min_frames - self.done)

    def seconds_per_frame(self) -> float | None:
        """Mittlere Dauer pro Frame im gleitenden Fenster."""
        first_done, first_time = self._stamps[0]
        last_done, last_time = self._stamps[-1]
        if last_done == first_done:
            return None
        return (last_time - first_time) / (last_done - first_done)

    def average_seconds_per_frame(self) -> float | None:
        """Mittlere Dauer pro Frame seit Beginn."""
        if self.done == 0:
            return None
        return (self.last_update - self.start) / self.done

    def last_frame_seconds(self) -> float | None:
        """Dauer des zuletzt fertig gewordenen Frames."""
        if len(self._stamps) < 2:
            return None
        (done_before, time_before), (done_last, time_last) = self._stamps[-2], self._stamps[-1]
        return (time_last - time_before) / (done_last - done_before)

    def remaining(self, now: float) -> float | None:
        """Restzeit in Sekunden, None solange noch zu wenige Frames fertig sind.

        Zwischen zwei Frames zählt sie weiter herunter; dauert der laufende Frame
        länger als üblich, bleibt sie bei der Zeit für die übrigen Frames stehen.
        """
        left = self.total - self.done
        if left <= 0:
            return 0.0
        per_frame = self.seconds_per_frame()
        if per_frame is None or self.done < self.min_frames:
            return None
        since_last = now - self.last_update
        return per_frame * (left - 1) + max(0.0, per_frame - since_last)


def _encode_log_line(eta: EtaEstimator, now: float) -> str:
    width = len(str(eta.total))
    percent = eta.done * 100 // max(eta.total, 1)
    parts = [
        f"  Encodiert {eta.done:>{width}}/{eta.total} Frames ({percent:3d} %)",
        f"vergangen {format_duration(now - eta.start)}",
    ]
    per_frame = eta.seconds_per_frame()
    if per_frame is not None:
        parts.append(_speed_text(per_frame))
    remaining = eta.remaining(now)
    if remaining is not None and eta.done < eta.total:
        parts.append(f"noch ~{format_duration(math.ceil(remaining))}")
        parts.append(f"fertig ca. {_clock_after(remaining)}")
    return " · ".join(parts)


def _hook_frame_seek(frames: Sequence[Image.Image], on_frame: Callable[[int], None]) -> None:
    """Ruft on_frame(index) auf, sobald Pillow einen Frame an den WebP-Encoder gibt.

    Pillow ruft beim Speichern einer Animation vor jedem Frame dessen seek() auf
    und encodiert ihn gleich danach (geprüft mit Pillow 12.1, abgesichert durch
    tests/test_convert_png_sequence_to_webp.py). Der Aufruf für Frame i bedeutet:
    Frames 0 … i-1 sind fertig encodiert. Ruft eine spätere Pillow-Version seek()
    nicht mehr auf, bleibt nur der Balken stehen, die Konvertierung läuft normal.
    """
    for index, frame in enumerate(frames):
        original_seek = frame.seek

        def seek(idx: int, _index: int = index, _original=original_seek) -> None:
            on_frame(_index)
            _original(idx)

        frame.seek = seek  # type: ignore[method-assign]


def _unhook_frame_seek(frames: Sequence[Image.Image]) -> None:
    # Hook wieder entfernen: er verweist auf den Frame selbst (Zyklus), so wird
    # der Speicher der Frames sofort frei statt erst beim nächsten GC-Lauf.
    for frame in frames:
        frame.__dict__.pop("seek", None)


def _load_pngs(folder: Path, max_size: int, _fps: int, log, progress, check_cancel):  # noqa: ANN001, ANN202
    """(Frames, Nummern der Quell-Frames, Originalgröße, Quelldateien) aus einem PNG-Ordner."""
    if not folder.is_dir():
        raise FileNotFoundError(f"Ordner nicht gefunden: {folder}")

    files = sorted(folder.glob("*.png"), key=_natural_sort_key)
    if not files:
        raise FileNotFoundError(f"Keine PNG-Dateien in: {folder}")

    total = len(files)
    workers = _worker_count()
    log(f"Lade {total} Frames aus {folder} (parallel, {workers} Threads) …")

    results: dict[int, Image.Image] = {}
    done = 0
    if progress:
        progress("loading", 0, total)

    with ThreadPoolExecutor(max_workers=workers) as executor:
        future_to_index = {executor.submit(_load_frame, f, max_size): i for i, f in enumerate(files)}
        try:
            for future in as_completed(future_to_index):
                index = future_to_index[future]
                results[index] = future.result()
                done += 1
                if progress:
                    progress("loading", done, total)
                check_cancel()
        except BaseException:
            # Noch nicht gestartete Ladevorgänge verwerfen statt sie abzuwarten
            executor.shutdown(wait=False, cancel_futures=True)
            raise

    frames = [results[i] for i in range(total)]
    with Image.open(files[0]) as first:
        original = first.size
    return frames, list(range(total)), original, files


def _load_video(path: Path, max_size: int, fps: int, log, progress, check_cancel):  # noqa: ANN001, ANN202
    """Wie ``_load_pngs`` für ein MP4, umgerechnet auf ``fps``."""
    info = video_info(path)
    check_length(info)
    log(f"Lade {path.name}: {info.frames} Frames mit {_decimal(info.fps)} Bildern pro Sekunde …")

    def source():  # noqa: ANN202
        for index, item in enumerate(read_video(path)):
            check_cancel()
            if progress:
                progress("loading", index + 1, max(info.frames, index + 1))
            yield item

    if progress:
        progress("loading", 0, info.frames)
    frames, chosen = [], []
    for index, rgb in resample(source(), info.fps, fps):
        frames.append(_scaled(Image.fromarray(rgb).convert("RGBA"), max_size))
        chosen.append(index)
    return frames, chosen, (info.width, info.height), [path]


def _chunk_ranges(total: int, lossless: bool) -> list[tuple[int, int]]:
    """Stücke zum gleichzeitigen Encodieren.

    WebP setzt ohnehin regelmäßig vollständige Bilder (verlustfrei seltener), deshalb wird die
    Datei bei dieser Länge kaum größer. Feste Länge: gleiches Ergebnis auf jedem Rechner.
    """
    length = CHUNK_LOSSLESS if lossless else CHUNK_LOSSY
    return [(start, min(start + length, total)) for start in range(0, total, length)]


def _encode_chunk(frames: list[Image.Image], options: dict, loop: int, on_done: Callable[[], None],
                  stop: threading.Event) -> bytes:
    """Ein Stück als eigenes WebP; ``on_done()`` nach jedem fertigen Frame (aus diesem Thread)."""
    done = 0

    def on_frame(index: int) -> None:
        nonlocal done
        if stop.is_set():
            raise ConversionCancelled
        while done < index:                 # Pillows abschließendes seek() auf Frame 0 zählt nicht
            done += 1
            on_done()

    if stop.is_set():
        raise ConversionCancelled
    buffer = io.BytesIO()
    _hook_frame_seek(frames, on_frame)
    try:
        frames[0].save(buffer, format="WEBP", save_all=True, append_images=frames[1:], loop=loop,
                       allow_mixed=False, **options)
    finally:
        _unhook_frame_seek(frames)
    while done < len(frames):
        done += 1
        on_done()
    return buffer.getvalue()


def _first_frame(part: list[bytes], frames: list[Image.Image], start: int, options: dict) -> bytes:
    """Erster Frame eines Stücks, so dass vom Bild davor nichts stehen bleibt.

    Der Encoder lässt durchsichtige Ränder weg, weil er von einer leeren Fläche ausgeht. Hatte der
    Frame davor dort noch etwas, wird dieses eine Bild in voller Größe encodiert.
    """
    alpha = np.array(frames[start - 1].getchannel("A"))
    left, top, right, bottom = webp.frame_box(part[0])
    alpha[top:bottom, left:right] = 0
    if not alpha.any():
        return webp.without_blending(part[0])
    buffer = io.BytesIO()
    still = {key: value for key, value in options.items() if key != "duration"}
    frames[start].save(buffer, format="WEBP", **still)
    return webp.still_frame(buffer.getvalue(), frames[start].size, webp.frame_duration(part[0]),
                            dispose=webp.disposes(part[0]))


def _encode(frames: list[Image.Image], options: dict, loop: int, on_frame: Callable[[], None],
            check_cancel: Callable[[], None]) -> bytes:
    """Alle Frames als animiertes WebP, auf mehreren Kernen. Die Rückrufe laufen im aufrufenden Thread."""
    ranges = _chunk_ranges(len(frames), options["lossless"])
    stop = threading.Event()
    finished: queue.SimpleQueue[None] = queue.SimpleQueue()

    with ThreadPoolExecutor(max_workers=min(_encoder_count(), len(ranges))) as pool:
        jobs = [pool.submit(_encode_chunk, frames[a:b], options, loop, lambda: finished.put(None), stop)
                for a, b in ranges]
        try:
            left = len(frames)
            while left:
                try:
                    finished.get(timeout=0.1)
                except queue.Empty:
                    for job in jobs:        # Fehler sofort melden, nicht erst nach allen Stücken
                        if job.done():
                            job.result()
                    check_cancel()
                    continue
                left -= 1
                on_frame()
            parts = [job.result() for job in jobs]
            if len(parts) == 1:
                return parts[0]

            def prepared(index: int) -> list[bytes]:
                (start, end), data = ranges[index], parts[index]
                part = webp.animation_frames(data)
                if not part:                # lauter gleiche Frames: Der Encoder macht daraus ein Standbild
                    return [webp.still_frame(data, frames[0].size, (end - start) * options["duration"])]
                return [_first_frame(part, frames, start, options), *part[1:]] if start else part

            animation = [frame for part in pool.map(prepared, range(len(parts))) for frame in part]
        except BaseException:
            stop.set()
            pool.shutdown(wait=False, cancel_futures=True)
            raise
    return webp.assemble(animation, frames[0].size, alpha=any(map(webp.has_alpha, parts)), loop=loop)


def convert(
    src_folder: str,
    dst_file: str,
    fps: int = FPS,
    quality: int = QUALITY,
    lossless: bool = LOSSLESS,
    method: int = METHOD,
    loop: int = LOOP,
    log: Callable[[str], None] = print,
    progress: Callable[[str, int, int], None] | None = None,
    should_cancel: Callable[[], bool] | None = None,
    max_size: int = MAX_SIZE,
) -> list[int]:
    """PNG-Ordner oder MP4 → WebP. Liefert für jeden Frame die Nummer des Quell-Frames.

    Bei einem MP4 bleibt das Tempo gleich: Weniger ``fps`` lässt Frames weg.
    ``max_size``: längste Seite in px; größere Frames werden beim Laden verkleinert (0 = Original).

    progress(phase, current, total) wird optional aufgerufen:
    phase="loading"  → current/total = geladene/gesamte Frames
    phase="encoding" → current/total = encodierte/gesamte Frames
    phase="done"     → current=total=1

    should_cancel() wird nach jedem geladenen und jedem encodierten Frame abgefragt.
    Liefert es True, bricht convert() mit ConversionCancelled ab. Geschrieben wird
    zuerst in eine Temp-Datei neben dem Ziel; die Ziel-Datei wird erst ersetzt, wenn
    das WebP komplett ist, und bleibt bei Abbruch oder Fehler unverändert.
    """

    def check_cancel() -> None:
        if should_cancel is not None and should_cancel():
            raise ConversionCancelled

    run_start = time.monotonic()
    source = Path(src_folder)
    load = _load_video if is_video(source) else _load_pngs
    frames, chosen, original, files = load(source, max_size, fps, log, progress, check_cancel)
    total = len(frames)

    load_seconds = time.monotonic() - run_start
    width, height = frames[0].size
    ram_mb = sum(f.width * f.height * 4 for f in frames) / 1024 / 1024
    resized = f" (verkleinert von {original[0]}×{original[1]})" if original != (width, height) else ""
    log(
        f"{total} Frames geladen in {_short_seconds(load_seconds)} · "
        f"{width}×{height} px{resized} · ca. {ram_mb:.0f} MB im RAM"
    )

    duration_ms = int(round(1000 / fps))
    dst = Path(dst_file)
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".tmp")

    mode = "lossless" if lossless else f"quality={quality}"
    loop_text = "endlos" if loop == 0 else str(loop)
    log(
        f"Encodiere → {dst}  ({mode}, method={method}, fps={fps} "
        f"= {duration_ms} ms/Frame, loop={loop_text})"
    )
    threads = min(_encoder_count(), len(_chunk_ranges(total, lossless)))
    log(f"  auf {threads} Kernen gleichzeitig" if threads > 1 else "  auf einem Kern (zu wenige Frames zum Aufteilen)")
    log(f"  Zwischendatei: {tmp.name}, ersetzt die Ziel-Datei erst wenn alles fertig ist")

    encode_eta = EtaEstimator(total, time.monotonic())
    log_every = max(1, total // LOG_STEPS)
    encoded = 0

    def on_frame() -> None:
        nonlocal encoded
        encoded += 1
        if encoded < total:                 # der letzte zählt erst, wenn die Datei fertig ist
            now = time.monotonic()
            encode_eta.update(encoded, now)
            if progress:
                progress("encoding", encoded, total)
            if encoded % log_every == 0:
                log(_encode_log_line(encode_eta, now))
        check_cancel()

    if progress:
        progress("encoding", 0, total)
    options = {"duration": duration_ms, "quality": quality, "lossless": lossless, "method": method}
    try:
        tmp.write_bytes(_encode(frames, options, loop, on_frame, check_cancel))
        os.replace(tmp, dst)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise

    finished = time.monotonic()
    encode_eta.update(total, finished)
    if progress:
        progress("encoding", total, total)
        progress("done", 1, 1)

    encode_seconds = finished - encode_eta.start
    log(f"Encodiert in {format_duration(encode_seconds)} ({_speed_text(encode_seconds / total)})")

    # Größen- und Zeitvergleich ausgeben
    src_bytes = sum(f.stat().st_size for f in files)
    dst_bytes = dst.stat().st_size
    log("")
    log(f"Vorlage     : {src_bytes / 1024 / 1024:8.2f} MB")
    log(f"WebP        : {dst_bytes / 1024 / 1024:8.2f} MB")
    log(f"Reduktion   : {(1 - dst_bytes / src_bytes) * 100:8.2f} %")
    log("")
    log(f"Laden       : {format_duration(load_seconds):>8}")
    log(f"Encodieren  : {format_duration(encode_seconds):>8}")
    log(f"Gesamt      : {format_duration(finished - run_start):>8}")
    return chosen


class ConvertWorker(QThread):
    log_line = Signal(str)
    progress = Signal(str, int, int)
    finished_ok = Signal()
    cancelled = Signal()
    failed = Signal(str)

    def __init__(self, src_folder, dst_file, fps, quality, lossless, method, loop, max_size=MAX_SIZE):
        super().__init__()
        self.src_folder = src_folder
        self.dst_file = dst_file
        self.fps = fps
        self.quality = quality
        self.lossless = lossless
        self.method = method
        self.loop = loop
        self.max_size = max_size

    def run(self) -> None:
        try:
            convert(
                self.src_folder,
                self.dst_file,
                fps=self.fps,
                quality=self.quality,
                lossless=self.lossless,
                method=self.method,
                loop=self.loop,
                log=self.log_line.emit,
                progress=self.progress.emit,
                should_cancel=self.isInterruptionRequested,
                max_size=self.max_size,
            )
            self.finished_ok.emit()
        except ConversionCancelled:
            self.cancelled.emit()
        except Exception as exc:  # noqa: BLE001
            self.failed.emit(str(exc))


def describe_video(path: Path) -> str:
    """Kurzinfo zu einem MP4: Anzahl, Größe, Bildrate, MB."""
    try:
        info = video_info(path)
    except ValueError as exc:
        return str(exc)
    megabytes = path.stat().st_size / 1024 / 1024
    return (f"{info.frames} Frames · {info.width}×{info.height} px · "
            f"{_decimal(info.fps).removesuffix(',00')} Bilder/s · {_decimal(megabytes, 1)} MB")


def describe_sequence(folder: Path) -> str:
    """Kurzinfo zu einem PNG-Ordner: Anzahl, Größe, MB."""
    if not folder.is_dir():
        return "Ordner nicht gefunden" if str(folder) not in ("", ".") else "–"
    files = sorted(folder.glob("*.png"), key=_natural_sort_key)
    if not files:
        return "keine PNG-Dateien im Ordner"
    try:
        with Image.open(files[0]) as first:
            size = f"{first.width}×{first.height} px, {first.mode}"
    except OSError as exc:
        size = f"erstes Bild nicht lesbar ({exc})"
    megabytes = sum(f.stat().st_size for f in files) / 1024 / 1024
    return f"{len(files)} PNGs · {size} · {_decimal(megabytes, 1)} MB"


WINDOW_TITLE = "PNG-Sequenz → animiertes WebP"

# Zeilen der Status-Box: (Schlüssel, Beschriftung)
STATUS_ROWS = [
    ("phase", "Phase:"),
    ("progress", "Fortschritt:"),
    ("frame", "Aktueller Frame:"),
    ("speed", "Tempo:"),
    ("elapsed", "Vergangen:"),
    ("remaining", "Restzeit:"),
    ("finish", "Fertig um:"),
    ("completed", "Abgeschlossen:"),
]


class ConvertPanel(QWidget):
    """Quellordner, Ziel, Optionen, Fortschritt mit Restzeit, Log.

    ``converted(Path)`` meldet die fertige .webp, ``title_hint(str)`` einen
    kurzen Fortschrittstext für Fenstertitel oder Statuszeile ("" = ruhig).
    Optionen und zuletzt benutzte Ordner merkt sich ``settings``.
    """

    converted = Signal(object)
    title_hint = Signal(str)
    running_changed = Signal(bool)

    def __init__(self, settings: StudioSettings | None = None, *, popups: bool = True,
                 parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.settings = settings
        self.popups = popups              # Erfolg/Fehler zusätzlich als Meldung (eigenes Fenster)
        self.worker: ConvertWorker | None = None
        self._phase: str | None = None
        self._eta: EtaEstimator | None = None
        self._started_at = 0.0
        self._settings_text = ""
        self._completed: list[str] = []
        self._cancel_requested = False
        self._auto_dst = True             # Ziel folgt dem Quellordner, bis man es selbst ändert

        # Zählt Restzeit und vergangene Zeit auch weiter, während ein Frame dauert
        self._tick = QTimer(self)
        self._tick.setInterval(REFRESH_MS)
        self._tick.timeout.connect(self._refresh_status)

        options = settings.converter_options() if settings is not None else dict(CONVERTER_DEFAULTS)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        # ── Pfade ──
        paths_box = controls.GroupBox("PNG-Sequenz → WebP")
        paths_layout = controls.form(paths_box)
        self.src_edit = controls.LineEdit(settings.last_dir("png_source") if settings else "")
        self.src_edit.setPlaceholderText("Ordner mit den PNG-Frames")
        src_browse = controls.Button("Ordner …")
        src_browse.clicked.connect(self._browse_src)
        src_row = QHBoxLayout()
        src_row.addWidget(self.src_edit, 1)
        src_row.addWidget(src_browse)
        paths_layout.addRow("Quelle:", src_row)
        self.src_info = QLabel("–")
        self.src_info.setWordWrap(True)
        self.src_info.setStyleSheet("color: #8b949e;")
        paths_layout.addRow("", self.src_info)

        self.dst_edit = controls.LineEdit("")
        self.dst_edit.setPlaceholderText("Ziel-Datei (.webp), z. B. im assets-Ordner des Programms")
        dst_browse = controls.Button("Speichern unter …")
        dst_browse.clicked.connect(self._browse_dst)
        dst_row = QHBoxLayout()
        dst_row.addWidget(self.dst_edit, 1)
        dst_row.addWidget(dst_browse)
        paths_layout.addRow("Ziel:", dst_row)
        root.addWidget(paths_box)

        # ── Optionen ──
        opts_box = controls.GroupBox("Optionen")
        opts_layout = controls.form(opts_box)
        self.size_spin = controls.SpinBox()
        self.size_spin.setRange(0, 8192)
        self.size_spin.setSingleStep(16)
        self.size_spin.setSuffix(" px")
        self.size_spin.setSpecialValueText("Originalgröße")
        self.size_spin.setValue(int(options["max_size"]))
        self.size_spin.setToolTip("Längste Seite; größere Frames werden beim Laden verkleinert")
        opts_layout.addRow("Längste Seite:", self.size_spin)
        self.fps_spin = controls.SpinBox()
        self.fps_spin.setRange(1, 240)
        self.fps_spin.setValue(int(options["fps"]))
        opts_layout.addRow("FPS:", self.fps_spin)
        self.lossless_check = controls.CheckBox("Verlustfrei (lossless)")
        self.lossless_check.setChecked(bool(options["lossless"]))
        opts_layout.addRow("", self.lossless_check)
        self.quality_spin = controls.SpinBox()
        self.quality_spin.setRange(0, 100)
        self.quality_spin.setValue(int(options["quality"]))
        self.quality_spin.setEnabled(not self.lossless_check.isChecked())
        self.lossless_check.toggled.connect(lambda checked: self.quality_spin.setEnabled(not checked))
        opts_layout.addRow("Quality (0–100):", self.quality_spin)
        self.method_spin = controls.SpinBox()
        self.method_spin.setRange(0, 6)
        self.method_spin.setValue(int(options["method"]))
        self.method_spin.setToolTip("0 = schnell, 6 = langsam, aber beste Kompression")
        opts_layout.addRow("Method (0–6):", self.method_spin)
        self.loop_spin = controls.SpinBox()
        self.loop_spin.setRange(0, 999)
        self.loop_spin.setSpecialValueText("Endlos (0)")
        self.loop_spin.setValue(int(options["loop"]))
        opts_layout.addRow("Loop in der Datei:", self.loop_spin)
        root.addWidget(opts_box)

        # ── Start/Abbrechen ──
        buttons_row = QHBoxLayout()
        self.convert_btn = controls.BusyButton("Konvertieren")
        self.convert_btn.setBusyText("Konvertiere …")
        self.convert_btn.clicked.connect(self._start_conversion)
        self.cancel_btn = controls.Button("Abbrechen")
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.clicked.connect(self._cancel_conversion)
        buttons_row.addWidget(self.convert_btn, 1)
        buttons_row.addWidget(self.cancel_btn)
        root.addLayout(buttons_row)

        # ── Fortschritt ──
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("")
        root.addWidget(self.progress_bar)

        # ── Status (Details zum Fortschritt) ──
        status_box = controls.GroupBox("Status")
        status_layout = controls.form(status_box)
        self._status: dict[str, QLabel] = {}
        for key, caption in STATUS_ROWS:
            value = QLabel("–")
            value.setWordWrap(True)
            value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            status_layout.addRow(caption, value)
            self._status[key] = value
        root.addWidget(status_box)

        # ── Log ──
        root.addWidget(QLabel("Log:"))
        self.log_edit = QPlainTextEdit()
        self.log_edit.setReadOnly(True)
        controls.halo_scrollbars(self.log_edit)
        root.addWidget(self.log_edit, 1)

        self.src_edit.textChanged.connect(self._source_changed)
        self.dst_edit.textEdited.connect(lambda _text: setattr(self, "_auto_dst", False))
        self._source_changed()

    # -- Pfade -----------------------------------------------------------------------

    def set_source(self, folder: str | Path) -> None:
        self.src_edit.setText(str(folder))

    def set_target(self, file: str | Path) -> None:
        self.dst_edit.setText(str(file))
        self._auto_dst = False

    def suggested_target(self, folder: Path) -> Path:
        """``<letzter Zielordner bzw. neben dem Quellordner>/<Ordnername>.webp``."""
        last = self.settings.last_dir("webp_target") if self.settings is not None else ""
        base = Path(last) if last and Path(last).is_dir() else folder.parent
        return base / f"{folder.name}.webp"

    def _source_changed(self) -> None:
        text = self.src_edit.text().strip()
        folder = Path(text) if text else None
        self.src_info.setText(describe_sequence(folder) if folder is not None else "–")
        if folder is not None and folder.is_dir() and (self._auto_dst or not self.dst_edit.text().strip()):
            self.dst_edit.setText(str(self.suggested_target(folder)))
            self._auto_dst = True

    def _browse_src(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Ordner mit den PNG-Frames wählen", self.src_edit.text())
        if folder:
            self.src_edit.setText(folder)

    def _browse_dst(self) -> None:
        file, _ = QFileDialog.getSaveFileName(
            self, "Ziel-Datei wählen", self.dst_edit.text(), "WebP-Dateien (*.webp)"
        )
        if file:
            self.set_target(file)

    # -- Ablauf ----------------------------------------------------------------------

    def options(self) -> dict:
        return {
            "fps": self.fps_spin.value(),
            "quality": self.quality_spin.value(),
            "lossless": self.lossless_check.isChecked(),
            "method": self.method_spin.value(),
            "loop": self.loop_spin.value(),
            "max_size": self.size_spin.value(),
        }

    def is_running(self) -> bool:
        return self.worker is not None and self.worker.isRunning()

    def _start_conversion(self) -> None:
        if self.is_running():
            return
        options = self.options()
        if self.settings is not None:
            self.settings.set_converter_options(options)
            if self.src_edit.text().strip():
                self.settings.set_last_dir("png_source", self.src_edit.text().strip())
            if self.dst_edit.text().strip():
                self.settings.set_last_dir("webp_target", str(Path(self.dst_edit.text().strip()).parent))

        self.log_edit.clear()
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("")
        self._phase = None
        self._eta = None
        self._started_at = time.monotonic()
        self._completed = []
        self._cancel_requested = False
        mode = "verlustfrei" if options["lossless"] else f"Quality {options['quality']}"
        loop = options["loop"]
        size = f", längste Seite {options['max_size']} px" if options["max_size"] else ""
        self._settings_text = (
            f"{mode}, Method {options['method']}, {options['fps']} fps, "
            f"Loop {'endlos' if loop == 0 else loop}{size}"
        )
        for value in self._status.values():
            value.setText("–")
        self._status["phase"].setText("Starte …")
        self._set_running(True)

        self.worker = ConvertWorker(
            src_folder=self.src_edit.text(),
            dst_file=self.dst_edit.text(),
            fps=options["fps"],
            quality=options["quality"],
            lossless=options["lossless"],
            method=options["method"],
            loop=options["loop"],
            max_size=options["max_size"],
        )
        self.worker.log_line.connect(self._append_log)
        self.worker.progress.connect(self._on_progress)
        self.worker.finished_ok.connect(self._on_finished_ok)
        self.worker.cancelled.connect(self._on_cancelled)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _cancel_conversion(self) -> None:
        if not self.is_running():
            return
        self.worker.requestInterruption()
        self._cancel_requested = True
        self.cancel_btn.setEnabled(False)
        self.cancel_btn.setText("Breche ab …")
        self._append_log("Abbruch angefordert, der laufende Frame wird noch fertig encodiert …")
        self._refresh_status()

    def _set_running(self, running: bool) -> None:
        self.convert_btn.setEnabled(not running)
        self.cancel_btn.setEnabled(running)
        self.cancel_btn.setText("Abbrechen")
        if running:
            self.convert_btn.start_busy()
            self._tick.start()
        else:
            self.convert_btn.stop_busy()
            self._tick.stop()
            self._phase = None
            self._eta = None
            self.title_hint.emit("")
        self.running_changed.emit(running)

    def _append_log(self, line: str) -> None:
        self.log_edit.appendPlainText(line)

    def _set_status(self, **texts: str) -> None:
        for key, text in texts.items():
            self._status[key].setText(text)

    def _on_progress(self, phase: str, current: int, total: int) -> None:
        now = time.monotonic()
        if phase in ("loading", "encoding"):
            if phase != self._phase:
                self._finish_phase()
                self._phase = phase
                self._eta = EtaEstimator(total, now)
                self.progress_bar.setRange(0, max(total, 1))
            assert self._eta is not None
            self._eta.update(current, now)
            self.progress_bar.setValue(current)
            self._refresh_status()
        elif phase == "done":
            eta = self._eta
            self._finish_phase()
            self._phase = None
            self._eta = None
            self.progress_bar.setRange(0, 1)
            self.progress_bar.setValue(1)
            self.progress_bar.setFormat("Fertig")
            self._show_done(eta, now)

    def _finish_phase(self) -> None:
        """Hängt eine Zusammenfassung der gerade beendeten Phase an „Abgeschlossen“ an."""
        eta = self._eta
        if eta is None or self._phase is None or eta.done == 0:
            return
        seconds = eta.last_update - eta.start
        if self._phase == "loading":
            rate = f" ({_decimal(eta.done / seconds, 1)} Frames/s)" if seconds > 0 else ""
            summary = f"Laden: {eta.done} Frames in {_short_seconds(seconds)}{rate}"
        else:
            summary = (
                f"Encodieren: {eta.done} Frames in {format_duration(seconds)} "
                f"({_speed_text(seconds / eta.done)})"
            )
        self._completed.append(summary)
        self._status["completed"].setText("\n".join(self._completed))

    def _refresh_status(self) -> None:
        eta = self._eta
        if eta is None:
            return
        now = time.monotonic()
        if self._phase == "loading":
            self._show_loading(eta, now)
        else:
            self._show_encoding(eta, now)
        if self._cancel_requested:
            self._status["phase"].setText(
                self._status["phase"].text() + "\nAbbruch angefordert, wartet auf den laufenden Frame …"
            )

    @staticmethod
    def _rest_short(eta: EtaEstimator, remaining: float | None) -> str:
        if remaining is None:
            return f"Restzeit ab Frame {eta.min_frames} …"
        return f"noch ~{format_duration(math.ceil(remaining))}"

    def _show_loading(self, eta: EtaEstimator, now: float) -> None:
        percent = eta.done * 100 // max(eta.total, 1)
        remaining = eta.remaining(now)
        elapsed = format_duration(now - eta.start)
        # Eigener Text statt %p/%v/%m: QProgressBar ersetzt nur diese Platzhalter,
        # ein einzelnes "%" bleibt stehen.
        self.progress_bar.setFormat(
            f"Schritt 1/2 · Lade {eta.done}/{eta.total} Frames · {percent} % · "
            f"{self._rest_short(eta, remaining)} · vergangen {elapsed}"
        )
        self.title_hint.emit(f"Laden {percent} %")
        self._set_status(
            phase=f"1/2 · PNGs laden ({_worker_count()} Threads parallel)",
            progress=f"{eta.done} von {eta.total} Frames geladen ({percent} %)",
            frame="–",
            speed="–",
            elapsed=f"Laden {elapsed} · gesamt {format_duration(now - self._started_at)}",
            remaining="wird berechnet …" if remaining is None else
            f"Laden ~{format_duration(math.ceil(remaining))}, danach folgt das Encodieren",
            finish="wird beim Encodieren geschätzt",
        )

    def _show_encoding(self, eta: EtaEstimator, now: float) -> None:
        done, total = eta.done, eta.total
        left = total - done
        percent_exact = done * 100 / max(total, 1)
        percent = int(percent_exact)
        remaining = eta.remaining(now)
        phase_elapsed = now - eta.start
        elapsed = format_duration(phase_elapsed)
        rest = self._rest_short(eta, remaining)

        self.progress_bar.setFormat(
            f"Schritt 2/2 · Encodiere {done}/{total} Frames · {percent} % · {rest} · vergangen {elapsed}"
        )
        title_rest = f" · {rest}" if remaining is not None else ""
        self.title_hint.emit(f"{percent} %{title_rest} · Encodiere")

        if left > 0:
            frame = f"Frame {done + 1} von {total} wird encodiert, seit {_short_seconds(now - eta.last_update)}"
            last = eta.last_frame_seconds()
            if last is not None:
                frame += f" · letzter Frame brauchte {_short_seconds(last)}"
        else:
            frame = "Alle Frames encodiert, WebP wird zusammengesetzt und geschrieben …"

        window = eta.seconds_per_frame()
        average = eta.average_seconds_per_frame()
        if window is None or average is None:
            speed = "wird ab dem ersten fertigen Frame gemessen"
        else:
            speed = (
                f"{_speed_text(window)} (Mittel der letzten {eta.window_frames} Frames) · "
                f"seit Start {_decimal(average)} s/Frame"
            )

        if remaining is None:
            remaining_text = (
                f"wird ab Frame {eta.min_frames} geschätzt (noch {eta.frames_until_estimate()} Frames). "
                "Die ersten Frames nach einem Keyframe encodiert WebP schneller als den Rest, "
                "eine frühere Schätzung wäre zu niedrig."
            )
            finish = "–"
        else:
            remaining_text = (
                f"~{format_duration(math.ceil(remaining))} für {left} Frames · Encodieren dauert "
                f"insgesamt ~{format_duration(phase_elapsed + remaining)}"
            )
            finish = f"ca. {_clock_after(remaining)} Uhr"

        self._set_status(
            phase=f"2/2 · Encodieren als animiertes WebP ({self._settings_text})",
            progress=f"{done} von {total} Frames encodiert ({_decimal(percent_exact, 1)} %) · {left} übrig",
            frame=frame,
            speed=speed,
            elapsed=f"Encodieren {elapsed} · gesamt {format_duration(now - self._started_at)}",
            remaining=remaining_text,
            finish=finish,
        )

    def _show_done(self, eta: EtaEstimator | None, now: float) -> None:
        average = eta.average_seconds_per_frame() if eta is not None else None
        self._set_status(
            phase="Fertig, WebP geschrieben",
            progress=f"{eta.total} von {eta.total} Frames encodiert (100 %)" if eta else "–",
            frame="–",
            speed=f"{_speed_text(average)} im Mittel" if average else "–",
            elapsed=f"gesamt {format_duration(now - self._started_at)}",
            remaining="–",
            finish=f"{datetime.now():%H:%M:%S} Uhr",
        )

    def _on_finished_ok(self) -> None:
        self._set_running(False)
        total = format_duration(time.monotonic() - self._started_at)
        self.progress_bar.setFormat(f"Fertig · Gesamtdauer {total}")
        target = Path(self.dst_edit.text())
        self.converted.emit(target)
        if self.popups:
            controls.inform(self, "Fertig", "Konvertierung erfolgreich abgeschlossen.", str(target))

    def _on_cancelled(self) -> None:
        self._set_running(False)
        self.progress_bar.setFormat("Abgebrochen")
        self._set_status(
            phase="Abgebrochen, die Ziel-Datei wurde nicht verändert",
            frame="–",
            remaining="–",
            finish="–",
        )
        self._append_log("Abgebrochen, die Ziel-Datei wurde nicht verändert.")

    def _on_failed(self, message: str) -> None:
        self._set_running(False)
        self.progress_bar.setRange(0, 1)
        self.progress_bar.setValue(0)
        self.progress_bar.setFormat("Fehler")
        self._set_status(phase=f"Fehler: {message}", frame="–", remaining="–", finish="–")
        self._append_log(f"FEHLER: {message}")
        controls.inform(self, "Fehler", "Konvertierung fehlgeschlagen.", message, kind="error")

    def confirm_close(self) -> bool:
        """Beim Schließen: läuft eine Konvertierung, nachfragen und sie abbrechen."""
        if not self.is_running():
            return True
        answer = controls.ask(self, "Konvertierung läuft",
                              "Die Konvertierung läuft noch. Abbrechen und schließen?")
        if answer != "yes":
            return False
        # Wartet höchstens, bis der laufende Frame fertig encodiert ist
        self.worker.requestInterruption()
        self.worker.wait()
        return True


class MainWindow(QMainWindow):
    """``splash-convert``: der Converter in einem eigenen Fenster."""

    def __init__(self, settings: StudioSettings | None = None) -> None:
        super().__init__()
        self.setWindowTitle(WINDOW_TITLE)
        self.resize(720, 820)
        self.panel = ConvertPanel(settings, popups=True)
        self.panel.title_hint.connect(
            lambda hint: self.setWindowTitle(f"{hint} – {WINDOW_TITLE}" if hint else WINDOW_TITLE)
        )
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.addWidget(self.panel)
        self.setCentralWidget(central)

    def closeEvent(self, event: QCloseEvent | None) -> None:
        if not self.panel.confirm_close():
            if event is not None:
                event.ignore()
            return
        super().closeEvent(event)


def main() -> None:
    from .gui.theme import apply_theme

    app = QApplication(sys.argv)
    app.setApplicationName("SplashScreenStudio")
    apply_theme(app)
    window = MainWindow(StudioSettings())
    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
