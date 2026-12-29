"""Tests for the estimate formula, bundled metadata and exception documents."""

from __future__ import annotations

import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fishao_market.estimate import (
    BUILTIN_EXCEPTIONS, DEFAULT_CONFIG, DEFAULT_STATS_FROM, EXCEPTIONS_FORMAT, EXCEPTIONS_PATH,
    PRICE_DEFAULTS_KIND, PRICE_DEFAULTS_PATH, EstimateError, default_config, effective_exception,
    estimate, exception_effective_from, load_bait_multipliers, load_baits, load_builtin_exceptions,
    load_default_config, load_exception_document, load_exception_file, load_factors,
    load_fish_locations, load_location_multipliers, load_locations, load_meta, load_sizes,
    load_stats_from, normalize_config, normalize_exception, normalize_location_factors,
    parse_bait_multipliers_document, parse_location_multipliers_document,
    parse_price_defaults_document, rarity_multiplier, shiny_estimate, shiny_price, validate_sizes,
)
from fishao_market.store import SEED_PATH, read_exception_export
from fishao_market.ui.strings import BAIT_LABELS

MONSTER_IDS: set[int] = {1000, 1001, 1002}


class EstimateTests(unittest.TestCase):
    def test_default_formula_matches_tracker_reference_values(self) -> None:
        # Tracker estimates fetched 2026-12-24 for representative fish across
        # rarities, locations and the within-rarity factor. The three Monster
        # fish are excluded because Tracker ignores the Monster bait change.
        expected: dict[int, tuple[int, int]] = {
            17: (11, 18),
            14: (86, 140),
            15: (288, 468),
            22: (720, 1170),
            184: (22, 35),
            93: (130, 211),
            35: (22, 35),
            286: (1440, 2340),
        }
        meta = load_meta()
        factors = load_factors()
        baits = load_baits()
        catalog = load_locations()
        fish_locations = load_fish_locations()
        self.assertEqual(len(meta), 615)
        for fish_id, want in expected.items():
            rating, level = meta[fish_id]
            levels = {
                location: catalog[location][1]
                for location in fish_locations.get(fish_id, ()) if location in catalog
            }
            got = estimate(
                rating, level, None, factors.get(fish_id, 1.0), baits.get(fish_id, ()),
                effective_exception(fish_id), levels)
            self.assertEqual(got, want, fish_id)

    def test_examples_and_custom_coefficient(self) -> None:
        self.assertEqual(estimate(2, 0), (11, 18))
        self.assertEqual(estimate(1, 60), (9, 15))
        self.assertEqual(estimate(4, 40), (173, 281))
        self.assertEqual(estimate(5, 120), (1152, 1872))
        custom = default_config()
        custom["global"] = 1.0
        self.assertEqual(estimate(2, 0, custom), (12, 20))
        self.assertEqual(estimate(2, 0), (11, 18))
        with self.assertRaises(EstimateError):
            normalize_config({"global": float("nan"), "base": [1, 2, 3, 4, 5],
                              "level_step": 40, "range_low": 0.6, "range_high": 1.5,
                              "shiny_factor": 3, "bait_factors": {"monster": 2},
                              "location_factors": {"1": 1.0}})

    def test_price_range_uses_separate_lower_and_upper_multipliers(self) -> None:
        self.assertEqual((default_config()["range_low"], default_config()["range_high"]),
                         (0.8, 1.3))
        current = default_config()
        current["range_low"] = 0.8
        current["range_high"] = 1.3
        self.assertEqual(estimate(2, 0, current), (11, 18))
        self.assertEqual(estimate(1, 0, current), (4, 6))
        with self.assertRaises(EstimateError):
            estimate(2, 0, exception={"range_low": 2})
        with self.assertRaises(EstimateError):
            normalize_exception({"range_low": 2, "range_high": 1})

    def test_locations_and_exception_overrides(self) -> None:
        # Thombani Town (9, level 80) has its own multiplier; Laketown (1) is level 0.
        self.assertEqual(estimate(2, 0, locations={1: 0}), (11, 18))
        self.assertEqual(estimate(2, 0, locations={9: 80}), (29, 47))
        self.assertEqual(estimate(2, 0, locations={1: 0, 9: 80}), (11, 18))
        self.assertEqual(
            estimate(2, 0, locations={1: 0, 9: 80}, exception={"locations": (9,)}), (29, 47))
        self.assertEqual(
            estimate(2, 0, locations={1: 0}, exception={"location_factor": 2.0}), (22, 35))
        # A custom multiplier of exactly 1 means "no override": use the locations.
        self.assertEqual(
            estimate(2, 0, locations={8: 60}, exception={"location_factor": 1.0}), (27, 44))
        self.assertEqual(
            estimate(2, 0, locations={8: 60}, exception={"location_factor": 2.0}), (22, 35))

    def test_defaults_come_from_the_bundled_json_files(self) -> None:
        loaded = load_default_config()
        self.assertEqual(loaded, DEFAULT_CONFIG)
        self.assertEqual(loaded["global"], 0.9)
        self.assertEqual(loaded["base"], [5.0, 15.0, 40.0, 120.0, 400.0])
        self.assertEqual(loaded["level_step"], 40.0)
        self.assertEqual((loaded["range_low"], loaded["range_high"]), (0.8, 1.3))
        self.assertEqual(loaded["shiny_factor"], 3.0)
        self.assertEqual(load_bait_multipliers(), {"monster": 2.0})
        factors = load_location_multipliers()
        self.assertEqual(set(factors), {str(location_id) for location_id in load_locations()})
        self.assertEqual(len(factors), 24)
        self.assertEqual(factors["9"], 2.7)
        self.assertEqual(factors["10"], 3.7)
        self.assertEqual(factors["4"], 1.25)
        self.assertEqual(factors["12"], 1.0)
        # A stored config holding only deviations expands back to the defaults,
        # while an explicit deviation from a default stays a deviation.
        sparse = default_config()
        sparse["location_factors"] = {"9": 2.7, "10": 3.7}
        self.assertEqual(normalize_config(sparse), default_config())
        deviating = default_config()
        deviating["location_factors"] = {"9": 3.0}
        self.assertEqual(normalize_config(deviating)["location_factors"]["9"], 3.0)
        self.assertNotEqual(normalize_config(deviating), default_config())

    def test_stats_from_default_comes_from_the_bundled_json(self) -> None:
        self.assertEqual(load_stats_from(), "2026-12-14")
        with TemporaryDirectory() as folder:
            path = Path(folder) / "price_defaults.json"
            path.write_text(json.dumps(
                {"format": 1, "kind": "fishao-market-price-defaults",
                 "stats_from": None}), encoding="utf-8")
            self.assertIsNone(load_stats_from(path))
            path.write_text(json.dumps(
                {"format": 1, "kind": "fishao-market-price-defaults",
                 "stats_from": "14.12.2026"}), encoding="utf-8")
            with self.assertRaises(EstimateError):
                load_stats_from(path)

    def test_defaults_documents_are_validated(self) -> None:
        with TemporaryDirectory() as folder:
            bait_path = Path(folder) / "bait_multipliers.json"
            bait_path.write_text(json.dumps(
                {"format": 1, "kind": "fishao-market-bait-multipliers",
                 "factors": {"monster": 0}}), encoding="utf-8")
            with self.assertRaises(EstimateError):
                load_bait_multipliers(bait_path)

            location_path = Path(folder) / "location_multipliers.json"
            entry = {"id": 9, "name": "Thombani Town", "factor": 2.7}
            location_path.write_text(json.dumps(
                {"format": 1, "kind": "fishao-market-location-multipliers",
                 "locations": [entry, entry]}), encoding="utf-8")
            with self.assertRaises(EstimateError):
                load_location_multipliers(location_path)

            location_path.write_text(json.dumps(
                {"format": 2, "kind": "fishao-market-location-multipliers",
                 "locations": [entry]}), encoding="utf-8")
            with self.assertRaises(EstimateError):
                load_location_multipliers(location_path)

    def test_shiny_multiplier_defaults_and_is_configurable(self) -> None:
        self.assertEqual(default_config()["shiny_factor"], 3.0)
        self.assertEqual(shiny_price(20), 60)
        self.assertEqual(shiny_estimate(2, 0), (33, 54))
        custom = default_config()
        custom["shiny_factor"] = 2
        self.assertEqual(shiny_estimate(2, 0, custom), (22, 36))
        with self.assertRaises(EstimateError):
            normalize_config({**default_config(), "shiny_factor": 0.5})

    def test_config_validation(self) -> None:
        self.assertEqual(normalize_config(DEFAULT_CONFIG)["base"][4], 400)
        complete = {"global": 1, "base": [1, 2, 3, 4, 5], "level_step": 40,
                    "range_low": 0.6, "range_high": 1.5, "shiny_factor": 3,
                    "bait_factors": {"monster": 2}, "location_factors": {"1": 1.0}}
        self.assertEqual(normalize_config(complete)["bait_factors"]["monster"], 2.0)
        for missing in ("bait_factors", "shiny_factor", "location_factors"):
            partial = dict(complete)
            partial.pop(missing)
            with self.assertRaises(EstimateError, msg=missing):
                normalize_config(partial)
        legacy = dict(complete)
        legacy["monster_factor"] = 0.5
        with self.assertRaises(EstimateError):
            normalize_config(legacy)
        for invalid in (
            {**complete, "global": 0},
            {**complete, "base": [1, 2, 3, 4]},
            {**complete, "range_low": 0.6, "range_high": 0.5},
            {**complete, "global": True},
            {**default_config(), "bait_factors": []},
            {**default_config(), "bait_factors": {"monster": 0}},
            {**default_config(), "bait_factors": {"": 2}},
        ):
            with self.assertRaises(EstimateError):
                normalize_config(invalid)
        with self.assertRaises(EstimateError):
            estimate(6, 0)
        with self.assertRaises(EstimateError):
            estimate(1, -1)

    def test_meta_file_is_present_and_includes_greenland_shark(self) -> None:
        meta = load_meta()
        self.assertEqual(meta[1000], (5, 0))
        self.assertTrue(Path(SEED_PATH).with_name("fish_meta.json").is_file())

    def test_within_rarity_factor_scales_both_bounds(self) -> None:
        factors = load_factors()
        self.assertEqual(len(factors), 47)
        self.assertEqual(factors[606], 0.01)
        self.assertEqual(rarity_multiplier(factors[606]), 100)
        low, high = estimate(4, 0)
        self.assertEqual(estimate(4, 0, factor=factors[606]), (low * 100, high * 100))
        self.assertEqual(shiny_estimate(4, 0, factor=factors[606]),
                         (shiny_price(low * 100), shiny_price(high * 100)))
        self.assertEqual(estimate(2, 0, factor=0.2), (55, 90))
        for invalid in (0, 1.01, True):
            with self.assertRaises(EstimateError):
                estimate(2, 0, factor=invalid)

    def test_monster_bait_multiplier_scales_both_bounds(self) -> None:
        baits = load_baits()
        self.assertEqual(baits[1000], ("monster",))
        self.assertEqual(estimate(5, 0, baits=baits[1000]), (576, 936))
        custom = default_config()
        custom["bait_factors"]["monster"] = 2.5
        self.assertEqual(estimate(5, 0, custom, baits=baits[1000]), (720, 1170))
        self.assertEqual(shiny_estimate(5, 0, baits=baits[1000]), (1728, 2808))
        self.assertEqual(estimate(5, 0, baits=("fish",)), (288, 468))

    def test_bait_multipliers_use_the_lowest_relevant_value(self) -> None:
        custom = default_config()
        custom["bait_factors"] = {"fish": 1.5, "insects": 0.8}
        self.assertEqual(estimate(2, 0, custom, baits=("fish", "insects")), (9, 14))
        self.assertEqual(estimate(2, 0, custom, baits=("fish", "lures")), (11, 18))
        self.assertEqual(estimate(2, 0, custom, baits=("insects",)), (9, 14))

    def test_builtin_flying_fish_exception_has_its_own_multiplier(self) -> None:
        self.assertEqual(estimate(2, 60), (27, 44))
        exception = effective_exception(184)
        self.assertEqual(estimate(2, 60, exception=exception), (22, 35))
        self.assertEqual(shiny_estimate(2, 60, exception=exception), (66, 105))
        self.assertIn("Flying Fish", BUILTIN_EXCEPTIONS[184]["description"])

    def test_builtin_exceptions_are_json_data(self) -> None:
        self.assertEqual(load_builtin_exceptions(), BUILTIN_EXCEPTIONS)
        self.assertEqual(load_exception_file(EXCEPTIONS_PATH)[184]["location_factor"], 2.0)
        self.assertEqual(load_exception_file(EXCEPTIONS_PATH)[184]["effective_from"], "2026-12-19")
        self.assertEqual(read_exception_export(EXCEPTIONS_PATH)[184]["location_factor"], 2.0)
        self.assertEqual(json.loads(EXCEPTIONS_PATH.read_text(encoding="utf-8"))["format"], EXCEPTIONS_FORMAT)

    def test_exception_effective_from_validation_and_layers(self) -> None:
        self.assertEqual(
            normalize_exception({"effective_from": "2026-12-19"}),
            {"effective_from": "2026-12-19"},
        )
        self.assertEqual(normalize_exception({"effective_from": None}), {"effective_from": None})
        self.assertEqual(normalize_exception({"effective_from": ""}), {"effective_from": None})
        for invalid in ("19.12.2026", "2026-13-01", "2026-02-30", 20261219, True):
            with self.subTest(invalid=invalid), self.assertRaises(EstimateError):
                normalize_exception({"effective_from": invalid})
        # Clearing a built-in date in the user layer removes effective_from from
        # the merged rule without dropping the built-in multiplier.
        self.assertEqual(exception_effective_from(effective_exception(184)), "2026-12-19")
        cleared = effective_exception(184, {184: {"effective_from": None}})
        self.assertIsNotNone(cleared)
        assert cleared is not None
        self.assertEqual(cleared["location_factor"], 2.0)
        self.assertIsNone(exception_effective_from(cleared))
        # Overriding the date in the user layer wins over the built-in value.
        moved = effective_exception(184, {184: {"effective_from": "2026-12-22"}})
        self.assertEqual(exception_effective_from(moved), "2026-12-22")
        # A user-only null date leaves no effective rule.
        self.assertIsNone(effective_exception(17, {17: {"effective_from": None}}, {}))

    def test_exception_document_validation(self) -> None:
        document = {
            "format": EXCEPTIONS_FORMAT,
            "kind": "fishao-market-exceptions",
            "exceptions": {"184": {"location_factor": 2.0}},
        }
        self.assertEqual(load_exception_document(document)[184]["location_factor"], 2.0)
        with self.assertRaises(EstimateError):
            load_exception_document({**document, "format": 1})
        current = {
            "format": EXCEPTIONS_FORMAT,
            "kind": "fishao-market-exceptions",
            "exceptions": {"310": {"size_min": 24, "size_avg": 40, "size_max": 58}},
        }
        self.assertEqual(load_exception_document(current)[310]["size_avg"], 40)
        with self.assertRaises(EstimateError):
            load_exception_document({**current, "format": EXCEPTIONS_FORMAT + 1})
        with self.assertRaises(EstimateError):
            load_exception_document({})
        with self.assertRaises(EstimateError):
            load_exception_document({"format": 2, "kind": "other", "exceptions": {}})
        with self.assertRaises(EstimateError):
            load_exception_document({
                "format": 2, "kind": "fishao-market-exceptions",
                "exceptions": {"x": {"location_factor": 2.0}},
            })
        with self.assertRaises(EstimateError):
            load_exception_document({
                "format": 2, "kind": "fishao-market-exceptions",
                "exceptions": {"184": {}},
            })
        with self.assertRaises(EstimateError):
            load_exception_file(EXCEPTIONS_PATH.with_name("missing-exceptions.json"))

    def test_exception_keeps_inherited_and_fixed_values_distinct(self) -> None:
        inherited = effective_exception(184, {184: {"location_factor": 2.5}})
        self.assertEqual(estimate(2, 60, exception=inherited), (27, 44))
        self.assertEqual(effective_exception(184)["location_factor"], 2.0)
        custom = {
            "rating": 3,
            "range_low": 0.5,
            "range_high": 2,
            "shiny": 4,
            "baits": "monster",
            "description": "test",
        }
        exception = normalize_exception(custom)
        self.assertEqual(estimate(2, 60, exception=exception), (90, 360))
        self.assertEqual(shiny_estimate(2, 60, exception=exception), (360, 1440))
        self.assertEqual(estimate(2, 60, exception=normalize_exception({"factor": 0.5})), (54, 88))
        with self.assertRaises(EstimateError):
            normalize_exception({"rating": 6})
        with self.assertRaises(EstimateError):
            normalize_exception({"location_factor": 0})
        with self.assertRaises(EstimateError):
            normalize_exception({"locations": [0]})

    def test_bundled_baits_cover_the_catalog(self) -> None:
        baits = load_baits()
        self.assertEqual(len(baits), 615)
        self.assertEqual(baits[606], ("fish", "insects"))
        self.assertEqual(baits[1000], ("monster",))
        self.assertTrue(Path(SEED_PATH).with_name("fish_baits.json").is_file())

    def test_bundled_sizes_keep_the_explicit_average(self) -> None:
        sizes = load_sizes()
        self.assertEqual(len(sizes), 615)
        self.assertEqual(sizes[310], (24, 40, 58))
        self.assertEqual(sizes[1000], (502, 640, 730))
        # The average is stored, never derived from the bounds.
        self.assertTrue(any(avg != (low + high) / 2 for low, avg, high in sizes.values()))
        with self.assertRaises(EstimateError):
            validate_sizes(10, 20, 5)

    def test_size_document_validation(self) -> None:
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "sizes.json"
            path.write_text(json.dumps({"format": 1, "fish": {"14": [11, 20, 40]}}), encoding="utf-8")
            self.assertEqual(load_sizes(path)[14], (11, 20, 40))
            for broken in (
                {"format": 1, "fish": {"14": [40, 20, 11]}},
                {"format": 1, "fish": {"14": [11, 20]}},
                {"format": 1, "fish": {"14": [11, 20, True]}},
                {"format": 1, "fish": {"x": [11, 20, 40]}},
                {"format": 2, "fish": {}},
            ):
                path.write_text(json.dumps(broken), encoding="utf-8")
                with self.assertRaises(EstimateError):
                    load_sizes(path)
            with self.assertRaises(EstimateError):
                load_sizes(Path(tmp) / "missing.json")

    def test_exception_size_fields(self) -> None:
        rule = normalize_exception({"size_min": 10, "size_avg": 20, "size_max": 30})
        self.assertEqual((rule["size_min"], rule["size_avg"], rule["size_max"]), (10, 20, 30))
        self.assertEqual(normalize_exception({"size_avg": 5}), {"size_avg": 5})
        for broken in (
            {"size_min": 30, "size_max": 10},
            {"size_min": 10, "size_avg": 5},
            {"size_min": 0},
            {"size_min": True},
            {"size_min": 10.5},
        ):
            with self.subTest(broken=broken), self.assertRaises(EstimateError):
                normalize_exception(broken)

    def test_bait_labels_use_the_game_names(self) -> None:
        self.assertEqual(BAIT_LABELS, {
            "fish": ("Ryby", "Fish"),
            "insects": ("Hmyz", "Insects"),
            "dough": ("Těsta", "Dough"),
            "meat": ("Masné", "Meat"),
            "vegetal": ("Rostlinné", "Vegetal"),
            "lures": ("Nástrahy", "Lures"),
            "hook": ("Háčky", "Hook"),
            "barracuda": ("Návnada na soltýny", "Barracuda Lure"),
            "marlin": ("Návnada na marlíny", "Marlin Lure"),
            "monkfish": ("Ďasí návnada", "Monkfish Lure"),
            "monster": ("Monstrum", "Monster"),
            "pelican": ("Šírotlamčí návnada", "Pelican Lure"),
            "prehistoric": ("Prehistorické", "Prehistoric"),
            "shark": ("Žraločí", "Shark Bait"),
            "star": ("Svítivčí návnada", "Star Lure"),
            "tuna": ("Návnada na tuňáky", "Tuna Lure"),
        })

    def test_standalone_pricing_json_document_parsers(self) -> None:
        source = PRICE_DEFAULTS_PATH
        defaults = parse_price_defaults_document(json.loads(source.read_text(encoding="utf-8")))
        self.assertEqual(defaults["global"], DEFAULT_CONFIG["global"])
        self.assertEqual(defaults["base"], DEFAULT_CONFIG["base"])
        self.assertEqual(defaults["level_step"], DEFAULT_CONFIG["level_step"])
        self.assertEqual(defaults["range_low"], DEFAULT_CONFIG["range_low"])
        self.assertEqual(defaults["range_high"], DEFAULT_CONFIG["range_high"])
        self.assertEqual(defaults["shiny_factor"], DEFAULT_CONFIG["shiny_factor"])
        self.assertEqual(defaults["stats_from"], DEFAULT_STATS_FROM)

        for bad_formula in (
            {"format": 1, "kind": "wrong", "global": 1, "base": [1, 2, 3, 4, 5],
             "level_step": 40, "range_low": 0.8, "range_high": 1.3, "shiny_factor": 3},
            {"format": 1, "kind": PRICE_DEFAULTS_KIND, "global": 1, "base": [1, 2, 3, 4, 5],
             "level_step": 40, "range_low": 1.5, "range_high": 1.2, "shiny_factor": 3},
            {"format": 1, "kind": PRICE_DEFAULTS_KIND, "global": 1, "base": [1, 2, 3, 4, 5],
             "level_step": 40, "range_low": 0.8, "range_high": 1.3, "shiny_factor": 0.5},
            {"format": 1, "kind": PRICE_DEFAULTS_KIND, "global": 1, "base": [1, 2, 3, 4, 5],
             "level_step": 40, "range_low": 0.8, "range_high": 1.3, "shiny_factor": 3,
             "stats_from": "14.12.2026"},
            {"format": 1, "kind": PRICE_DEFAULTS_KIND, "extra": 1, "global": 1,
             "base": [1, 2, 3, 4, 5], "level_step": 40, "range_low": 0.8, "range_high": 1.3,
             "shiny_factor": 3},
        ):
            with self.subTest(bad_formula=bad_formula), self.assertRaises(EstimateError):
                parse_price_defaults_document(bad_formula)

        self.assertEqual(normalize_location_factors({"1": 1.0, "9": 2.9}), {"1": 1.0, "9": 2.9})
        with self.assertRaises(EstimateError):
            normalize_location_factors({"0": 1.0})

        baits = parse_bait_multipliers_document({
            "format": 1,
            "kind": "fishao-market-bait-multipliers",
            "factors": {"monster": 2.5, "fish": 1.0, "shark": 1.2},
        })
        self.assertEqual(baits, {"monster": 2.5, "shark": 1.2})
        with self.assertRaises(EstimateError):
            parse_bait_multipliers_document({
                "format": 1, "kind": "fishao-market-bait-multipliers", "factors": {"monster": 0},
            })

        locations = parse_location_multipliers_document({
            "format": 1,
            "kind": "fishao-market-location-multipliers",
            "locations": [
                {"id": 1, "name": "Laketown", "factor": 1.0},
                {"id": 9, "name": "Thombani Town", "factor": 2.9},
            ],
        })
        self.assertEqual(locations, {"1": 1.0, "9": 2.9})
        with self.assertRaises(EstimateError):
            parse_location_multipliers_document({
                "format": 1, "kind": "fishao-market-location-multipliers", "locations": [],
            })


if __name__ == "__main__":
    unittest.main()
