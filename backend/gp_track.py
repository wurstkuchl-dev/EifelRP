"""
EifelRP Career Edition — GP track laps in a rental car (not part of upstream EifelRP)
=====================================================================================
Counts laps of the GP circuit for EifelRentals. Only an active rental is tracked: your own cars get no
GP lap. Nothing is stored here and nothing goes into nordschleife_laps, so personal bests, the rival,
quests and the NurbTaxi license stay Nordschleife only. The times are for display.

Rules, close to the Nordschleife ones:
  - A lap starts at the start/finish line and is confirmed (= billed) at the first gate behind it. Driving
    out of the pit garage, which lies behind the line, starts a lap at the first gate, without a time.
  - Every gate has to be passed in order and in driving direction, otherwise the lap does not count.
  - Teleport, car change or 300 m away from the GP track end the lap.
  - A complete lap that turns into the paddock just before the line counts too, but has no time.
"""

from __future__ import annotations

import math
import time
from typing import Any, Callable

from backend.nordschleife import (
    GP_GATES,
    LAP_LEAVE_TRACK_M,
    LAP_MAX_TELEPORT_M,
    _heading_dot,
    _seg_point_dist,
    format_lap_time,
)
from backend.telemetry import is_eifel_free_roam

GP_MIN_LAP_SEC = 60.0  # 5.06 km at 300 km/h on average, the same yardstick as the 240 s of the Nordschleife
GP_GATE_MIN_DOT = 0.30

# Rental sites at the GP track, from the live drive on 2026-12-23: the historic paddock (POI "Historisches
# Fahrerlager") and the garages along the pit lane. The pit garage zone is a strip around the garage side of
# the pit lane, so that the start/finish straight next to it (21 m) stays outside.
PADDOCK_X = 2908.0
PADDOCK_Z = 5925.0
PADDOCK_RADIUS_M = 65.0  # the racing line of the last corner passes 77 m away
PIT_GARAGE_X = 2460.0
PIT_GARAGE_Z = 6255.0
_PIT_STRIP = (2502.0, 6212.0, 2418.0, 6298.0)
PIT_STRIP_HALF_WIDTH_M = 14.0


def is_at_paddock(x: float, z: float) -> bool:
    return math.hypot(x - PADDOCK_X, z - PADDOCK_Z) <= PADDOCK_RADIUS_M


def is_at_pit_garage(x: float, z: float) -> bool:
    return _seg_point_dist(*_PIT_STRIP, x, z) <= PIT_STRIP_HALF_WIDTH_M


class GpLapTracker:
    """Sequential gate tracker for the GP track, fed with every telemetry frame."""

    def __init__(
        self,
        *,
        is_on_gp_fn: Callable[[float, float], bool],
        min_lap_sec: float = GP_MIN_LAP_SEC,
    ) -> None:
        self._is_on_gp_fn = is_on_gp_fn
        self.min_lap_sec = float(min_lap_sec)
        self.reset()

    def reset(self) -> None:
        self._clear_attempt()
        self._pit_start = False
        self._last_ts: float | None = None
        self._last_xz: tuple[float, float] | None = None
        self._pause_since: float | None = None

    def drop_attempt(self) -> None:
        """Forget the running lap, the next one starts at the line."""
        self._clear_attempt()

    def _clear_attempt(self) -> None:
        self.armed = False
        self.confirmed = False
        self._timed = True
        self._missed = False
        self._next_idx = 0
        self._elapsed_sec = 0.0
        self._off_track_m = 0.0
        self._left_line = False
        self._car_model = ""

    def _arm(self, idx: int, car_model: str) -> None:
        self._clear_attempt()
        self.armed = True
        self._next_idx = idx + 1
        self._timed = idx == 0
        self._left_line = idx > 0
        self._car_model = car_model
        self._pit_start = False

    def _end(self, reason: str) -> list[dict[str, Any]]:
        """Drop the attempt. Only a confirmed lap was billed and needs a message."""
        was_confirmed = self.confirmed
        self._clear_attempt()
        return [{"kind": "gp_lap_invalidated", "reason": reason}] if was_confirmed else []

    def _complete(self, *, timed: bool) -> list[dict[str, Any]]:
        lap_sec = round(self._elapsed_sec, 2) if timed and self._timed else 0.0
        self._clear_attempt()
        return [{"kind": "gp_lap_completed", "lap_time_sec": lap_sec, "lap_formatted": format_lap_time(lap_sec)}]

    def update(self, frame: dict[str, Any], *, is_rental_run: bool, now: float | None = None) -> list[dict[str, Any]]:
        ts = time.monotonic() if now is None else float(now)
        status_code = int(frame.get("status_code", 0))
        if not is_eifel_free_roam(frame) or status_code not in (2, 3):
            self._last_ts = None
            return []
        car = frame.get("car") or {}
        x, z = float(car.get("x", 0.0)), float(car.get("z", 0.0))
        if abs(x) <= 1e-2 and abs(z) <= 1e-2:
            return []
        prev_x, prev_z = self._last_xz if self._last_xz is not None else (x, z)
        step_m = math.hypot(x - prev_x, z - prev_z)
        dt = max(0.0, min(0.5, ts - self._last_ts)) if self._last_ts is not None else 0.0
        self._last_ts = ts
        self._last_xz = (x, z)

        teleport = step_m > LAP_MAX_TELEPORT_M
        if status_code == 3:
            # In multiplayer the car can keep rolling behind the Esc menu. Standing still stops the clock.
            if self._pause_since is None:
                self._pause_since = ts
            if step_m <= 0.25:
                return []
        elif self._pause_since is not None:
            # ACE can also freeze the position during the pause and resume further down the track
            pause = max(0.0, ts - self._pause_since)
            self._pause_since = None
            if teleport and step_m <= min(850.0, pause * 105.0) and self._is_on_gp_fn(x, z):
                teleport = False
                self._elapsed_sec += min(pause, 12.0)

        car_model = str((frame.get("driver") or {}).get("car_model") or "").strip()
        if self.armed and car_model and self._car_model and car_model != self._car_model:
            return self._end("Vehicle changed mid-lap")
        if not is_rental_run:
            if car_model:  # an empty name is a gap in the telemetry, not the end of the rental
                self._clear_attempt()
                self._pit_start = False
            return []
        if self.armed and teleport:
            return self._end("Teleport detected mid-lap")

        def crosses(idx: int) -> bool:
            _, gx, gz, dx, dz, rad = GP_GATES[idx]
            return (
                not teleport
                and _seg_point_dist(prev_x, prev_z, x, z, gx, gz) <= rad
                and _heading_dot(car, prev_x, prev_z, x, z, dx, dz) >= GP_GATE_MIN_DOT
            )

        if not self.armed:
            if is_at_pit_garage(x, z):
                self._pit_start = True
            if crosses(0):
                self._arm(0, car_model)
                return []
            if not (self._pit_start and crosses(1)):
                return []
            self._arm(1, car_model)
            self.confirmed = True
            return []

        self._elapsed_sec += dt
        self._off_track_m = 0.0 if self._is_on_gp_fn(x, z) else self._off_track_m + step_m
        if self._off_track_m > LAP_LEAVE_TRACK_M:
            return self._end("Left the track")

        complete = self._next_idx == len(GP_GATES) and not self._missed
        _, sx, sz, _, _, srad = GP_GATES[0]
        if not self._left_line:
            self._left_line = math.hypot(x - sx, z - sz) > srad
        elif crosses(0):
            if not self.confirmed:
                events = []
            elif not complete:
                events = self._end("Track section missed")
            elif self._timed and self._elapsed_sec < self.min_lap_sec:
                events = self._end("Lap time below minimum")
            else:
                events = self._complete(timed=True)
            self._arm(0, car_model)
            return events
        if complete and is_at_paddock(x, z):
            return self._complete(timed=False)

        for idx in range(self._next_idx, len(GP_GATES)):
            if crosses(idx):
                # A skipped gate spoils the lap, but it is under way and billed all the same
                self._missed = self._missed or idx > self._next_idx
                self._next_idx = idx + 1
                self.confirmed = True
                break
        return []
