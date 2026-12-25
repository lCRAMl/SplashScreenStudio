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
- **Eigenständiges Programm:** Reiter „Video“ als erster Schritt (PNG-Sequenz → WebP mit dem Converter, danach öffnet sich das Video im Reiter „Fläche“), Bibliothek aus gemerkten Ordnern statt eines festen `assets/`, Einstellungen in `%APPDATA%\SplashScreenStudio\SplashScreenStudio.ini` (Bibliothek, Converter-Optionen, zuletzt benutzte Ordner, Fenster).
- Oberfläche aus QtControlsPyRS (Reiter, Knöpfe, Felder, Gruppen, Schieberegler, Statuszeile, Rückfragen im Halo-Stil), eingestellt in `gui/controls.py`; Fusion mit dunkler Palette wie APIImageGenerator. Der Splash-Tab ist eine Rollfläche mit Gruppen statt einer Werkzeugleiste.
- **Gebogene Fläche:** Abschnitt `shape` im Splash-Projekt (`curvature` in Grad, `focal` in px, 0 = geschätzt). Die Fläche wird als Zylinderstück vor der Sehne der vier Ecken gerechnet – Entzerren/Abwickeln, Schrift, Licht, Verdeckung und Link-Fläche folgen der Wölbung, konvex wie hohl. Brennweite aus der Orthogonalität der Vierecke, Seitenverhältnis der Sehne perspektivisch richtig. Im Studio: Gruppe „Form der Fläche“ mit gestrichelten Linien auf dem Zylinder zum Einpassen; die Text-Zone folgt dem Bogen. `splash_studio.bake.surface`: `SurfaceShape`, `SurfaceWarp`, `estimate_focal`, `metric_aspect`.
- **Drehen und Kippen der Schrift:** `TextSpec.rotation` (Grad, um die Mitte der Zone) und `TextSpec.tilt` (in die Tiefe gekippt, wie liegende Schrift); die Link-Fläche dreht und kippt mit. Felder „Drehen“ und „Kippen“ im Tab „Text & Look“.
- Overlay: `RENDER_VERSION` 2, die Form der Fläche gehört zum Cache-Schlüssel.
- Converter: Option „Längste Seite“ (Frames beim Laden verkleinern, vormultipliziertes Alpha), Ziel wird aus dem Quellordner vorgeschlagen, Kurzinfo zum PNG-Ordner; die Oberfläche ist `ConvertPanel` – im Studio und im eigenen Fenster `splash-convert`.
