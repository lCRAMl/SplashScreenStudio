"""Gleichzeitig encodierte Stücke ergeben dieselbe Animation wie ein Durchlauf."""

import threading
import time

import numpy as np
import pytest

Image = pytest.importorskip("PIL.Image")

from splash_studio import convert as conv  # noqa: E402

SIZE = (64, 48)


def _write(folder, frames):
    folder.mkdir()
    for i, frame in enumerate(frames):
        Image.fromarray(frame, "RGBA").save(folder / f"f_{i:03d}.png")
    return folder


def _moving(n, seed=1):
    """Ein Kasten wandert über eine durchsichtige Fläche – alte Lagen dürfen nicht stehen bleiben."""
    rng = np.random.default_rng(seed)
    frames = []
    for i in range(n):
        frame = np.zeros((SIZE[1], SIZE[0], 4), np.uint8)
        x, y = (i * 7) % 48, (i * 5) % 32
        frame[y:y + 16, x:x + 16, :3] = rng.integers(0, 255, (16, 16, 3))
        frame[y:y + 16, x:x + 16, 3] = 255
        frames.append(frame)
    return frames


def _play(path):
    """(sichtbares Bild, Dauer) je Frame der Datei."""
    result = []
    with Image.open(path) as image:
        for i in range(getattr(image, "n_frames", 1)):
            image.seek(i)
            image.load()
            result.append((np.asarray(image.convert("RGBA")).copy(), image.info.get("duration", 0)))
        return result, image.info.get("loop")


def _visible(rgba):
    return np.dstack([rgba[..., :3] * (rgba[..., 3:] > 0), rgba[..., 3]])


@pytest.mark.parametrize("n", [1, 2, 16, 17, 33, 50])
def test_lossless_result_is_exact(tmp_path, n):
    frames = _moving(n)
    seen = []
    conv.convert(str(_write(tmp_path / "f", frames)), str(tmp_path / "o.webp"), fps=25, lossless=True, method=0, loop=3,
                 log=lambda _t: None, progress=lambda phase, done, total: seen.append((phase, done, total)))
    played, loop = _play(tmp_path / "o.webp")
    assert len(played) == n
    for (image, duration), frame in zip(played, frames):
        assert np.array_equal(_visible(image), frame)
        assert n == 1 or duration == 40
    assert n == 1 or loop == 3
    assert [done for phase, done, _ in seen if phase == "encoding"] == list(range(n + 1))


def test_lossy_leaves_nothing_behind_at_the_seams(tmp_path):
    frames = _moving(30)
    conv.convert(str(_write(tmp_path / "f", frames)), str(tmp_path / "o.webp"), lossless=False, quality=90, method=0,
                 log=lambda _t: None)
    played, _ = _play(tmp_path / "o.webp")
    assert len(played) == 30
    for (image, _duration), frame in zip(played, frames):
        assert np.array_equal(image[..., 3], frame[..., 3])


def test_opaque_start_still_gets_transparency_later(tmp_path):
    solid = [np.full((SIZE[1], SIZE[0], 4), 255, np.uint8) for _ in range(16)]
    for i, frame in enumerate(solid):
        frame[:, :, 0] = i * 10
    frames = solid + _moving(8)
    conv.convert(str(_write(tmp_path / "f", frames)), str(tmp_path / "o.webp"), lossless=True, method=0, log=lambda _t: None)
    played, _ = _play(tmp_path / "o.webp")
    assert all(np.array_equal(_visible(image), frame) for (image, _), frame in zip(played, frames))


def test_still_passages_keep_their_time(tmp_path):
    """Ein Stück aus lauter gleichen Frames wird beim Encoder zum Standbild."""
    moving = _moving(16)
    frames = moving + [moving[-1]] * 32 + _moving(16, seed=2)
    conv.convert(str(_write(tmp_path / "f", frames)), str(tmp_path / "o.webp"), fps=25, lossless=True, method=0,
                 log=lambda _t: None)
    played, _ = _play(tmp_path / "o.webp")
    assert sum(duration for _, duration in played) == 64 * 40
    at = np.cumsum([0] + [duration // 40 for _, duration in played])
    for (image, _), start in zip(played, at):
        assert np.array_equal(_visible(image), frames[start])


def test_cores_work_at_the_same_time_and_cancel_stops_all(tmp_path, monkeypatch):
    monkeypatch.setattr(conv, "_encoder_count", lambda: 4)
    together = threading.Barrier(4, timeout=10)
    original = conv._encode_chunk
    started = []

    def chunk(*args):
        started.append(threading.get_ident())
        if len(started) <= 4:
            together.wait()                 # geht nur weiter, wenn vier Stücke gleichzeitig laufen
        return original(*args)

    monkeypatch.setattr(conv, "_encode_chunk", chunk)
    folder = _write(tmp_path / "f", _moving(80))
    done = []
    with pytest.raises(conv.ConversionCancelled):
        conv.convert(str(folder), str(tmp_path / "o.webp"), lossless=False, method=0, log=lambda _t: None,
                     progress=lambda phase, n, _t: done.append(n) if phase == "encoding" else None,
                     should_cancel=lambda: len(done) > 3)
    assert len(set(started)) == 4 and len(started) < 10
    assert not (tmp_path / "o.webp").exists() and not list(tmp_path.glob("*.tmp"))


def test_error_in_one_piece_is_reported(tmp_path, monkeypatch):
    original = conv._encode_chunk

    def chunk(frames, *args):
        if len(frames) < 8:
            raise OSError("Encoder kaputt")
        return original(frames, *args)

    monkeypatch.setattr(conv, "_encode_chunk", chunk)
    started = time.monotonic()
    with pytest.raises(OSError, match="Encoder kaputt"):
        conv.convert(str(_write(tmp_path / "f", _moving(20))), str(tmp_path / "o.webp"), lossless=False, method=0,
                     log=lambda _t: None)
    assert time.monotonic() - started < 10 and not list(tmp_path.glob("o.webp*"))
