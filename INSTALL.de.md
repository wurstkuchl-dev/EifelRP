# Installation

[English](INSTALL.md) · **Deutsch** · [Zurück zur Übersicht](README.de.md)

EifelRP wird nicht wie ein normales Programm installiert. Du entpackst einen Ordner und startest es von dort. Das Spiel bleibt unverändert.

- [Installieren](#installieren)
- [Erste Fahrt](#erste-fahrt)
- [Umstieg vom Original](#umstieg-vom-original)
- [Aktualisieren](#aktualisieren)
- [Spielstand sichern](#spielstand-sichern)
- [Wenn etwas nicht klappt](#wenn-etwas-nicht-klappt)
- [Ohne Spiel ausprobieren](#ohne-spiel-ausprobieren)
- [Auf einem echten Handy oder Tablet](#auf-einem-echten-handy-oder-tablet)
- [VR mit OpenKneeboard (experimentell)](#vr-mit-openkneeboard-experimentell)
- [Entfernen](#entfernen)

## Installieren

**Du brauchst:** Windows 10 oder 11, Assetto Corsa EVO ab 0.10 und beim ersten Start eine Internetverbindung.

1. **Python installieren**, Version 3.10 oder neuer, von [python.org](https://www.python.org/downloads/). Auf der ersten Seite des Setups **„Add python.exe to PATH“** ankreuzen. Ist es schon da, überspring den Schritt.
2. Die Datei `eifelrp-career-v….zip` **[herunterladen](https://github.com/wurstkuchl-dev/EifelRP/releases/latest)**, nicht „Source code“.
3. **Entpacken**, und zwar in einen Ordner, in den du schreiben darfst, zum Beispiel `C:\Spiele\`. Nicht direkt aus der ZIP-Datei starten und nicht `C:\Programme` nehmen.
4. **`start_eifelrp.bat` doppelklicken.** Zeigt Windows eine blaue Warnung, auf **Weitere Informationen → Trotzdem ausführen** klicken. Das macht Windows bei vielen Dateien aus dem Internet.
5. Beim ersten Start werden das Python-Paket `pywebview` installiert und die Straßenkarte geladen. Lass das schwarze Fenster offen, darin läuft EifelRP.

Zum Beenden das schwarze Fenster schließen.

## Erste Fahrt

1. Spiel starten und **Eifel Free Roam** laden. Nur dort erscheint das Handy. Falls nicht, `F10` drücken.
2. Im Handy **Garage** öffnen und das kostenlose Startauto holen.
3. In der Garage im Spiel zum selben Auto wechseln. EifelRP liest nur mit und kann das nicht für dich tun. In einem Auto, das dir nicht gehört, bleiben Aufträge gesperrt.
4. Unter **Kurier** oder **Fahrgäste** einen Auftrag annehmen und der Karte folgen.

Gehen Klicks ins Spiel statt ins Handy, drück `ALT+M`. Größe, Position, Tasten und Sprache findest du unter **Einstellungen**.

## Umstieg vom Original

Deinen Fortschritt kannst du mitnehmen:

1. Das originale EifelRP schließen.
2. Diese Ausgabe in einen **eigenen** Ordner entpacken, nicht über das Original.
3. **Alle** Dateien mit dem Namen `eifel_rpg.db*` aus dem Ordner `data` des Originals in den Ordner `data` dieser Ausgabe kopieren. Es können bis zu drei sein, sie gehören zusammen.
4. Den alten Ordner als Sicherung behalten.

Starte nie beide gleichzeitig. Diese Ausgabe prüft das beim Start, das Original nicht.

## Aktualisieren

Ab der ersten Version mit eingebautem Update fragt EifelRP beim Start, wenn es eine neuere Version gibt: **Jetzt aktualisieren**, **Später** oder **Diese Version überspringen**. Es lädt die ZIP-Datei aus den GitHub-Releases dieses Projekts, prüft sie, sichert den Spielstand nach `data/backups/` und die alten Programmdateien nach `data/update/` und ersetzt die Programmdateien. Scheitert etwas, wird die alte Version zurückgespielt und startet wie gewohnt. Dateien, die du selbst geändert hast, werden genannt, bevor sie ersetzt werden. **Einstellungen → Updates** schaltet zwischen AUS, Fragen und Automatisch, `start_eifelrp.bat --no-update` überspringt die Prüfung einmal. Einen Schritt zurück: den Ordner `data/update/vorher-<Version>/` über den EifelRP-Ordner kopieren; hat die neuere Version den Spielstand umgestellt, zusätzlich die [Sicherung zurückholen](#spielstand-sichern): `data/backups/eifel_rpg.<Datum>.vorher-<Version>.db`.

Von Hand (einmal nötig, um das eingebaute Update zu bekommen, und immer möglich):

1. EifelRP schließen und den [Spielstand sichern](#spielstand-sichern).
2. Die neue ZIP-Datei herunterladen und über den vorhandenen Ordner entpacken. Sie enthält einen Ordner namens `EifelRP`, entpack sie also dorthin, wo dieser Ordner liegt. Dateien ersetzen, wenn Windows fragt.

Spielstand und Einstellungen bleiben erhalten, in der ZIP-Datei sind keine.

## Spielstand sichern

EifelRP schließen und **alle** Dateien mit dem Namen `eifel_rpg.db*` aus dem Ordner `data` an einen sicheren Ort kopieren. Die neuesten Änderungen können in einer zweiten Datei stehen, eine allein reicht also nicht. Zum Wiederherstellen die Dateien `eifel_rpg.db*` in `data` löschen und die gesicherten zurückkopieren.

EifelRP legt auch selbst Kopien an, in `data/backups/`: beim ersten Start des Tages (`daily`), vor dem Zurücksetzen der Karriere (`reset`), vor einem Update (`vorher-<Version>`) und bevor eine neue Version den Spielstand auf ein neues Format umstellt (`schema8` ist der Stand vor der Umstellung von Format 8). Die neuesten fünf bleiben, dazu die neueste je `schema`. Datum und Uhrzeit stehen im Dateinamen.

So holst du eine solche Kopie zurück:

1. EifelRP schließen.
2. In `data` die Dateien `eifel_rpg.db-wal` und `eifel_rpg.db-shm` löschen, falls vorhanden.
3. Die Sicherung als `eifel_rpg.db` nach `data` kopieren und die Datei dort ersetzen.

Nach einer `schema`-Kopie die alte Version starten, die neue würde den Spielstand sonst wieder umstellen. Eine Datei `data/eifel_rpg.v8.db` aus einer früheren Version bleibt liegen und lässt sich genauso zurückholen.

Von vorn anfangen: **Einstellungen → Karriere zurücksetzen**.

## Wenn etwas nicht klappt

Einige Meldungen der Startdateien sind nur auf Englisch.

| Problem | Lösung |
| :--- | :--- |
| „Python 3.10 or newer was not found“ | Python installieren (Schritt 1). Ist es schon da: Windows-Einstellungen → Apps → Erweiterte App-Einstellungen → App-Ausführungsaliase, dort `python.exe` und `python3.exe` ausschalten |
| „Could not install pywebview“ | Internetverbindung prüfen und neu starten. Oder `start_browser_only.bat` nehmen, das braucht kein `pywebview` |
| „EifelRP läuft schon“ | Das andere schwarze Fenster schließen, dann neu starten |
| Das Handy erscheint nicht | Ist Eifel Free Roam geladen? `F10` drücken. Hilft das nicht, das Spiel auf randloses Fenster stellen |
| Das Handy ist zeitweise weg | Das ist Absicht bei Alt+Tab, im Hauptmenü und in Wiederholungen |
| Das Handy blendet sich ständig ein und aus | Es läuft doppelt. Alle schwarzen EifelRP-Fenster schließen und einmal starten |
| Klicks gehen ins Spiel | `ALT+M` drücken |
| Aufträge sind gesperrt, am Auto steht „FREMD“ | Das Auto gehört dir in EifelRP nicht. Im Handy kaufen oder in der Garage im Spiel in ein eigenes wechseln |
| Das Handy ist zu klein oder zu groß | **Einstellungen → Handygröße** und **Textgröße** |
| Das Handy erscheint trotz allem nicht | `start_browser_only.bat` starten und `http://127.0.0.1:8765/` auf einem zweiten Bildschirm öffnen |

Hilft nichts davon, [melde das Problem](https://github.com/wurstkuchl-dev/EifelRP/issues/new/choose) mit dem Text aus dem schwarzen Fenster, gern auf Deutsch. Darin kann dein Windows-Benutzername stehen, entferne ihn vorher.

## Ohne Spiel ausprobieren

Im EifelRP-Ordner eine Eingabeaufforderung öffnen und eingeben:

```bat
start_eifelrp.bat --demo
```

Das Handy zeigt dann eine simulierte Fahrt. Die Demo hat einen **eigenen Spielstand** (`data/eifel_rpg_demo.db` und `data/pois_demo.json`), deine Karriere bleibt unberührt. Du kannst diese Dateien bei geschlossenem EifelRP jederzeit löschen. Einstellungen wie die Sprache gelten für Demo und echtes Spiel gemeinsam.

## Auf einem echten Handy oder Tablet

Auf dem Handy im Spiel **Einstellungen → Echtes Handy (WLAN-QR)** öffnen, den WLAN-Zugriff einschalten und den Code mit dem Gerät scannen. Es muss im selben Netzwerk sein. Alternativ mit `start_eifelrp.bat --lan` starten und die Adresse aus dem schwarzen Fenster öffnen. Fragt Windows nach der Firewall, nur **private** Netzwerke erlauben.

> Zugriff haben nur Geräte, die du über den QR-Code oder den vollständigen Link (er endet auf `?pair=…`) öffnest. Sie bleiben per Cookie gekoppelt. **Wer den Link hat, kann EifelRP bedienen**, also nicht weitergeben und nicht im Stream zeigen. Um alle Geräte zu trennen, den WLAN-Zugriff aus- und wieder einschalten und den neuen Code scannen. Umschalten geht nur am PC. Die Verbindung ist nicht verschlüsselt, und die Einstellung **bleibt auch nach einem Neustart an**, bis du sie wieder ausschaltest. Nutze das nur zu Hause, nicht in öffentlichen oder geteilten Netzen.

## VR mit OpenKneeboard (experimentell)

Das Handy ist ein normales Windows-Fenster und erscheint nicht im Headset. [OpenKneeboard](https://openkneeboard.com) kann es dort in zwei Tabs zeigen, **Karte** und **Handy**.

> **Noch nicht im Headset getestet.** OpenKneeboard nennt Spiele wie dieses (DirectX 12 mit OpenXR) selbst experimentell, Abstürze sind also möglich. Wenn du es ausprobierst, [schreib uns](https://github.com/wurstkuchl-dev/EifelRP/issues) gern, wie es lief.

**Einmalig:**

1. `start_eifelrp.bat` einmal starten, damit alles installiert ist, dann schließen.
2. OpenKneeboard installieren, einmal starten und wieder schließen.
3. Im EifelRP-Ordner eine Eingabeaufforderung öffnen. Der erste Befehl zeigt nur, was sich ändern würde, der zweite führt es aus:

   ```bat
   py -3 tools\openkneeboard_setup.py
   py -3 tools\openkneeboard_setup.py --write
   ```

   Er sichert zuerst deine OpenKneeboard-Einstellungen, ergänzt die zwei Tabs und setzt dein **erstes** Kneeboard nach links unten. Andere Tabs und Kneeboards bleiben. `--remove` nimmt die zwei Tabs wieder heraus.
4. In OpenKneeboard unter **Settings → Input** Lenkradtasten belegen: `Recenter VR` (die wichtigste), `Next tab` und `Show/hide`.

**Jede Fahrt:**

1. Headset verbinden und `start_vr.bat` doppelklicken. Das startet EifelRP und danach OpenKneeboard.
2. Spiel in VR starten und Eifel Free Roam laden.
3. Normal hinsetzen, geradeaus schauen und `Recenter VR` drücken. Das Handy sollte links unten neben dem Lenkrad sein und beim Hinsehen größer werden.

| Problem | Lösung |
| :--- | :--- |
| Ein Tab ist leer oder zeigt einen Fehler | EifelRP lief noch nicht. OpenKneeboard schließen und `start_vr.bat` nehmen |
| „Another EifelRP version is already running“ | Das originale EifelRP schließen, dann neu starten |
| Das Spiel stürzt in VR ab | OpenKneeboard schließen und ohne testen |
| Ansagen fehlen | Einmal ins Spielfenster klicken |

**Grenzen:** In VR gibt es keine Maus. Aufträge nimmst du am Bildschirm an, das Headset zieht mit. EifelRP muss auf dem normalen Port 8765 laufen.

## Entfernen

1. EifelRP schließen.
2. Falls du VR eingerichtet hast, zuerst `py -3 tools\openkneeboard_setup.py --remove` ausführen.
3. Den EifelRP-Ordner löschen. Damit ist auch dein Spielstand weg.
4. Wer mag, entfernt das Python-Paket mit `py -3 -m pip uninstall pywebview`.
