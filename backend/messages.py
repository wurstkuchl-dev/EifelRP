"""Phase 4D: NPC Messages, Milestone Alerts, and One-Off Special Quests."""

from __future__ import annotations

import math
import time
from typing import Any

from backend.car_catalog import CAR_TIERS
from backend.nordschleife import EXAM_GATE_X, EXAM_GATE_Z, _extract_damage as extract_car_damage, format_lap_time

TIER_ORDER: dict[str, int] = {
    "starter": 0,
    "street": 1,
    "sport": 2,
    "super": 3,
    "gt": 4,
}

TIER_LABELS: dict[str, str] = {
    tier_key: str(info.get("short") or tier_key.title())
    for tier_key, info in CAR_TIERS.items()
}

CONTACTS: dict[str, dict[str, Any]] = {
    "marco": {
        "id": "marco",
        "name": "Marco Weber",
        "role": "Parts & Dispatch Lead",
        "badge": "MW",
        "color": "#38bdf8",
        "accent": "rgba(56, 189, 248, 0.16)",
        "bio": "Coordinates urgent parts runs across Eifel workshops and service bays.",
    },
    "elena": {
        "id": "elena",
        "name": "Elena Lindner",
        "role": "Touristenfahrten Host",
        "badge": "EL",
        "color": "#fbbf24",
        "accent": "rgba(251, 191, 36, 0.16)",
        "bio": "Organizes Eifel hospitality tours, showcase drives, and VIP transfers.",
    },
    "klaus": {
        "id": "klaus",
        "name": "Klaus Richter",
        "role": "Chief Track Instructor",
        "badge": "KR",
        "color": "#f87171",
        "accent": "rgba(248, 113, 113, 0.16)",
        "bio": "Oversees Nordschleife licensing, BTG benchmarks, and track safety.",
    },
}

CONTACT_ORDER: tuple[str, ...] = ("marco", "elena", "klaus")

QUEST_DEFS: list[dict[str, Any]] = [
    {
        "id": "q_marco_parts_circuit",
        "contact_id": "marco",
        "title": "Emergency Bearing Run",
        "subtitle": "3-stop parts circuit across Eifel workshops",
        "brief": "Pick up hub bearings at Bilstein, swing by Porsche Service for seals, and drop everything at BMW M Test Centre.",
        "kind": "route",
        "payout_eur": 1450.0,
        "stops": [
            "Bilstein Competence Center",
            "Porsche Service Zentrum",
            "BMW M Test Centre Nürburg",
        ],
        "unlock_msg_key": "welcome_marco",
        "no_tickets": False,
        "max_new_damage": None,
        "min_tier": None,
        "require_license": False,
        "target_btg_sec": None,
    },
    {
        "id": "q_marco_zero_ticket_sprint",
        "contact_id": "marco",
        "title": "Spotless Express",
        "subtitle": "Zero-ticket, clean-car priority run",
        "brief": "Haul calibration sensors from Aral Barweiler to Black Falcon GmbH. Zero speeding tickets and max 5 pts new damage.",
        "kind": "clean_route",
        "payout_eur": 1850.0,
        "stops": [
            "Aral Tankstelle Barweiler",
            "Black Falcon GmbH",
        ],
        "unlock_msg_key": "ms_first_contract",
        "no_tickets": True,
        "max_new_damage": 5.0,
        "min_tier": None,
        "require_license": False,
        "target_btg_sec": None,
    },
    {
        "id": "q_marco_night_fuel_audit",
        "contact_id": "marco",
        "title": "Fuel Forecourt Sweep",
        "subtitle": "4-station pump check across the Eifel loop",
        "brief": "Collect fuel sample slips from all four major stations: Döttinger Höhe, Hoffmann, Adenau, and Barweiler.",
        "kind": "route",
        "payout_eur": 1650.0,
        "stops": [
            "ED Tankstelle Döttinger Höhe",
            "24h Tankstelle Hoffmann",
            "Aral Tankstelle Adenau",
            "Aral Tankstelle Barweiler",
        ],
        "unlock_msg_key": "ms_three_contracts",
        "no_tickets": False,
        "max_new_damage": None,
        "min_tier": None,
        "require_license": False,
        "target_btg_sec": None,
    },
    {
        "id": "q_elena_village_espresso",
        "contact_id": "elena",
        "title": "Eifel Bistro Tour",
        "subtitle": "Clean café & paddock hospitality loop",
        "brief": "Pick up VIP press passes across Café Zur Nürburg, Pistenklause, and Mamma Mia Paddock with zero tickets and clean paint.",
        "kind": "clean_route",
        "payout_eur": 1300.0,
        "stops": [
            "Café Zur Nürburg",
            "Restaurant Pistenklause",
            "Mamma Mia Paddock",
        ],
        "unlock_msg_key": "welcome_elena",
        "no_tickets": True,
        "max_new_damage": 10.0,
        "min_tier": None,
        "require_license": False,
        "target_btg_sec": None,
    },
    {
        "id": "q_elena_heritage_grand_tour",
        "contact_id": "elena",
        "title": "Street Class Showcase",
        "subtitle": "Guest tour of historic Ring landmarks (Tier 2+)",
        "brief": "Drive a Tier 2 (Street) or higher car past Historisches Fahrerlager, Vulcan Alpha, and Devil's Diner.",
        "kind": "tier_route",
        "payout_eur": 2600.0,
        "stops": [
            "Historisches Fahrerlager",
            "Vulcan Alpha",
            "Touristenfahrten / Devil's Diner",
        ],
        "unlock_msg_key": "ms_own_two_cars",
        "no_tickets": False,
        "max_new_damage": None,
        "min_tier": "street",
        "require_license": False,
        "target_btg_sec": None,
    },
    {
        "id": "q_elena_tuner_showcase",
        "contact_id": "elena",
        "title": "Motorsport Paddock Transfer",
        "subtitle": "Executive multi-center run (Tier 3+)",
        "brief": "Arrive at BMW M Test Centre, Porsche Service Zentrum, and Touristenfahrten Garage in a Tier 3 (Sport) or higher machine.",
        "kind": "tier_route",
        "payout_eur": 3600.0,
        "stops": [
            "BMW M Test Centre Nürburg",
            "Porsche Service Zentrum",
            "Touristenfahrten Garage",
        ],
        "unlock_msg_key": "ms_tier3_car",
        "no_tickets": False,
        "max_new_damage": None,
        "min_tier": "sport",
        "require_license": False,
        "target_btg_sec": None,
    },
    {
        "id": "q_klaus_sub830_btg",
        "contact_id": "klaus",
        "title": "Sub-8:30 BTG Benchmark",
        "subtitle": "Clean Nordschleife BTG lap under 8:30.0 (Licensed)",
        "brief": "Pay toll at the Touristenfahrten gate and lay down a clean Bridge-to-Gantry lap faster than 8:30.0.",
        "kind": "btg_lap",
        "payout_eur": 4800.0,
        "stops": [],
        "unlock_msg_key": "ms_ring_taxi_license",
        "no_tickets": False,
        "max_new_damage": 100.0,
        "min_tier": None,
        "require_license": True,
        "target_btg_sec": 510.0,
    },
    {
        "id": "q_klaus_sub745_btg",
        "contact_id": "klaus",
        "title": "Sub-7:45 Master Lap",
        "subtitle": "Elite clean BTG lap under 7:45.0 (Tier 4+ & Licensed)",
        "brief": "Bring a Tier 4 (Supercar) or GT car onto the Nordschleife and stop the BTG clock below 7:45.0 without wrecking.",
        "kind": "btg_lap",
        "payout_eur": 7500.0,
        "stops": [],
        "unlock_msg_key": "ms_sub830_unlocked",
        "no_tickets": False,
        "max_new_damage": 100.0,
        "min_tier": "super",
        "require_license": True,
        "target_btg_sec": 465.0,
    },
]

QUEST_BY_ID: dict[str, dict[str, Any]] = {q["id"]: q for q in QUEST_DEFS}


QUEST_STOP_MIN_RADIUS_M = 75.0


def resolve_named_stop(name: str, pois: list[dict[str, Any]]) -> dict[str, Any] | None:
    target = str(name or "").strip().lower()
    if not target:
        return None
    for poi in pois:
        if str(poi.get("name") or "").strip().lower() == target:
            return {
                "poi_id": int(poi["id"]),
                "name": str(poi["name"]),
                "x": float(poi["x"]),
                "z": float(poi["z"]),
                "radius_m": max(QUEST_STOP_MIN_RADIUS_M, float(poi.get("radius_m") or QUEST_STOP_MIN_RADIUS_M)),
            }
    for poi in pois:
        pname = str(poi.get("name") or "").strip().lower()
        if target in pname or pname in target:
            return {
                "poi_id": int(poi["id"]),
                "name": str(poi["name"]),
                "x": float(poi["x"]),
                "z": float(poi["z"]),
                "radius_m": max(QUEST_STOP_MIN_RADIUS_M, float(poi.get("radius_m") or QUEST_STOP_MIN_RADIUS_M)),
            }
    return None


class MessagesEngine:
    """Manages NPC contacts, milestone texts, and one-off special quests."""

    def __init__(self, db: Any) -> None:
        self.db = db
        self.active_quest: dict[str, Any] | None = self.db.get_active_quest()

    def _emit_msg(
        self,
        *,
        msg_key: str,
        contact_id: str,
        body: str,
        quest_id: str = "",
        game_clock: str = "",
        read: bool = False,
    ) -> dict[str, Any] | None:
        contact = CONTACTS.get(contact_id)
        if not contact:
            return None
        row = self.db.add_npc_message(
            msg_key=msg_key,
            contact_id=contact_id,
            sender_name=str(contact["name"]),
            body=body,
            quest_id=quest_id,
            game_clock=game_clock,
            read=read,
        )
        if not row:
            return None
        return {
            "type": "npc_message",
            "message": row,
            "contact": contact,
        }

    def sync_milestones(
        self,
        *,
        game_clock: str = "",
        current_car_tier: str = "starter",
    ) -> list[dict[str, Any]]:
        """Idempotently evaluate career state and deliver newly earned NPC texts."""
        events: list[dict[str, Any]] = []

        starter_msgs = [
            (
                "welcome_marco",
                "marco",
                "Hey driver — Marco from Nürburg Parts Dispatch. Whenever you want extra cash outside standard courier runs, I have an urgent bearing circuit ready for you.",
                "q_marco_parts_circuit",
            ),
            (
                "welcome_elena",
                "elena",
                "Willkommen to the Eifel! I'm Elena. Keep your paint spotless and your record clean and I'll send VIP hospitality tours your way.",
                "q_elena_village_espresso",
            ),
            (
                "welcome_klaus",
                "klaus",
                "Klaus Richter here, Chief Instructor at Devil's Diner. Put together 3 clean Touristenfahrten laps for your NurbTaxi license and we'll talk real BTG benchmarks.",
                "",
            ),
        ]
        for msg_key, cid, body, qid in starter_msgs:
            ev = self._emit_msg(
                msg_key=msg_key,
                contact_id=cid,
                body=body,
                quest_id=qid,
                game_clock=game_clock,
            )
            if ev:
                events.append(ev)

        courier_stats = self.db.get_contract_stats(kind="courier")
        ride_stats = self.db.get_contract_stats(kind="passenger")
        all_stats = self.db.get_contract_stats(kind="all")
        garage_cars = self.db.list_garage_cars()
        taxi_lic = self.db.get_ring_taxi_license(required_laps=3)
        q_states = self.db.get_quest_states()

        total_contracts = int(all_stats.get("completed") or 0)
        rides_done = int(ride_stats.get("completed") or 0)
        couriers_done = int(courier_stats.get("completed") or 0)
        max_tier_idx = TIER_ORDER.get(str(current_car_tier or "starter"), 0)
        for car in garage_cars:
            max_tier_idx = max(max_tier_idx, TIER_ORDER.get(str(car.get("tier") or "starter"), 0))

        if total_contracts >= 1 or couriers_done >= 1:
            ev = self._emit_msg(
                msg_key="ms_first_contract",
                contact_id="marco",
                body="Clean first delivery! A workshop client needs calibration sensors without a single speed-camera flash — check Spotless Express below.",
                quest_id="q_marco_zero_ticket_sprint",
                game_clock=game_clock,
            )
            if ev:
                events.append(ev)

        if total_contracts >= 3:
            ev = self._emit_msg(
                msg_key="ms_three_contracts",
                contact_id="marco",
                body="Word's getting around the Eifel — you actually show up on time. I've got a 4-station Fuel Forecourt Sweep if you're free.",
                quest_id="q_marco_night_fuel_audit",
                game_clock=game_clock,
            )
            if ev:
                events.append(ev)

        if rides_done >= 1:
            ev = self._emit_msg(
                msg_key="ms_first_ride",
                contact_id="elena",
                body="Your first guest raved about the drive through Adenau. Keep building your garage — bigger showcase contracts open up once you own a second car.",
                quest_id="",
                game_clock=game_clock,
            )
            if ev:
                events.append(ev)

        if len(garage_cars) >= 2:
            ev = self._emit_msg(
                msg_key="ms_own_two_cars",
                contact_id="elena",
                body="Saw your second set of keys in the garage! If you have a Tier 2+ street car ready, I have a historic Ring showcase paying €2,600.",
                quest_id="q_elena_heritage_grand_tour",
                game_clock=game_clock,
            )
            if ev:
                events.append(ev)

        if max_tier_idx >= TIER_ORDER["sport"]:
            ev = self._emit_msg(
                msg_key="ms_tier3_car",
                contact_id="elena",
                body="Now that's proper machinery — Tier 3 Sport hardware turns heads at Paddock. Our Motorsport Paddock Transfer (€3,600) is open for you.",
                quest_id="q_elena_tuner_showcase",
                game_clock=game_clock,
            )
            if ev:
                events.append(ev)

        valid_laps = int(taxi_lic.get("valid_laps") or 0)
        if valid_laps >= 1:
            ev = self._emit_msg(
                msg_key="ms_first_clean_lap",
                contact_id="klaus",
                body="Saw your clean BTG clock at Devil's Diner. Smooth lines beat brave braking here — knock out all 3 clean laps to unlock your NurbTaxi badge.",
                quest_id="",
                game_clock=game_clock,
            )
            if ev:
                events.append(ev)

        if bool(taxi_lic.get("unlocked")):
            ev = self._emit_msg(
                msg_key="ms_ring_taxi_license",
                contact_id="klaus",
                body="Welcome to the NurbTaxi roster! You earned the license. Next target on my stopwatch: a clean Sub-8:30 BTG lap for a €4,800 bonus.",
                quest_id="q_klaus_sub830_btg",
                game_clock=game_clock,
            )
            if ev:
                events.append(ev)

        best_lap = taxi_lic.get("best_lap_sec")
        sub830_done = q_states.get("q_klaus_sub830_btg", {}).get("status") == "completed"
        if bool(taxi_lic.get("unlocked")) and (
            sub830_done or (best_lap is not None and float(best_lap) <= 510.0)
        ):
            ev = self._emit_msg(
                msg_key="ms_sub830_unlocked",
                contact_id="klaus",
                body="Under 8:30 clean — serious pace! Bring a Tier 4 Supercar or GT chassis to the gate and chase my €7,500 Sub-7:45 Master Lap.",
                quest_id="q_klaus_sub745_btg",
                game_clock=game_clock,
            )
            if ev:
                events.append(ev)

        return events

    def on_new_pb(
        self,
        *,
        lap_time_sec: float,
        car_model: str = "",
        game_clock: str = "",
    ) -> dict[str, Any] | None:
        sec = round(float(lap_time_sec), 2)
        if sec <= 0:
            return None
        formatted = format_lap_time(sec)
        car_bit = f" in the {car_model}" if car_model else ""
        msg_key = f"pb_{int(round(sec * 10))}"
        return self._emit_msg(
            msg_key=msg_key,
            contact_id="klaus",
            body=f"New personal best: {formatted} BTG{car_bit}! Keep pushing cleanly through Pflanzgarten and Galgenkopf.",
            quest_id="",
            game_clock=game_clock,
        )

    def _is_quest_unlocked(
        self,
        quest_def: dict[str, Any],
        unlocked_keys: set[str],
    ) -> bool:
        req_key = str(quest_def.get("unlock_msg_key") or "").strip()
        return (not req_key) or (req_key in unlocked_keys)

    def check_quest_eligibility(
        self,
        quest_id: str,
        *,
        current_car_tier: str = "starter",
    ) -> tuple[bool, str]:
        quest_def = QUEST_BY_ID.get(quest_id)
        if not quest_def:
            return False, "Unknown quest."
        if self.active_quest:
            return False, f"Finish or cancel '{self.active_quest['title']}' first."
        if self.db.get_active_contract():
            return False, "Finish or cancel your active job/ride first."

        q_states = self.db.get_quest_states()
        if q_states.get(quest_id, {}).get("status") == "completed":
            return False, "This one-off special quest is already completed."

        msgs = self.db.list_npc_messages(limit=300)
        unlocked_keys = {str(m["msg_key"]) for m in msgs}
        if not self._is_quest_unlocked(quest_def, unlocked_keys):
            return False, "This quest has not unlocked yet."

        if bool(quest_def.get("require_license")):
            lic = self.db.get_ring_taxi_license(required_laps=3)
            if not bool(lic.get("unlocked")):
                rem = int(lic.get("laps_remaining") or 3)
                return False, f"Requires NurbTaxi license ({rem} clean exam laps left)."

        min_tier = quest_def.get("min_tier")
        if min_tier:
            have_idx = TIER_ORDER.get(str(current_car_tier or "starter"), 0)
            need_idx = TIER_ORDER.get(str(min_tier), 0)
            if have_idx < need_idx:
                need_label = TIER_LABELS.get(str(min_tier), str(min_tier).title())
                return False, f"Switch to a {need_label}+ car in your Garage first."

        return True, ""

    def accept_quest(
        self,
        quest_id: str,
        *,
        pois: list[dict[str, Any]],
        current_car_tier: str = "starter",
        total_damage: float = 0.0,
    ) -> tuple[dict[str, Any] | None, str]:
        ok, err = self.check_quest_eligibility(quest_id, current_car_tier=current_car_tier)
        if not ok:
            return None, err

        q_def = QUEST_BY_ID[quest_id]
        kind = str(q_def["kind"])
        resolved_stops: list[dict[str, Any]] = []

        if kind != "btg_lap":
            for stop_name in q_def.get("stops") or []:
                stop = resolve_named_stop(str(stop_name), pois)
                if not stop:
                    return None, f"Map landmark '{stop_name}' not found."
                resolved_stops.append(stop)
            if not resolved_stops:
                return None, "Quest has no valid checkpoints."
            nav_target = resolved_stops[0]
        else:
            nav_target = {
                "poi_id": 0,
                "name": "Touristenfahrten Gate",
                "x": float(EXAM_GATE_X),
                "z": float(EXAM_GATE_Z),
                "radius_m": 40.0,
            }

        contact = CONTACTS.get(str(q_def["contact_id"]), {})
        now_ts = time.time()
        active = {
            "quest_id": q_def["id"],
            "contact_id": q_def["contact_id"],
            "contact_name": str(contact.get("name") or q_def["contact_id"]),
            "title": q_def["title"],
            "subtitle": q_def["subtitle"],
            "brief": q_def["brief"],
            "kind": kind,
            "payout_eur": round(float(q_def["payout_eur"]), 2),
            "stops": resolved_stops,
            "current_stop_idx": 0,
            "total_stops": len(resolved_stops),
            "target_name": nav_target["name"],
            "target_x": round(float(nav_target["x"]), 2),
            "target_z": round(float(nav_target["z"]), 2),
            "target_radius_m": round(float(nav_target["radius_m"]), 1),
            "no_tickets": bool(q_def.get("no_tickets")),
            "max_new_damage": q_def.get("max_new_damage"),
            "min_tier": q_def.get("min_tier"),
            "target_btg_sec": q_def.get("target_btg_sec"),
            "start_damage": round(float(total_damage), 1),
            "damage_taken": 0.0,
            "tickets_taken": 0,
            "started_at": now_ts,
            "status_note": (
                f"Clock BTG < {format_lap_time(float(q_def['target_btg_sec']))}"
                if kind == "btg_lap"
                else f"Stop 1/{len(resolved_stops)}: {nav_target['name']}"
            ),
        }
        self.active_quest = active
        self.db.set_active_quest(active)
        return dict(active), ""

    def cancel_active(self) -> dict[str, Any] | None:
        if not self.active_quest:
            return None
        cancelled = dict(self.active_quest)
        self.active_quest = None
        self.db.set_active_quest(None)
        return cancelled

    def _fail_active(self, reason: str) -> dict[str, Any] | None:
        if not self.active_quest:
            return None
        failed = dict(self.active_quest)
        self.active_quest = None
        self.db.set_active_quest(None)
        return {
            "type": "quest_failed",
            "quest": failed,
            "reason": reason,
        }

    def note_blitzer_ticket(self) -> dict[str, Any] | None:
        if not self.active_quest:
            return None
        self.active_quest["tickets_taken"] = int(self.active_quest.get("tickets_taken") or 0) + 1
        if bool(self.active_quest.get("no_tickets")):
            return self._fail_active("Speeding camera flashed during a zero-ticket quest!")
        self.db.set_active_quest(self.active_quest)
        return None

    def _complete_active(
        self,
        *,
        car_model: str,
        game_clock: str,
        elapsed_sec: float,
        best_lap_sec: float | None = None,
    ) -> dict[str, Any]:
        assert self.active_quest is not None
        q = dict(self.active_quest)
        payout = round(float(q["payout_eur"]), 2)
        if best_lap_sec is not None:
            detail = (
                f"{q['contact_name']} · BTG {format_lap_time(best_lap_sec)} · "
                f"{car_model or 'Eifel'}"
            )
        else:
            detail = (
                f"{q['contact_name']} · {q['total_stops']} stops · "
                f"{elapsed_sec:.0f}s · {car_model or 'Eifel'}"
            )
        tx = self.db.record_transaction(
            kind="income",
            amount=payout,
            title=f"Quest · {q['title']}",
            detail=detail,
            car_model=car_model,
            game_clock=game_clock,
        )
        state_row = self.db.mark_quest_completed(
            str(q["quest_id"]),
            payout_eur=payout,
            elapsed_sec=elapsed_sec,
            best_lap_sec=best_lap_sec,
        )
        self.active_quest = None
        self.db.set_active_quest(None)

        done_msg = (
            f"Quest complete — '{q['title']}' settled! Sent €{payout:,.0f} straight to your EifelBank account."
        )
        self._emit_msg(
            msg_key=f"qdone_{q['quest_id']}",
            contact_id=str(q["contact_id"]),
            body=done_msg,
            quest_id="",
            game_clock=game_clock,
            read=True,
        )
        return {
            "type": "quest_completed",
            "quest": q,
            "state": state_row,
            "payout_eur": payout,
            "elapsed_sec": round(elapsed_sec, 1),
            "best_lap_sec": round(best_lap_sec, 2) if best_lap_sec is not None else None,
            "transaction": tx,
        }

    def update(
        self,
        frame: dict[str, Any],
        *,
        current_car_tier: str = "starter",
    ) -> list[dict[str, Any]]:
        """Advance multi-stop route quests from live car position and damage."""
        q = self.active_quest
        if not q or str(q.get("kind") or "") == "btg_lap":
            return []
        if not (frame.get("connected") and frame.get("physics_valid")):
            return []

        car = frame.get("car") or {}
        driver = frame.get("driver") or {}
        clock = frame.get("clock") or {}
        x = float(car.get("x") or 0.0)
        z = float(car.get("z") or 0.0)
        total_dmg = round(extract_car_damage(car), 1)
        start_dmg = float(q.get("start_damage") or 0.0)
        if total_dmg < start_dmg:
            # Player repaired or reset car cleanly; keep baseline non-negative.
            start_dmg = total_dmg
            q["start_damage"] = round(start_dmg, 1)
        new_dmg = round(max(0.0, total_dmg - start_dmg), 1)
        q["damage_taken"] = new_dmg

        max_dmg = q.get("max_new_damage")
        if max_dmg is not None and new_dmg > float(max_dmg):
            fail_ev = self._fail_active(
                f"Vehicle took {new_dmg:.0f} damage (limit {float(max_dmg):.0f})."
            )
            return [fail_ev] if fail_ev else []

        stops = q.get("stops") or []
        idx = int(q.get("current_stop_idx") or 0)
        if idx >= len(stops):
            return []

        stop = stops[idx]
        dist = math.hypot(x - float(stop["x"]), z - float(stop["z"]))
        radius = max(float(stop.get("radius_m") or QUEST_STOP_MIN_RADIUS_M), QUEST_STOP_MIN_RADIUS_M)
        if dist > radius:
            return []

        # Enforce tier restriction on arrival if specified
        min_tier = q.get("min_tier")
        if min_tier:
            have_idx = TIER_ORDER.get(str(current_car_tier or "starter"), 0)
            need_idx = TIER_ORDER.get(str(min_tier), 0)
            if have_idx < need_idx:
                need_label = TIER_LABELS.get(str(min_tier), str(min_tier).title())
                return [{
                    "type": "quest_notice",
                    "quest": dict(q),
                    "message": f"Switch to a {need_label}+ car to check in at {stop['name']}.",
                }]

        car_model = str(driver.get("car_model") or "")
        game_clock = str(clock.get("formatted") or "")
        next_idx = idx + 1

        if next_idx < len(stops):
            nxt = stops[next_idx]
            q["current_stop_idx"] = next_idx
            q["target_name"] = str(nxt["name"])
            q["target_x"] = round(float(nxt["x"]), 2)
            q["target_z"] = round(float(nxt["z"]), 2)
            q["target_radius_m"] = round(float(nxt["radius_m"]), 1)
            q["status_note"] = f"Stop {next_idx + 1}/{len(stops)}: {nxt['name']}"
            self.db.set_active_quest(q)
            return [{
                "type": "quest_progress",
                "quest": dict(q),
                "reached_stop": str(stop["name"]),
                "next_stop": str(nxt["name"]),
            }]

        elapsed = max(1.0, time.time() - float(q.get("started_at") or time.time()))
        done_ev = self._complete_active(
            car_model=car_model,
            game_clock=game_clock,
            elapsed_sec=elapsed,
        )
        return [done_ev]

    def on_nordschleife_lap(
        self,
        *,
        lap_time_sec: float,
        valid: bool,
        invalid_reason: str = "",
        car_model: str = "",
        current_car_tier: str = "starter",
        game_clock: str = "",
    ) -> list[dict[str, Any]]:
        """Evaluate BTG quest completion when a Nordschleife lap finishes."""
        q = self.active_quest
        if not q or str(q.get("kind") or "") != "btg_lap":
            return []

        if not valid:
            return [{
                "type": "quest_notice",
                "quest": dict(q),
                "message": f"BTG lap invalidated ({invalid_reason or 'crash/reset'}) — head to Touristenfahrten gate for another run.",
            }]

        min_tier = q.get("min_tier")
        if min_tier:
            have_idx = TIER_ORDER.get(str(current_car_tier or "starter"), 0)
            need_idx = TIER_ORDER.get(str(min_tier), 0)
            if have_idx < need_idx:
                need_label = TIER_LABELS.get(str(min_tier), str(min_tier).title())
                return [{
                    "type": "quest_notice",
                    "quest": dict(q),
                    "message": f"Clocked {format_lap_time(lap_time_sec)}, but quest requires a {need_label}+ car.",
                }]

        target = float(q.get("target_btg_sec") or 0.0)
        if target > 0.0 and float(lap_time_sec) > target:
            return [{
                "type": "quest_notice",
                "quest": dict(q),
                "message": f"Clocked {format_lap_time(lap_time_sec)} — need under {format_lap_time(target)}! Try another flying lap.",
            }]

        done_ev = self._complete_active(
            car_model=car_model,
            game_clock=game_clock,
            elapsed_sec=float(lap_time_sec),
            best_lap_sec=float(lap_time_sec),
        )
        return [done_ev]

    def mark_read(self, contact_id: str | None = None) -> dict[str, Any]:
        self.db.mark_messages_read(contact_id=contact_id)
        return self.db.get_unread_message_counts()

    def reset_all(self, *, game_clock: str = "", current_car_tier: str = "starter") -> None:
        self.active_quest = None
        self.db.clear_messages_and_quests()
        self.sync_milestones(game_clock=game_clock, current_car_tier=current_car_tier)

    def get_snapshot(self, *, current_car_tier: str = "starter") -> dict[str, Any]:
        msgs = self.db.list_npc_messages(limit=300)
        unread = self.db.get_unread_message_counts()
        q_states = self.db.get_quest_states()
        unlocked_keys = {str(m["msg_key"]) for m in msgs}
        lic = self.db.get_ring_taxi_license(required_laps=3)
        have_tier_idx = TIER_ORDER.get(str(current_car_tier or "starter"), 0)
        has_active_contract = bool(self.db.get_active_contract())

        threads: dict[str, list[dict[str, Any]]] = {cid: [] for cid in CONTACT_ORDER}
        for m in msgs:
            cid = str(m["contact_id"])
            if cid in threads:
                threads[cid].append(m)

        quests_out: list[dict[str, Any]] = []
        quests_completed = 0
        for q in QUEST_DEFS:
            qid = q["id"]
            st = q_states.get(qid, {})
            is_completed = st.get("status") == "completed"
            if is_completed:
                quests_completed += 1
            unlocked = self._is_quest_unlocked(q, unlocked_keys)
            is_active = bool(self.active_quest and self.active_quest.get("quest_id") == qid)

            blocked_reason = ""
            if is_completed:
                blocked_reason = "Completed"
            elif not unlocked:
                blocked_reason = "Locked"
            elif is_active:
                blocked_reason = "Active"
            elif self.active_quest:
                blocked_reason = "Another quest active"
            elif has_active_contract:
                blocked_reason = "Finish current job/ride first"
            elif bool(q.get("require_license")) and not bool(lic.get("unlocked")):
                blocked_reason = f"Need NurbTaxi license ({int(lic.get('laps_remaining') or 3)} laps left)"
            elif q.get("min_tier"):
                need_idx = TIER_ORDER.get(str(q["min_tier"]), 0)
                if have_tier_idx < need_idx:
                    need_label = TIER_LABELS.get(str(q["min_tier"]), str(q["min_tier"]).title())
                    blocked_reason = f"Requires {need_label}+ car"

            quests_out.append({
                "id": qid,
                "contact_id": q["contact_id"],
                "title": q["title"],
                "subtitle": q["subtitle"],
                "brief": q["brief"],
                "kind": q["kind"],
                "payout_eur": round(float(q["payout_eur"]), 2),
                "stops": list(q.get("stops") or []),
                "no_tickets": bool(q.get("no_tickets")),
                "max_new_damage": q.get("max_new_damage"),
                "min_tier": q.get("min_tier"),
                "min_tier_label": TIER_LABELS.get(str(q["min_tier"]), "") if q.get("min_tier") else "",
                "require_license": bool(q.get("require_license")),
                "target_btg_sec": q.get("target_btg_sec"),
                "target_btg_formatted": (
                    format_lap_time(float(q["target_btg_sec"]))
                    if q.get("target_btg_sec")
                    else ""
                ),
                "unlocked": unlocked,
                "completed": is_completed,
                "active": is_active,
                "can_accept": bool(unlocked and not is_completed and not blocked_reason),
                "blocked_reason": blocked_reason,
                "completed_at": str(st.get("completed_at") or ""),
                "best_lap_sec": st.get("best_lap_sec"),
            })

        contacts_out: list[dict[str, Any]] = []
        for cid in CONTACT_ORDER:
            c = CONTACTS[cid]
            t_msgs = threads[cid]
            last_msg = t_msgs[-1] if t_msgs else None
            c_quests = [q for q in quests_out if q["contact_id"] == cid]
            avail_cnt = sum(1 for q in c_quests if q["unlocked"] and not q["completed"])
            contacts_out.append({
                **c,
                "unread_count": int(unread["by_contact"].get(cid, 0)),
                "message_count": len(t_msgs),
                "last_body": str(last_msg["body"]) if last_msg else "",
                "last_clock": str(last_msg["game_clock"]) if last_msg else "",
                "available_quests": avail_cnt,
                "completed_quests": sum(1 for q in c_quests if q["completed"]),
            })

        return {
            "contacts": contacts_out,
            "threads": threads,
            "quests": quests_out,
            "active_quest": dict(self.active_quest) if self.active_quest else None,
            "unread_total": int(unread["total"]),
            "quests_completed": quests_completed,
            "quests_total": len(QUEST_DEFS),
        }
