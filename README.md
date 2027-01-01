# SplashScreenStudio

Eigenständiges Programm, mit dem man Splash-Videos für [qt_splash](https://github.com/lCRAMl/SplashScreenPython) herstellt – von den PNG-Frames bis zum fertigen Video mit Splash-Projekt: PNG-Ordner oder Video öffnen, die Fläche festlegen, auf der der Text stehen soll (z. B. das Namensschild eines Pokals), Schrift und Technik wählen, den echten Splash ansehen, alles in den Ordner des Programms exportieren und beim Build eines Programms den Text in die Fläche rechnen.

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

Das Studio merkt sich Ordner der Bibliothek, Video-Optionen, zuletzt benutzte Ordner und die Fenstergröße in `%APPDATA%\SplashScreenStudio\SplashScreenStudio.ini`. Fertige Videos gehören ins jeweilige Programm, z. B. `APIImageGenerator\assets\splashvid\`; `assets/` im Repo ist nur eine Werkstatt (nicht in git) und beim ersten Start die Bibliothek.

## 3. Das Studio

Vier Schritte, oben in der Leiste. Ein Haken heißt erledigt, darunter steht jeweils, was noch fehlt. „Weiter“ und „Zurück“ oder Strg+1 … Strg+4 wechseln den Schritt.

**PNGs und MP4 muss man vorher nicht umwandeln.** Beide gehen direkt durch alle Schritte; das WebP entsteht erst am Ende beim Export.

**PNG-Ordner oder MP4?** Transparenz gibt es nur mit PNGs. Ohne transparente Stellen ist ein MP4 (H.264, hohe Bitrate) die viel kleinere Vorlage; der Text braucht keine Transparenz im Video, er liegt als Overlay darüber. Bildrate und Tempo kommen aus dem MP4, weniger „Bilder pro Sekunde“ lässt beim Export Frames weg. Sehr lange Videos lehnt das Studio ab (1920×1080: etwa 34 s bei 30 Bildern pro Sekunde). `qt_splash` spielt MP4 nicht ab; für die Splash-Vorschau legt das Studio die Bilder vorübergehend im Temp-Ordner ab.

**Zahlen einstellen:** Feld (oder seinen Namen) anfassen und nach links oder rechts ziehen. Umschalt = fein, Strg = grob, Klick = Zahl tippen, Doppelklick auf den Namen = Standardwert.

**1 Quelle:** PNG-Ordner, Video (MP4, WebP, GIF) oder Bild öffnen, auch per Drag & Drop. Darunter die *Bibliothek* mit allem aus den Ordnern, die man mit „Ordner +“ hinzufügt; „Ordner –“ nimmt den Ordner des gewählten Mediums wieder heraus, die Dateien bleiben. Liegt neben dem Medium ein Splash-Projekt, wird es geladen. Hat das Medium inzwischen eine andere Größe bei gleichem Format, wird es umgerechnet. Passt es gar nicht mehr (andere Frames, anderes Format), lassen sich Schrift und Look übernehmen; die Fläche setzt man neu, und das alte Projekt bleibt beim Speichern als `….splash.json.alt1` erhalten.

**2 Fläche:** In einem gut sichtbaren Frame die vier Ecken anklicken (Reihenfolge egal, das Studio sortiert sie aufrecht), das Tracking läuft im Hintergrund. Gut sind kleine, kontrastreiche Punkte wie Schrauben oder Kartenecken. Die Zeitleiste zeigt sichere (grün) und unsichere oder ungültige Frames (rot); dort eine Ecke oder die ganze Fläche ziehen, der Frame wird von selbst zum Keyframe („Keyframe hier setzen“ oder K hält die Lage unverändert fest). Mausrad auf der Zeitleiste wechselt den Frame. „Oben weiterdrehen“ macht die nächste Seite zur Oberkante. Mausrad im Bild zoomt, rechte Maustaste verschiebt, Umschalt + Ziehen setzt den Anker des Texts beim Start ohne Build, Strg+S (oder der Knopf oben rechts) speichert `<medium>.splash.json`. Eine vorhandene `.track.json` liefert die Textposition.

**Verdeckte Ecke** (Gruppe „Verdeckte Ecken“): Steht etwas vor einer Ecke, z. B. die Schulter einer Person vor einem Bilderrahmen, setzt man die Ecke dorthin, wo sich die verlängerten Kanten treffen würden, und kreuzt sie an (oder Maus auf die Ecke und V). Das Studio sucht sie dann nicht mehr, sondern verfolgt markante Punkte auf der ganzen sichtbaren Fläche und berechnet daraus alle vier Ecken. Was davor steht, bewegt sich anders und zählt nicht mit. Hat die Fläche zu wenig Details, gelten die drei sichtbaren Ecken. Die Markierung gilt für das ganze Video und steht im Projekt; ist eine Ecke nur kurz verdeckt, braucht man sie nicht. Die Schrift läuft nicht von selbst hinter die Person: Zone in Schritt 3 daneben legen.

**Gebogene Fläche** (Gruppe „Form der Fläche“): Für ein Schild, das um einen runden Sockel läuft, die *Krümmung* einstellen: Nach den ersten vier Ecken schlägt das Studio sie aus dem Bild vor (auch per Knopf „Krümmung vorschlagen“), den Bogen von Ober- und Unterkante zieht man an den türkisen Rauten in deren Mitte nach (die übrigen Frames wandern mit), die Gradzahl bestimmt, wie stark die Schrift zu den Rändern schmaler wird – wie viel Grad des Zylinders das Schild umfasst (> 0 gewölbt zum Betrachter, < 0 hohl, 0 flach). Die vier Ecken bleiben, wo das Tracking sie findet; im Bild liegen dann gestrichelte Linien auf dem Zylinder, und die Krümmung stimmt, wenn sie den Ober- und Unterkanten des Schilds folgen. Die Brennweite schätzt das Studio aus den Vierecken (je deutlicher die Perspektive, desto genauer), sie lässt sich auch vorgeben. Messung, Schrift, Licht, Verdeckung und Link-Fläche folgen der Wölbung in jedem Frame.

**3 Text:** Das Studio misst die Fläche (Licht, Schärfe, Rauschen, Glanz) und schlägt Technik, Farbe, Schrift, Lichtrichtung und eine freie Zone vor; hat das Projekt noch keinen Look, beginnt es mit diesen Vorschlägen. Die *Galerie* zeigt alle Techniken als kleines Bild auf der eigenen Fläche, „Passend“ die Vorschläge (★ = am besten); jede lässt sich wählen. Zu sehen sind nur die Regler, die bei der gewählten Technik etwas bewirken. „An die Fläche anpassen“ stimmt Farben und Werte neu ab. *Bewegung* lässt den Text flackern, pulsieren, aufblitzen oder sich schreiben.

Im Bild ziehen: Rahmen = Zone verschieben, Ecken = Zone größer oder kleiner, runder Griff = drehen (Umschalt: 15°-Schritte), weißes Dreieck = Schriftgröße, Sonne = Lichtrichtung (weiter innen = steiler). *Kippen* legt den Textblock in die Tiefe, wie liegende Schrift. „Prüfen“ zeigt die kleinste Versalhöhe und die Verdeckung, „Messung und kritische Frames“ springt zu den schwierigsten Stellen.

**4 Fertigstellen:**

- **Splash ansehen:** *mit gerechnetem Text* (F6) wie im gebauten Programm, über denselben Weg wie der Build; die Dateien landen in `%TEMP%\qt_splash_studio`, ein zweiter Lauf mit gleichem Stand kommt aus dem Cache. *Ohne gerechneten Text* (F5) wie beim Start aus dem Quellcode. Beides mit dem aktuellen, auch ungespeicherten Stand.
- **Video** (nur bei PNG-Ordnern und MP4): längste Seite, Bilder pro Sekunde, verlustfrei oder Qualität, Kompression, Wiederholungen. Encodiert wird auf mehreren Kernen gleichzeitig. Kompression 4 ist der Standard: 6 spart nur etwa 5 % und dauert bei transparenten Bildern oft 20-mal so lange.
- **Projekt speichern:** Fläche, Text, Technik und Splash-Einstellungen in `<medium>.splash.json` neben dem Medium, zum Weiterarbeiten.
- **Alles für den AUTOBUILD exportieren:** schreibt `<name>.webp` und `<name>.splash.json` in einen Ordner nach Wahl, z. B. `assets\splashvid` eines Programms; mehr braucht der Build nicht. Auf Wunsch kommt das gerechnete Overlay mit dem Beispieltext dazu. Vorhandene Dateien überschreibt das Studio nur nach Rückfrage, andere Programme ändert es nicht. Wird das Video kleiner oder fasst WebP gleiche Frames zusammen, passt der Export das Projekt an.
- **Nur Video konvertieren:** geht auch ohne Fläche und Text.
- Aufklappbar: Ablauf und Schließen, Fenster und Animation, Text ohne Build, Medien-Infos, Config-Code und Log. „Config-Code kopieren“ legt `SplashConfig(…)` mit den geänderten Werten in die Zwischenablage; ins Programm überträgt man ihn selbst.

Der Text (Name, Version, Zusatzzeile, Link-Text) ist nur ein Beispiel; beim Build kommen Name, Version, Build-Zeit und Commit aus der Build-Info. Eine leere Zusatzzeile steht für die Build-Zeit, „Aus Git“ holt Link-Text und URL vom aktuellen Commit.

## 4. Text auf die Fläche rechnen

Der Text wird **in** die Fläche gerechnet, mit dem Licht, der Unschärfe und dem Rauschen jedes einzelnen Frames.

| Gruppe | Techniken |
|---|---|
| Einfach & Grafik | Nur Schrift (`plain`), Kontur (`outline`), Schlagschatten (`shadow`), Farbverlauf (`gradient`), Farbbalken (`banner`), Milchglas (`glass`) |
| Licht & Leuchten | Neonröhre (`neon`), Neon-Glow (`glow`), LED-Anzeige (`led`), Hologramm (`hologram`), Glühendes Metall (`molten`), Hinterleuchtet (`backlit`) |
| Material & Handwerk | Gravur, blank (`engrave`), Gravur, gefüllt (`engrave_filled`), Laser / Ätzung (`laser`), Chrom (`chrome`), Goldbuchstaben (`gold`), Emaille (`enamel`), Druck (`print`), Siebdruck (`screenprint`), Aufkleber (`sticker`), Stempel (`stamp`), Tinte / Handschrift (`ink`), Kreide (`chalk`), Sprühfarbe (`spray`), Prägung, vertieft (`deboss`), Prägung, erhaben (`emboss`), Heißfolie (`foil`), Holzbrand (`burn`), In Stein gemeißelt (`stone`), Stickerei (`stitch`) |

Welche passt, hängt vom gemessenen Material ab (Metall, Karton, dunkle Fläche …); die Reihenfolge steht in `bake/techniques.py` (`RANKING`). Bewegungen (`animation`): `flicker`, `pulse`, `sweep`, `write`, mit `speed` Durchgängen pro Video. Eine neue Technik ist ein Eintrag im `CATALOG` mit einer Mal-Funktion.

**Gebogen:** Die vier Ecken eines Zylinderstücks liegen in einer Ebene (der Sehne). Aus deren Homographie und der Brennweite ergibt sich pro Frame die Lage im Raum; davor wölbt sich das Schild. Gerechnet wird auf der *abgewickelten* Fläche: Schrift auf ihr folgt dem Bogen, wird zu den Rändern schmaler und ist perspektivisch richtig. Wie stark sich Ober- und Unterkante biegen, steckt in der Perspektive nur schwach (halbe Pixel können es umkehren); der Bogen wird deshalb im Bild gemessen oder gezogen und als `bow` (Frame, Anteil der Sehnenlänge) im Abschnitt `shape` gespeichert. Ohne `bow` folgt er aus der Perspektive. Ob ein Schild gewölbt oder hohl ist, erkennt der Vorschlag nicht, er nimmt gewölbt an. Die Brennweite folgt aus der Bedingung, dass die Seiten eines Rechtecks im Raum senkrecht aufeinander stehen; das Seitenverhältnis der Sehne wird damit perspektivisch richtig bestimmt.

**Gemessen pro Video:** die *saubere Fläche* (Median aller entzerrten bzw. abgewickelten Frames), daraus Licht pro Frame; Schärfe pro Frame über das Verhältnis feiner zu mittlerer Details (unabhängig von wandernden Spiegelungen) und daraus mit der Bewegung aus dem Track die Verwischung; Rauschen; Verdeckung durch Finger & Co. über den Farbton (auf glänzendem Metall standardmäßig aus, weil gespiegelte Haut wie ein Finger aussieht).

**Schriften:** mitgeliefert unter der SIL Open Font License (Lizenz je Ordner in `src/splash_studio/bake/fonts/`): Cinzel, Marcellus, EB Garamond, Montserrat, Caveat, Pacifico, Orbitron, Bebas Neue, Allerta Stencil. Eine eigene Schrift geht als Pfad zu einer `.ttf`; der Build liest sie von dort.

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
- **Voraussetzung:** Das Projekt braucht Text- und Look-Einstellungen (Schritt „Text“ oder `splash-bake-preview … --save`); sonst bricht `bake_overlay` mit `BakeError` ab.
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

## 7. EXE bauen

```powershell
pip install -e ".[build]"      # einmalig: PyInstaller, pywin32
python AUTOBUILD.py
```

Erzeugt `output\SplashScreenStudio_<git-version>.exe` (eine Datei, Python ist nicht nötig) und legt die Startmenü-Verknüpfung „SplashScreenStudio“ an, die immer auf den neuesten Build zeigt. Aufbau wie `AUTOBUILD.py` im APIImageGenerator. Die Version kommt aus `git describe --tags`, ohne Tag aus `__version__`, Anzahl der Commits und Commit; sie steht im Fenstertitel. Nach dem Bauen prüft sich die EXE selbst (Schriften, MP4, Verfolgen, Export, Fenster) – erst danach wird die Verknüpfung umgestellt. `--no-shortcut` baut ohne Verknüpfung.

Die Einstellungen teilen sich EXE und Quellcode (`%APPDATA%\SplashScreenStudio`). Die Befehle aus Abschnitt 6 gibt es nur mit der Python-Installation, auch das `AUTOBUILD.py` anderer Programme braucht sie.

## 8. Entwicklung

```powershell
pytest
```

| Paket | Inhalt |
|---|---|
| `splash_studio.gui` | das Studio |
| `splash_studio.bake` | Analyse, Rendern, Schriften, Overlay |
| `splash_studio.tracking` | Frames laden, Fläche verfolgen und glätten |
| `splash_studio.convert` | PNG-Sequenz → WebP |
| `splash_studio.video` | MP4 lesen: Frames, Zeiten, Farben |
| `splash_studio.webp` | gleichzeitig encodierte WebP-Stücke zusammensetzen |
| `splash_studio.export` | Video und Projekt für ein Programm schreiben |
| `splash_studio.make_project` | Projekt ohne GUI |
