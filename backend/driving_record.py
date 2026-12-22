"""
EifelRP Career Edition - your driving counts: regular guests (not part of upstream EifelRP).

install(app) is called with one line at the end of EifelCompanionApp.__init__ (server.py) and hooks
into the finished objects, so the upstream files stay almost untouched. Texts are English like in
upstream, frontend/js/lang_de.js translates them.

Regular guests: derived entirely from contract_history plus the guests set down mid-ride.
  Happy guests return more often and pay more, from level 2 on they book a long route.
  Unhappy guests only book again after BLOCK_JOBS more jobs.
  Passenger rides, group rides and roadside assistance all count, one record per person.

Works contracts: the client of a test run remembers your points in the same way.
  From WORKS_GOOD_RUNS runs above WORKS_GOOD_POINTS on they pay more, below WORKS_BAD_POINTS they pause.
  A run broken off after its start counts as a bad one.

Can be switched off under Settings (backend/extras.py).
"""

from __future__ import annotations

import json
import re
from typing import Any

from backend import extras
from backend.contracts import RIDE_STYLES, _poi_stop, _round10, compute_ride_payout
from backend.database import EifelDatabase

# --- Regular guests ---
HAPPY_STARS = 4.5  # a ride counts towards regular guest from here
ANGRY_STARS = 3.0  # below this the guest stops booking for now
BLOCK_JOBS = 5  # jobs to finish before they book again
MAX_LEVEL = 3
BONUS_PER_LEVEL_PCT = 10

# --- Works contracts (test runs) ---
WORKS_GOOD_POINTS = 80  # a run counts towards the contract above this
WORKS_BAD_POINTS = 50  # below this the client stops booking for now and the count starts again
WORKS_GOOD_RUNS = 3  # good runs for the first level, one more for each further level
WORKS_AVG_RUNS = 3  # the average of this many latest runs has to be above WORKS_GOOD_POINTS as well

# --- Roadside assistance without a tow: nobody rides along, so the customer rates the wait ---
ROADSIDE_STARS = {"on_time": 5.0, "late": 4.0, "too_late": 2.5}
ROADSIDE_UNCLEAN_STARS = 1.0  # less with damage or a ticket

SEEN_META_KEY = "guests_seen"  # what Elena and Marco have already written about: {name: [level, id of the bad ride]}

_RIDE_RE = re.compile(r"^(.+) · (\d(?:\.\d)?)★$")
_RIDER_RE = re.compile(r"^(.+?)(?: (\d(?:\.\d)?)★)?$")  # group ride: own stars only if they differ
_RESCUE_RE = re.compile(r"^[^·]+ · (.+?)(?: · (\d(?:\.\d)?)★)?$")
_TEST_RE = re.compile(r"^(.+) · (\d+) points$")


def roadside_stars(arrival: str, clean: bool) -> float:
    return ROADSIDE_STARS[arrival] - (0.0 if clean else ROADSIDE_UNCLEAN_STARS)


def _rescue_rating(row: Any, stars: str | None) -> float | None:
    """Stars of a roadside job. Jobs from before they were saved are rated by arrival, if that is known."""
    if stars:
        return float(stars)
    if str(row["tier"]) == "rescue:tow":
        return None
    if row["on_time"]:
        arrival = "on_time"
    elif float(row["time_bonus_eur"] or 0.0) > 0:
        arrival = "late"
    elif "time_bonus_eur" in (EifelDatabase._parse_receipt(row["receipt"]) or {}):
        arrival = "too_late"
    else:
        return None  # no deadline (accepted next to the car), or not known: no rating
    return roadside_stars(arrival, bool(row["clean"]))


def _ratings(row: Any) -> list[tuple[str, float]]:
    """(name, stars) of everyone who rated this finished job."""
    kind, cargo = str(row["tier"]).split(":")[0], str(row["cargo"])
    if kind == "ride":
        m = _RIDE_RE.match(cargo)
        return [(m[1], float(m[2]))] if m else []
    if kind == "group":
        m = _RIDE_RE.match(cargo)
        riders = [_RIDER_RE.match(part) for part in m[1].split(" & ")] if m else []
        return [(r[1], float(r[2] or m[2])) for r in riders if r]
    if kind == "rescue":
        m = _RESCUE_RE.match(cargo)
        stars = _rescue_rating(row, m[2]) if m else None
        return [(m[1], stars)] if stars is not None else []
    return []


class RegularGuests:
    """Reads from the ride history who was happy and adjusts the offers."""

    def __init__(self, db: Any, contracts: Any) -> None:
        self.db = db
        self.contracts = contracts
        self.career: Any = None  # special jobs, set by career_jobs.install

    def _history(self) -> list[Any]:
        with self.db.transaction():
            return self.db._conn.execute(
                "SELECT id, cargo, tier, clean, on_time, time_bonus_eur, receipt FROM contract_history"
                " WHERE tier <> 'chain:part' ORDER BY id"  # one delivery of a tour, the tour has its own entry
            ).fetchall()

    def states(self) -> dict[str, dict[str, Any]]:
        rows = self._history()
        out: dict[str, dict[str, Any]] = {}
        abandoned = {str(e["name"]): e for e in self.contracts.abandoned_guests() if not e.get("works")}
        for idx, row in enumerate(rows):
            for name, stars in _ratings(row):
                prev = out.get(name)
                level = min(MAX_LEVEL, (prev["level"] if prev else 0) + 1) if stars >= HAPPY_STARS else 0
                left = BLOCK_JOBS - (len(rows) - 1 - idx) if stars < ANGRY_STARS else 0
                out[name] = {
                    "level": level, "stars": stars, "block_left": max(0, left), "ride_id": int(row["id"]),
                    "tier": str(row["tier"]),
                }
        for name, e in abandoned.items():  # set down mid-ride: 1.0★ unless a later ride made up for it
            if name in out and out[name]["ride_id"] > int(e["after_id"]):
                continue
            done = sum(1 for row in rows if int(row["id"]) > int(e["after_id"]))
            out[name] = {
                "level": 0, "stars": 1.0, "block_left": max(0, BLOCK_JOBS - done), "ride_id": e["key"], "tier": "",
            }
        return out

    def works_states(self) -> dict[str, dict[str, Any]]:
        """Test run clients: last and average points, contract level and how long they pause."""
        rows = self._history()
        aborted = {str(e["name"]): e for e in self.contracts.abandoned_guests() if e.get("works")}  # the latest each
        runs: dict[str, list[int]] = {}  # since the last bad run
        out: dict[str, dict[str, Any]] = {}
        for name, e in aborted.items():
            done = sum(1 for row in rows if int(row["id"]) > int(e["after_id"]))
            out[name] = {
                "level": 0, "points": None, "avg_points": None, "good_runs": 0, "aborted": True,
                "block_left": max(0, BLOCK_JOBS - done), "bad": True, "ride_id": e["key"],
            }
        for idx, row in enumerate(rows):
            m = _TEST_RE.match(str(row["cargo"])) if str(row["tier"]).startswith("test:") else None
            if not m or (m[1] in aborted and int(row["id"]) <= int(aborted[m[1]]["after_id"])):
                continue  # breaking off starts the count again
            points = int(m[2])
            bad = points < WORKS_BAD_POINTS
            since = runs[m[1]] = [] if bad else runs.get(m[1], []) + [points]
            good = sum(1 for p in since if p > WORKS_GOOD_POINTS)
            last = since[-WORKS_AVG_RUNS:] or [points]
            avg = sum(last) / len(last)
            level = 0
            if good >= WORKS_GOOD_RUNS and avg > WORKS_GOOD_POINTS:
                level = min(MAX_LEVEL, good - WORKS_GOOD_RUNS + 1)
            left = BLOCK_JOBS - (len(rows) - 1 - idx) if bad else 0
            out[m[1]] = {
                "level": level, "points": points, "avg_points": round(avg, 1), "good_runs": good, "aborted": False,
                "block_left": max(0, left), "bad": bad, "ride_id": int(row["id"]),
            }
        return out

    def snapshot(self) -> dict[str, Any]:
        """Everyone who has rated you, best first: `regulars` in the contracts snapshot of the phone."""

        def order(e: dict[str, Any]) -> tuple:
            return -e["level"], e["block_left"], -(e.get("stars") or e.get("points") or 0), e["name"]

        def entry(name: str, st: dict[str, Any], *keys: str) -> dict[str, Any]:
            out = {"name": name, "level": st["level"], "bonus_pct": st["level"] * BONUS_PER_LEVEL_PCT}
            return {**out, "block_left": st["block_left"], **{k: st[k] for k in keys}}

        works = ("points", "avg_points", "good_runs", "aborted")
        return {
            "enabled": bool(extras.settings["regular_guests"]),
            "max_level": MAX_LEVEL,
            "works_good_runs": WORKS_GOOD_RUNS,
            "guests": sorted((entry(n, st, "stars") for n, st in self.states().items()), key=order),
            "works": sorted((entry(n, st, *works) for n, st in self.works_states().items()), key=order),
        }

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

    def pick(self, rng: Any, pool: Any, n: int = 1, *, works: bool = False) -> list[Any]:
        """Choose `n` people (tuples starting with the name) for a special job: regulars more often, blocked ones last."""
        if not extras.settings["regular_guests"]:
            return rng.sample(list(pool), n)
        states = self.works_states() if works else self.states()

        def value(who: Any, key: str) -> int:
            return int((states.get(who[0]) or {}).get(key) or 0)

        willing = [w for w in pool if not value(w, "block_left")]
        out: list[Any] = []
        while willing and len(out) < n:
            who = rng.choices(willing, weights=[1 + value(w, "level") for w in willing])[0]
            willing.remove(who)
            out.append(who)
        # Not enough: whoever has waited longest gives a second chance
        rest = sorted((w for w in pool if w not in out), key=lambda w: value(w, "block_left"))
        return out + rest[: n - len(out)]

    def blocked(self, *, works: bool = False) -> set[str]:
        return {n for n, st in (self.works_states() if works else self.states()).items() if st["block_left"]}

    def recast(self) -> None:
        """Someone may have stopped booking: open offers with them get other people. All other offers keep their price."""
        if not extras.settings["regular_guests"]:
            return
        blocked, offers, out = self.blocked(), self.contracts.ride_offers, []
        for o in offers:
            if o.get("passenger_name") in blocked and isinstance(o.get("plain_offer"), dict):
                used = {x.get("passenger_name") for x in offers}
                riders = RIDE_STYLES.get(str(o.get("ride_style")), RIDE_STYLES["chill"])["riders"]
                if o.get("guest_level") or any(r[0] not in blocked | used for r in riders):
                    o = dict(o["plain_offer"])  # apply() names someone else
            out.append(o)
        self.contracts.ride_offers = out
        self.apply()
        if self.career is not None:
            self.career.recast_offers()

    def price_special(self, offer: dict[str, Any], levels: dict[str, int] | None = None) -> dict[str, Any]:
        """A special job with the extra of its regular guests or works contract. Processed ones stay as they are.

        A group pays the average extra of its passengers, each of them pays an equal share.
        `levels`: people whose level is already fixed in this offer.
        """
        fixed = levels or {}
        jt = offer.get("job_type")
        if not extras.settings["regular_guests"] or "guest_level" in offer or jt not in ("rescue", "test_run", "group"):
            return offer
        out = {**offer, "plain_offer": offer}
        states = self.works_states() if jt == "test_run" else self.states()
        if jt == "group":
            riders = []
            for p in offer["passengers"]:
                st = states.get(p["name"])
                level = fixed.get(p["name"], st["level"] if st else 0)
                quote = self._quote({**st, "level": min(1, level)} if st else None, p["quote"])  # no long way here
                riders.append({**p, "quote": quote, "guest_level": level, "guest_bonus_pct": level * BONUS_PER_LEVEL_PCT})
            out["passengers"] = riders
            level = max(p["guest_level"] for p in riders)
            pct = int(round(sum(p["guest_bonus_pct"] for p in riders) / len(riders)))
        else:
            name = str(offer.get("client" if jt == "test_run" else "customer_name"))
            st = states.get(name)
            level = fixed.get(name, st["level"] if st else 0)
            pct = level * BONUS_PER_LEVEL_PCT
        out.update(guest_level=level, guest_bonus_pct=pct)
        for key in ("base_eur", "clean_bonus_eur", "time_bonus_eur"):
            out[key] = _round10(float(offer.get(key) or 0.0) * (100 + pct) / 100.0)
        out["max_eur"] = out["base_eur"] + out["clean_bonus_eur"] + out["time_bonus_eur"]
        return out

    def switch_special(self, offers: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The same special jobs with or without the extra, as currently set."""
        return [self.price_special(o) for o in self._toggled(offers, extras.settings["regular_guests"])]

    @staticmethod
    def _toggled(offers: list[dict[str, Any]], enabled: bool) -> list[dict[str, Any]]:
        out = []
        for o in offers:
            if not enabled and isinstance(o.get("plain_offer"), dict):
                o = {**o["plain_offer"], "guest_offer": o}
            elif enabled and isinstance(o.get("guest_offer"), dict):
                o = o["guest_offer"]
            out.append(o)
        return out

    def switch(self, enabled: bool) -> None:
        """Show the same offers with or without regular guests. Never rolls new ones (refresh cooldown)."""
        out = self._toggled(self.contracts.ride_offers, enabled)
        self.contracts.ride_offers = out
        self.db.set_cached_ride_offers(out)
        self.apply()
        if self.career is not None:
            self.career.reprice_offers()
        self.recast()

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
        """Elena reports a new level or a new block of a guest, Marco does so for test run clients."""
        with self.db.transaction():
            row = self.db._conn.execute("SELECT value FROM meta WHERE key = ?", (SEEN_META_KEY,)).fetchone()
            try:
                seen = json.loads(row["value"]) if row else None
            except ValueError:
                seen = None
            guests, works = self.states(), self.works_states()
            now = {n: [st["level"], str(st["ride_id"]) if st["stars"] < ANGRY_STARS else ""] for n, st in guests.items()}
            now.update({n: [st["level"], str(st["ride_id"]) if st["bad"] else ""] for n, st in works.items()})
            if now == seen:
                return []
            self.db._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (SEEN_META_KEY, json.dumps(now, ensure_ascii=False))
            )
            if not isinstance(seen, dict) or not extras.settings["regular_guests"]:
                return []  # a save from before, or nobody to report: known from here on, without a message
            changed = {n for n, mark in now.items() if mark != seen.get(n, [0, ""])}
            return self._write_messages(
                messages, game_clock, {n: st for n, st in guests.items() if n in changed},
                {n: st for n, st in works.items() if n in changed}, {n: mark[0] for n, mark in seen.items()},
            )

    def _write_messages(
        self, messages: Any, game_clock: str, guests: dict[str, Any], works: dict[str, Any], levels: dict[str, int]
    ) -> list[dict[str, Any]]:
        events = []

        def wait(st: dict[str, Any]) -> str:
            return f"Finish {st['block_left']} more {'job' if st['block_left'] == 1 else 'jobs'}, then you get another chance."

        for name, st in guests.items():
            helped = st["tier"].startswith("rescue:") and st["tier"] != "rescue:tow"  # nobody rode along
            if st["level"]:
                praise = "was glad about your help" if helped else "loved the drive"
                body = (
                    f"{name} {praise} ({st['stars']:.1f}★) and wants you again. "
                    f"Regular guest level {st['level']}: +{st['level'] * BONUS_PER_LEVEL_PCT}% pay."
                )
            elif st["block_left"]:
                what = "your help" if helped else "the last ride"
                body = f"{name} was not happy with {what} ({st['stars']:.1f}★) and won't book you for now. {wait(st)}"
            elif levels.get(name):
                body = f"{name} rated you {st['stars']:.1f}★ this time and is no longer a regular guest. The extra is gone for now."
            else:
                continue
            key = f"guest_{st['ride_id']}"
            if st["tier"].startswith("group:"):
                key += f"_{name}"  # several people rate the same ride
            ev = messages._emit_msg(msg_key=key, contact_id="elena", body=body, game_clock=game_clock)
            if ev:
                events.append(ev)
        for name, st in works.items():
            if st["level"]:
                body = f"Works contract for {name}, now level {st['level']}: +{st['level'] * BONUS_PER_LEVEL_PCT}% pay for test runs."
            elif st["block_left"] and st["aborted"]:
                body = f"The test run for {name} was broken off, no more bookings for now. {wait(st)}"
            elif st["block_left"]:
                body = f"The last test run for {name} went badly ({st['points']} points), no more bookings for now. {wait(st)}"
            elif levels.get(name):
                body = (
                    f"Works contract for {name}, on hold: {int(st['avg_points'])} points on average in the last {WORKS_AVG_RUNS} runs. "
                    f"The extra comes back above {WORKS_GOOD_POINTS}."
                )
            else:
                continue
            ev = messages._emit_msg(
                msg_key=f"works_{st['ride_id']}", contact_id="marco", body=body, game_clock=game_clock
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

    get_snapshot = contracts.get_snapshot
    contracts.get_snapshot = lambda: {**get_snapshot(), "regulars": guests.snapshot()}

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
