"""
EifelRP Career Edition - special jobs and dealer test drives (not part of upstream EifelRP).

Special jobs run through the normal contract slot (one job at a time) but use a list of stops:

  rescue     Roadside Assistance: reach a stranded car fast, help on the spot, sometimes tow
             the driver to a workshop.
  test_run   Test Run: a loop of three sections from a workshop, each with a driving task.
  transfer   Vehicle Transfer: bring a specific dealer car from A to B without damage.
  group      Group Ride: collect two or three passengers, drive them to one destination.
  chain      Tour: one pickup, two or three deliveries. Shown in the Courier app, every delivery is
             paid at once (key `job_id#stop`), bonuses, streak and rank come with the last one.

Dealer test drive: any catalog car you do not own, free for 5, 10 or 15 minutes of driving.

`install(app)` hooks everything into the running app, like driving_record.py. The contract
engine keeps `pickup` = first stop and `dropoff` = last stop and `stage` = to_pickup/to_dropoff,
so every existing screen keeps working. Design and field list:
acevo-karriere/sonderauftraege.md in the personalcomputer repo.
"""

from __future__ import annotations

import json
import math
import random
import threading
import time
import uuid
from typing import Any

from backend import extras
from backend.car_catalog import CAR_BY_ID, CAR_CATALOG, CAR_TIERS, SINGLE_SEATER_IDS, match_catalog_car, normalize_car_name
from backend.contracts import (
    CARGO_BY_DEST_CATEGORY,
    CLEAN_DAMAGE_LIMIT,
    CLEAN_STREAK_MAX,
    CLEAN_STREAK_STEP_PCT,
    EXPRESS_AVG_KMH,
    RIDE_REFRESH_COOLDOWN_SEC,
    STOP_MAX_SPEED_KMH,
    STOP_MIN_RADIUS_M,
    _extract_damage,
    _extract_horiz_g,
    _poi_stop,
    _round10,
    cap_payout_mult,
    format_cooldown_mmss,
    safe_receipt,
    satisfaction_to_stars,
)
from backend.driving_record import roadside_stars
from backend.rentals import compute_deductible, compute_rental_quote
from backend.telemetry import is_eifel_free_roam

CAREER_TYPES = ("rescue", "test_run", "transfer", "group", "chain")
OFFERS_META_KEY = "career_offers"
REFRESH_META_KEY = "career_refresh_state"
REFRESH_COOLDOWN_SEC = RIDE_REFRESH_COOLDOWN_SEC
TRIAL_META_KEY = "trial_drive"
HANDED_BACK_META_KEY = "career_handed_back_car"

TITLES = {
    "rescue": "Roadside Assistance",
    "test_run": "Test Run",
    "transfer": "Vehicle Transfer",
    "group": "Group Ride",
    "chain": "Tour",
}
ICONS = {"rescue": "🛠", "test_run": "🧪", "transfer": "🚚", "group": "👥", "chain": "📮"}
BRIEFS = {
    "rescue": "Get there fast and help the stranded driver.",
    "test_run": "Drive the test loop and score each section.",
    "transfer": "Deliver the customer's car without a scratch.",
    "group": "Collect everyone, then drive them smoothly to the destination.",
    "chain": "One pickup, every further delivery pays more.",
}

# --- Roadside assistance ---
RESCUE_PROBLEMS = (
    {"key": "jump", "label": "Jump start", "dwell": 8.0, "tow": False, "done": "Car Running Again"},
    {"key": "tyre", "label": "Flat tyre", "dwell": 12.0, "tow": False, "done": "Tyre Changed"},
    {"key": "tow", "label": "Tow", "dwell": 6.0, "tow": True, "done": "Hooked Up"},
)
RESCUE_CUSTOMERS = (
    ("Jonas P.", "Ring Tourist"),
    ("Petra S.", "Commuter"),
    ("Marek D.", "Delivery Driver"),
    ("Anja W.", "Hotel Guest"),
    ("Tim K.", "Student"),
    ("Familie Becker", "Day Trippers"),
)
RESCUE_AVG_KMH = 65.0
RESCUE_BUFFER_SEC = 45.0
RESCUE_MIN_APPROACH_M = 1000.0  # accepted closer than this: no race against the clock, no time bonus

# --- Test run ---
TEST_TASKS = {
    "smooth": {"key": "smooth", "label": "Smooth", "hint": "Keep cornering and braking under 0.45 g"},
    "steady": {"key": "steady", "label": "Steady pace", "hint": "Hold 60–100 km/h"},
    "limit": {"key": "limit", "label": "Speed limit", "hint": "Never above 50 km/h"},
    "brisk": {"key": "brisk", "label": "Brisk", "hint": "Average above 55 km/h"},
}
TEST_SMOOTH_G = 0.45
TEST_STEADY_MIN, TEST_STEADY_MAX = 60.0, 100.0
TEST_LIMIT_KMH = 53.0  # 50 km/h + 3 km/h tolerance
TEST_BRISK_FULL_KMH, TEST_BRISK_ZERO_KMH = 55.0, 35.0
TEST_COUNT_MIN_KMH = 15.0
TEST_MAX_DAMAGE = 20.0
TEST_CLIENTS = ("Bilstein test team", "Tyre supplier", "Hyundai N engineers", "Suspension start-up")

# --- Transfer ---
TRANSFER_MAX_DAMAGE = 30.0
TRANSFER_PERFECT_DAMAGE = 2.0
TRANSFER_DAMAGE_PCT = 3.0  # % of base pay per damage point
TRANSFER_CLIENTS = ("Private collector", "Dealer stock", "Leasing return", "Track day customer")

# --- Group ride ---
GROUP_STYLE = {
    "g_limit": 0.62,
    "g_drain": 14.0,
    "spd_limit": 140.0,
    "spd_drain": 0.14,
    "recover_rate": 1.2,
    "damage_pen": 20.0,
    "ticket_pen": 22.0,
}
GROUP_RIDERS = (
    ("Hannah M.", "Hotel Guest", "Thanks for picking us up!"),
    ("Thomas W.", "Local Host", "The others are on the way."),
    ("Lena F.", "Marshal", "Shift starts soon, no stress though."),
    ("Kai R.", "Mechanic", "Long day at the paddock."),
    ("Sara B.", "Photographer", "Careful, camera bag on my lap."),
    ("Mo A.", "Sim Racer", "First time in the Eifel!"),
    ("Ute L.", "Pensioner", "We are off to the Stammtisch."),
    ("Paul G.", "Student", "Splitting the fare, right?"),
)
GROUP_MULT = 1.1

# --- Tour (courier job with several deliveries) ---
TOUR_EXTRA_PCT = (0, 15, 30)  # surcharge of the 1st, 2nd and 3rd delivery
TOUR_FEE_EUR, TOUR_KM_EUR, TOUR_APPROACH_KM_EUR = 100.0, 135.0, 40.0  # per delivery, km rates like a courier run
TOUR_CLEAN_PCT, TOUR_TIME_PCT = 20, 15  # of the pay of all deliveries, like courier and express
TOUR_LEG_MIN_M, TOUR_LEG_MAX_M = 1000.0, 5000.0
TOUR_APART_M = 500.0  # straight line between any two stops
TOUR_MAX_DETOUR = 1.5  # way driven so far compared to the direct road from the pickup
TOUR_MAX_ROUTES = 150  # road routes tried for one offer
TOUR_BUFFER_SEC = 20.0  # per delivery, on top of the express pace: setting off and stopping
TOUR_PART_TIER = "chain:part"  # history entry of a delivery that does not end the tour, not a job of its own

# Seats including the driver. Cars not listed count as two-seaters, race cars as one.
SEATS: dict[str, int] = {
    "vw_golf_mk1_gti": 5, "toyota_ae86": 4, "alfa_giulia_sprint_gta": 4, "renault_5_gt_turbo": 4,
    "mini_john_cooper_s": 4, "alfa_75_turbo": 5, "toyota_gr86": 4, "hyundai_i30_n": 5,
    "alfa_junior_veloce": 5, "alpine_a290": 5, "vw_golf_8_gti_cs": 5, "ford_escort_rs_cosworth": 5,
    "vw_golf_8_r": 5, "lancia_delta_hf_evo2": 5, "bmw_m3_e30_evo": 5, "mercedes_190e_evo2": 5,
    "audi_rs3_8y": 5, "amg_a45_s": 5, "audi_sport_quattro": 4, "bmw_m3_e46_csl": 4, "bmw_m2_g87": 4,
    "toyota_supra_mk4": 4, "chevy_camaro_zl1_1le": 4, "porsche_911_turbo_36": 4, "amg_g63": 5,
    "audi_rs6_avant": 5, "bmw_m8_comp": 4, "amg_gt63": 4, "ferrari_purosangue": 4,
}
RACE_CAR_IDS = frozenset({
    "caterham_academy", "bmw_m2_cs_racing", "porsche_718_gt4_cs", "audi_r8_gt4_evo", "ktm_xbow_gt4",
    "porsche_911_gt3_cup", "ferrari_488_challenge", "lambo_huracan_st_evo2", "ktm_xbow_gt2", "maserati_gt2",
    "audi_r8_lms_gt2", "amg_gt2", "porsche_911_gt2_rs_cs", "bmw_m4_gt3_evo", "audi_r8_gt3_evo2",
    "ford_mustang_gt3", "ferrari_296_gt3", "porsche_935", "porsche_911_rennsport", "ferrari_f40_lm",
})

# --- Dealer test drive ---
TRIAL_MINUTES = (5, 10, 15)
TRIAL_WAIT_SEC = 600.0
TRIAL_GRACE_SEC = 60.0
TRIAL_LIVE_EVERY_SEC = 1.0


def seats_for(catalog_id: str | None) -> int:
    cid = str(catalog_id or "")
    if cid in SINGLE_SEATER_IDS or cid in RACE_CAR_IDS:
        return 1
    return SEATS.get(cid, 2)


def _car_matches(raw_model: str, catalog_id: str, car_name: str) -> bool:
    if not raw_model:
        return False
    cat = match_catalog_car(raw_model)
    if cat is not None:
        return cat["id"] == catalog_id
    norm = normalize_car_name(raw_model)
    return bool(norm and norm == normalize_car_name(car_name))


def _model(telemetry: dict[str, Any] | None) -> str:
    if not telemetry or not telemetry.get("connected"):
        return ""
    return str((telemetry.get("driver") or {}).get("car_model") or "").strip()


def _clock(telemetry: dict[str, Any] | None) -> str:
    return str(((telemetry or {}).get("clock") or {}).get("formatted") or "")


def _disp_dist(dist: float) -> int:
    return int(round(dist / 5.0) * 5) if dist > 100.0 else int(round(dist))


def _stop(poi: dict[str, Any], action: str, label: str, dwell: float = 1.2) -> dict[str, Any]:
    out = _poi_stop(poi)
    out.update({"action": action, "label": label, "dwell_sec": float(dwell)})
    return out


def _clean_active(active: dict[str, Any]) -> dict[str, Any]:
    return {k: v for k, v in active.items() if k != "_offer_backup"}


def _scale10(eur: float, mult: float) -> float:
    """Like round10() of phone.js, so that the offer card shows the exact sum of a tour."""
    return math.floor(float(eur) * mult / 10.0 + 0.5) * 10.0


def tour_base(offer: dict[str, Any], mult: float) -> float:
    """Pay of all deliveries of a tour offer without the bonuses. Each one is rounded and booked on its own."""
    return sum(_scale10(s["pay_eur"], mult) for s in offer["stops"][1:])


class CareerJobs:
    """Offers, live progress and payouts of the special jobs."""

    def __init__(self, app: Any, *, rng: random.Random | None = None) -> None:
        self.app = app
        self.db = app.db
        self.contracts = app.contracts
        self.router = app.contracts.router
        self.garage = app.garage
        self._rng = rng or random.Random()
        self._tour_rng = random.Random()  # own source: rolling a tour leaves the dice of the special jobs alone
        # Offers are built in worker threads: held while the list is replaced, never while saving or building
        self._offers_lock = threading.Lock()
        self.regulars = app.guests  # regular guests and works contracts (driving_record.py)
        self.offers: list[dict[str, Any]] = self._load_offers()
        self._refresh_rem_sec = self._load_refresh_rem()
        self._last_cd_persist_ts = 0.0
        self.handed_back = self._load_handed_back()  # transfer or test drive car you may still sit in
        self._reset_runtime()

    # ------------------------------------------------------------------ storage
    def _load_offers(self) -> list[dict[str, Any]]:
        row = self.db._conn.execute("SELECT value FROM meta WHERE key = ?", (OFFERS_META_KEY,)).fetchone()
        if not row:
            return []
        try:
            data = json.loads(row["value"])
        except (TypeError, ValueError):
            return []
        return [o for o in data if isinstance(o, dict) and o.get("job_type") in CAREER_TYPES] if isinstance(data, list) else []

    def _save_offers(self) -> None:
        with self.db.transaction():
            self.db._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                (OFFERS_META_KEY, json.dumps(self.offers, ensure_ascii=False)),
            )

    def _load_refresh_rem(self) -> float:
        row = self.db._conn.execute("SELECT value FROM meta WHERE key = ?", (REFRESH_META_KEY,)).fetchone()
        try:
            return max(0.0, float(row["value"])) if row else 0.0
        except (TypeError, ValueError):
            return 0.0

    def set_refresh_rem(self, rem_sec: float) -> None:
        self._refresh_rem_sec = max(0.0, float(rem_sec))
        with self.db.transaction():
            self.db._conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (REFRESH_META_KEY, str(round(self._refresh_rem_sec, 2)))
            )

    def _load_handed_back(self) -> tuple[str, str] | None:
        row = self.db._conn.execute("SELECT value FROM meta WHERE key = ?", (HANDED_BACK_META_KEY,)).fetchone()
        try:
            data = json.loads(row["value"]) if row else None
        except (TypeError, ValueError):
            return None
        return (str(data[0]), str(data[1])) if isinstance(data, list) and len(data) == 2 else None

    def store_handed_back(self, car: tuple[str, str] | None) -> None:
        """Save only. Callers inside a transaction set `handed_back` themselves once it is through."""
        with self.db.transaction():
            if car is None:
                self.db._conn.execute("DELETE FROM meta WHERE key = ?", (HANDED_BACK_META_KEY,))
            else:
                self.db._conn.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)",
                    (HANDED_BACK_META_KEY, json.dumps(car, ensure_ascii=False)),
                )

    def set_handed_back(self, car: tuple[str, str] | None) -> None:
        self.store_handed_back(car)
        self.handed_back = car

    @property
    def refresh_remaining_sec(self) -> int:
        return max(0, int(math.ceil(self._refresh_rem_sec)))

    def advance_cooldown(self, adv_sec: float, ts: float) -> None:
        """Called by ContractEngine.advance_game_clock with the in-game seconds that passed."""
        if self._refresh_rem_sec <= 0.0:
            return
        self._refresh_rem_sec = max(0.0, self._refresh_rem_sec - adv_sec)
        if self._refresh_rem_sec <= 0.0 or ts - self._last_cd_persist_ts >= 10.0:
            self._last_cd_persist_ts = ts
            self.set_refresh_rem(self._refresh_rem_sec)

    def _reset_runtime(self) -> None:
        self._dwell_since: float | None = None
        self._tour_mult: float | None = None  # car tier multiplier a delivery would be paid with right now
        self._last_model: str | None = None
        self._last_ts: float | None = None
        self._last_damage: float | None = None
        self._dmg_accum = 0.0
        self._last_feedback_ts = -1e9
        self._last_persist_ts = 0.0

    # ------------------------------------------------------------------ helpers
    def _eligible(self, pois: list[dict[str, Any]]) -> list[dict[str, Any]]:
        use_snap = self.router.vectors_path.is_file()
        return [p for p in pois if self.contracts._is_eligible_poi(p, use_road_snap=use_snap)]

    def _road(self, ax: float, az: float, bx: float, bz: float) -> tuple[float, list] | None:
        """Road distance in metres and route points, or None if there is no road route."""
        if self.router.vectors_path.is_file():
            res = self.router.route(ax, az, bx, bz)
            if res.get("mode") != "road":
                return None
            return float(res["distance_m"]), list(res.get("points") or [])
        straight = math.hypot(bx - ax, bz - az)
        return straight * 1.25, [[ax, az], [bx, bz]]

    def _car_pos(self, telemetry: dict[str, Any] | None) -> tuple[float, float] | None:
        car = (telemetry or {}).get("car") if (telemetry or {}).get("connected") else None
        if not car:
            return None
        x, z = float(car.get("x", 0.0)), float(car.get("z", 0.0))
        if abs(x) <= 1e-2 and abs(z) <= 1e-2:
            return None
        return x, z

    def _base_offer(self, job_type: str, stops: list[dict[str, Any]], route_m: float, pos: tuple[float, float] | None) -> dict[str, Any]:
        first = stops[0]
        approach_m = math.hypot(float(first["x"]) - pos[0], float(first["z"]) - pos[1]) if pos else 0.0
        return {
            "id": uuid.uuid4().hex[:10],
            "job_type": job_type,
            "title": TITLES[job_type],
            "icon": ICONS[job_type],
            "brief": BRIEFS[job_type],
            "tier": job_type,
            "stops": stops,
            "pickup": dict(stops[0]),
            "dropoff": dict(stops[-1]),
            "distance_m": int(round(route_m)),
            "distance_km": round(max(0.1, route_m / 1000.0), 2),
            "has_approach": pos is not None,
            "approach_km": round(approach_m / 1000.0, 2),
            "target_sec": None,
            "time_bonus_eur": 0.0,
            "payout_mult_fixed": False,
            "requirements": {
                "seats_needed": None,
                "car_catalog_id": None,
                "car_name": None,
                "car_tier_label": None,
                "own_car": True,
            },
        }

    @staticmethod
    def _finish_pricing(offer: dict[str, Any], base: float, bonus: float, time_bonus: float = 0.0) -> dict[str, Any]:
        offer["base_eur"] = float(base)
        offer["clean_bonus_eur"] = float(bonus)
        offer["time_bonus_eur"] = float(time_bonus)
        offer["max_eur"] = float(base + bonus + time_bonus)
        return offer

    # ------------------------------------------------------------------ offer builders
    def _make_rescue(self, pois: list[dict[str, Any]], pos: tuple[float, float] | None) -> dict[str, Any] | None:
        garages = [p for p in pois if p.get("category") == "garage"]
        pairs = [(a, b) for a in pois for b in pois if a is not b]
        self._rng.shuffle(pairs)
        for a, b in pairs[:30]:
            road = self._road(float(a["x"]), float(a["z"]), float(b["x"]), float(b["z"]))
            if road is None or not (1200.0 <= road[0] <= 7000.0):
                continue
            pts, frac = road[1], self._rng.uniform(0.35, 0.65)
            if len(pts) >= 3:
                p = pts[int(len(pts) * frac)]
                bx, bz = float(p[0]), float(p[1])
            else:  # no road map yet: a point on the straight line
                bx = float(a["x"]) + (float(b["x"]) - float(a["x"])) * frac
                bz = float(a["z"]) + (float(b["z"]) - float(a["z"])) * frac
            problem = self._rng.choice(RESCUE_PROBLEMS)
            name, role = self.regulars.pick(self._rng, RESCUE_CUSTOMERS)[0]
            spot = {
                "poi_id": None,
                "name": f"{a['name']} ↔ {b['name']}",
                "category": "custom",
                "x": round(bx, 2),
                "z": round(bz, 2),
                "radius_m": 40.0,
                "action": "service",
                "label": "Help at the car",
                "dwell_sec": problem["dwell"],
            }
            stops = [spot]
            tow_m = 0.0
            if problem["tow"]:
                best = None
                for g in garages:
                    r = self._road(bx, bz, float(g["x"]), float(g["z"]))
                    if r is not None and r[0] >= 500.0 and (best is None or r[0] < best[1]):
                        best = (g, r[0])
                if best is None:
                    continue
                tow_m = best[1]
                stops.append(_stop(best[0], "dropoff", f"Take {name} to the workshop", 1.5))
            offer = self._base_offer("rescue", stops, tow_m, pos)
            approach_km = min(10.0, offer["approach_km"]) if pos else 2.0
            base = _round10(220.0 + approach_km * 120.0 + (tow_m / 1000.0) * 110.0)
            offer.update(
                {
                    "tier": f"rescue:{problem['key']}",
                    "cargo": f"{problem['label']} · {name}",
                    "problem": problem["label"],
                    "problem_key": problem["key"],
                    "done_title": problem["done"],
                    "customer_name": name,
                    "customer_role": role,
                    "passenger_name": name if problem["tow"] else "",
                    "tow": bool(problem["tow"]),
                }
            )
            return self._finish_pricing(offer, base, _round10(base * 0.15), _round10(base * 0.40))
        return None

    def _make_test_run(self, pois: list[dict[str, Any]], pos: tuple[float, float] | None) -> dict[str, Any] | None:
        starts = [p for p in pois if p.get("category") == "garage"] or list(pois)
        self._rng.shuffle(starts)
        for start in starts[:6]:
            others = [p for p in pois if p is not start]
            self._rng.shuffle(others)
            legs: list[float] = []
            chain = [start]
            for cand in others:
                if len(chain) == 3:
                    break
                prev = chain[-1]
                r = self._road(float(prev["x"]), float(prev["z"]), float(cand["x"]), float(cand["z"]))
                if r is None or not (1000.0 <= r[0] <= 4500.0):
                    continue
                chain.append(cand)
                legs.append(r[0])
            if len(chain) < 3:
                continue
            back = self._road(float(chain[-1]["x"]), float(chain[-1]["z"]), float(start["x"]), float(start["z"]))
            if back is None or not (600.0 <= back[0] <= 6000.0):
                continue
            legs.append(back[0])
            keys = self._rng.sample(list(TEST_TASKS), 3)
            tasks = [dict(TEST_TASKS[k], score=None, done=False) for k in keys]
            stops = [_stop(start, "start", f"Start at {start['name']}")]
            for i, cp in enumerate(chain[1:], start=1):
                stops.append(_stop(cp, "checkpoint", f"Checkpoint {i} · {tasks[i - 1]['label']}"))
            stops.append(_stop(start, "finish", f"Finish at {start['name']}"))
            total_m = sum(legs)
            offer = self._base_offer("test_run", stops, total_m, pos)
            base = _round10(260.0 + (total_m / 1000.0) * 110.0)
            client = self.regulars.pick(self._rng, [(c,) for c in TEST_CLIENTS], works=True)[0][0]
            offer.update(
                {
                    "tier": "test:" + "-".join(keys),
                    "cargo": f"{client} · {len(legs)} sections",
                    "client": client,
                    "tasks": tasks,
                    "leg_m": [int(round(m)) for m in legs],
                }
            )
            return self._finish_pricing(offer, base, _round10(base * 0.60))
        return None

    def _make_transfer(self, pois: list[dict[str, Any]], pos: tuple[float, float] | None) -> dict[str, Any] | None:
        garage = self.db.list_garage_cars() if hasattr(self.db, "list_garage_cars") else []
        owned = {str(c.get("catalog_id")) for c in garage}
        # Customers trust you with one tier above your best own car at most.
        best = max((CAR_TIERS.get(str(c.get("tier")), CAR_TIERS["starter"])["rank"] for c in garage), default=1)
        fitting = [  # road cars only
            c for c in CAR_CATALOG
            if c["tier"] != "starter" and c["tier_rank"] <= best + 1 and seats_for(c["id"]) >= 2
        ]
        cars = [c for c in fitting if c["id"] not in owned] or fitting
        car = self._rng.choice(cars)
        # Pickup is always a garage: that is where the game lets you switch into the customer's car.
        sources = [p for p in pois if p.get("category") == "garage"] or list(pois)
        pairs = [(a, b) for a in sources for b in pois if a is not b]
        self._rng.shuffle(pairs)
        for a, b in pairs[:30]:
            r = self._road(float(a["x"]), float(a["z"]), float(b["x"]), float(b["z"]))
            if r is None or not (3000.0 <= r[0] <= 12000.0):
                continue
            stops = [
                _stop(a, "pickup", f"Collect the {car['name']}", 1.5),
                _stop(b, "dropoff", f"Deliver the {car['name']}", 1.5),
            ]
            offer = self._base_offer("transfer", stops, r[0], pos)
            mult = float(car["payout_mult"])
            base = _round10((200.0 + (r[0] / 1000.0) * 130.0) * mult)
            offer.update(
                {
                    "tier": f"transfer:{car['tier']}",
                    "cargo": f"{car['name']} · {self._rng.choice(TRANSFER_CLIENTS)}",
                    "payout_mult_fixed": True,
                    "car_catalog_id": car["id"],
                    "car_name": car["name"],
                    "car_tier_label": f"{car['tier_code']} {car['tier_label']}",
                    "car_value_eur": float(car["price_eur"]),
                    "max_damage": TRANSFER_MAX_DAMAGE,
                }
            )
            offer["requirements"].update(
                {
                    "car_catalog_id": car["id"],
                    "car_name": car["name"],
                    "car_tier_label": offer["car_tier_label"],
                    "own_car": False,
                }
            )
            return self._finish_pricing(offer, base, _round10(base * 0.30))
        return None

    def _make_group(self, pois: list[dict[str, Any]], pos: tuple[float, float] | None) -> dict[str, Any] | None:
        dests = [p for p in pois if p.get("category") in ("delivery", "landmark", "garage")] or list(pois)
        self._rng.shuffle(dests)
        n = self._rng.choice((2, 2, 3))
        for dest in dests[:6]:
            cands = [p for p in pois if p is not dest]
            self._rng.shuffle(cands)
            # Build the pickup chain backwards from the destination: each new pickup lies before the previous one.
            chain = [dest]
            legs: list[float] = []
            for cand in cands:
                if len(chain) == n + 1:
                    break
                nxt = chain[0]
                r = self._road(float(cand["x"]), float(cand["z"]), float(nxt["x"]), float(nxt["z"]))
                min_m = 1500.0 if nxt is dest else 700.0
                if r is None or not (min_m <= r[0] <= 4000.0):
                    continue
                chain.insert(0, cand)
                legs.insert(0, r[0])
            if len(chain) < n + 1:
                continue
            riders = self.regulars.pick(self._rng, GROUP_RIDERS, n)
            passengers = []
            stops = []
            base = 0.0
            for i, poi in enumerate(chain[:-1]):
                name, role, quote = riders[i]
                onboard_m = sum(legs[i:])
                base += (150.0 + (onboard_m / 1000.0) * 120.0) * GROUP_MULT
                passengers.append({"name": name, "role": role, "quote": quote, "stop_idx": i, "onboard_km": round(onboard_m / 1000.0, 2)})
                stops.append(_stop(poi, "pickup", f"Pick up {name}", 2.0))
            names = " & ".join(p["name"] for p in passengers)
            stops.append(_stop(dest, "dropoff", f"Drop off {names}", 2.0))
            offer = self._base_offer("group", stops, sum(legs), pos)
            base = _round10(base)
            offer.update(
                {
                    "tier": f"group:{n}",
                    "cargo": f"{n} passengers · {dest['name']}",
                    "passengers": passengers,
                    "passenger_name": names,
                    "start_satisfaction": 100.0,
                }
            )
            offer["requirements"]["seats_needed"] = n + 1
            return self._finish_pricing(offer, base, _round10(base * 0.35))
        return None

    def _tour_route(self, pois: list[dict[str, Any]], n: int) -> tuple[list[dict[str, Any]], list[float]] | None:
        """Pickup and n deliveries that lead onwards: no stop is far back towards an earlier one."""
        roads: dict[tuple[int, int], float | None] = {}

        def road_m(a: dict[str, Any], b: dict[str, Any]) -> float | None:
            key = (id(a), id(b))
            if key not in roads:
                r = self._road(float(a["x"]), float(a["z"]), float(b["x"]), float(b["z"]))
                roads[key] = r[0] if r is not None else None
            return roads[key]

        def extend(route: list[dict[str, Any]], legs: list[float]) -> tuple[list[dict[str, Any]], list[float]] | None:
            if len(route) == n + 1:
                return route, legs
            for cand in self._tour_rng.sample(pois, len(pois)):
                if len(roads) >= TOUR_MAX_ROUTES:
                    return None
                gaps = [math.hypot(float(cand["x"]) - float(p["x"]), float(cand["z"]) - float(p["z"])) for p in route]
                if min(gaps) < TOUR_APART_M or gaps[-1] > TOUR_LEG_MAX_M:
                    continue
                leg = road_m(route[-1], cand)
                if leg is None or not (TOUR_LEG_MIN_M <= leg <= TOUR_LEG_MAX_M):
                    continue
                if legs:
                    direct = road_m(route[0], cand)
                    if direct is None or sum(legs) + leg > TOUR_MAX_DETOUR * direct:
                        continue
                found = extend(route + [cand], legs + [leg])
                if found is not None:
                    return found
            return None

        for start in self._tour_rng.sample(pois, len(pois)):
            found = extend([start], [])
            if found is not None or len(roads) >= TOUR_MAX_ROUTES:
                return found
        return None

    def _make_chain(self, pois: list[dict[str, Any]], pos: tuple[float, float] | None) -> dict[str, Any] | None:
        n = self._tour_rng.choice((2, 3))
        found = self._tour_route(pois, n) or (self._tour_route(pois, 2) if n == 3 else None)
        if found is None:
            return None
        route, legs = found
        stops = [_stop(route[0], "load", "Load the cargo", 1.5)]
        for i, (poi, leg_m) in enumerate(zip(route[1:], legs), start=1):
            stops.append(_stop(poi, "deliver", f"Delivery {i}", 1.5))
            stops[-1].update(
                leg_km=round(leg_m / 1000.0, 2),
                extra_pct=TOUR_EXTRA_PCT[i - 1],
                target_sec=int(round(leg_m / (EXPRESS_AVG_KMH / 3.6) + TOUR_BUFFER_SEC)),
            )
        offer = self._base_offer("chain", stops, sum(legs), pos)
        for i, stop in enumerate(stops[1:]):
            approach_km = min(10.0, offer["approach_km"]) if i == 0 else 0.0
            plain = _round10(TOUR_FEE_EUR + legs[i] / 1000.0 * TOUR_KM_EUR + approach_km * TOUR_APPROACH_KM_EUR)
            stop["plain_eur"] = plain
            stop["pay_eur"] = plain + _round10(plain * stop["extra_pct"] / 100.0)
        dest_cat = str(route[-1].get("category") or "custom")
        offer.update(
            {
                "tier": f"chain:{len(legs)}",
                "cargo": self._tour_rng.choice(CARGO_BY_DEST_CATEGORY.get(dest_cat, CARGO_BY_DEST_CATEGORY["custom"])),
                "deliveries": len(legs),
            }
        )
        base = tour_base(offer, 1.0)
        return self._finish_pricing(offer, base, _round10(base * TOUR_CLEAN_PCT / 100.0), _round10(base * TOUR_TIME_PCT / 100.0))

    BUILDERS = {
        "rescue": "_make_rescue",
        "test_run": "_make_test_run",
        "transfer": "_make_transfer",
        "group": "_make_group",
        "chain": "_make_chain",
    }

    def _build(self, job_type: str, pois: list[dict[str, Any]], pos: tuple[float, float] | None) -> dict[str, Any] | None:
        try:
            offer = getattr(self, self.BUILDERS[job_type])(pois, pos)
            return self.regulars.price_special(offer) if offer is not None else None
        except Exception as exc:  # one broken builder must not empty the whole board
            print(f"[Special Jobs] Could not build a {job_type} offer: {exc}", flush=True)
            return None

    def tours(self) -> list[dict[str, Any]]:
        """Offers of the Courier app."""
        return [o for o in self.offers if o["job_type"] == "chain"]

    def special_offers(self) -> list[dict[str, Any]]:
        """Offers of the Special Jobs app."""
        return [o for o in self.offers if o["job_type"] != "chain"]

    def _on_tour(self) -> bool:
        """While a tour is running there is no other one on the board, its offer may still come back."""
        return (self.contracts.active or {}).get("job_type") == "chain"

    def ensure_tour(self, pois: list[dict[str, Any]], telemetry: dict[str, Any] | None = None) -> None:
        if not self._on_tour():
            self.replace_one("chain", pois, telemetry)

    def reroll_tour(self, pois: list[dict[str, Any]], telemetry: dict[str, Any] | None = None) -> None:
        """New tour together with the new courier offers. Without a route the old one stays."""
        if self._on_tour():
            return
        o = self._build("chain", self._eligible(pois), self._car_pos(telemetry))
        if o is None:
            return
        with self._offers_lock:
            if self._on_tour():  # accepted while building
                return
            self.offers = self.special_offers() + [o]
        self._save_offers()

    def generate(
        self, pois: list[dict[str, Any]], telemetry: dict[str, Any] | None = None, *, keep_tour: bool = False
    ) -> list[dict[str, Any]]:
        eligible = self._eligible(pois)
        if len(eligible) < 3:
            self.offers = []
            self._save_offers()
            return []
        pos = self._car_pos(telemetry)
        offers = []
        for jt in CAREER_TYPES:
            if jt == "chain" and (self._on_tour() or (keep_tour and self.tours())):
                continue
            o = self._build(jt, eligible, pos)
            if o is not None:
                offers.append(o)
        with self._offers_lock:
            # The tour of the board as it is now: it may have been accepted while the others were built
            if self._on_tour():
                offers = [o for o in offers if o["job_type"] != "chain"]
            elif keep_tour and self.tours():
                offers = [o for o in offers if o["job_type"] != "chain"] + self.tours()
            self.offers = offers
        self._save_offers()
        return list(self.offers)

    def refresh(self, pois: list[dict[str, Any]], telemetry: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        """Manual re-roll, guarded by the same in-game cooldown as passenger rides. The tour belongs to the Courier app."""
        if self._refresh_rem_sec > 0.5 and self.special_offers():
            raise ValueError(f"New special jobs available in {format_cooldown_mmss(self._refresh_rem_sec)} in-game.")
        self.generate(pois, telemetry, keep_tour=True)
        fresh = self.special_offers()
        if fresh:
            self.set_refresh_rem(REFRESH_COOLDOWN_SEC)
        return fresh

    def replace_one(self, job_type: str, pois: list[dict[str, Any]], telemetry: dict[str, Any] | None = None) -> None:
        """Refill the slot of a finished job type, keep the other offers."""
        if job_type not in CAREER_TYPES or any(o["job_type"] == job_type for o in self.offers):
            return
        o = self._build(job_type, self._eligible(pois), self._car_pos(telemetry))
        if o is None:
            return
        with self._offers_lock:
            if any(x["job_type"] == job_type for x in self.offers) or (job_type == "chain" and self._on_tour()):
                return
            self.offers = sorted(self.offers + [o], key=lambda x: CAREER_TYPES.index(x["job_type"]))
        self._save_offers()

    def reprice_offers(self) -> None:
        """Regular guests switched on or off, or offers of an older version: same offers, matching pay."""
        self.offers = self.regulars.switch_special(self.offers)
        self._save_offers()

    def recast_offers(self) -> None:
        """Open offers of people who stopped booking go to someone else, see RegularGuests.recast."""
        people, clients = self.regulars.blocked(), self.regulars.blocked(works=True)
        out = [self._recast(o, clients if o["job_type"] == "test_run" else people) for o in self.offers]
        if any(a is not b for a, b in zip(out, self.offers)):
            self.offers = out
            self._save_offers()

    def _recast(self, offer: dict[str, Any], blocked: set[str]) -> dict[str, Any]:
        """The same job, route and list price with other people instead of the blocked ones."""
        jt = offer["job_type"]
        o = dict(offer.get("plain_offer") or offer)
        stops = [dict(s) for s in o["stops"]]
        levels: dict[str, int] = {}
        if jt == "test_run" and offer.get("client") in blocked:
            client = self.regulars.pick(self._rng, [(c,) for c in TEST_CLIENTS], works=True)[0][0]
            new = [client]
            o.update(client=client, cargo=f"{client} · {len(o['tasks'])} sections")
        elif jt == "rescue" and offer.get("customer_name") in blocked:
            name, role = self.regulars.pick(self._rng, RESCUE_CUSTOMERS)[0]
            new = [name]
            o.update(cargo=f"{o['problem']} · {name}", customer_name=name, customer_role=role)
            if o.get("tow"):
                o["passenger_name"] = name
                stops[-1]["label"] = f"Take {name} to the workshop"
        elif jt == "group" and any(p["name"] in blocked for p in offer["passengers"]):
            staying = {p["name"] for p in offer["passengers"]} - blocked
            levels = {p["name"]: int(p.get("guest_level") or 0) for p in offer["passengers"] if p["name"] in staying}
            others = self.regulars.pick(self._rng, [r for r in GROUP_RIDERS if r[0] not in staying], len(offer["passengers"]) - len(staying))
            new = [r[0] for r in others]
            riders = []
            for p in o["passengers"]:
                if p["name"] not in staying:
                    name, role, quote = others.pop(0)
                    p = {**p, "name": name, "role": role, "quote": quote}
                    stops[p["stop_idx"]]["label"] = f"Pick up {name}"
                riders.append(p)
            names = " & ".join(p["name"] for p in riders)
            stops[-1]["label"] = f"Drop off {names}"
            o.update(passengers=riders, passenger_name=names)
        else:
            return offer
        if blocked.issuperset(new) and not offer.get("guest_level"):
            return offer  # nobody else is left: the second chance stays
        o.update(stops=stops, pickup=dict(stops[0]), dropoff=dict(stops[-1]))
        return self.regulars.price_special(o, levels)

    def _broken_off(self, active: dict[str, Any]) -> dict[str, Any]:
        """The offer of a test run that was cancelled while it was measured: another client, no extra."""
        offer = active["_offer_backup"]
        if not extras.settings["regular_guests"]:
            return offer
        states = self.regulars.works_states()
        free = [c for c in TEST_CLIENTS if not (states.get(c) or {}).get("block_left")] or list(TEST_CLIENTS)
        # The client whose run was broken off is back at level 0 by now: leave him out, the offer goes to another one.
        free = [c for c in free if c != offer.get("client")] or free
        client = self._rng.choice([c for c in free if not (states.get(c) or {}).get("level")] or free)
        o = dict(offer.get("plain_offer") or offer)
        o.update(client=client, cargo=f"{client} · {len(o['tasks'])} sections")
        return self.regulars.price_special(o, {client: 0})

    def find(self, offer_id: str) -> dict[str, Any] | None:
        oid = str(offer_id or "").strip()
        return next((dict(o) for o in self.offers if o["id"] == oid), None)

    # ------------------------------------------------------------------ accepting
    def check_accept(self, offer: dict[str, Any], g_cur: dict[str, Any]) -> None:
        """Raise ValueError with a message for the phone if the current car cannot take the job."""
        jt = offer.get("job_type")
        if jt == "transfer":
            return  # any car: you switch into the customer's car afterwards
        if not g_cur.get("allowed_for_jobs"):
            raise ValueError(g_cur.get("reason") or "Switch to an owned vehicle in ACE first.")
        if jt == "group":
            need = int((offer.get("requirements") or {}).get("seats_needed") or 3)
            have = seats_for(g_cur.get("catalog_id"))
            if have < need:
                raise ValueError(f"Group ride needs {need} seats, this car has {have}. Switch to a bigger car in ACE.")
        if jt == "rescue" and offer.get("tow") and g_cur.get("has_passenger_seat") is False:
            raise ValueError("No passenger seat in this single-seater — switch to a 2+ seat car in ACE.")

    def accept(self, offer_id: str, *, payout_mult: float, car_tier_label: str, telemetry: dict[str, Any] | None) -> dict[str, Any]:
        c = self.contracts
        if c.active is not None:
            raise ValueError("Finish or cancel your active job before accepting another.")
        offer = next((o for o in self.offers if o["id"] == str(offer_id or "").strip()), None)
        if offer is None:
            raise ValueError("Offer expired — refresh the board.")
        mult = 1.0 if offer.get("payout_mult_fixed") else max(1.0, min(5.0, float(payout_mult)))
        base = _round10(float(offer["base_eur"]) * mult)
        bonus = _round10(float(offer["clean_bonus_eur"]) * mult)
        time_bonus = _round10(float(offer.get("time_bonus_eur") or 0.0) * mult) if float(offer.get("time_bonus_eur") or 0.0) > 0 else 0.0
        stops = [dict(s) for s in offer["stops"]]
        active = {
            **offer,
            "_offer_backup": dict(offer),
            "stops": stops,
            "base_eur": base,
            "clean_bonus_eur": bonus,
            "time_bonus_eur": time_bonus,
            "max_eur": base + bonus + time_bonus,
            "payout_mult": round(mult, 2),
            "car_tier_label": str(car_tier_label or ""),
            "stage": "to_pickup",
            "stop_idx": 0,
            "total_stops": len(stops),
            "current_stop": dict(stops[0]),
            "clean": True,
            "damage_taken": 0.0,
            "tickets_hit": 0,
            "elapsed_sec": 0.0,
            "accepted_at": time.time(),
        }
        if offer["job_type"] == "rescue":
            pos = self._car_pos(telemetry)
            if pos is not None:
                dist = self._approach_m(pos, stops[0])
            else:
                dist = float(offer.get("approach_km") or 2.0) * 1000.0
            active["target_sec"] = int(round(dist / (RESCUE_AVG_KMH / 3.6) + RESCUE_BUFFER_SEC))
            active["distance_km"] = round((dist + float(offer.get("distance_m") or 0)) / 1000.0, 2)
            if self.time_bonus_dropped(offer, pos):
                # Already next to the stranded car (e.g. cancelled and accepted again on the spot):
                # nothing to hurry for, so there is no time bonus to collect.
                active["target_sec"] = None
                active["time_bonus_eur"] = 0.0
                active["max_eur"] = base + bonus
        if offer["job_type"] == "chain":
            for stop in stops[1:]:
                stop["list_eur"] = stop["pay_eur"]
                stop["pay_eur"] = _scale10(stop["list_eur"], mult)
            active["base_eur"] = sum(s["pay_eur"] for s in stops[1:])
            active["clean_bonus_eur"] = _scale10(offer["clean_bonus_eur"], mult)
            active["time_bonus_eur"] = _scale10(offer["time_bonus_eur"], mult)
            active["max_eur"] = active["base_eur"] + active["clean_bonus_eur"] + active["time_bonus_eur"]
            active.update(paid_eur=0.0, leg_sec=0.0, on_time=True)
        if offer["job_type"] == "group":
            active["onboard"] = 0
            active["satisfaction"] = 100.0
            active["stars"] = satisfaction_to_stars(100.0)
            active["mood_text"] = ""
            active["passengers"] = [dict(p) for p in offer["passengers"]]  # they get their own mood, the offer stays
        if offer["job_type"] == "rescue" and offer.get("tow"):
            active["satisfaction"] = 100.0
            active["stars"] = satisfaction_to_stars(100.0)
            active["mood_text"] = ""
        if offer["job_type"] == "test_run":
            active["tasks"] = [dict(t, score=None, done=False) for t in offer["tasks"]]
            active["leg_acc"] = {"ok": 0.0, "total": 0.0, "dist": 0.0, "time": 0.0}
        with self._offers_lock:
            c.active = active
            self.offers = [o for o in self.offers if o["id"] != offer["id"]]
        c.latest_live = None
        self._reset_runtime()
        self._last_persist_ts = time.monotonic()
        self.db.set_active_contract(active)
        self._save_offers()
        return dict(active)

    def _approach_m(self, pos: tuple[float, float], stop: dict[str, Any]) -> float:
        """Road distance from the car to the breakdown, as used for the deadline."""
        r = self._road(pos[0], pos[1], float(stop["x"]), float(stop["z"]))
        return r[0] if r is not None else math.hypot(pos[0] - stop["x"], pos[1] - stop["z"]) * 1.3

    def time_bonus_dropped(self, offer: dict[str, Any], pos: tuple[float, float] | None) -> bool:
        """Is this roadside offer accepted at `pos` without a time bonus? The one rule for accepting and every hint."""
        if pos is None:
            return False
        stop = offer["stops"][0]
        # A road is never shorter than the straight line, so far away needs no route.
        if math.hypot(pos[0] - stop["x"], pos[1] - stop["z"]) >= RESCUE_MIN_APPROACH_M:
            return False
        return self._approach_m(pos, stop) < RESCUE_MIN_APPROACH_M

    def offers_for_phone(self, telemetry: dict[str, Any] | None) -> list[dict[str, Any]]:
        """The board, with roadside offers marked whose time bonus would be dropped if accepted here and now."""
        pos = self._car_pos(telemetry)
        return [
            {**o, "time_bonus_dropped": self.time_bonus_dropped(o, pos)} if o.get("job_type") == "rescue" else o
            for o in self.special_offers()
        ]

    def restore_offer(self, prev: dict[str, Any] | None) -> None:
        """Put a cancelled special job back on the board."""
        backup = (prev or {}).get("_offer_backup")
        if not isinstance(backup, dict) or backup.get("job_type") not in CAREER_TYPES:
            return
        if any(o["id"] == backup["id"] or o["job_type"] == backup["job_type"] for o in self.offers):
            return
        back = self.regulars.switch_special([dict(backup)])  # the setting may have changed since
        self.offers = sorted(self.offers + back, key=lambda x: CAREER_TYPES.index(x["job_type"]))
        self._save_offers()

    # ------------------------------------------------------------------ live progress
    def vehicle_state(self, active: dict[str, Any], telemetry: dict[str, Any], vehicle_allowed: bool) -> tuple[bool, str | None]:
        jt = active.get("job_type")
        if jt == "transfer":
            if _car_matches(_model(telemetry), str(active.get("car_catalog_id") or ""), str(active.get("car_name") or "")):
                return True, None
            if int(active.get("stop_idx") or 0) == 0:
                stops = active.get("stops") or [{}]
                where = str(stops[0].get("name") or "").strip()
                if where:
                    return False, f"Get into a {active.get('car_name')} at {where} to start the transfer"
                return False, f"Get into a {active.get('car_name')} in ACE to start the transfer"
            return False, f"Switch back to the {active.get('car_name')} to continue"
        if not vehicle_allowed:
            return False, "Switch to an owned car to continue" if jt == "chain" else None
        if jt == "rescue" and active.get("tow") and int(active.get("stop_idx") or 0) >= 1:
            if (self.garage.latest_current or {}).get("has_passenger_seat") is False:
                return False, None
        if jt == "group":
            cur = self.garage.latest_current or {}
            need = int((active.get("requirements") or {}).get("seats_needed") or 3)
            if seats_for(cur.get("catalog_id")) < need:
                return False, None
        return True, None

    def _emit_feedback(self, events: list, active: dict[str, Any], ts: float, msg: str, icon: str, *, force: bool = False) -> None:
        active["mood_text"] = msg
        if force or ts - self._last_feedback_ts >= 10.0:
            self._last_feedback_ts = ts
            events.append(
                {
                    "kind": "passenger_feedback",
                    "title": str(active.get("passenger_name") or active.get("customer_name") or "Passenger"),
                    "message": msg,
                    "icon": icon,
                    "mood": "bad",  # every cue here is a complaint
                }
            )

    def _has_riders(self, active: dict[str, Any]) -> bool:
        jt = active.get("job_type")
        if jt == "group":
            return int(active.get("onboard") or 0) > 0
        if jt == "rescue":
            return bool(active.get("tow")) and int(active.get("stop_idx") or 0) >= 1
        return False

    @staticmethod
    def _riders_on_board(active: dict[str, Any]) -> list[dict[str, Any]]:
        """Passengers of a group ride who are in the car. They get in in the order of the list."""
        return (active.get("passengers") or [])[: int(active.get("onboard") or 0)] if active.get("job_type") == "group" else []

    def _shift_riders(self, active: dict[str, Any], delta: float) -> None:
        """Each passenger rates only what happened since getting in, the group meter covers the whole ride."""
        for p in self._riders_on_board(active):
            have = float(p.get("satisfaction", active.get("satisfaction", 100.0)))
            p["satisfaction"] = round(max(0.0, min(100.0, have + delta)), 2)

    def note_set_down(self, active: dict[str, Any]) -> None:
        """Cancelled on the way: everyone in the car leaves 1.0★, like a passenger ride."""
        names = [p["name"] for p in self._riders_on_board(active)]
        if active.get("job_type") == "rescue" and self._has_riders(active):
            names = [str(active.get("customer_name") or "")]
        for name in names:
            self.contracts._note_abandoned_guest(name)

    def _comfort(self, active: dict[str, Any], car: dict[str, Any], speed: float, dt: float, ts: float, events: list) -> None:
        cfg = GROUP_STYLE
        sat = before = float(active.get("satisfaction", 100.0))
        g = _extract_horiz_g(car)
        drained = False
        if g > cfg["g_limit"]:
            sat -= (g - cfg["g_limit"]) * cfg["g_drain"] * dt
            drained = True
            if g >= cfg["g_limit"] + 0.2:
                self._emit_feedback(events, active, ts, "Easy on the corners, please!", "😬")
        if speed > cfg["spd_limit"]:
            sat -= (speed - cfg["spd_limit"]) * cfg["spd_drain"] * dt
            drained = True
            if speed >= cfg["spd_limit"] + 15.0:
                self._emit_feedback(events, active, ts, "Too fast — slow down a bit!", "😬")
        if not drained and g < 0.45 and 25.0 <= speed <= 125.0:
            sat += cfg["recover_rate"] * dt
        self._shift_riders(active, sat - before)
        sat = max(0.0, min(100.0, sat))
        active["satisfaction"] = round(sat, 2)
        active["stars"] = satisfaction_to_stars(sat)

    def _test_sample(self, active: dict[str, Any], car: dict[str, Any], speed: float, dt: float, near_stop: bool) -> bool | None:
        """Add one sample to the running test section. Returns whether the task is met right now."""
        idx = int(active.get("stop_idx") or 0)
        tasks = active.get("tasks") or []
        if idx < 1 or idx > len(tasks):
            return None
        key = tasks[idx - 1]["key"]
        acc = active.setdefault("leg_acc", {"ok": 0.0, "total": 0.0, "dist": 0.0, "time": 0.0})
        if not near_stop:
            acc["time"] += dt
            acc["dist"] += speed / 3.6 * dt
        if near_stop or speed < TEST_COUNT_MIN_KMH:
            if key == "limit":
                return speed <= TEST_LIMIT_KMH
            if key == "steady" and not near_stop:
                # Crawling is not a steady 60-100 km/h: count it as missed, or a crawl scores 100.
                acc["total"] += dt
                return False
            return None
        if key == "smooth":
            ok = _extract_horiz_g(car) < TEST_SMOOTH_G
        elif key == "steady":
            ok = TEST_STEADY_MIN <= speed <= TEST_STEADY_MAX
        elif key == "limit":
            ok = speed <= TEST_LIMIT_KMH
        else:
            avg = acc["dist"] / acc["time"] * 3.6 if acc["time"] > 0 else 0.0
            return avg >= TEST_BRISK_FULL_KMH
        acc["total"] += dt
        if ok:
            acc["ok"] += dt
        return ok

    @staticmethod
    def _test_score(active: dict[str, Any], key: str) -> int:
        acc = active.get("leg_acc") or {}
        if key == "brisk":
            avg = float(acc.get("dist", 0.0)) / float(acc["time"]) * 3.6 if float(acc.get("time", 0.0)) > 0 else 0.0
            frac = (avg - TEST_BRISK_ZERO_KMH) / (TEST_BRISK_FULL_KMH - TEST_BRISK_ZERO_KMH)
            return int(round(max(0.0, min(1.0, frac)) * 100))
        total = float(acc.get("total", 0.0))
        if total < 5.0:
            return 0  # hardly any measured driving is no proof
        return int(round(100.0 * float(acc.get("ok", 0.0)) / total))

    def update(
        self,
        telemetry: dict[str, Any],
        *,
        vehicle_allowed: bool = True,
        now: float | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        ts = time.monotonic() if now is None else float(now)
        c = self.contracts
        active = c.active
        if active is None:
            return [], None
        if not is_eifel_free_roam(telemetry) or int(telemetry.get("status_code", 0)) != 2:
            self._dwell_since = None
            self._last_ts = None
            return [], (dict(c.latest_live) if c.latest_live else None)

        jt = str(active["job_type"])
        idx = int(active.get("stop_idx") or 0)
        stops = active["stops"]
        stop = stops[idx]
        car = telemetry.get("car") or {}
        x, z = float(car.get("x", 0.0)), float(car.get("z", 0.0))
        speed = float(car.get("speed_kmh", 0.0))
        damage = _extract_damage(car)
        physics_ok = telemetry.get("physics_valid", True) is not False
        stop_r = max(float(stop.get("radius_m") or 32.0), STOP_MIN_RADIUS_M)
        dist = math.hypot(x - float(stop["x"]), z - float(stop["z"]))
        events: list[dict[str, Any]] = []

        ok, reason = self.vehicle_state(active, telemetry, vehicle_allowed)
        if jt == "chain":  # in a car that is not allowed nothing is paid, so show the accepted value
            self._tour_mult = self._delivery_mult(active, telemetry) if ok else None
        if not ok and jt != "rescue":  # a rescue keeps its deadline and damage count in any car
            self._dwell_since = None
            self._last_ts = None
            self._last_damage = None  # another car: start damage counting fresh when back
            live = self._live(active, stop, dist, stop_r, 0.0, ts, locked=True, lock_reason=reason)
            c.latest_live = live
            return [], dict(live)

        dt = 0.0
        if self._last_ts is not None:
            dt = max(0.0, min(0.5, ts - self._last_ts))
        self._last_ts = ts
        started = idx > 0 or jt == "rescue"  # a rescue is timed from accepting
        if started:
            active["elapsed_sec"] = float(active.get("elapsed_sec", 0.0)) + dt
            if jt == "chain":  # each delivery has its own deadline
                active["leg_sec"] = float(active.get("leg_sec", 0.0)) + dt

        model = _model(telemetry)
        if model != self._last_model:
            self._last_model = model
            self._last_damage = None  # another car brings its own old damage

        # Damage counts once the job is under way (for rescue: only while helping or towing).
        # Rescue counts from accepting (the drive there is the job), the others once under way.
        if physics_ok and self._last_damage is not None and damage > self._last_damage and (idx > 0 or jt == "rescue"):
            delta = damage - self._last_damage
            active["damage_taken"] = round(float(active.get("damage_taken", 0.0)) + delta, 1)
            if active["damage_taken"] >= CLEAN_DAMAGE_LIMIT:
                active["clean"] = False
            if self._has_riders(active):
                self._dmg_accum += delta
                if self._dmg_accum >= 2.0:
                    self._dmg_accum = 0.0
                    self._shift_riders(active, -GROUP_STYLE["damage_pen"])
                    sat = max(0.0, float(active.get("satisfaction", 100.0)) - GROUP_STYLE["damage_pen"])
                    active["satisfaction"] = round(sat, 2)
                    active["stars"] = satisfaction_to_stars(sat)
                    self._emit_feedback(events, active, ts, "Whoa — watch the barrier!", "😟", force=True)
        if physics_ok:
            self._last_damage = damage

        if not ok:
            self._dwell_since = None
            if ts - self._last_persist_ts >= 5.0:
                self._last_persist_ts = ts
                self.db.set_active_contract(active)
            live = self._live(active, stop, dist, stop_r, 0.0, ts, locked=True, lock_reason=reason)
            c.latest_live = live
            return events, dict(live)

        # Hard limits
        if jt == "transfer" and float(active.get("damage_taken", 0.0)) >= TRANSFER_MAX_DAMAGE:
            reason = f"The customer refused the damaged {active.get('car_name')}."
            return self._fail(events, active, "Transfer Refused", reason, telemetry)
        if jt == "test_run" and float(active.get("damage_taken", 0.0)) > TEST_MAX_DAMAGE:
            return self._fail(events, active, "Test Aborted", "Too much damage — the test was stopped.", telemetry)

        near_stop = dist <= stop_r
        if jt == "rescue" and idx == 0 and near_stop and "arrival_sec" not in active:
            active["arrival_sec"] = round(float(active.get("elapsed_sec", 0.0)), 1)  # punctual = arrived, not done helping
        task_ok = None
        if dt > 0.0:
            if self._has_riders(active):
                self._comfort(active, car, speed, dt, ts, events)
            if jt == "test_run":
                prev_r = max(float(stops[idx - 1].get("radius_m") or 32.0), STOP_MIN_RADIUS_M) if idx > 0 else 0.0
                near_prev = idx > 0 and math.hypot(x - float(stops[idx - 1]["x"]), z - float(stops[idx - 1]["z"])) <= prev_r
                task_ok = self._test_sample(active, car, speed, dt, near_stop or near_prev)

        if ts - self._last_persist_ts >= 5.0:
            self._last_persist_ts = ts
            self.db.set_active_contract(active)

        dwell = 0.0
        need = float(stop.get("dwell_sec") or 1.2)
        if near_stop and speed < STOP_MAX_SPEED_KMH:
            if self._dwell_since is None:
                self._dwell_since = ts
            dwell = ts - self._dwell_since
            if dwell >= need:
                self._dwell_since = None
                return self._stop_done(events, active, telemetry, ts, damage)
        else:
            self._dwell_since = None

        live = self._live(active, stop, dist, stop_r, dwell, ts, task_ok=task_ok)
        c.latest_live = live
        return events, dict(live)

    def _live(
        self,
        active: dict[str, Any],
        stop: dict[str, Any],
        dist: float,
        stop_r: float,
        dwell: float,
        ts: float,
        *,
        locked: bool = False,
        lock_reason: str | None = None,
        task_ok: bool | None = None,
    ) -> dict[str, Any]:
        jt = active["job_type"]
        idx = int(active.get("stop_idx") or 0)
        live: dict[str, Any] = {
            "job_type": jt,
            "stage": active["stage"],
            "stop_name": str(stop["name"]),
            "stop_radius_m": round(stop_r, 1),
            "distance_m": _disp_dist(dist),
            "in_zone": dist <= stop_r and not locked,
            "dwell_sec": round(dwell, 1),
            "dwell_required_sec": float(stop.get("dwell_sec") or 1.2),
            "elapsed_sec": int(active.get("elapsed_sec", 0.0)),
            "target_sec": active.get("target_sec"),
            "clean": bool(active.get("clean", True)),
            "tickets_hit": int(active.get("tickets_hit", 0)),
            "vehicle_locked": locked,
            "lock_reason": lock_reason,
            "current_stop_idx": idx,
            "total_stops": len(active["stops"]),
            "stop_action": str(stop.get("action") or ""),
            "stop_label": str(stop.get("label") or ""),
            "target_x": float(stop["x"]),
            "target_z": float(stop["z"]),
        }
        if jt == "rescue":
            tgt = active.get("target_sec")
            live["deadline_left_sec"] = (int(tgt) - int(active.get("elapsed_sec", 0.0))) if tgt is not None and idx == 0 else None
        if jt == "test_run":
            tasks = active.get("tasks") or []
            if 1 <= idx <= len(tasks):
                t = tasks[idx - 1]
                live["task"] = {
                    "key": t["key"],
                    "label": t["label"],
                    "hint": t["hint"],
                    "score": self._test_score(active, t["key"]),
                    "live_ok": task_ok,
                }
                live["task_idx"] = idx - 1
            else:
                live["task"] = None
                live["task_idx"] = None
        if jt == "transfer":
            live["damage_taken"] = int(round(float(active.get("damage_taken", 0.0))))
            live["max_damage"] = int(TRANSFER_MAX_DAMAGE)
            live["pay_now_eur"], _bonus, live["damage_fee_eur"] = self._transfer_pay(active)
        if jt == "chain":
            nxt = active["stops"][max(1, idx)]
            left = int(nxt["target_sec"]) - int(active.get("leg_sec", 0.0)) if idx >= 1 else None
            live["deadline_left_sec"] = left
            live["on_time"] = bool(active.get("on_time")) and (left is None or left >= 0)
            live["delivery"] = idx  # 0 = still to be loaded
            live["deliveries"] = len(active["stops"]) - 1
            # What would be paid in the current car. Deliveries already made keep their amount.
            mult = self._tour_mult or float(active.get("payout_mult") or 1.0)
            offer = active["_offer_backup"]
            pays = [s["pay_eur"] if s.get("paid") else _scale10(s["list_eur"], mult) for s in active["stops"][1:]]
            live["pay_mult"] = round(mult, 2)
            live["stop_pay_eur"] = [0.0] + pays
            live["clean_bonus_eur"] = _scale10(offer["clean_bonus_eur"], mult)
            live["time_bonus_eur"] = _scale10(offer["time_bonus_eur"], mult)
            live["next_pay_eur"] = live["stop_pay_eur"][max(1, idx)]
            live["next_extra_pct"] = nxt["extra_pct"]
            live["paid_eur"] = active["paid_eur"]
        if jt == "group" or (jt == "rescue" and active.get("tow")):
            sat = float(active.get("satisfaction", 100.0))
            live["satisfaction"] = int(round(sat))
            live["stars"] = satisfaction_to_stars(sat)
            live["mood_text"] = str(active.get("mood_text") or "")
            live["onboard"] = int(active.get("onboard") or 0) if jt == "group" else (1 if idx >= 1 else 0)
        return live

    def _advance(self, active: dict[str, Any]) -> None:
        active["stop_idx"] = int(active["stop_idx"]) + 1
        active["current_stop"] = dict(active["stops"][active["stop_idx"]])
        active["stage"] = "to_dropoff"
        self._dwell_since = None
        self.db.set_active_contract(active)

    def _stop_done(
        self, events: list, active: dict[str, Any], telemetry: dict[str, Any], ts: float, damage: float
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        jt = active["job_type"]
        idx = int(active["stop_idx"])
        last = idx >= len(active["stops"]) - 1
        if jt == "chain" and idx >= 1:
            return self._deliver(events, active, telemetry, ts)
        if jt == "test_run" and idx >= 1:
            t = active["tasks"][idx - 1]
            if not t.get("done"):  # a retried settlement must not score the emptied section again
                t["score"] = self._test_score(active, t["key"])
                t["done"] = True
                active["leg_acc"] = {"ok": 0.0, "total": 0.0, "dist": 0.0, "time": 0.0}
        if jt == "rescue" and idx == 0:
            tgt = active.get("target_sec")
            el = float(active.get("arrival_sec", active.get("elapsed_sec", 0.0)))
            active["arrival_sec"] = round(el, 1)
            active["on_time"] = bool(tgt is not None and el <= float(tgt))
            active["late_ok"] = bool(tgt is not None and el <= float(tgt) * 1.5)
        if last:
            return self._complete(events, active, telemetry)

        stop = active["stops"][idx]
        title, msg, icon = "Checkpoint Done", str(active["stops"][idx + 1]["label"]), ICONS[jt]
        if jt == "rescue":
            title = str(active.get("done_title") or "Help Arrived")
            msg = f"{active.get('customer_name')} is on board · {active['stops'][idx + 1]['label']}"
            self._last_damage = damage
        elif jt == "test_run":
            if idx == 0:
                title, msg = "Test Run Started", active["stops"][1]["label"]
                active["elapsed_sec"] = 0.0
                active["damage_taken"] = 0.0
                active["clean"] = True
                self._last_damage = damage
            else:
                t = active["tasks"][idx - 1]
                title = f"Checkpoint {idx} Done"
                msg = f"{t['label']}: {t['score']} points"
        elif jt == "transfer":
            title, msg = "Car Collected", active["stops"][idx + 1]["label"]
            active["elapsed_sec"] = 0.0
            active["damage_taken"] = 0.0
            active["tickets_hit"] = 0
            active["clean"] = True
            self._last_damage = damage
        elif jt == "group":
            p = next((p for p in active.get("passengers") or [] if int(p["stop_idx"]) == idx), None)
            active["onboard"] = int(active.get("onboard") or 0) + 1
            title = "Passenger Onboard"
            msg = f"{p['name'] if p else 'Passenger'} · {active['stops'][idx + 1]['label']}"
            if p:
                active["mood_text"] = p["quote"]
                p["satisfaction"] = 100.0
            if idx == 0:
                active["elapsed_sec"] = 0.0
                active["damage_taken"] = 0.0
                active["clean"] = True
                active["satisfaction"] = 100.0
                active["stars"] = satisfaction_to_stars(100.0)
                self._last_damage = damage
            self._last_feedback_ts = ts - 8.0
        elif jt == "chain":
            title = "Cargo Loaded"
            msg = f"{active['stops'][1]['label']} · {active['stops'][1]['name']}"
            active.update(elapsed_sec=0.0, leg_sec=0.0, damage_taken=0.0, tickets_hit=0, clean=True)
            self._last_damage = damage
        self._advance(active)
        events.append(
            {
                "kind": "contract_stop_done",
                "job_type": jt,
                "title": title,
                "message": msg,
                "icon": ICONS[jt],
                "stop_idx": idx,
                "stop_name": str(stop["name"]),
                "contract": _clean_active(active),
            }
        )
        nxt = active["stops"][active["stop_idx"]]
        car = telemetry.get("car") or {}
        d = math.hypot(float(car.get("x", 0.0)) - float(nxt["x"]), float(car.get("z", 0.0)) - float(nxt["z"]))
        live = self._live(active, nxt, d, max(float(nxt.get("radius_m") or 32.0), STOP_MIN_RADIUS_M), 0.0, ts)
        self.contracts.latest_live = live
        return events, dict(live)

    def _delivery_mult(self, active: dict[str, Any], telemetry: dict[str, Any]) -> float:
        """The lower car tier multiplier of accepting and now."""
        return max(1.0, min(float(active.get("payout_mult") or 1.0), self.current_payout_mult(telemetry)))

    def _deliver(
        self, events: list, active: dict[str, Any], telemetry: dict[str, Any], ts: float
    ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        """A delivery of a tour: paid at once. The last one adds bonuses and streak for all of them and ends the job."""
        no = int(active["stop_idx"])
        n = len(active["stops"]) - 1
        last = no >= n
        mult = self._delivery_mult(active, telemetry)
        # Everything goes into a copy: if saving fails, the job stays as it was and the next tick tries again.
        nxt = json.loads(json.dumps(active))
        stop = nxt["stops"][no]
        pay = _scale10(stop["list_eur"], mult)
        in_time = float(active.get("leg_sec", 0.0)) <= float(stop["target_sec"])
        nxt["on_time"] = bool(active.get("on_time")) and in_time
        damage_ok = float(active.get("damage_taken", 0.0)) < CLEAN_DAMAGE_LIMIT
        clean = damage_ok and int(active.get("tickets_hit", 0)) == 0

        clean_bonus = time_bonus = streak_bonus = 0.0
        streak_pct, new_streak = 0, None
        if last:
            offer = active["_offer_backup"]
            clean_bonus = _scale10(offer["clean_bonus_eur"], mult) if clean else 0.0
            time_bonus = _scale10(offer["time_bonus_eur"], mult) if nxt["on_time"] else 0.0
            prev_streak = self.db.get_clean_streak()
            streak_pct = prev_streak * CLEAN_STREAK_STEP_PCT if clean else 0
            streak_bonus = _round10((float(active["paid_eur"]) + pay) * streak_pct / 100.0)
            new_streak = min(CLEAN_STREAK_MAX, prev_streak + 1) if clean else 0
        total = round(pay + clean_bonus + time_bonus + streak_bonus, 2)
        tour_total = round(float(active["paid_eur"]) + total, 2)

        tags = [f"{float(stop['leg_km']):.1f} km", f"stop {no}/{n}"]
        if stop["extra_pct"]:
            tags.append(f"surcharge +{stop['extra_pct']}%")
        if mult > 1.0:
            tags.append(f"{mult:.2g}×")
        if clean_bonus > 0:
            tags.append("clean")
        if time_bonus > 0:
            tags.append("on time")
        if streak_bonus > 0:
            tags.append(f"streak +{streak_pct}% (+€{streak_bonus:.0f})")
        receipt = safe_receipt(
            self.db,
            {
                "payout_mult": mult,
                "_offer_backup": {"base_eur": stop["list_eur"]},
                "clean_bonus_eur": active["clean_bonus_eur"] if last else 0.0,
                "time_bonus_eur": active["time_bonus_eur"] if last else 0.0,
            },
            base=pay, time_bonus=time_bonus, clean_bonus=clean_bonus, total=total, streak_bonus=streak_bonus, streak_pct=streak_pct,
        )
        if receipt is not None:
            receipt["base_eur"] = stop["plain_eur"]
            if stop["extra_pct"]:
                receipt["stop_pct"] = stop["extra_pct"]
                receipt["stop_eur"] = round(stop["list_eur"] - stop["plain_eur"], 2)
            if last:
                receipt["tour_total_eur"] = tour_total
        car_model = str((telemetry.get("driver") or {}).get("car_model") or "")
        clock = _clock(telemetry)
        booking = dict(
            kind="income",
            category="wage",
            amount=total,
            title=f"Tour · {active['cargo']}",
            detail=f"{stop['name']} ({' · '.join(tags)})",
            car_model=car_model,
            game_clock=clock,
        )
        history = dict(
            cargo=f"{active['cargo']} · stop {no}/{n}",
            tier=str(active["tier"]) if last else TOUR_PART_TIER,
            pickup_name=str(active["stops"][no - 1]["name"]),
            dropoff_name=str(stop["name"]),
            distance_km=float(stop["leg_km"]),
            base_eur=pay,
            clean_bonus_eur=clean_bonus,
            time_bonus_eur=time_bonus,
            total_eur=total,
            receipt=receipt,
            clean=clean,
            on_time=nxt["on_time"] if last else in_time,
            elapsed_sec=round(float(active.get("leg_sec", 0.0)), 1),
            car_model=car_model,
            game_clock=clock,
        )
        c = self.contracts
        # Payout, history and the next stop are saved together, once per delivery: an error here is retried next
        # tick, and a save that still names a paid stop moves on without paying again.
        with self.db.transaction():
            tx, rec = self.db.settle_contract(f"{active['id']}#{no}", transaction=booking, record=history, clean_streak=new_streak)
            if last:
                self.db.set_active_contract(None)
            else:
                nxt["on_time"] = bool(active.get("on_time")) and rec["on_time"]
                stop["pay_eur"] = rec["total_eur"]
                stop["paid"] = True
                stop["mult"] = round(mult, 2)
                nxt["paid_eur"] = round(float(active["paid_eur"]) + rec["total_eur"], 2)
                nxt["base_eur"] = sum(s["pay_eur"] for s in nxt["stops"][1:])
                nxt["max_eur"] = nxt["base_eur"] + nxt["clean_bonus_eur"] + nxt["time_bonus_eur"]
                nxt["leg_sec"] = 0.0
                self._advance(nxt)

        if last:
            c.active = None
            c.latest_live = None
            self._reset_runtime()
            if tx is None:  # was paid before: close it quietly
                events.append({"kind": "contract_already_settled", "job_type": "chain"})
                return events, None
            events.append(
                {
                    "kind": "contract_completed",
                    "job_type": "chain",
                    "ride_style": "",
                    "passenger_name": "",
                    "amount": total,
                    "tour_total_eur": tour_total,
                    "base_eur": pay,
                    "clean_bonus_eur": clean_bonus,
                    "time_bonus_eur": time_bonus,
                    "clean": clean,
                    "on_time": nxt["on_time"],
                    "stars": None,
                    "btg_sec": None,
                    "car_model": car_model,
                    "title": f"Tour Complete · +€{total:,.0f}",
                    "message": f"{active['cargo']} · Whole tour €{tour_total:,.0f}",
                    "icon": ICONS["chain"],
                    "streak_bonus_eur": streak_bonus,
                    "clean_streak": self.db.get_clean_streak(),
                    "record": rec,
                    "transaction": tx,
                }
            )
            return events, None

        c.active = nxt
        coming = nxt["stops"][no + 1]
        ev = {
            "kind": "contract_stop_done",
            "job_type": "chain",
            "title": f"Stop {no} of {n} Delivered" + (f" · +€{total:,.0f}" if tx is not None else ""),
            "message": f"{coming['label']} · {coming['name']}",
            "icon": ICONS["chain"],
            "stop_idx": no,
            "stop_name": str(stop["name"]),
            "contract": _clean_active(nxt),
        }
        if tx is not None:  # otherwise paid before
            ev.update(amount=total, record=rec, transaction=tx)
        events.append(ev)
        car = telemetry.get("car") or {}
        d = math.hypot(float(car.get("x", 0.0)) - float(coming["x"]), float(car.get("z", 0.0)) - float(coming["z"]))
        live = self._live(nxt, coming, d, max(float(coming.get("radius_m") or 32.0), STOP_MIN_RADIUS_M), 0.0, ts)
        c.latest_live = live
        return events, dict(live)

    @staticmethod
    def cancel_note(active: dict[str, Any]) -> str:
        """What giving up a tour on the way means, for the message on the phone."""
        if active.get("job_type") != "chain":
            return ""
        n = len(active["stops"]) - 1
        text = f" · {n - int(active['stop_idx']) + 1} of {n} deliveries dropped"
        return text + (f" · €{float(active['paid_eur']):,.0f} already paid" if active["paid_eur"] else "")

    def _transfer_pay(self, active: dict[str, Any]) -> tuple[float, float, float]:
        """(total, condition bonus, damage deduction) if the car were handed over now."""
        base = float(active["base_eur"])
        dmg = float(active.get("damage_taken", 0.0))
        deduction = min(base, _round10(base * TRANSFER_DAMAGE_PCT / 100.0 * dmg))
        bonus = float(active["clean_bonus_eur"]) if dmg < TRANSFER_PERFECT_DAMAGE and int(active.get("tickets_hit", 0)) == 0 else 0.0
        return round(max(0.0, base - deduction) + bonus, 2), bonus, deduction

    def _fail(
        self, events: list, active: dict[str, Any], title: str, reason: str, telemetry: dict[str, Any]
    ) -> tuple[list[dict[str, Any]], None]:
        c = self.contracts
        car = self._transfer_car(active)
        fee = 0.0
        # Fee and end of the job are saved together: an error here is retried next tick, never charged twice.
        with self.db.transaction():
            if car is not None:
                fee = self.charge_cancelled_transfer(active, telemetry)
                self.store_handed_back(car)
            self.db.set_active_contract(None)
            if active["job_type"] == "test_run":  # the works contract of the client starts again
                c._note_abandoned_guest(str(active.get("client") or ""), works=True)
            if c.get_clean_streak() > 0:
                self.db.set_clean_streak(0)
        if car is not None:
            self.handed_back = car
        c.active = None
        c.latest_live = None
        self._reset_runtime()
        events.append(
            {
                "kind": "contract_failed",
                "job_type": active["job_type"],
                "title": title,
                "message": f"Damage charged: €{fee:,.0f} · {reason}" if fee > 0 else reason,
                "icon": "✕",
                "variant": "danger",
                "reason": reason,
                "fee_eur": fee,
            }
        )
        return events, None

    def _complete(self, events: list, active: dict[str, Any], telemetry: dict[str, Any]) -> tuple[list[dict[str, Any]], None]:
        jt = active["job_type"]
        cap_payout_mult(active, self.current_payout_mult(telemetry))
        base = float(active["base_eur"])
        dmg = float(active.get("damage_taken", 0.0))
        tickets = int(active.get("tickets_hit", 0))
        elapsed = round(float(active.get("elapsed_sec", 0.0)), 1)
        stars = None
        time_bonus = 0.0
        deduction = 0.0
        on_time = False
        tags: list[str] = []
        names = [str(s["name"]) for s in active["stops"]]

        if jt == "rescue":
            on_time = bool(active.get("on_time"))
            tb = float(active.get("time_bonus_eur") or 0.0)
            time_bonus = tb if on_time else (_round10(tb / 2.0) if active.get("late_ok") else 0.0)
            clean = dmg < CLEAN_DAMAGE_LIMIT and tickets == 0
            if active.get("tow"):
                sat = float(active.get("satisfaction", 100.0))
                stars = satisfaction_to_stars(sat)
                bonus = _round10(float(active["clean_bonus_eur"]) * sat / 100.0) if clean else 0.0
                clean = clean and sat >= 80.0
                tags.append(f"{stars:.1f}★")
            else:
                bonus = float(active["clean_bonus_eur"]) if clean else 0.0
            if on_time:
                tags.append("on time")
            elif time_bonus > 0:
                tags.append("a bit late")
            title_word = "Rescue"
            cargo = str(active.get("cargo") or "Roadside Assistance")
            rating = stars
            if stars is None:  # nobody rides along, the customer rates the wait. No deadline: nobody waited
                waited = active.get("target_sec") is not None
                arrival = "on_time" if on_time or not waited else "late" if active.get("late_ok") else "too_late"
                rating = roadside_stars(arrival, clean)
            if rating is not None:
                cargo += f" · {rating:.1f}★"  # read by RegularGuests
        elif jt == "test_run":
            scores = [int(t.get("score") or 0) for t in active.get("tasks") or []]
            avg = sum(scores) / len(scores) if scores else 0.0
            bonus = _round10(float(active["clean_bonus_eur"]) * avg / 100.0)
            clean = dmg < CLEAN_DAMAGE_LIMIT and tickets == 0
            tags.append(f"{int(round(avg))} points")
            title_word = "Test Run"
            cargo = f"{active.get('client', 'Test')} · {int(round(avg))} points"
        elif jt == "transfer":
            total_now, bonus, deduction = self._transfer_pay(active)
            base = round(base - deduction, 2)
            clean = dmg < TRANSFER_PERFECT_DAMAGE and tickets == 0
            tags.append(f"{int(round(dmg))} damage")
            if deduction > 0:
                tags.append(f"-€{deduction:.0f}")
            title_word = "Transfer"
            cargo = str(active.get("car_name") or "Vehicle Transfer")
        else:  # group
            sat = float(active.get("satisfaction", 100.0))
            stars = satisfaction_to_stars(sat)
            bonus = _round10(float(active["clean_bonus_eur"]) * sat / 100.0)
            clean = sat >= 80.0 and tickets == 0 and dmg < CLEAN_DAMAGE_LIMIT
            tags.append(f"{stars:.1f}★")
            tags.append(f"{len(active.get('passengers') or [])} passengers")
            title_word = "Group Ride"
            who = str(active.get("passenger_name", "Group"))
            own = [(p["name"], satisfaction_to_stars(p.get("satisfaction", sat))) for p in active.get("passengers") or []]
            if any(s != stars for _name, s in own):  # someone got in later and saw less of it
                who = " & ".join(f"{name} {s:.1f}★" for name, s in own)
            cargo = f"{who} · {stars:.1f}★"  # read by RegularGuests

        prev_streak = self.db.get_clean_streak()
        streak_pct = prev_streak * CLEAN_STREAK_STEP_PCT if clean else 0
        streak_bonus = _round10(float(active["base_eur"]) * streak_pct / 100.0) if streak_pct > 0 else 0.0
        new_streak = min(CLEAN_STREAK_MAX, prev_streak + 1) if clean else 0
        if streak_bonus > 0:
            tags.append(f"streak +{streak_pct}% (+€{streak_bonus:.0f})")
        if float(active.get("payout_mult") or 1.0) > 1.0:
            tags.append(f"{float(active['payout_mult']):.2g}×")
        total = round(base + bonus + time_bonus + streak_bonus, 2)
        car_model = str((telemetry.get("driver") or {}).get("car_model") or "")
        clock = _clock(telemetry)
        dropoff_name = names[-1]
        booking = dict(
            kind="income",
            category="wage",
            amount=total,
            title=f"{title_word} · {active.get('customer_name') or active.get('car_name') or active.get('client') or active.get('passenger_name') or ''}".rstrip(" ·"),
            detail=f"{dropoff_name} ({' · '.join(tags)})",
            car_model=car_model,
            game_clock=clock,
        )
        history = dict(
            cargo=cargo,
            tier=str(active.get("tier") or jt),
            pickup_name=names[0],
            dropoff_name=dropoff_name,
            distance_km=float(active.get("distance_km") or 0.0),
            base_eur=base,
            clean_bonus_eur=bonus,
            time_bonus_eur=time_bonus,
            total_eur=total,
            receipt=safe_receipt(
                self.db, active, base=float(active["base_eur"]), time_bonus=time_bonus, clean_bonus=bonus, total=total,
                streak_bonus=streak_bonus, streak_pct=streak_pct, deduction=deduction,
            ),
            clean=clean,
            on_time=on_time,
            elapsed_sec=elapsed,
            car_model=car_model,
            game_clock=clock,
        )
        # One transaction and once per job id: an error here is retried next tick, never paid twice.
        car = self._transfer_car(active)
        with self.db.transaction():
            tx, rec = self.db.settle_contract(active.get("id"), transaction=booking, record=history, clean_streak=new_streak)
            self.db.set_active_contract(None)
            if car is not None:
                self.store_handed_back(car)
        if car is not None:
            self.handed_back = car
        c = self.contracts
        c.active = None
        c.latest_live = None
        self._reset_runtime()
        if tx is None:  # was paid before: close it quietly
            events.append({"kind": "contract_already_settled", "job_type": jt})
            return events, None
        events.append(
            {
                "kind": "contract_completed",
                "job_type": jt,
                "ride_style": "",
                "passenger_name": str(active.get("passenger_name") or ""),
                "amount": total,
                "base_eur": base,
                "clean_bonus_eur": bonus,
                "time_bonus_eur": time_bonus,
                "clean": clean,
                "on_time": on_time,
                "stars": stars,
                "btg_sec": None,
                "car_model": car_model,
                "title": f"{title_word} Paid · +€{total:,.0f}",
                "message": f"{cargo} · {dropoff_name}",
                "icon": ICONS[jt],
                "streak_bonus_eur": streak_bonus,
                "clean_streak": self.db.get_clean_streak(),
                "record": rec,
                "transaction": tx,
            }
        )
        return events, None

    def note_ticket(self, active: dict[str, Any]) -> None:
        """Called after the generic ticket handling: passengers of special jobs get upset too."""
        if self._has_riders(active):
            self._shift_riders(active, -GROUP_STYLE["ticket_pen"])
            sat = max(0.0, float(active.get("satisfaction", 100.0)) - GROUP_STYLE["ticket_pen"])
            active["satisfaction"] = round(sat, 2)
            active["stars"] = satisfaction_to_stars(sat)
            active["mood_text"] = "Really? A speeding ticket…"
            self.db.set_active_contract(active)

    def current_payout_mult(self, telemetry: dict[str, Any]) -> float:
        return float(self.garage.resolve_model(_model(telemetry)).get("payout_mult") or 1.0)

    def charge_cancelled_transfer(self, active: dict[str, Any], telemetry: dict[str, Any] | None) -> float:
        """Cancelled with the customer's car or refused: no pay, but the damage costs the usual 3 % of base pay per point."""
        fee = self._transfer_pay(active)[2]
        if fee > 0:
            self.db.record_transaction(
                kind="transfer_damage",
                category="repair",
                amount=-fee,
                title=f"Transfer · {active.get('car_name')}",
                detail=f"Damage ({int(round(float(active.get('damage_taken', 0.0))))} pts)",
                car_model=str(active.get("car_name") or ""),
                game_clock=_clock(telemetry),
            )
        return fee

    @staticmethod
    def _transfer_car(active: dict[str, Any] | None) -> tuple[str, str] | None:
        if not active or active.get("job_type") != "transfer":
            return None
        return str(active.get("car_catalog_id") or ""), str(active.get("car_name") or "")

    def hand_back(self, active: dict[str, Any]) -> None:
        car = self._transfer_car(active)
        if car is not None:
            self.set_handed_back(car)

    def is_handed_back_car(self, raw_model: str) -> bool:
        """Still sitting in the car of a finished transfer or test drive. Ends with the first other car."""
        if self.handed_back is None:
            return False
        if raw_model and not _car_matches(raw_model, *self.handed_back):
            self.set_handed_back(None)
        elif self.db.get_garage_car_by_catalog(self.handed_back[0]) is not None:
            self.set_handed_back(None)  # bought: it is yours now
        return self.handed_back is not None and bool(raw_model)

    def is_foreign_car(self, raw_model: str) -> bool:
        """True while driving the customer's car of an active transfer."""
        a = self.contracts.active
        return bool(
            a and a.get("job_type") == "transfer"
            and _car_matches(raw_model, str(a.get("car_catalog_id") or ""), str(a.get("car_name") or ""))
        )


class TrialDrive:
    """Free dealer test drive of a catalog car for a few minutes of driving."""

    def __init__(self, app: Any) -> None:
        self.app = app
        self.db = app.db
        self.state: dict[str, Any] | None = self._load()
        self._last_ts: float | None = None
        self._last_damage: float | None = None
        self._last_live_ts = -1e9

    def _load(self) -> dict[str, Any] | None:
        row = self.db._conn.execute("SELECT value FROM meta WHERE key = ?", (TRIAL_META_KEY,)).fetchone()
        if not row:
            return None
        try:
            data = json.loads(row["value"])
        except (TypeError, ValueError):
            return None
        return data if isinstance(data, dict) and data.get("catalog_id") in CAR_BY_ID else None

    def _save(self) -> None:
        with self.db.transaction():
            if self.state is None:
                self.db._conn.execute("DELETE FROM meta WHERE key = ?", (TRIAL_META_KEY,))
            else:
                self.db._conn.execute(
                    "INSERT OR REPLACE INTO meta(key, value) VALUES (?, ?)", (TRIAL_META_KEY, json.dumps(self.state))
                )

    @staticmethod
    def fee_per_minute(catalog_id: str) -> float:
        car = CAR_BY_ID[catalog_id]
        if car["tier"] == "starter":
            return 20.0
        return _round10(compute_rental_quote(car)["lap_nord_eur"] * 0.25)

    def _fees(self) -> tuple[float, float]:
        s = self.state or {}
        car = CAR_BY_ID.get(str(s.get("catalog_id")))
        if car is None:
            return 0.0, 0.0
        dmg_fee = compute_deductible(car["tier"] if car["tier"] != "starter" else "street", float(s.get("damage_taken", 0.0)))
        over = max(0.0, float(s.get("driven_sec", 0.0)) - float(s.get("minutes", 5)) * 60.0 - TRIAL_GRACE_SEC)
        over_fee = math.ceil(over / 60.0) * self.fee_per_minute(car["id"]) if over > 0 else 0.0
        return float(dmg_fee), float(over_fee)

    def snapshot(self) -> dict[str, Any] | None:
        s = self.state
        if s is None:
            return None
        limit = float(s["minutes"]) * 60.0
        driven = float(s.get("driven_sec", 0.0))
        dmg_fee, over_fee = self._fees()
        return {
            "catalog_id": s["catalog_id"],
            "car_name": s["car_name"],
            "tier_label": s["tier_label"],
            "minutes": int(s["minutes"]),
            "state": s["state"],
            "remaining_sec": int(max(0.0, limit - driven)),
            "wait_left_sec": int(max(0.0, float(s.get("wait_until", 0.0)) - time.time())) if s["state"] == "waiting" else 0,
            "overtime_sec": int(max(0.0, driven - limit)),
            "damage_taken": int(round(float(s.get("damage_taken", 0.0)))),
            "est_fee_eur": dmg_fee + over_fee,
            "km": round(float(s.get("meters", 0.0)) / 1000.0, 1),
            "max_speed_kmh": int(round(float(s.get("max_speed", 0.0)))),
            "in_car": bool(s.get("in_car")),
        }

    def start(self, catalog_id: str, minutes: int, telemetry: dict[str, Any] | None) -> dict[str, Any]:
        cid = str(catalog_id or "").strip()
        car = CAR_BY_ID.get(cid)
        if car is None:
            raise ValueError("Unknown dealership vehicle.")
        if int(minutes) not in TRIAL_MINUTES:
            raise ValueError("Test drives last 5, 10 or 15 minutes.")
        if self.state is not None:
            raise ValueError(f"Finish the test drive of the {self.state['car_name']} first.")
        if self.db.get_garage_car_by_catalog(cid) is not None:
            raise ValueError(f"You already own the {car['name']}.")
        if self.app.contracts.active is not None:
            raise ValueError("Finish or cancel your active job first.")
        if getattr(self.app.messages, "active_quest", None):
            raise ValueError("Finish or cancel your active quest first.")
        rentals = getattr(self.app, "rentals", None)
        if rentals is not None and getattr(rentals, "active", None):
            raise ValueError("Return your rental car first.")
        self.state = {
            "catalog_id": cid,
            "car_name": car["name"],
            "tier_label": f"{car['tier_code']} {car['tier_label']}",
            "minutes": int(minutes),
            "state": "waiting",
            "wait_until": time.time() + TRIAL_WAIT_SEC,
            "driven_sec": 0.0,
            "meters": 0.0,
            "max_speed": 0.0,
            "damage_taken": 0.0,
            "warned": False,
            "timeup": False,
            "in_car": False,
        }
        self._last_ts = None
        self._last_damage = None
        self._save()
        return self.snapshot() or {}

    def is_trial_car(self, raw_model: str) -> bool:
        s = self.state
        return bool(s and _car_matches(raw_model, s["catalog_id"], s["car_name"]))

    def end(self, reason: str, telemetry: dict[str, Any] | None = None, *, charge: bool = True) -> dict[str, Any] | None:
        s = self.state
        if s is None:
            return None
        car = CAR_BY_ID[s["catalog_id"]]
        dmg_fee, over_fee = self._fees() if s["state"] != "waiting" and charge else (0.0, 0.0)
        clock = _clock(telemetry)
        # Both fees and the end of the test drive are saved together, so a failure cannot charge twice.
        with self.db.transaction():
            if dmg_fee > 0:
                self.db.record_transaction(
                    kind="rental_damage",
                    category="repair",
                    amount=-dmg_fee,
                    title=f"Test drive · {s['car_name']}",
                    detail=f"Damage ({int(round(float(s.get('damage_taken', 0.0))))} pts)",
                    car_model=s["car_name"],
                    game_clock=clock,
                )
            if over_fee > 0:
                self.db.record_transaction(
                    kind="rental",
                    category="rent",
                    amount=-over_fee,
                    title=f"Test drive · {s['car_name']}",
                    detail="Overtime",
                    car_model=s["car_name"],
                    game_clock=clock,
                )
            self.db._conn.execute("DELETE FROM meta WHERE key = ?", (TRIAL_META_KEY,))
            self.app.career.store_handed_back((s["catalog_id"], s["car_name"]))
        summary = {
            "car_name": s["car_name"],
            "catalog_id": s["catalog_id"],
            "driven_sec": int(round(float(s.get("driven_sec", 0.0)))),
            "km": round(float(s.get("meters", 0.0)) / 1000.0, 1),
            "max_speed_kmh": int(round(float(s.get("max_speed", 0.0)))),
            "damage_fee_eur": dmg_fee,
            "overtime_fee_eur": over_fee,
            "total_fee_eur": dmg_fee + over_fee,
            "reason": reason,
            "price_eur": float(car["price_eur"]),
        }
        self.app.career.handed_back = (s["catalog_id"], s["car_name"])
        self.state = None
        self._last_ts = None
        self._last_damage = None
        return summary

    def tick(self, frame: dict[str, Any], now: float) -> list[dict[str, Any]]:
        """Advance the test drive. Returns WebSocket messages to broadcast."""
        s = self.state
        if s is None:
            return []
        msgs: list[dict[str, Any]] = []
        if self.db.get_garage_car_by_catalog(s["catalog_id"]) is not None:
            # Bought during the test drive: it is your car now, nothing to pay.
            summary = self.end("bought", frame, charge=False)
            msgs.append({"type": "trial_event", "event": {"title": "Test Drive Ended", "message": summary["car_name"] if summary else "", "icon": "🔑", "variant": "default"}, "trial": None, "summary": None})
            msgs.append({"type": "trial_live", "trial": None})
            return msgs

        def event(title: str, message: str, icon: str, variant: str = "default", summary: Any = None) -> None:
            msgs.append(
                {
                    "type": "trial_event",
                    "event": {"title": title, "message": message, "icon": icon, "variant": variant},
                    "trial": self.snapshot(),
                    "summary": summary,
                }
            )

        live = is_eifel_free_roam(frame) and int(frame.get("status_code", 0)) == 2
        model = _model(frame)
        in_car = self.is_trial_car(model)
        s["in_car"] = in_car

        if s["state"] == "waiting":
            if live and in_car:
                s["state"] = "running"
                self._last_ts = now
                self._save()
                event("Test Drive Started", f"{s['car_name']} · {s['minutes']} min", "🔑")
            elif time.time() > float(s.get("wait_until", 0.0)):
                summary = self.end("expired", frame)
                msgs.append({"type": "trial_event", "event": {"title": "Test Drive Expired", "message": summary["car_name"] if summary else "", "icon": "⌛", "variant": "default"}, "trial": None, "summary": None})
                msgs.append({"type": "trial_live", "trial": None})
                return msgs
        elif live and not in_car and model:
            # Switched to another car in ACE: the test drive ends and the dealer collects the car.
            summary = self.end("returned", frame)
            msgs.append({"type": "trial_event", "event": {"title": "Test Drive Ended", "message": summary["car_name"] if summary else "", "icon": "🔑", "variant": "default"}, "trial": None, "summary": summary})
            msgs.append({"type": "trial_live", "trial": None})
            return msgs
        elif live and in_car:
            car = frame.get("car") or {}
            dt = 0.0 if self._last_ts is None else max(0.0, min(0.5, now - self._last_ts))
            self._last_ts = now
            speed = float(car.get("speed_kmh", 0.0))
            s["driven_sec"] = float(s.get("driven_sec", 0.0)) + dt
            s["meters"] = float(s.get("meters", 0.0)) + speed / 3.6 * dt
            s["max_speed"] = max(float(s.get("max_speed", 0.0)), speed)
            if frame.get("physics_valid", True) is not False:
                dmg = _extract_damage(car)
                if self._last_damage is not None and dmg > self._last_damage:
                    s["damage_taken"] = float(s.get("damage_taken", 0.0)) + (dmg - self._last_damage)
                self._last_damage = dmg
            left = float(s["minutes"]) * 60.0 - float(s["driven_sec"])
            if left <= 60.0 and not s.get("warned"):
                s["warned"] = True
                event("1 Minute Left", s["car_name"], "⏱")
            if left <= 0.0:
                s["state"] = "overtime"
                if not s.get("timeup"):
                    s["timeup"] = True
                    self._save()
                    event("Time's Up", f"Switch cars or end the test drive · {int(TRIAL_GRACE_SEC)} s free", "⌛", "warn")
        else:
            self._last_ts = None  # paused: menu, pause or loading

        if now - self._last_live_ts >= TRIAL_LIVE_EVERY_SEC:
            self._last_live_ts = now
            if int(now) % 5 == 0:
                self._save()
            msgs.append({"type": "trial_live", "trial": self.snapshot()})
        return msgs


def install(app: Any) -> None:
    jobs = CareerJobs(app)
    trial = TrialDrive(app)
    contracts = app.contracts
    app.career, app.trial = jobs, trial
    contracts.career = app.guests.career = jobs
    jobs.reprice_offers()  # offers restored from the save game

    find_offer, accept_offer, update = contracts.find_offer, contracts.accept_offer, contracts.update
    cancel_active, get_snapshot, note_ticket = contracts.cancel_active, contracts.get_snapshot, contracts.note_blitzer_ticket
    reset_all = contracts.reset_all

    def recast() -> None:
        try:
            app.guests.recast()
        except Exception:  # the job itself is already settled
            if app.db.report_error is not None:
                app.db.report_error("regular guests")

    def find_offer_any(offer_id: str) -> dict[str, Any] | None:
        return jobs.find(offer_id) or find_offer(offer_id)

    def accept_any(offer_id: str, *, payout_mult: float = 1.0, car_tier_label: str = "") -> dict[str, Any]:
        if jobs.find(offer_id) is not None:
            return jobs.accept(offer_id, payout_mult=payout_mult, car_tier_label=car_tier_label, telemetry=app.latest_telemetry)
        return accept_offer(offer_id, payout_mult=payout_mult, car_tier_label=car_tier_label)

    def update_any(telemetry: dict[str, Any], **kw: Any) -> Any:
        active = contracts.active
        if active is not None and active.get("job_type") in CAREER_TYPES:
            out = jobs.update(telemetry, vehicle_allowed=bool(kw.get("vehicle_allowed", True)), now=kw.get("now"))
        else:
            out = update(telemetry, **kw)
        if any(e["kind"] in ("contract_completed", "contract_failed") for e in out[0]):
            recast()
        return out

    def cancel_any() -> Any:
        prev = contracts.active
        try:
            with app.db.transaction():  # fee and end of the job together, as when the customer refuses
                out = cancel_active()
                if prev is not None and prev.get("job_type") in CAREER_TYPES:
                    jobs._reset_runtime()
                    jobs.hand_back(prev)
                    if prev["job_type"] == "test_run" and int(prev.get("stop_idx") or 0) >= 1:
                        contracts._note_abandoned_guest(str(prev.get("client") or ""), works=True)
                        jobs.restore_offer({"_offer_backup": jobs._broken_off(prev)})
                        out["client_pauses"] = True
                    elif not out.get("cancel_failed"):
                        jobs.restore_offer(prev)
                    elif prev["job_type"] in ("rescue", "group"):
                        jobs.note_set_down(prev)
                    elif prev["job_type"] == "transfer":
                        out["cancel_fee_eur"] = jobs.charge_cancelled_transfer(prev, app.latest_telemetry)
        except BaseException:
            contracts.active = prev  # nothing was saved, the job goes on
            raise
        if prev is not None:
            recast()
        return out

    def snapshot_any() -> dict[str, Any]:
        snap = get_snapshot()
        snap["career_offers"] = jobs.offers_for_phone(app.latest_telemetry)
        snap["chain_offers"] = jobs.tours()
        snap["career_refresh_remaining_sec"] = jobs.refresh_remaining_sec
        snap["career_refresh_cooldown_sec"] = int(REFRESH_COOLDOWN_SEC)
        snap["career_history"] = app.db.list_contract_history(limit=20, kind="career")
        snap["career_stats"] = app.db.get_contract_stats(kind="career")
        return snap

    def note_ticket_any() -> bool:
        active = contracts.active
        if active is not None and active.get("job_type") == "rescue" and active.get("stage") == "to_pickup":
            # The generic handler only counts the drop-off leg, but the drive there is the rescue job.
            active["tickets_hit"] = int(active.get("tickets_hit", 0)) + 1
            active["clean"] = False
            app.db.set_active_contract(active)
            return True
        changed = note_ticket()
        active = contracts.active
        if changed and active is not None and active.get("job_type") in CAREER_TYPES:
            jobs.note_ticket(active)
        return changed

    def reset_any() -> None:
        # The reset forgets the car handed back before, but not the one of a job or test drive it ends.
        car = jobs._transfer_car(contracts.active)
        if trial.state is not None:
            car = (trial.state["catalog_id"], trial.state["car_name"])
        reset_all()
        jobs.offers = []
        jobs._save_offers()
        jobs.set_refresh_rem(0.0)
        jobs._reset_runtime()
        jobs.set_handed_back(car)
        if trial.state is not None:
            trial.state = None
            trial._save()

    recast()  # offers restored from the save game
    contracts.find_offer = find_offer_any
    contracts.accept_offer = accept_any
    contracts.update = update_any
    contracts.cancel_active = cancel_any
    contracts.get_snapshot = snapshot_any
    contracts.note_blitzer_ticket = note_ticket_any
    contracts.reset_all = reset_any

    # Repairs: damage to these cars is settled by the job or the test drive, not billed again.
    economy = getattr(app, "economy", None)
    if economy is not None:

        def not_your_car(telemetry: dict[str, Any]) -> bool:
            model = str((telemetry.get("driver") or {}).get("car_model") or "")
            return jobs.is_foreign_car(model) or trial.is_trial_car(model) or jobs.is_handed_back_car(model)

        economy.repair_exempt = not_your_car

    async def broadcast_contracts() -> dict[str, Any]:
        snap = contracts.get_snapshot()
        await app.server.broadcast_json({"type": "contracts_updated", "contracts": snap, "contract_live": contracts.latest_live})
        return snap

    async def api_career_refresh(_req: Any, _params: dict[str, str]) -> tuple[int, Any]:
        import asyncio

        await asyncio.to_thread(jobs.refresh, list(app._cached_pois), dict(app.latest_telemetry))
        return 200, {"contracts": await broadcast_contracts()}

    async def career_refill(job_type: str) -> None:
        import asyncio

        try:
            await asyncio.to_thread(jobs.replace_one, job_type, list(app._cached_pois), dict(app.latest_telemetry))
            await broadcast_contracts()
        except Exception as exc:
            print(f"[Special Jobs] Refill failed: {exc}", flush=True)

    async def career_ensure() -> None:
        import asyncio

        if jobs.special_offers():
            return
        try:
            await asyncio.to_thread(jobs.generate, list(app._cached_pois), dict(app.latest_telemetry), keep_tour=True)
            await broadcast_contracts()
        except Exception as exc:
            print(f"[Special Jobs] Offer generation failed: {exc}", flush=True)

    async def api_trial(_req: Any, _params: dict[str, str]) -> tuple[int, Any]:
        return 200, {"trial": trial.snapshot()}

    async def api_trial_start(req: Any, _params: dict[str, str]) -> tuple[int, Any]:
        body = req.json()
        snap = trial.start(str(body.get("catalog_id") or ""), int(body.get("minutes") or 0), app.latest_telemetry)
        car_name = snap.get("car_name", "")
        await app.server.broadcast_json(
            {
                "type": "trial_event",
                "event": {"title": "Test Drive Ready", "message": f"Get into the {car_name} in ACE", "icon": "🔑", "variant": "default"},
                "trial": snap,
                "summary": None,
            }
        )
        await app.server.broadcast_json({"type": "trial_live", "trial": snap})
        return 200, {"trial": snap}

    async def api_trial_end(_req: Any, _params: dict[str, str]) -> tuple[int, Any]:
        summary = trial.end("ended", app.latest_telemetry)
        if summary is None:
            raise ValueError("No test drive is running.")
        await app.server.broadcast_json(
            {
                "type": "trial_event",
                "event": {"title": "Test Drive Ended", "message": summary["car_name"], "icon": "🔑", "variant": "default"},
                "trial": None,
                "summary": summary,
            }
        )
        await app.server.broadcast_json({"type": "trial_live", "trial": None})
        await app.server.broadcast_json({"type": "economy_updated", "economy": app.db.get_economy_snapshot()})
        return 200, {"trial": None, "summary": summary}

    last_cooldown = [jobs.refresh_remaining_sec]

    async def trial_tick(frame: dict[str, Any], now: float) -> None:
        if jobs.refresh_remaining_sec != last_cooldown[0]:
            last_cooldown[0] = jobs.refresh_remaining_sec
            await app.server.broadcast_json({"type": "career_cooldown", "remaining_sec": last_cooldown[0]})
        msgs = trial.tick(frame, now)
        fee_charged = False
        for m in msgs:
            await app.server.broadcast_json(m)
            if m.get("type") == "trial_event" and (m.get("summary") or {}).get("total_fee_eur"):
                fee_charged = True
        if fee_charged:
            await app.server.broadcast_json({"type": "economy_updated", "economy": app.db.get_economy_snapshot()})

    app._career_refill = career_refill
    app._career_ensure = career_ensure
    app._trial_tick = trial_tick
    app.server.add_route("POST", "/api/career/refresh", api_career_refresh)
    app.server.add_route("GET", "/api/trial", api_trial)
    app.server.add_route("POST", "/api/trial/start", api_trial_start)
    app.server.add_route("POST", "/api/trial/end", api_trial_end)
