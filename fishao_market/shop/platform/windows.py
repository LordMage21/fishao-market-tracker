"""Windows capture and click-through HUD window adapter (Win32 ctypes + mss)."""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from typing import Protocol, cast

from ...types import ImageArray
from .base import (
    CaptureRegion,
    CapturedFrame,
    Cv2Conversion,
    ErrorCallback,
    GameWindowInfo,
    ReadyCallback,
    ScreenCapture,
)

GAME_TITLE_SUBSTRING: str = "FISHAO"
_EXACT_GAME_TITLES: tuple[str, ...] = ("FISHAO - Reborn",)
_EXCLUDED_TITLE_SUBSTRINGS: tuple[str, ...] = (
    "market",
    "wiki",
    "chrome",
    "firefox",
    "edge",
    "brave",
    "opera",
    "discord",
    "explorer",
    "visual studio",
    "code",
    "t3 code",
)

# Win32 window style constants for passive click-through overlays.
GWL_EXSTYLE: int = -20
WS_EX_LAYERED: int = 0x00080000
WS_EX_TRANSPARENT: int = 0x00000020
WS_EX_NOACTIVATE: int = 0x08000000
WS_EX_TOOLWINDOW: int = 0x00000080
WS_EX_TOPMOST: int = 0x00000008

HWND_TOPMOST: int = -1
SWP_NOMOVE: int = 0x0002
SWP_NOSIZE: int = 0x0001
SWP_NOACTIVATE: int = 0x0010
SWP_SHOWWINDOW: int = 0x0040
SWP_FRAMECHANGED: int = 0x0020

# SetWindowDisplayAffinity(): keep the click-through HUD out of screen captures.
WDA_NONE: int = 0x00000000
WDA_MONITOR: int = 0x00000001
WDA_EXCLUDEFROMCAPTURE: int = 0x00000011
LOGPIXELSX: int = 88
MONITOR_DEFAULTTONEAREST: int = 2
MDT_EFFECTIVE_DPI: int = 0


class Win32Function(Protocol):
    """One Win32 entry point resolved dynamically from a ``ctypes`` DLL.

    ``ctypes`` marshals BOOL/HWND/HMONITOR/HDC results as plain integers, so a
    call is modelled as returning ``int``.  Argument checking is intentionally
    left to the explicit ``argtypes`` installed in :func:`_set_signature`.
    """

    def __call__(self, *args: object, **kwargs: object) -> int:
        """Invoke the configured C function."""
        ...


class Win32Dll(Protocol):
    """Dynamic Win32 DLL whose exported functions are looked up by name."""

    def __getattr__(self, name: str) -> Win32Function:
        """Return the entry point ``name`` (for example ``FindWindowW``)."""
        ...


def _optional_function(dll: Win32Dll, name: str) -> Win32Function | None:
    """Return export ``name`` or None when the running Windows version lacks it.

    ``ctypes`` resolves exports lazily, so presence has to be probed with
    ``getattr(..., None)``; the cast restores the type mypy loses for that form.
    """
    return cast(Win32Function | None, getattr(dll, name, None))


def _set_signature(fn: Win32Function, argtypes: list[object], restype: object) -> None:
    """Attach an explicit 32/64-bit-safe ctypes signature to one export."""
    # ctypes stores these on the function object; the protocol models the call,
    # not the mutable ctypes bookkeeping attributes.
    setattr(fn, "argtypes", argtypes)
    setattr(fn, "restype", restype)


class _POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
        ("szDevice", ctypes.c_wchar * 32),
    ]


# Factory for the ``EnumWindows`` callback type.  ``WINFUNCTYPE`` only exists on
# Windows; ``CFUNCTYPE`` keeps the module importable (and testable) elsewhere.
_WNDENUMPROC: Callable[[Callable[[int, int], bool]], object] = getattr(
    ctypes, "WINFUNCTYPE", ctypes.CFUNCTYPE
)(
    wintypes.BOOL,
    wintypes.HWND,
    wintypes.LPARAM,
)

_DLL_LOCK: threading.Lock = threading.Lock()
_USER32_DLL: Win32Dll | None = None
_GDI32_DLL: Win32Dll | None = None
_SHCORE_DLL: Win32Dll | None = None
_SHCORE_CHECKED: bool = False


def _configure_user32(u32: Win32Dll) -> Win32Dll:
    """Set explicit 64-bit-safe argtypes and restype on a private user32 WinDLL."""
    specs: dict[str, tuple[list[object], object]] = {
        "FindWindowW": ([wintypes.LPCWSTR, wintypes.LPCWSTR], wintypes.HWND),
        "EnumWindows": ([_WNDENUMPROC, wintypes.LPARAM], wintypes.BOOL),
        "IsWindowVisible": ([wintypes.HWND], wintypes.BOOL),
        "IsIconic": ([wintypes.HWND], wintypes.BOOL),
        "GetWindowTextLengthW": ([wintypes.HWND], ctypes.c_int),
        "GetWindowTextW": ([wintypes.HWND, wintypes.LPWSTR, ctypes.c_int], ctypes.c_int),
        "GetForegroundWindow": ([], wintypes.HWND),
        "GetClientRect": ([wintypes.HWND, ctypes.POINTER(_RECT)], wintypes.BOOL),
        "ClientToScreen": ([wintypes.HWND, ctypes.POINTER(_POINT)], wintypes.BOOL),
        "GetWindowLongPtrW": ([wintypes.HWND, ctypes.c_int], ctypes.c_ssize_t),
        "GetWindowLongW": ([wintypes.HWND, ctypes.c_int], ctypes.c_ssize_t),
        "SetWindowLongPtrW": ([wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t),
        "SetWindowLongW": ([wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t], ctypes.c_ssize_t),
        "SetWindowPos": (
            [
                wintypes.HWND,
                wintypes.HWND,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ],
            wintypes.BOOL,
        ),
        "SetWindowDisplayAffinity": ([wintypes.HWND, wintypes.DWORD], wintypes.BOOL),
        "MonitorFromWindow": ([wintypes.HWND, wintypes.DWORD], wintypes.HMONITOR),
        "GetMonitorInfoW": ([wintypes.HMONITOR, ctypes.POINTER(_MONITORINFOEXW)], wintypes.BOOL),
        "GetDpiForWindow": ([wintypes.HWND], wintypes.UINT),
        "GetDC": ([wintypes.HWND], wintypes.HDC),
        "ReleaseDC": ([wintypes.HWND, wintypes.HDC], ctypes.c_int),
    }
    for name, (argtypes, restype) in specs.items():
        fn = _optional_function(u32, name)
        if fn is not None:
            _set_signature(fn, argtypes, restype)
    return u32


def _configure_gdi32(g32: Win32Dll) -> Win32Dll:
    """Set explicit argtypes and restype on a private gdi32 WinDLL."""
    fn = _optional_function(g32, "GetDeviceCaps")
    if fn is not None:
        _set_signature(fn, [wintypes.HDC, ctypes.c_int], ctypes.c_int)
    return g32


def _configure_shcore(sh: Win32Dll) -> Win32Dll:
    """Set explicit argtypes and restype on a private shcore WinDLL."""
    fn = _optional_function(sh, "GetDpiForMonitor")
    if fn is not None:
        _set_signature(
            fn,
            [
                wintypes.HMONITOR,
                ctypes.c_int,
                ctypes.POINTER(wintypes.UINT),
                ctypes.POINTER(wintypes.UINT),
            ],
            ctypes.c_long,
        )
    return sh


def _get_user32(user32: Win32Dll | None = None) -> Win32Dll | None:
    """Return (and lazily configure) the shared user32 DLL wrapper."""
    global _USER32_DLL
    if user32 is not None:
        return user32
    if sys.platform != "win32":
        return None
    with _DLL_LOCK:
        if _USER32_DLL is None:
            _USER32_DLL = _configure_user32(ctypes.WinDLL("user32", use_last_error=True))
        return _USER32_DLL


def _get_gdi32(gdi32: Win32Dll | None = None) -> Win32Dll | None:
    """Return (and lazily configure) the shared gdi32 DLL wrapper."""
    global _GDI32_DLL
    if gdi32 is not None:
        return gdi32
    if sys.platform != "win32":
        return None
    with _DLL_LOCK:
        if _GDI32_DLL is None:
            _GDI32_DLL = _configure_gdi32(ctypes.WinDLL("gdi32", use_last_error=True))
        return _GDI32_DLL


def _get_shcore(shcore: Win32Dll | None = None) -> Win32Dll | None:
    """Return shcore when this Windows version ships it, else None (cached)."""
    global _SHCORE_DLL, _SHCORE_CHECKED
    if shcore is not None:
        return shcore
    if sys.platform != "win32":
        return None
    with _DLL_LOCK:
        if not _SHCORE_CHECKED:
            _SHCORE_CHECKED = True
            try:
                _SHCORE_DLL = _configure_shcore(ctypes.WinDLL("shcore", use_last_error=True))
            except OSError:
                _SHCORE_DLL = None
        return _SHCORE_DLL


def window_monitor_info(
    hwnd: int,
    user32: Win32Dll | None = None,
) -> tuple[int | None, int | None, str]:
    """Return ``(monitor_left, monitor_top, device_name)`` for ``hwnd``."""
    u32 = _get_user32(user32)
    if u32 is None or not hwnd:
        return None, None, ""
    monitor_from_window = _optional_function(u32, "MonitorFromWindow")
    get_monitor_info = _optional_function(u32, "GetMonitorInfoW")
    if not callable(monitor_from_window) or not callable(get_monitor_info):
        return None, None, ""
    try:
        hmon = monitor_from_window(hwnd, MONITOR_DEFAULTTONEAREST)
        if not hmon:
            return None, None, ""
        info = _MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(_MONITORINFOEXW)
        if not get_monitor_info(hmon, ctypes.byref(info)):
            return None, None, ""
        return int(info.rcMonitor.left), int(info.rcMonitor.top), str(info.szDevice)
    except Exception:
        return None, None, ""


def find_game_window(
    user32: Win32Dll | None = None,
    title_hint: str = GAME_TITLE_SUBSTRING,
) -> tuple[int | None, GameWindowInfo]:
    """Locate the running ``FISHAO - Reborn`` window via Win32 ``EnumWindows``."""
    u32 = _get_user32(user32)
    if u32 is None:
        return None, GameWindowInfo(running=False)

    found_hwnd: list[int] = []
    hint_lower = title_hint.lower()

    # Exact fast-path first (visible windows only), then EnumWindows fallback.
    for exact_title in _EXACT_GAME_TITLES:
        if hint_lower not in exact_title.lower():
            continue
        exact = u32.FindWindowW(None, exact_title)
        if exact and u32.IsWindowVisible(exact):
            found_hwnd.append(int(exact))
            break

    if not found_hwnd:

        def callback(hwnd: int, _lparam: int) -> bool:
            if not u32.IsWindowVisible(hwnd):
                return True
            length = u32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            u32.GetWindowTextW(hwnd, buf, length + 1)
            title_lower = buf.value.lower()
            if hint_lower in title_lower and not any(
                excluded in title_lower for excluded in _EXCLUDED_TITLE_SUBSTRINGS
            ):
                found_hwnd.append(int(hwnd))
                return False
            return True

        cb = _WNDENUMPROC(callback)
        u32.EnumWindows(cb, 0)

    if not found_hwnd:
        return None, GameWindowInfo(running=False)

    return _info_for_hwnd(found_hwnd[0], u32)


def _info_for_hwnd(
    hwnd: int,
    user32: Win32Dll | None = None,
) -> tuple[int | None, GameWindowInfo]:
    """Build ``GameWindowInfo`` for a known ``hwnd`` (fresh client rect/monitor)."""
    u32 = _get_user32(user32)
    if u32 is None or not hwnd:
        return None, GameWindowInfo(running=False)
    hwnd = int(hwnd)
    visible = bool(u32.IsWindowVisible(hwnd)) and not bool(u32.IsIconic(hwnd))
    fg_hwnd = u32.GetForegroundWindow()
    foreground = (int(fg_hwnd) == hwnd) if fg_hwnd else False

    rect = _RECT()
    if not u32.GetClientRect(hwnd, ctypes.byref(rect)):
        return hwnd, GameWindowInfo(running=True, visible=visible, focused=foreground)

    top_left = _POINT(rect.left, rect.top)
    if not u32.ClientToScreen(hwnd, ctypes.byref(top_left)):
        return None, GameWindowInfo(running=False)

    width = max(0, int(rect.right - rect.left))
    height = max(0, int(rect.bottom - rect.top))
    monitor_origin_x, monitor_origin_y, monitor_name = window_monitor_info(hwnd, user32=u32)
    return hwnd, GameWindowInfo(
        running=True,
        visible=visible and width > 0 and height > 0,
        focused=foreground,
        x=int(top_left.x),
        y=int(top_left.y),
        width=width,
        height=height,
        monitor_origin_x=monitor_origin_x,
        monitor_origin_y=monitor_origin_y,
        monitor_name=monitor_name,
    )


def apply_click_through(hwnd: int, user32: Win32Dll | None = None) -> bool:
    """Apply Win32 topmost, no-activate, click-through extended window styles."""
    u32 = _get_user32(user32)
    if u32 is None or not hwnd:
        return False
    get_long = _optional_function(u32, "GetWindowLongPtrW") or u32.GetWindowLongW
    set_long = _optional_function(u32, "SetWindowLongPtrW") or u32.SetWindowLongW
    ex_style = int(get_long(hwnd, GWL_EXSTYLE))
    # Do not OR WS_EX_LAYERED onto a Qt 6 D3D11/QRhi transparent window without
    # layered attributes: leave WS_EX_LAYERED exactly as Qt set (or did not set).
    desired = ex_style | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
    set_last_error = cast(
        Callable[[int], None] | None, getattr(ctypes, "set_last_error", None)
    )
    if callable(set_last_error):
        set_last_error(0)
    res = set_long(hwnd, GWL_EXSTYLE, desired)
    get_last_error = cast(
        Callable[[], int] | None, getattr(ctypes, "get_last_error", None)
    )
    err = int(get_last_error()) if callable(get_last_error) else 0
    if res == 0 and err != 0:
        return False
    pos_ok = u32.SetWindowPos(
        hwnd,
        wintypes.HWND(HWND_TOPMOST),
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_FRAMECHANGED,
    )
    if not pos_ok:
        return False
    return True


def assert_topmost_no_activate(hwnd: int, user32: Win32Dll | None = None) -> bool:
    """Re-assert TOPMOST z-order without stealing focus or modifying window styles."""
    u32 = _get_user32(user32)
    if u32 is None or not hwnd:
        return False
    try:
        return bool(
            u32.SetWindowPos(
                hwnd,
                wintypes.HWND(HWND_TOPMOST),
                0,
                0,
                0,
                0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE,
            )
        )
    except Exception:
        return False


def exclude_from_capture_mode(hwnd: int, user32: Win32Dll | None = None) -> str | None:
    """Apply capture-exclusion affinity and report the exact mode achieved.

    Returns ``"excluded"`` when ``WDA_EXCLUDEFROMCAPTURE`` (Windows 10 2004+)
    succeeded, ``"monitor"`` when only the older ``WDA_MONITOR`` fallback
    succeeded (the window appears as a black rectangle in captures), or
    ``None`` when neither call succeeded.
    """
    u32 = _get_user32(user32)
    if u32 is None or not hwnd:
        return None
    try:
        set_affinity = _optional_function(u32, "SetWindowDisplayAffinity")
        if set_affinity is None:
            return None
        if bool(set_affinity(hwnd, WDA_EXCLUDEFROMCAPTURE)):
            return "excluded"
        if bool(set_affinity(hwnd, WDA_MONITOR)):
            return "monitor"
        return None
    except Exception:
        return None


def exclude_from_capture(hwnd: int, user32: Win32Dll | None = None) -> bool:
    """Hide the HUD window from ``mss``/BitBlt captures to prevent feedback loops.

    ``WDA_EXCLUDEFROMCAPTURE`` requires Windows 10 2004+; older systems fall back
    to ``WDA_MONITOR`` (the window shows up black in captures but is still visible
    on screen).
    """
    return exclude_from_capture_mode(hwnd, user32=user32) is not None


def window_dpi_scale(
    hwnd: int,
    user32: Win32Dll | None = None,
    gdi32: Win32Dll | None = None,
    shcore: Win32Dll | None = None,
) -> float:
    """Return the physical/logical pixel ratio of the monitor hosting ``hwnd``."""
    u32 = _get_user32(user32)
    if u32 is None or not hwnd:
        return 1.0

    # 1. Monitor effective DPI via shcore.GetDpiForMonitor (accurate per-monitor).
    sh = _get_shcore(shcore)
    if sh is not None:
        monitor_from_window = _optional_function(u32, "MonitorFromWindow")
        get_dpi_for_monitor = _optional_function(sh, "GetDpiForMonitor")
        if callable(monitor_from_window) and callable(get_dpi_for_monitor):
            try:
                hmon = monitor_from_window(hwnd, MONITOR_DEFAULTTONEAREST)
                if hmon:
                    dpi_x = wintypes.UINT()
                    dpi_y = wintypes.UINT()
                    hr = int(get_dpi_for_monitor(hmon, MDT_EFFECTIVE_DPI, ctypes.byref(dpi_x), ctypes.byref(dpi_y)))
                    if hr == 0 and 48 <= int(dpi_x.value) <= 960:
                        return int(dpi_x.value) / 96.0
            except Exception:
                pass

    # 2. Per-window DPI (Windows 10 1607+).
    get_dpi = _optional_function(u32, "GetDpiForWindow")
    if callable(get_dpi):
        try:
            dpi = int(get_dpi(hwnd))
            if 48 <= dpi <= 960:
                return dpi / 96.0
        except Exception:
            pass

    # 3. Legacy GDI desktop DC fallback.
    g32 = _get_gdi32(gdi32)
    if g32 is None:
        return 1.0
    try:
        dc = u32.GetDC(0)
        if not dc:
            return 1.0
        try:
            dpi = int(g32.GetDeviceCaps(dc, LOGPIXELSX))
        finally:
            u32.ReleaseDC(0, dc)
        return dpi / 96.0 if 48 <= dpi <= 960 else 1.0
    except Exception:
        return 1.0


class WindowsCaptureBackend:
    """Captures the FISHAO client area on Windows via Win32 + mss."""

    def __init__(
        self,
        user32: Win32Dll | None = None,
        mss_factory: Callable[[], ScreenCapture] | None = None,
    ) -> None:
        """Store the injectable Win32/mss hooks used by tests and the worker."""
        self._user32 = user32
        self._mss_factory = mss_factory
        self._active = False
        self._sct: ScreenCapture | None = None
        self._sct_lock = threading.Lock()
        self._sct_thread_id: int | None = None
        self._close_pending = False
        self._cached_hwnd: int | None = None
        self._cached_at: float = 0.0
        self._dpi_cache: dict[tuple[int, str, int | None, int | None], float] = {}
        self._seq: int = 0

    def start(
        self,
        on_ready: ReadyCallback | None = None,
        on_error: ErrorCallback | None = None,
    ) -> None:
        """Mark capture active; the mss session opens lazily on the worker thread."""
        with self._sct_lock:
            self._active = True
        if on_ready is not None:
            on_ready()

    def stop(self) -> None:
        """Stop capturing and close the mss session on the thread that owns it."""
        with self._sct_lock:
            self._active = False
            if self._sct is not None:
                if threading.get_ident() == self._sct_thread_id:
                    try:
                        self._sct.close()
                    except Exception:
                        pass
                    self._sct = None
                    self._sct_thread_id = None
                    self._close_pending = False
                else:
                    # mss instances own thread-local GDI handles; close on the worker thread.
                    self._close_pending = True

    def release_worker_resources(self) -> None:
        """Close worker-owned ``mss`` resources on the capture worker thread."""
        with self._sct_lock:
            if self._sct is not None and (not self._active or self._close_pending):
                try:
                    self._sct.close()
                except Exception:
                    pass
                self._sct = None
                self._sct_thread_id = None
                self._close_pending = False

    def is_ready(self) -> bool:
        """Return True while :meth:`start` has not been undone by :meth:`stop`."""
        return self._active

    def game_state(self) -> GameWindowInfo:
        """Locate the game window and cache the handle for the next frame grab."""
        hwnd, info = find_game_window(self._user32)
        if hwnd:
            self._cached_hwnd = int(hwnd)
            self._cached_at = time.monotonic()
        else:
            self._cached_hwnd = None
            self._cached_at = 0.0
        return info

    def _dpi_scale_cached(self, hwnd: int, info: GameWindowInfo) -> float:
        """Return the DPI ratio cached per window and monitor geometry."""
        key = (hwnd, info.monitor_name, info.monitor_origin_x, info.monitor_origin_y)
        if key not in self._dpi_cache:
            self._dpi_cache[key] = window_dpi_scale(hwnd, self._user32)
        return self._dpi_cache[key]

    def _ensure_mss(self) -> ScreenCapture:
        """Return the thread-local mss session, opening it on first use."""
        current_tid = threading.get_ident()
        if self._sct is not None:
            if self._close_pending and self._sct_thread_id == current_tid:
                try:
                    self._sct.close()
                except Exception:
                    pass
                self._sct = None
                self._sct_thread_id = None
                self._close_pending = False
            else:
                return self._sct
        if self._mss_factory is not None:
            self._sct = self._mss_factory()
        else:
            import mss

            mss_cls = getattr(mss, "MSS", mss.mss)
            # mss.ScreenShot and our ScreenCapture/Screenshot protocols describe
            # the same runtime shape; the explicit cast documents the adapter.
            self._sct = cast(ScreenCapture, mss_cls())
        self._sct_thread_id = current_tid
        self._close_pending = False
        return self._sct

    def grab_frame(self) -> CapturedFrame | None:
        """Capture the game client area as an RGB frame, or None when unavailable."""
        if not self._active:
            return None
        hwnd: int | None = None
        info: GameWindowInfo | None = None
        now = time.monotonic()
        u32 = _get_user32(self._user32)
        if self._cached_hwnd and (now - self._cached_at) < 0.1 and u32 is not None:
            try:
                visible = bool(u32.IsWindowVisible(self._cached_hwnd))
            except Exception:
                visible = False
            if visible:
                hwnd, info = _info_for_hwnd(self._cached_hwnd, u32)
        if info is None:
            hwnd, info = find_game_window(self._user32)
            if hwnd:
                self._cached_hwnd = int(hwnd)
                self._cached_at = now
            else:
                self._cached_hwnd = None
                self._cached_at = 0.0
        if not info.running or not info.visible or info.width < 200 or info.height < 200:
            return None

        import numpy as np

        region: CaptureRegion = {
            "left": info.x,
            "top": info.y,
            "width": info.width,
            "height": info.height,
        }
        with self._sct_lock:
            if not self._active:
                return None
            sct = self._ensure_mss()
            shot = sct.grab(region)

        # mss ScreenShot exposes __array_interface__ (BGRA); fall back to raw bytes for mocks.
        if isinstance(getattr(shot, "__array_interface__", None), dict):
            bgra = np.asarray(cast(ImageArray, shot))
        else:
            bgra = np.frombuffer(shot.bgra, dtype=np.uint8).reshape((shot.height, shot.width, 4))
        rgb: ImageArray
        try:
            from ..ocr import _import_cv2

            cv2 = cast(Cv2Conversion | None, _import_cv2())
            rgb = cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGB) if cv2 is not None else bgra[:, :, 2::-1].copy()
        except Exception:
            rgb = bgra[:, :, 2::-1].copy()
        self._seq += 1
        return CapturedFrame(
            rgb=rgb,
            origin_x=info.x,
            origin_y=info.y,
            # ``info`` describes a live window here, so the cached handle exists
            # too (a missing handle always yields running=False above).
            dpr=self._dpi_scale_cached(cast(int, hwnd), info),
            monitor_origin_x=info.monitor_origin_x,
            monitor_origin_y=info.monitor_origin_y,
            monitor_name=info.monitor_name,
            frame_seq=self._seq,
            captured_at=time.monotonic(),
        )
