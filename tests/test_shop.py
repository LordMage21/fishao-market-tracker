"""Offline unit tests for Fishmarket shop detection, OCR matching, HUD layout and OS adapters."""

import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

from fishao_market.shop.analyzer import build_hud_rows
from fishao_market.shop.detector import (
    DetectedRow,
    Rect,
    ShopGeometry,
    detect_shop_geometry,
    geometry_still_valid,
    is_shop_title,
    list_content_hash,
    segment_shop_rows,
)
from fishao_market.shop.layout import compute_hud_rect
from fishao_market.shop.ocr import (
    FishMatcher,
    OcrBox,
    RecognizedRow,
    extract_rows_with_ocr,
    parse_name_and_count,
)
from fishao_market.shop.platform.base import CapturedFrame, GameWindowInfo
from fishao_market.shop.platform.hotkey import (
    DEFAULT_HOTKEY,
    WindowsHotkeyBackend,
)
from fishao_market.shop.platform.linux import (
    _x11_active_window_is_game,
    is_fishao_running,
    monitor_for_point,
    read_next_ppm_frame,
)
from fishao_market.shop.platform.windows import (
    GWL_EXSTYLE,
    WDA_EXCLUDEFROMCAPTURE,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    WS_EX_TOPMOST,
    WS_EX_TRANSPARENT,
    WindowsCaptureBackend,
    apply_click_through,
    exclude_from_capture,
    find_game_window,
    window_dpi_scale,
)
from fishao_market.store import Fish
from fishao_market.ui.strings import strings

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEvent, QObject, QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine

    from fishao_market.shop.renderer import render_hud_image
    from fishao_market.shop.service import ShopHudService, _TickOutcome, physical_to_logical
    from fishao_market.ui.controller import Market

    HAS_QT = True
except Exception:
    HAS_QT = False


def _make_synthetic_shop_frame(width: int = 1920, height: int = 1080, shift_fish: int = 0) -> np.ndarray:
    """Build a synthetic RGB frame matching John's Fishmarket dialog geometry & palette."""
    arr = np.full((height, width, 3), (25, 10, 6), dtype=np.uint8)

    fx0, fx1 = int(width * 0.31), int(width * 0.69)
    fy0, fy1 = int(height * 0.23), int(height * 0.76)
    fw, fh = fx1 - fx0, fy1 - fy0

    # Wooden outer frame + pale yellow interior
    arr[fy0:fy1, fx0:fx1] = (158, 92, 34)
    border = max(8, int(fw * 0.018))
    arr[fy0 + border:fy1 - border, fx0 + border:fx1 - border] = (242, 236, 198)

    # Yellow title lettering band near top of modal
    ty0 = fy0 + int(fh * 0.05)
    ty1 = fy0 + int(fh * 0.13)
    tx0 = fx0 + int(fw * 0.14)
    tx1 = fx1 - int(fw * 0.14)
    for x in range(tx0, tx1, 6):
        arr[ty0:ty1, x:min(tx1, x + 3)] = (250, 224, 52)

    # Cream fish list rectangle on right side of dialog
    lx0 = fx0 + int(fw * 0.25)
    lx1 = fx0 + int(fw * 0.925)
    ly0 = fy0 + int(fh * 0.17)
    ly1 = fy0 + int(fh * 0.96)
    lh, lw = ly1 - ly0, lx1 - lx0
    arr[ly0:ly1, lx0:lx1] = (248, 241, 224)

    # Three rows separated by beige divider bands + fish shapes + orange Sell buttons
    row_h = int(lh / 3.26)
    for i in range(3):
        ry0 = ly0 + i * row_h
        ry1 = min(ly1, ry0 + row_h)
        if i > 0:
            arr[ry0 - 2:ry0 + 3, lx0 + 8:lx1 - 20] = (230, 214, 159)
        # Fish silhouette on left side of row
        fish_y0 = ry0 + int(row_h * 0.42)
        fish_y1 = min(ry1 - 4, ry0 + int(row_h * 0.82))
        fish_x0 = lx0 + int(lw * 0.08) + shift_fish
        fish_x1 = lx0 + int(lw * 0.44) + shift_fish
        arr[fish_y0:fish_y1, fish_x0:fish_x1] = (110 + i * 25, 120, 130)
        # Orange Sell button on right side of row
        by0 = ry0 + int(row_h * 0.58)
        by1 = min(ry1 - 4, ry0 + int(row_h * 0.88))
        bx0 = lx0 + int(lw * 0.72)
        bx1 = lx0 + int(lw * 0.86)
        arr[by0:by1, bx0:bx1] = (246, 156, 30)
    # Divider below row 3 leaving a tiny clipped 4th row header
    d3 = ly0 + 3 * row_h
    if d3 + 3 < ly1:
        arr[d3 - 2:d3 + 3, lx0 + 8:lx1 - 20] = (230, 214, 159)
    return arr


def _sample_catalog() -> list[Fish]:
    return [
        Fish(16, "Parma obecná", "Barbel", (22, 54), (22, 54), 44.0, 11, "2026-11-26", None, 48, None),
        Fish(17, "Hořavka duhová", "Bitterling", (8, 20), (8, 20), 14.5, 12, "2026-11-26", None, 20, None),
        Fish(1116, "Hlaváčovec černoploutvý", "Blackfin Dartfish", (8, 20), (9, 22), 16.5, 14, "2026-11-26", None, 14, None),
        Fish(70, "Vějířovka černoploutvá", "Blackfin Pearlfish", (8, 20), None, 15.0, 1, "2026-11-26", 18, None, 20.0),
    ]


class FakeOcrEngine:
    def __init__(self, responses: list[list[OcrBox]], line_responses: list[str] | None = None):
        self._responses = list(responses)
        self._line_responses = list(line_responses or [])
        self.calls = 0
        self.line_calls = 0

    def read(self, rgb) -> list[OcrBox]:
        self.calls += 1
        if not self._responses:
            return []
        return self._responses.pop(0)

    def read_line(self, rgb) -> str:
        self.line_calls += 1
        if not self._line_responses:
            return ""
        return self._line_responses.pop(0)


class FakeHotkeyBackend:
    def __init__(self, ok: bool = True, error: str = ""):
        self.text = DEFAULT_HOTKEY
        self.error = error
        self.available = True
        self.ok = ok
        self.registered = False
        self.callback = None
        self.on_error = None

    def register(self, callback, on_error=None):
        self.callback = callback
        self.on_error = on_error
        if not self.ok:
            return False
        self.registered = True
        return True

    def unregister(self):
        self.registered = False
        self.callback = None

    def press(self):
        if self.callback is not None:
            self.callback()


class DetectorAndLayoutTests(unittest.TestCase):
    def test_detects_shop_across_resolutions_and_rejects_gameplay(self):
        for w, h in ((1920, 1080), (1280, 720)):
            frame = _make_synthetic_shop_frame(w, h)
            geom = detect_shop_geometry(frame)
            self.assertIsNotNone(geom, f"Failed to detect shop at {w}x{h}")
            assert geom is not None
            self.assertGreater(geom.frame.width, w * 0.25)
            self.assertGreater(geom.list_box.height, h * 0.30)

        dark_gameplay = np.full((1080, 1920, 3), (30, 60, 80), dtype=np.uint8)
        self.assertIsNone(detect_shop_geometry(dark_gameplay))

    def test_title_matching_bilingual(self):
        self.assertTrue(is_shop_title("JOHN'S BIDS FOR TODAY!"))
        self.assertTrue(is_shop_title("Dnešní nabídky"))
        self.assertFalse(is_shop_title("World Map"))
        self.assertFalse(is_shop_title(""))

    def test_row_segmentation_and_hash_change_detection(self):
        frame_a = _make_synthetic_shop_frame(1920, 1080, shift_fish=0)
        frame_b = _make_synthetic_shop_frame(1920, 1080, shift_fish=25)
        geom = detect_shop_geometry(frame_a)
        assert geom is not None

        rows = segment_shop_rows(frame_a, geom)
        self.assertEqual(len(rows), 3)
        for row in rows:
            self.assertIsNotNone(row.price_box)
            self.assertGreater(len(row.fish_png), 50)

        self.assertEqual(list_content_hash(frame_a, geom), list_content_hash(frame_a.copy(), geom))
        self.assertNotEqual(list_content_hash(frame_a, geom), list_content_hash(frame_b, geom))

    def test_cached_geometry_survives_hud_overlay_next_to_shop(self):
        for w, h in ((1920, 1080), (1280, 720)):
            frame = _make_synthetic_shop_frame(w, h)
            geom = detect_shop_geometry(frame)
            assert geom is not None
            hud = compute_hud_rect(0, 0, geom, row_count=3)

            # Simulate the HUD itself: full scan becomes ambiguous, but the
            # shop's own cream list and title are untouched.
            frame[hud.y:hud.bottom, hud.x:hud.right] = (158, 92, 34)
            frame[hud.y + 6:hud.bottom - 6, hud.x + 6:hud.right - 6] = (248, 241, 224)

            self.assertTrue(geometry_still_valid(frame, geom), f"valid geometry lost at {w}x{h}")

            dark = np.full((h, w, 3), (25, 10, 6), dtype=np.uint8)
            self.assertFalse(geometry_still_valid(dark, geom))

    def test_hud_rect_is_smaller_to_the_right_and_vertically_centered(self):
        frame = _make_synthetic_shop_frame(1920, 1080)
        geom = detect_shop_geometry(frame)
        assert geom is not None

        rect = compute_hud_rect(0, 0, geom, row_count=3)
        self.assertGreater(rect.x, geom.frame.right)
        self.assertGreaterEqual(rect.x, geom.right_bg_edge)
        self.assertLessEqual(rect.right, int(1920 * 0.942))
        self.assertLess(rect.width, geom.frame.width)
        self.assertLess(rect.height, geom.frame.height)
        self.assertAlmostEqual(rect.center_y, geom.frame.center_y, delta=1.0)


class OcrAndValuationTests(unittest.TestCase):
    def test_shiny_hud_uses_the_scaled_tracker_estimate(self):
        row = DetectedRow(Rect(0, 0, 400, 120), b"", None)
        shiny = Fish(17, "Hořavka duhová", "Bitterling", (24, 60), None, None, 0, None)
        hud = build_hud_rows(
            [RecognizedRow(row, 17, "Bitterling", 1, True, 28)],
            {},
            {17: shiny},
            "en",
        )
        self.assertEqual(len(hud), 1)
        self.assertTrue(hud[0].range_is_estimate)
        self.assertEqual(hud[0].min_text, "~24 FB")
        self.assertEqual(hud[0].max_text, "~60 FB")

    def test_sale_score_turns_green_from_90_percent(self):
        from fishao_market.ui.strings import sale_score_tone

        # target = 100 (observed_high=100, tracker_high=100)
        fish = Fish(1, "Ryba", "Fish", (40, 100), (40, 100), 70.0, 5, "2026-11-30", 90, 70, None)
        self.assertEqual(sale_score_tone(fish, None), "")
        self.assertEqual(sale_score_tone(fish, 89), "")
        self.assertEqual(sale_score_tone(fish, 90), "up")
        self.assertEqual(sale_score_tone(fish, 91), "up")
        self.assertEqual(sale_score_tone(fish, 100), "up")

        dummy_row = DetectedRow(Rect(0, 0, 400, 120), b"", None)
        hud_at_89 = build_hud_rows([RecognizedRow(dummy_row, 1, "Fish", 1, False, 89)], {1: fish}, {}, "cs")
        hud_at_90 = build_hud_rows([RecognizedRow(dummy_row, 1, "Fish", 1, False, 90)], {1: fish}, {}, "cs")
        self.assertEqual(hud_at_89[0].score_tone, "")
        self.assertEqual(hud_at_90[0].score_tone, "up")
        self.assertEqual(hud_at_90[0].to_qml_dict()["scoreTone"], "up")

        if HAS_QT:
            from fishao_market.ui.catalog import Catalog

            cat = Catalog()
            fish_low = Fish(2, "Nízká", "Low", (40, 100), (40, 100), 70.0, 5, "2026-11-30", 89, 70, None)
            fish_high = Fish(3, "Vysoká", "High", (40, 100), (40, 100), 70.0, 5, "2026-11-30", 90, 70, None)
            cat.replace([fish_low, fish_high], "cs", 0)
            tone_role = next(r for r, name in cat._roles.items() if name == "saleTone")
            self.assertEqual(cat.data(cat.index(cat.indexOf(2)), tone_role), "")
            self.assertEqual(cat.data(cat.index(cat.indexOf(3)), tone_role), "up")

    def test_parse_name_count_and_shiny(self):
        self.assertEqual(parse_name_and_count("Barbel (3)"), ("Barbel", 3, False))
        self.assertEqual(parse_name_and_count("Shiny Barbel (2)"), ("Barbel", 2, True))
        self.assertEqual(parse_name_and_count("Zářivá Parma obecná (4)"), ("Parma obecná", 4, True))
        self.assertEqual(parse_name_and_count("Blackfin Dartfish"), ("Blackfin Dartfish", None, False))

    def test_bilingual_and_fuzzy_fish_matching(self):
        matcher = FishMatcher(_sample_catalog())
        self.assertEqual(matcher.match("Barbel"), 16)
        self.assertEqual(matcher.match("Parma obecna"), 16)
        self.assertEqual(matcher.match("Bitter1ing"), 17)
        self.assertEqual(matcher.match("Blackfin Dartflsh"), 1116)
        self.assertIsNone(matcher.match("Completely Unknown Fish"))

    def test_extract_rows_and_build_hud_valuation(self):
        frame = _make_synthetic_shop_frame(1920, 1080)
        geom = detect_shop_geometry(frame)
        assert geom is not None
        rows = segment_shop_rows(frame, geom)
        self.assertEqual(len(rows), 3)

        # Fake OCR boxes aligned with each segmented row
        ocr_boxes = []
        sample = [("Barbel (3)", "23"), ("Bitterling (7)", "19"), ("Blackfin Dartfish (2)", "13")]
        for row, (label, price_str) in zip(rows, sample):
            rr = row.row_rect
            pb = row.price_box
            assert pb is not None
            ocr_boxes.append(OcrBox(120, rr.y + 6, 300, rr.y + 34, label, 0.92))
            ocr_boxes.append(OcrBox(pb.x + 6, pb.y + 6, pb.right - 20, pb.bottom - 6, price_str, 0.85))

        ocr = FakeOcrEngine([ocr_boxes])
        catalog = _sample_catalog()
        matcher = FishMatcher(catalog)
        recognized = extract_rows_with_ocr(frame, geom, rows, ocr, matcher)
        self.assertEqual([(r.fish_id, r.count, r.live_price) for r in recognized], [(16, 3, 23), (17, 7, 19), (1116, 2, 13)])

        normal = {f.id: f for f in catalog}
        hud_cs = build_hud_rows(recognized, normal, {}, "cs")
        self.assertEqual(hud_cs[0].display_name, "Parma obecná")
        self.assertEqual(hud_cs[0].min_text, "22 FB")
        self.assertEqual(hud_cs[0].max_text, "54 FB")
        self.assertEqual(hud_cs[0].score_text, "42,6 %")

        self.assertEqual(hud_cs[1].display_name, "Hořavka duhová")
        self.assertEqual(hud_cs[1].score_text, "95 %")

        # Estimate fallback when observed range is None (< 2 days)
        rec_est = [RecognizedRow(rows[0], 70, "Blackfin Pearlfish", 3, False, 18)]
        hud_en = build_hud_rows(rec_est, normal, {}, "en")
        self.assertTrue(hud_en[0].range_is_estimate)
        self.assertEqual(hud_en[0].min_text, "~8 FB")
        self.assertEqual(hud_en[0].max_text, "~20 FB")
        self.assertEqual(hud_en[0].score_text, "~90 %")

        unreadable = RecognizedRow(rows[0], 70, "Blackfin Pearlfish", 3, False, None)
        self.assertEqual(build_hud_rows([unreadable], normal, {}, "en")[0].score_text, "—")
        shiny = Fish(70, "Zářivá", "Shiny", None, None, 18, 1, "2026-11-26", today=18)
        shiny_offer = RecognizedRow(rows[0], 70, "Blackfin Pearlfish", 3, True, 18)
        shiny_hud = build_hud_rows([shiny_offer], normal, {70: shiny}, "en")
        self.assertEqual(shiny_hud[0].score_text, "—")
        unknown = build_hud_rows([shiny_offer], normal, {}, "en")[0]
        self.assertEqual((unknown.min_text, unknown.score_text, unknown.max_text), ("—", "—", "—"))

    def test_single_digit_price_uses_recognition_only_fallback(self):
        frame = _make_synthetic_shop_frame(1920, 1080)
        geom = detect_shop_geometry(frame)
        assert geom is not None
        rows = segment_shop_rows(frame, geom)
        # Simulate detector returning fish name but skipping the single-digit Sell button.
        rr = rows[0].row_rect
        ocr = FakeOcrEngine(
            responses=[[OcrBox(120, rr.y + 6, 300, rr.y + 34, "Bitterling (8)", 0.92)]],
            line_responses=["5"],
        )
        recognized = extract_rows_with_ocr(frame, geom, rows[:1], ocr, FishMatcher(_sample_catalog()))
        self.assertEqual(len(recognized), 1)
        self.assertEqual(recognized[0].fish_id, 17)
        self.assertEqual(recognized[0].live_price, 5)
        self.assertEqual(ocr.line_calls, 1)


class PlatformAdapterTests(unittest.TestCase):
    def test_windows_find_window_click_through_and_capture_mocked(self):
        fake_u32 = MagicMock()
        fake_u32.FindWindowW.return_value = 4242
        fake_u32.IsWindowVisible.return_value = 1
        fake_u32.IsIconic.return_value = 0
        fake_u32.GetForegroundWindow.return_value = 4242
        fake_u32.GetWindowLongPtrW.return_value = 0x100

        def fake_get_client_rect(_hwnd, rect_ptr):
            rect = rect_ptr._obj
            rect.left, rect.top, rect.right, rect.bottom = 0, 0, 1920, 1080
            return 1

        def fake_client_to_screen(_hwnd, pt_ptr):
            pt = pt_ptr._obj
            pt.x, pt.y = 100, 50
            return 1

        fake_u32.GetClientRect.side_effect = fake_get_client_rect
        fake_u32.ClientToScreen.side_effect = fake_client_to_screen

        hwnd, info = find_game_window(user32=fake_u32)
        self.assertEqual(hwnd, 4242)
        self.assertTrue(info.running and info.visible and info.focused)
        self.assertEqual((info.x, info.y, info.width, info.height), (100, 50, 1920, 1080))

        self.assertTrue(apply_click_through(9999, user32=fake_u32))
        expected_style = 0x100 | WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST
        fake_u32.SetWindowLongPtrW.assert_called_once_with(9999, GWL_EXSTYLE, expected_style)
        fake_u32.SetWindowPos.assert_called_once()

        # Verify BGRA -> RGB conversion in WindowsCaptureBackend.grab_frame
        fake_shot = MagicMock()
        fake_shot.width, fake_shot.height = 4, 3
        bgra = np.zeros((3, 4, 4), dtype=np.uint8)
        bgra[:, :, 0] = 10  # B
        bgra[:, :, 1] = 20  # G
        bgra[:, :, 2] = 30  # R
        bgra[:, :, 3] = 255
        fake_shot.bgra = bgra.tobytes()
        fake_sct = MagicMock()
        fake_sct.grab.return_value = fake_shot

        backend = WindowsCaptureBackend(user32=fake_u32, mss_factory=lambda: fake_sct)
        backend.start()
        captured = backend.grab_frame()
        self.assertIsNotNone(captured)
        assert captured is not None
        self.assertEqual((captured.origin_x, captured.origin_y), (100, 50))
        self.assertEqual(tuple(captured.rgb[0, 0]), (30, 20, 10))
        backend.stop()

    def test_linux_proc_detection_and_ppm_stream_parser(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp)
            (proc / "123").mkdir()
            (proc / "123" / "cmdline").write_bytes(b"C:\\Program Files\\Fishao\\FishaoGame.exe\x00")
            self.assertTrue(is_fishao_running(proc))
            (proc / "123" / "cmdline").write_bytes(b"/usr/bin/bash\x00")
            self.assertFalse(is_fishao_running(proc))

        # Two consecutive P6 frames of different sizes with a comment header
        rgb1 = bytes([1, 2, 3, 4, 5, 6])
        rgb2 = bytes([9, 8, 7])
        stream = io.BytesIO(b"P6\n# test\n2 1\n255\n" + rgb1 + b"P6\n1 1\n255\n" + rgb2)
        f1 = read_next_ppm_frame(stream)
        f2 = read_next_ppm_frame(stream)
        f3 = read_next_ppm_frame(stream)
        self.assertIsNotNone(f1)
        self.assertIsNotNone(f2)
        self.assertIsNone(f3)
        self.assertEqual(f1.shape, (1, 2, 3))
        self.assertEqual(tuple(f1[0, 1]), (4, 5, 6))
        self.assertEqual(tuple(f2[0, 0]), (9, 8, 7))

    def test_windows_dpi_scale_and_capture_exclusion(self):
        fake_u32 = MagicMock()
        fake_u32.GetDpiForWindow.return_value = 144
        self.assertAlmostEqual(window_dpi_scale(4242, user32=fake_u32), 1.5)

        # Unsupported/mocked APIs must never raise and fall back to 100 %.
        broken = MagicMock()
        broken.GetDpiForWindow.side_effect = OSError("no dpi")
        broken.GetDC.return_value = 0
        self.assertEqual(window_dpi_scale(4242, user32=broken), 1.0)

        fake_u32.SetWindowDisplayAffinity.return_value = 1
        self.assertTrue(exclude_from_capture(4242, user32=fake_u32))
        fake_u32.SetWindowDisplayAffinity.assert_called_once_with(4242, WDA_EXCLUDEFROMCAPTURE)

    def test_windows_hotkey_registers_only_the_hud_combination(self):
        class FakeUser32:
            def __init__(self, result=1):
                self.result = result
                self.registered = []
                self.unregistered = []

            def RegisterHotKey(self, hwnd, hotkey_id, modifiers, key):
                self.registered.append((hwnd, hotkey_id, modifiers, key))
                return self.result

            def UnregisterHotKey(self, hwnd, hotkey_id):
                self.unregistered.append((hwnd, hotkey_id))
                return 1

        class FakeApp:
            def __init__(self):
                self.filters = []

            def installNativeEventFilter(self, event_filter):
                self.filters.append(event_filter)

            def removeNativeEventFilter(self, event_filter):
                self.filters.remove(event_filter)

        user32 = FakeUser32()
        app = FakeApp()
        backend = WindowsHotkeyBackend(user32=user32, app=app)
        self.assertTrue(backend.register(lambda: None))
        self.assertEqual(len(user32.registered), 1)
        _, hotkey_id, modifiers, key = user32.registered[0]
        self.assertEqual(hotkey_id, WindowsHotkeyBackend.HOTKEY_ID)
        self.assertEqual(
            modifiers,
            WindowsHotkeyBackend.MOD_CONTROL
            | WindowsHotkeyBackend.MOD_ALT
            | WindowsHotkeyBackend.MOD_NOREPEAT,
        )
        self.assertEqual(key, WindowsHotkeyBackend.VK_H)
        self.assertEqual(len(app.filters), 1)

        backend.unregister()
        self.assertFalse(backend._registered)
        self.assertEqual(app.filters, [])
        self.assertEqual(user32.unregistered, [(None, WindowsHotkeyBackend.HOTKEY_ID)])

    def test_windows_hotkey_reports_a_conflict(self):
        class FailingUser32:
            def RegisterHotKey(self, *_args):
                return 0

            def UnregisterHotKey(self, *_args):
                return 1

        backend = WindowsHotkeyBackend(user32=FailingUser32(), app=MagicMock())
        self.assertFalse(backend.register(lambda: None))
        self.assertIn("RegisterHotKey failed", backend.error)

    def test_x11_monitor_for_point(self):
        monitors = [
            {"left": 0, "top": 0, "width": 3840, "height": 1080},
            {"left": 0, "top": 0, "width": 1920, "height": 1080},
            {"left": 1920, "top": 0, "width": 1920, "height": 1080},
        ]
        self.assertIs(monitor_for_point(monitors, 50, 50), monitors[1])
        self.assertIs(monitor_for_point(monitors, 2000, 600), monitors[2])
        self.assertIsNone(monitor_for_point(monitors, 9000, 9000))

    def test_x11_active_window_name_controls_focus_pause(self):
        process = MagicMock()
        process.returncode = 0
        process.stdout = "FISHAO - Reborn\n"
        with patch("fishao_market.shop.platform.linux.shutil.which", return_value="/usr/bin/xdotool"), \
                patch("fishao_market.shop.platform.linux.subprocess.run", return_value=process):
            self.assertTrue(_x11_active_window_is_game())
            process.stdout = "Firefox\n"
            self.assertFalse(_x11_active_window_is_game())
            process.returncode = 1
            self.assertIsNone(_x11_active_window_is_game())

        with patch("fishao_market.shop.platform.linux.shutil.which", return_value=None):
            self.assertIsNone(_x11_active_window_is_game())


@unittest.skipUnless(HAS_QT, "PySide6 is not installed")
class ShopHudQtTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Keep the QML warnings test independent of the host's native Qt style.
        from PySide6.QtQuickControls2 import QQuickStyle

        QQuickStyle.setStyle("Fusion")
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_two_stage_service_skips_ocr_when_closed_or_unchanged_and_debounces_close(self):
        shop_frame = _make_synthetic_shop_frame(1920, 1080)
        dark_frame = np.full((1080, 1920, 3), (20, 20, 20), dtype=np.uint8)
        geom = detect_shop_geometry(shop_frame)
        assert geom is not None
        rows = segment_shop_rows(shop_frame, geom)

        list_boxes = [
            OcrBox(120, rows[0].row_rect.y + 6, 260, rows[0].row_rect.y + 32, "Barbel (3)", 0.92),
            OcrBox(rows[0].price_box.x + 5, rows[0].price_box.y + 5, rows[0].price_box.right - 15, rows[0].price_box.bottom - 5, "23", 0.9),
        ]
        ocr = FakeOcrEngine([
            [OcrBox(10, 10, 200, 40, "JOHN'S BIDS FOR TODAY!", 0.95)],  # title check
            list_boxes,  # initial list OCR
        ])
        svc = ShopHudService(ocr_engine=ocr)
        catalog = _sample_catalog()
        matcher = FishMatcher(catalog)
        try:
            # 1. Gameplay without shop -> 0 OCR calls
            res = svc.process_frame(CapturedFrame(dark_frame), matcher)
            self.assertFalse(res.shop_open)
            self.assertEqual(ocr.calls, 0)

            # 2. Shop opens -> title check + list OCR (2 calls)
            res = svc.process_frame(CapturedFrame(shop_frame), matcher)
            self.assertTrue(res.shop_open)
            self.assertFalse(res.unchanged)
            self.assertEqual(ocr.calls, 2)
            self.assertEqual(len(res.recognized), 1)
            self.assertEqual(res.recognized[0].fish_id, 16)

            # 3. Same shop frame again -> hash matches -> 0 additional OCR calls!
            res = svc.process_frame(CapturedFrame(shop_frame), matcher)
            self.assertTrue(res.shop_open)
            self.assertTrue(res.unchanged)
            self.assertEqual(ocr.calls, 2)

            # 4. Shop closes -> 1st missing frame stays open (debounce), 2nd closes
            res1 = svc.process_frame(CapturedFrame(dark_frame), matcher)
            self.assertTrue(res1.shop_open)
            res2 = svc.process_frame(CapturedFrame(dark_frame), matcher)
            self.assertFalse(res2.shop_open)
            self.assertEqual(ocr.calls, 2)
        finally:
            svc.shutdown()

    def test_open_shop_survives_hud_self_capture(self):
        frame = _make_synthetic_shop_frame(1920, 1080)
        geom = detect_shop_geometry(frame)
        assert geom is not None
        rows = segment_shop_rows(frame, geom)
        list_boxes = [
            OcrBox(120, rows[0].row_rect.y + 6, 260, rows[0].row_rect.y + 32, "Barbel (3)", 0.92),
            OcrBox(
                rows[0].price_box.x + 5,
                rows[0].price_box.y + 5,
                rows[0].price_box.right - 15,
                rows[0].price_box.bottom - 5,
                "23",
                0.9,
            ),
        ]
        ocr = FakeOcrEngine([
            [OcrBox(10, 10, 200, 40, "JOHN'S BIDS FOR TODAY!", 0.95)],
            list_boxes,
        ])
        svc = ShopHudService(ocr_engine=ocr)
        matcher = FishMatcher(_sample_catalog())
        try:
            res = svc.process_frame(CapturedFrame(frame), matcher)
            self.assertTrue(res.shop_open)
            self.assertIsNotNone(res.hud_rect)
            self.assertEqual(ocr.calls, 2)

            # Paint the HUD where the service would place it.  A full frame scan
            # then fails, but the cached geometry must keep the shop open.
            hud = compute_hud_rect(0, 0, geom, row_count=3)
            frame[hud.y:hud.bottom, hud.x:hud.right] = (158, 92, 34)
            frame[hud.y + 6:hud.bottom - 6, hud.x + 6:hud.right - 6] = (248, 241, 224)
            self.assertIsNone(detect_shop_geometry(frame))

            res = svc.process_frame(CapturedFrame(frame), matcher)
            self.assertTrue(res.shop_open)
            self.assertTrue(res.unchanged)
            self.assertEqual(ocr.calls, 2)
        finally:
            svc.shutdown()

    def test_error_backoff_keeps_polling_and_recovers(self):
        svc = ShopHudService(ocr_engine=FakeOcrEngine([]))
        try:
            svc._enabled = True
            svc._scanning = True
            svc._timer.setInterval(svc.POLL_MS)

            svc._on_tick(_TickOutcome(shop_open=False, game_running=True, error="capture failed"))
            self.assertEqual(svc._timer.interval(), svc.ERROR_BACKOFF_MS)
            self.assertEqual(svc._error, "capture failed")
            self.assertIn("capture failed", svc._status_text())
            # Polling stays enabled so the HUD can recover on its own.
            self.assertTrue(svc._enabled)

            svc._on_tick(_TickOutcome(shop_open=False, game_running=True, error="capture failed"))
            self.assertEqual(svc._timer.interval(), svc.ERROR_BACKOFF_MS * 2)

            svc._on_tick(_TickOutcome(shop_open=False, game_running=True))
            self.assertEqual(svc._timer.interval(), svc.POLL_MS)
            self.assertEqual(svc._error, "")
            self.assertEqual(svc._error_backoff_ms, 0)
        finally:
            svc.shutdown()

    def test_shortcut_starts_and_stops_capture(self):
        capture = MagicMock()
        capture.is_ready.return_value = True
        capture.game_state.return_value = GameWindowInfo(running=True, visible=True, focused=True)
        hotkey = FakeHotkeyBackend()
        svc = ShopHudService(
            capture_backend=capture,
            ocr_engine=FakeOcrEngine([]),
            hotkey_backend=hotkey,
        )
        svc.set_language("cs", strings("cs"))
        try:
            svc.setEnabled(True)
            self.assertTrue(svc.enabled)
            self.assertTrue(hotkey.registered)
            self.assertFalse(svc.scanning)
            capture.start.assert_not_called()
            self.assertIn("Ctrl+Alt+H", svc.statusText)

            hotkey.press()
            self.app.processEvents()
            self.assertTrue(svc.scanning)
            capture.start.assert_called_once()
            self.assertIn("snímám", svc.buttonText)

            hotkey.press()
            self.app.processEvents()
            self.assertFalse(svc.scanning)
            capture.stop.assert_called_once()
            self.assertTrue(hotkey.registered)
        finally:
            svc.shutdown()

    def test_hotkey_registration_failure_keeps_hud_off(self):
        hotkey = FakeHotkeyBackend(ok=False, error="already registered")
        svc = ShopHudService(ocr_engine=FakeOcrEngine([]), hotkey_backend=hotkey)
        svc.set_language("cs", strings("cs"))
        try:
            svc.setEnabled(True)
            self.assertFalse(svc.enabled)
            self.assertFalse(svc.scanning)
            self.assertIn("already registered", svc.statusText)
            self.assertFalse(hotkey.registered)
        finally:
            svc.shutdown()

    def test_async_hotkey_failure_disables_the_feature(self):
        hotkey = FakeHotkeyBackend()
        svc = ShopHudService(ocr_engine=FakeOcrEngine([]), hotkey_backend=hotkey)
        svc.set_language("cs", strings("cs"))
        try:
            svc.setEnabled(True)
            self.assertTrue(svc.enabled)
            self.assertIsNotNone(hotkey.on_error)
            hotkey.on_error("portal denied")
            self.app.processEvents()
            self.assertFalse(svc.enabled)
            self.assertIn("portal denied", svc.statusText)
        finally:
            svc.shutdown()

    def test_game_exit_stops_capture_but_keeps_feature_ready(self):
        capture = MagicMock()
        hotkey = FakeHotkeyBackend()
        svc = ShopHudService(
            capture_backend=capture,
            ocr_engine=FakeOcrEngine([]),
            hotkey_backend=hotkey,
        )
        svc.set_language("cs", strings("cs"))
        try:
            svc.setEnabled(True)
            svc._scanning = True
            svc._timer.start()
            svc._on_tick(_TickOutcome(shop_open=False, game_running=False))
            self.assertTrue(svc.enabled)
            self.assertFalse(svc.scanning)
            self.assertFalse(svc._timer.isActive())
            self.assertTrue(hotkey.registered)
            self.assertIn("ukončena", svc.statusText)
        finally:
            svc.shutdown()

    def test_focus_loss_pauses_without_hiding_the_armed_state(self):
        capture = MagicMock()
        hotkey = FakeHotkeyBackend()
        svc = ShopHudService(
            capture_backend=capture,
            ocr_engine=FakeOcrEngine([]),
            hotkey_backend=hotkey,
        )
        svc.set_language("cs", strings("cs"))
        try:
            svc.setEnabled(True)
            svc._scanning = True
            svc._shop_open = True
            svc._timer.start()
            svc._on_tick(_TickOutcome(shop_open=True, game_running=True, game_visible=True, game_focused=False))
            self.assertTrue(svc.scanning)
            self.assertFalse(svc.shopOpen)
            self.assertEqual(svc._timer.interval(), svc.PAUSED_POLL_MS)
            self.assertIn("pozastaveno", svc.statusText)
        finally:
            svc.shutdown()

    def test_unfocused_game_never_grabs_a_frame(self):
        capture = MagicMock()
        capture.game_state.return_value = GameWindowInfo(running=True, visible=True, focused=False)
        svc = ShopHudService(
            capture_backend=capture,
            ocr_engine=FakeOcrEngine([]),
            hotkey_backend=FakeHotkeyBackend(),
        )
        try:
            outcome = svc._evaluate_tick(capture, None)
            self.assertTrue(outcome.game_running)
            self.assertFalse(outcome.game_focused)
            capture.grab_frame.assert_not_called()
        finally:
            svc.shutdown()

    def test_recropped_thumbnails_do_not_rebuild_the_qml_row_model(self):
        normal = {f.id: f for f in _sample_catalog()}
        svc = ShopHudService(ocr_engine=FakeOcrEngine([]))
        try:
            svc._normal_rows = normal
            svc._lang = "cs"
            emissions = []
            svc.rowsChanged.connect(lambda: emissions.append(1))

            def recognized(png: bytes, price: int) -> RecognizedRow:
                return RecognizedRow(
                    DetectedRow(Rect(0, 0, 400, 120), png, None),
                    16,
                    "Barbel",
                    3,
                    False,
                    price,
                )

            svc._last_recognized = [recognized(b"png-one", 23)]
            svc._rebuild_rows()
            first = [dict(row) for row in svc._qml_rows]

            # Same fish/price, different live crop bytes (hover/compression noise).
            svc._last_recognized = [recognized(b"png-two", 23)]
            svc._rebuild_rows()
            self.assertEqual(emissions, [1])
            self.assertEqual(svc._qml_rows, first)

            # A real price change must still refresh the panel.
            svc._last_recognized = [recognized(b"png-two", 24)]
            svc._rebuild_rows()
            self.assertEqual(len(emissions), 2)
            self.assertNotEqual(svc._qml_rows, first)
        finally:
            svc.shutdown()

    def test_hud_rect_is_converted_from_physical_to_logical_pixels(self):
        physical = Rect(200, 300, 400, 200)
        self.assertEqual(physical_to_logical(physical, 1.0), physical)
        self.assertEqual(physical_to_logical(physical, 1.5), Rect(133, 200, 267, 133))
        self.assertEqual(physical_to_logical(physical, 2.0), Rect(100, 150, 200, 100))

    def test_offscreen_renderer_and_qml_hud_load_without_warnings(self):
        # Verify QPainter renderer produces a crisp non-empty ARGB32 image.
        normal = {f.id: f for f in _sample_catalog()}
        dummy_row = DetectedRow(Rect(0, 0, 400, 120), b"", None)
        hud_rows = build_hud_rows([RecognizedRow(dummy_row, 16, "Barbel", 3, False, 23)], normal, {}, "cs")
        img = render_hud_image(hud_rows, 400, 160, {"fish": "Ryba", "min": "Min", "score": "Výhodnost", "max": "Max"})
        self.assertEqual((img.width(), img.height()), (400, 160))
        self.assertFalse(img.isNull())

        # Verify main.qml + ShopHudWindow.qml + hudToggle load with zero engine.warnings.
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            market = Market(base / "fishao.sqlite3", base / "market.sqlite3")
            engine = QQmlApplicationEngine()
            warnings = []
            engine.warnings.connect(warnings.extend)
            engine.rootContext().setContextProperty("market", market)
            qml_path = Path(__file__).resolve().parents[1] / "fishao_market" / "ui" / "qml" / "main.qml"
            engine.load(QUrl.fromLocalFile(str(qml_path)))
            try:
                self.assertTrue(engine.rootObjects())
                self.assertEqual(warnings, [])
                root = engine.rootObjects()[0]
                self.assertIsNotNone(root.findChild(QObject, "hudToggle"))
                self.assertIsNotNone(root.findChild(QObject, "shopHudWindow"))
            finally:
                engine.deleteLater()
                self.app.sendPostedEvents(engine, QEvent.Type.DeferredDelete)
                market.shutdown()
                self.app.processEvents()

    def test_qml_passes_hud_window_object_to_native_attach(self):
        # Regression: QML has no winId property, so passing hudWindow.winId was
        # undefined and the Windows anti-capture affinity was never applied.
        from PySide6.QtCore import Property, Slot
        from PySide6.QtGui import QWindow
        from PySide6.QtQml import QQmlComponent, QQmlEngine

        class FakeHud(QObject):
            def __init__(self):
                super().__init__()
                self.windows = []

            enabled = Property(bool, lambda self: True, constant=True)
            shopOpen = Property(bool, lambda self: True, constant=True)
            useQmlWindow = Property(bool, lambda self: True, constant=True)
            hudX = Property(int, lambda self: 0, constant=True)
            hudY = Property(int, lambda self: 0, constant=True)
            hudWidth = Property(int, lambda self: 400, constant=True)
            hudHeight = Property(int, lambda self: 200, constant=True)
            rows = Property("QVariantList", lambda self: [], constant=True)
            headers = Property(
                "QVariantMap",
                lambda self: {"fish": "Ryba", "min": "Min", "score": "Výhodnost", "max": "Max"},
                constant=True,
            )

            @Slot(QObject)
            def attachNativeWindow(self, window):
                self.windows.append(window)

        class FakeMarket(QObject):
            def __init__(self):
                super().__init__()
                self._hud = FakeHud()

            shopHud = Property(QObject, lambda self: self._hud, constant=True)
            words = Property(
                "QVariantMap",
                lambda self: {
                    "hud_title": "HUD",
                    "hud_col_fish": "Ryba",
                    "hud_col_min": "Min",
                    "hud_col_score": "Výhodnost",
                    "hud_col_max": "Max",
                },
                constant=True,
            )

        market = FakeMarket()
        engine = QQmlEngine()
        qml_path = Path(__file__).resolve().parents[1] / "fishao_market" / "ui" / "qml" / "ShopHudWindow.qml"
        component = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
        hud_window = component.createWithInitialProperties({"market": market})
        try:
            self.assertIsNotNone(hud_window)
            self.app.processEvents()
            self.assertEqual(len(market._hud.windows), 1)
            self.assertIsInstance(market._hud.windows[0], QWindow)
            self.assertTrue(int(market._hud.windows[0].winId()))
        finally:
            if hud_window is not None:
                hud_window.deleteLater()
                self.app.sendPostedEvents(hud_window, QEvent.Type.DeferredDelete)
            engine.deleteLater()
            self.app.processEvents()


class WaylandPortalAppIdTests(unittest.TestCase):
    def test_ensure_portal_desktop_entry_creates_once_and_preserves_existing(self):
        from fishao_market.shop.platform.hotkey import ensure_portal_desktop_entry

        with tempfile.TemporaryDirectory() as tmp:
            user_apps = Path(tmp) / "user_apps"
            sys_apps = Path(tmp) / "sys_apps"
            created = ensure_portal_desktop_entry(
                "net.fishao.Market",
                search_dirs=[user_apps, sys_apps],
                executable="/opt/Fishao Market/FishaoMarket",
            )
            self.assertEqual(created, user_apps / "net.fishao.Market.desktop")
            text = created.read_text(encoding="utf-8")
            self.assertIn("Type=Application", text)
            self.assertIn("NoDisplay=true", text)
            self.assertIn('Exec="/opt/Fishao Market/FishaoMarket"', text)

            # Existing desktop entry must not be overwritten.
            created.write_text("[Desktop Entry]\nName=Custom\n", encoding="utf-8")
            reused = ensure_portal_desktop_entry(
                "net.fishao.Market",
                search_dirs=[user_apps, sys_apps],
                executable="/other/path",
            )
            self.assertEqual(reused, created)
            self.assertEqual(created.read_text(encoding="utf-8"), "[Desktop Entry]\nName=Custom\n")

    def test_bound_shortcut_trigger_extraction(self):
        from fishao_market.shop.platform.hotkey import _bound_shortcut_trigger

        empty = {"shortcuts": ("a(sa{sv})", [])}
        self.assertIsNone(_bound_shortcut_trigger(empty, "toggle-hud"))

        unbound = {"shortcuts": ("a(sa{sv})", [("toggle-hud", {"trigger_description": ("s", "")})])}
        self.assertIsNone(_bound_shortcut_trigger(unbound, "toggle-hud"))

        bound = {
            "shortcuts": (
                "a(sa{sv})",
                [("toggle-hud", {"trigger_description": ("s", "Ctrl+Alt+H")})],
            )
        }
        self.assertEqual(_bound_shortcut_trigger(bound, "toggle-hud"), "Ctrl+Alt+H")

    def test_wayland_hotkey_always_binds_shortcuts_and_delivers_activated(self):
        import sys
        import types
        from unittest import mock

        from fishao_market.shop.platform import hotkey

        calls = []
        fired = []
        session_path = "/org/freedesktop/portal/desktop/session/1_1/s_test"

        class FakeHeader:
            def __init__(self, msg_type, fields):
                self.message_type = msg_type
                self.fields = fields

        class FakeMsg:
            def __init__(self, msg_type, fields, body):
                self.header = FakeHeader(msg_type, fields)
                self.body = body

        class FakeMessageType:
            method_return = "method_return"
            signal = "signal"

        class FakeMatchRule:
            def __init__(self, **kwargs):
                self.kwargs = kwargs

            def serialise(self):
                return ",".join(f"{k}={v}" for k, v in sorted(self.kwargs.items()))

        class FakeConn:
            unique_name = ":1.1"

            def __init__(self):
                self.closed = False
                self._delivered = False

            def send_and_get_reply(self, msg):
                return FakeMsg(FakeMessageType.method_return, {}, ())

            def send(self, msg):
                return None

            def receive(self, timeout=0.5):
                if not self._delivered:
                    self._delivered = True
                    return FakeMsg(
                        FakeMessageType.signal,
                        {2: "org.freedesktop.portal.GlobalShortcuts", 3: "Activated"},
                        (session_path, "toggle-hud", 0, {}),
                    )
                raise TimeoutError

            def close(self):
                self.closed = True

        fake_jeepney = types.ModuleType("jeepney")
        fake_jeepney.DBusAddress = lambda *a, **kw: (a, kw)
        fake_jeepney.MatchRule = FakeMatchRule
        fake_jeepney.MessageType = FakeMessageType
        fake_jeepney.new_method_call = lambda *a, **kw: (a, kw)
        fake_io = types.ModuleType("jeepney.io")
        fake_blocking = types.ModuleType("jeepney.io.blocking")
        fake_blocking.open_dbus_connection = lambda **kw: FakeConn()

        backend = hotkey.WaylandHotkeyBackend()

        def fake_portal_request(conn, portal, dbus_daemon, method, signature, body, token, timeout=90.0):
            calls.append(method)
            if method == "CreateSession":
                return 0, {"session_handle": ("s", session_path)}
            if method == "BindShortcuts":
                return 0, {
                    "shortcuts": (
                        "a(sa{sv})",
                        [("toggle-hud", {"trigger_description": ("s", "Ctrl+Shift+H")})],
                    )
                }
            raise AssertionError(f"Unexpected portal method: {method}")

        def on_activated():
            fired.append(True)
            backend._stop.set()

        backend._callback = on_activated
        with (
            mock.patch.dict(
                sys.modules,
                {
                    "jeepney": fake_jeepney,
                    "jeepney.io": fake_io,
                    "jeepney.io.blocking": fake_blocking,
                },
            ),
            mock.patch.object(hotkey, "register_portal_app_id", return_value=True),
            mock.patch.object(backend, "_portal_request", side_effect=fake_portal_request),
        ):
            backend._run()

        self.assertEqual(calls, ["CreateSession", "BindShortcuts"])
        self.assertEqual(backend.text, "Ctrl+Shift+H")
        self.assertEqual(fired, [True])


if __name__ == "__main__":
    unittest.main()
