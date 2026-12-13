"""Qt controller orchestrating two-stage Fishmarket detection and passive HUD display."""

from __future__ import annotations

import os
import sys
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QObject, Property, QTimer, Qt, Signal, Slot

from ..store import Fish
from .analyzer import HudRow, build_hud_rows
from .detector import (
    Rect,
    ShopGeometry,
    detect_shop_geometry,
    edge_signatures_changed,
    frame_grid,
    geometry_still_valid,
    grids_similar,
    is_shop_title,
    list_content_hash,
    list_grid,
    list_signature,
    list_value_edges,
    segment_shop_rows,
    title_grid,
)

if TYPE_CHECKING:
    import numpy as np
from .layout import (
    HUD_STYLES,
    HUD_STYLE_CORNER_GAUGE,
    HUD_STYLE_FLOATING_TABS,
    HUD_STYLE_INLINE_PILLS,
    HUD_STYLE_SIDE_PANEL,
    compute_hud_rect,
)
from .ocr import FishMatcher, OcrEngine, RapidOcrEngine, RecognizedRow, extract_rows_with_ocr
from .platform import create_capture_backend
from .platform.base import CaptureBackend, CapturedFrame
from .platform.hotkey import DEFAULT_HOTKEY, HotkeyBackend, create_hotkey_backend
from .renderer import render_hud_image


def physical_to_logical(
    rect: Rect,
    dpr: float,
    *,
    monitor_phys_origin: tuple[int, int] | None = None,
    monitor_logical_origin: tuple[int, int] | None = None,
) -> Rect:
    """Convert a physical-pixel rect from screen capture to Qt logical coordinates."""
    scale = max(1.0, float(dpr or 1.0))
    if monitor_phys_origin is not None and monitor_logical_origin is not None:
        dx = rect.x - monitor_phys_origin[0]
        dy = rect.y - monitor_phys_origin[1]
        return Rect(
            monitor_logical_origin[0] + round(dx / scale),
            monitor_logical_origin[1] + round(dy / scale),
            max(1, round(rect.width / scale)),
            max(1, round(rect.height / scale)),
        )
    return Rect(
        round(rect.x / scale),
        round(rect.y / scale),
        max(1, round(rect.width / scale)),
        max(1, round(rect.height / scale)),
    )


def _normalize_monitor_name(name: str) -> str:
    cleaned = name.strip()
    if cleaned.startswith("\\\\.\\"):
        cleaned = cleaned[4:]
    return cleaned.lower()


def _resolve_monitor_logical_origin(monitor_name: str) -> tuple[int, int] | None:
    """Resolve a platform monitor name to its Qt logical origin (GUI thread only)."""
    if not monitor_name or monitor_name.strip().lower() == "offscreen":
        return None
    try:
        from PySide6.QtGui import QGuiApplication
    except ImportError:
        return None
    if QGuiApplication.instance() is None:
        return None
    screens = QGuiApplication.screens()
    if not screens:
        return None
    for screen in screens:
        try:
            if screen.name() == monitor_name:
                geom = screen.geometry()
                return (int(geom.x()), int(geom.y()))
        except Exception:
            continue
    target = _normalize_monitor_name(monitor_name)
    if not target:
        return None
    for screen in screens:
        try:
            if _normalize_monitor_name(screen.name()) == target:
                geom = screen.geometry()
                return (int(geom.x()), int(geom.y()))
        except Exception:
            continue
    return None


@dataclass(frozen=True)
class _TickOutcome:
    shop_open: bool
    unchanged: bool = False
    geometry: ShopGeometry | None = None
    hud_rect: Rect | None = None
    phys_hud_rect: Rect | None = None
    recognized: tuple[RecognizedRow, ...] = ()
    row_count: int = 0
    monitor_x: int | None = None
    monitor_y: int | None = None
    monitor_phys_origin: tuple[int, int] | None = None
    monitor_name: str = ""
    dpr: float = 1.0
    game_running: bool = True
    game_visible: bool = True
    game_focused: bool = True
    error: str = ""
    skipped_unchanged: bool = False
    epoch: int = 0
    hud_style: str = ""
    needs_clean_capture: bool = False
    frame_origin_x: int = 0
    frame_origin_y: int = 0


class ShopHudService(QObject):
    """Manages passive Fishmarket HUD lifecycle alongside the main FISHAO Market app.

    The feature toggle only registers the global shortcut; no screen capture
    starts until the user presses it.  A second press stops capture again.
    Focus loss pauses capture and game exit returns to the ready state.

    - Phase 0: Idle while the shortcut has not armed capture (0% OCR / capture).
    - Phase 1: Lightweight pixel-signature detector (~10 Hz, <2 ms, NO OCR).
    - Phase 2: Offline RapidOCR runs ONLY when the shop is open AND list pixels changed.
    """

    stateChanged = Signal()
    rowsChanged = Signal()
    geometryChanged = Signal()
    hudStyleChanged = Signal()
    _tickDelivered = Signal(object)
    _portalEvent = Signal(str, str)
    _hotkeyPressed = Signal()
    _hotkeyError = Signal(str)

    POLL_MS = 100
    PAUSED_POLL_MS = 1000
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
        self._last_wayland_error = ""
        self._status_key = "hud_off"

        self._hud_rect = Rect(0, 0, 380, 190)
        self._hud_style: str = HUD_STYLE_SIDE_PANEL
        self._worker_hud_style: str = HUD_STYLE_SIDE_PANEL
        self._last_geom: ShopGeometry | None = None
        self._last_frame_origin: tuple[int, int] | None = None
        self._last_frame_meta: dict = {}
        self._wayland_overlay_drawn: bool = False
        self._wayland_overlay_present: bool = False
        self._wayland_just_painted: bool = False
        self._clean_capture_pending: bool = False
        self._last_hud_dpr: float = 1.0
        self._monitor_xy: tuple[int | None, int | None] = (None, None)
        self._last_recognized: list[RecognizedRow] = []
        self._visible_row_count: int = 0
        self._hud_rows: list[HudRow] = []
        self._qml_rows: list[dict] = []
        self._hud_window: QObject | None = None
        self._win_affinity_hwnd: int = 0
        self._win_affinity_applied: bool = False
        self._win_click_through_applied: bool = False
        self._win_affinity_retries: int = 0
        self._win_affinity_warned_hwnd: int | None = None

        # Worker-thread state (guarded by single-thread executor).
        self._worker_epoch: int = 0
        self._worker_seen_epoch: int = 0
        self._worker_open = False
        self._worker_miss_streak = 0
        self._worker_last_hash = b""
        self._worker_last_geom: ShopGeometry | None = None
        self._worker_last_rgb: np.ndarray | None = None
        self._worker_last_origin: tuple[int, int, float] | None = None
        self._worker_last_recognized: tuple[RecognizedRow, ...] = ()
        self._worker_last_row_count: int = 0
        self._worker_closed_grid: np.ndarray | None = None
        self._worker_open_list_grid: np.ndarray | None = None
        self._worker_open_title_grid: np.ndarray | None = None
        self._worker_open_signature: bytes = b""
        self._worker_open_edges: tuple[np.ndarray, ...] = ()
        self._debug_last_game_state: tuple[bool, bool, bool] | None = None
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
    hudStyle = Property(
        str,
        lambda self: self._hud_style,
        lambda self, value: self.set_hud_style(value),
        notify=hudStyleChanged,
    )

    def _use_qml_window(self) -> bool:
        return self._wayland_overlay is None or not getattr(self._wayland_overlay, "available", False)

    @property
    def hud_style(self) -> str:
        return self._hud_style

    def set_hud_style(self, style: str) -> None:
        """Switch the HUD presentation style live, without restarting capture."""
        if style not in HUD_STYLES:
            raise ValueError(f"Unknown HUD style: {style!r}")
        if style == self._hud_style:
            return
        self._hud_style = style
        self._worker_hud_style = style
        self.hudStyleChanged.emit()
        if (
            self._shop_open
            and self._last_geom is not None
            and self._last_frame_origin is not None
        ):
            origin_x, origin_y = self._last_frame_origin
            dpr = self._last_hud_dpr
            row_count = self._visible_row_count or len(self._hud_rows)
            phys_rect = compute_hud_rect(
                origin_x,
                origin_y,
                self._last_geom,
                row_count,
                dpr=dpr,
                style=style,
            )
            logical_rect = physical_to_logical(
                phys_rect,
                dpr,
                monitor_phys_origin=self._last_frame_meta.get("monitor_phys_origin"),
                monitor_logical_origin=_resolve_monitor_logical_origin(
                    self._last_frame_meta.get("monitor_name", "")
                ),
            )
            if logical_rect != self._hud_rect:
                self._hud_rect = logical_rect
                self.geometryChanged.emit()
        self._present_wayland()
        self._reassert_win_topmost()

    @Slot(str)
    def setHudStyle(self, style: str) -> None:
        self.set_hud_style(style)

    @staticmethod
    def _debug_enabled() -> bool:
        val = os.environ.get("FISHAO_HUD_DEBUG", "").strip()
        return bool(val) and val != "0"

    def _debug(self, message: str) -> None:
        if self._debug_enabled():
            print(f"[ShopHud] {message}", file=sys.stderr)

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
        self._worker_epoch += 1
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

    @staticmethod
    def _safe_release_worker_resources(release_fn) -> None:
        try:
            release_fn()
        except Exception:
            pass

    @staticmethod
    def _is_window_visible(window) -> bool:
        is_vis = getattr(window, "isVisible", None)
        if callable(is_vis):
            try:
                return bool(is_vis())
            except RuntimeError:
                return False
        return True

    def _stop_scanning(self) -> None:
        was_scanning = self._scanning
        self._scanning = False
        self._timer.stop()
        self._awaiting_capture = False
        self._game_running = False
        self._hide_hud()
        self._worker_epoch += 1
        if self._capture is not None:
            try:
                self._capture.stop()
            except Exception:
                pass
            release_fn = getattr(self._capture, "release_worker_resources", None)
            if callable(release_fn) and not self._closed:
                try:
                    self._executor.submit(self._safe_release_worker_resources, release_fn)
                except Exception:
                    pass
        self._status_key = "hud_ready"
        if was_scanning:
            self.stateChanged.emit()

    def _reassert_win_topmost(self) -> None:
        if sys.platform != "win32" or self._closed or self._hud_window is None:
            return
        if not self._is_window_visible(self._hud_window):
            return
        try:
            win_id = int(self._hud_window.winId())
        except (AttributeError, RuntimeError, TypeError, ValueError):
            return
        if not win_id:
            return
        from .platform import windows as win_platform

        if not self._win_click_through_applied:
            click_fn = getattr(win_platform, "apply_click_through", None)
            if callable(click_fn):
                try:
                    if click_fn(win_id):
                        self._win_click_through_applied = True
                except Exception:
                    pass
        if not self._win_affinity_applied:
            exclude_fn = getattr(win_platform, "exclude_from_capture", None)
            if callable(exclude_fn):
                try:
                    if exclude_fn(win_id):
                        self._win_affinity_applied = True
                except Exception:
                    pass
        assert_fn = getattr(win_platform, "assert_topmost_no_activate", None)
        if callable(assert_fn):
            try:
                assert_fn(win_id)
            except Exception:
                pass

    @Slot(QObject)
    def attachNativeWindow(self, window) -> None:
        """Hide the QML HUD from captures so the detector never sees itself."""
        if sys.platform != "win32" or window is None or self._closed:
            return
        self._hud_window = window
        try:
            win_id = int(window.winId())
        except (AttributeError, RuntimeError, TypeError, ValueError):
            win_id = 0
        if not win_id:
            # The native handle may not exist during the first visible change.
            retries = getattr(self, "_native_attach_retries", 0)
            if retries < 3:
                self._native_attach_retries = retries + 1
                QTimer.singleShot(
                    50 * (retries + 1),
                    lambda: (
                        self.attachNativeWindow(window)
                        if not self._closed and self._is_window_visible(window)
                        else None
                    ),
                )
            return
        self._native_attach_retries = 0
        if win_id != self._win_affinity_hwnd:
            self._win_affinity_hwnd = win_id
            self._win_affinity_applied = False
            self._win_affinity_retries = 0
            self._win_click_through_applied = False

        from .platform import windows as win_platform

        # In-shop overlays must never steal clicks from [-]/[+]/PRODAT and
        # must stay invisible to the capture backend.
        if not self._win_click_through_applied:
            click_fn = getattr(win_platform, "apply_click_through", None)
            if callable(click_fn):
                try:
                    if click_fn(win_id):
                        self._win_click_through_applied = True
                except Exception:
                    pass
        assert_fn = getattr(win_platform, "assert_topmost_no_activate", None)
        if callable(assert_fn) and self._is_window_visible(window):
            try:
                assert_fn(win_id)
            except Exception:
                pass

        # Qt already applies click-through/topmost/no-activate from the QML flags.
        # Only the anti-capture affinity is missing, and it must not alter styles.
        if not self._win_affinity_applied:
            ok = False
            try:
                ok = bool(win_platform.exclude_from_capture(win_id))
            except Exception:
                ok = False
            if ok:
                self._win_affinity_applied = True
                self._win_affinity_retries = 0
            elif self._win_affinity_retries < 3:
                self._win_affinity_retries += 1
                QTimer.singleShot(
                    50,
                    lambda: (
                        self.attachNativeWindow(window)
                        if not self._closed and self._is_window_visible(window)
                        else None
                    ),
                )
            elif self._win_affinity_warned_hwnd != win_id:
                self._win_affinity_warned_hwnd = win_id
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
        self._debug(f"portal event: kind={kind!r} detail={detail!r}")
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
        self._worker_last_rgb = None
        self._worker_last_origin = None
        self._worker_last_recognized = ()
        self._worker_last_row_count = 0
        self._worker_closed_grid = None
        self._worker_open_list_grid = None
        self._worker_open_title_grid = None
        self._worker_open_signature = b""
        self._worker_open_edges = ()

    def _cache_closed_frame(
        self,
        rgb: np.ndarray | None,
        origin: tuple[int, int, float],
        fgrid: np.ndarray | None = None,
    ) -> None:
        self._worker_open_list_grid = None
        self._worker_open_title_grid = None
        self._worker_open_signature = b""
        self._worker_open_edges = ()
        self._worker_last_rgb = rgb
        self._worker_last_origin = origin
        if rgb is not None and getattr(rgb, "ndim", 0) >= 2:
            self._worker_closed_grid = fgrid if fgrid is not None else frame_grid(rgb)
        else:
            self._worker_closed_grid = None

    def _cache_open_frame(
        self,
        rgb: np.ndarray,
        geom: ShopGeometry,
        origin: tuple[int, int, float],
    ) -> None:
        self._worker_open_list_grid = list_grid(rgb, geom)
        self._worker_open_title_grid = title_grid(rgb, geom)
        self._worker_open_signature = list_signature(rgb, geom)
        self._worker_open_edges = list_value_edges(
            rgb, geom, [item.row for item in self._worker_last_recognized]
        )
        self._worker_closed_grid = None
        self._worker_last_rgb = rgb
        self._worker_last_origin = origin

    def _hide_hud(self) -> None:
        was_open = self._shop_open
        self._shop_open = False
        self._last_recognized = []
        self._visible_row_count = 0
        self._hud_rows = []
        self._qml_rows = []
        if self._wayland_overlay is not None:
            try:
                self._wayland_overlay.hide()
            except Exception:
                pass
        self._wayland_overlay_drawn = False
        self._wayland_overlay_present = False
        self._wayland_just_painted = False
        self._clean_capture_pending = False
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
        epoch = self._worker_epoch
        self._executor.submit(self._run_tick, self._capture, matcher, epoch)

    def _run_tick(
        self,
        capture: CaptureBackend,
        matcher: FishMatcher | None,
        epoch: int | None = None,
    ) -> None:
        tick_epoch = self._worker_epoch if epoch is None else epoch
        try:
            outcome = self._evaluate_tick(capture, matcher, epoch=tick_epoch)
            if outcome.epoch != tick_epoch:
                outcome = replace(outcome, epoch=tick_epoch)
            self._last_worker_error = ""
        except Exception as exc:
            message = str(exc) or repr(exc)
            # Log each distinct failure once instead of on every poll tick.
            if message != self._last_worker_error:
                print(f"[ShopHud] worker error: {exc!r}", file=sys.stderr)
                self._last_worker_error = message
            outcome = _TickOutcome(
                shop_open=False,
                game_running=True,
                error=message,
                epoch=tick_epoch,
            )
        if not self._closed:
            self._tickDelivered.emit(outcome)

    def _evaluate_tick(
        self,
        capture: CaptureBackend,
        matcher: FishMatcher | None,
        epoch: int | None = None,
    ) -> _TickOutcome:
        if epoch is not None and epoch != self._worker_seen_epoch:
            self._reset_worker_state()
            self._worker_seen_epoch = epoch
        if epoch is not None and epoch != self._worker_epoch:
            return _TickOutcome(shop_open=False, game_running=True, epoch=epoch)

        # Phase 0: never grab a frame unless the game is running, visible and focused.
        state = capture.game_state()
        gs_key = (state.running, state.visible, state.focused)
        if gs_key != self._debug_last_game_state:
            self._debug_last_game_state = gs_key
            self._debug(
                f"game_state: running={state.running} visible={state.visible} focused={state.focused}"
            )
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
            self._debug("grab_frame -> None")
            return self._handle_missing_shop()

        outcome = self.process_frame(frame, matcher)
        return replace(
            outcome,
            frame_origin_x=int(frame.origin_x),
            frame_origin_y=int(frame.origin_y),
            hud_style=outcome.hud_style or self._worker_hud_style,
        )

    @staticmethod
    def _frame_monitor_info(frame: CapturedFrame) -> tuple[tuple[int, int] | None, str]:
        mon_ox = getattr(frame, "monitor_origin_x", None)
        mon_oy = getattr(frame, "monitor_origin_y", None)
        mon_phys_origin = (
            (int(mon_ox), int(mon_oy))
            if mon_ox is not None and mon_oy is not None
            else None
        )
        mon_name = str(getattr(frame, "monitor_name", "") or "")
        return mon_phys_origin, mon_name

    def process_frame(self, frame: CapturedFrame, matcher: FishMatcher | None) -> _TickOutcome:
        """Pure two-stage frame evaluator (directly callable in unit tests)."""
        worker_style = self._worker_hud_style
        if worker_style not in HUD_STYLES:
            worker_style = HUD_STYLE_SIDE_PANEL
        rgb = frame.rgb
        dpr = max(1.0, float(frame.dpr or 1.0))
        origin = (frame.origin_x, frame.origin_y, float(frame.dpr))
        mon_phys_origin, mon_name = self._frame_monitor_info(frame)

        # Fast path 0: identical buffer object & origin (unless mid-close-debounce).
        if (
            rgb is not None
            and rgb is self._worker_last_rgb
            and origin == self._worker_last_origin
            and not (self._worker_open and self._worker_miss_streak > 0)
        ):
            return _TickOutcome(
                shop_open=self._worker_open,
                unchanged=True,
                geometry=self._worker_last_geom if self._worker_open else None,
                monitor_x=frame.monitor_x,
                monitor_y=frame.monitor_y,
                monitor_phys_origin=mon_phys_origin,
                monitor_name=mon_name,
                dpr=dpr,
                game_running=True,
                skipped_unchanged=True,
            )

        valid_rgb = rgb is not None and getattr(rgb, "ndim", 0) == 3 and rgb.shape[2] >= 3
        fgrid: np.ndarray | None = None

        # Fast path 1: shop closed & coarse frame grid matches last closed grid.
        if not self._worker_open and valid_rgb:
            fgrid = frame_grid(rgb)
            if origin == self._worker_last_origin and grids_similar(fgrid, self._worker_closed_grid):
                self._worker_last_rgb = rgb
                return _TickOutcome(
                    shop_open=False,
                    unchanged=True,
                    monitor_x=frame.monitor_x,
                    monitor_y=frame.monitor_y,
                    monitor_phys_origin=mon_phys_origin,
                    monitor_name=mon_name,
                    dpr=dpr,
                    game_running=True,
                    skipped_unchanged=True,
                )

        # Fast path 2: shop open, not mid-close-debounce, & left 62% list + title unchanged.
        cached_geom = self._worker_last_geom
        if (
            self._worker_open
            and cached_geom is not None
            and self._worker_miss_streak == 0
            and valid_rgb
            and origin == self._worker_last_origin
            and rgb.shape[1] == cached_geom.frame_width
            and rgb.shape[0] == cached_geom.frame_height
        ):
            lgrid = list_grid(rgb, cached_geom)
            tgrid = title_grid(rgb, cached_geom)
            skip_unchanged = False
            if (
                grids_similar(lgrid, self._worker_open_list_grid)
                and grids_similar(tgrid, self._worker_open_title_grid)
            ):
                signature = list_signature(rgb, cached_geom)
                if signature == self._worker_open_signature:
                    skip_unchanged = True
                else:
                    edges = list_value_edges(
                        rgb, cached_geom, [item.row for item in self._worker_last_recognized]
                    )
                    fully_recognized = (
                        len(self._worker_last_recognized) >= self._worker_last_row_count
                    )
                    if fully_recognized and not edge_signatures_changed(
                        edges, self._worker_open_edges
                    ):
                        # Background/hover tint changed, but names and unit
                        # prices are identical: keep the cached OCR result.
                        # With a placeholder row we must not skip: an unknown
                        # fish may have become matchable.
                        self._worker_open_signature = signature
                        self._worker_open_edges = edges
                        skip_unchanged = True
            if skip_unchanged:
                self._worker_last_rgb = rgb
                return _TickOutcome(
                    shop_open=True,
                    unchanged=True,
                    geometry=cached_geom,
                    monitor_x=frame.monitor_x,
                    monitor_y=frame.monitor_y,
                    monitor_phys_origin=mon_phys_origin,
                    monitor_name=mon_name,
                    dpr=dpr,
                    game_running=True,
                    skipped_unchanged=True,
                )

        # If the shop closed right after painting, do not resurrect the overlay
        # from a contaminated frame: fall straight into missing-shop handling.
        if (
            self._worker_open
            and cached_geom is not None
            and valid_rgb
            and self._wayland_overlay_drawn
            and worker_style in (HUD_STYLE_INLINE_PILLS, HUD_STYLE_CORNER_GAUGE)
            and not geometry_still_valid(rgb, cached_geom)
        ):
            outcome = self._handle_missing_shop()
            if not outcome.shop_open:
                self._cache_closed_frame(rgb if valid_rgb else None, origin, fgrid)
            return replace(outcome, hud_style=worker_style)

        # Wayland in-shop overlays (inline_pills/corner_gauge) are composited
        # into the PipeWire capture, so they contaminate list_box pixels.
        # floating_tabs/side_panel sit outside list_box and never reach here.
        if (
            self._worker_open
            and cached_geom is not None
            and valid_rgb
            and self._wayland_overlay_drawn
            and worker_style in (HUD_STYLE_INLINE_PILLS, HUD_STYLE_CORNER_GAUGE)
        ):
            if self._wayland_just_painted:
                # First contaminated frame after painting: refresh the visual
                # caches once so idle frames hit the fast path again.
                self._wayland_just_painted = False
                self._cache_open_frame(rgb, cached_geom, origin)
                return _TickOutcome(
                    shop_open=True,
                    unchanged=True,
                    geometry=cached_geom,
                    monitor_x=frame.monitor_x,
                    monitor_y=frame.monitor_y,
                    monitor_phys_origin=mon_phys_origin,
                    monitor_name=mon_name,
                    dpr=dpr,
                    game_running=True,
                    skipped_unchanged=True,
                    hud_style=worker_style,
                )
            # Genuine change while the overlay covers list_box: ask the GUI
            # thread to hide it and re-capture one clean frame for OCR.
            return _TickOutcome(
                shop_open=True,
                unchanged=False,
                geometry=cached_geom,
                monitor_x=frame.monitor_x,
                monitor_y=frame.monitor_y,
                monitor_phys_origin=mon_phys_origin,
                monitor_name=mon_name,
                dpr=dpr,
                game_running=True,
                hud_style=worker_style,
                needs_clean_capture=True,
            )

        # Phase 1: fast (<2 ms) visual signature check, NO OCR.  While the shop
        # is already open, trust its cached geometry as long as the cream list
        # and title are intact: the HUD itself sits in the right margin and must
        # not make a full scan report "shop closed".
        geom = None
        if self._worker_open and cached_geom is not None and geometry_still_valid(rgb, cached_geom):
            geom = cached_geom
        else:
            geom = detect_shop_geometry(rgb)
        if geom is None:
            if self._debug_enabled():
                shape = (
                    (rgb.shape[1], rgb.shape[0])
                    if rgb is not None and getattr(rgb, "ndim", 0) >= 2
                    else getattr(rgb, "shape", None)
                )
                self._debug(f"frame {shape}: detect_shop_geometry -> None")
            outcome = self._handle_missing_shop()
            if not outcome.shop_open:
                self._cache_closed_frame(rgb if valid_rgb else None, origin, fgrid)
            return outcome

        # On first transition closed -> open, verify the title once to prevent false positives.
        if not self._worker_open:
            tb = geom.title_box
            title_crop = rgb[tb.y:tb.bottom, tb.x:tb.right, :3]
            if title_crop.size > 0 and title_crop.shape[0] < 48:
                import numpy as np
                from PIL import Image

                pil = Image.fromarray(title_crop)
                title_crop = np.asarray(
                    pil.resize(
                        (title_crop.shape[1] * 2, title_crop.shape[0] * 2),
                        Image.Resampling.LANCZOS,
                    )
                )
            title_boxes = self._ocr.read(title_crop)
            title_text = " ".join(b.text for b in title_boxes)
            matched_title = is_shop_title(title_text)
            self._debug(
                f"closed->open: frame={geom.frame} list_box={geom.list_box} "
                f"title={title_text!r} is_shop_title={matched_title}"
            )
            if not matched_title:
                outcome = self._handle_missing_shop()
                if not outcome.shop_open:
                    self._cache_closed_frame(rgb if valid_rgb else None, origin, fgrid)
                return outcome
            self._worker_open = True
            self._worker_last_hash = b""

        origin_changed = self._worker_last_origin is not None and origin != self._worker_last_origin
        geom_changed = cached_geom is not None and geom != cached_geom
        self._worker_miss_streak = 0
        self._worker_last_geom = geom

        # Phase 2: skip OCR completely if cream list pixels are unchanged.
        digest = list_content_hash(rgb, geom)
        if digest and digest == self._worker_last_hash:
            if not origin_changed and not geom_changed:
                self._cache_open_frame(rgb, geom, origin)
                return _TickOutcome(
                    shop_open=True,
                    unchanged=True,
                    geometry=geom,
                    monitor_x=frame.monitor_x,
                    monitor_y=frame.monitor_y,
                    monitor_phys_origin=mon_phys_origin,
                    monitor_name=mon_name,
                    dpr=dpr,
                    game_running=True,
                )
            row_count = self._worker_last_row_count or len(self._worker_last_recognized)
            phys_hud_rect = compute_hud_rect(
                frame.origin_x,
                frame.origin_y,
                geom,
                row_count,
                dpr=frame.dpr,
                style=worker_style,
            )
            hud_rect = physical_to_logical(phys_hud_rect, frame.dpr)
            self._cache_open_frame(rgb, geom, origin)
            return _TickOutcome(
                shop_open=True,
                unchanged=False,
                geometry=geom,
                hud_rect=hud_rect,
                phys_hud_rect=phys_hud_rect,
                recognized=self._worker_last_recognized,
                row_count=row_count,
                monitor_x=frame.monitor_x,
                monitor_y=frame.monitor_y,
                monitor_phys_origin=mon_phys_origin,
                monitor_name=mon_name,
                dpr=dpr,
                game_running=True,
                skipped_unchanged=False,
                hud_style=worker_style,
            )

        rows = segment_shop_rows(rgb, geom)
        recognized = tuple(
            extract_rows_with_ocr(rgb, geom, rows, self._ocr, matcher)
            if matcher is not None
            else ()
        )
        self._worker_last_hash = digest
        self._worker_last_recognized = recognized
        self._worker_last_row_count = len(rows)
        self._cache_open_frame(rgb, geom, origin)
        # Capture coordinates are physical pixels; QML windows use logical pixels.
        phys_hud_rect = compute_hud_rect(
            frame.origin_x,
            frame.origin_y,
            geom,
            len(rows),
            dpr=frame.dpr,
            style=worker_style,
        )
        hud_rect = physical_to_logical(phys_hud_rect, frame.dpr)
        self._debug(
            f"phase2: rows={len(rows)} recognized={len(recognized)} hud_rect={hud_rect}"
        )
        return _TickOutcome(
            shop_open=True,
            unchanged=False,
            geometry=geom,
            hud_rect=hud_rect,
            phys_hud_rect=phys_hud_rect,
            recognized=recognized,
            row_count=len(rows),
            monitor_x=frame.monitor_x,
            monitor_y=frame.monitor_y,
            monitor_phys_origin=mon_phys_origin,
            monitor_name=mon_name,
            dpr=dpr,
            game_running=True,
            hud_style=worker_style,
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
        if (
            self._closed
            or not self._enabled
            or not self._scanning
            or outcome.epoch != self._worker_epoch
        ):
            return

        if outcome.error:
            self._error = outcome.error
            self._hide_hud()
            # Back off exponentially instead of retrying a failing capture/OCR
            # every 100 ms; polling keeps running so the HUD recovers by itself.
            self._error_backoff_ms = min(
                self.ERROR_BACKOFF_MAX_MS,
                max(self.ERROR_BACKOFF_MS, self._error_backoff_ms * 2),
            )
            if self._timer.interval() != self._error_backoff_ms:
                self._timer.setInterval(self._error_backoff_ms)
            self.stateChanged.emit()
            return
        had_error = bool(self._error)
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
            was_open = self._shop_open
            status_changed = self._status_key != "hud_watching" or had_error
            self._status_key = "hud_watching"
            if was_open:
                self._hide_hud()
            elif status_changed:
                self.stateChanged.emit()
            return

        self._status_key = "hud_open"
        tick_dpr = max(1.0, float(getattr(outcome, "dpr", 1.0) or 1.0))
        tick_dpr_changed = False
        tick_dpr_from_geometry = False
        if outcome.geometry is not None:
            tick_dpr_changed = tick_dpr != self._last_hud_dpr
            tick_dpr_from_geometry = True
            self._last_hud_dpr = tick_dpr
            self._last_geom = outcome.geometry
            self._last_frame_origin = (
                int(getattr(outcome, "frame_origin_x", 0) or 0),
                int(getattr(outcome, "frame_origin_y", 0) or 0),
            )
            self._last_frame_meta = {
                "monitor_phys_origin": getattr(outcome, "monitor_phys_origin", None),
                "monitor_name": getattr(outcome, "monitor_name", ""),
            }

        if getattr(outcome, "needs_clean_capture", False):
            # A genuine change happened under a Wayland in-shop overlay:
            # hide it so the next tick OCRs a clean, unobstructed frame.
            self._clean_capture_pending = True
            self._wayland_overlay_drawn = False
            self._wayland_overlay_present = False
            self._wayland_just_painted = False
            if self._wayland_overlay is not None:
                try:
                    self._wayland_overlay.hide()
                except Exception:
                    pass
            return

        if outcome.unchanged:
            if outcome.geometry is None:
                # Never resurrect the Wayland overlay on a geometry-less tick.
                if not self._shop_open:
                    self._shop_open = True
                    self._reassert_win_topmost()
                    self.stateChanged.emit()
                return
            if not self._shop_open:
                self._shop_open = True
                self._reassert_win_topmost()
                self.stateChanged.emit()
            elif self._clean_capture_pending:
                self._clean_capture_pending = False
                self._present_wayland()
            elif (
                self._wayland_overlay is not None
                and getattr(self._wayland_overlay, "available", False)
                and not self._wayland_overlay_present
            ):
                self._present_wayland()
            return

        self._shop_open = True
        self._last_recognized = list(outcome.recognized)
        self._visible_row_count = outcome.row_count or len(outcome.recognized)
        self._monitor_xy = (outcome.monitor_x, outcome.monitor_y)
        dpr = tick_dpr
        if tick_dpr_from_geometry:
            dpr_changed = tick_dpr_changed
        else:
            dpr_changed = dpr != self._last_hud_dpr
            self._last_hud_dpr = dpr

        phys_rect = getattr(outcome, "phys_hud_rect", None)
        if phys_rect is not None:
            mon_logical = _resolve_monitor_logical_origin(getattr(outcome, "monitor_name", ""))
            logical_rect = physical_to_logical(
                phys_rect,
                dpr,
                monitor_phys_origin=getattr(outcome, "monitor_phys_origin", None),
                monitor_logical_origin=mon_logical,
            )
        else:
            logical_rect = outcome.hud_rect

        outcome_style = getattr(outcome, "hud_style", "") or ""
        stale_style = bool(outcome_style) and outcome_style != self._hud_style
        geom_changed = (
            not stale_style
            and logical_rect is not None
            and logical_rect != self._hud_rect
        )
        if geom_changed:
            self._hud_rect = logical_rect
            self.geometryChanged.emit()
        presented = self._rebuild_rows()
        clean_capture_recovered = bool(self._clean_capture_pending)
        if clean_capture_recovered:
            self._clean_capture_pending = False
        if not presented and (geom_changed or dpr_changed or clean_capture_recovered):
            self._present_wayland()
        self._reassert_win_topmost()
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

    def _rebuild_rows(self) -> bool:
        hud_rows = build_hud_rows(
            self._last_recognized,
            self._normal_rows,
            self._shiny_rows,
            self._lang,
            self._meta,
            self._factors,
            self._custom_config,
            row_count=self._visible_row_count or None,
        )
        qml_rows = [row.to_qml_dict() for row in hud_rows]
        # Mouse hover/compression noise changes the thumbnail bytes but not the
        # actual fish/price texts.  Do not rebuild the QML list in that case:
        # Image { cache: false } would reload every thumbnail and visibly blink.
        if self._same_presentation(qml_rows, self._qml_rows):
            return False
        self._hud_rows = hud_rows
        self._qml_rows = qml_rows
        self.rowsChanged.emit()
        self._present_wayland()
        return True

    def _present_wayland(self) -> None:
        if self._wayland_overlay is None or not getattr(self._wayland_overlay, "available", False):
            return
        if not self._shop_open:
            self._wayland_overlay.hide()
            self._wayland_overlay_drawn = False
            self._wayland_overlay_present = False
            self._wayland_just_painted = False
            return
        # show_argb attaches the buffer at 1:1 logical pixels, so render at dpr=1.
        qimg = render_hud_image(
            self._hud_rows,
            self._hud_rect.width,
            self._hud_rect.height,
            self._headers_map(),
            empty_text=self._words.get("hud_empty", "—"),
            dpr=1.0,
            style=self._hud_style,
        )
        raw = bytes(qimg.constBits())[:qimg.sizeInBytes()]
        ok = self._wayland_overlay.show_argb(
            raw,
            self._hud_rect.x,
            self._hud_rect.y,
            qimg.width(),
            qimg.height(),
            monitor_x=self._monitor_xy[0],
            monitor_y=self._monitor_xy[1],
        )
        if ok:
            self._last_wayland_error = ""
            self._wayland_overlay_present = True
            in_shop = self._hud_style in (HUD_STYLE_INLINE_PILLS, HUD_STYLE_CORNER_GAUGE)
            self._wayland_overlay_drawn = in_shop
            self._wayland_just_painted = in_shop
        else:
            self._wayland_overlay_present = False
            self._wayland_overlay_drawn = False
            self._wayland_just_painted = False
            err = getattr(self._wayland_overlay, "last_error", "") or "show_argb returned False"
            if err != self._last_wayland_error:
                self._last_wayland_error = err
                print(f"[ShopHud] wayland overlay show_argb failed: {err}", file=sys.stderr)

    def shutdown(self) -> None:
        self._closed = True
        self._stop_scanning()
        self._hotkey.unregister()
        self._enabled = False
        self._hud_window = None
        if self._wayland_overlay is not None:
            try:
                self._wayland_overlay.close()
            except Exception:
                pass
            self._wayland_overlay = None
        release_future = None
        if self._capture is not None:
            release_fn = getattr(self._capture, "release_worker_resources", None)
            if callable(release_fn):
                try:
                    release_future = self._executor.submit(
                        self._safe_release_worker_resources, release_fn
                    )
                except Exception:
                    pass
        if release_future is not None:
            try:
                release_future.result(timeout=2.0)
            except Exception:
                pass
        self._executor.shutdown(wait=True, cancel_futures=True)
