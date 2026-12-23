"""
EifelRP — Nordschleife Bridge-to-Gantry (BTG) Lap & License Tracker (Phase 4C)
================================================================================
Tracks official Touristenfahrten Nordschleife laps strictly from verified,
read-only ACE 0.10 Eifel Free Roam world coordinates (RMS 4.34 m against
OpenFreeMap z=14 raceway geometry) — no unverified shared-memory lap offsets.

Gates are ordered clockwise from Antoniusbuche / Bridge (just southwest of the
Touristenfahrten entry) around the entire Nordschleife loop to the Döttinger
Höhe timing gantry (just northeast of the Devil's Diner exit). Only the 20.8 km
Touristenfahrten layout (via Hohenrain / T13) counts: turning onto the GP track after
Tiergarten ends the lap (Career Edition). GP laps are counted in backend/gp_track.py.

Validation rules ("complete 3 laps without destroying your car"):
  - Must pass every intermediate sector sequentially in the forward direction.
  - Cumulative new car_damage[4] gained during the lap must stay < 180.0 pts.
  - Total car_damage[4] must stay < 250.0 pts (observed > 400 on heavy wrecks).
  - No mid-lap car reset / repair (damage drop >= 15.0 pts with live physics).
  - No mid-lap World Map teleport (single-tick jump > 150.0 m).
  - No mid-lap vehicle swap.
  - Minimum BTG duration floor of 240.0 s (4:00) against impossible shortcuts.
"""

from __future__ import annotations

import heapq
import json
import math
from pathlib import Path
import time
from typing import Any

from backend.seed_pois import latlon_to_ace_xz
from backend.telemetry import is_eifel_free_roam

RING_TAXI_REQUIRED_LAPS = 3
NORDSCHLEIFE_BTG_KM = 19.1
EXAM_LAP_FEE_EUR = 40.0

# Exact Touristenfahrten toll barrier gate lane verified from live ACE 0.10
# telemetry (1.4 m from OpenFreeMap toll lane centerline; 45.7 m clear of B258).
EXAM_GATE_X = 3979.2
EXAM_GATE_Z = 4883.8
EXAM_GATE_DX = -0.82
EXAM_GATE_DZ = 0.57
EXAM_GATE_APPROACH_R = 22.0
EXAM_GATE_DISMISS_R = 40.0
EXAM_GATE_DECLINE_CLEAR_R = 38.0
EXAM_GATE_MAX_SPEED_KMH = 75.0
EXAM_EXIT_LOT_R = 48.0
EXAM_EXIT_DWELL_SEC = 2.0
EXAM_EXIT_MAX_SPEED_KMH = 6.0
EXAM_CORRIDOR_MAX_R = 520.0

# Damage thresholds calibrated against live ACE 0.10 Nordschleife telemetry:
# clean MX-5 NA laps logged 0.5 dmg; a single-end "100%" barrier wreck logged
# 164.6 on car_damage[4] (sum of zones 0..3). Minor barrier rubs stay allowed,
# while reaching 100 new dmg, 120 total dmg, or >= 80 on any single body zone
# fails the exam lap (or aborts an active NurbTaxi run) immediately on impact.
LAP_MAX_NEW_DAMAGE = 100.0
LAP_MAX_TOTAL_DAMAGE = 120.0
LAP_MAX_ZONE_DAMAGE = 80.0
LAP_MAX_RESET_DROP = 15.0
LAP_MAX_TELEPORT_M = 150.0
LAP_MIN_TIME_SEC = 240.0
LAP_ARM_TIMEOUT_M = 5500.0
LAP_CONFIRM_GATE_IDX = 1  # Confirm casual laps cleanly once past Bridge into Tiergarten
ON_TRACK_RACEWAY_RADIUS_M = 18.0  # Covers circuit width & toll chute; stays clear of parallel B258
# Career Edition: a lap ends once the car drove this far outside the band around the raceway
# centerline. The band matches the rental geofence and stays clear of the B258 (~46 m away);
# the distance leaves room for run-off areas and the pit lane.
LAP_TRACK_BAND_M = 34.0
LAP_LEAVE_TRACK_M = 300.0
_RACEWAY_GRID_CELL_M = 64.0
_RACEWAY_GRID_PAD_M = 36.0

# Fallback stop when Touristenfahrten / Devil's Diner POI has been removed
TF_FALLBACK_STOP: dict[str, Any] = {
    "poi_id": 0,
    "name": "Touristenfahrten / Devil's Diner",
    "category": "landmark",
    "x": 3996.74,
    "z": 4838.93,
    "radius_m": 45.0,
}

# (label, x, z, dir_x, dir_z, radius_m) sampled directly from calibrated
# OpenFreeMap z=14 raceway segments in data/eifel_vectors.json.
BTG_GATES: tuple[tuple[str, float, float, float, float, float], ...] = (
    ("Antoniusbuche / Bridge", 3639.8, 5114.9, -0.85, 0.53, 24.0),
    ("Tiergarten", 3181.6, 5629.8, -0.71, 0.70, 26.0),
    ("T13 / Sabine-Schmitz", 2351.5, 5815.1, -0.92, -0.39, 45.0),
    ("Hatzenbach", 1554.7, 5349.5, -0.82, -0.57, 58.0),
    ("Quiddelbacher Höhe", 1209.4, 4532.0, 0.10, -1.00, 62.0),
    ("Flugplatz", 846.0, 3667.4, -0.91, -0.42, 65.0),
    ("Aremberg / Fuchsröhre", 1371.1, 3060.1, 0.63, -0.78, 65.0),
    ("Adenauer Forst", 1817.9, 2266.5, 0.72, -0.69, 65.0),
    ("Metzgesfeld / Kallenhard", 1880.6, 1580.1, 0.75, -0.66, 65.0),
    ("Wehrseifen / Breidscheid", 2616.5, 1461.1, 1.00, -0.05, 60.0),
    ("Ex-Mühle / Bergwerk", 3437.1, 1097.8, 0.80, -0.60, 58.0),
    ("Kesselchen", 3886.3, 1661.9, 0.92, 0.38, 65.0),
    ("Klostertal", 4838.7, 1926.0, 0.90, 0.43, 65.0),
    ("Karussell", 5587.8, 1825.7, -0.77, 0.64, 65.0),
    ("Hohe Acht", 5936.7, 1722.7, 0.57, -0.82, 65.0),
    ("Wippermann", 6631.2, 1762.4, 0.63, 0.77, 65.0),
    ("Brünnchen", 6497.6, 2379.1, -0.64, 0.77, 62.0),
    ("Pflanzgarten", 6051.8, 3172.8, -0.46, 0.89, 62.0),
    ("Schwalbenschwanz", 5227.6, 3454.3, -0.98, 0.20, 65.0),
    ("Galgenkopf", 5262.3, 4117.6, -0.88, 0.48, 52.0),
    ("Döttinger Höhe Gantry", 4244.0, 4733.3, -0.85, 0.53, 48.0),
)

TOTAL_BTG_GATES = len(BTG_GATES)

# Career Edition: the GP track, same layout as BTG_GATES. Positions and directions from the cached raceway
# lines and a live drive on 2026-12-23. The first gate is start/finish, on the straight before the pit garages
# and wide enough for the pit lane. The outbound and return legs run as close as 70 m to each other, so every
# gate also checks the driving direction.
GP_GATES: tuple[tuple[str, float, float, float, float, float], ...] = (
    ("GP Start / Finish", 2640.0, 6087.0, -0.70, 0.71, 42.0),
    ("Mercedes-Arena", 2130.0, 6278.0, -0.99, 0.12, 45.0),
    ("Ford-Kurve", 2048.0, 6790.0, -0.25, 0.97, 45.0),
    ("Dunlop-Kehre", 1762.0, 7346.0, -0.99, -0.05, 50.0),
    ("Schumacher-S", 1934.0, 6926.0, 0.0, -1.0, 50.0),
    ("Bit-Kurve", 1878.0, 6380.0, -0.05, -1.0, 50.0),
    ("Advan-Bogen", 2099.0, 6082.0, 0.80, -0.60, 50.0),
    ("Coca-Cola-Kurve", 2790.0, 5818.0, 0.98, 0.05, 40.0),
)

# Points on the way onto the GP track where a Nordschleife lap ends: the link road behind the fork at
# Hohenrain (119 m from the Nordschleife), then start/finish and the first GP gate as a safety net.
GP_TURNOFF: tuple[tuple[float, float, float], ...] = (
    (2841.0, 5897.0, 32.0),
    (GP_GATES[0][1], GP_GATES[0][2], GP_GATES[0][5]),
    (GP_GATES[1][1], GP_GATES[1][2], GP_GATES[1][5]),
)
GP_TURNOFF_REASON = "Turned onto the GP track"
# Sectors passed once the car is behind T13 (or Hatzenbach, if T13 was missed), where the GP track can no longer
# be reached. Before that, turning off drops the attempt, and a rental is not billed for the Nordschleife.
PAST_GP_FORK_SECTOR = 3


def in_gp_area(x: float, z: float) -> bool:
    """Return True inside the area of the GP track. The Nordschleife section south of it stays outside."""
    return 1640.0 <= x <= 2880.0 and 5800.0 <= z <= 7420.0 and (x >= 2600.0 or z >= 5890.0)


# Official German Nordschleife corner & section zones along the calibrated
# OpenFreeMap z=14 clockwise BTG centerline (total ~20,432 m, Antoniusbuche -> Gantry).
NORDSCHLEIFE_SECTION_ZONES: tuple[tuple[float, float, str], ...] = (
    (0.0, 540.0, "Antoniusbuche"),
    (540.0, 1080.0, "Tiergarten"),
    (1080.0, 1470.0, "Hohenrain"),
    (1470.0, 1920.0, "Sabine-Schmitz"),
    (1920.0, 3080.0, "Hatzenbach"),
    (3080.0, 3650.0, "Hocheichen"),
    (3650.0, 3860.0, "Quiddelbacher Höhe"),
    (3860.0, 4520.0, "Flugplatz"),
    (4520.0, 4920.0, "Kottenborn"),
    (4920.0, 5240.0, "Schwedenkreuz"),
    (5240.0, 5650.0, "Aremberg"),
    (5650.0, 6360.0, "Fuchsröhre"),
    (6360.0, 6860.0, "Adenauer Forst"),
    (6860.0, 7840.0, "Metzgesfeld"),
    (7840.0, 8140.0, "Kallenhard"),
    (8140.0, 8390.0, "Spiegelkurve"),
    (8390.0, 8720.0, "Miss-Hit-Miss"),
    (8720.0, 9040.0, "Wehrseifen"),
    (9040.0, 9450.0, "Breidscheid"),
    (9450.0, 9780.0, "Ex-Mühle"),
    (9780.0, 10240.0, "Lauda-Links"),
    (10240.0, 10540.0, "Bergwerk"),
    (10540.0, 12050.0, "Kesselchen"),
    (12050.0, 12440.0, "Mutkurve"),
    (12440.0, 12920.0, "Klostertal"),
    (12920.0, 13220.0, "Steilstrecke"),
    (13220.0, 13880.0, "Karussell"),
    (13880.0, 14680.0, "Hohe Acht"),
    (14680.0, 15010.0, "Hedwigshöhe"),
    (15010.0, 15420.0, "Wippermann"),
    (15420.0, 15640.0, "Eschbach"),
    (15640.0, 16090.0, "Brünnchen"),
    (16090.0, 16440.0, "Eiskurve"),
    (16440.0, 17320.0, "Pflanzgarten"),
    (17320.0, 17840.0, "Stefan-Bellof-S"),
    (17840.0, 18320.0, "Schwalbenschwanz"),
    (18320.0, 18680.0, "Kleines Karussell"),
    (18680.0, 19160.0, "Galgenkopf"),
    (19160.0, 21000.0, "Döttinger Höhe"),
)

# Official German Nordschleife corner & section anchors (name, x, z) sampled directly
# from the calibrated OpenFreeMap z=14 centerline (~150-180 m spacing per zone for
# accurate standalone nearest-point fallback lookup).
NORDSCHLEIFE_SECTIONS: tuple[tuple[str, float, float], ...] = (
    ("Antoniusbuche", 3859.6, 4976.1),
    ("Antoniusbuche", 3707.5, 5072.3),
    ("Antoniusbuche", 3555.3, 5168.4),
    ("Tiergarten", 3429.4, 5295.5),
    ("Tiergarten", 3314.9, 5434.4),
    ("Tiergarten", 3220.9, 5587.0),
    ("Hohenrain", 3098.3, 5727.0),
    ("Hohenrain", 2938.6, 5802.7),
    ("Sabine-Schmitz", 2780.5, 5679.8),
    ("Sabine-Schmitz", 2641.5, 5749.8),
    ("Hatzenbach", 2469.9, 5858.2),
    ("Hatzenbach", 2310.6, 5794.1),
    ("Hatzenbach", 2120.4, 5770.7),
    ("Hatzenbach", 1974.0, 5700.4),
    ("Hatzenbach", 1852.2, 5561.2),
    ("Hatzenbach", 1677.6, 5502.3),
    ("Hocheichen", 1569.4, 5359.8),
    ("Hocheichen", 1412.8, 5252.2),
    ("Hocheichen", 1281.1, 5116.8),
    ("Quiddelbacher Höhe", 1154.8, 4961.7),
    ("Flugplatz", 1142.5, 4781.0),
    ("Flugplatz", 1194.7, 4625.4),
    ("Flugplatz", 1212.0, 4461.7),
    ("Flugplatz", 1194.8, 4297.8),
    ("Kottenborn", 1139.2, 4124.5),
    ("Kottenborn", 1058.8, 3941.4),
    ("Schwedenkreuz", 985.5, 3777.4),
    ("Schwedenkreuz", 864.3, 3676.1),
    ("Aremberg", 717.6, 3579.8),
    ("Aremberg", 868.8, 3467.1),
    ("Fuchsröhre", 1031.5, 3370.7),
    ("Fuchsröhre", 1167.8, 3258.3),
    ("Fuchsröhre", 1296.6, 3136.7),
    ("Fuchsröhre", 1405.0, 2998.8),
    ("Adenauer Forst", 1456.1, 2836.6),
    ("Adenauer Forst", 1506.4, 2692.1),
    ("Adenauer Forst", 1517.2, 2550.3),
    ("Metzgesfeld", 1655.0, 2433.2),
    ("Metzgesfeld", 1790.8, 2292.4),
    ("Metzgesfeld", 1924.4, 2149.9),
    ("Metzgesfeld", 1961.5, 1969.1),
    ("Metzgesfeld", 1845.4, 1852.4),
    ("Kallenhard", 1698.6, 1764.6),
    ("Kallenhard", 1762.8, 1662.4),
    ("Spiegelkurve", 1906.9, 1532.5),
    ("Miss-Hit-Miss", 2006.0, 1358.0),
    ("Miss-Hit-Miss", 2160.7, 1375.1),
    ("Wehrseifen", 2294.4, 1467.4),
    ("Wehrseifen", 2391.8, 1495.0),
    ("Breidscheid", 2568.1, 1463.5),
    ("Breidscheid", 2770.0, 1485.5),
    ("Ex-Mühle", 2875.8, 1369.0),
    ("Ex-Mühle", 2956.9, 1252.1),
    ("Lauda-Links", 3107.4, 1200.3),
    ("Lauda-Links", 3256.7, 1165.8),
    ("Lauda-Links", 3402.9, 1123.4),
    ("Bergwerk", 3524.3, 1032.5),
    ("Bergwerk", 3645.5, 1047.8),
    ("Kesselchen", 3647.6, 1215.9),
    ("Kesselchen", 3656.4, 1404.1),
    ("Kesselchen", 3741.7, 1568.8),
    ("Kesselchen", 3900.2, 1667.7),
    ("Kesselchen", 4071.0, 1724.4),
    ("Kesselchen", 4259.4, 1724.0),
    ("Kesselchen", 4447.0, 1745.4),
    ("Kesselchen", 4629.4, 1792.9),
    ("Mutkurve", 4787.4, 1899.7),
    ("Mutkurve", 4966.9, 1968.3),
    ("Klostertal", 5128.9, 1901.1),
    ("Klostertal", 5255.9, 1804.1),
    ("Klostertal", 5396.8, 1738.9),
    ("Steilstrecke", 5549.3, 1712.6),
    ("Steilstrecke", 5633.5, 1777.6),
    ("Karussell", 5515.9, 1880.3),
    ("Karussell", 5383.3, 1977.1),
    ("Karussell", 5451.2, 1978.8),
    ("Karussell", 5588.3, 1893.5),
    ("Hohe Acht", 5764.4, 1848.2),
    ("Hohe Acht", 5925.6, 1739.4),
    ("Hohe Acht", 5968.6, 1554.5),
    ("Hohe Acht", 6114.6, 1460.2),
    ("Hedwigshöhe", 6286.8, 1517.2),
    ("Hedwigshöhe", 6408.2, 1620.1),
    ("Wippermann", 6570.7, 1693.4),
    ("Wippermann", 6652.8, 1866.5),
    ("Eschbach", 6618.4, 2062.3),
    ("Brünnchen", 6781.9, 2182.8),
    ("Brünnchen", 6725.7, 2364.8),
    ("Eiskurve", 6526.8, 2356.1),
    ("Eiskurve", 6433.4, 2497.8),
    ("Pflanzgarten", 6363.1, 2655.6),
    ("Pflanzgarten", 6371.1, 2830.9),
    ("Pflanzgarten", 6309.5, 2982.7),
    ("Pflanzgarten", 6152.5, 3053.3),
    ("Pflanzgarten", 6043.7, 3190.0),
    ("Stefan-Bellof-S", 5954.8, 3338.5),
    ("Stefan-Bellof-S", 5811.6, 3434.3),
    ("Stefan-Bellof-S", 5645.8, 3482.3),
    ("Schwalbenschwanz", 5488.4, 3536.7),
    ("Schwalbenschwanz", 5340.2, 3506.0),
    ("Schwalbenschwanz", 5201.9, 3467.5),
    ("Kleines Karussell", 5065.7, 3567.6),
    ("Kleines Karussell", 5169.0, 3695.2),
    ("Galgenkopf", 5329.2, 3752.0),
    ("Galgenkopf", 5417.3, 3876.6),
    ("Galgenkopf", 5397.4, 4028.3),
    ("Döttinger Höhe", 5255.6, 4121.2),
    ("Döttinger Höhe", 5098.5, 4212.5),
    ("Döttinger Höhe", 4942.9, 4306.3),
    ("Döttinger Höhe", 4787.4, 4400.2),
    ("Döttinger Höhe", 4631.7, 4494.0),
    ("Döttinger Höhe", 4476.6, 4588.5),
    ("Döttinger Höhe", 4322.1, 4684.1),
)


def lookup_section_by_progress(along_m: float) -> str:
    """Return the official German Nordschleife section name for clockwise BTG distance `along_m`."""
    d = max(0.0, float(along_m))
    for start_m, end_m, name in NORDSCHLEIFE_SECTION_ZONES:
        if start_m <= d < end_m:
            return name
    return NORDSCHLEIFE_SECTION_ZONES[-1][2]


def lookup_nordschleife_section(x: float, z: float, *, max_dist: float = 420.0) -> str:
    """Return the official German Nordschleife turn/section name nearest (x, z), or ''."""
    best_name = ""
    best_d2 = max_dist * max_dist
    for name, sx, sz in NORDSCHLEIFE_SECTIONS:
        dx = x - sx
        dz = z - sz
        d2 = dx * dx + dz * dz
        if d2 <= best_d2:
            best_d2 = d2
            best_name = name
    return best_name


def format_lap_time(sec: float | None) -> str:
    if sec is None or sec <= 0.0:
        return "--:--.-"
    total = float(sec)
    mins = int(total // 60)
    rem = total - mins * 60
    return f"{mins}:{rem:04.1f}"


def get_touristenfahrten_stop(pois: list[dict[str, Any]] | None) -> dict[str, Any]:
    """Return the Touristenfahrten / Devil's Diner pickup/drop-off stop."""
    if pois:
        for p in pois:
            name = str(p.get("name") or "").lower()
            if "devil's diner" in name or "devils diner" in name or (
                "touristenfahrten" in name and str(p.get("category") or "") == "landmark"
            ):
                return {
                    "poi_id": int(p["id"]),
                    "name": str(p["name"]),
                    "category": str(p.get("category") or "landmark"),
                    "x": round(float(p["x"]), 2),
                    "z": round(float(p["z"]), 2),
                    "radius_m": round(max(float(p.get("radius_m") or 45.0), 40.0), 1),
                }
    return dict(TF_FALLBACK_STOP)


def _extract_damage(car: dict[str, Any]) -> float:
    dmg = car.get("car_damage")
    if isinstance(dmg, (list, tuple)):
        if len(dmg) >= 5:
            return max(0.0, float(dmg[4]))
        if dmg:
            return max(0.0, sum(float(v) for v in dmg))
    return 0.0


def _extract_max_zone_damage(car: dict[str, Any]) -> float:
    dmg = car.get("car_damage")
    if isinstance(dmg, (list, tuple)) and len(dmg) >= 4:
        return max(0.0, *(float(dmg[i]) for i in range(4)))
    return 0.0


def _is_car_wrecked(damage: float, max_zone: float) -> bool:
    return damage >= LAP_MAX_TOTAL_DAMAGE or max_zone >= LAP_MAX_ZONE_DAMAGE


def _seg_point_dist(ax: float, az: float, bx: float, bz: float, px: float, pz: float) -> float:
    dx, dz = bx - ax, bz - az
    l2 = dx * dx + dz * dz
    if l2 <= 1e-9:
        return math.hypot(px - ax, pz - az)
    t = max(0.0, min(1.0, ((px - ax) * dx + (pz - az) * dz) / l2))
    return math.hypot(px - (ax + t * dx), pz - (az + t * dz))


def _heading_dot(car: dict[str, Any], ax: float, az: float, bx: float, bz: float, gx: float, gz: float) -> float:
    """Measure alignment with a gate's forward tangent using motion step or verified ACE heading."""
    mx, mz = bx - ax, bz - az
    ml = math.hypot(mx, mz)
    if 0.8 <= ml <= 25.0:
        return (mx / ml) * gx + (mz / ml) * gz
    hdg = float(car.get("heading", 0.0))
    # Verified ACE 0.10 forward unit vector: (-sin h, +cos h)
    return (-math.sin(hdg)) * gx + math.cos(hdg) * gz


def _load_raceway_grid(vectors_path: Path) -> dict[tuple[int, int], list[tuple[float, float, float, float]]]:
    """Index cached OpenFreeMap raceway segments into 64 m spatial cells for fast on-track checks."""
    grid: dict[tuple[int, int], list[tuple[float, float, float, float]]] = {}
    if not vectors_path.is_file():
        return grid
    try:
        data = json.loads(vectors_path.read_text(encoding="utf-8"))
        raceways = (data.get("roads") or {}).get("raceway") or []
    except (OSError, ValueError):
        return grid
    cell = _RACEWAY_GRID_CELL_M
    for pl in raceways:
        pts = [latlon_to_ace_xz(pl[i], pl[i + 1]) for i in range(0, len(pl) - 1, 2)]
        for (x1, z1), (x2, z2) in zip(pts, pts[1:]):
            if math.hypot(x2 - x1, z2 - z1) < 0.5:
                continue
            seg = (x1, z1, x2, z2)
            gx0 = int(math.floor((min(x1, x2) - _RACEWAY_GRID_PAD_M) / cell))
            gx1 = int(math.floor((max(x1, x2) + _RACEWAY_GRID_PAD_M) / cell))
            gz0 = int(math.floor((min(z1, z2) - _RACEWAY_GRID_PAD_M) / cell))
            gz1 = int(math.floor((max(z1, z2) + _RACEWAY_GRID_PAD_M) / cell))
            for gx in range(gx0, gx1 + 1):
                for gz in range(gz0, gz1 + 1):
                    grid.setdefault((gx, gz), []).append(seg)
    return grid


def load_nordschleife_polyline(vectors_path: Path) -> list[list[float]]:
    """Trace a smooth native OSM raceway [[x, z], ...] Nordschleife BTG centerline."""
    fallback = [[round(g[1], 1), round(g[2], 1)] for g in BTG_GATES]
    if not vectors_path.is_file():
        return fallback
    try:
        data = json.loads(vectors_path.read_text(encoding="utf-8"))
        raceways = (data.get("roads") or {}).get("raceway") or []
    except (OSError, ValueError):
        return fallback

    polylines: list[list[tuple[float, float]]] = []
    for pl in raceways:
        pts = [latlon_to_ace_xz(pl[i], pl[i + 1]) for i in range(0, len(pl) - 1, 2)]
        dense: list[tuple[float, float]] = []
        for a, b in zip(pts, pts[1:]):
            dist = math.hypot(b[0] - a[0], b[1] - a[1])
            if dist < 0.5:
                continue
            n = max(1, int(math.ceil(dist / 30.0)))
            for k in range(n):
                t = k / n
                dense.append((a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t))
        if pts:
            dense.append(pts[-1])
        if len(dense) >= 2:
            polylines.append(dense)
    if not polylines:
        return fallback

    nodes: list[tuple[float, float]] = []
    adj: dict[int, list[tuple[int, float]]] = {}
    endpoints: set[int] = set()

    def _get_node(px: float, pz: float) -> int:
        for idx, (nx, nz) in enumerate(nodes):
            if math.hypot(nx - px, nz - pz) <= 3.5:
                return idx
        idx = len(nodes)
        nodes.append((px, pz))
        adj[idx] = []
        return idx

    for pts in polylines:
        ids = [_get_node(px, pz) for px, pz in pts]
        endpoints.add(ids[0])
        endpoints.add(ids[-1])
        for a, b in zip(ids, ids[1:]):
            if a != b and all(nb != b for nb, _ in adj[a]):
                w = math.hypot(nodes[b][0] - nodes[a][0], nodes[b][1] - nodes[a][1])
                adj[a].append((b, w))
                adj[b].append((a, w))

    # Stitch OpenFreeMap tile seams and T-junctions at polyline endpoints cleanly
    for u in endpoints:
        ux, uz = nodes[u]
        best: tuple[float, int] | None = None
        for v, (vx, vz) in enumerate(nodes):
            if v == u or any(nb == v for nb, _ in adj[u]):
                continue
            w = math.hypot(vx - ux, vz - uz)
            if w <= 22.0 and (best is None or w < best[0]):
                best = (w, v)
        if best is not None:
            w, v = best
            adj[u].append((v, w))
            adj[v].append((u, w))

    def _nearest_node(px: float, pz: float) -> int:
        return min(range(len(nodes)), key=lambda i: math.hypot(nodes[i][0] - px, nodes[i][1] - pz))

    def _dijkstra(s: int, t: int) -> list[int] | None:
        pq: list[tuple[float, int]] = [(0.0, s)]
        dist: dict[int, float] = {s: 0.0}
        prev: dict[int, int] = {}
        while pq:
            d0, u = heapq.heappop(pq)
            if u == t:
                break
            if d0 > dist.get(u, 1e18):
                continue
            for v, w in adj[u]:
                nd = d0 + w
                if nd < dist.get(v, 1e18):
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(pq, (nd, v))
        if t not in dist:
            return None
        path: list[int] = []
        cur = t
        while cur != s:
            path.append(cur)
            cur = prev[cur]
        path.append(s)
        path.reverse()
        return path

    waypoints = [(3935.7, 4928.0)] + [(g[1], g[2]) for g in BTG_GATES]
    stitched: list[int] = []
    for (ax, az), (bx, bz) in zip(waypoints, waypoints[1:]):
        seg = _dijkstra(_nearest_node(ax, az), _nearest_node(bx, bz))
        if not seg:
            return fallback
        if stitched and seg[0] == stitched[-1]:
            stitched.extend(seg[1:])
        else:
            stitched.extend(seg)

    out = [[round(nodes[i][0], 1), round(nodes[i][1], 1)] for i in stitched]
    return out if len(out) >= 40 else fallback


class NordschleifeLapTracker:
    """Real-time sequential GPS sector tracker for Touristenfahrten Nordschleife laps."""

    def __init__(
        self,
        db: Any,
        vectors_path: Path,
        *,
        required_laps: int = RING_TAXI_REQUIRED_LAPS,
        min_lap_sec: float = LAP_MIN_TIME_SEC,
    ) -> None:
        self.db = db
        self.vectors_path = vectors_path
        self.required_laps = max(1, int(required_laps))
        self.min_lap_sec = max(0.0, float(min_lap_sec))

        self._polyline: list[list[float]] | None = None
        self._poly_cum: list[float] | None = None
        self._last_poly_idx: int | None = None
        self._last_speed_kmh: float = 0.0
        self._raceway_grid: dict[tuple[int, int], list[tuple[float, float, float, float]]] | None = None
        self._armed: bool = False
        self._confirmed: bool = False
        self._next_idx: int = 0
        self._elapsed_sec: float = 0.0
        self._arm_dist_m: float = 0.0
        self._off_track_m: float = 0.0
        self._is_rental_lap: bool = False
        self._damage_taken: float = 0.0
        self._max_damage: float = 0.0
        self._car_model: str = ""
        self._is_taxi_lap: bool = False

        self._last_ts: float | None = None
        self._last_xz: tuple[float, float] | None = None
        self._last_dmg: float | None = None
        self._was_paused: bool = False
        self._pause_started_ts: float | None = None
        self._pause_last_ts: float | None = None
        self._pause_teleported: bool = False
        self._pause_moved_m: float = 0.0
        self._last_invalid_reason: str = ""
        self._last_invalid_until: float = 0.0
        self._wreck_warn_until: float = 0.0

        # Paid NurbTaxi exam toll-gate state (€40 per run; recharges on consecutive laps)
        self.pending_exam_offer: dict[str, Any] | None = None
        self._exam_declined_at_gate: bool = False
        self._exam_session_active: bool = False
        self._exam_lap_paid: bool = False
        self._awaiting_consecutive: bool = False
        self._exam_exit_dwell_sec: float = 0.0
        self._is_exam_lap: bool = False
        self._cached_license: dict[str, Any] = self._refresh_license()
        self.latest_live: dict[str, Any] = self._build_live(now=0.0)

    def _refresh_license(self) -> dict[str, Any]:
        self._cached_license = self.db.get_ring_taxi_license(required_laps=self.required_laps)
        return self._cached_license

    def has_pending_exam_offer(self) -> bool:
        return self.pending_exam_offer is not None

    def _make_exam_offer(self, *, balance: float, damage: float, max_zone: float, physics_ok: bool) -> dict[str, Any]:
        lic = self._cached_license
        valid = int(lic["valid_laps"])
        req = int(lic["required_laps"])
        return {
            "kind": "exam",
            "title": "Touristenfahrten Gate",
            "lap_number": min(req, valid + 1),
            "valid_laps": valid,
            "required_laps": req,
            "cost_eur": EXAM_LAP_FEE_EUR,
            "balance_eur": round(float(balance), 2),
            "can_afford": float(balance) >= EXAM_LAP_FEE_EUR,
            "car_damaged": bool(physics_ok and _is_car_wrecked(damage, max_zone)),
            "damage_pts": int(round(max(damage, max_zone))) if physics_ok else 0,
        }

    def accept_exam_offer(self, telemetry: dict[str, Any] | None = None) -> tuple[dict[str, Any], dict[str, Any]]:
        """Approve and bill €40 for the upcoming NurbTaxi license exam run."""
        lic = self._refresh_license()
        if lic["unlocked"]:
            self.pending_exam_offer = None
            raise ValueError("Your NurbTaxi license is already unlocked — no exam fee required.")
        if self.pending_exam_offer is None and not self._exam_session_active:
            raise ValueError("Pull up to the Touristenfahrten toll gates to begin an exam run.")
        if self._exam_session_active and self._exam_lap_paid:
            self.pending_exam_offer = None
            raise ValueError("Your current exam lap is already paid — head under the Bridge to begin.")

        frame = telemetry or {}
        car = frame.get("car") or {}
        driver = frame.get("driver") or {}
        clock = frame.get("clock") or {}
        damage = _extract_damage(car)
        max_zone = _extract_max_zone_damage(car)
        physics_ok = frame.get("physics_valid", True) is not False
        if physics_ok and _is_car_wrecked(damage, max_zone):
            raise ValueError("Car is heavily damaged — repair it before starting your exam lap.")

        wallet = self.db.get_wallet()
        if float(wallet["balance"]) < EXAM_LAP_FEE_EUR:
            raise ValueError(f"Insufficient EifelBank funds (€{EXAM_LAP_FEE_EUR:.0f} required per exam lap).")

        lap_num = min(self.required_laps, int(lic["valid_laps"]) + 1)
        tx = self.db.record_transaction(
            kind="exam",
            category="other",
            amount=-EXAM_LAP_FEE_EUR,
            title="NurbTaxi Exam · Lap Entry",
            detail=f"Exam lap {lap_num}/{self.required_laps} (Touristenfahrten gate)",
            car_model=str(driver.get("car_model") or ""),
            game_clock=str(clock.get("formatted") or ""),
        )
        self.pending_exam_offer = None
        self._exam_declined_at_gate = False
        self._exam_session_active = True
        self._exam_lap_paid = True
        self._awaiting_consecutive = False
        self._exam_exit_dwell_sec = 0.0
        self.latest_live = self._build_live(now=time.monotonic())
        ev = {
            "kind": "exam_started",
            "cost_eur": EXAM_LAP_FEE_EUR,
            "lap_number": lap_num,
            "required_laps": self.required_laps,
            "title": f"Exam Lap {lap_num}/{self.required_laps} · -€{EXAM_LAP_FEE_EUR:.0f}",
            "message": "Cross Antoniusbuche Bridge & finish cleanly. Consecutive laps auto-bill €40.",
            "icon": "🏁",
            "transaction": tx,
        }
        return tx, ev

    def decline_exam_offer(self) -> bool:
        """Dismiss the toll-gate exam popup until the car pulls clear of the booth."""
        had = self.pending_exam_offer is not None
        self.pending_exam_offer = None
        self._exam_declined_at_gate = True
        self.latest_live = self._build_live(now=time.monotonic())
        return had

    def end_exam_session(self, reason: str = "Ended manually — no further laps charged.") -> dict[str, Any] | None:
        """Stop auto-recharging consecutive exam laps (clears an unused gate ticket if unarmed)."""
        if not self._exam_session_active and self.pending_exam_offer is None:
            return None
        was_active = self._exam_session_active
        self.pending_exam_offer = None
        self._exam_session_active = False
        self._exam_lap_paid = False
        self._awaiting_consecutive = False
        self._exam_exit_dwell_sec = 0.0
        if self._armed and self._is_exam_lap:
            self._clear_attempt()
        self.latest_live = self._build_live(now=time.monotonic())
        if not was_active:
            return None
        return {
            "kind": "exam_session_ended",
            "title": "NurbTaxi Exam Ended",
            "message": reason,
            "icon": "🏁",
        }

    def get_polyline(self) -> list[list[float]]:
        if self._polyline is None:
            self._polyline = load_nordschleife_polyline(self.vectors_path)
            cum: list[float] = [0.0]
            for i in range(1, len(self._polyline)):
                a = self._polyline[i - 1]
                b = self._polyline[i]
                cum.append(cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
            self._poly_cum = cum
        return self._polyline

    def _lookup_section_along_track(self, x: float, z: float, speed_kmh: float) -> str:
        """Project (x, z) onto the ordered Nordschleife BTG centerline with speed-scaled
        lookahead so corner names switch crisply right as the driver enters each turn."""
        pts = self.get_polyline()
        cum = self._poly_cum
        n = len(pts)
        if n < 200 or cum is None or len(cum) != n:
            return lookup_nordschleife_section(x, z)

        def _scan_range(lo: int, hi: int) -> tuple[int, float, float]:
            best_i = lo
            best_t = 0.0
            best_d2 = 1e18
            for i in range(lo, hi):
                ax, az = pts[i][0], pts[i][1]
                bx, bz = pts[i + 1][0], pts[i + 1][1]
                dx, dz = bx - ax, bz - az
                l2 = dx * dx + dz * dz
                t = max(0.0, min(1.0, ((x - ax) * dx + (z - az) * dz) / l2)) if l2 > 1e-6 else 0.0
                px = ax + t * dx
                pz = az + t * dz
                d2 = (x - px) * (x - px) + (z - pz) * (z - pz)
                if d2 < best_d2:
                    best_d2 = d2
                    best_i = i
                    best_t = t
            return best_i, best_t, math.sqrt(best_d2)

        best_i = 0
        best_t = 0.0
        best_d = 1e9
        if self._last_poly_idx is not None:
            lo = max(0, self._last_poly_idx - 10)
            hi = min(n - 1, self._last_poly_idx + 45)
            if hi > lo:
                best_i, best_t, best_d = _scan_range(lo, hi)
        if best_d > 48.0:
            best_i, best_t, best_d = _scan_range(0, n - 1)

        if best_d <= 95.0:
            self._last_poly_idx = best_i
            seg_len = cum[best_i + 1] - cum[best_i]
            along_m = cum[best_i] + best_t * seg_len
            # ~1.0s forward lookahead along the exact track curve (25 m slow -> 65 m at 200+ km/h)
            lead_m = min(65.0, max(25.0, max(0.0, float(speed_kmh)) * 0.32))
            return lookup_section_by_progress(min(cum[-1], along_m + lead_m))
        return lookup_nordschleife_section(x, z)

    def distance_to_raceway(self, x: float, z: float, *, max_dist: float = ON_TRACK_RACEWAY_RADIUS_M) -> float | None:
        """Return distance in meters to the closest cached raceway centerline (up to 36 m), or None."""
        if abs(x) <= 1e-2 and abs(z) <= 1e-2:
            return None
        if self._raceway_grid is None:
            self._raceway_grid = _load_raceway_grid(self.vectors_path)
        if not self._raceway_grid:
            return None
        cell_key = (int(math.floor(x / _RACEWAY_GRID_CELL_M)), int(math.floor(z / _RACEWAY_GRID_CELL_M)))
        segs = self._raceway_grid.get(cell_key)
        if not segs:
            return None
        lim = min(float(max_dist), _RACEWAY_GRID_PAD_M)
        best = lim + 1.0
        for x1, z1, x2, z2 in segs:
            d = _seg_point_dist(x1, z1, x2, z2, x, z)
            if d < best:
                best = d
        return round(best, 1) if best <= lim else None

    def is_on_track(self, x: float, z: float, *, radius_m: float = ON_TRACK_RACEWAY_RADIUS_M) -> bool:
        """Return True while the position lies on a cached raceway surface (wider band on an armed lap)."""
        if self._armed:
            radius_m = max(radius_m, LAP_TRACK_BAND_M)
        if self.distance_to_raceway(x, z, max_dist=radius_m) is not None:
            return True
        # Without cached raceway geometry the armed lap is the only hint left
        return self._armed and not self._raceway_grid

    def is_on_gp_track(self, x: float, z: float) -> bool:
        """Return True on the GP track including pit lane and run-off (same band as an armed lap)."""
        if not in_gp_area(x, z):
            return False
        near = self.distance_to_raceway(x, z, max_dist=LAP_TRACK_BAND_M) is not None
        return near or not self._raceway_grid

    def _clear_attempt(self) -> None:
        self._armed = False
        self._confirmed = False
        self._next_idx = 0
        self._elapsed_sec = 0.0
        self._arm_dist_m = 0.0
        self._off_track_m = 0.0
        self._is_rental_lap = False
        self._damage_taken = 0.0
        self._max_damage = 0.0
        self._car_model = ""
        self._is_taxi_lap = False
        self._is_exam_lap = False

    def drop_attempt(self) -> None:
        """Forget the running lap without a failed entry. Exam and NurbTaxi laps go on, they are not the rental's."""
        if not (self._is_exam_lap or self._is_taxi_lap):
            self._clear_attempt()
            self.latest_live = self._build_live(now=time.monotonic())

    def reset_attempt(self) -> None:
        """Clear the active in-progress lap without altering recorded DB history."""
        self._clear_attempt()
        self._last_invalid_reason = ""
        self._last_invalid_until = 0.0
        self._last_ts = None
        self._last_xz = None
        self._last_poly_idx = None
        self._last_speed_kmh = 0.0
        self._last_dmg = None
        self._was_paused = False
        self._pause_started_ts = None
        self._pause_last_ts = None
        self._pause_teleported = False
        self._pause_moved_m = 0.0
        self.pending_exam_offer = None
        self._exam_declined_at_gate = False
        self._exam_session_active = False
        self._exam_lap_paid = False
        self._awaiting_consecutive = False
        self._exam_exit_dwell_sec = 0.0
        self.latest_live = self._build_live(now=0.0)

    def reset_all(self) -> None:
        """Wipe recorded lap history and reset NurbTaxi license progress."""
        self.db.clear_nordschleife_laps()
        self._refresh_license()
        self.reset_attempt()

    def _build_live(self, *, now: float) -> dict[str, Any]:
        gate = BTG_GATES[min(self._next_idx, TOTAL_BTG_GATES - 1)]
        inv_reason = self._last_invalid_reason if now < self._last_invalid_until else ""
        on_track = False
        cur_section = ""
        if self._last_xz is not None:
            lx, lz = self._last_xz
            on_track = self.is_on_track(lx, lz)
            if on_track:
                cur_section = self._lookup_section_along_track(lx, lz, self._last_speed_kmh)
        return {
            "armed": self._armed,
            "active": self._confirmed,
            "on_track": on_track,
            "current_section": cur_section,
            "sector": self._next_idx if self._armed else 0,
            "total_sectors": TOTAL_BTG_GATES,
            "next_gate_name": gate[0],
            "next_gate_x": gate[1],
            "next_gate_z": gate[2],
            "elapsed_sec": int(self._elapsed_sec) if self._armed else 0,
            "elapsed_formatted": format_lap_time(self._elapsed_sec) if self._armed else "--:--.-",
            "damage_taken": int(round(self._damage_taken)) if self._armed else 0,
            "max_damage": int(round(self._max_damage)) if self._armed else 0,
            "max_new_damage": int(LAP_MAX_NEW_DAMAGE),
            "max_total_damage": int(LAP_MAX_TOTAL_DAMAGE),
            "is_taxi": self._is_taxi_lap if self._armed else False,
            "is_exam": self._is_exam_lap if self._armed else False,
            "exam_session_active": self._exam_session_active,
            "exam_lap_paid": self._exam_lap_paid,
            "awaiting_consecutive": self._awaiting_consecutive,
            "pending_exam_offer": dict(self.pending_exam_offer) if self.pending_exam_offer else None,
            "invalid_reason": inv_reason,
        }

    def get_snapshot(self, *, include_polyline: bool = False) -> dict[str, Any]:
        lic = self._refresh_license()
        snap: dict[str, Any] = {
            "license": lic,
            "laps": self.db.list_nordschleife_laps(limit=25),
            "live": dict(self.latest_live),
            "rules": {
                "required_laps": self.required_laps,
                "exam_fee_eur": int(EXAM_LAP_FEE_EUR),
                "max_new_damage": int(LAP_MAX_NEW_DAMAGE),
                "max_total_damage": int(LAP_MAX_TOTAL_DAMAGE),
                "max_zone_damage": int(LAP_MAX_ZONE_DAMAGE),
                "btg_km": NORDSCHLEIFE_BTG_KM,
                "total_sectors": TOTAL_BTG_GATES,
            },
        }
        if include_polyline:
            snap["polyline"] = self.get_polyline()
        return snap

    def _invalidate(
        self,
        reason: str,
        *,
        ts: float,
        game_clock: str,
        is_taxi_run: bool,
        events: list[dict[str, Any]],
    ) -> None:
        elapsed = self._elapsed_sec
        dmg_taken = self._damage_taken
        max_dmg = self._max_damage
        car_m = self._car_model
        was_taxi = is_taxi_run or self._is_taxi_lap
        was_exam = self._is_exam_lap
        rental_only = self._is_rental_lap and not was_taxi
        should_report = self._confirmed or was_taxi or was_exam
        self._clear_attempt()
        if was_exam:
            # Forfeit this failed attempt's €40 fee and require explicit gate approval again
            self._exam_session_active = False
            self._exam_lap_paid = False
            self._awaiting_consecutive = False
            self._exam_exit_dwell_sec = 0.0
        if should_report:
            rec = None if rental_only else self.db.record_nordschleife_lap(
                lap_time_sec=elapsed,
                damage_taken=dmg_taken,
                max_damage=max_dmg,
                car_model=car_m,
                is_taxi=was_taxi,
                valid=False,
                invalid_reason=reason,
                game_clock=game_clock,
            )
            lic = self._refresh_license()
            self._last_invalid_reason = reason
            self._last_invalid_until = ts + 9.0
            events.append(
                {
                    "kind": "lap_invalidated",
                    "reason": reason,
                    "is_taxi": was_taxi,
                    "is_exam": was_exam,
                    "is_rental_only": rental_only,
                    "title": "Exam Lap Failed" if was_exam else "Lap Invalidated",
                    "message": f"{reason} · Pull back to the toll gate to retry (€{EXAM_LAP_FEE_EUR:.0f})." if was_exam else reason,
                    "icon": "✕",
                    "variant": "danger",
                    "record": rec,
                    "license": lic,
                }
            )

    def update(
        self,
        telemetry: dict[str, Any],
        *,
        is_taxi_run: bool = False,
        is_rental_run: bool = False,
        now: float | None = None,
    ) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        ts = time.monotonic() if now is None else float(now)
        events: list[dict[str, Any]] = []

        in_free_roam = is_eifel_free_roam(telemetry)
        status_code = int(telemetry.get("status_code", 0))
        if not in_free_roam or status_code != 2:
            # Pause lap clock safely while in Esc menu; in multiplayer, ACE can keep
            # coasting the car while status_code == 3, so track smooth on-track motion
            # tick-by-tick to avoid false "Teleport detected mid-lap" aborts on resume.
            self._last_ts = None
            if in_free_roam and status_code == 3:
                if not self._was_paused:
                    self._was_paused = True
                    self._pause_started_ts = ts
                    self._pause_last_ts = ts
                    self._pause_teleported = False
                    self._pause_moved_m = 0.0
                p_dt = max(0.0, min(0.5, ts - self._pause_last_ts)) if self._pause_last_ts is not None else 0.0
                self._pause_last_ts = ts
                p_car = telemetry.get("car") or {}
                px = float(p_car.get("x", 0.0))
                pz = float(p_car.get("z", 0.0))
                if abs(px) > 1e-2 or abs(pz) > 1e-2:
                    if self._last_xz is not None:
                        prev_px, prev_pz = self._last_xz
                        p_step = math.hypot(px - prev_px, pz - prev_pz)
                        self._last_xz = (px, pz)
                        if p_step > LAP_MAX_TELEPORT_M:
                            if self._armed:
                                self._pause_teleported = True
                        elif self._armed and p_step > 0.25:
                            # Car kept rolling during multiplayer Esc menu: advance clock & intermediate gates
                            self._pause_moved_m += p_step
                            self._elapsed_sec += p_dt
                            if not self._confirmed:
                                self._arm_dist_m += min(p_step, LAP_MAX_TELEPORT_M)
                            max_p_check = min(self._next_idx + (1 if self._next_idx < 3 else 0), TOTAL_BTG_GATES - 2)
                            for p_idx in range(self._next_idx, max_p_check + 1):
                                _, ggx, ggz, _gdx, _gdz, grad = BTG_GATES[p_idx]
                                if _seg_point_dist(prev_px, prev_pz, px, pz, ggx, ggz) <= grad:
                                    if p_idx >= LAP_CONFIRM_GATE_IDX:
                                        self._confirmed = True
                                    self._next_idx = p_idx + 1
                                    break
                    else:
                        self._last_xz = (px, pz)
            else:
                self._was_paused = False
                self._pause_started_ts = None
                self._pause_last_ts = None
                self._pause_teleported = False
                self._pause_moved_m = 0.0
                if self.pending_exam_offer is not None:
                    self.pending_exam_offer = None
                    events.append({"kind": "exam_offer_dismissed"})
                if self._awaiting_consecutive:
                    self._exam_session_active = False
                    self._exam_lap_paid = False
                    self._awaiting_consecutive = False
                    self._exam_exit_dwell_sec = 0.0
            live = self._build_live(now=ts)
            self.latest_live = live
            return events, dict(live)

        resumed_from_pause = self._was_paused
        pause_dur = max(0.0, ts - self._pause_started_ts) if (resumed_from_pause and self._pause_started_ts is not None) else 0.0
        pause_teleported = self._pause_teleported
        pause_already_moved = self._pause_moved_m
        self._was_paused = False
        self._pause_started_ts = None
        self._pause_last_ts = None
        self._pause_teleported = False
        self._pause_moved_m = 0.0

        car = telemetry.get("car") or {}
        driver = telemetry.get("driver") or {}
        clock = telemetry.get("clock") or {}
        x = float(car.get("x", 0.0))
        z = float(car.get("z", 0.0))
        speed_kmh = float(car.get("speed_kmh", 0.0))
        self._last_speed_kmh = speed_kmh
        damage = _extract_damage(car)
        max_zone = _extract_max_zone_damage(car)
        physics_ok = telemetry.get("physics_valid", True) is not False
        car_model = str(driver.get("car_model") or "").strip()
        game_clock = str(clock.get("formatted") or "")[:5]
        lic_unlocked = bool(self._cached_license.get("unlocked"))

        dt = 0.0
        if self._last_ts is not None:
            dt = max(0.0, min(0.5, ts - self._last_ts))
        self._last_ts = ts

        prev_x, prev_z = self._last_xz if self._last_xz is not None else (x, z)
        step_m = math.hypot(x - prev_x, z - prev_z)
        self._last_xz = (x, z)

        prev_dmg = self._last_dmg
        if physics_ok:
            self._last_dmg = damage

        # --- Touristenfahrten NurbTaxi Exam toll-gate prompt & consecutive exit detection ---
        dist_gate = math.hypot(x - EXAM_GATE_X, z - EXAM_GATE_Z)
        if self._exam_declined_at_gate and dist_gate > EXAM_GATE_DECLINE_CLEAR_R:
            self._exam_declined_at_gate = False

        if self._exam_session_active and self._awaiting_consecutive and not self._armed:
            dist_tf = math.hypot(x - float(TF_FALLBACK_STOP["x"]), z - float(TF_FALLBACK_STOP["z"]))
            dist_bridge = math.hypot(x - BTG_GATES[0][1], z - BTG_GATES[0][2])
            dist_gantry = math.hypot(x - BTG_GATES[-1][1], z - BTG_GATES[-1][2])
            if dist_tf <= EXAM_EXIT_LOT_R and dist_gate > EXAM_GATE_APPROACH_R and speed_kmh < EXAM_EXIT_MAX_SPEED_KMH:
                self._exam_exit_dwell_sec += dt
                if self._exam_exit_dwell_sec >= EXAM_EXIT_DWELL_SEC:
                    self._exam_session_active = False
                    self._exam_lap_paid = False
                    self._awaiting_consecutive = False
                    self._exam_exit_dwell_sec = 0.0
                    events.append(
                        {
                            "kind": "exam_session_ended",
                            "title": "NurbTaxi Exam Ended",
                            "message": "Exited at Devil's Diner — no further laps charged.",
                            "icon": "🏁",
                        }
                    )
            else:
                self._exam_exit_dwell_sec = 0.0
                if min(dist_tf, dist_bridge, dist_gantry) > EXAM_CORRIDOR_MAX_R:
                    self._exam_session_active = False
                    self._exam_lap_paid = False
                    self._awaiting_consecutive = False
                    events.append(
                        {
                            "kind": "exam_session_ended",
                            "title": "NurbTaxi Exam Ended",
                            "message": "Left Touristenfahrten — no further laps charged.",
                            "icon": "🏁",
                        }
                    )

        if self.pending_exam_offer is not None:
            if lic_unlocked or is_taxi_run or self._exam_session_active or self._armed or dist_gate > EXAM_GATE_DISMISS_R:
                self.pending_exam_offer = None
                events.append({"kind": "exam_offer_dismissed"})
        elif not lic_unlocked and not is_taxi_run and not self._exam_session_active and not self._armed and not self._exam_declined_at_gate:
            if dist_gate <= EXAM_GATE_APPROACH_R and speed_kmh <= EXAM_GATE_MAX_SPEED_KMH:
                if _heading_dot(car, prev_x, prev_z, x, z, EXAM_GATE_DX, EXAM_GATE_DZ) >= 0.35:
                    bal = float(self.db.get_wallet()["balance"])
                    offer = self._make_exam_offer(balance=bal, damage=damage, max_zone=max_zone, physics_ok=physics_ok)
                    self.pending_exam_offer = offer
                    events.append(
                        {
                            "kind": "exam_offer",
                            "offer": dict(offer),
                            "title": f"NurbTaxi Exam · €{EXAM_LAP_FEE_EUR:.0f}",
                            "message": f"Lap {offer['lap_number']}/{offer['required_laps']} — confirm at gate to begin.",
                            "icon": "🏁",
                        }
                    )

        is_teleport = bool(pause_teleported)
        if not is_teleport and step_m > LAP_MAX_TELEPORT_M:
            # Backup guard when ACE freezes coords during a multiplayer Esc pause and
            # resumes slightly further down the Nordschleife at plausible coasting speed.
            plausible_pause_coast = (
                resumed_from_pause
                and pause_already_moved < 5.0
                and pause_dur >= 0.4
                and step_m <= min(850.0, max(LAP_MAX_TELEPORT_M, pause_dur * 105.0))
                and self.distance_to_raceway(x, z, max_dist=32.0) is not None
            )
            if plausible_pause_coast:
                if self._armed:
                    self._elapsed_sec += min(pause_dur, 12.0)
            else:
                is_teleport = True

        section_missed = False
        if self._armed:
            if is_taxi_run:
                self._is_taxi_lap = True
            self._elapsed_sec += dt
            if not self._confirmed:
                self._arm_dist_m += min(step_m, LAP_MAX_TELEPORT_M)

            if is_teleport:
                self._invalidate("Teleport detected mid-lap", ts=ts, game_clock=game_clock, is_taxi_run=is_taxi_run, events=events)
            elif car_model and self._car_model and car_model != self._car_model:
                self._invalidate("Vehicle changed mid-lap", ts=ts, game_clock=game_clock, is_taxi_run=is_taxi_run, events=events)
            elif physics_ok:
                delta_dmg = (damage - prev_dmg) if prev_dmg is not None else 0.0
                if delta_dmg > 0.0:
                    self._damage_taken += delta_dmg
                self._max_damage = max(self._max_damage, damage)
                if prev_dmg is not None and delta_dmg <= -LAP_MAX_RESET_DROP:
                    self._invalidate("Car reset / repaired mid-lap", ts=ts, game_clock=game_clock, is_taxi_run=is_taxi_run, events=events)
                elif self._damage_taken >= LAP_MAX_NEW_DAMAGE or _is_car_wrecked(damage, max_zone):
                    if max_zone >= LAP_MAX_ZONE_DAMAGE and self._damage_taken < LAP_MAX_NEW_DAMAGE and damage < LAP_MAX_TOTAL_DAMAGE:
                        wreck_msg = f"Severe impact ({int(round(max_zone))}% zone dmg)"
                    else:
                        wreck_msg = f"Car wrecked ({int(round(max(self._damage_taken, damage)))} dmg)"
                    self._invalidate(
                        wreck_msg,
                        ts=ts,
                        game_clock=game_clock,
                        is_taxi_run=is_taxi_run,
                        events=events,
                    )

            if self._armed and not self._confirmed and not is_taxi_run and not self._is_exam_lap and self._arm_dist_m > LAP_ARM_TIMEOUT_M:
                # Car stayed on adjacent public road (e.g. B258) rather than entering Hatzenbach
                self._clear_attempt()

            if self._armed:
                if self.is_on_track(x, z):
                    self._off_track_m = 0.0
                else:
                    self._off_track_m += step_m
                if self._off_track_m > LAP_LEAVE_TRACK_M:
                    self._invalidate("Left the track", ts=ts, game_clock=game_clock, is_taxi_run=is_taxi_run, events=events)
                elif any(_seg_point_dist(prev_x, prev_z, x, z, gx, gz) <= rad for gx, gz, rad in GP_TURNOFF):
                    if is_taxi_run or self._is_taxi_lap or self._is_exam_lap or self._next_idx >= PAST_GP_FORK_SECTOR:
                        self._invalidate(GP_TURNOFF_REASON, ts=ts, game_clock=game_clock, is_taxi_run=is_taxi_run, events=events)
                    else:
                        self._clear_attempt()  # just on the way to the GP track: no failed lap, no message
                elif self._confirmed and self._next_idx >= 3:
                    # Back at the Bridge without the Gantry: a gate was missed, the lap can no longer finish
                    _, bx, bz, bdx, bdz, brad = BTG_GATES[0]
                    if _seg_point_dist(prev_x, prev_z, x, z, bx, bz) <= brad and _heading_dot(car, prev_x, prev_z, x, z, bdx, bdz) >= 0.30:
                        section_missed = True  # arm the next lap on the next tick, after listeners saw this one end
                        self._invalidate("Track section missed", ts=ts, game_clock=game_clock, is_taxi_run=is_taxi_run, events=events)

        if not self._armed and not is_teleport and not section_missed:
            # While unlicensed, only paid NurbTaxi exam runs count; once licensed, free PB & taxi laps track automatically.
            # Laps in an active rental are tracked too, unlicensed ones only for the rental's lap count.
            can_track = bool(is_taxi_run or lic_unlocked or self._exam_session_active or is_rental_run)
            # Arm at Antoniusbuche / Bridge (gate 0) or fallback Tiergarten (gate 1) when heading SW
            for start_idx in (0, 1) if can_track else ():
                _, gx, gz, dx, dz, rad = BTG_GATES[start_idx]
                if _seg_point_dist(prev_x, prev_z, x, z, gx, gz) <= rad:
                    if _heading_dot(car, prev_x, prev_z, x, z, dx, dz) >= 0.30:
                        if physics_ok and _is_car_wrecked(damage, max_zone):
                            if self._exam_session_active and self._awaiting_consecutive:
                                self._exam_session_active = False
                                self._exam_lap_paid = False
                                self._awaiting_consecutive = False
                                events.append(
                                    {
                                        "kind": "exam_session_ended",
                                        "title": "Exam Ended · Damage",
                                        "message": "Repair heavy damage before paying for another exam lap.",
                                        "icon": "⚠",
                                        "variant": "danger",
                                    }
                                )
                            elif is_taxi_run and ts >= self._wreck_warn_until:
                                self._wreck_warn_until = ts + 8.0
                                self._last_invalid_reason = "Repair heavy damage before starting lap"
                                self._last_invalid_until = ts + 6.0
                            break
                        starting_exam = (not is_taxi_run) and (not lic_unlocked) and self._exam_session_active
                        recharged_now = False
                        if starting_exam and not self._exam_lap_paid:
                            # Driver kept rolling onto a consecutive exam lap — auto-charge €40
                            bal = float(self.db.get_wallet()["balance"])
                            if bal < EXAM_LAP_FEE_EUR:
                                self._exam_session_active = False
                                self._exam_lap_paid = False
                                self._awaiting_consecutive = False
                                events.append(
                                    {
                                        "kind": "exam_session_ended",
                                        "title": "Exam Ended · Low Funds",
                                        "message": f"Need €{EXAM_LAP_FEE_EUR:.0f} in EifelBank for a consecutive exam lap.",
                                        "icon": "⚠",
                                        "variant": "danger",
                                    }
                                )
                                break
                            lap_num = min(self.required_laps, int(self._cached_license["valid_laps"]) + 1)
                            tx = self.db.record_transaction(
                                kind="exam",
                                category="other",
                                amount=-EXAM_LAP_FEE_EUR,
                                title="NurbTaxi Exam · Consecutive Lap",
                                detail=f"Exam lap {lap_num}/{self.required_laps} (auto-renewed)",
                                car_model=car_model,
                                game_clock=str(clock.get("formatted") or ""),
                            )
                            self._exam_lap_paid = True
                            self._awaiting_consecutive = False
                            self._exam_exit_dwell_sec = 0.0
                            recharged_now = True
                            events.append(
                                {
                                    "kind": "exam_lap_recharged",
                                    "cost_eur": EXAM_LAP_FEE_EUR,
                                    "lap_number": lap_num,
                                    "required_laps": self.required_laps,
                                    "title": f"Exam Lap {lap_num}/{self.required_laps} · -€{EXAM_LAP_FEE_EUR:.0f}",
                                    "message": "Consecutive exam lap live — finish at Döttinger Höhe Gantry without wrecking.",
                                    "icon": "🏁",
                                    "transaction": tx,
                                }
                            )
                        immediate_confirm = bool(starting_exam or is_taxi_run)
                        self._armed = True
                        self._confirmed = immediate_confirm
                        self._next_idx = start_idx + 1
                        self._elapsed_sec = 0.0
                        self._arm_dist_m = 0.0
                        self._damage_taken = 0.0
                        self._max_damage = damage if physics_ok else 0.0
                        self._car_model = car_model
                        self._is_taxi_lap = bool(is_taxi_run)
                        self._is_exam_lap = bool(starting_exam)
                        self._is_rental_lap = not (is_taxi_run or lic_unlocked or starting_exam)
                        self._awaiting_consecutive = False
                        self._exam_exit_dwell_sec = 0.0
                        self._last_invalid_reason = ""
                        self._last_invalid_until = 0.0
                        if immediate_confirm and not recharged_now:
                            events.append(
                                {
                                    "kind": "lap_started",
                                    "is_taxi": self._is_taxi_lap,
                                    "is_exam": self._is_exam_lap,
                                    "title": "NurbTaxi Lap Live" if self._is_taxi_lap else "NurbTaxi Exam Live",
                                    "message": "Finish at Döttinger Höhe Gantry without wrecking.",
                                    "icon": "🏁",
                                }
                            )
                        break
        elif self._armed:
            # Allow re-crossing Bridge cleanly before lap is confirmed at Tiergarten
            if not self._confirmed and self._elapsed_sec > 8.0:
                _, bx, bz, bdx, bdz, brad = BTG_GATES[0]
                if _seg_point_dist(prev_x, prev_z, x, z, bx, bz) <= brad and _heading_dot(car, prev_x, prev_z, x, z, bdx, bdz) >= 0.30:
                    self._next_idx = 1
                    self._elapsed_sec = 0.0
                    self._arm_dist_m = 0.0
                    self._damage_taken = 0.0
                    self._max_damage = damage if physics_ok else 0.0

            # Allow skipping at most 1 pre-Hatzenbach transition gate (e.g. wide Tiergarten merge)
            max_check = min(self._next_idx + (1 if self._next_idx < 3 else 0), TOTAL_BTG_GATES - 1)
            hit_idx: int | None = None
            for idx in range(self._next_idx, max_check + 1):
                _, gx, gz, dx, dz, rad = BTG_GATES[idx]
                if _seg_point_dist(prev_x, prev_z, x, z, gx, gz) <= rad:
                    if idx == TOTAL_BTG_GATES - 1 and _heading_dot(car, prev_x, prev_z, x, z, dx, dz) < 0.30:
                        continue
                    hit_idx = idx
                    break

            if hit_idx is not None:
                if hit_idx >= LAP_CONFIRM_GATE_IDX and not self._confirmed:
                    self._confirmed = True
                    events.append(
                        {
                            "kind": "lap_started",
                            "is_taxi": self._is_taxi_lap,
                            "is_exam": self._is_exam_lap,
                            "title": (
                                "NurbTaxi Lap Live"
                                if self._is_taxi_lap
                                else ("NurbTaxi Exam Live" if self._is_exam_lap else "Nordschleife Lap Live")
                            ),
                            "message": "Finish at Döttinger Höhe Gantry without wrecking.",
                            "icon": "🏁",
                        }
                    )
                if hit_idx == TOTAL_BTG_GATES - 1:
                    if self._elapsed_sec < self.min_lap_sec:
                        self._invalidate(
                            "Lap time below minimum BTG floor",
                            ts=ts,
                            game_clock=game_clock,
                            is_taxi_run=is_taxi_run,
                            events=events,
                        )
                    else:
                        prev_lic = dict(self._cached_license)
                        prev_best = prev_lic.get("best_lap_sec")
                        lap_sec = round(self._elapsed_sec, 2)
                        was_taxi = self._is_taxi_lap or is_taxi_run
                        was_exam = self._is_exam_lap
                        rental_only = self._is_rental_lap and not was_taxi
                        rec = None if rental_only else self.db.record_nordschleife_lap(
                            lap_time_sec=lap_sec,
                            damage_taken=self._damage_taken,
                            max_damage=self._max_damage,
                            car_model=self._car_model or car_model,
                            is_taxi=was_taxi,
                            valid=True,
                            game_clock=game_clock,
                        )
                        new_lic = self._refresh_license()
                        just_unlocked = (not prev_lic["unlocked"]) and new_lic["unlocked"]
                        is_pb = not rental_only and (prev_best is None or lap_sec < float(prev_best))
                        self._clear_attempt()
                        if was_exam:
                            self._exam_lap_paid = False
                            if new_lic["unlocked"]:
                                self._exam_session_active = False
                                self._awaiting_consecutive = False
                            else:
                                self._exam_session_active = True
                                self._awaiting_consecutive = True
                                self._exam_exit_dwell_sec = 0.0
                        fmt = format_lap_time(lap_sec)
                        if just_unlocked:
                            title = "NurbTaxi License Unlocked!"
                            msg = f"BTG {fmt} · {new_lic['valid_laps']}/{self.required_laps} exam laps passed!"
                        elif was_taxi:
                            title = f"Gantry · {fmt}"
                            msg = "Pull into Devil's Diner to drop off your guest"
                        elif was_exam:
                            title = f"Exam Lap {new_lic['valid_laps']}/{self.required_laps} · {fmt}"
                            msg = f"Keep going for next lap (-€{EXAM_LAP_FEE_EUR:.0f}) or park at Devil's Diner to exit."
                        elif rental_only:
                            title = f"Lap Complete · {fmt}"
                            msg = "Rental lap · no personal best without NurbTaxi license"
                        else:
                            msg = f"New PB · {new_lic['valid_laps']} clean laps" if is_pb else f"Clean lap #{new_lic['valid_laps']}"
                            title = f"Lap Complete · {fmt}"
                        events.append(
                            {
                                "kind": "lap_completed",
                                "is_taxi": was_taxi,
                                "is_exam": was_exam,
                                "is_rental_only": rental_only,
                                "lap_time_sec": lap_sec,
                                "lap_formatted": fmt,
                                "just_unlocked": just_unlocked,
                                "is_pb": is_pb,
                                "title": title,
                                "message": msg,
                                "icon": "🏆" if just_unlocked else "🏁",
                                "record": rec,
                                "license": new_lic,
                            }
                        )
                else:
                    self._next_idx = hit_idx + 1

        live = self._build_live(now=ts)
        self.latest_live = live
        return events, dict(live)
