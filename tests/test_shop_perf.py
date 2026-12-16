"""Unit tests for Wave 1B OCR performance optimizations.

Covers RapidFuzz/difflib matcher parity, the per-row ``RowOcrCache``
incremental OCR path, OpenCV crop helpers and graceful degradation of the
ONNX recognizer-session tuning.  No test touches the network; the only real
model use is a local RapidOCR recognizer smoke test (skipped when the
optional packages are unavailable).
"""

from __future__ import annotations

import os
import unittest
from dataclasses import replace
from types import SimpleNamespace

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from fishao_market.shop.detector import DetectedRow, Rect, ShopGeometry
from fishao_market.shop.ocr import (
    FishMatcher,
    OcrBox,
    RapidOcrEngine,
    RowOcrCache,
    _rgb_to_bgr,
    _tune_recognizer_session,
    _upscale_for_ocr,
    extract_rows_with_ocr,
)
from fishao_market.store import Fish
from fishao_market.types import ImageArray


def _sample_catalog() -> list[Fish]:
    return [
        Fish(16, "Parma obecná", "Barbel", (22, 54), (22, 54), 44.0, 11, "2026-11-26", None, 48, None),
        Fish(17, "Hořavka duhová", "Bitterling", (8, 20), (8, 20), 14.5, 12, "2026-11-26", None, 20, None),
        Fish(64, "Cejn velký", "Bream", (8, 22), (9, 21), 15.0, 8, "2026-11-26", None, 17, None),
        Fish(85, "Pomec modročelý", "Queen Angelfish", (18, 45), (19, 44), 32.0, 10, "2026-11-26", None, 35, None),
        Fish(1116, "Hlaváčovec černoploutvý", "Blackfin Dartfish", (8, 20), (9, 22), 16.5, 14, "2026-11-26", None, 14, None),
        Fish(70, "Vějířovka černoploutvá", "Blackfin Pearlfish", (8, 20), None, 15.0, 1, "2026-11-26", 18, None, 20.0),
    ]


# (input, expected fish_id) — every case must agree on BOTH matcher paths.
MATCH_CASES: list[tuple[str, int | None]] = [
    ("Barbel", 16),
    ("Parma obecna", 16),
    ("Parmaobecna", 16),
    ("BARBEL", 16),
    ("  Barbel  ", 16),
    ("Barbe1", 16),
    ("Pomecmodrocely", 85),
    ("Pomec modrocely", 85),
    ("Queen Angelfish", 85),
    ("Queen Ange1fish", 85),
    ("Ceinvelky", 64),
    ("Cejn velky", 64),
    ("Cejnvelky", 64),
    ("Bream", 64),
    ("Breamx", 64),
    ("Bitter1ing", 17),
    ("b1tterling", 17),
    ("Blackfin Dartflsh", 1116),
    ("Hlavacovec Cernoplouty", 1116),
    ("Hlavacovec Gernoplouty", 1116),
    ("Hlaváčovec černoploutvý", 1116),
    ("Hlaváčovec Cernoploutvý", 1116),
    ("Vejirovka Cernoploutva", 70),
    ("Blackfin Pearlfish", 70),
    ("Blackfin Pearlfisl", 70),
    # Ambiguous / too short / garbage must return None on both paths.
    ("Blackfin", None),
    ("Parma", None),
    ("Fish", None),
    ("Completely Unknown Fish", None),
    ("Unknown Fish", None),
    ("zz qqq", None),
    ("aaaaaaaa", None),
    ("shark", None),
    ("", None),
    ("x", None),
]


class FishMatcherParityTests(unittest.TestCase):
    def test_rapidfuzz_and_difflib_agree_on_all_cases(self) -> None:
        rapid = FishMatcher(_sample_catalog(), use_rapidfuzz=True)
        difflib = FishMatcher(_sample_catalog(), use_rapidfuzz=False)
        self.assertFalse(difflib.use_rapidfuzz)
        for text, expected in MATCH_CASES:
            with self.subTest(text=text):
                self.assertEqual(rapid.match(text), expected)
                self.assertEqual(difflib.match(text), expected)

    def test_default_matcher_matches_forced_paths(self) -> None:
        default = FishMatcher(_sample_catalog())
        for text, expected in MATCH_CASES:
            with self.subTest(text=text):
                self.assertEqual(default.match(text), expected)

    def test_precomputed_candidate_lists(self) -> None:
        matcher = FishMatcher(_sample_catalog())
        self.assertEqual(len(matcher._candidates), len(matcher._entries))
        self.assertEqual(len(matcher._candidates_compact), len(matcher._entries))
        self.assertEqual(len(matcher._candidate_ids), len(matcher._entries))

    def test_rapidfuzz_matches_misplaced_space_plus_garble_like_difflib(self) -> None:
        import json
        from pathlib import Path

        seed_path = Path(__file__).resolve().parents[1] / "fishao_market" / "seed.json"
        seed = json.loads(seed_path.read_text(encoding="utf-8"))
        catalog = [Fish(row[0], row[1], row[2], None, None, None, 0, None) for row in seed["catalog"]]
        rf = FishMatcher(catalog, use_rapidfuzz=True)
        dl = FishMatcher(catalog, use_rapidfuzz=False)
        for sample in ("bluamarl in", "rainbo wtrout", "hlavacov ec gernoplouty"):
            expected = dl.match(sample)
            self.assertIsNotNone(expected, sample)
            self.assertEqual(rf.match(sample), expected, sample)

    def test_empty_catalog_returns_none(self) -> None:
        for use_rf in (True, False, None):
            matcher = FishMatcher([], use_rapidfuzz=use_rf)
            self.assertIsNone(matcher.match("Barbel"))


class _BatchedFakeOcr:
    """Queue-driven read_lines/read double recording every call."""

    def __init__(self, batches: list[list[str]]) -> None:
        self._batches = list(batches)
        self.read_lines_calls = 0
        self.read_calls = 0
        self.batch_sizes: list[int] = []

    def read_lines(self, images: list[ImageArray]) -> list[str]:
        self.read_lines_calls += 1
        self.batch_sizes.append(len(images))
        if self._batches:
            return list(self._batches.pop(0))
        return [""] * len(images)

    def read(self, rgb: ImageArray) -> list[OcrBox]:
        self.read_calls += 1
        return []


def _frame_and_rows(
    row_count: int = 3,
) -> tuple[ImageArray, ShopGeometry, list[DetectedRow]]:
    """Deterministic frame: each row band filled with a distinct colour."""
    width, height = 1000, 400
    rgb = np.full((height, width, 3), (240, 235, 220), dtype=np.uint8)
    lb = Rect(100, 50, 800, 350)
    row_h = 50
    rows = []
    for i in range(row_count):
        y0 = lb.y + i * row_h
        rgb[y0:y0 + row_h, lb.x:lb.right] = (40 + i * 60, 90 + i * 40, 140 + i * 20)
        rows.append(
            DetectedRow(
                Rect(0, i * row_h, lb.width, row_h),
                b"",
                Rect(320, i * row_h + 30, 80, 15),
            )
        )
    geom = ShopGeometry(
        frame=Rect(0, 0, width, height),
        list_box=lb,
        title_box=Rect(100, 10, 800, 30),
        frame_width=width,
        frame_height=height,
    )
    return rgb, geom, rows


NAMES: list[str] = ["Barbel (5)", "Bitterling (7)", "Bream (1)"]
PRICES: list[str] = ["28", "19", "16"]
EXPECTED: list[tuple[int, int, int]] = [(16, 5, 28), (17, 7, 19), (64, 1, 16)]


class RowOcrCacheTests(unittest.TestCase):
    def test_lru_eviction_and_recency(self) -> None:
        cache = RowOcrCache(max_entries=2)
        cache.put_name(b"a", (16, "Barbel", 5, False))
        cache.put_name(b"b", (17, "Bitterling", 7, False))
        # Touch "a" so it becomes most-recently used; adding "c" evicts "b".
        self.assertEqual(cache.get_name(b"a"), (16, "Barbel", 5, False))
        cache.put_name(b"c", (64, "Bream", 1, False))
        self.assertIsNone(cache.get_name(b"b"))
        self.assertEqual(cache.get_name(b"a"), (16, "Barbel", 5, False))
        self.assertEqual(cache.get_name(b"c"), (64, "Bream", 1, False))
        self.assertLessEqual(len(cache.name_cache), 2)

    def test_price_lru_and_clear(self) -> None:
        cache = RowOcrCache(max_entries=2)
        cache.put_price(b"a", 10)
        cache.put_price(b"b", 20)
        cache.put_price(b"c", 30)
        self.assertEqual(sorted(cache.price_cache.values()), [20, 30])
        self.assertEqual(cache.get_price(b"b"), 20)
        self.assertIsNone(cache.get_price(b"a"))
        self.assertGreater(cache.hits + cache.misses, 0)
        cache.clear()
        self.assertEqual(len(cache.name_cache), 0)
        self.assertEqual(len(cache.price_cache), 0)
        self.assertEqual(cache.hits, 0)
        self.assertEqual(cache.misses, 0)
        self.assertIsNone(cache.catalog_key)

    def test_matcher_change_clears_name_cache_but_keeps_prices(self) -> None:
        cache = RowOcrCache()
        matcher_a = FishMatcher(_sample_catalog())
        cache.note_matcher(matcher_a)
        cache.put_name(b"n", (16, "Barbel", 5, False))
        cache.put_price(b"p", 28)
        cache.note_matcher(matcher_a)  # same matcher: no invalidation
        self.assertIn(b"n", cache.name_cache)
        cache.note_matcher(FishMatcher(_sample_catalog()))  # new matcher object
        self.assertNotIn(b"n", cache.name_cache)
        self.assertIn(b"p", cache.price_cache)

    def test_cached_frame_makes_zero_ocr_calls(self) -> None:
        rgb, geom, rows = _frame_and_rows(3)
        matcher = FishMatcher(_sample_catalog())
        ocr = _BatchedFakeOcr([NAMES + PRICES])
        cache = RowOcrCache()

        first = extract_rows_with_ocr(rgb, geom, rows, ocr, matcher, cache=cache)
        self.assertEqual(
            [(r.fish_id, r.count, r.live_price) for r in first], EXPECTED
        )
        self.assertEqual(ocr.batch_sizes, [6])
        hits_after_first = cache.hits

        second = extract_rows_with_ocr(rgb, geom, rows, ocr, matcher, cache=cache)
        self.assertEqual(
            [(r.fish_id, r.count, r.live_price) for r in second], EXPECTED
        )
        self.assertEqual([r.row_index for r in second], [0, 1, 2])
        # Second frame served entirely from cache: no further OCR at all.
        self.assertEqual(ocr.read_lines_calls, 1)
        self.assertEqual(ocr.read_calls, 0)
        self.assertGreater(cache.hits, hits_after_first)
        self.assertEqual(cache.misses, 6)

    def test_one_changed_row_sends_only_its_crops(self) -> None:
        rgb, geom, rows = _frame_and_rows(3)
        matcher = FishMatcher(_sample_catalog())
        ocr = _BatchedFakeOcr([NAMES + PRICES, ["Bitterling (2)", "99"]])
        cache = RowOcrCache()

        extract_rows_with_ocr(rgb, geom, rows, ocr, matcher, cache=cache)

        changed = rgb.copy()
        lb = geom.list_box
        rr = rows[1].row_rect
        changed[
            lb.y + rr.y:lb.y + rr.bottom,
            lb.x + rr.x + int(rr.width * 0.235):lb.x + rr.x + int(rr.width * 0.595),
        ] = (1, 2, 3)
        pb = rows[1].price_box
        assert pb is not None
        changed[lb.y + pb.y:lb.y + pb.bottom, lb.x + pb.x:lb.x + pb.right] = (9, 9, 9)

        second = extract_rows_with_ocr(
            changed, geom, rows, ocr, matcher, cache=cache
        )
        # Exactly the changed row's name+price crops went to OCR.
        self.assertEqual(ocr.batch_sizes, [6, 2])
        self.assertEqual([r.row_index for r in second], [0, 1, 2])
        self.assertEqual(
            [(r.fish_id, r.count, r.live_price) for r in second],
            [(16, 5, 28), (17, 2, 99), (64, 1, 16)],
        )

    def test_unrecognized_row_is_not_negatively_cached(self) -> None:
        rgb, geom, rows = _frame_and_rows(1)
        matcher = FishMatcher(_sample_catalog())
        ocr = _BatchedFakeOcr(
            [["Unknown Fish", "28"], ["Barbel (3)", "28"]]
        )
        cache = RowOcrCache()

        first = extract_rows_with_ocr(rgb, geom, rows, ocr, matcher, cache=cache)
        self.assertEqual(first, [])
        self.assertEqual(len(cache.name_cache), 0)
        self.assertEqual(len(cache.price_cache), 0)

        # Same pixels, better OCR result: row must be retried, not stuck.
        second = extract_rows_with_ocr(rgb, geom, rows, ocr, matcher, cache=cache)
        self.assertEqual(ocr.batch_sizes, [2, 2])
        self.assertEqual(
            [(r.fish_id, r.count, r.live_price) for r in second], [(16, 3, 28)]
        )

    def test_new_matcher_invalidates_cached_names(self) -> None:
        rgb, geom, rows = _frame_and_rows(1)
        matcher = FishMatcher(_sample_catalog())
        renamed = [
            replace(fish, id=999) if fish.id == 16 else fish
            for fish in _sample_catalog()
        ]
        matcher2 = FishMatcher(renamed)
        ocr = _BatchedFakeOcr([["Barbel (5)", "28"], ["Barbel (5)"]])
        cache = RowOcrCache()

        first = extract_rows_with_ocr(rgb, geom, rows, ocr, matcher, cache=cache)
        self.assertEqual(first[0].fish_id, 16)

        second = extract_rows_with_ocr(
            rgb, geom, rows, ocr, matcher2, cache=cache
        )
        self.assertEqual(ocr.batch_sizes, [2, 1])  # name re-OCR'd, price cached
        self.assertEqual(second[0].fish_id, 999)

    def test_no_cache_behaves_like_before(self) -> None:
        rgb, geom, rows = _frame_and_rows(3)
        matcher = FishMatcher(_sample_catalog())
        ocr = _BatchedFakeOcr([NAMES + PRICES, NAMES + PRICES])

        first = extract_rows_with_ocr(rgb, geom, rows, ocr, matcher)
        second = extract_rows_with_ocr(rgb, geom, rows, ocr, matcher)
        self.assertEqual(
            [(r.fish_id, r.count, r.live_price) for r in first], EXPECTED
        )
        self.assertEqual(
            [(r.fish_id, r.count, r.live_price) for r in second], EXPECTED
        )
        self.assertEqual(ocr.batch_sizes, [6, 6])  # every frame fully OCR'd


class CropHelperTests(unittest.TestCase):
    def test_upscale_shape_dtype_and_channels(self) -> None:
        crop = np.zeros((10, 20, 3), dtype=np.uint8)
        crop[:] = (10, 100, 200)
        up = _upscale_for_ocr(crop, min_height=44)
        self.assertEqual(up.shape, (50, 100, 3))  # scale = ceil(44/10) = 5
        self.assertEqual(up.dtype, np.uint8)
        self.assertEqual(tuple(up[0, 0]), (10, 100, 200))

    def test_upscale_noop_when_tall_enough_and_empty_safe(self) -> None:
        tall = np.zeros((60, 20, 3), dtype=np.uint8)
        self.assertIs(_upscale_for_ocr(tall), tall)
        empty = np.zeros((0, 0, 3), dtype=np.uint8)
        self.assertEqual(_upscale_for_ocr(empty).size, 0)
        self.assertIsNone(_upscale_for_ocr(None))
        gray = np.full((10, 20), 128, dtype=np.uint8)
        self.assertEqual(_upscale_for_ocr(gray).shape, (50, 100))

    def test_rgb_to_bgr_channel_order(self) -> None:
        img = np.array([[[10, 100, 200], [1, 2, 3]]], dtype=np.uint8)
        bgr = _rgb_to_bgr(img)
        self.assertEqual(bgr.shape, img.shape)
        self.assertEqual(bgr.dtype, img.dtype)
        self.assertTrue(np.array_equal(bgr, img[:, :, ::-1].copy()))
        self.assertEqual(tuple(bgr[0, 0]), (200, 100, 10))

    def test_rgb_to_bgr_empty_and_none_safe(self) -> None:
        empty = np.zeros((0, 0, 3), dtype=np.uint8)
        self.assertEqual(_rgb_to_bgr(empty).shape, (0, 0, 3))
        self.assertIsNone(_rgb_to_bgr(None))


class RapidOcrEngineTuningTests(unittest.TestCase):
    def test_tuning_degrades_gracefully_on_foreign_objects(self) -> None:
        self.assertFalse(_tune_recognizer_session(object()))
        self.assertFalse(_tune_recognizer_session(SimpleNamespace()))
        broken = SimpleNamespace(
            text_recognizer=SimpleNamespace(session=None, rec_batch_num=14)
        )
        self.assertFalse(_tune_recognizer_session(broken))
        self.assertEqual(broken.text_recognizer.rec_batch_num, 6)

        class Exploding:
            @property
            def text_recognizer(self) -> object:
                raise RuntimeError("boom")

        self.assertFalse(_tune_recognizer_session(Exploding()))

    def test_lazy_recognizer_engine_and_qt_env_preserved(self) -> None:
        try:
            import rapidocr_onnxruntime  # noqa: F401
        except Exception as exc:  # pragma: no cover - optional dependency
            self.skipTest(f"rapidocr-onnxruntime unavailable: {exc}")
        os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = "/sentinel/plugins"
        os.environ["QT_QPA_FONTDIR"] = "/sentinel/fonts"
        try:
            engine = RapidOcrEngine()
            self.assertIsNone(engine._engine)
            rec_engine = engine._ensure_recognizer_engine()
            self.assertIsNone(engine._engine)  # still lazy: no detector built
            self.assertEqual(rec_engine.text_recognizer.rec_batch_num, 6)
            self.assertFalse(getattr(rec_engine, "use_text_det", True))
            self.assertEqual(
                os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH"), "/sentinel/plugins"
            )
            self.assertEqual(os.environ.get("QT_QPA_FONTDIR"), "/sentinel/fonts")
            crop = np.full((44, 120, 3), (240, 235, 220), dtype=np.uint8)
            self.assertIsInstance(engine.read_lines([crop]), list)
            self.assertIsInstance(engine.read_line(crop), str)
        finally:
            os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
            os.environ.pop("QT_QPA_FONTDIR", None)


if __name__ == "__main__":
    unittest.main()
