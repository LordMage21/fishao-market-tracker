"""Qt controller orchestrating two-stage Fishmarket detection and passive HUD display."""

from __future__ import annotations

import os
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, TypedDict, cast

from PySide6.QtCore import QObject, Property, QTimer, Qt, Signal, Slot

from ..store import Fish
from ..types import (
    EstimateConfig, ExceptionMap, FishBaits, FishLocations, HudRowDict, ImageArray, Language,
    LocationCatalog,
)
from .analyzer import HudRow, build_hud_rows
from .detector import (
    DetectedRow,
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

from .layout import (
    HUD_STYLES,
    HUD_STYLE_CORNER_GAUGE,
    HUD_STYLE_FLOATING_TABS,
    HUD_STYLE_INLINE_PILLS,
    HUD_STYLE_SIDE_PANEL,
    compute_hud_rect,
    overlay_footprint_rects,
)
from .ocr import FishMatcher, OcrEngine, RapidOcrEngine, RecognizedRow, RowOcrCache, extract_rows_with_ocr
from .platform import create_capture_backend
from .platform.base import CaptureBackend, CapturedFrame, PushCaptureBackend
from .platform.hotkey import DEFAULT_HOTKEY, HotkeyBackend, create_hotkey_backend
from .renderer import render_hud_image
from .rust_bridge import (
    HudEngine,
    RustHudProcess,
    RustStreamFrame,
    RustStreamRow,
    RustStreamStatus,
    build_hud_rows_from_rust,
    find_descriptors_path,
    find_rust_hud_binary,
    resolve_hud_engine,
)

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    class _WaylandOverlay(Protocol):
        """Local view of the optional Wayland layer-shell overlay contract."""

        @property
        def available(self) -> bool: ...

        @property
        def last_error(self) -> str: ...

        @property
        def last_surface_created_at(self) -> float: ...

        def connect(self) -> bool: ...

        def show_argb(
            self,
            argb_bytes: bytes,
            x: int,
            y: int,
            width: int,
            height: int,
            monitor_x: int | None = None,
            monitor_y: int | None = None,
        ) -> bool: ...

        def hide(self) -> None: ...

        def close(self) -> None: ...

        def destroy_surface(self) -> None: ...

    class _NativeWindow(Protocol):
        """Native Qt window members used for Windows capture exclusion."""

        def winId(self) -> int: ...

        def isVisible(self) -> bool: ...


class _FrameMeta(TypedDict, total=False):
    """Physical origin metadata of the last frame, kept for live style switches."""

    monitor_phys_origin: tuple[int, int] | None
    monitor_name: str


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
    frame_seq: int = 0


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
    hudOpacityChanged = Signal()
    diagnosticsChanged = Signal()
    _tickDelivered = Signal(object)
    _portalEvent = Signal(str, str)
    _hotkeyPressed = Signal()
    _hotkeyError = Signal(str)
    _frameArrived = Signal(int)
    _rustStatus = Signal(int, object)
    _rustFrame = Signal(int, object)
    _rustError = Signal(int, str)
    _rustExited = Signal(int, int)

    ACTIVE_POLL_MS: int = 16
    POLL_MS: int = 100
    PAUSED_POLL_MS: int = 250
    PUSH_WATCHDOG_MS: int = 500
    CLEAN_SETTLE_MS: int = 60
    CLEAN_MAX_SETTLE_MS: int = 250
    CLEAN_WATERMARK_TIMEOUT_S: float = 2.0
    TOPMOST_HEARTBEAT_S: float = 0.5
    CLOSE_DEBOUNCE: int = 2
    WAYLAND_MAP_ANIMATION_GRACE_S: float = 0.40
    ERROR_BACKOFF_MS: int = 5000
    ERROR_BACKOFF_MAX_MS: int = 30000

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        data_dir: Path | None = None,
        db_path: Path | None = None,
        rust_binary: Path | None = None,
        rust_descriptors: Path | None = None,
        capture_backend: CaptureBackend | None = None,
        ocr_engine: OcrEngine | None = None,
        wayland_overlay: object | None = None,
        hotkey_backend: HotkeyBackend | None = None,
    ) -> None:
        super().__init__(parent)
        self._data_dir: Path | None = data_dir
        self._db_path: Path | None = db_path
        self._rust_binary: Path | None = rust_binary
        self._rust_descriptors: Path | None = rust_descriptors
        self._rust_proc: RustHudProcess | None = None
        self._rust_active: bool = False
        self._rust_native_overlay: bool = False
        self._rust_epoch: int = 0
        self._rust_launch_settings: tuple[str, int, str] = ("", 100, "")
        self._rust_status: RustStreamStatus | None = None
        self._rust_last_rows: tuple[RustStreamRow, ...] = ()
        self._capture: CaptureBackend | None = capture_backend
        self._capture_custom: bool = capture_backend is not None
        self._ocr_custom: bool = ocr_engine is not None
        self._ocr: OcrEngine = ocr_engine if ocr_engine is not None else RapidOcrEngine()
        self._wayland_overlay: _WaylandOverlay | None = cast(
            "_WaylandOverlay | None", wayland_overlay
        )
        self._wayland_probed: bool = wayland_overlay is not None
        self._hotkey: HotkeyBackend = (
            hotkey_backend if hotkey_backend is not None else create_hotkey_backend()
        )
        self._hotkey_text: str = getattr(self._hotkey, "text", DEFAULT_HOTKEY)

        self._normal_rows: dict[int, Fish] = {}
        self._shiny_rows: dict[int, Fish] = {}
        self._matcher: FishMatcher | None = None
        self._meta: dict[int, tuple[int, int]] = {}
        self._factors: dict[int, float] = {}
        self._custom_config: EstimateConfig | None = None
        self._baits: FishBaits = {}
        self._exceptions: ExceptionMap = {}
        self._locations: LocationCatalog = {}
        self._fish_locations: FishLocations = {}
        self._lang: Language = "cs"
        self._words: dict[str, str] = {}

        self._enabled: bool = False
        self._scanning: bool = False
        self._awaiting_capture: bool = False
        self._game_running: bool = False
        self._shop_open: bool = False
        self._error: str = ""
        self._error_backoff_ms: int = 0
        self._last_worker_error: str = ""
        self._last_wayland_error: str = ""
        self._status_key: str = "hud_off"

        self._hud_rect = Rect(0, 0, 380, 190)
        self._hud_style: str = HUD_STYLE_SIDE_PANEL
        self._worker_hud_style: str = HUD_STYLE_SIDE_PANEL
        self._last_geom: ShopGeometry | None = None
        self._last_frame_origin: tuple[int, int] | None = None
        self._last_frame_meta: _FrameMeta = {}
        self._overlay_present_in_capture: bool = False
        self._wayland_overlay_present: bool = False
        self._wayland_just_painted: bool = False
        self._clean_capture_pending: bool = False
        self._overlay_suppressed: bool = False
        self._hud_opacity: int = 100
        self._last_wayland_present_key: tuple[object, ...] | None = None
        self._last_topmost_at: float = 0.0
        self._last_change_at: float = 0.0
        self._last_presentation_key: tuple[object, ...] | None = None
        self._qml_has_thumbnails: bool = False
        self._push_capable: bool = False
        self._wake_lock: threading.Lock = threading.Lock()
        self._wake_signalled: bool = False
        self._wake_pending: bool = False
        self._last_arrival_at: float = 0.0
        self._settle_scheduled: bool = False
        self._clean_pending_since: float = 0.0
        self._clean_after_seq: int = 0
        self._last_hud_dpr: float = 1.0
        self._monitor_xy: tuple[int | None, int | None] = (None, None)
        self._last_recognized: list[RecognizedRow] = []
        self._visible_row_count: int = 0
        self._hud_rows: list[HudRow] = []
        self._qml_rows: list[HudRowDict] = []
        self._hud_window: object | None = None
        self._win_affinity_hwnd: int = 0
        self._win_affinity_applied: bool = False
        self._win_capture_excluded: bool = False
        self._win_click_through_applied: bool = False
        self._win_affinity_retries: int = 0
        self._win_affinity_warned_hwnd: int | None = None
        self._native_attach_retries: int = 0

        # Worker-thread state (guarded by single-thread executor).
        self._worker_ocr_cache: RowOcrCache = RowOcrCache()
        self._worker_epoch: int = 0
        self._worker_seen_epoch: int = 0
        self._worker_open: bool = False
        self._worker_miss_streak: int = 0
        self._worker_last_hash: bytes = b""
        self._worker_last_geom: ShopGeometry | None = None
        self._worker_last_rgb: ImageArray | None = None
        self._worker_last_origin: tuple[int, int, float] | None = None
        self._worker_last_recognized: tuple[RecognizedRow, ...] = ()
        self._worker_last_row_count: int = 0
        self._worker_closed_grid: NDArray[np.uint8] | None = None
        self._worker_open_list_grid: NDArray[np.uint8] | None = None
        self._worker_open_title_grid: NDArray[np.uint8] | None = None
        self._worker_open_signature: bytes = b""
        self._worker_open_edges: tuple[NDArray[np.uint8], ...] = ()
        self._worker_last_seq: int = 0
        self._worker_clean_after_seq: int = 0
        self._worker_last_had_thumbnails: bool = False
        self._worker_overlay_present: bool = False
        self._worker_last_rows: tuple[DetectedRow, ...] = ()
        self._worker_open_style: str = ""
        self._worker_last_rgb_had_overlay: bool = False
        self._worker_last_clean_rgb: ImageArray | None = None
        self._wayland_map_seen_at: float = 0.0
        self._worker_map_grace_until: float = 0.0
        self._debug_last_game_state: tuple[bool, bool, bool] | None = None
        self._worker_busy: bool = False
        self._closed: bool = False
        self._executor: ThreadPoolExecutor = ThreadPoolExecutor(1, thread_name_prefix="shop-hud")

        self._timer: QTimer = QTimer(self)
        self._timer.setInterval(self.POLL_MS)
        self._timer.timeout.connect(self._poll)

        self._tickDelivered.connect(self._on_tick, Qt.ConnectionType.QueuedConnection)
        self._portalEvent.connect(self._on_portal_event, Qt.ConnectionType.QueuedConnection)
        self._hotkeyPressed.connect(self.toggleScanning, Qt.ConnectionType.QueuedConnection)
        self._hotkeyError.connect(self._on_hotkey_error, Qt.ConnectionType.QueuedConnection)
        self._frameArrived.connect(self._on_frame_arrival, Qt.ConnectionType.QueuedConnection)
        self._rustStatus.connect(self._on_rust_status, Qt.ConnectionType.QueuedConnection)
        self._rustFrame.connect(self._on_rust_frame, Qt.ConnectionType.QueuedConnection)
        self._rustError.connect(self._on_rust_error, Qt.ConnectionType.QueuedConnection)
        self._rustExited.connect(self._on_rust_exit, Qt.ConnectionType.QueuedConnection)
        self.stateChanged.connect(lambda: self.diagnosticsChanged.emit())
        self.rowsChanged.connect(lambda: self.diagnosticsChanged.emit())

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
    rows = Property(
        "QVariantList",  # type: ignore[arg-type]  # Qt boundary: QVariantList has no Python type
        lambda self: self._qml_rows,
        notify=rowsChanged,
    )
    headers = Property(
        "QVariantMap",  # type: ignore[arg-type]  # Qt boundary: QVariantMap has no Python type
        lambda self: self._headers_map(),
        notify=stateChanged,
    )
    hudStyle = Property(
        str,
        lambda self: self._hud_style,
        lambda self, value: self.set_hud_style(value),
        notify=hudStyleChanged,
    )
    overlaySuppressed = Property(bool, lambda self: self._overlay_suppressed, notify=stateChanged)
    hudOpacity = Property(
        int,
        lambda self: self._hud_opacity,
        lambda self, value: self.set_hud_opacity(value),
        notify=hudOpacityChanged,
    )
    captureResetAvailable = Property(bool, lambda self: self._capture_reset_available(), notify=stateChanged)
    diagnosticsText = Property(str, lambda self: self._diagnostics_text(), notify=diagnosticsChanged)

    @property
    def _wayland_overlay_drawn(self) -> bool:
        """Backward-compatible alias for the generalized overlay-present flag."""
        return self._overlay_present_in_capture

    @_wayland_overlay_drawn.setter
    def _wayland_overlay_drawn(self, value: bool) -> None:
        self._overlay_present_in_capture = bool(value)

    def _use_qml_window(self) -> bool:
        if self._rust_native_overlay:
            return False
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
        self._last_wayland_present_key = None
        if self._rust_native_overlay and self._rust_proc is not None:
            self._rust_proc.set_style(style)
        self.hudStyleChanged.emit()
        self._refresh_overlay_present()
        if (
            style == HUD_STYLE_SIDE_PANEL
            and self._shop_open
            and not self._worker_last_had_thumbnails
        ):
            self._poll()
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

    def set_hud_opacity(self, opacity: int) -> None:
        try:
            value = int(opacity)
        except (TypeError, ValueError):
            return
        value = max(30, min(100, value))
        if value == self._hud_opacity:
            return
        self._hud_opacity = value
        if self._rust_native_overlay and self._rust_proc is not None:
            self._rust_proc.set_opacity(value)
        self.hudOpacityChanged.emit()
        self._last_wayland_present_key = None
        if self._shop_open:
            self._present_wayland()

    @Slot(int)
    def setHudOpacity(self, opacity: int) -> None:
        self.set_hud_opacity(opacity)

    def _capture_reset_available(self) -> bool:
        if sys.platform.startswith("linux"):
            if os.environ.get("WAYLAND_DISPLAY") and os.environ.get("XDG_SESSION_TYPE", "wayland") != "x11":
                return True
        capture = self._capture
        if capture is None:
            return False
        if not callable(getattr(type(capture), "clear_saved_selection", None)):
            return False
        support = getattr(type(capture), "has_saved_selection_support", None)
        if callable(support):
            try:
                return bool(
                    cast(PushCaptureBackend, capture).has_saved_selection_support()
                )
            except Exception:
                return False
        return True

    @Slot(result=bool)
    def resetCaptureSelection(self) -> bool:
        if self._closed:
            return False
        self._stop_scanning()
        if self._capture is None and not self._capture_custom:
            try:
                self._capture = create_capture_backend(self._data_dir)
            except Exception:
                self._capture = None
        result = False
        capture = self._capture
        if capture is not None and callable(getattr(capture, "clear_saved_selection", None)):
            try:
                result = bool(
                    cast(PushCaptureBackend, capture).clear_saved_selection()
                )
            except Exception:
                result = False
        if result:
            self._status_key = "hud_capture_reset"
            self.stateChanged.emit()
        return result

    def _backend_label(self) -> str:
        if self._rust_native_overlay and self._rust_status is not None:
            return f"Rust HUD · {self._rust_status.overlay_backend}"
        if not self._use_qml_window():
            base = self._words.get(
                "hud_diag_wayland",
                "Překryv Wayland" if self._lang != "en" else "Wayland overlay",
            )
        else:
            base = self._words.get(
                "hud_diag_qml", "QML okno" if self._lang != "en" else "QML window"
            )
        return f"Rust HUD · {base}" if self._rust_active else base

    def _diagnostics_text(self) -> str:
        if not self._enabled and not self._scanning:
            return ""
        label = self._backend_label()
        if self._shop_open:
            recognized = sum(1 for row in self._hud_rows if row.fish_id != 0)
            total = max(self._visible_row_count, len(self._hud_rows))
            return f"{recognized}/{total} · {label}"
        if self._scanning:
            return label
        return self._status_text()

    @staticmethod
    def _supports_push(capture: object) -> bool:
        if capture is None:
            return False
        cls = type(capture)
        if not (
            callable(getattr(cls, "set_frame_callback", None))
            and callable(getattr(cls, "latest_seq", None))
        ):
            return False
        streaming_fn = getattr(cls, "is_push_streaming", None)
        if callable(streaming_fn):
            try:
                return bool(cast(PushCaptureBackend, capture).is_push_streaming())
            except Exception:
                return False
        return True

    def _should_defer_clean_settle(self, now: float | None = None) -> bool:
        if not (self._clean_capture_pending and self._push_capable and self._last_arrival_at):
            return False
        ts = time.monotonic() if now is None else now
        if self._clean_pending_since and (ts - self._clean_pending_since) * 1000.0 >= self.CLEAN_MAX_SETTLE_MS:
            return False
        return (ts - self._last_arrival_at) * 1000.0 < self.CLEAN_SETTLE_MS

    def _signal_frame_arrival(self) -> None:
        if self._closed:
            return
        with self._wake_lock:
            if self._wake_signalled:
                return
            self._wake_signalled = True
        seq = 0
        try:
            if self._capture is not None:
                seq = int(cast(PushCaptureBackend, self._capture).latest_seq())
        except Exception:
            seq = 0
        self._frameArrived.emit(seq)

    @Slot(int)
    def _on_frame_arrival(self, seq: int = 0) -> None:
        with self._wake_lock:
            self._wake_signalled = False
        now = time.monotonic()
        self._last_arrival_at = now
        if self._closed or not self._scanning:
            return
        if self._worker_busy:
            self._wake_pending = True
            return
        if self._should_defer_clean_settle(now):
            self._schedule_settle_retry()
            return
        self._poll()

    def _schedule_settle_retry(self) -> None:
        if self._settle_scheduled or self._closed:
            return
        self._settle_scheduled = True
        QTimer.singleShot(30, self._retry_settled_poll)

    def _retry_settled_poll(self) -> None:
        self._settle_scheduled = False
        if self._closed or not self._scanning:
            return
        if self._should_defer_clean_settle():
            self._schedule_settle_retry()
            return
        self._poll()

    def _desired_poll_ms(self, outcome: _TickOutcome | None = None) -> int:
        if self._push_capable:
            return self.PUSH_WATCHDOG_MS
        if self._shop_open or (outcome is not None and getattr(outcome, "shop_open", False)):
            return self.ACTIVE_POLL_MS
        if self._last_change_at and (time.monotonic() - self._last_change_at) < 2.0:
            return self.ACTIVE_POLL_MS
        return self.POLL_MS

    def _refresh_overlay_present(self) -> None:
        in_shop = self._hud_style in (HUD_STYLE_INLINE_PILLS, HUD_STYLE_CORNER_GAUGE)
        if not in_shop or self._overlay_suppressed or not self._shop_open:
            self._overlay_present_in_capture = False
            return
        if self._wayland_overlay_present and not self._use_qml_window():
            self._overlay_present_in_capture = True
            return
        if self._use_qml_window():
            if sys.platform.startswith("win") and self._win_capture_excluded:
                self._overlay_present_in_capture = False
                return
            window = self._hud_window
            if window is not None and not self._is_window_visible(window):
                self._overlay_present_in_capture = False
                return
            # No attached native window yet: QML binds visibility to shopOpen,
            # so an open in-shop QML window must be assumed captured.
            self._overlay_present_in_capture = True
            return
        self._overlay_present_in_capture = False

    def _complete_clean_capture(self) -> None:
        self._clean_capture_pending = False
        self._clean_pending_since = 0.0
        self._clean_after_seq = 0
        self._worker_clean_after_seq = 0
        if self._overlay_suppressed:
            self._overlay_suppressed = False
            self.stateChanged.emit()
        self._refresh_overlay_present()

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
        fallback = ""
        if self._status_key == "hud_capture_reset":
            fallback = (
                "Výběr obrazovky byl resetován."
                if self._lang != "en"
                else "Screen selection was reset."
            )
        text = self._words.get(self._status_key, fallback)
        return text.replace("{hotkey}", self._hotkey_text)

    def update_catalog_data(
        self,
        normal_rows: list[Fish],
        shiny_rows: list[Fish],
        lang: str,
        words: dict[str, str],
        meta: dict[int, tuple[int, int]] | None = None,
        factors: dict[int, float] | None = None,
        custom_config: EstimateConfig | None = None,
        baits: FishBaits | None = None,
        exceptions: ExceptionMap | None = None,
        locations: LocationCatalog | None = None,
        fish_locations: FishLocations | None = None,
    ) -> None:
        """Keep the HUD synchronized with Market's catalog, prices and language."""
        prev_lang = self._lang
        self._normal_rows = {f.id: f for f in normal_rows}
        self._shiny_rows = {f.id: f for f in shiny_rows}
        self._matcher = FishMatcher(normal_rows) if normal_rows else None
        self._lang = cast(Language, lang)
        self._words = dict(words)
        if (
            self._rust_native_overlay
            and self._rust_proc is not None
            and self._lang != prev_lang
        ):
            self._rust_proc.set_lang(self._lang)
        if meta is not None:
            self._meta = dict(meta)
        if factors is not None:
            self._factors = dict(factors)
        if custom_config is not None:
            self._custom_config = cast(EstimateConfig, dict(custom_config))
        if baits is not None:
            self._baits = dict(baits)
        if exceptions is not None:
            self._exceptions = dict(exceptions)
        if locations is not None:
            self._locations = dict(locations)
        if fish_locations is not None:
            self._fish_locations = dict(fish_locations)

        if self._shop_open and (self._last_recognized or self._rust_last_rows):
            self._rebuild_rows()
        self.stateChanged.emit()

    def set_language(self, lang: str, words: dict[str, str]) -> None:
        prev_lang = self._lang
        self._lang = cast(Language, lang)
        self._words = dict(words)
        if (
            self._rust_native_overlay
            and self._rust_proc is not None
            and self._lang != prev_lang
        ):
            self._rust_proc.set_lang(self._lang)
        if self._shop_open and (self._last_recognized or self._rust_last_rows):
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

    def _select_engine(self) -> HudEngine:
        if self._capture_custom or self._ocr_custom or self._db_path is None:
            return "python"
        binary = self._rust_binary if self._rust_binary is not None else find_rust_hud_binary()
        descriptors = (
            self._rust_descriptors
            if self._rust_descriptors is not None
            else find_descriptors_path()
        )
        return resolve_hud_engine(binary, descriptors)

    @staticmethod
    def _want_rust_native_overlay() -> bool:
        raw = os.environ.get("FISHAO_HUD_NATIVE_OVERLAY", "1").strip().lower()
        return raw not in ("0", "false", "no", "off")

    def _start_rust_scanning(self) -> bool:
        binary = self._rust_binary if self._rust_binary is not None else find_rust_hud_binary()
        descriptors = (
            self._rust_descriptors
            if self._rust_descriptors is not None
            else find_descriptors_path()
        )
        db_path = self._db_path
        if binary is None or descriptors is None or db_path is None:
            return False
        self._rust_epoch += 1
        epoch = self._rust_epoch
        launch_style = self._hud_style
        launch_opacity = self._hud_opacity
        launch_lang = self._lang
        proc = RustHudProcess(
            binary,
            db_path,
            descriptors,
            data_dir=self._data_dir,
            native_overlay=self._want_rust_native_overlay(),
            hud_style=launch_style,
            hud_opacity=launch_opacity,
            lang=launch_lang,
            on_status=lambda status: self._rustStatus.emit(epoch, status),
            on_frame=lambda frame: self._rustFrame.emit(epoch, frame),
            on_error=lambda message: self._rustError.emit(epoch, message),
            on_exit=lambda code: self._rustExited.emit(epoch, code),
        )
        self._rust_proc = proc
        self._rust_active = True
        self._rust_native_overlay = False
        self._rust_launch_settings = (launch_style, launch_opacity, launch_lang)
        self._rust_status = None
        self._rust_last_rows = ()
        self._scanning = True
        self._error = ""
        self._error_backoff_ms = 0
        self._awaiting_capture = True
        self._status_key = "hud_selecting"
        try:
            proc.start()
        except Exception as exc:
            self._rust_proc = None
            self._rust_active = False
            self._rust_native_overlay = False
            self._scanning = False
            self._awaiting_capture = False
            self._debug(f"Rust HUD launch failed, falling back to Python: {exc!r}")
            return False
        self.stateChanged.emit()
        return True

    @Slot(int, object)
    def _on_rust_status(self, epoch: int, status_obj: object) -> None:
        if (
            self._closed
            or not self._enabled
            or not self._scanning
            or not self._rust_active
            or epoch != self._rust_epoch
        ):
            return
        if isinstance(status_obj, RustStreamStatus):
            self._rust_status = status_obj
            self._rust_native_overlay = bool(status_obj.overlay_backend)
            if self._rust_native_overlay:
                if self._wayland_overlay is not None:
                    try:
                        self._wayland_overlay.hide()
                    except Exception:
                        pass
                self._wayland_overlay_present = False
                self._overlay_present_in_capture = False
                self._last_wayland_present_key = None
                # Re-sync any style/opacity/language changes made while waiting for startup.
                if self._rust_proc is not None:
                    launch_style, launch_opacity, launch_lang = self._rust_launch_settings
                    if self._hud_style != launch_style:
                        self._rust_proc.set_style(self._hud_style)
                    if self._hud_opacity != launch_opacity:
                        self._rust_proc.set_opacity(self._hud_opacity)
                    if self._lang != launch_lang:
                        self._rust_proc.set_lang(self._lang)
            else:
                self._probe_wayland_overlay()
            self._debug(
                f"rust status: backend={status_obj.backend!r} mode={status_obj.active_mode!r} "
                f"overlay_backend={status_obj.overlay_backend!r} "
                f"db_fish={status_obj.db_fish} descriptors={status_obj.descriptors}"
            )
        self._awaiting_capture = False
        if not self._shop_open:
            self._status_key = "hud_watching"
        self.stateChanged.emit()

    @Slot(int, object)
    def _on_rust_frame(self, epoch: int, frame_obj: object) -> None:
        if (
            self._closed
            or not self._enabled
            or not self._scanning
            or not self._rust_active
            or epoch != self._rust_epoch
        ):
            return
        if not isinstance(frame_obj, RustStreamFrame):
            return
        self._awaiting_capture = False
        self._error = ""
        self._game_running = True
        self._apply_rust_frame(frame_obj)

    def _apply_rust_frame(self, frame: RustStreamFrame) -> None:
        """Apply one SQLite-enriched frame from the Rust HUD daemon to the overlay."""
        if not frame.shop_open or frame.geometry is None:
            was_open = self._shop_open
            status_changed = self._status_key != "hud_watching"
            self._status_key = "hud_watching"
            self._rust_last_rows = ()
            if was_open:
                self._hide_hud()
            elif status_changed:
                self.stateChanged.emit()
            return

        self._status_key = "hud_open"
        self._shop_open = True
        self._rust_last_rows = frame.rows
        self._visible_row_count = len(frame.rows)
        self._last_geom = frame.geometry
        self._last_frame_origin = (frame.origin_x, frame.origin_y)
        dpr = max(1.0, float(frame.dpr or 1.0))
        self._last_hud_dpr = dpr
        mon_phys_origin = (
            (frame.monitor_x, frame.monitor_y)
            if frame.monitor_x is not None and frame.monitor_y is not None
            else None
        )
        self._last_frame_meta = {
            "monitor_phys_origin": mon_phys_origin,
            "monitor_name": frame.monitor_name,
        }
        self._monitor_xy = (frame.monitor_x, frame.monitor_y)
        phys_rect = compute_hud_rect(
            frame.origin_x,
            frame.origin_y,
            frame.geometry,
            self._visible_row_count,
            dpr=dpr,
            style=self._hud_style,
        )
        logical_rect = physical_to_logical(
            phys_rect,
            dpr,
            monitor_phys_origin=mon_phys_origin,
            monitor_logical_origin=_resolve_monitor_logical_origin(frame.monitor_name),
        )
        geom_changed = logical_rect != self._hud_rect
        if geom_changed:
            self._hud_rect = logical_rect
            self.geometryChanged.emit()
        presented = self._rebuild_rows()
        if not presented and geom_changed:
            self._present_wayland()
        self._reassert_win_topmost()
        self.stateChanged.emit()

    @Slot(int, str)
    def _on_rust_error(self, epoch: int, message: str) -> None:
        if self._closed or not self._rust_active or epoch != self._rust_epoch:
            return
        self._error = message
        self.stateChanged.emit()

    @Slot(int, int)
    def _on_rust_exit(self, epoch: int, code: int) -> None:
        if self._closed or not self._rust_active or epoch != self._rust_epoch:
            return
        self._debug(f"rust hud exited unexpectedly with code={code}")
        self._rust_proc = None
        self._rust_active = False
        self._rust_native_overlay = False
        self._rust_status = None
        self._rust_last_rows = ()
        self._scanning = False
        self._awaiting_capture = False
        self._game_running = False
        self._hide_hud()
        self._status_key = "hud_ready"
        self.stateChanged.emit()

    def _start_scanning(self) -> None:
        if self._scanning:
            return
        if self._select_engine() == "rust":
            if not self._want_rust_native_overlay():
                self._probe_wayland_overlay()
            if self._start_rust_scanning():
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
        self._push_capable = self._supports_push(self._capture)
        if self._push_capable:
            try:
                cast(PushCaptureBackend, self._capture).set_frame_callback(
                    self._signal_frame_arrival
                )
            except Exception:
                self._push_capable = False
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
    def _safe_release_worker_resources(release_fn: Callable[[], None]) -> None:
        try:
            release_fn()
        except Exception:
            pass

    @staticmethod
    def _is_window_visible(window: object) -> bool:
        is_vis = getattr(window, "isVisible", None)
        if callable(is_vis):
            try:
                return bool(is_vis())
            except RuntimeError:
                return False
        return True

    def _unregister_frame_callback(self) -> None:
        capture = self._capture
        if capture is not None and self._supports_push(capture):
            try:
                cast(PushCaptureBackend, capture).set_frame_callback(None)
            except Exception:
                pass
        self._push_capable = False

    def _stop_scanning(self) -> None:
        was_scanning = self._scanning
        self._scanning = False
        rust_proc = self._rust_proc
        self._rust_epoch += 1
        self._rust_proc = None
        self._rust_active = False
        self._rust_native_overlay = False
        self._rust_status = None
        self._rust_last_rows = ()
        if rust_proc is not None:
            try:
                rust_proc.stop()
            except Exception:
                pass
        try:
            self._worker_ocr_cache.clear()
        except Exception:
            pass
        self._wake_pending = False
        self._unregister_frame_callback()
        self._timer.stop()
        self._awaiting_capture = False
        self._game_running = False
        self._hide_hud()
        self._wayland_map_seen_at = 0.0
        self._worker_map_grace_until = 0.0
        if self._wayland_overlay is not None:
            destroy_fn = getattr(self._wayland_overlay, "destroy_surface", None)
            if callable(destroy_fn):
                try:
                    destroy_fn()
                except Exception:
                    pass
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

    @staticmethod
    def _apply_win_capture_exclusion(win_platform: object, win_id: int) -> tuple[bool, bool]:
        """Return ``(affinity_applied, truly_excluded)`` for ``win_id``.

        Uses ``exclude_from_capture_mode`` when available and not overridden by a
        test patch on ``exclude_from_capture``, distinguishing true
        ``WDA_EXCLUDEFROMCAPTURE`` from the older ``WDA_MONITOR`` black-box
        fallback.
        """
        exclude_fn = getattr(win_platform, "exclude_from_capture", None)
        mode_fn = getattr(win_platform, "exclude_from_capture_mode", None)
        use_mode = (
            callable(mode_fn)
            and callable(exclude_fn)
            and getattr(exclude_fn, "__module__", "") == getattr(win_platform, "__name__", "")
        )
        try:
            if use_mode and callable(mode_fn):
                mode = mode_fn(win_id)
                if mode == "excluded":
                    return True, True
                if mode == "monitor":
                    return True, False
                return False, False
            if callable(exclude_fn) and bool(exclude_fn(win_id)):
                return True, True
        except Exception:
            return False, False
        return False, False

    def _reassert_win_topmost(self) -> None:
        if sys.platform != "win32" or self._closed or self._hud_window is None:
            return
        if not self._is_window_visible(self._hud_window):
            return
        try:
            win_id = int(cast("_NativeWindow", self._hud_window).winId())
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
            applied, excluded = self._apply_win_capture_exclusion(win_platform, win_id)
            if applied:
                self._win_affinity_applied = True
                self._win_capture_excluded = excluded
                self._refresh_overlay_present()
        assert_fn = getattr(win_platform, "assert_topmost_no_activate", None)
        if callable(assert_fn):
            try:
                assert_fn(win_id)
            except Exception:
                pass
        self._last_topmost_at = time.monotonic()

    @Slot(QObject)
    def attachNativeWindow(self, window: QObject | None) -> None:
        """Hide the QML HUD from captures so the detector never sees itself."""
        if sys.platform != "win32" or window is None or self._closed:
            return
        self._hud_window = window
        try:
            win_id = int(cast("_NativeWindow", window).winId())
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
            self._win_capture_excluded = False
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
            applied, excluded = self._apply_win_capture_exclusion(win_platform, win_id)
            if applied:
                self._win_affinity_applied = True
                self._win_capture_excluded = excluded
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
        self._refresh_overlay_present()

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
                self._wayland_overlay = cast("_WaylandOverlay", overlay)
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
            self._unregister_frame_callback()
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
        self._push_capable = self._supports_push(self._capture)
        self._status_key = "hud_watching"
        self._timer.setInterval(self._desired_poll_ms())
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
        self._worker_last_seq = 0
        self._worker_clean_after_seq = 0
        self._worker_last_had_thumbnails = False
        self._worker_overlay_present = False
        self._worker_last_rows = ()
        self._worker_open_style = ""
        self._worker_last_rgb_had_overlay = False
        self._worker_last_clean_rgb = None

    def _cache_closed_frame(
        self,
        rgb: ImageArray | None,
        origin: tuple[int, int, float],
        fgrid: NDArray[np.uint8] | None = None,
        seq: int = 0,
    ) -> None:
        if seq:
            self._worker_last_seq = seq
        self._worker_open_list_grid = None
        self._worker_open_title_grid = None
        self._worker_open_signature = b""
        self._worker_open_edges = ()
        self._worker_open_style = ""
        self._worker_last_rgb = rgb
        self._worker_last_rgb_had_overlay = False
        self._worker_last_clean_rgb = None
        self._worker_last_origin = origin
        if rgb is not None and getattr(rgb, "ndim", 0) >= 2:
            self._worker_closed_grid = fgrid if fgrid is not None else frame_grid(rgb)
        else:
            self._worker_closed_grid = None

    def _cache_open_frame(
        self,
        rgb: ImageArray,
        geom: ShopGeometry,
        origin: tuple[int, int, float],
        ignore_rects: list[Rect] | None = None,
        seq: int = 0,
    ) -> None:
        if seq:
            self._worker_last_seq = seq
        self._worker_open_list_grid = list_grid(rgb, geom, ignore_rects=ignore_rects)
        self._worker_open_title_grid = title_grid(rgb, geom)
        self._worker_open_signature = list_signature(rgb, geom, ignore_rects=ignore_rects)
        edge_rows = (
            list(self._worker_last_rows)
            if self._worker_last_rows
            else [item.row for item in self._worker_last_recognized]
        )
        self._worker_open_edges = list_value_edges(
            rgb,
            geom,
            edge_rows,
            ignore_rects=ignore_rects,
        )
        self._worker_open_style = self._worker_hud_style
        self._worker_closed_grid = None
        self._worker_last_rgb = rgb
        self._worker_last_rgb_had_overlay = bool(
            getattr(self, "_worker_overlay_present", False)
        )
        if not self._worker_last_rgb_had_overlay:
            self._worker_last_clean_rgb = rgb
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
        self._overlay_present_in_capture = False
        self._wayland_overlay_present = False
        self._wayland_just_painted = False
        self._clean_capture_pending = False
        self._clean_pending_since = 0.0
        self._overlay_suppressed = False
        self._clean_after_seq = 0
        self._worker_clean_after_seq = 0
        self._last_wayland_present_key = None
        if was_open:
            self.rowsChanged.emit()
            self.stateChanged.emit()

    def _poll(self) -> None:
        capture = self._capture
        if not self._enabled or not self._scanning or self._closed or capture is None:
            return
        if self._worker_busy:
            self._wake_pending = True
            return
        if not capture.is_ready():
            return
        if self._should_defer_clean_settle():
            self._schedule_settle_retry()
            return
        self._wake_pending = False
        self._worker_busy = True
        self._worker_overlay_present = bool(self._overlay_present_in_capture)
        if self._clean_after_seq > self._worker_clean_after_seq:
            self._worker_clean_after_seq = self._clean_after_seq
        matcher = self._matcher
        epoch = self._worker_epoch
        self._executor.submit(self._run_tick, capture, matcher, epoch)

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
        seq = frame.frame_seq if isinstance(getattr(frame, "frame_seq", 0), int) else 0
        return replace(
            outcome,
            frame_origin_x=int(frame.origin_x),
            frame_origin_y=int(frame.origin_y),
            hud_style=outcome.hud_style or self._worker_hud_style,
            frame_seq=outcome.frame_seq or seq,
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
        rgb = cast(ImageArray | None, frame.rgb)
        dpr = max(1.0, float(frame.dpr or 1.0))
        origin = (frame.origin_x, frame.origin_y, float(frame.dpr))
        mon_phys_origin, mon_name = self._frame_monitor_info(frame)
        seq = frame.frame_seq if isinstance(getattr(frame, "frame_seq", 0), int) else 0
        # GUI-thread snapshots taken by _poll (also safe for direct test calls).
        self._worker_overlay_present = bool(self._overlay_present_in_capture)
        if self._clean_after_seq > self._worker_clean_after_seq:
            self._worker_clean_after_seq = self._clean_after_seq
        thumbs_refresh_needed = (
            worker_style == HUD_STYLE_SIDE_PANEL
            and self._worker_open
            and not self._worker_last_had_thumbnails
        )

        # Clean-capture watermark: frames at/below it were captured while the
        # overlay still covered the list; never OCR them.
        if (
            self._worker_open
            and self._worker_clean_after_seq > 0
            and 0 < seq <= self._worker_clean_after_seq
        ):
            return _TickOutcome(
                shop_open=True,
                unchanged=False,
                geometry=self._worker_last_geom,
                monitor_x=frame.monitor_x,
                monitor_y=frame.monitor_y,
                monitor_phys_origin=mon_phys_origin,
                monitor_name=mon_name,
                dpr=dpr,
                game_running=True,
                hud_style=worker_style,
                needs_clean_capture=True,
                frame_seq=seq,
            )

        # Fast path 0: identical buffer/sequence & origin (unless mid-close-debounce).
        if (
            rgb is not None
            and (rgb is self._worker_last_rgb or (seq > 0 and seq == self._worker_last_seq))
            and origin == self._worker_last_origin
            and not thumbs_refresh_needed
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
        fgrid: NDArray[np.uint8] | None = None

        # Fast path 1: shop closed & coarse frame grid matches last closed grid.
        if not self._worker_open and valid_rgb and rgb is not None:
            fgrid = frame_grid(rgb)
            if origin == self._worker_last_origin and grids_similar(fgrid, self._worker_closed_grid):
                self._worker_last_rgb = rgb
                if seq:
                    self._worker_last_seq = seq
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
        # When an in-shop overlay covers list_box pixels, mask its footprint
        # out of every grid/signature so idle contaminated frames still skip.
        cached_geom = self._worker_last_geom
        # Live style switch: recompute masked caches from the last CLEAN
        # frame with the new style's footprint so the first contaminated
        # frame under the new style skips instead of strobing.
        switch_clean_rgb = self._worker_last_clean_rgb
        if switch_clean_rgb is None and not getattr(
            self, "_worker_last_rgb_had_overlay", False
        ):
            switch_clean_rgb = self._worker_last_rgb
        if (
            self._worker_open
            and cached_geom is not None
            and switch_clean_rgb is not None
            and self._worker_open_style
            and worker_style != self._worker_open_style
            and self._worker_last_row_count > 0
            and valid_rgb
        ):
            switch_ignore: list[Rect] | None = None
            if worker_style in (HUD_STYLE_INLINE_PILLS, HUD_STYLE_CORNER_GAUGE):
                switch_ignore = (
                    overlay_footprint_rects(
                        worker_style,
                        cached_geom.list_box,
                        self._worker_last_row_count,
                        dpr=dpr,
                    )
                    or None
                )
            clean_rgb = switch_clean_rgb
            self._worker_open_list_grid = list_grid(
                clean_rgb, cached_geom, ignore_rects=switch_ignore
            )
            self._worker_open_signature = list_signature(
                clean_rgb, cached_geom, ignore_rects=switch_ignore
            )
            switch_rows = (
                list(self._worker_last_rows)
                if self._worker_last_rows
                else [item.row for item in self._worker_last_recognized]
            )
            self._worker_open_edges = list_value_edges(
                clean_rgb, cached_geom, switch_rows, ignore_rects=switch_ignore
            )
            self._worker_last_hash = self._worker_open_signature
            self._worker_open_style = worker_style
        # Mask by style footprint (not only while present) so clean caches and
        # contaminated frames compare consistently and never strobe.
        ignore_rects: list[Rect] | None = None
        if cached_geom is not None and worker_style in (
            HUD_STYLE_INLINE_PILLS,
            HUD_STYLE_CORNER_GAUGE,
        ):
            ignore_rects = (
                overlay_footprint_rects(
                    worker_style,
                    cached_geom.list_box,
                    self._worker_last_row_count,
                    dpr=dpr,
                )
                or None
            )
        if (
            self._worker_open
            and cached_geom is not None
            and self._worker_miss_streak == 0
            and valid_rgb
            and rgb is not None
            and not thumbs_refresh_needed
            and origin == self._worker_last_origin
            and rgb.shape[1] == cached_geom.frame_width
            and rgb.shape[0] == cached_geom.frame_height
        ):
            lgrid = list_grid(rgb, cached_geom, ignore_rects=ignore_rects)
            tgrid = title_grid(rgb, cached_geom)
            skip_unchanged = False
            if (
                grids_similar(lgrid, self._worker_open_list_grid)
                and grids_similar(tgrid, self._worker_open_title_grid)
            ):
                signature = list_signature(rgb, cached_geom, ignore_rects=ignore_rects)
                if signature == self._worker_open_signature:
                    skip_unchanged = True
                else:
                    edge_rows = (
                        list(self._worker_last_rows)
                        if self._worker_last_rows
                        else [item.row for item in self._worker_last_recognized]
                    )
                    edges = list_value_edges(
                        rgb,
                        cached_geom,
                        edge_rows,
                        ignore_rects=ignore_rects,
                    )
                    fully_recognized = (
                        len(self._worker_last_recognized) >= self._worker_last_row_count
                    )
                    covers_all_rows = (
                        self._worker_last_row_count > 0
                        and len(self._worker_last_rows) >= self._worker_last_row_count
                    )
                    if (covers_all_rows or fully_recognized) and not edge_signatures_changed(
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
                self._worker_last_rgb_had_overlay = bool(self._worker_overlay_present)
                if seq:
                    self._worker_last_seq = seq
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

        # In-shop overlays (inline_pills/corner_gauge) are composited into the
        # capture on Wayland and on non-excluded QML windows, contaminating
        # list_box pixels inside their footprint. Masked fast path 2 above
        # already skipped idle contaminated frames; reaching here with the
        # overlay present means a genuine change outside the footprint (or
        # unverifiable geometry), so ask for one clean capture. If the shop
        # itself is gone, do not resurrect the overlay from a dirty frame.
        if (
            self._worker_open
            and cached_geom is not None
            and valid_rgb
            and self._worker_overlay_present
            and worker_style in (HUD_STYLE_INLINE_PILLS, HUD_STYLE_CORNER_GAUGE)
        ):
            if not geometry_still_valid(rgb, cached_geom):
                outcome = self._handle_missing_shop()
                if not outcome.shop_open:
                    self._cache_closed_frame(
                        rgb if valid_rgb else None, origin, fgrid, seq=seq
                    )
                return replace(outcome, hud_style=worker_style, frame_seq=seq)
            if (
                self._worker_map_grace_until > 0.0
                and time.monotonic() < self._worker_map_grace_until
            ):
                # KWin Scale/Fade map animation still in progress: pixels
                # outside the footprint are the animating overlay. Skip
                # instead of starting a hide/reshow strobe.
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
                    hud_style=worker_style,
                    skipped_unchanged=True,
                    frame_seq=seq,
                )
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
                frame_seq=seq,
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
                self._cache_closed_frame(rgb if valid_rgb else None, origin, fgrid, seq=seq)
            return outcome

        # ``geom`` can only be non-None here, which also required a usable frame.
        frame_rgb = cast(ImageArray, rgb)
        # On first transition closed -> open, verify the title once to prevent false positives.
        if not self._worker_open:
            tb = geom.title_box
            title_crop = frame_rgb[tb.y:tb.bottom, tb.x:tb.right, :3]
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
                    self._cache_closed_frame(rgb if valid_rgb else None, origin, fgrid, seq=seq)
                return outcome
            self._worker_open = True
            self._worker_last_hash = b""

        origin_changed = self._worker_last_origin is not None and origin != self._worker_last_origin
        geom_changed = cached_geom is not None and geom != cached_geom
        self._worker_miss_streak = 0
        self._worker_last_geom = geom

        # Phase 2: skip OCR completely if the denser list signature is
        # unchanged (masked by the overlay footprint when present).
        digest_ignore: list[Rect] | None = None
        if worker_style in (HUD_STYLE_INLINE_PILLS, HUD_STYLE_CORNER_GAUGE):
            digest_ignore = (
                overlay_footprint_rects(
                    worker_style, geom.list_box, self._worker_last_row_count, dpr=dpr
                )
                or None
            )
        digest = list_signature(frame_rgb, geom, ignore_rects=digest_ignore)
        if (
            digest
            and digest == self._worker_last_hash
            and not thumbs_refresh_needed
        ):
            if not origin_changed and not geom_changed:
                self._cache_open_frame(
                    frame_rgb, geom, origin, ignore_rects=digest_ignore, seq=seq
                )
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
            self._cache_open_frame(
                frame_rgb, geom, origin, ignore_rects=digest_ignore, seq=seq
            )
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

        include_thumbs = worker_style == HUD_STYLE_SIDE_PANEL
        rows = segment_shop_rows(frame_rgb, geom, include_thumbnails=include_thumbs)
        self._worker_last_rows = tuple(rows)
        recognized = tuple(
            extract_rows_with_ocr(
                frame_rgb, geom, rows, self._ocr, matcher, cache=self._worker_ocr_cache
            )
            if matcher is not None
            else ()
        )
        if worker_style in (HUD_STYLE_INLINE_PILLS, HUD_STYLE_CORNER_GAUGE):
            # Row count is only known now; recompute the masked digest/cache
            # footprint so later contaminated frames compare consistently.
            digest_ignore = (
                overlay_footprint_rects(
                    worker_style, geom.list_box, len(rows), dpr=dpr
                )
                or None
            )
            digest = list_signature(frame_rgb, geom, ignore_rects=digest_ignore)
        self._worker_last_hash = digest
        self._worker_last_recognized = recognized
        self._worker_last_row_count = len(rows)
        self._worker_last_had_thumbnails = include_thumbs
        self._cache_open_frame(
            frame_rgb, geom, origin, ignore_rects=digest_ignore, seq=seq
        )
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
        try:
            self._handle_tick(outcome)
        finally:
            # A push frame arrived while the worker was busy: resubmit now
            # instead of waiting for the next timer quantization step.
            if (
                self._wake_pending
                and not self._closed
                and self._scanning
                and not getattr(outcome, "error", "")
            ):
                self._wake_pending = False
                self._poll()

    def _handle_tick(self, outcome: _TickOutcome) -> None:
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

        if outcome.shop_open and not outcome.unchanged:
            self._last_change_at = time.monotonic()
        # Adjust polling interval dynamically (slow when idle, snappy when open).
        target_ms = self._desired_poll_ms(outcome)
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
            # A genuine change happened under an in-shop overlay: hide it so
            # the next tick OCRs a clean, unobstructed frame. The sequence
            # watermark makes the worker ignore any stale pre-hide frame.
            now = time.monotonic()
            if (
                self._clean_capture_pending
                and self._clean_pending_since
                and (now - self._clean_pending_since) >= self.CLEAN_WATERMARK_TIMEOUT_S
            ):
                # Compositor stalled before emitting seq > watermark: recover
                # cleanly so the overlay can never stay hidden indefinitely.
                self._complete_clean_capture()
                self._present_wayland()
                return
            if not self._clean_capture_pending:
                self._clean_pending_since = now
            self._clean_capture_pending = True
            # Hide FIRST, then watermark at the live capture sequence: at
            # 60 FPS newer dirty frames already arrived while the outcome
            # was in flight and must not slip past the watermark.
            if self._wayland_overlay is not None:
                try:
                    self._wayland_overlay.hide()
                except Exception:
                    pass
            live_seq = 0
            if self._capture is not None:
                latest_fn = getattr(self._capture, "latest_seq", None)
                if callable(latest_fn):
                    try:
                        live_seq = latest_fn()
                    except Exception:
                        live_seq = 0
            seq = getattr(outcome, "frame_seq", 0)
            watermark = max(
                self._clean_after_seq,
                seq if isinstance(seq, int) and seq > 0 else 0,
                live_seq if isinstance(live_seq, int) and live_seq > 0 else 0,
            )
            if watermark > 0:
                self._clean_after_seq = watermark
                self._worker_clean_after_seq = watermark
            self._overlay_present_in_capture = False
            self._wayland_overlay_present = False
            self._wayland_just_painted = False
            self._last_wayland_present_key = None
            if self._use_qml_window():
                self._overlay_suppressed = True
                self.stateChanged.emit()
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
                self._refresh_overlay_present()
                self._reassert_win_topmost()
                self.stateChanged.emit()
            elif self._clean_capture_pending:
                self._complete_clean_capture()
                self._present_wayland()
            elif (
                self._shop_open
                and (time.monotonic() - self._last_topmost_at) >= self.TOPMOST_HEARTBEAT_S
            ):
                self._reassert_win_topmost()
                if (
                    self._wayland_overlay is not None
                    and getattr(self._wayland_overlay, "available", False)
                    and not self._wayland_overlay_present
                ):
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
        logical_rect: Rect | None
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
        if geom_changed and logical_rect is not None:
            self._hud_rect = logical_rect
            self.geometryChanged.emit()
        presented = self._rebuild_rows()
        clean_capture_recovered = bool(self._clean_capture_pending)
        if clean_capture_recovered:
            self._complete_clean_capture()
        if not presented and (geom_changed or dpr_changed or clean_capture_recovered):
            self._present_wayland()
        self._reassert_win_topmost()
        self.stateChanged.emit()

    @staticmethod
    def _same_presentation(a: list[HudRowDict], b: list[HudRowDict]) -> bool:
        """Compare visible row content, ignoring freshly re-cropped thumbnails."""
        if len(a) != len(b):
            return False
        for left, right in zip(a, b):
            if {k: v for k, v in left.items() if k != "thumbnail"} != {
                k: v for k, v in right.items() if k != "thumbnail"
            }:
                return False
        return True

    @staticmethod
    def _presentation_key(hud_rows: list[HudRow]) -> tuple[object, ...]:
        """Cheap presentation tuple, compared before any base64 thumbnail work."""
        return tuple(
            (
                row.fish_id,
                row.name,
                row.count,
                row.shiny,
                row.live_price,
                row.min_price,
                row.max_price,
                row.range_is_estimate,
                row.min_text,
                row.score_text,
                row.max_text,
                row.score_tone,
                row.score_value,
                row.compact_range_text,
                row.overlay_tier,
            )
            for row in hud_rows
        )

    def _rebuild_rows(self) -> bool:
        if self._rust_active or self._rust_last_rows:
            hud_rows = build_hud_rows_from_rust(self._rust_last_rows, self._lang)
        else:
            hud_rows = build_hud_rows(
                self._last_recognized,
                self._normal_rows,
                self._shiny_rows,
                self._lang,
                self._meta,
                self._factors,
                self._custom_config,
                self._baits,
                self._exceptions,
                self._locations,
                self._fish_locations,
                row_count=self._visible_row_count or None,
            )
        key = self._presentation_key(hud_rows)
        has_thumbs = any(row.thumbnail_png for row in hud_rows)
        thumbs_missing = (
            self._hud_style == HUD_STYLE_SIDE_PANEL
            and has_thumbs
            and not self._qml_has_thumbnails
        )
        # Mouse hover/compression noise changes the thumbnail bytes but not the
        # actual fish/price texts.  Do not rebuild the QML list in that case:
        # Image { cache: false } would reload every thumbnail and visibly blink.
        # Exception: side_panel needs real thumbnails after an overlay style.
        if key == self._last_presentation_key and self._qml_rows and not thumbs_missing:
            return False
        qml_rows = [row.to_qml_dict() for row in hud_rows]
        if self._same_presentation(qml_rows, self._qml_rows) and not thumbs_missing:
            self._last_presentation_key = key
            return False
        self._last_presentation_key = key
        self._hud_rows = hud_rows
        self._qml_rows = qml_rows
        self._qml_has_thumbnails = has_thumbs
        self.rowsChanged.emit()
        self._present_wayland()
        return True

    def _present_wayland(self) -> None:
        if self._rust_native_overlay:
            if self._wayland_overlay is not None:
                try:
                    self._wayland_overlay.hide()
                except Exception:
                    pass
            self._wayland_overlay_present = False
            self._overlay_present_in_capture = False
            self._wayland_just_painted = False
            self._last_wayland_present_key = None
            return
        if self._wayland_overlay is None or not getattr(self._wayland_overlay, "available", False):
            return
        if not self._shop_open:
            self._wayland_overlay.hide()
            self._overlay_present_in_capture = False
            self._wayland_overlay_present = False
            self._wayland_just_painted = False
            self._last_wayland_present_key = None
            return
        present_key = (
            self._hud_rect,
            self._hud_style,
            self._hud_opacity,
            tuple(self._hud_rows),
            tuple(sorted(self._headers_map().items())),
        )
        if self._wayland_overlay_present and present_key == self._last_wayland_present_key:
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
            opacity=self._hud_opacity / 100.0,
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
            self._last_wayland_present_key = present_key
            in_shop = self._hud_style in (HUD_STYLE_INLINE_PILLS, HUD_STYLE_CORNER_GAUGE)
            if in_shop:
                created_at = float(
                    getattr(self._wayland_overlay, "last_surface_created_at", 0.0) or 0.0
                )
                if created_at > self._wayland_map_seen_at:
                    self._wayland_map_seen_at = created_at
                    self._worker_map_grace_until = (
                        created_at + self.WAYLAND_MAP_ANIMATION_GRACE_S
                    )
            self._wayland_just_painted = in_shop
            self._refresh_overlay_present()
        else:
            self._wayland_overlay_present = False
            self._overlay_present_in_capture = False
            self._wayland_just_painted = False
            self._last_wayland_present_key = None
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
        release_future: Future[None] | None = None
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
