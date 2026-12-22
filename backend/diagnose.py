"""
EifelRP Career Edition - diagnostics page and error report (not part of upstream EifelRP).

`install(app)` adds two read-only routes for /diagnose.html:

  GET /api/diagnose          age of the last tick, last error, connected devices, version, schema, save size
  GET /api/diagnose/report   data/eifelrp_errors.txt without user names and paths, for bug reports

Both go through the same access check as every other route (pairing.py). Nothing here waits for the
database lock of the app: the page has to answer while other parts hang.
"""

from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import platform
import re
import sqlite3
import sys
import time
from typing import Any

from backend import backups, extras, pairing

ROOT = Path(__file__).resolve().parent.parent
ERROR_LOG = ROOT / "data" / "eifelrp_errors.txt"
MAX_REPORT_BYTES = 200_000  # the newest part of the log, enough for an issue

_ENTRY_RE = re.compile(r"^--- (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)[^\n]*\n\[([^\]\n]*)\] ", re.M)


def scrub(text: str) -> str:
    """Remove everything that names the user or the PC."""
    sep = r"[\\/]+"
    # the program folder first, it may lie below the user folder
    parts = [re.escape(p) for p in re.split(r"[\\/]+", str(ROOT)) if p]
    if len(parts) > 1:
        text = re.sub(sep.join(parts), "<EifelRP>", text, flags=re.I)
    # the folder below Users or home, also with doubled backslashes or forward slashes
    text = re.sub(
        r"([\\/](?:Users|Benutzer|Documents and Settings|home)[\\/]+)[^\\/\"'\r\n<>|:*?]+",
        r"\1<user>",
        text,
        flags=re.I,
    )
    text = re.sub(r"OneDrive - [^\\/\"'\r\n]+", "OneDrive", text)  # company name
    for value, label in ((os.environ.get("USERNAME"), "<user>"), (os.environ.get("COMPUTERNAME"), "<pc>")):
        if value and len(value) >= 3:
            text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(value)}(?![A-Za-z0-9])", label, text, flags=re.I)
    return re.sub(rf"\b{pairing.QUERY_KEY}=[A-Za-z0-9_\-]+", f"{pairing.QUERY_KEY}=<token>", text)


def _log_tail() -> str:
    try:
        with ERROR_LOG.open("rb") as f:
            size = f.seek(0, os.SEEK_END)
            f.seek(max(0, size - MAX_REPORT_BYTES))
            text = f.read().decode("utf-8", errors="replace").replace("\r\n", "\n")
    except OSError:
        return ""
    if size > MAX_REPORT_BYTES:  # start with a whole line
        text = text.partition("\n")[2]
    return text


def _last_logged_error() -> dict[str, Any] | None:
    """Newest entry of the log, for errors of an earlier run."""
    text = _log_tail()
    entries = list(_ENTRY_RE.finditer(text))
    if not entries:
        return None
    m = entries[-1]
    lines = [ln for ln in text[m.end():].splitlines() if ln.strip()]
    return {
        "time": m.group(1),
        "subsystem": m.group(2),
        "message": scrub(lines[-1].strip() if lines else "")[:300],
        "this_run": False,
    }


def _schema(save: Path) -> int | None:
    try:
        with closing(sqlite3.connect(f"{save.resolve().as_uri()}?mode=ro", uri=True, timeout=0.2)) as conn:
            row = conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        return int(row[0])
    except (OSError, sqlite3.Error, TypeError, ValueError):
        return None


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _devices(clients: Any) -> list[dict[str, Any]]:
    out = []
    for client in list(clients):
        if client.closed:
            continue
        ip = pairing.peer_ip(client.peer)
        if "1" in (client.query.get("shell") or []):
            kind = "overlay"
        else:
            kind = "phone" if "phone" in (client.query.get("client") or []) else "browser"
        out.append({"kind": kind, "local": pairing.is_loopback(ip), "ip": ip})
    return out


def install(app: Any) -> None:
    started = time.monotonic()
    state: dict[str, Any] = {"tick": None, "error": None}

    tick = app._telemetry_tick

    async def timed_tick(t0: float) -> None:
        await tick(t0)
        state["tick"] = time.monotonic()  # only a tick that ran to its end counts

    report_error = app._report_loop_error

    def noted_error(step: str) -> None:
        exc_type, exc, _ = sys.exc_info()
        name = exc_type.__name__ if exc_type else "Error"
        state["error"] = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "subsystem": step,
            "message": scrub(f"{name}: {exc}")[:300],
            "this_run": True,
        }
        report_error(step)

    app._telemetry_tick = timed_tick
    app._report_loop_error = noted_error

    async def get_diagnose(_req: Any, _params: dict[str, str]) -> tuple[int, Any]:
        save = app.db.db_path
        now = time.monotonic()
        saved = backups.copies(save)
        return 200, {
            "tick_age_sec": None if state["tick"] is None else round(now - state["tick"], 1),
            "uptime_sec": int(now - started),
            "game_connected": bool(app.latest_telemetry.get("connected")),
            "last_error": state["error"] or _last_logged_error(),
            "devices": _devices(app.server.clients),
            "version": extras.EDITION_VERSION,
            "demo_mode": app.demo_mode,
            "schema": _schema(save),
            "db_bytes": _size(save) + _size(save.with_name(save.name + "-wal")),
            "backups": len(saved),
        }

    async def get_report(_req: Any, _params: dict[str, str]) -> tuple[int, Any]:
        log = scrub(_log_tail()).strip()
        if not log:
            return 200, {"report": "", "errors": False}
        head = (
            f"EifelRP Career Edition v{extras.EDITION_VERSION}, schema {_schema(app.db.db_path)}, "
            f"Python {platform.python_version()}, {platform.system()} {platform.release()}"
        )
        return 200, {"report": f"{head}\n\n{log}\n", "errors": True}

    app.server.add_route("GET", "/api/diagnose", get_diagnose)
    app.server.add_route("GET", "/api/diagnose/report", get_report)
