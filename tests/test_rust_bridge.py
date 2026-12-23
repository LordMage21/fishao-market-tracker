"""Unit and integration tests for the Rust HUD subprocess bridge."""

from __future__ import annotations

import json
import os
import stat
import tempfile
import unittest
from collections.abc import Callable
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fishao_market.shop.detector import Rect, ShopGeometry
from fishao_market.shop.platform.hotkey import HotkeyBackend
from fishao_market.shop.rust_bridge import (
    RustHudProcess,
    RustStreamFrame,
    RustStreamRow,
    RustStreamStatus,
    build_hud_rows_from_rust,
    find_descriptors_path,
    find_rust_hud_binary,
    parse_stream_line,
    resolve_hud_engine,
)
from fishao_market.store import Store

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication

    from fishao_market.shop.service import ShopHudService

    HAS_QT: bool = True
except Exception:
    HAS_QT: bool = False


class _FakeHotkeyBackend(HotkeyBackend):
    """In-memory hotkey backend for headless ``ShopHudService`` tests."""

    text: str = "Ctrl+Alt+H"
    error: str = ""

    def __init__(self) -> None:
        self.registered: bool = False
        self.callback: Callable[[], None] | None = None

    def register(
        self,
        callback: Callable[[], None],
        on_error: Callable[[str], None] | None = None,
    ) -> bool:
        del on_error
        self.registered = True
        self.callback = callback
        return True

    def unregister(self) -> None:
        self.registered = False
        self.callback = None


class _FakeWaylandOverlay:
    """Minimal Wayland overlay stub verifying Python never paints over Rust HUD."""

    def __init__(self) -> None:
        self.available: bool = True
        self.last_error: str = ""
        self.last_surface_created_at: float = 0.0
        self.show_calls: int = 0
        self.hide_calls: int = 0

    def connect(self) -> bool:
        return True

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
        del argb_bytes, x, y, width, height, monitor_x, monitor_y
        self.show_calls += 1
        return True

    def hide(self) -> None:
        self.hide_calls += 1

    def close(self) -> None:
        pass

    def destroy_surface(self) -> None:
        pass


class _FakeRustProcess:
    """Fake ``RustHudProcess`` driving ``ShopHudService`` callbacks directly."""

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
        self.binary: Path = binary
        self.db_path: Path = db_path
        self.descriptors_path: Path = descriptors_path
        self.data_dir: Path | None = data_dir
        self.mode: str = mode
        self.fps: int = fps
        self.native_overlay: bool = native_overlay
        self.hud_style: str = hud_style
        self.hud_opacity: int = hud_opacity
        self.lang: str = lang
        self.window_title: str | None = window_title
        self.replay_path: Path | None = replay_path
        self.on_status: Callable[[RustStreamStatus], None] | None = on_status
        self.on_frame: Callable[[RustStreamFrame], None] | None = on_frame
        self.on_error: Callable[[str], None] | None = on_error
        self.on_exit: Callable[[int], None] | None = on_exit
        self.started: bool = False
        self.stopped: bool = False
        self.commands: list[tuple[str, object]] = []

    def start(self) -> None:
        self.started = True

    def stop(self, timeout: float = 2.0) -> None:
        del timeout
        self.stopped = True

    def set_style(self, style: str) -> bool:
        self.hud_style = style
        self.commands.append(("set_style", style))
        return True

    def set_opacity(self, opacity: int) -> bool:
        self.hud_opacity = opacity
        self.commands.append(("set_opacity", opacity))
        return True

    def set_lang(self, lang: str) -> bool:
        self.lang = lang
        self.commands.append(("set_lang", lang))
        return True


def _make_executable(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"#!/bin/sh\nexit 0\n")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)


class RustBridgeTests(unittest.TestCase):
    """Tests for binary discovery, engine selection, parsing and row formatting."""

    def test_find_rust_binary_and_engine_selection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            exe_name = "fishao-hud-rs.exe" if os.name == "nt" else "fishao-hud-rs"
            debug_bin = root / "hud_rs" / "target" / "debug" / exe_name
            release_bin = root / "hud_rs" / "target" / "release" / exe_name
            desc = root / "fishao_market" / "fish_icon_descriptors.bin"
            desc.parent.mkdir(parents=True, exist_ok=True)
            desc.write_bytes(b"FMD2")

            with patch.dict(os.environ, {"FISHAO_HUD_RUST_BIN": ""}, clear=False):
                self.assertIsNone(find_rust_hud_binary(root))
                _make_executable(debug_bin)
                self.assertEqual(find_rust_hud_binary(root), debug_bin)
                _make_executable(release_bin)
                self.assertEqual(find_rust_hud_binary(root), release_bin)

            with patch.dict(os.environ, {"FISHAO_HUD_RUST_BIN": str(debug_bin)}, clear=False):
                self.assertEqual(find_rust_hud_binary(root), debug_bin)

            with patch.dict(os.environ, {"FISHAO_HUD_DESCRIPTORS": str(desc)}, clear=False):
                self.assertEqual(find_descriptors_path(root), desc)

            with patch.dict(os.environ, {"FISHAO_HUD_ENGINE": "auto"}, clear=False):
                self.assertEqual(resolve_hud_engine(release_bin, desc), "rust")
                self.assertEqual(resolve_hud_engine(None, desc), "python")
                self.assertEqual(resolve_hud_engine(release_bin, None), "python")

            with patch.dict(os.environ, {"FISHAO_HUD_ENGINE": "python"}, clear=False):
                self.assertEqual(resolve_hud_engine(release_bin, desc), "python")

            with patch.dict(os.environ, {"FISHAO_HUD_ENGINE": "rust"}, clear=False):
                self.assertEqual(resolve_hud_engine(release_bin, desc), "rust")
                self.assertEqual(resolve_hud_engine(None, desc), "python")

    def test_parse_stream_lines_and_build_hud_rows(self) -> None:
        self.assertIsNone(parse_stream_line(""))
        self.assertIsNone(parse_stream_line("{not json"))
        self.assertEqual(
            parse_stream_line(json.dumps({"type": "error", "message": "boom"})),
            "boom",
        )

        status = parse_stream_line(
            json.dumps({
                "type": "status",
                "backend": "file-replay",
                "active_mode": "window",
                "warning": "note",
                "db_fish": 615,
                "descriptors": 615,
            })
        )
        self.assertIsInstance(status, RustStreamStatus)
        assert isinstance(status, RustStreamStatus)
        self.assertEqual(status.backend, "file-replay")
        self.assertEqual(status.db_fish, 615)
        self.assertEqual(status.overlay_backend, "")

        native_status = parse_stream_line(
            json.dumps({
                "type": "status",
                "backend": "wayland-pipewire",
                "active_mode": "window",
                "warning": "",
                "db_fish": 615,
                "descriptors": 615,
                "overlay_backend": "wayland-layer-shell",
            })
        )
        self.assertIsInstance(native_status, RustStreamStatus)
        assert isinstance(native_status, RustStreamStatus)
        self.assertEqual(native_status.overlay_backend, "wayland-layer-shell")

        null_overlay_status = parse_stream_line(
            json.dumps({
                "type": "status",
                "backend": "file-replay",
                "active_mode": "window",
                "warning": "",
                "db_fish": 615,
                "descriptors": 615,
                "overlay_backend": None,
            })
        )
        assert isinstance(null_overlay_status, RustStreamStatus)
        self.assertEqual(null_overlay_status.overlay_backend, "")

        frame_payload = {
            "type": "frame",
            "shop_open": True,
            "frame": [100, 50, 500, 400],
            "list_box": [120, 110, 460, 320],
            "title_box": [100, 50, 500, 60],
            "frame_width": 1280,
            "frame_height": 720,
            "origin_x": 0,
            "origin_y": 0,
            "dpr": 1.25,
            "monitor_x": 0,
            "monitor_y": 0,
            "monitor_name": "DP-1",
            "rows": [
                {
                    "row_index": 0,
                    "rect": [120, 110, 460, 45],
                    "fish_id": 525,
                    "name_cs": "Kapr lysec",
                    "name_en": "Mirror Carp",
                    "shiny": False,
                    "confidence": 0.96,
                    "live_price": None,
                    "count": None,
                    "today_price": 210,
                    "observed_low": 156,
                    "observed_high": 229,
                    "typical_price": 180.0,
                    "custom_low": 114,
                    "custom_high": 190,
                    "sale_target": 229.0,
                    "sale_score": 91.7,
                    "sale_score_tone": "good",
                },
                {
                    "row_index": 1,
                    "rect": [120, 155, 460, 45],
                    "fish_id": 14,
                    "name_cs": "Piraňa",
                    "name_en": "Piranha",
                    "shiny": False,
                    "confidence": 0.91,
                    "live_price": None,
                    "count": 2,
                    "today_price": 120,
                    "observed_low": None,
                    "observed_high": None,
                    "typical_price": None,
                    "custom_low": 100,
                    "custom_high": 180,
                    "sale_target": 180.0,
                    "sale_score": 66.7,
                    "sale_score_tone": "mid",
                },
                {
                    "row_index": 2,
                    "rect": [120, 200, 460, 45],
                    "fish_id": 0,
                    "name_cs": "",
                    "name_en": "",
                    "shiny": False,
                    "confidence": 0.0,
                },
            ],
        }
        frame = parse_stream_line(json.dumps(frame_payload))
        self.assertIsInstance(frame, RustStreamFrame)
        assert isinstance(frame, RustStreamFrame)
        self.assertTrue(frame.shop_open)
        self.assertEqual(frame.dpr, 1.25)
        self.assertIsNotNone(frame.geometry)
        self.assertEqual(len(frame.rows), 3)

        rows_cs = build_hud_rows_from_rust(frame.rows, "cs")
        self.assertEqual(rows_cs[0].name, "Kapr lysec")
        self.assertEqual(rows_cs[0].score_tone, "up")
        self.assertEqual(rows_cs[0].overlay_tier, "high")
        self.assertFalse(rows_cs[0].range_is_estimate)
        self.assertEqual(rows_cs[0].compact_range_text, "156–229")
        self.assertEqual(rows_cs[0].score_text, "91,7 %")

        self.assertEqual(rows_cs[1].name, "Piraňa")
        self.assertEqual(rows_cs[1].score_tone, "")
        self.assertEqual(rows_cs[1].overlay_tier, "mid")
        self.assertTrue(rows_cs[1].range_is_estimate)
        self.assertEqual(rows_cs[1].compact_range_text, "~100–180")
        self.assertEqual(rows_cs[1].score_text, "~66,7 %")
        self.assertEqual(rows_cs[2].fish_id, 0)

        rows_en = build_hud_rows_from_rust(frame.rows, "en")
        self.assertEqual(rows_en[0].name, "Mirror Carp")
        self.assertEqual(rows_en[0].score_text, "91.7 %")

    def test_build_command_flags(self) -> None:
        proc = RustHudProcess(
            Path("/bin/fishao-hud-rs"),
            Path("/tmp/fishao.sqlite3"),
            Path("/tmp/fish_icon_descriptors.bin"),
            data_dir=Path("/tmp/data"),
            mode="auto",
            fps=60,
            hud_style="floating_tabs",
            hud_opacity=85,
            lang="en",
            window_title="FISHAO",
            replay_path=Path("/tmp/frame.png"),
        )
        cmd = proc.build_command()
        self.assertIn("--hud-stream", cmd)
        self.assertIn("--db", cmd)
        self.assertIn("--descriptors", cmd)
        self.assertIn("--data-dir", cmd)
        self.assertIn("--replay", cmd)
        self.assertEqual(cmd[cmd.index("--fps") + 1], "60")
        self.assertIn("--native-overlay", cmd)
        self.assertEqual(cmd[cmd.index("--style") + 1], "floating_tabs")
        self.assertEqual(cmd[cmd.index("--opacity") + 1], "85")
        self.assertEqual(cmd[cmd.index("--lang") + 1], "en")

        fallback_proc = RustHudProcess(
            Path("/bin/fishao-hud-rs"),
            Path("/tmp/fishao.sqlite3"),
            Path("/tmp/fish_icon_descriptors.bin"),
            native_overlay=False,
        )
        fallback_cmd = fallback_proc.build_command()
        self.assertEqual(fallback_cmd[fallback_cmd.index("--fps") + 1], "30")
        self.assertNotIn("--native-overlay", fallback_cmd)
        self.assertFalse(fallback_proc.set_style("inline_pills"))
        self.assertFalse(fallback_proc.set_opacity(70))
        self.assertFalse(fallback_proc.set_lang("en"))

    @unittest.skipUnless(HAS_QT, "PySide6 is required for ShopHudService integration test")
    def test_shop_hud_service_routes_shortcut_to_rust_engine(self) -> None:
        app = QGuiApplication.instance()
        if app is None:
            app = QGuiApplication([])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_bin = root / "fishao-hud-rs"
            _make_executable(fake_bin)
            fake_desc = root / "fish_icon_descriptors.bin"
            fake_desc.write_bytes(b"FMD2")
            db_path = root / "fishao.sqlite3"
            with closing(Store(db_path)):
                pass

            created: list[_FakeRustProcess] = []

            def _factory(*args: object, **kwargs: object) -> _FakeRustProcess:
                inst = _FakeRustProcess(*args, **kwargs)  # type: ignore[arg-type]
                created.append(inst)
                return inst

            hotkey = _FakeHotkeyBackend()
            svc = ShopHudService(
                data_dir=root,
                db_path=db_path,
                rust_binary=fake_bin,
                rust_descriptors=fake_desc,
                hotkey_backend=hotkey,
            )
            self.addCleanup(svc.shutdown)

            with (
                patch.dict(os.environ, {"FISHAO_HUD_ENGINE": "auto"}, clear=False),
                patch("fishao_market.shop.service.RustHudProcess", side_effect=_factory),
            ):
                svc.setEnabled(True)
                self.assertTrue(hotkey.registered)
                svc.toggleScanning()
                self.assertEqual(len(created), 1)
                proc = created[0]
                self.assertTrue(proc.started)
                self.assertIn("Rust HUD", str(svc.diagnosticsText))

                assert proc.on_status is not None
                proc.on_status(RustStreamStatus("file-replay", "window", "", 615, 615))
                app.processEvents()

                assert proc.on_frame is not None
                proc.on_frame(
                    RustStreamFrame(
                        shop_open=True,
                        geometry=ShopGeometry(
                            frame=Rect(100, 60, 500, 420),
                            list_box=Rect(120, 120, 460, 320),
                            title_box=Rect(100, 60, 500, 60),
                            frame_width=1280,
                            frame_height=720,
                        ),
                        origin_x=0,
                        origin_y=0,
                        dpr=1.0,
                        monitor_x=0,
                        monitor_y=0,
                        monitor_name="offscreen",
                        rows=(
                            RustStreamRow(
                                row_index=0,
                                rect=Rect(120, 120, 460, 45),
                                fish_id=525,
                                name_cs="Kapr lysec",
                                name_en="Mirror Carp",
                                shiny=False,
                                confidence=0.95,
                                live_price=None,
                                count=None,
                                today_price=210,
                                observed_low=156,
                                observed_high=229,
                                typical_price=180.0,
                                custom_low=114,
                                custom_high=190,
                                sale_target=229.0,
                                sale_score=91.7,
                                sale_score_tone="good",
                            ),
                        ),
                    )
                )
                app.processEvents()
                self.assertTrue(bool(svc.shopOpen))
                self.assertEqual(len(svc.rows), 1)
                self.assertEqual(svc.rows[0]["name"], "Kapr lysec")
                self.assertEqual(svc.rows[0]["scoreTone"], "up")

                svc.set_language("en", {})
                self.assertEqual(svc.rows[0]["name"], "Mirror Carp")

                svc.toggleScanning()
                self.assertTrue(proc.stopped)
                self.assertFalse(bool(svc.scanning))
                self.assertFalse(bool(svc.shopOpen))
                self.assertEqual(proc.commands, [])

    @unittest.skipUnless(HAS_QT, "PySide6 is required for ShopHudService integration test")
    def test_shop_hud_service_native_overlay_forwards_live_controls(self) -> None:
        app = QGuiApplication.instance()
        if app is None:
            app = QGuiApplication([])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_bin = root / "fishao-hud-rs"
            _make_executable(fake_bin)
            fake_desc = root / "fish_icon_descriptors.bin"
            fake_desc.write_bytes(b"FMD2")
            db_path = root / "fishao.sqlite3"
            with closing(Store(db_path)):
                pass

            created: list[_FakeRustProcess] = []

            def _factory(*args: object, **kwargs: object) -> _FakeRustProcess:
                inst = _FakeRustProcess(*args, **kwargs)  # type: ignore[arg-type]
                created.append(inst)
                return inst

            wayland = _FakeWaylandOverlay()
            hotkey = _FakeHotkeyBackend()
            svc = ShopHudService(
                data_dir=root,
                db_path=db_path,
                rust_binary=fake_bin,
                rust_descriptors=fake_desc,
                wayland_overlay=wayland,
                hotkey_backend=hotkey,
            )
            self.addCleanup(svc.shutdown)

            with (
                patch.dict(
                    os.environ,
                    {"FISHAO_HUD_ENGINE": "auto", "FISHAO_HUD_NATIVE_OVERLAY": "1"},
                    clear=False,
                ),
                patch("fishao_market.shop.service.RustHudProcess", side_effect=_factory),
            ):
                svc.setEnabled(True)
                svc.toggleScanning()
                self.assertEqual(len(created), 1)
                proc = created[0]
                self.assertTrue(proc.native_overlay)

                assert proc.on_status is not None
                proc.on_status(
                    RustStreamStatus(
                        "wayland-pipewire",
                        "window",
                        "",
                        615,
                        615,
                        overlay_backend="wayland-layer-shell",
                    )
                )
                app.processEvents()
                self.assertFalse(bool(svc.useQmlWindow))
                self.assertIn("Rust HUD", str(svc.diagnosticsText))
                self.assertIn("wayland-layer-shell", str(svc.diagnosticsText))
                self.assertEqual(wayland.show_calls, 0)

                assert proc.on_frame is not None
                proc.on_frame(
                    RustStreamFrame(
                        shop_open=True,
                        geometry=ShopGeometry(
                            frame=Rect(100, 60, 500, 420),
                            list_box=Rect(120, 120, 460, 320),
                            title_box=Rect(100, 60, 500, 60),
                            frame_width=1280,
                            frame_height=720,
                        ),
                        origin_x=0,
                        origin_y=0,
                        dpr=1.0,
                        monitor_x=0,
                        monitor_y=0,
                        monitor_name="offscreen",
                        rows=(
                            RustStreamRow(
                                row_index=0,
                                rect=Rect(120, 120, 460, 45),
                                fish_id=525,
                                name_cs="Kapr lysec",
                                name_en="Mirror Carp",
                                shiny=False,
                                confidence=0.95,
                                live_price=None,
                                count=None,
                                today_price=210,
                                observed_low=156,
                                observed_high=229,
                                typical_price=180.0,
                                custom_low=114,
                                custom_high=190,
                                sale_target=229.0,
                                sale_score=91.7,
                                sale_score_tone="good",
                            ),
                        ),
                    )
                )
                app.processEvents()
                self.assertTrue(bool(svc.shopOpen))
                self.assertEqual(wayland.show_calls, 0)
                self.assertIn("1/1", str(svc.diagnosticsText))
                self.assertIn("wayland-layer-shell", str(svc.diagnosticsText))

                svc.set_hud_style("floating_tabs")
                svc.set_hud_opacity(72)
                svc.set_language("en", {})
                svc.update_catalog_data([], [], "cs", {})
                self.assertEqual(
                    proc.commands,
                    [
                        ("set_style", "floating_tabs"),
                        ("set_opacity", 72),
                        ("set_lang", "en"),
                        ("set_lang", "cs"),
                    ],
                )
                self.assertEqual(wayland.show_calls, 0)

                svc.toggleScanning()
                self.assertTrue(proc.stopped)
                self.assertFalse(svc._rust_native_overlay)

    @unittest.skipUnless(HAS_QT, "PySide6 is required for ShopHudService integration test")
    def test_shop_hud_service_opt_out_and_empty_overlay_fallback(self) -> None:
        app = QGuiApplication.instance()
        if app is None:
            app = QGuiApplication([])

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            fake_bin = root / "fishao-hud-rs"
            _make_executable(fake_bin)
            fake_desc = root / "fish_icon_descriptors.bin"
            fake_desc.write_bytes(b"FMD2")
            db_path = root / "fishao.sqlite3"
            with closing(Store(db_path)):
                pass

            created: list[_FakeRustProcess] = []

            def _factory(*args: object, **kwargs: object) -> _FakeRustProcess:
                inst = _FakeRustProcess(*args, **kwargs)  # type: ignore[arg-type]
                created.append(inst)
                return inst

            svc = ShopHudService(
                data_dir=root,
                db_path=db_path,
                rust_binary=fake_bin,
                rust_descriptors=fake_desc,
                hotkey_backend=_FakeHotkeyBackend(),
            )
            self.addCleanup(svc.shutdown)

            with (
                patch.dict(
                    os.environ,
                    {"FISHAO_HUD_ENGINE": "auto", "FISHAO_HUD_NATIVE_OVERLAY": "0"},
                    clear=False,
                ),
                patch("fishao_market.shop.service.RustHudProcess", side_effect=_factory),
                patch.object(svc, "_probe_wayland_overlay") as probe_mock,
            ):
                svc.setEnabled(True)
                svc.toggleScanning()
                self.assertEqual(len(created), 1)
                proc = created[0]
                self.assertFalse(proc.native_overlay)
                probe_mock.assert_called_once()

                assert proc.on_status is not None
                proc.on_status(
                    RustStreamStatus("file-replay", "window", "", 615, 615, overlay_backend="")
                )
                app.processEvents()
                self.assertTrue(bool(svc.useQmlWindow))
                self.assertFalse(svc._rust_native_overlay)
                svc.set_hud_style("floating_tabs")
                svc.set_hud_opacity(72)
                svc.set_language("en", {})
                self.assertEqual(proc.commands, [])
                svc.toggleScanning()


if __name__ == "__main__":
    unittest.main()
