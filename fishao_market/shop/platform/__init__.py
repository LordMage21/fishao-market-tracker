"""Platform dispatch for FISHAO capture and passive HUD presentation."""

from __future__ import annotations

import sys
from pathlib import Path

from .base import CaptureBackend


def create_capture_backend(data_dir: Path | None = None) -> CaptureBackend | None:
    """Return the active OS capture backend, or None on unsupported platforms."""
    if sys.platform == "win32":
        from .windows import WindowsCaptureBackend

        return WindowsCaptureBackend()
    if sys.platform.startswith("linux"):
        from .linux import LinuxCaptureBackend

        return LinuxCaptureBackend(data_dir=data_dir)
    return None
