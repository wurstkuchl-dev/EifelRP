"""
EifelRP Career Edition - automatic copies of the save (not part of upstream EifelRP).

Copies go to data/backups/<save name>.<date>-<time>-<microseconds>.<reason>.db, made with SQLite's backup
function, so the -wal file is included. Reasons:

  daily          first start of a day
  reset          before a career reset
  vorher-<ver>   before the built-in updater swaps the program files
  schema<n>      before the save is converted to a newer schema

Only the newest five copies of each save are kept. The demo save has its own name and therefore its own
five, so trying the demo never pushes a copy of the career out. Standard library only: the updater uses
this module before the program starts.

To restore: close EifelRP, delete data/eifel_rpg.db-wal and -shm, copy the backup over data/eifel_rpg.db.
"""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import re
import sqlite3
from typing import Any

KEEP = 5


def folder(save: Path) -> Path:
    return save.parent / "backups"


def copies(save: Path) -> list[Path]:
    """Copies of this save, oldest first."""
    name = re.compile(re.escape(save.stem) + r"\.\d{8}-\d{6}-\d{6}\..+\.db")
    return sorted(p for p in folder(save).glob("*.db") if name.fullmatch(p.name))


def has_today(save: Path) -> bool:
    today = f"{save.stem}.{datetime.now():%Y%m%d}-"
    return any(p.name.startswith(today) for p in copies(save))


def same_content(conn: sqlite3.Connection, copy: Path) -> bool:
    """True if the copy holds exactly the tables and rows of `conn`."""
    try:
        with closing(sqlite3.connect(f"{copy.resolve().as_uri()}?mode=ro", uri=True)) as other:
            return list(conn.iterdump()) == list(other.iterdump())
    except (OSError, sqlite3.Error):
        return False


def create(conn: sqlite3.Connection, save: Path, reason: str) -> Path:
    """
    Copy the database behind `conn` (the save `save`) and drop all but the newest five copies.
    Raises OSError or sqlite3.Error if there is no complete copy afterwards.
    """
    directory = folder(save)
    directory.mkdir(parents=True, exist_ok=True)
    now = datetime.now()
    while (target := directory / f"{save.stem}.{now:%Y%m%d-%H%M%S-%f}.{reason}.db").exists():
        now += timedelta(microseconds=1)
    part = target.with_name(target.name + ".part")  # a broken copy never counts as backup
    try:
        with closing(sqlite3.connect(str(part))) as copy:
            conn.backup(copy)
            healthy = _healthy(copy)
        part.replace(target)
    except BaseException:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    if healthy:
        _prune(save, target)
    else:  # keep every older copy: one of them may be the last good one
        print(f"[Backup] The save looks damaged, older backups in {directory} are kept.", flush=True)
    return target


def _healthy(copy: sqlite3.Connection) -> bool:
    try:
        copy.execute("PRAGMA journal_mode=DELETE")  # one self-contained file
        return copy.execute("PRAGMA quick_check").fetchone()[0] == "ok"
    except sqlite3.DatabaseError:
        return False


def _prune(save: Path, newest: Path) -> None:
    others = [p for p in copies(save) if p != newest]  # never the new one, even if the PC clock went back
    for old in others[: max(0, len(others) - (KEEP - 1))]:
        try:
            old.unlink()
        except OSError:
            pass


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
            raise ValueError("Could not back up the save, nothing was reset.") from exc
