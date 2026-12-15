"""Tests for chart timeline sampling and viewport navigation."""

from __future__ import annotations

import unittest

from fishao_market.timeline import Viewport, nearest, sample_runs


class TimelineTests(unittest.TestCase):
    def test_full_by_default_then_anchor_zoom_and_scroll(self) -> None:
        view = Viewport(120)
        self.assertEqual(view.thumb, (0, 1))
        self.assertFalse(view.scroll(1))
        self.assertTrue(view.zoom(0.5, 0.25))
        self.assertEqual((view.start, view.span), (15, 60))
        self.assertEqual(view.start + 0.25 * view.span, 30)
        self.assertEqual(view.thumb, (0.125, 0.625))
        view.scroll(1, "pages")
        self.assertEqual((view.start, view.end), (60, 120))
        view.set(-10, view.span)
        self.assertEqual(view.start, 0)
        view.zoom(100, 1)
        self.assertEqual(view.thumb, (0, 1))

    def test_zoom_handles_single_day_and_both_edges(self) -> None:
        one = Viewport(1)
        self.assertFalse(one.zoom(0.1, 0.5))
        self.assertFalse(one.scroll(10))
        multi = Viewport(50)
        multi.zoom(0.001, 1)
        self.assertEqual((multi.start, multi.end), (49, 50))

    def test_nearest_uses_actual_observations(self) -> None:
        self.assertIsNone(nearest([], 10))
        self.assertEqual(nearest([0.5, 1.5, 5.5, 6.5], 4.8), 2)
        self.assertEqual(nearest([0.5, 1.5], 0), 0)
        self.assertEqual(nearest([0.5, 1.5], 9), 1)

    def test_sparse_series_and_neighbors_for_clipping(self) -> None:
        offsets = [0.5, 1.5, 2.5, 4.5, 5.5, 10.5]
        prices = [15, 16, 12, 31, 8, 6]
        self.assertEqual(sample_runs(offsets, prices, 0, 11, 320), [[0, 1, 2], [3, 4], [5]])
        self.assertEqual(sample_runs(offsets, prices, 1, 5, 320), [[0, 1, 2], [3, 4]])
        self.assertEqual(sample_runs([], [], 0, 1, 320), [])

    def test_dense_series_is_bounded_preserves_extremes_and_breaks_at_gaps(self) -> None:
        size, pixels = 12_000, 128
        offsets = [i + 0.5 + (10 if i >= 6035 else 0) for i in range(size)]
        prices = [25] * size
        prices[6030], prices[6039] = 2, 900
        runs = sample_runs(offsets, prices, 0, size + 10, pixels)
        indices = [i for run in runs for i in run]
        self.assertLessEqual(len(indices), pixels * 4)
        self.assertIn(6030, indices)
        self.assertIn(6039, indices)
        self.assertEqual(indices[0], 0)
        self.assertEqual(indices[-1], size - 1)
        self.assertTrue(all(run[-1] < 6035 or run[0] >= 6035 for run in runs))


if __name__ == "__main__":
    unittest.main()
