"""
EifelRP Career Edition - automatic copies of the save (not part of upstream EifelRP).

Copies go to data/backups/<save name>.<date>-<time>-<microseconds>.<reason>.db, made with SQLite's backup
function, so the -wal file is included. Reasons:

  daily          first start of a day
  reset          before a career reset
  vorher-<ver>   before the built-in updater swaps the program files
  schema<n>      before the save is converted from schema n to a newer one
  damaged        any of these, if the save was already damaged

What is kept for each save (the demo save has its own name, so it never pushes a copy of the career out):

  daily, reset, vorher   the newest five together
  schema<n>              the newest of each schema version, not counted among the five: the only way back
  damaged                the newest two, not counted among the five

Copies dated in the future (the PC clock was wrong) count as the oldest. Files with any other name are never
touched. Standard library only: the updater uses this module before the program starts.

To restore: close EifelRP, delete data/eifel_rpg.db-wal and -shm, copy the backup over data/eifel_rpg.db.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
import errno
import os
from pathlib import Path
import re
import sqlite3
import time
from typing import Any

KEEP = 5
KEEP_DAMAGED = 2
CLOCK_SLACK = timedelta(minutes=65)  # the end of daylight saving time is not a wrong clock
PART_MAX_AGE_SEC = 600.0

_STAMP = r"(\d{8}-\d{6}-\d{6})"
_REASON = r"(daily|reset|damaged|schema\d+|vorher-[A-Za-z0-9_.\-]+)"


def folder(save: Path) -> Path:
    return save.parent / "backups"


def _match(save: Path, name: str, tail: str = "") -> re.Match[str] | None:
    """Groups: time stamp, reason. None for files that are not ours."""
    return re.fullmatch(rf"{re.escape(save.stem)}\.{_STAMP}\.{_REASON}\.db{tail}", name)


def reason_of(save: Path, copy: Path) -> str:
    m = _match(save, copy.name)
    return m.group(2) if m else ""


def copies(save: Path) -> list[Path]:
    """Copies of this save, oldest first. Copies from the future come before all others."""
    latest = f"{datetime.now() + CLOCK_SLACK:%Y%m%d-%H%M%S-%f}"
    found = [(m.group(1) <= latest, p.name, p) for p in folder(save).glob("*.db") if (m := _match(save, p.name))]
    return [p for _, _, p in sorted(found)]


def has_today(save: Path) -> bool:
    """True if there is a good copy of today, whatever the reason was."""
    now = datetime.now()
    latest = f"{now + CLOCK_SLACK:%Y%m%d-%H%M%S-%f}"
    return any(
        m.group(1).startswith(f"{now:%Y%m%d}-") and m.group(1) <= latest and m.group(2) != "damaged"
        for p in copies(save)
        if (m := _match(save, p.name))
    )


def same_content(conn: sqlite3.Connection, copy: Path) -> bool:
    """True if the copy holds exactly the tables and rows of `conn`."""
    try:
        with closing(sqlite3.connect(f"{copy.resolve().as_uri()}?mode=ro", uri=True)) as other:
            return list(conn.iterdump()) == list(other.iterdump())
    except (OSError, sqlite3.Error):
        return False


def has_schema_copy(conn: sqlite3.Connection, save: Path, version: int) -> bool:
    """True if the newest copy made for this conversion already holds the content of `conn`."""
    made = [p for p in copies(save) if reason_of(save, p) == f"schema{version}"]
    return bool(made) and same_content(conn, made[-1])


def create(conn: sqlite3.Connection, save: Path, reason: str, *, tidy: bool = True) -> Path:
    """
    Copy the database behind `conn` (the save `save`), then remove what is no longer kept (see above).
    Raises OSError or sqlite3.Error if there is no complete copy afterwards.

    tidy=False: remove nothing yet. The updater calls prune() once the new version is installed.
    """
    directory = folder(save)
    directory.mkdir(parents=True, exist_ok=True)
    _remove_parts(save)
    now = datetime.now()
    while list(directory.glob(f"{save.stem}.{now:%Y%m%d-%H%M%S-%f}.*")):
        now += timedelta(microseconds=1)
    name = f"{save.stem}.{now:%Y%m%d-%H%M%S-%f}"
    part = directory / f"{name}.{reason}.db.part"  # a broken copy never counts as backup
    try:
        with closing(sqlite3.connect(str(part))) as copy:
            conn.backup(copy)
            healthy = _healthy(copy)
        target = directory / f"{name}.{reason if healthy else 'damaged'}.db"
        _replace(part, target)
    except BaseException:
        _unlink(part)
        raise
    if not healthy:
        print(f"[Backup] The save looks damaged, older backups in {directory} are kept.", flush=True)
    if tidy:
        prune(save, target)
    return target


def _healthy(copy: sqlite3.Connection) -> bool:
    try:
        copy.execute("PRAGMA journal_mode=DELETE")  # one self-contained file
        return copy.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    except sqlite3.DatabaseError:
        return False


def _replace(src: Path, dst: Path) -> None:
    """Rename. Virus scanners may hold a new file for a moment, so try a few times."""
    for attempt in range(5):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == 4:
                raise
            time.sleep(0.2)


def _unlink(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass


def _remove_parts(save: Path) -> None:
    """Remove unfinished copies of a process that was killed. A recent one may still be in use."""
    for path in folder(save).glob("*.part*"):
        if not _match(save, path.name, r"\.part(?:-journal|-wal|-shm)?"):
            continue
        try:
            if abs(time.time() - path.stat().st_mtime) > PART_MAX_AGE_SEC:
                path.unlink()
        except OSError:
            pass


def prune(save: Path, just_made: Path | None = None) -> None:
    """Remove the copies that are no longer kept. `just_made` stays in any case."""
    groups: dict[str, list[Path]] = {}
    for path in copies(save):
        reason = reason_of(save, path)
        group = reason if reason == "damaged" or reason.startswith("schema") else "normal"
        groups.setdefault(group, []).append(path)
    for group, paths in groups.items():
        keep = KEEP if group == "normal" else KEEP_DAMAGED if group == "damaged" else 1
        if just_made in paths:  # the newest one, even if the clock says otherwise
            paths.remove(just_made)
            keep -= 1
        for old in paths[: max(0, len(paths) - keep)]:
            _unlink(old)


def _cause(exc: Exception) -> str:
    """One sentence for the player, translated in lang_de.js."""
    text = str(exc).lower()
    if getattr(exc, "errno", None) == errno.ENOSPC or getattr(exc, "winerror", None) == 112 or "is full" in text:
        return "The disk is full."
    if isinstance(exc, OSError) or "unable to open" in text or "readonly" in text:
        return "EifelRP cannot write to data/backups."
    return "The save file could not be copied."


def before_reset(db: Any) -> None:
    """Copy the save of an EifelDatabase before a career reset. ValueError: do not reset."""
    conn = db._conn
    with conn.lock:
        if conn.in_transaction:  # the backup would wait forever for our own transaction
            conn.commit()
        try:
            create(conn, db.db_path, "reset")
        except (OSError, sqlite3.Error) as exc:
            print(f"[Backup] Could not back up the save: {exc}", flush=True)
            raise ValueError(f"Could not back up the save, nothing was reset. {_cause(exc)}") from exc
