"""Tests for the Rust HUD subprocess bridge and the thin Qt service."""

from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fishao_market.hud.hotkey import (
    DEFAULT_HOTKEY, HotkeyBackend, WindowsHotkeyBackend, normalize_hotkey, parse_hotkey,
)
from fishao_market.hud.rust_bridge import (
    HudFrame,
    HudStatus,
    RustHudProcess,
    find_descriptors_path,
    find_rust_hud_binary,
    is_usable_binary,
    parse_stream_line,
)

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtGui import QGuiApplication

    from fishao_market.hud.service import ShopHudService

    HAS_QT: bool = True
except Exception:  # pragma: no cover - PySide6 is optional for non-UI tests
    HAS_QT = False


class _FakeHotkey(HotkeyBackend):
    text: str = "Ctrl+Alt+H"
    error: str = ""

    def __init__(self, fail: bool = False) -> None:
        self.fail: bool = fail
        self.registered: bool = False
        self.callback: object | None = None
        self.on_error: object | None = None

    def register(self, callback: object, on_error: object | None = None) -> bool:
        if self.fail:
            self.error = "shortcut taken"
            return False
        self.registered = True
        self.callback = callback
        self.on_error = on_error
        return True

    def unregister(self) -> None:
        self.registered = False
        self.callback = None
        self.on_error = None


class _FakeRustProcess:
    instances: list[_FakeRustProcess] = []

    def __init__(
        self,
        binary: Path,
        db_path: Path,
        descriptors: Path | None = None,
        **kwargs: object,
    ) -> None:
        self.binary: Path = binary
        self.db_path: Path = db_path
        self.descriptors: Path | None = descriptors
        self.options: dict[str, object] = dict(kwargs)
        self.started: bool = False
        self.stopped: bool = False
        self.commands: list[dict[str, object]] = []
        self.reset_result: bool = True
        _FakeRustProcess.instances.append(self)

    def build_command(self) -> list[str]:
        return ["fishao-hud-rs", "--hud-stream"]

    def send_command(self, payload: dict[str, object]) -> bool:
        self.commands.append(payload)
        return True

    def set_style(self, style: str) -> bool:
        return self.send_command({"cmd": "set_style", "style": style})

    def set_opacity(self, opacity: int) -> bool:
        return self.send_command({"cmd": "set_opacity", "opacity": opacity})

    def set_lang(self, lang: str) -> bool:
        return self.send_command({"cmd": "set_lang", "lang": lang})

    def reset_selection(self) -> bool:
        return self.reset_result

    def start(self) -> None:
        self.started = True

    def stop(self, timeout: float = 2.0) -> None:
        del timeout
        self.stopped = True

    def is_running(self) -> bool:
        return self.started and not self.stopped


class RustBridgeTests(unittest.TestCase):
    def test_parse_status_frame_error_and_garbage(self) -> None:
        status = parse_stream_line(
            '{"type":"status","backend":"x11","active_mode":"monitor","warning":"w",'
            '"db_fish":615,"descriptors":615,"overlay_backend":"x11-shm","recognition":"icons"}'
        )
        self.assertEqual(
            status,
            HudStatus("x11", "monitor", "w", 615, 615, "x11-shm", "icons"),
        )
        names_status = parse_stream_line(
            '{"type":"status","backend":"wgc","active_mode":"window",'
            '"db_fish":615,"descriptors":0,"overlay_backend":"win32","recognition":"names"}'
        )
        self.assertEqual(
            names_status,
            HudStatus("wgc", "window", "", 615, 0, "win32", "names"),
        )
        frame = parse_stream_line(
            '{"type":"frame","shop_open":true,"rows":[{"fish_id":17},{"fish_id":0}]}'
        )
        self.assertEqual(frame, HudFrame(shop_open=True, row_count=2, recognized_count=1))
        closed = parse_stream_line('{"type":"frame","shop_open":false,"rows":[]}')
        self.assertEqual(closed, HudFrame(shop_open=False, row_count=0, recognized_count=0))
        self.assertEqual(parse_stream_line('{"type":"error","message":"boom"}'), "boom")
        self.assertEqual(parse_stream_line('{"type":"error"}'), "Unknown Rust HUD error")
        self.assertIsNone(parse_stream_line("not json"))
        self.assertIsNone(parse_stream_line(""))
        self.assertIsNone(parse_stream_line('{"type":"unknown"}'))

    def test_binary_and_descriptor_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            exe = root / ("fishao-hud-rs.exe" if os.name == "nt" else "fishao-hud-rs")
            exe.parent.mkdir(parents=True, exist_ok=True)
            exe.write_bytes(b"bin")
            if os.name != "nt":
                exe.chmod(0o755)
            self.assertTrue(is_usable_binary(exe))
            release = root / "hud_rs" / "target" / "release" / exe.name
            release.parent.mkdir(parents=True, exist_ok=True)
            release.write_bytes(b"bin")
            if os.name != "nt":
                release.chmod(0o755)
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("FISHAO_HUD_RUST_BIN", None)
                os.environ.pop("FISHAO_HUD_DESCRIPTORS", None)
                self.assertEqual(find_rust_hud_binary(root), release)

            desc = root / "local_data" / "fish_assets" / "fish_icon_descriptors.bin"
            desc.parent.mkdir(parents=True, exist_ok=True)
            desc.write_bytes(b"desc")
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("FISHAO_ASSET_PACK", None)
                self.assertEqual(find_descriptors_path(root), desc.resolve())

            with patch.dict(os.environ, {"FISHAO_HUD_RUST_BIN": str(root / "missing")}):
                self.assertIsNone(find_rust_hud_binary(root))
            with patch.dict(os.environ, {"FISHAO_HUD_DESCRIPTORS": str(root / "missing")}):
                self.assertIsNone(find_descriptors_path(root))

            configured = root / "custom-pack"
            configured.mkdir()
            (configured / "fish_icon_descriptors.bin").write_bytes(b"custom")
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("FISHAO_HUD_DESCRIPTORS", None)
                self.assertEqual(
                    find_descriptors_path(root, configured=str(configured)),
                    (configured / "fish_icon_descriptors.bin").resolve(),
                )

    def test_build_command_always_uses_native_overlay(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            binary = base / "fishao-hud-rs.exe"
            db = base / "fishao.sqlite3"
            desc = base / "descriptors.bin"
            proc = RustHudProcess(
                binary,
                db,
                desc,
                recognition="icons",
                data_dir=base,
                hud_style="inline_pills",
                hud_opacity=70,
                lang="en",
                window_title="FISHAO",
            )
            cmd = proc.build_command()
            self.assertEqual(cmd[0], str(binary))
            self.assertIn("--hud-stream", cmd)
            self.assertIn("--native-overlay", cmd)
            self.assertEqual(cmd[cmd.index("--recognition") + 1], "icons")
            self.assertEqual(cmd[cmd.index("--descriptors") + 1], str(desc))
            self.assertEqual(cmd[cmd.index("--style") + 1], "inline_pills")
            self.assertEqual(cmd[cmd.index("--opacity") + 1], "70")
            self.assertEqual(cmd[cmd.index("--lang") + 1], "en")
            self.assertEqual(cmd[cmd.index("--window-title") + 1], "FISHAO")
            self.assertEqual(cmd[cmd.index("--data-dir") + 1], str(base))

            names_proc = RustHudProcess(binary, db, desc, recognition="names", data_dir=base)
            names_cmd = names_proc.build_command()
            self.assertEqual(names_cmd[names_cmd.index("--recognition") + 1], "names")
            self.assertNotIn("--descriptors", names_cmd)

            no_desc_proc = RustHudProcess(binary, db, None, recognition="names")
            no_desc_cmd = no_desc_proc.build_command()
            self.assertNotIn("--descriptors", no_desc_cmd)


@unittest.skipUnless(HAS_QT, "PySide6 is not available")
class HudServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app: QGuiApplication = QGuiApplication.instance() or QGuiApplication(["tests"])

    def setUp(self) -> None:
        _FakeRustProcess.instances.clear()
        self.temp: tempfile.TemporaryDirectory[str] = tempfile.TemporaryDirectory()
        self.base: Path = Path(self.temp.name)
        self.binary: Path = self.base / "fishao-hud-rs.exe"
        self.binary.write_bytes(b"bin")
        if os.name != "nt":
            self.binary.chmod(0o755)
        self.descriptors: Path = self.base / "descriptors.bin"
        self.descriptors.write_bytes(b"fmd3")
        self.db: Path = self.base / "fishao.sqlite3"

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _service(self, hotkey: _FakeHotkey | None = None) -> ShopHudService:
        return ShopHudService(
            data_dir=self.base,
            db_path=self.db,
            rust_binary=self.binary,
            rust_descriptors=self.descriptors,
            hotkey_backend=hotkey or _FakeHotkey(),
        )

    def test_enable_registers_hotkey_and_toggle_starts_and_stops_rust(self) -> None:
        hotkey = _FakeHotkey()
        service = self._service(hotkey)
        service.set_language("en", {"hud_ready": "ready {hotkey}", "hud_watching": "watching",
                                   "hud_open": "open", "hud_off": "off",
                                   "hud_button_off": "off", "hud_button_ready": "ready",
                                   "hud_button_scanning": "scanning", "hud_error": "error",
                                   "hud_capture_reset": "reset"})
        self.assertEqual(service.buttonText, "off")
        service.setEnabled(True)
        self.assertTrue(bool(service.enabled))
        self.assertTrue(hotkey.registered)
        self.assertEqual(service.buttonText, "ready")
        self.assertIn("Ctrl+Alt+H", service.statusText)

        with patch("fishao_market.hud.service.RustHudProcess", _FakeRustProcess):
            service.toggleScanning()
            self.app.processEvents()
            self.assertTrue(bool(service.scanning))
            self.assertEqual(len(_FakeRustProcess.instances), 1)
            fake = _FakeRustProcess.instances[0]
            self.assertTrue(fake.started)
            self.assertEqual(fake.options["hud_style"], "side_panel")
            self.assertEqual(fake.options["lang"], "en")

            status_cb = fake.options["on_status"]
            frame_cb = fake.options["on_frame"]
            assert callable(status_cb)
            assert callable(frame_cb)
            status_cb(HudStatus("x11", "monitor", "", 615, 615, "x11-shm", "icons"))
            frame_cb(HudFrame(shop_open=True, row_count=7, recognized_count=6))
            self.app.processEvents()
            self.assertTrue(bool(service.shopOpen))
            self.assertEqual(service.diagnosticsText, "6/7 · Rust HUD (icons) · x11-shm")

            service.set_hud_style("corner_gauge")
            service.set_hud_opacity(65)
            service.set_language("cs", {"hud_watching": "hledam"})
            self.assertIn({"cmd": "set_style", "style": "corner_gauge"}, fake.commands)
            self.assertIn({"cmd": "set_opacity", "opacity": 65}, fake.commands)
            self.assertIn({"cmd": "set_lang", "lang": "cs"}, fake.commands)

            service.toggleScanning()
            self.assertTrue(fake.stopped)
            self.assertFalse(bool(service.scanning))
            self.assertFalse(bool(service.shopOpen))

        service.shutdown()
        self.assertFalse(hotkey.registered)

    def test_missing_binary_reports_localized_error(self) -> None:
        service = ShopHudService(
            data_dir=self.base,
            db_path=self.db,
            rust_binary=self.base / "missing.exe",
            rust_descriptors=self.descriptors,
            hotkey_backend=_FakeHotkey(),
        )
        service.set_language("en", {
            "hud_ready": "ready", "hud_engine_missing": "engine missing",
            "hud_error": "error", "hud_watching": "watching", "hud_open": "open",
            "hud_button_off": "off", "hud_button_ready": "ready",
            "hud_button_scanning": "scanning", "hud_off": "off",
        })
        service.setEnabled(True)
        service.toggleScanning()
        self.assertFalse(bool(service.scanning))
        self.assertIn("engine missing", service.statusText)

    def test_missing_descriptors_falls_back_to_name_recognition(self) -> None:
        service = ShopHudService(
            data_dir=self.base,
            db_path=self.db,
            rust_binary=self.binary,
            rust_descriptors=self.base / "missing-descriptors.bin",
            hotkey_backend=_FakeHotkey(),
        )
        service.set_language("en", {
            "hud_ready": "ready", "hud_error": "error", "hud_watching": "watching",
            "hud_open": "open", "hud_button_off": "off", "hud_button_ready": "ready",
            "hud_button_scanning": "scanning", "hud_off": "off",
        })
        service.setEnabled(True)
        with patch("fishao_market.hud.service.RustHudProcess", _FakeRustProcess):
            service.toggleScanning()
            self.app.processEvents()
            self.assertTrue(bool(service.scanning))
            self.assertEqual(len(_FakeRustProcess.instances), 1)
            fake = _FakeRustProcess.instances[0]
            self.assertIsNone(fake.descriptors)
            self.assertEqual(fake.options["recognition"], "names")
            status_cb = fake.options["on_status"]
            frame_cb = fake.options["on_frame"]
            assert callable(status_cb)
            assert callable(frame_cb)
            status_cb(HudStatus("wgc", "window", "", 615, 0, "win32", "names"))
            frame_cb(HudFrame(shop_open=True, row_count=7, recognized_count=7))
            self.app.processEvents()
            self.assertEqual(service.diagnosticsText, "7/7 · Rust HUD (names) · win32")
        service.shutdown()

    def test_switching_recognition_mode_restarts_with_single_engine(self) -> None:
        service = self._service()
        service.set_language("cs", {"hud_ready": "ready", "hud_watching": "watching",
                                   "hud_open": "open", "hud_off": "off"})
        service.setEnabled(True)
        with patch("fishao_market.hud.service.RustHudProcess", _FakeRustProcess):
            service.toggleScanning()
            self.assertEqual(len(_FakeRustProcess.instances), 1)
            first = _FakeRustProcess.instances[0]
            self.assertEqual(first.options["recognition"], "icons")
            self.assertEqual(first.descriptors, self.descriptors)

            service.set_hud_recognition("names")
            self.assertTrue(first.stopped)
            self.assertEqual(len(_FakeRustProcess.instances), 2)
            second = _FakeRustProcess.instances[1]
            self.assertEqual(second.options["recognition"], "names")
            self.assertIsNone(second.descriptors)
        service.shutdown()

    def test_hotkey_failure_disables_hud(self) -> None:
        service = self._service(_FakeHotkey(fail=True))
        service.set_language("en", {"hud_hotkey_unavailable": "no shortcut",
                                    "hud_error": "error", "hud_off": "off"})
        service.setEnabled(True)
        self.assertFalse(bool(service.enabled))
        self.assertIn("shortcut taken", service.statusText)
        self.assertFalse(bool(service.scanning))

    def test_reset_capture_selection_uses_binary_cli(self) -> None:
        service = self._service()
        service.set_language("en", {"hud_capture_reset": "reset done"})
        with patch("fishao_market.hud.service.RustHudProcess", _FakeRustProcess):
            self.assertTrue(service.resetCaptureSelection())
            self.assertEqual(service.statusText, "reset done")
            self.assertEqual(len(_FakeRustProcess.instances), 1)

    def test_hotkey_parsing_and_win32_mapping(self) -> None:
        self.assertEqual(normalize_hotkey("alt+ctrl+h"), DEFAULT_HOTKEY)
        self.assertEqual(normalize_hotkey("shift+alt+ctrl+h"), "Ctrl+Alt+Shift+H")
        spec = parse_hotkey("ctrl + shift + f9")
        self.assertEqual(spec.canonical, "Ctrl+Shift+F9")
        self.assertEqual(spec.portal_trigger, "CTRL+SHIFT+F9")
        self.assertEqual(spec.win32_vk(), 0x78)
        self.assertEqual(spec.x11_keysym_name(), "F9")
        self.assertEqual(parse_hotkey("pageup").portal_trigger, "Prior")
        self.assertEqual(parse_hotkey("f8").canonical, "F8")
        self.assertEqual(parse_hotkey("alt+h").portal_trigger, "ALT+h")

        for invalid in ("", "H", "Shift+A", "Alt+F4", "Escape", "Ctrl+Alt", "Ctrl+A+B", "Ctrl+Ctrl+H"):
            with self.assertRaises(ValueError, msg=invalid):
                parse_hotkey(invalid)

        registered: list[tuple[int, int]] = []

        class _FakeUser32:
            def RegisterHotKey(self, hwnd: object, hotkey_id: int, modifiers: int, vk: int) -> bool:
                del hwnd, hotkey_id
                registered.append((modifiers, vk))
                return True

            def UnregisterHotKey(self, hwnd: object, hotkey_id: int) -> bool:
                del hwnd, hotkey_id
                return True

        backend = WindowsHotkeyBackend(user32=_FakeUser32(), app=self.app, text="Ctrl+Shift+K")
        self.assertTrue(backend.register(lambda: None))
        expected_mods = (
            WindowsHotkeyBackend.MOD_CONTROL
            | WindowsHotkeyBackend.MOD_SHIFT
            | WindowsHotkeyBackend.MOD_NOREPEAT
        )
        self.assertEqual(registered, [(expected_mods, ord("K"))])
        backend.unregister()

    def test_hotkey_change_rolls_back_on_conflict_and_pauses_during_capture(self) -> None:
        class _SelectiveHotkey(HotkeyBackend):
            def __init__(self) -> None:
                self.text: str = DEFAULT_HOTKEY
                self.error: str = ""
                self.available: bool = True
                self.fail_keys: set[str] = {"Ctrl+Alt+J"}
                self.registered: bool = False
                self.history: list[str] = []

            def set_shortcut(self, hotkey: str) -> None:
                self.text = normalize_hotkey(hotkey)

            def register(self, callback: object, on_error: object | None = None) -> bool:
                del callback, on_error
                if self.text in self.fail_keys:
                    self.error = "already registered"
                    return False
                self.registered = True
                self.history.append(self.text)
                return True

            def unregister(self) -> None:
                self.registered = False

        hk = _SelectiveHotkey()
        service = self._service(hk)
        service.setEnabled(True)
        self.assertTrue(hk.registered)
        self.assertEqual(service.hotkeyText, DEFAULT_HOTKEY)

        # Conflict must roll back to the previously working shortcut.
        ok, err = service.set_hud_hotkey("Ctrl+Alt+J")
        self.assertFalse(ok)
        self.assertIn("already registered", err)
        self.assertTrue(hk.registered)
        self.assertEqual(service.hotkeyText, DEFAULT_HOTKEY)
        self.assertEqual(hk.text, DEFAULT_HOTKEY)

        # Valid free shortcut switches cleanly.
        ok, err = service.set_hud_hotkey("F9")
        self.assertTrue(ok)
        self.assertEqual(err, "")
        self.assertTrue(hk.registered)
        self.assertEqual(service.hotkeyText, "F9")

        # Recording pauses the OS grab and restores it when done.
        service.set_hotkey_capture_active(True)
        self.assertFalse(hk.registered)
        service.set_hotkey_capture_active(False)
        self.assertTrue(hk.registered)
        service.shutdown()


if __name__ == "__main__":
    unittest.main()
