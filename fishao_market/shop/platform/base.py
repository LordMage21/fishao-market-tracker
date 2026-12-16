"""Common interfaces for platform-specific capture and passive HUD overlay."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol, TypeAlias

from ...types import ImageArray

# Callback contract shared by every backend: ``on_ready`` fires once capture is
# usable, ``on_error`` receives a human-readable platform error message.
ReadyCallback: TypeAlias = Callable[[], None]
ErrorCallback: TypeAlias = Callable[[str], None]

# ``mss``-style region dictionary in virtual-screen pixels.  Both concrete
# backends pass the same keys (``left``/``top``/``width``/``height``).
CaptureRegion: TypeAlias = dict[str, int]


@dataclass(frozen=True)
class CapturedFrame:
    """Single captured RGB frame plus its desktop coordinate origin."""

    rgb: ImageArray  # (H, W, 3) uint8 array in RGB order
    origin_x: int = 0
    origin_y: int = 0
    monitor_x: int | None = None
    monitor_y: int | None = None
    # Physical pixels per device-independent pixel of the captured screen.
    dpr: float = 1.0
    monitor_origin_x: int | None = None
    monitor_origin_y: int | None = None
    monitor_name: str = ""
    frame_seq: int = 0
    captured_at: float = 0.0


@dataclass(frozen=True)
class GameWindowInfo:
    """Known state of the FISHAO game window / process."""

    running: bool
    visible: bool = False
    focused: bool = False
    x: int = 0
    y: int = 0
    width: int = 0
    height: int = 0
    monitor_origin_x: int | None = None
    monitor_origin_y: int | None = None
    monitor_name: str = ""


class Screenshot(Protocol):
    """One raw BGRA screen grab, matching the shape of an ``mss`` screenshot."""

    bgra: bytes | bytearray
    width: int
    height: int
    # mss exposes the numpy array interface; simple test doubles may not.
    __array_interface__: dict[str, object] | None


class Cv2Conversion(Protocol):
    """OpenCV subset used by the capture adapters to convert BGRA to RGB.

    It lives here instead of importing ``shop.ocr`` so the platform layer does
    not depend on the OCR implementation just to name the optional module.
    """

    COLOR_BGRA2RGB: int

    def cvtColor(self, src: ImageArray, code: int) -> ImageArray:
        """Convert ``src`` from BGRA to RGB using the given colour ``code``."""
        ...


class ScreenCapture(Protocol):
    """Minimal ``mss``-compatible grabber owned by a capture backend."""

    def grab(self, region: CaptureRegion) -> Screenshot:
        """Capture ``region`` and return its raw BGRA pixels."""
        ...

    def close(self) -> None:
        """Release the native resources owned by the capture session."""
        ...


class CaptureBackend(Protocol):
    """Cross-platform contract for game detection and screen capture."""

    def start(
        self,
        on_ready: ReadyCallback | None = None,
        on_error: ErrorCallback | None = None,
    ) -> None:
        """Initialize capture (e.g. open portal session on Wayland, no-op on Windows)."""
        ...

    def stop(self) -> None:
        """Stop any background capture stream and release resources."""
        ...

    def is_ready(self) -> bool:
        """Return True when capture is ready to provide frames."""
        ...

    def game_state(self) -> GameWindowInfo:
        """Cheap Phase 0 check whether FISHAO is running / visible."""
        ...

    def grab_frame(self) -> CapturedFrame | None:
        """Return the latest RGB frame of the game window/screen, or None."""
        ...

    def release_worker_resources(self) -> None:
        """Release any resources owned by the capture worker thread."""
        return None


class PushCaptureBackend(CaptureBackend, Protocol):
    """Capture backend that pushes frames from a background stream.

    The Wayland PipeWire reader stores frames itself and notifies the shop
    service, which uses :meth:`latest_seq` instead of polling the screen.  The
    Windows and X11 backends pull frames and therefore only implement
    :class:`CaptureBackend`.
    """

    def set_frame_callback(self, callback: ReadyCallback | None) -> None:
        """Register a no-argument callback fired after each stored frame."""
        ...

    def latest_seq(self) -> int:
        """Return the sequence number of the most recently stored frame."""
        ...

    def is_push_streaming(self) -> bool:
        """Return True while frames arrive without polling."""
        ...

    def has_saved_selection_support(self) -> bool:
        """Return True when a persisted portal selection can be reset."""
        ...

    def clear_saved_selection(self) -> bool:
        """Forget the persisted portal selection and report success."""
        ...
