"""Offline unit tests for Fishmarket shop detection, OCR matching, HUD layout and OS adapters."""

from __future__ import annotations

import io
import os
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes
from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

from fishao_market.shop.analyzer import HudRow, build_hud_rows
from fishao_market.shop.detector import (
    DetectedRow,
    Rect,
    ShopGeometry,
    detect_shop_geometry,
    frame_grid,
    geometry_still_valid,
    grids_similar,
    edge_signatures_changed,
    is_shop_title,
    list_content_hash,
    list_grid,
    list_signature,
    list_value_edges,
    segment_shop_rows,
    title_grid,
)
from fishao_market.shop.layout import (
    HUD_FRAME_BORDER,
    HUD_HEADER_HEIGHT,
    HUD_STYLE_CORNER_GAUGE,
    HUD_STYLE_FLOATING_TABS,
    HUD_STYLE_INLINE_PILLS,
    HUD_STYLE_SIDE_PANEL,
    compute_hud_rect,
    overlay_footprint_rects,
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
    LinuxCaptureBackend,
    _gst_pipeline_cmd,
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
from fishao_market.types import ImageArray
from fishao_market.ui.strings import strings

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QEvent, QObject, QUrl
    from PySide6.QtGui import QColor, QGuiApplication, QImage
    from PySide6.QtQml import QQmlApplicationEngine

    from fishao_market.shop.renderer import render_hud_image
    from fishao_market.shop.service import ShopHudService, _TickOutcome, physical_to_logical
    from fishao_market.ui.controller import Market

    HAS_QT: bool = True
except Exception:
    HAS_QT: bool = False


def _make_synthetic_shop_frame(
    width: int = 1920,
    height: int = 1080,
    shift_fish: int = 0,
    row_count: int = 7,
) -> ImageArray:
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
    def __init__(
        self, responses: list[list[OcrBox]], line_responses: list[str] | None = None
    ) -> None:
        self._responses = list(responses)
        self._line_responses = list(line_responses or [])
        self.calls = 0
        self.line_calls = 0

    def read(self, rgb: ImageArray) -> list[OcrBox]:
        self.calls += 1
        if not self._responses:
            return []
        return self._responses.pop(0)

    def read_line(self, rgb: ImageArray) -> str:
        self.line_calls += 1
        if not self._line_responses:
            return ""
        return self._line_responses.pop(0)


class FakeHotkeyBackend:
    def __init__(self, ok: bool = True, error: str = "") -> None:
        self.text = DEFAULT_HOTKEY
        self.error = error
        self.available = True
        self.ok = ok
        self.registered = False
        self.callback: Callable[[], None] | None = None
        self.on_error: Callable[[str], None] | None = None

    def register(
        self, callback: Callable[[], None], on_error: Callable[[str], None] | None = None
    ) -> bool:
        self.callback = callback
        self.on_error = on_error
        if not self.ok:
            return False
        self.registered = True
        return True

    def unregister(self) -> None:
        self.registered = False
        self.callback = None

    def press(self) -> None:
        if self.callback is not None:
            self.callback()


class DetectorAndLayoutTests(unittest.TestCase):
    def test_detects_shop_across_resolutions_and_rejects_gameplay(self) -> None:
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

    def test_title_matching_new_shop(self) -> None:
        self.assertTrue(is_shop_title("NAŠE DNEŠNÍ CENY"))
        self.assertTrue(is_shop_title("OUR TODAY'S PRICES"))
        self.assertTrue(is_shop_title("OUR DAILY PRICES"))
        self.assertFalse(is_shop_title("JOHN'S BIDS FOR TODAY!"))
        self.assertFalse(is_shop_title("World Map"))
        self.assertFalse(is_shop_title(""))

    def test_row_segmentation_and_hash_change_detection(self) -> None:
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

    def test_overlay_footprint_rects_geometry_and_masking(self) -> None:
        frame = _make_synthetic_shop_frame(1920, 1080)
        geom = detect_shop_geometry(frame)
        assert geom is not None
        lb = geom.list_box
        self.assertEqual(overlay_footprint_rects(HUD_STYLE_SIDE_PANEL, lb, 7), [])
        self.assertEqual(overlay_footprint_rects(HUD_STYLE_FLOATING_TABS, lb, 7), [])
        self.assertEqual(overlay_footprint_rects(HUD_STYLE_INLINE_PILLS, lb, 0), [])
        pills = overlay_footprint_rects(HUD_STYLE_INLINE_PILLS, lb, 7)
        self.assertEqual(len(pills), 7)
        gauge = overlay_footprint_rects(HUD_STYLE_CORNER_GAUGE, lb, 7)
        self.assertEqual(len(gauge), 21)
        for rect in pills + gauge:
            self.assertGreaterEqual(rect.x, 0)
            self.assertGreaterEqual(rect.y, 0)
            self.assertLessEqual(rect.right, lb.width)
            self.assertLessEqual(rect.bottom, lb.height)
            self.assertGreater(rect.width, 0)
            self.assertGreater(rect.height, 0)

        painted = frame.copy()
        for rect in pills:
            painted[lb.y + rect.y:lb.y + rect.bottom, lb.x + rect.x:lb.x + rect.right] = (1, 2, 3)
        self.assertEqual(
            list_signature(frame, geom, ignore_rects=pills),
            list_signature(painted, geom, ignore_rects=pills),
        )
        self.assertNotEqual(list_signature(frame, geom), list_signature(painted, geom))
        self.assertTrue(np.array_equal(
            list_grid(frame, geom, ignore_rects=pills),
            list_grid(painted, geom, ignore_rects=pills),
        ))
        self.assertEqual(
            list_content_hash(frame, geom, ignore_rects=pills),
            list_content_hash(painted, geom, ignore_rects=pills),
        )

    def test_list_value_edges_icon_zone_and_badge_masking(self) -> None:
        frame = _make_synthetic_shop_frame(1920, 1080)
        geom = detect_shop_geometry(frame)
        assert geom is not None
        lb = geom.list_box
        rows = segment_shop_rows(frame, geom)
        self.assertEqual(len(rows), 7)
        base_edges = list_value_edges(frame, geom, rows)
        self.assertEqual(len(base_edges), 3 * len(rows))

        # Icon-only change (shiny toggle / new fish icon) must be caught.
        icon_changed = frame.copy()
        rr = rows[1].row_rect
        icon_changed[
            lb.y + rr.y + int(rr.height * 0.20):lb.y + rr.y + int(rr.height * 0.80),
            lb.x + rr.x + int(rr.width * 0.05):lb.x + rr.x + int(rr.width * 0.18),
        ] = (5, 5, 5)
        self.assertTrue(edge_signatures_changed(
            list_value_edges(icon_changed, geom, rows), base_edges
        ))

        # Corner-gauge badge pixels alone must not trigger when masked.
        gauge = overlay_footprint_rects(HUD_STYLE_CORNER_GAUGE, lb, 7)
        badge_changed = frame.copy()
        badge = gauge[0]
        badge_changed[
            lb.y + badge.y:lb.y + badge.bottom, lb.x + badge.x:lb.x + badge.right
        ] = (250, 0, 0)
        masked_base = list_value_edges(frame, geom, rows, ignore_rects=gauge)
        masked_changed = list_value_edges(badge_changed, geom, rows, ignore_rects=gauge)
        self.assertFalse(edge_signatures_changed(masked_changed, masked_base))

    def test_cached_geometry_survives_hud_overlay_next_to_shop(self) -> None:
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

    def test_hud_rect_flush_right_and_row_aligned_across_resolutions_and_dpi(self) -> None:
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

    def test_hud_rect_overlay_styles_align_across_resolutions_and_dpi(self) -> None:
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

    def test_compute_hud_rect_does_not_double_shrink_cropped_list_box(self) -> None:
        # Rust segment.rs crops list_box directly to the visible rows
        # (standard row height ~ 0.0984 * width), so 2 rows has height ~ 90 px.
        cropped_lb = Rect(120, 120, 460, round(460 * 0.0984 * 2))
        cropped_geom = ShopGeometry(
            frame=Rect(100, 60, 500, 220),
            list_box=cropped_lb,
            title_box=Rect(100, 60, 500, 60),
            frame_width=1280,
            frame_height=720,
        )
        cropped_rect = compute_hud_rect(
            0, 0, cropped_geom, row_count=2, dpr=1.0, style=HUD_STYLE_FLOATING_TABS
        )
        self.assertEqual(cropped_rect.height, cropped_lb.height)

        # A full 7-row-tall list_box with row_count=2 still scales down by 2/7.
        full_lb = Rect(120, 120, 460, round(460 * 0.0984 * 7))
        full_geom = ShopGeometry(
            frame=Rect(100, 60, 500, 420),
            list_box=full_lb,
            title_box=Rect(100, 60, 500, 60),
            frame_width=1280,
            frame_height=720,
        )
        full_rect = compute_hud_rect(
            0, 0, full_geom, row_count=2, dpr=1.0, style=HUD_STYLE_FLOATING_TABS
        )
        self.assertEqual(full_rect.height, round(full_lb.height * (2 / 7.0)))

    def test_grid_frame_diff_helpers(self) -> None:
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
    def test_shiny_hud_uses_the_scaled_tracker_estimate(self) -> None:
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

    def test_hud_sale_uses_custom_estimate(self) -> None:
        from fishao_market.estimate import default_config

        dummy_row = DetectedRow(Rect(0, 0, 400, 120), b"", None)
        fish = Fish(1, "Ryba", "Fish", (8, 20), None, None, 0, None)
        custom = default_config()
        custom["base"] = [5, 20, 40, 120, 400]
        hud = build_hud_rows(
            [RecognizedRow(dummy_row, 1, "Fish", 1, False, 20)],
            {1: fish},
            {},
            "cs",
            meta={1: (2, 0)},
            custom_config=custom,
        )
        self.assertEqual((hud[0].min_text, hud[0].max_text), ("~14 FB", "~23 FB"))
        # Band 14-23 FB: (20 - 14) / (23 - 14) = 66.7 %.
        self.assertEqual(hud[0].score_text, "~66,7 %")
        self.assertAlmostEqual(hud[0].score_value or 0, 200 / 3, places=5)

    def test_sale_score_turns_green_from_90_percent(self) -> None:
        from fishao_market.ui.strings import sale_score_tone

        # Band 40-100: 90 % of the band is an offer of 94.
        fish = Fish(1, "Ryba", "Fish", (40, 100), (40, 100), 70.0, 5, "2026-11-30", 90, 70, None)
        self.assertEqual(sale_score_tone(fish, None), "")
        self.assertEqual(sale_score_tone(fish, 89), "")
        self.assertEqual(sale_score_tone(fish, 93), "")
        self.assertEqual(sale_score_tone(fish, 94), "up")
        self.assertEqual(sale_score_tone(fish, 100), "up")

        dummy_row = DetectedRow(Rect(0, 0, 400, 120), b"", None)
        hud_at_93 = build_hud_rows([RecognizedRow(dummy_row, 1, "Fish", 1, False, 93)], {1: fish}, {}, "cs")
        hud_at_94 = build_hud_rows([RecognizedRow(dummy_row, 1, "Fish", 1, False, 94)], {1: fish}, {}, "cs")
        self.assertEqual(hud_at_93[0].score_tone, "")
        self.assertEqual(hud_at_94[0].score_tone, "up")
        self.assertEqual(hud_at_94[0].to_qml_dict()["scoreTone"], "up")

        if HAS_QT:
            from fishao_market.ui.catalog import Catalog

            cat = Catalog()
            fish_low = Fish(2, "Nízká", "Low", (40, 100), (40, 100), 70.0, 5, "2026-11-30", 93, 70, None)
            fish_high = Fish(3, "Vysoká", "High", (40, 100), (40, 100), 70.0, 5, "2026-11-30", 94, 70, None)
            cat.replace([fish_low, fish_high], "cs", 0)
            tone_role = next(r for r, name in cat._roles.items() if name == "saleTone")
            self.assertEqual(cat.data(cat.index(cat.indexOf(2)), tone_role), "")
            self.assertEqual(cat.data(cat.index(cat.indexOf(3)), tone_role), "up")

    def test_parse_name_count_and_shiny(self) -> None:
        self.assertEqual(parse_name_and_count("Barbel (3)"), ("Barbel", 3, False))
        self.assertEqual(parse_name_and_count("Shiny Barbel (2)"), ("Barbel", 2, True))
        self.assertEqual(parse_name_and_count("Zářivá Parma obecná (4)"), ("Parma obecná", 4, True))
        self.assertEqual(parse_name_and_count("Blackfin Dartfish"), ("Blackfin Dartfish", None, False))

    def test_bilingual_and_fuzzy_fish_matching(self) -> None:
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

    def test_extract_rows_and_build_hud_valuation(self) -> None:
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
        self.assertEqual(hud_cs[0].score_text, "18,8 %")

        self.assertEqual(hud_cs[1].display_name, "Hořavka duhová")
        self.assertEqual(hud_cs[1].score_text, "91,7 %")

        # Estimate fallback when observed range is None (< 2 days)
        rec_est = [RecognizedRow(rows[0], 70, "Blackfin Pearlfish", 3, False, 18)]
        hud_en = build_hud_rows(rec_est, normal, {}, "en")
        self.assertTrue(hud_en[0].range_is_estimate)
        self.assertEqual(hud_en[0].min_text, "~8 FB")
        self.assertEqual(hud_en[0].max_text, "~20 FB")
        self.assertEqual(hud_en[0].score_text, "~83.3 %")

        unreadable = RecognizedRow(rows[0], 70, "Blackfin Pearlfish", 3, False, None)
        self.assertEqual(build_hud_rows([unreadable], normal, {}, "en")[0].score_text, "—")
        shiny = Fish(70, "Zářivá", "Shiny", None, None, 18, 1, "2026-11-26", today=18)
        shiny_offer = RecognizedRow(rows[0], 70, "Blackfin Pearlfish", 3, True, 18)
        shiny_hud = build_hud_rows([shiny_offer], normal, {70: shiny}, "en")
        self.assertEqual(shiny_hud[0].score_text, "—")
        unknown = build_hud_rows([shiny_offer], normal, {}, "en")[0]
        self.assertEqual((unknown.min_text, unknown.score_text, unknown.max_text), ("—", "—", "—"))

    def test_batched_read_lines_fast_path(self) -> None:
        class BatchedFakeOcrEngine:
            def __init__(self, texts: list[str]) -> None:
                self._texts = texts
                self.batched_calls = 0
                self.batch_sizes: list[int] = []
                self.read_calls = 0

            def read(self, rgb: ImageArray) -> list[OcrBox]:
                self.read_calls += 1
                return []

            def read_lines(self, images: list[ImageArray]) -> list[str]:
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

    def test_single_digit_price_uses_recognition_only_fallback(self) -> None:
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
    def _mock_window_geometry(
        fake_u32: MagicMock,
        *,
        x: int = 100,
        y: int = 50,
        width: int = 1920,
        height: int = 1080,
    ) -> None:
        def fake_get_client_rect(_hwnd: object, rect_ptr: object) -> int:
            rect = rect_ptr._obj
            rect.left, rect.top, rect.right, rect.bottom = 0, 0, width, height
            return 1

        def fake_client_to_screen(_hwnd: object, pt_ptr: object) -> int:
            pt = pt_ptr._obj
            pt.x, pt.y = x, y
            return 1

        fake_u32.GetClientRect.side_effect = fake_get_client_rect
        fake_u32.ClientToScreen.side_effect = fake_client_to_screen

    def test_windows_find_window_click_through_and_capture_mocked(self) -> None:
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

    def test_linux_proc_detection_and_ppm_stream_parser(self) -> None:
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

    def test_windows_dpi_scale_and_capture_exclusion(self) -> None:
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

    def test_windows_dpi_scale_prefers_effective_monitor_dpi_over_window_dpi(self) -> None:
        fake_u32 = MagicMock()
        fake_u32.MonitorFromWindow.return_value = 777
        fake_u32.GetDpiForWindow.return_value = 96  # DPI-unaware client reports 96

        fake_shcore = MagicMock()

        def fake_get_dpi_for_monitor(
            _hmon: int, _dpi_type: int, dpi_x_ptr: object, dpi_y_ptr: object
        ) -> int:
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

    def test_windows_dpi_scale_fallbacks_to_window_dpi_and_gdi_dc(self) -> None:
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

    def test_windows_find_game_window_skips_hidden_and_non_game_windows(self) -> None:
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

        def fake_get_window_text(hwnd: int, buf: object, _max_len: int) -> int:
            title = windows[hwnd][1]
            buf.value = title
            return len(title)

        def fake_enum_windows(cb: Callable[[int, int], int], lparam: int) -> int:
            for candidate in (100, 201, 202, 300, 400):
                if not cb(candidate, lparam):
                    break
            return 1

        def fake_get_monitor_info(_hmon: int, info_ptr: object) -> int:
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

    def test_windows_find_game_window_returns_not_running_when_client_to_screen_fails(self) -> None:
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

    def test_windows_assert_topmost_no_activate(self) -> None:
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

    def test_windows_capture_backend_defers_mss_close_to_owning_worker_thread(self) -> None:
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

    def test_windows_hotkey_registers_only_the_hud_combination(self) -> None:
        class FakeUser32:
            def __init__(self, result: int = 1) -> None:
                self.result = result
                self.registered: list[tuple[int | None, int, int, int]] = []
                self.unregistered: list[tuple[int | None, int]] = []

            def RegisterHotKey(
                self, hwnd: int | None, hotkey_id: int, modifiers: int, key: int
            ) -> int:
                self.registered.append((hwnd, hotkey_id, modifiers, key))
                return self.result

            def UnregisterHotKey(self, hwnd: int | None, hotkey_id: int) -> int:
                self.unregistered.append((hwnd, hotkey_id))
                return 1

        class FakeApp:
            def __init__(self) -> None:
                self.filters: list[object] = []

            def installNativeEventFilter(self, event_filter: object) -> None:
                self.filters.append(event_filter)

            def removeNativeEventFilter(self, event_filter: object) -> None:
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

    def test_windows_hotkey_reports_a_conflict(self) -> None:
        class FailingUser32:
            def RegisterHotKey(self, *_args: object) -> int:
                return 0

            def UnregisterHotKey(self, *_args: object) -> int:
                return 1

        backend = WindowsHotkeyBackend(user32=FailingUser32(), app=MagicMock())
        self.assertFalse(backend.register(lambda: None))
        self.assertIn("RegisterHotKey failed", backend.error)

    def test_gst_pipeline_cmd_leaky_queues_and_fps_env(self) -> None:
        cmd = _gst_pipeline_cmd(7, 42)
        self.assertEqual(cmd[0], "gst-launch-1.0")
        self.assertIn("keepalive-time=1000", cmd)
        self.assertTrue(any("framerate=60/1" in part for part in cmd))
        self.assertEqual(cmd.count("queue"), 2)
        self.assertEqual(cmd.count("leaky=downstream"), 2)
        q1 = cmd.index("queue")
        vr = cmd.index("videorate")
        q2 = cmd.index("queue", q1 + 1)
        self.assertLess(q1, vr)
        self.assertLess(vr, q2)
        self.assertLess(q2, cmd.index("pnmenc"))

        with patch.dict(os.environ, {"FISHAO_HUD_CAPTURE_FPS": "0"}):
            uncapped = _gst_pipeline_cmd(7, 42)
        self.assertNotIn("videorate", uncapped)
        self.assertFalse(any("framerate" in part for part in uncapped))
        self.assertEqual(uncapped.count("queue"), 2)

        self.assertTrue(any("framerate=30/1" in part for part in _gst_pipeline_cmd(7, 42, max_fps=30)))
        self.assertNotIn("videorate", _gst_pipeline_cmd(7, 42, max_fps=0))
        with patch.dict(os.environ, {"FISHAO_HUD_CAPTURE_FPS": "bogus"}):
            self.assertTrue(any("framerate=60/1" in part for part in _gst_pipeline_cmd(7, 42)))

    def test_linux_read_stream_loop_assigns_seq_and_fires_callback(self) -> None:
        backend = LinuxCaptureBackend()
        payload = b"P6\n# c\n2 1\n255\n" + bytes([1, 2, 3, 4, 5, 6]) + b"P6\n1 1\n255\n" + bytes([9, 8, 7])
        backend._stopping.clear()
        fired = []
        backend.set_frame_callback(lambda: fired.append(backend.latest_seq()))

        class FakeProc:
            stdout: io.BytesIO = io.BytesIO(payload)

        backend._read_stream_loop(FakeProc(), 0, 0)
        self.assertEqual(backend.latest_seq(), 2)
        self.assertEqual(fired, [1, 2])
        latest = backend._latest
        self.assertIsNotNone(latest)
        assert latest is not None
        self.assertEqual(latest.frame_seq, 2)
        self.assertGreater(latest.captured_at, 0.0)
        self.assertTrue(latest.rgb.flags.writeable)
        backend.stop()
        self.assertEqual(backend.latest_seq(), 0)

    def test_linux_ppm_parser_handles_partial_reads(self) -> None:
        class SlowStream:
            def __init__(self, data: bytes) -> None:
                self._buf = io.BytesIO(data)

            def read(self, n: int = -1) -> bytes:
                return self._buf.read(min(n, 3) if n and n > 0 else 3)

            def readline(self) -> bytes:
                return self._buf.readline()

        stream = SlowStream(b"P6\n# c\n2 1\n255\n" + bytes([1, 2, 3, 4, 5, 6]))
        frame = read_next_ppm_frame(stream)
        self.assertIsNotNone(frame)
        assert frame is not None
        self.assertEqual(tuple(frame[0, 1]), (4, 5, 6))

    def test_linux_clear_saved_selection_removes_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            backend = LinuxCaptureBackend(Path(tmp))
            self.assertTrue(backend.clear_saved_selection())
            token = Path(tmp) / "screencast_token"
            token.write_text("secret-token", encoding="utf-8")
            self.assertTrue(backend.clear_saved_selection())
            self.assertFalse(token.exists())
        self.assertFalse(LinuxCaptureBackend(None).clear_saved_selection())

    def test_windows_grab_frame_reuses_recent_game_state_and_caches_dpi(self) -> None:
        fake_u32 = MagicMock()
        fake_u32.FindWindowW.return_value = 4242
        fake_u32.IsWindowVisible.return_value = 1
        fake_u32.IsIconic.return_value = 0
        fake_u32.GetForegroundWindow.return_value = 4242
        self._mock_window_geometry(fake_u32, x=100, y=50, width=1920, height=1080)
        fake_shot = MagicMock()
        fake_shot.width, fake_shot.height = 4, 3
        bgra = np.zeros((3, 4, 4), dtype=np.uint8)
        bgra[:, :, 0], bgra[:, :, 1], bgra[:, :, 2], bgra[:, :, 3] = 10, 20, 30, 255
        fake_shot.bgra = bgra.tobytes()
        fake_sct = MagicMock()
        fake_sct.grab.return_value = fake_shot

        backend = WindowsCaptureBackend(user32=fake_u32, mss_factory=lambda: fake_sct)
        backend.start()
        try:
            backend.game_state()
            fake_u32.FindWindowW.reset_mock()
            fake_u32.EnumWindows.reset_mock()
            fake_u32.GetClientRect.reset_mock()
            with patch(
                "fishao_market.shop.platform.windows.window_dpi_scale", return_value=1.25
            ) as dpi_spy:
                first = backend.grab_frame()
                second = backend.grab_frame()
            self.assertIsNotNone(first)
            assert first is not None and second is not None
            fake_u32.FindWindowW.assert_not_called()
            fake_u32.EnumWindows.assert_not_called()
            self.assertGreaterEqual(fake_u32.GetClientRect.call_count, 2)
            self.assertEqual((first.frame_seq, second.frame_seq), (1, 2))
            self.assertGreater(first.captured_at, 0.0)
            self.assertEqual(tuple(first.rgb[0, 0]), (30, 20, 10))
            self.assertEqual(dpi_spy.call_count, 1)
            self.assertEqual(first.dpr, 1.25)

            def fake_get_monitor_info(_hmon: int, info_ptr: object) -> int:
                mon = info_ptr._obj
                mon.rcMonitor.left = 1920
                mon.rcMonitor.top = 0
                mon.szDevice = r"\\.\DISPLAY2"
                return 1

            fake_u32.GetMonitorInfoW.side_effect = fake_get_monitor_info
            fake_u32.MonitorFromWindow.return_value = 888
            with patch(
                "fishao_market.shop.platform.windows.window_dpi_scale", return_value=1.5
            ) as dpi_spy2:
                third = backend.grab_frame()
            self.assertIsNotNone(third)
            assert third is not None
            self.assertEqual(dpi_spy2.call_count, 1)
            self.assertEqual(third.dpr, 1.5)
            self.assertEqual(third.monitor_origin_x, 1920)
        finally:
            backend.stop()

    def test_wayland_overlay_show_and_hide_pump_nonblocking(self) -> None:
        from fishao_market.shop.platform.wayland_overlay import WaylandLayerShellOverlay

        overlay = WaylandLayerShellOverlay()
        overlay._sock = MagicMock()
        overlay._available = True
        overlay._configured = True
        overlay._surface_id = 11
        overlay._layer_surface_id = 12
        overlay._buffer_id = 0
        overlay._bound_output_id = 0
        overlay._last_geom = (0, 0, 2, 2)
        overlay._send = MagicMock()
        pumps = []
        overlay._pump = lambda timeout=0.0: pumps.append(timeout) or []
        self.assertTrue(overlay.show_argb(b"\x00" * 16, 0, 0, 2, 2))
        self.assertTrue(pumps)
        self.assertTrue(all(value == 0.0 for value in pumps))
        pumps.clear()
        overlay.hide()
        self.assertEqual(pumps, [0.0])

    def test_wayland_overlay_hide_keeps_surface_alive(self) -> None:
        from fishao_market.shop.platform.wayland_overlay import WaylandLayerShellOverlay

        overlay = WaylandLayerShellOverlay()
        overlay._sock = MagicMock()
        overlay._available = True
        overlay._configured = True
        overlay._surface_id = 11
        overlay._layer_surface_id = 12
        overlay._buffer_id = 0
        overlay._bound_output_id = 0
        overlay._last_geom = (0, 0, 2, 2)
        overlay._send = MagicMock()
        pumps = []
        overlay._pump = lambda timeout=0.0: pumps.append(timeout) or []
        self.assertTrue(overlay.show_argb(b"\x00" * 16, 0, 0, 2, 2))
        sent_before_hide = list(overlay._send.call_args_list)
        pumps.clear()
        overlay._send.reset_mock()
        overlay.hide()
        # Transparent hide: surface stays alive, exactly one non-blocking pump.
        self.assertEqual(pumps, [0.0])
        self.assertEqual(overlay._surface_id, 11)
        self.assertEqual(overlay._layer_surface_id, 12)
        self.assertTrue(overlay._hidden)
        hide_sends = [(c.args[0], c.args[1]) for c in overlay._send.call_args_list if len(c.args) >= 2]
        self.assertNotIn((12, 7), hide_sends)  # no layer-surface destroy
        self.assertNotIn((11, 0), hide_sends)  # no wl_surface destroy
        self.assertIn((11, 6), hide_sends)  # transparent frame committed
        self.assertTrue(sent_before_hide)
        # Second hide is a no-op frame-wise: still exactly one pump.
        pumps.clear()
        overlay.hide()
        self.assertEqual(pumps, [0.0])
        self.assertEqual(overlay._surface_id, 11)
        # close() destroys the surface for real.
        overlay._send.reset_mock()
        overlay.close()
        close_sends = [(c.args[0], c.args[1]) for c in overlay._send.call_args_list if len(c.args) >= 2]
        self.assertIn((12, 7), close_sends)
        self.assertEqual(overlay._surface_id, 0)
        self.assertEqual(overlay._layer_surface_id, 0)
        self.assertFalse(overlay._hidden)
        self.assertEqual(overlay.last_surface_created_at, 0.0)

    def test_wayland_overlay_created_at_set_once_and_reused_after_hide(self) -> None:
        from fishao_market.shop.platform.wayland_overlay import WaylandLayerShellOverlay

        overlay = WaylandLayerShellOverlay()
        overlay._sock = MagicMock()
        overlay._available = True
        overlay._send = MagicMock()

        def fake_pump(timeout: float = 0.0) -> list[object]:
            overlay._configured = True
            return []

        overlay._pump = fake_pump
        self.assertEqual(overlay.last_surface_created_at, 0.0)
        self.assertTrue(overlay.show_argb(b"\x00" * 16, 0, 0, 2, 2))
        created = overlay.last_surface_created_at
        self.assertGreater(created, 0.0)
        overlay.hide()
        self.assertTrue(overlay._hidden)
        self.assertTrue(overlay.show_argb(b"\x00" * 16, 0, 0, 2, 2))
        self.assertFalse(overlay._hidden)
        self.assertEqual(overlay.last_surface_created_at, created)
        overlay.destroy_surface()
        self.assertEqual(overlay.last_surface_created_at, 0.0)
        self.assertEqual(overlay._surface_id, 0)

    def test_x11_monitor_for_point(self) -> None:
        monitors = [
            {"left": 0, "top": 0, "width": 3840, "height": 1080},
            {"left": 0, "top": 0, "width": 1920, "height": 1080},
            {"left": 1920, "top": 0, "width": 1920, "height": 1080},
        ]
        self.assertIs(monitor_for_point(monitors, 50, 50), monitors[1])
        self.assertIs(monitor_for_point(monitors, 2000, 600), monitors[2])
        self.assertIsNone(monitor_for_point(monitors, 9000, 9000))

    def test_x11_active_window_name_controls_focus_pause(self) -> None:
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
    def setUpClass(cls) -> None:
        # Keep the QML warnings test independent of the host's native Qt style.
        from PySide6.QtQuickControls2 import QQuickStyle

        QQuickStyle.setStyle("Fusion")
        cls.app = QGuiApplication.instance() or QGuiApplication([])
        from fishao_market.ui.app import register_qml_types

        register_qml_types()

    def test_two_stage_service_skips_ocr_when_closed_or_unchanged_and_debounces_close(self) -> None:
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
    def _make_shop_fixture(
        width: int = 1920, height: int = 1080
    ) -> tuple[ImageArray, ShopGeometry, FakeOcrEngine, FishMatcher]:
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

    def test_identical_frame_buffer_skips_all_detection_and_ocr(self) -> None:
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

    def test_closed_state_identical_pixel_copy_skips_detector(self) -> None:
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

    def test_open_state_unchanged_and_right_side_hover_skip_segmentation_and_ocr(self) -> None:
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

    def test_close_debounce_completes_on_repeated_closed_frames(self) -> None:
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

    def test_origin_or_dpr_change_invalidates_skip_cache_and_updates_hud_rect(self) -> None:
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

    def test_open_shop_survives_hud_self_capture(self) -> None:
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

    def test_error_backoff_keeps_polling_and_recovers(self) -> None:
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

    def test_shortcut_starts_and_stops_capture(self) -> None:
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

    def test_hotkey_registration_failure_keeps_hud_off(self) -> None:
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

    def test_async_hotkey_failure_disables_the_feature(self) -> None:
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

    def test_game_exit_stops_capture_but_keeps_feature_ready(self) -> None:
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

    def test_focus_loss_pauses_without_hiding_the_armed_state(self) -> None:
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

    def test_unfocused_game_never_grabs_a_frame(self) -> None:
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

    def test_recropped_thumbnails_do_not_rebuild_the_qml_row_model(self) -> None:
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

    def test_hud_rect_is_converted_from_physical_to_logical_pixels(self) -> None:
        physical = Rect(200, 300, 400, 200)
        self.assertEqual(physical_to_logical(physical, 1.0), physical)
        self.assertEqual(physical_to_logical(physical, 1.5), Rect(133, 200, 267, 133))
        self.assertEqual(physical_to_logical(physical, 2.0), Rect(100, 150, 200, 100))

    def test_physical_to_logical_mixed_dpi_multi_monitor_and_negative_coords(self) -> None:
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

    def test_offscreen_renderer_and_qml_hud_load_without_warnings(self) -> None:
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

    def test_qml_passes_hud_window_object_to_native_attach(self) -> None:
        # Regression: QML has no winId property, so passing hudWindow.winId was
        # undefined and the Windows anti-capture affinity was never applied.
        from PySide6.QtCore import Property, Slot
        from PySide6.QtGui import QWindow
        from PySide6.QtQml import QQmlComponent, QQmlEngine

        class FakeHud(QObject):
            def __init__(self) -> None:
                super().__init__()
                self.windows: list[QObject] = []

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
            def attachNativeWindow(self, window: QObject) -> None:
                self.windows.append(window)

        class FakeMarket(QObject):
            def __init__(self) -> None:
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
    def _make_overlay_rows() -> list[HudRow]:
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

    def test_overlay_renderer_styles_transparent_outside_badges(self) -> None:
        rows = self._make_overlay_rows()
        self.assertEqual(len(rows), 7)
        self.assertEqual(rows[-1].fish_id, 0)  # placeholder keeps the 7-row rhythm
        for row in rows[:-1]:
            self.assertIsNotNone(row.score_value)
            self.assertTrue(row.compact_range_text, row)
            self.assertIn(row.overlay_tier, ("high", "mid", "low"))
        headers = {"fish": "Ryba", "min": "Min", "score": "Výhodnost", "max": "Max"}

        def painted_points(img: QImage) -> int:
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

    def test_qml_hud_window_loads_all_styles_with_and_without_rows(self) -> None:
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


    def test_set_hud_style_updates_live_geometry_and_rejects_invalid(self) -> None:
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

    def test_attach_native_window_applies_windows_click_through_and_exclusion(self) -> None:
        import sys

        class FakeWindow:
            def winId(self) -> int:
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

    def test_push_detection_is_class_level_not_magicmock(self) -> None:
        self.assertFalse(ShopHudService._supports_push(MagicMock()))
        self.assertFalse(ShopHudService._supports_push(None))

        class PullCapture:
            def grab_frame(self) -> CapturedFrame | None:
                return None

        class PushCapture:
            def set_frame_callback(self, callback: Callable[[], None]) -> None:
                pass

            def latest_seq(self) -> int:
                return 0

        class InstanceAttrCapture:
            pass

        instance_fake = InstanceAttrCapture()
        instance_fake.set_frame_callback = lambda callback: None
        instance_fake.latest_seq = lambda: 0

        self.assertFalse(ShopHudService._supports_push(PullCapture()))
        self.assertTrue(ShopHudService._supports_push(PushCapture()))
        self.assertFalse(ShopHudService._supports_push(instance_fake))

    def test_frame_arrival_during_busy_tick_resubmits_immediately(self) -> None:
        shop_frame, _geom, ocr, matcher = self._make_shop_fixture()
        dark = np.full((1080, 1920, 3), (20, 20, 20), dtype=np.uint8)

        class FakePushCapture:
            def __init__(self) -> None:
                self.callback: Callable[[], None] | None = None
                self.callback_at_start: object = "unset"
                self.seq = 0

            def set_frame_callback(self, callback: Callable[[], None]) -> None:
                self.callback = callback

            def latest_seq(self) -> int:
                return self.seq

            def start(
                self,
                on_ready: Callable[[], None] | None = None,
                on_error: Callable[[str], None] | None = None,
            ) -> None:
                self.callback_at_start = self.callback

            def stop(self) -> None:
                pass

            def is_ready(self) -> bool:
                return True

            def game_state(self) -> GameWindowInfo:
                return GameWindowInfo(running=True, visible=True, focused=True)

            def grab_frame(self) -> CapturedFrame:
                self.seq += 1
                return CapturedFrame(dark, frame_seq=self.seq)

        capture = FakePushCapture()
        svc = ShopHudService(
            capture_backend=capture,
            ocr_engine=ocr,
            hotkey_backend=FakeHotkeyBackend(),
        )
        try:
            svc.setEnabled(True)
            svc.toggleScanning()
            self.app.processEvents()
            self.assertTrue(svc._push_capable)
            self.assertIsNotNone(capture.callback_at_start)
            self.assertIs(capture.callback_at_start, capture.callback)

            # Two arrivals while busy coalesce into one pending resubmit.
            svc._worker_busy = True
            capture.seq = 1
            capture.callback()
            capture.seq = 2
            capture.callback()
            self.app.processEvents()
            self.assertTrue(svc._wake_pending)
            svc._worker_busy = True

            epoch = svc._worker_epoch
            with patch.object(svc, "_poll", wraps=svc._poll) as poll_spy:
                svc._on_tick(_TickOutcome(shop_open=False, game_running=True, epoch=epoch))
            poll_spy.assert_called_once()
            self.assertFalse(svc._wake_pending)

            # Without a pending wake, tick completion does not poll early.
            with patch.object(svc, "_poll") as poll_spy:
                svc._on_tick(_TickOutcome(shop_open=False, game_running=True, epoch=epoch))
            poll_spy.assert_not_called()
        finally:
            svc.shutdown()
            self.assertIsNone(capture.callback)

    def test_adaptive_poll_rates_and_push_watchdog(self) -> None:
        shop_frame, geom, ocr, matcher = self._make_shop_fixture()
        svc = ShopHudService(ocr_engine=ocr, hotkey_backend=FakeHotkeyBackend())
        try:
            svc._enabled = True
            svc._scanning = True
            epoch = svc._worker_epoch
            svc._shop_open = False
            svc._last_change_at = 0.0

            svc._on_tick(_TickOutcome(shop_open=False, game_running=True, epoch=epoch))
            self.assertEqual(svc._timer.interval(), svc.POLL_MS)

            svc._on_tick(_TickOutcome(
                shop_open=True, unchanged=True, geometry=geom,
                game_running=True, epoch=epoch,
            ))
            self.assertEqual(svc._timer.interval(), svc.ACTIVE_POLL_MS)

            svc._on_tick(_TickOutcome(
                shop_open=True, game_running=True, game_focused=False, epoch=epoch,
            ))
            self.assertEqual(svc._timer.interval(), svc.PAUSED_POLL_MS)

            svc._push_capable = True
            svc._on_tick(_TickOutcome(shop_open=False, game_running=True, epoch=epoch))
            self.assertEqual(svc._timer.interval(), svc.PUSH_WATCHDOG_MS)
            svc._push_capable = False

            svc._shop_open = False
            svc._last_change_at = time.monotonic()
            svc._on_tick(_TickOutcome(shop_open=False, game_running=True, epoch=epoch))
            self.assertEqual(svc._timer.interval(), svc.ACTIVE_POLL_MS)

            svc._last_change_at = time.monotonic() - 3.0
            svc._on_tick(_TickOutcome(shop_open=False, game_running=True, epoch=epoch))
            self.assertEqual(svc._timer.interval(), svc.POLL_MS)
        finally:
            svc.shutdown()

    def test_sequence_dedup_skips_and_preserves_close_debounce(self) -> None:
        shop_frame, geom, ocr, matcher = self._make_shop_fixture()
        dark = np.full((1080, 1920, 3), (20, 20, 20), dtype=np.uint8)
        svc = ShopHudService(ocr_engine=ocr)
        try:
            r1 = svc.process_frame(CapturedFrame(shop_frame.copy(), frame_seq=5), matcher)
            self.assertTrue(r1.shop_open)
            self.assertEqual(ocr.calls, 2)

            with patch("fishao_market.shop.service.geometry_still_valid", wraps=geometry_still_valid) as spy_valid:
                r2 = svc.process_frame(CapturedFrame(shop_frame.copy(), frame_seq=5), matcher)
                self.assertTrue(r2.unchanged)
                self.assertTrue(r2.skipped_unchanged)
                self.assertEqual(spy_valid.call_count, 0)
            self.assertEqual(ocr.calls, 2)

            first_dark = svc.process_frame(CapturedFrame(dark.copy(), frame_seq=7), matcher)
            self.assertTrue(first_dark.shop_open)
            self.assertEqual(svc._worker_miss_streak, 1)
            # Same sequence must not skip while mid-close-debounce.
            second_dark = svc.process_frame(CapturedFrame(dark.copy(), frame_seq=7), matcher)
            self.assertFalse(second_dark.shop_open)
        finally:
            svc.shutdown()

    def test_clean_capture_watermark_ignores_stale_seq(self) -> None:
        shop_frame, geom, ocr, matcher = self._make_shop_fixture()
        svc = ShopHudService(ocr_engine=ocr)
        try:
            opened = svc.process_frame(CapturedFrame(shop_frame.copy(), frame_seq=1), matcher)
            self.assertTrue(opened.shop_open)
            svc._clean_after_seq = 10
            stale = svc.process_frame(CapturedFrame(shop_frame.copy(), frame_seq=10), matcher)
            self.assertTrue(stale.shop_open)
            self.assertTrue(stale.needs_clean_capture)
            self.assertEqual(stale.frame_seq, 10)
            self.assertEqual(ocr.calls, 2)
            fresh = svc.process_frame(CapturedFrame(shop_frame.copy(), frame_seq=11), matcher)
            self.assertFalse(fresh.needs_clean_capture)
            self.assertTrue(fresh.skipped_unchanged)
            self.assertEqual(ocr.calls, 2)
        finally:
            svc.shutdown()

    def test_qml_clean_capture_suppresses_overlay_without_closing(self) -> None:
        shop_frame, geom, ocr, matcher = self._make_shop_fixture()
        rows = segment_shop_rows(shop_frame, geom)
        rr0 = rows[0].row_rect
        pb0 = rows[0].price_box
        assert pb0 is not None
        ocr._responses.append([
            OcrBox(int(rr0.width * 0.25), rr0.y + 4, int(rr0.width * 0.55),
                   rr0.y + max(10, int(rr0.height * 0.50)), "Barbel (3)", 0.92),
            OcrBox(pb0.x + 2, pb0.y + 2, pb0.right - 10, pb0.bottom - 2, "23", 0.9),
        ])
        svc = ShopHudService(ocr_engine=ocr, hotkey_backend=FakeHotkeyBackend())
        try:
            svc.update_catalog_data(_sample_catalog(), [], "en", strings("en"))
            svc.set_hud_style("inline_pills")
            first = svc.process_frame(CapturedFrame(shop_frame), matcher)
            svc._enabled = True
            svc._scanning = True
            svc._on_tick(first)
            self.assertTrue(svc.shopOpen)
            self.assertTrue(svc._use_qml_window())

            svc._overlay_present_in_capture = True
            lb = geom.list_box
            rr2 = rows[2].row_rect
            changed = shop_frame.copy()
            changed[
                lb.y + rr2.y + 4:lb.y + rr2.y + 30,
                lb.x + int(rr2.width * 0.25):lb.x + int(rr2.width * 0.55),
            ] = (10, 10, 10)
            dirty = svc.process_frame(CapturedFrame(changed), matcher)
            self.assertTrue(dirty.needs_clean_capture)

            svc._on_tick(dirty)
            self.assertTrue(svc._clean_capture_pending)
            self.assertTrue(svc.overlaySuppressed)
            self.assertTrue(svc.shopOpen)

            outcome = svc.process_frame(CapturedFrame(changed.copy()), matcher)
            self.assertTrue(outcome.shop_open)
            self.assertFalse(outcome.needs_clean_capture)
            svc._on_tick(outcome)
            self.assertFalse(svc._clean_capture_pending)
            self.assertFalse(svc.overlaySuppressed)
            self.assertTrue(svc.shopOpen)
        finally:
            svc.shutdown()

    def test_thumbnails_skipped_for_overlay_and_restored_on_side_panel(self) -> None:
        shop_frame, geom, ocr, matcher = self._make_shop_fixture()
        rows = segment_shop_rows(shop_frame, geom)
        rr0 = rows[0].row_rect
        pb0 = rows[0].price_box
        assert pb0 is not None
        ocr._responses.append([
            OcrBox(int(rr0.width * 0.25), rr0.y + 4, int(rr0.width * 0.55),
                   rr0.y + max(10, int(rr0.height * 0.50)), "Barbel (3)", 0.92),
            OcrBox(pb0.x + 2, pb0.y + 2, pb0.right - 10, pb0.bottom - 2, "23", 0.9),
        ])
        svc = ShopHudService(ocr_engine=ocr, hotkey_backend=FakeHotkeyBackend())
        try:
            svc.set_hud_style("inline_pills")
            first = svc.process_frame(CapturedFrame(shop_frame.copy()), matcher)
            self.assertTrue(first.shop_open)
            self.assertFalse(svc._worker_last_had_thumbnails)
            self.assertTrue(all(row.row.fish_png == b"" for row in first.recognized))

            svc._enabled = True
            svc._scanning = True
            svc._on_tick(first)
            with patch.object(svc, "_poll") as poll_spy:
                svc.set_hud_style("side_panel")
            poll_spy.assert_called_once()

            restored = svc.process_frame(CapturedFrame(shop_frame.copy()), matcher)
            self.assertTrue(restored.shop_open)
            self.assertFalse(restored.unchanged)
            self.assertTrue(svc._worker_last_had_thumbnails)
            self.assertTrue(any(len(row.row.fish_png) > 50 for row in restored.recognized))
        finally:
            svc.shutdown()

    def test_windows_topmost_heartbeat_on_unchanged_ticks(self) -> None:
        shop_frame, geom, ocr, matcher = self._make_shop_fixture()
        svc = ShopHudService(ocr_engine=ocr, hotkey_backend=FakeHotkeyBackend())
        try:
            svc._enabled = True
            svc._scanning = True
            svc._shop_open = True
            svc._last_topmost_at = 0.0
            calls = []

            def fake_reassert() -> None:
                calls.append(1)
                svc._last_topmost_at = time.monotonic()

            svc._reassert_win_topmost = fake_reassert
            outcome = _TickOutcome(
                shop_open=True, unchanged=True, geometry=geom,
                game_running=True, epoch=svc._worker_epoch,
            )
            svc._on_tick(outcome)
            self.assertEqual(len(calls), 1)
            svc._on_tick(outcome)
            self.assertEqual(len(calls), 1)
            svc._last_topmost_at = time.monotonic() - 1.0
            svc._on_tick(outcome)
            self.assertEqual(len(calls), 2)
        finally:
            svc.shutdown()

    def test_clean_capture_settle_retry_blocks_immediate_poll(self) -> None:
        svc = ShopHudService(
            ocr_engine=FakeOcrEngine([]), hotkey_backend=FakeHotkeyBackend()
        )
        capture = MagicMock()
        capture.is_ready.return_value = True
        svc._capture = capture
        svc._capture_custom = True
        try:
            svc._enabled = True
            svc._scanning = True
            svc._push_capable = True
            svc._clean_capture_pending = True
            svc._last_arrival_at = time.monotonic()
            scheduled = []
            with patch("fishao_market.shop.service.QTimer.singleShot", lambda ms, fn: scheduled.append((ms, fn))):
                svc._poll()
            self.assertEqual(len(scheduled), 1)
            self.assertEqual(scheduled[0][0], 30)
            self.assertFalse(svc._worker_busy)
            self.assertTrue(svc._settle_scheduled)
            # After the settle window passes the retry polls for real.
            svc._last_arrival_at = time.monotonic() - 1.0
            with patch.object(svc, "_poll") as poll_spy:
                svc._retry_settled_poll()
            poll_spy.assert_called_once()
        finally:
            svc.shutdown()

    def test_wayland_redundant_present_is_skipped(self) -> None:
        class FakeOverlay:
            available: bool = True

            def __init__(self) -> None:
                self.shown = 0

            def show_argb(
                self,
                raw: bytes,
                x: int,
                y: int,
                w: int,
                h: int,
                monitor_x: int | None = None,
                monitor_y: int | None = None,
            ) -> bool:
                self.shown += 1
                return True

            def hide(self) -> None:
                pass

            def close(self) -> None:
                pass

        overlay = FakeOverlay()
        svc = ShopHudService(ocr_engine=FakeOcrEngine([]), wayland_overlay=overlay)
        try:
            svc._shop_open = True
            svc._present_wayland()
            svc._present_wayland()
            self.assertEqual(overlay.shown, 1)
            svc.set_hud_opacity(90)
            self.assertEqual(overlay.shown, 2)
        finally:
            svc.shutdown()

    def test_hud_opacity_clamping_and_live_update(self) -> None:
        svc = ShopHudService(ocr_engine=FakeOcrEngine([]), hotkey_backend=FakeHotkeyBackend())
        try:
            self.assertEqual(svc.hudOpacity, 100)
            svc.set_hud_opacity(10)
            self.assertEqual(svc.hudOpacity, 30)
            svc.set_hud_opacity(150)
            self.assertEqual(svc.hudOpacity, 100)
            svc.setHudOpacity(55)
            self.assertEqual(svc.hudOpacity, 55)
            emissions = []
            svc.hudOpacityChanged.connect(lambda: emissions.append(1))
            svc.set_hud_opacity(55)
            self.assertEqual(emissions, [])
            svc.set_hud_opacity(70)
            self.assertEqual(emissions, [1])
        finally:
            svc.shutdown()

    def test_renderer_opacity_reduces_alpha_and_clamps(self) -> None:
        from fishao_market.shop.analyzer import HudRow

        row = HudRow(16, "Barbel", 1, False, 28, 10, 54, False, "10 FB", "95 %", "54 FB", b"",
                     score_value=95.0, compact_range_text="10–54", overlay_tier="high")
        headers = {"fish": "Ryba", "min": "Min", "score": "Výhodnost", "max": "Max"}
        full = render_hud_image([row], 412, 200, headers, opacity=1.0)
        half = render_hud_image([row], 412, 200, headers, opacity=0.5)
        clamped = render_hud_image([row], 412, 200, headers, opacity=0.05)
        self.assertEqual(full.pixelColor(2, 2).alpha(), 255)
        self.assertLess(half.pixelColor(2, 2).alpha(), full.pixelColor(2, 2).alpha())
        self.assertGreater(half.pixelColor(2, 2).alpha(), 100)
        # Opacity is clamped to the 30% floor.
        self.assertGreater(clamped.pixelColor(2, 2).alpha(), 0)
        self.assertLess(clamped.pixelColor(2, 2).alpha(), half.pixelColor(2, 2).alpha())
        # Overlay styles honour opacity too.
        overlay_half = render_hud_image([row], 480, 120, headers,
                                        style="inline_pills", opacity=0.5)
        overlay_full = render_hud_image([row], 480, 120, headers,
                                        style="inline_pills", opacity=1.0)
        def max_alpha(img: QImage) -> int:
            return max(img.pixelColor(x, y).alpha()
                       for y in range(0, img.height(), 3) for x in range(0, img.width(), 3))
        self.assertLess(max_alpha(overlay_half), max_alpha(overlay_full))

    def test_overlay_tier_threshold_90_shiny_prefix_and_corner_badge_color(self) -> None:
        from fishao_market.shop.analyzer import HudRow
        from fishao_market.shop.renderer import _format_overlay_pct, _tier_for_score

        self.assertEqual(_tier_for_score(87.0), "mid")
        self.assertEqual(_tier_for_score(89.9), "mid")
        self.assertEqual(_tier_for_score(90.0), "high")
        self.assertEqual(_tier_for_score(65.0), "mid")
        self.assertEqual(_tier_for_score(64.0), "low")

        # Analyzer agrees: band 10-28, so 25 is mid and 27 crosses 90 %.
        fish = Fish(16, "Parma obecná", "Barbel", (10, 20), (10, 28), 20, 4,
                    "2026-01-04", today=20, previous=20)
        dummy_row = DetectedRow(Rect(0, 0, 400, 50), b"", None)
        for live_price, expected_tier in ((25, "mid"), (27, "high")):
            recognized = [RecognizedRow(dummy_row, 16, "Barbel", 1, False, live_price)]
            rows = build_hud_rows(recognized, {16: fish}, {}, "cs")
            self.assertEqual(rows[0].overlay_tier, expected_tier, live_price)

        shiny = HudRow(16, "Barbel", 1, True, 28, 10, 54, False, "10 FB", "95 %", "54 FB", b"",
                       score_value=95.0, compact_range_text="10–54", overlay_tier="high")
        plain = HudRow(16, "Barbel", 1, False, 28, 10, 54, False, "10 FB", "95 %", "54 FB", b"",
                       score_value=95.0, compact_range_text="10–54", overlay_tier="high")
        self.assertEqual(_format_overlay_pct(shiny), "★ 95%")
        self.assertEqual(_format_overlay_pct(plain), "95%")
        for style in ("inline_pills", "corner_gauge", "floating_tabs"):
            img = render_hud_image([shiny], 480, 120,
                                   {"fish": "Ryba", "min": "Min", "score": "Výhodnost", "max": "Max"},
                                   style=style)
            self.assertGreater(
                sum(1 for y in range(0, img.height(), 3) for x in range(0, img.width(), 3)
                    if img.pixelColor(x, y).alpha() > 0), 20, style)

        # Corner-gauge badge is the solid sampled mid fill, not the bar fill.
        mid = HudRow(16, "Barbel", 1, False, 20, 10, 54, False, "10 FB", "75 %", "54 FB", b"",
                     score_value=75.0, compact_range_text="10–54", overlay_tier="mid")
        gauge = render_hud_image([mid], 480, 343,
                                 {"fish": "Ryba", "min": "Min", "score": "Výhodnost", "max": "Max"},
                                 style="corner_gauge")
        # Badge interior near its top-left corner.
        badge_color = gauge.pixelColor(9, 24)
        self.assertEqual(badge_color.name(), "#e89f28")
        self.assertNotEqual(badge_color.name(), "#e5b34c")

    def test_overlay_redesign_pill_arrows_geometry_and_colors(self) -> None:
        from fishao_market.shop.analyzer import HudRow
        from fishao_market.shop.renderer import _format_pill_pct, _format_overlay_pct

        def make(
            score: float,
            tier: str,
            shiny: bool = False,
            live_price: int = 39,
            rng: str = "22–54",
        ) -> HudRow:
            return HudRow(16, "Barbel", 1, shiny, live_price, 22, 54, tier == "high" and False,
                          "22 FB", "x", "54 FB", b"", score_value=score,
                          compact_range_text=rng, overlay_tier=tier)

        # Pill formatter: arrows by tier, star prefix when shiny; overlay pct unchanged.
        self.assertEqual(_format_pill_pct(make(100, "high"), "high"), "▲ 100%")
        self.assertEqual(_format_pill_pct(make(100, "high", True), "high"), "★ ▲ 100%")
        self.assertEqual(_format_pill_pct(make(72, "mid"), "mid"), "72%")
        self.assertEqual(_format_pill_pct(make(72, "mid", True), "mid"), "★ 72%")
        self.assertEqual(_format_pill_pct(make(55, "low"), "low"), "▼ 55%")
        self.assertEqual(_format_pill_pct(make(55, "low", True), "low"), "★ ▼ 55%")
        self.assertEqual(_format_overlay_pct(make(55, "low", True)), "★ 55%")

        rows = [make(100, "high"), make(72, "mid"), make(55, "low")]
        headers = {"fish": "Ryba", "min": "Min", "score": "Výhodnost", "max": "Max"}

        # inline_pills: upper pill (0.507..0.586, 0.16..0.53 of row) + plain range below.
        img = render_hud_image(rows, 480, 147, headers, style="inline_pills")
        for idx, fill in enumerate(("#dff6ea", "#fef1d1", "#fde2df")):
            ry = idx * 49
            self.assertEqual(img.pixelColor(248, ry + 11).name(), fill, idx)
            # Nothing painted above the pill or at the range corners (no box).
            self.assertEqual(img.pixelColor(257, ry + 3).alpha(), 0, idx)
            self.assertEqual(img.pixelColor(235, ry + 29).alpha(), 0, idx)
            painted = sum(
                1 for y in range(ry + 28, ry + 42) for x in range(230, 285)
                if img.pixelColor(x, y).alpha() > 0
            )
            self.assertGreater(painted, 20, idx)

        # Pass 2: the pill starts cleanly right of the longest fish names
        # (``Ostenec sargasový`` ends at 0.506 of the list width).
        first_painted = min(
            x for x in range(480)
            if any(img.pixelColor(x, y).alpha() > 0 for y in range(8, 26))
        )
        self.assertGreaterEqual(first_painted, round(480 * 0.507) - 1)
        first_fill = min(
            x for x in range(480) if img.pixelColor(x, 17).name() == "#dff6ea"
        )
        self.assertGreaterEqual(first_fill, round(480 * 0.506))

        # Pass 2: crisp vector triangles in high/low pills are far shorter
        # than the digit glyphs; the mid pill has no triangle group.
        big = render_hud_image(rows, 960, 294, headers, style="inline_pills")

        def _fg_groups(
            image: QImage,
            row_idx: int,
            fg_hex: str,
            width: int = 960,
            row_h: int = 98,
        ) -> list[tuple[int, int]]:
            ry = row_idx * row_h
            x0 = round(width * 0.507)
            x1 = round(width * 0.586)
            fr, fg_c, fb = (int(fg_hex[i:i + 2], 16) for i in (1, 3, 5))

            def _is_fg(color: QColor) -> bool:
                return (
                    color.alpha() > 200
                    and abs(color.red() - fr) + abs(color.green() - fg_c)
                    + abs(color.blue() - fb) < 90
                )

            cols = {}
            for x in range(x0, x1):
                ys = [y - ry for y in range(ry, ry + row_h) if _is_fg(image.pixelColor(x, y))]
                if ys:
                    cols[x] = (min(ys), max(ys))
            groups = []
            current = None
            for x in sorted(cols):
                if current is None or x - current[-1] > 2:
                    current = [x]
                    groups.append(current)
                else:
                    current.append(x)
            return [
                (g[-1] - g[0] + 1,
                 max(cols[x][1] for x in g) - min(cols[x][0] for x in g) + 1)
                for g in groups
            ]

        for idx, fg_hex in enumerate(("#115e43", "#6f4908", "#8c2b29")):
            groups = _fg_groups(big, idx, fg_hex)
            self.assertGreaterEqual(len(groups), 2, (idx, groups))
            digit_h = max(h for _, h in groups[1:])
            if idx == 1:
                # Mid: first group is a digit, as tall as the other digits.
                self.assertGreaterEqual(groups[0][1], digit_h * 0.75, groups)
            else:
                # High/low: first group is the compact vector triangle.
                self.assertLess(groups[0][1], digit_h * 0.75, groups)
                self.assertGreaterEqual(groups[0][1], 4, groups)

        # corner_gauge: compact solid badge, "(range)" by the price, slim bottom bar.
        img = render_hud_image(rows, 480, 147, headers, style="corner_gauge")
        for idx, fill in enumerate(("#4ba35f", "#e89f28", "#df6557")):
            ry = idx * 49
            # Sample the solid fill in the badge's left padding, clear of the
            # centered white label (font metrics differ between Linux/Windows).
            self.assertEqual(img.pixelColor(6, ry + 9).name(), fill, idx)
            bar_y = ry + round(49 * 0.858)
            self.assertEqual(img.pixelColor(125, bar_y).name(),
                             ("#5ba362", "#e5b34c", "#d57363")[idx], idx)
            if idx > 0:
                self.assertEqual(img.pixelColor(465, bar_y).name(), "#e2d7c3", idx)
            # Parenthesized range pixels sit right of a 2-digit price (starts 0.453*W).
            painted = sum(
                1 for y in range(ry + 25, ry + 40) for x in range(round(480 * 0.453), round(480 * 0.584))
                if img.pixelColor(x, y).alpha() > 0
            )
            self.assertGreater(painted, 10, idx)

        # floating_tabs: crisp pill palette inside the cream tab.
        img = render_hud_image(rows, 180, 147, headers, style="floating_tabs")
        for idx, fill in enumerate(("#d6f5e8", "#fdf0d0", "#fbe2e2")):
            ry = idx * 49
            self.assertEqual(img.pixelColor(30, ry + 24).name(), fill, idx)
            self.assertEqual(img.pixelColor(0, ry + 1).alpha(), 0, idx)

        # floating_tabs window is compact: ~0.170 * frame width (floor 108px).
        frame = _make_synthetic_shop_frame(1920, 1080)
        geom = detect_shop_geometry(frame)
        assert geom is not None
        rect = compute_hud_rect(0, 0, geom, 7, dpr=1.0, style="floating_tabs")
        self.assertEqual(rect.width, max(108, round(geom.frame.width * 0.170)))
        self.assertLess(rect.width, round(geom.frame.width * 0.34))

        # Footprints mirror the Pass 2 geometry (pill right of fish names,
        # range mask right of prices and nudged up with the range text).
        lb = geom.list_box
        pills = overlay_footprint_rects("inline_pills", lb, 7)
        self.assertEqual(pills[0].x, max(0, round(lb.width * 0.501) - 3))
        self.assertEqual(pills[0].right, min(lb.width, round(lb.width * 0.592) + 3))
        gauge = overlay_footprint_rects("corner_gauge", lb, 7)
        self.assertEqual(len(gauge), 21)
        range_rect = gauge[1]
        self.assertEqual(range_rect.x, max(0, round(lb.width * 0.444) - 2))
        self.assertEqual(range_rect.right, min(lb.width, round(lb.width * 0.586) + 2))
        self.assertTrue(all(r.x >= round(lb.width * 0.501) - 3 for r in pills))
        row_h_lb = round(lb.height / 7)
        self.assertEqual(range_rect.y, max(0, round(row_h_lb * 0.49) - 2))

        # QML mirrors the Python pill formatting, palettes and Pass 2 geometry.
        qml = (Path(__file__).resolve().parents[1]
               / "fishao_market" / "ui" / "qml" / "ShopHudWindow.qml").read_text(encoding="utf-8")
        for token in ('"▲ "', '"▼ "', "#dff6ea", "#e89f28", "#e2d7c3", "#d6f5e8",
                      "#a45817", "0.507", "0.586", "0.858", "HorizontalFit",
                      "#9cd5b7", "#e4cb8e", "#e3b0aa", "Canvas", "pillDigits",
                      "clearRect", "requestPaint()", "0.235", "0.062", "0.515"):
            self.assertIn(token, qml)
        self.assertNotIn("0.492", qml)

    def test_shop_hud_service_wires_row_ocr_cache(self) -> None:
        from fishao_market.shop.ocr import RowOcrCache

        svc = ShopHudService(ocr_engine=FakeOcrEngine([]), hotkey_backend=FakeHotkeyBackend())
        try:
            self.assertIsInstance(svc._worker_ocr_cache, RowOcrCache)
            svc._worker_ocr_cache.put_price(b"digest", 123)
            self.assertEqual(svc._worker_ocr_cache.get_price(b"digest"), 123)
            svc._stop_scanning()
            self.assertIsNone(svc._worker_ocr_cache.get_price(b"digest"))
            self.assertEqual(len(svc._worker_ocr_cache), 0)
        finally:
            svc.shutdown()

    def test_reset_capture_selection_and_diagnostics_text(self) -> None:
        from fishao_market.shop.analyzer import HudRow

        with tempfile.TemporaryDirectory() as tmp:
            backend = LinuxCaptureBackend(Path(tmp))
            token = Path(tmp) / "screencast_token"
            token.write_text("tok", encoding="utf-8")
            svc = ShopHudService(
                capture_backend=backend,
                ocr_engine=FakeOcrEngine([]),
                hotkey_backend=FakeHotkeyBackend(),
            )
            try:
                svc.set_language("en", strings("en"))
                self.assertEqual(svc.diagnosticsText, "")
                with patch.dict(os.environ, {"WAYLAND_DISPLAY": "wayland-1", "XDG_SESSION_TYPE": "wayland"}):
                    self.assertTrue(svc.captureResetAvailable)
                self.assertTrue(svc.resetCaptureSelection())
                self.assertFalse(token.exists())
                self.assertEqual(svc._status_key, "hud_capture_reset")

                svc._enabled = True
                svc._scanning = True
                self.assertIn("QML", svc.diagnosticsText)
                svc._shop_open = True
                svc._visible_row_count = 7
                svc._hud_rows = [
                    HudRow(16, "Barbel", 3, False, 23, None, None, False, "—", "—", "—", b""),
                    HudRow(0, "", None, False, None, None, None, False, "—", "—", "—", b""),
                ]
                self.assertIn("1/7", svc.diagnosticsText)
            finally:
                svc.shutdown()

    def test_wayland_overlay_footprint_masking_then_clean_capture_repaints(self) -> None:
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
            available: bool = True

            def __init__(self) -> None:
                self.shown: list[tuple[bytes, int, int, int, int]] = []
                self.hide_calls = 0

            def show_argb(
                self,
                raw: bytes,
                x: int,
                y: int,
                w: int,
                h: int,
                monitor_x: int | None = None,
                monitor_y: int | None = None,
            ) -> bool:
                self.shown.append((bytes(raw), x, y, w, h))
                return True

            def hide(self) -> None:
                self.hide_calls += 1

            def close(self) -> None:
                pass

        overlay = FakeWaylandOverlay()
        svc = ShopHudService(ocr_engine=ocr, wayland_overlay=overlay)
        try:
            svc.update_catalog_data(_sample_catalog(), [], "en", strings("en"))
            svc.set_hud_style("inline_pills")
            first = svc.process_frame(CapturedFrame(shop_frame), matcher)
            self.assertTrue(first.shop_open)
            self.assertEqual(ocr.calls, 2)
            svc._enabled = True
            svc._scanning = True
            svc._shop_open = True

            # The Wayland overlay itself is composited into the capture, but
            # only inside the pill footprint: masked grids must skip it on the
            # very first contaminated frame (no wasted re-baseline tick).
            lb = geom.list_box
            footprint = overlay_footprint_rects("inline_pills", lb, 7)
            self.assertTrue(footprint)
            painted = shop_frame.copy()
            for rect in footprint:
                painted[
                    lb.y + rect.y:lb.y + rect.bottom,
                    lb.x + rect.x:lb.x + rect.right,
                ] = (220, 252, 231)
            svc._overlay_present_in_capture = True
            svc._wayland_overlay_present = True
            idle = svc.process_frame(CapturedFrame(painted), matcher)
            self.assertTrue(idle.shop_open)
            self.assertTrue(idle.unchanged)
            self.assertTrue(idle.skipped_unchanged)
            self.assertFalse(idle.needs_clean_capture)
            self.assertEqual(ocr.calls, 2)

            # A real change outside the footprint asks for a clean capture.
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

            svc._on_tick(dirty)
            self.assertTrue(svc._clean_capture_pending)
            self.assertGreaterEqual(overlay.hide_calls, 1)
            self.assertFalse(svc._wayland_overlay_drawn)

            # Same real change without the painted overlay: OCR reruns cleanly.
            clean = changed.copy()
            for rect in footprint:
                clean[
                    lb.y + rect.y:lb.y + rect.bottom,
                    lb.x + rect.x:lb.x + rect.right,
                ] = shop_frame[
                    lb.y + rect.y:lb.y + rect.bottom,
                    lb.x + rect.x:lb.x + rect.right,
                ]
            outcome = svc.process_frame(CapturedFrame(clean), matcher)
            self.assertTrue(outcome.shop_open)
            self.assertFalse(outcome.needs_clean_capture)
            self.assertFalse(outcome.unchanged)
            self.assertEqual(ocr.calls, 3)

            svc._on_tick(outcome)
            self.assertFalse(svc._clean_capture_pending)
            self.assertTrue(svc._wayland_overlay_drawn)
            self.assertTrue(overlay.shown)
        finally:
            svc.shutdown()


class WaylandPortalAppIdTests(unittest.TestCase):
    def test_ensure_portal_desktop_entry_creates_once_and_preserves_existing(self) -> None:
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

    def test_bound_shortcut_trigger_extraction(self) -> None:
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

    def test_wayland_hotkey_always_binds_shortcuts_and_delivers_activated(self) -> None:
        import sys
        import types
        from unittest import mock

        from fishao_market.shop.platform import hotkey

        calls = []
        fired = []
        session_path = "/org/freedesktop/portal/desktop/session/1_1/s_test"

        class FakeHeader:
            def __init__(self, msg_type: str, fields: dict[int, str]) -> None:
                self.message_type = msg_type
                self.fields = fields

        class FakeMsg:
            def __init__(
                self, msg_type: str, fields: dict[int, str], body: tuple[object, ...]
            ) -> None:
                self.header = FakeHeader(msg_type, fields)
                self.body = body

        class FakeMessageType:
            method_return: str = "method_return"
            signal: str = "signal"

        class FakeMatchRule:
            def __init__(self, **kwargs: object) -> None:
                self.kwargs = kwargs

            def serialise(self) -> str:
                return ",".join(f"{k}={v}" for k, v in sorted(self.kwargs.items()))

        class FakeConn:
            unique_name: str = ":1.1"

            def __init__(self) -> None:
                self.closed = False
                self._delivered = False

            def send_and_get_reply(self, msg: object) -> FakeMsg:
                return FakeMsg(FakeMessageType.method_return, {}, ())

            def send(self, msg: object) -> None:
                return None

            def receive(self, timeout: float = 0.5) -> FakeMsg:
                if not self._delivered:
                    self._delivered = True
                    return FakeMsg(
                        FakeMessageType.signal,
                        {2: "org.freedesktop.portal.GlobalShortcuts", 3: "Activated"},
                        (session_path, "toggle-hud", 0, {}),
                    )
                raise TimeoutError

            def close(self) -> None:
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

        def fake_portal_request(
            conn: object,
            portal: object,
            dbus_daemon: object,
            method: str,
            signature: str,
            body: tuple[object, ...],
            token: str,
            timeout: float = 90.0,
        ) -> tuple[int, dict[str, object]]:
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

        def on_activated() -> None:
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


class ReviewRegressionTests(unittest.TestCase):
    def test_clean_settle_max_deadline_prevents_60fps_starvation(self) -> None:
        import time

        from fishao_market.shop.service import ShopHudService

        svc = ShopHudService(hotkey_backend=FakeHotkeyBackend())
        try:
            svc._push_capable = True
            svc._clean_capture_pending = True
            now = time.monotonic()
            svc._last_arrival_at = now - 0.01  # 10 ms ago (< 60 ms settle)
            svc._clean_pending_since = now - 0.05  # 50 ms pending (< 250 ms max)
            self.assertTrue(svc._should_defer_clean_settle(now))

            # Past CLEAN_MAX_SETTLE_MS: must stop deferring even at 60 fps.
            svc._clean_pending_since = now - 0.30
            self.assertFalse(svc._should_defer_clean_settle(now))
        finally:
            svc.shutdown()

    def test_clean_watermark_timeout_recovers_overlay(self) -> None:
        import time

        from fishao_market.shop.detector import Rect, ShopGeometry
        from fishao_market.shop.service import ShopHudService, _TickOutcome

        svc = ShopHudService(hotkey_backend=FakeHotkeyBackend())
        try:
            svc._enabled = True
            svc._scanning = True
            svc._shop_open = True
            svc._clean_capture_pending = True
            svc._overlay_suppressed = True
            svc._clean_pending_since = time.monotonic() - (svc.CLEAN_WATERMARK_TIMEOUT_S + 0.5)
            geom = ShopGeometry(
                Rect(10, 10, 500, 400), Rect(20, 80, 480, 300), Rect(10, 10, 500, 60), 1280, 720
            )
            outcome = _TickOutcome(
                shop_open=True,
                geometry=geom,
                needs_clean_capture=True,
                epoch=svc._worker_epoch,
            )
            svc._handle_tick(outcome)
            self.assertFalse(svc._clean_capture_pending)
            self.assertFalse(svc._overlay_suppressed)
        finally:
            svc.shutdown()

    def test_clean_capture_watermark_hides_before_reading_latest_seq(self) -> None:
        from fishao_market.shop.service import ShopHudService, _TickOutcome

        order = []

        class FakeOverlay:
            available: bool = False

            def hide(self) -> None:
                order.append("hide")

            def close(self) -> None:
                pass

        class FakeCapture:
            def latest_seq(self) -> int:
                order.append("latest")
                return 50

        svc = ShopHudService(
            ocr_engine=FakeOcrEngine([]),
            wayland_overlay=FakeOverlay(),
            hotkey_backend=FakeHotkeyBackend(),
        )
        try:
            svc._capture = FakeCapture()
            svc._enabled = True
            svc._scanning = True
            svc._shop_open = True
            outcome = _TickOutcome(
                shop_open=True,
                needs_clean_capture=True,
                frame_seq=10,
                epoch=svc._worker_epoch,
            )
            svc._handle_tick(outcome)
            self.assertEqual(order, ["hide", "latest"])
            self.assertEqual(svc._clean_after_seq, 50)
            self.assertEqual(svc._worker_clean_after_seq, 50)
            self.assertTrue(svc._clean_capture_pending)
        finally:
            svc.shutdown()

    def test_present_wayland_tracks_surface_creation_for_map_grace(self) -> None:
        import time as _time

        from fishao_market.shop.service import ShopHudService

        class FakeOverlay:
            available: bool = True

            def __init__(self) -> None:
                self.created = _time.monotonic()
                self.shown = 0

            @property
            def last_surface_created_at(self) -> float:
                return self.created

            def show_argb(
                self,
                raw: bytes,
                x: int,
                y: int,
                w: int,
                h: int,
                monitor_x: int | None = None,
                monitor_y: int | None = None,
            ) -> bool:
                self.shown += 1
                return True

            def hide(self) -> None:
                pass

            def close(self) -> None:
                pass

        overlay = FakeOverlay()
        svc = ShopHudService(ocr_engine=FakeOcrEngine([]), wayland_overlay=overlay)
        try:
            svc._shop_open = True
            svc._hud_style = "inline_pills"
            svc._present_wayland()
            self.assertEqual(svc._wayland_map_seen_at, overlay.created)
            self.assertAlmostEqual(
                svc._worker_map_grace_until,
                overlay.created + svc.WAYLAND_MAP_ANIMATION_GRACE_S,
                places=6,
            )
            # Same surface creation must not extend the grace window.
            svc._last_wayland_present_key = None
            svc._present_wayland()
            self.assertAlmostEqual(
                svc._worker_map_grace_until,
                overlay.created + svc.WAYLAND_MAP_ANIMATION_GRACE_S,
                places=6,
            )
        finally:
            svc.shutdown()

    def test_x11_linux_backend_is_not_classified_as_push_streaming(self) -> None:
        from fishao_market.shop.platform.linux import LinuxCaptureBackend
        from fishao_market.shop.service import ShopHudService

        backend = LinuxCaptureBackend()
        backend._use_x11 = False
        self.assertTrue(ShopHudService._supports_push(backend))
        backend._use_x11 = True
        self.assertFalse(ShopHudService._supports_push(backend))

    def test_windows_wda_monitor_fallback_keeps_overlay_marked_captured(self) -> None:
        from unittest import mock

        from fishao_market.shop.platform import windows as win_platform
        from fishao_market.shop.service import ShopHudService

        fake_u32 = mock.MagicMock()
        # WDA_EXCLUDEFROMCAPTURE fails, WDA_MONITOR succeeds -> "monitor"
        fake_u32.SetWindowDisplayAffinity.side_effect = [0, 1]
        self.assertEqual(win_platform.exclude_from_capture_mode(42, user32=fake_u32), "monitor")

        svc = ShopHudService(hotkey_backend=FakeHotkeyBackend())
        try:
            svc._hud_style = "inline_pills"
            svc._shop_open = True
            svc._win_affinity_applied = True
            svc._win_capture_excluded = False
            with mock.patch("fishao_market.shop.service.sys.platform", "win32"):
                svc._refresh_overlay_present()
                self.assertTrue(svc._overlay_present_in_capture)
                svc._win_capture_excluded = True
                svc._refresh_overlay_present()
                self.assertFalse(svc._overlay_present_in_capture)
        finally:
            svc.shutdown()

    def test_reset_capture_selection_does_not_report_reset_when_clear_fails(self) -> None:
        from fishao_market.shop.service import ShopHudService

        class NoopCapture:
            def start(
                self,
                on_ready: Callable[[], None] | None = None,
                on_error: Callable[[str], None] | None = None,
            ) -> None:
                pass

            def stop(self) -> None:
                pass

            def is_ready(self) -> bool:
                return False

            def game_state(self) -> GameWindowInfo | None:
                return None

            def grab_frame(self) -> CapturedFrame | None:
                return None

            def clear_saved_selection(self) -> bool:
                return False

        svc = ShopHudService(capture_backend=NoopCapture(), hotkey_backend=FakeHotkeyBackend())
        try:
            svc._status_key = "hud_ready"
            self.assertFalse(svc.resetCaptureSelection())
            self.assertEqual(svc._status_key, "hud_ready")
        finally:
            svc.shutdown()


if __name__ == "__main__":
    unittest.main()
