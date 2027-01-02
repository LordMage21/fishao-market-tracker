"""Qt controller for the native Rust Fishmarket HUD daemon.

The HUD is armed by the button or the auto-arm setting and registers the
global shortcut through the platform adapter. Capture itself runs only in the
Rust process after the shortcut is pressed; this class merely starts/stops that
process and mirrors its JSON-lines state into Qt properties.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import cast

from PySide6.QtCore import QObject, Property, Qt, Signal, Slot

from ..store import HUD_RECOGNITION_MODES, HUD_STYLES
from ..types import Language
from .hotkey import DEFAULT_HOTKEY, HotkeyBackend, create_hotkey_backend, normalize_hotkey
from .rust_bridge import (
    HudFrame,
    HudStatus,
    RustHudProcess,
    find_descriptors_path,
    find_rust_hud_binary,
)


class ShopHudService(QObject):
    """Owns the HUD hotkey registration and the Rust HUD subprocess lifecycle."""

    stateChanged = Signal()
    hudStyleChanged = Signal()
    hudOpacityChanged = Signal()
    diagnosticsChanged = Signal()
    _statusArrived = Signal(int, object)
    _frameArrived = Signal(int, object)
    _errorArrived = Signal(int, str)
    _exitArrived = Signal(int, int)
    _hotkeyBoundArrived = Signal(str)

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        data_dir: Path | None = None,
        db_path: Path | None = None,
        rust_binary: Path | None = None,
        rust_descriptors: Path | None = None,
        hotkey_backend: HotkeyBackend | None = None,
    ) -> None:
        super().__init__(parent)
        self._data_dir: Path | None = data_dir
        self._db_path: Path | None = db_path
        self._rust_binary: Path | None = rust_binary
        self._rust_descriptors: Path | None = rust_descriptors
        self._asset_pack_dir: str = ""
        self._hotkey: HotkeyBackend = (
            hotkey_backend if hotkey_backend is not None else create_hotkey_backend()
        )
        self._hotkey_text: str = getattr(self._hotkey, "text", DEFAULT_HOTKEY)
        self._hotkey_error: str = ""
        self._portal_managed: bool = bool(getattr(self._hotkey, "portal_managed", False))
        self._hotkey_capture_active: bool = False
        self._rearm_after_capture: bool = False
        self._lang: Language = "cs"
        self._words: dict[str, str] = {}
        self._enabled: bool = False
        self._scanning: bool = False
        self._shop_open: bool = False
        self._error: str = ""
        self._status_key: str = "hud_off"
        self._hud_style: str = "side_panel"
        self._hud_recognition: str = ""
        self._active_recognition: str = ""
        self._hud_opacity: int = 100
        self._proc: RustHudProcess | None = None
        self._status: HudStatus | None = None
        self._recognized: int = 0
        self._rows: int = 0
        self._epoch: int = 0
        self._closed: bool = False

        self._statusArrived.connect(self._on_status, Qt.ConnectionType.QueuedConnection)
        self._frameArrived.connect(self._on_frame, Qt.ConnectionType.QueuedConnection)
        self._errorArrived.connect(self._on_error, Qt.ConnectionType.QueuedConnection)
        self._exitArrived.connect(self._on_exit, Qt.ConnectionType.QueuedConnection)
        self._hotkeyBoundArrived.connect(self._on_hotkey_bound, Qt.ConnectionType.QueuedConnection)
        set_on_bound = getattr(self._hotkey, "set_on_bound", None)
        if callable(set_on_bound):
            set_on_bound(lambda trigger: self._hotkeyBoundArrived.emit(trigger))
        self.stateChanged.connect(self.diagnosticsChanged.emit)

    enabled = Property(bool, lambda self: self._enabled, notify=stateChanged)
    scanning = Property(bool, lambda self: self._scanning, notify=stateChanged)
    shopOpen = Property(bool, lambda self: self._shop_open, notify=stateChanged)
    statusText = Property(str, lambda self: self._status_text(), notify=stateChanged)
    hotkeyText = Property(str, lambda self: self._hotkey_text, notify=stateChanged)
    hotkeyError = Property(str, lambda self: self._hotkey_error, notify=stateChanged)
    hotkeyPortalManaged = Property(bool, lambda self: self._portal_managed, notify=stateChanged)
    buttonText = Property(str, lambda self: self._button_text(), notify=stateChanged)
    hudStyle = Property(
        str,
        lambda self: self._hud_style,
        lambda self, value: self.set_hud_style(value),
        notify=hudStyleChanged,
    )
    hudOpacity = Property(
        int,
        lambda self: self._hud_opacity,
        lambda self, value: self.set_hud_opacity(value),
        notify=hudOpacityChanged,
    )
    captureResetAvailable = Property(
        bool, lambda self: self._capture_reset_available(), notify=stateChanged
    )
    diagnosticsText = Property(str, lambda self: self._diagnostics_text(), notify=diagnosticsChanged)

    def _capture_reset_available(self) -> bool:
        return bool(
            sys.platform.startswith("linux")
            and os.environ.get("WAYLAND_DISPLAY")
            and os.environ.get("XDG_SESSION_TYPE", "wayland") != "x11"
        )

    def _backend_label(self) -> str:
        overlay = self._status.overlay_backend if self._status is not None else ""
        rec = (
            self._status.recognition
            if self._status is not None and self._status.recognition
            else self._active_recognition
        )
        mode_tag = ""
        if rec == "names":
            mode_tag = "names" if self._lang == "en" else "názvy"
        elif rec == "icons":
            mode_tag = "icons" if self._lang == "en" else "ikony"
        base = f"Rust HUD ({mode_tag})" if mode_tag else "Rust HUD"
        return f"{base} · {overlay}" if overlay else base

    def _diagnostics_text(self) -> str:
        if not self._enabled and not self._scanning:
            return ""
        label = self._backend_label()
        if self._shop_open:
            return f"{self._recognized}/{self._rows} · {label}"
        if self._scanning:
            return label
        return self._status_text()

    def _button_text(self) -> str:
        if not self._enabled:
            return self._words.get("hud_button_off", "Game HUD: off")
        if self._scanning:
            return self._words.get("hud_button_scanning", "Game HUD: scanning")
        return self._words.get("hud_button_ready", "Game HUD: ready")

    def _status_text(self) -> str:
        if self._error:
            base = self._words.get("hud_error", "Game HUD error")
            return f"{base}: {self._error}"
        fallback = ""
        if self._status_key == "hud_capture_reset":
            fallback = (
                "Screen selection was reset." if self._lang == "en"
                else "Výběr obrazovky byl resetován."
            )
        text = self._words.get(self._status_key, fallback)
        return text.replace("{hotkey}", self._hotkey_text)

    def set_language(self, lang: str, words: dict[str, str]) -> None:
        prev_lang = self._lang
        self._lang = cast(Language, lang)
        self._words = dict(words)
        if self._lang != prev_lang and self._proc is not None:
            self._proc.set_lang(self._lang)
        self.stateChanged.emit()

    def set_hud_style(self, style: str) -> None:
        if style not in HUD_STYLES:
            raise ValueError(f"Unknown HUD style: {style!r}")
        if style == self._hud_style:
            return
        self._hud_style = style
        if self._proc is not None:
            self._proc.set_style(style)
        self.hudStyleChanged.emit()
        self.stateChanged.emit()

    @Slot(str)
    def setHudStyle(self, style: str) -> None:
        self.set_hud_style(style)

    def set_hud_opacity(self, opacity: int) -> None:
        try:
            value = int(opacity)
        except (TypeError, ValueError):
            return
        value = max(30, min(100, value))
        if value == self._hud_opacity:
            return
        self._hud_opacity = value
        if self._proc is not None:
            self._proc.set_opacity(value)
        self.hudOpacityChanged.emit()
        self.stateChanged.emit()

    @Slot(int)
    def setHudOpacity(self, opacity: int) -> None:
        self.set_hud_opacity(opacity)

    def _apply_backend_shortcut(self, hotkey: str) -> None:
        set_fn = getattr(self._hotkey, "set_shortcut", None)
        if callable(set_fn):
            set_fn(hotkey)
        else:
            self._hotkey.text = hotkey

    def _register_hotkey(self) -> bool:
        return self._hotkey.register(
            lambda: self.toggleScanning(),
            on_error=lambda reason: self._on_hotkey_error(reason),
        )

    @Slot(str)
    def _on_hotkey_bound(self, trigger: str) -> None:
        text = str(trigger or "").strip()
        if text and text != self._hotkey_text:
            self._hotkey_text = text
            self.stateChanged.emit()

    def set_hud_hotkey(self, hotkey: str) -> tuple[bool, str]:
        """Validate and apply a new global shortcut, rolling back on OS conflict."""
        try:
            normalized = normalize_hotkey(hotkey)
        except ValueError as exc:
            err = str(exc) or self._words.get(
                "hud_hotkey_invalid", "Invalid keyboard shortcut."
            )
            self._hotkey_error = err
            self.stateChanged.emit()
            return False, err

        previous = self._hotkey_text
        if normalized == previous and not self._hotkey_error:
            return True, ""

        # While the user is recording a new shortcut or the HUD is disarmed,
        # update the pending shortcut without grabbing it yet.
        if not self._enabled or self._portal_managed or self._hotkey_capture_active:
            self._apply_backend_shortcut(normalized)
            self._hotkey_text = normalized
            self._hotkey_error = ""
            self.stateChanged.emit()
            return True, ""

        self._hotkey.unregister()
        self._apply_backend_shortcut(normalized)
        if self._register_hotkey():
            self._hotkey_text = normalized
            self._hotkey_error = ""
            self.stateChanged.emit()
            return True, ""

        failure = getattr(self._hotkey, "error", "") or self._words.get(
            "hud_hotkey_unavailable", "Global HUD shortcut could not be registered."
        )
        # Roll back to the previously working binding so the HUD stays usable.
        self._hotkey.unregister()
        self._apply_backend_shortcut(previous)
        if not self._register_hotkey():
            self._enabled = False
            self._stop_scanning()
        self._hotkey_text = previous
        self._hotkey_error = failure
        self.stateChanged.emit()
        return False, failure

    def set_hotkey_capture_active(self, active: bool) -> None:
        """Temporarily release the global grab while the user records a new shortcut."""
        flag = bool(active)
        if flag == self._hotkey_capture_active:
            return
        self._hotkey_capture_active = flag
        if self._portal_managed or self._closed:
            return
        if flag:
            if self._enabled:
                self._rearm_after_capture = True
                self._hotkey.unregister()
        elif self._rearm_after_capture:
            self._rearm_after_capture = False
            if self._enabled:
                self._apply_backend_shortcut(self._hotkey_text)
                if not self._register_hotkey():
                    self._enabled = False
                    self._error = getattr(self._hotkey, "error", "") or self._words.get(
                        "hud_hotkey_unavailable", "Global HUD shortcut could not be registered."
                    )
                    self._stop_scanning()
                self.stateChanged.emit()

    def configure_portal_shortcuts(self) -> bool:
        """Open the compositor's shortcut configuration dialog on Wayland if supported."""
        fn = getattr(self._hotkey, "configure_shortcuts", None)
        if not callable(fn):
            return False
        try:
            return bool(fn())
        except Exception:
            return False

    @Slot()
    def toggle(self) -> None:
        self.setEnabled(not self._enabled)

    @Slot(bool)
    def setEnabled(self, active: bool) -> None:
        if active == self._enabled or self._closed:
            return
        self._error = ""
        if not active:
            self._rearm_after_capture = False
            self._stop_scanning()
            self._hotkey.unregister()
            self._enabled = False
            self._status_key = "hud_off"
            self.stateChanged.emit()
            return
        if not self._register_hotkey():
            self._enabled = False
            self._error = getattr(self._hotkey, "error", "") or self._words.get(
                "hud_hotkey_unavailable", "Global HUD shortcut could not be registered."
            )
            self._hotkey.unregister()
            self.stateChanged.emit()
            return
        self._enabled = True
        self._scanning = False
        self._status_key = "hud_ready"
        self.stateChanged.emit()

    def _on_hotkey_error(self, reason: str) -> None:
        self._error = reason or self._words.get(
            "hud_hotkey_unavailable", "Global HUD shortcut could not be registered."
        )
        self._hotkey.unregister()
        self._enabled = False
        self._stop_scanning()
        self.stateChanged.emit()

    @Slot()
    def toggleScanning(self) -> None:
        if self._closed or not self._enabled:
            return
        if self._scanning:
            self._stop_scanning()
        else:
            self._start_scanning()

    def _resolved_binary(self) -> Path | None:
        if self._rust_binary is not None:
            return self._rust_binary if self._rust_binary.is_file() else None
        return find_rust_hud_binary()

    def set_asset_pack_dir(self, path: str) -> None:
        """Update the configured external asset pack path for future HUD starts."""
        value = str(path or "").strip()
        if value == self._asset_pack_dir:
            return
        prev_mode = self.effective_recognition()
        self._asset_pack_dir = value
        new_mode = self.effective_recognition()
        if self._scanning and new_mode != prev_mode:
            self._stop_scanning()
            self._start_scanning()
            return
        self.stateChanged.emit()

    def set_hud_recognition(self, mode: str) -> None:
        """Update recognition mode ('names', 'icons', or '' for automatic)."""
        value = str(mode or "").strip()
        if value and value not in HUD_RECOGNITION_MODES:
            raise ValueError(f"Unknown HUD recognition mode: {mode!r}")
        prev_effective = self.effective_recognition()
        self._hud_recognition = value
        new_effective = self.effective_recognition()
        if self._scanning and new_effective != prev_effective:
            self._stop_scanning()
            self._start_scanning()
            return
        self.stateChanged.emit()

    def effective_recognition(self) -> str:
        """Resolve the single active recognition mode ('icons' or 'names').

        Icon recognition is only used when valid FMD3 descriptors are available;
        otherwise the HUD runs pure-Rust name recognition.
        """
        has_descriptors = self._resolved_descriptors() is not None
        if self._hud_recognition == "names":
            return "names"
        if has_descriptors:
            return "icons"
        return "names"

    def _resolved_descriptors(self) -> Path | None:
        if self._rust_descriptors is not None:
            return self._rust_descriptors if self._rust_descriptors.is_file() else None
        return find_descriptors_path(
            configured=self._asset_pack_dir,
            data_dir=self._data_dir,
        )

    def _start_scanning(self) -> None:
        if self._proc is not None or self._closed:
            return
        binary = self._resolved_binary()
        if binary is None or self._db_path is None:
            self._error = self._words.get(
                "hud_engine_missing", "The native HUD engine (fishao-hud-rs) is missing."
            )
            self.stateChanged.emit()
            return
        mode = self.effective_recognition()
        descriptors = self._resolved_descriptors() if mode == "icons" else None
        if mode == "icons" and descriptors is None:
            mode = "names"
        self._error = ""
        self._shop_open = False
        self._recognized = 0
        self._rows = 0
        self._status = None
        self._active_recognition = mode
        self._epoch += 1
        epoch = self._epoch
        proc = RustHudProcess(
            binary,
            self._db_path,
            descriptors,
            recognition=mode,
            data_dir=self._data_dir,
            hud_style=self._hud_style,
            hud_opacity=self._hud_opacity,
            lang=self._lang,
            on_status=lambda status: self._statusArrived.emit(epoch, status),
            on_frame=lambda frame: self._frameArrived.emit(epoch, frame),
            on_error=lambda message: self._errorArrived.emit(epoch, message),
            on_exit=lambda code: self._exitArrived.emit(epoch, code),
        )
        self._proc = proc
        self._scanning = True
        self._status_key = "hud_watching"
        self.stateChanged.emit()
        if self._data_dir is not None:
            self._data_dir.mkdir(parents=True, exist_ok=True)
        try:
            proc.start()
        except OSError as exc:
            self._proc = None
            self._scanning = False
            self._error = str(exc) or "The HUD process could not be started."
            self.stateChanged.emit()

    def _stop_scanning(self) -> None:
        proc = self._proc
        self._proc = None
        self._epoch += 1
        if proc is not None:
            proc.stop()
        changed = self._scanning or self._shop_open
        self._scanning = False
        self._shop_open = False
        self._recognized = 0
        self._rows = 0
        self._status = None
        self._active_recognition = ""
        if changed:
            self.stateChanged.emit()

    @Slot(int, object)
    def _on_status(self, epoch: int, obj: object) -> None:
        if epoch != self._epoch or not isinstance(obj, HudStatus):
            return
        self._status = obj
        self.stateChanged.emit()

    @Slot(int, object)
    def _on_frame(self, epoch: int, obj: object) -> None:
        if epoch != self._epoch or not isinstance(obj, HudFrame):
            return
        changed = (
            self._shop_open != obj.shop_open
            or self._recognized != obj.recognized_count
            or self._rows != obj.row_count
        )
        self._shop_open = obj.shop_open
        self._recognized = obj.recognized_count
        self._rows = obj.row_count
        if self._shop_open:
            self._status_key = "hud_open"
        elif self._scanning and self._status_key != "hud_paused":
            self._status_key = "hud_watching"
        if changed:
            self.stateChanged.emit()

    @Slot(int, str)
    def _on_error(self, epoch: int, message: str) -> None:
        if epoch != self._epoch:
            return
        self._error = message
        self.stateChanged.emit()

    @Slot(int, int)
    def _on_exit(self, epoch: int, code: int) -> None:
        if epoch != self._epoch:
            return
        self._proc = None
        self._scanning = False
        self._shop_open = False
        self._status = None
        if code != 0 and not self._error:
            self._error = f"HUD process exited with code {code}."
        self.stateChanged.emit()

    @Slot(result=bool)
    def resetCaptureSelection(self) -> bool:
        if self._closed:
            return False
        self._stop_scanning()
        binary = self._resolved_binary()
        if binary is None:
            return False
        proc = RustHudProcess(
            binary,
            self._db_path or Path("fishao.sqlite3"),
            None,
            data_dir=self._data_dir,
        )
        result = proc.reset_selection()
        if result:
            self._status_key = "hud_capture_reset"
            self.stateChanged.emit()
        return result

    def shutdown(self) -> None:
        self._closed = True
        self._stop_scanning()
        self._hotkey.unregister()
        self._enabled = False
