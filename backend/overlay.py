#!/usr/bin/env python3
"""
EifelRP — Pull-Up Smartphone Overlay Host (Option 1)
================================================================
Wraps the local EifelOS web frontend (`frontend/phone.html?shell=1`) inside a
lightweight, frameless, always-on-top Windows Edge WebView2 window overlaid on
Assetto Corsa EVO — strictly external and read-only (zero DLL injection, zero
DX12 Present() hooking, zero anti-cheat/MP risk).

Display compatibility:
  - DX12 Fullscreen (with Windows Fullscreen Optimizations / Independent Flip),
    Borderless Windowed, and Windowed mode (tracks AssettoCorsaEVO.exe rect).
  - Multi-monitor & Triple-Screen Surround (automatically targets the center
    third when aspect ratio >= 3.2, with manual monitor override in Settings).
  - Bonus: pass --lan to also open http://<your-PC-IP>:8765/phone.html on a
    real physical phone or tablet mounted to your sim rig.

Default global hotkeys (customizable live inside Phone -> Settings):
  F10   — Slide smartphone UP / pocket it down (0% compositing while hidden)
  ALT+M — While open, toggle Driving Mode (click-through, zero focus steal)
        vs Mouse Mode (drag map / click buttons; restores ACE focus on exit)
"""

from __future__ import annotations

import argparse
import asyncio
import ctypes
import os
from pathlib import Path
import queue
import socket
import sys
import threading
import time
from typing import Any
import urllib.request

if sys.platform != "win32":
    raise SystemExit("overlay.py requires Windows (Win32 + Edge WebView2).")

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backend.window_anchor import (
    apply_phone_window_styles,
    compute_phone_geometry,
    enable_dpi_awareness,
    get_cursor_pos,
    get_virtual_screen_rect,
    get_window_rect_xy,
    is_ace_or_overlay_foreground,
    keep_topmost,
    move_phone_window,
    restore_focus_to_window,
    user32,
    xy_to_custom_pct,
)
from backend.single_instance import blocked as another_instance_running
from backend.webview_fit import fit_webview

# Must be called before importing/initializing GUI toolkits
enable_dpi_awareness()

# Allow hands-free FM Radio audio playback in Driving Mode (arrow keys / Enter)
_wv2_args = os.environ.get("WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS", "").strip()
if "--autoplay-policy=" not in _wv2_args:
    os.environ["WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS"] = (
        f"{_wv2_args} --autoplay-policy=no-user-gesture-required".strip()
    )

try:
    import webview
except ImportError as exc:
    raise SystemExit(
        "Missing dependency 'pywebview'. Install it with:\n"
        "    python -m pip install pywebview\n"
        "Or run the browser-only dashboard via: python backend\\server.py"
    ) from exc

from backend import APP_VERSION
from backend.hotkeys import VK_MAP
from backend.server import EifelCompanionApp
from backend.telemetry import is_eifel_free_roam

WINDOW_TITLE = "EifelOS_Overlay_Host"

VK_LBUTTON = 0x01  # Left mouse button
VK_MENU = 0x12  # Alt modifier

# Maps hotkey name -> (primary_vk, require_alt)
HOTKEY_SPECS: dict[str, tuple[int, bool]] = {
    **{k: (v, False) for k, v in VK_MAP.items()},
    "END": (0x23, False),
    "PGUP": (0x21, False),
    "PGDN": (0x22, False),
    "ALT+P": (0x50, True),
    "ALT+M": (0x4D, True),
    "ALT+O": (0x4F, True),
}

EXTRA_TOGGLE_KEYS = {k: v[0] for k, v in HOTKEY_SPECS.items()}


def _ease_out_cubic(t: float) -> float:
    inv = 1.0 - max(0.0, min(1.0, t))
    return 1.0 - inv * inv * inv


def _get_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return str(s.getsockname()[0])
    except OSError:
        return "127.0.0.1"


def _wait_for_backend(port: int, timeout_sec: float = 8.0) -> bool:
    deadline = time.monotonic() + timeout_sec
    url = f"http://127.0.0.1:{port}/api/health"
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as resp:
                if resp.status == 200:
                    return True
        except OSError:
            time.sleep(0.08)
    return False


class _EdgeKeyTracker:
    """Debounced latched-bit reader using Win32 GetAsyncKeyState (supports ALT+ combos)."""

    def __init__(self) -> None:
        self._was_down: dict[tuple[int, bool], bool] = {}
        self._last_fire: dict[tuple[int, bool], float] = {}

    def clear(self, vk: int, require_alt: bool = False) -> None:
        user32.GetAsyncKeyState(vk)
        self._was_down[(vk, require_alt)] = False

    def clear_many(self, vks: list[int | tuple[int, bool]]) -> None:
        for item in vks:
            if isinstance(item, tuple):
                self.clear(item[0], item[1])
            else:
                self.clear(int(item), False)

    def pressed(self, vk: int, now: float, debounce_sec: float, *, require_alt: bool = False) -> bool:
        key = (vk, require_alt)
        state = user32.GetAsyncKeyState(vk)
        is_down = bool(state & 0x8000)
        was_latched = bool(state & 0x0001)
        alt_down = bool(user32.GetAsyncKeyState(VK_MENU) & 0x8000) if require_alt else True
        effective_down = is_down and alt_down
        prev = self._was_down.get(key, False)
        self._was_down[key] = effective_down
        triggered = (effective_down and not prev) or (was_latched and alt_down)
        if triggered and (now - self._last_fire.get(key, 0.0) >= debounce_sec):
            self._last_fire[key] = now
            return True
        return False

    def pressed_spec(self, spec_name: str, now: float, debounce_sec: float) -> bool:
        vk, req_alt = HOTKEY_SPECS.get(spec_name.upper(), (0x78, False))
        return self.pressed(vk, now, debounce_sec, require_alt=req_alt)


class PhoneOverlayController:
    def __init__(
        self,
        *,
        app: EifelCompanionApp,
        phone_key: str | None,
        mouse_key: str | None,
        pin_key: str,
        start_hidden: bool = False,
        only_in_game: bool = True,
    ) -> None:
        self.app = app
        self.cfg: dict[str, Any] = app.db.get_overlay_config()
        self.phone_key = (phone_key or str(self.cfg.get("phone_key") or "F10")).upper()
        self.mouse_key = (mouse_key or str(self.cfg.get("mouse_key") or "ALT+M")).upper()
        if self.phone_key not in HOTKEY_SPECS:
            self.phone_key = "F10"
        if self.mouse_key not in HOTKEY_SPECS or self.mouse_key == self.phone_key:
            self.mouse_key = "ALT+M" if self.phone_key != "ALT+M" else "F10"
        self.cfg["phone_key"] = self.phone_key
        self.cfg["mouse_key"] = self.mouse_key
        self.pin_key = pin_key.upper()
        self.phone_spec = HOTKEY_SPECS[self.phone_key]
        self.mouse_spec = HOTKEY_SPECS[self.mouse_key]
        self.phone_vk = self.phone_spec[0]
        self.mouse_vk = self.mouse_spec[0]
        self.start_hidden = start_hidden
        self.only_in_game = only_in_game

        self.geom: dict[str, Any] = compute_phone_geometry(
            anchor_mode=self.cfg["anchor_mode"],
            scale=self.cfg["scale"],
            custom_x_pct=self.cfg.get("custom_x_pct"),
            custom_y_pct=self.cfg.get("custom_y_pct"),
        )
        self.hwnd: int = 0
        self.mode: str = "hidden"  # "hidden" | "peek" | "open"
        self.mouse_active: bool = False
        self._mouse_before_suspend: bool = False
        self._opened_by_prompt: bool = False
        self.suspended_for_focus: bool = False
        self._unfocused_since: float | None = None
        self.current_y: int = self.geom["y_hidden"]
        self.peek_until: float = 0.0

        self._actions: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._stop = threading.Event()
        self._keys = _EdgeKeyTracker()

    # --- Thread-safe hooks called by EifelCompanionApp ---
    def get_overlay_state(self) -> dict[str, Any]:
        return {
            "mouse_active": self.mouse_active,
            "mode": self.mode,
            "game_active": not self.suspended_for_focus,
            "hotkeys": {
                "phone": self.phone_key,
                "mouse": self.mouse_key,
                "pin": self.pin_key,
            },
            "overlay": {
                **self.cfg,
                "detected_mode": self.geom.get("detected_mode", "Desktop"),
                "monitors": self.geom.get("monitors", []),
            },
        }

    def notify_config_changed(self, new_cfg: dict[str, Any]) -> None:
        self._actions.put(("config", dict(new_cfg)))

    def notify_peek(
        self,
        title: str,
        message: str,
        icon: str,
        force_demo: bool,
        variant: str = "default",
    ) -> None:
        self._actions.put(("peek", (title, message, icon, force_demo, variant)))

    def notify_prompt(self, open_prompt: bool) -> None:
        self._actions.put(("prompt", bool(open_prompt)))

    def notify_command(self, cmd: str) -> None:
        self._actions.put(("cmd", cmd))

    def _run_drag_loop(self) -> None:
        """Smoothly drag the frameless phone overlay at ~125 Hz using native Win32 cursor coords."""
        if not self.hwnd or self.mode != "open" or not self.mouse_active:
            return
        if not (user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000):
            return
        c0 = get_cursor_pos()
        if c0 is None:
            return
        w0 = get_window_rect_xy(self.hwnd) or (int(self.geom["x"]), int(self.current_y))
        cx0, cy0 = c0
        wx0, wy0 = w0
        pw = int(self.geom["width"])
        ph = int(self.geom["height"])
        vs = get_virtual_screen_rect()
        min_x = vs.left
        max_x = max(vs.left, vs.right - pw)
        min_y = vs.top
        max_y = max(vs.top, vs.bottom - ph)

        last_x, last_y = wx0, wy0
        deadline = time.monotonic() + 15.0
        while not self._stop.is_set() and time.monotonic() < deadline:
            if not (user32.GetAsyncKeyState(VK_LBUTTON) & 0x8000):
                break
            cur = get_cursor_pos()
            if cur is not None:
                nx = max(min_x, min(max_x, wx0 + (cur[0] - cx0)))
                ny = max(min_y, min(max_y, wy0 + (cur[1] - cy0)))
                if nx != last_x or ny != last_y:
                    last_x, last_y = nx, ny
                    self.current_y = ny
                    move_phone_window(self.hwnd, nx, ny, pw, ph, show=True, activate=False)
            time.sleep(0.008)

        if abs(last_x - wx0) >= 3 or abs(last_y - wy0) >= 3:
            xp, yp = xy_to_custom_pct(last_x, last_y, self.geom)
            saved = self.app.db.set_overlay_config(
                {"anchor_mode": "custom", "custom_x_pct": xp, "custom_y_pct": yp}
            )
            self.cfg.update(saved)
            self.geom = compute_phone_geometry(
                anchor_mode="custom",
                scale=float(self.cfg.get("scale", 1.0)),
                custom_x_pct=xp,
                custom_y_pct=yp,
            )
            self.current_y = int(self.geom["y_open"])
            self.app.broadcast_threadsafe({"type": "overlay_state", **self.get_overlay_state()})

    def stop(self) -> None:
        self._stop.set()

    # --- Window handle & motion ---
    def _resolve_hwnd(self, window: Any, timeout_sec: float = 10.0) -> int:
        deadline = time.monotonic() + timeout_sec
        while time.monotonic() < deadline and not self._stop.is_set():
            native = getattr(window, "native", None)
            if native is not None:
                try:
                    h = int(native.Handle.ToInt64())
                    if h:
                        return h
                except Exception:
                    pass
            found = user32.FindWindowW(None, WINDOW_TITLE)
            if found:
                return int(found)
            time.sleep(0.05)
        return 0

    def _refresh_geometry(self, restyle: bool = False) -> bool:
        new_geom = compute_phone_geometry(
            anchor_mode=self.cfg.get("anchor_mode", "auto"),
            scale=float(self.cfg.get("scale", 1.0)),
            custom_x_pct=self.cfg.get("custom_x_pct"),
            custom_y_pct=self.cfg.get("custom_y_pct"),
        )
        size_changed = (
            new_geom["width"] != self.geom["width"]
            or new_geom["height"] != self.geom["height"]
        )
        pos_changed = (
            new_geom["x"] != self.geom["x"]
            or new_geom["y_open"] != self.geom["y_open"]
        )
        mode_changed = new_geom["detected_mode"] != self.geom["detected_mode"]
        self.geom = new_geom

        if self.hwnd and (size_changed or pos_changed) and not self.suspended_for_focus:
            if self.mode == "open":
                self.current_y = self.geom["y_open"]
                move_phone_window(
                    self.hwnd, self.geom["x"], self.current_y, self.geom["width"], self.geom["height"],
                    show=True, activate=False,
                )
            elif self.mode == "peek":
                self.current_y = self.geom["y_peek"]
                move_phone_window(
                    self.hwnd, self.geom["x"], self.current_y, self.geom["width"], self.geom["height"],
                    show=True, activate=False,
                )
            else:
                self.current_y = self.geom["y_hidden"]

        # Apply rounded clipping AFTER any resize so SetWindowRgn always matches exact scaled dimensions
        if self.hwnd and (restyle or size_changed):
            apply_phone_window_styles(
                self.hwnd,
                self.geom["width"],
                self.geom["height"],
                self.geom["corner_radius"],
                click_through=not self.mouse_active,
                opacity=float(self.cfg.get("opacity", 0.98)),
            )

        if mode_changed or size_changed:
            self.app.broadcast_threadsafe({"type": "overlay_state", **self.get_overlay_state()})
        return size_changed or pos_changed

    def _animate_to(self, target_y: int, *, duration_sec: float = 0.22, hide_after: bool = False) -> None:
        if not self.hwnd:
            return
        start_y = self.current_y
        x = self.geom["x"]
        w = self.geom["width"]
        h = self.geom["height"]
        if start_y == target_y:
            move_phone_window(self.hwnd, x, target_y, w, h, show=not hide_after, activate=False)
            return

        t0 = time.monotonic()
        while not self._stop.is_set():
            elapsed = time.monotonic() - t0
            p = min(1.0, elapsed / duration_sec)
            y = int(round(start_y + (target_y - start_y) * _ease_out_cubic(p)))
            self.current_y = y
            move_phone_window(self.hwnd, x, y, w, h, show=True, activate=False)
            if p >= 1.0:
                break
            time.sleep(0.012)

        if hide_after:
            move_phone_window(self.hwnd, x, target_y, w, h, show=False, activate=False)

    def _set_mouse_mode(self, active: bool) -> None:
        was_active = self.mouse_active
        self.mouse_active = bool(active)
        if self.hwnd:
            apply_phone_window_styles(
                self.hwnd,
                self.geom["width"],
                self.geom["height"],
                self.geom["corner_radius"],
                click_through=not self.mouse_active,
                opacity=float(self.cfg.get("opacity", 0.98)),
            )
            if self.mouse_active and self.mode == "open":
                move_phone_window(
                    self.hwnd, self.geom["x"], self.current_y, self.geom["width"], self.geom["height"],
                    show=True, activate=True,
                )
                user32.SetForegroundWindow(self.hwnd)
            elif was_active and not self.mouse_active:
                restore_focus_to_window(self.geom.get("ace_hwnd"))
        self.app.broadcast_threadsafe({"type": "overlay_state", **self.get_overlay_state()})

    def _apply_hotkeys_from_cfg(self) -> None:
        p_key = str(self.cfg.get("phone_key") or self.phone_key).upper()
        m_key = str(self.cfg.get("mouse_key") or self.mouse_key).upper()
        if p_key in HOTKEY_SPECS:
            self.phone_key = p_key
            self.phone_spec = HOTKEY_SPECS[p_key]
            self.phone_vk = self.phone_spec[0]
        if m_key in HOTKEY_SPECS and m_key != self.phone_key:
            self.mouse_key = m_key
            self.mouse_spec = HOTKEY_SPECS[m_key]
            self.mouse_vk = self.mouse_spec[0]
        self._keys.clear_many([self.phone_spec, self.mouse_spec])

    def open_phone(self, *, allow_auto_mouse: bool = False) -> None:
        self._refresh_geometry(restyle=False)
        self.mode = "open"
        self.peek_until = 0.0
        self._animate_to(self.geom["y_open"], duration_sec=0.23, hide_after=False)
        keep_topmost(self.hwnd)
        if allow_auto_mouse and bool(self.cfg.get("auto_mouse_on_open", True)):
            self._set_mouse_mode(True)
        else:
            self.app.broadcast_threadsafe({"type": "overlay_state", **self.get_overlay_state()})

    def hide_phone(self) -> None:
        had_mouse = self.mouse_active
        if had_mouse:
            self.mouse_active = False
            apply_phone_window_styles(
                self.hwnd,
                self.geom["width"],
                self.geom["height"],
                self.geom["corner_radius"],
                click_through=True,
                opacity=float(self.cfg.get("opacity", 0.98)),
            )
        self.mode = "hidden"
        self._opened_by_prompt = False
        self.peek_until = 0.0
        self._animate_to(self.geom["y_hidden"], duration_sec=0.20, hide_after=True)
        if had_mouse:
            restore_focus_to_window(self.geom.get("ace_hwnd"))
        self.app.broadcast_threadsafe({"type": "overlay_state", **self.get_overlay_state()})

    def _is_game_active(self) -> bool:
        if not self.only_in_game:
            return True
        if not is_ace_or_overlay_foreground(self.hwnd):
            return False
        return is_eifel_free_roam(self.app.latest_telemetry)

    def _suspend_for_alt_tab(self) -> None:
        if self.suspended_for_focus:
            return
        self.suspended_for_focus = True
        self._mouse_before_suspend = self.mouse_active
        if self.mouse_active:
            self.mouse_active = False
            apply_phone_window_styles(
                self.hwnd,
                self.geom["width"],
                self.geom["height"],
                self.geom["corner_radius"],
                click_through=True,
                opacity=float(self.cfg.get("opacity", 0.98)),
            )
        if self.mode == "peek":
            self.mode = "hidden"
            self.peek_until = 0.0
        move_phone_window(
            self.hwnd,
            self.geom["x"],
            self.geom["y_hidden"],
            self.geom["width"],
            self.geom["height"],
            show=False,
            activate=False,
        )
        self.app.broadcast_threadsafe({"type": "overlay_state", **self.get_overlay_state()})

    def _resume_from_alt_tab(self) -> None:
        if not self.suspended_for_focus:
            return
        self.suspended_for_focus = False
        # Clear any keys pressed while using other apps (Discord, browser, etc.)
        self._keys.clear_many([self.phone_spec, self.mouse_spec])
        if self.mode == "open":
            self._refresh_geometry(restyle=False)
            self.current_y = self.geom["y_open"]
            restore_mouse = self._mouse_before_suspend or bool(self.cfg.get("auto_mouse_on_open", True))
            self.mouse_active = restore_mouse
            move_phone_window(
                self.hwnd,
                self.geom["x"],
                self.current_y,
                self.geom["width"],
                self.geom["height"],
                show=True,
                activate=restore_mouse,
            )
            apply_phone_window_styles(
                self.hwnd,
                self.geom["width"],
                self.geom["height"],
                self.geom["corner_radius"],
                click_through=not self.mouse_active,
                opacity=float(self.cfg.get("opacity", 0.98)),
            )
            if self.mouse_active:
                user32.SetForegroundWindow(self.hwnd)
            keep_topmost(self.hwnd)
        self.app.broadcast_threadsafe({"type": "overlay_state", **self.get_overlay_state()})

    def peek_phone(
        self,
        title: str,
        message: str,
        icon: str,
        duration_sec: float = 3.2,
        variant: str = "default",
    ) -> None:
        if self.mode == "open" or not self._is_game_active():
            return
        self._refresh_geometry(restyle=False)
        self.mode = "peek"
        self.peek_until = time.monotonic() + duration_sec
        self.app.broadcast_threadsafe(
            {
                "type": "phone_notif",
                "title": title,
                "message": message,
                "icon": icon,
                "variant": variant,
                "duration_ms": int(duration_sec * 1000),
            }
        )
        self._animate_to(self.geom["y_peek"], duration_sec=0.20, hide_after=False)

    # --- Main background loop invoked by pywebview.start(...) ---
    def run(self, window: Any) -> None:
        self.hwnd = self._resolve_hwnd(window)
        if not self.hwnd:
            print("[Overlay] ERROR: Could not obtain Win32 window handle.", flush=True)
            return

        # Slight pause so WebView2 paints initial dark frame before revealing bezel.
        # Snap to exact physical pixel dimensions FIRST (undoing WinForms DPI scaling),
        # THEN apply DWM reset + rounded window region so corners always match.
        time.sleep(0.25)
        move_phone_window(
            self.hwnd, self.geom["x"], self.geom["y_hidden"], self.geom["width"], self.geom["height"],
            show=False, activate=False,
        )
        self._refresh_geometry(restyle=True)

        self._keys.clear_many([self.phone_spec, self.mouse_spec])
        self.app.broadcast_threadsafe({"type": "overlay_state", **self.get_overlay_state()})

        if not self.start_hidden:
            if self._is_game_active():
                self.open_phone(allow_auto_mouse=True)
            else:
                # Stay hidden over desktop/terminal until the user switches into ACE
                self.mode = "open"
                self.suspended_for_focus = True
                self._mouse_before_suspend = bool(self.cfg.get("auto_mouse_on_open", True))
                print(
                    "[Overlay] Armed — enter Eifel Free Roam in Assetto Corsa EVO to use the phone "
                    "(auto-hides on Alt+Tab, main menu, replays & other modes).",
                    flush=True,
                )
            ready_msg = f"{self.phone_key} show/hide · {self.mouse_key} mouse"
            if self.pin_key and self.pin_key != "NONE":
                ready_msg += f" · {self.pin_key} pin POI"
            self.app.broadcast_threadsafe(
                {
                    "type": "phone_notif",
                    "title": "EifelOS Ready",
                    "message": ready_msg,
                    "icon": "★",
                    "duration_ms": 3800,
                }
            )

        last_geo_check = time.monotonic()

        while not self._stop.is_set():
            now = time.monotonic()
            fit_webview(self.hwnd)

            # 0. Auto-hide cleanly whenever alt-tabbed away from Assetto Corsa EVO
            if self._is_game_active():
                self._unfocused_since = None
                if self.suspended_for_focus:
                    self._resume_from_alt_tab()
            else:
                if self._unfocused_since is None:
                    self._unfocused_since = now
                elif (now - self._unfocused_since) >= 0.14:
                    self._suspend_for_alt_tab()
                # Discard open/peek/prompt requests triggered while outside Free Roam
                while True:
                    try:
                        kind, payload = self._actions.get_nowait()
                    except queue.Empty:
                        break
                    if kind == "config":
                        self.cfg.update(payload)
                        self._apply_hotkeys_from_cfg()
                        self._refresh_geometry(restyle=True)
                        self.app.broadcast_threadsafe({"type": "overlay_state", **self.get_overlay_state()})
                time.sleep(0.04)
                continue

            # 1. Drain actions queued from REST API / pin hotkey
            while True:
                try:
                    kind, payload = self._actions.get_nowait()
                except queue.Empty:
                    break
                if kind == "config":
                    self.cfg.update(payload)
                    self._apply_hotkeys_from_cfg()
                    self._refresh_geometry(restyle=True)
                    self.app.broadcast_threadsafe({"type": "overlay_state", **self.get_overlay_state()})
                elif kind == "peek":
                    title, message, icon, force_demo, variant = payload
                    if force_demo and self.mode == "open":
                        self.hide_phone()
                        time.sleep(0.4)
                    dur = 4.2 if variant == "blitzer" else 3.2
                    self.peek_phone(title, message, icon, duration_sec=dur, variant=variant)
                elif kind == "prompt":
                    if payload:
                        if self.mode != "open" and self._is_game_active():
                            self.open_phone(allow_auto_mouse=False)
                            self._opened_by_prompt = True
                    else:
                        if self._opened_by_prompt and self.mode == "open":
                            self._opened_by_prompt = False
                            self.hide_phone()
                elif kind == "cmd":
                    if payload == "hide":
                        self.hide_phone()
                    elif payload == "open":
                        self.open_phone(allow_auto_mouse=True)
                    elif payload == "toggle":
                        if self.mode == "open":
                            self.hide_phone()
                        else:
                            self.open_phone(allow_auto_mouse=True)
                    elif payload == "mouse_toggle" and self.mode == "open":
                        self._set_mouse_mode(not self.mouse_active)
                    elif payload == "drag_start":
                        self._run_drag_loop()

            # 2. Global phone toggle hotkey (default F10)
            if self._keys.pressed_spec(self.phone_key, now, 0.35):
                self._opened_by_prompt = False
                if self.mode == "open":
                    self.hide_phone()
                else:
                    self.open_phone(allow_auto_mouse=True)

            # 3. Global Driving <-> Mouse mode toggle while open (default ALT+M)
            if self.mode == "open" and self._keys.pressed_spec(self.mouse_key, now, 0.32):
                self._set_mouse_mode(not self.mouse_active)

            # 4. Auto-retract peek notification once timer expires
            if self.mode == "peek" and now >= self.peek_until:
                self.mode = "hidden"
                self._animate_to(self.geom["y_hidden"], duration_sec=0.22, hide_after=True)

            # 6. Periodically keep topmost & track movable ACE windows
            if self.mode in ("open", "peek") and (now - last_geo_check) >= 1.2:
                last_geo_check = now
                self._refresh_geometry(restyle=False)
                keep_topmost(self.hwnd)

            time.sleep(0.02)


def parse_args() -> argparse.Namespace:
    key_choices = sorted(HOTKEY_SPECS.keys())
    parser = argparse.ArgumentParser(description="EifelRP — Pull-Up Smartphone Overlay")
    parser.add_argument("--port", type=int, default=None, help="Local server port (default: 8765 with automatic fallback)")
    parser.add_argument("--lan", action="store_true", help="Bind 0.0.0.0 so your real phone on Wi-Fi can also open /phone.html")
    parser.add_argument("--phone-key", default=None, choices=key_choices, help="Override global hotkey to show/hide phone (default: saved setting / F10)")
    parser.add_argument("--mouse-key", default=None, choices=key_choices, help="Override global hotkey to toggle mouse click mode (default: saved setting / ALT+M)")
    parser.add_argument("--pin-key", default="NONE", choices=["NONE", *sorted(VK_MAP.keys())], help="Optional global hotkey to instant-pin POI (default: NONE / disabled)")
    parser.add_argument("--start-hidden", action="store_true", help="Start pocketed (press Phone key in-game to slide up)")
    parser.add_argument("--always-show", action="store_true", help="Keep overlay visible even when ACE is not focused")
    parser.add_argument("--no-beep", action="store_true", help="Disable confirmation beep when pinning POIs")
    parser.add_argument("--demo", action="store_true", help="Run with synthetic Eifel driving telemetry")
    return parser.parse_args()


def main() -> int:
    try:
        ctypes.windll.kernel32.SetConsoleTitleW(f"EifelRP v{APP_VERSION} - Smartphone Overlay")
    except Exception:
        pass
    args = parse_args()
    if args.port is None and not args.demo and another_instance_running():
        return 1
    host = "0.0.0.0" if args.lan else "127.0.0.1"

    controller_ref: list[PhoneOverlayController] = []

    requested_port = args.port if args.port is not None else 8765
    app = EifelCompanionApp(
        host=host,
        port=requested_port,
        allow_port_fallback=args.port is None,
        hz=20.0,
        pin_key=args.pin_key,
        enable_beep=not args.no_beep,
        demo_mode=args.demo,
        on_overlay_config_change=lambda c: controller_ref[0].notify_config_changed(c) if controller_ref else None,
        on_phone_peek=lambda t, m, i, f, v="default": controller_ref[0].notify_peek(t, m, i, f, v) if controller_ref else None,
        on_phone_prompt=lambda open_flag: controller_ref[0].notify_prompt(open_flag) if controller_ref else None,
        on_phone_command=lambda cmd: controller_ref[0].notify_command(cmd) if controller_ref else None,
        overlay_state_provider=lambda: controller_ref[0].get_overlay_state() if controller_ref else {},
    )
    controller = PhoneOverlayController(
        app=app,
        phone_key=args.phone_key,
        mouse_key=args.mouse_key,
        pin_key=args.pin_key,
        start_hidden=args.start_hidden,
        only_in_game=not (args.demo or args.always_show),
    )
    controller_ref.append(controller)

    backend_loop_ref: list[asyncio.AbstractEventLoop] = []

    def _run_backend() -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        backend_loop_ref.append(loop)
        try:
            loop.run_until_complete(app.run())
        finally:
            loop.close()

    t_backend = threading.Thread(target=_run_backend, name="eifel-backend", daemon=True)
    t_backend.start()

    ready = app.server_ready_event.wait(timeout=8.0)
    if not ready or app.startup_error:
        print(
            f"[Overlay] ERROR: Backend failed to bind port {requested_port}. "
            "Check if another EifelRP window is open, Windows reserved the port (Hyper-V/WSL), "
            "or antivirus/firewall is blocking python.exe.",
            flush=True,
        )
        return 1

    actual_port = app.port
    if not _wait_for_backend(actual_port, timeout_sec=8.0):
        print(
            f"[Overlay] ERROR: Backend did not respond on http://127.0.0.1:{actual_port}/api/health.",
            flush=True,
        )
        return 1

    pin_tag = f" | [{args.pin_key}] Quick-Pin" if args.pin_key != "NONE" else ""
    print(f"  Phone UI  : [{controller.phone_key}] Slide Up/Hide | [{controller.mouse_key}] Mouse/Drive Mode{pin_tag}", flush=True)
    print(f"  Display   : {controller.geom['detected_mode']} (anchor: {controller.cfg['anchor_mode']})", flush=True)
    if app.host == "0.0.0.0":
        print(f"  Real Phone: http://{_get_lan_ip()}:{actual_port}/phone.html  (same Wi-Fi / LAN)", flush=True)
    else:
        print(f"  Overlay UI: http://127.0.0.1:{actual_port}/phone.html  (PC only; enable Real Phone QR in Settings)", flush=True)
    print("=" * 72, flush=True)

    g = controller.geom
    window = webview.create_window(
        title=WINDOW_TITLE,
        url=f"http://127.0.0.1:{actual_port}/phone.html?shell=1",
        width=g["width"],
        height=g["height"],
        x=g["x"],
        y=g["y_hidden"],
        frameless=True,
        shadow=False,
        easy_drag=False,
        on_top=True,
        resizable=False,
        background_color="#11141a",
        focus=False,
    )

    try:
        webview.start(controller.run, window, gui="edgechromium")
    except KeyboardInterrupt:
        pass
    finally:
        controller.stop()
        if backend_loop_ref:
            backend_loop_ref[0].call_soon_threadsafe(app.request_stop)
        t_backend.join(timeout=2.5)

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
