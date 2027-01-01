# Changelog

Format nach [Keep a Changelog](https://keepachangelog.com/de/1.1.0/), Versionen nach [SemVer](https://semver.org/lang/de/).

## [0.1.0] – unveröffentlicht

Übernommen aus SplashScreenPython (Stand 4b9c8c7), dort entfernt: SplashScreenPython zeigt den Splash nur noch an.

### Neu
- Eigenes Paket `splash_studio` mit Startbefehlen `splash-studio`, `splash-convert`, `splash-make-project`, `splash-bake`, `splash-bake-preview`; `python -m splash_studio` startet das Studio.
- **Splash Studio** (vorher `tools/splash_studio.py`): Fläche setzen und verfolgen, Text mit Live-Vorschau hineinrechnen, echten Splash zeigen (mit und ohne gerechneten Text), `*.splash.json` speichern.
- `splash_studio.bake` (vorher `qt_splash.bake`): Text auf die Fläche rechnen – Gravur, Druck, Prägung, Heißfolie – mit Licht, Unschärfe, Verwischung und Rauschen jedes Frames; Overlay für den Build mit Cache. Schriften (SIL Open Font License): Cinzel, Marcellus, EB Garamond, Montserrat.
- `splash_studio.tracking` (vorher `tools/tracking_core.py`): vier Ecken Frame für Frame verfolgen, gegen den Keyframe nachkorrigiert, verdeckte Ecken geschätzt.
- `splash_studio.convert` (vorher `tools/convert_png_sequence_to_webp.py`): PNG-Sequenz → WebP mit Fortschritt pro Frame, Restzeit, Abbrechen; schreibt zuerst in eine Temp-Datei.
- `splash_studio.make_project` (vorher `tools/make_splash_project.py`).
- **Eigenständiges Programm:** Bibliothek aus gemerkten Ordnern statt eines festen `assets/`, Einstellungen in `%APPDATA%\SplashScreenStudio\SplashScreenStudio.ini` (Bibliothek, Video-Optionen, zuletzt benutzte Ordner, Fenster).
- Oberfläche aus QtControlsPyRS (Knöpfe, Felder, Gruppen, Statuszeile, Rückfragen im Halo-Stil), eingestellt in `gui/controls.py`; Fusion mit dunkler Palette wie APIImageGenerator.
- **Gebogene Fläche:** Abschnitt `shape` im Splash-Projekt (`curvature` in Grad, `focal` in px, 0 = geschätzt). Die Fläche wird als Zylinderstück vor der Sehne der vier Ecken gerechnet – Entzerren/Abwickeln, Schrift, Licht, Verdeckung und Link-Fläche folgen der Wölbung, konvex wie hohl. Brennweite aus der Orthogonalität der Vierecke, Seitenverhältnis der Sehne perspektivisch richtig. Im Studio: Gruppe „Form der Fläche“ mit gestrichelten Linien auf dem Zylinder zum Einpassen; die Text-Zone folgt dem Bogen. `splash_studio.bake.surface`: `SurfaceShape`, `SurfaceWarp`, `estimate_focal`, `metric_aspect`.
- **Krümmung im Bild:** Griffe in der Mitte von Ober- und Unterkante ziehen den Bogen; nach den ersten vier Ecken werden Bogen und Krümmung aus dem Bild geschätzt und eingetragen (`estimate_shape`), auch per Knopf. Neuer Wert `bow` im Abschnitt `shape`: der sichtbare Bogen pro Frame, statt ihn aus der (gegen Klickfehler empfindlichen) Perspektive abzuleiten; Projekte ohne `bow` rechnen wie bisher.
- **Ecken in beliebiger Reihenfolge:** werden aufrecht sortiert – gegen den Uhrzeigersinn geklickt war der Text gespiegelt und die Wölbung verkehrt herum. „Oben weiterdrehen“ wählt eine andere Oberkante und richtet gespiegelte Projekte auf.
- **Keyframes:** ganze Fläche ziehen, „Keyframe hier setzen“ (K), Mausrad auf der Zeitleiste wechselt den Frame.
- **Drehen und Kippen der Schrift:** `TextSpec.rotation` (Grad, um die Mitte der Zone) und `TextSpec.tilt` (in die Tiefe gekippt, wie liegende Schrift); die Link-Fläche dreht und kippt mit. Felder „Drehen“ und „Kippen“ im Schritt „Text“.
- Overlay: `RENDER_VERSION` 2, die Form der Fläche gehört zum Cache-Schlüssel.
- **Vier Schritte statt Reiter:** Quelle → Fläche → Text → Fertigstellen, mit Schrittleiste (Haken und Hinweis, was fehlt). PNG-Ordner gehen direkt durch alle Schritte, umgewandelt wird erst beim Export. Selten Gebrauchtes ist eingeklappt, „Projekt speichern“ steht oben und in Schritt 4.
- **Export** (`splash_studio.export`): Video, Projekt und auf Wunsch Overlay in einen freien Ordner; Projekt wird an kleinere Videos und an von WebP zusammengefasste Frames angepasst. „Nur Video konvertieren“ geht ohne Fläche.
- **MP4 als Vorlage** (`splash_studio.video`): geht wie ein PNG-Ordner durch alle Schritte und wird beim Export zu WebP, mit der Bildrate des Videos oder weniger bei gleichem Tempo. Farben nach BT.709 richtig umgerechnet, schwankende Bildraten ausgeglichen, zu lange Videos mit Hinweis abgelehnt.
- **WebP auf mehreren Kernen:** Die Frames werden in Stücken gleichzeitig encodiert und ohne Verlust zusammengesetzt (`splash_studio.webp`), im Studio und in `splash-convert`. Standard für die Kompression ist jetzt 4 statt 6.
- **EXE:** `AUTOBUILD.py` nach dem Vorbild des APIImageGenerator – eine Datei, Version aus git im Fenstertitel, Icon, Selbsttest der fertigen EXE, Startmenü-Verknüpfung.
- **Verdeckte Ecken:** Ecke markieren (Ankreuzen oder Taste V), dann wird sie nicht gesucht, sondern aus dem sichtbaren Teil der ganzen Fläche berechnet (`track_corners(hidden=…)`). Ohne Markierung verfolgt das Studio wie bisher.
- **31 Schrifttechniken** in drei Gruppen (`bake/techniques.py`), z. B. Nur Schrift, Kontur, Neonröhre, Hologramm, LED, Chrom, Gold, Kreide, Stempel, Holzbrand; dazu Bewegungen (Flackern, Pulsieren, Lichtstreif, Schreiben). Galerie mit Vorschau auf der eigenen Fläche, Vorschläge nach Material. Neue `Look`-Werte `color2`, `size`, `animation`, `speed`. Fünf weitere Schriften (OFL).
- **Ziehfelder** statt Drehfelder: ziehen, Umschalt fein, Strg grob, Klick tippt, Doppelklick auf den Namen setzt zurück. Griffe im Bild für Zone, Drehung, Schriftgröße und Licht.
- Splash-Einstellungen (`SplashConfig`) werden im Projekt gespeichert und wieder geladen.
- Projekt passt nicht zum Medium: gleiche Bildfolge in anderer Größe wird umgerechnet, sonst lassen sich Schrift und Look übernehmen; das alte Projekt wird beim Speichern gesichert.
- Behoben: „Eigene Schrift …“ öffnete den Dateidialog sofort noch einmal. Fast gerade Flächen bekommen keine Krümmung mehr vorgeschlagen.
- Converter: Option „Längste Seite“ (Frames beim Laden verkleinern, vormultipliziertes Alpha), Ziel wird aus dem Quellordner vorgeschlagen, Kurzinfo zum PNG-Ordner; die Oberfläche ist `ConvertPanel` – im eigenen Fenster `splash-convert`.
