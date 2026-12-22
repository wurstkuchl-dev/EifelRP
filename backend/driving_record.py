"""
EifelRP Career Edition - your driving counts: regular guests and insurance (not part of upstream EifelRP).

install(app) is called with one line at the end of EifelCompanionApp.__init__ (server.py) and hooks
into the finished objects, so the upstream files stay almost untouched. Texts are English like in
upstream, frontend/js/lang_de.js translates them.

Regular guests: derived entirely from contract_history plus the guests set down mid-ride.
  Happy guests return more often and pay more, from level 2 on they book a long route.
  Unhappy guests only book again after BLOCK_JOBS more jobs.

Insurance: state is stored in meta.versicherung. The premium is due every PERIOD_KM kilometres.
  Without an accident the class then goes up by one, every accident costs ACCIDENT_STEPS classes at once.

Both can be switched off under Settings (backend/extras.py).
"""

from __future__ import annotations

from collections import deque
import json
import re
import time
from typing import Any

from backend import extras
from backend.contracts import RIDE_STYLES, _poi_stop, _round10, compute_ride_payout

# --- Regular guests ---
HAPPY_STARS = 4.5  # a ride counts towards regular guest from here
ANGRY_STARS = 3.0  # below this the guest stops booking for now
BLOCK_JOBS = 5  # jobs to finish before they book again
MAX_LEVEL = 3
BONUS_PER_LEVEL_PCT = 10

# --- Insurance ---
PERIOD_KM = 25.0
PREMIUM_EUR = {"starter": 300.0, "street": 450.0, "sport": 650.0, "super": 900.0, "gt": 1250.0}
CLASSES: tuple[tuple[str, int], ...] = (  # (name, percent of base premium), worst first
    ("M2", 250), ("M1", 200), ("SF 0", 150), ("SF 1", 100), ("SF 2", 85),
    ("SF 3", 70), ("SF 4", 60), ("SF 5", 50), ("SF 6", 40),
)
START_CLASS = 3  # SF 1
ACCIDENT_STEPS = 1
ACCIDENT_DMG = 40.0  # this much new damage ...
ACCIDENT_WINDOW_SEC = 5.0  # ... within this time is an accident
ACCIDENT_COOLDOWN_SEC = 20.0  # later hits belong to the same accident

META_KEY = "versicherung"
_RIDE_RE = re.compile(r"^(.+) · (\d(?:\.\d)?)★$")


class RegularGuests:
    """Reads from the ride history who was happy and adjusts the offers."""

    def __init__(self, db: Any, contracts: Any) -> None:
        self.db = db
        self.contracts = contracts

    def states(self) -> dict[str, dict[str, Any]]:
        rows = self.db._conn.execute("SELECT id, cargo, tier FROM contract_history ORDER BY id").fetchall()
        out: dict[str, dict[str, Any]] = {}
        abandoned = {str(e["name"]): e for e in self.contracts.abandoned_guests()}
        for idx, row in enumerate(rows):
            m = _RIDE_RE.match(str(row["cargo"])) if str(row["tier"]).startswith("ride:") else None
            if not m:
                continue
            stars = float(m[2])
            prev = out.get(m[1])
            level = min(MAX_LEVEL, (prev["level"] if prev else 0) + 1) if stars >= HAPPY_STARS else 0
            left = BLOCK_JOBS - (len(rows) - 1 - idx) if stars < ANGRY_STARS else 0
            out[m[1]] = {"level": level, "stars": stars, "block_left": max(0, left), "ride_id": int(row["id"])}
        for name, e in abandoned.items():  # set down mid-ride: 1.0★ unless a later ride made up for it
            if name in out and out[name]["ride_id"] > int(e["after_id"]):
                continue
            done = sum(1 for row in rows if int(row["id"]) > int(e["after_id"]))
            out[name] = {"level": 0, "stars": 1.0, "block_left": max(0, BLOCK_JOBS - done), "ride_id": e["key"]}
        return out

    @staticmethod
    def _quote(st: dict[str, Any] | None, original: str) -> str:
        if not st:
            return original
        if st["level"] >= 2:
            return "My favourite driver! Let's take the long way today."
        if st["level"] == 1:
            return "Last ride was great, so I asked for you again."
        if st["stars"] < ANGRY_STARS:
            return "Last time was rough. One more chance, so please drive better."
        return original

    def apply(self, pois: list[dict[str, Any]] | None = None, telemetry: dict[str, Any] | None = None) -> None:
        """Assign guests to new offers. Offers that were already processed stay as they are."""
        if not extras.settings["regular_guests"]:
            return
        offers = self.contracts.ride_offers
        fresh = [o for o in offers if "guest_level" not in o]
        if not fresh:
            return
        states = self.states()
        used = {str(o.get("passenger_name")) for o in offers if "guest_level" in o}
        active = self.contracts.active
        if active and active.get("job_type") == "passenger":
            used.add(str(active.get("passenger_name")))
        for offer in fresh:
            plain = dict(offer)
            style = str(offer.get("ride_style") or "chill")
            cfg = RIDE_STYLES.get(style, RIDE_STYLES["chill"])
            riders = [r for r in cfg["riders"] if r[0] not in used] or list(cfg["riders"])
            willing = [r for r in riders if not states.get(r[0], {}).get("block_left")]
            if not willing:  # all unhappy: whoever has waited longest gives a second chance
                willing = [min(riders, key=lambda r: states[r[0]]["block_left"])]
            weights = [1 + states.get(r[0], {}).get("level", 0) for r in willing]
            name, role, quote = self.contracts._rng.choices(willing, weights=weights)[0]
            used.add(name)
            st = states.get(name)
            level = st["level"] if st else 0
            if level >= 2 and pois is not None:
                self._longer_route(offer, offers, pois, telemetry, style)
            pct = level * BONUS_PER_LEVEL_PCT
            offer["plain_offer"] = plain
            for key in ("base_eur", "clean_bonus_eur", "time_bonus_eur"):
                offer[key] = _round10(float(offer.get(key) or 0.0) * (100 + pct) / 100.0)
            offer["max_eur"] = offer["base_eur"] + offer["clean_bonus_eur"] + offer["time_bonus_eur"]
            offer.update(
                cargo=f"{name} · {cfg['label']}",
                passenger_name=name,
                passenger_role=f"{role} · Regular +{pct}%" if level else role,
                passenger_quote=self._quote(st, quote),
                guest_level=level,
                guest_bonus_pct=pct,
            )
        self.db.set_cached_ride_offers(offers)

    def switch(self, enabled: bool) -> None:
        """Show the same offers with or without regular guests. Never rolls new ones (refresh cooldown)."""
        out = []
        for o in self.contracts.ride_offers:
            if not enabled and isinstance(o.get("plain_offer"), dict):
                o = {**o["plain_offer"], "guest_offer": o}
            elif enabled and isinstance(o.get("guest_offer"), dict):
                o = o["guest_offer"]
            out.append(o)
        self.contracts.ride_offers = out
        self.db.set_cached_ride_offers(out)
        self.apply()

    def _longer_route(self, offer: dict, offers: list, pois: list, telemetry: dict | None, style: str) -> None:
        taken = {int(o["pickup"]["poi_id"]) for o in offers if o is not offer}
        pool = [
            c for c in self.contracts._build_ride_candidates_only(pois, telemetry)
            if int(c["a"]["id"]) not in taken and c["road_m"] > float(offer["distance_m"])
        ]
        if not pool:
            return
        pick = max(pool, key=lambda c: c["road_m"])
        price = compute_ride_payout(pick["road_m"], pick["approach_m"], style=style)
        offer.update(price)
        offer.update(
            pickup=_poi_stop(pick["a"]),
            dropoff=_poi_stop(pick["b"]),
            distance_m=int(round(pick["road_m"])),
        )

    def new_messages(self, messages: Any, game_clock: str) -> list[dict[str, Any]]:
        """Elena reports when someone becomes a regular or stops booking for now."""
        if not extras.settings["regular_guests"]:
            return []
        events = []
        for name, st in self.states().items():
            if st["level"]:
                body = (
                    f"{name} loved the drive ({st['stars']:.1f}★) and wants you again. "
                    f"Regular guest level {st['level']}: +{st['level'] * BONUS_PER_LEVEL_PCT}% pay."
                )
            elif st["block_left"]:
                body = (
                    f"{name} was not happy with the last ride ({st['stars']:.1f}★) and won't book you for now. "
                    f"Finish {st['block_left']} more jobs, then you get another chance."
                )
            else:
                continue
            ev = messages._emit_msg(
                msg_key=f"guest_{st['ride_id']}", contact_id="elena", body=body, game_clock=game_clock
            )
            if ev:
                events.append(ev)
        return events


class Insurance:
    """Mandatory insurance: due by distance, price depends on driving record and car tier."""

    def __init__(self, db: Any, garage: Any, rentals: Any = None) -> None:
        self.db = db
        self.garage = garage
        self.rentals = rentals
        self.in_rental = False  # rental cars have their own deductible, so no premium and no accidents
        self.reset_detector()
        self._session: Any = None
        self._load()

    def reset_detector(self) -> None:
        self._ref: float | None = None
        self._hits: deque[tuple[float, float]] = deque()
        self._last_hit = -1e9
        self._in_accident = False

    def _load(self) -> None:
        self.state = {"cls": START_CLASS, "km": 0.0, "clean": True, "accidents": 0, "paid": 0.0}
        row = self.db._conn.execute("SELECT value FROM meta WHERE key = ?", (META_KEY,)).fetchone()
        if row:
            try:
                saved = json.loads(row["value"])
                self.state.update({k: type(v)(saved[k]) for k, v in self.state.items() if k in saved})
            except (TypeError, ValueError):
                pass
        self.state["cls"] = max(0, min(len(CLASSES) - 1, self.state["cls"]))

    def _save(self) -> None:
        self.db._conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (META_KEY, json.dumps(self.state))
        )
        self.db._conn.commit()

    def reset(self) -> None:
        self.db._conn.execute("DELETE FROM meta WHERE key = ?", (META_KEY,))
        self.db._conn.commit()
        self.reset_detector()
        self._load()

    def _tier(self) -> str:
        tier = str((self.garage.latest_current or {}).get("tier") or "starter")
        return tier if tier in PREMIUM_EUR else "starter"

    def premium(self) -> float:
        return _round10(PREMIUM_EUR[self._tier()] * CLASSES[self.state["cls"]][1] / 100.0)

    def snapshot(self) -> dict[str, Any]:
        name, pct = CLASSES[self.state["cls"]]
        return {
            "enabled": extras.settings["insurance"],
            "class": name,
            "class_index": self.state["cls"],
            "class_count": len(CLASSES),
            "percent": pct,
            "premium_eur": self.premium(),
            "km_left": round(max(0.0, PERIOD_KM - self.state["km"]), 1),
            "period_km": PERIOD_KM,
            "clean": self.state["clean"],
            "accidents": self.state["accidents"],
            "paid_eur": round(self.state["paid"], 2),
        }

    def _rental_active(self, telemetry: dict[str, Any]) -> bool:
        lookup = getattr(self.rentals, "is_model_active_rental", None)
        if lookup is None:
            return False
        act = lookup(str((telemetry.get("driver") or {}).get("car_model") or ""))
        return bool(act and act.get("status") == "active")

    def add_km(self, km: float) -> None:
        if not extras.settings["insurance"] or self.in_rental:
            return
        self.state["km"] += max(0.0, float(km))
        self._save()

    def update(self, telemetry: dict[str, Any], economy: Any, now: float) -> list[dict[str, Any]]:
        """Call after economy.update. Returns events ready for the phone."""
        events: list[dict[str, Any]] = []
        if not extras.settings["insurance"]:
            return events
        if int(telemetry.get("status_code", 0)) != 2 or telemetry.get("physics_valid", True) is False:
            return events
        if economy._session_key is None:
            return events
        if economy._session_key != self._session:
            self._session = economy._session_key
            self.reset_detector()
        damage = float(economy.latest_status.get("total_damage") or 0.0)
        self.in_rental = self._rental_active(telemetry)
        if self.in_rental:
            self._ref = None  # start fresh once the rental is over
            return events
        if self._ref is None or now < economy._grace_until:
            self._ref = damage
        elif self._accident(damage, now):
            events.append(self._report_accident())
        if self.state["km"] >= PERIOD_KM:
            events.append(self._settle(telemetry))
        return events

    def _accident(self, damage: float, now: float) -> bool:
        added, self._ref = damage - float(self._ref or 0.0), damage
        if self._in_accident and now - self._last_hit > ACCIDENT_COOLDOWN_SEC:
            self._in_accident = False
        if added <= 0.0:
            return False
        self._last_hit = now
        if self._in_accident:
            return False
        self._hits.append((now, added))
        while self._hits and now - self._hits[0][0] > ACCIDENT_WINDOW_SEC:
            self._hits.popleft()
        if sum(h[1] for h in self._hits) < ACCIDENT_DMG:
            return False
        self._hits.clear()
        self._in_accident = True
        return True

    def _report_accident(self) -> dict[str, Any]:
        old = CLASSES[self.state["cls"]][0]
        self.state["cls"] = max(0, self.state["cls"] - ACCIDENT_STEPS)
        self.state["clean"] = False
        self.state["accidents"] += 1
        self._save()
        return {
            "kind": "insurance_accident",
            "title": f"Accident · {old} → {CLASSES[self.state['cls']][0]}",
            "message": f"Insurance now €{self.premium():.0f} per {PERIOD_KM:.0f} km",
            "icon": "🛡",
            "variant": "default",
        }

    def _settle(self, telemetry: dict[str, Any]) -> dict[str, Any]:
        cost, (name, pct), clean = self.premium(), CLASSES[self.state["cls"]], self.state["clean"]
        tx = self.db.record_transaction(
            kind="insurance",
            amount=-cost,
            title=f"Insurance · {name}",
            detail=f"{PERIOD_KM:.0f} km · {pct}% · {'accident-free' if clean else 'with accident'}",
            car_model=str((telemetry.get("driver") or {}).get("car_model") or ""),
            game_clock=str((telemetry.get("clock") or {}).get("formatted") or ""),
        )
        if clean:
            self.state["cls"] = min(len(CLASSES) - 1, self.state["cls"] + 1)
        self.state["km"] = max(0.0, self.state["km"] - PERIOD_KM)
        self.state["clean"] = True
        self.state["paid"] += cost
        self._save()
        new = CLASSES[self.state["cls"]][0]
        return {
            "kind": "insurance",
            "amount": -cost,
            "title": f"Insurance Paid · -€{cost:.0f}",
            "message": f"Accident-free, class now {new}" if clean else f"Accident on record, class stays {new}",
            "icon": "🛡",
            "variant": "default",
            "transaction": tx,
        }


WELCOME = (
    f"New rule on Eifel roads: every car needs insurance. Your premium is due every {PERIOD_KM:.0f} km. "
    "Stay accident-free and it drops, crash and it climbs. Your class is in EifelBank."
)


def install(app: Any) -> None:
    db, economy, contracts, messages = app.db, app.economy, app.contracts, app.messages
    guests = RegularGuests(db, contracts)
    insurance = Insurance(db, app.garage, getattr(app, "rentals", None))
    app.guests, app.insurance = guests, insurance

    # Post-process new passenger offers
    gen_all, gen_one = contracts.generate_ride_offers, contracts.replace_single_ride_offer

    def generate_ride_offers(pois: Any, telemetry: Any = None, **kw: Any) -> Any:
        gen_all(pois, telemetry, **kw)
        guests.apply(pois, telemetry)
        return list(contracts.ride_offers)

    def replace_single_ride_offer(pois: Any, telemetry: Any = None, **kw: Any) -> Any:
        gen_one(pois, telemetry, **kw)
        guests.apply(pois, telemetry)
        return list(contracts.ride_offers)

    contracts.generate_ride_offers = generate_ride_offers
    contracts.replace_single_ride_offer = replace_single_ride_offer
    guests.apply()  # offers restored from the save game

    # Accidents, distance and premiums
    eco_update, add_clean_km, reset_economy = economy.update, db.add_clean_km, db.reset_economy

    def update(telemetry: Any, pois: Any, *, now: float | None = None, **kw: Any) -> Any:
        ts = time.monotonic() if now is None else float(now)
        events, status = eco_update(telemetry, pois, now=ts, **kw)
        return events + insurance.update(telemetry, economy, ts), status

    def add_km(delta_km: float) -> None:
        add_clean_km(delta_km)
        insurance.add_km(delta_km)

    def reset() -> Any:
        snapshot = reset_economy()
        insurance.reset()
        return snapshot

    economy.update, db.add_clean_km, db.reset_economy = update, add_km, reset

    # Messages from Elena and Marco
    sync = messages.sync_milestones

    def sync_milestones(*, game_clock: str = "", **kw: Any) -> list[dict[str, Any]]:
        events = sync(game_clock=game_clock, **kw)
        if extras.settings["insurance"]:
            ev = messages._emit_msg(
                msg_key="insurance_welcome", contact_id="marco", body=WELCOME, game_clock=game_clock
            )
            events = events + ([ev] if ev else [])
        return events + guests.new_messages(messages, game_clock)

    messages.sync_milestones = sync_milestones
    messages.sync_milestones(current_car_tier=str((app.garage.latest_current or {}).get("tier") or "starter"))

    async def api_insurance(_req: Any, _params: dict[str, str]) -> tuple[int, Any]:
        return 200, insurance.snapshot()

    async def on_extras_changed(changed: set[str]) -> None:
        insurance.reset_detector()
        if "regular_guests" in changed:  # bonuses appear or disappear right away, the offers stay
            guests.switch(extras.settings["regular_guests"])
            await app.server.broadcast_json(
                {"type": "contracts_updated", "contracts": contracts.get_snapshot(), "contract_live": contracts.latest_live}
            )
            await app._refresh_offers_background(only_if_empty=True, kind="passenger")
        if changed & {"regular_guests", "insurance"}:
            await app._sync_and_broadcast_messages()

    app.on_extras_changed = on_extras_changed
    app.server.add_route("GET", "/api/insurance", api_insurance)
