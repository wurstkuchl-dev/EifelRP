"""
EifelRP Career Edition - the rival: Jonas R. from Adenau (not part of upstream EifelRP).

install(app) hooks into the finished objects like driving_record.py. Texts are English,
frontend/js/lang_de.js translates them.

Duel: Nordschleife BTG best per car class (tier of the owned car).
  Your first lap in a class: his time is INITIAL_LEAD faster.
  All times are compared as they are shown, in tenths. The same time is a tie, you do not lead then.
  You beat it: he congratulates. COMEBACK_SESSIONS play sessions later he answers with a new time,
  at most MAX_COMEBACK_LEAD below yours, if you still own a car of that class. Until then his time stays as it is.
  No lap yet: a fixed target time for the class.
  Only valid laps in an owned car count, no rentals, test drives or transfer cars.

Play session: one start of the program in which at least SESSION_MIN_M were driven in Eifel Free Roam, in any
  car. It is counted once, at the moment that distance is reached. His answer comes when the seventh session
  after the one with your lap is counted. A program left running for days is still one session.

Messages: one per play session and occasion, mockery (ticket, lost streak) once per real day.
  What he writes while the program starts (introduction) is only marked as unread, without a notification.

State: meta key `rival` (see Rival._load). Can be switched off under Settings (backend/extras.py): no messages
and no duel data, laps and sessions are still noted.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
import copy
import json
import math
import time
from typing import Any
import zlib

from backend import extras
from backend.car_catalog import CAR_TIERS
from backend.nordschleife import LAP_MAX_TELEPORT_M, format_lap_time
from backend.telemetry import is_eifel_free_roam

META_KEY = "rival"
CONTACT_ID = "jonas"

INITIAL_LEAD = 0.03
COMEBACK_LEADS = (0.010, 0.005, 0.015)  # taken in turn
MAX_COMEBACK_LEAD = max(COMEBACK_LEADS)
COMEBACK_SESSIONS = 7
SESSION_MIN_M = 1000.0

# BTG target per class while you have no lap there
TARGET_SEC: dict[str, float] = {"starter": 570.0, "street": 530.0, "sport": 495.0, "super": 465.0, "gt": 430.0}

# {cls} class code (T1 to T5), {mine} your time, {rival} his time, {target} target time, {gap} seconds between both
TEXTS: dict[str, tuple[str, ...]] = {
    "intro_new": (
        "Jonas R. here, from the workshop in Adenau. New face on the Ring? {target} BTG in a {cls} car, that is the time to beat. I'll be watching.",
        "Hey, Jonas R. from Adenau, my father runs the workshop. I grew up on the Nordschleife. Show me {target} BTG in a {cls} car, then we can talk.",
    ),
    "intro_known": (
        "Jonas R. here, from the workshop in Adenau. I saw your {mine} BTG in a {cls} car. Decent. Mine is {rival}. Come and get it.",
        "Hey, Jonas R. from Adenau, my father runs the workshop. People talk about your {mine} BTG in a {cls} car. I drove {rival}. Just so you know.",
    ),
    "intro_behind": (  # the rival was switched off while you caught up with him
        "Jonas R. here, from the workshop in Adenau. I saw your {mine} BTG in a {cls} car. My best is {rival}, so I have some work to do. Enjoy it while it lasts.",
        "Hey, Jonas R. from Adenau, my father runs the workshop. {mine} BTG in a {cls} car, not bad at all. I only have {rival}. For now.",
    ),
    "target": (
        "A {cls} car now? Then here is your target: {target} BTG. Everything slower is sightseeing.",
        "I heard you bought a {cls} car. {target} BTG is what I expect from it. From the car, not from you.",
        "New class, new homework: {target} BTG in your {cls} car. Take your time. You will need it.",
    ),
    "first": (
        "{mine} BTG in a {cls} car, so you are on the board. I drove {rival}. Now you know where the front is.",
        "First time in {cls}: {mine} BTG. Not bad for a start. Mine is {rival}, and I had to brake for a tourist.",
        "I wrote down your {mine} BTG in {cls}. Right below my {rival}.",
    ),
    "first_fast": (
        "{mine} BTG in {cls}, faster than the target I gave you. Respect. So I went out myself: {rival}.",
        "Okay, {mine} BTG in a {cls} car beats my target. Fair is fair. But a target is not my best time. That one is {rival}.",
    ),
    "closer": (
        "{mine} BTG in {cls}? You are getting closer. Still {gap} s to my {rival}.",
        "New best for you in {cls}: {mine} BTG. I am still {gap} s ahead with {rival}. Keep trying, I like the company.",
        "I saw your {mine} BTG in {cls}. Clean lap. {gap} s are missing to my {rival}.",
    ),
    "tie": (
        "{mine} BTG in {cls}? That is exactly my time. A tie does not count, so I am still the one to beat.",
        "Same time as me in {cls}: {mine} BTG. Nobody remembers a draw. Come back when you are faster.",
    ),
    "beaten": (
        "{mine} BTG in {cls}. That is faster than my {rival}. Congratulations. There, I said it. Give me some time.",
        "Okay. {mine} BTG beats my {rival} in {cls}. Good lap, honestly. Don't get used to it.",
        "I checked the clock twice: {mine} BTG in {cls}, my {rival} is history. Well done. I am off to change my tyres.",
    ),
    "ahead": (
        "{mine} BTG in {cls}, and you were already ahead of me. Now you are just showing off.",
        "Even faster in {cls}? {mine} BTG. Fine. My {rival} looks old now. I am working on it.",
    ),
    "comeback": (
        "Early morning, dry track, no traffic: {rival} BTG in {cls}. Your {mine} was nice while it lasted.",
        "I am back in front in {cls}: {rival} BTG against your {mine}. Your turn.",
        "You thought I would let your {mine} in {cls} stand? {rival} BTG. My father held the stopwatch.",
    ),
    "ticket": (
        "I heard the speed camera got you. At least someone took a picture of you being fast.",
        "A speeding ticket? The Nordschleife has no speed cameras. Just a hint.",
        "The whole workshop is laughing about your speed camera photo. You blinked.",
    ),
    "streak": (
        "Your clean streak is gone? Happens to the best. And to you.",
        "I heard your clean streak is over. We do bodywork too, by the way. Friends pay full price.",
        "Clean streak lost? Nobody will hear about it from me. Except the whole of Adenau.",
    ),
}


def today() -> str:
    return time.strftime("%Y-%m-%d")


def shown(sec: float) -> float:
    """A time as the phone shows it. Everything is compared on this basis."""
    return round(sec, 1)


def lead_time(sec: float, lead: float) -> float:
    """`lead` faster than `sec`, in tenths, rounded up so that the lead is never exceeded: neither against the
    exact time nor against the one shown."""
    return math.ceil(round(max(sec, shown(sec)) * (1.0 - lead) * 10.0, 6)) / 10.0


def _fmt(sec: float) -> str:
    return format_lap_time(shown(sec))  # rounded first, 479.96 s would read 7:60.0


def _is_time(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value < 36000


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


class Rival:
    def __init__(self, app: Any) -> None:
        self.app = app
        self.db = app.db
        self._start_run()
        self.state = self._load()
        self._save()

    def _start_run(self) -> None:
        self._said: set[str] = set()  # occasions of this play session
        self._driven_m = 0.0
        self._last_xz: tuple[float, float] | None = None
        self._counted = False  # this play session is in state["sessions"]
        self._taunt = ""  # "ticket" or "streak", waiting for the next tick
        self._events: list[dict[str, Any]] = []  # already saved, not sent yet
        self._changed = False  # new duel data without a message

    # --- State ---
    def _load(self) -> dict[str, Any]:
        """sessions: play sessions so far, intro: he has introduced himself, asked: classes with a known target,
        classes: {tier: {mine: exact, rival: in tenths, beaten_at: session in which you took the lead or None,
        comebacks}}. Missing or broken parts are rebuilt, from the lap history if necessary."""
        row = self.db._conn.execute("SELECT value FROM meta WHERE key = ?", (META_KEY,)).fetchone()
        try:
            data = json.loads(row["value"]) if row else None
        except (TypeError, ValueError):
            data = None
        if not isinstance(data, dict):
            data = {}
        sessions, asked = _count(data.get("sessions")), data.get("asked")
        saved = data.get("classes") if isinstance(data.get("classes"), dict) else {}
        classes = {t: e for t in CAR_TIERS if (e := self._checked(saved.get(t), sessions))}
        if not {"sessions", "intro", "asked", "classes"} <= data.keys() or any(t in saved and t not in classes for t in CAR_TIERS):
            # First start or an incomplete state: take over your best laps without a message
            for tier, sec in self._best_laps().items():
                classes.setdefault(tier, self._entry(sec))
        known = {t for t in asked if t in list(CAR_TIERS)} if isinstance(asked, list) else self._owned_tiers() | set(classes)
        return {"sessions": sessions, "intro": data.get("intro") is True, "asked": sorted(known), "classes": classes}

    def _checked(self, saved: Any, sessions: int) -> dict[str, Any] | None:
        """A saved class with everything that is missing filled in, None without your time."""
        if not isinstance(saved, dict) or not _is_time(saved.get("mine")):
            return None
        entry = self._entry(float(saved["mine"]))
        if _is_time(saved.get("rival")):
            entry["rival"] = lead_time(float(saved["rival"]), 0.0)
        entry["comebacks"] = _count(saved.get("comebacks"))
        if shown(entry["mine"]) < entry["rival"]:  # you lead, so he has to answer some day
            at = saved.get("beaten_at")
            entry["beaten_at"] = min(sessions, _count(at)) if at is not None else sessions
        return entry

    @contextmanager
    def _change(self) -> Iterator[None]:
        """Change the state and write messages: everything is saved together, or nothing has happened."""
        before = copy.deepcopy(self.state), set(self._said)
        try:
            with self.db.transaction():
                yield
                self._save()
        except BaseException:
            self.state, self._said = before
            raise

    def _save(self) -> None:
        with self.db.transaction():
            self.db._conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (META_KEY, json.dumps(self.state)))

    @staticmethod
    def _entry(sec: float) -> dict[str, Any]:
        return {"mine": sec, "rival": lead_time(sec, INITIAL_LEAD), "beaten_at": None, "comebacks": 0}

    def _owned_tiers(self) -> set[str]:
        return {str(c["tier"]) for c in self.db.list_garage_cars()} & set(CAR_TIERS)

    def _best_laps(self) -> dict[str, float]:
        """Best valid lap per class from the lap history. It does not mark licensed rental laps, so only laps
        since the purchase of a car you still own count.

        Known limitation: a lap in a customer's car (Vehicle Transfer) of a model you own at the same time looks like
        one of yours here. The history does not tell when a transfer began, and nothing at all about cancelled ones.
        Laps driven since this version are checked while driving, see lap_class."""
        laps = [r for r in self.db.get_car_logbook_sources()["laps"] if r["valid"] and float(r["lap_time_sec"]) > 0]
        best: dict[str, float] = {}
        for car in self.db.list_garage_cars():
            tier = str(car["tier"])
            for lap in laps:
                if tier not in CAR_TIERS or str(lap["completed_at"]) < str(car["acquired_at"]):
                    continue
                if self.app.garage._model_matches_owned_car(str(lap["car_model"]), car):
                    best[tier] = min(best.get(tier, math.inf), round(float(lap["lap_time_sec"]), 2))
        return best

    def reset(self) -> None:
        """Career reset, after garage and laps were cleared."""
        self._start_run()
        with self.db.transaction():
            self.db._conn.execute("DELETE FROM meta WHERE key = ?", (META_KEY,))
        self.state = self._load()
        self._save()

    # --- Driving ---
    def drive(self, frame: dict[str, Any]) -> bool:
        """Every tick. True when this play session has just been counted."""
        if self._counted:
            return False
        car = frame.get("car") or {}
        if not (frame.get("connected") and frame.get("physics_valid") and frame.get("status_code") == 2 and is_eifel_free_roam(frame)):
            self._last_xz = None
            return False
        xz = float(car.get("x") or 0.0), float(car.get("z") or 0.0)
        step = math.dist(xz, self._last_xz) if self._last_xz else 0.0
        self._last_xz = xz
        if step <= LAP_MAX_TELEPORT_M:
            self._driven_m += step
        if self._driven_m < SESSION_MIN_M:
            return False
        self._count_session()
        return True

    def _count_session(self) -> None:
        if not self._counted:
            with self._change():
                self.state["sessions"] += 1
            self._counted = True

    def lap_class(self, car_model: str) -> str | None:
        """Class of the car if a lap in it counts: your own, not rented, borrowed or handed over."""
        app = self.app
        cur = app.garage.resolve_model(car_model)
        if not cur["owned"] or cur["tier"] not in CAR_TIERS or app.rentals.is_model_active_rental(car_model):
            return None
        exempt = app.economy.repair_exempt  # test drive and transfer cars, see career_jobs.install
        return None if exempt is not None and exempt({"driver": {"car_model": car_model}}) else str(cur["tier"])

    def note_lap(self, sec: float, car_model: str, game_clock: str) -> None:
        """A valid Nordschleife lap."""
        sec = round(float(sec), 2)
        tier = self.lap_class(car_model) if sec > 0 else None
        if tier is None:
            return
        self._count_session()
        entry = self.state["classes"].get(tier)
        if entry is not None and shown(sec) >= shown(entry["mine"]):
            return
        if entry is None:
            kind = "first_fast" if shown(sec) < TARGET_SEC[tier] else "first"
            entry = self._entry(sec)
        else:
            was_ahead, theirs = shown(entry["mine"]) < entry["rival"], entry["rival"]
            entry = {**entry, "mine": sec}
            if shown(sec) >= theirs:
                kind = "tie" if shown(sec) == theirs else "closer"
            else:
                kind = "ahead" if was_ahead else "beaten"
            if kind == "beaten":
                entry["beaten_at"] = self.state["sessions"]
        with self._change():
            self.state["classes"][tier] = entry
            ev = self._say(kind, f"lap_{tier}_{round(shown(sec) * 10)}", game_clock, tier=tier)
        if ev:
            self._events.append(ev)
        else:
            self._changed = True

    def taunt(self, kind: str) -> None:
        """Only noted here: a lost streak may be part of a larger transaction. A ticket says more than the streak it cost."""
        if extras.settings["rival"] and (kind == "ticket" or not self._taunt):
            self._taunt = kind

    # --- Messages ---
    def _say(self, kind: str, key: str, game_clock: str, *, tier: str = "") -> dict[str, Any] | None:
        occasion = f"{kind}:{tier}" if kind in ("first", "first_fast", "closer", "tie", "beaten", "ahead") else kind
        if not extras.settings["rival"] or occasion in self._said:
            return None
        entry = self.state["classes"].get(tier)
        values = {"cls": CAR_TIERS[tier]["code"], "target": _fmt(TARGET_SEC[tier])} if tier else {}
        if entry:
            values.update(mine=_fmt(entry["mine"]), rival=_fmt(entry["rival"]), gap=f"{abs(shown(entry['mine']) - entry['rival']):.1f}")
        variants = TEXTS[kind]
        body = variants[zlib.crc32(key.encode()) % len(variants)].format(**values)  # same event, same text
        ev = self.app.messages._emit_msg(msg_key=f"rival_{key}", contact_id=CONTACT_ID, body=body, game_clock=game_clock)
        if ev:
            self._said.add(occasion)
        return ev

    def new_messages(self, game_clock: str) -> list[dict[str, Any]]:
        """Everything he has to say right now, called whenever the phone messages are brought up to date."""
        taunt, self._taunt = self._taunt, ""  # cleared even when switched off, the tick asks for it again otherwise
        if not extras.settings["rival"]:
            pass
        elif not self.state["intro"]:
            self._keep(self._introduce(game_clock))
        else:
            self._keep(self._comeback(game_clock))
            self._keep(self._name_target(game_clock))
            if taunt:
                self._keep(self._say(taunt, f"taunt_{today()}", game_clock))
        events, self._events = self._events, []
        return events

    def _keep(self, ev: dict[str, Any] | None) -> None:
        """Until all of them are ready: an error in between must not swallow what is already saved."""
        if ev:
            self._events.append(ev)

    def _introduce(self, game_clock: str) -> dict[str, Any] | None:
        classes = self.state["classes"]
        if classes:
            leads = [t for t, e in classes.items() if e["rival"] < shown(e["mine"])]
            kind = "intro_known" if leads else "intro_behind"
            tier = min(leads or classes, key=lambda t: classes[t]["mine"])
        else:
            kind, tier = "intro_new", max(self._owned_tiers() or {"starter"}, key=list(CAR_TIERS).index)
        with self._change():
            self.state["intro"] = True
            self.state["asked"] = sorted({*self.state["asked"], tier})
            return self._say(kind, "intro", game_clock, tier=tier)

    def _comeback(self, game_clock: str) -> dict[str, Any] | None:
        """One class per play session, the one that has waited longest."""
        if not self._counted or "comeback" in self._said:
            return None
        classes, owned = self.state["classes"], self._owned_tiers()
        due = [
            t for t, e in classes.items()
            if t in owned and e["beaten_at"] is not None and self.state["sessions"] - e["beaten_at"] >= COMEBACK_SESSIONS
        ]
        if not due:
            return None
        tier = min(due, key=lambda t: classes[t]["beaten_at"])
        e = classes[tier]
        new = lead_time(e["mine"], COMEBACK_LEADS[e["comebacks"] % len(COMEBACK_LEADS)])
        with self._change():
            classes[tier] = {**e, "rival": new, "beaten_at": None, "comebacks": e["comebacks"] + 1}
            return self._say("comeback", f"comeback_{tier}_{round(new * 10)}", game_clock, tier=tier)

    def _name_target(self, game_clock: str) -> dict[str, Any] | None:
        """You own a car of a class without a lap: he names the target once, one class per play session."""
        if "target" in self._said:
            return None
        missing = self._owned_tiers() - set(self.state["asked"]) - set(self.state["classes"])
        if not missing:
            return None
        tier = min(missing, key=list(CAR_TIERS).index)
        with self._change():
            self.state["asked"] = sorted({*self.state["asked"], tier})
            return self._say("target", f"target_{tier}", game_clock, tier=tier)

    # --- Phone ---
    def snapshot(self) -> dict[str, Any]:
        """`duel` in the messages snapshot of the phone.

        enabled      switched on in Settings. If not, `classes` is empty.
        contact_id   the contact it belongs to
        classes      one entry per car class, T1 to T5:
          tier, tier_code, tier_label
          player_sec, player_formatted   your best lap, None and "" without one
          rival_sec, rival_formatted     his time, or the target time if `is_target`
          is_target                      True as long as you have no lap in this class
          leader                         "player", "rival", "tie" or None if `is_target`
          gap_sec                        seconds between both, 0.0 only for a tie, None if `is_target`
        All times are in tenths, so numbers and texts always agree.
        """
        enabled = bool(extras.settings["rival"])
        out = []
        for tier, info in CAR_TIERS.items() if enabled else ():
            e = self.state["classes"].get(tier)
            theirs = e["rival"] if e else TARGET_SEC[tier]
            mine = shown(e["mine"]) if e else None
            out.append({
                "tier": tier,
                "tier_code": info["code"],
                "tier_label": info["label"],
                "player_sec": mine,
                "player_formatted": _fmt(mine) if e else "",
                "rival_sec": theirs,
                "rival_formatted": _fmt(theirs),
                "is_target": e is None,
                "leader": ("tie" if mine == theirs else "player" if mine < theirs else "rival") if e else None,
                "gap_sec": round(abs(mine - theirs), 1) if e else None,
            })
        return {"enabled": enabled, "contact_id": CONTACT_ID, "classes": out}


def install(app: Any) -> None:
    db, messages = app.db, app.messages
    rival = Rival(app)
    app.rival = rival

    sync, get_snapshot, on_lap = messages.sync_milestones, messages.get_snapshot, messages.on_nordschleife_lap
    note_ticket, reset_all, set_streak = messages.note_blitzer_ticket, messages.reset_all, db.set_clean_streak

    def report() -> None:
        if db.report_error is not None:
            db.report_error("rival")

    def news(game_clock: str) -> list[dict[str, Any]]:
        try:
            return rival.new_messages(game_clock)
        except Exception:  # the messages of all others must still arrive
            report()
            return []

    def sync_milestones(*, game_clock: str = "", **kw: Any) -> list[dict[str, Any]]:
        return sync(game_clock=game_clock, **kw) + news(game_clock)

    def on_nordschleife_lap(**kw: Any) -> list[dict[str, Any]]:
        if kw.get("valid"):
            try:
                rival.note_lap(kw["lap_time_sec"], str(kw.get("car_model") or ""), str(kw.get("game_clock") or ""))
            except Exception:  # the quest below must still be paid
                report()
        return on_lap(**kw)

    def note_blitzer_ticket() -> Any:
        rival.taunt("ticket")
        return note_ticket()

    def set_clean_streak(count: int) -> int:  # every way to lose the streak ends here
        lost = count <= 0 < db.get_clean_streak()
        out = set_streak(count)
        if lost:
            rival.taunt("streak")
        return out

    def reset_messages(**kw: Any) -> None:
        rival.reset()
        reset_all(**kw)

    messages.sync_milestones = sync_milestones
    messages.on_nordschleife_lap = on_nordschleife_lap
    messages.note_blitzer_ticket = note_blitzer_ticket
    messages.reset_all = reset_messages
    messages.get_snapshot = lambda **kw: {**get_snapshot(**kw), "duel": rival.snapshot()}
    db.set_clean_streak = set_clean_streak
    news(str((app.latest_telemetry.get("clock") or {}).get("formatted") or ""))  # introduction

    async def step(frame: dict[str, Any], _t0: float, _ctx: dict[str, Any]) -> None:
        counted, changed = rival.drive(frame), rival._changed
        rival._changed = False
        if counted or changed or rival._taunt:
            await app._sync_and_broadcast_messages(always_broadcast=changed)

    app._step_rival = step

    extras_changed = app.on_extras_changed

    async def on_extras_changed(changed: set[str]) -> None:
        await extras_changed(changed)
        if "rival" in changed:
            await app._sync_and_broadcast_messages(always_broadcast=True)

    app.on_extras_changed = on_extras_changed
