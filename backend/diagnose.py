"""
EifelRP Career Edition - diagnostics page and error report (not part of upstream EifelRP).

`install(app)` adds two read-only routes for /diagnose.html:

  GET /api/diagnose          age of the last tick, last error, connected devices, version, schema, save size
  GET /api/diagnose/report   data/eifelrp_errors.txt without user names and paths, for bug reports

Both go through the same access check as every other route (pairing.py). Nothing here waits for the
database lock of the app: the page has to answer while other parts hang.

If the whole event loop is blocked, the page cannot answer either. For that case a small watchdog thread writes
the place where the loop is stuck to data/eifelrp_errors.txt. It only watches and never touches the database.
"""

from __future__ import annotations

from contextlib import closing
import os
from pathlib import Path
import platform
import re
import socket
import sqlite3
import sys
import threading
import time
import traceback
from typing import Any

from backend import APP_VERSION, backups, extras, pairing

ROOT = Path(__file__).resolve().parent.parent
ERROR_LOG = ROOT / "data" / "eifelrp_errors.txt"
MAX_REPORT_BYTES = 200_000  # the newest part of the log, enough for an issue

_ENTRY_RE = re.compile(r"^--- (\d{4}-\d\d-\d\d \d\d:\d\d:\d\d)[^\n]*\n\[([^\]\n]*)\] ", re.M)


WATCH_SEC = 1.0  # the watchdog looks once a second ...
HANG_ROUNDS = 10  # ... and reports when it saw no tick this many times in a row

# --- Error report without personal data
_NAME = r"(?:<user>|<pc>|[^\\/:*?\"<>|\r\n])"  # one character of a file or folder name, or a mask from before
_DRIVE = r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]"
_UNC = r"(?<![^\s\"'(=,;\[])(?:\\{2,4}(?:[?.]\\{1,2}UNC\\{1,2})?|//)(?=[\w<][^\\/:*?\"|\r\n]*[\\/])"
_START = rf"(?:{_DRIVE}|{_UNC})"
_FILE = r"[^\\/]*\.[A-Za-z0-9]{1,8}"
_QUOTED_PATH_RE = re.compile(rf"\"({_START}[^\"\r\n]{{0,500}})\"|'({_START}[^\"\r\n]{{0,500}}?)'(?!\w)")
# Without quotes the end is unclear if there are spaces: up to a file extension, else up to the next punctuation
_BARE_PATH_RE = re.compile(
    rf"{_START}[\\/]*(?:{_NAME}+[\\/]+)*"
    rf"(?:({_NAME}*?\.[A-Za-z0-9]{{1,8}})(?!\w)|(?:<user>|<pc>|'(?=\w)|[^\\/:*?\"<>|\r\n,;()'\[\]])*)"
)
_IPV4_RE = re.compile(r"(?<![\dv])(?<!\d\.)(?!127\.|0\.)\d{1,3}(?:\.\d{1,3}){3}(?!\d|\.\d)")
_KEY_RE = re.compile(  # pair=..., eifelrp_pair=..., {'pair': ['...']}
    rf"(?<![A-Za-z0-9])({pairing.QUERY_KEY})(=|%3D|[\"']?\s*:\s*[\[\"']+)[A-Za-z0-9_\-]+", re.I
)


def _short(path: str) -> str:
    last = re.split(r"[\\/]+", path)[-1].strip()
    return rf"<path>\{last}" if re.fullmatch(_FILE, last) else "<path>"


def _names() -> list[tuple[str, str]]:
    """Names of the user and the PC with their masks, longest first."""
    found = {(os.environ.get("COMPUTERNAME") or "", "<pc>"), (socket.gethostname(), "<pc>")}
    found |= {(os.environ.get("USERNAME") or "", "<user>")}
    try:
        found.add((Path.home().name, "<user>"))  # may differ from the account name
    except RuntimeError:
        pass
    return sorted(((v, m) for v, m in found if len(v) >= 2), key=lambda x: (-len(x[0]), x))


def scrub(text: str, token: str = "") -> str:
    """Remove everything that names the user, the PC or the network, and the pairing token."""
    if token:
        text = re.sub(re.escape(token), "<token>", text, flags=re.I)
    text = _KEY_RE.sub(lambda m: f"{m[1]}{m[2]}<token>", text)
    # the program folder first, it may lie below the user folder; also with doubled or forward slashes
    root = str(ROOT)
    parts = [re.escape(p) for p in re.split(r"[\\/]+", root) if p]
    if len(parts) > 1:
        start = r"[\\/]{2,}" if root.startswith("\\\\") else r"(?<![A-Za-z0-9])"
        folder = r"[\\/]+".join(parts)
        text = re.sub(start + folder + r"(?=[\\/\"'\s),;:\]>]|$)", "<EifelRP>", text, flags=re.I)
    for name, mask in _names():
        literal = re.escape(name).replace("'", r"\\?(?:'|%27)").replace(r"\ ", r"(?:\s|%20)")
        text = re.sub(rf"(?<![^\W_])(?<!<){literal}(?![^\W_])", mask, text, flags=re.I)
    text = _QUOTED_PATH_RE.sub(lambda m: f'"{_short(m[1])}"' if m[1] else f"'{_short(m[2])}'", text)
    text = _BARE_PATH_RE.sub(lambda m: _short(m[0]), text)
    # what is left: folders below Users or home without a drive
    text = re.sub(
        r"([\\/](?:Users|Benutzer|Documents and Settings|Dokumente und Einstellungen|home)[\\/]+)"
        r"(?:[^\\/\"'\r\n<>|:*?]|'(?=\w))+",
        r"\1<user>",
        text,
        flags=re.I,
    )
    text = re.sub(r"OneDrive - [^\\/\"'\r\n]+", "OneDrive", text)  # company name
    return _IPV4_RE.sub("<ip>", text)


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


def _last_logged_error(token: str) -> dict[str, Any] | None:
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
        "message": scrub(lines[-1].strip() if lines else "", token)[:300],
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


def _report_hang(app: Any, state: dict[str, Any], loop_thread: int, seconds: int) -> None:
    """Runs in the watchdog thread. No print: a blocked console may be the very reason for the hang."""
    frame = sys._current_frames().get(loop_thread)
    stack = traceback.extract_stack(frame) if frame else []
    del frame
    step = next((f.name for f in reversed(stack) if f.name.startswith("_step_")), "")
    subsystem = step.removeprefix("_step_") or "event loop"
    place = f", stuck in {Path(stack[-1].filename).name}:{stack[-1].lineno} ({stack[-1].name})" if stack else ""
    message = f"Hang: no tick for {seconds} s{place}"
    stamp = time.strftime("%Y-%m-%d %H:%M:%S")
    state["error"] = {
        "time": stamp,
        "subsystem": subsystem,
        "message": scrub(message, app.server.pair_token)[:300],
        "this_run": True,
    }
    try:
        with ERROR_LOG.open("a", encoding="utf-8") as f:  # same format as _report_loop_error in server.py
            f.write(
                f"--- {stamp} v{APP_VERSION}\n[{subsystem}] Server stack (most recent call last):\n"
                f"{''.join(traceback.format_list(stack))}{message}\n\n"
            )
    except OSError:
        pass


def _watch(app: Any, state: dict[str, Any], loop_thread: int, stop: threading.Event) -> None:
    """Report once per hang. Counts its own rounds, not the clock: standby of the PC is not a hang."""
    seen, missed = state["beat"], 0
    while not stop.wait(WATCH_SEC):
        if state["beat"] != seen:
            seen, missed = state["beat"], 0
            continue
        missed += 1
        if missed == HANG_ROUNDS and not app._stop_event.is_set():
            _report_hang(app, state, loop_thread, round(missed * WATCH_SEC))


def install(app: Any) -> None:
    started = time.monotonic()
    state: dict[str, Any] = {"tick": None, "error": None, "beat": 0}

    tick = app._telemetry_tick

    async def timed_tick(t0: float) -> None:
        try:
            await tick(t0)
            state["tick"] = time.monotonic()  # only a tick that ran to its end counts
        finally:
            state["beat"] += 1  # a failed tick is an error, but not a hang

    telemetry_loop = app._telemetry_loop

    async def watched_loop() -> None:
        stop = threading.Event()
        threading.Thread(
            target=_watch, args=(app, state, threading.get_ident(), stop), name="eifelrp-watchdog", daemon=True
        ).start()
        try:
            await telemetry_loop()
        finally:
            stop.set()

    report_error = app._report_loop_error

    def noted_error(step: str) -> None:
        exc_type, exc, _ = sys.exc_info()
        name = exc_type.__name__ if exc_type else "Error"
        state["error"] = {
            "time": time.strftime("%Y-%m-%d %H:%M:%S"),
            "subsystem": step,
            "message": scrub(f"{name}: {exc}", app.server.pair_token)[:300],
            "this_run": True,
        }
        report_error(step)

    app._telemetry_tick = timed_tick
    app._telemetry_loop = watched_loop
    app._report_loop_error = noted_error

    async def get_diagnose(_req: Any, _params: dict[str, str]) -> tuple[int, Any]:
        save = app.db.db_path
        now = time.monotonic()
        saved = backups.copies(save)
        return 200, {
            "tick_age_sec": None if state["tick"] is None else round(now - state["tick"], 1),
            "uptime_sec": int(now - started),
            "game_connected": bool(app.latest_telemetry.get("connected")),
            "last_error": state["error"] or _last_logged_error(app.server.pair_token),
            "devices": _devices(app.server.clients),
            "version": extras.EDITION_VERSION,
            "demo_mode": app.demo_mode,
            "schema": _schema(save),
            "db_bytes": _size(save) + _size(save.with_name(save.name + "-wal")),
            "backups": len(saved),
        }

    async def get_report(_req: Any, _params: dict[str, str]) -> tuple[int, Any]:
        log = scrub(_log_tail(), app.server.pair_token).strip()
        if not log:
            return 200, {"report": "", "errors": False}
        head = (
            f"EifelRP Career Edition v{extras.EDITION_VERSION}, schema {_schema(app.db.db_path)}, "
            f"Python {platform.python_version()}, {platform.system()} {platform.release()}"
        )
        return 200, {"report": f"{head}\n\n{log}\n", "errors": True}

    app.server.add_route("GET", "/api/diagnose", get_diagnose)
    app.server.add_route("GET", "/api/diagnose/report", get_report)
