"""
EifelRP — SQLite Persistence & JSON POI Mirror
================================================
Stores POIs and discovered Eifel road-trail breadcrumbs in SQLite
(`data/eifel_rpg.db`, WAL mode) and automatically syncs POIs to
`data/pois.json` for easy human inspection, backup, and sharing.

Schema is versioned so Phases 2–4 (economy, Blitzer tickets, contracts,
garage progression) can add tables cleanly via migrations.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import functools
import json
from pathlib import Path
import sqlite3
import threading
from types import FunctionType
from typing import Any, Callable, Iterator

from backend import backups

CALIBRATION_VERSION = 2

DEFAULT_MAP_CALIBRATION: dict[str, Any] = {
    "calibration_version": CALIBRATION_VERSION,
    "style": "evo",
    "opacity": 1.0,
    # Least-squares map-matched ACE 0.10.0 Eifel world origin against 9 live
    # driven coordinates across a 7.1 km span (Touristenfahrten, Döttinger Höhe,
    # Nürburg, Flugplatz, B258, Barweiler): RMS = 4.34 m at rot_deg = 0.0.
    "origin_lat": 50.3899285,
    "origin_lon": 6.9099184,
    "rot_deg": 0.0,
    "scale": 1.0,
}

OVERLAY_HOTKEY_CHOICES: tuple[str, ...] = (
    "F9", "F10", "F11", "F12",
    "F6", "F7", "F8",
    "INSERT", "HOME", "END", "PGUP", "PGDN", "PAUSE",
    "ALT+P", "ALT+M", "ALT+O",
)

ALERT_SOUND_STYLES: tuple[str, ...] = ("radar", "siren", "off")

DEFAULT_OVERLAY_CONFIG: dict[str, Any] = {
    "anchor_mode": "auto",  # auto (Bottom-Left; center third on triples), full_left, full_right, custom, monitor:N
    "custom_x_pct": None,
    "custom_y_pct": None,
    "scale": 1.0,
    "text_scale": 1.0,
    "opacity": 0.98,
    "arrow_nav": False,
    "phone_key": "F10",
    "mouse_key": "ALT+M",
    "auto_mouse_on_open": True,
    "sound_alerts": True,
    "alert_sound": "radar",
    "alert_volume": 0.75,
    "gps_voice": True,
    "gps_voice_volume": 0.85,
    "gps_voice_name": "female",
    "lan_enabled": False,
    "onboarding_dismissed": False,
}

ECONOMY_CONFIG_VERSION = 4

DEFAULT_ECONOMY_CONFIG: dict[str, Any] = {
    "config_version": ECONOMY_CONFIG_VERSION,
    "starting_balance": 5000.0,
    "fuel_price_per_l": 1.89,
    # ACE 0.10 car_damage[4] is a multi-zone sum (observed > 400 on heavy wrecks).
    # Garage & Car Reset repair schedule (-15%): €2.13/pt (€42.50 min, €1,020 cap).
    "repair_cost_per_pct": 2.13,
    "repair_min_eur": 42.5,
    "repair_max_eur": 1020.0,
    "blitzer_enabled": True,
    "auto_fuel_billing": True,
    "auto_repair_billing": True,
    "blitzer_cooldown_sec": 45.0,
    "blitzer_grace_sec": 4.0,
}

POI_CATEGORIES = {
    "blitzer": {"label": "Blitzer (Speed Cam)", "default_radius_m": 30.0, "default_speed_limit": 50},
    "village": {"label": "Village / Town", "default_radius_m": 120.0, "default_speed_limit": 50},
    "fuel": {"label": "Fuel Station", "default_radius_m": 25.0, "default_speed_limit": None},
    "garage": {"label": "Garage / Shop", "default_radius_m": 30.0, "default_speed_limit": None},
    "delivery": {"label": "Courier Drop / Pickup", "default_radius_m": 25.0, "default_speed_limit": None},
    "landmark": {"label": "Landmark / Scenic", "default_radius_m": 45.0, "default_speed_limit": None},
    "custom": {"label": "Custom", "default_radius_m": 35.0, "default_speed_limit": None},
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


SCHEMA_VERSION = 10


class _Connection(sqlite3.Connection):
    """Connection shared by the event loop and worker threads.

    The lock also covers modules that use `db._conn` directly. While a `transaction()` block is
    open, `commit()` waits for the end of the block, so everything inside is saved together.
    """

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self.lock = threading.RLock()
        self.depth = 0

    def execute(self, *args: Any) -> sqlite3.Cursor:
        with self.lock:
            return super().execute(*args)

    def commit(self) -> None:
        with self.lock:
            if self.depth == 0:
                super().commit()


def _locked(method: Any) -> Any:
    @functools.wraps(method)
    def wrapper(self: Any, *args: Any, **kwargs: Any) -> Any:
        with self.transaction():
            return method(self, *args, **kwargs)

    return wrapper


def _lock_public_methods(cls: Any) -> Any:
    """Run every public method as one transaction under the connection lock."""
    for name, attr in list(vars(cls).items()):
        if isinstance(attr, FunctionType) and not name.startswith("_") and name not in ("transaction", "close"):
            setattr(cls, name, _locked(attr))
    return cls


@_lock_public_methods
class EifelDatabase:
    def __init__(self, db_path: Path, pois_json_path: Path) -> None:
        self.db_path = db_path
        self.pois_json_path = pois_json_path
        self.report_error: Callable[[str], None] | None = None  # logs the current exception, set by the server
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, factory=_Connection)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL;")
        self._conn.execute("PRAGMA synchronous=NORMAL;")
        self._init_schema()
        self._import_json_if_empty()

    @contextmanager
    def transaction(self) -> Iterator[None]:
        """Hold the lock and save everything inside together, or nothing if it raises. May be nested."""
        conn = self._conn
        with conn.lock:
            conn.depth += 1
            try:
                yield
            except BaseException:
                conn.depth -= 1
                if conn.depth == 0:
                    conn.rollback()
                raise
            conn.depth -= 1
            if conn.depth == 0:
                try:
                    conn.commit()
                except BaseException:
                    conn.rollback()
                    raise

    def close(self) -> None:
        with self._conn.lock:
            self._conn.close()

    def _saved_version(self) -> int:
        """Schema version of the save as it is on disk, 0 for a new one."""
        if self._conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'meta'").fetchone() is None:
            return 0
        row = self._conn.execute("SELECT value FROM meta WHERE key = 'schema_version'").fetchone()
        return int(row["value"]) if row and str(row["value"]).isdigit() else 0

    def _backup_before_migration(self, version: int) -> None:
        """Copy the save to data/backups/ (see backups.py) before converting it. Raises if that fails."""
        try:
            if backups.has_schema_copy(self._conn, self.db_path, version):
                return  # the last start failed halfway
            backups.create(self._conn, self.db_path, f"schema{version}")
        except (OSError, sqlite3.Error) as exc:
            raise RuntimeError(
                f"Could not back up the save to {backups.folder(self.db_path)} before updating it ({exc}). "
                "The save was not changed. Check free disk space and write access, then start again."
            ) from exc

    def _backup_daily(self) -> None:
        """One copy per day, at the first start. A failure is reported and does not stop the start."""
        try:
            if not backups.has_today(self.db_path):
                backups.create(self._conn, self.db_path, "daily")
        except (OSError, sqlite3.Error) as exc:
            print(f"[Backup] Could not back up the save: {exc}", flush=True)

    def _init_schema(self) -> None:
        saved_version = self._saved_version()
        if saved_version:  # a new save holds nothing worth a copy
            try:
                if saved_version < SCHEMA_VERSION:
                    self._backup_before_migration(saved_version)
                else:
                    self._backup_daily()
            except BaseException:
                self._conn.close()
                raise
        cur = self._conn.cursor()
        try:
            self._migrate(cur)
        except BaseException:
            self._conn.rollback()
            raise
        self._conn.commit()

    def _migrate(self, cur: sqlite3.Cursor) -> None:
        cur.executescript(
            """
            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS pois (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'landmark',
                x REAL NOT NULL,
                y REAL NOT NULL,
                z REAL NOT NULL,
                heading REAL NOT NULL DEFAULT 0.0,
                radius_m REAL NOT NULL DEFAULT 35.0,
                speed_limit_kmh INTEGER,
                notes TEXT NOT NULL DEFAULT '',
                track TEXT NOT NULL DEFAULT 'Eifel',
                source TEXT NOT NULL DEFAULT 'user',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS trail_points (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                track TEXT NOT NULL DEFAULT 'Eifel',
                x REAL NOT NULL,
                y REAL NOT NULL,
                z REAL NOT NULL,
                ts REAL NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_trail_track_id ON trail_points(track, id);

            CREATE TABLE IF NOT EXISTS wallet (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                balance REAL NOT NULL DEFAULT 5000.0,
                starting_balance REAL NOT NULL DEFAULT 5000.0,
                total_fines REAL NOT NULL DEFAULT 0.0,
                ticket_count INTEGER NOT NULL DEFAULT 0,
                total_fuel_cost REAL NOT NULL DEFAULT 0.0,
                total_fuel_liters REAL NOT NULL DEFAULT 0.0,
                total_repair_cost REAL NOT NULL DEFAULT 0.0,
                total_earned REAL NOT NULL DEFAULT 0.0,
                clean_km REAL NOT NULL DEFAULT 0.0,
                points INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                kind TEXT NOT NULL,
                amount REAL NOT NULL,
                balance_after REAL NOT NULL,
                title TEXT NOT NULL,
                detail TEXT NOT NULL DEFAULT '',
                car_model TEXT NOT NULL DEFAULT '',
                game_clock TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_tx_id ON transactions(id DESC);

            CREATE TABLE IF NOT EXISTS tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                poi_id INTEGER,
                camera_name TEXT NOT NULL,
                speed_kmh REAL NOT NULL,
                effective_speed_kmh REAL NOT NULL,
                speed_limit_kmh INTEGER NOT NULL,
                over_kmh REAL NOT NULL,
                fine_eur REAL NOT NULL,
                points INTEGER NOT NULL DEFAULT 0,
                car_model TEXT NOT NULL DEFAULT '',
                x REAL NOT NULL DEFAULT 0.0,
                z REAL NOT NULL DEFAULT 0.0,
                game_clock TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_tickets_id ON tickets(id DESC);

            CREATE TABLE IF NOT EXISTS contract_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                cargo TEXT NOT NULL,
                tier TEXT NOT NULL DEFAULT 'mid',
                pickup_name TEXT NOT NULL,
                dropoff_name TEXT NOT NULL,
                distance_km REAL NOT NULL,
                base_eur REAL NOT NULL,
                clean_bonus_eur REAL NOT NULL DEFAULT 0.0,
                time_bonus_eur REAL NOT NULL DEFAULT 0.0,
                total_eur REAL NOT NULL,
                clean INTEGER NOT NULL DEFAULT 1,
                on_time INTEGER NOT NULL DEFAULT 0,
                elapsed_sec REAL NOT NULL DEFAULT 0.0,
                car_model TEXT NOT NULL DEFAULT '',
                game_clock TEXT NOT NULL DEFAULT '',
                completed_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_contract_history_id ON contract_history(id DESC);

            CREATE TABLE IF NOT EXISTS garage_cars (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                catalog_id TEXT UNIQUE NOT NULL,
                name TEXT NOT NULL,
                make TEXT NOT NULL DEFAULT '',
                tier TEXT NOT NULL DEFAULT 'starter',
                purchase_price REAL NOT NULL DEFAULT 0.0,
                is_starter INTEGER NOT NULL DEFAULT 0,
                aliases TEXT NOT NULL DEFAULT '[]',
                km_driven REAL NOT NULL DEFAULT 0.0,
                jobs_completed INTEGER NOT NULL DEFAULT 0,
                acquired_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_garage_tier_id ON garage_cars(tier, id);

            CREATE TABLE IF NOT EXISTS nordschleife_laps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lap_time_sec REAL NOT NULL,
                damage_taken REAL NOT NULL DEFAULT 0.0,
                max_damage REAL NOT NULL DEFAULT 0.0,
                car_model TEXT NOT NULL DEFAULT '',
                is_taxi INTEGER NOT NULL DEFAULT 0,
                valid INTEGER NOT NULL DEFAULT 1,
                invalid_reason TEXT NOT NULL DEFAULT '',
                game_clock TEXT NOT NULL DEFAULT '',
                completed_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_nord_laps_id ON nordschleife_laps(id DESC);

            CREATE TABLE IF NOT EXISTS npc_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                msg_key TEXT NOT NULL UNIQUE,
                contact_id TEXT NOT NULL,
                sender_name TEXT NOT NULL,
                body TEXT NOT NULL,
                quest_id TEXT NOT NULL DEFAULT '',
                read INTEGER NOT NULL DEFAULT 0,
                game_clock TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_npc_msg_contact ON npc_messages(contact_id, id DESC);
            CREATE INDEX IF NOT EXISTS idx_npc_msg_read ON npc_messages(read, contact_id);

            CREATE TABLE IF NOT EXISTS quest_states (
                quest_id TEXT PRIMARY KEY,
                status TEXT NOT NULL DEFAULT 'available',
                completed_at TEXT NOT NULL DEFAULT '',
                payout_eur REAL NOT NULL DEFAULT 0.0,
                elapsed_sec REAL NOT NULL DEFAULT 0.0,
                best_lap_sec REAL
            );

            CREATE TABLE IF NOT EXISTS rental_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                catalog_id TEXT NOT NULL,
                car_name TEXT NOT NULL,
                tier TEXT NOT NULL DEFAULT 'street',
                laps_booked INTEGER NOT NULL DEFAULT 1,
                laps_completed INTEGER NOT NULL DEFAULT 0,
                overtime_laps INTEGER NOT NULL DEFAULT 0,
                rental_fee_eur REAL NOT NULL DEFAULT 0.0,
                overtime_fee_eur REAL NOT NULL DEFAULT 0.0,
                damage_pts REAL NOT NULL DEFAULT 0.0,
                deductible_eur REAL NOT NULL DEFAULT 0.0,
                fines_eur REAL NOT NULL DEFAULT 0.0,
                recovery_fee_eur REAL NOT NULL DEFAULT 0.0,
                total_cost_eur REAL NOT NULL DEFAULT 0.0,
                best_lap_sec REAL,
                return_reason TEXT NOT NULL DEFAULT 'returned',
                started_at TEXT NOT NULL DEFAULT '',
                completed_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_rental_hist_id ON rental_history(id DESC);
            """
        )
        # All following steps are saved together with the version number, or not at all.
        cur.execute("BEGIN")
        saved_version = self._saved_version()

        # v1 -> v2 migration: preserve existing user POIs and add 'source' column if absent
        poi_cols = {str(r["name"]) for r in cur.execute("PRAGMA table_info(pois)").fetchall()}
        if "source" not in poi_cols:
            cur.execute("ALTER TABLE pois ADD COLUMN source TEXT NOT NULL DEFAULT 'user'")

        # v6 -> v7 migration: per-car Driving History Logbook metrics on garage_cars
        gar_cols = {str(r["name"]) for r in cur.execute("PRAGMA table_info(garage_cars)").fetchall()}
        if "max_speed_kmh" not in gar_cols:
            cur.execute("ALTER TABLE garage_cars ADD COLUMN max_speed_kmh REAL NOT NULL DEFAULT 0.0")
        if "clean_km" not in gar_cols:
            cur.execute("ALTER TABLE garage_cars ADD COLUMN clean_km REAL NOT NULL DEFAULT 0.0")
            cur.execute("UPDATE garage_cars SET clean_km = km_driven WHERE clean_km = 0.0 AND km_driven > 0.0")

        # v8 -> v9 migration: job id in the history, so a job can never be paid twice
        hist_cols = {str(r["name"]) for r in cur.execute("PRAGMA table_info(contract_history)").fetchall()}
        if "job_id" not in hist_cols:
            cur.execute("ALTER TABLE contract_history ADD COLUMN job_id TEXT")
        cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS idx_contract_history_job ON contract_history(job_id)")

        # v9 -> v10 migration: pay breakdown of a settled job and the booking it belongs to.
        # Older rows stay empty: the app then shows their total only.
        if "receipt" not in hist_cols:
            cur.execute("ALTER TABLE contract_history ADD COLUMN receipt TEXT")
        if "tx_id" not in hist_cols:
            cur.execute("ALTER TABLE contract_history ADD COLUMN tx_id INTEGER")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_contract_history_tx ON contract_history(tx_id)")

        start_bal = float(DEFAULT_ECONOMY_CONFIG["starting_balance"])
        cur.execute(
            """
            INSERT OR IGNORE INTO wallet (id, balance, starting_balance, updated_at)
            VALUES (1, ?, ?, ?)
            """,
            (start_bal, start_bal, _utc_now()),
        )
        if saved_version < SCHEMA_VERSION:  # a save from a newer version keeps its number
            cur.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)", (str(SCHEMA_VERSION),)
            )

    def _import_json_if_empty(self) -> None:
        """If DB has no POIs yet but data/pois.json exists, import it automatically."""
        row = self._conn.execute("SELECT COUNT(*) AS cnt FROM pois").fetchone()
        if row and row["cnt"] > 0:
            return
        if not self.pois_json_path.is_file():
            return
        try:
            payload = json.loads(self.pois_json_path.read_text(encoding="utf-8"))
            items = payload.get("pois", payload) if isinstance(payload, dict) else payload
            if not isinstance(items, list):
                return
            for item in items:
                if not isinstance(item, dict):
                    continue
                if "x" not in item or "z" not in item:
                    continue
                self.create_poi(
                    name=str(item.get("name") or "Imported POI"),
                    category=str(item.get("category") or "landmark"),
                    x=float(item["x"]),
                    y=float(item.get("y", 0.0)),
                    z=float(item["z"]),
                    heading=float(item.get("heading", 0.0)),
                    radius_m=float(item.get("radius_m", 35.0)),
                    speed_limit_kmh=item.get("speed_limit_kmh"),
                    notes=str(item.get("notes") or ""),
                    track=str(item.get("track") or "Eifel"),
                    source=str(item.get("source") or "user"),
                    sync_json=False,
                )
        except (OSError, ValueError, TypeError):
            pass

    @staticmethod
    def _row_to_poi(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "name": str(row["name"]),
            "category": str(row["category"]),
            "x": round(float(row["x"]), 3),
            "y": round(float(row["y"]), 3),
            "z": round(float(row["z"]), 3),
            "heading": round(float(row["heading"]), 5),
            "radius_m": round(float(row["radius_m"]), 1),
            "speed_limit_kmh": int(row["speed_limit_kmh"]) if row["speed_limit_kmh"] is not None else None,
            "notes": str(row["notes"]),
            "track": str(row["track"]),
            "source": str(row["source"]) if "source" in row.keys() and row["source"] else "user",
            "created_at": str(row["created_at"]),
            "updated_at": str(row["updated_at"]),
        }

    def export_pois_json(self) -> None:
        pois = self.list_pois()
        payload = {
            "version": 1,
            "exported_at": _utc_now(),
            "count": len(pois),
            "pois": pois,
        }
        tmp = self.pois_json_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(self.pois_json_path)

    def list_pois(self, track: str | None = None) -> list[dict[str, Any]]:
        if track:
            rows = self._conn.execute(
                "SELECT * FROM pois WHERE track = ? ORDER BY id DESC", (track,)
            ).fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM pois ORDER BY id DESC").fetchall()
        return [self._row_to_poi(r) for r in rows]

    def get_poi(self, poi_id: int) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM pois WHERE id = ?", (poi_id,)).fetchone()
        return self._row_to_poi(row) if row else None

    def create_poi(
        self,
        *,
        name: str,
        category: str,
        x: float,
        y: float,
        z: float,
        heading: float = 0.0,
        radius_m: float | None = None,
        speed_limit_kmh: int | None = None,
        notes: str = "",
        track: str = "Eifel",
        source: str = "user",
        sync_json: bool = True,
    ) -> dict[str, Any]:
        cat = category if category in POI_CATEGORIES else "custom"
        src = "preset" if source == "preset" else "user"
        defaults = POI_CATEGORIES[cat]
        rad = float(radius_m) if radius_m is not None else float(defaults["default_radius_m"])
        rad = max(5.0, min(2000.0, rad))

        spd_lim: int | None = None
        if speed_limit_kmh is not None and str(speed_limit_kmh).strip() != "":
            spd_lim = max(10, min(400, int(speed_limit_kmh)))
        elif defaults["default_speed_limit"] is not None and speed_limit_kmh is None:
            spd_lim = int(defaults["default_speed_limit"])

        now = _utc_now()
        cur = self._conn.execute(
            """
            INSERT INTO pois (name, category, x, y, z, heading, radius_m, speed_limit_kmh, notes, track, source, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                name.strip() or f"{cat.title()} POI",
                cat,
                float(x),
                float(y),
                float(z),
                float(heading),
                rad,
                spd_lim,
                notes.strip(),
                track.strip() or "Eifel",
                src,
                now,
                now,
            ),
        )
        self._conn.commit()
        poi = self.get_poi(int(cur.lastrowid))
        assert poi is not None
        if sync_json:
            self.export_pois_json()
        return poi

    def update_poi(self, poi_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
        existing = self.get_poi(poi_id)
        if not existing:
            return None

        name = str(fields.get("name", existing["name"])).strip() or existing["name"]
        raw_cat = str(fields.get("category", existing["category"]))
        category = raw_cat if raw_cat in POI_CATEGORIES else existing["category"]
        radius_m = max(5.0, min(2000.0, float(fields.get("radius_m", existing["radius_m"]))))
        notes = str(fields.get("notes", existing["notes"])).strip()

        if "speed_limit_kmh" in fields:
            raw_lim = fields["speed_limit_kmh"]
            if raw_lim is None or str(raw_lim).strip() == "":
                speed_limit_kmh = None
            else:
                speed_limit_kmh = max(10, min(400, int(raw_lim)))
        else:
            speed_limit_kmh = existing["speed_limit_kmh"]

        x = float(fields.get("x", existing["x"]))
        y = float(fields.get("y", existing["y"]))
        z = float(fields.get("z", existing["z"]))

        self._conn.execute(
            """
            UPDATE pois
               SET name = ?, category = ?, x = ?, y = ?, z = ?,
                   radius_m = ?, speed_limit_kmh = ?, notes = ?, updated_at = ?
             WHERE id = ?
            """,
            (name, category, x, y, z, radius_m, speed_limit_kmh, notes, _utc_now(), poi_id),
        )
        self._conn.commit()
        self.export_pois_json()
        return self.get_poi(poi_id)

    def delete_poi(self, poi_id: int) -> bool:
        cur = self._conn.execute("DELETE FROM pois WHERE id = ?", (poi_id,))
        self._conn.commit()
        if cur.rowcount > 0:
            self.export_pois_json()
            return True
        return False

    def seed_starter_pois(self, items: list[dict[str, Any]], force: bool = False) -> int:
        """Insert curated preset POIs once, sync corrected preset coordinates on upgrades, or restore missing presets when force=True."""
        preset_ver = "2"
        flag_v1 = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'seeded_ace_pois_v1'"
        ).fetchone()
        flag_ver = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'seeded_ace_pois_ver'"
        ).fetchone()
        already_seeded = bool(flag_v1 and flag_v1["value"] == "1")
        ver_current = bool(flag_ver and flag_ver["value"] == preset_ver)

        if not force and already_seeded and ver_current:
            return 0

        existing_rows = self._conn.execute(
            "SELECT id, name, category, x, y, z, radius_m, notes, source FROM pois"
        ).fetchall()
        existing = {(str(r["name"]).strip().lower(), str(r["category"])) for r in existing_rows}
        preset_rows = {
            (str(r["name"]).strip().lower(), str(r["category"])): r
            for r in existing_rows
            if str(r["source"] or "") == "preset"
        }

        updated = 0
        # Sync updated preset coordinates/metadata for existing preset rows (never touches user pins)
        if already_seeded or force:
            for item in items:
                name = str(item.get("name") or "").strip()
                cat = str(item.get("category") or "landmark")
                row = preset_rows.get((name.lower(), cat))
                if row is None:
                    continue
                nx = round(float(item["x"]), 2)
                ny = round(float(item.get("y", 0.0)), 2)
                nz = round(float(item["z"]), 2)
                nrad = float(item["radius_m"]) if item.get("radius_m") is not None else float(row["radius_m"])
                nnotes = str(item.get("notes") or "")
                if (
                    abs(float(row["x"]) - nx) > 0.05
                    or abs(float(row["y"]) - ny) > 0.05
                    or abs(float(row["z"]) - nz) > 0.05
                    or abs(float(row["radius_m"]) - nrad) > 0.05
                    or str(row["notes"] or "") != nnotes
                ):
                    self._conn.execute(
                        "UPDATE pois SET x = ?, y = ?, z = ?, radius_m = ?, notes = ? WHERE id = ?",
                        (nx, ny, nz, nrad, nnotes, int(row["id"])),
                    )
                    updated += 1

        inserted = 0
        if force or not already_seeded:
            for item in items:
                name = str(item.get("name") or "").strip()
                cat = str(item.get("category") or "landmark")
                if not name or (name.lower(), cat) in existing:
                    continue
                self.create_poi(
                    name=name,
                    category=cat,
                    x=float(item["x"]),
                    y=float(item.get("y", 0.0)),
                    z=float(item["z"]),
                    heading=float(item.get("heading", 0.0)),
                    radius_m=item.get("radius_m"),
                    speed_limit_kmh=item.get("speed_limit_kmh"),
                    notes=str(item.get("notes") or ""),
                    track=str(item.get("track") or "Eifel"),
                    source="preset",
                    sync_json=False,
                )
                existing.add((name.lower(), cat))
                inserted += 1

        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('seeded_ace_pois_v1', '1')"
        )
        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('seeded_ace_pois_ver', ?)",
            (preset_ver,),
        )
        self._conn.commit()
        if inserted > 0 or updated > 0:
            self.export_pois_json()
        return inserted

    # --- Discovered road trail ---
    def add_trail_point(self, track: str, x: float, y: float, z: float, ts: float) -> None:
        self._conn.execute(
            "INSERT INTO trail_points (track, x, y, z, ts) VALUES (?, ?, ?, ?, ?)",
            (track or "Eifel", float(x), float(y), float(z), float(ts)),
        )
        self._conn.commit()

    def list_trail_points(self, track: str | None = None, limit: int = 20000) -> list[list[float]]:
        if track:
            rows = self._conn.execute(
                "SELECT x, y, z FROM (SELECT id, x, y, z FROM trail_points WHERE track = ? ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
                (track, limit),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT x, y, z FROM (SELECT id, x, y, z FROM trail_points ORDER BY id DESC LIMIT ?) ORDER BY id ASC",
                (limit,),
            ).fetchall()
        return [[round(float(r["x"]), 2), round(float(r["y"]), 2), round(float(r["z"]), 2)] for r in rows]

    def prune_trail(self, keep: int = 20000) -> int:
        """Drop trail points older than the newest `keep` of each track. Nothing that is still shown is lost."""
        removed = 0
        tracks = [r["track"] for r in self._conn.execute("SELECT DISTINCT track FROM trail_points").fetchall()]
        for track in tracks:
            row = self._conn.execute(
                "SELECT id FROM trail_points WHERE track = ? ORDER BY id DESC LIMIT 1 OFFSET ?",
                (track, max(0, int(keep) - 1)),
            ).fetchone()
            if row is None:
                continue
            cur = self._conn.execute("DELETE FROM trail_points WHERE track = ? AND id < ?", (track, row["id"]))
            removed += cur.rowcount
        self._conn.commit()
        return removed

    def clear_trail(self, track: str | None = None) -> int:
        if track:
            cur = self._conn.execute("DELETE FROM trail_points WHERE track = ?", (track,))
        else:
            cur = self._conn.execute("DELETE FROM trail_points")
        self._conn.commit()
        return int(cur.rowcount)

    # --- Map underlay calibration (stored in meta table) ---
    def get_map_calibration(self) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'map_calibration'"
        ).fetchone()
        cfg = dict(DEFAULT_MAP_CALIBRATION)
        if row:
            try:
                saved = json.loads(row["value"])
                if isinstance(saved, dict):
                    if int(saved.get("calibration_version", 1)) < CALIBRATION_VERSION:
                        # Auto-upgrade any older/manually-shifted calibration to the locked origin
                        if saved.get("style") in {"evo", "satellite"}:
                            cfg["style"] = saved["style"]
                        self._conn.execute(
                            "INSERT OR REPLACE INTO meta(key, value) VALUES ('map_calibration', ?)",
                            (json.dumps(cfg, ensure_ascii=False),),
                        )
                        self._conn.commit()
                    else:
                        cfg.update(saved)
                        if cfg.get("style") not in ("evo", "satellite"):
                            cfg["style"] = "evo"
            except ValueError:
                pass
        return cfg

    def set_map_calibration(self, updates: dict[str, Any]) -> dict[str, Any]:
        cfg = self.get_map_calibration()
        if "style" in updates:
            s_val = str(updates["style"])
            cfg["style"] = "satellite" if s_val == "satellite" else "evo"
        if "opacity" in updates:
            cfg["opacity"] = round(max(0.0, min(1.0, float(updates["opacity"]))), 3)
        if "origin_lat" in updates:
            cfg["origin_lat"] = round(max(-85.0, min(85.0, float(updates["origin_lat"]))), 7)
        if "origin_lon" in updates:
            cfg["origin_lon"] = round(max(-180.0, min(180.0, float(updates["origin_lon"]))), 7)
        if "rot_deg" in updates:
            rot = float(updates["rot_deg"]) % 360.0
            if rot > 180.0:
                rot -= 360.0
            cfg["rot_deg"] = round(rot, 4)
        if "scale" in updates:
            cfg["scale"] = round(max(0.1, min(10.0, float(updates["scale"]))), 5)

        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('map_calibration', ?)",
            (json.dumps(cfg, ensure_ascii=False),),
        )
        self._conn.commit()
        return cfg

    def reset_map_calibration(self) -> dict[str, Any]:
        return self.set_map_calibration(DEFAULT_MAP_CALIBRATION)

    # --- Smartphone overlay shell configuration ---
    def get_overlay_config(self) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'overlay_config'"
        ).fetchone()
        cfg = dict(DEFAULT_OVERLAY_CONFIG)
        if row:
            try:
                saved = json.loads(row["value"])
                if isinstance(saved, dict):
                    for k in DEFAULT_OVERLAY_CONFIG:
                        if k in saved:
                            cfg[k] = saved[k]
            except ValueError:
                pass
        if str(cfg.get("phone_key") or "").upper() not in OVERLAY_HOTKEY_CHOICES:
            cfg["phone_key"] = DEFAULT_OVERLAY_CONFIG["phone_key"]
        else:
            cfg["phone_key"] = str(cfg["phone_key"]).upper()
        if str(cfg.get("mouse_key") or "").upper() not in OVERLAY_HOTKEY_CHOICES:
            cfg["mouse_key"] = DEFAULT_OVERLAY_CONFIG["mouse_key"]
        else:
            cfg["mouse_key"] = str(cfg["mouse_key"]).upper()
        if cfg["phone_key"] == cfg["mouse_key"]:
            cfg["mouse_key"] = "ALT+M" if cfg["phone_key"] != "ALT+M" else "F10"
        for k_pct in ("custom_x_pct", "custom_y_pct"):
            raw_p = cfg.get(k_pct)
            if raw_p is None:
                cfg[k_pct] = None
            else:
                try:
                    cfg[k_pct] = round(max(-4.0, min(5.0, float(raw_p))), 4)
                except (TypeError, ValueError):
                    cfg[k_pct] = None
        if cfg.get("anchor_mode") == "custom" and (cfg["custom_x_pct"] is None or cfg["custom_y_pct"] is None):
            cfg["anchor_mode"] = "auto"
        try:
            cfg["text_scale"] = round(max(0.85, min(1.45, float(cfg.get("text_scale", 1.0)))), 2)
        except (TypeError, ValueError):
            cfg["text_scale"] = DEFAULT_OVERLAY_CONFIG["text_scale"]
        cfg["auto_mouse_on_open"] = bool(cfg.get("auto_mouse_on_open", True))
        cfg["arrow_nav"] = False
        cfg["sound_alerts"] = bool(cfg.get("sound_alerts", True))
        raw_style = str(cfg.get("alert_sound") or "").lower()
        if raw_style not in ALERT_SOUND_STYLES:
            cfg["alert_sound"] = DEFAULT_OVERLAY_CONFIG["alert_sound"]
        else:
            cfg["alert_sound"] = raw_style
        # Preserve legacy mute preference from older builds with a separate Sound Alerts toggle
        if not cfg["sound_alerts"] and cfg["alert_sound"] != "off":
            cfg["alert_sound"] = "off"
        cfg["sound_alerts"] = cfg["alert_sound"] != "off"
        try:
            cfg["alert_volume"] = round(max(0.0, min(1.0, float(cfg.get("alert_volume", 0.75)))), 2)
        except (TypeError, ValueError):
            cfg["alert_volume"] = DEFAULT_OVERLAY_CONFIG["alert_volume"]
        cfg["gps_voice"] = bool(cfg.get("gps_voice", True))
        try:
            cfg["gps_voice_volume"] = round(max(0.0, min(1.0, float(cfg.get("gps_voice_volume", 0.85)))), 2)
        except (TypeError, ValueError):
            cfg["gps_voice_volume"] = DEFAULT_OVERLAY_CONFIG["gps_voice_volume"]
        vname = str(cfg.get("gps_voice_name") or "female").strip().lower()
        cfg["gps_voice_name"] = "male" if vname in ("male", "system_male") else "female"
        cfg["lan_enabled"] = bool(cfg.get("lan_enabled", False))
        cfg["onboarding_dismissed"] = bool(cfg.get("onboarding_dismissed", False))
        return cfg

    def set_overlay_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        cfg = self.get_overlay_config()
        prev_phone = cfg["phone_key"]
        prev_mouse = cfg["mouse_key"]
        if "anchor_mode" in updates:
            mode = str(updates["anchor_mode"]).strip()
            if mode in ("auto", "full_right", "full_left", "custom") or (
                mode.startswith("monitor:") and mode.split(":", 1)[1].isdigit()
            ):
                cfg["anchor_mode"] = mode
        for k_pct in ("custom_x_pct", "custom_y_pct"):
            if k_pct in updates:
                raw_p = updates[k_pct]
                if raw_p is None:
                    cfg[k_pct] = None
                else:
                    try:
                        cfg[k_pct] = round(max(-4.0, min(5.0, float(raw_p))), 4)
                    except (TypeError, ValueError):
                        pass
        if cfg.get("anchor_mode") == "custom" and (cfg.get("custom_x_pct") is None or cfg.get("custom_y_pct") is None):
            cfg["anchor_mode"] = "auto"
        if "scale" in updates:
            cfg["scale"] = round(max(0.7, min(1.4, float(updates["scale"]))), 2)
        if "text_scale" in updates:
            cfg["text_scale"] = round(max(0.85, min(1.45, float(updates["text_scale"]))), 2)
        if "opacity" in updates:
            cfg["opacity"] = round(max(0.45, min(1.0, float(updates["opacity"]))), 2)
        if "arrow_nav" in updates:
            cfg["arrow_nav"] = bool(updates["arrow_nav"])
        if "auto_mouse_on_open" in updates:
            cfg["auto_mouse_on_open"] = bool(updates["auto_mouse_on_open"])
        if "alert_sound" in updates:
            style = str(updates["alert_sound"]).strip().lower()
            if style in ALERT_SOUND_STYLES:
                cfg["alert_sound"] = style
                cfg["sound_alerts"] = style != "off"
        elif "sound_alerts" in updates:
            en = bool(updates["sound_alerts"])
            cfg["sound_alerts"] = en
            if not en:
                cfg["alert_sound"] = "off"
            elif cfg["alert_sound"] == "off":
                cfg["alert_sound"] = DEFAULT_OVERLAY_CONFIG["alert_sound"]
        if "alert_volume" in updates:
            cfg["alert_volume"] = round(max(0.0, min(1.0, float(updates["alert_volume"]))), 2)
        if "gps_voice" in updates:
            cfg["gps_voice"] = bool(updates["gps_voice"])
        if "gps_voice_volume" in updates:
            cfg["gps_voice_volume"] = round(max(0.0, min(1.0, float(updates["gps_voice_volume"]))), 2)
        if "gps_voice_name" in updates:
            vname = str(updates["gps_voice_name"] or "female").strip().lower()
            cfg["gps_voice_name"] = "male" if vname in ("male", "system_male") else "female"
        if "lan_enabled" in updates:
            cfg["lan_enabled"] = bool(updates["lan_enabled"])
        if "onboarding_dismissed" in updates:
            cfg["onboarding_dismissed"] = bool(updates["onboarding_dismissed"])

        new_phone = str(updates["phone_key"]).strip().upper() if "phone_key" in updates else None
        new_mouse = str(updates["mouse_key"]).strip().upper() if "mouse_key" in updates else None
        if new_phone is not None:
            if new_phone not in OVERLAY_HOTKEY_CHOICES:
                raise ValueError(f"Unsupported phone key '{new_phone}'")
            cfg["phone_key"] = new_phone
        if new_mouse is not None:
            if new_mouse not in OVERLAY_HOTKEY_CHOICES:
                raise ValueError(f"Unsupported mouse toggle key '{new_mouse}'")
            cfg["mouse_key"] = new_mouse
        if cfg["phone_key"] == cfg["mouse_key"]:
            if new_phone is not None and new_mouse is None:
                cfg["mouse_key"] = prev_phone
            elif new_mouse is not None and new_phone is None:
                cfg["phone_key"] = prev_mouse
            else:
                raise ValueError("Phone key and Mouse Mode key must be different.")

        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('overlay_config', ?)",
            (json.dumps(cfg, ensure_ascii=False),),
        )
        self._conn.commit()
        return cfg

    # --- Phase 2: EifelBank economy wallet, ledger, tickets & config ---
    def get_economy_config(self) -> dict[str, Any]:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'economy_config'"
        ).fetchone()
        cfg = dict(DEFAULT_ECONOMY_CONFIG)
        if row:
            try:
                saved = json.loads(row["value"])
                if isinstance(saved, dict):
                    if int(saved.get("config_version", 1)) < ECONOMY_CONFIG_VERSION:
                        # Upgrade legacy repair pricing to the latest balanced repair schedule
                        cfg.update(saved)
                        cfg["repair_cost_per_pct"] = DEFAULT_ECONOMY_CONFIG["repair_cost_per_pct"]
                        cfg["repair_min_eur"] = DEFAULT_ECONOMY_CONFIG["repair_min_eur"]
                        cfg["repair_max_eur"] = DEFAULT_ECONOMY_CONFIG["repair_max_eur"]
                        cfg["config_version"] = ECONOMY_CONFIG_VERSION
                        self._conn.execute(
                            "INSERT OR REPLACE INTO meta(key, value) VALUES ('economy_config', ?)",
                            (json.dumps(cfg, ensure_ascii=False),),
                        )
                        self._conn.commit()
                    else:
                        cfg.update(saved)
            except ValueError:
                pass
        # Speeding tickets, fuel metering, and repair billing are strictly enforced
        cfg["blitzer_enabled"] = True
        cfg["auto_fuel_billing"] = True
        cfg["auto_repair_billing"] = True
        return cfg

    def set_economy_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        cfg = self.get_economy_config()
        if "starting_balance" in updates:
            cfg["starting_balance"] = round(max(0.0, min(10_000_000.0, float(updates["starting_balance"]))), 2)
        if "fuel_price_per_l" in updates:
            cfg["fuel_price_per_l"] = round(max(0.1, min(25.0, float(updates["fuel_price_per_l"]))), 2)
        if "repair_cost_per_pct" in updates:
            cfg["repair_cost_per_pct"] = round(max(0.5, min(200.0, float(updates["repair_cost_per_pct"]))), 2)
        if "repair_min_eur" in updates:
            cfg["repair_min_eur"] = round(max(0.0, min(5000.0, float(updates["repair_min_eur"]))), 2)
        if "repair_max_eur" in updates:
            cfg["repair_max_eur"] = round(max(50.0, min(50000.0, float(updates["repair_max_eur"]))), 2)
        cfg["blitzer_enabled"] = True
        cfg["auto_fuel_billing"] = True
        cfg["auto_repair_billing"] = True
        if "blitzer_cooldown_sec" in updates:
            cfg["blitzer_cooldown_sec"] = round(max(5.0, min(600.0, float(updates["blitzer_cooldown_sec"]))), 1)
        if "blitzer_grace_sec" in updates:
            cfg["blitzer_grace_sec"] = round(max(0.0, min(10.0, float(updates["blitzer_grace_sec"]))), 1)

        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('economy_config', ?)",
            (json.dumps(cfg, ensure_ascii=False),),
        )
        self._conn.commit()
        return cfg

    @staticmethod
    def _row_to_wallet(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "balance": round(float(row["balance"]), 2),
            "starting_balance": round(float(row["starting_balance"]), 2),
            "total_fines": round(float(row["total_fines"]), 2),
            "ticket_count": int(row["ticket_count"]),
            "total_fuel_cost": round(float(row["total_fuel_cost"]), 2),
            "total_fuel_liters": round(float(row["total_fuel_liters"]), 2),
            "total_repair_cost": round(float(row["total_repair_cost"]), 2),
            "total_earned": round(float(row["total_earned"]), 2),
            "clean_km": round(float(row["clean_km"]), 2),
            "points": int(row["points"]),
            "updated_at": str(row["updated_at"]),
        }

    @staticmethod
    def _row_to_transaction(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "kind": str(row["kind"]),
            "amount": round(float(row["amount"]), 2),
            "balance_after": round(float(row["balance_after"]), 2),
            "title": str(row["title"]),
            "detail": str(row["detail"]),
            "car_model": str(row["car_model"]),
            "game_clock": str(row["game_clock"]),
            "created_at": str(row["created_at"]),
        }

    @staticmethod
    def _row_to_ticket(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "poi_id": int(row["poi_id"]) if row["poi_id"] is not None else None,
            "camera_name": str(row["camera_name"]),
            "speed_kmh": round(float(row["speed_kmh"]), 1),
            "effective_speed_kmh": round(float(row["effective_speed_kmh"]), 1),
            "speed_limit_kmh": int(row["speed_limit_kmh"]),
            "over_kmh": round(float(row["over_kmh"]), 1),
            "fine_eur": round(float(row["fine_eur"]), 2),
            "points": int(row["points"]),
            "car_model": str(row["car_model"]),
            "x": round(float(row["x"]), 2),
            "z": round(float(row["z"]), 2),
            "game_clock": str(row["game_clock"]),
            "created_at": str(row["created_at"]),
        }

    def get_wallet(self) -> dict[str, Any]:
        row = self._conn.execute("SELECT * FROM wallet WHERE id = 1").fetchone()
        if row is None:
            now = _utc_now()
            bal = float(self.get_economy_config()["starting_balance"])
            self._conn.execute(
                "INSERT INTO wallet (id, balance, starting_balance, updated_at) VALUES (1, ?, ?, ?)",
                (bal, bal, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM wallet WHERE id = 1").fetchone()
            assert row is not None
        return self._row_to_wallet(row)

    def list_transactions(self, limit: int = 40) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM transactions ORDER BY id DESC LIMIT ?",
            (max(1, min(200, int(limit))),),
        ).fetchall()
        out = [self._row_to_transaction(r) for r in rows]
        if out:  # job payouts carry the pay breakdown saved with their history entry
            found = self._conn.execute(
                "SELECT tx_id, receipt FROM contract_history WHERE tx_id >= ? AND receipt IS NOT NULL",
                (min(t["id"] for t in out),),
            ).fetchall()
            receipts = {int(r["tx_id"]): self._parse_receipt(r["receipt"]) for r in found}
            for t in out:
                if receipts.get(t["id"]):
                    t["receipt"] = receipts[t["id"]]
        return out

    def _receipt_json(self, receipt: dict[str, Any] | None) -> str | None:
        """The breakdown as text. If that fails it is logged and left empty, it must never block the payout."""
        if not receipt:
            return None
        try:
            return json.dumps(receipt, allow_nan=False)
        except Exception:
            if self.report_error is not None:
                self.report_error("pay breakdown")
            return None

    @staticmethod
    def _parse_receipt(raw: Any) -> dict[str, Any] | None:
        try:
            data = json.loads(raw) if raw else None
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def list_tickets(self, limit: int = 30) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM tickets ORDER BY id DESC LIMIT ?",
            (max(1, min(200, int(limit))),),
        ).fetchall()
        return [self._row_to_ticket(r) for r in rows]

    def get_economy_summary(self, wallet: dict[str, Any] | None = None) -> dict[str, Any]:
        w = wallet if wallet is not None else self.get_wallet()
        tx_rows = self._conn.execute(
            "SELECT kind, amount, title FROM transactions"
        ).fetchall()

        courier_amt = 0.0
        courier_cnt = 0
        ride_amt = 0.0
        ride_cnt = 0
        taxi_amt = 0.0
        taxi_cnt = 0
        quest_amt = 0.0
        quest_cnt = 0
        sale_amt = 0.0
        sale_cnt = 0
        other_in_amt = 0.0
        other_in_cnt = 0

        fine_amt = 0.0
        fine_cnt = 0
        fuel_amt = 0.0
        fuel_cnt = 0
        repair_amt = 0.0
        repair_cnt = 0
        exam_amt = 0.0
        exam_cnt = 0
        purchase_amt = 0.0
        purchase_cnt = 0
        rental_amt = 0.0
        rental_cnt = 0
        other_out_amt = 0.0
        other_out_cnt = 0

        for r in tx_rows:
            kind = str(r["kind"] or "")
            amt = float(r["amount"] or 0.0)
            title = str(r["title"] or "")
            if amt > 0.0:
                if kind == "income" and title.startswith("Job ·"):
                    courier_amt += amt
                    courier_cnt += 1
                elif kind == "income" and title.startswith("Ride ·"):
                    ride_amt += amt
                    ride_cnt += 1
                elif kind == "income" and title.startswith(("NurbTaxi ·", "Ring-Taxi ·")):
                    taxi_amt += amt
                    taxi_cnt += 1
                elif kind == "income" and title.startswith("Quest ·"):
                    quest_amt += amt
                    quest_cnt += 1
                elif kind == "sale":
                    sale_amt += amt
                    sale_cnt += 1
                else:
                    other_in_amt += amt
                    other_in_cnt += 1
            elif amt < 0.0:
                mag = abs(amt)
                if kind == "blitzer":
                    fine_amt += mag
                    fine_cnt += 1
                elif kind == "fuel":
                    fuel_amt += mag
                    fuel_cnt += 1
                elif kind == "repair":
                    repair_amt += mag
                    repair_cnt += 1
                elif kind == "exam":
                    exam_amt += mag
                    exam_cnt += 1
                elif kind == "purchase":
                    purchase_amt += mag
                    purchase_cnt += 1
                elif kind in ("rental", "rental_damage", "rental_fine"):
                    rental_amt += mag
                    rental_cnt += 1
                else:
                    other_out_amt += mag
                    other_out_cnt += 1

        income_sources: list[dict[str, Any]] = [
            {"key": "courier", "label": "Courier Jobs", "amount": round(courier_amt, 2), "count": courier_cnt},
            {"key": "passenger", "label": "Passenger Rides", "amount": round(ride_amt, 2), "count": ride_cnt},
            {"key": "taxi", "label": "NurbTaxi Laps", "amount": round(taxi_amt, 2), "count": taxi_cnt},
        ]
        if quest_cnt > 0:
            income_sources.append({"key": "quests", "label": "Special Quests", "amount": round(quest_amt, 2), "count": quest_cnt})
        if sale_cnt > 0:
            income_sources.append({"key": "sale", "label": "Vehicle Sales", "amount": round(sale_amt, 2), "count": sale_cnt})
        if other_in_cnt > 0:
            income_sources.append({"key": "other", "label": "Other Deposits", "amount": round(other_in_amt, 2), "count": other_in_cnt})

        ticket_rows = self._conn.execute(
            """
            SELECT car_model, COUNT(*) AS cnt, COALESCE(SUM(fine_eur), 0.0) AS fines, COALESCE(SUM(points), 0) AS pts
              FROM tickets
             GROUP BY car_model
            """
        ).fetchall()
        tickets_by_car: dict[str, dict[str, Any]] = {}
        for tr in ticket_rows:
            cm = str(tr["car_model"] or "").strip()
            if not cm:
                continue
            tickets_by_car[cm] = {
                "count": int(tr["cnt"] or 0),
                "fines_eur": round(float(tr["fines"] or 0.0), 2),
                "points": int(tr["pts"] or 0),
            }

        expenses: list[dict[str, Any]] = [
            {
                "key": "tickets",
                "label": "Speeding Tickets",
                "amount": round(fine_amt, 2),
                "count": int(w.get("ticket_count") or fine_cnt),
                "points": int(w.get("points") or 0),
            },
            {
                "key": "fuel",
                "label": "Fuel",
                "amount": round(fuel_amt, 2),
                "count": fuel_cnt,
                "liters": round(float(w.get("total_fuel_liters") or 0.0), 1),
            },
            {
                "key": "repairs",
                "label": "Vehicle Repairs",
                "amount": round(repair_amt, 2),
                "count": repair_cnt,
            },
        ]
        if exam_cnt > 0:
            expenses.append({"key": "exam", "label": "NurbTaxi Exam Fees", "amount": round(exam_amt, 2), "count": exam_cnt})
        if rental_cnt > 0:
            expenses.append({"key": "rentals", "label": "EifelRentals Track Fees", "amount": round(rental_amt, 2), "count": rental_cnt})
        if purchase_amt > 0.0:
            expenses.append({"key": "purchases", "label": "Vehicle Purchases", "amount": round(purchase_amt, 2), "count": purchase_cnt})
        if other_out_amt > 0.0:
            expenses.append({"key": "other", "label": "Other Expenses", "amount": round(other_out_amt, 2), "count": other_out_cnt})

        income_total = round(courier_amt + ride_amt + taxi_amt + quest_amt + sale_amt + other_in_amt, 2)
        expense_total = round(fine_amt + fuel_amt + repair_amt + exam_amt + rental_amt + purchase_amt + other_out_amt, 2)
        return {
            "starting_balance": round(float(w.get("starting_balance") or 0.0), 2),
            "income_total": income_total,
            "expense_total": expense_total,
            "net_eur": round(float(w.get("balance") or 0.0) - float(w.get("starting_balance") or 0.0), 2),
            "ticket_count": int(w.get("ticket_count") or 0),
            "points": int(w.get("points") or 0),
            "income_sources": income_sources,
            "expenses": expenses,
            "tickets_by_car": tickets_by_car,
        }

    def get_economy_snapshot(self) -> dict[str, Any]:
        wallet = self.get_wallet()
        return {
            "wallet": wallet,
            "transactions": self.list_transactions(limit=40),
            "tickets": self.list_tickets(limit=30),
            "summary": self.get_economy_summary(wallet),
            "config": self.get_economy_config(),
        }

    def record_transaction(
        self,
        *,
        kind: str,
        amount: float,
        title: str,
        detail: str = "",
        car_model: str = "",
        game_clock: str = "",
        fuel_liters: float = 0.0,
    ) -> dict[str, Any]:
        amt = round(float(amount), 2)
        wallet = self.get_wallet()
        new_balance = round(wallet["balance"] + amt, 2)
        now = _utc_now()

        add_fuel_cost = round(-amt, 2) if kind == "fuel" and amt < 0 else 0.0
        add_fuel_l = round(max(0.0, float(fuel_liters)), 2) if kind == "fuel" else 0.0
        add_repair_cost = round(-amt, 2) if kind == "repair" and amt < 0 else 0.0
        add_earned = amt if amt > 0 and kind == "income" else 0.0  # refunds and car sales are not earnings
        add_fines = round(-amt, 2) if kind == "blitzer" and amt < 0 else 0.0

        cur = self._conn.execute(
            """
            INSERT INTO transactions (kind, amount, balance_after, title, detail, car_model, game_clock, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (kind, amt, new_balance, title.strip(), detail.strip(), car_model.strip(), game_clock.strip(), now),
        )
        self._conn.execute(
            """
            UPDATE wallet
               SET balance = ?,
                   total_fines = total_fines + ?,
                   total_fuel_cost = total_fuel_cost + ?,
                   total_fuel_liters = total_fuel_liters + ?,
                   total_repair_cost = total_repair_cost + ?,
                   total_earned = total_earned + ?,
                   updated_at = ?
             WHERE id = 1
            """,
            (new_balance, add_fines, add_fuel_cost, add_fuel_l, add_repair_cost, add_earned, now),
        )
        self._conn.commit()
        row = self._conn.execute(
            "SELECT * FROM transactions WHERE id = ?", (int(cur.lastrowid),)
        ).fetchone()
        assert row is not None
        return self._row_to_transaction(row)

    def record_ticket(
        self,
        *,
        poi_id: int | None,
        camera_name: str,
        speed_kmh: float,
        effective_speed_kmh: float,
        speed_limit_kmh: int,
        over_kmh: float,
        fine_eur: float,
        points: int,
        car_model: str = "",
        x: float = 0.0,
        z: float = 0.0,
        game_clock: str = "",
        detail_suffix: str = "",
    ) -> dict[str, Any]:
        fine = round(max(0.0, float(fine_eur)), 2)
        pts = max(0, int(points))
        wallet = self.get_wallet()
        new_balance = round(wallet["balance"] - fine, 2)
        now = _utc_now()

        t_cur = self._conn.execute(
            """
            INSERT INTO tickets (
                poi_id, camera_name, speed_kmh, effective_speed_kmh, speed_limit_kmh,
                over_kmh, fine_eur, points, car_model, x, z, game_clock, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                poi_id,
                camera_name.strip(),
                round(float(speed_kmh), 1),
                round(float(effective_speed_kmh), 1),
                int(speed_limit_kmh),
                round(float(over_kmh), 1),
                fine,
                pts,
                car_model.strip(),
                round(float(x), 2),
                round(float(z), 2),
                game_clock.strip(),
                now,
            ),
        )
        detail = f"{effective_speed_kmh:.0f} in {speed_limit_kmh} zone (+{over_kmh:.0f} km/h)"
        if pts > 0:
            detail += f" · +{pts} pt" + ("s" if pts > 1 else "")
        if detail_suffix:
            detail += f" · {detail_suffix}"

        clean_cam = camera_name.strip()
        if clean_cam.lower().startswith("blitzer "):
            clean_cam = clean_cam[8:].strip()
        tx_cur = self._conn.execute(
            """
            INSERT INTO transactions (kind, amount, balance_after, title, detail, car_model, game_clock, created_at)
            VALUES ('blitzer', ?, ?, ?, ?, ?, ?, ?)
            """,
            (-fine, new_balance, f"Speeding Ticket · {clean_cam or 'Speed Camera'}", detail, car_model.strip(), game_clock.strip(), now),
        )
        self._conn.execute(
            """
            UPDATE wallet
               SET balance = ?,
                   total_fines = total_fines + ?,
                   ticket_count = ticket_count + 1,
                   points = points + ?,
                   updated_at = ?
             WHERE id = 1
            """,
            (new_balance, fine, pts, now),
        )
        self._conn.commit()
        ticket_row = self._conn.execute(
            "SELECT * FROM tickets WHERE id = ?", (int(t_cur.lastrowid),)
        ).fetchone()
        tx_row = self._conn.execute(
            "SELECT * FROM transactions WHERE id = ?", (int(tx_cur.lastrowid),)
        ).fetchone()
        assert ticket_row is not None and tx_row is not None
        return {
            "ticket": self._row_to_ticket(ticket_row),
            "transaction": self._row_to_transaction(tx_row),
            "wallet": self.get_wallet(),
        }

    def add_clean_km(self, delta_km: float) -> None:
        if delta_km <= 0.0:
            return
        self._conn.execute(
            "UPDATE wallet SET clean_km = clean_km + ?, updated_at = ? WHERE id = 1",
            (round(float(delta_km), 3), _utc_now()),
        )
        self._conn.commit()

    def reset_economy(self) -> dict[str, Any]:
        start_bal = float(self.get_economy_config()["starting_balance"])
        now = _utc_now()
        self._conn.execute("DELETE FROM transactions")
        self._conn.execute("DELETE FROM tickets")
        self._conn.execute(
            """
            UPDATE wallet
               SET balance = ?,
                   starting_balance = ?,
                   total_fines = 0.0,
                   ticket_count = 0,
                   total_fuel_cost = 0.0,
                   total_fuel_liters = 0.0,
                   total_repair_cost = 0.0,
                   total_earned = 0.0,
                   clean_km = 0.0,
                   points = 0,
                   updated_at = ?
             WHERE id = 1
            """,
            (start_bal, start_bal, now),
        )
        self._conn.commit()
        return self.get_economy_snapshot()

    # --- Phase 3: Courier contract persistence ---
    def get_active_contract(self) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'active_contract'"
        ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(row["value"])
            return data if isinstance(data, dict) else None
        except ValueError:
            return None

    def set_active_contract(self, contract: dict[str, Any] | None) -> None:
        if contract is None:
            self._conn.execute("DELETE FROM meta WHERE key = 'active_contract'")
        else:
            self._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('active_contract', ?)",
                (json.dumps(contract, ensure_ascii=False),),
            )
        self._conn.commit()

    @staticmethod
    def _row_to_contract_history(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "cargo": str(row["cargo"]),
            "tier": str(row["tier"]),
            "pickup_name": str(row["pickup_name"]),
            "dropoff_name": str(row["dropoff_name"]),
            "distance_km": round(float(row["distance_km"]), 2),
            "base_eur": round(float(row["base_eur"]), 2),
            "clean_bonus_eur": round(float(row["clean_bonus_eur"]), 2),
            "time_bonus_eur": round(float(row["time_bonus_eur"]), 2),
            "total_eur": round(float(row["total_eur"]), 2),
            "clean": bool(row["clean"]),
            "on_time": bool(row["on_time"]),
            "elapsed_sec": round(float(row["elapsed_sec"]), 1),
            "car_model": str(row["car_model"]),
            "game_clock": str(row["game_clock"]),
            "completed_at": str(row["completed_at"]),
            "receipt": EifelDatabase._parse_receipt(row["receipt"]),
        }

    def record_completed_contract(
        self,
        *,
        cargo: str,
        tier: str,
        pickup_name: str,
        dropoff_name: str,
        distance_km: float,
        base_eur: float,
        clean_bonus_eur: float,
        time_bonus_eur: float,
        total_eur: float,
        clean: bool,
        on_time: bool,
        elapsed_sec: float,
        car_model: str = "",
        game_clock: str = "",
        job_id: str | None = None,
        receipt: dict[str, Any] | None = None,
        tx_id: int | None = None,
    ) -> dict[str, Any]:
        now = _utc_now()
        cur = self._conn.execute(
            """
            INSERT INTO contract_history (
                cargo, tier, pickup_name, dropoff_name, distance_km,
                base_eur, clean_bonus_eur, time_bonus_eur, total_eur,
                clean, on_time, elapsed_sec, car_model, game_clock, completed_at, job_id, receipt, tx_id
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cargo.strip(),
                tier.strip(),
                pickup_name.strip(),
                dropoff_name.strip(),
                round(float(distance_km), 2),
                round(float(base_eur), 2),
                round(float(clean_bonus_eur), 2),
                round(float(time_bonus_eur), 2),
                round(float(total_eur), 2),
                1 if clean else 0,
                1 if on_time else 0,
                round(max(0.0, float(elapsed_sec)), 1),
                car_model.strip(),
                game_clock.strip(),
                now,
                job_id or None,
                self._receipt_json(receipt),
                tx_id,
            ),
        )
        self._conn.execute("DELETE FROM meta WHERE key = 'active_contract'")
        self._conn.commit()
        row = self._conn.execute(
            "SELECT * FROM contract_history WHERE id = ?", (int(cur.lastrowid),)
        ).fetchone()
        assert row is not None
        return self._row_to_contract_history(row)

    def settle_contract(
        self,
        job_id: Any,
        *,
        transaction: dict[str, Any],
        record: dict[str, Any],
        clean_streak: int | None = None,
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Book streak, payout and history of a finished job together, at most once per job id.

        A job that is already in the history is not paid again: returns (None, existing record).
        """
        jid = str(job_id or "")
        if jid:
            row = self._conn.execute("SELECT * FROM contract_history WHERE job_id = ?", (jid,)).fetchone()
            if row is not None:
                self.set_active_contract(None)
                return None, self._row_to_contract_history(row)
        if clean_streak is not None:
            self.set_clean_streak(clean_streak)
        tx = self.record_transaction(**transaction)
        rec = self.record_completed_contract(**record, job_id=jid, tx_id=tx["id"])
        if rec["receipt"]:
            tx["receipt"] = rec["receipt"]
        return tx, rec

    @staticmethod
    def _contract_kind_where(kind: str) -> str:
        if kind == "passenger":
            return "WHERE tier LIKE 'ride:%'"
        if kind == "taxi":
            return "WHERE tier LIKE 'taxi:%'"
        career = "(tier LIKE 'rescue:%' OR tier LIKE 'test:%' OR tier LIKE 'transfer:%' OR tier LIKE 'group:%')"
        if kind == "career":
            return f"WHERE {career}"
        if kind == "courier":
            return f"WHERE tier NOT LIKE 'ride:%' AND tier NOT LIKE 'taxi:%' AND NOT {career}"
        return ""

    def list_contract_history(self, limit: int = 20, *, kind: str = "all") -> list[dict[str, Any]]:
        where = self._contract_kind_where(kind)
        rows = self._conn.execute(
            f"SELECT * FROM contract_history {where} ORDER BY id DESC LIMIT ?",
            (max(1, min(100, int(limit))),),
        ).fetchall()
        return [self._row_to_contract_history(r) for r in rows]

    def get_contract_stats(self, *, kind: str = "all") -> dict[str, Any]:
        where = self._contract_kind_where(kind)
        row = self._conn.execute(
            f"""
            SELECT COALESCE(SUM(tier <> 'chain:part'), 0) AS completed, -- a tour counts once, with its last delivery
                   COALESCE(SUM(total_eur), 0.0) AS earned,
                   COALESCE(SUM(distance_km), 0.0) AS total_km,
                   COALESCE(SUM(clean AND tier <> 'chain:part'), 0) AS clean_count
              FROM contract_history
              {where}
            """
        ).fetchone()
        return {
            "completed": int(row["completed"]) if row else 0,
            "earned": round(float(row["earned"]), 2) if row else 0.0,
            "total_km": round(float(row["total_km"]), 1) if row else 0.0,
            "clean_count": int(row["clean_count"]) if row else 0,
        }

    def clear_contract_history(self) -> None:
        self._conn.execute("DELETE FROM contract_history")
        self._conn.execute(
            "DELETE FROM meta WHERE key IN ('active_contract', 'ride_refresh_state', 'ride_offers_cache', 'taxi_refresh_state', 'taxi_offers_cache', 'clean_streak')"
        )
        self._conn.commit()

    def get_clean_streak(self) -> int:
        row = self._conn.execute("SELECT value FROM meta WHERE key = 'clean_streak'").fetchone()
        if not row:
            return 0
        try:
            return max(0, min(5, int(row["value"])))
        except (TypeError, ValueError):
            return 0

    def set_clean_streak(self, count: int) -> int:
        val = max(0, min(5, int(count)))
        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('clean_streak', ?)",
            (str(val),),
        )
        self._conn.commit()
        return val

    def get_ride_refresh_remaining_sec(self) -> float:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'ride_refresh_state'"
        ).fetchone()
        if not row:
            return 0.0
        try:
            saved = json.loads(row["value"])
            if isinstance(saved, dict):
                return max(0.0, float(saved.get("remaining_sec", 0.0)))
        except (TypeError, ValueError):
            pass
        return 0.0

    def set_ride_refresh_remaining_sec(self, remaining_sec: float) -> None:
        rem = round(max(0.0, float(remaining_sec)), 2)
        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('ride_refresh_state', ?)",
            (json.dumps({"remaining_sec": rem}),),
        )
        self._conn.commit()

    def get_cached_ride_offers(self) -> list[dict[str, Any]]:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'ride_offers_cache'"
        ).fetchone()
        if not row:
            return []
        try:
            saved = json.loads(row["value"])
            if isinstance(saved, list):
                return [
                    o for o in saved
                    if isinstance(o, dict) and o.get("id") and isinstance(o.get("pickup"), dict) and isinstance(o.get("dropoff"), dict)
                ]
        except ValueError:
            pass
        return []

    def set_cached_ride_offers(self, offers: list[dict[str, Any]]) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('ride_offers_cache', ?)",
            (json.dumps(list(offers), ensure_ascii=False),),
        )
        self._conn.commit()

    def get_taxi_refresh_remaining_sec(self) -> float:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'taxi_refresh_state'"
        ).fetchone()
        if not row:
            return 0.0
        try:
            saved = json.loads(row["value"])
            if isinstance(saved, dict):
                return max(0.0, float(saved.get("remaining_sec", 0.0)))
        except (TypeError, ValueError):
            pass
        return 0.0

    def set_taxi_refresh_remaining_sec(self, remaining_sec: float) -> None:
        rem = round(max(0.0, float(remaining_sec)), 2)
        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('taxi_refresh_state', ?)",
            (json.dumps({"remaining_sec": rem}),),
        )
        self._conn.commit()

    def get_cached_taxi_offers(self) -> list[dict[str, Any]]:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'taxi_offers_cache'"
        ).fetchone()
        if not row:
            return []
        try:
            saved = json.loads(row["value"])
            if isinstance(saved, list):
                return [
                    o for o in saved
                    if isinstance(o, dict) and o.get("id") and isinstance(o.get("pickup"), dict) and isinstance(o.get("dropoff"), dict)
                ]
        except ValueError:
            pass
        return []

    def set_cached_taxi_offers(self, offers: list[dict[str, Any]]) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('taxi_offers_cache', ?)",
            (json.dumps(list(offers), ensure_ascii=False),),
        )
        self._conn.commit()

    # --- Phase 4A: Virtual garage & dealership persistence ---
    @staticmethod
    def _row_to_garage_car(row: sqlite3.Row) -> dict[str, Any]:
        try:
            aliases_raw = json.loads(row["aliases"] or "[]")
            aliases = [str(a).strip() for a in aliases_raw if str(a).strip()] if isinstance(aliases_raw, list) else []
        except ValueError:
            aliases = []
        return {
            "id": int(row["id"]),
            "catalog_id": str(row["catalog_id"]),
            "name": str(row["name"]),
            "make": str(row["make"]),
            "tier": str(row["tier"]),
            "purchase_price": round(float(row["purchase_price"]), 2),
            "is_starter": bool(row["is_starter"]),
            "aliases": aliases,
            "km_driven": round(float(row["km_driven"]), 1),
            "clean_km": round(float(row["clean_km"] if "clean_km" in row.keys() else row["km_driven"]), 1),
            "max_speed_kmh": round(float(row["max_speed_kmh"] if "max_speed_kmh" in row.keys() else 0.0), 1),
            "jobs_completed": int(row["jobs_completed"]),
            "acquired_at": str(row["acquired_at"]),
        }

    def list_garage_cars(self) -> list[dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM garage_cars ORDER BY id ASC").fetchall()
        return [self._row_to_garage_car(r) for r in rows]

    def get_garage_car(self, car_id: int) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM garage_cars WHERE id = ?", (int(car_id),)).fetchone()
        return self._row_to_garage_car(row) if row else None

    def get_garage_car_by_catalog(self, catalog_id: str) -> dict[str, Any] | None:
        row = self._conn.execute("SELECT * FROM garage_cars WHERE catalog_id = ?", (str(catalog_id),)).fetchone()
        return self._row_to_garage_car(row) if row else None

    def add_garage_car(
        self,
        *,
        catalog_id: str,
        name: str,
        make: str = "",
        tier: str = "starter",
        purchase_price: float = 0.0,
        is_starter: bool = False,
        aliases: list[str] | None = None,
    ) -> dict[str, Any]:
        clean_aliases = sorted({str(a).strip() for a in (aliases or []) if str(a).strip()})
        cur = self._conn.execute(
            """
            INSERT INTO garage_cars (catalog_id, name, make, tier, purchase_price, is_starter, aliases, acquired_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(catalog_id).strip(),
                str(name).strip(),
                str(make).strip(),
                str(tier).strip(),
                round(max(0.0, float(purchase_price)), 2),
                1 if is_starter else 0,
                json.dumps(clean_aliases, ensure_ascii=False),
                _utc_now(),
            ),
        )
        self._conn.commit()
        car = self.get_garage_car(int(cur.lastrowid))
        assert car is not None
        return car

    def add_garage_car_alias(self, car_id: int, raw_alias: str) -> dict[str, Any] | None:
        alias = str(raw_alias or "").strip()
        car = self.get_garage_car(car_id)
        if car is None or not alias:
            return car
        aliases = list(car["aliases"])
        if alias not in aliases:
            aliases.append(alias)
            self._conn.execute(
                "UPDATE garage_cars SET aliases = ? WHERE id = ?",
                (json.dumps(aliases, ensure_ascii=False), int(car_id)),
            )
            self._conn.commit()
        return self.get_garage_car(car_id)

    def remove_garage_car(self, car_id: int) -> bool:
        cur = self._conn.execute("DELETE FROM garage_cars WHERE id = ?", (int(car_id),))
        self._conn.commit()
        return cur.rowcount > 0

    def add_garage_car_stats(
        self,
        car_id: int,
        *,
        delta_km: float = 0.0,
        delta_clean_km: float = 0.0,
        delta_jobs: int = 0,
        peak_speed_kmh: float = 0.0,
    ) -> None:
        if delta_km <= 0.0 and delta_clean_km <= 0.0 and delta_jobs <= 0 and peak_speed_kmh <= 0.0:
            return
        self._conn.execute(
            """
            UPDATE garage_cars
               SET km_driven = km_driven + ?,
                   clean_km = clean_km + ?,
                   jobs_completed = jobs_completed + ?,
                   max_speed_kmh = MAX(max_speed_kmh, ?)
             WHERE id = ?
            """,
            (
                round(max(0.0, float(delta_km)), 3),
                round(max(0.0, float(delta_clean_km)), 3),
                max(0, int(delta_jobs)),
                round(max(0.0, float(peak_speed_kmh)), 1),
                int(car_id),
            ),
        )
        self._conn.commit()

    def get_car_logbook_sources(self) -> dict[str, list[dict[str, Any]]]:
        """Fetch read-only historical rows across tickets, contracts, laps & expenses."""
        t_rows = self._conn.execute(
            "SELECT id, camera_name, speed_kmh, effective_speed_kmh, speed_limit_kmh, over_kmh, fine_eur, points, car_model, game_clock, created_at FROM tickets ORDER BY id DESC"
        ).fetchall()
        c_rows = self._conn.execute(
            "SELECT id, cargo, tier, pickup_name, dropoff_name, distance_km, total_eur, clean, on_time, elapsed_sec, car_model, game_clock, completed_at FROM contract_history ORDER BY id DESC"
        ).fetchall()
        l_rows = self._conn.execute(
            "SELECT id, lap_time_sec, damage_taken, car_model, is_taxi, valid, game_clock, completed_at FROM nordschleife_laps ORDER BY id DESC"
        ).fetchall()
        tx_rows = self._conn.execute(
            "SELECT id, kind, amount, title, car_model FROM transactions WHERE kind IN ('fuel', 'repair') ORDER BY id DESC"
        ).fetchall()
        return {
            "tickets": [dict(r) for r in t_rows],
            "contracts": [dict(r) for r in c_rows],
            "laps": [dict(r) for r in l_rows],
            "expenses": [dict(r) for r in tx_rows],
        }

    def get_garage_config(self) -> dict[str, Any]:
        # Vehicle ownership enforcement is always ON for Zero-to-Hero immersion
        return {"enforce_garage": True}

    def set_garage_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        cfg = {"enforce_garage": True}
        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('garage_config', ?)",
            (json.dumps(cfg, ensure_ascii=False),),
        )
        self._conn.commit()
        return cfg

    def clear_garage(self) -> None:
        self._conn.execute("DELETE FROM garage_cars")
        self._conn.commit()

    def get_car_pi_overrides(self) -> dict[str, int]:
        row = self._conn.execute("SELECT value FROM meta WHERE key = 'car_pi_overrides'").fetchone()
        out: dict[str, int] = {}
        if row:
            try:
                saved = json.loads(row["value"])
                if isinstance(saved, dict):
                    for k, v in saved.items():
                        iv = int(v)
                        if 1 <= iv <= 9999:
                            out[str(k)] = iv
            except (TypeError, ValueError):
                pass
        return out

    def set_car_pi_override(self, catalog_id: str, pi_value: int | None) -> dict[str, int]:
        cid = str(catalog_id or "").strip()
        if not cid:
            raise ValueError("Missing catalog_id.")
        overrides = self.get_car_pi_overrides()
        if pi_value is None:
            overrides.pop(cid, None)
        else:
            iv = int(pi_value)
            if not (1 <= iv <= 9999):
                raise ValueError("ACE index rating must be an integer between 1 and 9999.")
            overrides[cid] = iv
        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('car_pi_overrides', ?)",
            (json.dumps(overrides, ensure_ascii=False),),
        )
        self._conn.commit()
        return overrides

    # --- Phase 4C: Nordschleife lap records & NurbTaxi license ---
    @staticmethod
    def _row_to_nord_lap(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "lap_time_sec": round(float(row["lap_time_sec"]), 2),
            "damage_taken": round(float(row["damage_taken"]), 1),
            "max_damage": round(float(row["max_damage"]), 1),
            "car_model": str(row["car_model"]),
            "is_taxi": bool(row["is_taxi"]),
            "valid": bool(row["valid"]),
            "invalid_reason": str(row["invalid_reason"]),
            "game_clock": str(row["game_clock"]),
            "completed_at": str(row["completed_at"]),
        }

    def record_nordschleife_lap(
        self,
        *,
        lap_time_sec: float,
        damage_taken: float,
        max_damage: float,
        car_model: str = "",
        is_taxi: bool = False,
        valid: bool = True,
        invalid_reason: str = "",
        game_clock: str = "",
    ) -> dict[str, Any]:
        now = _utc_now()
        cur = self._conn.execute(
            """
            INSERT INTO nordschleife_laps (
                lap_time_sec, damage_taken, max_damage, car_model,
                is_taxi, valid, invalid_reason, game_clock, completed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                round(max(0.0, float(lap_time_sec)), 2),
                round(max(0.0, float(damage_taken)), 1),
                round(max(0.0, float(max_damage)), 1),
                str(car_model or "").strip(),
                1 if is_taxi else 0,
                1 if valid else 0,
                str(invalid_reason or "").strip(),
                str(game_clock or "").strip(),
                now,
            ),
        )
        self._conn.commit()
        row = self._conn.execute(
            "SELECT * FROM nordschleife_laps WHERE id = ?", (int(cur.lastrowid),)
        ).fetchone()
        assert row is not None
        return self._row_to_nord_lap(row)

    def list_nordschleife_laps(self, limit: int = 30) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM nordschleife_laps ORDER BY id DESC LIMIT ?",
            (max(1, min(100, int(limit))),),
        ).fetchall()
        return [self._row_to_nord_lap(r) for r in rows]

    def get_ring_taxi_license(self, required_laps: int = 3) -> dict[str, Any]:
        req = max(1, int(required_laps))
        agg = self._conn.execute(
            """
            SELECT COUNT(*) AS total_attempts,
                   COALESCE(SUM(CASE WHEN valid = 1 THEN 1 ELSE 0 END), 0) AS valid_laps,
                   COALESCE(SUM(CASE WHEN valid = 1 AND is_taxi = 1 THEN 1 ELSE 0 END), 0) AS taxi_laps
              FROM nordschleife_laps
            """
        ).fetchone()
        best = self._conn.execute(
            """
            SELECT lap_time_sec, car_model
              FROM nordschleife_laps
             WHERE valid = 1 AND lap_time_sec > 0
             ORDER BY lap_time_sec ASC
             LIMIT 1
            """
        ).fetchone()
        valid_laps = int(agg["valid_laps"]) if agg else 0
        return {
            "valid_laps": valid_laps,
            "required_laps": req,
            "laps_remaining": max(0, req - valid_laps),
            "unlocked": valid_laps >= req,
            "taxi_laps": int(agg["taxi_laps"]) if agg else 0,
            "total_attempts": int(agg["total_attempts"]) if agg else 0,
            "best_lap_sec": round(float(best["lap_time_sec"]), 2) if best else None,
            "best_lap_car": str(best["car_model"]) if best else "",
        }

    def clear_nordschleife_laps(self) -> None:
        self._conn.execute("DELETE FROM nordschleife_laps")
        self._conn.commit()

    # ------------------------------------------------------------------
    # NPC Messages & Special Quests (Phase 4D)
    # ------------------------------------------------------------------
    @staticmethod
    def _row_to_npc_message(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "msg_key": str(row["msg_key"]),
            "contact_id": str(row["contact_id"]),
            "sender_name": str(row["sender_name"]),
            "body": str(row["body"]),
            "quest_id": str(row["quest_id"] or ""),
            "read": bool(row["read"]),
            "game_clock": str(row["game_clock"] or ""),
            "created_at": str(row["created_at"]),
        }

    def add_npc_message(
        self,
        *,
        msg_key: str,
        contact_id: str,
        sender_name: str,
        body: str,
        quest_id: str = "",
        game_clock: str = "",
        read: bool = False,
    ) -> dict[str, Any] | None:
        key = str(msg_key or "").strip()
        if not key:
            raise ValueError("msg_key is required")
        cur = self._conn.execute(
            """
            INSERT OR IGNORE INTO npc_messages (
                msg_key, contact_id, sender_name, body, quest_id, read, game_clock, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                key,
                str(contact_id or "").strip(),
                str(sender_name or "").strip(),
                str(body or "").strip(),
                str(quest_id or "").strip(),
                1 if read else 0,
                str(game_clock or "").strip(),
                _utc_now(),
            ),
        )
        self._conn.commit()
        if cur.rowcount == 0:
            return None
        row = self._conn.execute(
            "SELECT * FROM npc_messages WHERE msg_key = ?", (key,)
        ).fetchone()
        return self._row_to_npc_message(row) if row else None

    def list_npc_msg_keys(self) -> set[str]:
        """Keys of all messages ever received; unlocks must not depend on the display limit."""
        rows = self._conn.execute("SELECT DISTINCT msg_key FROM npc_messages").fetchall()
        return {str(r["msg_key"]) for r in rows}

    def list_npc_messages(self, contact_id: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
        lim = max(1, min(500, int(limit)))
        if contact_id:
            rows = self._conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM npc_messages WHERE contact_id = ? ORDER BY id DESC LIMIT ?
                ) ORDER BY id ASC
                """,
                (str(contact_id).strip(), lim),
            ).fetchall()
        else:
            rows = self._conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM npc_messages ORDER BY id DESC LIMIT ?
                ) ORDER BY id ASC
                """,
                (lim,),
            ).fetchall()
        return [self._row_to_npc_message(r) for r in rows]

    def get_unread_message_counts(self) -> dict[str, Any]:
        rows = self._conn.execute(
            """
            SELECT contact_id, COUNT(*) AS cnt
              FROM npc_messages
             WHERE read = 0
             GROUP BY contact_id
            """
        ).fetchall()
        by_contact: dict[str, int] = {}
        total = 0
        for r in rows:
            cnt = int(r["cnt"] or 0)
            by_contact[str(r["contact_id"])] = cnt
            total += cnt
        return {"total": total, "by_contact": by_contact}

    def mark_messages_read(self, contact_id: str | None = None) -> int:
        if contact_id:
            cur = self._conn.execute(
                "UPDATE npc_messages SET read = 1 WHERE read = 0 AND contact_id = ?",
                (str(contact_id).strip(),),
            )
        else:
            cur = self._conn.execute("UPDATE npc_messages SET read = 1 WHERE read = 0")
        self._conn.commit()
        return int(cur.rowcount or 0)

    def get_quest_states(self) -> dict[str, dict[str, Any]]:
        rows = self._conn.execute("SELECT * FROM quest_states").fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            out[str(r["quest_id"])] = {
                "quest_id": str(r["quest_id"]),
                "status": str(r["status"]),
                "completed_at": str(r["completed_at"] or ""),
                "payout_eur": round(float(r["payout_eur"] or 0.0), 2),
                "elapsed_sec": round(float(r["elapsed_sec"] or 0.0), 2),
                "best_lap_sec": round(float(r["best_lap_sec"]), 2) if r["best_lap_sec"] is not None else None,
            }
        return out

    def mark_quest_completed(
        self,
        quest_id: str,
        *,
        payout_eur: float = 0.0,
        elapsed_sec: float = 0.0,
        best_lap_sec: float | None = None,
    ) -> dict[str, Any]:
        qid = str(quest_id or "").strip()
        now = _utc_now()
        self._conn.execute(
            """
            INSERT INTO quest_states (quest_id, status, completed_at, payout_eur, elapsed_sec, best_lap_sec)
            VALUES (?, 'completed', ?, ?, ?, ?)
            ON CONFLICT(quest_id) DO UPDATE SET
                status = 'completed',
                completed_at = excluded.completed_at,
                payout_eur = excluded.payout_eur,
                elapsed_sec = excluded.elapsed_sec,
                best_lap_sec = COALESCE(excluded.best_lap_sec, quest_states.best_lap_sec)
            """,
            (
                qid,
                now,
                round(float(payout_eur), 2),
                round(float(elapsed_sec), 2),
                round(float(best_lap_sec), 2) if best_lap_sec is not None else None,
            ),
        )
        self._conn.commit()
        row = self._conn.execute(
            "SELECT * FROM quest_states WHERE quest_id = ?", (qid,)
        ).fetchone()
        assert row is not None
        return {
            "quest_id": str(row["quest_id"]),
            "status": str(row["status"]),
            "completed_at": str(row["completed_at"] or ""),
            "payout_eur": round(float(row["payout_eur"] or 0.0), 2),
            "elapsed_sec": round(float(row["elapsed_sec"] or 0.0), 2),
            "best_lap_sec": round(float(row["best_lap_sec"]), 2) if row["best_lap_sec"] is not None else None,
        }

    def get_active_quest(self) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'active_quest'"
        ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(str(row["value"]))
            return data if isinstance(data, dict) else None
        except (ValueError, TypeError):
            return None

    def set_active_quest(self, payload: dict[str, Any] | None) -> None:
        if payload is None:
            self._conn.execute("DELETE FROM meta WHERE key = 'active_quest'")
        else:
            self._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('active_quest', ?)",
                (json.dumps(payload),),
            )
        self._conn.commit()

    def clear_messages_and_quests(self) -> None:
        self._conn.execute("DELETE FROM npc_messages")
        self._conn.execute("DELETE FROM quest_states")
        self._conn.execute("DELETE FROM meta WHERE key = 'active_quest'")
        self._conn.commit()

    # --- FM Radio Config & Saved Stations ---
    def get_carplay_config(self) -> dict[str, Any]:
        default = {
            "volume": 0.55,
            "auto_pause_outside_game": True,
            "last_station_id": "eifel_nbr",
        }
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'carplay_config'"
        ).fetchone()
        if not row:
            return dict(default)
        try:
            saved = json.loads(str(row["value"]))
            if not isinstance(saved, dict):
                return dict(default)
            out = dict(default)
            if "volume" in saved:
                out["volume"] = round(max(0.0, min(1.0, float(saved["volume"]))), 2)
            if "auto_pause_outside_game" in saved:
                out["auto_pause_outside_game"] = bool(saved["auto_pause_outside_game"])
            if "last_station_id" in saved and str(saved["last_station_id"]).strip():
                out["last_station_id"] = str(saved["last_station_id"]).strip()[:64]
            return out
        except (ValueError, TypeError):
            return dict(default)

    def set_carplay_config(self, updates: dict[str, Any]) -> dict[str, Any]:
        cfg = self.get_carplay_config()
        if "volume" in updates and updates["volume"] is not None:
            cfg["volume"] = round(max(0.0, min(1.0, float(updates["volume"]))), 2)
        if "auto_pause_outside_game" in updates:
            cfg["auto_pause_outside_game"] = bool(updates["auto_pause_outside_game"])
        if "last_station_id" in updates and str(updates["last_station_id"]).strip():
            cfg["last_station_id"] = str(updates["last_station_id"]).strip()[:64]
        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('carplay_config', ?)",
            (json.dumps(cfg),),
        )
        self._conn.commit()
        return cfg

    def get_carplay_favorites(self) -> list[dict[str, Any]]:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'carplay_favorites'"
        ).fetchone()
        if not row:
            return []
        try:
            data = json.loads(str(row["value"]))
            return [x for x in data if isinstance(x, dict) and x.get("stream_url")] if isinstance(data, list) else []
        except (ValueError, TypeError):
            return []

    def save_carplay_favorite(self, station: dict[str, Any]) -> list[dict[str, Any]]:
        favs = self.get_carplay_favorites()
        sid = str(station.get("id") or "")
        surl = str(station.get("stream_url") or "").lower()
        favs = [
            f for f in favs
            if str(f.get("id") or "") != sid and str(f.get("stream_url") or "").lower() != surl
        ]
        favs.insert(0, dict(station))
        favs = favs[:40]
        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('carplay_favorites', ?)",
            (json.dumps(favs),),
        )
        self._conn.commit()
        return favs

    def delete_carplay_favorite(self, station_id: str) -> list[dict[str, Any]]:
        sid = str(station_id or "").strip()
        favs = [f for f in self.get_carplay_favorites() if str(f.get("id") or "") != sid]
        self._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('carplay_favorites', ?)",
            (json.dumps(favs),),
        )
        self._conn.commit()
        return favs

    # --- Phase 5 / v0.3.0: EifelRentals (Nordschleife Track Rentals) ---
    def get_active_rental(self) -> dict[str, Any] | None:
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key = 'active_rental'"
        ).fetchone()
        if not row:
            return None
        try:
            data = json.loads(str(row["value"]))
            return data if isinstance(data, dict) else None
        except (ValueError, TypeError):
            return None

    def set_active_rental(self, payload: dict[str, Any] | None) -> None:
        if payload is None:
            self._conn.execute("DELETE FROM meta WHERE key = 'active_rental'")
        else:
            self._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES ('active_rental', ?)",
                (json.dumps(payload),),
            )
        self._conn.commit()

    def record_rental_history(self, rec: dict[str, Any]) -> dict[str, Any]:
        now = _utc_now()
        cur = self._conn.execute(
            """
            INSERT INTO rental_history(
                catalog_id, car_name, tier, laps_booked, laps_completed, overtime_laps,
                rental_fee_eur, overtime_fee_eur, damage_pts, deductible_eur,
                fines_eur, recovery_fee_eur, total_cost_eur, best_lap_sec,
                return_reason, started_at, completed_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                str(rec.get("catalog_id") or ""),
                str(rec.get("car_name") or ""),
                str(rec.get("tier") or "street"),
                int(rec.get("laps_booked") or 1),
                int(rec.get("laps_completed") or 0),
                int(rec.get("overtime_laps") or 0),
                round(float(rec.get("rental_fee_eur") or 0.0), 2),
                round(float(rec.get("overtime_fee_eur") or 0.0), 2),
                round(float(rec.get("damage_pts") or 0.0), 1),
                round(float(rec.get("deductible_eur") or 0.0), 2),
                round(float(rec.get("fines_eur") or 0.0), 2),
                round(float(rec.get("recovery_fee_eur") or 0.0), 2),
                round(float(rec.get("total_cost_eur") or 0.0), 2),
                round(float(rec["best_lap_sec"]), 2) if rec.get("best_lap_sec") is not None else None,
                str(rec.get("return_reason") or "returned"),
                str(rec.get("started_at") or now),
                now,
            ),
        )
        self._conn.commit()
        row = self._conn.execute("SELECT * FROM rental_history WHERE id = ?", (cur.lastrowid,)).fetchone()
        assert row is not None
        return self._row_to_rental_history(row)

    @staticmethod
    def _row_to_rental_history(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": int(row["id"]),
            "catalog_id": str(row["catalog_id"]),
            "car_name": str(row["car_name"]),
            "tier": str(row["tier"]),
            "laps_booked": int(row["laps_booked"]),
            "laps_completed": int(row["laps_completed"]),
            "overtime_laps": int(row["overtime_laps"]),
            "rental_fee_eur": round(float(row["rental_fee_eur"]), 2),
            "overtime_fee_eur": round(float(row["overtime_fee_eur"]), 2),
            "damage_pts": round(float(row["damage_pts"]), 1),
            "deductible_eur": round(float(row["deductible_eur"]), 2),
            "fines_eur": round(float(row["fines_eur"]), 2),
            "recovery_fee_eur": round(float(row["recovery_fee_eur"]), 2),
            "total_cost_eur": round(float(row["total_cost_eur"]), 2),
            "best_lap_sec": round(float(row["best_lap_sec"]), 2) if row["best_lap_sec"] is not None else None,
            "return_reason": str(row["return_reason"]),
            "started_at": str(row["started_at"]),
            "completed_at": str(row["completed_at"]),
        }

    def list_rental_history(self, limit: int = 20) -> list[dict[str, Any]]:
        rows = self._conn.execute(
            "SELECT * FROM rental_history ORDER BY id DESC LIMIT ?", (int(limit),)
        ).fetchall()
        return [self._row_to_rental_history(r) for r in rows]

    def clear_rentals(self) -> None:
        self._conn.execute("DELETE FROM rental_history")
        self._conn.execute("DELETE FROM meta WHERE key = 'active_rental'")
        self._conn.commit()
