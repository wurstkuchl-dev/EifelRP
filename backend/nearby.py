"""
EifelRP Career Edition - all open jobs in one list, with context (not part of upstream EifelRP).

Read only: every offer stays in the list of its own app and is accepted through that app's endpoint.
Everything here is computed when it is sent and never saved.

  JobBoard.jobs()   one entry per open offer of every app, nearest start first
  follow_up()       the nearest other offer that starts where a job ends

New kinds of offers: a job in one of the lists of OFFER_LISTS shows up by itself (its `title` and `icon` are
used). A new list needs one more line there.

`install(app)` adds the context to every offer of the contracts snapshot, puts the whole list into it as
`nearby`, serves GET /api/jobs/nearby and keeps phones with an open offer list up to date. A phone says
{"type": "jobs_watch", "on": true} over the WebSocket while such a list is on screen. Without that,
nothing is sent.
"""

from __future__ import annotations

import math
import time
from typing import Any, Callable

from backend.career_jobs import RESCUE_MIN_APPROACH_M
from backend.contracts import CLEAN_STREAK_STEP_PCT, _round10
from backend.garage import _extract_model
from backend.messages import QUEST_BY_ID, TIER_ORDER, resolve_named_stop
from backend.nordschleife import EXAM_GATE_X, EXAM_GATE_Z, NORDSCHLEIFE_BTG_KM

ROAD_FACTOR = 1.25  # straight line to road, as contracts.py prices jobs without a road map
FOLLOW_UP_MAX_M = 600.0  # straight line
PUSH_EVERY_SEC = 5.0
MIN_PUSH_GAP_SEC = 1.0  # between updates sent at once, grows up to PUSH_EVERY_SEC while the situation keeps flipping
MIN_JOB_KM = 0.5  # shortest distance a job is priced with

# Key in the contracts snapshot, screen of the phone, current offers
OFFER_LISTS: tuple[tuple[str, str, Callable[[Any], list[dict[str, Any]]]], ...] = (
    ("offers", "jobs", lambda app: app.contracts.offers),
    ("ride_offers", "rides", lambda app: app.contracts.ride_offers),
    ("taxi_offers", "taxi", lambda app: app.contracts.taxi_offers),
    ("career_offers", "gigs", lambda app: app.career.offers),
)
# Special jobs bring their own title and icon
LABELS = {
    "courier": ("Courier", "📦"),
    "passenger": ("Passenger", "🧑"),
    "taxi": ("NurbTaxi", "🏁"),
    "quest": ("Special Quest", "★"),
}


def _place(stop: dict[str, Any] | None) -> dict[str, Any] | None:
    if not stop:
        return None
    return {"poi_id": stop.get("poi_id") or None, "name": str(stop["name"]), "x": float(stop["x"]), "z": float(stop["z"])}


def _gap_m(a: dict[str, Any], b: dict[str, Any]) -> float:
    return math.hypot(a["x"] - b["x"], a["z"] - b["z"])


def follow_up(job: dict[str, Any], jobs: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Nearest other offer of any kind that starts within FOLLOW_UP_MAX_M of this job's destination.

    Offers this driver cannot take anyway (`lasting_block`) do not count."""
    if job["end"] is None:
        return None
    best, best_m = None, FOLLOW_UP_MAX_M
    for other in jobs:
        if other["start"] is None or other["lasting_block"] or (other["kind"], other["id"]) == (job["kind"], job["id"]):
            continue
        gap = _gap_m(job["end"], other["start"])
        if gap <= best_m and (best is None or gap < best_m):
            best, best_m = other, gap
    if best is None:
        return None
    return {
        "kind": best["kind"],
        "kind_label": best["kind_label"],
        "id": best["id"],
        "name": best["title"],
        "distance_m": int(round(best_m / 10.0) * 10),
    }


class JobBoard:
    def __init__(self, app: Any) -> None:
        self.app = app

    # ------------------------------------------------------------------ entries
    def _entry(
        self,
        *,
        kind: str,
        job_id: str,
        app: str,
        label: str,
        icon: str,
        title: str,
        start: dict[str, Any] | None,
        end: dict[str, Any] | None,
        distance_km: float | None,
        pay_eur: float,
        hint: str,
        blocked_reason: str,
        lasting_block: bool,
        pos: tuple[float, float] | None,
        streak_pct: int = 0,
        contact_id: str | None = None,
    ) -> dict[str, Any]:
        approach_km = None
        if pos is not None and start is not None:
            approach_km = math.hypot(start["x"] - pos[0], start["z"] - pos[1]) * ROAD_FACTOR / 1000.0
        per_km = per_km_total = None
        if kind == "rescue":  # the drive to the breakdown is the job itself
            if approach_km is not None:
                per_km = pay_eur / max(MIN_JOB_KM, approach_km + (distance_km or 0.0))
        elif distance_km:
            per_km = pay_eur / distance_km
            if approach_km is not None:
                per_km_total = pay_eur / (distance_km + approach_km)
        return {
            "kind": kind,
            "kind_label": label,
            "icon": icon,
            "id": job_id,
            "app": app,
            "contact_id": contact_id,
            "title": title,
            "start_name": start["name"] if start else "",
            "start": start,
            "end": end,
            "approach_km": None if approach_km is None else round(approach_km, 2),
            "distance_km": None if distance_km is None else round(distance_km, 2),
            "pay_eur": round(pay_eur, 2),
            "streak_pct": streak_pct,  # above 0: pay_eur and both values per km contain the streak bonus
            "eur_per_km": None if per_km is None else round(per_km, 2),
            "eur_per_km_total": None if per_km_total is None else round(per_km_total, 2),  # with the approach
            "hint": hint,
            "blocked": bool(blocked_reason),
            "blocked_reason": blocked_reason,
            "lasting_block": lasting_block,  # stays when the running job, quest or test drive is over
            "follow_up": None,
        }

    def _own_cars(self, g_cur: dict[str, Any]) -> list[dict[str, Any]]:
        """The current car. In a car that is only lent for now, or without one, the cars in the garage."""
        app = self.app
        raw = g_cur["raw_model"]
        if raw and app.trial.state is None and not app.career.is_foreign_car(raw):
            return [g_cur]
        return [app.garage.resolve_model(car["name"]) for car in app.garage._owned] or [g_cur]

    def _offer_block(self, offer: dict[str, Any], g_cur: dict[str, Any], cars: list[dict[str, Any]]) -> tuple[str, bool]:
        """Why the accept endpoint would refuse this offer right now or an empty string, and whether that lasts."""
        app = self.app

        def refusal(car: dict[str, Any]) -> str:
            try:
                app._check_accept(offer, car)
            except ValueError as exc:
                return str(exc)
            return ""

        lasting = all(refusal(car) for car in cars)
        if app.contracts.active is not None:
            return "Finish or cancel your active job before accepting another.", lasting
        try:
            app._require_no_quest()
            app._require_no_trial()
        except ValueError as exc:
            return str(exc), lasting
        return refusal(g_cur), lasting

    def _time_bonus_dropped(self, offer: dict[str, Any], pos: tuple[float, float] | None) -> bool:
        """Would accepting this breakdown here drop its time bonus? Same distance as CareerJobs.accept."""
        stop = offer["stops"][0]
        x, z = float(stop["x"]), float(stop["z"])
        # A road is never shorter than the straight line: far away needs no route
        if pos is None or math.hypot(pos[0] - x, pos[1] - z) >= RESCUE_MIN_APPROACH_M:
            return False
        road = self.app.career._road(pos[0], pos[1], x, z)
        return (road[0] if road is not None else math.hypot(pos[0] - x, pos[1] - z) * 1.3) < RESCUE_MIN_APPROACH_M

    @staticmethod
    def _offer_hint(offer: dict[str, Any]) -> str:
        req = offer.get("requirements") or {}
        parts = []
        if offer.get("guest_level"):
            parts.append(f"Regular +{offer['guest_bonus_pct']}%")
        if offer.get("target_sec"):
            m, s = divmod(int(offer["target_sec"]), 60)
            parts.append(f"Limit {m}:{s:02d}")
        if offer.get("problem"):
            parts.append(str(offer["problem"]))
        if req.get("seats_needed"):
            parts.append(f"Needs {req['seats_needed']} seats")
        if req.get("car_name"):
            parts.append(f"Car: {req['car_name']}")
        return " · ".join(parts)

    def _offer_jobs(self, g_cur: dict[str, Any], pos: tuple[float, float] | None) -> list[dict[str, Any]]:
        out = []
        streak_pct = self.app.db.get_clean_streak() * CLEAN_STREAK_STEP_PCT
        cars = self._own_cars(g_cur)
        for _key, screen, offers in OFFER_LISTS:
            for o in list(offers(self.app)):
                kind = str(o.get("job_type") or "courier")
                label, icon = LABELS.get(kind, ("Special Job", "🛠"))
                # What would be paid now without the bonuses, rounded like accepting and paying out do
                mult = 1.0 if o.get("payout_mult_fixed") else max(1.0, min(5.0, float(g_cur.get("payout_mult") or 1.0)))
                pay = _round10(float(o["base_eur"]) * mult)
                # NurbTaxi laps do not touch the streak
                streak_eur = 0.0 if kind == "taxi" else _round10(pay * streak_pct / 100.0)
                blocked_reason, lasting = self._offer_block(o, g_cur, cars)
                if kind == "rescue":  # distance_km has a lower limit there, without a tow it is zero
                    km = float(o.get("distance_m") or 0.0) / 1000.0 or None
                else:
                    km = float(o["distance_km"])
                entry = self._entry(
                    kind=kind,
                    job_id=str(o["id"]),
                    app=screen,
                    label=str(o.get("title") or label),
                    icon=str(o.get("icon") or icon),
                    title=str(o.get("cargo") or o.get("title") or label),
                    start=_place(o["pickup"]),
                    end=_place(o["dropoff"]),
                    distance_km=km,
                    pay_eur=pay + streak_eur,
                    hint=self._offer_hint(o),
                    blocked_reason=blocked_reason,
                    lasting_block=lasting,
                    pos=pos,
                    streak_pct=streak_pct if streak_eur > 0 else 0,
                )
                if kind == "rescue":
                    entry["time_bonus_dropped"] = self._time_bonus_dropped(o, pos)
                out.append(entry)
        return out

    def _quest_jobs(self, g_cur: dict[str, Any], pos: tuple[float, float] | None) -> list[dict[str, Any]]:
        app = self.app
        out = []
        general = ""  # same order as the accept endpoint
        try:
            app._require_no_trial()
            if not g_cur["allowed_for_jobs"]:
                general = g_cur["reason"] or "Switch to an owned vehicle in ACE first."
        except ValueError as exc:
            general = str(exc)
        label, icon = LABELS["quest"]
        cars = [c for c in self._own_cars(g_cur) if c["allowed_for_jobs"]]
        best_tier = max((TIER_ORDER.get(str(c.get("tier") or "starter"), 0) for c in cars), default=0)
        licensed = app.db.get_ring_taxi_license(required_laps=3)["unlocked"]
        for q in app.messages.get_snapshot(current_car_tier=str(g_cur.get("tier") or "starter"))["quests"]:
            if not q["unlocked"] or q["completed"] or q["active"]:
                continue
            reason = general or q["blocked_reason"]
            lasting = (
                not cars
                or (q["require_license"] and not licensed)
                or best_tier < TIER_ORDER.get(str(q["min_tier"] or "starter"), 0)
            )
            hints = []
            if q["kind"] == "btg_lap":
                start = end = {"poi_id": None, "name": "Touristenfahrten Gate", "x": float(EXAM_GATE_X), "z": float(EXAM_GATE_Z)}
                km = NORDSCHLEIFE_BTG_KM
                hints.append(f"BTG < {q['target_btg_formatted']}")
            else:
                stops = [_place(resolve_named_stop(name, app._cached_pois)) for name in QUEST_BY_ID[q["id"]]["stops"]]
                start, end, km = stops[0], stops[-1], None
                if None in stops:
                    lasting = True
                    missing = q["stops"][stops.index(None)]
                    reason = reason or f"Map landmark '{missing}' not found."
                else:
                    km = sum(_gap_m(a, b) for a, b in zip(stops, stops[1:])) * ROAD_FACTOR / 1000.0
                hints.append(f"{len(stops)} stops")
            if q["no_tickets"]:
                hints.append("No tickets")
            if q["min_tier_label"]:
                hints.append(q["min_tier_label"])
            out.append(
                self._entry(
                    kind="quest",
                    job_id=q["id"],
                    app="messages",
                    label=label,
                    icon=icon,
                    title=q["title"],
                    start=start,
                    end=end,
                    distance_km=km,
                    pay_eur=float(q["payout_eur"]),  # fixed, neither car tier nor streak count
                    hint=" · ".join(hints),
                    blocked_reason=reason,
                    lasting_block=lasting,
                    pos=pos,
                    contact_id=q["contact_id"],
                )
            )
        return out

    # ------------------------------------------------------------------ list
    def snapshot(self) -> dict[str, Any]:
        """{"has_position", "jobs"}: nearest start first, without a position the best paid first."""
        app = self.app
        telemetry = app.latest_telemetry
        pos = app.career._car_pos(telemetry)
        # Not garage.get_current: that would swallow the car change the telemetry loop is about to report
        g_cur = app.garage.resolve_model(_extract_model(telemetry))
        jobs: list[dict[str, Any]] = []
        for name, source in (("offers", self._offer_jobs), ("quests", self._quest_jobs)):
            try:
                jobs += source(g_cur, pos)
            except Exception:  # the list is an extra, accepting and paying jobs must not depend on it
                app._report_loop_error(f"nearby {name}")
        for job in jobs:
            job["follow_up"] = follow_up(job, jobs)
        far = math.inf
        jobs.sort(key=lambda j: (far if j["approach_km"] is None else j["approach_km"], -j["pay_eur"]))
        return {"has_position": pos is not None, "jobs": jobs}


class Watch:
    """What a phone with an open offer list got last, and when."""

    def __init__(self) -> None:
        self.on = False
        self.sent: Any = None  # last list, None: it needs a whole one
        self.sent_at = self.checked_at = self.moved_at = self.hurried_at = -math.inf
        self.situation: Any = None  # at the last check
        self.seen: Any = None  # at the last tick
        self.gap = MIN_PUSH_GAP_SEC

    def due(self, sit: Any, now: float) -> bool:
        if sit != self.seen:
            self.seen, self.moved_at = sit, now
        elif now - self.moved_at >= PUSH_EVERY_SEC:
            self.gap = MIN_PUSH_GAP_SEC
        if now - self.checked_at >= PUSH_EVERY_SEC:
            return True
        if self.sent is None:
            return now - self.sent_at >= MIN_PUSH_GAP_SEC
        if sit == self.situation or now - max(self.sent_at, self.hurried_at) < self.gap:
            return False
        self.hurried_at = now
        self.gap = min(PUSH_EVERY_SEC, self.gap * 2)
        return True


def install(app: Any) -> None:
    board = JobBoard(app)
    app.job_board = board
    contracts, server = app.contracts, app.server
    get_snapshot, on_ws_message = contracts.get_snapshot, server.on_ws_message

    def snapshot_with_context() -> dict[str, Any]:
        snap = get_snapshot()
        nearby = board.snapshot()
        by_key = {(j["app"], j["id"]): j for j in nearby["jobs"]}
        for key, screen, _offers in OFFER_LISTS:
            offers = []
            for o in snap[key]:
                job = by_key.get((screen, str(o["id"])))
                if job is not None:  # copies: the stored offer keeps the approach it was priced with
                    o = {
                        **o,
                        "approach_km": job["approach_km"],
                        "has_approach": job["approach_km"] is not None,
                        "eur_per_km": job["eur_per_km"],
                        "eur_per_km_total": job["eur_per_km_total"],
                        "follow_up": job["follow_up"],
                    }
                offers.append(o)
            snap[key] = offers
        snap["nearby"] = nearby
        return snap

    contracts.get_snapshot = snapshot_with_context

    async def api_nearby(_req: Any, _params: dict[str, str]) -> tuple[int, Any]:
        return 200, board.snapshot()

    def situation() -> tuple[Any, ...]:
        """Whatever changes pay or blocks at once: this is sent right away, driving only every few seconds.
        A change that comes too soon after the last update waits for its turn, see Watch.due."""
        return (
            _extract_model(app.latest_telemetry),
            app.trial.state is not None,
            (contracts.active or {}).get("id"),
            (app.messages.active_quest or {}).get("quest_id"),
        )

    async def push(clients: list[Any], sit: tuple[Any, ...], now: float) -> None:
        nearby = board.snapshot()
        for c in clients:
            w = c.jobs_watch
            changed = nearby != w.sent
            w.checked_at, w.situation, w.sent = now, sit, nearby
            if changed:
                w.sent_at = now
                await c.send_json({"type": "jobs_nearby", "nearby": nearby})

    async def ws_message(client: Any, msg: dict[str, Any]) -> None:
        if msg.get("type") != "jobs_watch":
            await on_ws_message(client, msg)
            return
        w = getattr(client, "jobs_watch", None)
        if w is None:
            w = client.jobs_watch = Watch()
        w.on = msg.get("on") is True
        if w.on:
            w.sent = None
            now, sit = time.monotonic(), situation()
            if w.due(sit, now):  # otherwise a tick within the next second sends it
                await push([client], sit, now)

    async def step(_frame: dict[str, Any], now: float, _ctx: dict[str, Any]) -> None:
        watching = [c for c in list(server.clients) if getattr(c, "jobs_watch", None) and c.jobs_watch.on and not c.closed]
        if not watching:
            return
        sit = situation()
        due = [c for c in watching if c.jobs_watch.due(sit, now)]
        if due:
            await push(due, sit, now)

    server.on_ws_message = ws_message
    app._step_nearby = step
    server.add_route("GET", "/api/jobs/nearby", api_nearby)
