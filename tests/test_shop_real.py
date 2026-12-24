"""Regression tests against a real screenshot of the redesigned 7-row shop.

The fixture is a raw in-game capture (no HUD) contributed with the HUD update.
Synthetic frames still exercise edge cases cheaply; these tests guard the real
font, row rhythm, colours and unit-price placement.
"""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from fishao_market.shop import (
    FishMatcher,
    HudRow,
    OcrBox,
    RapidOcrEngine,
    build_hud_rows,
    compute_hud_rect,
    detect_shop_geometry,
    extract_rows_with_ocr,
    segment_shop_rows,
)
from fishao_market.shop.detector import geometry_still_valid
from fishao_market.shop.platform.base import CapturedFrame
from fishao_market.shop.service import ShopHudService, physical_to_logical
from fishao_market.store import Fish, Store
from fishao_market.types import ImageArray


FIXTURE: Path = Path(__file__).with_name("fixtures") / "shop-new-7rows.png"
EXPECTED_IDS: tuple[int, ...] = (85, 90, 16, 64, 58, 1116, 73)
EXPECTED_PRICES: tuple[int, ...] = (39, 32, 28, 19, 19, 18, 16)


def _catalog() -> list[Fish]:
    seed_path = Path(__file__).parents[1] / "fishao_market" / "seed.json"
    seed = json.loads(seed_path.read_text(encoding="utf-8"))
    return [Fish(row[0], row[1], row[2], None, None, None, 0, None) for row in seed["catalog"]]


def _load_frame() -> ImageArray:
    return np.asarray(Image.open(FIXTURE).convert("RGB"))


class RealShopFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rgb = _load_frame()
        geom = detect_shop_geometry(cls.rgb)
        assert geom is not None, "real 7-row shop frame was not detected"
        cls.geom = geom
        cls.rows = segment_shop_rows(cls.rgb, geom)

    def test_real_shop_detects_seven_rows(self) -> None:
        self.assertEqual(len(self.rows), 7)
        expected_row_h = self.geom.list_box.height / 7.0
        for index, row in enumerate(self.rows):
            with self.subTest(row=index):
                self.assertAlmostEqual(row.row_rect.height, expected_row_h, delta=2.0)
                self.assertIsNotNone(row.price_box)
                assert row.price_box is not None
                self.assertGreater(row.price_box.width, self.geom.list_box.width * 0.05)
                self.assertLess(row.price_box.width, self.geom.list_box.width * 0.20)
                self.assertGreater(row.price_box.x, self.geom.list_box.width * 0.30)
                self.assertLess(row.price_box.right, self.geom.list_box.width * 0.62)
                self.assertGreater(len(row.fish_png), 50)

    def test_real_shop_scales_across_resolutions(self) -> None:
        image = Image.fromarray(self.rgb)
        for width, height in ((1280, 720), (1366, 768), (1600, 900), (1920, 1080), (2560, 1440), (3440, 1440), (3840, 2160)):
            with self.subTest(size=(width, height)):
                resized = np.asarray(image.resize((width, height), Image.Resampling.LANCZOS))
                geom = detect_shop_geometry(resized)
                self.assertIsNotNone(geom)
                assert geom is not None
                rows = segment_shop_rows(resized, geom)
                self.assertEqual(len(rows), 7)

    def test_real_shop_ocr_matches_fish_and_unit_prices(self) -> None:
        matcher = FishMatcher(_catalog())
        recognized = extract_rows_with_ocr(
            self.rgb, self.geom, self.rows, RapidOcrEngine(), matcher
        )
        self.assertEqual([row.fish_id for row in recognized], list(EXPECTED_IDS))
        self.assertEqual([row.live_price for row in recognized], list(EXPECTED_PRICES))

    def test_real_hud_rows_populate_overlay_fields_and_render_all_styles(self) -> None:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QGuiApplication

        from fishao_market.shop.renderer import render_hud_image

        QGuiApplication.instance() or QGuiApplication([])

        matcher = FishMatcher(_catalog())
        recognized = extract_rows_with_ocr(
            self.rgb, self.geom, self.rows, RapidOcrEngine(), matcher
        )
        self.assertEqual([row.fish_id for row in recognized], list(EXPECTED_IDS))

        # Production valuation data comes from the offline seed Store. The seed
        # is catalog-only, so valuation uses the bundled defaults like the app.
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / "fishao.sqlite3")
            try:
                normal = {fish.id: fish for fish in store.summaries(0)}
                meta = store.fish_meta()
                factors = store.fish_factors()
                baits = store.fish_baits()
                config = store.custom_estimate_config()
                locations = store.locations()
                fish_locations = store.fish_locations()
            finally:
                store.close()

        hud_rows = build_hud_rows(
            recognized, normal, {}, "en", meta, factors, config, baits, {},
            locations, fish_locations, row_count=7)
        self.assertEqual([row.fish_id for row in hud_rows], list(EXPECTED_IDS))
        for row, price in zip(hud_rows, EXPECTED_PRICES):
            with self.subTest(fish_id=row.fish_id):
                self.assertEqual(row.live_price, price)
                self.assertIsNotNone(row.score_value)
                assert row.score_value is not None
                self.assertGreaterEqual(row.score_value, 0.0)
                self.assertLessEqual(row.score_value, 100.0)
                expected_tier = (
                    "high" if row.score_value >= 85.0
                    else "mid" if row.score_value >= 65.0
                    else "low"
                )
                self.assertEqual(row.overlay_tier, expected_tier)
                self.assertTrue(row.compact_range_text)
                self.assertIn("–", row.compact_range_text)
                self.assertEqual(row.to_qml_dict()["overlayTier"], expected_tier)
                self.assertEqual(
                    row.to_qml_dict()["compactRangeText"], row.compact_range_text
                )

        headers = {"fish": "Fish", "min": "Min", "score": "Score", "max": "Max"}
        for style in ("inline_pills", "corner_gauge", "floating_tabs"):
            with self.subTest(style=style):
                rect = compute_hud_rect(0, 0, self.geom, row_count=7, style=style)
                img = render_hud_image(hud_rows, rect.width, rect.height, headers, style=style)
                self.assertFalse(img.isNull())
                self.assertEqual((img.width(), img.height()), (rect.width, rect.height))
                painted = sum(
                    1
                    for y in range(0, img.height(), 8)
                    for x in range(0, img.width(), 8)
                    if img.pixelColor(x, y).alpha() > 0
                )
                self.assertGreater(painted, 20)
                self.assertEqual(img.pixelColor(0, 0).alpha(), 0)
                self.assertEqual(img.pixelColor(img.width() - 1, 0).alpha(), 0)

    def test_real_shop_survives_hud_overlay(self) -> None:
        frame = self.rgb.copy()
        hud = compute_hud_rect(0, 0, self.geom, row_count=7)
        frame[hud.y:hud.bottom, hud.x:hud.right] = (158, 92, 34)
        frame[hud.y + 6:hud.bottom - 6, hud.x + 6:hud.right - 6] = (248, 241, 224)
        self.assertTrue(geometry_still_valid(frame, self.geom))

    def test_rejects_gameplay_frame(self) -> None:
        self.assertIsNone(detect_shop_geometry(np.full((1080, 1920, 3), (30, 60, 80), dtype=np.uint8)))


class ScriptedShopOcr:
    """Deterministic OCR double for row-slot and fast-path tests."""

    def __init__(
        self, names: list[str], prices: list[str], title: str = "NAŠE DNEŠNÍ CENY"
    ) -> None:
        self.names = names
        self.prices = prices
        self.title = title
        self.read_calls = 0
        self.line_calls = 0

    def read(self, rgb: ImageArray) -> list[OcrBox]:
        self.read_calls += 1
        if self.read_calls == 1:
            return [OcrBox(0, 0, 10, 10, self.title, 0.99)]
        return []

    def read_lines(self, images: list[ImageArray]) -> list[str]:
        self.line_calls += 1
        return list(self.names) + list(self.prices)


class RealShopServiceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rgb = _load_frame()
        geom = detect_shop_geometry(cls.rgb)
        assert geom is not None
        cls.geom = geom
        cls.rows = segment_shop_rows(cls.rgb, geom)
        cls.catalog = _catalog()
        cls.matcher = FishMatcher(cls.catalog)

    def _service(self, ocr: ScriptedShopOcr | RapidOcrEngine) -> ShopHudService:
        return ShopHudService(ocr_engine=ocr)

    def test_price_only_change_invalidates_skip(self) -> None:
        service = self._service(RapidOcrEngine())
        try:
            first = service.process_frame(CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(first.shop_open)
            self.assertEqual([row.live_price for row in first.recognized], list(EXPECTED_PRICES))

            changed = self.rgb.copy()
            lb = self.geom.list_box
            source = self.rows[2].price_box
            target = self.rows[0].price_box
            assert source is not None and target is not None
            changed[
                lb.y + target.y:lb.y + target.bottom,
                lb.x + target.x:lb.x + target.right,
            ] = self.rgb[
                lb.y + source.y:lb.y + source.bottom,
                lb.x + source.x:lb.x + source.right,
            ]

            second = service.process_frame(CapturedFrame(changed, origin_x=0, origin_y=0), self.matcher)
            self.assertFalse(second.skipped_unchanged)
            self.assertFalse(second.unchanged)
            self.assertEqual(second.recognized[0].live_price, 28)
        finally:
            service.shutdown()

    def test_price_change_detected_across_resolutions(self) -> None:
        by_id = {fish.id: fish for fish in self.catalog}
        names = [by_id[fish_id].name_en for fish_id in EXPECTED_IDS]
        prices = [str(price) for price in EXPECTED_PRICES]
        image = Image.fromarray(self.rgb)
        for width, height in ((1280, 720), (2560, 1440)):
            with self.subTest(size=(width, height)):
                frame_rgb = np.asarray(image.resize((width, height), Image.Resampling.LANCZOS))
                geom = detect_shop_geometry(frame_rgb)
                self.assertIsNotNone(geom)
                assert geom is not None
                rows = segment_shop_rows(frame_rgb, geom)
                ocr = ScriptedShopOcr(names, prices)
                service = self._service(ocr)
                try:
                    first = service.process_frame(
                        CapturedFrame(frame_rgb, origin_x=0, origin_y=0), self.matcher
                    )
                    self.assertTrue(first.shop_open)
                    self.assertEqual(ocr.line_calls, 1)

                    changed = frame_rgb.copy()
                    lb = geom.list_box
                    source = rows[2].price_box
                    target = rows[0].price_box
                    assert source is not None and target is not None
                    changed[
                        lb.y + target.y:lb.y + target.bottom,
                        lb.x + target.x:lb.x + target.right,
                    ] = frame_rgb[
                        lb.y + source.y:lb.y + source.bottom,
                        lb.x + source.x:lb.x + source.right,
                    ]

                    second = service.process_frame(
                        CapturedFrame(changed, origin_x=0, origin_y=0), self.matcher
                    )
                    self.assertTrue(second.shop_open)
                    self.assertFalse(second.skipped_unchanged)
                    self.assertEqual(ocr.line_calls, 2)
                finally:
                    service.shutdown()

    def test_right_side_total_change_still_skips_ocr(self) -> None:
        service = self._service(RapidOcrEngine())
        try:
            first = service.process_frame(CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(first.shop_open)

            changed = self.rgb.copy()
            lb = self.geom.list_box
            hover_x0 = lb.x + int(lb.width * 0.70)
            changed[lb.y:lb.bottom, hover_x0:lb.right] = (255, 255, 180)

            second = service.process_frame(CapturedFrame(changed, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(second.shop_open)
            self.assertTrue(second.unchanged)
            self.assertTrue(second.skipped_unchanged)
        finally:
            service.shutdown()

    def test_left_hover_tint_does_not_rerun_ocr(self) -> None:
        by_id = {fish.id: fish for fish in self.catalog}
        names = [by_id[fish_id].name_en for fish_id in EXPECTED_IDS]
        ocr = ScriptedShopOcr(names, [str(price) for price in EXPECTED_PRICES])
        service = self._service(ocr)
        try:
            first = service.process_frame(CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(first.shop_open)
            self.assertEqual(ocr.line_calls, 1)

            tinted = self.rgb.copy()
            lb = self.geom.list_box
            rr = self.rows[0].row_rect
            y0, y1 = lb.y + rr.y, lb.y + rr.bottom
            x0, x1 = lb.x, lb.x + int(lb.width * 0.62)
            tinted[y0:y1, x0:x1] = np.clip(
                tinted[y0:y1, x0:x1].astype(np.int16) + 12, 0, 255
            ).astype(np.uint8)

            second = service.process_frame(CapturedFrame(tinted, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(second.shop_open)
            self.assertTrue(second.unchanged)
            self.assertTrue(second.skipped_unchanged)
            self.assertEqual(ocr.line_calls, 1)
        finally:
            service.shutdown()

    def test_name_change_invalidates_skip(self) -> None:
        by_id = {fish.id: fish for fish in self.catalog}
        names = [by_id[fish_id].name_en for fish_id in EXPECTED_IDS]
        ocr = ScriptedShopOcr(names, [str(price) for price in EXPECTED_PRICES])
        service = self._service(ocr)
        try:
            first = service.process_frame(CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(first.shop_open)
            self.assertEqual(ocr.line_calls, 1)

            changed = self.rgb.copy()
            lb = self.geom.list_box
            rr = self.rows[3].row_rect
            changed[
                lb.y + rr.y + int(rr.height * 0.10):lb.y + rr.y + int(rr.height * 0.50),
                lb.x + rr.x + int(rr.width * 0.25):lb.x + rr.x + int(rr.width * 0.55),
            ] = (30, 30, 30)

            second = service.process_frame(CapturedFrame(changed, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(second.shop_open)
            self.assertFalse(second.skipped_unchanged)
            self.assertEqual(ocr.line_calls, 2)
        finally:
            service.shutdown()

    def test_partial_recognition_reevaluates_unknown_rows(self) -> None:
        by_id = {fish.id: fish for fish in self.catalog}
        names = [by_id[fish_id].name_en for fish_id in EXPECTED_IDS]
        names[2] = "Unknown Fish"
        ocr = ScriptedShopOcr(names, [str(price) for price in EXPECTED_PRICES])
        service = self._service(ocr)
        try:
            first = service.process_frame(CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(first.shop_open)
            self.assertEqual(ocr.line_calls, 1)

            changed = self.rgb.copy()
            lb = self.geom.list_box
            rr = self.rows[2].row_rect
            changed[
                lb.y + rr.y + int(rr.height * 0.10):lb.y + rr.y + int(rr.height * 0.50),
                lb.x + rr.x + int(rr.width * 0.25):lb.x + rr.x + int(rr.width * 0.55),
            ] = (30, 30, 30)

            second = service.process_frame(CapturedFrame(changed, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(second.shop_open)
            self.assertFalse(second.skipped_unchanged)
            self.assertEqual(ocr.line_calls, 2)
        finally:
            service.shutdown()

    def test_partial_recognition_keeps_seven_row_geometry(self) -> None:
        by_id = {fish.id: fish for fish in self.catalog}
        names = [by_id[fish_id].name_en for fish_id in EXPECTED_IDS]
        names[2] = "Unknown Fish"
        ocr = ScriptedShopOcr(names, [str(price) for price in EXPECTED_PRICES])
        service = self._service(ocr)
        try:
            outcome = service.process_frame(CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(outcome.shop_open)
            self.assertEqual(len(outcome.recognized), 6)
            self.assertEqual(outcome.row_count, 7)
            self.assertEqual(
                outcome.hud_rect,
                physical_to_logical(compute_hud_rect(0, 0, self.geom, row_count=7), 1.0),
            )
            self.assertEqual([row.row_index for row in outcome.recognized], [0, 1, 3, 4, 5, 6])

            hud_rows = build_hud_rows(
                outcome.recognized,
                {fish.id: fish for fish in self.catalog},
                {},
                "en",
                row_count=outcome.row_count,
            )
            self.assertEqual(len(hud_rows), 7)
            self.assertEqual(hud_rows[0].fish_id, EXPECTED_IDS[0])
            self.assertEqual(hud_rows[2].fish_id, 0)
            self.assertEqual(hud_rows[2].display_name, "")
            self.assertEqual(hud_rows[3].fish_id, EXPECTED_IDS[3])
            self.assertEqual(hud_rows[6].fish_id, EXPECTED_IDS[6])
        finally:
            service.shutdown()

    def test_icon_only_change_not_swallowed(self) -> None:
        from fishao_market.shop.detector import (
            edge_signatures_changed,
            list_value_edges,
        )

        by_id = {fish.id: fish for fish in self.catalog}
        names = [by_id[fish_id].name_en for fish_id in EXPECTED_IDS]
        ocr = ScriptedShopOcr(names, [str(price) for price in EXPECTED_PRICES])
        service = self._service(ocr)
        try:
            first = service.process_frame(CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(first.shop_open)
            self.assertEqual(ocr.line_calls, 1)

            changed = self.rgb.copy()
            lb = self.geom.list_box
            rr = self.rows[1].row_rect
            changed[
                lb.y + rr.y + int(rr.height * 0.20):lb.y + rr.y + int(rr.height * 0.80),
                lb.x + rr.x + int(rr.width * 0.05):lb.x + rr.x + int(rr.width * 0.18),
            ] = (5, 5, 5)
            self.assertTrue(edge_signatures_changed(
                list_value_edges(changed, self.geom, self.rows),
                list_value_edges(self.rgb, self.geom, self.rows),
            ))

            second = service.process_frame(CapturedFrame(changed, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(second.shop_open)
            self.assertFalse(second.skipped_unchanged)  # detector did not swallow the icon-only change
            # Icon-crop digest is folded into the RowOcrCache name key so a
            # shiny-star icon toggle triggers fresh OCR instead of stale cache.
            self.assertEqual(ocr.line_calls, 2)
        finally:
            service.shutdown()

    def test_count_region_change_invalidates_skip(self) -> None:
        by_id = {fish.id: fish for fish in self.catalog}
        names = [by_id[fish_id].name_en for fish_id in EXPECTED_IDS]
        ocr = ScriptedShopOcr(names, [str(price) for price in EXPECTED_PRICES])
        service = self._service(ocr)
        try:
            first = service.process_frame(CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(first.shop_open)
            self.assertEqual(ocr.line_calls, 1)

            changed = self.rgb.copy()
            lb = self.geom.list_box
            rr = self.rows[0].row_rect
            changed[
                lb.y + rr.y + int(rr.height * 0.10):lb.y + rr.y + int(rr.height * 0.50),
                lb.x + rr.x + int(rr.width * 0.50):lb.x + rr.x + int(rr.width * 0.59),
            ] = (30, 30, 30)

            second = service.process_frame(CapturedFrame(changed, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(second.shop_open)
            self.assertFalse(second.skipped_unchanged)
            self.assertEqual(ocr.line_calls, 2)
        finally:
            service.shutdown()

    def test_price_change_left_of_pill_triggers_clean_capture(self) -> None:
        by_id = {fish.id: fish for fish in self.catalog}
        names = [by_id[fish_id].name_en for fish_id in EXPECTED_IDS]
        ocr = ScriptedShopOcr(names, [str(price) for price in EXPECTED_PRICES])
        service = self._service(ocr)
        try:
            service.set_hud_style("inline_pills")
            first = service.process_frame(CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(first.shop_open)
            self.assertEqual(ocr.line_calls, 1)

            service._overlay_present_in_capture = True
            changed = self.rgb.copy()
            lb = self.geom.list_box
            rr = self.rows[0].row_rect
            changed[
                lb.y + rr.y + int(rr.height * 0.55):lb.y + rr.y + int(rr.height * 0.90),
                lb.x + rr.x + int(rr.width * 0.40):lb.x + rr.x + int(rr.width * 0.465),
            ] = (30, 30, 30)

            second = service.process_frame(CapturedFrame(changed, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(second.shop_open)
            self.assertTrue(second.needs_clean_capture)
            self.assertEqual(ocr.line_calls, 1)
        finally:
            service.shutdown()

    def _manual_hud_rows(self) -> list[HudRow]:
        from fishao_market.shop.analyzer import HudRow

        rows = []
        for idx, price in enumerate((6, 39, 250, 1310, 9, 99, 1000)):
            tier = ("high", "mid", "low")[idx % 3]
            score = {"high": 95.0, "mid": 72.0, "low": 55.0}[tier]
            rows.append(
                HudRow(
                    16 + idx, "Fish", 1, idx % 2 == 0, price, 1, 9999, False,
                    "1 FB", "x", "9999 FB", b"", score_value=score,
                    compact_range_text="1–9999", overlay_tier=tier,
                )
            )
        return rows

    def _composite_overlay(
        self,
        frame: ImageArray,
        style: str,
        rows: list[HudRow] | None = None,
        dpr: float = 1.0,
    ) -> tuple[ImageArray, ImageArray]:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QGuiApplication

        from fishao_market.shop.renderer import render_hud_image

        QGuiApplication.instance() or QGuiApplication([])
        lb = self.geom.list_box
        w, h = int(round(lb.width * dpr)), int(round(lb.height * dpr))
        img = render_hud_image(
            rows or self._manual_hud_rows(), w, h,
            {"fish": "Fish", "min": "Min", "score": "Score", "max": "Max"},
            dpr=dpr, style=style,
        )
        raw = np.frombuffer(bytes(img.constBits()), dtype=np.uint8).reshape(h, w, 4)
        out = frame.copy()
        hh = min(h, out.shape[0] - lb.y)
        ww = min(w, out.shape[1] - lb.x)
        region = out[lb.y:lb.y + hh, lb.x:lb.x + ww].astype(np.float32)
        # QImage ARGB32 premultiplied bits are BGRA.
        src = raw[:hh, :ww, [2, 1, 0]].astype(np.float32)
        alpha = (raw[:hh, :ww, 3].astype(np.float32) / 255.0)[:, :, np.newaxis]
        blended = src + region * (1.0 - alpha)
        out[lb.y:lb.y + hh, lb.x:lb.x + ww] = np.clip(blended, 0, 255).astype(np.uint8)
        return out, raw

    def test_zero_leak_rendered_pixels_both_styles_and_dprs(self) -> None:
        from fishao_market.shop.detector import Rect
        from fishao_market.shop.layout import overlay_footprint_rects

        lb = self.geom.list_box
        rows = self._manual_hud_rows()
        for dpr in (1.0, 1.5):
            for style in ("inline_pills", "corner_gauge"):
                with self.subTest(dpr=dpr, style=style):
                    _, raw = self._composite_overlay(self.rgb, style, rows, dpr=dpr)
                    h, w = raw.shape[:2]
                    scaled_lb = Rect(0, 0, w, h)
                    mask = np.zeros((h, w), dtype=bool)
                    for rect in overlay_footprint_rects(style, scaled_lb, 7, dpr=dpr):
                        mask[rect.y:rect.bottom, rect.x:rect.right] = True
                    painted = raw[:, :, 3] > 0
                    self.assertGreater(int(painted.sum()), 100)
                    self.assertEqual(int((painted & ~mask).sum()), 0)

    def test_composited_overlay_frames_skip_without_clean_capture(self) -> None:
        by_id = {fish.id: fish for fish in self.catalog}
        names = [by_id[fish_id].name_en for fish_id in EXPECTED_IDS]
        for style in ("inline_pills", "corner_gauge"):
            with self.subTest(style=style):
                ocr = ScriptedShopOcr(names, [str(p) for p in EXPECTED_PRICES])
                service = self._service(ocr)
                try:
                    service.set_hud_style(style)
                    first = service.process_frame(
                        CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher
                    )
                    self.assertTrue(first.shop_open)
                    self.assertEqual(ocr.line_calls, 1)
                    composited, _ = self._composite_overlay(self.rgb, style)
                    service._overlay_present_in_capture = True
                    for _ in range(3):
                        outcome = service.process_frame(
                            CapturedFrame(composited.copy(), origin_x=0, origin_y=0),
                            self.matcher,
                        )
                        self.assertTrue(outcome.shop_open)
                        self.assertTrue(outcome.unchanged)
                        self.assertTrue(outcome.skipped_unchanged)
                        self.assertFalse(outcome.needs_clean_capture)
                    self.assertEqual(ocr.line_calls, 1)
                finally:
                    service.shutdown()

    def test_map_grace_suppresses_animation_then_expires(self) -> None:
        import time

        by_id = {fish.id: fish for fish in self.catalog}
        names = [by_id[fish_id].name_en for fish_id in EXPECTED_IDS]
        ocr = ScriptedShopOcr(names, [str(p) for p in EXPECTED_PRICES])
        service = self._service(ocr)
        try:
            service.set_hud_style("inline_pills")
            first = service.process_frame(
                CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher
            )
            self.assertTrue(first.shop_open)
            service._overlay_present_in_capture = True
            changed = self.rgb.copy()
            lb = self.geom.list_box
            rr = self.rows[2].row_rect
            changed[
                lb.y + rr.y + 4:lb.y + rr.y + 30,
                lb.x + int(rr.width * 0.25):lb.x + int(rr.width * 0.55),
            ] = (10, 10, 10)
            service._worker_map_grace_until = time.monotonic() + 5.0
            during = service.process_frame(
                CapturedFrame(changed, origin_x=0, origin_y=0), self.matcher
            )
            self.assertTrue(during.shop_open)
            self.assertTrue(during.unchanged)
            self.assertFalse(during.needs_clean_capture)
            self.assertEqual(ocr.line_calls, 1)
            service._worker_map_grace_until = 0.0
            after = service.process_frame(
                CapturedFrame(changed.copy(), origin_x=0, origin_y=0), self.matcher
            )
            self.assertTrue(after.needs_clean_capture)
            # Closing the shop during grace still closes (debounced twice).
            service._worker_map_grace_until = time.monotonic() + 5.0
            dark = np.full_like(self.rgb, (20, 20, 20))
            service.process_frame(CapturedFrame(dark, origin_x=0, origin_y=0), self.matcher)
            closed = service.process_frame(
                CapturedFrame(dark.copy(), origin_x=0, origin_y=0), self.matcher
            )
            self.assertFalse(closed.shop_open)
        finally:
            service.shutdown()

    def test_partial_recognition_idle_tint_does_not_strobe(self) -> None:
        by_id = {fish.id: fish for fish in self.catalog}
        names = [by_id[fish_id].name_en for fish_id in EXPECTED_IDS]
        names[2] = "Unknown Fish"
        ocr = ScriptedShopOcr(names, [str(p) for p in EXPECTED_PRICES])
        service = self._service(ocr)
        try:
            first = service.process_frame(
                CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher
            )
            self.assertTrue(first.shop_open)
            self.assertEqual(len(first.recognized), 6)
            self.assertEqual(ocr.line_calls, 1)
            tinted = self.rgb.copy()
            lb = self.geom.list_box
            rr = self.rows[0].row_rect
            y0, y1 = lb.y + rr.y, lb.y + rr.bottom
            tinted[y0:y1, lb.x:lb.x + int(lb.width * 0.59)] = np.clip(
                tinted[y0:y1, lb.x:lb.x + int(lb.width * 0.59)].astype(np.int16) + 12,
                0, 255,
            ).astype(np.uint8)
            second = service.process_frame(
                CapturedFrame(tinted, origin_x=0, origin_y=0), self.matcher
            )
            self.assertTrue(second.shop_open)
            self.assertTrue(second.skipped_unchanged)
            self.assertFalse(second.needs_clean_capture)
            self.assertEqual(ocr.line_calls, 1)
        finally:
            service.shutdown()

    def test_live_style_switch_no_spurious_clean_capture(self) -> None:
        by_id = {fish.id: fish for fish in self.catalog}
        names = [by_id[fish_id].name_en for fish_id in EXPECTED_IDS]
        ocr = ScriptedShopOcr(names, [str(p) for p in EXPECTED_PRICES])
        service = self._service(ocr)
        try:
            service.set_hud_style("floating_tabs")
            first = service.process_frame(
                CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher
            )
            self.assertTrue(first.shop_open)
            self.assertEqual(ocr.line_calls, 1)
            for style in ("inline_pills", "corner_gauge"):
                service.set_hud_style(style)
                composited, _ = self._composite_overlay(self.rgb, style)
                service._overlay_present_in_capture = True
                outcome = service.process_frame(
                    CapturedFrame(composited, origin_x=0, origin_y=0), self.matcher
                )
                self.assertTrue(outcome.shop_open, style)
                self.assertTrue(outcome.skipped_unchanged, style)
                self.assertFalse(outcome.needs_clean_capture, style)
                self.assertEqual(ocr.line_calls, 1, style)
        finally:
            service.shutdown()

    def test_small_window_shift_updates_geometry_not_skipped(self) -> None:
        by_id = {fish.id: fish for fish in self.catalog}
        names = [by_id[fish_id].name_en for fish_id in EXPECTED_IDS]
        ocr = ScriptedShopOcr(names, [str(price) for price in EXPECTED_PRICES])
        service = self._service(ocr)
        try:
            first = service.process_frame(CapturedFrame(self.rgb, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(first.shop_open)
            self.assertEqual(ocr.line_calls, 1)

            canvas = np.full(
                (self.rgb.shape[0] + 20, self.rgb.shape[1] + 20, 3),
                (30, 40, 80), dtype=np.uint8,
            )
            canvas[10:10 + self.rgb.shape[0], 8:8 + self.rgb.shape[1]] = self.rgb
            second = service.process_frame(CapturedFrame(canvas, origin_x=0, origin_y=0), self.matcher)
            self.assertTrue(second.shop_open)
            self.assertFalse(second.skipped_unchanged)
            self.assertIsNotNone(second.hud_rect)
            assert second.hud_rect is not None and first.hud_rect is not None
            # Characterization: an 8 px shift stays within the cached-geometry
            # tolerance (geometry_still_valid), so the HUD rect is kept while
            # OCR still re-runs on the shifted pixels.
            self.assertEqual(second.hud_rect.x, first.hud_rect.x)
            self.assertEqual(ocr.line_calls, 2)
        finally:
            service.shutdown()



if __name__ == "__main__":
    unittest.main()
