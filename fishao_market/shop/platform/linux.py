"""Linux capture adapter: KDE/Wayland ScreenCast portal + PipeWire/GStreamer, X11 fallback."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import IO, Protocol, SupportsInt, TypeAlias, cast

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
from .hotkey import DBusConnection, PortalBody, PortalReply

_PORTAL_BUS: str = "org.freedesktop.portal.Desktop"
_PORTAL_PATH: str = "/org/freedesktop/portal/desktop"
_SCREENCAST_IFACE: str = "org.freedesktop.portal.ScreenCast"
_REQUEST_IFACE: str = "org.freedesktop.portal.Request"
_SESSION_IFACE: str = "org.freedesktop.portal.Session"

# One ``(node_id, properties)`` entry of the ScreenCast ``streams`` reply.
PortalStream: TypeAlias = tuple[int, dict[str, object]]


class MonitorCapture(ScreenCapture, Protocol):
    """``mss`` session that also lists monitors for the X11 fallback."""

    @property
    def monitors(self) -> Sequence[CaptureRegion]:
        """Return monitor regions (index 0 is the union of all monitors)."""
        ...


class _PortalFileDescriptor(Protocol):
    """Unix FD wrapper (jeepney ``FileDescriptor``) returned by the portal."""

    def fileno(self) -> int:
        """Return the raw descriptor number."""
        ...

    def close(self) -> None:
        """Close the wrapper's copy of the descriptor."""
        ...


def is_fishao_running(proc_root: Path = Path("/proc")) -> bool:
    """Cheap Phase 0 check: scan /proc for the running FISHAO client process."""
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return False
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if b"fishaogame.exe" in raw.lower():
            return True
    return False


def read_next_ppm_frame(stream: IO[bytes]) -> ImageArray | None:
    """Read one binary PPM (P6) RGB image from a binary stream, returning ndarray or None."""
    import numpy as np

    tokens: list[bytes] = []
    while len(tokens) < 4:
        ch = stream.read(1)
        if not ch:
            return None
        if ch in b" \t\r\n":
            continue
        if ch == b"#":
            stream.readline()
            continue
        buf = bytearray(ch)
        while True:
            nxt = stream.read(1)
            if not nxt or nxt in b" \t\r\n":
                break
            buf.extend(nxt)
        tokens.append(bytes(buf))
        if len(tokens) == 1 and tokens[0] != b"P6":
            return None

    try:
        width = int(tokens[1])
        height = int(tokens[2])
        maxval = int(tokens[3])
    except ValueError:
        return None
    if width <= 0 or height <= 0 or maxval != 255:
        return None

    expected = width * height * 3
    payload = bytearray(expected)
    view = memoryview(payload)
    filled = 0
    while filled < expected:
        chunk = stream.read(expected - filled)
        if not chunk:
            return None
        view[filled:filled + len(chunk)] = chunk
        filled += len(chunk)
    # ``payload`` is a fresh owned bytearray per frame, so the ndarray view is
    # writable and safe to hand out without a redundant 6-11 MB copy. No
    # caller mutates captured frames in-place (detector/service only read).
    return np.frombuffer(payload, dtype=np.uint8).reshape((height, width, 3))


def _gst_pipeline_cmd(pw_fd: int, node_id: int, max_fps: int | None = None) -> list[str]:
    """Build the ``gst-launch-1.0`` argv for the PipeWire ScreenCast stream.

    Leaky single-buffer queues before the rate limiter and before ``pnmenc``
    keep frames from backing up into a stale backlog; the reader always sees
    the newest frame. ``max_fps`` defaults to ``FISHAO_HUD_CAPTURE_FPS`` or 60;
    a value <= 0 omits the ``videorate`` framerate cap entirely.
    """
    if max_fps is None:
        raw = os.environ.get("FISHAO_HUD_CAPTURE_FPS")
        try:
            max_fps = int(raw) if raw is not None else 60
        except (TypeError, ValueError):
            max_fps = 60
    cmd = [
        "gst-launch-1.0",
        "-q",
        "pipewiresrc",
        f"fd={pw_fd}",
        f"path={node_id}",
        "do-timestamp=true",
        "keepalive-time=1000",
        "!",
        "queue",
        "max-size-buffers=1",
        "leaky=downstream",
        "!",
    ]
    if max_fps > 0:
        cmd += [
            "videorate",
            "drop-only=true",
            "!",
            f"video/x-raw,framerate={max_fps}/1",
            "!",
        ]
    cmd += [
        "videoconvert",
        "!",
        "video/x-raw,format=RGB",
        "!",
        "queue",
        "max-size-buffers=1",
        "leaky=downstream",
        "!",
        "pnmenc",
        "!",
        "fdsink",
        "fd=1",
    ]
    return cmd


def _is_wayland_session() -> bool:
    """Return True when the session is Wayland (not an X11/XWayland session)."""
    return bool(os.environ.get("WAYLAND_DISPLAY")) and os.environ.get("XDG_SESSION_TYPE", "wayland") != "x11"


def monitor_for_point(
    monitors: Sequence[CaptureRegion],
    x: int,
    y: int,
) -> CaptureRegion | None:
    """Return the ``mss`` monitor dict containing desktop point ``(x, y)``.

    Index 0 in ``mss`` is the union of all monitors, so it is only used when no
    real monitor overlaps the point.
    """
    for mon in monitors[1:] if len(monitors) > 1 else monitors:
        left, top = int(mon["left"]), int(mon["top"])
        if left <= x < left + int(mon["width"]) and top <= y < top + int(mon["height"]):
            return mon
    return None


def _xdotool_game_center() -> tuple[int, int] | None:
    """Best-effort X11 lookup of the FISHAO window centre using ``xdotool``."""
    exe = shutil.which("xdotool")
    if exe is None:
        return None
    for pattern in ("FISHAO - Reborn", "FISHAO"):
        try:
            proc = subprocess.run(
                [exe, "search", "--name", pattern, "getwindowgeometry", "--shell"],
                capture_output=True,
                text=True,
                timeout=2.0,
            )
        except (OSError, subprocess.SubprocessError):
            return None
        if proc.returncode != 0 or not proc.stdout.strip():
            continue
        block: dict[str, int] = {}
        for line in proc.stdout.splitlines():
            key, _, value = line.partition("=")
            if key == "WINDOW":
                if block:
                    break
                continue
            try:
                block[key] = int(value)
            except ValueError:
                continue
        if {"X", "Y", "WIDTH", "HEIGHT"} <= block.keys():
            return block["X"] + block["WIDTH"] // 2, block["Y"] + block["HEIGHT"] // 2
    return None


def _x11_active_window_is_game() -> bool | None:
    """Return whether the active X11 window looks like FISHAO.

    ``None`` means the check is unavailable (xdotool missing / failure); the
    caller should then keep capturing instead of pausing on a false negative.
    """
    exe = shutil.which("xdotool")
    if exe is None:
        return None
    try:
        proc = subprocess.run(
            [exe, "getactivewindow", "getwindowname"],
            capture_output=True,
            text=True,
            timeout=1.0,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    title = proc.stdout.strip().lower()
    if not title:
        return None
    return "fishao" in title or "reborn" in title


class LinuxCaptureBackend:
    """Captures FISHAO frames on Linux (Wayland ScreenCast+PipeWire or X11 mss)."""

    def __init__(self, data_dir: Path | None = None, proc_root: Path = Path("/proc")) -> None:
        """Store the portal token directory and initialize idle capture state."""
        self._data_dir = data_dir
        self._proc_root = proc_root
        self._lock = threading.Lock()
        self._latest: CapturedFrame | None = None
        self._ready = False
        self._stopping = threading.Event()
        self._setup_thread: threading.Thread | None = None
        self._reader_thread: threading.Thread | None = None
        self._gst_proc: subprocess.Popen[bytes] | None = None
        self._pw_fd: int | None = None
        self._dbus_conn: DBusConnection | None = None
        self._session_path: str | None = None
        self._sct: MonitorCapture | None = None
        self._use_x11 = False
        self._x11_monitor: CaptureRegion | None = None
        self._x11_monitor_at = 0.0
        self._x11_monitor_ttl = 15.0
        self._x11_focus = True
        self._x11_focus_at = 0.0
        self._x11_focus_ttl = 1.0
        self._seq: int = 0
        self._frame_callback: Callable[[], None] | None = None

    def set_frame_callback(self, callback: Callable[[], None] | None) -> None:
        """Register a no-arg callback fired after each new frame is stored."""
        with self._lock:
            self._frame_callback = callback

    def latest_seq(self) -> int:
        """Return the sequence number of the newest stored or grabbed frame."""
        with self._lock:
            return self._seq

    def is_push_streaming(self) -> bool:
        """True only in Wayland PipeWire stream mode; X11 mss uses adaptive polling."""
        return not self._use_x11

    def clear_saved_selection(self) -> bool:
        """Forget the persisted ScreenCast restore token, if any."""
        path = self._token_path()
        if path is None:
            return False
        self._clear_restore_token()
        return not path.exists()

    def has_saved_selection_support(self) -> bool:
        """Return True when a persisted ScreenCast token can be reset (Wayland)."""
        return _is_wayland_session()

    def _token_path(self) -> Path | None:
        """Return the token file path, or None when no data directory is set."""
        if self._data_dir is None:
            return None
        return self._data_dir / "screencast_token"

    def _load_restore_token(self) -> str:
        """Read the persisted ScreenCast restore token (empty when absent)."""
        path = self._token_path()
        if path is None or not path.exists():
            return ""
        try:
            return path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""

    def _save_restore_token(self, token: str) -> None:
        """Persist the ScreenCast restore token for the next portal session."""
        path = self._token_path()
        if path is None or not token:
            return
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(token, encoding="utf-8")
        except OSError:
            pass

    def _clear_restore_token(self) -> None:
        """Delete the persisted ScreenCast restore token, if it exists."""
        path = self._token_path()
        if path is not None:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass

    def start(
        self,
        on_ready: ReadyCallback | None = None,
        on_error: ErrorCallback | None = None,
    ) -> None:
        """Start X11 polling or kick off the asynchronous Wayland portal setup."""
        self.stop()
        self._stopping.clear()

        if not _is_wayland_session():
            self._use_x11 = True
            self._ready = True
            if on_ready is not None:
                on_ready()
            return

        self._use_x11 = False
        self._setup_thread = threading.Thread(
            target=self._start_wayland_portal,
            args=(on_ready, on_error),
            name="fishao-portal-setup",
            daemon=True,
        )
        self._setup_thread.start()

    def _start_wayland_portal(
        self,
        on_ready: ReadyCallback | None,
        on_error: ErrorCallback | None,
    ) -> None:
        """Run the ScreenCast portal handshake and spawn the PipeWire reader."""
        if shutil.which("gst-launch-1.0") is None:
            if on_error is not None:
                on_error("gst-launch-1.0 is not installed.")
            return
        try:
            from jeepney import DBusAddress, MatchRule, MessageType, new_method_call
            from jeepney.io.blocking import open_dbus_connection
        except ImportError as exc:
            if on_error is not None:
                on_error(str(exc))
            return

        conn: DBusConnection
        try:
            conn = open_dbus_connection(bus="SESSION", enable_fds=True)
            self._dbus_conn = conn
            from .hotkey import register_portal_app_id

            register_portal_app_id(conn)
            sender = conn.unique_name.lstrip(":").replace(".", "_")
            portal = DBusAddress(_PORTAL_PATH, bus_name=_PORTAL_BUS, interface=_SCREENCAST_IFACE)
            dbus_daemon = DBusAddress("/org/freedesktop/DBus", "org.freedesktop.DBus", "org.freedesktop.DBus")

            def portal_request(
                method: str,
                sig: str,
                body: PortalBody,
                tok: str,
                timeout: float = 90.0,
            ) -> PortalReply:
                req_path = f"/org/freedesktop/portal/desktop/request/{sender}/{tok}"
                rule = MatchRule(
                    type="signal",
                    sender=_PORTAL_BUS,
                    interface=_REQUEST_IFACE,
                    member="Response",
                    path=req_path,
                )
                conn.send_and_get_reply(new_method_call(dbus_daemon, "AddMatch", "s", (rule.serialise(),)))
                reply = conn.send_and_get_reply(new_method_call(portal, method, sig, body))
                if reply.header.message_type != MessageType.method_return:
                    raise RuntimeError(f"Portal {method} failed: {reply.body}")
                waited = 0.0
                while not self._stopping.is_set() and waited < timeout:
                    try:
                        msg = conn.receive(timeout=0.5)
                    except TimeoutError:
                        waited += 0.5
                        continue
                    if msg.header.message_type == MessageType.signal and msg.header.fields.get(1) == req_path:
                        return cast(PortalReply, msg.body)
                raise RuntimeError("ScreenCast request cancelled or timed out.")

            # 1. CreateSession
            tok1 = "fishao_" + uuid.uuid4().hex[:8]
            code, res = portal_request(
                "CreateSession",
                "a{sv}",
                ({"handle_token": ("s", tok1), "session_handle_token": ("s", "s_" + tok1)},),
                tok1,
                timeout=15.0,
            )
            if code != 0 or "session_handle" not in res:
                raise RuntimeError("ScreenCast CreateSession was rejected.")
            session_path = cast(tuple[str, str], res["session_handle"])[1]
            self._session_path = session_path

            # 2. SelectSources (Monitor | Window, cursor hidden, persistent restore token)
            tok2 = "fishao_" + uuid.uuid4().hex[:8]
            select_opts: dict[str, tuple[str, object]] = {
                "handle_token": ("s", tok2),
                "types": ("u", 3),  # 1=Monitor | 2=Window
                "multiple": ("b", False),
                "cursor_mode": ("u", 1),  # Hidden cursor so text/prices are unobstructed
                "persist_mode": ("u", 2),  # Persist permission across runs
            }
            saved_token = self._load_restore_token()
            if saved_token:
                select_opts["restore_token"] = ("s", saved_token)

            code, _ = portal_request("SelectSources", "oa{sv}", (session_path, select_opts), tok2, timeout=15.0)
            if code != 0:
                raise RuntimeError("ScreenCast SelectSources was rejected.")

            # 3. Start (shows KDE picker once, or silently restores with restore_token)
            tok3 = "fishao_" + uuid.uuid4().hex[:8]
            code, res3 = portal_request(
                "Start",
                "osa{sv}",
                (session_path, "", {"handle_token": ("s", tok3)}),
                tok3,
                timeout=120.0,
            )
            if code != 0:
                if saved_token:
                    self._clear_restore_token()
                raise RuntimeError("ScreenCast selection cancelled.")

            new_token = res3.get("restore_token")
            if isinstance(new_token, tuple) and len(new_token) == 2 and isinstance(new_token[1], str):
                self._save_restore_token(new_token[1])

            streams_entry = res3.get("streams")
            streams = (
                cast(list[PortalStream], streams_entry[1])
                if isinstance(streams_entry, tuple) and len(streams_entry) == 2
                else []
            )
            if not streams:
                raise RuntimeError("No PipeWire stream returned by ScreenCast portal.")

            node_id = int(streams[0][0])
            props = streams[0][1] if len(streams[0]) > 1 and isinstance(streams[0][1], dict) else {}
            monitor_x: int | None = None
            monitor_y: int | None = None
            pos_entry = props.get("position")
            if isinstance(pos_entry, tuple) and len(pos_entry) == 2:
                pos = pos_entry[1]
                if isinstance(pos, (list, tuple)) and len(pos) == 2:
                    pos_pair = cast(tuple[int, int], pos)
                    monitor_x, monitor_y = int(pos_pair[0]), int(pos_pair[1])

            # 4. OpenPipeWireRemote -> Unix FD passed to GStreamer pipewiresrc
            fd_reply = conn.send_and_get_reply(
                new_method_call(portal, "OpenPipeWireRemote", "oa{sv}", (session_path, {}))
            )
            if fd_reply.header.message_type != MessageType.method_return or not fd_reply.body:
                raise RuntimeError("OpenPipeWireRemote failed.")
            fd_obj = cast(_PortalFileDescriptor, fd_reply.body[0])
            raw_fd = fd_obj.fileno() if hasattr(fd_obj, "fileno") else int(cast(SupportsInt, fd_obj))
            pw_fd = os.dup(raw_fd)
            if hasattr(fd_obj, "close"):
                fd_obj.close()

            if self._stopping.is_set():
                os.close(pw_fd)
                return

            self._pw_fd = pw_fd
            cmd = _gst_pipeline_cmd(pw_fd, node_id)
            proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                pass_fds=(pw_fd,),
            )
            self._gst_proc = proc
            self._ready = True
            self._reader_thread = threading.Thread(
                target=self._read_stream_loop,
                args=(proc, monitor_x, monitor_y),
                name="fishao-pipewire-reader",
                daemon=True,
            )
            self._reader_thread.start()
            if on_ready is not None:
                on_ready()
        except Exception as exc:
            if not self._stopping.is_set() and on_error is not None:
                on_error(str(exc))

    def _read_stream_loop(
        self,
        proc: subprocess.Popen[bytes],
        monitor_x: int | None,
        monitor_y: int | None,
    ) -> None:
        """Decode PPM frames from ``gst-launch`` until the stream stops."""
        stream = proc.stdout
        if stream is None:
            return
        origin_x = monitor_x if monitor_x is not None else 0
        origin_y = monitor_y if monitor_y is not None else 0
        while not self._stopping.is_set():
            rgb = read_next_ppm_frame(stream)
            if rgb is None:
                break
            with self._lock:
                self._seq += 1
                seq = self._seq
                frame = CapturedFrame(
                    rgb=rgb,
                    origin_x=origin_x,
                    origin_y=origin_y,
                    monitor_x=monitor_x,
                    monitor_y=monitor_y,
                    frame_seq=seq,
                    captured_at=time.monotonic(),
                )
                self._latest = frame
                callback = self._frame_callback
            if callback is not None:
                try:
                    callback()
                except Exception:
                    pass

    def stop(self) -> None:
        """Stop the stream, close the portal session and release mss resources."""
        self._stopping.set()
        self._ready = False
        with self._lock:
            self._latest = None
            self._seq = 0

        proc = self._gst_proc
        self._gst_proc = None
        if proc is not None:
            try:
                proc.terminate()
                proc.wait(timeout=1.5)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass

        if self._pw_fd is not None:
            try:
                os.close(self._pw_fd)
            except OSError:
                pass
            self._pw_fd = None

        if self._dbus_conn is not None:
            try:
                if self._session_path:
                    from jeepney import DBusAddress, new_method_call

                    sess = DBusAddress(self._session_path, bus_name=_PORTAL_BUS, interface=_SESSION_IFACE)
                    self._dbus_conn.send(new_method_call(sess, "Close"))
            except Exception:
                pass
            try:
                self._dbus_conn.close()
            except Exception:
                pass
            self._dbus_conn = None
            self._session_path = None

        if self._sct is not None:
            try:
                self._sct.close()
            except Exception:
                pass
            self._sct = None
        self._x11_monitor = None
        self._x11_monitor_at = 0.0

    def release_worker_resources(self) -> None:
        """Nothing to release: :meth:`stop` already closes the reader and mss session."""
        return None

    def is_ready(self) -> bool:
        """Return True when the active mode can provide frames."""
        if self._use_x11:
            return self._ready
        return self._ready and self._gst_proc is not None and self._gst_proc.poll() is None

    def game_state(self) -> GameWindowInfo:
        """Report whether FISHAO runs; on X11 also track window focus."""
        running = is_fishao_running(self._proc_root)
        if not running:
            return GameWindowInfo(running=False)
        focused = True
        # Wayland does not expose a portable active-window query.  On X11 use
        # xdotool (when available) so losing focus really pauses capture.
        if not _is_wayland_session() and self._use_x11:
            import time

            now = time.monotonic()
            if now - self._x11_focus_at >= self._x11_focus_ttl:
                active = _x11_active_window_is_game()
                if active is not None:
                    self._x11_focus = active
                self._x11_focus_at = now
            focused = self._x11_focus
        return GameWindowInfo(running=True, visible=True, focused=focused)

    def _pick_x11_monitor(self) -> CaptureRegion:
        """Choose the monitor hosting the game (cached briefly to avoid ``xdotool`` churn)."""
        import time

        now = time.monotonic()
        if self._x11_monitor is not None and now - self._x11_monitor_at < self._x11_monitor_ttl:
            return self._x11_monitor

        # grab_frame opens the mss session before asking for a monitor; the cast
        # keeps the original AttributeError if that invariant is ever broken.
        monitors = cast(MonitorCapture, self._sct).monitors
        chosen: CaptureRegion | None = None
        override = os.environ.get("FISHAO_X11_MONITOR")
        if override is not None:
            try:
                index = int(override)
            except ValueError:
                index = -1
            if 0 <= index < len(monitors):
                chosen = monitors[index]
        if chosen is None:
            center = _xdotool_game_center()
            if center is not None:
                chosen = monitor_for_point(monitors, *center)
        if chosen is None:
            chosen = monitors[1] if len(monitors) > 1 else monitors[0]

        self._x11_monitor = chosen
        self._x11_monitor_at = now
        return chosen

    def grab_frame(self) -> CapturedFrame | None:
        """Return the newest pushed frame or grab the chosen X11 monitor."""
        if not self.is_ready():
            return None
        if self._use_x11:
            import numpy as np

            if self._sct is None:
                import mss

                self._sct = cast(MonitorCapture, mss.mss())
            mon = self._pick_x11_monitor()
            shot = self._sct.grab(mon)
            bgra = np.frombuffer(shot.bgra, dtype=np.uint8).reshape((shot.height, shot.width, 4))
            rgb: ImageArray
            try:
                from ..ocr import _import_cv2

                cv2 = cast(Cv2Conversion | None, _import_cv2())
                rgb = cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGB) if cv2 is not None else bgra[:, :, 2::-1].copy()
            except Exception:
                rgb = bgra[:, :, 2::-1].copy()
            with self._lock:
                self._seq += 1
                seq = self._seq
            return CapturedFrame(
                rgb=rgb,
                origin_x=int(mon["left"]),
                origin_y=int(mon["top"]),
                monitor_x=int(mon["left"]),
                monitor_y=int(mon["top"]),
                frame_seq=seq,
                captured_at=time.monotonic(),
            )
        with self._lock:
            return self._latest
