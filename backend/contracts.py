"""
EifelRP — Phase 3 Courier & Road-Trip Contract Engine
=======================================================
Generates randomized point-to-point courier offers between drivable Eifel POIs,
priced directly from offline A* road distance (`EifelRoadRouter`). Tracks
live pickup & drop-off parking dwell, optional Express time bonus, and clean
driving bonus (0 Blitzer tickets and < 5.0 new body damage during the haul),
crediting payouts into EifelBank on completion.

Strictly external and read-only — active contract state is persisted in SQLite
(`meta.active_contract`) and completed runs are logged to `contract_history`.
"""

from __future__ import annotations

import json
import math
import random
import time
from typing import Any
import uuid

from backend.database import EifelDatabase
from backend.nordschleife import (
    BTG_GATES,
    LAP_MAX_NEW_DAMAGE,
    LAP_MAX_TOTAL_DAMAGE,
    NORDSCHLEIFE_BTG_KM,
    TOTAL_BTG_GATES,
    format_lap_time,
    get_touristenfahrten_stop,
)
from backend.router import EifelRoadRouter
from backend.telemetry import is_eifel_free_roam

ELIGIBLE_CATEGORIES = {"delivery", "garage", "fuel", "landmark", "custom"}
EXCLUDED_NAME_TOKENS = ("burgruine",)  # Pedestrian castle hilltop off public road

MAX_ROAD_SNAP_M = 55.0
MIN_STRAIGHT_M = 350.0
MIN_ROAD_M = 500.0
DEFAULT_OFFER_COUNT = 4

STOP_MIN_RADIUS_M = 75.0
STOP_MAX_SPEED_KMH = 15.0
STOP_DWELL_SEC = 1.2
CLEAN_DAMAGE_LIMIT = 5.0
CLEAN_STREAK_MAX = 5
CLEAN_STREAK_STEP_PCT = 5  # +5% on base pay per clean job/ride streak (max +25%)
EXPRESS_AVG_KMH = 68.0
DEFAULT_RIDE_OFFER_COUNT = 3
ABANDONED_META_KEY = "abandoned_guests"
RIDE_REFRESH_COOLDOWN_SEC = 1200.0  # 20 minutes of live in-game time
DEFAULT_TAXI_OFFER_COUNT = 2
TAXI_REFRESH_COOLDOWN_SEC = 1200.0  # 20 minutes of live in-game time
VIP_AVG_KMH = 62.0
RIDE_LAUNCH_GRACE_SEC = 1.0
RIDE_FEEDBACK_COOLDOWN_SEC = 10.0
RIDE_DAMAGE_STEP_PTS = 2.0
OFF_TRACK_MIN_SPEED_KMH = 12.0
OFF_TRACK_COOLDOWN_SEC = 18.0
OFF_ROAD_DIST_M = 28.0
OFF_ROAD_STOP_BUFFER_M = 65.0
OFF_ROAD_HOLD_SEC = 1.6
WRONG_WAY_CHECK_INTERVAL_SEC = 1.5
WRONG_WAY_GROW_M = 220.0
TAXI_OFF_TRACK_DIST_M = 20.0
TAXI_OFF_TRACK_HOLD_SEC = 1.2
TAXI_WRONG_WAY_GROW_M = 280.0

_RIDE_ON_CIRCUIT_CUES = (
    "Whoa — this is the Nordschleife! This isn't the right way!",
    "Wait, I booked a ride across town — not a track lap!",
)
_RIDE_OFF_ROAD_CUES = (
    "Hey, this isn't a road! Get us back on the asphalt.",
    "Uh… this isn't the right way — we're off the road!",
    "Whoa, we're off the road — turn back!",
)
_RIDE_WRONG_WAY_CUES = (
    "This isn't the right way!",
    "Wait — I think we missed our turn!",
    "Hey, we're heading away from my drop-off!",
    "Are you sure about this route? That's the wrong way.",
)
_TAXI_OFF_TRACK_CUES = (
    "Whoa — we're off the track! Bring it back on the asphalt!",
    "That's not the racing line — get back on track!",
    "Hey, stay on the circuit!",
)
_TAXI_WRONG_WAY_CUES = (
    "Wait — this isn't the right way around the Ring!",
    "Hey, you're going the wrong way!",
)
_TAXI_MISSED_ENTRY_CUES = (
    "This isn't the right way — the Nordschleife entrance is back there!",
    "Where are we going? Head through the Touristenfahrten gates!",
)

RING_TAXI_STYLES: dict[str, dict[str, Any]] = {
    "tourist": {
        "key": "tourist",
        "label": "Tourist Co-Drive",
        "meter_label": "Experience",
        "base_eur": 1950.0,
        "tip_max_eur": 680.0,
        "time_bonus_eur": 0.0,
        "target_sec": None,
        "start_sat": 82.0,
        "g_target": 0.48,
        "spd_target": 100.0,
        "gain_base": 3.4,
        "damage_pen": 14.0,
        "max_new_damage": 100.0,
        "max_off_tracks": None,
        "off_track_pen": 6.0,
        "off_track_hold_sec": TAXI_OFF_TRACK_HOLD_SEC,
        "brief": "Clean, spirited Bridge-to-Gantry lap. No wrecks or resets.",
        "riders": [
            ("Oliver H.", "First-Time Visitor", "Been dreaming of a Nordschleife lap for years!"),
            ("Claire D.", "Travel Writer", "Give me the full Green Hell experience cleanly."),
            ("Henrik S.", "Motorsport Fan", "Fast through the flow — just bring us back in one piece!"),
        ],
    },
    "hotlap": {
        "key": "hotlap",
        "label": "Trackday Hotlap",
        "meter_label": "Thrill",
        "base_eur": 2180.0,
        "tip_max_eur": 820.0,
        "time_bonus_eur": 0.0,
        "target_sec": None,
        "start_sat": 62.0,
        "g_target": 0.62,
        "spd_target": 135.0,
        "gain_base": 4.2,
        "damage_pen": 12.0,
        "max_new_damage": 100.0,
        "max_off_tracks": None,
        "off_track_pen": 6.0,
        "off_track_hold_sec": TAXI_OFF_TRACK_HOLD_SEC,
        "brief": "Attack the kerbs & keep momentum high for full thrill tip.",
        "riders": [
            ("Marco B.", "Club Racer", "Show me the braking points at Schwedenkreuz & Bergwerk!"),
            ("Tessa K.", "Driving Enthusiast", "Don't hold back through Fuchsröhre!"),
            ("Daniel W.", "Track Photographer", "Full commitment — I want to feel the Karussell compression."),
        ],
    },
    "pro": {
        "key": "pro",
        "label": "VIP Pro Lap",
        "meter_label": "Thrill",
        "base_eur": 2400.0,
        "tip_max_eur": 750.0,
        "time_bonus_eur": 450.0,
        "target_sec": 510,  # 8:30 BTG pace bonus
        "start_sat": 65.0,
        "g_target": 0.68,
        "spd_target": 145.0,
        "gain_base": 4.5,
        "damage_pen": 24.0,
        "max_new_damage": 40.0,
        "max_off_tracks": 2,
        "off_track_pen": 18.0,
        "off_track_hold_sec": 0.9,
        "brief": "Strict VIP standards: max 40 dmg & <2 off-tracks. Sub-8:30 earns +€450 bonus.",
        "riders": [
            ("Viktor L.", "Sponsor Executive", "Give me a proper flying lap — sub-8:30 earns a hefty bonus."),
            ("Hannah V.", "Team Investor", "Precision and pace all the way to Döttinger Höhe."),
            ("Stefan M.", "Collector", "Prove you earned that NurbTaxi license!"),
        ],
    },
}


def format_cooldown_mmss(sec: float) -> str:
    rem = max(0, int(math.ceil(float(sec))))
    return f"{rem // 60:02d}:{rem % 60:02d}"

RIDE_STYLES: dict[str, dict[str, Any]] = {
    "chill": {
        "key": "chill",
        "label": "Comfort",
        "meter_label": "Comfort",
        "fare_mult": 1.12,
        "tip_ratio": 0.35,
        "time_ratio": 0.0,
        "start_sat": 100.0,
        "g_limit": 0.68,
        "g_cue": 0.88,
        "g_drain": 14.0,
        "spd_limit": 145.0,
        "spd_cue": 160.0,
        "spd_drain": 0.14,
        "recover_rate": 1.2,
        "damage_pen": 20.0,
        "ticket_pen": 22.0,
        "brief": "Keep turns & braking smooth for max tip.",
        "riders": [
            ("Hannah M.", "Hotel Guest", "No rush — smooth drive please."),
            ("Dr. Klaus B.", "Track Medic", "Carry-on gear in the footwell, easy on the brakes."),
            ("Sofia R.", "Photographer", "Delicate camera lenses onboard — keep it gentle."),
            ("Thomas W.", "Local Host", "Nice relaxed cruise through the Eifel."),
        ],
    },
    "vip": {
        "key": "vip",
        "label": "VIP",
        "meter_label": "Comfort",
        "fare_mult": 1.28,
        "tip_ratio": 0.40,
        "time_ratio": 0.15,
        "start_sat": 100.0,
        "g_limit": 0.58,
        "g_cue": 0.78,
        "g_drain": 16.0,
        "spd_limit": 135.0,
        "spd_cue": 150.0,
        "spd_drain": 0.16,
        "recover_rate": 0.9,
        "damage_pen": 22.0,
        "ticket_pen": 24.0,
        "brief": "Smooth chauffeur pace & arrive on time.",
        "riders": [
            ("Lukas V.", "Team Principal", "Briefing starts soon — brisk, polished driving."),
            ("Elena K.", "VIP Guest", "Executive transfer — keep it composed and punctual."),
            ("Marcus H.", "Race Director", "Need to make the gate without spilling espresso."),
            ("Nadia D.", "Sponsor Lead", "Big tip for a calm, on-time arrival."),
        ],
    },
    "thrill": {
        "key": "thrill",
        "label": "Thrill",
        "meter_label": "Thrill",
        "fare_mult": 1.18,
        "tip_ratio": 0.42,
        "time_ratio": 0.0,
        "start_sat": 62.0,
        "g_limit": None,
        "g_cue": None,
        "g_drain": 0.0,
        "spd_limit": None,
        "spd_cue": None,
        "spd_drain": 0.0,
        "recover_rate": 0.0,
        "damage_pen": 16.0,
        "ticket_pen": 15.0,
        "brief": "Push cleanly through bends to build thrill — no crashes!",
        "riders": [
            ("Jonas P.", "Ring Tourist", "Show me what these Eifel roads feel like!"),
            ("Maya T.", "Car Spotter", "Open it up cleanly — just keep it off the barriers."),
            ("Ben S.", "Sim Racer", "First time riding here in person, don't baby it!"),
            ("Felix G.", "Motorsport Fan", "Carve some corners cleanly for a huge tip."),
        ],
    },
}


def satisfaction_to_stars(satisfaction: float) -> float:
    clamped = max(0.0, min(100.0, float(satisfaction)))
    return round(1.0 + (clamped / 100.0) * 4.0, 1)


def compute_ride_payout(
    road_distance_m: float,
    approach_distance_m: float = 0.0,
    *,
    style: str = "chill",
) -> dict[str, float | int | None]:
    """Price a passenger ride from road distance and rider style."""
    cfg = RIDE_STYLES.get(style, RIDE_STYLES["chill"])
    job_km = max(0.5, float(road_distance_m) / 1000.0)
    approach_km = max(0.0, min(10.0, float(approach_distance_m) / 1000.0))
    raw_base = (190.0 + (job_km * 140.0) + (approach_km * 40.0)) * float(cfg["fare_mult"])
    base_eur = max(240.0, _round10(raw_base))
    tip_max_eur = max(60.0, _round10(base_eur * float(cfg["tip_ratio"])))
    if float(cfg["time_ratio"]) > 0.0:
        time_bonus_eur = max(40.0, _round10(base_eur * float(cfg["time_ratio"])))
        target_sec: int | None = max(75, int(round((job_km * 1000.0) / (VIP_AVG_KMH / 3.6))))
    else:
        time_bonus_eur = 0.0
        target_sec = None
    return {
        "distance_km": round(job_km, 2),
        "approach_km": round(approach_km, 2),
        "base_eur": base_eur,
        "clean_bonus_eur": tip_max_eur,
        "time_bonus_eur": time_bonus_eur,
        "max_eur": base_eur + tip_max_eur + time_bonus_eur,
        "target_sec": target_sec,
    }


def _extract_horiz_g(car: dict[str, Any]) -> float:
    acc = car.get("acc_g")
    if isinstance(acc, (list, tuple)) and len(acc) >= 3:
        gx = float(acc[0])
        gz = float(acc[2])
        if math.isfinite(gx) and math.isfinite(gz):
            return min(4.0, math.hypot(gx, gz))
    return 0.0

CARGO_BY_DEST_CATEGORY: dict[str, list[str]] = {
    "garage": [
        "Carbon Brake Pad Set",
        "Telemetry Wiring Harness",
        "Forged Center-Lock Nuts",
        "Öhlins Damper Valve Kit",
        "Race Brake Fluid Crate",
        "Front Splitter Brackets",
        "Titanium Lug Bolt Case",
    ],
    "delivery": [
        "Hot Paddock Espresso Crate",
        "VIP Hospitality Passes",
        "Race-Team Catering Boxes",
        "Driver Suit Garment Bag",
        "Artisan Bakery Delivery",
        "Signed Team Merch Parcel",
    ],
    "fuel": [
        "10W-60 Motorsport Oil Case",
        "Octane Additive Drums",
        "Digital Tyre Gauge Kit",
        "Station Relay & Fuse Pack",
        "Brake Cleaner Bulk Carton",
    ],
    "landmark": [
        "Marshal Radio Batteries",
        "Timing Transponder Case",
        "Trackside Press Lens Box",
        "Touristenfahrten Wristbands",
        "Steward Briefing Folder",
    ],
    "custom": [
        "Urgent Courier Satchel",
        "Sealed Motorsport Parcel",
        "Spare Key & Logbook Drop",
        "Priority Eifel Dispatch",
    ],
}


def _round10(amount: float) -> float:
    return float(int(round(amount / 10.0)) * 10)


def compute_contract_payout(
    road_distance_m: float,
    approach_distance_m: float = 0.0,
    *,
    express: bool = False,
) -> dict[str, float | int | None]:
    """Price a courier run from true road distance so jobs meaningfully grow bankroll."""
    job_km = max(0.5, float(road_distance_m) / 1000.0)
    approach_km = max(0.0, min(10.0, float(approach_distance_m) / 1000.0))
    base_eur = max(200.0, _round10(180.0 + (job_km * 135.0) + (approach_km * 40.0)))
    clean_bonus_eur = max(40.0, _round10(base_eur * 0.20))
    if express:
        time_bonus_eur = max(40.0, _round10(base_eur * 0.15))
        target_sec: int | None = max(65, int(round((job_km * 1000.0) / (EXPRESS_AVG_KMH / 3.6))))
    else:
        time_bonus_eur = 0.0
        target_sec = None
    return {
        "distance_km": round(job_km, 2),
        "approach_km": round(approach_km, 2),
        "base_eur": base_eur,
        "clean_bonus_eur": clean_bonus_eur,
        "time_bonus_eur": time_bonus_eur,
        "max_eur": base_eur + clean_bonus_eur + time_bonus_eur,
        "target_sec": target_sec,
    }


def _extract_damage(car: dict[str, Any]) -> float:
    dmg = car.get("car_damage")
    if isinstance(dmg, (list, tuple)):
        if len(dmg) >= 5:
            return max(0.0, float(dmg[4]))
        if dmg:
            return max(0.0, sum(float(v) for v in dmg))
    return 0.0


def _poi_stop(poi: dict[str, Any]) -> dict[str, Any]:
    return {
        "poi_id": int(poi["id"]),
        "name": str(poi["name"]),
        "category": str(poi["category"]),
        "x": round(float(poi["x"]), 2),
        "z": round(float(poi["z"]), 2),
        "radius_m": round(float(poi.get("radius_m") or 32.0), 1),
    }


def _classify_tier(distance_m: float) -> str:
    if distance_m < 2600.0:
        return "short"
    if distance_m < 5800.0:
        return "mid"
    return "long"


def cancel_counts_as_failure(active: dict[str, Any] | None) -> bool:
    """True once a guest, cargo or a customer's car is on board (NurbTaxi and test runs have no pickup)."""
    return bool(
        active
        and active.get("stage") == "to_dropoff"
        and str(active.get("job_type") or "courier") not in ("taxi", "test_run")
    )


def build_receipt(
    active: dict[str, Any],
    *,
    base: float,
    time_bonus: float,
    clean_bonus: float,
    total: float,
    streak_bonus: float = 0.0,
    streak_pct: int = 0,
    deduction: float = 0.0,
) -> dict[str, Any]:
    """Split a settled job into the lines of its pay breakdown. Changes no amount.

    `base` is the booked base pay before deductions, car tier and regular guest extra included.
    Each step applies to the result so far, rounded to 10: base pay, regular guest, car tier, streak.
    Lines a job does not have are left out: base + regular + class + time + clean + streak - deduction == total.
    """
    out: dict[str, Any] = {}
    offer = active.get("_offer_backup") or {}
    list_base = float(base)
    mult = float(active.get("payout_mult") or 1.0)
    offer_base = float(offer.get("base_eur") or 0.0)
    if mult > 1.0 and offer_base > 0.0 and not active.get("payout_mult_fixed"):
        out["class_mult"] = round(mult, 2)
        out["class_eur"] = round(list_base - offer_base, 2)
        list_base = offer_base
    pct = int(active.get("guest_bonus_pct") or 0)
    if pct > 0:
        # Base pay is a multiple of 10 before the extra, so this gets it back exactly.
        plain = _round10(list_base * 100.0 / (100 + pct))
        out["regular_pct"] = pct
        out["regular_eur"] = round(list_base - plain, 2)
        list_base = plain
    out["base_eur"] = round(list_base, 2)
    if time_bonus > 0 or float(active.get("time_bonus_eur") or 0.0) > 0:
        out["time_bonus_eur"] = round(time_bonus, 2)
    if clean_bonus > 0 or float(active.get("clean_bonus_eur") or 0.0) > 0:
        out["clean_bonus_eur"] = round(clean_bonus, 2)
    if streak_bonus > 0:
        out["streak_pct"] = int(streak_pct)
        out["streak_eur"] = round(streak_bonus, 2)
    if deduction > 0:
        out["deduction_eur"] = round(deduction, 2)
    out["total_eur"] = round(total, 2)
    return out


def safe_receipt(db: EifelDatabase, active: dict[str, Any], **amounts: Any) -> dict[str, Any] | None:
    """build_receipt for a payout: an error is logged and leaves the breakdown empty, the job is still paid."""
    try:
        return build_receipt(active, **amounts)
    except Exception:
        if db.report_error is not None:
            db.report_error("pay breakdown")
        return None


def cap_payout_mult(active: dict[str, Any], current_mult: float) -> None:
    """Pay the lower car tier multiplier of accepting and arriving. Transfers have a fixed price."""
    have = float(active.get("payout_mult") or 1.0)
    mult = max(1.0, min(have, float(current_mult)))
    if active.get("payout_mult_fixed") or mult >= have:
        return
    offer = active.get("_offer_backup") or {}
    for key in ("base_eur", "clean_bonus_eur", "time_bonus_eur"):
        cur = float(active.get(key) or 0.0)
        if cur > 0.0:  # a bonus already lost stays lost
            active[key] = _round10(float(offer.get(key) or cur / have) * mult)
    active["max_eur"] = active["base_eur"] + active["clean_bonus_eur"] + active["time_bonus_eur"]
    active["payout_mult"] = round(mult, 2)


class ContractEngine:
    """Manages courier job offers, active delivery state, and live completion triggers."""

    def __init__(
        self,
        db: EifelDatabase,
        router: EifelRoadRouter,
        *,
        rng: random.Random | None = None,
    ) -> None:
        self.db = db
        self.router = router
        self._rng = rng or random.Random()
        self.offers: list[dict[str, Any]] = []
        self.ride_offers: list[dict[str, Any]] = list(db.get_cached_ride_offers())
        self.taxi_offers: list[dict[str, Any]] = [
            self._hydrate_taxi_offer(o, sync_payout=True) for o in db.get_cached_taxi_offers()
        ]
        self._ride_refresh_rem_sec: float = float(db.get_ride_refresh_remaining_sec())
        self._taxi_refresh_rem_sec: float = float(db.get_taxi_refresh_remaining_sec())
        self._last_clock_tod: int | None = None
        self._last_clock_adv_ts: float | None = None
        self._last_session_sec: int | None = None
        self._last_cd_persist_ts: float = 0.0
        self.career: Any = None  # special jobs, set by career_jobs.install
        self.active: dict[str, Any] | None = self._sanitize_loaded_active(db.get_active_contract())
        self.latest_live: dict[str, Any] | None = None

        self._dwell_since: float | None = None
        self._last_live_ts: float | None = None
        self._last_haul_damage: float | None = None
        self._ride_dmg_accum: float = 0.0
        self._off_track_sec: float = 0.0
        self._last_offtrack_cue_ts: float = -1e9
        self._off_track_fault_until: float = -1e9
        self._last_road_chk_ts: float = -1e9
        self._cached_off_road: bool = False
        self._last_route_chk_ts: float = -1e9
        self._best_rem_route_m: float | None = None
        self._taxi_gate_idx: int | None = None
        self._taxi_best_gate_dist: float | None = None
        self._taxi_near_entry: bool = False
        self._last_feedback_ts: float = -1e9
        self._thrill_cheered: bool = False
        self._last_persist_ts: float = 0.0
        self._snap_cache: dict[tuple[int, float, float], bool] = {}

    def _reset_nav_cue_state(self) -> None:
        self._off_track_sec = 0.0
        self._last_offtrack_cue_ts = -1e9
        self._off_track_fault_until = -1e9
        self._last_road_chk_ts = -1e9
        self._cached_off_road = False
        self._last_route_chk_ts = -1e9
        self._best_rem_route_m = None
        self._taxi_gate_idx = None
        self._taxi_best_gate_dist = None
        self._taxi_near_entry = False

    @staticmethod
    def _hydrate_taxi_offer(raw: dict[str, Any], *, sync_payout: bool = False) -> dict[str, Any]:
        """Backfill current NurbTaxi style limits (and optionally base payouts) onto cached/restored offers."""
        out = dict(raw)
        style_key = str(out.get("ride_style") or "tourist")
        scfg = RING_TAXI_STYLES.get(style_key)
        if scfg is not None:
            out["max_new_damage"] = float(scfg.get("max_new_damage") or LAP_MAX_NEW_DAMAGE)
            out["max_off_tracks"] = scfg.get("max_off_tracks")
            out["passenger_brief"] = scfg["brief"]
            if sync_payout:
                base_eur = float(scfg["base_eur"])
                tip_max = float(scfg["tip_max_eur"])
                time_bonus = float(scfg["time_bonus_eur"])
                out["base_eur"] = base_eur
                out["clean_bonus_eur"] = tip_max
                out["time_bonus_eur"] = time_bonus
                out["max_eur"] = base_eur + tip_max + time_bonus
        return out

    @staticmethod
    def _sanitize_loaded_active(raw: dict[str, Any] | None) -> dict[str, Any] | None:
        if not isinstance(raw, dict):
            return None
        if raw.get("stage") not in ("to_pickup", "on_lap", "to_dropoff"):
            return None
        if not isinstance(raw.get("pickup"), dict) or not isinstance(raw.get("dropoff"), dict):
            return None
        if raw.get("job_type") == "taxi":
            raw = ContractEngine._hydrate_taxi_offer(raw)
            raw["off_track_count"] = int(raw.get("off_track_count") or 0)
            if raw.get("stage") == "to_pickup":
                raw["stage"] = "on_lap"
        if raw.get("stage") == "on_lap":
            raw = dict(raw)
            raw["lap_started"] = False
        return raw

    @property
    def ride_refresh_remaining_sec(self) -> int:
        return max(0, int(math.ceil(self._ride_refresh_rem_sec)))

    @property
    def taxi_refresh_remaining_sec(self) -> int:
        return max(0, int(math.ceil(self._taxi_refresh_rem_sec)))

    def advance_game_clock(self, telemetry: dict[str, Any], *, now: float | None = None) -> int:
        """Count down the 20-minute passenger ride refresh timer strictly using live in-game time."""
        ts = time.monotonic() if now is None else float(now)
        if not is_eifel_free_roam(telemetry) or int(telemetry.get("status_code", 0)) != 2:
            self._last_clock_tod = None
            self._last_clock_adv_ts = None
            self._last_session_sec = None
            return self.ride_refresh_remaining_sec

        clock = telemetry.get("clock") or {}
        tod: int | None = None
        if "hour" in clock and "minute" in clock and "second" in clock:
            try:
                tod = (int(clock["hour"]) % 24) * 3600 + (int(clock["minute"]) % 60) * 60 + (int(clock["second"]) % 60)
            except (TypeError, ValueError):
                tod = None
        sess: int | None = None
        if "session_sec" in clock:
            try:
                sess = int(clock["session_sec"])
            except (TypeError, ValueError):
                sess = None

        adv_sec = 0.0
        if tod is not None:
            if self._last_clock_tod is None:
                self._last_clock_tod = tod
                self._last_clock_adv_ts = ts
            elif tod != self._last_clock_tod:
                delta = (tod - self._last_clock_tod) % 86400
                self._last_clock_tod = tod
                self._last_clock_adv_ts = ts
                # Reject sudden time-of-day jumps (e.g. restarting Free Roam at a different hour)
                if 0 < delta <= 30:
                    adv_sec = float(delta)
            elif sess is not None and self._last_session_sec is not None:
                # Fallback when ACE Free Roam time-of-day multiplier is frozen at 0x
                if self._last_clock_adv_ts is not None and (ts - self._last_clock_adv_ts) >= 2.5:
                    s_dt = sess - self._last_session_sec
                    if 0 < s_dt <= 10:
                        adv_sec = float(s_dt)
        elif sess is not None and self._last_session_sec is not None:
            s_dt = sess - self._last_session_sec
            if 0 < s_dt <= 10:
                adv_sec = float(s_dt)

        if sess is not None:
            self._last_session_sec = sess

        if adv_sec > 0.0 and self.career is not None:
            self.career.advance_cooldown(adv_sec, ts)
        if adv_sec > 0.0 and (self._ride_refresh_rem_sec > 0.0 or self._taxi_refresh_rem_sec > 0.0):
            ride_just_zero = False
            taxi_just_zero = False
            if self._ride_refresh_rem_sec > 0.0:
                self._ride_refresh_rem_sec = max(0.0, self._ride_refresh_rem_sec - adv_sec)
                ride_just_zero = self._ride_refresh_rem_sec <= 0.0
            if self._taxi_refresh_rem_sec > 0.0:
                self._taxi_refresh_rem_sec = max(0.0, self._taxi_refresh_rem_sec - adv_sec)
                taxi_just_zero = self._taxi_refresh_rem_sec <= 0.0
            if ride_just_zero or taxi_just_zero or (ts - self._last_cd_persist_ts) >= 10.0:
                self._last_cd_persist_ts = ts
                self.db.set_ride_refresh_remaining_sec(self._ride_refresh_rem_sec)
                self.db.set_taxi_refresh_remaining_sec(self._taxi_refresh_rem_sec)
        return self.ride_refresh_remaining_sec

    def _is_eligible_poi(self, poi: dict[str, Any], *, use_road_snap: bool) -> bool:
        cat = str(poi.get("category") or "")
        if cat not in ELIGIBLE_CATEGORIES:
            return False
        lower = str(poi.get("name") or "").lower()
        if any(tok in lower for tok in EXCLUDED_NAME_TOKENS):
            return False
        if use_road_snap:
            key = (int(poi["id"]), round(float(poi["x"]), 1), round(float(poi["z"]), 1))
            ok = self._snap_cache.get(key)
            if ok is None:
                d = self.router.nearest_road_distance(float(poi["x"]), float(poi["z"]), max_dist=MAX_ROAD_SNAP_M + 20.0)
                ok = (d is None) or (d <= MAX_ROAD_SNAP_M)
                self._snap_cache[key] = ok
            return ok
        return True

    def generate_offers(
        self,
        pois: list[dict[str, Any]],
        telemetry: dict[str, Any] | None = None,
        *,
        count: int = DEFAULT_OFFER_COUNT,
    ) -> list[dict[str, Any]]:
        """Build a fresh randomized list of road-routed courier contracts."""
        has_vectors = self.router.vectors_path.is_file()
        eligible = [p for p in pois if self._is_eligible_poi(p, use_road_snap=has_vectors)]
        if len(eligible) < 2:
            self.offers = []
            return []

        car = (telemetry or {}).get("car") if (telemetry or {}).get("connected") else None
        has_car = bool(car) and (abs(float(car.get("x", 0.0))) > 1e-2 or abs(float(car.get("z", 0.0))) > 1e-2)
        cx = float(car["x"]) if has_car and car else 0.0
        cz = float(car["z"]) if has_car and car else 0.0

        raw_pairs: list[tuple[dict[str, Any], dict[str, Any], float]] = []
        for i, a in enumerate(eligible):
            ax, az = float(a["x"]), float(a["z"])
            for j, b in enumerate(eligible):
                if i == j:
                    continue
                straight = math.hypot(float(b["x"]) - ax, float(b["z"]) - az)
                if straight >= MIN_STRAIGHT_M:
                    raw_pairs.append((a, b, straight))

        if not raw_pairs:
            self.offers = []
            return []

        self._rng.shuffle(raw_pairs)
        sample_cap = min(len(raw_pairs), 44)
        buckets: dict[str, list[dict[str, Any]]] = {"short": [], "mid": [], "long": []}

        for a, b, straight in raw_pairs[:sample_cap]:
            if len(buckets["short"]) >= 4 and len(buckets["mid"]) >= 4 and len(buckets["long"]) >= 4:
                break
            if has_vectors:
                res = self.router.route(float(a["x"]), float(a["z"]), float(b["x"]), float(b["z"]))
                if res.get("mode") != "road":
                    continue
                road_m = float(res["distance_m"])
            else:
                road_m = straight * 1.25
            if road_m < MIN_ROAD_M:
                continue
            tier = _classify_tier(road_m)
            approach_m = math.hypot(float(a["x"]) - cx, float(a["z"]) - cz) if has_car else 0.0
            buckets[tier].append(
                {
                    "a": a,
                    "b": b,
                    "road_m": road_m,
                    "approach_m": approach_m,
                    "tier": tier,
                    "routed": has_vectors,
                }
            )

        chosen: list[tuple[dict[str, Any], bool]] = []
        used_pairs: set[tuple[int, int]] = set()
        used_pickups: set[int] = set()

        def pick_from(pool: list[dict[str, Any]], *, prefer_new_pickup: bool = True) -> dict[str, Any] | None:
            for item in pool:
                pid = int(item["a"]["id"])
                did = int(item["b"]["id"])
                if (pid, did) in used_pairs:
                    continue
                if prefer_new_pickup and pid in used_pickups:
                    continue
                used_pairs.add((pid, did))
                used_pickups.add(pid)
                return item
            if prefer_new_pickup:
                return pick_from(pool, prefer_new_pickup=False)
            return None

        # Aim for 1 short hop, 1 mid run, 1 long haul, plus 1 Express bonus contract
        for t_key in ("short", "mid", "long"):
            if len(chosen) >= count:
                break
            hit = pick_from(buckets[t_key])
            if hit is not None:
                chosen.append((hit, False))

        express_pool = buckets["mid"] + buckets["long"] + [x for x in buckets["short"] if x["road_m"] >= 1600.0]
        self._rng.shuffle(express_pool)
        if len(chosen) < count:
            exp_hit = pick_from(express_pool)
            if exp_hit is not None:
                chosen.append((exp_hit, True))

        # Backfill if some distance buckets had no candidates
        all_pool = buckets["short"] + buckets["mid"] + buckets["long"]
        self._rng.shuffle(all_pool)
        while len(chosen) < count:
            hit = pick_from(all_pool)
            if hit is None:
                break
            chosen.append((hit, False))

        used_cargo: set[str] = set()
        offers: list[dict[str, Any]] = []
        for item, is_express in chosen:
            dest_cat = str(item["b"].get("category") or "custom")
            titles = list(CARGO_BY_DEST_CATEGORY.get(dest_cat, CARGO_BY_DEST_CATEGORY["custom"]))
            self._rng.shuffle(titles)
            cargo = next((t for t in titles if t not in used_cargo), titles[0])
            used_cargo.add(cargo)

            pricing = compute_contract_payout(item["road_m"], item["approach_m"], express=is_express)
            tier_label = "express" if is_express else item["tier"]
            offers.append(
                {
                    "id": uuid.uuid4().hex[:10],
                    "job_type": "courier",
                    "cargo": cargo,
                    "tier": tier_label,
                    "pickup": _poi_stop(item["a"]),
                    "dropoff": _poi_stop(item["b"]),
                    "distance_m": int(round(item["road_m"])),
                    "distance_km": pricing["distance_km"],
                    "approach_km": pricing["approach_km"],
                    "has_approach": has_car,
                    "base_eur": pricing["base_eur"],
                    "clean_bonus_eur": pricing["clean_bonus_eur"],
                    "time_bonus_eur": pricing["time_bonus_eur"],
                    "max_eur": pricing["max_eur"],
                    "target_sec": pricing["target_sec"],
                }
            )

        tier_order = {"short": 0, "mid": 1, "long": 2, "express": 3}
        offers.sort(key=lambda o: (tier_order.get(o["tier"], 9), o["distance_m"]))
        self.offers = offers
        return list(self.offers)

    def ensure_offers(self, pois: list[dict[str, Any]], telemetry: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        if not self.offers:
            return self.generate_offers(pois, telemetry)
        return list(self.offers)

    def generate_ride_offers(
        self,
        pois: list[dict[str, Any]],
        telemetry: dict[str, Any] | None = None,
        *,
        count: int = DEFAULT_RIDE_OFFER_COUNT,
    ) -> list[dict[str, Any]]:
        """Build randomized road-routed passenger ride requests (Comfort, VIP, Thrill)."""
        has_vectors = self.router.vectors_path.is_file()
        eligible = [p for p in pois if self._is_eligible_poi(p, use_road_snap=has_vectors)]
        if len(eligible) < 2:
            self.ride_offers = []
            return []

        car = (telemetry or {}).get("car") if (telemetry or {}).get("connected") else None
        has_car = bool(car) and (abs(float(car.get("x", 0.0))) > 1e-2 or abs(float(car.get("z", 0.0))) > 1e-2)
        cx = float(car["x"]) if has_car and car else 0.0
        cz = float(car["z"]) if has_car and car else 0.0

        raw_pairs: list[tuple[dict[str, Any], dict[str, Any], float]] = []
        for i, a in enumerate(eligible):
            ax, az = float(a["x"]), float(a["z"])
            for j, b in enumerate(eligible):
                if i == j:
                    continue
                straight = math.hypot(float(b["x"]) - ax, float(b["z"]) - az)
                if straight >= MIN_STRAIGHT_M:
                    raw_pairs.append((a, b, straight))
        if not raw_pairs:
            self.ride_offers = []
            return []

        self._rng.shuffle(raw_pairs)
        candidates: list[dict[str, Any]] = []
        used_pickups: set[int] = set()
        for a, b, straight in raw_pairs[:40]:
            if len(candidates) >= max(count * 3, 9):
                break
            if has_vectors:
                res = self.router.route(float(a["x"]), float(a["z"]), float(b["x"]), float(b["z"]))
                if res.get("mode") != "road":
                    continue
                road_m = float(res["distance_m"])
            else:
                road_m = straight * 1.25
            if road_m < 900.0:
                continue
            approach_m = math.hypot(float(a["x"]) - cx, float(a["z"]) - cz) if has_car else 0.0
            candidates.append({"a": a, "b": b, "road_m": road_m, "approach_m": approach_m})

        if not candidates:
            self.ride_offers = []
            return []

        style_seq = ["chill", "vip", "thrill"]
        while len(style_seq) < count:
            style_seq.append(self._rng.choice(("chill", "vip", "thrill")))

        ride_offers: list[dict[str, Any]] = []
        used_names: set[str] = set()
        for style_key in style_seq[:count]:
            pick = next((c for c in candidates if int(c["a"]["id"]) not in used_pickups), candidates[0])
            candidates = [c for c in candidates if c is not pick] or candidates
            used_pickups.add(int(pick["a"]["id"]))

            scfg = RIDE_STYLES[style_key]
            rider_pool = list(scfg["riders"])
            self._rng.shuffle(rider_pool)
            name, role, quote = next((r for r in rider_pool if r[0] not in used_names), rider_pool[0])
            used_names.add(name)

            pricing = compute_ride_payout(pick["road_m"], pick["approach_m"], style=style_key)
            ride_offers.append(
                {
                    "id": uuid.uuid4().hex[:10],
                    "job_type": "passenger",
                    "ride_style": style_key,
                    "style_label": scfg["label"],
                    "meter_label": scfg["meter_label"],
                    "tier": f"ride:{style_key}",
                    "cargo": f"{name} · {scfg['label']}",
                    "passenger_name": name,
                    "passenger_role": role,
                    "passenger_quote": quote,
                    "passenger_brief": scfg["brief"],
                    "start_satisfaction": float(scfg["start_sat"]),
                    "pickup": _poi_stop(pick["a"]),
                    "dropoff": _poi_stop(pick["b"]),
                    "distance_m": int(round(pick["road_m"])),
                    "distance_km": pricing["distance_km"],
                    "approach_km": pricing["approach_km"],
                    "has_approach": has_car,
                    "base_eur": pricing["base_eur"],
                    "clean_bonus_eur": pricing["clean_bonus_eur"],
                    "time_bonus_eur": pricing["time_bonus_eur"],
                    "max_eur": pricing["max_eur"],
                    "target_sec": pricing["target_sec"],
                }
            )

        self.ride_offers = ride_offers
        self.db.set_cached_ride_offers(self.ride_offers)
        return list(self.ride_offers)

    def refresh_ride_offers(
        self,
        pois: list[dict[str, Any]],
        telemetry: dict[str, Any] | None = None,
        *,
        enforce_cooldown: bool = True,
    ) -> list[dict[str, Any]]:
        """Manually re-roll passenger rides, guarded by the 20-minute in-game cooldown."""
        if enforce_cooldown and self._ride_refresh_rem_sec > 0.5 and self.ride_offers:
            wait = format_cooldown_mmss(self._ride_refresh_rem_sec)
            raise ValueError(f"New ride requests available in {wait} in-game.")
        fresh = self.generate_ride_offers(pois, telemetry)
        if fresh:
            self._ride_refresh_rem_sec = RIDE_REFRESH_COOLDOWN_SEC
            self._last_cd_persist_ts = time.monotonic()
            self.db.set_ride_refresh_remaining_sec(self._ride_refresh_rem_sec)
        return fresh

    def replace_single_ride_offer(
        self,
        pois: list[dict[str, Any]],
        telemetry: dict[str, Any] | None = None,
        *,
        style_key: str = "chill",
    ) -> list[dict[str, Any]]:
        """Refill only the completed passenger ride slot without re-rolling untouched offers."""
        if len(self.ride_offers) >= DEFAULT_RIDE_OFFER_COUNT:
            return list(self.ride_offers)
        existing = list(self.ride_offers)
        existing_pickups = {int((o.get("pickup") or {}).get("poi_id") or -1) for o in existing}
        existing_names = {str(o.get("passenger_name") or "") for o in existing}
        pool = self._build_ride_candidates_only(pois, telemetry)
        if not pool:
            return existing
        pick = next((c for c in pool if int(c["a"]["id"]) not in existing_pickups), pool[0])
        sk = style_key if style_key in RIDE_STYLES else "chill"
        scfg = RIDE_STYLES[sk]
        riders = list(scfg["riders"])
        self._rng.shuffle(riders)
        name, role, quote = next((r for r in riders if r[0] not in existing_names), riders[0])
        pricing = compute_ride_payout(pick["road_m"], pick["approach_m"], style=sk)
        has_car = bool(pick.get("has_car"))
        order = {"chill": 0, "vip": 1, "thrill": 2}
        existing.append(
            {
                "id": uuid.uuid4().hex[:10],
                "job_type": "passenger",
                "ride_style": sk,
                "style_label": scfg["label"],
                "meter_label": scfg["meter_label"],
                "tier": f"ride:{sk}",
                "cargo": f"{name} · {scfg['label']}",
                "passenger_name": name,
                "passenger_role": role,
                "passenger_quote": quote,
                "passenger_brief": scfg["brief"],
                "start_satisfaction": float(scfg["start_sat"]),
                "pickup": _poi_stop(pick["a"]),
                "dropoff": _poi_stop(pick["b"]),
                "distance_m": int(round(pick["road_m"])),
                "distance_km": pricing["distance_km"],
                "approach_km": pricing["approach_km"],
                "has_approach": has_car,
                "base_eur": pricing["base_eur"],
                "clean_bonus_eur": pricing["clean_bonus_eur"],
                "time_bonus_eur": pricing["time_bonus_eur"],
                "max_eur": pricing["max_eur"],
                "target_sec": pricing["target_sec"],
            }
        )
        existing.sort(key=lambda o: order.get(str(o.get("ride_style") or ""), 9))
        self.ride_offers = existing[:DEFAULT_RIDE_OFFER_COUNT]
        self.db.set_cached_ride_offers(self.ride_offers)
        return list(self.ride_offers)

    def _build_ride_candidates_only(
        self,
        pois: list[dict[str, Any]],
        telemetry: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        has_vectors = self.router.vectors_path.is_file()
        eligible = [p for p in pois if self._is_eligible_poi(p, use_road_snap=has_vectors)]
        if len(eligible) < 2:
            return []
        car = (telemetry or {}).get("car") if (telemetry or {}).get("connected") else None
        has_car = bool(car) and (abs(float(car.get("x", 0.0))) > 1e-2 or abs(float(car.get("z", 0.0))) > 1e-2)
        cx = float(car["x"]) if has_car and car else 0.0
        cz = float(car["z"]) if has_car and car else 0.0
        raw_pairs = [
            (a, b, math.hypot(float(b["x"]) - float(a["x"]), float(b["z"]) - float(a["z"])))
            for i, a in enumerate(eligible)
            for j, b in enumerate(eligible)
            if i != j and math.hypot(float(b["x"]) - float(a["x"]), float(b["z"]) - float(a["z"])) >= MIN_STRAIGHT_M
        ]
        self._rng.shuffle(raw_pairs)
        out: list[dict[str, Any]] = []
        for a, b, straight in raw_pairs[:24]:
            if len(out) >= 5:
                break
            if has_vectors:
                res = self.router.route(float(a["x"]), float(a["z"]), float(b["x"]), float(b["z"]))
                if res.get("mode") != "road":
                    continue
                road_m = float(res["distance_m"])
            else:
                road_m = straight * 1.25
            if road_m < 900.0:
                continue
            approach_m = math.hypot(float(a["x"]) - cx, float(a["z"]) - cz) if has_car else 0.0
            out.append({"a": a, "b": b, "road_m": road_m, "approach_m": approach_m, "has_car": has_car})
        return out

    def _make_taxi_offer(
        self,
        style_key: str,
        tf_stop: dict[str, Any],
        *,
        exclude_names: set[str] | None = None,
    ) -> dict[str, Any]:
        scfg = RING_TAXI_STYLES[style_key]
        riders = list(scfg["riders"])
        self._rng.shuffle(riders)
        excluded = exclude_names or set()
        name, role, quote = next((r for r in riders if r[0] not in excluded), riders[0])
        base_eur = float(scfg["base_eur"])
        tip_max = float(scfg["tip_max_eur"])
        time_bonus = float(scfg["time_bonus_eur"])
        return {
            "id": uuid.uuid4().hex[:10],
            "job_type": "taxi",
            "ride_style": style_key,
            "style_label": scfg["label"],
            "meter_label": scfg["meter_label"],
            "tier": f"taxi:{style_key}",
            "cargo": f"{name} · {scfg['label']}",
            "passenger_name": name,
            "passenger_role": role,
            "passenger_quote": quote,
            "passenger_brief": scfg["brief"],
            "start_satisfaction": float(scfg["start_sat"]),
            "pickup": dict(tf_stop),
            "dropoff": dict(tf_stop),
            "distance_m": int(round(NORDSCHLEIFE_BTG_KM * 1000.0)),
            "distance_km": NORDSCHLEIFE_BTG_KM,
            "approach_km": 0.0,
            "has_approach": False,
            "base_eur": base_eur,
            "clean_bonus_eur": tip_max,
            "time_bonus_eur": time_bonus,
            "max_eur": base_eur + tip_max + time_bonus,
            "target_sec": scfg["target_sec"],
            "max_new_damage": float(scfg.get("max_new_damage") or LAP_MAX_NEW_DAMAGE),
            "max_off_tracks": scfg.get("max_off_tracks"),
        }

    def generate_taxi_offers(
        self,
        pois: list[dict[str, Any]] | None = None,
        *,
        style_key: str | None = None,
        count: int = DEFAULT_TAXI_OFFER_COUNT,
    ) -> list[dict[str, Any]]:
        """Build 2 distinct high-payout Nordschleife NurbTaxi passenger clients."""
        tf_stop = get_touristenfahrten_stop(pois)
        styles = ("tourist", "hotlap", "pro")
        n = max(1, min(len(styles), int(count)))
        chosen: list[str] = []
        if style_key in RING_TAXI_STYLES:
            chosen.append(str(style_key))
        pool = [s for s in styles if s not in chosen]
        self._rng.shuffle(pool)
        chosen.extend(pool[: max(0, n - len(chosen))])
        order = {"tourist": 0, "hotlap": 1, "pro": 2}
        chosen.sort(key=lambda s: order.get(s, 9))

        offers: list[dict[str, Any]] = []
        used_names: set[str] = set()
        for sk in chosen:
            offer = self._make_taxi_offer(sk, tf_stop, exclude_names=used_names)
            used_names.add(str(offer["passenger_name"]))
            offers.append(offer)
        self.taxi_offers = offers
        self.db.set_cached_taxi_offers(self.taxi_offers)
        return list(self.taxi_offers)

    def refresh_taxi_offers(
        self,
        pois: list[dict[str, Any]] | None = None,
        *,
        enforce_cooldown: bool = True,
    ) -> list[dict[str, Any]]:
        """Manually re-roll NurbTaxi clients, guarded by the 20-minute in-game cooldown."""
        if enforce_cooldown and self._taxi_refresh_rem_sec > 0.5 and self.taxi_offers:
            wait = format_cooldown_mmss(self._taxi_refresh_rem_sec)
            raise ValueError(f"New NurbTaxi clients available in {wait} in-game.")
        fresh = self.generate_taxi_offers(pois)
        if fresh:
            self._taxi_refresh_rem_sec = TAXI_REFRESH_COOLDOWN_SEC
            self._last_cd_persist_ts = time.monotonic()
            self.db.set_taxi_refresh_remaining_sec(self._taxi_refresh_rem_sec)
        return fresh

    def replace_single_taxi_offer(self, pois: list[dict[str, Any]] | None, *, style_key: str = "") -> list[dict[str, Any]]:
        """Refill only the completed NurbTaxi client slot without re-rolling the remaining client."""
        if len(self.taxi_offers) >= DEFAULT_TAXI_OFFER_COUNT:
            return list(self.taxi_offers)
        tf_stop = get_touristenfahrten_stop(pois)
        existing = list(self.taxi_offers)
        existing_styles = {str(o.get("ride_style") or "") for o in existing}
        existing_names = {str(o.get("passenger_name") or "") for o in existing}
        candidates = [k for k in ("tourist", "hotlap", "pro") if k not in existing_styles and k != style_key]
        if not candidates:
            candidates = [k for k in ("tourist", "hotlap", "pro") if k not in existing_styles]
        if not candidates:
            candidates = [k for k in ("tourist", "hotlap", "pro") if k != style_key] or ["tourist", "hotlap", "pro"]
        next_style = self._rng.choice(candidates)
        existing.append(self._make_taxi_offer(next_style, tf_stop, exclude_names=existing_names))
        order = {"tourist": 0, "hotlap": 1, "pro": 2}
        existing.sort(key=lambda o: order.get(str(o.get("ride_style") or ""), 9))
        self.taxi_offers = existing[:DEFAULT_TAXI_OFFER_COUNT]
        self.db.set_cached_taxi_offers(self.taxi_offers)
        return list(self.taxi_offers)

    def find_offer(self, offer_id: str) -> dict[str, Any] | None:
        oid = str(offer_id or "").strip()
        for pool in (self.offers, self.ride_offers, self.taxi_offers):
            hit = next((o for o in pool if o["id"] == oid), None)
            if hit is not None:
                return dict(hit)
        return None

    def accept_offer(
        self,
        offer_id: str,
        *,
        payout_mult: float = 1.0,
        car_tier_label: str = "",
    ) -> dict[str, Any]:
        if self.active is not None:
            cur_type = self.active.get("job_type")
            cur_lbl = (
                "NurbTaxi lap" if cur_type == "taxi"
                else ("passenger ride" if cur_type == "passenger" else "active contract")
            )
            raise ValueError(f"Finish or cancel your {cur_lbl} before accepting another.")
        oid = str(offer_id or "").strip()
        offer = next((o for o in self.offers if o["id"] == oid), None)
        src_pool = "courier" if offer is not None else ""
        if offer is None:
            offer = next((o for o in self.ride_offers if o["id"] == oid), None)
            if offer is not None:
                src_pool = "passenger"
        if offer is None:
            offer = next((o for o in self.taxi_offers if o["id"] == oid), None)
            if offer is not None:
                src_pool = "taxi"
        if offer is None:
            raise ValueError("Offer expired — refresh the board.")

        mult = max(1.0, min(5.0, float(payout_mult)))
        base_eur = _round10(float(offer["base_eur"]) * mult)
        clean_bonus_eur = _round10(float(offer["clean_bonus_eur"]) * mult)
        time_bonus_eur = _round10(float(offer["time_bonus_eur"]) * mult) if float(offer.get("time_bonus_eur") or 0.0) > 0.0 else 0.0
        job_type = src_pool or str(offer.get("job_type") or "courier")
        has_guest = job_type in ("passenger", "taxi")
        start_sat = float(offer.get("start_satisfaction", 100.0)) if has_guest else 100.0

        active = {
            **offer,
            "_offer_backup": dict(offer),
            "job_type": job_type,
            "base_eur": base_eur,
            "clean_bonus_eur": clean_bonus_eur,
            "time_bonus_eur": time_bonus_eur,
            "max_eur": base_eur + clean_bonus_eur + time_bonus_eur,
            "payout_mult": round(mult, 2),
            "car_tier_label": str(car_tier_label or ""),
            "stage": "on_lap" if job_type == "taxi" else "to_pickup",
            "clean": True,
            "satisfaction": start_sat,
            "stars": satisfaction_to_stars(start_sat),
            "mood_text": str(offer.get("passenger_quote") or "") if has_guest else "",
            "lap_started": False,
            "btg_sec": None,
            "damage_taken": 0.0,
            "off_track_count": 0,
            "tickets_hit": 0,
            "elapsed_sec": 0.0,
            "accepted_at": time.time(),
        }
        self.active = active
        self._dwell_since = None
        self._last_live_ts = None
        self._last_haul_damage = None
        self._ride_dmg_accum = 0.0
        self._reset_nav_cue_state()
        self._last_feedback_ts = -1e9
        self._thrill_cheered = False
        self._last_persist_ts = time.monotonic()
        self.db.set_active_contract(active)
        if src_pool == "passenger":
            self.ride_offers = [o for o in self.ride_offers if o["id"] != oid]
            self.db.set_cached_ride_offers(self.ride_offers)
        elif src_pool == "taxi":
            self.taxi_offers = [o for o in self.taxi_offers if o["id"] != oid]
            self.db.set_cached_taxi_offers(self.taxi_offers)
        else:
            self.offers = [o for o in self.offers if o["id"] != oid]
        return dict(active)

    def _restore_offer_backup(self, prev: dict[str, Any] | None) -> None:
        if not prev:
            return
        backup = prev.get("_offer_backup")
        if not isinstance(backup, dict) or not backup.get("id"):
            return
        jt = str(prev.get("job_type") or "")
        if jt == "passenger":
            if all(o["id"] != backup["id"] for o in self.ride_offers) and len(self.ride_offers) < DEFAULT_RIDE_OFFER_COUNT:
                order = {"chill": 0, "vip": 1, "thrill": 2}
                self.ride_offers.append(dict(backup))
                self.ride_offers.sort(key=lambda o: order.get(str(o.get("ride_style") or ""), 9))
                self.db.set_cached_ride_offers(self.ride_offers)
        elif jt == "taxi":
            if all(o["id"] != backup["id"] for o in self.taxi_offers) and len(self.taxi_offers) < DEFAULT_TAXI_OFFER_COUNT:
                order = {"tourist": 0, "hotlap": 1, "pro": 2}
                self.taxi_offers.append(dict(backup))
                self.taxi_offers.sort(key=lambda o: order.get(str(o.get("ride_style") or ""), 9))
                self.db.set_cached_taxi_offers(self.taxi_offers)

    def cancel_active(self) -> dict[str, Any] | None:
        prev = self.active
        self.active = None
        self.latest_live = None
        self._dwell_since = None
        self._last_live_ts = None
        self._last_haul_damage = None
        self._reset_nav_cue_state()
        self.db.set_active_contract(None)
        if cancel_counts_as_failure(prev):
            streak_lost = self.reset_clean_streak()
            if prev.get("job_type") == "passenger":
                self._note_abandoned_guest(str(prev.get("passenger_name") or ""))
            return {**prev, "cancel_failed": True, "streak_lost": streak_lost}
        self._restore_offer_backup(prev)
        return dict(prev) if prev else None

    def abandoned_guests(self) -> list[dict[str, Any]]:
        """Guests set down before their destination: 1.0★, but no completed job in contract_history."""
        row = self.db._conn.execute("SELECT value FROM meta WHERE key = ?", (ABANDONED_META_KEY,)).fetchone()
        try:
            data = json.loads(row["value"]) if row else []
        except (TypeError, ValueError):
            return []
        return [e for e in data if isinstance(e, dict) and e.get("name")] if isinstance(data, list) else []

    def _note_abandoned_guest(self, name: str, *, works: bool = False) -> None:
        """`works`: the client of a test run that was broken off, not a person in the car."""
        if not name:
            return
        with self.db.transaction():
            last = self.db._conn.execute("SELECT COALESCE(MAX(id), 0) AS n FROM contract_history").fetchone()
            entry = {"name": name, "after_id": int(last["n"]), "key": uuid.uuid4().hex[:10]}
            if works:
                entry["works"] = True
            rows = [e for e in self.abandoned_guests() if e["name"] != name] + [entry]
            self.db._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                (ABANDONED_META_KEY, json.dumps(rows, ensure_ascii=False)),
            )

    def reset_all(self) -> None:
        self.active = None
        self.latest_live = None
        self.offers = []
        self.ride_offers = []
        self.taxi_offers = []
        self._ride_refresh_rem_sec = 0.0
        self._taxi_refresh_rem_sec = 0.0
        self._last_clock_tod = None
        self._last_clock_adv_ts = None
        self._last_session_sec = None
        self._dwell_since = None
        self._last_live_ts = None
        self._last_haul_damage = None
        self._reset_nav_cue_state()
        with self.db.transaction():
            self.db.clear_contract_history()
            self.db._conn.execute("DELETE FROM meta WHERE key = ?", (ABANDONED_META_KEY,))

    def note_blitzer_ticket(self) -> bool:
        """Void clean bonus or deduct passenger rating if ticketed on the drop-off leg."""
        if self.active is None or self.active.get("stage") != "to_dropoff":
            return False
        self.active["tickets_hit"] = int(self.active.get("tickets_hit", 0)) + 1
        self.active["clean"] = False
        if self.active.get("job_type") == "passenger":
            scfg = RIDE_STYLES.get(str(self.active.get("ride_style") or "chill"), RIDE_STYLES["chill"])
            sat = max(0.0, float(self.active.get("satisfaction", 100.0)) - float(scfg["ticket_pen"]))
            self.active["satisfaction"] = round(sat, 1)
            self.active["stars"] = satisfaction_to_stars(sat)
            self.active["mood_text"] = "Really? A speeding ticket…"
            if self.latest_live is not None:
                self.latest_live["satisfaction"] = int(round(sat))
                self.latest_live["stars"] = self.active["stars"]
                self.latest_live["mood_text"] = self.active["mood_text"]
                self.latest_live["clean"] = False
                self.latest_live["tickets_hit"] = self.active["tickets_hit"]
        self.db.set_active_contract(self.active)
        return True

    def get_clean_streak(self) -> int:
        return self.db.get_clean_streak()

    def reset_clean_streak(self) -> bool:
        """Reset clean-driving streak to 0. Returns True if a streak > 0 was broken."""
        if self.db.get_clean_streak() > 0:
            self.db.set_clean_streak(0)
            return True
        return False

    def get_snapshot(self) -> dict[str, Any]:
        active_out = None
        if self.active:
            active_out = {k: v for k, v in self.active.items() if k != "_offer_backup"}
        streak = self.db.get_clean_streak()
        return {
            "offers": list(self.offers),
            "ride_offers": list(self.ride_offers),
            "ride_refresh_remaining_sec": self.ride_refresh_remaining_sec,
            "ride_refresh_cooldown_sec": int(RIDE_REFRESH_COOLDOWN_SEC),
            "taxi_offers": list(self.taxi_offers),
            "taxi_refresh_remaining_sec": self.taxi_refresh_remaining_sec,
            "taxi_refresh_cooldown_sec": int(TAXI_REFRESH_COOLDOWN_SEC),
            "clean_streak": streak,
            "clean_streak_max": CLEAN_STREAK_MAX,
            "clean_streak_bonus_pct": streak * CLEAN_STREAK_STEP_PCT,
            "active": active_out,
            "history": self.db.list_contract_history(limit=20, kind="courier"),
            "stats": self.db.get_contract_stats(kind="courier"),
            "ride_history": self.db.list_contract_history(limit=20, kind="passenger"),
            "ride_stats": self.db.get_contract_stats(kind="passenger"),
            "taxi_history": self.db.list_contract_history(limit=20, kind="taxi"),
            "taxi_stats": self.db.get_contract_stats(kind="taxi"),
        }

    def update(
        self,
        telemetry: dict[str, Any],
        *,
        vehicle_allowed: bool = True,
        lap_events: list[dict[str, Any]] | None = None,
        lap_state: dict[str, Any] | None = None,
        raceway_dist_m: float | None = None,
        check_raceway: bool = False,
        now: float | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        ts = time.monotonic() if now is None else float(now)
        active = self.active
        if active is None:
            self.latest_live = None
            self._dwell_since = None
            self._last_live_ts = None
            self._last_haul_damage = None
            return [], None

        if not is_eifel_free_roam(telemetry) or int(telemetry.get("status_code", 0)) != 2:
            # Freeze timer & stop dwell safely during pause/menus/Alt-sessions
            self._dwell_since = None
            self._last_live_ts = None
            return [], (dict(self.latest_live) if self.latest_live else None)

        if not vehicle_allowed:
            self._dwell_since = None
            self._last_live_ts = None
            stage = str(active["stage"])
            stop = active["pickup"] if stage == "to_pickup" else active["dropoff"]
            car = telemetry.get("car") or {}
            dist = math.hypot(float(car.get("x", 0.0)) - float(stop["x"]), float(car.get("z", 0.0)) - float(stop["z"]))
            disp_dist = int(round(dist / 5.0) * 5) if dist > 100.0 else int(round(dist))
            locked_live = {
                "job_type": str(active.get("job_type") or "courier"),
                "stage": stage,
                "stop_name": str(stop["name"]),
                "distance_m": disp_dist,
                "in_zone": False,
                "dwell_sec": 0.0,
                "dwell_required_sec": STOP_DWELL_SEC,
                "elapsed_sec": int(active.get("elapsed_sec", 0.0)),
                "target_sec": active.get("target_sec"),
                "clean": bool(active.get("clean", True)),
                "tickets_hit": int(active.get("tickets_hit", 0)),
                "vehicle_locked": True,
            }
            if active.get("job_type") in ("passenger", "taxi"):
                sat = float(active.get("satisfaction", 100.0))
                locked_live["satisfaction"] = int(round(sat))
                locked_live["stars"] = satisfaction_to_stars(sat)
                locked_live["mood_text"] = str(active.get("mood_text") or "")
                locked_live["ride_style"] = str(active.get("ride_style") or ("tourist" if active.get("job_type") == "taxi" else "chill"))
            self.latest_live = locked_live
            return [], dict(locked_live)

        car = telemetry.get("car") or {}
        driver = telemetry.get("driver") or {}
        clock = telemetry.get("clock") or {}
        x = float(car.get("x", 0.0))
        z = float(car.get("z", 0.0))
        speed_kmh = float(car.get("speed_kmh", 0.0))
        damage = _extract_damage(car)
        physics_ok = telemetry.get("physics_valid", True) is not False
        stage = str(active["stage"])
        job_type = str(active.get("job_type") or "courier")
        is_ride = job_type == "passenger"
        is_taxi = job_type == "taxi"
        events: list[dict[str, Any]] = []

        def _emit_rider_cue(msg: str, icon: str = "💬", *, force: bool = False, mood: str = "bad") -> None:
            active["mood_text"] = msg
            if force or (ts - self._last_feedback_ts) >= RIDE_FEEDBACK_COOLDOWN_SEC:
                self._last_feedback_ts = ts
                events.append(
                    {
                        "kind": "passenger_feedback",
                        "title": str(active.get("passenger_name") or "Passenger"),
                        "message": msg,
                        "icon": icon,
                        "mood": mood,  # "bad": a complaint, the server plays the warning tone
                    }
                )

        def _emit_offtrack_cue(choices: tuple[str, ...]) -> None:
            if (ts - self._last_offtrack_cue_ts) >= OFF_TRACK_COOLDOWN_SEC:
                self._last_offtrack_cue_ts = ts
                msg = self._rng.choice(choices)
                active["mood_text"] = msg
                events.append(
                    {
                        "kind": "passenger_feedback",
                        "title": str(active.get("passenger_name") or "Passenger"),
                        "message": msg,
                        "icon": "🧭",
                        "mood": "bad",
                    }
                )

        if is_taxi and stage == "on_lap":
            l_state = lap_state or {}
            l_events = lap_events or []
            tcfg = RING_TAXI_STYLES.get(str(active.get("ride_style") or "tourist"), RING_TAXI_STYLES["tourist"])
            max_new_dmg = float(active.get("max_new_damage") or tcfg.get("max_new_damage") or LAP_MAX_NEW_DAMAGE)
            max_off_tracks = active["max_off_tracks"] if "max_off_tracks" in active else tcfg.get("max_off_tracks")
            dt = 0.0
            if self._last_live_ts is not None:
                dt = max(0.0, min(0.5, ts - self._last_live_ts))
            self._last_live_ts = ts

            def _abort_taxi(reason: str) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
                p_name = str(active.get("passenger_name") or "Guest")
                prev = self.active
                self.active = None
                self.latest_live = None
                self._last_live_ts = None
                self._last_haul_damage = None
                self._ride_dmg_accum = 0.0
                self._reset_nav_cue_state()
                self.db.set_active_contract(None)
                self._restore_offer_backup(prev)
                events.append(
                    {
                        "kind": "contract_failed",
                        "job_type": "taxi",
                        "ride_style": str(active.get("ride_style") or "tourist"),
                        "passenger_name": p_name,
                        "title": "NurbTaxi Aborted",
                        "message": f"{p_name} ended the run — {reason}",
                        "icon": "✕",
                        "variant": "danger",
                        "reason": reason,
                    }
                )
                return events, None

            # Abort mission with €0 payout if the lap was invalidated (wreck, reset, teleport, swap)
            inv_ev = next((e for e in l_events if e.get("kind") == "lap_invalidated"), None)
            if inv_ev is not None:
                return _abort_taxi(str(inv_ev.get("reason") or "Lap invalidated"))

            # Complete lap leg when crossing the Döttinger Höhe Gantry cleanly
            done_ev = next((e for e in l_events if e.get("kind") == "lap_completed"), None)
            if done_ev is not None:
                final_dmg = float(
                    done_ev.get("damage_taken")
                    if done_ev.get("damage_taken") is not None
                    else (l_state.get("damage_taken") or active.get("damage_taken") or 0.0)
                )
                active["damage_taken"] = final_dmg
                if final_dmg >= max_new_dmg:
                    return _abort_taxi(
                        f"Exceeded {tcfg['label']} damage limit ({int(round(final_dmg))}/{int(round(max_new_dmg))} dmg)"
                    )
                btg_sec = round(float(done_ev.get("lap_time_sec") or l_state.get("elapsed_sec") or 0.0), 2)
                active["stage"] = "to_dropoff"
                active["btg_sec"] = btg_sec
                active["elapsed_sec"] = btg_sec
                active["mood_text"] = f"What a lap — {format_lap_time(btg_sec)} BTG!"
                self.db.set_active_contract(active)
                stage = "to_dropoff"
                p_name = str(active.get("passenger_name") or "Guest")
                events.append(
                    {
                        "kind": "contract_lap_done",
                        "job_type": "taxi",
                        "title": f"Gantry · {format_lap_time(btg_sec)}",
                        "message": f"Return {p_name} to {active['dropoff']['name']}",
                        "icon": "🏁",
                        "btg_sec": btg_sec,
                        "contract": {k: v for k, v in active.items() if k != "_offer_backup"},
                    }
                )
            else:
                lap_armed = bool(l_state.get("armed"))
                if lap_armed:
                    active["lap_started"] = True
                    active["elapsed_sec"] = float(l_state.get("elapsed_sec") or 0.0)
                    active["damage_taken"] = float(l_state.get("damage_taken") or 0.0)
                    if active["damage_taken"] >= max_new_dmg:
                        return _abort_taxi(
                            f"Exceeded {tcfg['label']} damage limit ({int(round(active['damage_taken']))}/{int(round(max_new_dmg))} dmg)"
                        )
                    if physics_ok and self._last_haul_damage is not None and damage > self._last_haul_damage:
                        delta_dmg = damage - self._last_haul_damage
                        self._ride_dmg_accum += delta_dmg
                        if self._ride_dmg_accum >= RIDE_DAMAGE_STEP_PTS:
                            self._ride_dmg_accum = 0.0
                            sat = max(0.0, float(active.get("satisfaction", 80.0)) - float(tcfg["damage_pen"]))
                            active["satisfaction"] = round(sat, 2)
                            active["stars"] = satisfaction_to_stars(sat)
                            _emit_rider_cue("Keep it off the Armco!", "😟", force=True)
                    if dt > 0.0 and float(active["elapsed_sec"]) >= RIDE_LAUNCH_GRACE_SEC:
                        sat = float(active.get("satisfaction", tcfg["start_sat"]))
                        g_horiz = _extract_horiz_g(car)
                        if g_horiz >= float(tcfg["g_target"]) or speed_kmh >= float(tcfg["spd_target"]):
                            gain = (
                                float(tcfg["gain_base"])
                                + max(0.0, g_horiz - float(tcfg["g_target"])) * 6.0
                                + max(0.0, speed_kmh - float(tcfg["spd_target"])) * 0.04
                            )
                            sat = min(100.0, sat + gain * dt)
                            if sat >= 94.0 and not self._thrill_cheered:
                                self._thrill_cheered = True
                                _emit_rider_cue("Unbelievable pace through the Green Hell!", "🔥", mood="good")
                        elif 2.0 < speed_kmh < 60.0 and g_horiz < 0.25 and sat > 45.0:
                            sat = max(45.0, sat - 0.5 * dt)
                        active["satisfaction"] = round(sat, 2)
                        active["stars"] = satisfaction_to_stars(sat)
                if physics_ok:
                    self._last_haul_damage = damage
                if ts - self._last_persist_ts >= 5.0:
                    self._last_persist_ts = ts
                    self.db.set_active_contract(active)

                gx = float(l_state.get("next_gate_x", BTG_GATES[0][1]))
                gz = float(l_state.get("next_gate_z", BTG_GATES[0][2]))
                gname = str(l_state.get("next_gate_name") or BTG_GATES[0][0])
                gdist = math.hypot(x - gx, z - gz)
                d_pick = math.hypot(x - float(active["pickup"]["x"]), z - float(active["pickup"]["z"]))
                if not lap_armed and (d_pick <= 160.0 or gdist <= 450.0):
                    self._taxi_near_entry = True
                if dt > 0.0 and speed_kmh >= OFF_TRACK_MIN_SPEED_KMH:
                    if lap_armed:
                        if check_raceway:
                            off_circuit = raceway_dist_m is None or raceway_dist_m > TAXI_OFF_TRACK_DIST_M
                            hold_sec = float(tcfg.get("off_track_hold_sec") or TAXI_OFF_TRACK_HOLD_SEC)
                            if off_circuit:
                                self._off_track_sec += dt
                                if self._off_track_sec >= hold_sec:
                                    self._off_track_sec = 0.0
                                    if ts >= self._off_track_fault_until:
                                        self._off_track_fault_until = ts + 8.0
                                        active["off_track_count"] = int(active.get("off_track_count") or 0) + 1
                                        off_pen = float(tcfg.get("off_track_pen") or 6.0)
                                        sat = max(0.0, float(active.get("satisfaction", 80.0)) - off_pen)
                                        active["satisfaction"] = round(sat, 2)
                                        active["stars"] = satisfaction_to_stars(sat)
                                        if max_off_tracks is not None and active["off_track_count"] >= int(max_off_tracks):
                                            return _abort_taxi(
                                                f"Too many off-track faults ({active['off_track_count']}/{int(max_off_tracks)})"
                                            )
                                        if max_off_tracks is not None:
                                            rem_f = int(max_off_tracks) - int(active["off_track_count"])
                                            _emit_rider_cue(
                                                f"Off-track fault {active['off_track_count']}/{int(max_off_tracks)} — {rem_f} left before VIP aborts!",
                                                "🧭",
                                                force=True,
                                            )
                                        else:
                                            _emit_offtrack_cue(_TAXI_OFF_TRACK_CUES)
                                    else:
                                        _emit_offtrack_cue(_TAXI_OFF_TRACK_CUES)
                            else:
                                self._off_track_sec = 0.0
                        cur_sec = int(l_state.get("sector") or 0)
                        if self._taxi_gate_idx != cur_sec:
                            self._taxi_gate_idx = cur_sec
                            self._taxi_best_gate_dist = gdist
                        elif self._taxi_best_gate_dist is not None:
                            if gdist < self._taxi_best_gate_dist:
                                self._taxi_best_gate_dist = gdist
                            elif gdist >= self._taxi_best_gate_dist + TAXI_WRONG_WAY_GROW_M:
                                self._taxi_best_gate_dist = gdist
                                _emit_offtrack_cue(_TAXI_WRONG_WAY_CUES)
                    else:
                        if self._taxi_near_entry and gdist > 550.0 and d_pick > 220.0:
                            _emit_offtrack_cue(_TAXI_MISSED_ENTRY_CUES)
                else:
                    self._off_track_sec = 0.0
                disp_dist = int(round(gdist / 5.0) * 5) if gdist > 100.0 else int(round(gdist))
                sat = float(active.get("satisfaction", 80.0))
                live_lap: dict[str, Any] = {
                    "job_type": "taxi",
                    "stage": "on_lap",
                    "stop_name": gname,
                    "next_gate_x": gx,
                    "next_gate_z": gz,
                    "lap_armed": lap_armed,
                    "lap_active": bool(l_state.get("active")),
                    "current_section": str(l_state.get("current_section") or ""),
                    "sector": int(l_state.get("sector") or 0),
                    "total_sectors": int(l_state.get("total_sectors") or TOTAL_BTG_GATES),
                    "damage_taken": int(round(float(l_state.get("damage_taken") or 0.0))),
                    "max_new_damage": int(round(max_new_dmg)),
                    "max_total_damage": int(LAP_MAX_TOTAL_DAMAGE),
                    "off_track_count": int(active.get("off_track_count") or 0),
                    "max_off_tracks": int(max_off_tracks) if max_off_tracks is not None else None,
                    "distance_m": disp_dist,
                    "in_zone": False,
                    "dwell_sec": 0.0,
                    "dwell_required_sec": STOP_DWELL_SEC,
                    "elapsed_sec": int(active.get("elapsed_sec", 0.0)) if lap_armed else 0,
                    "target_sec": active.get("target_sec"),
                    "clean": bool(float(active.get("damage_taken", 0.0)) < CLEAN_DAMAGE_LIMIT),
                    "tickets_hit": 0,
                    "vehicle_locked": False,
                    "satisfaction": int(round(sat)),
                    "stars": satisfaction_to_stars(sat),
                    "mood_text": str(active.get("mood_text") or ""),
                    "ride_style": str(active.get("ride_style") or "tourist"),
                }
                self.latest_live = live_lap
                return events, dict(live_lap)

        if stage == "to_dropoff" and not is_taxi:
            dt = 0.0
            if self._last_live_ts is not None:
                dt = max(0.0, min(0.5, ts - self._last_live_ts))
                active["elapsed_sec"] = float(active.get("elapsed_sec", 0.0)) + dt
            if self._last_haul_damage is not None and damage > self._last_haul_damage:
                delta_dmg = damage - self._last_haul_damage
                active["damage_taken"] = round(float(active.get("damage_taken", 0.0)) + delta_dmg, 1)
                if active["damage_taken"] >= CLEAN_DAMAGE_LIMIT and active.get("clean", True):
                    active["clean"] = False
                    self.db.set_active_contract(active)
                if is_ride:
                    self._ride_dmg_accum += delta_dmg
                    if self._ride_dmg_accum >= RIDE_DAMAGE_STEP_PTS:
                        self._ride_dmg_accum = 0.0
                        scfg = RIDE_STYLES.get(str(active.get("ride_style") or "chill"), RIDE_STYLES["chill"])
                        sat = max(0.0, float(active.get("satisfaction", 100.0)) - float(scfg["damage_pen"]))
                        active["satisfaction"] = round(sat, 2)
                        active["stars"] = satisfaction_to_stars(sat)
                        _emit_rider_cue("Whoa — watch the barrier!", "😟", force=True)
            self._last_haul_damage = damage

            if is_ride and dt > 0.0 and float(active.get("elapsed_sec", 0.0)) >= RIDE_LAUNCH_GRACE_SEC:
                style_key = str(active.get("ride_style") or "chill")
                scfg = RIDE_STYLES.get(style_key, RIDE_STYLES["chill"])
                sat = float(active.get("satisfaction", scfg["start_sat"]))
                g_horiz = _extract_horiz_g(car)
                if style_key == "thrill":
                    if g_horiz >= 0.52 or speed_kmh >= 105.0:
                        gain = 5.5 + max(0.0, g_horiz - 0.52) * 9.0 + max(0.0, speed_kmh - 105.0) * 0.06
                        sat = min(100.0, sat + gain * dt)
                        if sat >= 90.0 and not self._thrill_cheered:
                            self._thrill_cheered = True
                            _emit_rider_cue("Now we're talking — awesome pace!", "🔥", mood="good")
                    elif 2.0 < speed_kmh < 50.0 and g_horiz < 0.25 and sat > 40.0:
                        sat = max(40.0, sat - 0.6 * dt)
                else:
                    g_lim = float(scfg["g_limit"])
                    s_lim = float(scfg["spd_limit"])
                    drained = False
                    if g_horiz > g_lim:
                        sat = max(0.0, sat - (g_horiz - g_lim) * float(scfg["g_drain"]) * dt)
                        drained = True
                        if g_horiz >= float(scfg["g_cue"]):
                            acc = car.get("acc_g") or [0.0, 0.0, 0.0]
                            cue = "Easy on the brakes!" if float(acc[2]) < -0.65 else "Take it easier in the corners!"
                            _emit_rider_cue(cue, "😬")
                    if speed_kmh > s_lim:
                        sat = max(0.0, sat - (speed_kmh - s_lim) * float(scfg["spd_drain"]) * dt)
                        drained = True
                        if speed_kmh >= float(scfg["spd_cue"]):
                            _emit_rider_cue("Too fast — slow down a bit!", "😬")
                    if not drained and g_horiz < 0.45 and 25.0 <= speed_kmh <= 125.0 and sat < 100.0:
                        sat = min(100.0, sat + float(scfg["recover_rate"]) * dt)
                active["satisfaction"] = round(sat, 2)
                active["stars"] = satisfaction_to_stars(sat)

                # Warn passenger when driving off paved roads (or onto the Nordschleife) or wrong way
                if speed_kmh >= OFF_TRACK_MIN_SPEED_KMH and self.router.vectors_path.is_file():
                    d_pick = math.hypot(x - float(active["pickup"]["x"]), z - float(active["pickup"]["z"]))
                    d_drop = math.hypot(x - float(active["dropoff"]["x"]), z - float(active["dropoff"]["z"]))
                    if d_pick > OFF_ROAD_STOP_BUFFER_M and d_drop > OFF_ROAD_STOP_BUFFER_M:
                        if (ts - self._last_road_chk_ts) >= 0.4:
                            self._last_road_chk_ts = ts
                            rd = self.router.nearest_road_distance(x, z, max_dist=OFF_ROAD_DIST_M + 12.0)
                            self._cached_off_road = rd is None or rd > OFF_ROAD_DIST_M
                        if self._cached_off_road:
                            self._off_track_sec += dt
                            if self._off_track_sec >= OFF_ROAD_HOLD_SEC:
                                self._off_track_sec = 0.0
                                on_ring = check_raceway and raceway_dist_m is not None and raceway_dist_m <= 18.0
                                _emit_offtrack_cue(_RIDE_ON_CIRCUIT_CUES if on_ring else _RIDE_OFF_ROAD_CUES)
                        else:
                            self._off_track_sec = 0.0
                            if (ts - self._last_route_chk_ts) >= WRONG_WAY_CHECK_INTERVAL_SEC:
                                self._last_route_chk_ts = ts
                                rres = self.router.route(
                                    x,
                                    z,
                                    float(active["dropoff"]["x"]),
                                    float(active["dropoff"]["z"]),
                                )
                                if rres.get("mode") == "road":
                                    rem_m = float(rres["distance_m"])
                                    if self._best_rem_route_m is None or rem_m < self._best_rem_route_m:
                                        self._best_rem_route_m = rem_m
                                    elif rem_m >= self._best_rem_route_m + WRONG_WAY_GROW_M:
                                        self._best_rem_route_m = rem_m
                                        _emit_offtrack_cue(_RIDE_WRONG_WAY_CUES)
                    else:
                        self._off_track_sec = 0.0
                else:
                    self._off_track_sec = 0.0

            if ts - self._last_persist_ts >= 5.0:
                self._last_persist_ts = ts
                self.db.set_active_contract(active)
        else:
            self._last_haul_damage = damage

        self._last_live_ts = ts

        stop = active["pickup"] if stage == "to_pickup" else active["dropoff"]
        stop_r = max(float(stop.get("radius_m") or 32.0), STOP_MIN_RADIUS_M)
        dist = math.hypot(x - float(stop["x"]), z - float(stop["z"]))
        dwell_sec = 0.0

        if dist <= stop_r and speed_kmh < STOP_MAX_SPEED_KMH:
            if self._dwell_since is None:
                self._dwell_since = ts
            dwell_sec = ts - self._dwell_since
            if dwell_sec >= STOP_DWELL_SEC:
                self._dwell_since = None
                if stage == "to_pickup":
                    active["stage"] = "on_lap" if is_taxi else "to_dropoff"
                    active["elapsed_sec"] = 0.0
                    active["damage_taken"] = 0.0
                    active["tickets_hit"] = 0
                    active["clean"] = True
                    if is_ride or is_taxi:
                        start_sat = float(active.get("start_satisfaction", 100.0))
                        active["satisfaction"] = start_sat
                        active["stars"] = satisfaction_to_stars(start_sat)
                        active["mood_text"] = str(active.get("passenger_quote") or "")
                        active["lap_started"] = False
                        active["btg_sec"] = None
                        self._ride_dmg_accum = 0.0
                        self._reset_nav_cue_state()
                        self._thrill_cheered = False
                        self._last_feedback_ts = ts - max(0.0, RIDE_FEEDBACK_COOLDOWN_SEC - 2.0)
                    self._last_haul_damage = damage
                    self._last_persist_ts = ts
                    self.db.set_active_contract(active)
                    dropoff_name = str(active["dropoff"]["name"])
                    if is_taxi:
                        p_name = str(active.get("passenger_name") or "Guest")
                        events.append(
                            {
                                "kind": "contract_picked_up",
                                "job_type": "taxi",
                                "title": f"{p_name} Strapped In",
                                "message": "Enter the Nordschleife & cross Antoniusbuche Bridge.",
                                "icon": "🏁",
                                "contract": {k: v for k, v in active.items() if k != "_offer_backup"},
                            }
                        )
                    elif is_ride:
                        p_name = str(active.get("passenger_name") or "Passenger")
                        events.append(
                            {
                                "kind": "contract_picked_up",
                                "job_type": "passenger",
                                "title": f"{p_name} Onboard",
                                "message": f"Head to {dropoff_name}",
                                "icon": "🧑",
                                "contract": {k: v for k, v in active.items() if k != "_offer_backup"},
                            }
                        )
                    else:
                        events.append(
                            {
                                "kind": "contract_picked_up",
                                "job_type": "courier",
                                "title": "Cargo Loaded",
                                "message": f"{active['cargo']} → {dropoff_name}",
                                "icon": "📦",
                                "contract": {k: v for k, v in active.items() if k != "_offer_backup"},
                            }
                        )
                    stage = str(active["stage"])
                    if is_taxi:
                        gx, gz = BTG_GATES[0][1], BTG_GATES[0][2]
                        gdist = math.hypot(x - gx, z - gz)
                        sat = float(active.get("satisfaction", 80.0))
                        live_enter: dict[str, Any] = {
                            "job_type": "taxi",
                            "stage": "on_lap",
                            "stop_name": BTG_GATES[0][0],
                            "next_gate_x": gx,
                            "next_gate_z": gz,
                            "lap_armed": False,
                            "lap_active": False,
                            "sector": 0,
                            "total_sectors": TOTAL_BTG_GATES,
                            "damage_taken": 0,
                            "max_new_damage": int(round(float(active.get("max_new_damage") or LAP_MAX_NEW_DAMAGE))),
                            "max_total_damage": int(LAP_MAX_TOTAL_DAMAGE),
                            "off_track_count": 0,
                            "max_off_tracks": active.get("max_off_tracks"),
                            "distance_m": int(round(gdist / 5.0) * 5) if gdist > 100.0 else int(round(gdist)),
                            "in_zone": False,
                            "dwell_sec": 0.0,
                            "dwell_required_sec": STOP_DWELL_SEC,
                            "elapsed_sec": 0,
                            "target_sec": active.get("target_sec"),
                            "clean": True,
                            "tickets_hit": 0,
                            "vehicle_locked": False,
                            "satisfaction": int(round(sat)),
                            "stars": satisfaction_to_stars(sat),
                            "mood_text": str(active.get("mood_text") or ""),
                            "ride_style": str(active.get("ride_style") or "tourist"),
                        }
                        self.latest_live = live_enter
                        return events, dict(live_enter)
                    stop = active["dropoff"]
                    dist = math.hypot(x - float(stop["x"]), z - float(stop["z"]))
                    dwell_sec = 0.0
                else:
                    if self.career is not None:
                        cap_payout_mult(active, self.career.current_payout_mult(telemetry))
                    elapsed = round(float(active.get("elapsed_sec", 0.0)), 1)
                    target_sec = active.get("target_sec")
                    on_time = bool(target_sec is not None and elapsed <= float(target_sec))
                    base_eur = float(active["base_eur"])
                    time_bonus = float(active["time_bonus_eur"]) if on_time else 0.0
                    car_model = str(driver.get("car_model") or "")
                    game_clock = str(clock.get("formatted") or "")
                    pickup_name = str(active["pickup"]["name"])
                    dropoff_name = str(active["dropoff"]["name"])
                    dist_km = float(active["distance_km"])

                    new_streak = None  # NurbTaxi laps do not touch the streak
                    if is_taxi:
                        btg = round(float(active.get("btg_sec") or elapsed), 1)
                        on_time = bool(target_sec is not None and btg <= float(target_sec))
                        time_bonus = float(active["time_bonus_eur"]) if on_time else 0.0
                        sat = round(max(0.0, min(100.0, float(active.get("satisfaction", 85.0)))), 1)
                        stars = satisfaction_to_stars(sat)
                        clean_bonus = _round10(float(active["clean_bonus_eur"]) * (sat / 100.0))
                        clean = bool(float(active.get("damage_taken", 0.0)) < CLEAN_DAMAGE_LIMIT)
                        total_eur = round(base_eur + clean_bonus + time_bonus, 2)
                        p_name = str(active.get("passenger_name") or "Guest")
                        style_key = str(active.get("ride_style") or "tourist")
                        fmt_btg = format_lap_time(btg)
                        tags = [f"{fmt_btg} BTG", f"{stars:.1f}★"]
                        if float(active.get("payout_mult") or 1.0) > 1.0:
                            tags.append(f"{float(active['payout_mult']):.2g}×")
                        if clean_bonus > 0:
                            tags.append(f"tip +€{clean_bonus:.0f}")
                        if time_bonus > 0:
                            tags.append("pace bonus")
                        booking = dict(
                            kind="income",
                            category="wage",
                            amount=total_eur,
                            title=f"NurbTaxi · {p_name}",
                            detail=f"Nordschleife BTG ({' · '.join(tags)})",
                            car_model=car_model,
                            game_clock=game_clock,
                        )
                        history = dict(
                            cargo=f"{p_name} · {fmt_btg} · {stars:.1f}★",
                            tier=f"taxi:{style_key}",
                            pickup_name=pickup_name,
                            dropoff_name="Nordschleife BTG",
                            distance_km=dist_km,
                            base_eur=base_eur,
                            clean_bonus_eur=clean_bonus,
                            time_bonus_eur=time_bonus,
                            total_eur=total_eur,
                            receipt=safe_receipt(
                                self.db, active, base=base_eur, time_bonus=time_bonus, clean_bonus=clean_bonus, total=total_eur
                            ),
                            clean=clean,
                            on_time=on_time,
                            elapsed_sec=btg,
                            car_model=car_model,
                            game_clock=game_clock,
                        )
                        done_title = f"NurbTaxi Paid · +€{total_eur:,.0f}"
                        done_msg = f"{p_name} · {fmt_btg} BTG · {stars:.1f}★"
                    elif is_ride:
                        sat = round(max(0.0, min(100.0, float(active.get("satisfaction", 100.0)))), 1)
                        stars = satisfaction_to_stars(sat)
                        clean_bonus = _round10(float(active["clean_bonus_eur"]) * (sat / 100.0))
                        clean = bool(
                            sat >= 80.0
                            and int(active.get("tickets_hit", 0)) == 0
                            and float(active.get("damage_taken", 0.0)) < CLEAN_DAMAGE_LIMIT
                        )
                        prev_streak = self.db.get_clean_streak()
                        streak_pct = prev_streak * CLEAN_STREAK_STEP_PCT if clean else 0
                        streak_bonus = _round10(base_eur * (streak_pct / 100.0)) if streak_pct > 0 else 0.0
                        new_streak = min(CLEAN_STREAK_MAX, prev_streak + 1) if clean else 0
                        total_eur = round(base_eur + clean_bonus + time_bonus + streak_bonus, 2)
                        p_name = str(active.get("passenger_name") or "Passenger")
                        style_key = str(active.get("ride_style") or "chill")
                        tags = [f"{stars:.1f}★", f"{dist_km:.1f} km"]
                        if float(active.get("payout_mult") or 1.0) > 1.0:
                            tags.append(f"{float(active['payout_mult']):.2g}×")
                        if clean_bonus > 0:
                            tags.append(f"tip +€{clean_bonus:.0f}")
                        if time_bonus > 0:
                            tags.append("on time")
                        if streak_bonus > 0:
                            tags.append(f"streak +{streak_pct}% (+€{streak_bonus:.0f})")
                        booking = dict(
                            kind="income",
                            category="wage",
                            amount=total_eur,
                            title=f"Ride · {p_name}",
                            detail=f"{dropoff_name} ({' · '.join(tags)})",
                            car_model=car_model,
                            game_clock=game_clock,
                        )
                        history = dict(
                            cargo=f"{p_name} · {stars:.1f}★",
                            tier=f"ride:{style_key}",
                            pickup_name=pickup_name,
                            dropoff_name=dropoff_name,
                            distance_km=dist_km,
                            base_eur=base_eur,
                            clean_bonus_eur=clean_bonus,
                            time_bonus_eur=time_bonus,
                            total_eur=total_eur,
                            receipt=safe_receipt(
                                self.db, active, base=base_eur, time_bonus=time_bonus, clean_bonus=clean_bonus,
                                total=total_eur, streak_bonus=streak_bonus, streak_pct=streak_pct,
                            ),
                            clean=clean,
                            on_time=on_time,
                            elapsed_sec=elapsed,
                            car_model=car_model,
                            game_clock=game_clock,
                        )
                        done_title = f"Ride Paid · +€{total_eur:,.0f}"
                        done_msg = f"{p_name} rated {stars:.1f}★ · {dropoff_name}"
                        if streak_bonus > 0:
                            done_msg += f" · Streak +{streak_pct}%"
                    else:
                        clean = bool(active.get("clean", True))
                        clean_bonus = float(active["clean_bonus_eur"]) if clean else 0.0
                        prev_streak = self.db.get_clean_streak()
                        streak_pct = prev_streak * CLEAN_STREAK_STEP_PCT if clean else 0
                        streak_bonus = _round10(base_eur * (streak_pct / 100.0)) if streak_pct > 0 else 0.0
                        new_streak = min(CLEAN_STREAK_MAX, prev_streak + 1) if clean else 0
                        total_eur = round(base_eur + clean_bonus + time_bonus + streak_bonus, 2)
                        tags = [f"{dist_km:.1f} km"]
                        if float(active.get("payout_mult") or 1.0) > 1.0:
                            tags.append(f"{float(active['payout_mult']):.2g}×")
                        if clean_bonus > 0:
                            tags.append("clean")
                        if time_bonus > 0:
                            tags.append("express")
                        if streak_bonus > 0:
                            tags.append(f"streak +{streak_pct}% (+€{streak_bonus:.0f})")
                        booking = dict(
                            kind="income",
                            category="wage",
                            amount=total_eur,
                            title=f"Job · {active['cargo']}",
                            detail=f"{dropoff_name} ({' · '.join(tags)})",
                            car_model=car_model,
                            game_clock=game_clock,
                        )
                        history = dict(
                            cargo=str(active["cargo"]),
                            tier=str(active.get("tier") or "mid"),
                            pickup_name=pickup_name,
                            dropoff_name=dropoff_name,
                            distance_km=dist_km,
                            base_eur=base_eur,
                            clean_bonus_eur=clean_bonus,
                            time_bonus_eur=time_bonus,
                            total_eur=total_eur,
                            receipt=safe_receipt(
                                self.db, active, base=base_eur, time_bonus=time_bonus, clean_bonus=clean_bonus,
                                total=total_eur, streak_bonus=streak_bonus, streak_pct=streak_pct,
                            ),
                            clean=clean,
                            on_time=on_time,
                            elapsed_sec=elapsed,
                            car_model=car_model,
                            game_clock=game_clock,
                        )
                        done_title = f"Delivery Paid · +€{total_eur:,.0f}"
                        done_msg = f"{active['cargo']} → {dropoff_name}"
                        if streak_bonus > 0:
                            done_msg += f" · Streak +{streak_pct}%"

                    # One transaction and once per job id: an error here is retried next tick, never paid twice.
                    tx, rec = self.db.settle_contract(
                        active.get("id"), transaction=booking, record=history, clean_streak=new_streak
                    )
                    completed_style = str(active.get("ride_style") or "")
                    completed_guest = str(active.get("passenger_name") or "")
                    self.active = None
                    self.latest_live = None
                    self._last_live_ts = None
                    self._last_haul_damage = None
                    self._ride_dmg_accum = 0.0
                    if tx is None:  # was paid before: close it quietly
                        events.append(
                            {"kind": "contract_already_settled", "job_type": job_type, "ride_style": completed_style}
                        )
                        return events, None
                    events.append(
                        {
                            "kind": "contract_completed",
                            "job_type": job_type,
                            "ride_style": completed_style,
                            "passenger_name": completed_guest,
                            "amount": total_eur,
                            "base_eur": base_eur,
                            "clean_bonus_eur": clean_bonus,
                            "time_bonus_eur": time_bonus,
                            "clean": clean,
                            "on_time": on_time,
                            "stars": stars if (is_taxi or is_ride) else None,
                            "btg_sec": btg if is_taxi else None,
                            "car_model": car_model,
                            "title": done_title,
                            "message": done_msg,
                            "icon": "🏁" if is_taxi else ("★" if is_ride else "✓"),
                            "streak_bonus_eur": 0.0 if is_taxi else streak_bonus,
                            "clean_streak": self.db.get_clean_streak(),
                            "record": rec,
                            "transaction": tx,
                        }
                    )
                    return events, None
        else:
            self._dwell_since = None

        disp_dist = int(round(dist / 5.0) * 5) if dist > 100.0 else int(round(dist))
        live: dict[str, Any] = {
            "job_type": job_type,
            "stage": stage,
            "stop_name": str(stop["name"]),
            "stop_radius_m": round(stop_r, 1),
            "distance_m": disp_dist,
            "in_zone": dist <= stop_r,
            "dwell_sec": round(dwell_sec, 1),
            "dwell_required_sec": STOP_DWELL_SEC,
            "elapsed_sec": int(active.get("elapsed_sec", 0.0)),
            "target_sec": active.get("target_sec"),
            "clean": bool(active.get("clean", True)),
            "tickets_hit": int(active.get("tickets_hit", 0)),
            "vehicle_locked": False,
        }
        if is_ride or is_taxi:
            sat = float(active.get("satisfaction", 100.0))
            live["satisfaction"] = int(round(sat))
            live["stars"] = satisfaction_to_stars(sat)
            live["mood_text"] = str(active.get("mood_text") or "")
            live["ride_style"] = str(active.get("ride_style") or ("tourist" if is_taxi else "chill"))
            if is_taxi:
                tcfg_live = RING_TAXI_STYLES.get(str(active.get("ride_style") or "tourist"), RING_TAXI_STYLES["tourist"])
                live["damage_taken"] = int(round(float(active.get("damage_taken") or 0.0)))
                live["max_new_damage"] = int(round(float(active.get("max_new_damage") or tcfg_live.get("max_new_damage") or LAP_MAX_NEW_DAMAGE)))
                live["off_track_count"] = int(active.get("off_track_count") or 0)
                live["max_off_tracks"] = active["max_off_tracks"] if "max_off_tracks" in active else tcfg_live.get("max_off_tracks")
                if active.get("btg_sec") is not None:
                    live["btg_sec"] = float(active["btg_sec"])
        self.latest_live = live
        return events, dict(live)
