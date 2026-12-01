"""Qt controller orchestrating two-stage Fishmarket detection and passive HUD display."""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Property, QTimer, Qt, Signal, Slot

from ..store import Fish
from .analyzer import HudRow, build_hud_rows
from .detector import (
    Rect,
    ShopGeometry,
    detect_shop_geometry,
    geometry_still_valid,
    is_shop_title,
    list_content_hash,
    segment_shop_rows,
)
from .layout import compute_hud_rect
from .ocr import FishMatcher, OcrEngine, RapidOcrEngine, RecognizedRow, extract_rows_with_ocr
from .platform import create_capture_backend
from .platform.base import CaptureBackend, CapturedFrame
from .platform.hotkey import DEFAULT_HOTKEY, HotkeyBackend, create_hotkey_backend
from .renderer import render_hud_image


def physical_to_logical(rect: Rect, dpr: float) -> Rect:
    """Convert a physical-pixel rect from screen capture to Qt logical coordinates."""
    if not dpr or dpr <= 1.0:
        return rect
    return Rect(
        round(rect.x / dpr),
        round(rect.y / dpr),
        max(1, round(rect.width / dpr)),
        max(1, round(rect.height / dpr)),
    )


@dataclass(frozen=True)
class _TickOutcome:
    shop_open: bool
    unchanged: bool = False
    geometry: ShopGeometry | None = None
    hud_rect: Rect | None = None
    recognized: tuple[RecognizedRow, ...] = ()
    monitor_x: int | None = None
    monitor_y: int | None = None
    game_running: bool = True
    game_visible: bool = True
    game_focused: bool = True
    error: str = ""


class ShopHudService(QObject):
    """Manages passive Fishmarket HUD lifecycle alongside the main FISHAO Market app.

    The feature toggle only registers the global shortcut; no screen capture
    starts until the user presses it.  A second press stops capture again.
    Focus loss pauses capture and game exit returns to the ready state.

    - Phase 0: Idle while the shortcut has not armed capture (0% OCR / capture).
    - Phase 1: Lightweight pixel-signature detector (~2 Hz, <4 ms, NO OCR).
    - Phase 2: Offline RapidOCR runs ONLY when the shop is open AND list pixels changed.
    """

    stateChanged = Signal()
    rowsChanged = Signal()
    geometryChanged = Signal()
    _tickDelivered = Signal(object)
    _portalEvent = Signal(str, str)
    _hotkeyPressed = Signal()
    _hotkeyError = Signal(str)

    POLL_MS = 450
    PAUSED_POLL_MS = 1200
    CLOSE_DEBOUNCE = 2
    ERROR_BACKOFF_MS = 5000
    ERROR_BACKOFF_MAX_MS = 30000

    def __init__(
        self,
        parent=None,
        *,
        data_dir: Path | None = None,
        capture_backend: CaptureBackend | None = None,
        ocr_engine: OcrEngine | None = None,
        wayland_overlay=None,
        hotkey_backend: HotkeyBackend | None = None,
    ):
        super().__init__(parent)
        self._data_dir = data_dir
        self._capture = capture_backend
        self._capture_custom = capture_backend is not None
        self._ocr: OcrEngine = ocr_engine if ocr_engine is not None else RapidOcrEngine()
        self._wayland_overlay = wayland_overlay
        self._wayland_probed = wayland_overlay is not None
        self._hotkey: HotkeyBackend = (
            hotkey_backend if hotkey_backend is not None else create_hotkey_backend()
        )
        self._hotkey_text = getattr(self._hotkey, "text", DEFAULT_HOTKEY)

        self._normal_rows: dict[int, Fish] = {}
        self._shiny_rows: dict[int, Fish] = {}
        self._matcher: FishMatcher | None = None
        self._meta: dict[int, tuple[int, int]] = {}
        self._factors: dict[int, float] = {}
        self._custom_config: dict | None = None
        self._lang = "cs"
        self._words: dict[str, str] = {}

        self._enabled = False
        self._scanning = False
        self._awaiting_capture = False
        self._game_running = False
        self._shop_open = False
        self._error = ""
        self._error_backoff_ms = 0
        self._last_worker_error = ""
        self._status_key = "hud_off"

        self._hud_rect = Rect(0, 0, 380, 190)
        self._monitor_xy: tuple[int | None, int | None] = (None, None)
        self._last_recognized: list[RecognizedRow] = []
        self._hud_rows: list[HudRow] = []
        self._qml_rows: list[dict] = []

        # Worker-thread state (guarded by single-thread executor).
        self._worker_open = False
        self._worker_miss_streak = 0
        self._worker_last_hash = b""
        self._worker_last_geom: ShopGeometry | None = None
        self._worker_busy = False
        self._closed = False
        self._executor = ThreadPoolExecutor(1, thread_name_prefix="shop-hud")

        self._timer = QTimer(self)
        self._timer.setInterval(self.POLL_MS)
        self._timer.timeout.connect(self._poll)

        self._tickDelivered.connect(self._on_tick, Qt.ConnectionType.QueuedConnection)
        self._portalEvent.connect(self._on_portal_event, Qt.ConnectionType.QueuedConnection)
        self._hotkeyPressed.connect(self.toggleScanning, Qt.ConnectionType.QueuedConnection)
        self._hotkeyError.connect(self._on_hotkey_error, Qt.ConnectionType.QueuedConnection)

    enabled = Property(bool, lambda self: self._enabled, notify=stateChanged)
    scanning = Property(bool, lambda self: self._scanning, notify=stateChanged)
    shopOpen = Property(bool, lambda self: self._shop_open, notify=stateChanged)
    gameRunning = Property(bool, lambda self: self._game_running, notify=stateChanged)
    awaitingCapture = Property(bool, lambda self: self._awaiting_capture, notify=stateChanged)
    useQmlWindow = Property(bool, lambda self: self._use_qml_window(), notify=stateChanged)
    statusText = Property(str, lambda self: self._status_text(), notify=stateChanged)
    hotkeyText = Property(str, lambda self: self._hotkey_text, notify=stateChanged)
    buttonText = Property(str, lambda self: self._button_text(), notify=stateChanged)
    hudX = Property(int, lambda self: self._hud_rect.x, notify=geometryChanged)
    hudY = Property(int, lambda self: self._hud_rect.y, notify=geometryChanged)
    hudWidth = Property(int, lambda self: self._hud_rect.width, notify=geometryChanged)
    hudHeight = Property(int, lambda self: self._hud_rect.height, notify=geometryChanged)
    rows = Property("QVariantList", lambda self: self._qml_rows, notify=rowsChanged)
    headers = Property("QVariantMap", lambda self: self._headers_map(), notify=stateChanged)

    def _use_qml_window(self) -> bool:
        return self._wayland_overlay is None or not getattr(self._wayland_overlay, "available", False)

    def _headers_map(self) -> dict[str, str]:
        return {
            "fish": self._words.get("hud_col_fish", "Ryba"),
            "min": self._words.get("hud_col_min", "Min"),
            "score": self._words.get("hud_col_score", "Výhodnost"),
            "max": self._words.get("hud_col_max", "Max"),
        }

    def _button_text(self) -> str:
        if not self._enabled:
            return self._words.get("hud_button_off", "Herní HUD: vyp")
        if self._scanning:
            return self._words.get("hud_button_scanning", "● Herní HUD: snímám")
        return self._words.get("hud_button_ready", "Herní HUD: připraven")

    def _status_text(self) -> str:
        if self._error:
            base = self._words.get("hud_error", "HUD chyba")
            return f"{base}: {self._error}"
        text = self._words.get(self._status_key, "")
        return text.replace("{hotkey}", self._hotkey_text)

    def update_catalog_data(
        self,
        normal_rows: list[Fish],
        shiny_rows: list[Fish],
        lang: str,
        words: dict[str, str],
        meta: dict[int, tuple[int, int]] | None = None,
        factors: dict[int, float] | None = None,
        custom_config: dict | None = None,
    ) -> None:
        """Keep the HUD synchronized with Market's catalog, prices and language."""
        self._normal_rows = {f.id: f for f in normal_rows}
        self._shiny_rows = {f.id: f for f in shiny_rows}
        self._matcher = FishMatcher(normal_rows) if normal_rows else None
        self._lang = lang
        self._words = dict(words)
        if meta is not None:
            self._meta = dict(meta)
        if factors is not None:
            self._factors = dict(factors)
        if custom_config is not None:
            self._custom_config = dict(custom_config)

        if self._shop_open and self._last_recognized:
            self._rebuild_rows()
        self.stateChanged.emit()

    def set_language(self, lang: str, words: dict[str, str]) -> None:
        self._lang = lang
        self._words = dict(words)
        if self._shop_open and self._last_recognized:
            self._rebuild_rows()
        self.stateChanged.emit()

    @Slot()
    def toggle(self) -> None:
        self.setEnabled(not self._enabled)

    @Slot(bool)
    def setEnabled(self, active: bool) -> None:
        if active == self._enabled or self._closed:
            return
        self._error = ""
        if not active:
            self._stop_scanning()
            self._hotkey.unregister()
            self._enabled = False
            self._status_key = "hud_off"
            self.stateChanged.emit()
            return

        if not self._hotkey.register(
            lambda: self._hotkeyPressed.emit(),
            on_error=lambda reason: self._hotkeyError.emit(reason),
        ):
            self._enabled = False
            self._error = getattr(self._hotkey, "error", "") or self._words.get(
                "hud_hotkey_unavailable",
                "Global HUD shortcut could not be registered.",
            )
            self._hotkey.unregister()
            self.stateChanged.emit()
            return

        self._enabled = True
        self._scanning = False
        self._status_key = "hud_ready"
        self.stateChanged.emit()

    @Slot()
    def toggleScanning(self) -> None:
        """Start or stop capture; bound to the global HUD shortcut."""
        if self._closed or not self._enabled:
            return
        if self._scanning:
            self._stop_scanning()
        else:
            self._start_scanning()

    def _start_scanning(self) -> None:
        if self._scanning:
            return
        self._probe_wayland_overlay()
        if self._capture is None and not self._capture_custom:
            self._capture = create_capture_backend(self._data_dir)
        if self._capture is None:
            self._error = "Unsupported platform"
            self._status_key = "hud_ready"
            self.stateChanged.emit()
            return

        self._scanning = True
        self._error = ""
        self._error_backoff_ms = 0
        self._reset_worker_state()
        self._awaiting_capture = True
        self._status_key = "hud_selecting"
        self.stateChanged.emit()
        try:
            self._capture.start(
                on_ready=lambda: self._portalEvent.emit("ready", ""),
                on_error=lambda reason: self._portalEvent.emit("error", reason),
            )
        except Exception as exc:
            self._scanning = False
            self._awaiting_capture = False
            self._error = str(exc) or repr(exc)
            self._status_key = "hud_ready"
            self.stateChanged.emit()

    def _stop_scanning(self) -> None:
        was_scanning = self._scanning
        self._scanning = False
        self._timer.stop()
        self._awaiting_capture = False
        self._game_running = False
        self._hide_hud()
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass
        self._reset_worker_state()
        self._status_key = "hud_ready"
        if was_scanning:
            self.stateChanged.emit()

    @Slot(QObject)
    def attachNativeWindow(self, window) -> None:
        """Hide the QML HUD from captures so the detector never sees itself."""
        if sys.platform != "win32" or window is None:
            return
        try:
            win_id = int(window.winId())
        except (AttributeError, RuntimeError, TypeError, ValueError):
            win_id = 0
        if not win_id:
            # The native handle may not exist during the first visible change.
            retries = getattr(self, "_native_attach_retries", 0)
            if retries < 3:
                self._native_attach_retries = retries + 1
                QTimer.singleShot(50 * (retries + 1), lambda: self.attachNativeWindow(window))
            return
        self._native_attach_retries = 0
        from .platform.windows import exclude_from_capture

        # Qt already applies click-through/topmost/no-activate from the QML flags.
        # Only the anti-capture affinity is missing, and it must not alter styles.
        if not exclude_from_capture(win_id) and getattr(self, "_exclude_warned_hwnd", None) != win_id:
            self._exclude_warned_hwnd = win_id
            print(
                f"[ShopHud] capture exclusion failed for hwnd {win_id}; using cached geometry",
                file=sys.stderr,
            )

    def _probe_wayland_overlay(self) -> None:
        if self._wayland_probed:
            return
        self._wayland_probed = True
        if not sys.platform.startswith("linux"):
            return
        try:
            from .platform.wayland_overlay import WaylandLayerShellOverlay

            overlay = WaylandLayerShellOverlay()
            if overlay.connect():
                self._wayland_overlay = overlay
            else:
                overlay.close()
        except Exception:
            self._wayland_overlay = None

    @Slot(str)
    def _on_hotkey_error(self, reason: str) -> None:
        if self._closed or not self._enabled:
            return
        self._error = reason or self._words.get(
            "hud_hotkey_unavailable",
            "Global HUD shortcut could not be registered.",
        )
        self._stop_scanning()
        self._hotkey.unregister()
        self._enabled = False
        self._status_key = "hud_off"
        self.stateChanged.emit()

    @Slot(str, str)
    def _on_portal_event(self, kind: str, detail: str) -> None:
        if self._closed or not self._enabled or not self._scanning:
            return
        self._awaiting_capture = False
        if kind == "error":
            self._scanning = False
            self._error = detail
            self._timer.stop()
            self._hide_hud()
            if self._capture is not None:
                try:
                    self._capture.stop()
                except Exception:
                    pass
            self._status_key = "hud_ready"
            self.stateChanged.emit()
            return
        self._status_key = "hud_watching"
        self._timer.setInterval(self.POLL_MS)
        self._timer.start()
        self.stateChanged.emit()
        self._poll()

    def _reset_worker_state(self) -> None:
        self._worker_open = False
        self._worker_miss_streak = 0
        self._worker_last_hash = b""
        self._worker_last_geom = None

    def _hide_hud(self) -> None:
        was_open = self._shop_open
        self._shop_open = False
        self._last_recognized = []
        self._hud_rows = []
        self._qml_rows = []
        if self._wayland_overlay is not None:
            try:
                self._wayland_overlay.hide()
            except Exception:
                pass
        if was_open:
            self.rowsChanged.emit()
            self.stateChanged.emit()

    def _poll(self) -> None:
        if (
            not self._enabled
            or not self._scanning
            or self._closed
            or self._worker_busy
            or self._capture is None
        ):
            return
        if not self._capture.is_ready():
            return
        self._worker_busy = True
        matcher = self._matcher
        self._executor.submit(self._run_tick, self._capture, matcher)

    def _run_tick(self, capture: CaptureBackend, matcher: FishMatcher | None) -> None:
        try:
            outcome = self._evaluate_tick(capture, matcher)
            self._last_worker_error = ""
        except Exception as exc:
            message = str(exc) or repr(exc)
            # Log each distinct failure once instead of on every poll tick.
            if message != self._last_worker_error:
                print(f"[ShopHud] worker error: {exc!r}", file=sys.stderr)
                self._last_worker_error = message
            outcome = _TickOutcome(shop_open=False, game_running=True, error=message)
        if not self._closed:
            self._tickDelivered.emit(outcome)

    def _evaluate_tick(self, capture: CaptureBackend, matcher: FishMatcher | None) -> _TickOutcome:
        # Phase 0: never grab a frame unless the game is running, visible and focused.
        state = capture.game_state()
        if not state.running:
            self._reset_worker_state()
            return _TickOutcome(
                shop_open=False,
                game_running=False,
                game_visible=False,
                game_focused=False,
            )
        if not state.visible or not state.focused:
            self._reset_worker_state()
            return _TickOutcome(
                shop_open=False,
                game_running=True,
                game_visible=state.visible,
                game_focused=state.focused,
            )

        frame = capture.grab_frame()
        if frame is None or frame.rgb is None:
            return self._handle_missing_shop()

        return self.process_frame(frame, matcher)

    def process_frame(self, frame: CapturedFrame, matcher: FishMatcher | None) -> _TickOutcome:
        """Pure two-stage frame evaluator (directly callable in unit tests)."""
        rgb = frame.rgb
        # Phase 1: fast (<4 ms) visual signature check, NO OCR.  While the shop
        # is already open, trust its cached geometry as long as the cream list
        # and title are intact: the HUD itself sits in the right margin and must
        # not make a full scan report "shop closed".
        geom = None
        known = self._worker_last_geom
        if self._worker_open and known is not None and geometry_still_valid(rgb, known):
            geom = known
        else:
            geom = detect_shop_geometry(rgb)
        if geom is None:
            return self._handle_missing_shop()

        # On first transition closed -> open, verify the title once to prevent false positives.
        if not self._worker_open:
            tb = geom.title_box
            title_crop = rgb[tb.y:tb.bottom, tb.x:tb.right, :3]
            title_boxes = self._ocr.read(title_crop)
            title_text = " ".join(b.text for b in title_boxes)
            if not is_shop_title(title_text):
                return self._handle_missing_shop()
            self._worker_open = True
            self._worker_last_hash = b""

        self._worker_miss_streak = 0
        self._worker_last_geom = geom

        # Phase 2: skip OCR completely if cream list pixels are unchanged.
        digest = list_content_hash(rgb, geom)
        if digest and digest == self._worker_last_hash:
            return _TickOutcome(
                shop_open=True,
                unchanged=True,
                geometry=geom,
                monitor_x=frame.monitor_x,
                monitor_y=frame.monitor_y,
                game_running=True,
            )

        rows = segment_shop_rows(rgb, geom)
        recognized = (
            extract_rows_with_ocr(rgb, geom, rows, self._ocr, matcher)
            if matcher is not None
            else []
        )
        self._worker_last_hash = digest
        # Capture coordinates are physical pixels; QML windows use logical pixels.
        hud_rect = physical_to_logical(
            compute_hud_rect(frame.origin_x, frame.origin_y, geom, len(recognized)),
            frame.dpr,
        )
        return _TickOutcome(
            shop_open=True,
            unchanged=False,
            geometry=geom,
            hud_rect=hud_rect,
            recognized=tuple(recognized),
            monitor_x=frame.monitor_x,
            monitor_y=frame.monitor_y,
            game_running=True,
        )

    def _handle_missing_shop(self) -> _TickOutcome:
        if not self._worker_open:
            return _TickOutcome(shop_open=False, game_running=True)
        self._worker_miss_streak += 1
        if self._worker_miss_streak < self.CLOSE_DEBOUNCE:
            return _TickOutcome(shop_open=True, unchanged=True, game_running=True)
        self._reset_worker_state()
        return _TickOutcome(shop_open=False, game_running=True)

    @Slot(object)
    def _on_tick(self, outcome: _TickOutcome) -> None:
        self._worker_busy = False
        if self._closed or not self._enabled or not self._scanning:
            return

        if outcome.error:
            self._error = outcome.error
            self._hide_hud()
            # Back off exponentially instead of retrying a failing capture/OCR
            # every 450 ms; polling keeps running so the HUD recovers by itself.
            self._error_backoff_ms = min(
                self.ERROR_BACKOFF_MAX_MS,
                max(self.ERROR_BACKOFF_MS, self._error_backoff_ms * 2),
            )
            if self._timer.interval() != self._error_backoff_ms:
                self._timer.setInterval(self._error_backoff_ms)
            self.stateChanged.emit()
            return
        if self._error:
            self._error = ""
        self._error_backoff_ms = 0

        # The game exited: stop capture and return to the ready state.  The
        # feature stays enabled and the shortcut stays registered, so the user
        # can arm scanning again after restarting FISHAO.
        self._game_running = outcome.game_running
        if not outcome.game_running:
            self._stop_scanning()
            self._status_key = "hud_game_closed"
            self.stateChanged.emit()
            return

        # Focus loss or minimizing means do not grab the screen at all: on
        # Windows the capture rectangle could contain another window.
        if not outcome.game_visible or not outcome.game_focused:
            self._status_key = "hud_paused"
            self._hide_hud()
            target_ms = self.PAUSED_POLL_MS
            if self._timer.interval() != target_ms:
                self._timer.setInterval(target_ms)
            self.stateChanged.emit()
            return

        # Adjust polling interval dynamically (slow when idle, snappy when game runs).
        target_ms = self.POLL_MS
        if self._timer.interval() != target_ms:
            self._timer.setInterval(target_ms)

        if not outcome.shop_open:
            self._status_key = "hud_watching"
            self._hide_hud()
            self.stateChanged.emit()
            return

        self._status_key = "hud_open"
        if outcome.unchanged:
            if not self._shop_open:
                self._shop_open = True
                self.stateChanged.emit()
            return

        self._shop_open = True
        self._last_recognized = list(outcome.recognized)
        self._monitor_xy = (outcome.monitor_x, outcome.monitor_y)
        if outcome.hud_rect is not None and outcome.hud_rect != self._hud_rect:
            self._hud_rect = outcome.hud_rect
            self.geometryChanged.emit()
        self._rebuild_rows()
        self.stateChanged.emit()

    @staticmethod
    def _same_presentation(a: list[dict], b: list[dict]) -> bool:
        """Compare visible row content, ignoring freshly re-cropped thumbnails."""
        if len(a) != len(b):
            return False
        for left, right in zip(a, b):
            if {k: v for k, v in left.items() if k != "thumbnail"} != {
                k: v for k, v in right.items() if k != "thumbnail"
            }:
                return False
        return True

    def _rebuild_rows(self) -> None:
        hud_rows = build_hud_rows(
            self._last_recognized,
            self._normal_rows,
            self._shiny_rows,
            self._lang,
            self._meta,
            self._factors,
            self._custom_config,
        )
        qml_rows = [row.to_qml_dict() for row in hud_rows]
        # Mouse hover/compression noise changes the thumbnail bytes but not the
        # actual fish/price texts.  Do not rebuild the QML list in that case:
        # Image { cache: false } would reload every thumbnail and visibly blink.
        if self._same_presentation(qml_rows, self._qml_rows):
            return
        self._hud_rows = hud_rows
        self._qml_rows = qml_rows
        self.rowsChanged.emit()
        self._present_wayland()

    def _present_wayland(self) -> None:
        if self._wayland_overlay is None or not getattr(self._wayland_overlay, "available", False):
            return
        if not self._shop_open:
            self._wayland_overlay.hide()
            return
        qimg = render_hud_image(
            self._hud_rows,
            self._hud_rect.width,
            self._hud_rect.height,
            self._headers_map(),
            empty_text=self._words.get("hud_empty", "—"),
        )
        raw = bytes(qimg.constBits())[:qimg.sizeInBytes()]
        self._wayland_overlay.show_argb(
            raw,
            self._hud_rect.x,
            self._hud_rect.y,
            qimg.width(),
            qimg.height(),
            monitor_x=self._monitor_xy[0],
            monitor_y=self._monitor_xy[1],
        )

    def shutdown(self) -> None:
        self._closed = True
        self._stop_scanning()
        self._hotkey.unregister()
        self._enabled = False
        if self._wayland_overlay is not None:
            try:
                self._wayland_overlay.close()
            except Exception:
                pass
            self._wayland_overlay = None
        self._executor.shutdown(wait=True, cancel_futures=True)
