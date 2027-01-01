"""Animierte WebP-Stücke ohne neues Encodieren aneinanderhängen.

WebP encodiert eine Animation nur auf einem Kern. ``convert`` teilt die Frames deshalb in
Stücke, encodiert sie gleichzeitig und setzt hier die fertigen Daten zusammen. Jedes Stück
beginnt mit einem vollständigen Bild, das nicht auf die Frames davor angewiesen ist.
"""

from __future__ import annotations

import struct
from collections.abc import Iterator, Sequence

NO_BLEND = 0x02                # ANMF: Ausschnitt ersetzen statt überblenden
DISPOSE = 0x01                 # ANMF: Ausschnitt danach leeren – darauf baut der nächste Frame auf
HAS_ALPHA, ANIMATED = 0x10, 0x02   # VP8X

Chunk = tuple[bytes, bytes]


def _u24(value: int) -> bytes:
    return value.to_bytes(3, "little")


def _chunk(kind: bytes, payload: bytes) -> bytes:
    return kind + struct.pack("<I", len(payload)) + payload + b"\0" * (len(payload) & 1)


def _chunks(data: bytes) -> Iterator[Chunk]:
    if data[:4] != b"RIFF" or data[8:12] != b"WEBP":
        raise ValueError("Keine WebP-Daten")
    position = 12
    while position + 8 <= len(data):
        size = int.from_bytes(data[position + 4:position + 8], "little")
        yield data[position:position + 4], data[position + 8:position + 8 + size]
        position += 8 + size + (size & 1)


def has_alpha(data: bytes) -> bool:
    for kind, payload in _chunks(data):
        if kind == b"VP8X":
            return bool(payload[0] & HAS_ALPHA)
        if kind == b"VP8L":
            return bool(payload[4] & 0x10)
    return False


def still_frame(data: bytes, size: tuple[int, int], duration_ms: int, *, dispose: bool = False) -> bytes:
    """Ein unbewegtes WebP als ANMF-Inhalt, der die ganze Fläche ersetzt."""
    image = b"".join(_chunk(kind, payload) for kind, payload in _chunks(data) if kind in (b"ALPH", b"VP8 ", b"VP8L"))
    flags = NO_BLEND | (DISPOSE if dispose else 0)
    return _u24(0) * 2 + _u24(size[0] - 1) + _u24(size[1] - 1) + _u24(duration_ms) + bytes([flags]) + image


def animation_frames(data: bytes) -> list[bytes]:
    """Inhalte der ANMF-Chunks; leer bei einem unbewegten Bild."""
    return [payload for kind, payload in _chunks(data) if kind == b"ANMF"]


def frame_box(frame: bytes) -> tuple[int, int, int, int]:
    """(links, oben, rechts, unten) des Ausschnitts, den ein Frame neu zeichnet."""
    x, y, w, h = (int.from_bytes(frame[i:i + 3], "little") for i in (0, 3, 6, 9))
    return 2 * x, 2 * y, 2 * x + w + 1, 2 * y + h + 1


def frame_duration(frame: bytes) -> int:
    return int.from_bytes(frame[12:15], "little")


def disposes(frame: bytes) -> bool:
    return bool(frame[15] & DISPOSE)


def without_blending(frame: bytes) -> bytes:
    return frame[:15] + bytes([frame[15] | NO_BLEND]) + frame[16:]


def assemble(frames: Sequence[bytes], size: tuple[int, int], *, alpha: bool, loop: int) -> bytes:
    """ANMF-Inhalte zu einer WebP-Datei."""
    header = bytes([ANIMATED | (HAS_ALPHA if alpha else 0), 0, 0, 0]) + _u24(size[0] - 1) + _u24(size[1] - 1)
    body = b"".join([b"WEBP", _chunk(b"VP8X", header), _chunk(b"ANIM", bytes(4) + struct.pack("<H", loop)),
                     *(_chunk(b"ANMF", frame) for frame in frames)])
    return b"RIFF" + struct.pack("<I", len(body)) + body
