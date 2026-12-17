"""
EifelRP Career Edition - refuses to start while another EifelRP is running (not part of upstream EifelRP).

Two overlays would move each other's phone window, and two copies use two different saves. This also
recognises the original EifelRP, because it answers on /api/health as well. Starting with an explicit
--port or with --demo skips the check.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
from typing import Any
import urllib.request

from backend import extras

PORTS: tuple[int, ...] = (8765, 18765, 28765, 38765)  # default port and fixed fallbacks of server.py
TIMEOUT_SEC = 1.5


def _probe(port: int) -> dict[str, Any] | None:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"http://127.0.0.1:{port}/api/health", timeout=TIMEOUT_SEC) as resp:
            data = json.loads(resp.read(65536))
    except (OSError, ValueError):
        return None
    # "poi_count" and "pin_key" tell EifelRP apart from other programs on the same port
    if isinstance(data, dict) and "poi_count" in data and "pin_key" in data:
        return {"port": port, "version": str(data.get("edition") or data.get("version") or "?")}
    return None


def find_running(ports: tuple[int, ...] = PORTS) -> dict[str, Any] | None:
    """Port and version of an EifelRP that is already running, otherwise None."""
    with ThreadPoolExecutor(max_workers=len(ports)) as pool:
        return next((hit for hit in pool.map(_probe, ports) if hit), None)


def blocked() -> bool:
    """Print a message and return True if another EifelRP is running."""
    hit = find_running()
    if hit is None:
        return False
    if extras.is_german():
        print(
            f"\n[FEHLER] EifelRP {hit['version']} läuft schon (Port {hit['port']}).\n"
            "         Schließe zuerst das andere schwarze EifelRP-Fenster und starte dann neu.\n"
            "         Es wurde nichts gestartet, dein Spielstand ist unverändert.\n",
            flush=True,
        )
    else:
        print(
            f"\n[ERROR] EifelRP {hit['version']} is already running (port {hit['port']}).\n"
            "        Close the other EifelRP console window first, then start again.\n"
            "        Nothing was started, your save is unchanged.\n",
            flush=True,
        )
    return True
