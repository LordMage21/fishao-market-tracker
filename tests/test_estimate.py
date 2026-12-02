import json
import unittest
from pathlib import Path

from fishao_market.estimate import (
    DEFAULT_CONFIG, EstimateError, default_config, estimate, load_baits, load_factors, load_meta,
    normalize_config, rarity_multiplier, shiny_estimate, shiny_price,
)
from fishao_market.store import SEED_PATH


class EstimateTests(unittest.TestCase):
    def test_default_formula_matches_every_bundled_estimate(self):
        seed = json.loads(SEED_PATH.read_text(encoding="utf-8"))
        meta = load_meta()
        self.assertEqual(len(meta), 615)
        mismatches = [
            (fish_id, (low, high), estimate(*meta[fish_id]))
            for fish_id, low, high in seed["estimates"]
            if estimate(*meta[fish_id]) != (low, high)
        ]
        self.assertEqual(mismatches, [])

    def test_examples_and_custom_coefficient(self):
        self.assertEqual(estimate(2, 0), (8, 20))
        self.assertEqual(estimate(1, 60), (7, 17))
        self.assertEqual(estimate(4, 40), (130, 324))
        self.assertEqual(estimate(5, 120), (864, 2160))
        custom = default_config()
        custom["global"] = 1.0
        self.assertEqual(estimate(2, 0, custom), (9, 23))
        self.assertEqual(estimate(2, 0), (8, 20))
        with self.assertRaises(EstimateError):
            normalize_config({"global": float("nan"), "base": [1, 2, 3, 4, 5],
                              "level_step": 40, "range": 2.5})

    def test_shiny_multiplier_defaults_and_is_configurable(self):
        self.assertEqual(default_config()["shiny_factor"], 3.0)
        self.assertEqual(shiny_price(20), 60)
        self.assertEqual(shiny_estimate(2, 0), (24, 60))
        custom = default_config()
        custom["shiny_factor"] = 2
        self.assertEqual(shiny_estimate(2, 0, custom), (16, 40))
        with self.assertRaises(EstimateError):
            normalize_config({**default_config(), "shiny_factor": 0.5})

    def test_config_validation(self):
        self.assertEqual(normalize_config(DEFAULT_CONFIG)["base"][4], 240)
        for invalid in (
            {"global": 0, "base": [1, 2, 3, 4, 5], "level_step": 40, "range": 2.5},
            {"global": 1, "base": [1, 2, 3, 4], "level_step": 40, "range": 2.5},
            {"global": 1, "base": [1, 2, 3, 4, 5], "level_step": 40, "range": 0.5},
            {"global": True, "base": [1, 2, 3, 4, 5], "level_step": 40, "range": 2.5},
        ):
            with self.assertRaises(EstimateError):
                normalize_config(invalid)
        with self.assertRaises(EstimateError):
            estimate(6, 0)
        with self.assertRaises(EstimateError):
            estimate(1, -1)

    def test_meta_file_is_present_and_includes_greenland_shark(self):
        meta = load_meta()
        self.assertEqual(meta[1000], (5, 0))
        self.assertTrue(Path(SEED_PATH).with_name("fish_meta.json").is_file())

    def test_within_rarity_factor_scales_both_bounds(self):
        factors = load_factors()
        self.assertEqual(len(factors), 47)
        self.assertEqual(factors[606], 0.01)
        self.assertEqual(rarity_multiplier(factors[606]), 100)
        low, high = estimate(4, 0)
        self.assertEqual(estimate(4, 0, factor=factors[606]), (low * 100, high * 100))
        self.assertEqual(shiny_estimate(4, 0, factor=factors[606]),
                         (shiny_price(low * 100), shiny_price(high * 100)))
        self.assertEqual(estimate(2, 0, factor=0.2), (40, 100))
        for invalid in (0, 1.01, True):
            with self.assertRaises(EstimateError):
                estimate(2, 0, factor=invalid)

    def test_bundled_baits_cover_the_catalog(self):
        baits = load_baits()
        self.assertEqual(len(baits), 614)
        self.assertEqual(baits[606], ("fish", "insects"))
        self.assertNotIn(1000, baits)
        self.assertTrue(Path(SEED_PATH).with_name("fish_baits.json").is_file())


if __name__ == "__main__":
    unittest.main()
