"""Offline unit tests for Fishmarket shop detection, OCR matching, HUD layout and OS adapters."""

import io
import os
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

from fishao_market.shop.analyzer import build_hud_rows
from fishao_market.shop.detector import (
    DetectedRow,
    Rect,
    ShopGeometry,
    detect_shop_geometry,
    frame_grid,
    geometry_still_valid,
    grids_similar,
    is_shop_title,
    list_content_hash,
    list_grid,
    segment_shop_rows,
    title_grid,
)
from fishao_market.shop.layout import (
    HUD_FRAME_BORDER,
    HUD_HEADER_HEIGHT,
    compute_hud_rect,
)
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
    HWND_TOPMOST,
    LOGPIXELSX,
    MDT_EFFECTIVE_DPI,
    MONITOR_DEFAULTTONEAREST,
    SWP_NOACTIVATE,
    SWP_NOMOVE,
    SWP_NOSIZE,
    WDA_EXCLUDEFROMCAPTURE,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    WS_EX_TOPMOST,
    WS_EX_TRANSPARENT,
    WindowsCaptureBackend,
    apply_click_through,
    assert_topmost_no_activate,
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


def _make_synthetic_shop_frame(
    width: int = 1920,
    height: int = 1080,
    shift_fish: int = 0,
    row_count: int = 7,
) -> np.ndarray:
    """Build a synthetic RGB frame matching the 7-row FISHAO Fishmarket dialog."""
    arr = np.full((height, width, 3), (18, 1, 1), dtype=np.uint8)

    # Outer wooden modal frame (~29% width, ~43% height, centered)
    fw = int(round(width * 0.29))
    fh = int(round(height * 0.43))
    fx0 = (width - fw) // 2
    fy0 = (height - fh) // 2
    fx1 = fx0 + fw
    fy1 = fy0 + fh

    # Room wall overhang behind the modal (~3% wider on left/right)
    wall_pad = max(10, int(round(width * 0.015)))
    wx0 = max(0, fx0 - wall_pad)
    wx1 = min(width, fx1 + wall_pad)
    wy0 = max(0, fy0 + int(fh * 0.08))
    wy1 = min(height, fy1 - int(fh * 0.04))
    arr[wy0:wy1, wx0:wx1] = (62, 74, 92)

    # Wooden frame + 2px dark brown outer trim
    arr[fy0:fy1, fx0:fx1] = (158, 92, 34)
    trim = 2
    arr[fy0:fy0 + trim, fx0:fx1] = (105, 50, 4)
    arr[fy1 - trim:fy1, fx0:fx1] = (105, 50, 4)
    arr[fy0:fy1, fx0:fx0 + trim] = (105, 50, 4)
    arr[fy0:fy1, fx1 - trim:fx1] = (105, 50, 4)

    # Top header inside wooden frame: red-and-white striped awning + centered wooden title plaque
    aw_y0 = fy0 + max(trim + 2, int(fh * 0.055))
    aw_y1 = fy0 + int(fh * 0.135)
    stripe_w = max(6, int(fw * 0.035))
    for idx, sx in enumerate(range(fx0 + trim + 2, fx1 - trim - 2, stripe_w)):
        sx_end = min(fx1 - trim - 2, sx + stripe_w)
        color = (205, 45, 35) if idx % 2 == 0 else (245, 240, 232)
        arr[aw_y0:aw_y1, sx:sx_end] = color

    plaque_x0 = fx0 + int(fw * 0.22)
    plaque_x1 = fx1 - int(fw * 0.22)
    plaque_y0 = fy0 + trim + 2
    plaque_y1 = fy0 + int(fh * 0.11)
    arr[plaque_y0:plaque_y1, plaque_x0:plaque_x1] = (158, 92, 34)
    arr[plaque_y0:plaque_y0 + 1, plaque_x0:plaque_x1] = (105, 50, 4)
    arr[plaque_y1 - 1:plaque_y1, plaque_x0:plaque_x1] = (105, 50, 4)
    ty0 = plaque_y0 + max(2, int((plaque_y1 - plaque_y0) * 0.28))
    ty1 = plaque_y1 - max(2, int((plaque_y1 - plaque_y0) * 0.25))
    for tx in range(plaque_x0 + 10, plaque_x1 - 10, 6):
        arr[ty0:ty1, tx:min(plaque_x1 - 10, tx + 3)] = (250, 248, 240)

    # Inner dark-brown list container border enclosing list_box (~87% width, ~75% height)
    lw = int(round(fw * 0.87))
    lh = int(round(fh * 0.75))
    lx0 = fx0 + max(trim + 4, int(fw * 0.035))
    lx1 = lx0 + lw
    ly0 = fy0 + int(fh * 0.185)
    ly1 = ly0 + lh

    inner_border = 2
    arr[
        ly0 - inner_border:ly1 + inner_border,
        lx0 - inner_border:lx1 + inner_border,
    ] = (102, 46, 0)
    arr[ly0:ly1, lx0:lx1] = (248, 241, 224)

    # Scrollbar track to the right of list_box
    sb_x0 = lx1 + inner_border + 3
    sb_x1 = min(fx1 - trim - 3, sb_x0 + max(8, int(fw * 0.03)))
    if sb_x1 > sb_x0:
        arr[ly0:ly1, sb_x0:sb_x1] = (198, 168, 118)
        thumb_h = max(16, int(lh * 0.28))
        arr[ly0 + 4:min(ly1 - 4, ly0 + 4 + thumb_h), sb_x0 + 1:sb_x1 - 1] = (135, 80, 28)

    # Render up to 7 horizontal fish cards of uniform height lh / 7
    visible_rows = max(0, min(7, int(row_count)))
    row_h_f = lh / 7.0
    for i in range(visible_rows):
        ry0 = ly0 + int(round(i * row_h_f))
        ry1 = ly0 + int(round((i + 1) * row_h_f))
        if i > 0:
            arr[max(ly0, ry0 - 1):min(ly1, ry0 + 1), lx0:lx1] = (115, 54, 0)
        card_top = ry0 + (1 if i > 0 else 0)
        card_bot = ry1 - (1 if i < visible_rows - 1 or visible_rows < 7 else 0)
        card_h = max(6, card_bot - card_top)

        # Left 0%..22%: warm light-yellow fish icon zone with fish silhouette
        icon_x1 = lx0 + int(lw * 0.22)
        arr[card_top:card_bot, lx0:icon_x1] = (252, 231, 172)
        fish_y0 = card_top + max(2, int(card_h * 0.22))
        fish_y1 = card_bot - max(2, int(card_h * 0.22))
        fish_w = max(8, int(lw * 0.10))
        fish_x0 = max(lx0 + 3, min(icon_x1 - fish_w - 3, lx0 + int(lw * 0.04) + shift_fish))
        fish_x1 = fish_x0 + fish_w
        if fish_y1 > fish_y0 and fish_x1 > fish_x0:
            arr[fish_y0:fish_y1, fish_x0:fish_x1] = (80 + i * 16, 112, 148)

        # Lower-middle 39%..41% width, 55%..85% row height: green banknote icon
        bn_y0 = card_top + int(card_h * 0.55)
        bn_y1 = min(card_bot - 1, card_top + int(card_h * 0.85))
        bn_x0 = lx0 + int(lw * 0.39)
        bn_x1 = lx0 + max(int(lw * 0.39) + 4, int(lw * 0.41))
        if bn_y1 > bn_y0 and bn_x1 > bn_x0:
            arr[bn_y0:bn_y1, bn_x0:bn_x1] = (65, 165, 72)

        # Middle-right 60%..74%: orange [-] and [+] buttons
        btn_y0 = card_top + int(card_h * 0.50)
        btn_y1 = min(card_bot - 1, card_top + int(card_h * 0.86))
        minus_x0, minus_x1 = lx0 + int(lw * 0.60), lx0 + int(lw * 0.66)
        plus_x0, plus_x1 = lx0 + int(lw * 0.68), lx0 + int(lw * 0.74)
        if btn_y1 > btn_y0:
            arr[btn_y0:btn_y1, minus_x0:minus_x1] = (240, 155, 35)
            arr[btn_y0:btn_y1, plus_x0:plus_x1] = (240, 155, 35)

        # Far right 88%..98%: blue PRODAT button
        sell_x0 = lx0 + int(lw * 0.88)
        sell_x1 = lx0 + int(lw * 0.98)
        if btn_y1 > btn_y0 and sell_x1 > sell_x0:
            arr[btn_y0:btn_y1, sell_x0:sell_x1] = (65, 165, 215)

    if 0 < visible_rows < 7:
        last_div_y = ly0 + int(round(visible_rows * row_h_f))
        arr[max(ly0, last_div_y - 1):min(ly1, last_div_y + 1), lx0:lx1] = (115, 54, 0)

    return arr


def _sample_catalog() -> list[Fish]:
    return [
        Fish(16, "Parma obecná", "Barbel", (22, 54), (22, 54), 44.0, 11, "2026-11-26", None, 48, None),
        Fish(17, "Hořavka duhová", "Bitterling", (8, 20), (8, 20), 14.5, 12, "2026-11-26", None, 20, None),
        Fish(64, "Cejn velký", "Bream", (8, 22), (9, 21), 15.0, 8, "2026-11-26", None, 17, None),
        Fish(85, "Pomec modročelý", "Queen Angelfish", (18, 45), (19, 44), 32.0, 10, "2026-11-26", None, 35, None),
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
        for w, h in ((1920, 1080), (1280, 720), (2560, 1440)):
            frame = _make_synthetic_shop_frame(w, h)
            geom = detect_shop_geometry(frame)
            self.assertIsNotNone(geom, f"Failed to detect shop at {w}x{h}")
            assert geom is not None
            self.assertGreater(geom.frame.width, w * 0.25)
            self.assertGreater(geom.frame.height, h * 0.35)
            self.assertGreater(geom.list_box.width, w * 0.20)
            self.assertGreater(geom.list_box.height, h * 0.28)

        dark_gameplay = np.full((1080, 1920, 3), (30, 60, 80), dtype=np.uint8)
        self.assertIsNone(detect_shop_geometry(dark_gameplay))

    def test_title_matching_new_shop(self):
        self.assertTrue(is_shop_title("NAŠE DNEŠNÍ CENY"))
        self.assertTrue(is_shop_title("OUR TODAY'S PRICES"))
        self.assertTrue(is_shop_title("OUR DAILY PRICES"))
        self.assertFalse(is_shop_title("JOHN'S BIDS FOR TODAY!"))
        self.assertFalse(is_shop_title("World Map"))
        self.assertFalse(is_shop_title(""))

    def test_row_segmentation_and_hash_change_detection(self):
        frame_a = _make_synthetic_shop_frame(1920, 1080, shift_fish=0)
        frame_b = _make_synthetic_shop_frame(1920, 1080, shift_fish=25)
        geom = detect_shop_geometry(frame_a)
        assert geom is not None

        rows = segment_shop_rows(frame_a, geom)
        self.assertEqual(len(rows), 7)
        for row in rows:
            self.assertIsNotNone(row.price_box)
            assert row.price_box is not None
            self.assertLess(row.price_box.right, geom.list_box.width * 0.65)
            self.assertGreater(len(row.fish_png), 50)

        self.assertEqual(list_content_hash(frame_a, geom), list_content_hash(frame_a.copy(), geom))
        self.assertNotEqual(list_content_hash(frame_a, geom), list_content_hash(frame_b, geom))

        frame_3 = _make_synthetic_shop_frame(1920, 1080, row_count=3)
        geom_3 = detect_shop_geometry(frame_3)
        assert geom_3 is not None
        rows_3 = segment_shop_rows(frame_3, geom_3)
        self.assertEqual(len(rows_3), 3)

    def test_cached_geometry_survives_hud_overlay_next_to_shop(self):
        for w, h in ((1920, 1080), (1280, 720)):
            frame = _make_synthetic_shop_frame(w, h, row_count=7)
            geom = detect_shop_geometry(frame)
            assert geom is not None
            hud = compute_hud_rect(0, 0, geom, row_count=7)

            # Simulate the HUD itself: full scan becomes ambiguous, but the
            # shop's own cream list and title are untouched.
            frame[hud.y:hud.bottom, hud.x:hud.right] = (158, 92, 34)
            frame[hud.y + 6:hud.bottom - 6, hud.x + 6:hud.right - 6] = (248, 241, 224)

            self.assertTrue(geometry_still_valid(frame, geom), f"valid geometry lost at {w}x{h}")

            dark = np.full((h, w, 3), (25, 10, 6), dtype=np.uint8)
            self.assertFalse(geometry_still_valid(dark, geom))

    def test_hud_rect_flush_right_and_row_aligned_across_resolutions_and_dpi(self):
        resolutions = (
            (1280, 720),
            (1366, 768),
            (1600, 900),
            (1920, 1080),
            (2560, 1440),
            (3440, 1440),
            (3840, 2160),
        )
        origins = ((0, 0), (-1920, 120))
        dprs = (1.0, 1.25, 1.5, 2.0)

        for w, h in resolutions:
            frame = _make_synthetic_shop_frame(w, h, row_count=7)
            geom = detect_shop_geometry(frame)
            self.assertIsNotNone(geom, f"Failed to detect shop at {w}x{h}")
            assert geom is not None

            for dpr in dprs:
                scale = max(1.0, float(dpr))
                border_px = round(HUD_FRAME_BORDER * scale)
                header_px = round(HUD_HEADER_HEIGHT * scale)
                right_safe = int(w * 0.942)
                min_safe_w = round(220 * scale)

                for origin_x, origin_y in origins:
                    rect_7 = compute_hud_rect(origin_x, origin_y, geom, row_count=7, dpr=dpr)
                    rect_3 = compute_hud_rect(origin_x, origin_y, geom, row_count=3, dpr=dpr)
                    ctx = f"{w}x{h} dpr={dpr} origin=({origin_x}, {origin_y})"

                    # Flush 0 px gap attachment to outer shop frame edge
                    self.assertEqual(rect_7.x, origin_x + geom.frame.right, ctx)
                    self.assertEqual(rect_3.x, origin_x + geom.frame.right, ctx)

                    # Row 1 top aligns with origin_y + geom.list_box.y
                    self.assertEqual(rect_7.y + border_px + header_px, origin_y + geom.list_box.y, ctx)
                    self.assertEqual(rect_3.y, rect_7.y, ctx)

                    # 7-row body bottom aligns with list_box.bottom; 3-row body is 3/7 of list height
                    self.assertEqual(rect_7.bottom - border_px, origin_y + geom.list_box.bottom, ctx)
                    body_3_px = rect_3.height - border_px * 2 - header_px
                    self.assertEqual(body_3_px, round(geom.list_box.height * 3 / 7.0), ctx)
                    self.assertGreater(rect_7.height, rect_3.height, ctx)

                    # Stays left of right-side game HUD icons when available space permits
                    if right_safe - geom.frame.right >= min_safe_w:
                        self.assertLessEqual(rect_7.right, origin_x + right_safe, ctx)
                        self.assertLessEqual(rect_3.right, origin_x + right_safe, ctx)

        # At standard 1080p 1x DPI the panel remains more compact than the shop dialog
        rect_1080 = compute_hud_rect(0, 0, detect_shop_geometry(_make_synthetic_shop_frame(1920, 1080)), 7, dpr=1.0)
        geom_1080 = detect_shop_geometry(_make_synthetic_shop_frame(1920, 1080))
        assert geom_1080 is not None
        self.assertLess(rect_1080.width, geom_1080.frame.width)
        self.assertLess(rect_1080.height, geom_1080.frame.height)

    def test_hud_rect_overlay_styles_align_across_resolutions_and_dpi(self):
        styles = ("inline_pills", "corner_gauge", "floating_tabs", "side_panel")
        for w, h in ((1280, 720), (1920, 1080), (2560, 1440), (3840, 2160)):
            frame = _make_synthetic_shop_frame(w, h, row_count=7)
            geom = detect_shop_geometry(frame)
            self.assertIsNotNone(geom, f"Failed to detect shop at {w}x{h}")
            assert geom is not None
            for dpr in (1.0, 1.5, 2.0):
                scale = max(1.0, float(dpr))
                border_px = round(HUD_FRAME_BORDER * scale)
                header_px = round(HUD_HEADER_HEIGHT * scale)
                for origin_x, origin_y in ((0, 0), (-1920, 120)):
                    for style in styles:
                        for row_count in (7, 3):
                            rect = compute_hud_rect(
                                origin_x, origin_y, geom, row_count, dpr=dpr, style=style
                            )
                            ctx = f"{w}x{h} dpr={dpr} origin=({origin_x}, {origin_y}) style={style} rows={row_count}"
                            body = (
                                geom.list_box.height
                                if row_count == 7
                                else round(geom.list_box.height * row_count / 7.0)
                            )
                            if style in ("inline_pills", "corner_gauge"):
                                self.assertEqual(rect.x, origin_x + geom.list_box.x, ctx)
                                self.assertEqual(rect.y, origin_y + geom.list_box.y, ctx)
                                self.assertEqual(rect.width, geom.list_box.width, ctx)
                                self.assertEqual(rect.height, max(24, body), ctx)
                            elif style == "floating_tabs":
                                self.assertEqual(rect.x, origin_x + geom.frame.right, ctx)
                                self.assertEqual(rect.y, origin_y + geom.list_box.y, ctx)
                                self.assertEqual(rect.height, max(24, body), ctx)
                                self.assertGreater(rect.width, 0, ctx)
                                if int(geom.frame_width * 0.942) - geom.frame.right >= round(100 * scale):
                                    self.assertLessEqual(
                                        rect.right, origin_x + int(geom.frame_width * 0.942), ctx
                                    )
                            else:  # side_panel keeps its exact legacy geometry
                                self.assertEqual(rect.x, origin_x + geom.frame.right, ctx)
                                self.assertEqual(
                                    rect.y + border_px + header_px,
                                    origin_y + geom.list_box.y,
                                    ctx,
                                )
                                self.assertEqual(rect.height, body + border_px * 2 + header_px, ctx)
                                if int(geom.frame_width * 0.942) - geom.frame.right >= round(220 * scale):
                                    self.assertLessEqual(
                                        rect.right, origin_x + int(geom.frame_width * 0.942), ctx
                                    )
            # Unknown styles fall back to the side_panel geometry.
            self.assertEqual(
                compute_hud_rect(0, 0, geom, 7, style="bogus"),
                compute_hud_rect(0, 0, geom, 7, style="side_panel"),
            )

    def test_grid_frame_diff_helpers(self):
        shop_a = _make_synthetic_shop_frame(1920, 1080, shift_fish=0)
        shop_b = _make_synthetic_shop_frame(1920, 1080, shift_fish=25)
        dark_frame = np.full((1080, 1920, 3), (20, 20, 20), dtype=np.uint8)
        small_frame = _make_synthetic_shop_frame(1280, 720, shift_fish=0)

        geom = detect_shop_geometry(shop_a)
        assert geom is not None

        # frame_grid
        fg_a1 = frame_grid(shop_a)
        fg_a2 = frame_grid(shop_a.copy())
        fg_dark = frame_grid(dark_frame)
        fg_small = frame_grid(small_frame)
        self.assertTrue(grids_similar(fg_a1, fg_a2))
        self.assertFalse(grids_similar(fg_a1, fg_dark))
        self.assertFalse(grids_similar(fg_a1, fg_small))

        # list_grid: identical -> True, shifted fish -> False
        lg_a1 = list_grid(shop_a, geom)
        lg_a2 = list_grid(shop_a.copy(), geom)
        lg_b = list_grid(shop_b, geom)
        self.assertTrue(grids_similar(lg_a1, lg_a2))
        self.assertFalse(grids_similar(lg_a1, lg_b))

        # list_grid ignores changes strictly on the right side (x >= 0.65 * list_box.width)
        hover_right = shop_a.copy()
        lb = geom.list_box
        hover_x0 = lb.x + int(lb.width * 0.65)
        hover_right[lb.y:lb.bottom, hover_x0:lb.right] = (255, 255, 180)
        lg_hover = list_grid(hover_right, geom)
        self.assertTrue(np.array_equal(lg_a1, lg_hover))
        self.assertTrue(grids_similar(lg_a1, lg_hover))

        # list_grid detects changes in the left/center fish icon/name/unit-price area
        changed_left = shop_a.copy()
        left_x1 = lb.x + int(lb.width * 0.50)
        changed_left[lb.y + 10:lb.y + 80, lb.x + 10:left_x1] = (25, 25, 25)
        self.assertFalse(grids_similar(lg_a1, list_grid(changed_left, geom)))

        # title_grid: identical -> True, changed title -> False
        tg_a1 = title_grid(shop_a, geom)
        tg_a2 = title_grid(shop_a.copy(), geom)
        changed_title = shop_a.copy()
        tb = geom.title_box
        changed_title[tb.y:tb.bottom, tb.x:tb.right] = (15, 35, 70)
        self.assertTrue(grids_similar(tg_a1, tg_a2))
        self.assertFalse(grids_similar(tg_a1, title_grid(changed_title, geom)))

        # grids_similar edge cases: None, mismatched shape, empty
        empty = np.zeros((0, 0, 3), dtype=np.uint8)
        self.assertFalse(grids_similar(None, fg_a1))
        self.assertFalse(grids_similar(fg_a1, None))
        self.assertFalse(grids_similar(None, None))
        self.assertFalse(grids_similar(fg_a1, lg_a1))
        self.assertFalse(grids_similar(empty, empty))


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
        self.assertEqual(matcher.match("Parmaobecna"), 16)
        self.assertEqual(matcher.match("Pomecmodrocely"), 85)
        self.assertEqual(matcher.match("Ceinvelky"), 64)
        self.assertEqual(matcher.match("Bitter1ing"), 17)
        self.assertEqual(matcher.match("Blackfin Dartflsh"), 1116)
        self.assertEqual(matcher.match("Hlavacovec Cernoplouty"), 1116)
        self.assertIsNone(matcher.match("Completely Unknown Fish"))

    def test_extract_rows_and_build_hud_valuation(self):
        frame = _make_synthetic_shop_frame(1920, 1080)
        geom = detect_shop_geometry(frame)
        assert geom is not None
        rows = segment_shop_rows(frame, geom)
        self.assertEqual(len(rows), 7)

        # Fake OCR boxes aligned with each segmented row, plus right-side total-price decoys.
        ocr_boxes = []
        sample = [("Barbel (5)", "28", "140"), ("Bitterling (7)", "19", "133"), ("Blackfin Dartfish (2)", "13", "26")]
        for row, (label, unit_str, total_str) in zip(rows, sample):
            rr = row.row_rect
            pb = row.price_box
            assert pb is not None
            ocr_boxes.append(
                OcrBox(
                    int(rr.width * 0.25),
                    rr.y + 4,
                    int(rr.width * 0.55),
                    rr.y + max(10, int(rr.height * 0.50)),
                    label,
                    0.92,
                )
            )
            ocr_boxes.append(
                OcrBox(pb.x + 2, pb.y + 2, pb.right - 10, pb.bottom - 2, unit_str, 0.85)
            )
            # Decoy total price on the right side (next to PRODAT) must be ignored.
            ocr_boxes.append(
                OcrBox(
                    int(rr.width * 0.78),
                    pb.y + 2,
                    int(rr.width * 0.85),
                    pb.bottom - 2,
                    total_str,
                    0.99,
                )
            )

        ocr = FakeOcrEngine([ocr_boxes])
        catalog = _sample_catalog()
        matcher = FishMatcher(catalog)
        recognized = extract_rows_with_ocr(frame, geom, rows, ocr, matcher)
        self.assertEqual([(r.fish_id, r.count, r.live_price) for r in recognized], [(16, 5, 28), (17, 7, 19), (1116, 2, 13)])

        normal = {f.id: f for f in catalog}
        hud_cs = build_hud_rows(recognized, normal, {}, "cs")
        self.assertEqual(hud_cs[0].display_name, "Parma obecná")
        self.assertEqual(hud_cs[0].min_text, "22 FB")
        self.assertEqual(hud_cs[0].max_text, "54 FB")
        self.assertEqual(hud_cs[0].score_text, "51,9 %")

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

    def test_batched_read_lines_fast_path(self):
        class BatchedFakeOcrEngine:
            def __init__(self, texts: list[str]):
                self._texts = texts
                self.batched_calls = 0
                self.batch_sizes: list[int] = []
                self.read_calls = 0

            def read(self, rgb) -> list[OcrBox]:
                self.read_calls += 1
                return []

            def read_lines(self, images: list) -> list[str]:
                self.batched_calls += 1
                self.batch_sizes.append(len(images))
                return list(self._texts)

        frame = _make_synthetic_shop_frame(1920, 1080)
        geom = detect_shop_geometry(frame)
        assert geom is not None
        rows = segment_shop_rows(frame, geom)
        self.assertEqual(len(rows), 7)

        names = [
            "Queen Angelfish (2)",
            "Barbel (5)",
            "Bitterling (4)",
            "Bream (1)",
            "Blackfin Dartfish (3)",
            "Blackfin Pearlfish (6)",
            "Shiny Barbel (1)",
        ]
        prices = ["39", "28", "19", "16", "14", "18", "45"]
        ocr = BatchedFakeOcrEngine(names + prices)
        recognized = extract_rows_with_ocr(frame, geom, rows, ocr, FishMatcher(_sample_catalog()))

        self.assertEqual(ocr.batched_calls, 1)
        self.assertEqual(ocr.batch_sizes, [14])
        self.assertEqual(ocr.read_calls, 0)
        self.assertEqual(
            [(r.fish_id, r.count, r.shiny, r.live_price) for r in recognized],
            [
                (85, 2, False, 39),
                (16, 5, False, 28),
                (17, 4, False, 19),
                (64, 1, False, 16),
                (1116, 3, False, 14),
                (70, 6, False, 18),
                (16, 1, True, 45),
            ],
        )

    def test_single_digit_price_uses_recognition_only_fallback(self):
        frame = _make_synthetic_shop_frame(1920, 1080)
        geom = detect_shop_geometry(frame)
        assert geom is not None
        rows = segment_shop_rows(frame, geom)
        # Simulate detector returning fish name but skipping the single-digit unit price.
        rr = rows[0].row_rect
        ocr = FakeOcrEngine(
            responses=[[
                OcrBox(
                    int(rr.width * 0.25),
                    rr.y + 4,
                    int(rr.width * 0.55),
                    rr.y + max(10, int(rr.height * 0.50)),
                    "Bitterling (8)",
                    0.92,
                )
            ]],
            line_responses=["5"],
        )
        recognized = extract_rows_with_ocr(frame, geom, rows[:1], ocr, FishMatcher(_sample_catalog()))
        self.assertEqual(len(recognized), 1)
        self.assertEqual(recognized[0].fish_id, 17)
        self.assertEqual(recognized[0].live_price, 5)
        self.assertEqual(ocr.line_calls, 1)


class PlatformAdapterTests(unittest.TestCase):
    @staticmethod
    def _mock_window_geometry(fake_u32, *, x: int = 100, y: int = 50, width: int = 1920, height: int = 1080):
        def fake_get_client_rect(_hwnd, rect_ptr):
            rect = rect_ptr._obj
            rect.left, rect.top, rect.right, rect.bottom = 0, 0, width, height
            return 1

        def fake_client_to_screen(_hwnd, pt_ptr):
            pt = pt_ptr._obj
            pt.x, pt.y = x, y
            return 1

        fake_u32.GetClientRect.side_effect = fake_get_client_rect
        fake_u32.ClientToScreen.side_effect = fake_client_to_screen

    def test_windows_find_window_click_through_and_capture_mocked(self):
        fake_u32 = MagicMock()
        fake_u32.FindWindowW.return_value = 4242
        fake_u32.IsWindowVisible.return_value = 1
        fake_u32.IsIconic.return_value = 0
        fake_u32.GetForegroundWindow.return_value = 4242
        fake_u32.GetWindowLongPtrW.return_value = 0x100
        self._mock_window_geometry(fake_u32, x=100, y=50, width=1920, height=1080)

        hwnd, info = find_game_window(user32=fake_u32)
        self.assertEqual(hwnd, 4242)
        self.assertTrue(info.running and info.visible and info.focused)
        self.assertEqual((info.x, info.y, info.width, info.height), (100, 50, 1920, 1080))

        self.assertTrue(apply_click_through(9999, user32=fake_u32))
        expected_style = 0x100 | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        self.assertFalse(expected_style & WS_EX_LAYERED)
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
        # Never touch the real shcore/gdi32 DLLs with a fake HWND: doing that
        # recurses inside ctypes/MagicMock and overflows the stack on Windows.
        with patch("fishao_market.shop.platform.windows.window_dpi_scale", return_value=1.0):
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
        # Force the shcore fallback instead of loading the real DLL with a fake
        # HWND (which crashes the interpreter on Windows).
        failing_shcore = MagicMock()
        failing_shcore.GetDpiForMonitor.return_value = -1
        self.assertAlmostEqual(window_dpi_scale(4242, user32=fake_u32, shcore=failing_shcore), 1.5)

        # Unsupported/mocked APIs must never raise and fall back to 100 %.
        broken = MagicMock()
        broken.GetDpiForWindow.side_effect = OSError("no dpi")
        broken.GetDC.return_value = 0
        self.assertEqual(window_dpi_scale(4242, user32=broken, shcore=failing_shcore), 1.0)

        fake_u32.SetWindowDisplayAffinity.return_value = 1
        self.assertTrue(exclude_from_capture(4242, user32=fake_u32))
        fake_u32.SetWindowDisplayAffinity.assert_called_once_with(4242, WDA_EXCLUDEFROMCAPTURE)

    def test_windows_dpi_scale_prefers_effective_monitor_dpi_over_window_dpi(self):
        fake_u32 = MagicMock()
        fake_u32.MonitorFromWindow.return_value = 777
        fake_u32.GetDpiForWindow.return_value = 96  # DPI-unaware client reports 96

        fake_shcore = MagicMock()

        def fake_get_dpi_for_monitor(_hmon, _dpi_type, dpi_x_ptr, dpi_y_ptr):
            dpi_x_ptr._obj.value = 144
            dpi_y_ptr._obj.value = 144
            return 0

        fake_shcore.GetDpiForMonitor.side_effect = fake_get_dpi_for_monitor

        self.assertAlmostEqual(window_dpi_scale(4242, user32=fake_u32, shcore=fake_shcore), 1.5)
        fake_u32.MonitorFromWindow.assert_called_once_with(4242, MONITOR_DEFAULTTONEAREST)
        fake_shcore.GetDpiForMonitor.assert_called_once()
        call_args = fake_shcore.GetDpiForMonitor.call_args.args
        self.assertEqual(call_args[:2], (777, MDT_EFFECTIVE_DPI))
        fake_u32.GetDpiForWindow.assert_not_called()

    def test_windows_dpi_scale_fallbacks_to_window_dpi_and_gdi_dc(self):
        # Fallback to GetDpiForWindow when shcore is unavailable or fails.
        fake_u32 = MagicMock()
        fake_u32.MonitorFromWindow.return_value = 777
        fake_u32.GetDpiForWindow.return_value = 144

        failing_shcore = MagicMock()
        failing_shcore.GetDpiForMonitor.return_value = -1
        self.assertAlmostEqual(window_dpi_scale(4242, user32=fake_u32, shcore=failing_shcore), 1.5)
        raising_shcore = MagicMock()
        raising_shcore.GetDpiForMonitor.side_effect = OSError("shcore unavailable")
        self.assertAlmostEqual(window_dpi_scale(4242, user32=fake_u32, shcore=raising_shcore), 1.5)

        # Fallback to GetDC/GetDeviceCaps/ReleaseDC when both shcore and GetDpiForWindow fail.
        legacy_u32 = MagicMock()
        legacy_u32.GetDpiForWindow.side_effect = OSError("GetDpiForWindow unavailable")
        legacy_u32.GetDC.return_value = 555
        fake_gdi32 = MagicMock()
        fake_gdi32.GetDeviceCaps.return_value = 192

        self.assertAlmostEqual(window_dpi_scale(4242, user32=legacy_u32, gdi32=fake_gdi32, shcore=failing_shcore), 2.0)
        legacy_u32.GetDC.assert_called_once_with(0)
        fake_gdi32.GetDeviceCaps.assert_called_once_with(555, LOGPIXELSX)
        legacy_u32.ReleaseDC.assert_called_once_with(0, 555)

    def test_windows_find_game_window_skips_hidden_and_non_game_windows(self):
        fake_u32 = MagicMock()
        # FindWindowW returns a hidden match that must be skipped.
        fake_u32.FindWindowW.return_value = 100
        windows = {
            100: (0, "FISHAO - Reborn"),
            201: (1, "FISHAO Wiki - Chrome"),
            202: (1, "FISHAO Discord"),
            300: (1, "FISHAO - Reborn"),
            400: (1, "FISHAO - Extra"),
        }
        fake_u32.IsWindowVisible.side_effect = lambda hwnd: windows[hwnd][0]
        fake_u32.IsIconic.return_value = 0
        fake_u32.GetForegroundWindow.return_value = 300
        fake_u32.GetWindowTextLengthW.side_effect = lambda hwnd: len(windows[hwnd][1])

        def fake_get_window_text(hwnd, buf, _max_len):
            title = windows[hwnd][1]
            buf.value = title
            return len(title)

        def fake_enum_windows(cb, lparam):
            for candidate in (100, 201, 202, 300, 400):
                if not cb(candidate, lparam):
                    break
            return 1

        def fake_get_monitor_info(_hmon, info_ptr):
            mon = info_ptr._obj
            mon.rcMonitor.left = 1920
            mon.rcMonitor.top = 0
            mon.rcMonitor.right = 5760
            mon.rcMonitor.bottom = 2160
            mon.szDevice = r"\\.\DISPLAY2"
            return 1

        fake_u32.GetWindowTextW.side_effect = fake_get_window_text
        fake_u32.EnumWindows.side_effect = fake_enum_windows
        self._mock_window_geometry(fake_u32, x=2020, y=50, width=1920, height=1080)
        fake_u32.MonitorFromWindow.return_value = 888
        fake_u32.GetMonitorInfoW.side_effect = fake_get_monitor_info

        hwnd, info = find_game_window(user32=fake_u32)
        self.assertEqual(hwnd, 300)
        self.assertTrue(info.running and info.visible and info.focused)
        self.assertEqual((info.x, info.y, info.width, info.height), (2020, 50, 1920, 1080))
        self.assertEqual(info.monitor_origin_x, 1920)
        self.assertEqual(info.monitor_origin_y, 0)
        self.assertEqual(info.monitor_name, r"\\.\DISPLAY2")
        visited = [call.args[0] for call in fake_u32.IsWindowVisible.call_args_list]
        self.assertNotIn(400, visited)

    def test_windows_find_game_window_returns_not_running_when_client_to_screen_fails(self):
        fake_u32 = MagicMock()
        fake_u32.FindWindowW.return_value = 4242
        fake_u32.IsWindowVisible.return_value = 1
        fake_u32.IsIconic.return_value = 0
        fake_u32.GetForegroundWindow.return_value = 4242
        self._mock_window_geometry(fake_u32, x=100, y=50, width=1920, height=1080)
        fake_u32.ClientToScreen.side_effect = None
        fake_u32.ClientToScreen.return_value = 0

        hwnd, info = find_game_window(user32=fake_u32)
        self.assertIsNone(hwnd)
        self.assertFalse(info.running)

    def test_windows_assert_topmost_no_activate(self):
        fake_u32 = MagicMock()
        fake_u32.SetWindowPos.return_value = 1

        self.assertTrue(assert_topmost_no_activate(9999, user32=fake_u32))
        fake_u32.SetWindowPos.assert_called_once()
        args = fake_u32.SetWindowPos.call_args.args
        self.assertEqual(args[0], 9999)
        self.assertIsInstance(args[1], wintypes.HWND)
        self.assertEqual(args[1].value, wintypes.HWND(HWND_TOPMOST).value)
        self.assertEqual(args[2:6], (0, 0, 0, 0))
        self.assertEqual(args[6], SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

        self.assertFalse(assert_topmost_no_activate(0, user32=fake_u32))
        fake_u32.SetWindowPos.assert_called_once()

        fake_u32.SetWindowPos.side_effect = OSError("SetWindowPos failed")
        self.assertFalse(assert_topmost_no_activate(9999, user32=fake_u32))

    def test_windows_capture_backend_defers_mss_close_to_owning_worker_thread(self):
        fake_u32 = MagicMock()
        fake_u32.FindWindowW.return_value = 4242
        fake_u32.IsWindowVisible.return_value = 1
        fake_u32.IsIconic.return_value = 0
        fake_u32.GetForegroundWindow.return_value = 4242
        self._mock_window_geometry(fake_u32, x=100, y=50, width=1920, height=1080)

        fake_shot = MagicMock()
        fake_shot.width, fake_shot.height = 4, 3
        fake_shot.bgra = np.zeros((3, 4, 4), dtype=np.uint8).tobytes()

        close_threads: list[int] = []
        fake_sct = MagicMock()
        fake_sct.grab.return_value = fake_shot
        fake_sct.close.side_effect = lambda: close_threads.append(threading.get_ident())

        backend = WindowsCaptureBackend(user32=fake_u32, mss_factory=lambda: fake_sct)
        backend.start()
        main_tid = threading.get_ident()

        with ThreadPoolExecutor(max_workers=1) as pool:
            worker_tid = pool.submit(threading.get_ident).result()
            self.assertNotEqual(worker_tid, main_tid)

            with patch("fishao_market.shop.platform.windows.window_dpi_scale", return_value=1.0):
                captured = pool.submit(backend.grab_frame).result()
            self.assertIsNotNone(captured)
            self.assertIs(backend._sct, fake_sct)
            self.assertEqual(backend._sct_thread_id, worker_tid)

            # Stopping from the main thread must defer closing mss to the owning worker thread.
            backend.stop()
            fake_sct.close.assert_not_called()
            self.assertTrue(backend._close_pending)
            self.assertIs(backend._sct, fake_sct)

            # Releasing on the worker thread closes the mss instance cleanly on the owning thread.
            pool.submit(backend.release_worker_resources).result()
            fake_sct.close.assert_called_once_with()
            self.assertEqual(close_threads, [worker_tid])
            self.assertIsNone(backend._sct)
            self.assertIsNone(backend._sct_thread_id)
            self.assertFalse(backend._close_pending)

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
        self.assertEqual(len(rows), 7)

        rr = rows[0].row_rect
        pb = rows[0].price_box
        assert pb is not None
        list_boxes = [
            OcrBox(
                int(rr.width * 0.25),
                rr.y + 4,
                int(rr.width * 0.55),
                rr.y + max(10, int(rr.height * 0.50)),
                "Barbel (3)",
                0.92,
            ),
            OcrBox(pb.x + 2, pb.y + 2, pb.right - 10, pb.bottom - 2, "23", 0.9),
        ]
        ocr = FakeOcrEngine([
            [OcrBox(10, 10, 200, 40, "NAŠE DNEŠNÍ CENY", 0.95)],  # title check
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

    @staticmethod
    def _make_shop_fixture(width: int = 1920, height: int = 1080):
        shop_frame = _make_synthetic_shop_frame(width, height)
        geom = detect_shop_geometry(shop_frame)
        assert geom is not None
        rows = segment_shop_rows(shop_frame, geom)
        rr = rows[0].row_rect
        pb = rows[0].price_box
        assert pb is not None
        list_boxes = [
            OcrBox(
                int(rr.width * 0.25),
                rr.y + 4,
                int(rr.width * 0.55),
                rr.y + max(10, int(rr.height * 0.50)),
                "Barbel (3)",
                0.92,
            ),
            OcrBox(pb.x + 2, pb.y + 2, pb.right - 10, pb.bottom - 2, "23", 0.9),
        ]
        ocr = FakeOcrEngine([
            [OcrBox(10, 10, 200, 40, "NAŠE DNEŠNÍ CENY", 0.95)],
            list_boxes,
        ])
        return shop_frame, geom, ocr, FishMatcher(_sample_catalog())

    def test_identical_frame_buffer_skips_all_detection_and_ocr(self):
        shop_frame, _geom, ocr, matcher = self._make_shop_fixture()
        dark_frame = np.full((1080, 1920, 3), (20, 20, 20), dtype=np.uint8)
        svc = ShopHudService(ocr_engine=ocr)
        try:
            with (
                patch("fishao_market.shop.service.detect_shop_geometry", wraps=detect_shop_geometry) as spy_detect,
                patch("fishao_market.shop.service.geometry_still_valid", wraps=geometry_still_valid) as spy_valid,
            ):
                # Closed state: first tick runs detect_shop_geometry; identical buffer skips everything.
                r1 = svc.process_frame(CapturedFrame(dark_frame), matcher)
                self.assertFalse(r1.shop_open)
                self.assertEqual(spy_detect.call_count, 1)

                r2 = svc.process_frame(CapturedFrame(dark_frame), matcher)
                self.assertFalse(r2.shop_open)
                self.assertTrue(r2.unchanged)
                self.assertTrue(r2.skipped_unchanged)
                self.assertEqual(spy_detect.call_count, 1)
                self.assertEqual(spy_valid.call_count, 0)
                self.assertEqual(ocr.calls, 0)

                # Open state: first tick opens shop; identical buffer skips all detection & OCR.
                r3 = svc.process_frame(CapturedFrame(shop_frame), matcher)
                self.assertTrue(r3.shop_open)
                self.assertEqual(spy_detect.call_count, 2)
                self.assertEqual(ocr.calls, 2)

                r4 = svc.process_frame(CapturedFrame(shop_frame), matcher)
                self.assertTrue(r4.shop_open)
                self.assertTrue(r4.unchanged)
                self.assertTrue(r4.skipped_unchanged)
                self.assertEqual(spy_detect.call_count, 2)
                self.assertEqual(spy_valid.call_count, 0)
                self.assertEqual(ocr.calls, 2)
                self.assertEqual(ocr.line_calls, 0)
        finally:
            svc.shutdown()

    def test_closed_state_identical_pixel_copy_skips_detector(self):
        dark_frame = np.full((1080, 1920, 3), (20, 20, 20), dtype=np.uint8)
        svc = ShopHudService(ocr_engine=FakeOcrEngine([]))
        matcher = FishMatcher(_sample_catalog())
        try:
            with patch("fishao_market.shop.service.detect_shop_geometry", wraps=detect_shop_geometry) as spy_detect:
                r1 = svc.process_frame(CapturedFrame(dark_frame), matcher)
                self.assertFalse(r1.shop_open)
                self.assertFalse(r1.skipped_unchanged)
                self.assertEqual(spy_detect.call_count, 1)

                r2 = svc.process_frame(CapturedFrame(dark_frame.copy()), matcher)
                self.assertFalse(r2.shop_open)
                self.assertTrue(r2.unchanged)
                self.assertTrue(r2.skipped_unchanged)
                self.assertEqual(spy_detect.call_count, 1)
        finally:
            svc.shutdown()

    def test_open_state_unchanged_and_right_side_hover_skip_segmentation_and_ocr(self):
        shop_frame, geom, ocr, matcher = self._make_shop_fixture()
        svc = ShopHudService(ocr_engine=ocr)
        try:
            with (
                patch("fishao_market.shop.service.geometry_still_valid", wraps=geometry_still_valid) as spy_valid,
                patch("fishao_market.shop.service.segment_shop_rows", wraps=segment_shop_rows) as spy_segment,
            ):
                r1 = svc.process_frame(CapturedFrame(shop_frame), matcher)
                self.assertTrue(r1.shop_open)
                self.assertEqual(spy_segment.call_count, 1)
                self.assertEqual(ocr.calls, 2)

                # Unchanged pixel copy -> skips geometry_still_valid, segment_shop_rows, and OCR.
                r2 = svc.process_frame(CapturedFrame(shop_frame.copy()), matcher)
                self.assertTrue(r2.shop_open)
                self.assertTrue(r2.unchanged)
                self.assertTrue(r2.skipped_unchanged)
                self.assertEqual(spy_valid.call_count, 0)
                self.assertEqual(spy_segment.call_count, 1)
                self.assertEqual(ocr.calls, 2)
                self.assertEqual(ocr.line_calls, 0)

                # Hover glow on right-side PRODAT button (x >= 0.70 * list_box.width) -> still skipped.
                hover_frame = shop_frame.copy()
                lb = geom.list_box
                hover_x0 = lb.x + int(lb.width * 0.70)
                hover_frame[lb.y:lb.bottom, hover_x0:lb.right] = (255, 255, 180)
                r3 = svc.process_frame(CapturedFrame(hover_frame), matcher)
                self.assertTrue(r3.shop_open)
                self.assertTrue(r3.unchanged)
                self.assertTrue(r3.skipped_unchanged)
                self.assertEqual(spy_valid.call_count, 0)
                self.assertEqual(spy_segment.call_count, 1)
                self.assertEqual(ocr.calls, 2)
                self.assertEqual(ocr.line_calls, 0)
        finally:
            svc.shutdown()

    def test_close_debounce_completes_on_repeated_closed_frames(self):
        dark_frame = np.full((1080, 1920, 3), (20, 20, 20), dtype=np.uint8)
        for copy_repeat in (False, True):
            shop_frame, _geom, ocr, matcher = self._make_shop_fixture()
            svc = ShopHudService(ocr_engine=ocr)
            try:
                opened = svc.process_frame(CapturedFrame(shop_frame), matcher)
                self.assertTrue(opened.shop_open)

                for idx in range(svc.CLOSE_DEBOUNCE):
                    frame_rgb = dark_frame.copy() if (copy_repeat and idx > 0) else dark_frame
                    res = svc.process_frame(CapturedFrame(frame_rgb), matcher)
                    if idx < svc.CLOSE_DEBOUNCE - 1:
                        self.assertTrue(res.shop_open)
                        self.assertGreater(svc._worker_miss_streak, 0)
                    else:
                        self.assertFalse(res.shop_open)
                        self.assertFalse(svc._worker_open)
            finally:
                svc.shutdown()

    def test_origin_or_dpr_change_invalidates_skip_cache_and_updates_hud_rect(self):
        shop_frame, geom, ocr, matcher = self._make_shop_fixture()
        svc = ShopHudService(ocr_engine=ocr)
        try:
            r1 = svc.process_frame(CapturedFrame(shop_frame, origin_x=0, origin_y=0, dpr=1.0), matcher)
            self.assertTrue(r1.shop_open)
            self.assertEqual(r1.hud_rect, physical_to_logical(compute_hud_rect(0, 0, geom, 7, dpr=1.0), 1.0))

            # Move window origin -> skip cache invalidated & HUD rect updates immediately
            r2 = svc.process_frame(CapturedFrame(shop_frame, origin_x=100, origin_y=50, dpr=1.0), matcher)
            self.assertTrue(r2.shop_open)
            self.assertFalse(r2.skipped_unchanged)
            self.assertEqual(r2.hud_rect, physical_to_logical(compute_hud_rect(100, 50, geom, 7, dpr=1.0), 1.0))

            # Change DPI -> skip cache invalidated & HUD rect updates immediately
            r3 = svc.process_frame(CapturedFrame(shop_frame, origin_x=100, origin_y=50, dpr=1.5), matcher)
            self.assertTrue(r3.shop_open)
            self.assertFalse(r3.skipped_unchanged)
            self.assertEqual(r3.hud_rect, physical_to_logical(compute_hud_rect(100, 50, geom, 7, dpr=1.5), 1.5))
        finally:
            svc.shutdown()

    def test_open_shop_survives_hud_self_capture(self):
        frame = _make_synthetic_shop_frame(1920, 1080)
        geom = detect_shop_geometry(frame)
        assert geom is not None
        rows = segment_shop_rows(frame, geom)
        rr = rows[0].row_rect
        pb = rows[0].price_box
        assert pb is not None
        list_boxes = [
            OcrBox(
                int(rr.width * 0.25),
                rr.y + 4,
                int(rr.width * 0.55),
                rr.y + max(10, int(rr.height * 0.50)),
                "Barbel (3)",
                0.92,
            ),
            OcrBox(pb.x + 2, pb.y + 2, pb.right - 10, pb.bottom - 2, "23", 0.9),
        ]
        ocr = FakeOcrEngine([
            [OcrBox(10, 10, 200, 40, "OUR TODAY'S PRICES", 0.95)],
            list_boxes,
        ])
        svc = ShopHudService(ocr_engine=ocr)
        matcher = FishMatcher(_sample_catalog())
        try:
            res = svc.process_frame(CapturedFrame(frame), matcher)
            self.assertTrue(res.shop_open)
            self.assertIsNotNone(res.hud_rect)
            self.assertEqual(ocr.calls, 2)

            # Paint the HUD where the service would place it and obscure the outer
            # frame margin so a full frame scan fails, while list_box + title_box stay intact.
            hud = compute_hud_rect(0, 0, geom, row_count=7)
            frame[hud.y:hud.bottom, hud.x:hud.right] = (158, 92, 34)
            frame[hud.y + 6:hud.bottom - 6, hud.x + 6:hud.right - 6] = (248, 241, 224)
            frame[geom.list_box.y:geom.list_box.bottom, geom.list_box.right + 3:geom.frame.right] = (18, 1, 1)
            self.assertIsNone(detect_shop_geometry(frame))
            self.assertTrue(geometry_still_valid(frame, geom))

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

    def test_physical_to_logical_mixed_dpi_multi_monitor_and_negative_coords(self):
        # Primary 1920x1080 @ 100% + Secondary right 3840x2160 @ 200%
        self.assertEqual(
            physical_to_logical(
                Rect(4720, 718, 824, 777),
                2.0,
                monitor_phys_origin=(1920, 0),
                monitor_logical_origin=(1920, 0),
            ),
            Rect(3320, 359, 412, 388),
        )

        # Primary 2560x1440 @ 150% + Secondary right 1920x1080 @ 100%
        self.assertEqual(
            physical_to_logical(
                Rect(3798, 359, 412, 388),
                1.0,
                monitor_phys_origin=(2560, 0),
                monitor_logical_origin=(1707, 0),
            ),
            Rect(2945, 359, 412, 388),
        )

        # Left negative-origin monitor @ 150%, plus mixed-DPI adjacent-monitor offset check
        self.assertEqual(
            physical_to_logical(
                Rect(-4560, 300, 618, 582),
                1.5,
                monitor_phys_origin=(-5760, 0),
                monitor_logical_origin=(-3840, 0),
            ),
            Rect(-3040, 200, 412, 388),
        )
        self.assertEqual(
            physical_to_logical(
                Rect(-5000, 250, 412, 388),
                1.0,
                monitor_phys_origin=(-5760, 0),
                monitor_logical_origin=(-4480, 0),
            ),
            Rect(-3720, 250, 412, 388),
        )

        # Fallback when either monitor_phys_origin or monitor_logical_origin is None
        self.assertEqual(
            physical_to_logical(Rect(300, 450, 600, 300), 1.5),
            Rect(200, 300, 400, 200),
        )
        self.assertEqual(
            physical_to_logical(
                Rect(300, 450, 600, 300),
                1.5,
                monitor_phys_origin=(1920, 0),
                monitor_logical_origin=None,
            ),
            Rect(200, 300, 400, 200),
        )
        self.assertEqual(
            physical_to_logical(
                Rect(300, 450, 600, 300),
                1.5,
                monitor_phys_origin=None,
                monitor_logical_origin=(1920, 0),
            ),
            Rect(200, 300, 400, 200),
        )

    def test_offscreen_renderer_and_qml_hud_load_without_warnings(self):
        # Verify QPainter renderer produces crisp non-empty ARGB32 images (7-row and 3-row HUDs, including dpr=1.5).
        normal = {f.id: f for f in _sample_catalog()}
        dummy_row = DetectedRow(Rect(0, 0, 400, 50), b"", None)
        seven_recognized = [
            RecognizedRow(dummy_row, 85, "Queen Angelfish", 2, False, 39),
            RecognizedRow(dummy_row, 16, "Barbel", 5, False, 28),
            RecognizedRow(dummy_row, 17, "Bitterling", 4, False, 19),
            RecognizedRow(dummy_row, 64, "Bream", 1, False, 16),
            RecognizedRow(dummy_row, 1116, "Blackfin Dartfish", 3, False, 14),
            RecognizedRow(dummy_row, 70, "Blackfin Pearlfish", 6, False, 18),
            RecognizedRow(dummy_row, 16, "Barbel", 1, False, 49),
        ]
        hud_rows_7 = build_hud_rows(seven_recognized, normal, {}, "cs")
        headers = {"fish": "Ryba", "min": "Min", "score": "Výhodnost", "max": "Max"}
        for w, h, count, dpr in (
            (400, 160, 1, 1.0),
            (412, 388, 7, 1.0),
            (338, 266, 7, 1.0),
            (412, 189, 3, 1.0),
            (548, 524, 7, 1.5),
            (548, 250, 3, 1.5),
        ):
            img = render_hud_image(hud_rows_7[:count], w, h, headers, dpr=dpr)
            self.assertEqual((img.width(), img.height()), (w, h))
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
                self.assertIsNotNone(root.findChild(QObject, "hudHotkeyBadge"))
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


    @staticmethod
    def _make_overlay_rows():
        normal = {f.id: f for f in _sample_catalog()}
        dummy_row = DetectedRow(Rect(0, 0, 400, 50), b"", None)
        recognized = [
            RecognizedRow(dummy_row, 85, "Queen Angelfish", 2, False, 39),
            RecognizedRow(dummy_row, 16, "Barbel", 5, False, 28),
            RecognizedRow(dummy_row, 17, "Bitterling", 4, False, 19),
            RecognizedRow(dummy_row, 64, "Bream", 1, False, 16),
            RecognizedRow(dummy_row, 1116, "Blackfin Dartfish", 3, False, 14),
            RecognizedRow(dummy_row, 70, "Blackfin Pearlfish", 6, False, 18),
        ]
        return build_hud_rows(recognized, normal, {}, "cs", row_count=7)

    def test_overlay_renderer_styles_transparent_outside_badges(self):
        rows = self._make_overlay_rows()
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[-1].fish_id, 0)  # placeholder keeps the 7-row rhythm
        for row in rows[:-1]:
            self.assertIsNotNone(row.score_value)
            self.assertTrue(row.compact_range_text, row)
            self.assertIn(row.overlay_tier, ("high", "mid", "low"))
        headers = {"fish": "Ryba", "min": "Min", "score": "Výhodnost", "max": "Max"}

        def painted_points(img):
            return sum(
                1
                for y in range(0, img.height(), 4)
                for x in range(0, img.width(), 4)
                if img.pixelColor(x, y).alpha() > 0
            )

        cases = (
            ("inline_pills", 480, 343, ((0, 0), (479, 0), (0, 342))),
            ("corner_gauge", 480, 343, ((479, 0), (479, 342))),
            ("floating_tabs", 180, 343, ((0, 0), (179, 0), (179, 342))),
        )
        for style, w, h, transparent in cases:
            with self.subTest(style=style):
                img = render_hud_image(rows, w, h, headers, style=style)
                self.assertEqual((img.width(), img.height()), (w, h))
                for x, y in transparent:
                    self.assertEqual(img.pixelColor(x, y).alpha(), 0, f"{style} ({x},{y})")
                self.assertGreater(painted_points(img), 50)

        # Placeholder-only rows paint nothing at all.
        placeholders = build_hud_rows([], {}, {}, "cs", row_count=7)
        self.assertTrue(all(row.fish_id == 0 for row in placeholders))
        for style, w, h, _points in cases:
            img = render_hud_image(placeholders, w, h, headers, style=style)
            self.assertEqual(painted_points(img), 0, style)

        # HiDPI render keeps its size, transparency and painted badges.
        img15 = render_hud_image(rows, 720, 515, headers, dpr=1.5, style="inline_pills")
        self.assertEqual((img15.width(), img15.height()), (720, 515))
        self.assertEqual(img15.pixelColor(0, 0).alpha(), 0)
        self.assertGreater(painted_points(img15), 50)

        # The wooden side panel stays fully opaque at its frame corner.
        panel = render_hud_image(rows, 412, 388, headers, style="side_panel")
        self.assertEqual(panel.pixelColor(0, 0).alpha(), 255)
        self.assertGreater(painted_points(panel), 50)

    def test_qml_hud_window_loads_all_styles_with_and_without_rows(self):
        from PySide6.QtQml import QQmlComponent, QQmlEngine

        rows7 = [row.to_qml_dict() for row in self._make_overlay_rows()]
        self.assertEqual(len(rows7), 7)
        self.assertTrue(rows7[-1]["isPlaceholder"])
        sizes = {
            "inline_pills": (480, 343),
            "corner_gauge": (480, 343),
            "floating_tabs": (180, 343),
            "side_panel": (412, 388),
        }
        qml_path = Path(__file__).resolve().parents[1] / "fishao_market" / "ui" / "qml" / "ShopHudWindow.qml"
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        market = Market(Path(folder.name) / "fishao.sqlite3", Path(folder.name) / "market.sqlite3")
        self.addCleanup(market.shutdown)
        for style in ("inline_pills", "corner_gauge", "floating_tabs", "side_panel"):
            for hud_rows in (rows7, []):
                with self.subTest(style=style, rows=len(hud_rows)):
                    w, h = sizes[style]

                    engine = QQmlEngine()
                    warnings = []
                    engine.warnings.connect(
                        lambda items: warnings.extend(str(item) for item in items)
                    )
                    component = QQmlComponent(engine, QUrl.fromLocalFile(str(qml_path)))
                    svc = market.shopHud
                    svc.set_hud_style(style)
                    svc._qml_rows = hud_rows
                    svc._hud_rect = Rect(0, 0, w, h)
                    hud_window = component.createWithInitialProperties({"market": market})
                    try:
                        self.assertIsNotNone(hud_window, component.errors())
                        self.app.processEvents()
                        self.assertEqual(warnings, [])
                        list_name = "shopHudList" if style == "side_panel" else "shopHudOverlayList"
                        hud_list = hud_window.findChild(QObject, list_name)
                        self.assertIsNotNone(hud_list, list_name)
                        self.assertEqual(hud_list.property("count"), len(hud_rows))
                    finally:
                        if hud_window is not None:
                            hud_window.deleteLater()
                            self.app.sendPostedEvents(hud_window, QEvent.Type.DeferredDelete)
                        engine.deleteLater()
                        self.app.processEvents()


    def test_set_hud_style_updates_live_geometry_and_rejects_invalid(self):
        geom = detect_shop_geometry(_make_synthetic_shop_frame(1920, 1080))
        assert geom is not None
        svc = ShopHudService(ocr_engine=FakeOcrEngine([]))
        try:
            svc._shop_open = True
            svc._last_geom = geom
            svc._last_frame_origin = (0, 0)
            svc._visible_row_count = 7
            style_signals, geom_signals = [], []
            svc.hudStyleChanged.connect(lambda: style_signals.append(svc.hudStyle))
            svc.geometryChanged.connect(lambda: geom_signals.append(svc._hud_rect))
            for style in ("inline_pills", "corner_gauge", "floating_tabs", "side_panel"):
                before = svc._hud_rect
                svc.set_hud_style(style)
                self.assertEqual(svc.hudStyle, style)
                self.assertEqual(svc.hud_style, style)
                expected = physical_to_logical(
                    compute_hud_rect(0, 0, geom, 7, dpr=1.0, style=style), 1.0
                )
                self.assertEqual(svc._hud_rect, expected, style)
                if expected != before:
                    self.assertTrue(geom_signals, style)
            self.assertEqual(
                style_signals,
                ["inline_pills", "corner_gauge", "floating_tabs", "side_panel"],
            )
            # Switching to the current style is a no-op; unknown styles raise.
            svc.set_hud_style("side_panel")
            self.assertEqual(len(style_signals), 4)
            with self.assertRaises(ValueError):
                svc.set_hud_style("bogus")
            self.assertEqual(svc.hudStyle, "side_panel")
        finally:
            svc.shutdown()

    def test_attach_native_window_applies_windows_click_through_and_exclusion(self):
        import sys

        class FakeWindow:
            def winId(self):
                return 4242

        svc = ShopHudService(ocr_engine=FakeOcrEngine([]))
        try:
            with (
                patch.object(sys, "platform", "win32"),
                patch("fishao_market.shop.platform.windows.apply_click_through",
                      return_value=True) as click,
                patch("fishao_market.shop.platform.windows.exclude_from_capture",
                      return_value=True) as exclude,
                patch("fishao_market.shop.platform.windows.assert_topmost_no_activate") as topmost,
            ):
                svc.attachNativeWindow(FakeWindow())
                click.assert_called_once_with(4242)
                exclude.assert_called_once_with(4242)
                topmost.assert_called_once_with(4242)
            self.assertEqual(svc._win_affinity_hwnd, 4242)
            self.assertTrue(svc._win_click_through_applied)
            self.assertTrue(svc._win_affinity_applied)
        finally:
            svc.shutdown()

    def test_wayland_overlay_rebaselines_then_clean_capture_repaints(self):
        shop_frame, geom, ocr, matcher = self._make_shop_fixture()
        rows = segment_shop_rows(shop_frame, geom)
        rr = rows[0].row_rect
        pb = rows[0].price_box
        assert pb is not None
        list_boxes = [
            OcrBox(int(rr.width * 0.25), rr.y + 4, int(rr.width * 0.55),
                   rr.y + max(10, int(rr.height * 0.50)), "Barbel (3)", 0.92),
            OcrBox(pb.x + 2, pb.y + 2, pb.right - 10, pb.bottom - 2, "23", 0.9),
        ]
        ocr._responses.append(list_boxes)  # clean re-OCR after the overlay hides

        class FakeWaylandOverlay:
            available = True

            def __init__(self):
                self.shown = []
                self.hide_calls = 0

            def show_argb(self, raw, x, y, w, h, monitor_x=None, monitor_y=None):
                self.shown.append((bytes(raw), x, y, w, h))
                return True

            def hide(self):
                self.hide_calls += 1

            def close(self):
                pass

        overlay = FakeWaylandOverlay()
        svc = ShopHudService(ocr_engine=ocr, wayland_overlay=overlay)
        try:
            svc.update_catalog_data(_sample_catalog(), [], "en", strings("en"))
            svc.set_hud_style("inline_pills")
            first = svc.process_frame(CapturedFrame(shop_frame), matcher)
            self.assertTrue(first.shop_open)
            self.assertEqual(ocr.calls, 2)

            # The Wayland overlay itself is composited into the capture.
            lb = geom.list_box
            painted = shop_frame.copy()
            painted[lb.y + 5:lb.y + 40, lb.x + 5:lb.x + 120] = (220, 252, 231)
            svc._wayland_overlay_drawn = True
            svc._wayland_just_painted = True
            rebased = svc.process_frame(CapturedFrame(painted), matcher)
            self.assertTrue(rebased.shop_open)
            self.assertTrue(rebased.unchanged)
            self.assertTrue(rebased.skipped_unchanged)
            self.assertFalse(rebased.needs_clean_capture)
            self.assertFalse(svc._wayland_just_painted)
            self.assertEqual(ocr.calls, 2)

            # Idle contaminated frames hit the fast path: no OCR re-loop.
            idle = svc.process_frame(CapturedFrame(painted.copy()), matcher)
            self.assertTrue(idle.skipped_unchanged)
            self.assertEqual(ocr.calls, 2)

            # A real change under the overlay asks for a clean capture.
            changed = painted.copy()
            rr2 = rows[2].row_rect
            changed[
                lb.y + rr2.y + 4:lb.y + rr2.y + 30,
                lb.x + int(rr2.width * 0.25):lb.x + int(rr2.width * 0.55),
            ] = (10, 10, 10)
            dirty = svc.process_frame(CapturedFrame(changed), matcher)
            self.assertTrue(dirty.shop_open)
            self.assertTrue(dirty.needs_clean_capture)
            self.assertFalse(dirty.unchanged)
            self.assertEqual(ocr.calls, 2)

            svc._enabled = True
            svc._scanning = True
            svc._shop_open = True
            svc._on_tick(dirty)
            self.assertTrue(svc._clean_capture_pending)
            self.assertGreaterEqual(overlay.hide_calls, 1)
            self.assertFalse(svc._wayland_overlay_drawn)

            # Same real change without the painted overlay: OCR reruns cleanly.
            clean = changed.copy()
            clean[lb.y + 5:lb.y + 40, lb.x + 5:lb.x + 120] = shop_frame[
                lb.y + 5:lb.y + 40, lb.x + 5:lb.x + 120
            ]
            outcome = svc.process_frame(CapturedFrame(clean), matcher)
            self.assertTrue(outcome.shop_open)
            self.assertFalse(outcome.needs_clean_capture)
            self.assertFalse(outcome.unchanged)
            self.assertEqual(ocr.calls, 3)

            svc._on_tick(outcome)
            self.assertFalse(svc._clean_capture_pending)
            self.assertTrue(svc._wayland_overlay_drawn)
            self.assertTrue(svc._wayland_just_painted)
            self.assertTrue(overlay.shown)
        finally:
            svc.shutdown()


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
