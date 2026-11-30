"""Windows capture and click-through HUD window adapter (Win32 ctypes + mss)."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from .base import CapturedFrame, GameWindowInfo

GAME_TITLE_SUBSTRING = "FISHAO"

# Win32 window style constants for passive click-through overlays.
GWL_EXSTYLE = -20
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008

HWND_TOPMOST = -1
SWP_NOMOVE = 0x0002
SWP_NOSIZE = 0x0001
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_FRAMECHANGED = 0x0020

# SetWindowDisplayAffinity(): keep the click-through HUD out of screen captures.
WDA_NONE = 0x00000000
WDA_MONITOR = 0x00000001
WDA_EXCLUDEFROMCAPTURE = 0x00000011
LOGPIXELSX = 88


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


def _get_user32(user32=None):
    if user32 is not None:
        return user32
    if sys.platform != "win32":
        return None
    return ctypes.windll.user32


def find_game_window(user32=None, title_hint: str = GAME_TITLE_SUBSTRING) -> tuple[int | None, GameWindowInfo]:
    """Locate the running ``FISHAO - Reborn`` window via Win32 ``EnumWindows``."""
    u32 = _get_user32(user32)
    if u32 is None:
        return None, GameWindowInfo(running=False)

    found_hwnd: list[int] = []
    hint_lower = title_hint.lower()

    # Exact fast-path first, then EnumWindows fallback for localized/versioned titles.
    exact = u32.FindWindowW(None, "FISHAO - Reborn")
    if exact:
        found_hwnd.append(int(exact))
    else:
        enum_proc_type = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd, _lparam):
            if not u32.IsWindowVisible(hwnd):
                return True
            length = u32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            u32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value
            if hint_lower in title.lower() and "market" not in title.lower():
                found_hwnd.append(int(hwnd))
                return False
            return True

        u32.EnumWindows(enum_proc_type(callback), 0)

    if not found_hwnd:
        return None, GameWindowInfo(running=False)

    hwnd = found_hwnd[0]
    visible = bool(u32.IsWindowVisible(hwnd)) and not bool(u32.IsIconic(hwnd))
    foreground = int(u32.GetForegroundWindow()) == hwnd

    rect = _RECT()
    if not u32.GetClientRect(hwnd, ctypes.byref(rect)):
        return hwnd, GameWindowInfo(running=True, visible=visible, focused=foreground)

    top_left = _POINT(rect.left, rect.top)
    u32.ClientToScreen(hwnd, ctypes.byref(top_left))
    width = max(0, int(rect.right - rect.left))
    height = max(0, int(rect.bottom - rect.top))
    return hwnd, GameWindowInfo(
        running=True,
        visible=visible and width > 0 and height > 0,
        focused=foreground,
        x=int(top_left.x),
        y=int(top_left.y),
        width=width,
        height=height,
    )


def apply_click_through(hwnd: int, user32=None) -> bool:
    """Apply Win32 topmost, no-activate, click-through extended window styles."""
    u32 = _get_user32(user32)
    if u32 is None or not hwnd:
        return False
    get_long = getattr(u32, "GetWindowLongPtrW", None) or u32.GetWindowLongW
    set_long = getattr(u32, "SetWindowLongPtrW", None) or u32.SetWindowLongW
    ex_style = int(get_long(hwnd, GWL_EXSTYLE))
    desired = ex_style | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
    set_long(hwnd, GWL_EXSTYLE, desired)
    u32.SetWindowPos(
        hwnd,
        HWND_TOPMOST,
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    )
    return True


def exclude_from_capture(hwnd: int, user32=None) -> bool:
    """Hide the HUD window from ``mss``/BitBlt captures to prevent feedback loops.

    ``WDA_EXCLUDEFROMCAPTURE`` requires Windows 10 2004+; older systems fall back
    to ``WDA_MONITOR`` (the window shows up black in captures but is still visible
    on screen).
    """
    u32 = _get_user32(user32)
    if u32 is None or not hwnd:
        return False
    try:
        set_affinity = getattr(u32, "SetWindowDisplayAffinity", None)
        if set_affinity is None:
            return False
        if bool(set_affinity(hwnd, WDA_EXCLUDEFROMCAPTURE)):
            return True
        return bool(set_affinity(hwnd, WDA_MONITOR))
    except Exception:
        return False


def window_dpi_scale(hwnd: int, user32=None) -> float:
    """Return the physical/logical pixel ratio of the monitor hosting ``hwnd``."""
    u32 = _get_user32(user32)
    if u32 is None or not hwnd:
        return 1.0
    get_dpi = getattr(u32, "GetDpiForWindow", None)
    if callable(get_dpi):
        try:
            dpi = int(get_dpi(hwnd))
        except (TypeError, ValueError, OSError):
            dpi = 0
        # A sane API exists but returned garbage (or a test double): stay at 100 %.
        return dpi / 96.0 if 48 <= dpi <= 960 else 1.0
    # Fallback for Windows < 10 1607, where GetDpiForWindow is unavailable.
    try:
        gdi32 = ctypes.windll.gdi32
        dc = u32.GetDC(hwnd)
        if not dc:
            return 1.0
        try:
            dpi = int(gdi32.GetDeviceCaps(dc, LOGPIXELSX))
        finally:
            u32.ReleaseDC(hwnd, dc)
        return dpi / 96.0 if 48 <= dpi <= 960 else 1.0
    except Exception:
        return 1.0


class WindowsCaptureBackend:
    """Captures the FISHAO client area on Windows via Win32 + mss."""

    def __init__(self, user32=None, mss_factory=None):
        self._user32 = user32
        self._mss_factory = mss_factory
        self._active = False
        self._sct = None

    def start(self, on_ready=None, on_error=None) -> None:
        self._active = True
        if on_ready is not None:
            on_ready()

    def stop(self) -> None:
        self._active = False
        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None

    def is_ready(self) -> bool:
        return self._active

    def game_state(self) -> GameWindowInfo:
        _, info = find_game_window(self._user32)
        return info

    def _ensure_mss(self):
        if self._sct is not None:
            return self._sct
        if self._mss_factory is not None:
            self._sct = self._mss_factory()
            return self._sct
        import mss

        self._sct = mss.mss()
        return self._sct

    def grab_frame(self) -> CapturedFrame | None:
        if not self._active:
            return None
        hwnd, info = find_game_window(self._user32)
        if not info.running or not info.visible or info.width < 200 or info.height < 200:
            return None

        import numpy as np

        sct = self._ensure_mss()
        region = {
            "left": info.x,
            "top": info.y,
            "width": info.width,
            "height": info.height,
        }
        shot = sct.grab(region)
        # mss returns BGRA bytes; convert to contiguous RGB.
        bgra = np.frombuffer(shot.bgra, dtype=np.uint8).reshape((shot.height, shot.width, 4))
        rgb = bgra[:, :, 2::-1].copy()
        return CapturedFrame(
            rgb=rgb,
            origin_x=info.x,
            origin_y=info.y,
            dpr=window_dpi_scale(hwnd, self._user32),
        )
