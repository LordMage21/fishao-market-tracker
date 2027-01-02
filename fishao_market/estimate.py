"""Fish price estimate formula and bundled wiki metadata."""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from datetime import date
from math import floor, isfinite
from pathlib import Path
from typing import cast

from .types import (
    BaitFactors, CollectionCatalog, CollectionEntry, CollectionId, EstimateConfig, ExceptionMap,
    ExceptionRule, FishBaits, FishCollections, FishFactors, FishLocations, FishMeta, FishSizes,
    FishSpots, LocationCatalog, LocationFactors, LocationSpot, PriceDefaults, SpotCatalog,
)

META_PATH: Path = Path(__file__).with_name("fish_meta.json")
FACTORS_PATH: Path = Path(__file__).with_name("fish_factors.json")
BAITS_PATH: Path = Path(__file__).with_name("fish_baits.json")
SIZES_PATH: Path = Path(__file__).with_name("fish_sizes.json")
LOCATIONS_PATH: Path = Path(__file__).with_name("locations.json")
FISH_LOCATIONS_PATH: Path = Path(__file__).with_name("fish_locations.json")
LOCATION_SPOTS_PATH: Path = Path(__file__).with_name("location_spots.json")
FISH_SPOTS_PATH: Path = Path(__file__).with_name("fish_spots.json")
COLLECTIONS_PATH: Path = Path(__file__).with_name("collections.json")
# Hand-edited balance defaults live apart from the generated wiki metadata.
DEFAULTS_DIR: Path = Path(__file__).parent / "defaults"
PRICE_DEFAULTS_PATH: Path = DEFAULTS_DIR / "price_defaults.json"
BAIT_MULTIPLIERS_PATH: Path = DEFAULTS_DIR / "bait_multipliers.json"
LOCATION_MULTIPLIERS_PATH: Path = DEFAULTS_DIR / "location_multipliers.json"
EXCEPTIONS_PATH: Path = Path(__file__).with_name("fish_exceptions.json")
EXCEPTIONS_FORMAT: int = 2
EXCEPTIONS_KIND: str = "fishao-market-exceptions"
# Built-in price defaults are bundled data (see load_default_config below), so
# a game balance update is an edit to these JSON files, not a code change.
DEFAULTS_FORMAT: int = 1
PRICE_DEFAULTS_KIND: str = "fishao-market-price-defaults"
BAIT_MULTIPLIERS_KIND: str = "fishao-market-bait-multipliers"
LOCATION_MULTIPLIERS_KIND: str = "fishao-market-location-multipliers"


class EstimateError(ValueError):
    """Invalid estimate configuration, exception or bundled metadata."""


def default_config() -> EstimateConfig:
    """Return a fresh copy of the built-in estimate configuration."""
    return {
        "global": DEFAULT_CONFIG["global"],
        "base": list(DEFAULT_CONFIG["base"]),
        "level_step": DEFAULT_CONFIG["level_step"],
        "range_low": DEFAULT_CONFIG["range_low"],
        "range_high": DEFAULT_CONFIG["range_high"],
        "shiny_factor": DEFAULT_CONFIG["shiny_factor"],
        "bait_factors": dict(DEFAULT_CONFIG["bait_factors"]),
        "location_factors": dict(DEFAULT_CONFIG["location_factors"]),
    }


def _number(value: object, name: str, *, positive: bool = True) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise EstimateError(f"{name} must be a number.")
    if positive and value <= 0:
        raise EstimateError(f"{name} must be positive.")
    return float(value)


def _length(value: object, name: str) -> int:
    """Validate a fish length in whole centimetres."""
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise EstimateError(f"{name} must be a positive integer.")
    return value


def validate_sizes(minimum: int, average: int, maximum: int) -> None:
    """Reject a size triple that is not ordered smallest <= average <= biggest."""
    if not 0 < minimum <= average <= maximum:
        raise EstimateError("Invalid fish size.")


def _factor(value: object) -> float:
    """Validate the wiki's within-rarity spawn factor (1 = an ordinary fish)."""
    factor = _number(value, "The rarity factor")
    if factor > 1:
        raise EstimateError("The rarity factor must be at most 1.")
    return factor


def rarity_multiplier(factor: object) -> float:
    """How many times rarer the fish is than an ordinary fish of its rarity."""
    return 1 / _factor(factor)


def scale_price(value: float, factor: object) -> int:
    """Apply the within-rarity multiplier, rounding half up."""
    return floor(value / _factor(factor) + 0.5)


def _round(value: int | float, multiplier: float = 1.0) -> int:
    return floor(value * multiplier + 0.5)


def _bait_factors(value: object) -> BaitFactors:
    if not isinstance(value, dict):
        raise EstimateError("The bait multipliers must be an object.")
    result: BaitFactors = {}
    for key, item in cast(dict[object, object], value).items():
        if not isinstance(key, str) or not key.strip() or len(key) > 40:
            raise EstimateError("Invalid bait multiplier key.")
        number = _number(item, f"The {key} bait multiplier")
        if number != 1.0:
            result[key] = number
    return result


def normalize_location_factors(value: object) -> LocationFactors:
    """Validate a location-ID -> multiplier map (the stored override form)."""
    if not isinstance(value, dict):
        raise EstimateError("The location multipliers must be an object.")
    result: LocationFactors = {}
    for key, item in cast(dict[object, object], value).items():
        if not isinstance(key, str) or not key.isdecimal() or int(key) <= 0:
            raise EstimateError("Invalid location multiplier key.")
        result[key] = _number(item, f"The location {key} multiplier")
    return result


def normalize_config(value: object) -> EstimateConfig:
    if not isinstance(value, dict):
        raise EstimateError("The estimate configuration must be an object.")
    raw = cast(dict[str, object], value)
    allowed = {
        "global", "base", "level_step", "range_low", "range_high", "shiny_factor",
        "bait_factors", "location_factors",
    }
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise EstimateError(f"Unknown estimate configuration field: {unknown[0]}.")
    base = raw.get("base")
    if not isinstance(base, (list, tuple)) or len(base) != 5:
        raise EstimateError("The estimate needs five rarity bases.")
    if "bait_factors" not in raw:
        raise EstimateError("The estimate is missing bait multipliers.")
    bait_factors = _bait_factors(raw["bait_factors"])
    if "shiny_factor" not in raw:
        raise EstimateError("The estimate is missing the shiny price multiplier.")
    if "location_factors" not in raw:
        raise EstimateError("The estimate is missing location multipliers.")
    config: EstimateConfig = {
        "global": _number(raw.get("global"), "The global coefficient"),
        "base": [_number(item, f"The rarity {index + 1} base") for index, item in enumerate(base)],
        "level_step": _number(raw.get("level_step"), "The level step"),
        "range_low": _number(raw.get("range_low"), "The lower range multiplier"),
        "range_high": _number(raw.get("range_high"), "The upper range multiplier"),
        "shiny_factor": _number(raw["shiny_factor"], "The shiny price multiplier"),
        "bait_factors": bait_factors,
        "location_factors": normalize_location_factors(raw["location_factors"]),
    }
    # Canonical form: a stored config may hold only deviations from the
    # defaults, so missing locations inherit them and compare equal.
    try:
        expanded = dict(DEFAULT_CONFIG["location_factors"])
    except NameError:  # while assembling DEFAULT_CONFIG itself
        expanded = {}
    expanded.update(config["location_factors"])
    config["location_factors"] = expanded
    if config["range_high"] < config["range_low"]:
        raise EstimateError("The upper range multiplier must be at least the lower one.")
    if config["shiny_factor"] < 1:
        raise EstimateError("The shiny price multiplier must be at least 1.")
    return config


def _validate_defaults_envelope(
    data: object, kind: str, label: str, allowed_keys: Collection[str] | None = None,
) -> dict[str, object]:
    """Validate format, kind, optional note and allowed keys of a pricing JSON document."""
    if (
        not isinstance(data, dict)
        or type(data.get("format")) is not int
        or data["format"] != DEFAULTS_FORMAT
        or data.get("kind") != kind
    ):
        raise EstimateError(f"Unsupported {label}.")
    raw = cast(dict[str, object], data)
    if allowed_keys is not None:
        unknown = sorted(set(raw) - set(allowed_keys))
        if unknown:
            raise EstimateError(f"Unknown field in {label}: {unknown[0]}.")
    if "note" in raw:
        note = raw["note"]
        if not isinstance(note, str) or len(note) > 300:
            raise EstimateError(f"Invalid note in {label}.")
    return raw


def _defaults_document(path: str | Path, kind: str, label: str) -> dict[str, object]:
    """Read one versioned built-in defaults document."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError(f"The {label} could not be read.") from exc
    return _validate_defaults_envelope(data, kind, label)


def _parse_iso_day(raw: object, label: str) -> str | None:
    """Validate an optional strict ``YYYY-MM-DD`` date."""
    if raw is None:
        return None
    if not isinstance(raw, str):
        raise EstimateError(f"Invalid {label}.")
    try:
        parsed = date.fromisoformat(raw)
    except ValueError as exc:
        raise EstimateError(f"Invalid {label}.") from exc
    if parsed.isoformat() != raw:
        raise EstimateError(f"Invalid {label}.")
    return raw


def _parse_stats_from(raw: object) -> str | None:
    """Validate the optional default statistics start day."""
    return _parse_iso_day(raw, "default statistics start")


def parse_price_defaults_document(data: object) -> PriceDefaults:
    """Validate one versioned price-defaults JSON document.

    This is the same format as the bundled ``defaults/price_defaults.json`` and
    the ``price_defaults`` section of the server pricing payload.
    """
    document = _validate_defaults_envelope(
        data,
        PRICE_DEFAULTS_KIND,
        "price defaults",
        (
            "format", "kind", "note", "global", "base", "level_step",
            "range_low", "range_high", "shiny_factor", "stats_from",
        ),
    )
    raw_base = document.get("base")
    if not isinstance(raw_base, (list, tuple)) or len(raw_base) != 5:
        raise EstimateError("The estimate needs five rarity bases.")
    formula: PriceDefaults = {
        "global": _number(document.get("global"), "The global coefficient"),
        "base": [_number(item, f"The rarity {index + 1} base") for index, item in enumerate(raw_base)],
        "level_step": _number(document.get("level_step"), "The level step"),
        "range_low": _number(document.get("range_low"), "The lower range multiplier"),
        "range_high": _number(document.get("range_high"), "The upper range multiplier"),
        "shiny_factor": _number(document.get("shiny_factor"), "The shiny price multiplier"),
        "stats_from": _parse_stats_from(document.get("stats_from")),
    }
    if formula["range_high"] < formula["range_low"]:
        raise EstimateError("The upper range multiplier must be at least the lower one.")
    if formula["shiny_factor"] < 1:
        raise EstimateError("The shiny price multiplier must be at least 1.")
    return formula


def parse_bait_multipliers_document(data: object) -> BaitFactors:
    """Validate one standalone bait-multipliers JSON document."""
    document = _validate_defaults_envelope(
        data,
        BAIT_MULTIPLIERS_KIND,
        "bait multipliers",
        ("format", "kind", "note", "factors"),
    )
    return _bait_factors(document.get("factors"))


def parse_location_multipliers_document(data: object) -> LocationFactors:
    """Validate one standalone location-multipliers JSON document."""
    document = _validate_defaults_envelope(
        data,
        LOCATION_MULTIPLIERS_KIND,
        "location multipliers",
        ("format", "kind", "note", "locations"),
    )
    raw_locations = document.get("locations")
    if not isinstance(raw_locations, list) or not raw_locations:
        raise EstimateError("The location multipliers are empty.")
    result: LocationFactors = {}
    for entry in cast(list[object], raw_locations):
        if not isinstance(entry, dict):
            raise EstimateError("Invalid location multiplier.")
        fields = cast(dict[str, object], entry)
        location_id = fields.get("id")
        if type(location_id) is not int or location_id <= 0 or str(location_id) in result:
            raise EstimateError("Invalid location multiplier.")
        name = fields.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise EstimateError("Invalid location multiplier name.")
        result[str(location_id)] = _number(
            fields.get("factor"), f"The location {location_id} multiplier")
    return result


def _load_price_formula(path: str | Path = PRICE_DEFAULTS_PATH) -> dict[str, object]:
    """Validate the scalar constants of the bundled formula defaults."""
    document = _defaults_document(path, PRICE_DEFAULTS_KIND, "price defaults")
    formula: dict[str, object] = {"base": document.get("base")}
    for key, name in (
        ("global", "The global coefficient"),
        ("level_step", "The level step"),
        ("range_low", "The lower range multiplier"),
        ("range_high", "The upper range multiplier"),
        ("shiny_factor", "The shiny price multiplier"),
    ):
        formula[key] = _number(document.get(key), name)
    return formula


def load_bait_multipliers(path: str | Path = BAIT_MULTIPLIERS_PATH) -> BaitFactors:
    """Load the bundled default bait multipliers; unlisted baits default to 1."""
    return parse_bait_multipliers_document(
        _defaults_document(path, BAIT_MULTIPLIERS_KIND, "bait multipliers")
    )


def load_location_multipliers(path: str | Path = LOCATION_MULTIPLIERS_PATH) -> LocationFactors:
    """Load every location's bundled default multiplier, before the global coefficient.

    Each entry also carries the location name for maintainers editing the file;
    only the ID and factor are used. Thombani Town and Marshville deviate from
    their level factor after the December 2026 rebalance.
    """
    return parse_location_multipliers_document(
        _defaults_document(path, LOCATION_MULTIPLIERS_KIND, "location multipliers")
    )


def load_default_config(
    price_path: str | Path = PRICE_DEFAULTS_PATH,
    bait_path: str | Path = BAIT_MULTIPLIERS_PATH,
    location_path: str | Path = LOCATION_MULTIPLIERS_PATH,
) -> EstimateConfig:
    """Assemble and validate the built-in estimate configuration from the bundled JSON files.

    ``base`` is the fish's expected price before the random price roll: the
    market price is uniform between ``range_low`` and ``range_high`` times it.
    The defaults are the current game range (0.8-1.3 since 14 Dec 2026).
    """
    raw: dict[str, object] = {
        **_load_price_formula(price_path),
        "bait_factors": load_bait_multipliers(bait_path),
        "location_factors": load_location_multipliers(location_path),
    }
    return normalize_config(raw)


def load_stats_from(path: str | Path = PRICE_DEFAULTS_PATH) -> str | None:
    """Default first statistics day from the bundled defaults, or None for all history.

    A missing key or an explicit JSON null means the whole history.
    """
    document = _defaults_document(path, PRICE_DEFAULTS_KIND, "price defaults")
    return _parse_stats_from(document.get("stats_from"))


# Bundled game balance is data, not code: edit the three defaults JSON files.
DEFAULT_CONFIG: EstimateConfig = load_default_config()
DEFAULT_STATS_FROM: str | None = load_stats_from()


def normalize_exception(value: object) -> ExceptionRule:
    """Validate the optional price-model overrides for one fish.

    A missing key means "inherit the catalog/custom value". A stored number is
    a fixed override; the controller drops values equal to the inherited one
    before saving.
    """
    if not isinstance(value, dict):
        raise EstimateError("The estimate exception must be an object.")
    raw = cast(dict[str, object], value)
    allowed = {
        "rating", "base", "factor", "locations", "location_factor", "baits",
        "range_low", "range_high", "shiny", "size_min", "size_avg", "size_max",
        "effective_from", "description",
    }
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise EstimateError(f"Unknown exception field: {unknown[0]}.")
    result: ExceptionRule = {}
    if "rating" in raw:
        rating = raw["rating"]
        if type(rating) is not int:
            raise EstimateError("Invalid exception rarity.")
        assert isinstance(rating, int)  # Narrow the type without changing the check.
        if not 1 <= rating <= 5:
            raise EstimateError("Invalid exception rarity.")
        result["rating"] = rating
    if "base" in raw:
        number = _number(raw["base"], "The exception base")
        if number <= 0:
            raise EstimateError("Invalid exception base.")
        result["base"] = number
    if "range_low" in raw:
        result["range_low"] = _number(raw["range_low"], "The exception lower range")
    if "range_high" in raw:
        result["range_high"] = _number(raw["range_high"], "The exception upper range")
    if (
        "range_low" in result
        and "range_high" in result
        and result["range_high"] < result["range_low"]
    ):
        raise EstimateError("Invalid exception range.")
    if "shiny" in raw:
        number = _number(raw["shiny"], "The exception shiny")
        if number < 1:
            raise EstimateError("Invalid exception shiny.")
        result["shiny"] = number
    for key in ("size_min", "size_avg", "size_max"):
        if key in raw:
            result[key] = _length(raw[key], f"The exception {key}")
    sizes = (result.get("size_min"), result.get("size_avg"), result.get("size_max"))
    known = [value for value in sizes if value is not None]
    if len(known) > 1 and known != sorted(known):
        raise EstimateError("Invalid exception size.")
    if "factor" in raw:
        result["factor"] = _factor(raw["factor"])
    if "location_factor" in raw:
        result["location_factor"] = _number(
            raw["location_factor"], "The exception location multiplier")
    if "locations" in raw:
        locations = raw["locations"]
        if isinstance(locations, str):
            locations = [item.strip() for item in locations.split(",") if item.strip()]
        if not isinstance(locations, (list, tuple)) or len(locations) > 100:
            raise EstimateError("Invalid exception locations.")
        cleaned: list[int] = []
        for item in locations:
            if isinstance(item, bool) or not isinstance(item, (int, str)):
                raise EstimateError("Invalid exception locations.")
            try:
                location_id = int(item)
            except (TypeError, ValueError) as exc:
                raise EstimateError("Invalid exception locations.") from exc
            if location_id <= 0:
                raise EstimateError("Invalid exception locations.")
            if location_id not in cleaned:
                cleaned.append(location_id)
        result["locations"] = tuple(cleaned)
    if "baits" in raw:
        baits = raw["baits"]
        if isinstance(baits, str):
            baits = [item.strip() for item in baits.split(",") if item.strip()]
        if not isinstance(baits, (list, tuple)) or any(
            not isinstance(item, str) or not item.strip() or len(item) > 40 for item in baits
        ):
            raise EstimateError("Invalid exception baits.")
        result["baits"] = cast(tuple[str, ...], tuple(baits))
    if "effective_from" in raw:
        effective_from = raw["effective_from"]
        if effective_from is None:
            # Explicit None lets a user exception clear a built-in start date.
            result["effective_from"] = None
        elif isinstance(effective_from, str) and not effective_from.strip():
            result["effective_from"] = None
        else:
            result["effective_from"] = _parse_iso_day(
                effective_from, "exception effective date")
    if "description" in raw:
        description = raw["description"]
        if not isinstance(description, str) or len(description) > 300:
            raise EstimateError("Invalid exception description.")
        if description.strip():
            result["description"] = description.strip()
    return result


def load_exception_document(data: object) -> ExceptionMap:
    """Validate one versioned exceptions document and return its rules."""
    if (
        not isinstance(data, dict)
        or type(data.get("format")) is not int
        or data["format"] != EXCEPTIONS_FORMAT
        or data.get("kind") != EXCEPTIONS_KIND
    ):
        raise EstimateError("This is not a FISHAO estimate exceptions document.")
    raw_exceptions = data.get("exceptions")
    if not isinstance(raw_exceptions, dict):
        raise EstimateError("The exceptions document has no exceptions.")
    result: ExceptionMap = {}
    for raw_id, value in raw_exceptions.items():
        if not isinstance(raw_id, str) or not raw_id.isdecimal():
            raise EstimateError("Invalid fish ID in the exceptions document.")
        fish_id = int(raw_id)
        if fish_id <= 0 or fish_id in result:
            raise EstimateError("Invalid or duplicate fish in the exceptions document.")
        try:
            rule = normalize_exception(value)
        except (ValueError, TypeError) as exc:
            raise EstimateError("Invalid exception in the exceptions document.") from exc
        if not rule:
            raise EstimateError("An exception in the exceptions document is empty.")
        result[fish_id] = rule
    return result


def load_exception_file(path: str | Path, max_bytes: int | None = None) -> ExceptionMap:
    """Read and validate a versioned exceptions document from disk."""
    try:
        with Path(path).open("rb") as handle:
            raw = handle.read(max_bytes + 1) if max_bytes is not None else handle.read()
        if max_bytes is not None and len(raw) > max_bytes:
            raise EstimateError("The exceptions file is too large.")
        data = json.loads(raw)
    except EstimateError:
        raise
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError("The exceptions file could not be read.") from exc
    return load_exception_document(data)


def load_builtin_exceptions(path: str | Path = EXCEPTIONS_PATH) -> ExceptionMap:
    """Load the bundled game rules; defaults are never copied into them."""
    return load_exception_file(path)


def exception_effective_from(rule: ExceptionRule | None) -> str | None:
    """Return the ISO start day of an exception rule, or None when unbounded."""
    if not rule:
        return None
    value = rule.get("effective_from")
    return value if isinstance(value, str) and value else None


def effective_exception(
    fish_id: int,
    user_exceptions: ExceptionMap | None = None,
    system_exceptions: ExceptionMap | None = None,
) -> ExceptionRule | None:
    """Merge system (bundled or server-overridden) and user rules for a fish.

    ``system_exceptions`` is the effective built-in layer; ``None`` means the
    bundled ``BUILTIN_EXCEPTIONS``. User values always win over system rules;
    a user ``effective_from: None`` clears a system start date.
    """
    system = BUILTIN_EXCEPTIONS if system_exceptions is None else system_exceptions
    merged = system.get(fish_id, {}).copy()
    if user_exceptions is not None:
        merged.update(user_exceptions.get(fish_id, {}))
    if "effective_from" in merged and merged["effective_from"] is None:
        merged.pop("effective_from")
    return merged or None


def location_multiplier(
    level: int,
    config: EstimateConfig,
    locations: Mapping[int, int] | None = None,
    spot_parents: Mapping[int, int] | None = None,
) -> float:
    """Price multiplier of the cheapest location/spot, or the level fallback.

    For a sub-location (spot), an explicit ``location_factors[str(spot_id)]``
    overrides its parent location directly (never multiplied); otherwise it
    inherits ``location_factors[str(parent_id)]`` and finally the parent's
    unlock-level formula.
    """
    if locations:
        factors = config["location_factors"]
        parents = spot_parents or {}

        def resolve(loc_id: int, loc_level: int) -> float:
            direct = factors.get(str(loc_id))
            if direct is not None:
                return direct
            parent_id = parents.get(loc_id)
            if parent_id is not None:
                parent_factor = factors.get(str(parent_id))
                if parent_factor is not None:
                    return parent_factor
            # Lucky Raft (level 100) behaves as a base location in Tracker estimates.
            return 1 + (0 if loc_level == 100 else loc_level) / config["level_step"]

        return min(
            resolve(location, location_level)
            for location, location_level in locations.items()
        )
    return 1 + level / config["level_step"]


def estimate(
    rating: int,
    level: int,
    config: EstimateConfig | None = None,
    factor: object = 1.0,
    baits: Collection[str] = (),
    exception: object = None,
    locations: Mapping[int, int] | None = None,
    spot_parents: Mapping[int, int] | None = None,
) -> tuple[int, int]:
    """Default or custom price range for one fish.

    ``locations`` maps the fish's location/spot IDs to their unlock levels; the
    cheapest location sets the price. Without locations the level formula is
    used, which also keeps fish missing from the wiki asset working.
    """
    if type(rating) is not int or not 1 <= rating <= 5:
        raise EstimateError("Rarity must be between 1 and 5.")
    if type(level) is not int or level < 0:
        raise EstimateError("The location level must be a non-negative integer.")
    settings: EstimateConfig = DEFAULT_CONFIG if config is None else normalize_config(config)
    rule = normalize_exception(exception) if exception else None
    location_factor: float | None = None
    if rule is not None:
        rating = rule.get("rating", rating)
        factor = rule.get("factor", factor)
        baits = rule.get("baits", baits)
        base = rule.get("base", settings["base"][rating - 1])
        lower = rule.get("range_low", settings["range_low"])
        upper = rule.get("range_high", settings["range_high"])
        location_factor = rule.get("location_factor")
        if "locations" in rule:
            allowed = set(rule["locations"])
            locations = {key: value for key, value in (locations or {}).items() if key in allowed}
    else:
        base = settings["base"][rating - 1]
        lower = settings["range_low"]
        upper = settings["range_high"]
    if upper < lower:
        raise EstimateError("The upper range multiplier must be at least the lower one.")
    # A custom exception multiplier of 1 means "no override": use the fish's
    # locations (or the level fallback) instead.
    if location_factor is not None and location_factor != 1.0:
        multiplier = location_factor
    else:
        multiplier = location_multiplier(level, settings, locations, spot_parents)
    raw = settings["global"] * base * multiplier
    low = scale_price(floor(raw * lower + 0.5), factor)
    high = scale_price(floor(raw * upper + 0.5), factor)
    if baits:
        # A fish with several baits inherits the worst (lowest) multiplier.
        multiplier = min(settings["bait_factors"].get(key, 1.0) for key in baits)
        if multiplier != 1.0:
            low, high = _round(low, multiplier), _round(high, multiplier)
    return low, high


def shiny_price(value: int | float, factor: float = DEFAULT_CONFIG["shiny_factor"]) -> int:
    """Return the shiny price derived from a regular price."""
    return floor(value * factor + 0.5)


def shiny_estimate(
    rating: int,
    level: int,
    config: EstimateConfig | None = None,
    factor: object = 1.0,
    baits: Collection[str] = (),
    exception: object = None,
    locations: Mapping[int, int] | None = None,
    spot_parents: Mapping[int, int] | None = None,
) -> tuple[int, int]:
    """Custom estimate for the shiny variant, using the configured multiplier."""
    settings: EstimateConfig = DEFAULT_CONFIG if config is None else normalize_config(config)
    low, high = estimate(
        rating, level, settings, factor, baits, exception, locations, spot_parents,
    )
    shiny_factor = settings["shiny_factor"]
    if exception:
        shiny_factor = normalize_exception(exception).get("shiny", shiny_factor)
    return shiny_price(low, shiny_factor), shiny_price(high, shiny_factor)


def load_meta(path: str | Path = META_PATH) -> FishMeta:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError("The fish metadata could not be read.") from exc
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("fish"), dict):
        raise EstimateError("Unsupported fish metadata.")
    result: FishMeta = {}
    for raw_id, value in data["fish"].items():
        if not isinstance(raw_id, str) or not raw_id.isdecimal() or not isinstance(value, list) or len(value) != 2:
            raise EstimateError("Invalid fish metadata.")
        rating, level = value
        if type(rating) is not int or not 1 <= rating <= 5:
            raise EstimateError("Invalid rarity in fish metadata.")
        if type(level) is not int or level < 0:
            raise EstimateError("Invalid location level in fish metadata.")
        result[int(raw_id)] = (rating, level)
    return result


def load_factors(path: str | Path = FACTORS_PATH) -> FishFactors:
    """Load the bundled within-rarity factors; ordinary fish are omitted."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError("The fish rarity factors could not be read.") from exc
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("fish"), dict):
        raise EstimateError("Unsupported fish rarity factors.")
    result: FishFactors = {}
    for raw_id, value in data["fish"].items():
        if not isinstance(raw_id, str) or not raw_id.isdecimal():
            raise EstimateError("Invalid fish rarity factor.")
        result[int(raw_id)] = _factor(value)
    return result


def load_baits(path: str | Path = BAITS_PATH) -> FishBaits:
    """Load the bundled bait keys; fish without baits are omitted."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError("The fish baits could not be read.") from exc
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("fish"), dict):
        raise EstimateError("Unsupported fish baits.")
    result: FishBaits = {}
    for raw_id, value in data["fish"].items():
        if not isinstance(raw_id, str) or not raw_id.isdecimal():
            raise EstimateError("Invalid fish bait.")
        if not isinstance(value, list) or any(
            not isinstance(item, str) or not item.strip() or len(item) > 40 for item in value
        ):
            raise EstimateError("Invalid fish bait.")
        result[int(raw_id)] = cast(tuple[str, ...], tuple(value))
    return result


def load_sizes(path: str | Path = SIZES_PATH) -> FishSizes:
    """Load the bundled (smallest, average, biggest) lengths in centimetres."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError("The fish sizes could not be read.") from exc
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("fish"), dict):
        raise EstimateError("Unsupported fish sizes.")
    result: FishSizes = {}
    for raw_id, value in data["fish"].items():
        if not isinstance(raw_id, str) or not raw_id.isdecimal():
            raise EstimateError("Invalid fish size.")
        if not isinstance(value, list) or len(value) != 3:
            raise EstimateError("Invalid fish size.")
        minimum, average, maximum = (
            _length(item, "A fish size") for item in cast(list[object], value)
        )
        validate_sizes(minimum, average, maximum)
        result[int(raw_id)] = (minimum, average, maximum)
    return result


def load_locations(path: str | Path = LOCATIONS_PATH) -> LocationCatalog:
    """Load the bundled location names and unlock levels."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError("The location catalog could not be read.") from exc
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("locations"), dict):
        raise EstimateError("Unsupported location catalog.")
    result: LocationCatalog = {}
    for raw_id, value in data["locations"].items():
        if not isinstance(raw_id, str) or not raw_id.isdecimal():
            raise EstimateError("Invalid location.")
        if not isinstance(value, list) or len(value) != 2:
            raise EstimateError("Invalid location.")
        name, level = value
        if not isinstance(name, str) or not name.strip() or len(name) > 80:
            raise EstimateError("Invalid location name.")
        if type(level) is not int or level < 0:
            raise EstimateError("Invalid location level.")
        result[int(raw_id)] = (name, level)
    return result


def load_fish_locations(path: str | Path = FISH_LOCATIONS_PATH) -> FishLocations:
    """Load which locations each fish can be caught in."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError("The fish locations could not be read.") from exc
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("fish"), dict):
        raise EstimateError("Unsupported fish locations.")
    result: FishLocations = {}
    for raw_id, value in data["fish"].items():
        if not isinstance(raw_id, str) or not raw_id.isdecimal():
            raise EstimateError("Invalid fish location.")
        if not isinstance(value, list) or any(type(item) is not int or item <= 0 for item in value):
            raise EstimateError("Invalid fish location.")
        result[int(raw_id)] = tuple(value)
    return result


def load_location_spots(path: str | Path = LOCATION_SPOTS_PATH) -> SpotCatalog:
    """Load the bundled sub-location (zone/pond/pier/boat/raft/lake) definitions."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError("The location spots could not be read.") from exc
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("spots"), list):
        raise EstimateError("Unsupported location spots.")
    result: SpotCatalog = {}
    for entry in cast(list[object], data["spots"]):
        if not isinstance(entry, dict):
            raise EstimateError("Invalid location spot.")
        raw = cast(dict[str, object], entry)
        spot_id = raw.get("id")
        parent_id = raw.get("parent_id")
        if type(spot_id) is not int or spot_id <= 0 or spot_id in result:
            raise EstimateError("Invalid or duplicate location spot ID.")
        if type(parent_id) is not int or parent_id <= 0:
            raise EstimateError("Invalid location spot parent ID.")
        code = raw.get("code")
        name_cs = raw.get("name_cs")
        name_en = raw.get("name_en")
        if not all(isinstance(v, str) and v.strip() for v in (code, name_cs, name_en)):
            raise EstimateError("Invalid location spot label.")
        spot: LocationSpot = {
            "id": spot_id,
            "parent_id": parent_id,
            "code": cast(str, code).strip(),
            "wiki_key": cast(str, raw.get("wiki_key", "")).strip()
            if isinstance(raw.get("wiki_key", ""), str) else "",
            "name_cs": cast(str, name_cs).strip(),
            "name_en": cast(str, name_en).strip(),
            "hint_cs": cast(str, raw.get("hint_cs", "")).strip()
            if isinstance(raw.get("hint_cs", ""), str) else "",
            "hint_en": cast(str, raw.get("hint_en", "")).strip()
            if isinstance(raw.get("hint_en", ""), str) else "",
        }
        map_group = raw.get("map_group")
        if isinstance(map_group, str) and map_group.strip():
            spot["map_group"] = map_group.strip()
        result[spot_id] = spot
    return result


def load_fish_spots(path: str | Path = FISH_SPOTS_PATH) -> FishSpots:
    """Load which sub-locations each fish can be caught in."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError("The fish spots could not be read.") from exc
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("fish"), dict):
        raise EstimateError("Unsupported fish spots.")
    result: FishSpots = {}
    for raw_id, value in data["fish"].items():
        if not isinstance(raw_id, str) or not raw_id.isdecimal():
            raise EstimateError("Invalid fish spot.")
        if not isinstance(value, list) or any(type(item) is not int or item <= 0 for item in value):
            raise EstimateError("Invalid fish spot.")
        result[int(raw_id)] = tuple(value)
    return result


def spot_parent_map(spots: Mapping[int, LocationSpot]) -> dict[int, int]:
    """Return ``{spot_id: parent_location_id}`` for multiplier inheritance."""
    return {spot_id: spot["parent_id"] for spot_id, spot in spots.items()}


def load_collections(path: str | Path = COLLECTIONS_PATH) -> CollectionCatalog:
    """Load non-location species collections from ``collections.json``.

    Collections are stored in a standalone, human-editable JSON file so new
    in-game species groups can be added without modifying Python or QML code.
    """
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError("The fish collections could not be read.") from exc
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("collections"), list):
        raise EstimateError("Unsupported fish collections.")
    result: CollectionCatalog = {}
    for entry in cast(list[object], data["collections"]):
        if not isinstance(entry, dict):
            raise EstimateError("Invalid fish collection entry.")
        raw = cast(dict[str, object], entry)
        cid = raw.get("id")
        name_cs = raw.get("name_cs")
        name_en = raw.get("name_en")
        raw_fish = raw.get("fish")
        if not isinstance(cid, str) or not cid.strip() or len(cid.strip()) > 60 or cid.strip() in result:
            raise EstimateError("Invalid or duplicate collection ID.")
        if not all(isinstance(v, str) and v.strip() and len(v.strip()) <= 80 for v in (name_cs, name_en)):
            raise EstimateError("Invalid collection label.")
        if not isinstance(raw_fish, list):
            raise EstimateError("Invalid collection fish list.")
        fish_ids: list[int] = []
        seen_fish: set[int] = set()
        for item in cast(list[object], raw_fish):
            if type(item) is not int or item <= 0:
                raise EstimateError("Invalid fish ID in collection.")
            if item not in seen_fish:
                seen_fish.add(item)
                fish_ids.append(item)
        key = cid.strip()
        result[key] = {
            "id": key,
            "name_cs": cast(str, name_cs).strip(),
            "name_en": cast(str, name_en).strip(),
            "fish": tuple(fish_ids),
        }
    return result


def fish_collection_map(collections: Mapping[CollectionId, CollectionEntry]) -> FishCollections:
    """Invert a collection catalog into ``{fish_id: (collection_id, ...)}``."""
    grouped: dict[int, list[CollectionId]] = {}
    for cid, entry in collections.items():
        for fish_id in entry["fish"]:
            grouped.setdefault(fish_id, []).append(cid)
    return {fish_id: tuple(cids) for fish_id, cids in grouped.items()}


# Bundled game rules are data, not code: edit fish_exceptions.json instead.
BUILTIN_EXCEPTIONS: ExceptionMap = load_builtin_exceptions()
