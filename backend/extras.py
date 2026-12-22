"""
EifelRP Career Edition - version, language and feature switches (not part of upstream EifelRP).

Settings live in data/extras.json and are changed in the phone under Settings. They are read before
the save game is opened, because the console language is needed right at startup.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

EDITION_NAME = "EifelRP Career Edition"
EDITION_VERSION = "0.3.0.3"  # upstream version plus our own build number

SETTINGS_FILE = Path(__file__).resolve().parent.parent / "data" / "extras.json"
CHOICES = {"language": ("auto", "de", "en"), "updates": ("off", "ask", "auto")}  # all other settings are on/off
DEFAULTS: dict[str, Any] = {"language": "auto", "regular_guests": True, "rival": True, "updates": "ask"}
REMOVED = {"insurance"}  # settings of older versions, ignored when an old page still sends them


def _valid(key: str, value: Any) -> bool:
    return value in CHOICES[key] if key in CHOICES else isinstance(value, bool)


def _load() -> dict[str, Any]:
    out = dict(DEFAULTS)
    try:
        saved = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
        out.update({k: saved[k] for k in DEFAULTS if k in saved and _valid(k, saved[k])})
    except (OSError, ValueError, TypeError):
        pass
    return out


settings = _load()


def update(changes: dict[str, Any]) -> None:
    changes = {k: v for k, v in changes.items() if k not in REMOVED}
    for key, value in changes.items():
        if key not in DEFAULTS or not _valid(key, value):
            raise ValueError(f"Invalid setting '{key}'.")
    settings.update(changes)
    SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


def _windows_is_german() -> bool:
    try:
        import ctypes

        return ctypes.windll.kernel32.GetUserDefaultUILanguage() & 0x3FF == 0x07
    except Exception:
        return False


_AUTO_GERMAN = _windows_is_german()


def is_german() -> bool:
    return _AUTO_GERMAN if settings["language"] == "auto" else settings["language"] == "de"


def snapshot() -> dict[str, Any]:
    return {**settings, "language_active": "de" if is_german() else "en", "version": EDITION_VERSION}


def install(app: Any) -> None:
    async def get_extras(_req: Any, _params: dict[str, str]) -> tuple[int, Any]:
        return 200, snapshot()

    async def set_extras(req: Any, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        if not isinstance(body, dict):
            raise ValueError("Invalid settings.")
        before = dict(settings)
        update(body)
        changed = getattr(app, "on_extras_changed", None)
        if changed is not None:
            await changed({k for k in settings if settings[k] != before[k]})
        return 200, snapshot()

    app.server.add_route("GET", "/api/extras", get_extras)
    app.server.add_route("POST", "/api/extras", set_extras)
