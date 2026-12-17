"""
EifelRP Career Edition - keeps the web view as large as the phone window (not part of upstream EifelRP).

With Windows scaling above 100 %, pywebview first creates the window too large and overlay.py shrinks
it right away. If WebView2 is not ready at that moment, it keeps the old size and the phone is cut off
on the right and at the bottom. This module detects that and briefly changes the window by one pixel,
after which WebView2 picks up the correct size.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import time

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_ENUM_PROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
_user32.EnumChildWindows.argtypes = [wintypes.HWND, _ENUM_PROC, wintypes.LPARAM]
_user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
_user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
_user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND] + [ctypes.c_int] * 4 + [wintypes.UINT]

_FLAGS = 0x0002 | 0x0004 | 0x0010  # NOMOVE | NOZORDER | NOACTIVATE
_WEBVIEW_CLASS = "Chrome_WidgetWin_0"
_INTERVAL_SEC = 0.25
_TOLERANCE_PX = 2
_MAX_TRIES = 20

_next_check = 0.0
_tries = 0


def _size(hwnd: int) -> tuple[int, int]:
    r = wintypes.RECT()
    if not _user32.GetWindowRect(hwnd, ctypes.byref(r)):
        return 0, 0
    return r.right - r.left, r.bottom - r.top


def _find_webview(hwnd: int) -> int:
    found: list[int] = []

    def visit(child: int, _lparam: int) -> bool:
        name = ctypes.create_unicode_buffer(64)
        _user32.GetClassNameW(child, name, 64)
        if name.value == _WEBVIEW_CLASS:
            found.append(int(child))
            return False
        return True

    _user32.EnumChildWindows(hwnd, _ENUM_PROC(visit), 0)
    return found[0] if found else 0


def fit_webview(hwnd: int) -> None:
    """Check at most every 0.25 s and correct a wrong size. Never shows a hidden window."""
    global _next_check, _tries
    now = time.monotonic()
    if not hwnd or now < _next_check:
        return
    _next_check = now + _INTERVAL_SEC

    view = _find_webview(hwnd)
    w, h = _size(hwnd)
    if not view or w < 40 or h < 40:
        return
    vw, vh = _size(view)
    if abs(vw - w) <= _TOLERANCE_PX and abs(vh - h) <= _TOLERANCE_PX:
        _tries = 0
        return
    if _tries >= _MAX_TRIES:
        return
    _tries += 1
    _user32.SetWindowPos(hwnd, None, 0, 0, w, h - 1, _FLAGS)
    time.sleep(0.03)
    _user32.SetWindowPos(hwnd, None, 0, 0, w, h, _FLAGS)
