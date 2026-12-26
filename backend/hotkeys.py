"""
EifelRP — Global Read-Only Hotkey Watcher (Windows)
=====================================================
Uses Win32 user32.GetAsyncKeyState with latched-bit detection (0x0001)
and fast 20 ms polling so global keypresses work reliably even while
Assetto Corsa EVO has fullscreen focus. Strictly read-only (no hooks,
no DLL injection).
"""

from __future__ import annotations

import asyncio
import ctypes
import io
import math
import struct
import sys
import threading
import time
from typing import Any, Awaitable, Callable
import wave

VK_MAP = {
    "F6": 0x75,
    "F7": 0x76,
    "F8": 0x77,
    "F9": 0x78,
    "F10": 0x79,
    "F11": 0x7A,
    "F12": 0x7B,
    "INSERT": 0x2D,
    "HOME": 0x24,
    "PAUSE": 0x13,
}

if sys.platform == "win32":
    import winsound

    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
    _user32.GetAsyncKeyState.restype = ctypes.c_short
else:
    winsound = None
    _user32 = None

_CHIME_SAMPLE_RATE = 22050
_chime_volume: float = 0.75
_chime_cache: dict[tuple[Any, ...], bytes] = {}
_chime_lock = threading.Lock()


def set_chime_volume(volume: float) -> float:
    """Scale backend notification chimes (0.0 to 1.0) to match the Settings Alert Volume slider."""
    global _chime_volume
    try:
        v = float(volume)
    except (TypeError, ValueError):
        v = 0.75
    _chime_volume = max(0.0, min(1.0, v))
    return _chime_volume


def _build_chime_wav(tones: list[tuple[float, int, float]], volume: float) -> bytes:
    """Synthesize a smooth, soft-enveloped 16-bit PCM WAV chime in RAM (no harsh winsound.Beep blasts)."""
    vol = max(0.0, min(1.0, float(volume)))
    sr = _CHIME_SAMPLE_RATE
    samples: list[int] = []
    gap_n = int(sr * 0.018)

    for idx, (freq_hz, dur_ms, base_gain) in enumerate(tones):
        n = max(1, int(sr * (max(10, int(dur_ms)) / 1000.0)))
        amp = max(0.0, min(0.50, float(base_gain) * vol))
        atk_n = max(1, min(n // 4, int(sr * 0.008)))
        rel_n = max(1, min(n // 2, int(sr * 0.032)))
        w = 2.0 * math.pi * float(freq_hz) / sr
        for i in range(n):
            if i < atk_n:
                env = 0.5 - 0.5 * math.cos(math.pi * i / atk_n)
            elif i >= n - rel_n:
                rem = (n - 1 - i) / max(1, rel_n)
                env = 0.5 - 0.5 * math.cos(math.pi * rem)
            else:
                # Gentle natural bell decay across the sustain body
                t_norm = (i - atk_n) / max(1, n - atk_n)
                env = math.exp(-1.6 * t_norm)
            # Fundamental + subtle soft 2nd harmonic warmth
            sig = math.sin(w * i) * 0.88 + math.sin(2.0 * w * i) * 0.12
            samples.append(max(-32767, min(32767, int(sig * amp * env * 32767.0))))
        if idx + 1 < len(tones):
            samples.extend([0] * gap_n)

    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        wf.writeframes(struct.pack(f"<{len(samples)}h", *samples))
    return buf.getvalue()


def _play_chime(tones: list[tuple[float, int, float]], enabled: bool = True) -> None:
    if not enabled or winsound is None or _chime_volume <= 0.01:
        return
    q_vol = round(_chime_volume, 2)
    key = (tuple(tones), q_vol)
    with _chime_lock:
        wav = _chime_cache.get(key)
        if wav is None:
            if len(_chime_cache) > 64:
                _chime_cache.clear()
            wav = _build_chime_wav(tones, q_vol)
            _chime_cache[key] = wav

    def _worker() -> None:
        # CPython's winsound forbids SND_MEMORY | SND_ASYNC, so play synchronously on a daemon thread
        try:
            winsound.PlaySound(wav, winsound.SND_MEMORY)
        except RuntimeError:
            pass

    threading.Thread(target=_worker, name="eifel-chime", daemon=True).start()


def play_pin_beep(success: bool = True, enabled: bool = True) -> None:
    tones = [(740.0, 65, 0.22)] if success else [(392.0, 105, 0.22)]
    _play_chime(tones, enabled=enabled)


def play_blitzer_sound(enabled: bool = True) -> None:
    """Distinct double camera-shutter / alert chime (non-blocking)."""
    _play_chime([(880.0, 60, 0.30), (659.25, 95, 0.28)], enabled=enabled)


def play_radar_warn_sound(enabled: bool = True) -> None:
    """Clear warning chirp for off-route / radar alerts without ear-piercing volume."""
    _play_chime([(783.99, 55, 0.30), (987.77, 65, 0.30), (783.99, 55, 0.28)], enabled=enabled)


def play_passenger_warn_sound(enabled: bool = True) -> None:
    """Low falling double tone when a passenger complains. Deeper than the radar chirp, so the two are told apart."""
    _play_chime([(329.63, 120, 0.36), (246.94, 170, 0.36)], enabled=enabled)


def play_cash_sound(enabled: bool = True) -> None:
    """Short warm two-tone receipt chime for fuel, repair, or rental billing."""
    _play_chime([(587.33, 60, 0.26), (783.99, 95, 0.26)], enabled=enabled)


def play_prompt_sound(enabled: bool = True) -> None:
    """Soft, gentle smartphone chime for incoming messages and confirmation popups."""
    _play_chime([(523.25, 70, 0.24), (659.25, 110, 0.24)], enabled=enabled)


def play_payout_sound(enabled: bool = True) -> None:
    """Upbeat warm three-tone arpeggio when completing a paid contract or buying a car."""
    _play_chime([(587.33, 60, 0.26), (739.99, 65, 0.27), (880.0, 115, 0.28)], enabled=enabled)


class GlobalHotkeyWatcher:
    """Async poller for a single global Windows virtual key."""

    def __init__(
        self,
        key_name: str,
        callback: Callable[[], Awaitable[None]],
        debounce_sec: float = 0.45,
    ) -> None:
        upper = key_name.strip().upper()
        if upper not in VK_MAP:
            raise ValueError(f"Unsupported hotkey '{key_name}'. Choose from: {', '.join(VK_MAP)}")
        self.key_name = upper
        self.vk_code = VK_MAP[upper]
        self.callback = callback
        self.debounce_sec = debounce_sec
        self._running = False
        self._was_down = False
        self._last_fire = 0.0

    async def run(self) -> None:
        if _user32 is None:
            return
        self._running = True
        # Clear any stale latched key state from before startup
        _user32.GetAsyncKeyState(self.vk_code)

        while self._running:
            now = time.monotonic()
            state = _user32.GetAsyncKeyState(self.vk_code)
            is_down = bool(state & 0x8000)
            was_pressed = bool(state & 0x0001)

            if ((is_down and not self._was_down) or was_pressed) and (
                now - self._last_fire >= self.debounce_sec
            ):
                self._last_fire = now
                try:
                    await self.callback()
                except Exception as exc:  # pragma: no cover
                    print(f"[Hotkey {self.key_name}] callback error: {exc}", flush=True)

            self._was_down = is_down
            await asyncio.sleep(0.02)

    def stop(self) -> None:
        self._running = False
