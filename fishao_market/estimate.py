"""Fish price estimate formula and bundled wiki metadata."""

import json
from math import floor, isfinite
from pathlib import Path

META_PATH = Path(__file__).with_name("fish_meta.json")
FACTORS_PATH = Path(__file__).with_name("fish_factors.json")
BAITS_PATH = Path(__file__).with_name("fish_baits.json")
EXCEPTIONS_PATH = Path(__file__).with_name("fish_exceptions.json")
EXCEPTIONS_FORMAT = 1
EXCEPTIONS_KIND = "fishao-market-exceptions"
SHINY_FACTOR = 3.0
DEFAULT_CONFIG = {
    "global": 0.9,
    "base": [3, 9, 24, 72, 240],
    "level_step": 40,
    "range": 2.5,
    "shiny_factor": SHINY_FACTOR,
    "monster_factor": 2.0,
}
MONSTER_BAIT = "monster"


class EstimateError(ValueError):
    pass


def default_config():
    return {key: list(value) if isinstance(value, list) else value for key, value in DEFAULT_CONFIG.items()}


def _number(value, name, *, positive=True):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not isfinite(value):
        raise EstimateError(f"{name} must be a number.")
    if positive and value <= 0:
        raise EstimateError(f"{name} must be positive.")
    return float(value)


def _factor(value):
    """Validate the wiki's within-rarity spawn factor (1 = an ordinary fish)."""
    factor = _number(value, "The rarity factor")
    if factor > 1:
        raise EstimateError("The rarity factor must be at most 1.")
    return factor


def rarity_multiplier(factor):
    """How many times rarer the fish is than an ordinary fish of its rarity."""
    return 1 / _factor(factor)


def scale_price(value, factor):
    """Apply the within-rarity multiplier, rounding half up."""
    return floor(value / _factor(factor) + 0.5)


def _round(value, multiplier=1.0):
    return floor(value * multiplier + 0.5)


def normalize_config(value):
    if not isinstance(value, dict):
        raise EstimateError("The estimate configuration must be an object.")
    base = value.get("base")
    if not isinstance(base, (list, tuple)) or len(base) != 5:
        raise EstimateError("The estimate needs five rarity bases.")
    config = {
        "global": _number(value.get("global"), "The global coefficient"),
        "base": [_number(item, f"The rarity {index + 1} base") for index, item in enumerate(base)],
        "level_step": _number(value.get("level_step"), "The level step"),
        "range": _number(value.get("range"), "The upper range multiplier"),
        "shiny_factor": _number(
            value.get("shiny_factor", SHINY_FACTOR),
            "The shiny price multiplier",
        ),
        "monster_factor": _number(
            value.get("monster_factor", DEFAULT_CONFIG["monster_factor"]),
            "The Monster Bait multiplier",
        ),
    }
    if config["range"] < 1:
        raise EstimateError("The upper range multiplier must be at least 1.")
    if config["shiny_factor"] < 1:
        raise EstimateError("The shiny price multiplier must be at least 1.")
    if config["monster_factor"] < 1:
        raise EstimateError("The Monster Bait multiplier must be at least 1.")
    return config


def normalize_exception(value):
    """Validate the optional price-model overrides for one fish.

    A missing key means "inherit the catalog/custom value". A stored number is
    a fixed override; the controller drops values equal to the inherited one
    before saving.
    """
    if not isinstance(value, dict):
        raise EstimateError("The estimate exception must be an object.")
    result = {}
    if "rating" in value:
        rating = value["rating"]
        if type(rating) is not int or not 1 <= rating <= 5:
            raise EstimateError("Invalid exception rarity.")
        result["rating"] = rating
    for key, minimum in (("base", 0), ("range", 1), ("shiny", 1)):
        if key in value:
            number = _number(value[key], f"The exception {key}")
            if number < minimum or (key == "base" and number <= 0):
                raise EstimateError(f"Invalid exception {key}.")
            result[key] = number
    if "factor" in value:
        result["factor"] = _factor(value["factor"])
    if "level" in value:
        level = value["level"]
        if type(level) is not int or level < 0:
            raise EstimateError("Invalid exception location level.")
        result["level"] = level
    if "baits" in value:
        baits = value["baits"]
        if isinstance(baits, str):
            baits = [item.strip() for item in baits.split(",") if item.strip()]
        if not isinstance(baits, (list, tuple)) or any(
            not isinstance(item, str) or not item.strip() or len(item) > 40 for item in baits
        ):
            raise EstimateError("Invalid exception baits.")
        result["baits"] = tuple(baits)
    if "description" in value:
        description = value["description"]
        if not isinstance(description, str) or len(description) > 300:
            raise EstimateError("Invalid exception description.")
        if description.strip():
            result["description"] = description.strip()
    return result


def load_exception_document(data):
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
    result = {}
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


def load_exception_file(path, max_bytes=None):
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


def load_builtin_exceptions(path=EXCEPTIONS_PATH):
    """Load the bundled game rules; defaults are never copied into them."""
    return load_exception_file(path)


def effective_exception(fish_id, user_exceptions=None):
    """Merge the built-in game rules with one user exception for a fish."""
    merged = dict(BUILTIN_EXCEPTIONS.get(fish_id, {}))
    if user_exceptions is None:
        return merged or None
    merged.update(user_exceptions.get(fish_id, {}))
    return merged or None


def estimate(rating, level, config=None, factor=1.0, baits=(), exception=None):
    if type(rating) is not int or not 1 <= rating <= 5:
        raise EstimateError("Rarity must be between 1 and 5.")
    if type(level) is not int or level < 0:
        raise EstimateError("The location level must be a non-negative integer.")
    config = DEFAULT_CONFIG if config is None else normalize_config(config)
    if exception:
        exception = normalize_exception(exception)
        rating = exception.get("rating", rating)
        level = exception.get("level", level)
        factor = exception.get("factor", factor)
        baits = exception.get("baits", baits)
        base = exception.get("base", config["base"][rating - 1])
        upper = exception.get("range", config["range"])
    else:
        base = config["base"][rating - 1]
        upper = config["range"]
    raw = config["global"] * base * (1 + level / config["level_step"])
    low = scale_price(floor(raw + 0.5), factor)
    high = scale_price(floor(raw * upper + 0.5), factor)
    if MONSTER_BAIT in baits:
        low, high = _round(low, config["monster_factor"]), _round(high, config["monster_factor"])
    return low, high


def shiny_price(value, factor=SHINY_FACTOR):
    """Return the shiny price derived from a regular price."""
    return floor(value * factor + 0.5)


def shiny_estimate(rating, level, config=None, factor=1.0, baits=(), exception=None):
    """Custom estimate for the shiny variant, using the configured multiplier."""
    config = DEFAULT_CONFIG if config is None else normalize_config(config)
    low, high = estimate(rating, level, config, factor, baits, exception)
    shiny_factor = config["shiny_factor"]
    if exception:
        exception = normalize_exception(exception)
        shiny_factor = exception.get("shiny", shiny_factor)
    return shiny_price(low, shiny_factor), shiny_price(high, shiny_factor)


def load_meta(path=META_PATH):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError("The fish metadata could not be read.") from exc
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("fish"), dict):
        raise EstimateError("Unsupported fish metadata.")
    result = {}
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


def load_factors(path=FACTORS_PATH):
    """Load the bundled within-rarity factors; ordinary fish are omitted."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError("The fish rarity factors could not be read.") from exc
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("fish"), dict):
        raise EstimateError("Unsupported fish rarity factors.")
    result = {}
    for raw_id, value in data["fish"].items():
        if not isinstance(raw_id, str) or not raw_id.isdecimal():
            raise EstimateError("Invalid fish rarity factor.")
        result[int(raw_id)] = _factor(value)
    return result


def load_baits(path=BAITS_PATH):
    """Load the bundled bait keys; fish without baits are omitted."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeError) as exc:
        raise EstimateError("The fish baits could not be read.") from exc
    if not isinstance(data, dict) or data.get("format") != 1 or not isinstance(data.get("fish"), dict):
        raise EstimateError("Unsupported fish baits.")
    result = {}
    for raw_id, value in data["fish"].items():
        if not isinstance(raw_id, str) or not raw_id.isdecimal():
            raise EstimateError("Invalid fish bait.")
        if not isinstance(value, list) or any(
            not isinstance(item, str) or not item.strip() or len(item) > 40 for item in value
        ):
            raise EstimateError("Invalid fish bait.")
        result[int(raw_id)] = tuple(value)
    return result


# Bundled game rules are data, not code: edit fish_exceptions.json instead.
BUILTIN_EXCEPTIONS = load_builtin_exceptions()
