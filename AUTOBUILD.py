# AUTOBUILD.py
#
# Baut die EXE des Studios mit PyInstaller: schreibt build_version.py (Version aus git),
# bündelt Schriften und Icon, lässt die fertige EXE sich selbst prüfen und legt eine
# Startmenü-Verknüpfung an. Übernommen aus APIImageGenerator/AUTOBUILD.py; dort dazu:
# Splash-Overlay, config.ini und C2PA, die das Studio nicht hat.
#
# Aufruf:   python AUTOBUILD.py [--no-shortcut]
# Ergebnis: output/SplashScreenStudio_<version>.exe

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

# Die Statuszeilen mit Emoji dürfen den Build nicht abbrechen, wenn die Ausgabe in eine
# Datei oder eine Konsole mit alter Codepage (cp1252) geht.
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# =========================
# CONFIG
# =========================

PROJECT_DIR = Path(os.path.abspath(__file__)).parent      # ohne resolve(): Z: bleibt Z:
APP_NAME = "SplashScreenStudio"
ENTRY_SCRIPT = "SplashScreenStudio.py"
PACKAGE = "src/splash_studio"
ICON_PATH = f"{PACKAGE}/resources/splash_studio.ico"

# Datendateien, die PyInstaller nicht über Importe findet: Quelle -> Ordner in der EXE.
# Der Code sucht sie neben seinen Modulen, die Ordner müssen also dazu passen.
ASSET_PATHS = {
    f"{PACKAGE}/bake/fonts": "splash_studio/bake/fonts",
    f"{PACKAGE}/resources": "splash_studio/resources",
}

# Nie bündeln: eine zweite Qt-Anbindung (darf nicht mit PyQt6 gemischt werden) und große
# Pakete, die auf dem Entwicklungsrechner liegen, das Studio aber nicht benutzt.
EXCLUDES = ["PySide6", "shiboken6", "PyQt5", "tkinter", "matplotlib", "pandas", "skimage", "vtk", "vtkmodules",
            "pyvista", "IPython", "pytest", "pytestqt"]

VERSION_FILE = f"{PACKAGE}/build_version.py"

OUTPUT_DIR = "output"
BUILD_DIR = "pyinstaller_build"
SELF_TEST_TIMEOUT_S = 180


# =========================
# VERSION HELPERS
# =========================

def _git(*args) -> str:
    """Ausgabe von git; leer, wenn git fehlt oder nichts findet."""
    try:
        return subprocess.run(["git", *args], capture_output=True, check=True, text=True,
                              encoding="utf-8").stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return ""


def get_package_version() -> str:
    text = Path(PACKAGE, "__init__.py").read_text(encoding="utf-8")
    return re.search(r'^__version__ = "(.+)"', text, re.MULTILINE).group(1)


def get_git_version() -> str:
    """Wie git describe (Tag-Anzahl-gCommit); ohne Tag mit der Version des Pakets."""
    described = _git("describe", "--tags", "--long")
    if described:
        return described
    count, commit = _git("rev-list", "--count", "HEAD"), _git("rev-parse", "--short", "HEAD")
    return f"v{get_package_version()}-{count or 0}-{'g' + commit if commit else 'unknown'}"


def get_git_commit_url() -> str:
    commit, remote = _git("rev-parse", "HEAD"), _git("config", "--get", "remote.origin.url")
    if not commit or not remote:
        return ""
    if remote.startswith("git@github.com:"):
        remote = remote.replace("git@github.com:", "https://github.com/", 1)
    return f"{remote.removesuffix('.git')}/commit/{commit}"


# =========================
# WRITE VERSION FILE
# =========================

def write_version_file(version, build_time, commit, commit_url):
    Path(VERSION_FILE).write_text(f'''# AUTO GENERATED FILE
VERSION = {version!r}
BUILD_TIME = {build_time!r}
COMMIT = {commit!r}
COMMIT_URL = {commit_url!r}
''', encoding="utf-8")
    print(f"✅ Version file written: {VERSION_FILE}")


# =========================
# STARTMENUE (wie im APIImageGenerator)
# =========================

def get_start_menu_programs_dir():
    """Liefert den "Start Menu\\Programs"-Ordner des aktuellen Benutzers
    (das ist der Ordner, aus dem Windows u.a. die An-die-Taskleiste-anheften-
    und Startmenü-Kacheln speist).

    Nutzt SHGetFolderPathW mit CSIDL_PROGRAMS - diese API wird von Windows
    seit Windows 2000 bis einschließlich Windows 11 aus Kompatibilitäts-
    gründen unterstützt und liefert den Pfad auch bei umgeleiteten Profilen
    (z.B. Firmen-Domänen) korrekt.
    """
    CSIDL_PROGRAMS = 0x0002
    SHGFP_TYPE_CURRENT = 0

    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(260)
        result = ctypes.windll.shell32.SHGetFolderPathW(
            0, CSIDL_PROGRAMS, 0, SHGFP_TYPE_CURRENT, buf
        )
        if result == 0 and buf.value:
            return buf.value
    except Exception:
        pass

    # Fallback: Pfad ueber die APPDATA-Umgebungsvariable dynamisch ermitteln
    appdata = os.environ.get("APPDATA") or os.path.join(
        "C:\\Users", os.environ.get("USERNAME", ""), "AppData", "Roaming"
    )
    return os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs")


PIN_OK = "📌 Kachel vorhanden - sie startet jetzt den neuen Bau"
PIN_HINT = ('📌 Noch keine Kachel. Einmal anheften: Start > Alle Apps > {name} > Rechtsklick > '
            '"An Start anheften". Alte Kacheln mit Versionsnummer im Namen loesen.')


def start_tile_present(shortcut) -> bool:
    """Steht im Startmenue eine Kachel fuer diese Verknuepfung? Gelesen mit Export-StartLayout."""
    with tempfile.TemporaryDirectory() as tmp:
        layout = os.path.join(tmp, "layout.xml")
        subprocess.run(["powershell", "-NoProfile", "-Command", f"Export-StartLayout -Path '{layout}'"],
                       capture_output=True, timeout=60)
        if not os.path.exists(layout):
            return False
        with open(layout, encoding="utf-8", errors="ignore") as fh:
            text = fh.read().lower()
    return "\\" + os.path.basename(str(shortcut)).lower() in text


def check_start_tile(shortcut) -> None:
    """Meldet, ob die Kachel steht. Anheften kann das Skript sie nicht: Windows 10 laesst
    "An Start anheften" nur den Explorer ausfuehren, jedes andere Programm bekommt
    "Zugriff verweigert". Weil der Name der Verknuepfung keine Version traegt, folgt eine
    einmal angeheftete Kachel jedem weiteren Bau und startet immer die neueste Fassung.
    """
    name = os.path.splitext(os.path.basename(str(shortcut)))[0]
    if start_tile_present(shortcut):
        print(PIN_OK)
    else:
        print(PIN_HINT.format(name=name))


def create_shortcut(app_name, target_exe, working_dir):
    try:
        import pythoncom
        from win32com.shell import shell

        pythoncom.CoInitialize()  # 🔥 CRITICAL FIX

        target_exe = os.path.realpath(os.path.abspath(target_exe))

        if not os.path.exists(target_exe):
            raise FileNotFoundError(target_exe)

        shortcut_dir = get_start_menu_programs_dir()
        os.makedirs(shortcut_dir, exist_ok=True)
        shortcut_path = os.path.realpath(os.path.join(shortcut_dir, f"{app_name}.lnk"))

        shell_link = pythoncom.CoCreateInstance(
            shell.CLSID_ShellLink,
            None,
            pythoncom.CLSCTX_INPROC_SERVER,
            shell.IID_IShellLinkW
        )

        for _ in range(50):
            if os.path.exists(target_exe) and os.path.getsize(target_exe) > 0:
                break
            time.sleep(0.1)
        else:
            raise FileNotFoundError("EXE not ready yet: " + target_exe)

        shell_link.SetPath(target_exe)
        shell_link.SetWorkingDirectory(os.path.abspath(working_dir))
        shell_link.SetDescription(app_name)

        persist_file = shell_link.QueryInterface(pythoncom.IID_IPersistFile)
        persist_file.Save(shortcut_path, 0)

        print(f"🔗 Startmenue-Verknuepfung zeigt auf den neuen Bau: {shortcut_path}")
        check_start_tile(shortcut_path)

    except Exception as e:
        print(f"⚠ Shortcut creation failed: {e}")


# =========================
# PYINSTALLER BUILD
# =========================

def build_pyinstaller(exe_name):
    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--onefile",
        "--windowed",
        "--clean",
        f"--name={exe_name}",
        f"--distpath={OUTPUT_DIR}",
        f"--workpath={BUILD_DIR}",
        f"--specpath={BUILD_DIR}",           # die .spec verschwindet mit dem Arbeitsordner
        f"--icon={PROJECT_DIR / ICON_PATH}",
        f"--paths={PROJECT_DIR / 'src'}",
    ]
    for source, target in ASSET_PATHS.items():
        cmd.append(f"--add-data={PROJECT_DIR / source}{os.pathsep}{target}")
    for module in EXCLUDES:
        cmd.append(f"--exclude-module={module}")
    cmd.append(ENTRY_SCRIPT)

    print("\n🚀 Running build:\n")
    print(" ".join(cmd))
    print("\n", flush=True)

    subprocess.run(cmd, check=True)


def self_test(exe_path) -> bool:
    """Startet die fertige EXE einmal mit --self-test und zeigt ihren Bericht."""
    print("🔍 Selbsttest der EXE …", flush=True)
    with tempfile.TemporaryDirectory(prefix="splash_build_") as folder:
        report = Path(folder) / "bericht.txt"
        try:
            code = subprocess.run([str(exe_path), "--self-test", str(report)], timeout=SELF_TEST_TIMEOUT_S).returncode
        except subprocess.TimeoutExpired:
            print(f"❌ Keine Antwort nach {SELF_TEST_TIMEOUT_S} s")
            return False
        text = report.read_text(encoding="utf-8") if report.exists() else "Die EXE startet nicht (kein Bericht)"
    passed = code == 0 and text.startswith("OK")
    print(f"{'✅' if passed else '❌'} {text}")
    return passed


# =========================
# MAIN
# =========================

def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="Baut die EXE von SplashScreenStudio mit PyInstaller.")
    parser.add_argument("--no-shortcut", action="store_true", help="keine Startmenü-Verknüpfung anlegen")
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(argv)
    # Alle Pfade oben, git und PyInstaller arbeiten relativ zum Projektordner.
    os.chdir(PROJECT_DIR)
    print("🔧 Build started...")

    version = get_git_version()
    build_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    commit = _git("rev-parse", "--short", "HEAD")
    commit_url = get_git_commit_url()

    print(f"📦 Git Version: {version}")
    print(f"⏱ Build Time: {build_time}")
    print(f"🔗 Commit: {commit}")
    print(f"🌐 Commit URL: {commit_url}")
    if _git("status", "--porcelain"):
        print("⚠ Nicht alles ist committet: Die EXE enthält mehr als dieser Commit")

    exe_name = f"{APP_NAME}_{version.replace('+', '_').replace(' ', '_')}"
    exe_path = PROJECT_DIR / OUTPUT_DIR / f"{exe_name}.exe"

    write_version_file(version, build_time, commit, commit_url)
    try:
        build_pyinstaller(exe_name)
    except subprocess.CalledProcessError as exc:
        print(f"\n❌ Build abgebrochen: PyInstaller endete mit Code {exc.returncode}")
        return 1
    finally:
        shutil.rmtree(BUILD_DIR, ignore_errors=True)

    if not self_test(exe_path):
        print(f"\n❌ Die EXE ist nicht in Ordnung, die Verknüpfung bleibt beim alten Build: {exe_path}")
        return 1
    if not args.no_shortcut:
        create_shortcut(APP_NAME, str(exe_path), OUTPUT_DIR)

    print(f"\n✅ DONE: {exe_path} ({exe_path.stat().st_size / 1e6:.0f} MB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
