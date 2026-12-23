"""Subprocess bridge to the native Rust HUD daemon (`fishao-hud-rs --hud-stream`)."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeAlias

from ..store import SALE_HIGH_THRESHOLD, SALE_MID_THRESHOLD
from ..types import Language
from ..ui.strings import price as format_price
from .analyzer import HudRow, _placeholder_row
from .detector import Rect, ShopGeometry

HudEngine: TypeAlias = Literal["rust", "python"]


def _exe_name() -> str:
    return "fishao-hud-rs.exe" if sys.platform == "win32" else "fishao-hud-rs"


def _is_usable_binary(path: Path) -> bool:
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
        return candidate if _is_usable_binary(candidate) else None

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
        if _is_usable_binary(candidate):
            return candidate
    return None


def find_descriptors_path(root: Path | None = None) -> Path | None:
    """Locate ``fish_icon_descriptors.bin`` (``FMD2``), or ``None`` if absent."""
    env_path = os.environ.get("FISHAO_HUD_DESCRIPTORS", "").strip()
    if env_path:
        candidate = Path(env_path)
        return candidate if candidate.is_file() else None

    if root is not None:
        candidate = root / "fishao_market" / "fish_icon_descriptors.bin"
    else:
        candidate = Path(__file__).resolve().parent.parent / "fish_icon_descriptors.bin"
    return candidate if candidate.is_file() else None


def resolve_hud_engine(
    binary: Path | None,
    descriptors: Path | None = None,
) -> HudEngine:
    """Select ``"rust"`` or ``"python"`` honoring ``FISHAO_HUD_ENGINE``."""
    raw = os.environ.get("FISHAO_HUD_ENGINE", "auto").strip().lower()
    if raw == "python":
        return "python"
    has_binary = binary is not None and _is_usable_binary(binary)
    has_desc = descriptors is not None and descriptors.is_file()
    if raw == "rust":
        return "rust" if (has_binary and has_desc) else "python"
    return "rust" if (has_binary and has_desc) else "python"


@dataclass(frozen=True)
class RustStreamStatus:
    """Startup status event emitted by ``fishao-hud-rs --hud-stream``."""

    backend: str
    active_mode: str
    warning: str
    db_fish: int
    descriptors: int
    overlay_backend: str = ""


@dataclass(frozen=True)
class RustStreamRow:
    """One recognized shop row enriched from ``fishao.sqlite3`` by Rust."""

    row_index: int
    rect: Rect
    fish_id: int
    name_cs: str
    name_en: str
    shiny: bool
    confidence: float
    live_price: int | None
    count: int | None
    today_price: int | None
    observed_low: int | None
    observed_high: int | None
    typical_price: float | None
    custom_low: int | None
    custom_high: int | None
    sale_target: float | None
    sale_score: float | None
    sale_score_tone: str


@dataclass(frozen=True)
class RustStreamFrame:
    """One frame update emitted by ``fishao-hud-rs --hud-stream``."""

    shop_open: bool
    geometry: ShopGeometry | None
    origin_x: int
    origin_y: int
    dpr: float
    monitor_x: int | None
    monitor_y: int | None
    monitor_name: str
    rows: tuple[RustStreamRow, ...]


def _opt_int(value: object) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(round(value))
    return None


def _opt_float(value: object) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _parse_rect(value: object) -> Rect | None:
    if not isinstance(value, list) or len(value) != 4:
        return None
    nums: list[int] = []
    for item in value:
        parsed = _opt_int(item)
        if parsed is None:
            return None
        nums.append(parsed)
    return Rect(nums[0], nums[1], nums[2], nums[3])


def parse_stream_line(line: str) -> RustStreamStatus | RustStreamFrame | str | None:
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
        return RustStreamStatus(
            backend=str(raw.get("backend") or ""),
            active_mode=str(raw.get("active_mode") or ""),
            warning=str(raw.get("warning") or ""),
            db_fish=_opt_int(raw.get("db_fish")) or 0,
            descriptors=_opt_int(raw.get("descriptors")) or 0,
            overlay_backend=str(raw.get("overlay_backend") or ""),
        )
    if kind == "error":
        return str(raw.get("message") or "Unknown Rust HUD error")
    if kind != "frame":
        return None

    shop_open = bool(raw.get("shop_open"))
    frame_rect = _parse_rect(raw.get("frame"))
    list_rect = _parse_rect(raw.get("list_box"))
    title_rect = _parse_rect(raw.get("title_box"))
    frame_w = _opt_int(raw.get("frame_width")) or 0
    frame_h = _opt_int(raw.get("frame_height")) or 0
    geom: ShopGeometry | None = None
    if shop_open and frame_rect is not None and list_rect is not None:
        resolved_title = title_rect if title_rect is not None else frame_rect
        geom = ShopGeometry(
            frame=frame_rect,
            list_box=list_rect,
            title_box=resolved_title,
            frame_width=frame_w,
            frame_height=frame_h,
        )

    parsed_rows: list[RustStreamRow] = []
    raw_rows = raw.get("rows")
    if isinstance(raw_rows, list):
        for item in raw_rows:
            if not isinstance(item, dict):
                continue
            rect = _parse_rect(item.get("rect")) or Rect(0, 0, 0, 0)
            parsed_rows.append(
                RustStreamRow(
                    row_index=_opt_int(item.get("row_index")) or 0,
                    rect=rect,
                    fish_id=_opt_int(item.get("fish_id")) or 0,
                    name_cs=str(item.get("name_cs") or ""),
                    name_en=str(item.get("name_en") or ""),
                    shiny=bool(item.get("shiny")),
                    confidence=_opt_float(item.get("confidence")) or 0.0,
                    live_price=_opt_int(item.get("live_price")),
                    count=_opt_int(item.get("count")),
                    today_price=_opt_int(item.get("today_price")),
                    observed_low=_opt_int(item.get("observed_low")),
                    observed_high=_opt_int(item.get("observed_high")),
                    typical_price=_opt_float(item.get("typical_price")),
                    custom_low=_opt_int(item.get("custom_low")),
                    custom_high=_opt_int(item.get("custom_high")),
                    sale_target=_opt_float(item.get("sale_target")),
                    sale_score=_opt_float(item.get("sale_score")),
                    sale_score_tone=str(item.get("sale_score_tone") or "neutral"),
                )
            )

    raw_dpr = _opt_float(raw.get("dpr"))
    return RustStreamFrame(
        shop_open=shop_open,
        geometry=geom,
        origin_x=_opt_int(raw.get("origin_x")) or 0,
        origin_y=_opt_int(raw.get("origin_y")) or 0,
        dpr=max(1.0, raw_dpr) if raw_dpr is not None else 1.0,
        monitor_x=_opt_int(raw.get("monitor_x")),
        monitor_y=_opt_int(raw.get("monitor_y")),
        monitor_name=str(raw.get("monitor_name") or ""),
        rows=tuple(parsed_rows),
    )


def _format_score(score: float | None, lang: Language, estimated: bool) -> str:
    if score is None:
        return "—"
    displayed = 100 if score == 100 else min(round(score, 1), 99.9)
    text = f"{displayed:g}"
    if lang == "cs":
        text = text.replace(".", ",")
    prefix = "~" if estimated else ""
    return f"{prefix}{text} %"


def _short_price(value: int | None, lang: Language, estimated: bool) -> str:
    if value is None:
        return "—"
    formatted = format_price(value, lang)
    return f"~{formatted}" if estimated else formatted


def build_hud_rows_from_rust(
    rows: Sequence[RustStreamRow],
    lang: Language,
) -> list[HudRow]:
    """Convert SQLite-enriched Rust stream rows into ``HudRow`` objects for QML/Wayland."""
    result: list[HudRow] = []
    for row in rows:
        if row.fish_id == 0:
            result.append(_placeholder_row())
            continue

        name = row.name_en if lang == "en" else row.name_cs
        if not name:
            name = row.name_cs or row.name_en or f"#{row.fish_id}"

        range_is_estimate = False
        min_price: int | None
        max_price: int | None
        if row.observed_low is not None and row.observed_high is not None:
            min_price, max_price = row.observed_low, row.observed_high
        elif row.custom_low is not None and row.custom_high is not None:
            min_price, max_price = row.custom_low, row.custom_high
            range_is_estimate = True
        elif row.typical_price is not None:
            rounded = int(round(row.typical_price))
            min_price, max_price = rounded, rounded
        else:
            min_price, max_price = None, None

        score_value = row.sale_score
        if score_value is None:
            score_tone = ""
            overlay_tier = ""
        elif score_value >= SALE_HIGH_THRESHOLD:
            score_tone = "up"
            overlay_tier = "high"
        elif score_value >= SALE_MID_THRESHOLD:
            score_tone = ""
            overlay_tier = "mid"
        else:
            score_tone = ""
            overlay_tier = "low"

        if min_price is not None and max_price is not None:
            prefix = "~" if range_is_estimate else ""
            compact_range_text = f"{prefix}{min_price}–{max_price}"
        else:
            compact_range_text = ""

        result.append(
            HudRow(
                fish_id=row.fish_id,
                name=name,
                count=row.count,
                shiny=row.shiny,
                live_price=row.live_price if row.live_price is not None else row.today_price,
                min_price=min_price,
                max_price=max_price,
                range_is_estimate=range_is_estimate,
                min_text=_short_price(min_price, lang, range_is_estimate),
                score_text=_format_score(
                    score_value, lang, estimated=row.observed_high is None
                ),
                max_text=_short_price(max_price, lang, range_is_estimate),
                thumbnail_png=b"",
                score_tone=score_tone,
                score_value=score_value,
                compact_range_text=compact_range_text,
                overlay_tier=overlay_tier,
            )
        )
    return result


class RustHudProcess:
    """Lifecycle wrapper around a running ``fishao-hud-rs --hud-stream`` process."""

    def __init__(
        self,
        binary: Path,
        db_path: Path,
        descriptors_path: Path,
        *,
        data_dir: Path | None = None,
        mode: str = "auto",
        fps: int = 30,
        native_overlay: bool = True,
        hud_style: str = "side_panel",
        hud_opacity: int = 100,
        lang: str = "cs",
        window_title: str | None = None,
        replay_path: Path | None = None,
        on_status: Callable[[RustStreamStatus], None] | None = None,
        on_frame: Callable[[RustStreamFrame], None] | None = None,
        on_error: Callable[[str], None] | None = None,
        on_exit: Callable[[int], None] | None = None,
    ) -> None:
        self._binary: Path = binary
        self._db_path: Path = db_path
        self._descriptors_path: Path = descriptors_path
        self._data_dir: Path | None = data_dir
        self._mode: str = mode
        self._fps: int = max(1, min(60, int(fps)))
        self._native_overlay: bool = bool(native_overlay)
        self._hud_style: str = hud_style
        self._hud_opacity: int = max(30, min(100, int(hud_opacity)))
        self._lang: str = lang
        self._window_title: str | None = window_title
        self._replay_path: Path | None = replay_path
        self._on_status: Callable[[RustStreamStatus], None] | None = on_status
        self._on_frame: Callable[[RustStreamFrame], None] | None = on_frame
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
            "--descriptors",
            str(self._descriptors_path),
            "--mode",
            self._mode,
            "--fps",
            str(self._fps),
        ]
        if self._data_dir is not None:
            cmd.extend(["--data-dir", str(self._data_dir)])
        if self._window_title:
            cmd.extend(["--window-title", self._window_title])
        if self._replay_path is not None:
            cmd.extend(["--replay", str(self._replay_path)])
        if self._native_overlay:
            cmd.extend([
                "--native-overlay",
                "--style",
                self._hud_style,
                "--opacity",
                str(self._hud_opacity),
                "--lang",
                self._lang,
            ])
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
        except Exception:
            pass

    def _read_stdout(self, proc: subprocess.Popen[str]) -> None:
        stream = proc.stdout
        if stream is not None:
            try:
                for line in stream:
                    event = parse_stream_line(line)
                    if isinstance(event, RustStreamStatus):
                        if self._on_status is not None:
                            self._on_status(event)
                    elif isinstance(event, RustStreamFrame):
                        if self._on_frame is not None:
                            self._on_frame(event)
                    elif isinstance(event, str):
                        if self._on_error is not None:
                            self._on_error(event)
            except Exception as exc:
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


def coerce_rust_frame(obj: object) -> RustStreamFrame | None:
    """Narrow a queued Qt signal object to ``RustStreamFrame``."""
    return obj if isinstance(obj, RustStreamFrame) else None
