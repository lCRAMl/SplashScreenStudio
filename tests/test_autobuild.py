"""AUTOBUILD.py: Version, Inhalt der EXE, Ablauf – und der Selbsttest, den die EXE ausführt."""

import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("cv2")
ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT))

import AUTOBUILD  # noqa: E402

from splash_studio import __version__, build_info, selftest  # noqa: E402
from splash_studio.bake.fonts import FONT_DIR  # noqa: E402


@pytest.fixture(autouse=True)
def project_dir(monkeypatch):
    monkeypatch.chdir(ROOT)


def test_version_with_and_without_tag(monkeypatch):
    answers = {"rev-list": "12", "rev-parse": "1ad09ab", "describe": ""}
    monkeypatch.setattr(AUTOBUILD, "_git", lambda command, *args: answers[command])
    assert AUTOBUILD.get_git_version() == f"v{__version__}-12-g1ad09ab"
    answers["describe"] = "v1.2.0-3-gabcdef0"
    assert AUTOBUILD.get_git_version() == "v1.2.0-3-gabcdef0"


def test_commit_url(monkeypatch):
    answers = {"rev-parse": "abc", "config": "git@github.com:lCRAMl/SplashScreenStudio.git"}
    monkeypatch.setattr(AUTOBUILD, "_git", lambda command, *args: answers[command])
    assert AUTOBUILD.get_git_commit_url() == "https://github.com/lCRAMl/SplashScreenStudio/commit/abc"
    answers["config"] = ""
    assert AUTOBUILD.get_git_commit_url() == ""


def test_data_lands_where_the_code_looks():
    package = ROOT / "src"
    for source, target in AUTOBUILD.ASSET_PATHS.items():
        assert (ROOT / source).is_dir() and package / target == ROOT / source
    sources = [(ROOT / source).resolve() for source in AUTOBUILD.ASSET_PATHS]      # Z: und Netzwerkpfad sind gleich
    assert FONT_DIR.resolve() in sources and build_info.ICON_FILE.parent.resolve() in sources
    assert build_info.ICON_FILE.is_file() and (ROOT / AUTOBUILD.ICON_PATH).samefile(build_info.ICON_FILE)


def test_build_info_only_counts_in_the_exe(monkeypatch):
    assert build_info.load_build_info().version == f"v{__version__} dev"
    module = type(sys)("splash_studio.build_version")
    module.VERSION, module.BUILD_TIME, module.COMMIT, module.COMMIT_URL = "v9", "heute", "abc", "https://x"
    monkeypatch.setitem(sys.modules, "splash_studio.build_version", module)
    monkeypatch.setattr("splash_studio.build_version", module, raising=False)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert build_info.load_build_info() == build_info.BuildInfo("v9", "heute", "abc", "https://x")
    assert build_info.program_dir() == Path(sys.executable).parent


@pytest.fixture
def steps(monkeypatch, tmp_path):
    """Der Ablauf ohne echten Build; die Liste sagt, was lief."""
    calls = []
    monkeypatch.setattr(AUTOBUILD, "OUTPUT_DIR", str(tmp_path))
    monkeypatch.setattr(AUTOBUILD, "BUILD_DIR", str(tmp_path / "work"))
    monkeypatch.setattr(AUTOBUILD, "write_version_file", lambda *a: calls.append("version"))
    monkeypatch.setattr(AUTOBUILD, "build_pyinstaller",
                        lambda name: (calls.append("build"), (tmp_path / f"{name}.exe").write_bytes(b"x")))
    monkeypatch.setattr(AUTOBUILD, "self_test", lambda exe: calls.append("test") or True)
    monkeypatch.setattr(AUTOBUILD, "create_shortcut", lambda *a: calls.append("shortcut"))
    return calls


def test_order_and_no_shortcut(steps):
    assert AUTOBUILD.main([]) == 0
    assert steps == ["version", "build", "test", "shortcut"]
    steps.clear()
    assert AUTOBUILD.main(["--no-shortcut"]) == 0
    assert steps == ["version", "build", "test"]


def test_broken_exe_gets_no_shortcut(steps, monkeypatch):
    monkeypatch.setattr(AUTOBUILD, "self_test", lambda exe: False)
    assert AUTOBUILD.main([]) == 1 and "shortcut" not in steps

    def fail(_name):
        raise subprocess.CalledProcessError(2, "pyinstaller")

    monkeypatch.setattr(AUTOBUILD, "build_pyinstaller", fail)
    assert AUTOBUILD.main([]) == 1 and "shortcut" not in steps


def test_self_test_passes_and_reports_errors(qapp, tmp_path, monkeypatch):  # noqa: ARG001
    report = tmp_path / "bericht.txt"
    assert selftest.run(report) == 0, report.read_text(encoding="utf-8")
    assert report.read_text(encoding="utf-8").startswith("OK: ")
    monkeypatch.setattr(build_info, "ICON_FILE", tmp_path / "fehlt.ico")
    assert selftest.run(report) == 1
    assert "Icon fehlt" in report.read_text(encoding="utf-8")
