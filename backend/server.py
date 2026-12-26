#!/usr/bin/env python3
"""
EifelRP — Companion Backend Server
============================================
Runs the read-only ACE 0.10 telemetry bridge, SQLite POI + road-trail store,
global POI-pinning hotkey (default: F9), and local HTTP + WebSocket server
for the modular browser/overlay UI.

Usage:
    python backend/server.py
    python backend/server.py --port 8765 --pin-key F9
    python backend/server.py --demo   # Synthetic Eifel drive for UI testing
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import math
from pathlib import Path
import socket
import sys
import threading
import time
import traceback
from typing import Any

# Support running directly via `python backend/server.py`
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend import APP_VERSION
from backend import career_jobs, console_de, driving_record, extras, nearby, pairing, rival, single_instance
from backend import backups, diagnose
console_de.install()

from backend.car_catalog import CAR_BY_ID, match_catalog_car
from backend.carplay import (
    CarPlayDirectory,
    DEFAULT_EIFEL_LAT,
    DEFAULT_EIFEL_LON,
    ace_xz_to_latlon,
    get_eifel_presets,
    sanitize_station_record,
)
from backend.contracts import ContractEngine
from backend.database import EifelDatabase, POI_CATEGORIES
from backend.economy import EconomyEngine
from backend.eifel_vectors import BUILTIN_PLACES, fetch_and_cache_eifel_vectors
from backend.garage import GarageEngine
from backend.gp_track import GpLapTracker
from backend.messages import MessagesEngine
from backend.hotkeys import (
    GlobalHotkeyWatcher,
    VK_MAP,
    play_blitzer_sound,
    play_cash_sound,
    play_passenger_warn_sound,
    play_payout_sound,
    play_pin_beep,
    play_prompt_sound,
    play_radar_warn_sound,
    set_chime_volume,
)
from backend.nordschleife import (
    NordschleifeLapTracker,
    _extract_damage as extract_car_damage,
    _extract_max_zone_damage as extract_max_zone_damage,
    PAST_GP_FORK_SECTOR,
    _is_car_wrecked,
)
from backend.qr import render_qr_svg
from backend.rentals import TRACK_GP, TRACK_NORD, RentalEngine
from backend.router import EifelRoadRouter
from backend.seed_pois import build_starter_pois
from backend.telemetry import ACEvoTelemetryReader, DemoTelemetryReader, is_eifel_free_roam
from backend.ws_server import HttpRequest, LocalAppServer, WebSocketClient

TRAIL_MIN_STEP_M = 10.0  # Minimum distance before recording next breadcrumb
TRAIL_MAX_JUMP_M = 250.0  # Ignore teleports / fast-travel jumps
DEFAULT_PORT = 8765
PASSENGER_WARN_GAP_SEC = 2.0  # at most one complaint tone in this time
DEFAULT_FALLBACK_PORTS: tuple[int, ...] = (18765, 28765, 38765, 0)


def detect_lan_ip() -> str:
    """Return the PC's active local network IPv4 address (never sends any network packets)."""
    for probe in (("10.255.255.255", 1), ("8.8.8.8", 80)):
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect(probe)
                ip = str(s.getsockname()[0])
                if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                    return ip
        except OSError:
            continue
    try:
        _, _, ips = socket.gethostbyname_ex(socket.gethostname())
        for ip in ips:
            if ip.startswith(("192.168.", "10.", "172.")):
                return ip
        for ip in ips:
            if ip and not ip.startswith("127."):
                return ip
    except OSError:
        pass
    return "127.0.0.1"


class EifelCompanionApp:
    """Shared modular core that Phase 2–4 plugins will plug into."""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        port: int = DEFAULT_PORT,
        allow_port_fallback: bool = True,
        hz: float = 20.0,
        pin_key: str = "NONE",
        enable_beep: bool = True,
        demo_mode: bool = False,
        on_overlay_config_change: Any = None,
        on_phone_peek: Any = None,
        on_phone_prompt: Any = None,
        on_phone_command: Any = None,
        overlay_state_provider: Any = None,
    ) -> None:
        self.host = host
        self.port = port
        self.allow_port_fallback = bool(allow_port_fallback)
        self.server_ready_event = threading.Event()
        self.startup_error: str | None = None
        self.hz = max(2.0, min(60.0, hz))
        self.pin_key = (pin_key or "NONE").strip().upper()
        self._cli_enable_beep = bool(enable_beep)
        self.enable_beep = bool(enable_beep)
        self.demo_mode = demo_mode
        self.on_overlay_config_change = on_overlay_config_change
        self.on_phone_peek = on_phone_peek
        self.on_phone_prompt = on_phone_prompt
        self.on_phone_command = on_phone_command
        self.overlay_state_provider = overlay_state_provider
        self._loop: asyncio.AbstractEventLoop | None = None

        data_dir = REPO_ROOT / "data"
        self.vectors_path = data_dir / "eifel_vectors.json"
        self._vectors_fetching = False
        self._vectors_error: str | None = None
        self._vectors_cache_mtime: float | None = None
        self._vectors_cache_raw: bytes | None = None
        self._vectors_cache_gz: bytes | None = None
        # Career Edition: the demo drive gets its own save, so trying it out never touches the career.
        self.db = EifelDatabase(
            db_path=data_dir / ("eifel_rpg_demo.db" if demo_mode else "eifel_rpg.db"),
            pois_json_path=data_dir / ("pois_demo.json" if demo_mode else "pois.json"),
        )
        self.db.report_error = lambda step: self._report_loop_error(step)  # late lookup: diagnose.install wraps the method
        saved_ov = self.db.get_overlay_config()
        if self.host == "127.0.0.1" and bool(saved_ov.get("lan_enabled", False)):
            self.host = "0.0.0.0"
        self.enable_beep = self._cli_enable_beep and bool(saved_ov.get("sound_alerts", True))
        set_chime_volume(float(saved_ov.get("alert_volume", 0.75)))
        self._seeded_poi_count = self.db.seed_starter_pois(build_starter_pois(), force=False)
        self._cached_pois: list[dict[str, Any]] = self.db.list_pois()
        self.economy = EconomyEngine(self.db)
        self._last_economy_alert: dict[str, Any] = dict(self.economy.latest_status)
        self.router = EifelRoadRouter(self.vectors_path)
        self.lap_tracker = NordschleifeLapTracker(self.db, self.vectors_path)
        self._last_nord_live: dict[str, Any] = dict(self.lap_tracker.latest_live)
        self.rentals = RentalEngine(
            self.db,
            is_on_track_fn=lambda x, z: self.lap_tracker.is_on_track(x, z, radius_m=34.0),
            is_on_gp_fn=self.lap_tracker.is_on_gp_track,
        )
        self.gp_tracker = GpLapTracker(is_on_gp_fn=self.lap_tracker.is_on_gp_track)
        self._lap_rental_id = ""  # active rental the lap trackers work for
        self._rental_skips_lap = False  # the running Nordschleife lap is neither billed nor counted
        self._last_rental_live: dict[str, Any] = dict(self.rentals.latest_live)
        self.garage = GarageEngine(self.db, rental_lookup=self.rentals.is_model_active_rental)
        self.contracts = ContractEngine(self.db, self.router)
        if not self.contracts.taxi_offers and not (
            self.contracts.active and self.contracts.active.get("job_type") == "taxi"
        ):
            self.contracts.generate_taxi_offers(self._cached_pois)
        self._last_contract_live: dict[str, Any] | None = None
        self._last_passenger_warn_ts = float("-inf")
        self._last_ride_cd_rem: int = self.contracts.ride_refresh_remaining_sec
        self._last_taxi_cd_rem: int = self.contracts.taxi_refresh_remaining_sec
        self._refreshing_offers = False

        self.reader = DemoTelemetryReader() if demo_mode else ACEvoTelemetryReader()
        self.latest_telemetry: dict[str, Any] = self.reader.read()

        init_lic = self.db.get_ring_taxi_license(required_laps=self.lap_tracker.required_laps)
        self._last_best_lap_sec: float | None = init_lic.get("best_lap_sec")
        init_cur = self.garage.get_current(self.latest_telemetry)
        self.messages = MessagesEngine(self.db)
        self.messages.sync_milestones(
            game_clock=str((self.latest_telemetry.get("clock") or {}).get("formatted") or ""),
            current_car_tier=str(init_cur.get("tier") or "starter"),
        )
        self.carplay_dir = CarPlayDirectory()
        self._carplay_playback: dict[str, Any] = {
            "status": "idle",
            "status_note": "",
            "muted": False,
            "station": None,
            "user_wants_play": False,
        }

        # Quick-pin defaults used when pressing the global hotkey in-game
        self.quick_pin_config: dict[str, Any] = {
            "category": "landmark",
            "speed_limit_kmh": None,
            "radius_m": None,
            "prefix": "",
        }
        self._pin_counter = 0

        # Old trail points beyond what is ever loaded only grow the save
        self.db.prune_trail(keep=20000)
        # Track last recorded trail point to avoid spam
        existing_trail = self.db.list_trail_points(limit=20000)
        self._last_trail_xyz: tuple[float, float, float] | None = (
            (existing_trail[-1][0], existing_trail[-1][1], existing_trail[-1][2])
            if existing_trail
            else None
        )

        self.server = LocalAppServer(
            host=self.host,
            port=self.port,
            static_dir=REPO_ROOT / "frontend",
            on_ws_connect=self._on_ws_connect,
            on_ws_message=self._on_ws_message,
        )
        self.server.pair_token = pairing.load_token()
        self._register_routes()

        self.hotkey = (
            GlobalHotkeyWatcher(
                key_name=self.pin_key,
                callback=self._on_global_pin_hotkey,
            )
            if self.pin_key and self.pin_key != "NONE"
            else None
        )
        self._stop_event = asyncio.Event()
        driving_record.install(self)
        career_jobs.install(self)
        nearby.install(self)
        rival.install(self)
        extras.install(self)
        diagnose.install(self)

    def _register_routes(self) -> None:
        self.server.add_route("GET", "/api/health", self._api_health)
        self.server.add_route("GET", "/api/telemetry", self._api_telemetry)
        self.server.add_route("GET", "/api/phone/sync", self._api_phone_sync)
        self.server.add_route("GET", "/api/pois", self._api_list_pois)
        self.server.add_route("POST", "/api/pois", self._api_create_poi)
        self.server.add_route("POST", "/api/pois/pin-current", self._api_pin_current)
        self.server.add_route("POST", "/api/pois/seed-defaults", self._api_seed_default_pois)
        self.server.add_route("PUT", "/api/pois/{id}", self._api_update_poi)
        self.server.add_route("DELETE", "/api/pois/{id}", self._api_delete_poi)
        self.server.add_route("GET", "/api/economy", self._api_get_economy)
        self.server.add_route("POST", "/api/economy/config", self._api_set_economy_config)
        self.server.add_route("POST", "/api/economy/reset", self._api_reset_economy)
        self.server.add_route("POST", "/api/economy/test-blitzer", self._api_test_blitzer)
        self.server.add_route("GET", "/api/contracts", self._api_get_contracts)
        self.server.add_route("POST", "/api/contracts/refresh", self._api_refresh_contracts)
        self.server.add_route("POST", "/api/rides/refresh", self._api_refresh_rides)
        self.server.add_route("GET", "/api/taxi/status", self._api_get_taxi_status)
        self.server.add_route("POST", "/api/taxi/refresh", self._api_refresh_taxi)
        self.server.add_route("POST", "/api/taxi/exam/accept", self._api_accept_exam)
        self.server.add_route("POST", "/api/taxi/exam/decline", self._api_decline_exam)
        self.server.add_route("POST", "/api/taxi/exam/end", self._api_end_exam)
        self.server.add_route("POST", "/api/contracts/accept", self._api_accept_contract)
        self.server.add_route("POST", "/api/contracts/cancel", self._api_cancel_contract)
        self.server.add_route("GET", "/api/garage", self._api_get_garage)
        self.server.add_route("GET", "/api/garage/{id}/history", self._api_get_garage_history)
        self.server.add_route("POST", "/api/garage/buy", self._api_buy_garage_car)
        self.server.add_route("POST", "/api/garage/sell", self._api_sell_garage_car)
        self.server.add_route("POST", "/api/garage/link", self._api_link_garage_car)
        self.server.add_route("POST", "/api/garage/config", self._api_set_garage_config)
        self.server.add_route("POST", "/api/garage/pi", self._api_set_garage_pi)
        self.server.add_route("GET", "/api/rentals", self._api_get_rentals)
        self.server.add_route("POST", "/api/rentals/book", self._api_book_rental)
        self.server.add_route("POST", "/api/rentals/cancel", self._api_cancel_rental)
        self.server.add_route("POST", "/api/rentals/return", self._api_return_rental)
        self.server.add_route("GET", "/api/messages", self._api_get_messages)
        self.server.add_route("POST", "/api/messages/read", self._api_mark_messages_read)
        self.server.add_route("POST", "/api/quests/accept", self._api_accept_quest)
        self.server.add_route("POST", "/api/quests/cancel", self._api_cancel_quest)
        self.server.add_route("GET", "/api/carplay", self._api_get_carplay)
        self.server.add_route("GET", "/api/carplay/nearby", self._api_carplay_nearby)
        self.server.add_route("GET", "/api/carplay/search", self._api_carplay_search)
        self.server.add_route("POST", "/api/carplay/config", self._api_set_carplay_config)
        self.server.add_route("POST", "/api/carplay/control", self._api_carplay_control)
        self.server.add_route("POST", "/api/carplay/playback", self._api_carplay_playback)
        self.server.add_route("POST", "/api/carplay/favorites", self._api_save_carplay_favorite)
        self.server.add_route("DELETE", "/api/carplay/favorites/{id}", self._api_delete_carplay_favorite)
        self.server.add_route("POST", "/api/config/quick-pin", self._api_set_quick_pin)
        self.server.add_route("GET", "/api/config/map", self._api_get_map_config)
        self.server.add_route("POST", "/api/config/map", self._api_set_map_config)
        self.server.add_route("POST", "/api/config/map/reset", self._api_reset_map_config)
        self.server.add_route("GET", "/api/config/overlay", self._api_get_overlay_config)
        self.server.add_route("POST", "/api/config/overlay", self._api_set_overlay_config)
        self.server.add_route("GET", "/api/lan/info", self._api_get_lan_info)
        self.server.add_route("POST", "/api/lan/toggle", self._api_toggle_lan)
        self.server.add_route("POST", "/api/phone/peek", self._api_phone_peek)
        self.server.add_route("POST", "/api/phone/command", self._api_phone_command)
        self.server.add_route("GET", "/api/map/vectors", self._api_get_map_vectors)
        self.server.add_route("POST", "/api/map/vectors/refresh", self._api_refresh_map_vectors)
        self.server.add_route("GET", "/api/nav/route", self._api_nav_route)
        self.server.add_route("GET", "/api/trail", self._api_get_trail)
        self.server.add_route("DELETE", "/api/trail", self._api_clear_trail)

    def broadcast_threadsafe(self, msg: dict[str, Any]) -> None:
        """Schedule a WebSocket JSON broadcast safely from the overlay UI thread."""
        loop = self._loop
        if loop is not None and loop.is_running():
            asyncio.run_coroutine_threadsafe(self.server.broadcast_json(msg), loop)

    def _build_init_payload(self, *, include_trail: bool = True) -> tuple[dict[str, Any], dict[str, Any]]:
        overlay_cfg = self.db.get_overlay_config()
        overlay_cfg["lan_enabled"] = self.server.host == "0.0.0.0"
        if callable(self.overlay_state_provider):
            extra = self.overlay_state_provider() or {}
            overlay_cfg.update(extra.get("overlay", {}))
        else:
            extra = {}

        payload = {
            "type": "init",
            "telemetry": self.latest_telemetry,
            "pois": self._cached_pois,
            "trail": self.db.list_trail_points() if include_trail else [],
            "categories": POI_CATEGORIES,
            "economy": self.db.get_economy_snapshot(),
            "economy_status": self.economy.latest_status,
            "contracts": self.contracts.get_snapshot(),
            "contract_live": self.contracts.latest_live,
            "nordschleife": self.lap_tracker.get_snapshot(include_polyline=True),
            "garage": self.garage.get_snapshot(include_catalog=True),
            "rentals": self._rentals_snapshot(include_fleet=True),
            "trial": self.trial.snapshot(),
            "messages": self.messages.get_snapshot(
                current_car_tier=str(self.garage.get_current(self.latest_telemetry).get("tier") or "starter")
            ),
            "carplay": self._carplay_snapshot(),
            "config": {
                "pin_key": self.pin_key,
                "demo_mode": self.demo_mode,
                "quick_pin": self.quick_pin_config,
                "map": self.db.get_map_calibration(),
                "overlay": overlay_cfg,
            },
        }
        return payload, extra

    # --- WebSocket lifecycle ---
    async def _on_ws_connect(self, client: WebSocketClient) -> None:
        is_phone = "phone" in (client.query.get("client") or [])
        payload, extra = self._build_init_payload(include_trail=not is_phone)
        await client.send_json(payload)
        if extra:
            await client.send_json({"type": "overlay_state", **extra})

    async def _on_ws_message(self, client: WebSocketClient, msg: dict[str, Any]) -> None:
        if msg.get("type") == "ping":
            await client.send_json({"type": "pong", "ts": time.time()})

    # --- REST API handlers ---
    async def _api_health(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        return 200, {
            "ok": True,
            "version": APP_VERSION,
            "edition": extras.EDITION_VERSION,  # start_vr.bat tells the Career Edition by this
            "phase": 4,
            "demo_mode": self.demo_mode,
            "pin_key": self.pin_key,
            "connected": bool(self.latest_telemetry.get("connected")),
            "status": self.latest_telemetry.get("status", "OFF"),
            "poi_count": len(self._cached_pois),
            "balance": self.db.get_wallet()["balance"],
        }

    async def _api_telemetry(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        return 200, {
            **self.latest_telemetry,
            "economy_status": self.economy.latest_status,
            "contract_live": self.contracts.latest_live,
            "nordschleife_live": self.lap_tracker.latest_live,
            "rental_live": self.rentals.latest_live,
        }

    async def _api_phone_sync(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        payload, _extra = self._build_init_payload(include_trail=False)
        return 200, payload

    async def _api_list_pois(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        track = req.query.get("track", [None])[0]
        return 200, {"pois": self.db.list_pois(track=track), "categories": POI_CATEGORIES}

    async def _api_create_poi(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        if "x" not in body or "z" not in body:
            raise ValueError("Missing required coordinates 'x' and 'z'.")
        poi = self.db.create_poi(
            name=str(body.get("name") or "New POI"),
            category=str(body.get("category") or "landmark"),
            x=float(body["x"]),
            y=float(body.get("y", 0.0)),
            z=float(body["z"]),
            heading=float(body.get("heading", 0.0)),
            radius_m=body.get("radius_m"),
            speed_limit_kmh=body.get("speed_limit_kmh"),
            notes=str(body.get("notes") or ""),
            track=str(body.get("track") or self._current_track()),
        )
        self._cached_pois = self.db.list_pois()
        await self.server.broadcast_json({"type": "poi_created", "poi": poi, "source": "api"})
        return 201, {"poi": poi}

    async def _api_pin_current(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        poi = await self._pin_current_position(
            name=body.get("name"),
            category=body.get("category"),
            radius_m=body.get("radius_m"),
            speed_limit_kmh=body.get("speed_limit_kmh"),
            notes=str(body.get("notes") or ""),
            source="ui",
        )
        return 201, {"poi": poi}

    async def _api_seed_default_pois(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        added = self.db.seed_starter_pois(build_starter_pois(), force=True)
        self._cached_pois = self.db.list_pois()
        await self.server.broadcast_json({"type": "pois_replaced", "pois": self._cached_pois})
        return 200, {"added": added, "count": len(self._cached_pois), "pois": self._cached_pois}

    async def _api_update_poi(self, req: HttpRequest, params: dict[str, str]) -> tuple[int, Any]:
        poi_id = int(params["id"])
        body = req.json()
        poi = self.db.update_poi(poi_id, body)
        if poi is None:
            return 404, {"error": f"POI {poi_id} not found"}
        self._cached_pois = self.db.list_pois()
        await self.server.broadcast_json({"type": "poi_updated", "poi": poi})
        return 200, {"poi": poi}

    async def _api_delete_poi(self, _req: HttpRequest, params: dict[str, str]) -> tuple[int, Any]:
        poi_id = int(params["id"])
        deleted = self.db.delete_poi(poi_id)
        if not deleted:
            return 404, {"error": f"POI {poi_id} not found"}
        self._cached_pois = self.db.list_pois()
        await self.server.broadcast_json({"type": "poi_deleted", "id": poi_id})
        return 200, {"deleted": poi_id}

    # --- Phase 2: Economy REST endpoints ---
    async def _emit_economy_event(self, ev: dict[str, Any]) -> None:
        snapshot = self.db.get_economy_snapshot()
        await self.server.broadcast_json(
            {"type": "economy_event", "event": ev, "economy": snapshot}
        )
        if ev.get("kind") == "blitzer":
            if self.enable_beep:
                await self.server.broadcast_json({"type": "sound_cue", "cue": "radar_flash"})
            if (ev.get("ticket") or {}).get("poi_id") is not None:
                c_changed = self.contracts.note_blitzer_ticket()
                s_reset = self.contracts.reset_clean_streak()
                if c_changed or s_reset:
                    await self.server.broadcast_json(
                        {
                            "type": "contracts_updated",
                            "contracts": self.contracts.get_snapshot(),
                            "contract_live": self.contracts.latest_live,
                        }
                    )
                q_fail = self.messages.note_blitzer_ticket()
                if q_fail:
                    await self._emit_quest_event(q_fail)
        else:
            play_cash_sound(enabled=self.enable_beep)
            if ev.get("kind") == "repair" and ev.get("method") == "Car Reset":
                if self.contracts.reset_clean_streak():
                    await self.server.broadcast_json(
                        {
                            "type": "contracts_updated",
                            "contracts": self.contracts.get_snapshot(),
                            "contract_live": self.contracts.latest_live,
                        }
                    )
        if callable(self.on_phone_peek):
            self.on_phone_peek(
                str(ev.get("title") or "EifelBank"),
                str(ev.get("message") or ""),
                str(ev.get("icon") or "€"),
                False,
                str(ev.get("variant") or "default"),
            )
        print(f"[Economy] {ev.get('title')} — {ev.get('message')}", flush=True)

    async def _api_get_economy(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        return 200, {
            "economy": self.db.get_economy_snapshot(),
            "economy_status": self.economy.latest_status,
        }

    async def _api_set_economy_config(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        had_offer = self.economy.has_pending_prompt()
        self.db.set_economy_config(body)
        self.economy.reload_config()
        if had_offer and not self.economy.has_pending_prompt():
            self._last_economy_alert = dict(self.economy.latest_status)
            await self.server.broadcast_json(
                {"type": "economy_status", "economy_status": self.economy.latest_status}
            )
            if callable(self.on_phone_prompt):
                self.on_phone_prompt(False)
        snapshot = self.db.get_economy_snapshot()
        await self.server.broadcast_json({"type": "economy_updated", "economy": snapshot})
        return 200, {"economy": snapshot}

    async def _api_reset_economy(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        backups.before_reset(self.db)  # raises: nothing is reset without a copy of the save
        had_offer = self.economy.has_pending_prompt() or self.lap_tracker.has_pending_exam_offer()
        snapshot = self.db.reset_economy()
        self.economy.reset_tracking(clear_cooldowns=True)
        self.contracts.reset_all()
        self.contracts.generate_taxi_offers(self._cached_pois)
        self.lap_tracker.reset_all()
        self.rentals.reset_all()
        self.gp_tracker.reset()
        self._last_rental_live = dict(self.rentals.latest_live)
        self.garage.reset_all(self.latest_telemetry)
        cur_tier = str(self.garage.get_current(self.latest_telemetry).get("tier") or "starter")
        self.messages.reset_all(
            game_clock=str((self.latest_telemetry.get("clock") or {}).get("formatted") or ""),
            current_car_tier=cur_tier,
        )
        ov_cfg = self.db.set_overlay_config({"onboarding_dismissed": False})
        await self.server.broadcast_json({"type": "overlay_state", "overlay": ov_cfg})
        self._last_best_lap_sec = None
        self._last_contract_live = None
        self._last_nord_live = dict(self.lap_tracker.latest_live)
        self._last_ride_cd_rem = 0
        self._last_taxi_cd_rem = 0
        if had_offer:
            self._last_economy_alert = dict(self.economy.latest_status)
            await self.server.broadcast_json(
                {"type": "economy_status", "economy_status": self.economy.latest_status}
            )
            if callable(self.on_phone_prompt):
                self.on_phone_prompt(False)
        c_snap = self.contracts.get_snapshot()
        n_snap = self.lap_tracker.get_snapshot(include_polyline=False)
        g_snap = self.garage.get_snapshot(include_catalog=False)
        r_snap = self._rentals_snapshot(include_fleet=True)
        m_snap = self.messages.get_snapshot(current_car_tier=cur_tier)
        await self.server.broadcast_json({"type": "economy_updated", "economy": snapshot})
        await self.server.broadcast_json(
            {"type": "contracts_updated", "contracts": c_snap, "contract_live": None}
        )
        await self.server.broadcast_json({"type": "trial_live", "trial": None, "reset": True})
        await self.server.broadcast_json({"type": "nordschleife_updated", "nordschleife": n_snap})
        await self.server.broadcast_json(
            {"type": "garage_updated", "garage": g_snap}
        )
        await self.server.broadcast_json({"type": "rentals_updated", "rentals": r_snap})
        await self.server.broadcast_json({"type": "messages_updated", "messages": m_snap})
        asyncio.create_task(self._refresh_offers_background(only_if_empty=True))
        return 200, {"economy": snapshot, "contracts": c_snap, "nordschleife": n_snap, "garage": g_snap, "rentals": r_snap, "messages": m_snap}

    async def _api_test_blitzer(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        ev = self.economy.trigger_test_blitzer(self.latest_telemetry)
        await self._emit_economy_event(ev)
        return 200, {"event": ev, "economy": self.db.get_economy_snapshot()}

    # --- Phase 3 & 4B: Courier contract & passenger ride endpoints ---
    async def _refresh_offers_background(self, *, only_if_empty: bool = False, kind: str = "both") -> None:
        if self._refreshing_offers:
            return
        need_courier = kind in ("both", "courier") and (not only_if_empty or not self.contracts.offers)
        need_rides = kind in ("both", "passenger") and (not only_if_empty or not self.contracts.ride_offers)
        need_taxi = not self.contracts.taxi_offers
        if not need_courier and not need_rides and not need_taxi:
            return
        self._refreshing_offers = True
        try:
            pois_copy = list(self._cached_pois)
            telem_copy = dict(self.latest_telemetry)
            if need_courier:
                await asyncio.to_thread(self.contracts.generate_offers, pois_copy, telem_copy)
                await asyncio.to_thread(self.career.ensure_tour, pois_copy, telem_copy)
            if need_rides:
                await asyncio.to_thread(self.contracts.generate_ride_offers, pois_copy, telem_copy)
            if need_taxi:
                self.contracts.generate_taxi_offers(pois_copy)
            await self.server.broadcast_json(
                {
                    "type": "contracts_updated",
                    "contracts": self.contracts.get_snapshot(),
                    "contract_live": self.contracts.latest_live,
                }
            )
        except Exception as exc:
            print(f"[Contracts] Offer generation failed: {exc}", flush=True)
        finally:
            self._refreshing_offers = False

    async def _api_get_contracts(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        if (not self.contracts.offers or not self.contracts.ride_offers) and not self._refreshing_offers:
            await self._refresh_offers_background(only_if_empty=True, kind="both")
        if not self.career.special_offers():
            await self._career_ensure()
        return 200, {
            "contracts": self.contracts.get_snapshot(),
            "contract_live": self.contracts.latest_live,
        }

    async def _api_refresh_contracts(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        pois_copy = list(self._cached_pois)
        telem_copy = dict(self.latest_telemetry)
        await asyncio.to_thread(self.contracts.generate_offers, pois_copy, telem_copy)
        await asyncio.to_thread(self.career.reroll_tour, pois_copy, telem_copy)
        snap = self.contracts.get_snapshot()
        await self.server.broadcast_json(
            {"type": "contracts_updated", "contracts": snap, "contract_live": self.contracts.latest_live}
        )
        return 200, {"contracts": snap}

    async def _replace_single_offer_background(self, kind: str, style_key: str) -> None:
        try:
            pois_copy = list(self._cached_pois)
            telem_copy = dict(self.latest_telemetry)
            if kind == "passenger":
                await asyncio.to_thread(self.contracts.replace_single_ride_offer, pois_copy, telem_copy, style_key=style_key)
            elif kind == "taxi":
                self.contracts.replace_single_taxi_offer(pois_copy, style_key=style_key)
            await self.server.broadcast_json(
                {
                    "type": "contracts_updated",
                    "contracts": self.contracts.get_snapshot(),
                    "contract_live": self.contracts.latest_live,
                }
            )
        except Exception as exc:
            print(f"[Contracts] Single-slot offer refill failed: {exc}", flush=True)

    def _refill_after_job(self, ev: dict[str, Any]) -> None:
        """Fill the offer slot of a finished job in the background."""
        done_type = str(ev.get("job_type") or "courier")
        if done_type in career_jobs.CAREER_TYPES:
            asyncio.create_task(self._career_refill(done_type))
        elif done_type in ("passenger", "taxi"):
            asyncio.create_task(self._replace_single_offer_background(done_type, str(ev.get("ride_style") or "")))
        else:
            asyncio.create_task(self._refresh_offers_background(only_if_empty=False, kind="courier"))

    async def _api_get_taxi_status(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        return 200, {"nordschleife": self.lap_tracker.get_snapshot(include_polyline=True)}

    async def _api_accept_exam(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        tx, ev = self.lap_tracker.accept_exam_offer(self.latest_telemetry)
        self._last_nord_live = dict(self.lap_tracker.latest_live)
        play_cash_sound(enabled=self.enable_beep)
        if callable(self.on_phone_prompt):
            self.on_phone_prompt(False)
        e_snap = self.db.get_economy_snapshot()
        n_snap = self.lap_tracker.get_snapshot(include_polyline=False)
        await self.server.broadcast_json({"type": "economy_updated", "economy": e_snap})
        await self.server.broadcast_json(
            {"type": "nordschleife_event", "event": ev, "nordschleife": n_snap, "economy": e_snap}
        )
        print(f"[Nordschleife] {ev['title']} — {ev['message']}", flush=True)
        return 200, {"transaction": tx, "event": ev, "economy": e_snap, "nordschleife": n_snap}

    async def _api_decline_exam(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        declined = self.lap_tracker.decline_exam_offer()
        self._last_nord_live = dict(self.lap_tracker.latest_live)
        if declined and callable(self.on_phone_prompt):
            self.on_phone_prompt(False)
        n_snap = self.lap_tracker.get_snapshot(include_polyline=False)
        await self.server.broadcast_json({"type": "nordschleife_updated", "nordschleife": n_snap})
        return 200, {"declined": declined, "nordschleife": n_snap}

    async def _api_end_exam(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        had_prompt = self.lap_tracker.has_pending_exam_offer()
        ev = self.lap_tracker.end_exam_session()
        self._last_nord_live = dict(self.lap_tracker.latest_live)
        if had_prompt and callable(self.on_phone_prompt):
            self.on_phone_prompt(False)
        n_snap = self.lap_tracker.get_snapshot(include_polyline=False)
        if ev is not None:
            play_prompt_sound(enabled=self.enable_beep)
            await self.server.broadcast_json({"type": "nordschleife_event", "event": ev, "nordschleife": n_snap})
        else:
            await self.server.broadcast_json({"type": "nordschleife_updated", "nordschleife": n_snap})
        return 200, {"ended": ev is not None, "event": ev, "nordschleife": n_snap}

    async def _api_refresh_rides(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        pois_copy = list(self._cached_pois)
        telem_copy = dict(self.latest_telemetry)
        await asyncio.to_thread(self.contracts.refresh_ride_offers, pois_copy, telem_copy, enforce_cooldown=True)
        self._last_ride_cd_rem = self.contracts.ride_refresh_remaining_sec
        snap = self.contracts.get_snapshot()
        await self.server.broadcast_json(
            {"type": "contracts_updated", "contracts": snap, "contract_live": self.contracts.latest_live}
        )
        return 200, {"contracts": snap}

    async def _api_refresh_taxi(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        pois_copy = list(self._cached_pois)
        await asyncio.to_thread(self.contracts.refresh_taxi_offers, pois_copy, enforce_cooldown=True)
        self._last_taxi_cd_rem = self.contracts.taxi_refresh_remaining_sec
        snap = self.contracts.get_snapshot()
        await self.server.broadcast_json(
            {"type": "contracts_updated", "contracts": snap, "contract_live": self.contracts.latest_live}
        )
        return 200, {"contracts": snap}

    def _check_accept(self, offer: dict[str, Any] | None, g_cur: dict[str, Any]) -> None:
        """Raise ValueError with a message for the phone if this car or driver cannot take the offer."""
        is_career = bool(offer and offer.get("job_type") in career_jobs.CAREER_TYPES)
        if is_career:
            self.career.check_accept(offer, g_cur)
        if offer and offer.get("job_type") == "taxi":
            lic = self.db.get_ring_taxi_license(required_laps=self.lap_tracker.required_laps)
            if not lic["unlocked"]:
                rem = lic["laps_remaining"]
                noun = "lap" if rem == 1 else "laps"
                raise ValueError(
                    f"NurbTaxi locked — complete {rem} more non-wrecked Nordschleife {noun} ({lic['valid_laps']}/{lic['required_laps']})."
                )
            if g_cur.get("has_passenger_seat") is False:
                raise ValueError("NurbTaxi requires a 2+ seat car — switch out of this single-seater in ACE.")
            car_obj = self.latest_telemetry.get("car") or {}
            if self.latest_telemetry.get("physics_valid", True) is not False and _is_car_wrecked(
                extract_car_damage(car_obj), extract_max_zone_damage(car_obj)
            ):
                raise ValueError("Car is heavily damaged — repair it before starting a NurbTaxi lap.")
        if not is_career and not g_cur["allowed_for_jobs"]:
            raise ValueError(g_cur["reason"] or "Switch to an owned vehicle in ACE first.")
        if offer and offer.get("job_type") == "passenger" and g_cur.get("has_passenger_seat") is False and g_cur.get("enforce_garage", True):
            raise ValueError("No passenger seat in this single-seater — switch to a 2+ seat car in ACE.")

    async def _api_accept_contract(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        offer_id = str(body.get("offer_id") or "")
        self._require_no_quest()  # before get_current, which updates the garage's current car
        offer = self.contracts.find_offer(offer_id)
        g_cur = self.garage.get_current(self.latest_telemetry)
        self._require_no_trial()
        self._check_accept(offer, g_cur)
        is_career = bool(offer and offer.get("job_type") in career_jobs.CAREER_TYPES)
        active = self.contracts.accept_offer(
            offer_id,
            payout_mult=float(g_cur.get("payout_mult") or 1.0),
            car_tier_label=str(g_cur.get("tier_label") or ""),
        )
        play_prompt_sound(enabled=self.enable_beep)
        snap = self.contracts.get_snapshot()
        jtype = str(active.get("job_type") or "courier")
        is_taxi = jtype == "taxi"
        is_ride = jtype == "passenger"
        ev = {
            "kind": "contract_accepted",
            "job_type": jtype,
            "title": "NurbTaxi Accepted" if is_taxi else ("Ride Accepted" if is_ride else "Job Accepted"),
            "message": (
                f"{active.get('passenger_name', 'Guest')} is strapped in — cross Antoniusbuche Bridge to start!"
                if is_taxi
                else (
                    f"Pick up {active.get('passenger_name', 'guest')} at {active['pickup']['name']}"
                    if is_ride
                    else f"Pick up at {active['pickup']['name']}"
                )
            ),
            "icon": "🏁" if is_taxi else ("🧑" if is_ride else "📦"),
            "contract": {k: v for k, v in active.items() if k != "_offer_backup"},
        }
        if is_career:
            first = active["stops"][0]
            ev["message"] = f"{first['label']} · {first['name']}"
            ev["icon"] = str(active.get("icon") or "📦")
        await self.server.broadcast_json(
            {"type": "contract_event", "event": ev, "contracts": snap, "contract_live": self.contracts.latest_live}
        )
        if is_taxi:
            self.messages.on_taxi_event(
                ev,
                contract=active,
                game_clock=str((self.latest_telemetry.get("clock") or {}).get("formatted") or ""),
            )
        m_snap = self.messages.get_snapshot(current_car_tier=str(g_cur.get("tier") or "starter"))
        await self.server.broadcast_json({"type": "messages_updated", "messages": m_snap})
        tag = "NurbTaxi" if is_taxi else ("Rides" if is_ride else "Contracts")
        print(
            f"[{tag}] Accepted '{active['cargo']}': {active['pickup']['name']} -> "
            f"{active['dropoff']['name']} ({active['distance_km']:.2f} km, €{active['base_eur']:.0f})",
            flush=True,
        )
        return 200, {"contract": {k: v for k, v in active.items() if k != "_offer_backup"}, "contracts": snap}

    def _require_no_quest(self) -> None:
        if self.messages.active_quest:
            raise ValueError(
                f"Finish or cancel active quest '{self.messages.active_quest['title']}' first."
            )

    def _require_no_trial(self) -> None:
        if self.trial.state is not None:
            raise ValueError(f"Finish the test drive of the {self.trial.state['car_name']} first.")

    async def _api_cancel_contract(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        prev = self.contracts.cancel_active()
        self._last_contract_live = None
        if prev and prev.get("job_type") == "taxi" and prev.get("stage") == "on_lap":
            self.lap_tracker.reset_attempt()
            self._last_nord_live = dict(self.lap_tracker.latest_live)
            await self.server.broadcast_json({"type": "nordschleife_live", "live": self._last_nord_live})
        snap = self.contracts.get_snapshot()
        jtype = str((prev or {}).get("job_type") or "courier")
        is_taxi = jtype == "taxi"
        is_ride = jtype == "passenger"
        ev = {
            "kind": "contract_cancelled",
            "job_type": jtype,
            "title": "NurbTaxi Cancelled" if is_taxi else ("Ride Cancelled" if is_ride else "Job Cancelled"),
            "message": prev["cargo"] if prev else "",
            "icon": "✕",
        }
        if prev and prev.get("cancel_failed"):
            fee = float(prev.get("cancel_fee_eur") or 0.0)
            if fee > 0:
                ev["message"] += f" · Damage charged: €{fee:,.0f}"
                await self.server.broadcast_json({"type": "economy_updated", "economy": self.db.get_economy_snapshot()})
            ev["message"] += self.career.cancel_note(prev)
            if prev.get("streak_lost"):
                ev["message"] += " · Clean streak lost"
            if is_ride:
                await self._sync_and_broadcast_messages()
                asyncio.create_task(self._replace_single_offer_background("passenger", str(prev.get("ride_style") or "")))
            elif jtype in career_jobs.CAREER_TYPES:
                await self._sync_and_broadcast_messages()
                asyncio.create_task(self._career_refill(jtype))
            elif jtype == "courier":  # the offer is gone for good, fill the list again
                asyncio.create_task(self._refresh_offers_background(kind="courier"))
        if prev and prev.get("client_pauses"):  # a test run broken off: free, but the works contract starts again
            await self._sync_and_broadcast_messages()
        await self.server.broadcast_json(
            {"type": "contract_event", "event": ev, "contracts": snap, "contract_live": None}
        )
        if is_taxi and prev:
            self.messages.on_taxi_event(
                ev,
                contract=prev,
                game_clock=str((self.latest_telemetry.get("clock") or {}).get("formatted") or ""),
            )
        m_snap = self.messages.get_snapshot(
            current_car_tier=str(self.garage.get_current(self.latest_telemetry).get("tier") or "starter")
        )
        await self.server.broadcast_json({"type": "messages_updated", "messages": m_snap})
        return 200, {"cancelled": prev is not None, "contracts": snap}

    # --- Phase 4A: Virtual garage & dealership endpoints ---
    async def _api_get_garage(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        self.garage.get_current(self.latest_telemetry)
        return 200, {"garage": self.garage.get_snapshot(include_catalog=True), "trial": self.trial.snapshot()}

    async def _api_get_garage_history(self, _req: HttpRequest, params: dict[str, str]) -> tuple[int, Any]:
        car_id = int(params["id"])
        return 200, {"history": self.garage.get_car_history(car_id)}

    async def _api_buy_garage_car(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        # The same car may arrive as catalog_id or, when registering the current car, as raw_model
        rented_cid = str(body.get("catalog_id") or "")
        if not rented_cid:
            raw = str(body.get("raw_model") or self.garage.get_current(self.latest_telemetry)["raw_model"])
            rented_cid = str((match_catalog_car(raw) or {}).get("id") or "")
        rental = self.rentals.active
        if rental and rented_cid and rental.get("catalog_id") == rented_cid:
            if rental.get("status") != "reserved":
                raise ValueError("Return the rental first.")
            # Cancel only if the purchase will go through; the refund counts towards the price
            entry = CAR_BY_ID[rented_cid]
            funds = self.db.get_wallet()["balance"] + float(rental.get("rental_fee_eur") or 0.0)
            is_free = not self.garage.get_snapshot()["owned"] and entry.get("starter_eligible")
            if not is_free and funds < float(entry["price_eur"]):
                raise ValueError(f"Need €{float(entry['price_eur']) - funds:,.0f} more to buy {entry['name']}.")
            self.rentals.cancel_reservation(telemetry=self.latest_telemetry)
            self._last_rental_live = dict(self.rentals.latest_live)
        if body.get("catalog_id"):
            buy_cid = str(body["catalog_id"])
            car, ev = self.garage.buy_catalog_car(buy_cid, telemetry=self.latest_telemetry)
        else:
            raw_model = str(body.get("raw_model") or self.garage.get_current(self.latest_telemetry)["raw_model"])
            car, ev = self.garage.buy_custom_car(raw_model, str(body.get("tier") or "starter"), telemetry=self.latest_telemetry)
        play_payout_sound(enabled=self.enable_beep)
        g_snap = self.garage.get_snapshot(include_catalog=False)
        e_snap = self.db.get_economy_snapshot()
        await self.server.broadcast_json({"type": "economy_updated", "economy": e_snap})
        await self.server.broadcast_json({"type": "garage_updated", "garage": g_snap, "event": ev})
        r_snap = self._rentals_snapshot(include_fleet=True)
        await self.server.broadcast_json({"type": "rentals_updated", "rentals": r_snap})
        await self._sync_and_broadcast_messages(
            current_car_tier=str(self.garage.get_current(self.latest_telemetry).get("tier") or "starter"),
            always_broadcast=True,
        )
        print(f"[Garage] {ev['title']} — {ev['message']}", flush=True)
        return 200, {"car": car, "event": ev, "garage": g_snap, "economy": e_snap, "rentals": r_snap}

    async def _api_sell_garage_car(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        car, ev = self.garage.sell_car(int(body["car_id"]), telemetry=self.latest_telemetry)
        play_cash_sound(enabled=self.enable_beep)
        g_snap = self.garage.get_snapshot(include_catalog=False)
        e_snap = self.db.get_economy_snapshot()
        await self.server.broadcast_json({"type": "economy_updated", "economy": e_snap})
        await self.server.broadcast_json({"type": "garage_updated", "garage": g_snap, "event": ev})
        r_snap = self._rentals_snapshot(include_fleet=True)
        await self.server.broadcast_json({"type": "rentals_updated", "rentals": r_snap})
        await self._sync_and_broadcast_messages(
            current_car_tier=str(self.garage.get_current(self.latest_telemetry).get("tier") or "starter"),
            always_broadcast=True,
        )
        print(f"[Garage] {ev['title']} — {ev['message']}", flush=True)
        return 200, {"car": car, "event": ev, "garage": g_snap, "economy": e_snap, "rentals": r_snap}

    async def _api_link_garage_car(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        car = self.garage.link_current_model(int(body["car_id"]), telemetry=self.latest_telemetry)
        g_snap = self.garage.get_snapshot(include_catalog=False)
        ev = {"kind": "garage_linked", "title": "Vehicle Linked", "message": f"Bound live ID to {car['name']}", "icon": "🔗"}
        await self.server.broadcast_json({"type": "garage_updated", "garage": g_snap, "event": ev})
        return 200, {"car": car, "garage": g_snap}

    async def _api_set_garage_config(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        self.garage.set_config(body, telemetry=self.latest_telemetry)
        g_snap = self.garage.get_snapshot(include_catalog=False)
        await self.server.broadcast_json({"type": "garage_updated", "garage": g_snap})
        return 200, {"garage": g_snap}

    async def _api_set_garage_pi(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        cid = str(body.get("catalog_id") or "")
        raw_pi = body.get("ace_pi")
        pi_val = None if (raw_pi is None or str(raw_pi).strip() == "") else int(raw_pi)
        result = self.garage.set_car_pi(cid, pi_val)
        g_snap = self.garage.get_snapshot(include_catalog=True)
        await self.server.broadcast_json({"type": "garage_updated", "garage": g_snap})
        r_snap = self._rentals_snapshot(include_fleet=True)
        await self.server.broadcast_json({"type": "rentals_updated", "rentals": r_snap})
        return 200, {"pi": result, "garage": g_snap, "rentals": r_snap}

    # --- v0.3.0: EifelRentals (Touristenfahrten Track Rentals) ---
    def _owned_catalog_ids(self) -> set[str]:
        return {str(c.get("catalog_id") or "") for c in self.db.list_garage_cars()}

    def _rentals_snapshot(self, *, include_fleet: bool = True) -> dict[str, Any]:
        return self.rentals.get_snapshot(
            owned_catalog_ids=self._owned_catalog_ids(),
            telemetry=self.latest_telemetry,
            pi_overrides=self.db.get_car_pi_overrides(),
            include_fleet=include_fleet,
        )

    async def _emit_rental_event(
        self,
        ev: dict[str, Any],
        *,
        include_fleet: bool = False,
        economy_changed: bool = False,
    ) -> dict[str, Any]:
        r_snap = self._rentals_snapshot(include_fleet=include_fleet)
        payload: dict[str, Any] = {"type": "rentals_updated", "rentals": r_snap, "event": ev}
        if economy_changed or ev.get("economy_changed"):
            payload["economy"] = self.db.get_economy_snapshot()
        await self.server.broadcast_json(payload)
        g_cur = self.garage.get_current(self.latest_telemetry)
        await self.server.broadcast_json({"type": "garage_status", "current": g_cur})
        msg_ev = self.messages.on_rental_event(
            ev,
            rental=self.rentals.active,
            game_clock=str((self.latest_telemetry.get("clock") or {}).get("formatted") or ""),
        )
        if msg_ev is not None:
            m_snap = self.messages.get_snapshot(
                current_car_tier=str(g_cur.get("tier") or "starter")
            )
            await self.server.broadcast_json({"type": "messages_updated", "messages": m_snap})
        kind = str(ev.get("kind") or "")
        if kind in ("rental_off_zone_warning", "rental_off_zone_fine", "rental_repossessed", "rental_lap_unpaid"):
            play_radar_warn_sound(enabled=self.enable_beep)
        elif kind in ("rental_started", "rental_picked_up", "rental_returned", "rental_lap_billed"):
            play_cash_sound(enabled=self.enable_beep)
        else:
            play_prompt_sound(enabled=self.enable_beep)
        if callable(self.on_phone_peek):
            self.on_phone_peek(
                str(ev.get("title") or "EifelRentals"),
                str(ev.get("message") or ""),
                str(ev.get("icon") or "🔑"),
                False,
                str(ev.get("variant") or "default"),
            )
        print(f"[EifelRentals] {ev.get('title')} — {ev.get('message')}", flush=True)
        return r_snap

    async def _api_get_rentals(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        return 200, {"rentals": self._rentals_snapshot(include_fleet=True)}

    async def _api_book_rental(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        self._require_no_trial()
        cid = str(body.get("catalog_id") or "").strip()
        active, ev = self.rentals.book_rental(
            cid,
            owned_catalog_ids=self._owned_catalog_ids(),
            telemetry=self.latest_telemetry,
        )
        self._last_rental_live = dict(self.rentals.latest_live)
        e_snap = self.db.get_economy_snapshot()
        r_snap = await self._emit_rental_event(ev, include_fleet=True, economy_changed=True)
        return 200, {"active": active, "event": ev, "rentals": r_snap, "economy": e_snap}

    async def _api_cancel_rental(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        ev = self.rentals.cancel_reservation(telemetry=self.latest_telemetry)
        self._last_rental_live = dict(self.rentals.latest_live)
        e_snap = self.db.get_economy_snapshot()
        r_snap = await self._emit_rental_event(ev, include_fleet=True, economy_changed=True)
        return 200, {"event": ev, "rentals": r_snap, "economy": e_snap}

    async def _api_return_rental(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        force_away = bool(body.get("force_away", False))
        receipt, ev = self.rentals.return_rental(telemetry=self.latest_telemetry, force_away=force_away)
        self._last_rental_live = dict(self.rentals.latest_live)
        e_snap = self.db.get_economy_snapshot()
        r_snap = await self._emit_rental_event(ev, include_fleet=True, economy_changed=True)
        return 200, {"receipt": receipt, "event": ev, "rentals": r_snap, "economy": e_snap}

    # --- Phase 4D: NPC Messages & Special Quests ---
    async def _sync_and_broadcast_messages(
        self,
        *,
        current_car_tier: str | None = None,
        extra_events: list[dict[str, Any]] | None = None,
        always_broadcast: bool = False,
    ) -> None:
        tier = current_car_tier or str(self.garage.get_current(self.latest_telemetry).get("tier") or "starter")
        events = list(extra_events or [])
        events.extend(
            self.messages.sync_milestones(
                game_clock=str((self.latest_telemetry.get("clock") or {}).get("formatted") or ""),
                current_car_tier=tier,
            )
        )
        if not events and not always_broadcast:
            return
        snap = self.messages.get_snapshot(current_car_tier=tier)
        if not events:
            await self.server.broadcast_json({"type": "messages_updated", "messages": snap})
            return
        play_prompt_sound(enabled=self.enable_beep)
        await self.server.broadcast_json(
            {"type": "messages_updated", "messages": snap, "new_events": events}
        )
        last_ev = events[-1]
        contact_name = str((last_ev.get("contact") or {}).get("name") or "Messages")
        msg_body = str((last_ev.get("message") or {}).get("body") or "")
        if callable(self.on_phone_peek):
            self.on_phone_peek(f"Message · {contact_name}", msg_body[:110], "💬", False, "default")
        print(f"[Messages] {contact_name}: {msg_body}", flush=True)

    async def _emit_quest_event(self, qev: dict[str, Any]) -> None:
        tier = str(self.garage.get_current(self.latest_telemetry).get("tier") or "starter")
        snap = self.messages.get_snapshot(current_car_tier=tier)
        qtype = str(qev.get("type") or "")
        qobj = qev.get("quest") or {}
        payload: dict[str, Any] = {"type": "quest_event", "event": qev, "messages": snap}
        peek_title = str(qobj.get("title") or "Special Quest")
        peek_msg = ""
        peek_icon = "★"
        peek_var = "default"
        if qtype == "quest_completed":
            play_payout_sound(enabled=self.enable_beep)
            payload["economy"] = self.db.get_economy_snapshot()
            peek_title = "Quest Complete"
            peek_msg = f"{qobj.get('title')} (+€{float(qev.get('payout_eur') or 0):,.0f})"
            peek_icon = "€"
            peek_var = "good"
        elif qtype == "quest_failed":
            play_radar_warn_sound(enabled=self.enable_beep)
            peek_title = "Quest Failed"
            peek_msg = str(qev.get("reason") or qobj.get("title") or "")
            peek_icon = "!"
            peek_var = "warn"
        elif qtype == "quest_progress":
            play_prompt_sound(enabled=self.enable_beep)
            peek_title = "Checkpoint Reached"
            peek_msg = f"{qev.get('reached_stop')} -> Next: {qev.get('next_stop')}"
        elif qtype == "quest_notice":
            play_prompt_sound(enabled=self.enable_beep)
            peek_title = str(qobj.get("title") or "Quest Update")
            peek_msg = str(qev.get("message") or "")
        await self.server.broadcast_json(payload)
        if callable(self.on_phone_peek) and peek_msg:
            self.on_phone_peek(peek_title, peek_msg, peek_icon, False, peek_var)
        print(f"[Quests] {peek_title}: {peek_msg}", flush=True)
        if qtype == "quest_completed":
            await self._sync_and_broadcast_messages(current_car_tier=tier)

    async def _api_get_messages(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        tier = str(self.garage.get_current(self.latest_telemetry).get("tier") or "starter")
        self.messages.sync_milestones(
            game_clock=str((self.latest_telemetry.get("clock") or {}).get("formatted") or ""),
            current_car_tier=tier,
        )
        return 200, {"messages": self.messages.get_snapshot(current_car_tier=tier)}

    async def _api_mark_messages_read(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        cid = str(body.get("contact_id") or "").strip() or None
        self.messages.mark_read(contact_id=cid)
        tier = str(self.garage.get_current(self.latest_telemetry).get("tier") or "starter")
        snap = self.messages.get_snapshot(current_car_tier=tier)
        await self.server.broadcast_json({"type": "messages_updated", "messages": snap})
        return 200, {"messages": snap}

    async def _api_accept_quest(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        quest_id = str(body.get("quest_id") or "").strip()
        self._require_no_trial()
        g_cur = self.garage.get_current(self.latest_telemetry)
        if not g_cur["allowed_for_jobs"]:
            raise ValueError(g_cur["reason"] or "Switch to an owned vehicle in ACE first.")
        tier = str(g_cur.get("tier") or "starter")
        car_obj = self.latest_telemetry.get("car") or {}
        active, err = self.messages.accept_quest(
            quest_id,
            pois=self._cached_pois,
            current_car_tier=tier,
            total_damage=float(extract_car_damage(car_obj)),
        )
        if not active:
            raise ValueError(err or "Unable to accept quest.")
        play_prompt_sound(enabled=self.enable_beep)
        snap = self.messages.get_snapshot(current_car_tier=tier)
        ev = {"type": "quest_accepted", "quest": active}
        await self.server.broadcast_json({"type": "quest_event", "event": ev, "messages": snap})
        print(f"[Quests] Accepted '{active['title']}' ({active['contact_name']} · €{active['payout_eur']:.0f})", flush=True)
        return 200, {"quest": active, "messages": snap}

    async def _api_cancel_quest(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        prev = self.messages.cancel_active()
        tier = str(self.garage.get_current(self.latest_telemetry).get("tier") or "starter")
        snap = self.messages.get_snapshot(current_car_tier=tier)
        ev = {"type": "quest_cancelled", "quest": prev}
        await self.server.broadcast_json({"type": "quest_event", "event": ev, "messages": snap})
        return 200, {"cancelled": prev is not None, "messages": snap}

    def _current_gps_latlon(self) -> tuple[float, float, bool]:
        car = self.latest_telemetry.get("car") or {}
        if is_eifel_free_roam(self.latest_telemetry) and self.latest_telemetry.get("connected"):
            x = float(car.get("x") or 0.0)
            z = float(car.get("z") or 0.0)
            if abs(x) > 1.0 or abs(z) > 1.0:
                lat, lon = ace_xz_to_latlon(x, z)
                return lat, lon, True
        return DEFAULT_EIFEL_LAT, DEFAULT_EIFEL_LON, False

    def _carplay_snapshot(self) -> dict[str, Any]:
        lat, lon, live_gps = self._current_gps_latlon()
        return {
            "presets": get_eifel_presets(lat, lon),
            "favorites": self.db.get_carplay_favorites(),
            "config": self.db.get_carplay_config(),
            "gps": {"lat": lat, "lon": lon, "live": live_gps},
            "playback": dict(self._carplay_playback),
            "remote_audio_host": self.server.has_shell_client(),
        }

    async def _api_get_carplay(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        return 200, self._carplay_snapshot()

    async def _api_carplay_nearby(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        lat_d, lon_d, live_gps = self._current_gps_latlon()
        raw_lat = req.query.get("lat", [None])[0]
        raw_lon = req.query.get("lon", [None])[0]
        raw_rad = req.query.get("radius_km", ["65"])[0]
        try:
            lat = float(raw_lat) if raw_lat not in (None, "") else lat_d
            lon = float(raw_lon) if raw_lon not in (None, "") else lon_d
            rad = float(raw_rad)
        except (TypeError, ValueError) as exc:
            raise ValueError("Invalid GPS coordinates for nearby radio lookup.") from exc
        result = await asyncio.to_thread(self.carplay_dir.nearby, lat, lon, radius_km=rad)
        result["live_gps"] = live_gps and (raw_lat in (None, ""))
        return 200, result

    async def _api_carplay_search(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        q = str(req.query.get("q", [""])[0] or "").strip()
        geo_flag = str(req.query.get("geocode", ["1"])[0] or "1").lower() not in ("0", "false", "no")
        result = await asyncio.to_thread(self.carplay_dir.search, q, geocode_city=geo_flag)
        return 200, result

    async def _api_set_carplay_config(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        self.db.set_carplay_config(body)
        snap = self._carplay_snapshot()
        await self.server.broadcast_json({"type": "carplay_updated", "carplay": snap})
        return 200, {"carplay": snap}

    async def _api_carplay_control(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        """Forward a wireless remote FM Radio command (play/pause/tune/step/mute) to the PC overlay host."""
        body = req.json()
        action = str(body.get("action") or "").strip().lower()
        if action not in ("toggle", "play", "pause", "tune", "step", "mute"):
            raise ValueError(f"Unsupported FM Radio control action: '{action}'")
        cmd: dict[str, Any] = {"type": "carplay_control", "action": action}
        if isinstance(body.get("station"), dict):
            cmd["station"] = body["station"]
        if "delta" in body:
            cmd["delta"] = int(body.get("delta") or 1)
        if "muted" in body:
            cmd["muted"] = bool(body.get("muted"))
        await self.server.broadcast_json(cmd)
        return 200, {"ok": True, "has_shell": self.server.has_shell_client()}

    async def _api_carplay_playback(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        """Accept live playback status from the PC overlay audio host and mirror it to companion phones."""
        body = req.json()
        pb = {
            "status": str(body.get("status") or "idle")[:24],
            "status_note": str(body.get("status_note") or "")[:120],
            "muted": bool(body.get("muted", False)),
            "station": body.get("station") if isinstance(body.get("station"), dict) else None,
            "user_wants_play": bool(body.get("user_wants_play", False)),
        }
        self._carplay_playback = pb
        await self.server.broadcast_json({"type": "carplay_playback", "playback": pb})
        return 200, {"ok": True, "playback": pb}

    async def _api_save_carplay_favorite(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        station = sanitize_station_record(body)
        self.db.save_carplay_favorite(station)
        snap = self._carplay_snapshot()
        await self.server.broadcast_json({"type": "carplay_updated", "carplay": snap})
        return 200, {"station": station, "carplay": snap}

    async def _api_delete_carplay_favorite(self, _req: HttpRequest, params: dict[str, str]) -> tuple[int, Any]:
        sid = str(params.get("id") or "").strip()
        self.db.delete_carplay_favorite(sid)
        snap = self._carplay_snapshot()
        await self.server.broadcast_json({"type": "carplay_updated", "carplay": snap})
        return 200, {"deleted": sid, "carplay": snap}

    async def _api_set_quick_pin(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        cat = str(body.get("category", self.quick_pin_config["category"]))
        if cat not in POI_CATEGORIES:
            raise ValueError(f"Unknown category '{cat}'")
        self.quick_pin_config["category"] = cat
        if "speed_limit_kmh" in body:
            raw_lim = body["speed_limit_kmh"]
            self.quick_pin_config["speed_limit_kmh"] = (
                None if (raw_lim is None or str(raw_lim).strip() == "") else int(raw_lim)
            )
        if "radius_m" in body:
            raw_rad = body["radius_m"]
            self.quick_pin_config["radius_m"] = (
                None if (raw_rad is None or str(raw_rad).strip() == "") else float(raw_rad)
            )
        await self.server.broadcast_json(
            {"type": "quick_pin_updated", "quick_pin": self.quick_pin_config}
        )
        return 200, {"quick_pin": self.quick_pin_config}

    async def _api_get_map_config(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        return 200, {"map": self.db.get_map_calibration()}

    async def _api_set_map_config(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        cfg = self.db.set_map_calibration(body)
        await self.server.broadcast_json({"type": "map_config_updated", "map": cfg})
        return 200, {"map": cfg}

    async def _api_reset_map_config(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        cfg = self.db.reset_map_calibration()
        await self.server.broadcast_json({"type": "map_config_updated", "map": cfg})
        return 200, {"map": cfg}

    async def _api_get_overlay_config(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        cfg = self.db.get_overlay_config()
        if callable(self.overlay_state_provider):
            extra = self.overlay_state_provider() or {}
            cfg.update(extra.get("overlay", {}))
        return 200, {"overlay": cfg}

    async def _api_set_overlay_config(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        if not req.is_local and isinstance(body, dict):
            body.pop("lan_enabled", None)  # Wi-Fi access is switched on the PC only
        cfg = self.db.set_overlay_config(body)
        self.enable_beep = self._cli_enable_beep and bool(cfg.get("sound_alerts", True))
        set_chime_volume(float(cfg.get("alert_volume", 0.75)))
        if callable(self.on_overlay_config_change):
            self.on_overlay_config_change(cfg)
        hotkeys = {
            "phone": cfg.get("phone_key", "F10"),
            "mouse": cfg.get("mouse_key", "ALT+M"),
            "pin": self.pin_key,
        }
        await self.server.broadcast_json({"type": "overlay_state", "overlay": cfg, "hotkeys": hotkeys})
        return 200, {"overlay": cfg, "hotkeys": hotkeys}

    def _build_lan_info(self) -> dict[str, Any]:
        lan_ip = detect_lan_ip()
        port = int(self.port)
        lan_enabled = self.server.host == "0.0.0.0"
        pair = f"?{pairing.QUERY_KEY}={self.server.pair_token}"
        phone_url = f"http://{lan_ip}:{port}/phone.html{pair}"
        dashboard_url = f"http://{lan_ip}:{port}/{pair}"
        qr_svg = ""
        qr_error = None
        if lan_ip != "127.0.0.1":
            try:
                qr_svg = render_qr_svg(phone_url)
            except Exception as exc:
                qr_error = str(exc)
        else:
            qr_error = "No local Wi-Fi/Ethernet IP detected — connect your PC to your home router."
        return {
            "lan_enabled": lan_enabled,
            "host": self.server.host,
            "port": port,
            "lan_ip": lan_ip,
            "phone_url": phone_url,
            "dashboard_url": dashboard_url,
            "qr_svg": qr_svg,
            "qr_error": qr_error,
        }

    async def _api_get_lan_info(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        return 200, {"lan": self._build_lan_info()}

    async def _api_toggle_lan(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        if not req.is_local:
            return 403, {"error": "Wi-Fi access can only be switched on the PC."}
        body = req.json()
        want = bool(body.get("enabled", True))
        target_host = "0.0.0.0" if want else "127.0.0.1"
        if want and self.server.host != target_host:
            self.server.pair_token = pairing.new_token()  # off and on again = pair anew
        try:
            new_host, new_port = await self.server.rebind_host(target_host)
            self.host = new_host
            self.port = new_port
        except OSError as exc:
            return 500, {"error": f"Could not switch Wi-Fi access ({exc}). Try launching with start_eifelrp.bat --lan."}
        if not want:
            await self.server.drop_remote_clients()
        cfg = self.db.set_overlay_config({"lan_enabled": want})
        info = self._build_lan_info()
        print(
            f"[LAN] Wi-Fi Real Phone {'ENABLED' if want else 'DISABLED'} -> "
            f"{info['phone_url'].split('?')[0] if want else f'http://127.0.0.1:{self.port}/phone.html'}",
            flush=True,
        )
        if want:
            # The pairing token stays out of the console (screen shares, streams): pair by QR code.
            print(PAIR_HINT, flush=True)
        await self.server.broadcast_json({"type": "overlay_state", "overlay": cfg})
        return 200, {"lan": info, "overlay": cfg}

    async def _api_phone_peek(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        title = str(body.get("title") or "EifelOS")
        message = str(body.get("message") or "")
        icon = str(body.get("icon") or "★")
        force_demo = bool(body.get("force_pocket_demo", False))
        await self.server.broadcast_json(
            {"type": "phone_notif", "title": title, "message": message, "icon": icon, "duration_ms": 3200}
        )
        if callable(self.on_phone_peek):
            self.on_phone_peek(title, message, icon, force_demo, "default")
        return 200, {"ok": True}

    async def _api_phone_command(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        cmd = str(body.get("command") or "").strip().lower()
        if callable(self.on_phone_command):
            self.on_phone_command(cmd)
        return 200, {"ok": True, "command": cmd}

    async def _ensure_vectors_background(self, force: bool = False) -> None:
        if self._vectors_fetching:
            return
        if not force and self.vectors_path.is_file():
            return
        self._vectors_fetching = True
        self._vectors_error = None
        print("[Map Vectors] Downloading Eifel roads/buildings/fields from OpenStreetMap...", flush=True)
        try:
            packed = await asyncio.to_thread(fetch_and_cache_eifel_vectors, self.vectors_path)
            counts = packed.get("counts", {})
            print(
                f"[Map Vectors] Cached {self.vectors_path.name}: "
                f"{counts.get('roads', 0)} roads ({counts.get('raceway', 0)} raceway), "
                f"{counts.get('buildings', 0)} buildings, {counts.get('lands', 0)} land areas, "
                f"{counts.get('places', 0)} villages.",
                flush=True,
            )
            await self.server.broadcast_json({"type": "map_vectors_ready", "counts": counts})
        except Exception as exc:
            self._vectors_error = str(exc)
            print(f"[Map Vectors] Download failed: {exc}", flush=True)
            await self.server.broadcast_json(
                {"type": "toast", "level": "warn", "message": f"EVO vector map fetch failed: {exc}"}
            )
        finally:
            self._vectors_fetching = False

    async def _api_get_map_vectors(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        if self.vectors_path.is_file():
            mtime = self.vectors_path.stat().st_mtime
            if self._vectors_cache_mtime != mtime or self._vectors_cache_raw is None:
                raw = await asyncio.to_thread(self.vectors_path.read_bytes)
                gz = await asyncio.to_thread(gzip.compress, raw, 5)
                self._vectors_cache_raw = raw
                self._vectors_cache_gz = gz
                self._vectors_cache_mtime = mtime
            if "gzip" in req.headers.get("accept-encoding", "").lower() and self._vectors_cache_gz is not None:
                return 200, ("__gzip__", self._vectors_cache_gz)
            return 200, self._vectors_cache_raw
        asyncio.create_task(self._ensure_vectors_background(force=False))
        return 200, {
            "ready": False,
            "fetching": self._vectors_fetching,
            "error": self._vectors_error,
            "places": BUILTIN_PLACES,
        }

    async def _api_refresh_map_vectors(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        asyncio.create_task(self._ensure_vectors_background(force=True))
        return 200, {"fetching": True}

    async def _api_nav_route(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        try:
            sx = float(req.query["sx"][0])
            sz = float(req.query["sz"][0])
            tx = float(req.query["tx"][0])
            tz = float(req.query["tz"][0])
        except (KeyError, IndexError, ValueError) as exc:
            raise ValueError("Missing or invalid query parameters sx, sz, tx, tz.") from exc
        heading: float | None = None
        speed_kmh = 0.0
        if "hdg" in req.query and req.query["hdg"]:
            try:
                heading = float(req.query["hdg"][0])
            except ValueError:
                heading = None
        if "spd" in req.query and req.query["spd"]:
            try:
                speed_kmh = max(0.0, float(req.query["spd"][0]))
            except ValueError:
                speed_kmh = 0.0
        result = await asyncio.to_thread(
            self.router.route, sx, sz, tx, tz, heading=heading, speed_kmh=speed_kmh
        )
        return 200, result

    async def _api_get_trail(self, req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        track = req.query.get("track", [None])[0]
        return 200, {"points": self.db.list_trail_points(track=track)}

    async def _api_clear_trail(self, _req: HttpRequest, _params: dict[str, str]) -> tuple[int, Any]:
        removed = self.db.clear_trail()
        self._last_trail_xyz = None
        await self.server.broadcast_json({"type": "trail_cleared"})
        return 200, {"removed": removed}

    # --- Pinning logic ---
    def _current_track(self) -> str:
        return str(self.latest_telemetry.get("game", {}).get("track") or "Eifel")

    async def _pin_current_position(
        self,
        *,
        name: str | None = None,
        category: str | None = None,
        radius_m: float | None = None,
        speed_limit_kmh: int | None = None,
        notes: str = "",
        source: str = "hotkey",
    ) -> dict[str, Any]:
        t = self.latest_telemetry
        if not t.get("connected") or not t.get("car"):
            raise ValueError("AC EVO telemetry is not connected yet — load into Eifel Free Roam first.")

        car = t["car"]
        x, y, z = float(car["x"]), float(car["y"]), float(car["z"])
        if abs(x) < 1e-4 and abs(y) < 1e-4 and abs(z) < 1e-4:
            raise ValueError("Current car coordinates are (0, 0, 0) — wait until car is spawned.")

        cat = category if (category in POI_CATEGORIES) else self.quick_pin_config["category"]
        eff_limit = (
            speed_limit_kmh
            if speed_limit_kmh is not None
            else self.quick_pin_config.get("speed_limit_kmh")
        )
        eff_radius = (
            radius_m if radius_m is not None else self.quick_pin_config.get("radius_m")
        )

        self._pin_counter += 1
        cat_label = POI_CATEGORIES[cat]["label"].split(" ")[0]
        default_name = f"{cat_label} #{len(self.db.list_pois()) + 1}"
        if cat == "blitzer" and eff_limit:
            default_name = f"Blitzer {eff_limit} #{len(self.db.list_pois()) + 1}"

        poi = self.db.create_poi(
            name=(name or "").strip() or default_name,
            category=cat,
            x=x,
            y=y,
            z=z,
            heading=float(car.get("heading", 0.0)),
            radius_m=eff_radius,
            speed_limit_kmh=eff_limit,
            notes=notes,
            track=self._current_track(),
        )
        self._cached_pois = self.db.list_pois()
        await self.server.broadcast_json({"type": "poi_created", "poi": poi, "source": source})
        print(
            f"[POI Pinned ({source})] #{poi['id']} '{poi['name']}' [{poi['category']}] "
            f"@ ({poi['x']:.1f}, {poi['y']:.1f}, {poi['z']:.1f})",
            flush=True,
        )
        return poi

    async def _on_global_pin_hotkey(self) -> None:
        if not is_eifel_free_roam(self.latest_telemetry):
            return
        try:
            poi = await self._pin_current_position(source=f"hotkey:{self.pin_key}")
            play_pin_beep(success=True, enabled=self.enable_beep)
            if callable(self.on_phone_peek):
                self.on_phone_peek("POI Pinned", f"{poi['name']} [{poi['category']}]", "⌖", False, "default")
        except ValueError as exc:
            play_pin_beep(success=False, enabled=self.enable_beep)
            await self.server.broadcast_json({"type": "toast", "level": "warn", "message": str(exc)})
            if callable(self.on_phone_peek):
                self.on_phone_peek("Cannot Pin POI", str(exc), "!", False, "default")
            print(f"[Hotkey {self.pin_key}] {exc}", flush=True)

    # --- Telemetry & road-trail loop ---
    async def _telemetry_loop(self) -> None:
        period = 1.0 / self.hz
        self._last_idle_broadcast = 0.0

        while not self._stop_event.is_set():
            t0 = time.monotonic()
            try:
                await self._telemetry_tick(t0)
            except asyncio.CancelledError:
                raise
            except Exception:
                # Career Edition: one failing step must not stop the stream. Before, the task
                # died silently, the map and the phone froze and only a restart helped.
                self._report_loop_error("tick")

            elapsed = time.monotonic() - t0
            await asyncio.sleep(max(0.005, period - elapsed))

    def _report_loop_error(self, step: str) -> None:
        """Print the traceback and append it to data/eifelrp_errors.txt, at most once a minute per error."""
        exc_type, _, tb = sys.exc_info()
        text = f"[{step}] {traceback.format_exc()}"
        now = time.monotonic()
        # Compare by place, not by text: the message may contain values that change every tick.
        last = traceback.extract_tb(tb)[-1] if tb else None
        key = (step, exc_type, last and (last.filename, last.lineno))
        seen = self.__dict__.setdefault("_loop_errors_seen", {})
        if now - seen.get(key, -1e9) < 60.0:
            return
        seen[key] = now
        stamp = time.strftime("%Y-%m-%d %H:%M:%S")
        print(f"[Telemetry] Error in update step, stream keeps running:\n{text}", flush=True)
        try:
            log = REPO_ROOT / "data" / "eifelrp_errors.txt"
            with log.open("a", encoding="utf-8") as fh:
                fh.write(f"--- {stamp} v{APP_VERSION}\n{text}\n")
        except OSError:
            pass

    async def _telemetry_tick(self, t0: float) -> None:
        """One pass of the telemetry loop: read, broadcast, evaluate the game systems one by one."""
        try:
            frame = self.reader.read()
        except Exception:
            self._report_loop_error("telemetry reader")
            if t0 - self._last_idle_broadcast >= 0.5:  # still alive, the phone need not reconnect
                self._last_idle_broadcast = t0
                await self.server.broadcast_json({"type": "ping"})
            return
        self.latest_telemetry = frame

        # Telemetry goes out first, so map and phone keep moving whatever happens below.
        if frame.get("connected"):
            await self.server.broadcast_json({"type": "telemetry", "telemetry": frame})
        elif t0 - self._last_idle_broadcast >= 0.5:
            self._last_idle_broadcast = t0
            await self.server.broadcast_json({"type": "telemetry", "telemetry": frame})

        # Results that later steps need. The values here apply when the earlier step fails.
        g_cur = self.garage.latest_current
        ctx: dict[str, Any] = {
            "g_cur": g_cur,
            "cur_tier": str(g_cur.get("tier") or "starter"),
            "active_type": "",
            "active_is_taxi_lap": False,
            "lap_events": [],
            "lap_live": self._last_nord_live,
        }
        for name, step in (
            ("trail", self._step_trail),
            ("economy", self._step_economy),
            ("garage", self._step_garage),
            ("cooldowns", self._step_cooldowns),
            ("lap tracker", self._step_laps),
            ("rentals", self._step_rentals),
            ("contracts / special jobs", self._step_contracts),
            ("messages", self._step_messages),
            ("test drive", self._step_trial),
            ("nearby jobs", self._step_nearby),
            ("rival", self._step_rival),
        ):
            try:
                await step(frame, t0, ctx)
            except Exception:
                self._report_loop_error(name)

    async def _step_trail(self, frame: dict[str, Any], t0: float, ctx: dict[str, Any]) -> None:
        # Record road breadcrumb only when driving LIVE in Eifel Free Roam
        if is_eifel_free_roam(frame) and frame.get("status_code") == 2 and frame.get("car"):
            car = frame["car"]
            x, y, z = float(car["x"]), float(car["y"]), float(car["z"])
            if abs(x) > 1e-2 or abs(z) > 1e-2:
                should_add = False
                if self._last_trail_xyz is None:
                    should_add = True
                else:
                    lx, ly, lz = self._last_trail_xyz
                    dist = math.hypot(x - lx, z - lz)
                    if TRAIL_MIN_STEP_M <= dist <= TRAIL_MAX_JUMP_M:
                        should_add = True
                    elif dist > TRAIL_MAX_JUMP_M:
                        # Fast-travel / respawn: reset reference without drawing a jump line
                        self._last_trail_xyz = (x, y, z)
                if should_add:
                    self._last_trail_xyz = (x, y, z)
                    self.db.add_trail_point(self._current_track(), x, y, z, frame["timestamp"])
                    await self.server.broadcast_json(
                        {"type": "trail_point", "point": [round(x, 2), round(y, 2), round(z, 2)]}
                    )

    async def _step_economy(self, frame: dict[str, Any], t0: float, ctx: dict[str, Any]) -> None:
        # Evaluate Phase 2 real-time economy (suppress speed-camera alerts/tickets while on the circuit)
        car_pos = frame.get("car") or {}
        on_track = self.lap_tracker.is_on_track(float(car_pos.get("x", 0.0)), float(car_pos.get("z", 0.0)))
        econ_events, econ_status = self.economy.update(
            frame,
            self._cached_pois,
            suppress_blitzer=on_track,
            road_limit_lookup=self.router.get_road_speed_limit,
            now=t0,
        )
        if econ_status != self._last_economy_alert:
            self._last_economy_alert = econ_status
            await self.server.broadcast_json(
                {"type": "economy_status", "economy_status": econ_status}
            )
        for ev in econ_events:
            kind = ev.get("kind")
            if kind == "blitzer_approach":
                if self.enable_beep:
                    await self.server.broadcast_json({"type": "sound_cue", "cue": "radar_approach"})
            elif kind in ("blitzer_warning", "blitzer_cleared"):
                if self.enable_beep:
                    await self.server.broadcast_json(
                        {
                            "type": "sound_cue",
                            "cue": "radar_warn" if kind == "blitzer_warning" else "radar_cleared",
                        }
                    )
                await self.server.broadcast_json(
                    {
                        "type": "phone_notif",
                        "title": str(ev.get("title") or "Speed Camera"),
                        "message": str(ev.get("message") or ""),
                        "icon": str(ev.get("icon") or "⚠"),
                        "variant": str(ev.get("variant") or "default"),
                        "duration_ms": int(float(ev.get("remaining_sec", 2.4)) * 1000),
                    }
                )
                if callable(self.on_phone_peek):
                    self.on_phone_peek(
                        str(ev.get("title") or "Speed Camera"),
                        str(ev.get("message") or ""),
                        str(ev.get("icon") or "⚠"),
                        False,
                        str(ev.get("variant") or "default"),
                    )
            elif kind == "heavy_wreck":
                if self.contracts.reset_clean_streak():
                    await self.server.broadcast_json(
                        {
                            "type": "contracts_updated",
                            "contracts": self.contracts.get_snapshot(),
                            "contract_live": self.contracts.latest_live,
                        }
                    )
                    await self.server.broadcast_json(
                        {
                            "type": "phone_notif",
                            "title": "Clean Streak Reset",
                            "message": f"Heavy wreck (+{ev.get('delta_dmg', 40):.0f} dmg) cleared your clean bonus streak.",
                            "icon": "⚠",
                            "variant": "blitzer",
                            "duration_ms": 3400,
                        }
                    )
            elif kind == "service_offer":
                play_prompt_sound(enabled=self.enable_beep)
                if callable(self.on_phone_prompt):
                    self.on_phone_prompt(True)
                offer = ev.get("offer") or {}
                print(
                    f"[Economy] Repair prompt: {offer.get('shop_name')} "
                    f"({offer.get('damage_pts')} dmg · €{offer.get('cost_eur'):.2f})",
                    flush=True,
                )
            elif kind == "service_offer_dismissed":
                if callable(self.on_phone_prompt):
                    self.on_phone_prompt(False)
            else:
                await self._emit_economy_event(ev)

    async def _step_garage(self, frame: dict[str, Any], t0: float, ctx: dict[str, Any]) -> None:
        # Evaluate Phase 4A virtual garage ownership & per-car odometer
        g_owned_changed, g_cur_changed, g_cur = self.garage.update(frame)
        cur_tier = str(g_cur.get("tier") or "starter")
        ctx.update(g_cur=g_cur, cur_tier=cur_tier)
        if g_owned_changed:
            await self.server.broadcast_json(
                {"type": "garage_updated", "garage": self.garage.get_snapshot(include_catalog=False)}
            )
            await self._sync_and_broadcast_messages(current_car_tier=cur_tier, always_broadcast=True)
        elif g_cur_changed:
            await self.server.broadcast_json({"type": "garage_status", "current": g_cur})
            await self._sync_and_broadcast_messages(current_car_tier=cur_tier, always_broadcast=True)

    async def _step_cooldowns(self, frame: dict[str, Any], t0: float, ctx: dict[str, Any]) -> None:
        # Advance 20-minute live in-game cooldowns for manual passenger & NurbTaxi refreshes
        cd_rem = self.contracts.advance_game_clock(frame, now=t0)
        if (cd_rem == 0 and self._last_ride_cd_rem != 0) or abs(cd_rem - self._last_ride_cd_rem) >= 1:
            self._last_ride_cd_rem = cd_rem
            await self.server.broadcast_json(
                {"type": "rides_cooldown", "remaining_sec": cd_rem}
            )
        t_cd_rem = self.contracts.taxi_refresh_remaining_sec
        if (t_cd_rem == 0 and self._last_taxi_cd_rem != 0) or abs(t_cd_rem - self._last_taxi_cd_rem) >= 1:
            self._last_taxi_cd_rem = t_cd_rem
            await self.server.broadcast_json(
                {"type": "taxi_cooldown", "remaining_sec": t_cd_rem}
            )

    async def _step_laps(self, frame: dict[str, Any], t0: float, ctx: dict[str, Any]) -> None:
        cur_tier = ctx["cur_tier"]
        # Evaluate Phase 4C Nordschleife BTG lap & NurbTaxi license progress
        active_type = str(self.contracts.active.get("job_type") or "") if self.contracts.active else ""
        active_is_taxi_lap = active_type == "taxi" and self.contracts.active.get("stage") == "on_lap"
        ctx.update(active_type=active_type, active_is_taxi_lap=active_is_taxi_lap)
        rental = self.rentals.is_model_active_rental(str((frame.get("driver") or {}).get("car_model") or ""))
        is_rental_run = bool(rental and rental.get("status") == "active")
        # A rental began or ended, whichever way: it never takes over a lap of the one before
        act = self.rentals.active
        rental_id = str(act.get("started_at") or "") if act and act.get("status") == "active" else ""
        if rental_id != self._lap_rental_id:
            self._lap_rental_id = rental_id
            self.gp_tracker.reset()
            self._rental_skips_lap = int(self.lap_tracker.latest_live.get("sector") or 0) >= PAST_GP_FORK_SECTOR
        lap_events, lap_live = self.lap_tracker.update(
            frame, is_taxi_run=active_is_taxi_lap, is_rental_run=is_rental_run, now=t0
        )
        ctx.update(lap_events=lap_events, lap_live=lap_live)
        if lap_live != self._last_nord_live:
            self._last_nord_live = lap_live
            await self.server.broadcast_json({"type": "nordschleife_live", "live": lap_live})
        for lev in lap_events:
            lkind = lev.get("kind")
            if lkind == "exam_offer":
                play_prompt_sound(enabled=self.enable_beep)
                if callable(self.on_phone_prompt):
                    self.on_phone_prompt(True)
                print(f"[Nordschleife] {lev.get('title')} — {lev.get('message')}", flush=True)
                continue
            if lkind == "exam_offer_dismissed":
                if callable(self.on_phone_prompt):
                    self.on_phone_prompt(False)
                continue
            n_snap = self.lap_tracker.get_snapshot(include_polyline=False)
            n_payload: dict[str, Any] = {"type": "nordschleife_event", "event": lev, "nordschleife": n_snap}
            if lkind == "exam_lap_recharged":
                n_payload["economy"] = self.db.get_economy_snapshot()
            await self.server.broadcast_json(n_payload)
            # Suppress duplicate peek notification when an active NurbTaxi emits its own lap banner
            if not (active_is_taxi_lap and lkind in ("lap_completed", "lap_invalidated")):
                if lkind == "lap_completed":
                    play_payout_sound(enabled=self.enable_beep)
                elif lkind == "exam_lap_recharged":
                    play_cash_sound(enabled=self.enable_beep)
                elif lkind == "lap_invalidated":
                    play_radar_warn_sound(enabled=self.enable_beep)
                else:
                    play_prompt_sound(enabled=self.enable_beep)
                if callable(self.on_phone_peek):
                    self.on_phone_peek(
                        str(lev.get("title") or "Nordschleife"),
                        str(lev.get("message") or ""),
                        str(lev.get("icon") or "🏁"),
                        False,
                        str(lev.get("variant") or "default"),
                    )
            print(f"[Nordschleife] {lev.get('title')} — {lev.get('message')}", flush=True)
            if lkind == "lap_invalidated":
                for rev in self.rentals.on_lap_aborted(reason=str(lev.get("reason") or "")):
                    self._last_rental_live = dict(self.rentals.latest_live)
                    await self._emit_rental_event(rev, include_fleet=False)
            if lkind == "lap_completed":
                lap_sec = float(lev.get("lap_time_sec") or 0.0)
                for rev in [] if self._rental_skips_lap else self.rentals.on_lap_completed(
                    lap_time_sec=lap_sec,
                    valid=True,
                    car_model=str((frame.get("driver") or {}).get("car_model") or ""),
                    game_clock=str((frame.get("clock") or {}).get("formatted") or ""),
                ):
                    self._last_rental_live = dict(self.rentals.latest_live)
                    await self._emit_rental_event(rev, include_fleet=False)
                if lev.get("is_rental_only"):
                    continue  # unlicensed rental lap: no personal best, no quest
                pb_extras: list[dict[str, Any]] = []
                if lap_sec > 0.0 and (self._last_best_lap_sec is None or lap_sec < self._last_best_lap_sec):
                    self._last_best_lap_sec = lap_sec
                    pb_ev = self.messages.on_new_pb(
                        lap_time_sec=lap_sec,
                        car_model=str((frame.get("driver") or {}).get("car_model") or ""),
                        game_clock=str((frame.get("clock") or {}).get("formatted") or ""),
                    )
                    if pb_ev:
                        pb_extras.append(pb_ev)
                for qev in self.messages.on_nordschleife_lap(
                    lap_time_sec=lap_sec,
                    valid=True,
                    car_model=str((frame.get("driver") or {}).get("car_model") or ""),
                    current_car_tier=cur_tier,
                    game_clock=str((frame.get("clock") or {}).get("formatted") or ""),
                ):
                    await self._emit_quest_event(qev)
                await self._sync_and_broadcast_messages(current_car_tier=cur_tier, extra_events=pb_extras)
            elif lkind == "lap_invalidated" and not lev.get("is_rental_only"):
                for qev in self.messages.on_nordschleife_lap(
                    lap_time_sec=0.0,
                    valid=False,
                    invalid_reason=str(lev.get("reason") or lev.get("message") or ""),
                    car_model=str((frame.get("driver") or {}).get("car_model") or ""),
                    current_car_tier=cur_tier,
                    game_clock=str((frame.get("clock") or {}).get("formatted") or ""),
                ):
                    await self._emit_quest_event(qev)

        # The rental follows the tracker's state, not its events: some laps start or end without one
        # (consecutive exam lap, confirmed during a pause, exam or NurbTaxi cancelled, EifelRP restarted).
        # GP laps exist only for rentals and end in their own events.
        raw_model = str((frame.get("driver") or {}).get("car_model") or "")
        game_clock = str((frame.get("clock") or {}).get("formatted") or "")
        rental_events: list[dict[str, Any]] = []
        for gev in self.gp_tracker.update(frame, is_rental_run=is_rental_run, now=t0):
            if gev["kind"] == "gp_lap_completed":
                rental_events += self.rentals.on_lap_completed(
                    lap_time_sec=gev["lap_time_sec"], valid=True, car_model=raw_model, game_clock=game_clock, track=TRACK_GP
                )
            else:
                rental_events += self.rentals.on_lap_aborted(reason=gev["reason"])
        # A Nordschleife lap is billed behind the fork to the GP track, so driving over there costs nothing
        on_nord = bool(lap_live.get("active")) and int(lap_live.get("sector") or 0) >= PAST_GP_FORK_SECTOR
        if not on_nord:
            self._rental_skips_lap = False
        running_on = TRACK_GP if self.gp_tracker.confirmed else TRACK_NORD if on_nord and not self._rental_skips_lap else ""
        if self.rentals.lap_running and self.rentals.lap_track != running_on:
            rental_events += self.rentals.on_lap_aborted()
        if is_rental_run and running_on and not self.rentals.lap_running:
            started = self.rentals.on_lap_started(car_model=raw_model, game_clock=game_clock, track=running_on)
            if any(e["kind"] == "rental_lap_unpaid" for e in started):
                # Dropped at once: no time, no count, one warning, and nothing left to bill after a restart
                if running_on == TRACK_GP:
                    self.gp_tracker.drop_attempt()
                else:
                    self.lap_tracker.drop_attempt()
                    self._rental_skips_lap = True  # for an exam lap, which goes on
            rental_events += started
        for rev in rental_events:
            self._last_rental_live = dict(self.rentals.latest_live)
            await self._emit_rental_event(rev, include_fleet=False, economy_changed=bool(rev.get("economy_changed")))

    async def _step_rentals(self, frame: dict[str, Any], t0: float, ctx: dict[str, Any]) -> None:
        # Evaluate v0.3.0 EifelRentals pickup, geofence warning/fines & auto-return
        r_events, r_live = self.rentals.update(frame, now=t0)
        if r_live != self._last_rental_live:
            self._last_rental_live = dict(r_live)
            await self.server.broadcast_json({"type": "rental_live", "live": r_live})
        for rev in r_events:
            rkind = str(rev.get("kind") or "")
            await self._emit_rental_event(
                rev,
                include_fleet=(rkind in ("rental_returned", "rental_repossessed")),
                economy_changed=bool(rev.get("economy_changed")),
            )

    async def _step_contracts(self, frame: dict[str, Any], t0: float, ctx: dict[str, Any]) -> None:
        g_cur, cur_tier, lap_events, lap_live = ctx["g_cur"], ctx["cur_tier"], ctx["lap_events"], ctx["lap_live"]
        active_type, active_is_taxi_lap = ctx["active_type"], ctx["active_is_taxi_lap"]
        car_pos = frame.get("car") or {}
        # Evaluate Phase 3/4B/4C courier contract, passenger ride & NurbTaxi progress
        veh_ok = g_cur["allowed_for_jobs"]
        if active_type == "passenger" and g_cur.get("has_passenger_seat") is False and g_cur.get("enforce_garage", True):
            veh_ok = False
        elif active_type == "taxi" and g_cur.get("has_passenger_seat") is False:
            veh_ok = False
        active_stage = str(self.contracts.active.get("stage") or "") if self.contracts.active else ""
        has_guest_onboard = (active_type == "passenger" and active_stage == "to_dropoff") or active_is_taxi_lap
        rw_dist = (
            self.lap_tracker.distance_to_raceway(float(car_pos.get("x", 0.0)), float(car_pos.get("z", 0.0)), max_dist=32.0)
            if has_guest_onboard
            else None
        )
        c_events, c_live = self.contracts.update(
            frame,
            vehicle_allowed=veh_ok,
            lap_events=lap_events,
            lap_state=lap_live,
            raceway_dist_m=rw_dist,
            check_raceway=has_guest_onboard and self.vectors_path.is_file(),
            now=t0,
        )
        if c_live != self._last_contract_live:
            self._last_contract_live = c_live
            await self.server.broadcast_json({"type": "contract_live", "contract_live": c_live})
        for cev in c_events:
            ckind = cev.get("kind")
            if ckind == "passenger_feedback":
                # A complaint is heard, praise stays silent. Scraping a barrier complains every 2 damage
                # points: one tone per PASSENGER_WARN_GAP_SEC, the phone still shows every line.
                if cev.get("mood") == "bad" and t0 - self._last_passenger_warn_ts >= PASSENGER_WARN_GAP_SEC:
                    self._last_passenger_warn_ts = t0
                    play_passenger_warn_sound(enabled=self.enable_beep)
                await self.server.broadcast_json(
                    {
                        "type": "phone_notif",
                        "title": str(cev.get("title") or "Passenger"),
                        "message": str(cev.get("message") or ""),
                        "icon": str(cev.get("icon") or "💬"),
                        "duration_ms": 4200,
                    }
                )
                if callable(self.on_phone_peek):
                    self.on_phone_peek(
                        str(cev.get("title") or "Passenger"),
                        str(cev.get("message") or ""),
                        str(cev.get("icon") or "💬"),
                        False,
                        "default",
                    )
                continue
            if ckind == "contract_already_settled":
                # Paid earlier: clear the job on the phone and refill its slot, but no payout and no count
                await self.server.broadcast_json(
                    {"type": "contracts_updated", "contracts": self.contracts.get_snapshot(), "contract_live": None}
                )
                self._refill_after_job(cev)
                continue
            c_snap = self.contracts.get_snapshot()
            payload: dict[str, Any] = {
                "type": "contract_event",
                "event": cev,
                "contracts": c_snap,
                "contract_live": self.contracts.latest_live,
            }
            if ckind == "contract_completed":
                car_m = str((frame.get("driver") or {}).get("car_model") or "")
                if self.garage.record_job_completed(car_m):
                    payload["garage"] = self.garage.get_snapshot(include_catalog=False)
                payload["economy"] = self.db.get_economy_snapshot()
                play_payout_sound(enabled=self.enable_beep)
                self._refill_after_job(cev)
            elif ckind == "contract_failed":
                if float(cev.get("fee_eur") or 0.0) > 0.0:
                    payload["economy"] = self.db.get_economy_snapshot()
                play_radar_warn_sound(enabled=self.enable_beep)
                if str(cev.get("job_type") or "") in career_jobs.CAREER_TYPES:
                    asyncio.create_task(self._career_refill(str(cev.get("job_type"))))
            elif ckind == "contract_stop_done" and cev.get("transaction"):  # a tour pays every delivery at once
                payload["economy"] = self.db.get_economy_snapshot()
                play_payout_sound(enabled=self.enable_beep)
            else:
                play_prompt_sound(enabled=self.enable_beep)
            await self.server.broadcast_json(payload)
            if callable(self.on_phone_peek):
                self.on_phone_peek(
                    str(cev.get("title") or "Contracts"),
                    str(cev.get("message") or ""),
                    str(cev.get("icon") or "📦"),
                    False,
                    str(cev.get("variant") or "default"),
                )
            print(f"[Contracts] {cev.get('title')} — {cev.get('message')}", flush=True)
            taxi_msg = None
            if str(cev.get("job_type") or "") == "taxi" and ckind in ("contract_lap_done", "contract_completed", "contract_failed"):
                taxi_msg = self.messages.on_taxi_event(
                    cev,
                    contract=cev.get("contract") or self.contracts.active,
                    game_clock=str((frame.get("clock") or {}).get("formatted") or ""),
                )
            if ckind in ("contract_completed", "contract_failed") or taxi_msg is not None:
                await self._sync_and_broadcast_messages(current_car_tier=cur_tier, always_broadcast=True)

    async def _step_messages(self, frame: dict[str, Any], t0: float, ctx: dict[str, Any]) -> None:
        for qev in self.messages.update(frame, current_car_tier=ctx["cur_tier"]):
            await self._emit_quest_event(qev)

    async def _step_trial(self, frame: dict[str, Any], t0: float, ctx: dict[str, Any]) -> None:
        await self._trial_tick(frame, t0)

    async def run(self) -> None:
        self._loop = asyncio.get_running_loop()
        requested_port = self.port
        fallbacks = DEFAULT_FALLBACK_PORTS if self.allow_port_fallback else ()
        try:
            bound_port = await self.server.start(fallback_ports=fallbacks)
        except OSError as exc:
            self.startup_error = str(exc)
            self.server_ready_event.set()
            print(f"[Server] ERROR: Could not bind local port {requested_port}: {exc}", flush=True)
            print(
                "[Server] Tip: Check if another EifelRP window is open, try '--port 18765', "
                "or allow python.exe in Windows Firewall / antivirus.",
                flush=True,
            )
            return

        self.port = bound_port
        self.server_ready_event.set()

        banner = f"EIFELRP v{APP_VERSION} — Companion Server"
        if self.demo_mode:
            banner += " (DEMO MODE)"
        print("=" * 72, flush=True)
        print(f"  {banner}", flush=True)
        if bound_port != requested_port:
            print(
                f"  Notice    : Port {requested_port} was busy or reserved by Windows — using port {bound_port}",
                flush=True,
            )
        print(f"  Dashboard : http://{self.host}:{self.port}/", flush=True)
        print(f"  Overlay   : http://{self.host}:{self.port}/?overlay=1", flush=True)
        local_only = pairing.is_loopback(self.host)
        phone_web = (
            f"http://{self.host}:{self.port}/phone.html"
            if local_only
            else self._build_lan_info()["phone_url"].split("?")[0]  # without the pairing token
        )
        print(f"  Phone Web : {phone_web}", flush=True)
        if not local_only:
            print(f"  {PAIR_HINT}", flush=True)
        if self.hotkey is not None:
            print(f"  Pin Hotkey: [{self.pin_key}] (works globally while driving in ACE)", flush=True)
        print(f"  POIs      : {len(self._cached_pois)} loaded" + (f" (+{self._seeded_poi_count} ACE starter presets seeded)" if self._seeded_poi_count else ""), flush=True)
        print(f"  EifelBank : €{self.db.get_wallet()['balance']:,.2f}", flush=True)
        print(f"  Database  : {self.db.db_path}", flush=True)
        if self.demo_mode:
            print("  Demo save : separate from your career, delete it any time", flush=True)
        print(f"  POIs JSON : {self.db.pois_json_path}", flush=True)
        print("  Press Ctrl+C to stop.", flush=True)
        print("=" * 72, flush=True)

        telemetry_task = asyncio.create_task(self._telemetry_loop())
        hotkey_task = asyncio.create_task(self.hotkey.run()) if self.hotkey is not None else None
        if not self.vectors_path.is_file():
            asyncio.create_task(self._ensure_vectors_background(force=False))
        else:
            asyncio.create_task(self._refresh_offers_background(only_if_empty=True))
        try:
            await self._stop_event.wait()
        finally:
            if self.hotkey is not None:
                self.hotkey.stop()
            telemetry_task.cancel()
            tasks = [telemetry_task]
            if hotkey_task is not None:
                hotkey_task.cancel()
                tasks.append(hotkey_task)
            await asyncio.gather(*tasks, return_exceptions=True)
            await self.server.stop()
            self.reader.close()
            self.db.close()

    def request_stop(self) -> None:
        self._stop_event.set()


PAIR_HINT = "[LAN] Pair a phone with the QR code in the phone under Settings > Real Phone (the link alone is refused)."


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="EifelRP — Companion & Map Server")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=None, help="Local server port (default: 8765 with automatic fallback)")
    parser.add_argument("--hz", type=float, default=20.0, help="Telemetry stream rate in Hz (default: 20)")
    parser.add_argument(
        "--pin-key",
        default="NONE",
        choices=["NONE", *sorted(VK_MAP.keys())],
        help="Optional global hotkey to quick-pin current car XYZ (default: NONE / disabled)",
    )
    parser.add_argument("--no-beep", action="store_true", help="Disable confirmation beep on hotkey pin")
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Run with synthetic Eifel driving telemetry (for UI preview without ACE open)",
    )
    return parser.parse_args()


def main() -> int:
    if sys.platform == "win32":
        try:
            import ctypes
            ctypes.windll.kernel32.SetConsoleTitleW(f"EifelRP v{APP_VERSION} - Companion Server")
        except Exception:
            pass
    args = parse_args()
    if args.port is None and not args.demo and single_instance.blocked():
        return 1
    app = EifelCompanionApp(
        host=args.host,
        port=args.port if args.port is not None else DEFAULT_PORT,
        allow_port_fallback=args.port is None,
        hz=args.hz,
        pin_key=args.pin_key,
        enable_beep=not args.no_beep,
        demo_mode=args.demo,
    )
    try:
        asyncio.run(app.run())
    except KeyboardInterrupt:
        print("\nServer stopped cleanly.", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
