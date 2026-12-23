# EifelRP Career Edition

[English](README.md) · **Deutsch**

Eine Karriere für den Eifel Free Roam in **Assetto Corsa EVO**: ein Smartphone auf deinem Bildschirm mit Kurieraufträgen, Fahrgästen, Garage, Bankkonto und Navi. Diese Ausgabe ergänzt Stammgäste und eine deutsche Fassung.

> **Inoffizielle erweiterte Version von [EifelRP](https://github.com/stralec/EifelRP) von stralec**, auf Basis von v0.3.0. Das meiste hier stammt von dort. Probleme mit dieser Ausgabe bitte [hier melden](https://github.com/wurstkuchl-dev/EifelRP/issues), nicht beim Autor des Originals.

![Das Handy: Startseite, Karte, EifelBank und Einstellungen](docs/phone-de.png)

**[Herunterladen](https://github.com/wurstkuchl-dev/EifelRP/releases/latest)** · [Installation](INSTALL.de.md) · [Änderungen](CHANGELOG.md) (englisch) · [Mitmachen](CONTRIBUTING.md) (englisch)

## Was diese Ausgabe ergänzt

| Funktion | Was sie macht |
| :--- | :--- |
| **Stammgäste** | Fahrgäste merken sich deine letzte Fahrt. Ab 4,5★ werden sie Stammgäste, buchen öfter und zahlen bis zu 30 % mehr. Unter 3★ bleiben sie weg, bis du 5 weitere Aufträge erledigt hast. |
| **Sonderaufträge** | Neue Handy-App mit vier Auftragsarten: **Pannenhilfe** (schnell hin, helfen, manchmal abschleppen), **Testfahrt** (Rundkurs mit drei Prüfaufgaben, bezahlt nach Punkten), **Überführung** (ein fremdes Auto unbeschädigt ans Ziel bringen) und **Sammelfahrt** (zwei oder drei Fahrgäste, braucht genug Sitze). |
| **Probefahrt beim Händler** | Jedes Auto, das du nicht besitzt, 5, 10 oder 15 Minuten kostenlos fahren. Schaden und Überziehen kosten. Danach gibt es eine Zusammenfassung mit Kaufen-Knopf. |
| **Deutsche Fassung** | Oberfläche, Meldungen im Startfenster und Navi-Stimme. Die Sprache richtet sich nach Windows und lässt sich unter **Einstellungen → Sprache** ändern. |
| **Updates** | Fragt beim Start, wenn es eine neuere Version dieser Ausgabe gibt, und spielt sie ein, wenn du zustimmst. Der Spielstand wird vorher gesichert, die vorige Version bleibt liegen. In den Einstellungen auf Aus oder Automatisch umstellbar. |
| **Nur einmal starten** | Startet nicht, solange schon ein EifelRP läuft, auch nicht neben dem Original. |
| **VR (experimentell)** | Karte und Handy im Headset über OpenKneeboard. Noch nicht im Headset getestet. [Einrichtung](INSTALL.de.md#vr-mit-openkneeboard-experimentell) |

**Behoben gegenüber v0.3.0:** das abgeschnittene Handy bei einer Windows-Skalierung über 100 %.

Stammgäste lassen sich unter **Einstellungen** ausschalten.

## Änderungen am Original

Diese Ausgabe bleibt so nah wie möglich am Original, damit neue Versionen von EifelRP per Git übernommen werden können. Neues steckt in eigenen Dateien. Der Code des Originals wird nur dort angefasst, wo es eingehängt wird.

**Was sich anders spielt**

- **Fahrgastangebote:** Stammgäste ändern, wer dich bucht, wie weit gefahren wird und wie viel es gibt (bis zu 30 % mehr). Enttäuschte Fahrgäste bleiben eine Weile weg.
- **Mehr Aufträge:** Die Sonderaufträge sind neu und zählen für Rang und saubere Serie wie Kurier und Fahrgäste. Die bisherigen Aufträge bleiben unverändert.
- **Probefahrt:** neu im Händler. Fremde Autos fahren konntest du auch vorher, die Probefahrt bringt Uhr, Kosten und Zusammenfassung dazu.
- **Schlupflöcher geschlossen:** Der Lohn richtet sich nach der niedrigeren Autoklasse aus Annahme und Ankunft, Abbrechen nach der Abholung zählt als Fehlschlag, eine Nordschleife-Runde endet, wenn du die Strecke verlässt, Blitzer bleiben bei einem NurbTaxi-Auftrag aktiv, bis du auf der Strecke bist, und Mietrunden zählen auch ohne NurbTaxi-Lizenz.
- **Sicherer:** Fremde Webseiten und nicht gekoppelte Geräte erreichen die App nicht mehr, der WLAN-Zugriff braucht das Token aus dem QR-Code.
- **Alles andere ist unverändert:** Preise, Garage und die Aufträge selbst funktionieren wie im Original. Stammgäste lassen sich in den Einstellungen ausschalten. Einzelheiten stehen im [Changelog](CHANGELOG.md).

**Geänderte Dateien des Originals**

| Datei | Änderung |
| :--- | :--- |
| `backend/server.py` | lädt Stammgäste, Sonderaufträge, Probefahrt, Einstellungen und die deutsche Konsole. Nachrichten in der Konsole werden nicht mehr nach 90 Zeichen abgeschnitten. Ein Fehler in einem Durchlauf hält die Telemetrie nicht mehr an |
| `backend/database.py` | eigener Verlauf für Sonderaufträge |
| `backend/ws_server.py` | prüft, woher eine Anfrage kommt, trennt hängende Verbindungen |
| `backend/overlay.py` | verhindert einen zweiten Start, passt das Handy an die Windows-Skalierung an |
| `frontend/phone.html`, `frontend/index.html` | laden die deutschen Texte, die neuen Einstellungen und die VR-Ansicht |
| `frontend/phone.html`, `frontend/js/phone.js`, `frontend/phone.css` | App „Sonderaufträge“, Probefahrt im Händler, Anzeige laufender Sonderaufträge in Karte, Startseite und Dynamic Island |
| `start_eifelrp.bat`, `start_browser_only.bat` | prüfen beim Start, ob es eine neue Version dieser Ausgabe gibt |
| `tools/build_release_zip.py` | benennt das Archiv nach dieser Ausgabe, lässt `.github` weg |
| `README.md`, `CHANGELOG.md`, `ROADMAP.md` | beschreiben diese Ausgabe |

**Neue Dateien**

| Datei | Inhalt |
| :--- | :--- |
| `backend/driving_record.py` | Stammgäste |
| `backend/career_jobs.py` | Sonderaufträge und Probefahrt |
| `backend/pairing.py` | Kopplungs-Token für den WLAN-Zugriff |
| `backend/extras.py`, `frontend/js/extras.js` | Version, Sprache, Schalter in den Einstellungen |
| `backend/console_de.py`, `frontend/js/lang_de.js`, `frontend/audio/gps/de_*` | deutsche Konsole, Oberfläche und Navi-Stimme |
| `backend/update_check.py`, `backend/update_apply.py` | Prüfung auf neue Versionen beim Start, Laden und Einspielen eines neuen Release |
| `backend/single_instance.py` | Schutz gegen doppelten Start |
| `backend/webview_fit.py` | Korrektur für Windows-Skalierung über 100 % |
| `frontend/vr.html`, `frontend/js/vr_mode.js`, `start_vr.bat`, `tools/openkneeboard_setup.py` | VR über OpenKneeboard |
| `tools/gps_voice_de.py` | erzeugt die deutsche Navi-Stimme |
| `INSTALL*.md`, `README.de.md`, `CONTRIBUTING.md`, `THIRD_PARTY_NOTICES.md`, `docs/`, `.github/` | Doku und Meldevorlagen |

Alle Änderungen je Version stehen im [Changelog](CHANGELOG.md) (englisch).

## Was EifelRP bietet

- **Handy im Spiel:** schiebt sich über das Spiel, nur im Eifel Free Roam. Geht im Vollbild, randlos, im Fenster und mit drei Bildschirmen.
- **Navi:** Karte von oben, Satellitenbild, Tempolimit-Schilder, Blitzerwarnung, Abbiegehinweise mit Stimme, 27 markierte Orte.
- **Geld:** Du startest mit 5.000 €. Tanken, Reparaturen und Blitzer kosten.
- **Garage:** 77 Autos in 5 Klassen zum Kaufen und Eintauschen, mit Fahrtenbuch für jedes Auto. Das erste Startauto ist kostenlos.
- **Mietwagen:** ein Auto, das dir nicht gehört, mieten und frei auf Nordschleife und GP-Strecke fahren. Buchen und Stornieren vor der Abholung sind kostenlos. Jede Runde wird einzeln berechnet, eine GP-Runde kostet 30 % einer Nordschleife-Runde. Die Nordschleife-Runde wird erst ab T13 berechnet, hinter dem Abzweig zur GP-Strecke, die Anfahrt zur GP-Strecke ist also kostenlos. Eine berechnete Runde bleibt bezahlt, auch wenn du sie abbrichst. Reicht dein Guthaben für eine Runde nicht, wird sie weder berechnet noch gezählt, und du wirst gebeten, den Wagen zurückzugeben. Rückgabe ohne eine einzige Runde kostet eine GP-Runde. Abholung und Rückgabe gehen am Parkplatz der Touristenfahrten, im Historischen Fahrerlager und an den Garagen in der GP-Boxengasse. Überall sonst abseits der Strecken gilt: Wer länger als 45 Sekunden auf öffentlicher Straße fährt, zahlt 350 €, danach jede Minute 500 €, beim dritten Mal wird der Wagen eingezogen. Strafen, Abschleppen, Schaden und Mindestgebühr kosten höchstens dein Guthaben, der Rest wird erlassen. Eigene Autos bekommen auf der GP-Strecke keine Runden.
- **Aufträge:** Kurierfahrten, Fahrgäste mit Sternebewertung, 8 Sonderaufträge und NurbTaxi nach bestandener Prüfung auf der Nordschleife.
- **Radio:** 11 Sender aus der Region und eine Suche nach weiteren.

Ausführlich beschreibt das die [Projektseite des Originals](https://github.com/stralec/EifelRP#readme) (englisch).

## Schnellstart

Du brauchst Windows 10 oder 11, Assetto Corsa EVO ab 0.10 und [Python ab 3.10](https://www.python.org/downloads/). Beim Installieren von Python **„Add python.exe to PATH“** ankreuzen.

1. Datei `eifelrp-career-v….zip` [herunterladen](https://github.com/wurstkuchl-dev/EifelRP/releases/latest) und in einen Ordner deiner Wahl entpacken.
2. `start_eifelrp.bat` doppelklicken und das schwarze Fenster offen lassen.
3. Spiel starten und **Eifel Free Roam** laden. Dort erscheint das Handy.

Schritt für Schritt und mit Hilfe bei Problemen: **[Installation](INSTALL.de.md)**

## Bedienung

| Eingabe | Wirkung |
| :--- | :--- |
| `F10` | Handy zeigen oder wegstecken |
| `ALT+M` | zwischen Maus und Fahren wechseln |
| Rechtsklick auf die Karte | Ziel setzen |
| obere Handyleiste ziehen | Handy verschieben |

Beide Tasten lassen sich unter **Einstellungen** ändern.

## Startarten

| Was | Wie |
| :--- | :--- |
| Handy über dem Spiel | `start_eifelrp.bat` |
| Browser oder zweiter Bildschirm | `start_browser_only.bat`, dann `http://127.0.0.1:8765/` öffnen. Braucht kein zusätzliches Python-Paket |
| Echtes Handy oder Tablet | **Einstellungen → Echtes Handy (WLAN-QR)**, dann den Code scannen. Oder mit `start_eifelrp.bat --lan` starten. [Bitte den Hinweis lesen](INSTALL.de.md#auf-einem-echten-handy-oder-tablet) |
| Ohne Spiel ausprobieren | `start_eifelrp.bat --demo`. [Mit eigenem Spielstand](INSTALL.de.md#ohne-spiel-ausprobieren) |
| VR | `start_vr.bat` nach der [Einrichtung](INSTALL.de.md#vr-mit-openkneeboard-experimentell) |

Weitere Optionen stehen in der [englischen Fassung](README.md#ways-to-start).

## Sicherheit und Datenschutz

- **Liest nur mit:** EifelRP liest den Speicherbereich, den das Spiel dafür bereitstellt. Es ändert keine Spieldateien und schreibt nicht ins Spiel.
- **Bleibt auf deinem PC:** Dein Spielstand liegt im Ordner `data`. Solange du den WLAN-Zugriff nicht einschaltest (Einstellungen oder `--lan`), ist EifelRP nur von deinem PC aus erreichbar.
- **Internet:** Es gibt kein Konto und keine Auswertung deiner Nutzung. EifelRP lädt Karten, Satellitenbilder, Suchergebnisse, Radiosender und die Nummer der neuesten Version von den Diensten in den [Hinweisen zu Dritten](THIRD_PARTY_NOTICES.md) (englisch). Wie bei jeder Webseite sehen sie deine IP-Adresse.
- **Updates:** Mit deiner Zustimmung (oder ungefragt, wenn du Updates auf Automatisch stellst) lädt EifelRP die ZIP-Datei einer neueren Version, nur aus den Releases von `github.com/wurstkuchl-dev/EifelRP`, und ersetzt damit seine eigenen Programmdateien. Der Download wird gegen eine SHA-256-Prüfsumme geprüft, die mit dem Release veröffentlicht wird. Das schützt vor kaputten Downloads, nicht vor einem übernommenen GitHub-Konto. Im Ordner `data` wird nichts ersetzt. Abschalten: **Einstellungen → Updates → AUS** oder die Startoption `--no-update`. Ein Ordner mit `.git` wird nie verändert, dort kommt nur der Hinweis.

## Dank und Lizenz

Danke an [stralec](https://github.com/stralec) für EifelRP und dafür, dass es Open Source ist.

Veröffentlicht unter der [MIT-Lizenz](LICENSE). Karten, Stimmen und Radiosender: [Hinweise zu Dritten](THIRD_PARTY_NOTICES.md).

Dies ist ein inoffizielles Fanprojekt. Es gehört nicht zu Kunos Simulazioni, 505 Games oder der Nürburgring 1927 GmbH & Co. KG und wird von ihnen nicht unterstützt.
