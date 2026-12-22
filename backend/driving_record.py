"""
EifelRP Career Edition - your driving counts: regular guests (not part of upstream EifelRP).

install(app) is called with one line at the end of EifelCompanionApp.__init__ (server.py) and hooks
into the finished objects, so the upstream files stay almost untouched. Texts are English like in
upstream, frontend/js/lang_de.js translates them.

Regular guests: derived entirely from contract_history plus the guests set down mid-ride.
  Happy guests return more often and pay more, from level 2 on they book a long route.
  Unhappy guests only book again after BLOCK_JOBS more jobs.

Can be switched off under Settings (backend/extras.py).
"""

from __future__ import annotations

import re
from typing import Any

from backend import extras
from backend.contracts import RIDE_STYLES, _poi_stop, _round10, compute_ride_payout

# --- Regular guests ---
HAPPY_STARS = 4.5  # a ride counts towards regular guest from here
ANGRY_STARS = 3.0  # below this the guest stops booking for now
BLOCK_JOBS = 5  # jobs to finish before they book again
MAX_LEVEL = 3
BONUS_PER_LEVEL_PCT = 10

_RIDE_RE = re.compile(r"^(.+) · (\d(?:\.\d)?)★$")


class RegularGuests:
    """Reads from the ride history who was happy and adjusts the offers."""

    def __init__(self, db: Any, contracts: Any) -> None:
        self.db = db
        self.contracts = contracts

    def states(self) -> dict[str, dict[str, Any]]:
        with self.db.transaction():
            rows = self.db._conn.execute("SELECT id, cargo, tier FROM contract_history WHERE tier <> 'chain:part' ORDER BY id").fetchall()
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
                    f"Finish {st['block_left']} more {'job' if st['block_left'] == 1 else 'jobs'}, then you get another chance."
                )
            else:
                continue
            ev = messages._emit_msg(
                msg_key=f"guest_{st['ride_id']}", contact_id="elena", body=body, game_clock=game_clock
            )
            if ev:
                events.append(ev)
        return events


def install(app: Any) -> None:
    db, contracts, messages = app.db, app.contracts, app.messages
    guests = RegularGuests(db, contracts)
    app.guests = guests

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

    # Messages from Elena
    sync = messages.sync_milestones

    def sync_milestones(*, game_clock: str = "", **kw: Any) -> list[dict[str, Any]]:
        events = sync(game_clock=game_clock, **kw)
        return events + guests.new_messages(messages, game_clock)

    messages.sync_milestones = sync_milestones
    messages.sync_milestones(current_car_tier=str((app.garage.latest_current or {}).get("tier") or "starter"))

    async def on_extras_changed(changed: set[str]) -> None:
        if "regular_guests" in changed:  # bonuses appear or disappear right away, the offers stay
            guests.switch(extras.settings["regular_guests"])
            await app.server.broadcast_json(
                {"type": "contracts_updated", "contracts": contracts.get_snapshot(), "contract_live": contracts.latest_live}
            )
            await app._refresh_offers_background(only_if_empty=True, kind="passenger")
            await app._sync_and_broadcast_messages()

    app.on_extras_changed = on_extras_changed
