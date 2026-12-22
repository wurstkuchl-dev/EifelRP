"""
EifelRP Career Edition - German console messages (not part of upstream EifelRP).

Translates on output only: install() wraps sys.stdout, all print() calls stay English.
Active only while the interface language is German, see backend/extras.py.

LINES:  messages that only appear in the console. {n} number, {e} money amount,
        {x}/{y}/{z} any text. Several numbers: {n1}, {n2} ...
        Only {t} is translated again, using the texts of the phone interface.
Game messages (jobs, fines, texts) come from frontend/js/lang_de.js.
Unknown text, and anything that fails to translate, is printed unchanged.
"""

from __future__ import annotations

import json
from pathlib import Path
import re
import sys
from typing import Any

from backend import extras

LANG_FILE = Path(__file__).resolve().parent.parent / "frontend" / "js" / "lang_de.js"

LINES: list[tuple[str, str]] = [
    # Sicherungen (backend/backups.py)
    ("[Backup] Could not back up the save: {x}", "[Sicherung] Der Spielstand konnte nicht gesichert werden: {x}"),
    ("[Backup] The save looks damaged, older backups in {x} are kept.", "[Sicherung] Der Spielstand wirkt beschädigt, ältere Sicherungen in {x} bleiben erhalten."),
    # Startblock
    ("  EIFELRP v{x} — Companion Server (DEMO MODE (synthetic Eifel drive))", "  EIFELRP v{x} — Server (DEMO: simulierte Fahrt)"),
    ("  EIFELRP v{x} — Companion Server (LIVE ACE 0.10 (read-only))", "  EIFELRP v{x} — Server (LIVE mit AC EVO 0.10, liest nur mit)"),
    ("  EIFELRP v{x} — Companion Server (DEMO MODE)", "  EIFELRP v{x} — Server (DEMO: simulierte Fahrt)"),
    ("  Demo save : separate from your career, delete it any time", "  Demo-Stand: getrennt von deiner Karriere, kann jederzeit gelöscht werden"),
    ("  EIFELRP v{x} — Companion Server", "  EIFELRP v{x} — Server (LIVE mit AC EVO, liest nur mit)"),
    ("  Notice    : Port {n} was busy or reserved by Windows — using port {n2}", "  Hinweis   : Port {n} ist belegt oder von Windows reserviert — nutze Port {n2}"),
    ("  Dashboard : {x}", "  Übersicht : {x}"),
    ("  Overlay   : {x}", "  Overlay   : {x}"),
    ("  Phone Web : {x}", "  Handy     : {x}"),
    ("  Pin Hotkey: [{x}] (works globally while driving in ACE)", "  Ort-Taste : [{x}] (geht auch während der Fahrt)"),
    ("  POIs      : {n} loaded (+{n2} ACE starter presets seeded)", "  Orte      : {n} geladen (davon {n2} Startorte neu angelegt)"),
    ("  POIs      : {n} loaded", "  Orte      : {n} geladen"),
    ("  EifelBank : {e}", "  EifelBank : {e}"),
    ("  Database  : {x}", "  Spielstand: {x}"),
    ("  POIs JSON : {x}", "  Ortsliste : {x}"),
    ("  Press Ctrl+C to stop.", "  Beenden mit Strg+C."),
    ("  Phone UI  : [{x}] Slide Up/Hide | [{y}] Mouse/Drive Mode | [{z}] Quick-Pin", "  Tasten    : [{x}] Handy zeigen/verstecken | [{y}] Maus/Fahren | [{z}] Ort speichern"),
    ("  Phone UI  : [{x}] Slide Up/Hide | [{y}] Mouse/Drive Mode", "  Tasten    : [{x}] Handy zeigen/verstecken | [{y}] Maus/Fahren"),
    ("  Display   : Fullscreen / Borderless ({x}) (anchor: {t})", "  Anzeige   : Vollbild / randlos ({x}) (Position: {t})"),
    ("  Display   : Windowed ({x}) (anchor: {t})", "  Anzeige   : Fenster ({x}) (Position: {t})"),
    ("  Display   : Triple / Spanned ({x}) (anchor: {t})", "  Anzeige   : Drei Bildschirme ({x}) (Position: {t})"),
    ("  Display   : {t} (anchor: {t2})", "  Anzeige   : {t} (Position: {t2})"),
    ("  Real Phone: {x}  (same Wi-Fi / LAN)", "  Smartphone: {x}  (im selben WLAN)"),
    ("  Overlay UI: {x}  (PC only; run --lan for real phone)", "  Im Browser: {x}  (nur an diesem PC, fürs Smartphone mit --lan starten)"),
    ("  Overlay UI: {x}  (PC only; enable Real Phone QR in Settings)", "  Im Browser: {x}  (nur an diesem PC, fürs Smartphone in den Einstellungen „Echtes Handy“ einschalten)"),
    ("Server stopped cleanly.", "Server beendet."),

    # Update beim Start
    ("  Update check: switched off.", "  Update-Prüfung: ausgeschaltet."),
    ("  Update check: own version not readable, skipped.", "  Update-Prüfung: eigene Version nicht lesbar, übersprungen."),
    ("  Update check: no answer from GitHub, skipped.", "  Update-Prüfung: keine Antwort von GitHub, übersprungen."),
    ("  Update check: answer not readable, skipped.", "  Update-Prüfung: Antwort nicht lesbar, übersprungen."),
    ("  Update check: {x} is available, you chose to skip it.", "  Update-Prüfung: {x} ist erschienen, wird auf deinen Wunsch übersprungen."),
    ("  EifelRP Career Edition {x} is up to date.", "  EifelRP Career Edition {x} ist aktuell."),
    ("  NEW VERSION: {x} is available (you have {y}).", "  NEUE VERSION: {x} ist erschienen (du hast {y})."),
    ("  To update, extract the ZIP over this folder. Your save game stays.", "  Zum Aktualisieren die ZIP-Datei über diesen Ordner entpacken. Dein Spielstand bleibt."),
    ("  This folder is a git checkout, update it with git.", "  Dieser Ordner ist ein Git-Checkout, bitte mit Git aktualisieren."),
    ("\r  Continuing in {n} s (any key skips)  ", "\r  Weiter in {n} s (beliebige Taste überspringt)  "),
    ("  Cannot tell whether you changed program files. The update replaces them, a copy is kept.",
     "  Ob du Programmdateien geändert hast, lässt sich nicht feststellen. Das Update ersetzt sie, eine Kopie bleibt."),
    ("  You changed these files, the update replaces them (a copy is kept): {x}", "  Diese Dateien hast du geändert, das Update ersetzt sie (eine Kopie bleibt): {x}"),
    ("  [1] Update now   [2] Later   [3] Skip this version", "  [1] Jetzt aktualisieren   [2] Später   [3] Diese Version überspringen"),
    ("\r  Your choice (later in {n} s)  ", "\r  Deine Wahl (in {n} s: später)  "),
    ("  The update also replaces these files, a copy is kept: {x}", "  Das Update ersetzt auch diese Dateien, eine Kopie bleibt: {x}"),
    ("  [1] Replace them   [2] Do not update", "  [1] Ersetzen   [2] Nicht aktualisieren"),
    ("\r  Your choice (no update in {n} s)  ", "\r  Deine Wahl (in {n} s: kein Update)  "),
    ("  {x} is skipped. You will be asked again for the next version.", "  {x} wird übersprungen. Gefragt wird erst wieder bei der nächsten Version."),
    ("  Update: later. You will be asked again at the next start.", "  Update: später. Beim nächsten Start wird wieder gefragt."),
    ("  Update: EifelRP is running, not installed now.", "  Update: EifelRP läuft gerade, wird jetzt nicht eingespielt."),
    ("  Update: another start is installing an update, waiting ...", "  Update: Ein anderer Start spielt gerade ein Update ein, warte ..."),
    ("  Update: downloading {x} ...", "  Update: {x} wird geladen ..."),
    ("  Update: download verified, saving the old version ...", "  Update: Download geprüft, alte Version wird gesichert ..."),
    ("  Update: {x} is already installed.", "  Update: {x} ist schon eingespielt."),
    ("  Update: the last one was interrupted, the old version was restored.", "  Update: Das letzte wurde unterbrochen, die alte Version ist wiederhergestellt."),
    ("  Update installed: {x}. The old version is in {y}.", "  Update eingespielt: {x}. Die alte Version liegt in {y}."),
    ("  The required Python packages have changed. If EifelRP does not start: {x}", "  Die benötigten Python-Pakete haben sich geändert. Falls EifelRP nicht startet: {x}"),
    ("  Update cancelled, {x} starts.", "  Update abgebrochen, {x} startet."),
    ("  Update failed: {x}", "  Update fehlgeschlagen: {x}"),
    ("  Nothing was changed, {x} starts.", "  Es wurde nichts geändert, {x} startet."),
    ("  [ERROR] An update failed and the old version could not be restored completely.",
     "  [FEHLER] Ein Update ist fehlgeschlagen, die alte Version ließ sich nicht ganz wiederherstellen."),
    ("          Close all programs that use this folder and start again. Your save is unchanged.",
     "          Schließe alle Programme, die diesen Ordner benutzen, und starte neu. Dein Spielstand ist unverändert."),
    ("          If that does not help, extract the release ZIP over this folder.", "          Hilft das nicht, entpacke die Release-ZIP über diesen Ordner."),

    # Bereitschaft und Fehler
    ("[Overlay] Armed — enter Eifel Free Roam in Assetto Corsa EVO to use the phone (auto-hides on Alt+Tab, main menu, replays & other modes).",
     "[Overlay] Bereit — das Handy erscheint, sobald du in AC EVO im Eifel Free Roam bist (bei Alt+Tab, im Hauptmenü, in Wiederholungen und anderen Modi ist es ausgeblendet)."),
    ("[Overlay] ERROR: Could not obtain Win32 window handle.", "[Overlay] FEHLER: Das Handy-Fenster wurde nicht gefunden."),
    ("[Overlay] ERROR: Backend failed to bind port {n}. Check if another EifelRP window is open, Windows reserved the port (Hyper-V/WSL), or antivirus/firewall is blocking python.exe.",
     "[Overlay] FEHLER: Der Server konnte Port {n} nicht öffnen. Prüfe, ob EifelRP schon läuft, ob Windows den Port reserviert hat (Hyper-V/WSL) oder ob Virenscanner oder Firewall python.exe blockieren."),
    ("[Overlay] ERROR: Backend did not respond on {x}.", "[Overlay] FEHLER: Der Server antwortet nicht auf {x}."),
    ("[Server] ERROR: Could not bind local port {n}: {x}", "[Server] FEHLER: Port {n} lässt sich nicht öffnen: {x}"),
    ("[Server] Tip: Check if another EifelRP window is open, try '--port 18765', or allow python.exe in Windows Firewall / antivirus.",
     "[Server] Tipp: Prüfe, ob EifelRP schon läuft, starte mit „--port 18765“ oder erlaube python.exe in Firewall und Virenscanner."),
    ("[Hotkey {x}] callback error: {y}", "[Taste {x}] Fehler: {y}"),
    ("[Hotkey {x}] {t}", "[Taste {x}] {t}"),
    ("[LAN] Wi-Fi Real Phone ENABLED -> {x}", "[LAN] Echtes Handy per WLAN EINGESCHALTET -> {x}"),
    ("[LAN] Wi-Fi Real Phone DISABLED -> {x}", "[LAN] Echtes Handy per WLAN AUSGESCHALTET -> {x}"),
    ("[LAN] Pair a phone with the QR code in the phone under Settings > Real Phone (the link alone is refused).",
     "[LAN] Handy mit dem QR-Code koppeln: im Handy unter Einstellungen > Echtes Handy (der Link allein wird abgelehnt)."),
    ("  [LAN] Pair a phone with the QR code in the phone under Settings > Real Phone (the link alone is refused).",
     "  [LAN] Handy mit dem QR-Code koppeln: im Handy unter Einstellungen > Echtes Handy (der Link allein wird abgelehnt)."),
    ("[LAN] Phone WebSocket connected from {x}", "[LAN] Handy per WebSocket verbunden: {x}"),
    ("[LAN] Phone WebSocket error ({x}): {y}", "[LAN] Handy-WebSocket Fehler ({x}): {y}"),
    ("[LAN] Phone WebSocket disconnected ({x})", "[LAN] Handy per WebSocket getrennt ({x})"),

    # Straßenkarte
    ("[Map Vectors] Downloading Eifel roads/buildings/fields from OpenStreetMap...", "[Karte] Straßen, Gebäude und Felder der Eifel werden von OpenStreetMap geladen..."),
    ("[Map Vectors] Cached {x}: {n} roads ({n2} raceway), {n3} buildings, {n4} land areas, {n5} villages.",
     "[Karte] Gespeichert in {x}: {n} Straßen (davon {n2} Rennstrecke), {n3} Gebäude, {n4} Flächen, {n5} Orte."),
    ("[Map Vectors] Download failed: {x}", "[Karte] Download fehlgeschlagen: {x}"),

    # Spielmeldungen
    ("[Special Jobs] Could not build a {x} offer: {y}", "[Sonderaufträge] Angebot ({x}) fehlgeschlagen: {y}"),
    ("[Special Jobs] Refill failed: {x}", "[Sonderaufträge] Neues Angebot fehlgeschlagen: {x}"),
    ("[Special Jobs] Offer generation failed: {x}", "[Sonderaufträge] Neue Angebote fehlgeschlagen: {x}"),
    ("[Contracts] Offer generation failed: {x}", "[Aufträge] Neue Angebote fehlgeschlagen: {x}"),
    ("[Contracts] Single-slot offer refill failed: {x}", "[Aufträge] Neues Angebot fehlgeschlagen: {x}"),
    ("[NurbTaxi] Accepted '{t}': {t2} -> {t3} ({n} km, {e})", "[NurbTaxi] Angenommen: „{t}“: {t2} → {t3} ({n} km, {e})"),
    ("[Rides] Accepted '{t}': {t2} -> {t3} ({n} km, {e})", "[Fahrgäste] Angenommen: „{t}“: {t2} → {t3} ({n} km, {e})"),
    ("[Contracts] Accepted '{t}': {t2} -> {t3} ({n} km, {e})", "[Aufträge] Angenommen: „{t}“: {t2} → {t3} ({n} km, {e})"),
    ("[Quests] Accepted '{t}' ({t2} · {e})", "[Sonderauftrag] Angenommen: „{t}“ ({t2} · {e})"),
    ("[Economy] Repair prompt: {t} ({n} dmg · {e})", "[Bank] Reparatur möglich: {t} ({n} Schaden · {e})"),
    ("[POI Pinned ({x})] #{n} '{t}' [{t2}] @ ({y})", "[Ort gespeichert] Nr. {n} „{t}“ [{t2}] bei ({y})"),
    ("[Economy] {t} — {t2}", "[Bank] {t} — {t2}"),
    ("[Nordschleife] {t} — {t2}", "[Nordschleife] {t} — {t2}"),
    ("[Garage] {t} — {t2}", "[Garage] {t} — {t2}"),
    ("[EifelRentals] {t} — {t2}", "[Mieten] {t} — {t2}"),
    ("[Contracts] {t} — {t2}", "[Aufträge] {t} — {t2}"),
    ("[Messages] {t}: {t2}", "[Nachricht] {t}: {t2}"),
    ("[Quests] {t}: {t2}", "[Sonderauftrag] {t}: {t2}"),
]

# Einzelne Wörter, die nur im Startfenster vorkommen
WORDS: dict[str, str] = {
    "auto": "automatisch",
    "full_left": "ganz links",
    "full_right": "ganz rechts",
    "custom": "eigene",
    "Desktop (ACE not found)": "Desktop (AC EVO läuft nicht)",
}

_CLASSES = {"n": r"[-+−~<]?\d[\d.,:]*", "e": r"[-+−~]?€\d[\d.,]*k?", "k": r"[A-Z][A-Z0-9+]*"}
_STR = r'"(?:[^"\\]|\\.)*"'


def _rule(en: str, de: str) -> tuple[re.Pattern[str], list[str], str]:
    names: list[str] = []
    src = ""
    for part in re.split(r"(\{\w+\})", en):
        if re.fullmatch(r"\{\w+\}", part):
            names.append(part[1:-1])
            src += "(" + _CLASSES.get(part[1], ".+?") + ")"
        else:
            src += re.escape(part)
    return re.compile(src, re.S), names, de


def _load_phone_texts() -> tuple[dict[str, str], list[tuple[re.Pattern[str], list[str], str]]]:
    """Read TEXTS and PATTERNS from lang_de.js so every text is maintained only once."""
    js = LANG_FILE.read_text(encoding="utf-8")
    texts_js, rest = js.split("const TEXTS = {", 1)[1].split("const PATTERNS = [", 1)
    patterns_js = rest.split("\n  ];", 1)[0]
    texts = {json.loads(a): json.loads(b) for a, b in re.findall(rf"({_STR})\s*:\s*({_STR})", texts_js)}
    pairs = re.findall(rf"\[\s*({_STR})\s*,\s*({_STR})\s*,?\s*\]", patterns_js)
    return texts, [_rule(json.loads(a), json.loads(b)) for a, b in pairs]


class Translator:
    def __init__(self) -> None:
        self.lines = [_rule(en, de) for en, de in LINES]
        try:
            self.texts, self.rules = _load_phone_texts()
        except Exception:
            self.texts, self.rules = {}, []  # only the game messages stay English then
        self.texts = {**self.texts, **WORDS}

    def _apply(self, rules: list, s: str, nested: str) -> str | None:
        for rx, names, de in rules:
            m = rx.fullmatch(s)
            if m:
                val = {n: self.words(v) if n[0] in nested else v for n, v in zip(names, m.groups())}
                return re.sub(r"\{(\w+)\}", lambda k: val[k.group(1)], de)
        return None

    def _direct(self, s: str) -> str | None:
        if s in self.texts:
            return self.texts[s]
        return self._apply(self.rules, s, "xyz")

    def words(self, s: str) -> str:
        hit = self._direct(s)
        if hit is not None:
            return hit
        # like lang_de.js: brackets only around a whole known text, otherwise split at " · "
        deco = re.fullmatch(r'([("“]*)(.*?)([)"”]*)', s, re.S)
        if deco and deco.group(2) and deco.group(2) != s:
            inner = self._direct(deco.group(2))
            if inner is not None:
                return deco.group(1) + inner + deco.group(3)
        tail = re.fullmatch(r"(.*?) \(([^()]*)\)(.*)", s, re.S)
        if tail:
            inner = self.words(tail.group(2))
            if inner != tail.group(2):
                return f"{self.words(tail.group(1))} ({inner}){self.words(tail.group(3))}"
        parts = re.split(r"(\s*[·\n]\s*)", s)
        if len(parts) > 1:
            return "".join(p if i % 2 or not p else self.words(p) for i, p in enumerate(parts))
        return s

    def line(self, s: str) -> str:
        hit = self._apply(self.lines, s, "t")
        if hit is None:
            return s
        return hit if re.search(r"://|:\\", hit) else _numbers(hit)


def _numbers(s: str) -> str:
    """€1,234.50 -> 1.234,50 € und 3.5 km -> 3,5 km (same as lang_de.js)"""
    s = re.sub(
        r"€\s?(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d+))?(k?)",
        lambda m: m[1].replace(",", ".") + (f",{m[2]}" if m[2] else "") + m[3] + " €",
        s,
    )
    return re.sub(r"(?<![\d.])(\d+)\.(\d+)(?=\s?(?:km|kg|L|s|m)\b|\s?[★×%])", r"\1,\2", s)


class _GermanStdout:
    """Passes everything through to the real stdout and only translates write()."""

    def __init__(self, stream: Any, translator: Translator) -> None:
        self._stream = stream
        self._translator = translator

    def write(self, text: str) -> int:
        if not extras.is_german():
            return self._stream.write(text)
        try:
            out = "\n".join(self._translate(part) for part in text.split("\n"))
        except Exception:
            out = text
        self._stream.write(out)
        return len(text)

    def _translate(self, part: str) -> str:
        return self._translator.line(part) if part.strip() else part

    def __getattr__(self, name: str) -> Any:
        return getattr(self._stream, name)


def install() -> None:
    if sys.stdout is None or isinstance(sys.stdout, _GermanStdout):
        return
    try:
        sys.stdout.reconfigure(errors="replace")  # when redirected to a file
    except Exception:
        pass
    sys.stdout = _GermanStdout(sys.stdout, Translator())
