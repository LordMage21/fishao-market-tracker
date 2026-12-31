"""Subprocess bridge to the native Rust HUD daemon (`fishao-hud-rs --hud-stream`).

The Rust HUD is the only HUD engine. Python only spawns the process, forwards
live settings over stdin and turns the JSON-lines events into Qt state.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..assets import resolve_asset_pack


def _exe_name() -> str:
    return "fishao-hud-rs.exe" if sys.platform == "win32" else "fishao-hud-rs"


def is_usable_binary(path: Path) -> bool:
    """Return whether ``path`` is an existing executable file."""
    if not path.is_file():
        return False
    if sys.platform == "win32":
        return True
    return os.access(path, os.X_OK)


def find_rust_hud_binary(root: Path | None = None) -> Path | None:
    """Locate the compiled ``fishao-hud-rs`` binary, or ``None`` if absent."""
    env_bin = os.environ.get("FISHAO_HUD_RUST_BIN", "").strip()
    if env_bin:
        candidate = Path(env_bin)
        return candidate if is_usable_binary(candidate) else None

    name = _exe_name()
    candidates: list[Path] = []
    if root is None and getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        candidates.append(exe_dir / name)
        candidates.append(exe_dir / "_internal" / name)

    base = root if root is not None else Path(__file__).resolve().parent.parent.parent
    candidates.append(base / "hud_rs" / "target" / "release" / name)
    candidates.append(base / "hud_rs" / "target" / "debug" / name)

    for candidate in candidates:
        if is_usable_binary(candidate):
            return candidate
    return None


def find_descriptors_path(
    root: Path | None = None,
    *,
    configured: str = "",
    data_dir: Path | None = None,
) -> Path | None:
    """Locate ``fish_icon_descriptors.bin`` (``FMD3``) in the external asset pack."""
    env_path = os.environ.get("FISHAO_HUD_DESCRIPTORS", "").strip()
    if env_path:
        candidate = Path(env_path)
        return candidate if candidate.is_file() else None
    pack = resolve_asset_pack(configured, data_dir=data_dir, source_root=root)
    return pack.descriptors


@dataclass(frozen=True)
class HudStatus:
    """Startup status event emitted by ``fishao-hud-rs --hud-stream``."""

    backend: str
    active_mode: str
    warning: str
    db_fish: int
    descriptors: int
    overlay_backend: str = ""
    recognition: str = ""


@dataclass(frozen=True)
class HudFrame:
    """Summary of one recognized shop frame emitted by the Rust HUD."""

    shop_open: bool
    row_count: int = 0
    recognized_count: int = 0


def _opt_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))
    return None


def parse_stream_line(line: str) -> HudStatus | HudFrame | str | None:
    """Decode one JSON line from ``fishao-hud-rs --hud-stream`` stdout."""
    stripped = line.strip()
    if not stripped:
        return None
    try:
        raw = json.loads(stripped)
    except ValueError:
        return None
    if not isinstance(raw, dict):
        return None

    kind = raw.get("type")
    if kind == "status":
        return HudStatus(
            backend=str(raw.get("backend") or ""),
            active_mode=str(raw.get("active_mode") or ""),
            warning=str(raw.get("warning") or ""),
            db_fish=_opt_int(raw.get("db_fish")) or 0,
            descriptors=_opt_int(raw.get("descriptors")) or 0,
            overlay_backend=str(raw.get("overlay_backend") or ""),
            recognition=str(raw.get("recognition") or ""),
        )
    if kind == "error":
        return str(raw.get("message") or "Unknown Rust HUD error")
    if kind != "frame":
        return None

    raw_rows = raw.get("rows")
    row_count = 0
    recognized = 0
    if isinstance(raw_rows, list):
        for item in raw_rows:
            if not isinstance(item, dict):
                continue
            row_count += 1
            fish_id = _opt_int(item.get("fish_id")) or 0
            if fish_id != 0:
                recognized += 1
    return HudFrame(
        shop_open=bool(raw.get("shop_open")),
        row_count=row_count,
        recognized_count=recognized,
    )


class RustHudProcess:
    """Lifecycle wrapper around a running ``fishao-hud-rs --hud-stream`` process."""

    def __init__(
        self,
        binary: Path,
        db_path: Path,
        descriptors_path: Path | None = None,
        *,
        recognition: str = "auto",
        data_dir: Path | None = None,
        mode: str = "auto",
        fps: int = 30,
        hud_style: str = "side_panel",
        hud_opacity: int = 100,
        lang: str = "cs",
        window_title: str | None = None,
        replay_path: Path | None = None,
        on_status: Callable[[HudStatus], None] | None = None,
        on_frame: Callable[[HudFrame], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_exit: Callable[[int], None] | None = None,
    ) -> None:
        self._binary: Path = binary
        self._db_path: Path = db_path
        self._descriptors_path: Path | None = descriptors_path
        self._recognition: str = recognition
        self._data_dir: Path | None = data_dir
        self._mode: str = mode
        self._fps: int = max(1, min(60, int(fps)))
        self._hud_style: str = hud_style
        self._hud_opacity: int = max(30, min(100, int(hud_opacity)))
        self._lang: str = lang
        self._window_title: str | None = window_title
        self._replay_path: Path | None = replay_path
        self._on_status: Callable[[HudStatus], None] | None = on_status
        self._on_frame: Callable[[HudFrame], None] | None = on_frame
        self._on_error: Callable[[str], None] | None = on_error
        self._on_exit: Callable[[int], None] | None = on_exit
        self._lock: threading.Lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        self._stopping: bool = False
        self._last_stderr: str = ""
        self._stdout_thread: threading.Thread | None = None
        self._stderr_thread: threading.Thread | None = None

    def build_command(self) -> list[str]:
        """Build the CLI invocation passed to ``subprocess.Popen``."""
        cmd = [
            str(self._binary),
            "--hud-stream",
            "--db",
            str(self._db_path),
            "--recognition",
            self._recognition,
            "--mode",
            self._mode,
            "--fps",
            str(self._fps),
            "--native-overlay",
            "--style",
            self._hud_style,
            "--opacity",
            str(self._hud_opacity),
            "--lang",
            self._lang,
        ]
        # Never pass descriptors when name-only recognition is selected so the
        # Rust daemon strictly initializes a single recognizer.
        if self._descriptors_path is not None and self._recognition != "names":
            cmd.extend(["--descriptors", str(self._descriptors_path)])
        if self._data_dir is not None:
            cmd.extend(["--data-dir", str(self._data_dir)])
        if self._window_title:
            cmd.extend(["--window-title", self._window_title])
        if self._replay_path is not None:
            cmd.extend(["--replay", str(self._replay_path)])
        return cmd

    def send_command(self, payload: dict[str, object]) -> bool:
        """Send one JSON command line to the running Rust daemon's stdin."""
        try:
            line = json.dumps(payload, separators=(",", ":")) + "\n"
        except (TypeError, ValueError):
            return False
        with self._lock:
            proc = self._proc
            if self._stopping or proc is None or proc.poll() is not None:
                return False
            stdin = proc.stdin
            if stdin is None:
                return False
            try:
                stdin.write(line)
                stdin.flush()
                return True
            except (OSError, ValueError):
                return False

    def reset_selection(self) -> bool:
        """Clear the saved Wayland ScreenCast selection via the binary CLI."""
        cmd = [str(self._binary), "--reset-selection"]
        if self._data_dir is not None:
            cmd.extend(["--data-dir", str(self._data_dir)])
        try:
            done = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
        return done.returncode == 0 and "Cleared" in done.stdout

    def set_style(self, style: str) -> bool:
        """Forward a live HUD style change to the Rust native overlay."""
        self._hud_style = style
        return self.send_command({"cmd": "set_style", "style": style})

    def set_opacity(self, opacity: int) -> bool:
        """Forward a live HUD opacity change (30..100) to the Rust native overlay."""
        value = max(30, min(100, int(opacity)))
        self._hud_opacity = value
        return self.send_command({"cmd": "set_opacity", "opacity": value})

    def set_lang(self, lang: str) -> bool:
        """Forward a live language change to the Rust native overlay."""
        self._lang = lang
        return self.send_command({"cmd": "set_lang", "lang": lang})

    def is_running(self) -> bool:
        with self._lock:
            return self._proc is not None and self._proc.poll() is None

    def start(self) -> None:
        """Spawn the Rust daemon and begin reading JSON-lines asynchronously."""
        with self._lock:
            if self._proc is not None and self._proc.poll() is None:
                return
            self._stopping = False
            self._last_stderr = ""
            creationflags = 0
            if sys.platform == "win32":
                creationflags = int(getattr(subprocess, "CREATE_NO_WINDOW", 0))
            proc = subprocess.Popen(
                self.build_command(),
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                creationflags=creationflags,
            )
            self._proc = proc
            self._stdout_thread = threading.Thread(
                target=self._read_stdout,
                args=(proc,),
                name="rust-hud-stdout",
                daemon=True,
            )
            self._stderr_thread = threading.Thread(
                target=self._read_stderr,
                args=(proc,),
                name="rust-hud-stderr",
                daemon=True,
            )
            self._stdout_thread.start()
            self._stderr_thread.start()

    def _read_stderr(self, proc: subprocess.Popen[str]) -> None:
        stream = proc.stderr
        if stream is None:
            return
        try:
            for line in stream:
                text = line.strip()
                if text:
                    self._last_stderr = text
                    if os.environ.get("FISHAO_HUD_DEBUG", "").strip() not in ("", "0"):
                        print(f"[RustHud] {text}", file=sys.stderr)
        except (OSError, ValueError):
            pass

    def _read_stdout(self, proc: subprocess.Popen[str]) -> None:
        stream = proc.stdout
        if stream is not None:
            try:
                for line in stream:
                    event = parse_stream_line(line)
                    if isinstance(event, HudStatus):
                        if self._on_status is not None:
                            self._on_status(event)
                    elif isinstance(event, HudFrame):
                        if self._on_frame is not None:
                            self._on_frame(event)
                    elif isinstance(event, str):
                        if self._on_error is not None:
                            self._on_error(event)
            except (OSError, ValueError) as exc:
                if not self._stopping and self._on_error is not None:
                    self._on_error(str(exc) or repr(exc))
        code = proc.wait()
        with self._lock:
            stopping = self._stopping
            if self._proc is proc:
                self._proc = None
        if not stopping and self._on_exit is not None:
            if code != 0 and self._last_stderr and self._on_error is not None:
                self._on_error(self._last_stderr)
            self._on_exit(int(code))

    def stop(self, timeout: float = 2.0) -> None:
        """Close stdin for clean shutdown, terminating if the child does not exit."""
        with self._lock:
            self._stopping = True
            proc = self._proc
            self._proc = None
        if proc is None:
            return
        stdin = proc.stdin
        if stdin is not None:
            try:
                stdin.close()
            except OSError:
                pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                proc.terminate()
                proc.wait(timeout=1.0)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                    proc.wait(timeout=1.0)
                except OSError:
                    pass
            except OSError:
                pass
        except OSError:
            pass
        for thread in (self._stdout_thread, self._stderr_thread):
            if thread is not None and thread is not threading.current_thread():
                thread.join(timeout=0.5)
        self._stdout_thread = None
        self._stderr_thread = None
