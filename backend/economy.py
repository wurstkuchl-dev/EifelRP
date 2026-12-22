"""
EifelRP — Phase 2 Real-Time Economy Engine
============================================
Consumes normalized read-only ACE 0.10 telemetry frames (at ~20 Hz) alongside
the active POI cache and triggers:
  - Automated village/highway Blitzer speeding tickets using German radar
    Toleranzabzug, balanced tiered fines (-15% vs innerorts Bußgeldkatalog:
    €25–€595 up to +70 km/h), and progressive scaling above +70 km/h capped
    at €750 max.
  - Station-scoped live fuel pump metering: while stopped inside a mapped `fuel`
    POI, watches ACE's real fuel increments triggered by the player's in-game
    INTERACT refill (e.g. +0.8 L per tap or continuous hold), displays a live
    pump ticker, and bills one combined receipt once filling settles (no roadside
    charges and rejects instant single-tick > 5 L car-reset jumps).
  - Garage & Car Reset repair sync: tracks live car_damage[4] (past the 2.5 s
    spawn/car-swap grace window, ignoring ACE's pause/garage-menu zero frames)
    and bills a fair capped fee (€2.13/pt, €42.50 min, €1,020 cap) whenever damage
    drops by >= 3.0 pts for 0.8 s — covering both REPAIR VEHICLE inside any
    garage POI and Esc -> Car Reset anywhere on the map.
  - Clean distance driven tracking and parked-in-zone detection (fuel/garage).

All delta detection is strictly gated on connected == True and
status_code == 2 (LIVE) so ACE 0.10's pause-menu physics-zeroing behavior
never emits bogus charges or speed-trap hits.
"""

from __future__ import annotations

import math
import time
from typing import Any, Callable

from backend.database import EifelDatabase
from backend.eifel_vectors import BUILTIN_PLACES
from backend.seed_pois import latlon_to_ace_xz
from backend.telemetry import is_eifel_free_roam

SPAWN_GRACE_SEC = 2.5
DISCONNECT_RESET_SEC = 3.0
REPAIR_DROP_HOLD_SEC = 0.8
REPAIR_CONFIRM_SPEED_KMH = 5.0
REPAIR_CONFIRM_DRIVE_M = 3.0
REPAIR_STEP_MIN_M = 0.25
REPAIR_STEP_MAX_M = 25.0  # Reject instant World Map teleport jumps
REPAIR_NEAR_GARAGE_M = 80.0
FUEL_PUMP_MIN_RADIUS_M = 48.0
FUEL_PUMP_MAX_SPEED_KMH = 5.0
FUEL_PUMP_MIN_STEP_L = 0.05
FUEL_PUMP_MAX_TICK_JUMP_L = 5.0  # Reject instant single-frame car-reset fuel jumps
FUEL_PUMP_TAP_MIN_L = 0.25
FUEL_PUMP_TAP_GAP_SEC = 0.08
FUEL_PUMP_SETTLE_SEC = 1.8
FUEL_PUMP_MIN_BILL_L = 0.3
MIN_DAMAGE_REPAIR_PTS = 3.0
HEAVY_WRECK_SPIKE_PTS = 40.0  # Single-incident damage spike that breaks a clean-driving streak
BLITZER_WARN_RADIUS_M = 320.0
BLITZER_APPROACH_CHIRP_COOLDOWN_SEC = 18.0
DEFAULT_BLITZER_GRACE_SEC = 4.0
ROAD_LIMIT_HOLD_SEC = 1.1
PARKED_SPEED_KMH = 2.5

_BUILTIN_VILLAGE_ZONES: list[tuple[str, float, float, float]] = [
    (
        str(p["name"]),
        *latlon_to_ace_xz(float(p["lat"]), float(p["lon"])),
        580.0 if str(p.get("kind")) == "town" else 400.0,
    )
    for p in BUILTIN_PLACES
]


def _fallback_road_limit(x: float, z: float) -> dict[str, Any]:
    """Offline fallback German StVO speed limit when no road graph is attached."""
    best: tuple[str, float] | None = None
    for name, px, pz, rad in _BUILTIN_VILLAGE_ZONES:
        d = math.hypot(x - px, z - pz)
        if d <= rad and (best is None or d < best[1]):
            best = (name, d)
    if best is not None:
        return {"limit_kmh": 50, "unrestricted": False, "source": "village", "zone_name": best[0]}
    return {"limit_kmh": 100, "unrestricted": False, "source": "highway", "zone_name": "Eifel Road"}
CLEAN_KM_FLUSH = 0.25
MAX_FLENSBURG_POINTS_PER_TICKET = 8

# Balanced German innerorts Bußgeldkatalog tiers (-15%, rounded to €5):
# (max_over_kmh, fine_eur, flensburg_points)
GERMAN_FINE_TIERS: list[tuple[int, float, int]] = [
    (10, 25.0, 0),
    (15, 45.0, 0),
    (20, 60.0, 0),
    (25, 100.0, 1),
    (30, 155.0, 1),
    (40, 220.0, 2),
    (50, 340.0, 2),
    (60, 475.0, 2),
    (70, 595.0, 2),
]
EXTREME_BASE_FINE_EUR = 620.0
MAX_BLITZER_FINE_EUR = 750.0
MAX_TIER_POINTS = 2


def compute_blitzer_penalty(speed_kmh: float, limit_kmh: int) -> dict[str, Any] | None:
    """Apply German Toleranzabzug and return progressive penalty details if over limit.

    Uses -15% balanced innerorts Bußgeldkatalog tiers through +70 km/h (€25–€595),
    then climbs smoothly above +70 km/h up to a hard €750 maximum cap.
    """
    speed = max(0.0, float(speed_kmh))
    limit = max(10, int(limit_kmh))
    tolerance = 3.0 if speed < 100.0 else float(math.ceil(speed * 0.03))
    effective = max(0.0, speed - tolerance)
    over = effective - limit
    over_int = int(math.floor(over))
    if over_int < 1:
        return None

    ratio = effective / float(limit)
    fine: float | None = None
    points = 2
    for max_over, tier_fine, tier_pts in GERMAN_FINE_TIERS:
        if over_int <= max_over:
            fine = tier_fine
            points = tier_pts
            break

    if fine is None:
        extra = over_int - 70
        raw_fine = EXTREME_BASE_FINE_EUR + (4.0 * extra)
        fine = min(MAX_BLITZER_FINE_EUR, float(round(raw_fine / 5.0) * 5.0))
        points = max(MAX_TIER_POINTS, min(MAX_FLENSBURG_POINTS_PER_TICKET, int(math.floor(ratio))))

    return {
        "speed_kmh": round(speed, 1),
        "tolerance_kmh": round(tolerance, 1),
        "effective_speed_kmh": round(effective, 1),
        "speed_limit_kmh": limit,
        "over_kmh": round(over, 1),
        "speed_ratio": round(ratio, 2),
        "fine_eur": fine,
        "points": points,
    }


def compute_repair_cost(damage_pts: float, cfg: dict[str, Any]) -> float:
    """Scale ACE 0.10's unbounded damage sum into a reasonable capped shop quote."""
    dmg = max(0.0, float(damage_pts))
    if dmg < MIN_DAMAGE_REPAIR_PTS:
        return 0.0
    rate = float(cfg.get("repair_cost_per_pct", 2.13))
    min_eur = float(cfg.get("repair_min_eur", 42.5))
    max_eur = float(cfg.get("repair_max_eur", 1020.0))
    raw = round(dmg * rate, 0)
    return round(max(min_eur, min(max_eur, raw)), 2)


def _clean_camera_name(name: str) -> str:
    txt = str(name or "").strip()
    if txt.lower().startswith("blitzer "):
        txt = txt[8:].strip()
    return txt or "Speed Camera"


def is_repair_garage_poi(poi: dict[str, Any]) -> bool:
    """Only the BMW M Test Centre garage offers interactive bodywork repairs."""
    return poi.get("category") == "garage" and "bmw m test" in str(poi.get("name") or "").lower()


def _extract_total_damage(car: dict[str, Any]) -> float:
    dmg = car.get("car_damage")
    if isinstance(dmg, (list, tuple)):
        if len(dmg) >= 5:
            return max(0.0, float(dmg[4]))
        if dmg:
            return max(0.0, sum(float(v) for v in dmg))
    return 0.0


def _empty_live_status() -> dict[str, Any]:
    return {
        "nearby_blitzer": None,
        "pending_blitzer": None,
        "road_limit": None,
        "active_zone": None,
        "fuel_pump": None,
        "est_repair_cost": 0.0,
        "total_damage": 0.0,
    }


class EconomyEngine:
    """Stateful real-time evaluator for Blitzer, gas-station fuel prompts, and BMW M repairs."""

    def __init__(self, db: EifelDatabase) -> None:
        self.db = db
        self._config: dict[str, Any] = db.get_economy_config()
        # Career Edition: returns True for a car that is not yours (dealer test drive, transfer job).
        # Its damage is settled by that job, so a Car Reset in it must not bill you a repair as well.
        self.repair_exempt: Callable[[dict[str, Any]], bool] | None = None
        self._session_key: tuple[str, str] | None = None
        self._grace_until: float = 0.0
        self._disconnected_since: float | None = None

        self._pump_poi_id: int | None = None
        self._pump_station_name: str = ""
        self._pump_last_fuel: float | None = None
        self._pump_liters: float = 0.0
        self._pump_taps: int = 0
        self._pump_last_add_ts: float | None = None
        self._pump_last_tap_ts: float = -1e9
        self._pump_car_model: str = ""
        self._pump_game_clock: str = ""

        self._ref_damage: float | None = None
        self._repair_drop_sec: float = 0.0
        self._repair_drop_last_ts: float | None = None
        self._repair_drive_m: float = 0.0
        self._repair_last_xyz: tuple[float, float] | None = None

        self._last_xyz: tuple[float, float] | None = None
        self._pending_clean_m: float = 0.0
        self._blitzer_cooldowns: dict[int, float] = {}
        self._blitzer_chirp_cooldowns: dict[int, float] = {}
        self._pending_blitzer: dict[str, Any] | None = None
        self._pending_blitzer_last_ts: float | None = None
        self._road_limit_cur: dict[str, Any] | None = None
        self._road_limit_cand: dict[str, Any] | None = None
        self._road_limit_cand_since: float = 0.0
        self.latest_status: dict[str, Any] = _empty_live_status()

    def _clear_repair_pending(self) -> None:
        self._repair_drop_sec = 0.0
        self._repair_drop_last_ts = None
        self._repair_drive_m = 0.0
        self._repair_last_xyz = None

    def _clear_pending_blitzer(self) -> None:
        self._pending_blitzer = None
        self._pending_blitzer_last_ts = None
        self.latest_status["pending_blitzer"] = None

    def has_pending_prompt(self) -> bool:
        return False

    def reload_config(self) -> dict[str, Any]:
        self._config = self.db.get_economy_config()
        if not bool(self._config.get("blitzer_enabled", True)):
            self._clear_pending_blitzer()
        if not bool(self._config.get("auto_fuel_billing", True)):
            self._clear_fuel_pump()
        if not bool(self._config.get("auto_repair_billing", True)):
            self._clear_repair_pending()
        return dict(self._config)

    def _clear_fuel_pump(self) -> None:
        self._pump_poi_id = None
        self._pump_station_name = ""
        self._pump_last_fuel = None
        self._pump_liters = 0.0
        self._pump_taps = 0
        self._pump_last_add_ts = None
        self._pump_last_tap_ts = -1e9
        self._pump_car_model = ""
        self._pump_game_clock = ""
        self.latest_status["fuel_pump"] = None

    def _finalize_fuel_pump(self, fuel_price: float) -> dict[str, Any] | None:
        liters = round(self._pump_liters, 2)
        taps = self._pump_taps
        station = self._pump_station_name or "Gas Station"
        car_model = self._pump_car_model
        game_clock = self._pump_game_clock
        last_fuel = self._pump_last_fuel
        poi_id = self._pump_poi_id

        self._pump_liters = 0.0
        self._pump_taps = 0
        self._pump_last_add_ts = None
        self._pump_last_tap_ts = -1e9
        self._pump_last_fuel = last_fuel
        self._pump_poi_id = poi_id
        self.latest_status["fuel_pump"] = None

        if liters < FUEL_PUMP_MIN_BILL_L:
            return None
        cost = round(liters * fuel_price, 2)
        tap_note = ""
        if taps >= 1 and 0.45 <= (liters / taps) <= 1.25:
            tap_note = f" ({taps}×)"
        tx = self.db.record_transaction(
            kind="fuel",
            category="fuel",
            amount=-cost,
            title=f"Fuel · {station}",
            detail=f"+{liters:.1f} L{tap_note} @ €{fuel_price:.2f}/L",
            car_model=car_model,
            game_clock=game_clock,
            fuel_liters=liters,
        )
        return {
            "kind": "fuel",
            "amount": -cost,
            "liters": liters,
            "taps": taps,
            "title": f"Fuel Paid · -€{cost:.2f}",
            "message": f"{station} (+{liters:.1f} L{tap_note})",
            "icon": "⛽",
            "variant": "default",
            "transaction": tx,
        }

    def reset_tracking(self, *, clear_cooldowns: bool = False) -> None:
        self._session_key = None
        self._grace_until = 0.0
        self._clear_fuel_pump()
        self._clear_pending_blitzer()
        self._ref_damage = None
        self._clear_repair_pending()
        self._last_xyz = None
        self._pending_clean_m = 0.0
        self._road_limit_cur = None
        self._road_limit_cand = None
        self._road_limit_cand_since = 0.0
        if clear_cooldowns:
            self._blitzer_cooldowns.clear()
        self.latest_status = _empty_live_status()

    def _begin_session(
        self,
        key: tuple[str, str],
        x: float,
        z: float,
        now: float,
    ) -> None:
        self._session_key = key
        self._grace_until = now + SPAWN_GRACE_SEC
        self._clear_fuel_pump()
        self._clear_pending_blitzer()
        self._ref_damage = None
        self._clear_repair_pending()
        self._last_xyz = (x, z) if (abs(x) > 1e-2 or abs(z) > 1e-2) else None
        self._pending_clean_m = 0.0
        self._road_limit_cur = None
        self._road_limit_cand = None
        self._road_limit_cand_since = 0.0

    @staticmethod
    def _nearest_poi(
        pois: list[dict[str, Any]], x: float, z: float, category: str, max_dist_m: float
    ) -> tuple[dict[str, Any], float] | None:
        best: tuple[dict[str, Any], float] | None = None
        for poi in pois:
            if poi.get("category") != category:
                continue
            d = math.hypot(x - float(poi["x"]), z - float(poi["z"]))
            if d <= max_dist_m and (best is None or d < best[1]):
                best = (poi, d)
        return best

    def update(
        self,
        telemetry: dict[str, Any],
        pois: list[dict[str, Any]],
        *,
        suppress_blitzer: bool = False,
        road_limit_lookup: Callable[[float, float], dict[str, Any]] | None = None,
        now: float | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        ts = time.monotonic() if now is None else float(now)
        cfg = self._config
        fuel_price = float(cfg.get("fuel_price_per_l", 1.89))

        connected = bool(telemetry.get("connected"))
        status_code = int(telemetry.get("status_code", 0))
        car = telemetry.get("car") or {}

        if not connected:
            events: list[dict[str, Any]] = []
            if self._disconnected_since is None:
                self._disconnected_since = ts
            elif (ts - self._disconnected_since) >= DISCONNECT_RESET_SEC:
                had_offer = self.has_pending_prompt()
                self.reset_tracking(clear_cooldowns=False)
                if had_offer:
                    events.append({"kind": "service_offer_dismissed"})
            self._pump_last_add_ts = None
            self._pending_blitzer_last_ts = None
            self._clear_repair_pending()
            return events, dict(self.latest_status)

        self._disconnected_since = None

        # Strict Eifel Free Roam + LIVE gate (ignores main menu, replays, other modes, and PAUSE zeroing)
        if status_code != 2 or not car or not is_eifel_free_roam(telemetry):
            self._pump_last_add_ts = None
            self._pending_blitzer_last_ts = None
            self._clear_repair_pending()
            mode_str = str((telemetry.get("game") or {}).get("mode") or "").strip().lower().replace("_", "").replace("-", "").replace(" ", "")
            if status_code == 0 or (mode_str and "freeroam" not in mode_str):
                if self._session_key is not None:
                    self.reset_tracking(clear_cooldowns=False)
            return [], dict(self.latest_status)

        driver = telemetry.get("driver") or {}
        game = telemetry.get("game") or {}
        clock = telemetry.get("clock") or {}
        car_model = str(driver.get("car_model") or "").strip()
        track = str(game.get("track") or "Eifel").strip()
        game_clock = str(clock.get("formatted") or "")

        x = float(car.get("x", 0.0))
        z = float(car.get("z", 0.0))
        speed_kmh = float(car.get("speed_kmh", 0.0))
        fuel = float(car.get("fuel", 0.0))
        max_fuel = float(car.get("max_fuel", 0.0))
        damage = _extract_total_damage(car)

        if abs(x) < 1e-2 and abs(z) < 1e-2:
            return [], dict(self.latest_status)

        # Wait until car_model is populated before establishing baselines
        if not car_model:
            return [], dict(self.latest_status)

        events: list[dict[str, Any]] = []
        key = (car_model, track)
        if self._session_key != key:
            had_offer = self.has_pending_prompt()
            self._begin_session(key, x, z, ts)
            if had_offer:
                events.append({"kind": "service_offer_dismissed"})

        in_grace = ts < self._grace_until

        # Keep clean baseline during initial spawn grace window
        fuel_plausible = fuel > 0.0 and (max_fuel <= 0.0 or fuel <= max_fuel * 1.05)
        if in_grace:
            if fuel_plausible:
                self._pump_last_fuel = fuel
            self._ref_damage = damage
            self._last_xyz = (x, z)
            self._pump_last_add_ts = None
            self._clear_repair_pending()

        # --- Proximity scans: nearest Blitzer warning & parked service zone ---
        nearby_blitzer: dict[str, Any] | None = None
        best_cam_dist = BLITZER_WARN_RADIUS_M + 1.0
        village_poi_limit: tuple[int, str, float] | None = None
        active_zone: dict[str, Any] | None = None
        best_zone_dist = 1e9
        inside_fuel_poi: dict[str, Any] | None = None
        best_fuel_dist = 1e9
        # Speeding tickets, fuel billing, and repairs are strictly enforced on public roads;
        # suppress all speed-camera proximity warnings, sounds, and tickets while on the circuit.
        blitzer_enabled = not suppress_blitzer
        if suppress_blitzer and self._pending_blitzer is not None:
            self._clear_pending_blitzer()
        fuel_enabled = True
        repair_enabled = not (self.repair_exempt is not None and self.repair_exempt(telemetry))
        cooldown_sec = float(cfg.get("blitzer_cooldown_sec", 45.0))
        grace_sec = max(0.0, float(cfg.get("blitzer_grace_sec", DEFAULT_BLITZER_GRACE_SEC)))

        for poi in pois:
            cat = poi.get("category")
            px = float(poi["x"])
            pz = float(poi["z"])
            radius = float(poi.get("radius_m") or 30.0)
            dist = math.hypot(x - px, z - pz)

            if cat == "blitzer" and blitzer_enabled:
                raw_lim = poi.get("speed_limit_kmh")
                if raw_lim is None:
                    continue
                limit = int(raw_lim)
                poi_id = int(poi["id"])
                last_hit = self._blitzer_cooldowns.get(poi_id, -1e9)
                on_cooldown = (ts - last_hit) < cooldown_sec

                if dist <= BLITZER_WARN_RADIUS_M and dist < best_cam_dist:
                    best_cam_dist = dist
                    nearby_blitzer = {
                        "id": poi_id,
                        "name": str(poi["name"]),
                        "clean_name": _clean_camera_name(str(poi["name"])),
                        "distance_m": int(round(dist)),
                        "speed_limit_kmh": limit,
                        "over_limit": speed_kmh > limit,
                        "on_cooldown": on_cooldown,
                    }

                if not in_grace and not on_cooldown and self._pending_blitzer is None:
                    if dist <= BLITZER_WARN_RADIUS_M and dist > radius and compute_blitzer_penalty(speed_kmh, limit) is not None:
                        last_chirp = self._blitzer_chirp_cooldowns.get(poi_id, -1e9)
                        if (ts - last_chirp) >= BLITZER_APPROACH_CHIRP_COOLDOWN_SEC:
                            self._blitzer_chirp_cooldowns[poi_id] = ts
                            events.append(
                                {
                                    "kind": "blitzer_approach",
                                    "camera_name": str(poi["name"]),
                                    "distance_m": int(round(dist)),
                                    "speed_limit_kmh": limit,
                                }
                            )
                    elif dist <= radius:
                        penalty = compute_blitzer_penalty(speed_kmh, limit)
                        if penalty is not None:
                            if grace_sec <= 0.0:
                                self._blitzer_cooldowns[poi_id] = ts
                                events.append(
                                    self._issue_blitzer_ticket(
                                        poi_id=poi_id,
                                        camera_name=str(poi["name"]),
                                        penalty=penalty,
                                        car_model=car_model,
                                        x=x,
                                        z=z,
                                        game_clock=game_clock,
                                    )
                                )
                                if nearby_blitzer and nearby_blitzer["id"] == poi_id:
                                    nearby_blitzer["on_cooldown"] = True
                            else:
                                self._pending_blitzer = {
                                    "poi_id": poi_id,
                                    "camera_name": str(poi["name"]),
                                    "speed_limit_kmh": limit,
                                    "entry_speed_kmh": round(speed_kmh, 1),
                                    "min_speed_kmh": round(speed_kmh, 1),
                                    "remaining_sec": grace_sec,
                                    "total_sec": grace_sec,
                                    "x": x,
                                    "z": z,
                                }
                                self._pending_blitzer_last_ts = ts
                                self._blitzer_chirp_cooldowns[poi_id] = ts
                                events.append(
                                    {
                                        "kind": "blitzer_warning",
                                        "title": f"SLOW DOWN · {limit} km/h",
                                        "message": f"{_clean_camera_name(poi['name'])} — {grace_sec:.0f}s to brake before ticket!",
                                        "icon": "⚠",
                                        "variant": "warn",
                                        "speed_limit_kmh": limit,
                                        "remaining_sec": grace_sec,
                                    }
                                )

            elif cat == "village":
                raw_vlim = poi.get("speed_limit_kmh")
                if raw_vlim is not None and dist <= radius:
                    if village_poi_limit is None or dist < village_poi_limit[2]:
                        village_poi_limit = (int(raw_vlim), str(poi["name"]), dist)

            elif cat in ("fuel", "garage"):
                eff_r = max(radius, FUEL_PUMP_MIN_RADIUS_M) if cat == "fuel" else radius
                if cat == "fuel" and dist <= eff_r and dist < best_fuel_dist:
                    best_fuel_dist = dist
                    inside_fuel_poi = poi
                if speed_kmh < FUEL_PUMP_MAX_SPEED_KMH and dist <= eff_r and dist < best_zone_dist:
                    if cat == "fuel" or speed_kmh < PARKED_SPEED_KMH:
                        best_zone_dist = dist
                        active_zone = {
                            "id": int(poi["id"]),
                            "name": str(poi["name"]),
                            "category": str(cat),
                        }

        fuel_pump: dict[str, Any] | None = None
        pending_blitzer_out: dict[str, Any] | None = None

        # Evaluate active Blitzer braking grace window (rewards slowing down)
        if not in_grace and blitzer_enabled and self._pending_blitzer is not None:
            pb = self._pending_blitzer
            limit = int(pb["speed_limit_kmh"])
            if speed_kmh < float(pb["min_speed_kmh"]):
                pb["min_speed_kmh"] = round(speed_kmh, 1)
            if self._pending_blitzer_last_ts is not None:
                dt_pb = max(0.0, min(0.5, ts - self._pending_blitzer_last_ts))
                pb["remaining_sec"] = max(0.0, float(pb["remaining_sec"]) - dt_pb)
            self._pending_blitzer_last_ts = ts

            if compute_blitzer_penalty(float(pb["min_speed_kmh"]), limit) is None:
                self._blitzer_cooldowns[int(pb["poi_id"])] = ts
                cam_name = str(pb["camera_name"])
                self._clear_pending_blitzer()
                events.append(
                    {
                        "kind": "blitzer_cleared",
                        "title": "Speed Cleared",
                        "message": f"{_clean_camera_name(cam_name)} — slowed in time (€0)",
                        "icon": "✓",
                        "variant": "clear",
                    }
                )
            elif float(pb["remaining_sec"]) <= 0.0:
                poi_id = int(pb["poi_id"])
                cam_name = str(pb["camera_name"])
                judged_speed = float(pb["min_speed_kmh"])
                penalty = compute_blitzer_penalty(judged_speed, limit)
                self._blitzer_cooldowns[poi_id] = ts
                bx, bz = float(pb["x"]), float(pb["z"])
                self._clear_pending_blitzer()
                if penalty is not None:
                    events.append(
                        self._issue_blitzer_ticket(
                            poi_id=poi_id,
                            camera_name=cam_name,
                            penalty=penalty,
                            car_model=car_model,
                            x=bx,
                            z=bz,
                            game_clock=game_clock,
                        )
                    )
                    if nearby_blitzer and nearby_blitzer["id"] == poi_id:
                        nearby_blitzer["on_cooldown"] = True
            else:
                pending_blitzer_out = {
                    "poi_id": int(pb["poi_id"]),
                    "camera_name": str(pb["camera_name"]),
                    "clean_name": _clean_camera_name(str(pb["camera_name"])),
                    "speed_limit_kmh": limit,
                    "remaining_sec": round(float(pb["remaining_sec"]), 1),
                    "total_sec": float(pb["total_sec"]),
                    "min_speed_kmh": round(float(pb["min_speed_kmh"]), 0),
                }

        if not in_grace:
            # --- Station-scoped live fuel pump metering (tracks real ACE INTERACT refills) ---
            at_pump = fuel_enabled and inside_fuel_poi is not None and speed_kmh < FUEL_PUMP_MAX_SPEED_KMH
            if at_pump:
                assert inside_fuel_poi is not None
                f_id = int(inside_fuel_poi["id"])
                f_name = str(inside_fuel_poi["name"])
                if self._pump_poi_id != f_id:
                    if self._pump_liters > 0.0:
                        paid = self._finalize_fuel_pump(fuel_price)
                        if paid is not None:
                            events.append(paid)
                    self._pump_poi_id = f_id
                    self._pump_station_name = f_name
                    self._pump_last_fuel = fuel if fuel_plausible else None
                else:
                    self._pump_station_name = f_name

                if fuel_plausible:
                    if self._pump_last_fuel is None:
                        self._pump_last_fuel = fuel
                    else:
                        step = fuel - self._pump_last_fuel
                        if FUEL_PUMP_MIN_STEP_L <= step <= FUEL_PUMP_MAX_TICK_JUMP_L:
                            self._pump_liters += step
                            self._pump_last_fuel = fuel
                            self._pump_last_add_ts = ts
                            self._pump_car_model = car_model
                            self._pump_game_clock = game_clock
                            if step >= FUEL_PUMP_TAP_MIN_L and (ts - self._pump_last_tap_ts) >= FUEL_PUMP_TAP_GAP_SEC:
                                self._pump_taps += 1
                                self._pump_last_tap_ts = ts
                        elif step > FUEL_PUMP_MAX_TICK_JUMP_L:
                            # Instant leap (e.g. car respawn inside station) — resync without billing
                            self._pump_last_fuel = fuel
                        elif step < 0.0:
                            # Normal idle fuel consumption
                            self._pump_last_fuel = fuel

                if self._pump_liters > 0.0:
                    if self._pump_last_add_ts is None:
                        # Returned from pause mid-fill — restart quiet settle timer cleanly
                        self._pump_last_add_ts = ts
                    if (ts - self._pump_last_add_ts) >= FUEL_PUMP_SETTLE_SEC:
                        if fuel_plausible and self._pump_last_fuel is not None:
                            rem = fuel - self._pump_last_fuel
                            if 0.0 < rem < FUEL_PUMP_MIN_STEP_L:
                                self._pump_liters += rem
                                self._pump_last_fuel = fuel
                        paid = self._finalize_fuel_pump(fuel_price)
                        if paid is not None:
                            events.append(paid)
                    else:
                        liters_r = round(self._pump_liters, 1)
                        fuel_pump = {
                            "poi_id": f_id,
                            "station_name": f_name,
                            "liters": liters_r,
                            "taps": self._pump_taps,
                            "price_per_l": round(fuel_price, 2),
                            "cost_eur": round(round(self._pump_liters, 2) * fuel_price, 2),
                        }
            else:
                if self._pump_liters > 0.0:
                    paid = self._finalize_fuel_pump(fuel_price)
                    if paid is not None:
                        events.append(paid)
                self._clear_fuel_pump()

            # --- Car Reset / Garage repair billing ---
            # Ignore frames where ACE's physics channel is paused/frozen and require
            # both sustained damage reduction (0.8 s of active ticks) AND pulling away
            # (>= 3 m driven at >= 5 km/h) so merely pressing Esc or opening a menu
            # outside/inside a garage can never trigger repeated phantom charges.
            physics_ok = telemetry.get("physics_valid", True) is not False
            if not physics_ok:
                self._clear_repair_pending()
            elif not repair_enabled and self._ref_damage is not None and damage <= self._ref_damage:
                self._ref_damage = damage  # repaired in a car that is not yours: no bill, new baseline
                self._clear_repair_pending()
            elif self._ref_damage is None or damage > self._ref_damage:
                if repair_enabled and self._ref_damage is not None and (damage - self._ref_damage) >= HEAVY_WRECK_SPIKE_PTS:
                    events.append(
                        {
                            "kind": "heavy_wreck",
                            "delta_dmg": round(damage - self._ref_damage, 1),
                        }
                    )
                self._ref_damage = damage
                self._clear_repair_pending()
            elif (self._ref_damage - damage) >= MIN_DAMAGE_REPAIR_PTS:
                if self._repair_drop_last_ts is not None:
                    dt_rep = max(0.0, min(0.5, ts - self._repair_drop_last_ts))
                    self._repair_drop_sec += dt_rep
                self._repair_drop_last_ts = ts
                if self._repair_last_xyz is not None and speed_kmh >= REPAIR_CONFIRM_SPEED_KMH:
                    r_step = math.hypot(x - self._repair_last_xyz[0], z - self._repair_last_xyz[1])
                    if REPAIR_STEP_MIN_M <= r_step <= REPAIR_STEP_MAX_M:
                        self._repair_drive_m += r_step
                self._repair_last_xyz = (x, z)
                if self._repair_drop_sec >= REPAIR_DROP_HOLD_SEC and self._repair_drive_m >= REPAIR_CONFIRM_DRIVE_M:
                    repaired = round(self._ref_damage - damage, 1)
                    self._ref_damage = damage
                    self._clear_repair_pending()
                    near_garage = self._nearest_poi(pois, x, z, "garage", REPAIR_NEAR_GARAGE_M)
                    if near_garage is not None:
                        shop = str(near_garage[0]["name"])
                        method = "Garage"
                    else:
                        shop = "Roadside Reset"
                        method = "Car Reset"
                    cost_r = compute_repair_cost(repaired, cfg)
                    tx = self.db.record_transaction(
                        kind="repair",
                        category="repair",
                        amount=-cost_r,
                        title=f"Repair · {shop}",
                        detail=f"-{repaired:.0f} dmg ({method})",
                        car_model=car_model,
                        game_clock=game_clock,
                    )
                    events.append(
                        {
                            "kind": "repair",
                            "method": method,
                            "amount": -cost_r,
                            "title": f"Repair Paid · -€{cost_r:.0f}",
                            "message": f"{shop} (-{repaired:.0f} dmg)",
                            "icon": "🔧",
                            "variant": "default",
                            "transaction": tx,
                        }
                    )
            else:
                self._clear_repair_pending()

            # --- Clean distance accumulator ---
            if self._last_xyz is not None:
                step = math.hypot(x - self._last_xyz[0], z - self._last_xyz[1])
                if 0.5 <= step <= 80.0:
                    self._pending_clean_m += step
                    if self._pending_clean_m >= CLEAN_KM_FLUSH * 1000.0:
                        self.db.add_clean_km(self._pending_clean_m / 1000.0)
                        self._pending_clean_m = 0.0
            self._last_xyz = (x, z)

        # Resolve live German StVO road speed limit (instant for cameras/track/POI zones;
        # 1.1 s anti-flicker hold for ambient village <-> highway boundary crossings).
        road_limit_out = self._resolve_road_limit(
            x=x,
            z=z,
            ts=ts,
            suppress_blitzer=suppress_blitzer,
            pending_blitzer=pending_blitzer_out,
            nearby_blitzer=nearby_blitzer,
            village_poi_limit=village_poi_limit,
            road_limit_lookup=road_limit_lookup,
        )

        self.latest_status = {
            "nearby_blitzer": nearby_blitzer,
            "pending_blitzer": pending_blitzer_out,
            "road_limit": road_limit_out,
            "active_zone": active_zone,
            "fuel_pump": fuel_pump,
            "est_repair_cost": compute_repair_cost(damage, cfg),
            "total_damage": round(damage, 1),
        }
        return events, dict(self.latest_status)

    def _resolve_road_limit(
        self,
        *,
        x: float,
        z: float,
        ts: float,
        suppress_blitzer: bool,
        pending_blitzer: dict[str, Any] | None,
        nearby_blitzer: dict[str, Any] | None,
        village_poi_limit: tuple[int, str, float] | None,
        road_limit_lookup: Callable[[float, float], dict[str, Any]] | None,
    ) -> dict[str, Any]:
        instant: dict[str, Any] | None = None
        if pending_blitzer is not None:
            instant = {
                "limit_kmh": int(pending_blitzer["speed_limit_kmh"]),
                "unrestricted": False,
                "source": "camera_grace",
                "zone_name": str(pending_blitzer.get("clean_name") or _clean_camera_name(pending_blitzer["camera_name"])),
            }
        elif suppress_blitzer:
            instant = {
                "limit_kmh": None,
                "unrestricted": True,
                "source": "track",
                "zone_name": "Nordschleife",
            }
        elif nearby_blitzer is not None:
            instant = {
                "limit_kmh": int(nearby_blitzer["speed_limit_kmh"]),
                "unrestricted": False,
                "source": "camera",
                "zone_name": str(nearby_blitzer.get("clean_name") or _clean_camera_name(nearby_blitzer["name"])),
            }
        elif village_poi_limit is not None:
            instant = {
                "limit_kmh": int(village_poi_limit[0]),
                "unrestricted": False,
                "source": "village_poi",
                "zone_name": str(village_poi_limit[1]),
            }

        if instant is not None:
            self._road_limit_cur = instant
            self._road_limit_cand = None
            return dict(instant)

        raw = road_limit_lookup(x, z) if callable(road_limit_lookup) else _fallback_road_limit(x, z)
        cur = self._road_limit_cur
        if cur is None or cur.get("source") in ("camera_grace", "track", "camera", "village_poi"):
            self._road_limit_cur = dict(raw)
            self._road_limit_cand = None
            return dict(raw)

        if cur.get("limit_kmh") == raw.get("limit_kmh") and cur.get("unrestricted") == raw.get("unrestricted"):
            self._road_limit_cur = dict(raw)
            self._road_limit_cand = None
            return dict(raw)

        cand = self._road_limit_cand
        if cand is None or cand.get("limit_kmh") != raw.get("limit_kmh"):
            self._road_limit_cand = dict(raw)
            self._road_limit_cand_since = ts
            return dict(cur)

        if (ts - self._road_limit_cand_since) >= ROAD_LIMIT_HOLD_SEC:
            self._road_limit_cur = dict(raw)
            self._road_limit_cand = None
            return dict(raw)

        return dict(cur)

    def _issue_blitzer_ticket(
        self,
        *,
        poi_id: int,
        camera_name: str,
        penalty: dict[str, Any],
        car_model: str,
        x: float,
        z: float,
        game_clock: str,
    ) -> dict[str, Any]:
        limit = int(penalty["speed_limit_kmh"])
        ratio_tag = f"{penalty['speed_ratio']:.1f}× limit" if penalty["speed_ratio"] >= 2.0 else ""
        rec = self.db.record_ticket(
            poi_id=poi_id,
            camera_name=camera_name,
            speed_kmh=penalty["speed_kmh"],
            effective_speed_kmh=penalty["effective_speed_kmh"],
            speed_limit_kmh=limit,
            over_kmh=penalty["over_kmh"],
            fine_eur=penalty["fine_eur"],
            points=penalty["points"],
            car_model=car_model,
            x=x,
            z=z,
            game_clock=game_clock,
            detail_suffix=ratio_tag,
        )
        clean_cam = _clean_camera_name(camera_name)
        return {
            "kind": "blitzer",
            "amount": -penalty["fine_eur"],
            "title": f"TICKET · -€{penalty['fine_eur']:.0f}",
            "message": (
                f"{clean_cam} — {penalty['effective_speed_kmh']:.0f} in "
                f"{limit} km/h (+{penalty['over_kmh']:.0f}"
                + (f", {penalty['speed_ratio']:.1f}×" if penalty["speed_ratio"] >= 2.0 else "")
                + ")"
                + (f" · +{penalty['points']} pt" + ("s" if penalty["points"] > 1 else "") if penalty["points"] else "")
            ),
            "icon": "⚡",
            "variant": "blitzer",
            "ticket": rec["ticket"],
            "transaction": rec["transaction"],
        }

    def trigger_test_blitzer(self, telemetry: dict[str, Any]) -> dict[str, Any]:
        """Fire a synthetic Nürburg 50 km/h speeding ticket for diagnostics."""
        driver = telemetry.get("driver") or {}
        car = telemetry.get("car") or {}
        clock = telemetry.get("clock") or {}
        penalty = compute_blitzer_penalty(82.0, 50)
        assert penalty is not None
        rec = self.db.record_ticket(
            poi_id=None,
            camera_name="Nürburg Ort",
            speed_kmh=penalty["speed_kmh"],
            effective_speed_kmh=penalty["effective_speed_kmh"],
            speed_limit_kmh=penalty["speed_limit_kmh"],
            over_kmh=penalty["over_kmh"],
            fine_eur=penalty["fine_eur"],
            points=penalty["points"],
            car_model=str(driver.get("car_model") or "Test Vehicle"),
            x=float(car.get("x", 0.0)),
            z=float(car.get("z", 0.0)),
            game_clock=str(clock.get("formatted") or "--:--:--"),
            detail_suffix="TEST",
        )
        return {
            "kind": "blitzer",
            "amount": -penalty["fine_eur"],
            "title": f"TICKET · -€{penalty['fine_eur']:.0f}",
            "message": "Nürburg Ort — 79 in 50 km/h (+29) · +1 pt · TEST",
            "icon": "⚡",
            "variant": "blitzer",
            "ticket": rec["ticket"],
            "transaction": rec["transaction"],
        }
