"""Common interfaces for platform-specific capture and passive HUD overlay."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class CapturedFrame:
    """Single captured RGB frame plus its desktop coordinate origin."""

    rgb: object  # (H, W, 3) uint8 numpy ndarray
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


class CaptureBackend(Protocol):
    """Cross-platform contract for game detection and screen capture."""

    def start(self, on_ready=None, on_error=None) -> None:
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
