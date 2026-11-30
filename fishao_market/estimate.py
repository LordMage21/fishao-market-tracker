"""Fish price estimate formula and bundled wiki metadata."""

import json
from math import floor, isfinite
from pathlib import Path

META_PATH = Path(__file__).with_name("fish_meta.json")
SHINY_FACTOR = 3.0
DEFAULT_CONFIG = {
    "global": 0.9,
    "base": [3, 9, 24, 72, 240],
    "level_step": 40,
    "range": 2.5,
    "shiny_factor": SHINY_FACTOR,
}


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
    }
    if config["range"] < 1:
        raise EstimateError("The upper range multiplier must be at least 1.")
    if config["shiny_factor"] < 1:
        raise EstimateError("The shiny price multiplier must be at least 1.")
    return config


def estimate(rating, level, config=None):
    if type(rating) is not int or not 1 <= rating <= 5:
        raise EstimateError("Rarity must be between 1 and 5.")
    if type(level) is not int or level < 0:
        raise EstimateError("The location level must be a non-negative integer.")
    config = DEFAULT_CONFIG if config is None else normalize_config(config)
    raw = config["global"] * config["base"][rating - 1] * (1 + level / config["level_step"])
    return floor(raw + 0.5), floor(raw * config["range"] + 0.5)


def shiny_price(value, factor=SHINY_FACTOR):
    """Return the shiny price derived from a regular price."""
    return floor(value * factor + 0.5)


def shiny_estimate(rating, level, config=None):
    """Custom estimate for the shiny variant, using the configured multiplier."""
    config = DEFAULT_CONFIG if config is None else normalize_config(config)
    low, high = estimate(rating, level, config)
    factor = config["shiny_factor"]
    return shiny_price(low, factor), shiny_price(high, factor)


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
