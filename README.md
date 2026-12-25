# SplashScreenStudio

Eigenständiges Programm, mit dem man Splash-Videos für [qt_splash](https://github.com/lCRAMl/SplashScreenPython) herstellt – von den PNG-Frames bis zum fertigen Video mit Splash-Projekt: aus einer PNG-Sequenz ein animiertes WebP machen, die Fläche im Video festlegen, auf der der Text stehen soll (z. B. das Namensschild eines Pokals), Schrift und Look einstellen, den echten Splash testen und beim Build eines Programms den Text in die Fläche rechnen.

`qt_splash` zeigt das Ergebnis zur Laufzeit an und braucht dafür nur PyQt6. Alles, was numpy, OpenCV, Pillow oder scipy braucht, liegt hier.

Ergebnis für ein Programm:

| Datei | Inhalt |
|---|---|
| `splash.webp` | das Video |
| `splash.splash.json` | Splash-Projekt: Fläche (vier Ecken pro Frame), Anker des Laufzeit-Texts, Schrift und Look für das Overlay |
| `splash.overlay.webp` / `.json` | beim Build gerechneter Text (Name, Version, Build-Zeit, Commit) als Overlay; das Video bleibt unverändert |

---

## 1. Installation

```powershell
git clone https://github.com/lCRAMl/SplashScreenStudio.git
cd SplashScreenStudio
pip install -r requirements.txt          # qt-splash und qt-controls-pyrs aus git
pip install -e ".[test]"
```

Für die Entwicklung neben den Nachbarprojekten: `pip install -e ..\SplashScreenPython ..\QtControlsPyRS` danach, dann wirken Änderungen dort sofort. Die Bedienelemente kommen aus [QtControlsPyRS](https://github.com/lCRAMl/QtControlsPyRS), eingestellt in `gui/controls.py`; das Farbschema (Fusion, dunkel) ist dasselbe wie in APIImageGenerator.

## 2. Start

```powershell
splash-studio                                              # Studio mit der Bibliothek
splash-studio pfad\zu\splash.webp --show                   # Splash gleich zeigen
splash-studio --no-gui --message --auto-close 4000 --no-host   # nur der Splash, ohne Studio
python -m splash_studio                                    # dasselbe wie splash-studio
```

Das Studio merkt sich Ordner der Bibliothek, Converter-Optionen, zuletzt benutzte Ordner und die Fenstergröße in `%APPDATA%\SplashScreenStudio\SplashScreenStudio.ini`. Fertige Videos gehören ins jeweilige Programm, z. B. `APIImageGenerator\assets\splashvid\`; `assets/` im Repo ist nur eine Werkstatt (nicht in git) und beim ersten Start die Bibliothek.

## 3. Das Studio

Links die **Bibliothek**: Videos, Bilder und PNG-Ordner aus den Ordnern, die man mit „Ordner +“ hinzufügt (z. B. `assets\splashvid` jedes Programms); „Ordner –“ nimmt den Ordner des gewählten Mediums wieder heraus, die Dateien bleiben. Einzelne Dateien gehen per „Datei …“, „PNG-Ordner …“ oder Drag & Drop. In der Mitte der Frame mit Zeitleiste, rechts die Schritte als Reiter. Ist die Bibliothek leer, beginnt das Studio mit „Video“.

**„Video“:** PNG-Sequenz → animiertes WebP. Quellordner wählen (darunter steht, wie viele PNGs in welcher Größe), das Ziel schlägt das Studio vor (`<Ordnername>.webp` im zuletzt benutzten Zielordner), am besten gleich der `assets`-Ordner des Programms. Optionen: längste Seite (verkleinert beim Laden, mit vormultipliziertem Alpha, damit transparente Kanten keine Farbsäume bekommen), FPS, verlustfrei oder Quality, Method (0 schnell … 6 klein), Loop in der Datei. Fortschritt pro encodiertem Frame mit Restzeit und Abbrechen; die Ziel-Datei wird erst ersetzt, wenn alles fertig ist. Danach kommt der Zielordner in die Bibliothek, das Video öffnet sich, und es geht im Reiter „Fläche“ weiter.

**„Fläche“:** In einem gut sichtbaren Frame die vier Ecken anklicken (oben links, oben rechts, unten rechts, unten links), das Tracking läuft im Hintergrund. Gut sind kleine, kontrastreiche Punkte wie Schrauben oder Kartenecken. Die Zeitleiste zeigt sichere (grün) und unsichere oder ungültige Frames (rot); dort eine Ecke nachziehen, das wird ein Keyframe. Mausrad zoomt, rechte Maustaste verschiebt, Umschalt + Ziehen setzt den Anker des Laufzeit-Texts, Strg+S speichert `<medium>.splash.json`. Eine vorhandene `.track.json` liefert die Textposition.

**Gebogene Fläche** (Gruppe „Form der Fläche“): Für ein Schild, das um einen runden Sockel läuft, die *Krümmung* einstellen – wie viel Grad des Zylinders das Schild umfasst (> 0 gewölbt zum Betrachter, < 0 hohl, 0 flach). Die vier Ecken bleiben, wo das Tracking sie findet; im Bild liegen dann gestrichelte Linien auf dem Zylinder, und die Krümmung stimmt, wenn sie den Ober- und Unterkanten des Schilds folgen. Die Brennweite schätzt das Studio aus den Vierecken (je deutlicher die Perspektive, desto genauer), sie lässt sich auch vorgeben. Messung, Schrift, Licht, Verdeckung und Link-Fläche folgen der Wölbung in jedem Frame.

**„Text & Look“:** Das Studio misst die Fläche (Licht, Schärfe, Rauschen, Glanz) und schlägt Technik, Farbe, Schrift, Lichtrichtung und eine freie Zone vor; hat das Projekt noch keinen Look, beginnt es mit diesen Vorschlägen. Die Frame-Ansicht zeigt den Text so, wie der Build ihn rechnet („Gerechneten Text zeigen“), für jeden Frame. Die Text-Zone ist ein Rechteck auf der Fläche, dessen Ecken sich im Bild ziehen lassen. Knöpfe springen zu den kritischen Frames (kleinste/größte Fläche, schnellste Bewegung, unschärfster, hellster, dunkelster); „Prüfen“ zeigt die kleinste Versalhöhe und die Verdeckung. *Drehen* dreht den Textblock auf der Fläche um die Mitte der Zone, *Kippen* legt ihn in die Tiefe (um die waagerechte Achse, > 0 Oberkante weiter weg) – wie liegende Schrift; beides wirkt nach dem Einpassen.

**„Splash“:** alle Werte der `SplashConfig` (Laufzeit-Text, Ablauf und Durchläufe, Schließen, Fenster und Animation) und zwei Wege, den echten Splash zu zeigen:

- **Splash zeigen (F5):** wie beim Start aus dem Quellcode. Der Text wird zur Laufzeit gezeichnet und folgt dem Anker auf der Fläche, mit dem aktuellen, auch ungespeicherten Stand.
- **Testlauf wie AUTOBUILD (F6):** rechnet das Overlay mit dem eingestellten Text über denselben Weg wie der Build (`splash_studio.bake`) und zeigt den Splash damit. Die Dateien landen in einem Arbeitsordner unter `%TEMP%\qt_splash_studio`, nie neben dem Video; ein zweiter Testlauf mit gleichem Stand kommt aus dem Cache.

Der Text (Name, Version, Zusatzzeile, Link-Text) ist in „Text & Look“ und „Splash“ derselbe und nur ein Beispiel; beim Build kommen Name, Version, Build-Zeit und Commit aus der Build-Info. Eine leere Zusatzzeile steht für die Build-Zeit, „Aus Git“ holt Link-Text und URL vom aktuellen Commit. Die Medien-Infos zeigen Auflösung, Frames, Dauer pro Durchlauf, RAM-Bedarf und wohin der Laufzeit-Text gehört. „Config-Code kopieren“ legt `SplashConfig(…)` mit den geänderten Werten in die Zwischenablage. Meldungen von `qt_splash` (z. B. „Overlay ignoriert“) erscheinen im Log des Tabs.

## 4. Text auf die Fläche rechnen

Der Text wird **in** die Fläche gerechnet, als Gravur, Druck, Prägung oder Heißfolie, mit dem Licht, der Unschärfe und dem Rauschen jedes einzelnen Frames.

| Technik | passt auf | Wirkung |
|---|---|---|
| `engrave` / `engrave_filled` | Metall, Stein | Rille mit Licht- und Schattenkante; gefüllt mit Lack |
| `print` | Karton, Papier | Druckfarbe, Struktur und Licht der Fläche bleiben |
| `deboss` / `emboss` | Karton, Leder | Prägung vertieft bzw. erhaben, ohne Farbe |
| `foil` | Karton, dunkle Flächen | Heißfolie, glänzt mit dem Licht des Frames |

**Gebogen:** Die vier Ecken eines Zylinderstücks liegen in einer Ebene (der Sehne). Aus deren Homographie und der Brennweite ergibt sich pro Frame die Lage im Raum; davor wölbt sich das Schild. Gerechnet wird auf der *abgewickelten* Fläche: Schrift auf ihr folgt dem Bogen, wird zu den Rändern schmaler und ist perspektivisch richtig. Die Brennweite folgt aus der Bedingung, dass die Seiten eines Rechtecks im Raum senkrecht aufeinander stehen; das Seitenverhältnis der Sehne wird damit perspektivisch richtig bestimmt.

**Gemessen pro Video:** die *saubere Fläche* (Median aller entzerrten bzw. abgewickelten Frames), daraus Licht pro Frame; Schärfe pro Frame über das Verhältnis feiner zu mittlerer Details (unabhängig von wandernden Spiegelungen) und daraus mit der Bewegung aus dem Track die Verwischung; Rauschen; Verdeckung durch Finger & Co. über den Farbton (auf glänzendem Metall standardmäßig aus, weil gespiegelte Haut wie ein Finger aussieht).

**Schriften:** mitgeliefert unter der SIL Open Font License (Lizenz je Ordner in `src/splash_studio/bake/fonts/`): Cinzel, Marcellus, EB Garamond, Montserrat. Eine eigene Schrift geht als Pfad zu einer `.ttf`.

## 5. Overlay im Build eines Programms

Beim Build wird der echte Text (aus der Build-Info) gerechnet und als kleines Overlay neben das Video gelegt.

```python
from splash_studio.bake import TextContent
from splash_studio.bake.overlay import bake_overlay

result = bake_overlay(project_file, TextContent(name, version, (build_time,), f"Commit {commit}"), out_dir,
                      media=video)             # BakeError, wenn etwas nicht passt
```

```powershell
splash-bake assets\splashvid\splash.splash.json --out build\assets\splashvid `
    --name "API Image Generator" --version v2.9.7 --line "2026-12-21 21:01" --link "Commit 68dd390"
```

- **Abhängigkeit:** Das Programm braucht SplashScreenStudio nur zum Bauen (`requirements-dev.txt`), die EXE nicht.
- **Gleicher Text:** Der Splash benutzt das Overlay nur, wenn Name, Version, Zusatzzeilen, Link-Text und Versions-Format genau zu dem passen, was er zeigen soll; deshalb sollten Programm und Build den Text aus derselben Funktion nehmen.
- **Cache:** Gleiches Video, gleiche Fläche, gleiche Einstellungen und gleicher Text werden nicht neu gerechnet, weder im Zielordner noch in `cache_dir` / `--cache`.
- **Voraussetzung:** Das Projekt braucht Text- und Look-Einstellungen (Tab „Text & Look“ oder `splash-bake-preview … --save`); sonst bricht `bake_overlay` mit `BakeError` ab.
- Beim Pokal-Video (145 Frames, 960×1280) dauert das Rechnen etwa 15–18 s; das Overlay hat 318×118 px und 3–4 MB.

## 6. Kommandozeile

| Befehl | Zweck |
|---|---|
| `splash-studio` | das Studio (siehe oben) |
| `splash-convert` | PNG-Sequenz → animiertes WebP; Fortschritt pro encodiertem Frame mit Restzeit, abbrechbar |
| `splash-make-project VIDEO --frame 25 --corners x,y x,y x,y x,y` | Splash-Projekt ohne GUI: vier Ecken in einem Frame, verfolgt über alle Frames |
| `splash-bake-preview PROJEKT [--technique print --color "#2a1a0c"] [--save]` | Fläche messen, Vorschläge, Text in die kritischen Frames rechnen, Bild `<projekt>.preview.png` |
| `splash-bake PROJEKT --out ORDNER --name … [--version …] [--line …] [--link …]` | Overlay für den Build |

**Verfolgung der Fläche:** Frame für Frame, gegen den Keyframe nachkorrigiert (keine Drift), verdeckte Ecken werden aus den drei sichtbaren geschätzt.

## 7. Entwicklung

```powershell
pytest
```

| Paket | Inhalt |
|---|---|
| `splash_studio.gui` | das Studio |
| `splash_studio.bake` | Analyse, Rendern, Schriften, Overlay |
| `splash_studio.tracking` | Frames laden, Fläche verfolgen und glätten |
| `splash_studio.convert` | PNG-Sequenz → WebP |
| `splash_studio.make_project` | Projekt ohne GUI |
