"""Export für den AUTOBUILD: Video, Projekt und Overlay in einen freien Ordner."""

import numpy as np
import pytest

pytest.importorskip("cv2")
Image = pytest.importorskip("PIL.Image")

from qt_splash import SplashProject, SurfaceTrack, load_project, project_path  # noqa: E402
from splash_studio.bake import Look, TextContent, TextSpec  # noqa: E402
from splash_studio.bake.overlay import bake_overlay  # noqa: E402
from splash_studio.bake.settings import with_settings  # noqa: E402
from splash_studio.convert import ConversionCancelled  # noqa: E402
from splash_studio.export import clean_name, export, fitted_project, targets  # noqa: E402
from test_bake import make_video  # noqa: E402

OPTIONS = {"fps": 25, "quality": 80, "lossless": True, "method": 0, "loop": 0, "max_size": 0}
CONTENT = TextContent("Studio", "1.0")


@pytest.fixture
def sequence(tmp_path):
    """PNG-Ordner mit Projekt; Frame 3 und 4 zeigen dasselbe Bild wie Frame 2."""
    video, project, _ = make_video(tmp_path / "quelle.webp", n=8)
    folder = tmp_path / "render"
    folder.mkdir()
    quads = list(project.surface.quads)
    with Image.open(video) as image:
        for i in range(8):
            image.seek(2 if i in (3, 4) else i)
            image.convert("RGBA").save(folder / f"f_{i:03d}.png")
    quads[3] = quads[4] = quads[2]
    surface = SurfaceTrack(frame_count=8, quads=tuple(quads), keyframes={0: quads[0], 4: quads[4], 7: quads[7]})
    project = SplashProject(folder.name, project.source_size, surface)
    return folder, with_settings(project, TextSpec(), Look(technique="plain"))


def test_png_folder_becomes_video_and_matching_project(sequence, tmp_path):
    media, project = sequence
    out = tmp_path / "programm" / "assets" / "splashvid"
    before = sorted(p.name for p in media.iterdir())
    result = export(media, project, out, "Start", OPTIONS)
    assert [p.name for p in result.files] == ["Start.webp", "Start.splash.json"] == [p.name for p in targets(media, out, "Start")]
    with Image.open(out / "Start.webp") as image:
        assert image.n_frames == 6                               # WebP fasst die gleichen Frames zusammen
        assert image.size == (320, 240)
    saved = load_project(out / "Start.splash.json")
    assert saved.frame_count == 6 and saved.media == "Start.webp"
    assert np.array(saved.surface.quads[3]) == pytest.approx(np.array(project.surface.quads[5]), abs=1e-5)
    assert sorted(saved.surface.keyframes) == [0, 2, 5]
    assert "zusammengefasst" in " ".join(result.notes)
    baked = bake_overlay(out / "Start.splash.json", CONTENT, tmp_path / "build", media=out / "Start.webp")
    assert baked.frames == 6                                     # genau das tut der AUTOBUILD
    assert sorted(p.name for p in media.iterdir()) == before


def test_smaller_video_and_overlay(sequence, tmp_path):
    media, project = sequence
    result = export(media, project, tmp_path / "out", "klein", {**OPTIONS, "max_size": 200}, overlay_content=CONTENT)
    with Image.open(tmp_path / "out" / "klein.webp") as image:
        assert image.size == (200, 150)
    assert load_project(tmp_path / "out" / "klein.splash.json").source_size == (200, 150)
    assert {p.name for p in result.files} == {p.name for p in targets(media, tmp_path / "out", "klein", overlay=True)}
    assert all(p.is_file() for p in result.files)


def test_finished_video_is_copied_unchanged(tmp_path):
    video, project, _ = make_video(tmp_path / "a.webp", n=4)
    result = export(video, project, tmp_path / "out", "b.webp", OPTIONS)
    assert (tmp_path / "out" / "b.webp").read_bytes() == video.read_bytes()
    assert load_project(result.files[1]).media == "b.webp"
    same = export(video, None, tmp_path, "a", OPTIONS)           # Ziel ist die Quelle: nichts anfassen
    assert same.files == [video] and "schon am Ziel" in same.notes[0]
    assert not project_path(video).exists()


def test_cancelled_export_keeps_the_old_video(sequence, tmp_path):
    media, project = sequence
    out = tmp_path / "out"
    out.mkdir()
    (out / "x.webp").write_bytes(b"alt")
    with pytest.raises(ConversionCancelled):
        export(media, project, out, "x", OPTIONS, cancelled=lambda: True)
    assert (out / "x.webp").read_bytes() == b"alt" and not (out / "x.splash.json").exists()


def test_focal_and_bow_follow_the_new_video(sequence):
    _, project = sequence
    project.sections["shape"] = {"curvature": 80.0, "focal": 400.0, "bow": [[0, 0.05], [5, 0.1]]}
    small = fitted_project(project, project_path(sequence[0]), (160, 120), [0, 1, 2, 5, 6, 7])
    assert small.sections["shape"] == {"curvature": 80.0, "focal": 200.0, "bow": [[0, 0.05], [3, 0.1]]}
    assert project.sections["shape"]["focal"] == 400.0


def test_names():
    assert clean_name(" Start.webp ") == "Start" and clean_name("a/b:c") == "a_b_c"
    with pytest.raises(ValueError):
        clean_name(" .webp")
