"""
EifelRP Career Edition - reports a newer release in the console (not part of upstream EifelRP).

Called by start_eifelrp.bat and start_browser_only.bat right before the program starts. Standard
library only. Downloads nothing and changes no program file. The check must never prevent the start:
it ends after about 3 s, every error becomes one short line and the exit code is always 0.

Only the version number is taken from GitHub's answer (digits and dots, strict pattern), the link is
built here. Each new version pauses the start once for up to 10 s (any key skips it); the reported
version is remembered in data/update_check.txt.

For tests only: EIFELRP_UPDATE_URL replaces the address, EIFELRP_UPDATE_FAKE_VERSION our own version.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import urllib.request

# Support running directly via `python backend\update_check.py`
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend import extras

REPO = "wurstkuchl-dev/EifelRP"
API_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
USER_AGENT = "EifelRP-Career-Edition-update-check"
TOTAL_TIMEOUT_SEC = 3.0   # covers everything, including name resolution and slow reads
MAX_BYTES = 262144        # never read more than this
PAUSE_SEC = 10
SEEN_FILE = REPO_ROOT / "data" / "update_check.txt"

_TAG_RE = re.compile(r"v?([0-9]{1,6}(?:\.[0-9]{1,6}){0,3})")


def _t(english: str, german: str) -> str:
    return german if extras.is_german() else english


def parse_version(text: object) -> tuple[int, ...] | None:
    """'v0.10.0' or '0.2' -> tuple of numbers. Anything else (also suffixes like '-beta') -> None."""
    if not isinstance(text, str):
        return None
    m = _TAG_RE.fullmatch(text.strip())
    if not m:
        return None
    return tuple(int(p) for p in m.group(1).split("."))


def is_newer(remote: tuple[int, ...], local: tuple[int, ...]) -> bool:
    """Numeric comparison; missing parts count as 0 (0.2 == 0.2.0)."""
    n = max(len(remote), len(local))
    return remote + (0,) * (n - len(remote)) > local + (0,) * (n - len(local))


def _fetch_tag(url: str, result: list) -> None:
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/vnd.github+json"})
        with urllib.request.urlopen(req, timeout=TOTAL_TIMEOUT_SEC) as resp:
            data = json.loads(resp.read(MAX_BYTES).decode("utf-8", errors="replace"))
        tag = data.get("tag_name") if isinstance(data, dict) else None
        result.append(tag)
    except Exception:
        pass  # empty result = "no answer"


def latest_tag(url: str) -> object:
    """tag_name of the latest release or None. Returns after TOTAL_TIMEOUT_SEC at the latest."""
    result: list = []
    t = threading.Thread(target=_fetch_tag, args=(url, result), daemon=True)
    t.start()
    t.join(TOTAL_TIMEOUT_SEC)
    return result[0] if result else None


def _is_console_stdin() -> bool:
    try:
        import ctypes
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.GetStdHandle.restype = wintypes.HANDLE
        k32.GetConsoleMode.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        mode = wintypes.DWORD()
        return bool(k32.GetConsoleMode(k32.GetStdHandle(-10), ctypes.byref(mode)))
    except Exception:
        return False


def _pause() -> None:
    """Wait up to PAUSE_SEC, any key skips. No wait without a terminal as input."""
    try:
        import msvcrt
        if not _is_console_stdin():
            return
        while msvcrt.kbhit():  # discard keys typed earlier
            msvcrt.getwch()
        end = time.monotonic() + PAUSE_SEC
        while True:
            left = end - time.monotonic()
            if left <= 0:
                break
            print("\r  " + _t(f"Continuing in {int(left) + 1:2d} s (any key skips) ", f"Weiter in {int(left) + 1:2d} s (beliebige Taste überspringt) "), end="", flush=True)
            if msvcrt.kbhit():
                msvcrt.getwch()
                break
            time.sleep(0.1)
        print("\r" + " " * 60 + "\r", end="", flush=True)
    except Exception:
        pass


def _already_reported(version: str) -> bool:
    try:
        return SEEN_FILE.read_text(encoding="utf-8").strip() == version
    except Exception:
        return False


def _remember(version: str) -> None:
    try:
        SEEN_FILE.parent.mkdir(parents=True, exist_ok=True)
        SEEN_FILE.write_text(version + "\n", encoding="utf-8")
    except Exception:
        pass


def check() -> None:
    local_text = os.environ.get("EIFELRP_UPDATE_FAKE_VERSION") or extras.EDITION_VERSION
    local = parse_version(local_text)
    if local is None:
        print("  " + _t("Update check: own version not readable, skipped.", "Update-Prüfung: eigene Version nicht lesbar, übersprungen."))
        return
    tag = latest_tag(os.environ.get("EIFELRP_UPDATE_URL") or API_URL)
    if tag is None:
        print("  " + _t("Update check: no answer from GitHub, skipped.", "Update-Prüfung: keine Antwort von GitHub, übersprungen."))
        return
    remote = parse_version(tag)
    if remote is None:
        print("  " + _t("Update check: answer not readable, skipped.", "Update-Prüfung: Antwort nicht lesbar, übersprungen."))
        return
    if not is_newer(remote, local):
        own = f"{extras.EDITION_NAME} v{'.'.join(map(str, local))}"
        print("  " + _t(f"{own} is up to date.", f"{own} ist aktuell."))
        return
    new = ".".join(map(str, remote))
    old = ".".join(map(str, local))
    first_time = not _already_reported(new)
    if first_time:
        _remember(new)
    bar = "  " + "=" * 62
    print(bar)
    print("  " + _t(f"NEW VERSION: v{new} is available (you have v{old}).", f"NEUE VERSION: v{new} ist erschienen (du hast v{old})."))
    print(f"  Release: https://github.com/{REPO}/releases/tag/v{new}")
    print("  " + _t("To update, extract the ZIP over this folder. Your save game stays.", "Zum Aktualisieren die ZIP-Datei über diesen Ordner entpacken. Dein Spielstand bleibt."))
    print(bar)
    print()
    if first_time:
        _pause()


def main() -> int:
    try:
        # Umlauts must never raise an error, even with redirected output (other code page)
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.reconfigure(errors="replace")
            except Exception:
                pass
        check()
    except BaseException:  # also Ctrl+C: the start continues in any case
        pass
    try:
        sys.stdout.flush()
    except Exception:
        pass
    # Do not wait for a request thread that still hangs (e.g. name resolution)
    os._exit(0)


if __name__ == "__main__":
    main()
