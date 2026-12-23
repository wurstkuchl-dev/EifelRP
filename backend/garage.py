"""
EifelRP — Phase 4A Zero-to-Hero Virtual Garage & Dealership Engine
====================================================================
Strictly external and read-only: tracks virtual car ownership in SQLite,
matches live `driver.car_model` against owned entries (with 1-tap alias
linking and custom-car purchasing for any future/modded ACE variant outside
the 77-car catalog), flushes per-car mileage & completed job counts, and
enforces Zero-to-Hero ownership gating + tier payout multipliers on jobs.
"""

from __future__ import annotations

import math
from typing import Any

from backend.car_catalog import (
    CAR_BY_ID,
    CAR_CATALOG,
    CAR_TIERS,
    RESALE_RATIO,
    TIER_ORDER,
    attach_car_specs,
    has_passenger_seat,
    make_custom_catalog_id,
    match_catalog_car,
    normalize_car_name,
    tier_info,
)
from backend.database import EifelDatabase
from backend.telemetry import is_eifel_free_roam

ODO_FLUSH_KM = 0.25
TOP_SPEED_MAX_PLAUSIBLE_KMH = 520.0
TOP_SPEED_FLUSH_STEP_KMH = 3.0
CLEAN_KM_DAMAGE_SPIKE = 5.0


def _enrich_owned(row: dict[str, Any], pi_overrides: dict[str, int] | None = None) -> dict[str, Any]:
    t = tier_info(str(row.get("tier") or "starter"))
    price = float(row.get("purchase_price") or 0.0)
    is_starter = bool(row.get("is_starter"))
    cid = str(row.get("catalog_id") or "")
    ov = (pi_overrides or {}).get(cid)
    return attach_car_specs(
        {
            **row,
            "tier_code": t["code"],
            "tier_label": t["label"],
            "tier_rank": t["rank"],
            "payout_mult": t["payout_mult"],
            "resale_eur": 0.0 if is_starter else float(round(price * RESALE_RATIO, 0)),
        },
        cid,
        pi_override=ov,
    )


def _extract_model(telemetry: dict[str, Any] | None) -> str:
    if not telemetry or not telemetry.get("connected"):
        return ""
    return str((telemetry.get("driver") or {}).get("car_model") or "").strip()


def _extract_clock(telemetry: dict[str, Any] | None) -> str:
    return str(((telemetry or {}).get("clock") or {}).get("formatted") or "")


class GarageEngine:
    """Manages owned vehicles, buy/sell/starter claims, and odometer tracking."""

    def __init__(self, db: EifelDatabase, *, rental_lookup: Any = None) -> None:
        self.db = db
        self._rental_lookup = rental_lookup
        self._cfg: dict[str, Any] = db.get_garage_config()
        self._pi_overrides: dict[str, int] = db.get_car_pi_overrides()
        self._owned: list[dict[str, Any]] = [_enrich_owned(r, self._pi_overrides) for r in db.list_garage_cars()]
        self._last_model: str = ""
        self._last_xyz: tuple[float, float] | None = None
        self._pending_m: float = 0.0
        self._pending_clean_m: float = 0.0
        self._pending_peak_speed: float = 0.0
        self._last_damage: float | None = None
        self.latest_current: dict[str, Any] = self.resolve_model("")

    def _reload_owned(self) -> None:
        self._owned = [_enrich_owned(r, self._pi_overrides) for r in self.db.list_garage_cars()]

    def set_car_pi(self, catalog_id: str, pi_value: int | None) -> dict[str, Any]:
        cid = str(catalog_id or "").strip()
        if cid not in CAR_BY_ID and self.db.get_garage_car_by_catalog(cid) is None:
            raise ValueError(f"Unknown vehicle '{cid}'.")
        self._pi_overrides = self.db.set_car_pi_override(cid, pi_value)
        self._reload_owned()
        ov = self._pi_overrides.get(cid)
        base = CAR_BY_ID.get(cid, {"id": cid})
        enriched = attach_car_specs(base, cid, pi_override=ov)
        return {
            "catalog_id": cid,
            "ace_pi": enriched["ace_pi"],
            "est_pi": enriched["est_pi"],
            "pi": enriched["pi"],
            "pi_verified": enriched["pi_verified"],
        }

    def set_config(self, updates: dict[str, Any], telemetry: dict[str, Any] | None = None) -> dict[str, Any]:
        self._cfg = self.db.set_garage_config(updates)
        self.latest_current = self.resolve_model(_extract_model(telemetry))
        return dict(self._cfg)

    def resolve_model(self, raw_model: str) -> dict[str, Any]:
        raw = str(raw_model or "").strip()
        norm = normalize_car_name(raw)
        cat_match = match_catalog_car(raw) if raw else None
        owned_car: dict[str, Any] | None = None

        if norm:
            # 1. Explicit persisted alias match
            for car in self._owned:
                if any(normalize_car_name(a) == norm for a in car.get("aliases") or ()):
                    owned_car = car
                    break
            # 2. Catalog ID match
            if owned_car is None and cat_match is not None:
                for car in self._owned:
                    if car["catalog_id"] == cat_match["id"]:
                        owned_car = car
                        break
            # 3. Direct normalized name match
            if owned_car is None:
                for car in self._owned:
                    if normalize_car_name(car["name"]) == norm:
                        owned_car = car
                        break

        active_rental = self._rental_lookup(raw) if (raw and callable(self._rental_lookup)) else None
        is_rented = owned_car is None and isinstance(active_rental, dict)

        enforce = bool(self._cfg.get("enforce_garage", True))
        needs_starter = len(self._owned) == 0
        if not enforce:
            allowed = True
            reason = ""
        elif is_rented:
            allowed = False
            reason = (
                f"Track-only rental ({active_rental.get('car_name') or raw}) — "
                "allowed on Nordschleife, GP track & Exam laps; switch to an owned car for street jobs."
            )
        elif needs_starter:
            allowed = False
            reason = "Claim your free Tier 1 starter car in Garage first."
        elif not raw:
            allowed = False
            reason = "Load into Eifel Free Roam in an owned vehicle to take jobs."
        elif owned_car is None:
            allowed = False
            reason = f"Unowned vehicle ({raw}) — switch to an owned car in ACE, buy it, or rent it for the track."
        else:
            allowed = True
            reason = ""

        can_link = bool(raw) and owned_car is None and not is_rented and cat_match is None and len(self._owned) > 0
        t_label = (
            owned_car["tier_label"]
            if owned_car
            else (cat_match["tier_label"] if cat_match else None)
        )
        t_code = (
            owned_car["tier_code"]
            if owned_car
            else (cat_match["tier_code"] if cat_match else None)
        )
        return {
            "raw_model": raw,
            "owned": owned_car is not None,
            "rented": is_rented,
            "rental_status": str(active_rental.get("status") or "") if is_rented else "",
            "rental_laps_completed": int(active_rental.get("laps_completed") or 0) if is_rented else 0,
            "owned_car_id": owned_car["id"] if owned_car else None,
            "owned_car_name": owned_car["name"] if owned_car else None,
            "catalog_id": cat_match["id"] if cat_match else (owned_car["catalog_id"] if owned_car else None),
            "catalog_price_eur": cat_match["price_eur"] if cat_match else None,
            "uncataloged": bool(raw) and cat_match is None and owned_car is None,
            "can_link": can_link,
            "tier": owned_car["tier"] if owned_car else (cat_match["tier"] if cat_match else None),
            "tier_code": t_code,
            "tier_label": t_label,
            "payout_mult": owned_car["payout_mult"] if owned_car else 1.0,
            "enforce_garage": enforce,
            "needs_starter": needs_starter,
            "allowed_for_jobs": allowed,
            "has_passenger_seat": has_passenger_seat(
                cat_match["id"] if cat_match else (owned_car["catalog_id"] if owned_car else None)
            ),
            "reason": reason,
        }

    def get_current(self, telemetry: dict[str, Any] | None) -> dict[str, Any]:
        cur = self.resolve_model(_extract_model(telemetry))
        self.latest_current = cur
        return dict(cur)

    def buy_catalog_car(
        self, catalog_id: str, telemetry: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        cid = str(catalog_id or "").strip()
        entry = CAR_BY_ID.get(cid)
        if entry is None:
            raise ValueError(f"Unknown dealership vehicle '{cid}'.")
        if self.db.get_garage_car_by_catalog(cid) is not None:
            raise ValueError(f"You already own {entry['name']}.")

        is_free_starter = len(self._owned) == 0 and bool(entry.get("starter_eligible"))
        price = 0.0 if is_free_starter else float(entry["price_eur"])
        wallet = self.db.get_wallet()
        if price > 0.0 and wallet["balance"] < price:
            short = price - wallet["balance"]
            raise ValueError(f"Need €{short:,.0f} more to buy {entry['name']}.")

        raw_live = _extract_model(telemetry)
        live_match = match_catalog_car(raw_live) if raw_live else None
        aliases = [raw_live] if (live_match is not None and live_match["id"] == cid) else []

        with self.db.transaction():  # car and payment together or not at all
            car = _enrich_owned(
                self.db.add_garage_car(
                    catalog_id=cid,
                    name=entry["name"],
                    make=entry["make"],
                    tier=entry["tier"],
                    purchase_price=price,
                    is_starter=is_free_starter,
                    aliases=aliases,
                ),
                self._pi_overrides,
            )
            tx = self.db.record_transaction(
                kind="purchase",
                category="purchase",
                amount=-price,
                title=f"{'Starter' if is_free_starter else 'Dealer'} · {entry['name']}",
                detail="Free starter car" if is_free_starter else f"{entry['tier_code']} {entry['tier_label']} · {entry['payout_mult']:.2g}× pay",
                car_model=raw_live or entry["name"],
                game_clock=_extract_clock(telemetry),
            )
        self._reload_owned()
        self.latest_current = self.resolve_model(raw_live)
        ev = {
            "kind": "garage_acquired",
            "title": "Starter Claimed!" if is_free_starter else f"Purchased · -€{price:,.0f}",
            "message": f"{entry['name']} — select it in ACE to drive",
            "icon": "🔑",
            "car": car,
            "transaction": tx,
        }
        return car, ev

    def buy_custom_car(
        self, raw_model: str, tier_key: str, telemetry: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        raw = str(raw_model or "").strip()
        if not raw:
            raise ValueError("Sit in a vehicle in Eifel Free Roam first to register it.")
        existing_cat = match_catalog_car(raw)
        if existing_cat is not None:
            return self.buy_catalog_car(existing_cat["id"], telemetry=telemetry)

        tkey = str(tier_key or "starter").strip().lower()
        if tkey not in CAR_TIERS:
            raise ValueError(f"Unknown vehicle tier '{tier_key}'.")
        t = CAR_TIERS[tkey]
        cid = make_custom_catalog_id(raw)
        if self.db.get_garage_car_by_catalog(cid) is not None:
            raise ValueError(f"You already own {raw}.")

        is_free_starter = len(self._owned) == 0 and tkey == "starter"
        price = 0.0 if is_free_starter else float(t["custom_price"])
        wallet = self.db.get_wallet()
        if price > 0.0 and wallet["balance"] < price:
            short = price - wallet["balance"]
            raise ValueError(f"Need €{short:,.0f} more to buy {raw}.")

        make = raw.split(" ", 1)[0]
        with self.db.transaction():  # car and payment together or not at all
            car = _enrich_owned(
                self.db.add_garage_car(
                    catalog_id=cid,
                    name=raw,
                    make=make,
                    tier=tkey,
                    purchase_price=price,
                    is_starter=is_free_starter,
                    aliases=[raw],
                ),
                self._pi_overrides,
            )
            tx = self.db.record_transaction(
                kind="purchase",
                category="purchase",
                amount=-price,
                title=f"{'Starter' if is_free_starter else 'Dealer'} · {raw}",
                detail="Free starter car" if is_free_starter else f"{t['code']} {t['label']} · custom import",
                car_model=raw,
                game_clock=_extract_clock(telemetry),
            )
        self._reload_owned()
        self.latest_current = self.resolve_model(_extract_model(telemetry))
        ev = {
            "kind": "garage_acquired",
            "title": "Starter Claimed!" if is_free_starter else f"Purchased · -€{price:,.0f}",
            "message": raw,
            "icon": "🔑",
            "car": car,
            "transaction": tx,
        }
        return car, ev

    def link_current_model(self, car_id: int, telemetry: dict[str, Any] | None) -> dict[str, Any]:
        raw = _extract_model(telemetry)
        if not raw:
            raise ValueError("No live vehicle detected in ACE telemetry.")
        target = self.db.get_garage_car(int(car_id))
        if target is None:
            raise ValueError("Owned vehicle not found.")
        cur = self.resolve_model(raw)
        if cur["owned"]:
            raise ValueError(f"{raw} is already linked to {cur['owned_car_name']}.")
        cat_match = match_catalog_car(raw)
        if cat_match is not None and cat_match["id"] != target["catalog_id"]:
            raise ValueError(f"{raw} belongs to catalog entry '{cat_match['name']}' and cannot be linked here.")

        updated = self.db.add_garage_car_alias(int(car_id), raw)
        assert updated is not None
        self._reload_owned()
        self.latest_current = self.resolve_model(raw)
        return _enrich_owned(updated, self._pi_overrides)

    def sell_car(
        self, car_id: int, telemetry: dict[str, Any] | None = None
    ) -> tuple[dict[str, Any], dict[str, Any]]:
        if len(self._owned) <= 1:
            raise ValueError("You must keep at least 1 vehicle in your garage.")
        target = self.db.get_garage_car(int(car_id))
        if target is None:
            raise ValueError("Owned vehicle not found.")
        enriched = _enrich_owned(target, self._pi_overrides)
        refund = float(enriched["resale_eur"])
        tx = None
        with self.db.transaction():  # car and proceeds together, never a sold car without the money
            self.db.remove_garage_car(int(car_id))
            if refund > 0.0:
                tx = self.db.record_transaction(
                    kind="sale",
                    category="sale",
                    amount=refund,
                    title=f"Sold · {enriched['name']}",
                    detail=f"{int(RESALE_RATIO * 100)}% trade-in ({enriched['km_driven']:.1f} km)",
                    car_model=_extract_model(telemetry),
                    game_clock=_extract_clock(telemetry),
                )
        self._reload_owned()
        self.latest_current = self.resolve_model(_extract_model(telemetry))
        ev = {
            "kind": "garage_sold",
            "title": f"Sold · +€{refund:,.0f}" if refund > 0 else "Removed Starter",
            "message": enriched["name"],
            "icon": "€",
            "car": enriched,
            "transaction": tx,
        }
        return enriched, ev

    def record_job_completed(self, raw_model: str) -> bool:
        cur = self.resolve_model(raw_model)
        cid = cur.get("owned_car_id")
        if cid is None:
            return False
        self.db.add_garage_car_stats(int(cid), delta_jobs=1)
        self._reload_owned()
        self.latest_current = self.resolve_model(raw_model)
        return True

    def reset_all(self, telemetry: dict[str, Any] | None = None) -> None:
        self.db.clear_garage()
        self._owned = []
        self._last_xyz = None
        self._pending_m = 0.0
        self._pending_clean_m = 0.0
        self._pending_peak_speed = 0.0
        self._last_damage = None
        self.latest_current = self.resolve_model(_extract_model(telemetry))

    def _model_matches_owned_car(self, raw_model: str, car: dict[str, Any]) -> bool:
        raw = str(raw_model or "").strip()
        if not raw:
            return False
        norm = normalize_car_name(raw)
        if not norm:
            return False
        if any(normalize_car_name(a) == norm for a in car.get("aliases") or ()):
            return True
        if normalize_car_name(car.get("name") or "") == norm:
            return True
        hit = match_catalog_car(raw)
        return hit is not None and hit["id"] == car.get("catalog_id")

    def get_car_history(self, car_id: int) -> dict[str, Any]:
        """Build Per-Car Driving History Logbook combining live odometer/top-speed with career history."""
        target = self.db.get_garage_car(int(car_id))
        if target is None:
            raise ValueError("Owned vehicle not found.")
        enriched = _enrich_owned(target, self._pi_overrides)
        sources = self.db.get_car_logbook_sources()

        tickets = [r for r in sources["tickets"] if self._model_matches_owned_car(str(r.get("car_model") or ""), enriched)]
        contracts = [r for r in sources["contracts"] if self._model_matches_owned_car(str(r.get("car_model") or ""), enriched)]
        laps = [r for r in sources["laps"] if self._model_matches_owned_car(str(r.get("car_model") or ""), enriched)]
        expenses = [r for r in sources["expenses"] if self._model_matches_owned_car(str(r.get("car_model") or ""), enriched)]

        total_fines = round(sum(float(r.get("fine_eur") or 0.0) for r in tickets), 2)
        ticket_points = sum(int(r.get("points") or 0) for r in tickets)
        total_earned = round(sum(float(r.get("total_eur") or 0.0) for r in contracts), 2)
        jobs = [r for r in contracts if r.get("tier") != "chain:part"]  # a tour counts once, with its last delivery
        clean_jobs = sum(1 for r in jobs if bool(r.get("clean")))
        fuel_spent = round(sum(abs(float(r.get("amount") or 0.0)) for r in expenses if r.get("kind") == "fuel"), 2)
        repair_spent = round(sum(abs(float(r.get("amount") or 0.0)) for r in expenses if r.get("kind") == "repair"), 2)

        valid_laps = [r for r in laps if bool(r.get("valid")) and float(r.get("lap_time_sec") or 0.0) > 60.0]
        best_btg_sec = round(min(float(r["lap_time_sec"]) for r in valid_laps), 2) if valid_laps else None

        # Favorite run: highest payout clean contract, or fastest valid BTG lap if no contracts yet
        favorite_run: dict[str, Any] | None = None
        if contracts:
            best_c = max(contracts, key=lambda r: (1 if r.get("clean") else 0, float(r.get("total_eur") or 0.0)))
            tier_str = str(best_c.get("tier") or "")
            kind_lbl = "NurbTaxi" if tier_str.startswith("taxi:") else "Ride" if tier_str.startswith("ride:") else "Courier"
            favorite_run = {
                "kind": kind_lbl.lower(),
                "badge": kind_lbl,
                "title": f"{best_c.get('pickup_name', '')} → {best_c.get('dropoff_name', '')}".strip(" →"),
                "detail": f"{float(best_c.get('distance_km') or 0.0):.1f} km · {'Clean' if best_c.get('clean') else 'Rough'}",
                "value": f"+€{float(best_c.get('total_eur') or 0.0):,.0f}",
            }
        elif best_btg_sec is not None:
            mins = int(best_btg_sec // 60)
            rem = best_btg_sec - mins * 60
            favorite_run = {
                "kind": "btg",
                "badge": "BTG PB",
                "title": "Nordschleife Bridge-to-Gantry",
                "detail": f"{len(valid_laps)} valid {'lap' if len(valid_laps) == 1 else 'laps'}",
                "value": f"{mins}:{rem:04.1f}",
            }

        recent_items: list[tuple[str, dict[str, Any]]] = []
        for c in contracts[:8]:
            tier_str = str(c.get("tier") or "")
            kind = "taxi" if tier_str.startswith("taxi:") else "ride" if tier_str.startswith("ride:") else "courier"
            recent_items.append(
                (
                    str(c.get("completed_at") or ""),
                    {
                        "kind": kind,
                        "title": str(c.get("cargo") or "Mission"),
                        "route": f"{c.get('pickup_name', '')} → {c.get('dropoff_name', '')}".strip(" →"),
                        "meta": f"{float(c.get('distance_km') or 0.0):.1f} km · {str(c.get('game_clock') or '')[:5]}".strip(" ·"),
                        "value": f"+€{float(c.get('total_eur') or 0.0):,.0f}",
                        "clean": bool(c.get("clean")),
                    },
                )
            )
        for lap in valid_laps[:6]:
            sec = float(lap["lap_time_sec"])
            mins = int(sec // 60)
            rem = sec - mins * 60
            recent_items.append(
                (
                    str(lap.get("completed_at") or ""),
                    {
                        "kind": "btg",
                        "title": "NurbTaxi BTG Lap" if lap.get("is_taxi") else "Nordschleife BTG Lap",
                        "route": "Bridge to Gantry",
                        "meta": f"{float(lap.get('damage_taken') or 0.0):.0f} dmg · {str(lap.get('game_clock') or '')[:5]}".strip(" ·"),
                        "value": f"{mins}:{rem:04.1f}",
                        "clean": float(lap.get("damage_taken") or 0.0) <= 5.0,
                    },
                )
            )
        recent_items.sort(key=lambda pair: pair[0], reverse=True)

        km_driven = round(float(enriched.get("km_driven") or 0.0), 1)
        clean_km = round(min(km_driven, float(enriched.get("clean_km") or 0.0)), 1)
        clean_pct = int(round((clean_km / km_driven) * 100.0)) if km_driven >= 0.2 else 100

        return {
            "car_id": int(enriched["id"]),
            "catalog_id": str(enriched["catalog_id"]),
            "name": str(enriched["name"]),
            "km_driven": km_driven,
            "clean_km": clean_km,
            "clean_pct": max(0, min(100, clean_pct)),
            "max_speed_kmh": int(round(float(enriched.get("max_speed_kmh") or 0.0))),
            "jobs_completed": max(int(enriched.get("jobs_completed") or 0), len(jobs)),
            "clean_jobs": clean_jobs,
            "total_earned_eur": total_earned,
            "ticket_count": len(tickets),
            "total_fines_eur": total_fines,
            "ticket_points": ticket_points,
            "fuel_spent_eur": fuel_spent,
            "repair_spent_eur": repair_spent,
            "best_btg_sec": best_btg_sec,
            "valid_btg_laps": len(valid_laps),
            "favorite_run": favorite_run,
            "recent_runs": [item for _, item in recent_items[:5]],
        }

    def update(self, telemetry: dict[str, Any]) -> tuple[bool, bool, dict[str, Any]]:
        """Update current vehicle match and flush per-car odometer, clean km & top speed in Free Roam.

        Returns `(owned_list_changed, current_changed, current_status)`.
        """
        raw = _extract_model(telemetry)
        cur = self.resolve_model(raw)
        current_changed = cur != self.latest_current
        self.latest_current = cur
        owned_changed = False

        if raw != self._last_model:
            self._last_model = raw
            self._last_xyz = None
            self._pending_m = 0.0
            self._pending_clean_m = 0.0
            self._pending_peak_speed = 0.0
            self._last_damage = None

        if is_eifel_free_roam(telemetry) and int(telemetry.get("status_code", 0)) == 2 and cur["owned_car_id"] is not None:
            car = telemetry.get("car") or {}
            x, z = float(car.get("x", 0.0)), float(car.get("z", 0.0))
            spd = float(car.get("speed_kmh", 0.0))
            dmg_arr = car.get("car_damage")
            dmg = float(dmg_arr[4]) if isinstance(dmg_arr, (list, tuple)) and len(dmg_arr) >= 5 else 0.0
            wrecked_step = self._last_damage is not None and (dmg - self._last_damage) >= CLEAN_KM_DAMAGE_SPIKE
            self._last_damage = dmg

            owned_obj = next((c for c in self._owned if c["id"] == cur["owned_car_id"]), None)
            stored_peak = float(owned_obj.get("max_speed_kmh", 0.0)) if owned_obj else 0.0
            if 1.0 <= spd <= TOP_SPEED_MAX_PLAUSIBLE_KMH and spd > self._pending_peak_speed:
                self._pending_peak_speed = spd

            if self._last_xyz is not None:
                step = math.hypot(x - self._last_xyz[0], z - self._last_xyz[1])
                if 0.5 <= step <= 80.0:
                    self._pending_m += step
                    if not wrecked_step:
                        self._pending_clean_m += step
            self._last_xyz = (x, z)

            peak_ready = self._pending_peak_speed >= (stored_peak + TOP_SPEED_FLUSH_STEP_KMH)
            if self._pending_m >= ODO_FLUSH_KM * 1000.0 or peak_ready:
                self.db.add_garage_car_stats(
                    int(cur["owned_car_id"]),
                    delta_km=self._pending_m / 1000.0,
                    delta_clean_km=self._pending_clean_m / 1000.0,
                    peak_speed_kmh=self._pending_peak_speed if self._pending_peak_speed > stored_peak else 0.0,
                )
                self._pending_m = 0.0
                self._pending_clean_m = 0.0
                self._pending_peak_speed = 0.0
                self._reload_owned()
                owned_changed = True
        else:
            self._last_xyz = None
            self._last_damage = None

        return owned_changed, current_changed, dict(cur)

    def get_snapshot(self, *, include_catalog: bool = False) -> dict[str, Any]:
        snap: dict[str, Any] = {
            "owned": list(self._owned),
            "config": dict(self._cfg),
            "current": dict(self.latest_current),
            "tiers": [CAR_TIERS[k] for k in TIER_ORDER],
            "resale_ratio": RESALE_RATIO,
        }
        if include_catalog:
            snap["catalog"] = [
                attach_car_specs(c, c["id"], pi_override=self._pi_overrides.get(c["id"]))
                for c in CAR_CATALOG
            ]
        return snap
