"""
EifelRP — EifelRentals (Nordschleife Touristenfahrten Track Rentals)
====================================================================
Rent4Ring / RSRNurburg-inspired track-day rental agency located right at the
Touristenfahrten Garage & Devil's Diner parking lot:

  - Every unowned Tier 2–5 vehicle in the 77-car AC EVO dealership catalog can
    be rented. Booking is free: every confirmed lap is billed when it starts, by
    the track it is driven on (Nordschleife, or GP track for 30 % of that).
    A returned car without a single billed lap costs one GP lap.
  - Supports BOTH seamless flows:
      1. Book first in Garage -> Rentals, then swap into the car at AC EVO's
         Touristenfahrten Garage (free to cancel before pickup).
      2. Already seated in an unowned T2–T5 car at Touristenfahrten -> 1-tap
         "Rent Current Car" activates immediately.
  - Pickup and free return at three sites: the Touristenfahrten parking lot, the
    historic paddock and the garages in the GP pit lane.
  - Track-only geofence: allowed at the rental sites, on the Nordschleife and on
    the GP track. Driving out onto public Eifel roads triggers a live 45-second
    warning countdown, followed by escalating unauthorized road-use fines
    (€350 -> €500 -> €500 repossession) until returned.
  - Reset-proof damage tracking bills a proportional deductible on return (€0
    if returned clean with <= 5 pts new damage).
  - Rented cars are unlocked for Touristenfahrten laps, BTG personal bests,
    and NurbTaxi License Exam laps, while keeping street Courier/Rides/Taxi
    jobs gated to owned cars.
"""

from __future__ import annotations

from datetime import datetime, timezone
import math
import time
from typing import Any, Callable

from backend.car_catalog import (
    CAR_BY_ID,
    CAR_CATALOG,
    attach_car_specs,
    match_catalog_car,
    normalize_car_name,
    tier_info,
)
from backend.database import EifelDatabase
from backend.gp_track import PADDOCK_X, PADDOCK_Z, PIT_GARAGE_X, PIT_GARAGE_Z, is_at_paddock, is_at_pit_garage
from backend.nordschleife import _extract_damage as extract_car_damage
from backend.nordschleife import format_lap_time
from backend.telemetry import is_eifel_free_roam

# Touristenfahrten Parking Lot + Garage + Devil's Diner + Toll Chute geofence
# Verified against live ACE 0.10.2 coordinates: covers Garage bay (3962.6, 4844.5),
# Devil's Diner (3996.7, 4838.9), Lot throat (3968.0, 4832.0), East Lot (4054.0, 4838.0),
# and Toll Gate (3979.2, 4883.8), while excluding Devil's Diner Roundabout (z=4804.3),
# L93 SW/NE, and B258 South/East.
TF_LOT_CENTER_X = 4000.0
TF_LOT_CENTER_Z = 4852.0
TF_LOT_RADIUS_M = 78.0
TF_LOT_Z_MIN = 4812.0
TF_LOT_Z_MAX = 4912.0

TF_PICKUP_X = 3962.6
TF_PICKUP_Z = 4844.5

RENTABLE_TIERS: tuple[str, ...] = ("street", "sport", "super", "gt")
TRACK_NORD = "nordschleife"
TRACK_GP = "gp"
TRACK_LABELS: dict[str, str] = {TRACK_NORD: "Nordschleife", TRACK_GP: "GP"}
GP_LAP_SHARE = 0.30  # price of a GP lap as a share of the Nordschleife lap in the same car

OFF_ZONE_DEBOUNCE_SEC = 2.0
OFF_ZONE_GRACE_SEC = 45.0
OFF_ZONE_REPEAT_SEC = 60.0
OFF_ZONE_FINE_1_EUR = 350.0
OFF_ZONE_FINE_REPEAT_EUR = 500.0
OFF_ZONE_MAX_STRIKES = 3

RECOVERY_TOW_FEE_EUR = 150.0
CLEAN_DAMAGE_TOLERANCE = 5.0
MANUAL_RETURN_MAX_SPEED_KMH = 18.0
CAR_SWAP_DEBOUNCE_SEC = 1.0

TIER_DEDUCTIBLE_CAP: dict[str, float] = {
    "street": 450.0,
    "sport": 900.0,
    "super": 1800.0,
    "gt": 3000.0,
}
TIER_DAMAGE_RATE: dict[str, float] = {
    "street": 4.0,
    "sport": 7.0,
    "super": 13.0,
    "gt": 20.0,
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _round_10(val: float) -> float:
    return float(max(10, int(round(val / 10.0)) * 10))


def is_in_tf_lot(x: float, z: float) -> bool:
    """Return True when (x, z) lies inside the Touristenfahrten Parking Lot / Garage / Diner."""
    if z < TF_LOT_Z_MIN or z > TF_LOT_Z_MAX:
        return False
    return math.hypot(x - TF_LOT_CENTER_X, z - TF_LOT_CENTER_Z) <= TF_LOT_RADIUS_M


# Place names, not translated: they are also used as the name of the waypoint
RENTAL_SITES: tuple[dict[str, Any], ...] = (
    {"name": "Touristenfahrten Garage", "x": TF_PICKUP_X, "z": TF_PICKUP_Z},
    {"name": "Historisches Fahrerlager", "x": PADDOCK_X, "z": PADDOCK_Z},
    {"name": "GP Boxengasse", "x": PIT_GARAGE_X, "z": PIT_GARAGE_Z},
)


def rental_site_at(x: float, z: float) -> str:
    """Return the name of the rental site (pickup and free return) at (x, z), or ''."""
    if is_in_tf_lot(x, z):
        return RENTAL_SITES[0]["name"]
    if is_at_paddock(x, z):
        return RENTAL_SITES[1]["name"]
    if is_at_pit_garage(x, z):
        return RENTAL_SITES[2]["name"]
    return ""


def nearest_rental_site(x: float, z: float) -> dict[str, Any]:
    return min(RENTAL_SITES, key=lambda s: math.hypot(x - s["x"], z - s["z"]))


def compute_rental_quote(car: dict[str, Any]) -> dict[str, Any]:
    """Compute realistic Rent4Ring-style per-lap rates for both tracks & deductible cap."""
    tier = str(car.get("tier") or "street")
    price = float(car.get("price_eur") or 12000.0)
    if tier == "street":
        base = _round_10(max(160.0, min(320.0, 140.0 + price * 0.008)))
    elif tier == "sport":
        base = _round_10(max(320.0, min(520.0, 220.0 + price * 0.0075)))
    elif tier == "super":
        base = _round_10(max(600.0, min(1250.0, 380.0 + price * 0.006)))
    else:  # gt
        base = _round_10(max(1250.0, min(2600.0, 800.0 + price * 0.0042)))

    return {
        "lap_nord_eur": base,
        "lap_gp_eur": _round_10(base * GP_LAP_SHARE),
        "deductible_cap_eur": float(TIER_DEDUCTIBLE_CAP.get(tier, 900.0)),
        "damage_rate_eur": float(TIER_DAMAGE_RATE.get(tier, 7.0)),
    }


def compute_deductible(tier: str, cumulative_damage: float) -> float:
    """Calculate proportional damage deductible capped at tier maximum (€0 if clean)."""
    dmg = max(0.0, float(cumulative_damage))
    if dmg <= CLEAN_DAMAGE_TOLERANCE:
        return 0.0
    rate = float(TIER_DAMAGE_RATE.get(tier, 7.0))
    cap = float(TIER_DEDUCTIBLE_CAP.get(tier, 900.0))
    billable = max(0.0, dmg - CLEAN_DAMAGE_TOLERANCE)
    raw = min(cap, max(35.0, billable * rate))
    return float(round(raw, 0))


def _car_matches_rental(raw_model: str, rental: dict[str, Any] | None) -> bool:
    if not raw_model or not rental:
        return False
    cid = str(rental.get("catalog_id") or "")
    cat = match_catalog_car(raw_model)
    if cat is not None and cat["id"] == cid:
        return True
    norm_raw = normalize_car_name(raw_model)
    norm_name = normalize_car_name(str(rental.get("car_name") or ""))
    return bool(norm_raw and norm_name and norm_raw == norm_name)


def _upgrade_active(act: dict[str, Any]) -> dict[str, Any]:
    """Convert a rental saved by v0.3.0.3 or older. Its paid laps stay in `laps_remaining` and are driven
    without a new booking, on either track. After that every lap is billed like in a new rental."""
    car = CAR_BY_ID.get(str(act.get("catalog_id") or ""))
    quote = compute_rental_quote(car or {"tier": act.get("tier")})
    new = {k: v for k, v in act.items() if k not in ("addon_lap_eur", "overtime_lap_eur")}
    new["lap_nord_eur"], new["lap_gp_eur"] = quote["lap_nord_eur"], quote["lap_gp_eur"]
    new["laps_nord"], new["laps_gp"] = int(act.get("laps_completed") or 0), 0
    new["best_gp_sec"] = None
    if act.get("lap_running"):
        # Old saves take a paid lap off when it ends, new ones when it starts
        new["laps_remaining"] = max(0, int(act.get("laps_remaining") or 0) - 1)
        new["lap_track"] = TRACK_NORD
    return new


def _paid_for_laps(act: dict[str, Any]) -> float:
    return round(float(act.get("rental_fee_eur") or 0.0) + float(act.get("overtime_fee_eur") or 0.0), 2)


def _capped_note(due: float, paid: float) -> str:
    """Say what was really charged if the balance did not cover a fee, else ''."""
    return f" · charged €{paid:,.0f} (balance used up)" if paid < due else ""


class RentalEngine:
    """Manages EifelRentals Nordschleife track rentals, geofence fines & returns."""

    def __init__(
        self,
        db: EifelDatabase,
        *,
        is_on_track_fn: Callable[[float, float], bool] | None = None,
        is_on_gp_fn: Callable[[float, float], bool] | None = None,
    ) -> None:
        self.db = db
        self._is_on_track_fn = is_on_track_fn
        self._is_on_gp_fn = is_on_gp_fn
        self.active: dict[str, Any] | None = db.get_active_rental()
        if self.active is not None and "lap_gp_eur" not in self.active:
            self.active = _upgrade_active(self.active)
            db.set_active_rental(self.active)
        self.last_receipt: dict[str, Any] | None = None

        # Runtime live tracking state (non-persisted high-frequency counters)
        self._last_tick_ts: float | None = None
        self._last_damage: float | None = None
        self._off_zone_debounce: float = 0.0
        self._off_zone_warned: bool = False
        self._off_zone_countdown: float = 0.0
        self._car_mismatch_sec: float = 0.0
        self._last_in_lot: bool = True
        self._last_xz: tuple[float, float] = (TF_PICKUP_X, TF_PICKUP_Z)
        self._last_zone_name: str = "lot"
        self.latest_live: dict[str, Any] = self._build_live_status()

    def _is_on_track(self, x: float, z: float) -> bool:
        if callable(self._is_on_track_fn):
            try:
                return bool(self._is_on_track_fn(x, z))
            except Exception:
                return False
        return False

    def _track_at(self, x: float, z: float) -> str:
        """Return which track (x, z) lies on, or ''."""
        if not self._is_on_track(x, z):
            return ""
        return TRACK_GP if callable(self._is_on_gp_fn) and self._is_on_gp_fn(x, z) else TRACK_NORD

    def affordable_laps(self) -> str:
        """Which laps the balance still covers: 'all', 'gp' or 'none'. Laps paid in advance need no money."""
        act = self.active
        if not act or int(act.get("laps_remaining") or 0) > 0:
            return "all"
        balance = float(self.db.get_wallet()["balance"])
        if balance >= float(act["lap_nord_eur"]):
            return "all"
        return "gp" if balance >= float(act["lap_gp_eur"]) else "none"

    def _charge(self, amount: float, **booking: Any) -> float:
        """Book a fee, but never more than the balance holds. The rest is waived. Returns what was booked.
        Call it inside the transaction that also saves the state the fee belongs to."""
        balance = math.floor(float(self.db.get_wallet()["balance"]) * 100.0 + 1e-6) / 100.0
        paid = round(max(0.0, min(float(amount), balance)), 2)
        if paid > 0.0:
            self.db.record_transaction(amount=-paid, **booking)
        return paid

    def _credit_note(self) -> list[str]:
        note = {"gp": "balance only covers a GP lap", "none": "balance covers no further lap"}.get(self.affordable_laps())
        return [note] if note else []

    def _reset_runtime(self) -> None:
        self._last_tick_ts = None
        self._last_damage = None
        self._off_zone_debounce = 0.0
        self._off_zone_warned = False
        self._off_zone_countdown = 0.0
        self._car_mismatch_sec = 0.0
        self._last_in_lot = True
        self._last_zone_name = "lot"

    def _persist_active(self) -> None:
        self.db.set_active_rental(self.active)

    def _build_live_status(self, *, in_lot: bool | None = None, on_track: bool | None = None) -> dict[str, Any]:
        act = self.active
        if not act:
            return {
                "has_rental": False,
                "status": "none",
                "in_lot": bool(in_lot) if in_lot is not None else False,
                "on_track": bool(on_track) if on_track is not None else False,
                "track": "",
                "site": "",
                "nearest_site": dict(RENTAL_SITES[0]),
                "off_zone_warned": False,
                "off_zone_countdown_sec": 0.0,
                "off_zone_strikes": 0,
                "est_deductible_eur": 0.0,
                "can_return_free": False,
            }
        tier = str(act.get("tier") or "street")
        dmg = float(act.get("cumulative_damage") or 0.0)
        est_ded = compute_deductible(tier, dmg)
        lot_flag = self._last_in_lot if in_lot is None else bool(in_lot)
        trk_flag = (self._last_zone_name == "track") if on_track is None else bool(on_track)
        x, z = self._last_xz
        return {
            "has_rental": True,
            "status": str(act.get("status") or "reserved"),
            "catalog_id": str(act.get("catalog_id") or ""),
            "car_name": str(act.get("car_name") or ""),
            "tier": tier,
            "tier_code": str(act.get("tier_code") or "T2"),
            "laps_completed": int(act.get("laps_completed") or 0),
            "laps_nord": int(act.get("laps_nord") or 0),
            "laps_gp": int(act.get("laps_gp") or 0),
            "best_lap_sec": act.get("best_lap_sec"),
            "best_gp_sec": act.get("best_gp_sec"),
            "laps_remaining": int(act.get("laps_remaining") or 0),
            "laps_fee_eur": _paid_for_laps(act),
            "affordable": self.affordable_laps(),
            "cumulative_damage": round(dmg, 1),
            "est_deductible_eur": est_ded,
            "fines_eur": round(float(act.get("fines_eur") or 0.0), 2),
            "in_lot": lot_flag,
            "on_track": trk_flag,
            "track": self._track_at(x, z) if trk_flag else "",
            "site": rental_site_at(x, z) if lot_flag else "",
            "nearest_site": dict(nearest_rental_site(x, z)),
            "off_zone_warned": bool(self._off_zone_warned),
            "off_zone_countdown_sec": int(math.ceil(max(0.0, self._off_zone_countdown))) if self._off_zone_warned else 0,
            "off_zone_strikes": int(act.get("off_zone_strikes") or 0),
            "can_return_free": bool(act.get("status") == "active" and lot_flag),
        }

    def reset_all(self) -> None:
        self.db.clear_rentals()
        self.active = None
        self.last_receipt = None
        self._reset_runtime()
        self.latest_live = self._build_live_status()

    def is_model_active_rental(self, raw_model: str) -> dict[str, Any] | None:
        """Return active rental dict if `raw_model` matches the player's currently rented car."""
        if not self.active:
            return None
        if _car_matches_rental(raw_model, self.active):
            return self.active
        return None

    def get_snapshot(
        self,
        *,
        owned_catalog_ids: set[str],
        telemetry: dict[str, Any] | None = None,
        pi_overrides: dict[str, int] | None = None,
        include_fleet: bool = True,
    ) -> dict[str, Any]:
        in_lot = False
        on_track = False
        raw_model = ""
        if telemetry and telemetry.get("connected") and is_eifel_free_roam(telemetry):
            car = telemetry.get("car") or {}
            x, z = float(car.get("x") or 0.0), float(car.get("z") or 0.0)
            in_lot = bool(rental_site_at(x, z))
            on_track = self._is_on_track(x, z)
            self._last_xz = (x, z)
            raw_model = str((telemetry.get("driver") or {}).get("car_model") or "").strip()

        quick_rent_car: dict[str, Any] | None = None
        if not self.active and raw_model:
            cat = match_catalog_car(raw_model)
            if cat is not None and cat["tier"] in RENTABLE_TIERS and cat["id"] not in owned_catalog_ids:
                ov = (pi_overrides or {}).get(cat["id"])
                enriched = attach_car_specs(cat, cat["id"], pi_override=ov)
                quick_rent_car = {
                    **enriched,
                    "quote": compute_rental_quote(cat),
                    "in_lot": in_lot,
                }

        snap: dict[str, Any] = {
            "active": dict(self.active) if self.active else None,
            "live": self._build_live_status(in_lot=in_lot, on_track=on_track),
            "quick_rent": quick_rent_car,
            "last_receipt": dict(self.last_receipt) if self.last_receipt else None,
            "history": self.db.list_rental_history(limit=12),
            "sites": [dict(s) for s in RENTAL_SITES],
            "rules": {
                "grace_sec": int(OFF_ZONE_GRACE_SEC),
                "fine_first_eur": OFF_ZONE_FINE_1_EUR,
                "fine_repeat_eur": OFF_ZONE_FINE_REPEAT_EUR,
                "recovery_fee_eur": RECOVERY_TOW_FEE_EUR,
                "clean_dmg_tol": CLEAN_DAMAGE_TOLERANCE,
            },
        }
        if include_fleet:
            fleet: list[dict[str, Any]] = []
            for c in CAR_CATALOG:
                if c["tier"] not in RENTABLE_TIERS:
                    continue
                if c["id"] in owned_catalog_ids:
                    continue
                ov = (pi_overrides or {}).get(c["id"])
                enriched = attach_car_specs(c, c["id"], pi_override=ov)
                fleet.append({**enriched, "quote": compute_rental_quote(c)})
            snap["fleet"] = fleet
        return snap

    def book_rental(
        self,
        catalog_id: str,
        *,
        owned_catalog_ids: set[str],
        telemetry: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Book a track rental. Free of charge, laps are billed one by one as they start."""
        if self.active is not None:
            raise ValueError(
                f"You already have an active rental ({self.active['car_name']}). Return or cancel it first."
            )
        cid = str(catalog_id or "").strip()
        car = CAR_BY_ID.get(cid)
        if car is None:
            raise ValueError(f"Unknown vehicle '{cid}'.")
        if car["tier"] not in RENTABLE_TIERS:
            raise ValueError("Only Tier 2–5 vehicles are offered through EifelRentals.")
        if cid in owned_catalog_ids:
            raise ValueError(f"You already own the {car['name']} — drive it free from My Cars!")

        quote = compute_rental_quote(car)
        nord_fee, gp_fee = float(quote["lap_nord_eur"]), float(quote["lap_gp_eur"])
        balance = float(self.db.get_wallet()["balance"])
        if balance < gp_fee:  # the least a rental costs
            raise ValueError(f"Need €{gp_fee - balance:,.0f} more in EifelBank to rent the {car['name']}.")

        # Check whether player is ALREADY seated in this car at a rental site or on the track!
        immediate_active = False
        init_dmg = 0.0
        if telemetry and telemetry.get("connected") and is_eifel_free_roam(telemetry):
            raw_model = str((telemetry.get("driver") or {}).get("car_model") or "").strip()
            car_obj = telemetry.get("car") or {}
            x, z = float(car_obj.get("x") or 0.0), float(car_obj.get("z") or 0.0)
            in_zone = bool(rental_site_at(x, z)) or self._is_on_track(x, z)
            if in_zone and _car_matches_rental(raw_model, {"catalog_id": cid, "car_name": car["name"]}):
                immediate_active = True
                if telemetry.get("physics_valid", True) is not False:
                    init_dmg = extract_car_damage(car_obj)

        t_meta = tier_info(car["tier"])
        now_iso = _utc_now()
        booked = {
            "catalog_id": cid,
            "car_name": car["name"],
            "make": str(car.get("make") or ""),
            "tier": car["tier"],
            "tier_code": t_meta["code"],
            "tier_label": t_meta["label"],
            "status": "active" if immediate_active else "reserved",
            "lap_nord_eur": nord_fee,
            "lap_gp_eur": gp_fee,
            "laps_booked": 0,  # billed laps, more than laps_completed if some did not count
            "laps_completed": 0,
            "laps_nord": 0,
            "laps_gp": 0,
            "laps_remaining": 0,  # laps paid in advance, only from rentals of v0.3.0.3 and older
            "overtime_laps": 0,
            "rental_fee_eur": 0.0,
            "overtime_fee_eur": 0.0,
            "deductible_cap_eur": quote["deductible_cap_eur"],
            "cumulative_damage": 0.0,
            "fines_eur": 0.0,
            "off_zone_strikes": 0,
            "best_lap_sec": None,
            "best_gp_sec": None,
            "booked_at": now_iso,
            "started_at": now_iso if immediate_active else "",
        }
        self.db.set_active_rental(booked)
        self._reset_runtime()
        self.last_receipt = None
        self.active = booked
        if immediate_active:
            self._last_damage = init_dmg
            self._last_in_lot = bool(rental_site_at(x, z))
            self._last_xz = (x, z)
        self.latest_live = self._build_live_status()

        if immediate_active:
            ev = {
                "kind": "rental_started",
                "title": "Rental Active · Keys Live",
                "message": " · ".join(
                    [car["name"], f"Nordschleife lap €{nord_fee:,.0f}", f"GP lap €{gp_fee:,.0f}", *self._credit_note()]
                ),
                "icon": "🔑",
                "car_name": car["name"],
                "tier_code": t_meta["code"],
                "lap_nord_eur": nord_fee,
                "lap_gp_eur": gp_fee,
            }
        else:
            ev = {
                "kind": "rental_reserved",
                "title": "Rental Reserved",
                "message": f"{car['name']} — switch into it at a rental site to start. Cancelling before pickup is free.",
                "icon": "🎟",
                "car_name": car["name"],
                "tier_code": t_meta["code"],
                "lap_nord_eur": nord_fee,
                "lap_gp_eur": gp_fee,
            }
        return dict(self.active), ev

    def cancel_reservation(self, *, telemetry: dict[str, Any] | None = None) -> dict[str, Any]:
        """Cancel a reserved rental before pickup, free of charge. Refunds the lap pack of a v0.3.0.3 booking."""
        act = self.active
        if not act:
            raise ValueError("No active rental to cancel.")
        if act.get("status") != "reserved":
            raise ValueError("Rental is already active — use Return Rental at a rental site.")

        refund = float(act.get("rental_fee_eur") or 0.0)
        game_clock = str(((telemetry or {}).get("clock") or {}).get("formatted") or "")
        with self.db.transaction():  # refund and removal together, never a second refund
            if refund > 0.0:
                self.db.record_transaction(
                    kind="rental_refund",
                    category="refund",
                    amount=refund,
                    title=f"EifelRentals Refund · {act['car_name']}",
                    detail="Cancelled before pickup (100% refund)",
                    car_model=str(act.get("car_name") or ""),
                    game_clock=game_clock,
                )
            self.db.set_active_rental(None)
        car_name = str(act["car_name"])
        self.active = None
        self._reset_runtime()
        self.latest_live = self._build_live_status()
        return {
            "kind": "rental_cancelled",
            "title": "Reservation Cancelled",
            "message": f"Refunded €{refund:,.0f} for {car_name}." if refund > 0.0 else f"{car_name} · no charge",
            "icon": "↩",
            "car_name": car_name,
            "refund_eur": refund,
        }

    def _finalize_return(
        self,
        *,
        return_reason: str,
        charge_recovery: bool,
        game_clock: str,
        act: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        """Charge and close the rental. Fees, receipt and removal are saved together, so a failure
        leaves the rental as it was and a retry cannot charge twice. `act` overrides `self.active`
        for a caller that has not stored its changes yet."""
        act = act if act is not None else self.active
        assert act is not None
        tier = str(act.get("tier") or "street")
        car_name = str(act.get("car_name") or "Rental Car")
        dmg_pts = round(float(act.get("cumulative_damage") or 0.0), 1)
        deductible_due = compute_deductible(tier, dmg_pts)
        recovery_due = RECOVERY_TOW_FEE_EUR if charge_recovery else 0.0

        min_due = 0.0 if _paid_for_laps(act) > 0.0 else float(act.get("lap_gp_eur") or 0.0)
        overtime_fee = float(act.get("overtime_fee_eur") or 0.0)
        fines_eur = float(act.get("fines_eur") or 0.0)
        fines_due = float(act.get("fines_due_eur", fines_eur) or 0.0)

        with self.db.transaction():
            # The balance is used up in this order: minimum fee, damage, recovery tow
            min_fee = self._charge(
                min_due,
                kind="rental",
                category="rent",
                title=f"EifelRentals Minimum Fee · {car_name}",
                detail="Returned without a lap (price of one GP lap)",
                car_model=car_name,
                game_clock=game_clock,
            )
            deductible = self._charge(
                deductible_due,
                kind="rental_damage",
                category="repair",
                title=f"EifelRentals Damage · {car_name}",
                detail=f"{dmg_pts:.0f} dmg pts (max cap €{float(act.get('deductible_cap_eur') or 0):,.0f})",
                car_model=car_name,
                game_clock=game_clock,
            )
            recovery_fee = self._charge(
                recovery_due,
                kind="rental_fine",
                category="fine",
                title=f"EifelRentals Recovery · {car_name}",
                detail="Returned away from the rental sites",
                car_model=car_name,
                game_clock=game_clock,
            )
            rental_fee = round(float(act.get("rental_fee_eur") or 0.0) + min_fee, 2)
            total_cost = round(rental_fee + overtime_fee + deductible + fines_eur + recovery_fee, 2)

            receipt = self.db.record_rental_history(
                {
                    "catalog_id": act.get("catalog_id"),
                    "car_name": car_name,
                    "tier": tier,
                    "laps_booked": act.get("laps_booked"),
                    "laps_completed": act.get("laps_completed"),
                    "overtime_laps": act.get("overtime_laps"),
                    "rental_fee_eur": rental_fee,
                    "overtime_fee_eur": overtime_fee,
                    "damage_pts": dmg_pts,
                    "deductible_eur": deductible,
                    "fines_eur": fines_eur,
                    "recovery_fee_eur": recovery_fee,
                    "total_cost_eur": total_cost,
                    "best_lap_sec": act.get("best_lap_sec"),
                    "return_reason": return_reason,
                    "started_at": act.get("started_at") or act.get("booked_at") or _utc_now(),
                }
            )
            self.db.set_active_rental(None)
        # The history has no columns per track, so the split is only part of this receipt
        for key in ("laps_nord", "laps_gp"):
            receipt[key] = int(act.get(key) or 0)
        receipt["best_gp_sec"] = act.get("best_gp_sec")
        receipt["min_fee_eur"] = min_fee
        # The history stores what was booked. What was due stands here, it is more if the balance ran out
        receipt["min_fee_due_eur"] = min_due
        receipt["deductible_due_eur"] = deductible_due
        receipt["recovery_due_eur"] = recovery_due
        receipt["fines_due_eur"] = fines_due
        self.last_receipt = receipt
        self.active = None
        self._reset_runtime()
        self.latest_live = self._build_live_status()

        parts: list[str] = []
        for track, key in ((TRACK_NORD, "laps_nord"), (TRACK_GP, "laps_gp")):
            if receipt[key]:
                parts.append(f"{TRACK_LABELS[track]}: {receipt[key]} lap{'s' if receipt[key] != 1 else ''}")
        if not parts:
            parts.append("0 laps")
        if min_due > 0.0:
            parts.append(f"€{min_due:,.0f} minimum fee{_capped_note(min_due, min_fee)}")
        if deductible_due > 0.0:
            parts.append(f"€{deductible_due:,.0f} damage deductible{_capped_note(deductible_due, deductible)}")
        else:
            parts.append("Clean return (€0 damage)")
        if recovery_due > 0.0:
            parts.append(f"€{recovery_due:,.0f} recovery tow{_capped_note(recovery_due, recovery_fee)}")
        if fines_eur < fines_due:
            parts.append(f"€{fines_due:,.0f} off-route fines{_capped_note(fines_due, fines_eur)}")

        is_repo = return_reason == "repossessed"
        ev = {
            "kind": "rental_repossessed" if is_repo else "rental_returned",
            "title": "Rental Repossessed!" if is_repo else f"Rental Returned · {car_name}",
            "message": " · ".join(parts),
            "icon": "⚠" if is_repo else "✓",
            "variant": "blitzer" if (is_repo or deductible_due > 0.0 or recovery_due > 0.0) else "default",
            "receipt": receipt,
        }
        return receipt, ev

    def return_rental(
        self,
        *,
        telemetry: dict[str, Any] | None = None,
        force_away: bool = False,
    ) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """Return an active rental (free at a rental site, €150 tow if away)."""
        act = self.active
        if not act:
            raise ValueError("No active rental to return.")
        if act.get("status") == "reserved":
            ev = self.cancel_reservation(telemetry=telemetry)
            return None, ev

        in_lot = False
        site = nearest_rental_site(*self._last_xz)["name"]
        speed_kmh = 0.0
        game_clock = ""
        if telemetry and telemetry.get("connected"):
            game_clock = str((telemetry.get("clock") or {}).get("formatted") or "")
            car = telemetry.get("car") or {}
            speed_kmh = float(car.get("speed_kmh") or 0.0)
            if is_eifel_free_roam(telemetry):
                x, z = float(car.get("x") or 0.0), float(car.get("z") or 0.0)
                in_lot = bool(rental_site_at(x, z))
                site = nearest_rental_site(x, z)["name"]

        if in_lot and speed_kmh > MANUAL_RETURN_MAX_SPEED_KMH:
            raise ValueError("Slow down and park at the rental site to return your rental.")
        if not in_lot and not force_away:
            raise ValueError(
                f"Drive to a rental site for a free return (nearest: {site}), "
                f"or use Remote Tow Return (€{RECOVERY_TOW_FEE_EUR:.0f} fee)."
            )

        return self._finalize_return(
            return_reason="returned_lot" if in_lot else "returned_tow",
            charge_recovery=not in_lot,
            game_clock=game_clock,
        )

    @property
    def lap_running(self) -> bool:
        """A confirmed lap is under way. It is paid however it ends, even across a restart."""
        return bool(self.active and self.active.get("lap_running"))

    @property
    def lap_track(self) -> str:
        """Track of the running lap: TRACK_NORD, TRACK_GP or ''."""
        return str((self.active or {}).get("lap_track") or TRACK_NORD) if self.lap_running else ""

    def on_lap_started(self, *, car_model: str, game_clock: str = "", track: str = TRACK_NORD) -> list[dict[str, Any]]:
        """Bill the confirmed lap by its track. A lap paid in advance (v0.3.0.3) is used up instead.

        Laps never take the balance below zero. If it does not cover the price, nothing is booked or saved and
        the event `rental_lap_unpaid` tells the caller to drop the lap."""
        act = self.active
        if not act or act.get("status") != "active":
            return []
        if not _car_matches_rental(car_model, act):
            return []
        new = dict(act)
        new["lap_running"] = True
        new["lap_track"] = track
        prepaid = int(act.get("laps_remaining") or 0)
        if prepaid > 0:
            new["laps_remaining"] = prepaid - 1
            self.db.set_active_rental(new)
            act.update(new)
            self.latest_live = self._build_live_status()
            return []

        fee = float(act["lap_gp_eur"] if track == TRACK_GP else act["lap_nord_eur"])
        if float(self.db.get_wallet()["balance"]) < fee:
            return [
                {
                    "kind": "rental_lap_unpaid",
                    "title": f"Not enough money for a {TRACK_LABELS[track]} lap",
                    "message": f"Please return the rental car (nearest: {nearest_rental_site(*self._last_xz)['name']})"
                    " · this lap does not count",
                    "icon": "⚠",
                    "variant": "blitzer",
                }
            ]
        new["laps_booked"] = int(act.get("laps_booked") or 0) + 1
        new["rental_fee_eur"] = round(float(act.get("rental_fee_eur") or 0.0) + fee, 2)
        label = TRACK_LABELS[track]
        with self.db.transaction():  # fee and lap together
            self.db.record_transaction(
                kind="rental",
                category="rent",
                amount=-fee,
                title=f"EifelRentals {label} Lap · {act['car_name']}",
                detail="Billed when the lap started",
                car_model=str(act.get("car_name") or ""),
                game_clock=game_clock,
            )
            self.db.set_active_rental(new)
        act.update(new)
        self.latest_live = self._build_live_status()
        return [
            {
                "kind": "rental_lap_billed",
                "title": f"{label} Lap · -€{fee:,.0f}",
                "message": f"{act['car_name']} · €{_paid_for_laps(act):,.0f} for laps so far",
                "icon": "🔑",
                "economy_changed": True,
            }
        ]

    def on_lap_completed(
        self,
        *,
        lap_time_sec: float,
        valid: bool,
        car_model: str,
        game_clock: str = "",
        track: str = TRACK_NORD,
    ) -> list[dict[str, Any]]:
        """Count a finished lap of a rented car. `lap_time_sec` 0 means a lap without a time."""
        act = self.active
        if not act or act.get("status") != "active":
            return []
        if not _car_matches_rental(car_model, act):
            return []

        laps_key, best_key = ("laps_gp", "best_gp_sec") if track == TRACK_GP else ("laps_nord", "best_lap_sec")
        new = dict(act)
        new["lap_running"] = False
        new["laps_completed"] = int(act.get("laps_completed") or 0) + 1
        new[laps_key] = int(act.get(laps_key) or 0) + 1
        timed = valid and lap_time_sec > 0.0
        if timed and (act.get(best_key) is None or lap_time_sec < float(act[best_key])):
            new[best_key] = round(float(lap_time_sec), 2)
        self.db.set_active_rental(new)
        act.update(new)
        self.latest_live = self._build_live_status()

        done = int(act[laps_key])
        parts = [str(act["car_name"]), f"{done} lap{'s' if done != 1 else ''}"]
        if act.get(best_key):
            parts.append(f"best lap {format_lap_time(float(act[best_key]))}")
        parts += self._prepaid_note() + self._credit_note()
        label = TRACK_LABELS[track]
        return [
            {
                "kind": "rental_lap_done",
                "title": f"{label} Lap · {format_lap_time(lap_time_sec)}" if timed else f"{label} Lap Complete",
                "message": " · ".join(parts),
                "icon": "🏁",
            }
        ]

    def _prepaid_note(self) -> list[str]:
        rem = int((self.active or {}).get("laps_remaining") or 0)
        return [f"{rem} prepaid lap{'s' if rem != 1 else ''} left"] if rem else []

    def on_lap_aborted(self, *, reason: str = "") -> list[dict[str, Any]]:
        """A confirmed lap ended without the finish: it stays paid, but is not counted as completed."""
        act = self.active
        if not act or not act.get("lap_running"):
            return []
        label = TRACK_LABELS[self.lap_track]
        new = dict(act)
        new["lap_running"] = False
        self.db.set_active_rental(new)
        act.update(new)
        self.latest_live = self._build_live_status()
        return [
            {
                "kind": "rental_lap_lost",
                "title": f"{label} Lap Not Counted",
                "message": " · ".join([reason or "Lap ended early", "the lap stays paid", *self._prepaid_note(), *self._credit_note()]),
                "icon": "✕",
            }
        ]

    def update(self, frame: dict[str, Any], *, now: float | None = None) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        """Advance rental pickup detection, damage accumulator, car-swap auto-return & geofence fines."""
        t = time.monotonic() if now is None else float(now)
        dt = 0.0 if self._last_tick_ts is None else max(0.0, min(1.0, t - self._last_tick_ts))
        self._last_tick_ts = t

        act = self.active
        if not act:
            self.latest_live = self._build_live_status()
            return [], self.latest_live

        if not frame.get("connected") or not is_eifel_free_roam(frame):
            self.latest_live = self._build_live_status()
            return [], self.latest_live

        car = frame.get("car") or {}
        x = float(car.get("x") or 0.0)
        z = float(car.get("z") or 0.0)
        if abs(x) < 1.0 and abs(z) < 1.0:
            self.latest_live = self._build_live_status()
            return [], self.latest_live

        raw_model = str((frame.get("driver") or {}).get("car_model") or "").strip()
        game_clock = str((frame.get("clock") or {}).get("formatted") or "")
        site_name = nearest_rental_site(x, z)["name"]
        in_lot = bool(rental_site_at(x, z))
        on_track = self._is_on_track(x, z)
        self._last_xz = (x, z)
        in_zone = in_lot or on_track
        matches_car = _car_matches_rental(raw_model, act)
        events: list[dict[str, Any]] = []

        # 1. Reserved -> Active pickup once player switches into the booked car at a rental site
        if act.get("status") == "reserved":
            if matches_car and in_zone:
                act["status"] = "active"
                act["started_at"] = _utc_now()
                self._last_damage = extract_car_damage(car) if frame.get("physics_valid", True) is not False else 0.0
                self._last_in_lot = in_lot
                self._last_zone_name = "lot" if in_lot else "track"
                self._persist_active()
                events.append(
                    {
                        "kind": "rental_picked_up",
                        "title": f"Rental Active · {act['car_name']}",
                        "message": " · ".join(
                            [
                                f"Nordschleife lap €{float(act['lap_nord_eur']):,.0f}",
                                f"GP lap €{float(act['lap_gp_eur']):,.0f}",
                                *self._credit_note(),
                            ]
                        ),
                        "icon": "🔑",
                        "car_name": str(act["car_name"]),
                        "tier_code": str(act.get("tier_code") or "T2"),
                        "lap_nord_eur": float(act["lap_nord_eur"]),
                        "lap_gp_eur": float(act["lap_gp_eur"]),
                    }
                )
            self.latest_live = self._build_live_status(in_lot=in_lot, on_track=on_track)
            return events, self.latest_live

        # 2. Active rental: auto-return if player switches into a different car (debounced 1.0 s)
        if raw_model and not matches_car:
            self._car_mismatch_sec += dt
            if self._car_mismatch_sec >= CAR_SWAP_DEBOUNCE_SEC:
                # Free return if swapped at a rental site (either now or right before entering garage)
                charge_tow = not (in_lot or self._last_in_lot)
                _receipt, ret_ev = self._finalize_return(
                    return_reason="returned_swap_lot" if not charge_tow else "returned_swap_away",
                    charge_recovery=charge_tow,
                    game_clock=game_clock,
                )
                ret_ev["economy_changed"] = True
                events.append(ret_ev)
                return events, self.latest_live
            self.latest_live = self._build_live_status(in_lot=in_lot, on_track=on_track)
            return events, self.latest_live
        else:
            self._car_mismatch_sec = 0.0

        self._last_in_lot = in_lot
        self._last_zone_name = "lot" if in_lot else ("track" if on_track else "public")

        # 3. Reset-proof cumulative damage tracking while driving live (not paused)
        is_driving_live = bool(frame.get("live", True)) and str(frame.get("status") or "").upper() == "LIVE"
        if is_driving_live and frame.get("physics_valid", True) is not False:
            cur_dmg = extract_car_damage(car)
            if self._last_damage is None:
                self._last_damage = cur_dmg
            elif cur_dmg > self._last_damage + 0.4:
                delta = cur_dmg - self._last_damage
                # Ignore impossible single-tick telemetry corruption spikes > 600
                if delta <= 600.0:
                    act["cumulative_damage"] = round(float(act.get("cumulative_damage") or 0.0) + delta, 1)
                    self._persist_active()
                self._last_damage = cur_dmg
            elif cur_dmg < self._last_damage - 10.0:
                # Car was reset/repaired mid-rental — keep already-accrued damage on the inspection sheet!
                self._last_damage = cur_dmg

        # 4. Track-only geofence: warn & fine if driving out onto public Eifel roads!
        if not is_driving_live:
            # Never tick down the return countdown while paused in ACE's menu
            self.latest_live = self._build_live_status(in_lot=in_lot, on_track=on_track)
            return events, self.latest_live

        if in_zone:
            self._off_zone_debounce = 0.0
            if self._off_zone_warned:
                self._off_zone_warned = False
                self._off_zone_countdown = 0.0
                events.append(
                    {
                        "kind": "rental_back_in_zone",
                        "title": "Back in Rental Zone",
                        "message": f"{act['car_name']} tracker cleared — return warning cancelled.",
                        "icon": "✓",
                    }
                )
        else:
            self._off_zone_debounce += dt
            if not self._off_zone_warned and self._off_zone_debounce >= OFF_ZONE_DEBOUNCE_SEC:
                self._off_zone_warned = True
                self._off_zone_countdown = OFF_ZONE_GRACE_SEC
                events.append(
                    {
                        "kind": "rental_off_zone_warning",
                        "title": "Return Rental · Track Only!",
                        "message": (
                            f"You left the track in {act['car_name']}! Return to the track or a rental site "
                            f"(nearest: {site_name}) within {int(OFF_ZONE_GRACE_SEC)}s to avoid a €{OFF_ZONE_FINE_1_EUR:.0f} fine."
                        ),
                        "icon": "⚠",
                        "variant": "blitzer",
                    }
                )
            elif self._off_zone_warned:
                self._off_zone_countdown = max(0.0, self._off_zone_countdown - dt)
                if self._off_zone_countdown <= 0.0:
                    strikes = int(act.get("off_zone_strikes") or 0) + 1
                    fine = OFF_ZONE_FINE_1_EUR if strikes == 1 else OFF_ZONE_FINE_REPEAT_EUR
                    new = dict(act)
                    new["off_zone_strikes"] = strikes
                    fined = float(act.get("fines_eur") or 0.0)
                    new["fines_due_eur"] = round(float(act.get("fines_due_eur", fined) or 0.0) + fine, 2)
                    repo_ev = None
                    # Fine and its strike (or the repossession that follows) are saved together.
                    with self.db.transaction():
                        paid = self._charge(
                            fine,
                            kind="rental_fine",
                            category="fine",
                            title=f"EifelRentals Fine · {act['car_name']}",
                            detail=f"Unauthorized public road use (Strike {strikes}/{OFF_ZONE_MAX_STRIKES})",
                            car_model=str(act.get("car_name") or ""),
                            game_clock=game_clock,
                        )
                        new["fines_eur"] = round(fined + paid, 2)
                        if strikes >= OFF_ZONE_MAX_STRIKES:
                            _receipt, repo_ev = self._finalize_return(
                                return_reason="repossessed",
                                charge_recovery=True,
                                game_clock=game_clock,
                                act=new,
                            )
                        else:
                            self.db.set_active_rental(new)
                    if repo_ev is not None:
                        repo_ev["economy_changed"] = True
                        events.append(repo_ev)
                        return events, self.latest_live
                    else:
                        act.update(new)
                        self._off_zone_countdown = OFF_ZONE_REPEAT_SEC
                        events.append(
                            {
                                "kind": "rental_off_zone_fine",
                                "title": f"Rental Fine · {'-' if paid == fine else ''}€{fine:.0f}!",
                                "message": (
                                    f"Public road violation ({strikes}/{OFF_ZONE_MAX_STRIKES}) — "
                                    f"return to the track or {site_name} within {int(OFF_ZONE_REPEAT_SEC)}s!{_capped_note(fine, paid)}"
                                ),
                                "icon": "🚨",
                                "variant": "blitzer",
                                "economy_changed": True,
                                "car_name": str(act["car_name"]),
                                "fine_eur": fine,
                                "charged_eur": paid,
                                "off_zone_strikes": strikes,
                                "site": site_name,
                            }
                        )

        self.latest_live = self._build_live_status(in_lot=in_lot, on_track=on_track)
        return events, self.latest_live
