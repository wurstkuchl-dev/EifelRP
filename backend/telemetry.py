"""
EifelRP — Read-Only Assetto Corsa EVO 0.10 Shared-Memory Telemetry Bridge
===========================================================================
Uses Win32 OpenFileMappingW / MapViewOfFile / VirtualQuery (FILE_MAP_READ only).
Zero DLL injection, zero memory writes, zero external dependencies.

All byte offsets below were empirically verified in Phase 0 against live
Assetto Corsa EVO 0.10.0 Eifel Free Roam snapshots:
  - Local\\acevo_pmf_physics  (4096 B region, 800 B Kunos SPageFilePhysics)
  - Local\\acevo_pmf_graphics (8192 B region, 3956 B EVO graphics layout)
  - Local\\acevo_pmf_static   (4096 B region, 177 B compact ASCII layout)

Important ACE 0.10 quirk handled automatically:
  When the game is paused (graphics.status == 3), ACE zeros out the physics
  buffer except packetId while keeping graphics populated. This reader falls
  back to graphics values and preserves last valid heading while paused so
  downstream widgets never see fake 0 L fuel or (0, 0, 0) teleports.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import math
import struct
import sys
import time
from typing import Any

FILE_MAP_READ = 0x0004
MAX_READ_BYTES = 16384

CAR_LIST_OFFSET = 3124  # graphics: x, y, z of every car on the server
CAR_SLOTS = 60
TYRE_CONTACT_OFFSET = 420  # physics: x, y, z of the four contact points of the player's car

STATUS_LABELS = {
    0: "OFF",
    1: "REPLAY",
    2: "LIVE",
    3: "PAUSE",
}


class _MemoryBasicInformation(ctypes.Structure):
    _fields_ = [
        ("BaseAddress", ctypes.c_void_p),
        ("AllocationBase", ctypes.c_void_p),
        ("AllocationProtect", wintypes.DWORD),
        ("PartitionId", wintypes.WORD),
        ("RegionSize", ctypes.c_size_t),
        ("State", wintypes.DWORD),
        ("Protect", wintypes.DWORD),
        ("Type", wintypes.DWORD),
    ]


if sys.platform == "win32":
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.OpenFileMappingW.restype = wintypes.HANDLE
    _kernel32.MapViewOfFile.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.c_size_t,
    ]
    _kernel32.MapViewOfFile.restype = ctypes.c_void_p
    _kernel32.VirtualQuery.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(_MemoryBasicInformation),
        ctypes.c_size_t,
    ]
    _kernel32.VirtualQuery.restype = ctypes.c_size_t
    _kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
    _kernel32.UnmapViewOfFile.restype = wintypes.BOOL
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
else:
    _kernel32 = None


def _safe_float(val: float, default: float = 0.0) -> float:
    if math.isnan(val) or math.isinf(val):
        return default
    return float(val)


def _read_f32(buf: bytes, offset: int, default: float = 0.0) -> float:
    if offset + 4 > len(buf):
        return default
    return _safe_float(struct.unpack_from("<f", buf, offset)[0], default)


def _read_i32(buf: bytes, offset: int, default: int = 0) -> int:
    if offset + 4 > len(buf):
        return default
    return int(struct.unpack_from("<i", buf, offset)[0])


def _read_xyz(buf: bytes, off: int) -> tuple[float, float, float] | None:
    """A position on the map, None if the place is empty or holds something else."""
    if len(buf) < off + 12:
        return None
    x, y, z = struct.unpack_from("<3f", buf, off)
    if not (math.isfinite(x) and math.isfinite(y) and math.isfinite(z)) or max(abs(x), abs(y), abs(z)) > 1e5:
        return None
    return (x, y, z) if abs(x) > 1e-2 or abs(z) > 1e-2 else None


def _read_ascii(buf: bytes, offset: int, max_len: int) -> str:
    if offset >= len(buf):
        return ""
    chunk = buf[offset : min(len(buf), offset + max_len)]
    nul = chunk.find(b"\x00")
    if nul != -1:
        chunk = chunk[:nul]
    return chunk.decode("utf-8", errors="replace").strip()


def gear_to_label(gear: int) -> str:
    if gear == 0:
        return "R"
    if gear == 1:
        return "N"
    if 2 <= gear <= 12:
        return str(gear - 1)
    return "?"


def is_eifel_free_roam(telemetry: dict[str, Any] | None) -> bool:
    """Return True only during an active/paused Eifel Free Roam session.

    Excludes disconnected/stale memory, status OFF (0, main menu / loading),
    REPLAY (1), empty car model or unspawned (0, 0) coordinates, and any
    non-Free-Roam game mode (Practice, Race, Hotlap, Driving Academy, etc.).
    """
    if not telemetry or not telemetry.get("connected") or not telemetry.get("live"):
        return False
    if int(telemetry.get("status_code", 0)) not in (2, 3):
        return False
    game = telemetry.get("game") or {}
    mode_norm = (
        str(game.get("mode") or "")
        .strip()
        .lower()
        .replace("_", "")
        .replace("-", "")
        .replace(" ", "")
    )
    track_norm = str(game.get("track") or "").strip().lower()
    cfg_norm = str(game.get("track_config") or "").strip().lower()
    if "freeroam" not in mode_norm:
        return False
    if "eifel" not in track_norm and "freeroam" not in cfg_norm:
        return False
    driver = telemetry.get("driver") or {}
    if not str(driver.get("car_model") or "").strip():
        return False
    car = telemetry.get("car") or {}
    x = float(car.get("x", 0.0))
    z = float(car.get("z", 0.0))
    return abs(x) > 1e-2 or abs(z) > 1e-2


class _Win32MapChannel:
    """Strictly read-only handle to a named Windows shared-memory mapping."""

    def __init__(self, map_name: str, min_size: int) -> None:
        self.map_name = map_name
        self.min_size = min_size
        self.handle: int | None = None
        self.view_addr: int | None = None
        self.region_size: int = 0
        self.last_attempt: float = 0.0
        self.last_reopen: float = 0.0
        self.last_pkt: int | None = None
        self.last_pkt_ts: float = 0.0

    @property
    def connected(self) -> bool:
        return self.handle is not None and self.view_addr is not None

    def close(self) -> None:
        if _kernel32 is None:
            return
        if self.view_addr is not None:
            _kernel32.UnmapViewOfFile(self.view_addr)
            self.view_addr = None
        if self.handle is not None:
            _kernel32.CloseHandle(self.handle)
            self.handle = None
        self.region_size = 0

    def try_connect(self, now: float, retry_interval: float = 1.0) -> bool:
        if _kernel32 is None:
            return False
        if self.connected:
            return True
        if now - self.last_attempt < retry_interval:
            return False
        self.last_attempt = now

        handle = _kernel32.OpenFileMappingW(FILE_MAP_READ, False, self.map_name)
        if not handle:
            return False

        view_addr = _kernel32.MapViewOfFile(handle, FILE_MAP_READ, 0, 0, 0)
        if not view_addr:
            _kernel32.CloseHandle(handle)
            return False

        mbi = _MemoryBasicInformation()
        ok = _kernel32.VirtualQuery(view_addr, ctypes.byref(mbi), ctypes.sizeof(mbi))
        size = int(mbi.RegionSize) if ok and mbi.RegionSize > 0 else self.min_size

        self.handle = handle
        self.view_addr = view_addr
        self.region_size = min(size, MAX_READ_BYTES)
        self.last_reopen = now
        return True

    def read_bytes(self, now: float, has_packet_id: bool = True) -> tuple[bytes, bool]:
        if not self.connected:
            self.try_connect(now)
        if not self.connected:
            return b"", False

        try:
            raw = ctypes.string_at(self.view_addr, self.region_size)
        except OSError:
            self.close()
            return b"", False

        live = False
        if has_packet_id and len(raw) >= 4:
            pkt = struct.unpack_from("<i", raw, 0)[0]
            if self.last_pkt is None or pkt != self.last_pkt:
                self.last_pkt = pkt
                self.last_pkt_ts = now
            live = (now - self.last_pkt_ts) < 2.5
            # Periodically release & re-probe if stale so we don't pin dead handles
            if not live and (now - self.last_reopen) > 4.0:
                self.close()
                self.try_connect(now, retry_interval=0.0)
        else:
            live = any(b != 0 for b in raw[:256])

        return raw, live


class ACEvoTelemetryReader:
    """
    Live read-only telemetry reader for Assetto Corsa EVO 0.10.
    Produces normalized JSON-friendly dicts ready for WebSocket streaming
    and downstream Phase 2–4 plugins.
    """

    def __init__(self) -> None:
        self._physics = _Win32MapChannel("Local\\acevo_pmf_physics", 800)
        self._graphics = _Win32MapChannel("Local\\acevo_pmf_graphics", 4096)
        self._static = _Win32MapChannel("Local\\acevo_pmf_static", 256)

        # Preserve last known live values while paused (when ACE zeros physics)
        self._last_heading: float = 0.0
        self._last_pitch: float = 0.0
        self._last_roll: float = 0.0
        self._last_damage: list[float] = [0.0, 0.0, 0.0, 0.0, 0.0]
        self._last_physics_pkt: int | None = None
        self._last_physics_adv_ts: float = 0.0
        self._own_xyz: tuple[float, float, float] | None = None
        self._own_slot: int = 0

    def close(self) -> None:
        self._physics.close()
        self._graphics.close()
        self._static.close()

    def _own_position(
        self, g_raw: bytes, p_raw: bytes, status_code: int, physics_valid: bool
    ) -> tuple[float, float, float]:
        """
        Position of the player's car. Graphics hold a list of all cars on the server, and online the player can
        be anywhere in it. Physics belong to the player's car only and know where its tyres touch the road, so
        the entry next to them is the right one. Physics are empty while paused, then the last position decides.
        """
        cars: dict[int, tuple[float, float, float]] = {}
        for i in range(CAR_SLOTS):
            pos = _read_xyz(g_raw, CAR_LIST_OFFSET + i * 12)
            if pos is not None:
                cars[i] = pos
        if status_code not in (2, 3) or not cars:
            self._own_xyz = None
            return _read_xyz(g_raw, CAR_LIST_OFFSET) or (0.0, 0.0, 0.0)

        tyres = [p for i in range(4) if (p := _read_xyz(p_raw, TYRE_CONTACT_OFFSET + i * 12))] if physics_valid else []
        if tyres:
            near = (
                sum(p[0] for p in tyres) / len(tyres),
                sum(p[1] for p in tyres) / len(tyres),
                sum(p[2] for p in tyres) / len(tyres),
            )
            reach = 25.0  # physics and graphics are not written at the same moment
        elif self._own_xyz is not None:
            near, reach = self._own_xyz, 10.0
        elif len(cars) == 1:
            near, reach = next(iter(cars.values())), 1.0
        else:
            return 0.0, 0.0, 0.0  # started while paused online: nobody knows yet, counts as not on the road

        def gap(i: int) -> float:
            return math.hypot(cars[i][0] - near[0], cars[i][2] - near[2])

        slot = min(cars, key=gap)
        if self._own_slot in cars and gap(self._own_slot) <= gap(slot) + 3.0:
            slot = self._own_slot  # side by side with another car
        if gap(slot) <= reach:
            self._own_slot, self._own_xyz = slot, cars[slot]
        else:
            self._own_xyz = near
        return self._own_xyz

    def read(self) -> dict[str, Any]:
        now = time.monotonic()
        p_raw, p_live = self._physics.read_bytes(now, has_packet_id=True)
        g_raw, g_live = self._graphics.read_bytes(now, has_packet_id=True)
        s_raw, _s_live = self._static.read_bytes(now, has_packet_id=False)

        connected = bool(g_raw or p_raw)
        if not connected:
            return {
                "timestamp": time.time(),
                "connected": False,
                "live": False,
                "status_code": 0,
                "status": "OFF",
                "game": {},
                "driver": {},
                "car": {},
                "clock": {},
                "packets": {"physics": None, "graphics": None},
            }

        # --- Static (Local\acevo_pmf_static, compact ASCII) ---
        game = {
            "sm_version": _read_ascii(s_raw, 0, 15),
            "ac_version": _read_ascii(s_raw, 15, 15),
            "mode_id": _read_i32(s_raw, 32, 0),
            "mode": _read_ascii(s_raw, 36, 48),
            "country": _read_ascii(s_raw, 92, 16),
            "track": _read_ascii(s_raw, 136, 33),
            "track_config": _read_ascii(s_raw, 169, 33),
        }

        # --- Graphics (Local\acevo_pmf_graphics, verified EVO offsets) ---
        g_pkt = _read_i32(g_raw, 0, 0) if g_raw else None
        status_code = _read_i32(g_raw, 4, 0) if g_raw else 0
        status_label = STATUS_LABELS.get(status_code, f"UNKNOWN({status_code})")

        g_rpms = _read_i32(g_raw, 40, 0)
        g_gear = _read_i32(g_raw, 68, 1)
        handbrake = _read_f32(g_raw, 84, 0.0)
        g_steer = _read_f32(g_raw, 92, 0.0)
        distance_km = _read_f32(g_raw, 160, 0.0)
        session_sec = _read_i32(g_raw, 168, 0)
        clock_h = _read_i32(g_raw, 172, 0)
        clock_m = _read_i32(g_raw, 176, 0)
        clock_s = _read_i32(g_raw, 180, 0)
        g_fuel = _read_f32(g_raw, 196, 0.0)
        g_fuel_pct = _read_f32(g_raw, 200, 0.0)
        max_fuel = _read_f32(g_raw, 3928, 0.0)
        drive_mode = _read_ascii(g_raw, 2422, 32)
        driver_first = _read_ascii(g_raw, 3020, 33)
        driver_last = _read_ascii(g_raw, 3053, 33)
        car_model = _read_ascii(g_raw, 3086, 33)

        # --- Physics (Local\acevo_pmf_physics, 800 B Kunos SPageFilePhysics) ---
        p_pkt = _read_i32(p_raw, 0, 0) if p_raw else None
        if p_pkt is not None and p_pkt != self._last_physics_pkt:
            if self._last_physics_pkt is not None:
                self._last_physics_adv_ts = now
            self._last_physics_pkt = p_pkt
        p_active = p_live and (now - self._last_physics_adv_ts) < 0.35

        # Guard against ACE zeroing or freezing physics during PAUSE / Esc menu
        physics_valid = bool(p_raw) and (status_code == 2) and p_active and (
            _read_i32(p_raw, 20, 0) > 0
            or _read_f32(p_raw, 12, 0.0) > 0.0
            or _read_i32(p_raw, 772, 0) != 0
        )

        gx, gy, gz = self._own_position(g_raw, p_raw, status_code, physics_valid)

        if physics_valid:
            gas = _read_f32(p_raw, 4, 0.0)
            brake = _read_f32(p_raw, 8, 0.0)
            fuel = _read_f32(p_raw, 12, g_fuel)
            gear = _read_i32(p_raw, 16, g_gear)
            rpms = _read_i32(p_raw, 20, g_rpms)
            steer_angle = _read_f32(p_raw, 24, g_steer)
            speed_kmh = _read_f32(p_raw, 28, 0.0)
            velocity = [
                round(_read_f32(p_raw, 32), 3),
                round(_read_f32(p_raw, 36), 3),
                round(_read_f32(p_raw, 40), 3),
            ]
            acc_g = [
                round(_read_f32(p_raw, 44), 3),
                round(_read_f32(p_raw, 48), 3),
                round(_read_f32(p_raw, 52), 3),
            ]
            heading = _read_f32(p_raw, 208, self._last_heading)
            pitch = _read_f32(p_raw, 212, self._last_pitch)
            roll = _read_f32(p_raw, 216, self._last_roll)
            car_damage = [round(_read_f32(p_raw, 224 + i * 4), 2) for i in range(5)]
            clutch = _read_f32(p_raw, 364, 0.0)
            max_rpm = _read_i32(p_raw, 588, 0)
            ignition_on = bool(_read_i32(p_raw, 772, 0))
            engine_running = bool(_read_i32(p_raw, 780, 0))

            self._last_heading = heading
            self._last_pitch = pitch
            self._last_roll = roll
            self._last_damage = car_damage
        else:
            gas = 0.0
            brake = 0.0
            fuel = g_fuel
            gear = g_gear
            rpms = g_rpms
            steer_angle = g_steer
            speed_kmh = 0.0
            velocity = [0.0, 0.0, 0.0]
            acc_g = [0.0, 0.0, 0.0]
            heading = self._last_heading
            pitch = self._last_pitch
            roll = self._last_roll
            car_damage = list(self._last_damage)
            clutch = 0.0
            max_rpm = 0
            ignition_on = False
            engine_running = False

        fuel_pct = (
            g_fuel_pct
            if g_fuel_pct > 0.0
            else (fuel / max_fuel if max_fuel > 0.0 else 0.0)
        )

        return {
            "timestamp": time.time(),
            "connected": True,
            "live": bool(g_live or p_live),
            "physics_valid": bool(physics_valid),
            "status_code": status_code,
            "status": status_label,
            "game": game,
            "driver": {
                "first_name": driver_first,
                "last_name": driver_last,
                "car_model": car_model,
                "drive_mode": drive_mode,
            },
            "car": {
                "x": round(gx, 3),
                "y": round(gy, 3),
                "z": round(gz, 3),
                "heading": round(heading, 5),
                "pitch": round(pitch, 5),
                "roll": round(roll, 5),
                "speed_kmh": round(speed_kmh, 2),
                "rpms": int(rpms),
                "max_rpm": int(max_rpm),
                "gear": int(gear),
                "gear_label": gear_to_label(int(gear)),
                "gas": round(gas, 3),
                "brake": round(brake, 3),
                "clutch": round(clutch, 3),
                "handbrake": round(handbrake, 3),
                "steer_angle": round(steer_angle, 4),
                "fuel": round(fuel, 3),
                "fuel_pct": round(fuel_pct, 4),
                "max_fuel": round(max_fuel, 2),
                "distance_km": round(distance_km, 3),
                "acc_g": acc_g,
                "velocity": velocity,
                "car_damage": car_damage,
                "ignition_on": ignition_on,
                "engine_running": engine_running,
            },
            "clock": {
                "session_sec": session_sec,
                "hour": clock_h,
                "minute": clock_m,
                "second": clock_s,
                "formatted": f"{clock_h:02d}:{clock_m:02d}:{clock_s:02d}",
            },
            "packets": {
                "physics": p_pkt,
                "graphics": g_pkt,
            },
        }


class DemoTelemetryReader:
    """
    Synthetic Eifel driving simulator (--demo flag only) so the radar & POI UI
    can be tested even when Assetto Corsa EVO is closed.
    """

    def __init__(self) -> None:
        self._t0 = time.monotonic()
        self._pkt = 0

    def close(self) -> None:
        pass

    def read(self) -> dict[str, Any]:
        t = time.monotonic() - self._t0
        self._pkt += 1
        # Smooth figure-eight loop centered near the user's Phase 0 Eifel coordinates
        cx, cz = 2950.0, 5480.0
        rx, rz = 220.0, 340.0
        omega = 0.08
        x = cx + rx * math.sin(omega * t)
        z = cz + rz * math.sin(omega * t) * math.cos(omega * t)
        vx = rx * omega * math.cos(omega * t)
        vz = rz * omega * math.cos(2.0 * omega * t)
        speed_ms = math.hypot(vx, vz)
        speed_kmh = speed_ms * 3.6
        # Match verified ACE forward vector (-sin h, +cos h)
        heading = math.atan2(-vx, vz)
        y = 605.0 + 18.0 * math.sin(omega * t * 1.5)
        fuel = max(5.0, 42.0 - t * 0.008)

        return {
            "timestamp": time.time(),
            "connected": True,
            "live": True,
            "status_code": 2,
            "status": "LIVE",
            "game": {
                "sm_version": "1.0-demo",
                "ac_version": "0.10.0",
                "mode_id": 3,
                "mode": "Free Roam (DEMO)",
                "country": "DEU",
                "track": "Eifel",
                "track_config": "Freeroam",
            },
            "driver": {
                "first_name": "Demo",
                "last_name": "Driver",
                "car_model": "Lamborghini Temerario",
                "drive_mode": "CORSA",
            },
            "car": {
                "x": round(x, 3),
                "y": round(y, 3),
                "z": round(z, 3),
                "heading": round(heading, 5),
                "pitch": 0.0,
                "roll": 0.0,
                "speed_kmh": round(speed_kmh, 2),
                "rpms": int(2800 + (speed_kmh / 180.0) * 5200),
                "max_rpm": 10000,
                "gear": 3 if speed_kmh > 55 else 2,
                "gear_label": "2" if speed_kmh > 55 else "1",
                "gas": 0.62,
                "brake": 0.0,
                "clutch": 0.0,
                "handbrake": 0.0,
                "steer_angle": round(0.15 * math.cos(omega * t), 4),
                "fuel": round(fuel, 3),
                "fuel_pct": round(fuel / 68.0, 4),
                "max_fuel": 68.0,
                "distance_km": round(5.0 + (speed_kmh / 3600.0) * t, 3),
                "acc_g": [0.12, 0.01, 0.18],
                "velocity": [round(vx, 3), 0.0, round(vz, 3)],
                "car_damage": [0.0, 0.0, 0.0, 0.0, 0.0],
                "ignition_on": True,
                "engine_running": True,
            },
            "clock": {
                "session_sec": int(t),
                "hour": 15,
                "minute": 10 + (int(t) // 60) % 50,
                "second": int(t) % 60,
                "formatted": f"15:{10 + (int(t) // 60) % 50:02d}:{int(t) % 60:02d}",
            },
            "packets": {"physics": self._pkt, "graphics": self._pkt},
        }
