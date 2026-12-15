"""System-wide HUD shortcut backends.

The backends register exactly one shortcut. They never install a global
keyboard hook, so the application does not receive other key presses.

Windows uses ``RegisterHotKey`` (WM_HOTKEY only), X11 uses ``XGrabKey`` on the
root window (only the grabbed combination is delivered), and Wayland uses the
``org.freedesktop.portal.GlobalShortcuts`` portal (only ``Activated`` for the
bound shortcut).  No keyboard hook is used on any platform.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
from collections.abc import Iterable
from pathlib import Path
from typing import Callable, Protocol

DEFAULT_HOTKEY = "Ctrl+Alt+H"
PORTAL_APP_ID = "net.fishao.Market"


def _desktop_entry_dirs() -> list[Path]:
    xdg_data_home = Path(os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share"))
    dirs = [xdg_data_home / "applications"]
    raw_dirs = os.environ.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share"
    for entry in raw_dirs.split(":"):
        if entry:
            dirs.append(Path(entry) / "applications")
    return dirs


def ensure_portal_desktop_entry(
    app_id: str = PORTAL_APP_ID,
    *,
    search_dirs: Iterable[Path] | None = None,
    executable: str | None = None,
) -> Path | None:
    """Ensure a minimal ``<app_id>.desktop`` exists for unsandboxed Wayland portals.

    ``org.freedesktop.host.portal.Registry.Register`` looks up the app ID via
    ``GDesktopAppInfo`` and rejects unknown IDs.  When FishaoMarket is run from
    a portable bundle or source tree without a system desktop entry, create a
    hidden (``NoDisplay=true``) user entry so ``GlobalShortcuts`` and
    ``ScreenCast`` can associate permissions with ``app_id``.
    """
    dirs = list(search_dirs) if search_dirs is not None else _desktop_entry_dirs()
    filename = f"{app_id}.desktop"
    for directory in dirs:
        candidate = directory / filename
        if candidate.is_file():
            return candidate
    if not dirs:
        return None
    target = dirs[0] / filename
    exec_path = executable or sys.executable or "FishaoMarket"
    if " " in exec_path:
        escaped = exec_path.replace("\\", "\\\\").replace('"', '\\"')
        exec_line = f'"{escaped}"'
    else:
        exec_line = exec_path
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Name=FISHAO Market\n"
        "Comment=Offline fish market price journal\n"
        f"Exec={exec_line}\n"
        "NoDisplay=true\n"
    )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        return target
    except OSError:
        return None


def register_portal_app_id(
    conn,
    app_id: str = PORTAL_APP_ID,
    *,
    search_dirs: Iterable[Path] | None = None,
) -> bool:
    """Register ``app_id`` on ``org.freedesktop.host.portal.Registry`` if available.

    Sandboxed apps (Flatpak/Snap) already carry an app ID and older portals may
    not expose ``Registry``; non-fatal errors are ignored so those setups keep
    working unchanged.
    """
    ensure_portal_desktop_entry(app_id, search_dirs=search_dirs)
    try:
        from jeepney import DBusAddress, MessageType, new_method_call

        registry = DBusAddress(
            "/org/freedesktop/portal/desktop",
            bus_name="org.freedesktop.portal.Desktop",
            interface="org.freedesktop.host.portal.Registry",
        )
        reply = conn.send_and_get_reply(new_method_call(registry, "Register", "sa{sv}", (app_id, {})))
        return reply.header.message_type == MessageType.method_return
    except Exception:
        return False


def _bound_shortcut_trigger(result: dict, shortcut_id: str) -> str | None:
    """Extract the bound trigger description for ``shortcut_id`` from a portal reply."""
    entry = result.get("shortcuts")
    shortcuts = entry[1] if isinstance(entry, tuple) and len(entry) == 2 else entry
    if not isinstance(shortcuts, (list, tuple)):
        return None
    for item in shortcuts:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        if str(item[0]) != shortcut_id:
            continue
        props = item[1] if isinstance(item[1], dict) else {}
        trig = props.get("trigger_description")
        if isinstance(trig, tuple) and len(trig) == 2:
            trig = trig[1]
        text = str(trig).strip() if trig else ""
        if text:
            return text
    return None


class HotkeyBackend(Protocol):
    """Minimal contract used by :class:`ShopHudService`."""

    text: str
    error: str
    available: bool

    def register(
        self,
        callback: Callable[[], None],
        on_error: Callable[[str], None] | None = None,
    ) -> bool:
        """Start delivering only the configured shortcut, if possible."""

    def unregister(self) -> None:
        """Stop delivering the shortcut and release the OS registration."""


class UnavailableHotkeyBackend:
    """Explicit no-op backend for platforms without a supported shortcut API."""

    def __init__(self, reason: str, text: str = DEFAULT_HOTKEY):
        self.text = text
        self.error = reason
        self.available = False

    def register(
        self,
        callback: Callable[[], None],
        on_error: Callable[[str], None] | None = None,
    ) -> bool:
        return False

    def unregister(self) -> None:
        return None


class WindowsHotkeyBackend:
    """RegisterHotKey-based backend (no keyboard hook, no key logging)."""

    HOTKEY_ID = 0x4A48  # "JH"
    WM_HOTKEY = 0x0312
    VK_H = 0x48
    MOD_ALT = 0x0001
    MOD_CONTROL = 0x0002
    MOD_NOREPEAT = 0x4000

    def __init__(self, user32=None, app=None, text: str = DEFAULT_HOTKEY):
        self.text = text
        self.error = ""
        self.available = sys.platform == "win32" or user32 is not None
        self._user32 = user32
        self._app = app
        self._filter = None
        self._callback: Callable[[], None] | None = None
        self._registered = False

    def _user32_api(self):
        if self._user32 is None:
            if sys.platform != "win32":
                return None
            from ctypes import wintypes

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.RegisterHotKey.argtypes = [
                wintypes.HWND,
                ctypes.c_int,
                wintypes.UINT,
                wintypes.UINT,
            ]
            user32.RegisterHotKey.restype = wintypes.BOOL
            user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.UnregisterHotKey.restype = wintypes.BOOL
            self._user32 = user32
        return self._user32

    def register(
        self,
        callback: Callable[[], None],
        on_error: Callable[[str], None] | None = None,
    ) -> bool:
        if self._registered:
            return True
        self.error = ""
        user32 = self._user32_api()
        if user32 is None:
            self.available = False
            self.error = "RegisterHotKey is available only on Windows."
            return False

        modifiers = self.MOD_CONTROL | self.MOD_ALT | self.MOD_NOREPEAT
        if not user32.RegisterHotKey(None, self.HOTKEY_ID, modifiers, self.VK_H):
            code = 0
            try:
                code = int(ctypes.get_last_error())
            except Exception:
                pass
            if code == 1409:
                self.error = "The shortcut is already registered by another application."
            else:
                self.error = f"RegisterHotKey failed (error {code or 'unknown'})."
            return False

        app = self._app
        if app is None:
            from PySide6.QtCore import QCoreApplication

            app = QCoreApplication.instance()
        if app is None:
            user32.UnregisterHotKey(None, self.HOTKEY_ID)
            self.error = "The Qt application is not available."
            return False

        self._callback = callback
        try:
            self._filter = _make_windows_hotkey_filter(self)
            app.installNativeEventFilter(self._filter)
        except Exception as exc:
            self._filter = None
            self._callback = None
            user32.UnregisterHotKey(None, self.HOTKEY_ID)
            self.error = f"The Qt native event filter could not be installed: {exc}"
            return False
        self._registered = True
        self.available = True
        return True

    def unregister(self) -> None:
        if not self._registered:
            return
        self._registered = False
        app = self._app
        if app is None:
            from PySide6.QtCore import QCoreApplication

            app = QCoreApplication.instance()
        if app is not None and self._filter is not None:
            try:
                app.removeNativeEventFilter(self._filter)
            except Exception:
                pass
        user32 = self._user32_api()
        if user32 is not None:
            try:
                user32.UnregisterHotKey(None, self.HOTKEY_ID)
            except Exception:
                pass
        self._filter = None
        self._callback = None

    def _activated(self) -> None:
        if self._registered and self._callback is not None:
            self._callback()


def _make_windows_hotkey_filter(backend: WindowsHotkeyBackend):
    """Build a QAbstractNativeEventFilter for Windows WM_HOTKEY messages.

    Imported lazily so this module remains importable on non-Windows systems.
    """
    from PySide6.QtCore import QAbstractNativeEventFilter

    class _WindowsHotkeyFilter(QAbstractNativeEventFilter):
        def nativeEventFilter(self, eventType, message):
            try:
                kind = bytes(eventType)
            except Exception:
                kind = eventType
            if kind not in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
                return False, 0
            try:
                from ctypes import wintypes

                raw = int(message)
                if not raw:
                    return False, 0
                msg = ctypes.cast(ctypes.c_void_p(raw), ctypes.POINTER(wintypes.MSG)).contents
                if (
                    int(msg.message) == WindowsHotkeyBackend.WM_HOTKEY
                    and int(msg.wParam) == WindowsHotkeyBackend.HOTKEY_ID
                ):
                    backend._activated()
                    return True, 0
            except Exception:
                pass
            return False, 0

    return _WindowsHotkeyFilter()


class X11HotkeyBackend:
    """XGrabKey-based backend for X11 (only the configured key is delivered)."""

    def __init__(self, text: str = DEFAULT_HOTKEY):
        self.text = text
        self.error = ""
        self.available = False
        self._display = None
        self._keycode = 0
        self._modifiers: list[int] = []
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._callback: Callable[[], None] | None = None

    def register(
        self,
        callback: Callable[[], None],
        on_error: Callable[[str], None] | None = None,
    ) -> bool:
        if self._thread is not None:
            return True
        self.error = ""
        if not sys.platform.startswith("linux"):
            self.error = "XGrabKey is available only on Linux."
            return False
        if _is_wayland_session():
            self.error = "Use the Wayland GlobalShortcuts portal instead."
            return False
        try:
            from Xlib import X, XK, display
            from Xlib.error import BadAccess, DisplayError
        except ImportError:
            self.error = "python-xlib is not installed."
            return False

        try:
            d = display.Display()
            root = d.screen().root
            keycode = d.keysym_to_keycode(XK.string_to_keysym("h"))
            if not keycode:
                d.close()
                self.error = "The H key is not available on this X11 layout."
                return False
            modifiers = X.ControlMask | X.Mod1Mask
            # Grab with the usual NumLock/CapsLock combinations so the shortcut
            # also works while those modifiers are active.
            grabs = [modifiers | extra for extra in (0, X.LockMask, X.Mod2Mask, X.LockMask | X.Mod2Mask)]
            for mods in grabs:
                root.grab_key(keycode, mods, False, X.GrabModeAsync, X.GrabModeAsync)
            d.sync()
        except (BadAccess, DisplayError, OSError) as exc:
            try:
                d.close()  # type: ignore[name-defined]
            except Exception:
                pass
            self.error = f"The shortcut could not be grabbed: {exc}"
            return False

        self._display = d
        self._keycode = keycode
        self._modifiers = grabs
        self._callback = callback
        self._stop.clear()
        self._thread = threading.Thread(target=self._read_events, name="fishao-hotkey", daemon=True)
        self._thread.start()
        self.available = True
        return True

    def _read_events(self) -> None:
        from Xlib import X

        d = self._display
        if d is None:
            return
        pressed = False
        try:
            while not self._stop.is_set():
                while d.pending_events():
                    event = d.next_event()
                    if event.type == X.KeyPress and not pressed:
                        pressed = True
                        callback = self._callback
                        if callback is not None:
                            callback()
                    elif event.type == X.KeyRelease:
                        pressed = False
                self._stop.wait(0.05)
        finally:
            try:
                root = d.screen().root
                for mods in self._modifiers:
                    root.ungrab_key(self._keycode, mods)
                d.sync()
            except Exception:
                pass
            try:
                d.close()
            except Exception:
                pass
            self._display = None
            self._thread = None
            self.available = False

    def unregister(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2.0)
        self._callback = None
        self._thread = None


class WaylandHotkeyBackend:
    """xdg-desktop-portal GlobalShortcuts backend.

    The portal shows the compositor's own shortcut dialog and only delivers
    ``Activated`` for the bound shortcut.  It does not expose other key
    presses.  Registration is asynchronous because the portal may ask the user
    for confirmation; failures are reported through ``on_error``.
    """

    def __init__(self, text: str = DEFAULT_HOTKEY):
        self.text = text
        self.error = ""
        self.available = True
        self._callback: Callable[[], None] | None = None
        self._on_error: Callable[[str], None] | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._conn = None
        self._session_path: str | None = None

    def register(
        self,
        callback: Callable[[], None],
        on_error: Callable[[str], None] | None = None,
    ) -> bool:
        if self._thread is not None:
            return True
        if not _is_wayland_session():
            self.available = False
            self.error = "Wayland session is not active."
            return False
        self._callback = callback
        self._on_error = on_error
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="fishao-portal-hotkey", daemon=True)
        self._thread.start()
        return True

    def _portal_request(self, conn, portal, dbus_daemon, method, signature, body, token, timeout=90.0):
        from jeepney import MatchRule, MessageType, new_method_call

        req_path = f"/org/freedesktop/portal/desktop/request/{conn.unique_name.lstrip(':').replace('.', '_')}/{token}"
        rule = MatchRule(
            type="signal",
            sender="org.freedesktop.portal.Desktop",
            interface="org.freedesktop.portal.Request",
            member="Response",
            path=req_path,
        )
        conn.send_and_get_reply(new_method_call(dbus_daemon, "AddMatch", "s", (rule.serialise(),)))
        reply = conn.send_and_get_reply(new_method_call(portal, method, signature, body))
        if reply.header.message_type != MessageType.method_return:
            raise RuntimeError(f"Portal {method} failed: {reply.body}")
        waited = 0.0
        while not self._stop.is_set() and waited < timeout:
            try:
                msg = conn.receive(timeout=0.5)
            except TimeoutError:
                waited += 0.5
                continue
            if (
                msg.header.message_type == MessageType.signal
                and msg.header.fields.get(1) == req_path
                and msg.header.fields.get(3) == "Response"
            ):
                return msg.body
        raise RuntimeError("The global shortcut request was cancelled or timed out.")

    def _run(self) -> None:
        try:
            from jeepney import DBusAddress, MatchRule, MessageType, new_method_call
            from jeepney.io.blocking import open_dbus_connection

            conn = open_dbus_connection(bus="SESSION", enable_fds=False)
            self._conn = conn
            # Unsandboxed apps on Wayland must register an app ID with the host
            # portal before GlobalShortcuts.CreateSession will accept them.
            register_portal_app_id(conn)
            portal = DBusAddress(
                "/org/freedesktop/portal/desktop",
                bus_name="org.freedesktop.portal.Desktop",
                interface="org.freedesktop.portal.GlobalShortcuts",
            )
            dbus_daemon = DBusAddress(
                "/org/freedesktop/DBus",
                "org.freedesktop.DBus",
                "org.freedesktop.DBus",
            )
            token = "fishao_" + os.urandom(4).hex()
            code, result = self._portal_request(
                conn,
                portal,
                dbus_daemon,
                "CreateSession",
                "a{sv}",
                ({"handle_token": ("s", token), "session_handle_token": ("s", "s_" + token)},),
                token,
                timeout=20.0,
            )
            if code != 0 or "session_handle" not in result:
                raise RuntimeError("GlobalShortcuts CreateSession was rejected.")
            session_entry = result["session_handle"]
            self._session_path = session_entry[1] if isinstance(session_entry, tuple) else str(session_entry)

            # Always invoke BindShortcuts for every session, even when the
            # compositor already remembers the binding: xdg-desktop-portal-kde
            # (6.7.4+) activates the shortcut in kglobalaccel only on
            # BindShortcuts, and returns immediately without re-opening the
            # confirmation dialog for an already-bound shortcut.
            token = "fishao_" + os.urandom(4).hex()
            shortcuts = [
                (
                    "toggle-hud",
                    {
                        "description": ("s", "Show or hide the Fishmarket HUD"),
                        "preferred_trigger": ("s", "CTRL+ALT+h"),
                    },
                )
            ]
            code, bind_res = self._portal_request(
                conn,
                portal,
                dbus_daemon,
                "BindShortcuts",
                "oa(sa{sv})sa{sv}",
                (
                    self._session_path,
                    shortcuts,
                    "",
                    {"handle_token": ("s", token)},
                ),
                token,
                timeout=120.0,
            )
            if code != 0:
                raise RuntimeError("GlobalShortcuts BindShortcuts was rejected.")
            bound_trigger = _bound_shortcut_trigger(bind_res, "toggle-hud")
            if bound_trigger:
                self.text = bound_trigger

            rule = MatchRule(
                type="signal",
                sender="org.freedesktop.portal.Desktop",
                interface="org.freedesktop.portal.GlobalShortcuts",
                member="Activated",
            )
            conn.send_and_get_reply(new_method_call(dbus_daemon, "AddMatch", "s", (rule.serialise(),)))

            self.available = True
            while not self._stop.is_set():
                try:
                    msg = conn.receive(timeout=0.5)
                except TimeoutError:
                    continue
                if msg.header.message_type != MessageType.signal:
                    continue
                if msg.header.fields.get(2) != "org.freedesktop.portal.GlobalShortcuts":
                    continue
                if msg.header.fields.get(3) != "Activated":
                    continue
                if not msg.body:
                    continue
                session_handle = str(msg.body[0])
                shortcut_id = str(msg.body[1]) if len(msg.body) > 1 else ""
                if (
                    session_handle == self._session_path
                    and shortcut_id == "toggle-hud"
                    and self._callback is not None
                ):
                    self._callback()
        except Exception as exc:
            self.error = str(exc) or repr(exc)
            self.available = False
            if self._on_error is not None and not self._stop.is_set():
                try:
                    self._on_error(self.error)
                except Exception:
                    pass
        finally:
            try:
                if self._conn is not None and self._session_path:
                    from jeepney import DBusAddress, new_method_call

                    session = DBusAddress(
                        self._session_path,
                        bus_name="org.freedesktop.portal.Desktop",
                        interface="org.freedesktop.portal.Session",
                    )
                    self._conn.send(new_method_call(session, "Close"))
            except Exception:
                pass
            try:
                if self._conn is not None:
                    self._conn.close()
            except Exception:
                pass
            self._conn = None
            self._session_path = None
            self._thread = None

    def unregister(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=3.0)
        self._callback = None
        self._on_error = None
        self._thread = None


def _is_wayland_session() -> bool:
    return bool(os.environ.get("WAYLAND_DISPLAY")) and os.environ.get("XDG_SESSION_TYPE", "wayland") != "x11"


def create_hotkey_backend() -> HotkeyBackend:
    """Return the best available backend without registering anything yet."""
    if sys.platform == "win32":
        return WindowsHotkeyBackend()
    if sys.platform.startswith("linux"):
        if _is_wayland_session():
            return WaylandHotkeyBackend()
        return X11HotkeyBackend()
    return UnavailableHotkeyBackend("Global HUD shortcut is not supported on this platform.")
