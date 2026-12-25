# Changelog

Format nach [Keep a Changelog](https://keepachangelog.com/de/1.1.0/), Versionen nach [SemVer](https://semver.org/lang/de/).

## [0.1.0] – unveröffentlicht

Übernommen aus SplashScreenPython (Stand 4b9c8c7), dort entfernt: SplashScreenPython zeigt den Splash nur noch an.

### Neu
- Eigenes Paket `splash_studio` mit Startbefehlen `splash-studio`, `splash-convert`, `splash-make-project`, `splash-bake`, `splash-bake-preview`; `python -m splash_studio` startet das Studio.
- **Splash Studio** (vorher `tools/splash_studio.py`): Tabs „Fläche“ (vier Ecken setzen, Tracking im Hintergrund, Zeitleiste, Glättung, Anker des Laufzeit-Texts, `*.splash.json` speichern), „Text & Look“ (Analyse, Vorschläge, Live-Vorschau des gerechneten Textes, ziehbare Text-Zone, kritische Frames) und „Splash“ (alle `SplashConfig`-Werte, Splash zeigen, Testlauf wie AUTOBUILD, Config-Code, Log).
- `splash_studio.bake` (vorher `qt_splash.bake`): Text auf die Fläche rechnen – Gravur, Druck, Prägung, Heißfolie – mit Licht, Unschärfe, Verwischung und Rauschen jedes Frames; Overlay für den Build mit Cache. Schriften (SIL Open Font License): Cinzel, Marcellus, EB Garamond, Montserrat.
- `splash_studio.tracking` (vorher `tools/tracking_core.py`): vier Ecken Frame für Frame verfolgen, gegen den Keyframe nachkorrigiert, verdeckte Ecken geschätzt.
- `splash_studio.convert` (vorher `tools/convert_png_sequence_to_webp.py`): PNG-Sequenz → WebP mit Fortschritt pro Frame, Restzeit, Abbrechen; schreibt zuerst in eine Temp-Datei.
- `splash_studio.make_project` (vorher `tools/make_splash_project.py`).
