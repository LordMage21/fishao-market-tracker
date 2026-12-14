"""Pure-Python Wayland zwlr_layer_shell_v1 + wl_shm click-through overlay client.

Renders an ARGB32 premultiplied image on ``ZWLR_LAYER_SHELL_V1_LAYER_OVERLAY``
so the passive Fishmarket HUD sits reliably above fullscreen games on KDE Plasma,
Hyprland, Sway, etc., with exact positioning, zero focus stealing, and empty
input region (100% click-through), without depending on system Qt/KDE ABI.
"""

from __future__ import annotations

import array
import os
import select
import socket
import struct
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path

_WL_DISPLAY_ID = 1

# zwlr_layer_shell_v1 constants
_LAYER_OVERLAY = 3
_ANCHOR_TOP = 1
_ANCHOR_LEFT = 4
_KEYBOARD_NONE = 0
_SHM_FORMAT_ARGB8888 = 0


def _pack_string(text: str | None) -> bytes:
    if text is None:
        return struct.pack("=I", 0)
    raw = text.encode("utf-8") + b"\x00"
    pad = (-len(raw)) % 4
    return struct.pack("=I", len(raw)) + raw + (b"\x00" * pad)


def _unpack_string(payload: bytes, offset: int) -> tuple[str, int]:
    (length,) = struct.unpack_from("=I", payload, offset)
    offset += 4
    if length == 0:
        return "", offset
    raw = payload[offset:offset + length - 1]
    padded = (length + 3) & ~3
    return raw.decode("utf-8", errors="replace"), offset + padded


def _encode_msg(obj_id: int, opcode: int, body: bytes = b"") -> bytes:
    size = 8 + len(body)
    return struct.pack("=II", obj_id, (size << 16) | opcode) + body


@dataclass
class _OutputInfo:
    global_name: int
    version: int
    obj_id: int = 0
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    scale: int = 1


class WaylandLayerShellOverlay:
    """Minimal Wayland client presenting a single click-through OVERLAY surface."""

    def __init__(self):
        self._sock: socket.socket | None = None
        self._rx = bytearray()
        self._next_id = 2
        self._globals: dict[str, tuple[int, int]] = {}
        self._outputs: dict[int, _OutputInfo] = {}
        self._compositor_id = 0
        self._shm_id = 0
        self._layer_shell_id = 0

        self._surface_id = 0
        self._layer_surface_id = 0
        self._buffer_id = 0
        self._old_buffers: set[int] = set()
        self._configured = False
        self._bound_output_id = 0
        self._last_geom: tuple[int, int, int, int] | None = None
        self._available = False
        self._last_error = ""
        self._hidden: bool = False
        self._last_surface_created_at: float = 0.0

    @property
    def available(self) -> bool:
        return self._available

    @property
    def last_surface_created_at(self) -> float:
        return self._last_surface_created_at

    @property
    def last_error(self) -> str:
        return self._last_error

    def _alloc_id(self) -> int:
        oid = self._next_id
        self._next_id += 1
        return oid

    def _send(self, obj_id: int, opcode: int, body: bytes = b"", fd: int | None = None) -> None:
        if self._sock is None:
            return
        msg = _encode_msg(obj_id, opcode, body)
        if fd is None:
            self._sock.sendall(msg)
        else:
            anc = [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [fd]))]
            self._sock.sendmsg([msg], anc)

    def _pump(self, timeout: float = 0.0) -> list[tuple[int, int, bytes]]:
        if self._sock is None:
            return []
        events: list[tuple[int, int, bytes]] = []
        ready, _, _ = select.select([self._sock], [], [], timeout)
        if ready:
            try:
                chunk = self._sock.recv(65536)
            except OSError:
                chunk = b""
            if not chunk:
                self.close()
                return events
            self._rx.extend(chunk)

        while len(self._rx) >= 8:
            obj_id, size_op = struct.unpack_from("=II", self._rx, 0)
            size = size_op >> 16
            opcode = size_op & 0xFFFF
            if size < 8 or len(self._rx) < size:
                break
            body = bytes(self._rx[8:size])
            del self._rx[:size]
            events.append((obj_id, opcode, body))
            self._handle_core_event(obj_id, opcode, body)
        return events

    def _handle_core_event(self, obj_id: int, opcode: int, body: bytes) -> None:
        if obj_id == _WL_DISPLAY_ID and opcode == 0 and len(body) >= 12:
            err_obj, code = struct.unpack_from("=II", body, 0)
            msg, _ = _unpack_string(body, 8)
            self._last_error = f"Wayland error on obj {err_obj} (code {code}): {msg}"
        elif obj_id == self._layer_surface_id and opcode == 0 and len(body) >= 12:
            serial, _w, _h = struct.unpack_from("=III", body, 0)
            self._send(self._layer_surface_id, 6, struct.pack("=I", serial))  # ack_configure
            self._configured = True
        elif obj_id == self._layer_surface_id and opcode == 1:
            # closed by compositor
            self._configured = False
        elif obj_id in self._old_buffers and opcode == 0:
            # wl_buffer.release
            self._send(obj_id, 0)  # destroy
            self._old_buffers.discard(obj_id)
        elif obj_id in self._outputs:
            info = self._outputs[obj_id]
            if opcode == 0 and len(body) >= 20:  # geometry
                info.x, info.y = struct.unpack_from("=ii", body, 0)
            elif opcode == 1 and len(body) >= 16:  # mode
                flags, w, h, _refresh = struct.unpack_from("=Iiii", body, 0)
                if flags & 1:  # current mode
                    info.width, info.height = w, h
            elif opcode == 3 and len(body) >= 4:  # scale
                (info.scale,) = struct.unpack_from("=i", body, 0)

    def _roundtrip(self, timeout: float = 0.5) -> bool:
        if self._sock is None:
            return False
        cb_id = self._alloc_id()
        self._send(_WL_DISPLAY_ID, 0, struct.pack("=I", cb_id))
        done = False
        remaining = timeout
        while not done and self._sock is not None and remaining > 0:
            events = self._pump(min(0.05, remaining))
            remaining -= 0.05
            for obj_id, opcode, _body in events:
                if obj_id == cb_id and opcode == 0:
                    done = True
                    break
        return done

    def connect(self) -> bool:
        """Connect to WAYLAND_DISPLAY and bind wl_compositor, wl_shm & zwlr_layer_shell_v1."""
        self.close()
        wayland_display = os.environ.get("WAYLAND_DISPLAY")
        runtime_dir = os.environ.get("XDG_RUNTIME_DIR")
        if not wayland_display:
            return False
        sock_path = Path(wayland_display) if wayland_display.startswith("/") else Path(runtime_dir or "") / wayland_display
        if not sock_path.exists():
            return False

        try:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.connect(str(sock_path))
        except OSError as exc:
            self._last_error = str(exc)
            return False

        self._sock = sock
        self._rx.clear()
        self._next_id = 2
        self._globals.clear()
        self._outputs.clear()

        reg_id = self._alloc_id()
        self._send(_WL_DISPLAY_ID, 1, struct.pack("=I", reg_id))  # get_registry
        cb_id = self._alloc_id()
        self._send(_WL_DISPLAY_ID, 0, struct.pack("=I", cb_id))  # sync

        output_globals: list[tuple[int, int]] = []
        done = False
        for _ in range(20):
            events = self._pump(0.05)
            for obj_id, opcode, body in events:
                if obj_id == reg_id and opcode == 0 and len(body) >= 12:
                    (name,) = struct.unpack_from("=I", body, 0)
                    iface, off = _unpack_string(body, 4)
                    (version,) = struct.unpack_from("=I", body, off)
                    if iface == "wl_output":
                        output_globals.append((name, version))
                    else:
                        self._globals[iface] = (name, version)
                elif obj_id == cb_id and opcode == 0:
                    done = True
            if done or self._sock is None:
                break

        needed = ("wl_compositor", "wl_shm", "zwlr_layer_shell_v1")
        if not done or not all(k in self._globals for k in needed):
            self.close()
            return False

        def bind(iface: str, max_ver: int, name_ver: tuple[int, int] | None = None) -> int:
            name, ver = name_ver if name_ver is not None else self._globals[iface]
            use_ver = min(ver, max_ver)
            oid = self._alloc_id()
            body = struct.pack("=I", name) + _pack_string(iface) + struct.pack("=II", use_ver, oid)
            self._send(reg_id, 0, body)
            return oid

        self._compositor_id = bind("wl_compositor", 4)
        self._shm_id = bind("wl_shm", 1)
        self._layer_shell_id = bind("zwlr_layer_shell_v1", 4)
        for name, ver in output_globals:
            oid = bind("wl_output", 3, (name, ver))
            self._outputs[oid] = _OutputInfo(name, ver, oid)

        self._roundtrip(0.5)
        self._available = self._sock is not None and not self._last_error
        return self._available

    def _pick_output(self, monitor_x: int | None, monitor_y: int | None) -> tuple[int, int, int]:
        """Return ``(wl_output_id, out_x, out_y)``. ``0`` targets compositor's active output."""
        if monitor_x is not None and monitor_y is not None:
            for oid, info in self._outputs.items():
                if info.x == monitor_x and info.y == monitor_y:
                    return oid, info.x, info.y
        return 0, 0, 0

    def _commit_buffer(self, argb_bytes: bytes, width: int, height: int) -> bool:
        stride = width * 4
        size = stride * height
        fd = -1
        try:
            if hasattr(os, "memfd_create"):
                fd = os.memfd_create("fishao-hud", getattr(os, "MFD_CLOEXEC", 0))
            else:
                tmp = tempfile.TemporaryFile()
                fd = os.dup(tmp.fileno())
                tmp.close()
            os.ftruncate(fd, size)
            view = memoryview(argb_bytes)[:size]
            written = 0
            pwrite = getattr(os, "pwrite", None)
            while written < size:
                n = pwrite(fd, view[written:], written) if pwrite is not None else os.write(fd, view[written:])
                if n <= 0:
                    break
                written += n

            pool_id = self._alloc_id()
            self._send(self._shm_id, 0, struct.pack("=Ii", pool_id, size), fd=fd)  # create_pool
        finally:
            if fd >= 0:
                os.close(fd)

        buf_id = self._alloc_id()
        self._send(
            pool_id,
            0,  # create_buffer
            struct.pack("=IiiiiI", buf_id, 0, width, height, stride, _SHM_FORMAT_ARGB8888),
        )
        self._send(pool_id, 1)  # wl_shm_pool.destroy

        if self._buffer_id:
            self._old_buffers.add(self._buffer_id)
        self._buffer_id = buf_id

        self._send(self._surface_id, 1, struct.pack("=Iii", buf_id, 0, 0))  # attach
        self._send(self._surface_id, 2, struct.pack("=iiii", 0, 0, width, height))  # damage
        self._send(self._surface_id, 6)  # commit
        self._pump(0.0)
        return self._sock is not None and not self._last_error

    def _destroy_surface(self) -> None:
        self._hidden = False
        self._last_surface_created_at = 0.0
        if self._sock is None:
            self._surface_id = self._layer_surface_id = self._buffer_id = 0
            self._old_buffers.clear()
            self._configured = False
            self._last_geom = None
            return
        if self._layer_surface_id:
            self._send(self._layer_surface_id, 7)  # zwlr_layer_surface_v1.destroy
            self._layer_surface_id = 0
        if self._surface_id:
            self._send(self._surface_id, 0)  # wl_surface.destroy
            self._surface_id = 0
        if self._buffer_id:
            self._send(self._buffer_id, 0)  # wl_buffer.destroy
            self._buffer_id = 0
        for bid in list(self._old_buffers):
            self._send(bid, 0)
        self._old_buffers.clear()
        self._configured = False
        self._bound_output_id = 0
        self._last_geom = None

    def show_argb(
        self,
        argb_bytes: bytes,
        x: int,
        y: int,
        width: int,
        height: int,
        monitor_x: int | None = None,
        monitor_y: int | None = None,
    ) -> bool:
        """Display or update the passive overlay with ARGB32 premultiplied pixels."""
        if not self._available or self._sock is None:
            if not self.connect():
                return False
        if width <= 0 or height <= 0 or len(argb_bytes) < width * height * 4:
            return False

        self._pump(0.0)
        if self._sock is None:
            return False

        output_id, out_x, out_y = self._pick_output(monitor_x, monitor_y)
        margin_left = max(0, int(x - out_x))
        margin_top = max(0, int(y - out_y))

        if self._surface_id == 0 or not self._configured or output_id != self._bound_output_id:
            self._destroy_surface()
            self._surface_id = self._alloc_id()
            self._send(self._compositor_id, 0, struct.pack("=I", self._surface_id))  # create_surface

            # Empty input region => 100% click-through.
            region_id = self._alloc_id()
            self._send(self._compositor_id, 1, struct.pack("=I", region_id))  # create_region
            self._send(self._surface_id, 5, struct.pack("=I", region_id))  # set_input_region
            self._send(region_id, 0)  # wl_region.destroy

            self._layer_surface_id = self._alloc_id()
            self._send(
                self._layer_shell_id,
                0,  # get_layer_surface
                struct.pack("=IIII", self._layer_surface_id, self._surface_id, output_id, _LAYER_OVERLAY)
                + _pack_string("fishao-market-hud"),
            )
            self._bound_output_id = output_id
            self._send(self._layer_surface_id, 1, struct.pack("=I", _ANCHOR_TOP | _ANCHOR_LEFT))
            self._send(self._layer_surface_id, 2, struct.pack("=i", -1))  # exclusive_zone = -1
            self._send(self._layer_surface_id, 4, struct.pack("=I", _KEYBOARD_NONE))
            self._send(self._layer_surface_id, 0, struct.pack("=II", width, height))
            self._send(self._layer_surface_id, 3, struct.pack("=iiii", margin_top, 0, 0, margin_left))
            self._send(self._surface_id, 6)  # initial commit without buffer
            self._last_geom = (margin_left, margin_top, width, height)

            # Wait for compositor's configure event.
            for _ in range(15):
                self._pump(0.02)
                if self._configured or self._sock is None:
                    break
            if not self._configured:
                return False
            self._last_surface_created_at = time.monotonic()
            self._hidden = False
        else:
            geom = (margin_left, margin_top, width, height)
            if geom != self._last_geom:
                self._send(self._layer_surface_id, 0, struct.pack("=II", width, height))
                self._send(self._layer_surface_id, 3, struct.pack("=iiii", margin_top, 0, 0, margin_left))
                self._last_geom = geom

        ok = self._commit_buffer(argb_bytes, width, height)
        if ok:
            self._hidden = False
        return ok

    def destroy_surface(self) -> None:
        """Destroy the layer-shell surface (shutdown / stop scanning)."""
        self._destroy_surface()
        self._pump(0.0)

    def hide(self) -> None:
        """Hide by committing a transparent buffer, keeping the surface alive.

        Destroying/recreating a ``zwlr_layer_surface_v1`` triggers KWin's
        Scale/Fade map/unmap animation, which strobes into captures. A
        fully transparent commit hides instantly with no animation.
        """
        if (
            self._sock is not None
            and self._surface_id != 0
            and self._configured
            and self._last_geom is not None
        ):
            if not self._hidden:
                w, h = self._last_geom[2], self._last_geom[3]
                if w > 0 and h > 0:
                    self._commit_buffer(bytes(w * h * 4), w, h)
                else:
                    self._pump(0.0)
                self._hidden = True
            else:
                self._pump(0.0)
        else:
            self._destroy_surface()
            self._pump(0.0)

    def close(self) -> None:
        if self._sock is not None:
            try:
                self._destroy_surface()
            except OSError:
                pass
            try:
                self._sock.close()
            except OSError:
                pass
        self._sock = None
        self._available = False
