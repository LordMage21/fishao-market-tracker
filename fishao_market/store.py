"""Local catalog and daily observations, with versioned JSON backups."""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import unicodedata
from collections import defaultdict
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile
from typing import TypeAlias, cast

from .assets import inspect_asset_pack
from .hud.hotkey import DEFAULT_HOTKEY, normalize_hotkey
from .estimate import (
    BAIT_MULTIPLIERS_KIND, BUILTIN_EXCEPTIONS, DEFAULT_STATS_FROM, DEFAULTS_FORMAT,
    EXCEPTIONS_FORMAT, EXCEPTIONS_KIND, PRICE_DEFAULTS_KIND, EstimateError, default_config,
    effective_exception, estimate, exception_effective_from, load_baits,
    load_exception_document, load_exception_file, load_factors,
    load_fish_locations, load_fish_spots, load_location_spots, load_locations, load_meta,
    load_sizes, normalize_config, normalize_exception, normalize_location_factors,
    parse_bait_multipliers_document, parse_price_defaults_document, scale_price,
    shiny_estimate, shiny_price, spot_parent_map,
)
from .sources import (
    Estimates, FishNames, MarketSnapshot, ServerPricingPayload, ServerSyncPayload, TrackerHistory,
    utc_stamp,
)
from .types import (
    BackupData, BaitFactors, CatalogRow, EstimateConfig, ExceptionMap,
    ExceptionRule, FishBaits, FishFactors, FishLocations, FishMeta, FishSizes,
    FishSpots, LocationCatalog, LocationFactors, ObservationRow, PriceDefaults, PriceRange,
    SourceName, SpotCatalog,
)

SEED_PATH: Path = Path(__file__).with_name("seed.json")
MAX_BACKUP: int = 128 * 1024 * 1024
MAX_EXCEPTIONS: int = 4 * 1024 * 1024
MAX_PRICE: int = 1_000_000_000
FORMAT: int = 2
TRACKER_MONTH_PREFIX: str = "tracker-month:"
CUSTOM_ESTIMATE_KEY: str = "custom_estimate"
STATS_START_KEY: str = "stats_start"
SHOW_DEFAULT_ESTIMATE_KEY: str = "show_default_estimate"
CATALOG_ADDED_KEY: str = "catalog_added"
FISH_META_EXTRA_KEY: str = "fish_meta_extra"
FISH_FACTOR_EXTRA_KEY: str = "fish_factor_extra"
FISH_BAIT_EXTRA_KEY: str = "fish_bait_extra"
FISH_SIZE_EXTRA_KEY: str = "fish_size_extra"
FISH_LOCATION_EXTRA_KEY: str = "fish_location_extra"
LOCATION_EXTRA_KEY: str = "location_extra"
FISH_SPOT_EXTRA_KEY: str = "fish_spot_extra"
ESTIMATE_EXCEPTIONS_KEY: str = "estimate_exceptions"
SERVER_SYNC_REVISION_KEY: str = "server_sync_revision"
SERVER_SYNC_AT_KEY: str = "server_sync_at"
SERVER_SYNC_AUTO_KEY: str = "server_sync_auto"
DEFAULT_SERVER_SYNC_AUTO: bool = True
PRICE_DEFAULTS_OVERRIDE_KEY: str = "price_defaults_override"
BAIT_MULTIPLIERS_OVERRIDE_KEY: str = "bait_multipliers_override"
LOCATION_MULTIPLIERS_OVERRIDE_KEY: str = "location_multipliers_override"
SYSTEM_EXCEPTIONS_OVERRIDE_KEY: str = "system_exceptions_override"
SERVER_PRICING_ETAG_KEY: str = "server_pricing_etag"
PRICING_AUTO_SYNC_KEY: str = "pricing_auto_sync"
DEFAULT_PRICING_AUTO_SYNC: bool = True
ASSET_PACK_DIR_KEY: str = "asset_pack_dir"
RARITY_PRICE_START: str = "2026-12-01"  # First market day with within-rarity pricing.
THEMES: tuple[str, ...] = ("deep_ocean", "dark_wood", "alpine_lake")
DEFAULT_THEME: str = "alpine_lake"
HUD_STYLES: tuple[str, ...] = ("inline_pills", "corner_gauge", "floating_tabs", "side_panel")
DEFAULT_HUD_STYLE: str = "side_panel"
HUD_RECOGNITION_MODES: tuple[str, ...] = ("names", "icons")
HUD_RECOGNITION_KEY: str = "hud_recognition"
HUD_HOTKEY_KEY: str = "hud_hotkey"
DEFAULT_HUD_HOTKEY: str = DEFAULT_HOTKEY
DEFAULT_HUD_OPACITY: int = 100
MIN_HUD_OPACITY: int = 30
MAX_HUD_OPACITY: int = 100
DEFAULT_HUD_AUTO_ARM: bool = False
SALE_HIGH_THRESHOLD_KEY: str = "sale_high_threshold"
DEFAULT_SALE_HIGH_THRESHOLD: int = 90
MIN_SALE_HIGH_THRESHOLD: int = 60
MAX_SALE_HIGH_THRESHOLD: int = 100
SALE_HIGH_THRESHOLD: float = float(DEFAULT_SALE_HIGH_THRESHOLD)
SALE_MID_THRESHOLD: float = 65.0

TABLES: dict[str, tuple[str, ...]] = {
    "catalog": ("id", "name_cs", "name_en"),
    "estimates": ("fish_id", "low", "high"),
    "wiki_days": ("day", "recorded_at"),
    "observations": ("fish_id", "day", "shiny", "price", "source", "recorded_at"),
}

# One row of each backup table, in ``TABLES`` column order.
EstimateRow: TypeAlias = tuple[int, int, int]
SettingsRow: TypeAlias = tuple[str, str]
# ``observations`` rows read back from SQLite: day, price and source.
ObservationDetail: TypeAlias = tuple[str, int, str]

OBSERVATIONS_SCHEMA: str = """
CREATE TABLE IF NOT EXISTS observations(
    fish_id INTEGER NOT NULL REFERENCES catalog(id),
    day TEXT NOT NULL, shiny INTEGER NOT NULL CHECK(shiny IN (0,1)),
    price INTEGER NOT NULL CHECK(price > 0),
    source TEXT NOT NULL CHECK(source IN ('wiki','manual','tracker')), recorded_at TEXT NOT NULL,
    PRIMARY KEY(fish_id, day, shiny));
"""

SCHEMA: str = """
CREATE TABLE IF NOT EXISTS catalog(
    id INTEGER PRIMARY KEY CHECK(id > 0), name_cs TEXT NOT NULL, name_en TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS estimates(
    fish_id INTEGER PRIMARY KEY REFERENCES catalog(id),
    low INTEGER NOT NULL CHECK(low > 0), high INTEGER NOT NULL CHECK(high >= low));
CREATE TABLE IF NOT EXISTS wiki_days(day TEXT PRIMARY KEY, recorded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS source_assets(
    url TEXT PRIMARY KEY, body TEXT NOT NULL, fetched_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS fish_hud_metrics(
    fish_id INTEGER NOT NULL REFERENCES catalog(id),
    shiny INTEGER NOT NULL CHECK(shiny IN (0,1)),
    today_price INTEGER,
    observed_low INTEGER,
    observed_high INTEGER,
    typical_price REAL,
    custom_low INTEGER,
    custom_high INTEGER,
    sale_target REAL,
    sale_score REAL,
    sale_score_tone TEXT NOT NULL DEFAULT 'neutral',
    updated_at TEXT NOT NULL,
    PRIMARY KEY(fish_id, shiny));
""" + OBSERVATIONS_SCHEMA


class StoreError(ValueError):
    """Invalid local data or a rejected backup/exception document."""


@dataclass(frozen=True)
class Fish:
    """One catalog row enriched with prices for the table view."""

    id: int
    name_cs: str
    name_en: str
    estimate: tuple[int, int] | None
    observed: tuple[int, int] | None
    typical: int | float | None
    days: int
    latest: str | None
    today: int | None = None
    previous: int | None = None
    change: float | None = None

    @property
    def sale_observed_high(self) -> int | None:
        if self.observed:
            return self.observed[1]
        # A single earlier day is a reference for a live offer. Today's first
        # observation alone cannot tell us how good today's price is.
        return self.previous if self.days == 1 and self.today is None else None

    def sale_target_for(self, estimate: PriceRange | None = None) -> float | None:
        """The higher of the observed high and the chosen estimate's upper bound."""
        observed = self.sale_observed_high
        upper = (estimate if estimate is not None else self.estimate)
        bound = upper[1] if upper else None
        if observed is None:
            return bound
        if bound is None:
            return observed
        # The estimate is trusted over the observed high: recent game changes
        # make the price history unreliable, so an upper estimate above the
        # observed maximum must not be averaged away.
        # target = (observed + max(observed, bound)) / 2
        return max(observed, bound)

    @property
    def sale_target(self) -> float | None:
        """The target using the catalog estimate; callers with a custom estimate use ``sale_target_for``."""
        return self.sale_target_for()

    def sale_floor_for(self, estimate: PriceRange | None = None) -> float | None:
        """The lower edge of the sale band: the lower of the estimate and observed minimum.

        A price below this edge scores 0 %; the upper edge is ``sale_target_for``.
        """
        observed = self.observed[0] if self.observed else None
        lower = (estimate if estimate is not None else self.estimate)
        bound = lower[0] if lower else None
        if observed is None:
            return bound
        if bound is None:
            return observed
        return min(observed, bound)

    def sale_score(self, offer: float | None, estimate: PriceRange | None = None) -> float | None:
        """Where a live offer sits between the sale floor and the target, 0–100 %."""
        target = self.sale_target_for(estimate)
        if offer is None or not target:
            return None
        floor_value = self.sale_floor_for(estimate)
        if floor_value is None or target <= floor_value:
            # A point band has no width: only an offer at or above it is perfect.
            return 100 if offer >= target else 0
        return max(0, min(100, 100 * (offer - floor_value) / (target - floor_value)))


@dataclass(frozen=True)
class Observation:
    """One dated price and its provenance."""

    day: str
    price: int
    source: SourceName


@dataclass(frozen=True)
class FishHistory:
    """Observations and the stored estimate for one fish variant."""

    observations: tuple[Observation, ...]
    estimate: tuple[int, int] | None


@dataclass(frozen=True)
class TrackerImport:
    """Counts produced by one Tracker history import."""

    added: int
    conflicts: int


@dataclass(frozen=True)
class ExceptionImport:
    """Outcome of merging a user-exception export."""

    added: int = 0
    replaced: int = 0
    kept: int = 0
    unknown: int = 0
    conflicts: tuple[int, ...] = ()
    applied: bool = True


@dataclass(frozen=True)
class ServerSyncImport:
    """Counts produced by applying one central sync server payload."""

    revision: int
    added_fish: int = 0
    updated_fish: int = 0
    added_prices: int = 0
    updated_prices: int = 0
    estimates_updated: bool = False


@dataclass(frozen=True)
class FishHudMetric:
    """Materialized pricing and profitability metrics stored in ``fish_hud_metrics``."""

    fish_id: int
    shiny: int
    today_price: int | None
    observed_low: int | None
    observed_high: int | None
    typical_price: float | None
    custom_low: int | None
    custom_high: int | None
    sale_target: float | None
    sale_score: float | None
    sale_score_tone: str
    updated_at: str


def hud_score_tone(score: float | None, *, high_threshold: float = SALE_HIGH_THRESHOLD) -> str:
    """Classify a 0..100 sale score matching ``ui/strings.py``.

    Checking ``high_threshold`` first ensures that when the user lowers the green
    threshold below ``SALE_MID_THRESHOLD`` (e.g. 60%), scores at or above the
    green threshold are always classified as ``good`` instead of ``mid``.
    """
    if score is None:
        return "neutral"
    if score >= high_threshold:
        return "good"
    if score >= SALE_MID_THRESHOLD:
        return "mid"
    return "low"


def price_stats(prices: Sequence[int]) -> tuple[tuple[int, int] | None, int | float | None]:
    """Observed range (needs two days) and the median typical price."""
    observed = (min(prices), max(prices)) if len(prices) >= 2 else None
    typical = median(prices) if prices else None
    return observed, typical


def market_day(now: datetime | None = None) -> date:
    """The current market day in UTC; Sunday keeps Saturday's prices."""
    day = (now or datetime.now(UTC)).date()
    return day - timedelta(days=day.weekday() == 6)


def data_dir() -> Path:
    """Per-user writable directory for the database and logs."""
    fallback = Path.home() / ".local" / "share"
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or fallback)
    else:
        candidate = Path(os.environ.get("XDG_DATA_HOME") or fallback)
        base = candidate if candidate.is_absolute() else fallback
    return base / "FishaoMarket"


def normalize(text: str) -> str:
    """Fold case and diacritics so catalog search ignores them."""
    return "".join(
        letter for letter in unicodedata.normalize("NFKD", text.casefold())
        if not unicodedata.combining(letter)
    )


def iso_day(value: str) -> date:
    """Parse a strict ``YYYY-MM-DD`` date, rejecting ambiguous spellings."""
    try:
        result = date.fromisoformat(value)
        if result.isoformat() == value:
            return result
    except (ValueError, TypeError):
        pass
    raise StoreError("Invalid ISO date.")


def _trade_day(value: str) -> date:
    result = iso_day(value)
    if result.weekday() == 6:
        raise StoreError("The market is closed on Sundays.")
    return result


def _outside_range(day: date, start: date | None, end: date | None) -> bool:
    """Whether ``day`` falls outside the optional inclusive export bounds."""
    return (start is not None and day < start) or (end is not None and day > end)


def _stamp(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value)
        if result.tzinfo is not None and result.utcoffset() == UTC.utcoffset(None):
            return result
    except (ValueError, TypeError):
        pass
    raise StoreError("Invalid UTC timestamp.")


def _integer(value: int, low: int = 1, high: int = MAX_PRICE) -> None:
    if type(value) is not int or not low <= value <= high:
        raise StoreError("Invalid integer.")


def _name(value: str) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > 250:
        raise StoreError("Invalid fish name.")


def _encode_list(value: object) -> object:
    """Encode a validated sequence override as a JSON list."""
    return list(cast(Sequence[object], value))


def _encode_float(value: object) -> object:
    """Encode a validated numeric override as a JSON number."""
    return float(cast(float, value))


def _price_defaults_from_override(raw: object) -> PriceDefaults:
    """Validate a stored/server price-defaults value map via its document format."""
    if not isinstance(raw, dict):
        raise EstimateError("Invalid price defaults override.")
    document: dict[str, object] = {
        **cast(dict[str, object], raw),
        "format": DEFAULTS_FORMAT,
        "kind": PRICE_DEFAULTS_KIND,
    }
    return parse_price_defaults_document(document)


def _bait_factors_from_override(raw: object) -> BaitFactors:
    """Validate a stored/server bait multiplier map via its document format."""
    if not isinstance(raw, dict):
        raise EstimateError("Invalid bait multipliers override.")
    return parse_bait_multipliers_document({
        "format": DEFAULTS_FORMAT,
        "kind": BAIT_MULTIPLIERS_KIND,
        "factors": raw,
    })


def _location_factors_from_override(raw: object) -> LocationFactors:
    """Validate a stored/server location multiplier map."""
    return normalize_location_factors(raw)


def _system_exceptions_from_override(raw: object) -> ExceptionMap:
    """Validate a stored/server system-exceptions map via its document format."""
    if not isinstance(raw, dict):
        raise EstimateError("Invalid system exceptions override.")
    return load_exception_document({
        "format": EXCEPTIONS_FORMAT,
        "kind": EXCEPTIONS_KIND,
        "exceptions": raw,
    })


def _json_compact(value: object) -> str:
    return json.dumps(value, separators=(",", ":"), sort_keys=True)


def atomic_json(path: Path, data: BackupData) -> None:
    """Write one JSON backup atomically, with tables formatted one row per line."""
    temp: Path | None = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as output:
            temp = Path(output.name)
            output.write('{\n')
            for index, (key, value) in enumerate(data.items()):
                if index:
                    output.write(",\n")
                output.write(f'  {json.dumps(key)}: ')
                if isinstance(value, list) and value:
                    output.write("[\n")
                    for row_index, row in enumerate(value):
                        if row_index:
                            output.write(",\n")
                        output.write("    " + json.dumps(row, ensure_ascii=False))
                    output.write("\n  ]")
                else:
                    output.write(json.dumps(value, ensure_ascii=False))
            output.write("\n}\n")
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def read_backup(path: Path) -> BackupData:
    """Read and fully validate a backup before any table is touched."""
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_BACKUP + 1)
        if len(raw) > MAX_BACKUP:
            raise StoreError("The backup is too large.")
        data = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        if isinstance(exc, StoreError):
            raise
        raise StoreError("The backup is not valid JSON.") from exc
    validate_backup(data)
    return cast(BackupData, data)


def validate_backup(data: BackupData) -> None:
    """Reject an incomplete or inconsistent backup without modifying anything."""
    if (
        not isinstance(data, dict)
        or type(data.get("format")) is not int
        or data["format"] != FORMAT
    ):
        raise StoreError("Unsupported backup version.")
    for table, cols in TABLES.items():
        rows = data.get(table)
        if not isinstance(rows, list) or any(
            not isinstance(row, list) or len(row) != len(cols) for row in rows
        ):
            raise StoreError(f"Invalid backup table: {table}.")

    settings = data.get("settings")
    if not isinstance(settings, dict) or any(
        not isinstance(value, str) for value in settings.values()
    ) or settings.get("language", "cs") not in ("cs", "en"):
        raise StoreError("Invalid settings.")
    if settings.get("theme") and settings["theme"] not in THEMES:
        raise StoreError("Invalid settings.")
    if settings.get("hud_style") and settings["hud_style"] not in HUD_STYLES:
        raise StoreError("Invalid settings.")
    if settings.get(HUD_RECOGNITION_KEY) and settings[HUD_RECOGNITION_KEY] not in HUD_RECOGNITION_MODES:
        raise StoreError("Invalid settings.")
    if settings.get(HUD_HOTKEY_KEY):
        try:
            normalize_hotkey(settings[HUD_HOTKEY_KEY])
        except ValueError as exc:
            raise StoreError("Invalid settings.") from exc
    if SALE_HIGH_THRESHOLD_KEY in settings:
        try:
            threshold = int(settings[SALE_HIGH_THRESHOLD_KEY])
        except ValueError as exc:
            raise StoreError("Invalid settings.") from exc
        if (
            str(threshold) != settings[SALE_HIGH_THRESHOLD_KEY]
            or not MIN_SALE_HIGH_THRESHOLD <= threshold <= MAX_SALE_HIGH_THRESHOLD
        ):
            raise StoreError("Invalid settings.")
    if "hud_opacity" in settings:
        try:
            opacity = int(settings["hud_opacity"])
        except (TypeError, ValueError) as exc:
            raise StoreError("Invalid settings.") from exc
        if str(opacity) != settings["hud_opacity"] or not MIN_HUD_OPACITY <= opacity <= MAX_HUD_OPACITY:
            raise StoreError("Invalid settings.")
    if "hud_auto_arm" in settings and settings["hud_auto_arm"] not in ("0", "1"):
        raise StoreError("Invalid settings.")
    if settings.get("estimates_at"):
        _stamp(settings["estimates_at"])
    if settings.get(SERVER_SYNC_AT_KEY):
        _stamp(settings[SERVER_SYNC_AT_KEY])
    if SERVER_SYNC_REVISION_KEY in settings and settings[SERVER_SYNC_REVISION_KEY]:
        try:
            sync_rev = int(settings[SERVER_SYNC_REVISION_KEY])
        except (TypeError, ValueError) as exc:
            raise StoreError("Invalid settings.") from exc
        if str(sync_rev) != settings[SERVER_SYNC_REVISION_KEY] or sync_rev < 0:
            raise StoreError("Invalid settings.")
    if settings.get(STATS_START_KEY):
        iso_day(settings[STATS_START_KEY])
    if SHOW_DEFAULT_ESTIMATE_KEY in settings and settings[SHOW_DEFAULT_ESTIMATE_KEY] not in ("0", "1"):
        raise StoreError("Invalid settings.")
    if SERVER_SYNC_AUTO_KEY in settings and settings[SERVER_SYNC_AUTO_KEY] not in ("0", "1"):
        raise StoreError("Invalid settings.")
    if PRICING_AUTO_SYNC_KEY in settings and settings[PRICING_AUTO_SYNC_KEY] not in ("0", "1"):
        raise StoreError("Invalid settings.")
    if len(settings.get(SERVER_PRICING_ETAG_KEY, "")) > 256:
        raise StoreError("Invalid settings.")
    if len(settings.get(ASSET_PACK_DIR_KEY, "")) > 1024 or "\x00" in settings.get(ASSET_PACK_DIR_KEY, ""):
        raise StoreError("Invalid settings.")
    if settings.get("custom_estimate"):
        try:
            normalize_config(json.loads(settings["custom_estimate"]))
        except (ValueError, TypeError) as exc:
            raise StoreError("Invalid custom estimate settings.") from exc
    for override_key, validator in (
        (PRICE_DEFAULTS_OVERRIDE_KEY, _price_defaults_from_override),
        (BAIT_MULTIPLIERS_OVERRIDE_KEY, _bait_factors_from_override),
        (LOCATION_MULTIPLIERS_OVERRIDE_KEY, _location_factors_from_override),
        (SYSTEM_EXCEPTIONS_OVERRIDE_KEY, _system_exceptions_from_override),
    ):
        if settings.get(override_key):
            try:
                validator(json.loads(settings[override_key]))
            except (ValueError, TypeError) as exc:
                raise StoreError("Invalid pricing override settings.") from exc

    # An optional day range marks a prices-only export. Both bounds are
    # optional, but at least one must be present, and every dated row has to
    # fall inside it.
    raw_range = data.get("range")
    range_start: date | None = None
    range_end: date | None = None
    if raw_range is not None:
        if not isinstance(raw_range, dict) or set(raw_range) - {"from", "to"}:
            raise StoreError("Invalid export range.")
        raw_from, raw_to = raw_range.get("from"), raw_range.get("to")
        if raw_from is None and raw_to is None:
            raise StoreError("Invalid export range.")
        if raw_from is not None:
            if not isinstance(raw_from, str):
                raise StoreError("Invalid export range.")
            range_start = iso_day(raw_from)
        if raw_to is not None:
            if not isinstance(raw_to, str):
                raise StoreError("Invalid export range.")
            range_end = iso_day(raw_to)
        if range_start is not None and range_end is not None and range_start > range_end:
            raise StoreError("Invalid export range.")

    ids: set[int] = set()
    for fish_id, cs, en in cast(list[CatalogRow], data["catalog"]):
        _integer(fish_id)
        _name(cs)
        _name(en)
        if fish_id in ids:
            raise StoreError("Duplicate fish.")
        ids.add(fish_id)
    if not ids:
        raise StoreError("The backup catalog is empty.")

    added_dates: dict[int, date] = {}
    if settings.get(CATALOG_ADDED_KEY):
        try:
            raw_added = json.loads(settings[CATALOG_ADDED_KEY])
            if not isinstance(raw_added, dict):
                raise ValueError
            for raw_id, value in raw_added.items():
                fish_id = int(raw_id)
                added_dates[fish_id] = iso_day(value)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise StoreError("Invalid catalog addition dates.") from exc
        if not added_dates.keys() <= ids:
            raise StoreError("A catalog addition date references an unknown fish.")

    if settings.get(FISH_META_EXTRA_KEY):
        try:
            raw_meta = json.loads(settings[FISH_META_EXTRA_KEY])
            if not isinstance(raw_meta, dict):
                raise ValueError
            for raw_id, value in raw_meta.items():
                fish_id = int(raw_id)
                if fish_id not in ids or not isinstance(value, list) or len(value) != 2:
                    raise ValueError
                rating, level = value
                if type(rating) is not int or not 1 <= rating <= 5:
                    raise ValueError
                if type(level) is not int or level < 0:
                    raise ValueError
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise StoreError("Invalid custom fish metadata.") from exc

    if settings.get(FISH_FACTOR_EXTRA_KEY):
        try:
            raw_factors = json.loads(settings[FISH_FACTOR_EXTRA_KEY])
            if not isinstance(raw_factors, dict):
                raise ValueError
            for raw_id, value in raw_factors.items():
                fish_id = int(raw_id)
                if fish_id not in ids or isinstance(value, bool) or not isinstance(value, (int, float)):
                    raise ValueError
                if not 0 < value <= 1:
                    raise ValueError
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise StoreError("Invalid custom fish rarity factors.") from exc

    if settings.get(FISH_BAIT_EXTRA_KEY):
        try:
            raw_baits = json.loads(settings[FISH_BAIT_EXTRA_KEY])
            if not isinstance(raw_baits, dict):
                raise ValueError
            for raw_id, value in raw_baits.items():
                fish_id = int(raw_id)
                if fish_id not in ids or not isinstance(value, list):
                    raise ValueError
                if any(not isinstance(item, str) or not item.strip() or len(item) > 40
                       for item in value):
                    raise ValueError
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise StoreError("Invalid custom fish baits.") from exc

    if settings.get(FISH_SIZE_EXTRA_KEY):
        try:
            raw_sizes = json.loads(settings[FISH_SIZE_EXTRA_KEY])
            if not isinstance(raw_sizes, dict):
                raise ValueError
            for raw_id, value in raw_sizes.items():
                fish_id = int(raw_id)
                if fish_id not in ids or not isinstance(value, list) or len(value) != 3:
                    raise ValueError
                if any(type(item) is not int or item <= 0 for item in value):
                    raise ValueError
                if not value[0] <= value[1] <= value[2]:
                    raise ValueError
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise StoreError("Invalid custom fish sizes.") from exc

    if settings.get(FISH_LOCATION_EXTRA_KEY):
        try:
            raw_locations = json.loads(settings[FISH_LOCATION_EXTRA_KEY])
            if not isinstance(raw_locations, dict):
                raise ValueError
            for raw_id, value in raw_locations.items():
                fish_id = int(raw_id)
                if fish_id not in ids or not isinstance(value, list):
                    raise ValueError
                if any(type(item) is not int or item <= 0 for item in value):
                    raise ValueError
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise StoreError("Invalid custom fish locations.") from exc

    if settings.get(LOCATION_EXTRA_KEY):
        try:
            raw_catalog = json.loads(settings[LOCATION_EXTRA_KEY])
            if not isinstance(raw_catalog, dict):
                raise ValueError
            for raw_id, value in raw_catalog.items():
                int(raw_id)
                if (
                    not isinstance(value, list) or len(value) != 2
                    or not isinstance(value[0], str) or not value[0].strip()
                    or type(value[1]) is not int or value[1] < 0
                ):
                    raise ValueError
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise StoreError("Invalid custom locations.") from exc

    if settings.get(FISH_SPOT_EXTRA_KEY):
        try:
            raw_spots = json.loads(settings[FISH_SPOT_EXTRA_KEY])
            if not isinstance(raw_spots, dict):
                raise ValueError
            for raw_id, value in raw_spots.items():
                fish_id = int(raw_id)
                if fish_id not in ids or not isinstance(value, list):
                    raise ValueError
                if any(type(item) is not int or item <= 0 for item in value):
                    raise ValueError
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise StoreError("Invalid custom fish spots.") from exc

    if settings.get(ESTIMATE_EXCEPTIONS_KEY):
        try:
            raw_exceptions = json.loads(settings[ESTIMATE_EXCEPTIONS_KEY])
            if not isinstance(raw_exceptions, dict):
                raise ValueError
            for raw_id, value in raw_exceptions.items():
                fish_id = int(raw_id)
                if fish_id not in ids:
                    raise ValueError
                normalize_exception(value)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise StoreError("Invalid estimate exceptions.") from exc

    seen: set[int | tuple[int, str, int]] = set()
    for fish_id, low, high in cast(list[EstimateRow], data["estimates"]):
        _integer(fish_id)
        _integer(low)
        _integer(high, low)
        if fish_id not in ids or fish_id in seen:
            raise StoreError("Unknown or duplicate estimate.")
        seen.add(fish_id)

    wiki_days: dict[str, str] = {}
    for day, stamp in cast(list[SettingsRow], data["wiki_days"]):
        market_day_value = _trade_day(day)
        if _outside_range(market_day_value, range_start, range_end):
            raise StoreError("Wiki snapshot outside the export range.")
        if day in wiki_days or _stamp(stamp).date() != market_day_value:
            raise StoreError("Invalid wiki snapshot date.")
        wiki_days[day] = stamp
    wiki_counts: defaultdict[str, int] = defaultdict(int)
    sources = ("wiki", "manual", "tracker")
    seen.clear()
    for fish_id, day, shiny, price, source, stamp in cast(list[ObservationRow], data["observations"]):
        _integer(fish_id)
        _integer(shiny, 0, 1)
        _integer(price)
        if _outside_range(_trade_day(day), range_start, range_end):
            raise StoreError("Observation outside the export range.")
        _stamp(stamp)
        key = fish_id, day, shiny
        if fish_id not in ids or key in seen or source not in sources:
            raise StoreError("Invalid or duplicate observation.")
        seen.add(key)
        if source == "wiki":
            if wiki_days.get(day) != stamp:
                raise StoreError("Observation is missing its wiki snapshot.")
            wiki_counts[day] += 1
    for day in wiki_days:
        expected = sum(
            1 for fish_id in ids
            if fish_id not in added_dates or added_dates[fish_id] <= date.fromisoformat(day)
        )
        if wiki_counts[day] != 2 * expected:
            raise StoreError("Incomplete wiki snapshot.")


def read_exception_export(path: Path) -> ExceptionMap:
    """Read a standalone user-exception export without touching local data."""
    try:
        return load_exception_file(path, max_bytes=MAX_EXCEPTIONS)
    except EstimateError as exc:
        raise StoreError(str(exc)) from exc


class Store:
    """The local SQLite database: catalog, daily prices and versioned backups."""

    path: Path
    connection: sqlite3.Connection

    def __init__(self, path: Path, seed: Path = SEED_PATH, *, read_only: bool = False) -> None:
        self.path = path
        if read_only:
            self.connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=5)
        try:
            self.connection.execute("PRAGMA foreign_keys=ON")
            self._prepare_schema()
            if not self.ids():
                self._replace(read_backup(seed))
        except Exception:
            self.close()
            raise

    def _prepare_schema(self) -> None:
        """Create the current schema; databases from future versions are rejected."""
        version_row = self.connection.execute("PRAGMA user_version").fetchone()
        assert version_row is not None
        version = cast(int, version_row[0])
        if version > FORMAT:
            raise StoreError("This database requires a newer version of FISHAO Market.")
        self.connection.executescript(SCHEMA + f"PRAGMA user_version={FORMAT};")

    def close(self) -> None:
        self.connection.close()

    def setting(self, key: str, default: str = "") -> str:
        row = self.connection.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def _set(self, key: str, value: str) -> None:
        self.connection.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))

    def source_asset(self, url: str) -> str | None:
        """A locally cached, immutable wiki catalog asset, keyed by its exact URL."""
        row = self.connection.execute(
            "SELECT body FROM source_assets WHERE url=?", (url,)
        ).fetchone()
        return row[0] if row else None

    def save_source_asset(self, url: str, body: str) -> None:
        if (
            not isinstance(url, str)
            or not url.startswith("https://")
            or not isinstance(body, str)
            or not body
            or len(body.encode("utf-8")) > 4 * 1024 * 1024
        ):
            raise StoreError("Invalid source asset.")
        with self.connection:
            self.connection.execute(
                "INSERT OR REPLACE INTO source_assets VALUES (?,?,?)",
                (url, body, utc_stamp(datetime.now(UTC))),
            )

    def keep_source_assets(self, urls: Collection[str]) -> None:
        """Drop cached versions of wiki assets no longer referenced by the page."""
        keep = tuple(dict.fromkeys(urls))
        with self.connection:
            if keep:
                placeholders = ",".join("?" for _ in keep)
                self.connection.execute(
                    f"DELETE FROM source_assets WHERE url NOT IN ({placeholders})", keep
                )
            else:
                self.connection.execute("DELETE FROM source_assets")

    def set_language(self, value: str) -> None:
        if value not in ("cs", "en"):
            raise StoreError("Unknown language.")
        with self.connection:
            self._set("language", value)

    def set_theme(self, theme: str) -> str:
        if theme not in THEMES:
            raise StoreError(f"Unsupported theme: {theme}.")
        with self.connection:
            self._set("theme", theme)
        return theme

    def set_hud_style(self, style: str) -> str:
        if style not in HUD_STYLES:
            raise StoreError(f"Unsupported HUD style: {style}.")
        with self.connection:
            self._set("hud_style", style)
        return style

    def hud_recognition(self) -> str:
        """Stored HUD recognition preference ('names', 'icons', or '' for automatic)."""
        raw = self.setting(HUD_RECOGNITION_KEY, "")
        return raw if raw in HUD_RECOGNITION_MODES else ""

    def set_hud_recognition(self, mode: str) -> str:
        """Persist explicit HUD recognition mode ('names' or 'icons')."""
        if mode not in HUD_RECOGNITION_MODES:
            raise StoreError(f"Unsupported HUD recognition mode: {mode}.")
        with self.connection:
            self._set(HUD_RECOGNITION_KEY, mode)
        return mode

    def hud_opacity(self) -> int:
        raw = self.setting("hud_opacity", "")
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return DEFAULT_HUD_OPACITY
        if str(value) != raw or not MIN_HUD_OPACITY <= value <= MAX_HUD_OPACITY:
            return DEFAULT_HUD_OPACITY
        return value

    def set_hud_opacity(self, opacity: int) -> int:
        if type(opacity) is not int or not MIN_HUD_OPACITY <= opacity <= MAX_HUD_OPACITY:
            raise StoreError(f"Unsupported HUD opacity: {opacity!r}.")
        with self.connection:
            self._set("hud_opacity", str(opacity))
        return opacity

    def hud_auto_arm(self) -> bool:
        return self.setting("hud_auto_arm", "1" if DEFAULT_HUD_AUTO_ARM else "0") == "1"

    def set_hud_auto_arm(self, enabled: bool) -> bool:
        if type(enabled) is not bool:
            raise StoreError(f"Unsupported HUD auto-arm value: {enabled!r}.")
        with self.connection:
            self._set("hud_auto_arm", "1" if enabled else "0")
        return enabled

    def hud_hotkey(self) -> str:
        """Return the configured global HUD shortcut or the default."""
        raw = self.setting(HUD_HOTKEY_KEY, "")
        if not raw:
            return DEFAULT_HUD_HOTKEY
        try:
            return normalize_hotkey(raw)
        except ValueError:
            return DEFAULT_HUD_HOTKEY

    def set_hud_hotkey(self, hotkey: str) -> str:
        """Validate and persist the canonical global HUD shortcut."""
        try:
            normalized = normalize_hotkey(hotkey)
        except ValueError as exc:
            raise StoreError(f"Invalid HUD shortcut: {exc}") from exc
        with self.connection:
            self._set(HUD_HOTKEY_KEY, normalized)
        return normalized

    def sale_high_threshold(self) -> int:
        """Return the green profitability threshold (60–100 %, default 90 %)."""
        raw = self.setting(SALE_HIGH_THRESHOLD_KEY, "")
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return DEFAULT_SALE_HIGH_THRESHOLD
        if (
            str(value) != raw
            or not MIN_SALE_HIGH_THRESHOLD <= value <= MAX_SALE_HIGH_THRESHOLD
        ):
            return DEFAULT_SALE_HIGH_THRESHOLD
        return value

    def set_sale_high_threshold(self, threshold: int) -> int:
        """Validate, persist and rematerialize HUD tones for the green threshold."""
        if (
            type(threshold) is not int
            or not MIN_SALE_HIGH_THRESHOLD <= threshold <= MAX_SALE_HIGH_THRESHOLD
        ):
            raise StoreError(f"Unsupported sale high threshold: {threshold!r}.")
        with self.connection:
            self._set(SALE_HIGH_THRESHOLD_KEY, str(threshold))
            self._write_hud_metrics()
        return threshold

    def stats_start(self) -> str | None:
        """First statistics day, or None for the whole history.

        A missing setting falls back to the bundled default day; a present
        empty value is the user's explicit choice of the whole history.
        """
        row = self.connection.execute(
            "SELECT value FROM settings WHERE key=?", (STATS_START_KEY,)).fetchone()
        if row is None:
            return self.default_stats_from()
        raw = row[0]
        if not raw:
            return None
        try:
            return iso_day(raw).isoformat()
        except StoreError:
            return self.default_stats_from()

    def set_stats_start(self, day: str | None) -> str | None:
        """Store an explicit statistics start; None means the whole history."""
        value = iso_day(day.strip()).isoformat() if day and day.strip() else None
        with self.connection:
            self._set(STATS_START_KEY, value or "")
            self._write_hud_metrics()
        return value

    def show_default_estimate(self) -> bool:
        return self.setting(SHOW_DEFAULT_ESTIMATE_KEY, "0") == "1"

    def set_show_default_estimate(self, enabled: bool) -> bool:
        if type(enabled) is not bool:
            raise StoreError(f"Unsupported default estimate visibility: {enabled!r}.")
        with self.connection:
            self._set(SHOW_DEFAULT_ESTIMATE_KEY, "1" if enabled else "0")
        return enabled

    def default_stats_from(self) -> str | None:
        """Effective default statistics day: server override, else bundled default."""
        raw = self.setting(PRICE_DEFAULTS_OVERRIDE_KEY)
        if raw:
            try:
                return _price_defaults_from_override(json.loads(raw))["stats_from"]
            except (ValueError, TypeError):
                pass
        return DEFAULT_STATS_FROM

    def default_estimate_config(self) -> EstimateConfig:
        """Effective default estimate config: bundled defaults plus server overrides."""
        config = default_config()
        raw = self.setting(PRICE_DEFAULTS_OVERRIDE_KEY)
        if raw:
            try:
                price = _price_defaults_from_override(json.loads(raw))
                config["global"] = price["global"]
                config["base"] = list(price["base"])
                config["level_step"] = price["level_step"]
                config["range_low"] = price["range_low"]
                config["range_high"] = price["range_high"]
                config["shiny_factor"] = price["shiny_factor"]
            except (ValueError, TypeError):
                pass
        raw = self.setting(BAIT_MULTIPLIERS_OVERRIDE_KEY)
        if raw:
            try:
                config["bait_factors"] = dict(_bait_factors_from_override(json.loads(raw)))
            except (ValueError, TypeError):
                pass
        raw = self.setting(LOCATION_MULTIPLIERS_OVERRIDE_KEY)
        if raw:
            try:
                config["location_factors"] = dict(_location_factors_from_override(json.loads(raw)))
            except (ValueError, TypeError):
                pass
        try:
            return normalize_config(config)
        except (ValueError, TypeError):
            return default_config()

    def system_exceptions(self) -> ExceptionMap:
        """Effective system exceptions: server override, else bundled game rules."""
        raw = self.setting(SYSTEM_EXCEPTIONS_OVERRIDE_KEY)
        if raw:
            try:
                return _system_exceptions_from_override(json.loads(raw))
            except (ValueError, TypeError):
                pass
        return BUILTIN_EXCEPTIONS

    def custom_estimate_config(self) -> EstimateConfig:
        raw = self.setting(CUSTOM_ESTIMATE_KEY)
        if not raw:
            return self.default_estimate_config()
        try:
            return normalize_config(json.loads(raw))
        except (ValueError, TypeError):
            # A damaged setting must not prevent the catalog from opening.
            return self.default_estimate_config()

    def set_custom_estimate(self, value: object) -> EstimateConfig:
        config = normalize_config(value)
        with self.connection:
            self._set(CUSTOM_ESTIMATE_KEY, _json_compact(config))
            self._write_hud_metrics()
        return config

    def reset_custom_estimate(self) -> EstimateConfig:
        with self.connection:
            self.connection.execute("DELETE FROM settings WHERE key=?", (CUSTOM_ESTIMATE_KEY,))
            self._write_hud_metrics()
        return self.default_estimate_config()

    def estimate_exceptions(self) -> ExceptionMap:
        raw = self.setting(ESTIMATE_EXCEPTIONS_KEY)
        if not raw:
            return {}
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                return {}
            result: ExceptionMap = {}
            for fish_id, value in data.items():
                if int(fish_id) in self.ids():
                    result[int(fish_id)] = normalize_exception(value)
            return result
        except (ValueError, TypeError):
            return {}

    def _save_exceptions(self, current: ExceptionMap) -> None:
        if current:
            self._set(ESTIMATE_EXCEPTIONS_KEY, json.dumps(
                {str(key): item for key, item in sorted(current.items())},
                separators=(",", ":"), sort_keys=True,
            ))
        else:
            self.connection.execute("DELETE FROM settings WHERE key=?", (ESTIMATE_EXCEPTIONS_KEY,))

    def set_estimate_exception(self, fish_id: int, value: object) -> ExceptionMap:
        fish_id = int(fish_id)
        if fish_id not in self.ids():
            raise StoreError("Unknown fish for an estimate exception.")
        exception = normalize_exception(value)
        current = self.estimate_exceptions()
        if exception:
            current[fish_id] = exception
        else:
            current.pop(fish_id, None)
        with self.connection:
            self._save_exceptions(current)
            self._write_hud_metrics()
        return current

    def delete_estimate_exception(self, fish_id: int) -> ExceptionMap:
        current = self.estimate_exceptions()
        current.pop(int(fish_id), None)
        with self.connection:
            self._save_exceptions(current)
            self._write_hud_metrics()
        return current

    def export_exceptions(self, path: Path) -> None:
        if path.resolve() == self.path.resolve():
            raise StoreError("An exceptions export cannot overwrite the active database.")
        data: BackupData = {
            "format": EXCEPTIONS_FORMAT,
            "kind": EXCEPTIONS_KIND,
            "exported_at": utc_stamp(datetime.now(UTC)),
            "exceptions": {
                str(fish_id): exception
                for fish_id, exception in sorted(self.estimate_exceptions().items())
            },
        }
        atomic_json(path, data)

    def import_exceptions(self, path: Path, overwrite_conflicts: bool | None = None) -> ExceptionImport:
        """Merge a standalone export; ask about conflicts when not resolved yet."""
        incoming = read_exception_export(path)
        known_ids = self.ids()
        known = {
            fish_id: exception
            for fish_id, exception in incoming.items()
            if fish_id in known_ids
        }
        unknown = len(incoming) - len(known)
        current = self.estimate_exceptions()
        conflicts = tuple(sorted(
            fish_id for fish_id, exception in known.items()
            if fish_id in current and current[fish_id] != exception
        ))
        if conflicts and overwrite_conflicts is None:
            return ExceptionImport(unknown=unknown, conflicts=conflicts, applied=False)
        updated = dict(current)
        added = replaced = kept = 0
        for fish_id, exception in known.items():
            if fish_id in current:
                if overwrite_conflicts:
                    updated[fish_id] = exception
                    replaced += 1
                else:
                    kept += 1
            else:
                updated[fish_id] = exception
                added += 1
        if updated != current:
            with self.connection:
                self._save_exceptions(updated)
                self._write_hud_metrics()
        return ExceptionImport(added, replaced, kept, unknown, conflicts)

    def fish_meta(self) -> FishMeta:
        """Catalog rarity and location level, with synchronized overrides."""
        meta = load_meta()
        raw = self.setting(FISH_META_EXTRA_KEY)
        if raw:
            try:
                extra = json.loads(raw)
                if isinstance(extra, dict):
                    for fish_id, value in extra.items():
                        rating, level = value
                        meta[int(fish_id)] = (int(rating), int(level))
            except (ValueError, TypeError):
                pass
        return meta

    def fish_factors(self) -> FishFactors:
        """Within-rarity spawn factors; a lower factor means a rarer fish."""
        factors = load_factors()
        raw = self.setting(FISH_FACTOR_EXTRA_KEY)
        if raw:
            try:
                extra = json.loads(raw)
                if isinstance(extra, dict):
                    for fish_id, value in extra.items():
                        factor = float(value)
                        if not 0 < factor <= 1:
                            continue
                        if factor < 1:
                            factors[int(fish_id)] = factor
                        else:
                            factors.pop(int(fish_id), None)
            except (ValueError, TypeError):
                pass
        return factors

    def fish_baits(self) -> FishBaits:
        """Bait keys per fish, from the bundle with synchronized overrides."""
        baits = load_baits()
        raw = self.setting(FISH_BAIT_EXTRA_KEY)
        if raw:
            try:
                extra = json.loads(raw)
                if isinstance(extra, dict):
                    for fish_id, value in extra.items():
                        if isinstance(value, list) and all(
                            isinstance(item, str) and item.strip() and len(item) <= 40 for item in value
                        ):
                            baits[int(fish_id)] = tuple(value)
            except (ValueError, TypeError):
                pass
        return baits

    def fish_sizes(self) -> FishSizes:
        """(smallest, average, biggest) length in cm per fish, with overrides."""
        sizes = load_sizes()
        raw = self.setting(FISH_SIZE_EXTRA_KEY)
        if raw:
            try:
                extra = json.loads(raw)
                if isinstance(extra, dict):
                    for fish_id, value in extra.items():
                        if (
                            isinstance(value, list) and len(value) == 3
                            and all(type(item) is int and item > 0 for item in value)
                            and value[0] <= value[1] <= value[2]
                        ):
                            sizes[int(fish_id)] = (value[0], value[1], value[2])
            except (ValueError, TypeError):
                pass
        return sizes

    def locations(self) -> LocationCatalog:
        """Location names and unlock levels, from the bundle with sync overrides."""
        catalog = load_locations()
        raw = self.setting(LOCATION_EXTRA_KEY)
        if raw:
            try:
                extra = json.loads(raw)
                if isinstance(extra, dict):
                    for raw_id, value in extra.items():
                        if (
                            isinstance(value, list) and len(value) == 2
                            and isinstance(value[0], str) and value[0].strip()
                            and type(value[1]) is int and value[1] >= 0
                        ):
                            catalog[int(raw_id)] = (value[0], value[1])
            except (ValueError, TypeError):
                pass
        return catalog

    def fish_locations(self) -> FishLocations:
        """Locations per fish, from the bundle with synchronized overrides."""
        locations = load_fish_locations()
        raw = self.setting(FISH_LOCATION_EXTRA_KEY)
        if raw:
            try:
                extra = json.loads(raw)
                if isinstance(extra, dict):
                    for raw_id, value in extra.items():
                        if isinstance(value, list) and all(
                            type(item) is int and item > 0 for item in value
                        ):
                            locations[int(raw_id)] = tuple(value)
            except (ValueError, TypeError):
                pass
        return locations

    def location_spots(self) -> SpotCatalog:
        """Bundled sub-location definitions (zones, ponds, pier, boat, raft, lake)."""
        return load_location_spots()

    def fish_spots(self) -> FishSpots:
        """Sub-locations per fish, from the bundle with optional overrides."""
        spots = load_fish_spots()
        raw = self.setting(FISH_SPOT_EXTRA_KEY)
        if raw:
            try:
                extra = json.loads(raw)
                if isinstance(extra, dict):
                    for raw_id, value in extra.items():
                        if isinstance(value, list) and all(
                            type(item) is int and item > 0 for item in value
                        ):
                            spots[int(raw_id)] = tuple(value)
            except (ValueError, TypeError):
                pass
        return spots

    def _merge_overrides(
        self,
        key: str,
        values: Mapping[int, object],
        bundled: Mapping[int, object],
        ids: Collection[int],
        encode: Callable[[object], object],
    ) -> None:
        """Store only the values that differ from the bundled defaults."""
        raw = self.setting(key)
        overrides: dict[str, object] = {}
        if raw:
            try:
                loaded = json.loads(raw)
                if isinstance(loaded, dict):
                    overrides = loaded
            except (ValueError, TypeError):
                overrides = {}
        for fish_id in ids:
            value = values[fish_id]
            if value == bundled.get(fish_id):
                overrides.pop(str(fish_id), None)
            else:
                overrides[str(fish_id)] = encode(value)
        if overrides:
            self._set(key, json.dumps(overrides, separators=(",", ":"), sort_keys=True))
        else:
            self.connection.execute("DELETE FROM settings WHERE key=?", (key,))

    def update_catalog_fish(
        self,
        names: FishNames,
        meta: FishMeta,
        factors: FishFactors,
        baits: FishBaits,
        sizes: FishSizes,
        locations: FishLocations,
        location_catalog: LocationCatalog,
        ids: Collection[int],
    ) -> int:
        """Refresh names and metadata for existing fish without touching history."""
        wanted = set(ids)
        if not wanted:
            return 0
        if not wanted <= self.ids() or not wanted <= names.keys() or not wanted <= meta.keys():
            raise StoreError("Invalid fish to update.")
        for fish_id in wanted:
            _name(names[fish_id][0])
            _name(names[fish_id][1])
            rating, level = meta[fish_id]
            if type(rating) is not int or not 1 <= rating <= 5:
                raise StoreError("Invalid rarity for an existing fish.")
            if type(level) is not int or level < 0:
                raise StoreError("Invalid location level for an existing fish.")
        for fish_id in wanted:
            factor = factors.get(fish_id, 1.0)
            if isinstance(factor, bool) or not isinstance(factor, (int, float)) or not 0 < factor <= 1:
                raise StoreError("Invalid rarity factor for an existing fish.")
            value = baits.get(fish_id, ())
            if not isinstance(value, (list, tuple)) or any(
                not isinstance(item, str) or not item.strip() or len(item) > 40 for item in value
            ):
                raise StoreError("Invalid baits for an existing fish.")
            size = sizes.get(fish_id)
            if size is not None:
                if (
                    not isinstance(size, (list, tuple)) or len(size) != 3
                    or any(type(item) is not int or item <= 0 for item in size)
                    or not size[0] <= size[1] <= size[2]
                ):
                    raise StoreError("Invalid size for an existing fish.")
            fish_location_ids = locations.get(fish_id, ())
            if (
                not isinstance(fish_location_ids, (list, tuple))
                or any(type(item) is not int or item <= 0 for item in fish_location_ids)
                or any(item not in location_catalog for item in fish_location_ids)
            ):
                raise StoreError("Invalid locations for an existing fish.")
        for location_id, location_value in location_catalog.items():
            if type(location_id) is not int or location_id <= 0:
                raise StoreError("Invalid location.")
            if (
                not isinstance(location_value, (list, tuple)) or len(location_value) != 2
                or not isinstance(location_value[0], str) or not location_value[0].strip()
                or type(location_value[1]) is not int or location_value[1] < 0
            ):
                raise StoreError("Invalid location.")
        meta_values = {fish_id: tuple(meta[fish_id]) for fish_id in wanted}
        factor_values = {fish_id: factors.get(fish_id, 1.0) for fish_id in wanted}
        bait_values = {fish_id: tuple(baits.get(fish_id, ())) for fish_id in wanted}
        size_values = {
            fish_id: (sizes[fish_id][0], sizes[fish_id][1], sizes[fish_id][2])
            for fish_id in wanted if fish_id in sizes
        }
        location_values = {fish_id: tuple(locations.get(fish_id, ())) for fish_id in wanted}
        location_catalog_values = {
            location_id: (value[0], value[1]) for location_id, value in location_catalog.items()
        }
        with self.connection:
            self.connection.executemany(
                "UPDATE catalog SET name_cs=?,name_en=? WHERE id=?",
                [(names[fish_id][0], names[fish_id][1], fish_id) for fish_id in wanted],
            )
            self._merge_overrides(FISH_META_EXTRA_KEY, meta_values, load_meta(), wanted, _encode_list)
            self._merge_overrides(FISH_FACTOR_EXTRA_KEY, factor_values, load_factors(), wanted, _encode_float)
            self._merge_overrides(FISH_BAIT_EXTRA_KEY, bait_values, load_baits(), wanted, _encode_list)
            self._merge_overrides(FISH_SIZE_EXTRA_KEY, size_values, load_sizes(),
                                  size_values.keys(), _encode_list)
            self._merge_overrides(FISH_LOCATION_EXTRA_KEY, location_values, load_fish_locations(),
                                  wanted, _encode_list)
            self._merge_overrides(LOCATION_EXTRA_KEY, location_catalog_values, load_locations(),
                                  location_catalog_values.keys(), _encode_list)
            self._write_hud_metrics()
        return len(wanted)

    def _factor_overrides(self, factors: FishFactors, ids: Collection[int]) -> dict[str, float]:
        bundled = load_factors()
        return {
            str(fish_id): factors.get(fish_id, 1.0)
            for fish_id in ids
            if factors.get(fish_id, 1.0) != bundled.get(fish_id, 1.0)
        }

    def set_fish_factors(self, factors: FishFactors) -> None:
        """Refresh overrides for the current catalog after a wiki synchronization."""
        for fish_id, factor in factors.items():
            if type(fish_id) is not int or isinstance(factor, bool) or not isinstance(factor, (int, float)):
                raise StoreError("Invalid fish rarity factor.")
            if not 0 < factor <= 1:
                raise StoreError("Invalid fish rarity factor.")
        overrides = self._factor_overrides(factors, self.ids())
        with self.connection:
            if overrides:
                self._set(FISH_FACTOR_EXTRA_KEY,
                          json.dumps(overrides, separators=(",", ":"), sort_keys=True))
            else:
                self.connection.execute("DELETE FROM settings WHERE key=?", (FISH_FACTOR_EXTRA_KEY,))
            self._write_hud_metrics()

    def catalog_added_ids(self) -> set[int]:
        raw = self.setting(CATALOG_ADDED_KEY)
        if not raw:
            return set()
        try:
            added = json.loads(raw)
            if not isinstance(added, dict):
                return set()
            return {int(fish_id) for fish_id in added}
        except (ValueError, TypeError, json.JSONDecodeError):
            return set()

    def ids(self) -> set[int]:
        return {row[0] for row in self.connection.execute("SELECT id FROM catalog")}

    def last_wiki_day(self) -> str | None:
        row = self.connection.execute("SELECT MAX(day) FROM wiki_days").fetchone()
        assert row is not None
        return row[0]

    def server_sync_revision(self) -> int:
        raw = self.setting(SERVER_SYNC_REVISION_KEY, "0")
        try:
            value = int(raw)
        except (TypeError, ValueError):
            return 0
        return value if value >= 0 and str(value) == raw else 0

    def server_sync_at(self) -> str:
        return self.setting(SERVER_SYNC_AT_KEY, "")

    def server_sync_auto(self) -> bool:
        default = "1" if DEFAULT_SERVER_SYNC_AUTO else "0"
        return self.setting(SERVER_SYNC_AUTO_KEY, default) == "1"

    def set_server_sync_auto(self, enabled: bool) -> bool:
        if type(enabled) is not bool:
            raise StoreError(f"Unsupported server auto-sync setting: {enabled!r}.")
        with self.connection:
            self._set(SERVER_SYNC_AUTO_KEY, "1" if enabled else "0")
        return enabled

    def pricing_auto_sync(self) -> bool:
        default = "1" if DEFAULT_PRICING_AUTO_SYNC else "0"
        return self.setting(PRICING_AUTO_SYNC_KEY, default) == "1"

    def set_pricing_auto_sync(self, enabled: bool) -> bool:
        if type(enabled) is not bool:
            raise StoreError(f"Unsupported pricing auto-sync setting: {enabled!r}.")
        with self.connection:
            self._set(PRICING_AUTO_SYNC_KEY, "1" if enabled else "0")
        return enabled

    def server_pricing_etag(self) -> str:
        return self.setting(SERVER_PRICING_ETAG_KEY, "")

    def asset_pack_dir(self) -> str:
        """Configured external asset pack path, or an empty string for auto-detect."""
        return self.setting(ASSET_PACK_DIR_KEY, "")

    def set_asset_pack_dir(self, path: str | None) -> str:
        """Persist the external asset pack directory (empty means auto-detect)."""
        value = (path or "").strip()
        if value:
            if "\x00" in value or len(value) > 1024:
                raise StoreError("Invalid asset pack directory.")
            candidate = Path(value).expanduser()
            if not candidate.is_dir():
                raise StoreError("Asset pack directory does not exist.")
            if inspect_asset_pack(candidate).is_empty:
                raise StoreError("Selected directory is not a usable fish asset pack.")
            try:
                value = str(candidate.resolve())
            except OSError as exc:
                raise StoreError("Invalid asset pack directory.") from exc
        with self.connection:
            if value:
                self._set(ASSET_PACK_DIR_KEY, value)
            else:
                self.connection.execute("DELETE FROM settings WHERE key=?", (ASSET_PACK_DIR_KEY,))
        return value

    def apply_server_pricing(self, payload: ServerPricingPayload) -> bool:
        """Store server defaults and system exceptions in their override layer.

        User ``custom_estimate`` and user exceptions are never touched. Every
        incoming section is validated before writing; a single transaction
        updates only the changed override keys plus the response ETag and
        recalculates the HUD metrics. Returns True if any override changed.
        """
        updates: dict[str, str] = {}
        try:
            if payload.price_defaults is not None:
                price = _price_defaults_from_override(payload.price_defaults)
                updates[PRICE_DEFAULTS_OVERRIDE_KEY] = _json_compact(price)
            if payload.bait_factors is not None:
                baits = _bait_factors_from_override(payload.bait_factors)
                updates[BAIT_MULTIPLIERS_OVERRIDE_KEY] = _json_compact(baits)
            if payload.location_factors is not None:
                locations = _location_factors_from_override(payload.location_factors)
                updates[LOCATION_MULTIPLIERS_OVERRIDE_KEY] = _json_compact(locations)
            if payload.exceptions is not None:
                exceptions = _system_exceptions_from_override({
                    str(fish_id): dict(rule)
                    for fish_id, rule in payload.exceptions.items()
                })
                updates[SYSTEM_EXCEPTIONS_OVERRIDE_KEY] = _json_compact({
                    str(fish_id): rule for fish_id, rule in exceptions.items()
                })
        except (ValueError, TypeError) as exc:
            raise StoreError("Invalid server pricing payload.") from exc
        etag = payload.etag.strip()
        if len(etag) > 256:
            raise StoreError("Invalid server pricing ETag.")
        changed_updates = {key: value for key, value in updates.items()
                           if self.setting(key) != value}
        etag_changed = self.server_pricing_etag() != etag
        if not changed_updates and not etag_changed:
            return False
        with self.connection:
            for key, value in changed_updates.items():
                self._set(key, value)
            if etag_changed:
                self._set(SERVER_PRICING_ETAG_KEY, etag)
            if changed_updates:
                self._write_hud_metrics()
        return bool(changed_updates)

    def apply_server_sync(self, payload: ServerSyncPayload) -> ServerSyncImport:
        """Validate and atomically merge one snapshot/delta from the sync server.

        Preserves all user preferences, custom estimates, exceptions, and manual
        prices (unless superseded by a canonical wiki observation for the same
        fish/day/variant). Raises ``StoreError`` without modifying SQLite if any
        field in the payload is invalid.
        """
        if type(payload.revision) is not int or payload.revision < 0:
            raise StoreError("Invalid sync revision.")
        current_rev = self.server_sync_revision()
        if payload.revision < current_rev:
            # Never regress local history when an older or replayed payload arrives.
            return ServerSyncImport(
                revision=current_rev,
                added_fish=0,
                updated_fish=0,
                added_prices=0,
                updated_prices=0,
                estimates_updated=False,
            )
        if payload.estimates_at:
            _stamp(payload.estimates_at)

        existing_ids = self.ids()
        incoming_catalog: dict[int, tuple[str, str, int, int, float, tuple[str, ...], str | None]] = {}
        for row in payload.catalog:
            _integer(row.id)
            _name(row.name_cs)
            _name(row.name_en)
            if type(row.rating) is not int or not 1 <= row.rating <= 5:
                raise StoreError("Invalid rarity in sync catalog.")
            if type(row.level) is not int or row.level < 0:
                raise StoreError("Invalid level in sync catalog.")
            if isinstance(row.factor, bool) or not isinstance(row.factor, (int, float)) or not 0 < row.factor <= 1:
                raise StoreError("Invalid rarity factor in sync catalog.")
            if any(not isinstance(b, str) or not b.strip() or len(b) > 40 for b in row.baits):
                raise StoreError("Invalid bait in sync catalog.")
            if row.added_day is not None:
                iso_day(row.added_day)
            if row.id in incoming_catalog:
                raise StoreError("Duplicate fish in sync catalog.")
            incoming_catalog[row.id] = (
                row.name_cs, row.name_en, row.rating, row.level, float(row.factor), row.baits, row.added_day,
            )

        valid_ids = existing_ids | incoming_catalog.keys()

        validated_estimates: list[EstimateRow] = []
        for fish_id, low, high in payload.estimates:
            _integer(fish_id)
            _integer(low)
            _integer(high, low)
            if fish_id not in valid_ids:
                raise StoreError("Unknown fish in sync estimates.")
            validated_estimates.append((fish_id, low, high))

        validated_wiki_days: list[tuple[str, str]] = []
        for day, stamp in payload.wiki_days:
            if _stamp(stamp).date() != _trade_day(day):
                raise StoreError("Invalid wiki day in sync payload.")
            validated_wiki_days.append((day, stamp))

        validated_obs: list[ObservationRow] = []
        touched_days: set[str] = set()
        for fish_id, day, shiny, price, source, stamp in payload.observations:
            _integer(fish_id)
            _integer(shiny, 0, 1)
            _integer(price)
            _trade_day(day)
            _stamp(stamp)
            if fish_id not in valid_ids or source not in ("wiki", "tracker"):
                raise StoreError("Invalid observation in sync payload.")
            validated_obs.append((fish_id, day, shiny, price, source, stamp))
            touched_days.add(day)

        added_fish = updated_fish = added_prices = updated_prices = 0
        estimates_updated = False
        now_stamp = utc_stamp(datetime.now(UTC))

        with self.connection:
            if incoming_catalog:
                current_names: dict[int, tuple[str, str]] = {
                    cast(int, r[0]): (cast(str, r[1]), cast(str, r[2]))
                    for r in self.connection.execute("SELECT id, name_cs, name_en FROM catalog")
                }
                new_rows: list[CatalogRow] = []
                upd_rows: list[tuple[str, str, int]] = []
                for fish_id, (cs, en, _rating, _level, _factor, _baits, _added) in incoming_catalog.items():
                    if fish_id not in existing_ids:
                        new_rows.append((fish_id, cs, en))
                    elif current_names.get(fish_id) != (cs, en):
                        upd_rows.append((cs, en, fish_id))
                if new_rows:
                    self.connection.executemany("INSERT INTO catalog VALUES (?,?,?)", new_rows)
                    added_fish = len(new_rows)
                if upd_rows:
                    self.connection.executemany("UPDATE catalog SET name_cs=?, name_en=? WHERE id=?", upd_rows)
                    updated_fish = len(upd_rows)

                # Merge catalog_added for newly introduced fish without regressing older dates.
                raw_added = self.setting(CATALOG_ADDED_KEY)
                added_map: dict[str, str] = json.loads(raw_added) if raw_added else {}
                added_changed = False
                for fish_id, (_cs, _en, _r, _lv, _f, _b, added_day) in incoming_catalog.items():
                    if added_day is not None:
                        key = str(fish_id)
                        if key not in added_map or added_day < added_map[key]:
                            added_map[key] = added_day
                            added_changed = True
                if added_changed:
                    self._set(CATALOG_ADDED_KEY, json.dumps(added_map, separators=(",", ":"), sort_keys=True))

                touched_ids = set(incoming_catalog)
                meta_values = {fid: (row[2], row[3]) for fid, row in incoming_catalog.items()}
                factor_values = {fid: row[4] for fid, row in incoming_catalog.items()}
                bait_values = {fid: row[5] for fid, row in incoming_catalog.items()}
                self._merge_overrides(FISH_META_EXTRA_KEY, meta_values, load_meta(), touched_ids, _encode_list)
                self._merge_overrides(FISH_FACTOR_EXTRA_KEY, factor_values, load_factors(), touched_ids, _encode_float)
                self._merge_overrides(FISH_BAIT_EXTRA_KEY, bait_values, load_baits(), touched_ids, _encode_list)

            if validated_estimates:
                current_est: dict[int, tuple[int, int]] = {
                    cast(int, r[0]): (cast(int, r[1]), cast(int, r[2]))
                    for r in self.connection.execute("SELECT fish_id, low, high FROM estimates")
                }
                changed_est = [
                    row for row in validated_estimates
                    if current_est.get(row[0]) != (row[1], row[2])
                ]
                if changed_est:
                    self.connection.executemany("INSERT OR REPLACE INTO estimates VALUES (?,?,?)", changed_est)
                    estimates_updated = True
                if payload.estimates_at and payload.estimates_at >= self.setting("estimates_at", ""):
                    self._set("estimates_at", payload.estimates_at)

            if validated_wiki_days:
                self.connection.executemany(
                    """INSERT INTO wiki_days VALUES (?,?)
                       ON CONFLICT(day) DO UPDATE SET recorded_at=excluded.recorded_at""",
                    validated_wiki_days,
                )
                for day, _stamp_val in validated_wiki_days:
                    self._advance_catalog_added(day)

            if validated_obs:
                existing_obs: dict[tuple[int, str, int], tuple[int, str, str]] = {}
                day_list = sorted(touched_days)
                # Query in chunks to stay well below SQLite's parameter limit.
                for idx in range(0, len(day_list), 200):
                    chunk = day_list[idx:idx + 200]
                    placeholders = ",".join("?" for _ in chunk)
                    for row in self.connection.execute(
                        f"SELECT fish_id, day, shiny, price, source, recorded_at "
                        f"FROM observations WHERE day IN ({placeholders})",
                        chunk,
                    ):
                        existing_obs[(cast(int, row[0]), cast(str, row[1]), cast(int, row[2]))] = (
                            cast(int, row[3]), cast(str, row[4]), cast(str, row[5]),
                        )

                wiki_upserts: list[ObservationRow] = []
                tracker_inserts: list[ObservationRow] = []
                for obs in validated_obs:
                    obs_key = (obs[0], obs[1], obs[2])
                    cur = existing_obs.get(obs_key)
                    if obs[4] == "wiki":
                        if cur is None:
                            wiki_upserts.append(obs)
                            added_prices += 1
                        elif cur != (obs[3], obs[4], obs[5]):
                            wiki_upserts.append(obs)
                            if cur[0] != obs[3] or cur[1] != "wiki":
                                updated_prices += 1
                    else:
                        if cur is None:
                            tracker_inserts.append(obs)
                            added_prices += 1

                if wiki_upserts:
                    self.connection.executemany(
                        """INSERT INTO observations VALUES (?,?,?,?,?,?)
                           ON CONFLICT(fish_id,day,shiny) DO UPDATE SET
                           price=excluded.price, source='wiki', recorded_at=excluded.recorded_at""",
                        wiki_upserts,
                    )
                if tracker_inserts:
                    self.connection.executemany(
                        """INSERT INTO observations VALUES (?,?,?,?,?,?)
                           ON CONFLICT(fish_id,day,shiny) DO NOTHING""",
                        tracker_inserts,
                    )

            self._set(SERVER_SYNC_REVISION_KEY, str(payload.revision))
            self._set(SERVER_SYNC_AT_KEY, now_stamp)
            self._write_hud_metrics()

        return ServerSyncImport(
            revision=payload.revision,
            added_fish=added_fish,
            updated_fish=updated_fish,
            added_prices=added_prices,
            updated_prices=updated_prices,
            estimates_updated=estimates_updated,
        )

    def has_wiki_day(self, day: str) -> bool:
        return self.connection.execute("SELECT 1 FROM wiki_days WHERE day=?", (day,)).fetchone() is not None

    def _write_market(self, snapshot: MarketSnapshot) -> None:
        rows: list[ObservationRow] = []
        factors: FishFactors = self.fish_factors() if snapshot.day < RARITY_PRICE_START else {}
        for fish_id, prices in snapshot.prices.items():
            if len(prices) != 2:
                raise StoreError("Expected a regular and shiny price.")
            factor = factors.get(fish_id, 1.0)
            for shiny, price in enumerate(prices):
                _integer(price)
                if factor < 1:
                    price = scale_price(price, factor)
                rows.append((fish_id, snapshot.day, shiny, price, "wiki", snapshot.recorded_at))
        self.connection.execute(
            """INSERT INTO wiki_days VALUES (?,?)
               ON CONFLICT(day) DO UPDATE SET recorded_at=excluded.recorded_at""",
            (snapshot.day, snapshot.recorded_at),
        )
        self.connection.executemany(
            """INSERT INTO observations VALUES (?,?,?,?,?,?)
               ON CONFLICT(fish_id,day,shiny) DO UPDATE SET
               price=excluded.price, source=excluded.source, recorded_at=excluded.recorded_at""",
            rows,
        )
        self._advance_catalog_added(snapshot.day)

    def _advance_catalog_added(self, day: str) -> None:
        """A fish seen in an older snapshot cannot start later than that snapshot."""
        raw = self.setting(CATALOG_ADDED_KEY)
        if not raw:
            return
        try:
            added = json.loads(raw)
            if not isinstance(added, dict):
                return
            changed: dict[str, str] = {key: day for key, value in added.items() if value > day}
        except (ValueError, TypeError, json.JSONDecodeError):
            return
        if changed:
            added.update(changed)
            self._set(CATALOG_ADDED_KEY, json.dumps(added, separators=(",", ":"), sort_keys=True))

    def add_market(self, snapshot: MarketSnapshot) -> bool:
        if _stamp(snapshot.recorded_at).date() != _trade_day(snapshot.day):
            raise StoreError("Snapshot timestamp and day do not match.")
        if self.ids() != snapshot.prices.keys():
            raise StoreError("Incomplete wiki snapshot.")
        with self.connection:
            self._write_market(snapshot)
            self._write_hud_metrics()
        return True

    def add_catalog_fish(
        self,
        rows: Sequence[CatalogRow],
        meta: FishMeta,
        added_day: str,
        snapshot: MarketSnapshot | None = None,
        factors: FishFactors | None = None,
        baits: FishBaits | None = None,
        sizes: FishSizes | None = None,
        locations: FishLocations | None = None,
        location_catalog: LocationCatalog | None = None,
    ) -> int:
        """Add newly discovered fish and optionally refresh today's wiki prices."""
        added = iso_day(added_day)
        new_ids = {row[0] for row in rows}
        factor_values: FishFactors = dict(factors or {})
        bait_values: FishBaits = dict(baits or {})
        size_values: FishSizes = dict(sizes or {})
        location_values: FishLocations = dict(locations or {})
        location_catalog_values: LocationCatalog = dict(location_catalog or {})
        if not new_ids or len(new_ids) != len(rows):
            raise StoreError("Invalid new fish rows.")
        existing = self.ids()
        if new_ids & existing:
            raise StoreError("The new fish are already in the catalog.")
        if set(meta) != new_ids:
            raise StoreError("Missing metadata for new fish.")
        if not set(factor_values) <= new_ids or not set(bait_values) <= new_ids:
            raise StoreError("Unexpected metadata for a fish.")
        if not set(size_values) <= new_ids or not set(location_values) <= new_ids:
            raise StoreError("Unexpected metadata for a fish.")
        for fish_id, location_value in location_values.items():
            if (
                not isinstance(location_value, (list, tuple))
                or any(type(item) is not int or item <= 0 for item in location_value)
                or any(item not in location_catalog_values for item in location_value)
            ):
                raise StoreError("Invalid locations for a new fish.")
        for location_id, catalog_value in location_catalog_values.items():
            if type(location_id) is not int or location_id <= 0:
                raise StoreError("Invalid location.")
            if (
                not isinstance(catalog_value, (list, tuple)) or len(catalog_value) != 2
                or not isinstance(catalog_value[0], str) or not catalog_value[0].strip()
                or type(catalog_value[1]) is not int or catalog_value[1] < 0
            ):
                raise StoreError("Invalid location.")
        for fish_id, name_cs, name_en in rows:
            _integer(fish_id)
            _name(name_cs)
            _name(name_en)
        for fish_id, (rating, level) in meta.items():
            if type(rating) is not int or not 1 <= rating <= 5:
                raise StoreError("Invalid rarity for a new fish.")
            if type(level) is not int or level < 0:
                raise StoreError("Invalid location level for a new fish.")
        for fish_id, factor in factor_values.items():
            if isinstance(factor, bool) or not isinstance(factor, (int, float)) or not 0 < factor <= 1:
                raise StoreError("Invalid rarity factor for a new fish.")
        for fish_id, value in bait_values.items():
            if not isinstance(value, (list, tuple)) or any(
                not isinstance(item, str) or not item.strip() or len(item) > 40 for item in value
            ):
                raise StoreError("Invalid baits for a new fish.")
        for fish_id, size in size_values.items():
            if (
                not isinstance(size, (list, tuple)) or len(size) != 3
                or any(type(item) is not int or item <= 0 for item in size)
                or not size[0] <= size[1] <= size[2]
            ):
                raise StoreError("Invalid size for a new fish.")
        if snapshot is not None:
            if _stamp(snapshot.recorded_at).date() != _trade_day(snapshot.day):
                raise StoreError("Snapshot timestamp and day do not match.")
            if (existing | new_ids) != snapshot.prices.keys():
                raise StoreError("Incomplete wiki snapshot.")

        added_map: dict[str, str] = {}
        raw_added = self.setting(CATALOG_ADDED_KEY)
        if raw_added:
            added_map = json.loads(raw_added)
        meta_map: dict[str, list[int]] = {}
        raw_meta = self.setting(FISH_META_EXTRA_KEY)
        if raw_meta:
            meta_map = json.loads(raw_meta)
        factor_map: dict[str, float] = {}
        raw_factors = self.setting(FISH_FACTOR_EXTRA_KEY)
        if raw_factors:
            factor_map = json.loads(raw_factors)
        bait_map: dict[str, list[str]] = {}
        raw_baits = self.setting(FISH_BAIT_EXTRA_KEY)
        if raw_baits:
            bait_map = json.loads(raw_baits)
        size_map: dict[str, list[int]] = {}
        raw_sizes = self.setting(FISH_SIZE_EXTRA_KEY)
        if raw_sizes:
            size_map = json.loads(raw_sizes)
        location_map: dict[str, list[int]] = {}
        raw_locations = self.setting(FISH_LOCATION_EXTRA_KEY)
        if raw_locations:
            location_map = json.loads(raw_locations)
        location_catalog_map: dict[str, list[object]] = {}
        raw_location_catalog = self.setting(LOCATION_EXTRA_KEY)
        if raw_location_catalog:
            location_catalog_map = json.loads(raw_location_catalog)
        bundled = load_factors()
        bundled_baits = load_baits()
        bundled_sizes = load_sizes()
        bundled_locations = load_fish_locations()
        bundled_location_catalog = load_locations()
        for fish_id in new_ids:
            added_map[str(fish_id)] = added.isoformat()
            meta_map[str(fish_id)] = list(meta[fish_id])
            factor = factor_values.get(fish_id, 1.0)
            if factor != bundled.get(fish_id, 1.0):
                factor_map[str(fish_id)] = factor
            bait = tuple(bait_values.get(fish_id, ()))
            if bait != bundled_baits.get(fish_id, ()):
                bait_map[str(fish_id)] = list(bait)
            new_size = size_values.get(fish_id)
            if new_size is not None and tuple(new_size) != bundled_sizes.get(fish_id):
                size_map[str(fish_id)] = list(new_size)
            fish_locations = tuple(location_values.get(fish_id, ()))
            if fish_locations != bundled_locations.get(fish_id, ()):
                location_map[str(fish_id)] = list(fish_locations)
        for location_id, catalog_value in location_catalog_values.items():
            if (catalog_value[0], catalog_value[1]) != bundled_location_catalog.get(location_id):
                location_catalog_map[str(location_id)] = [catalog_value[0], catalog_value[1]]
        with self.connection:
            self.connection.executemany("INSERT INTO catalog VALUES (?,?,?)", rows)
            self._set(CATALOG_ADDED_KEY, json.dumps(added_map, separators=(",", ":"), sort_keys=True))
            self._set(FISH_META_EXTRA_KEY, json.dumps(meta_map, separators=(",", ":"), sort_keys=True))
            if factor_map:
                self._set(FISH_FACTOR_EXTRA_KEY,
                          json.dumps(factor_map, separators=(",", ":"), sort_keys=True))
            if bait_map:
                self._set(FISH_BAIT_EXTRA_KEY,
                          json.dumps(bait_map, separators=(",", ":"), sort_keys=True))
            if size_map:
                self._set(FISH_SIZE_EXTRA_KEY,
                          json.dumps(size_map, separators=(",", ":"), sort_keys=True))
            if location_map:
                self._set(FISH_LOCATION_EXTRA_KEY,
                          json.dumps(location_map, separators=(",", ":"), sort_keys=True))
            if location_catalog_map:
                self._set(LOCATION_EXTRA_KEY,
                          json.dumps(location_catalog_map, separators=(",", ":"), sort_keys=True))
            if snapshot is not None:
                self._write_market(snapshot)
            self._write_hud_metrics()
        return len(new_ids)

    def set_estimates(self, snapshot: Estimates) -> None:
        _stamp(snapshot.recorded_at)
        if not snapshot.prices or not snapshot.prices.keys() <= self.ids():
            raise StoreError("Incomplete Tracker snapshot.")
        rows: list[EstimateRow] = []
        for fish_id, (low, high) in snapshot.prices.items():
            _integer(low)
            _integer(high, low)
            rows.append((fish_id, low, high))
        with self.connection:
            self.connection.executemany("INSERT OR REPLACE INTO estimates VALUES (?,?,?)", rows)
            self._set("estimates_at", snapshot.recorded_at)
            self._write_hud_metrics()

    def tracker_archived_months(self) -> set[str]:
        return {
            key.removeprefix(TRACKER_MONTH_PREFIX) for (key,) in self.connection.execute(
                "SELECT key FROM settings WHERE key GLOB ? AND value='1'",
                (TRACKER_MONTH_PREFIX + "*",),
            )
        }

    def add_tracker_history(self, snapshot: TrackerHistory) -> TrackerImport:
        captured = _stamp(snapshot.recorded_at).date()
        ids = self.ids()
        factors = self.fish_factors()
        for month in snapshot.archived_months:
            if iso_day(month + "-01") >= captured.replace(day=1):
                raise StoreError("Cannot mark the current or a future archive month as finished.")
        prices: dict[tuple[int, str], int] = {}
        for (fish_id, day), price in snapshot.prices.items():
            _integer(fish_id)
            _integer(price)
            if fish_id not in ids or _trade_day(day) > captured:
                raise StoreError("Invalid Tracker observation.")
            factor = factors.get(fish_id, 1.0)
            if day < RARITY_PRICE_START and factor < 1:
                price = scale_price(price, factor)
                _integer(price)
            prices[(fish_id, day)] = price
        added = conflicts = 0
        with self.connection:
            for (fish_id, day), price in prices.items():
                changed = self.connection.execute(
                    "INSERT INTO observations VALUES (?,?,0,?,'tracker',?) "
                    "ON CONFLICT(fish_id,day,shiny) DO NOTHING",
                    (fish_id, day, price, snapshot.recorded_at),
                ).rowcount
                added += changed
                if not changed:
                    # A missed insert means the row already existed. A missing
                    # row here can only mean an inconsistent database, so skip
                    # it instead of crashing on an index error.
                    existing = self.observation(fish_id, day, 0)
                    if existing is not None and existing[0] != price:
                        conflicts += 1
            for month in snapshot.archived_months:
                self._set(TRACKER_MONTH_PREFIX + month, "1")
            self._write_hud_metrics()
        return TrackerImport(added, conflicts)

    def observation(self, fish_id: int, day: str, shiny: int) -> tuple[int, str] | None:
        row = self.connection.execute(
            "SELECT price,source FROM observations WHERE fish_id=? AND day=? AND shiny=?",
            (fish_id, day, shiny),
        ).fetchone()
        return cast(tuple[int, str], row) if row is not None else None

    def fish_history(self, fish_id: int, shiny: int) -> FishHistory:
        merged: dict[str, Observation] = {}
        if shiny:
            for day, price in self.connection.execute(
                "SELECT day,price FROM observations WHERE fish_id=? AND shiny=0",
                (fish_id,),
            ):
                merged[day] = Observation(day, shiny_price(price), "derived")
            for day, price, source in self.connection.execute(
                "SELECT day,price,source FROM observations WHERE fish_id=? AND shiny=1",
                (fish_id,),
            ):
                merged[day] = Observation(day, price, source)
            observations = tuple(merged[day] for day in sorted(merged))
        else:
            rows = self.connection.execute(
                "SELECT day,price,source FROM observations WHERE fish_id=? AND shiny=0 ORDER BY day",
                (fish_id,),
            )
            observations = tuple(Observation(*row) for row in rows)

        row = self.connection.execute(
            "SELECT low,high FROM estimates WHERE fish_id=?", (fish_id,)
        ).fetchone()
        estimate: tuple[int, int] | None = None
        if row is not None:
            estimate = (cast(int, row[0]), cast(int, row[1]))
            if shiny:
                estimate = (shiny_price(estimate[0]), shiny_price(estimate[1]))
        return FishHistory(observations, estimate)

    def add_manual(self, fish_id: int, day: str, shiny: int, price: int) -> bool:
        """Store a manual price, replacing only an existing manual one.

        Wiki and Tracker rows are protected (the user cannot overwrite or
        delete them); an existing manual row is replaced automatically.
        """
        _integer(fish_id)
        _integer(shiny, 0, 1)
        _integer(price)
        now = datetime.now(UTC)
        if _trade_day(day) > now.date():
            raise StoreError("The date cannot be in the future.")
        factor = self.fish_factors().get(fish_id, 1.0)
        if day < RARITY_PRICE_START and factor < 1:
            price = scale_price(price, factor)
            _integer(price)
        with self.connection:
            changed = bool(self.connection.execute(
                """INSERT INTO observations VALUES (?,?,?,?,?,?)
                   ON CONFLICT(fish_id,day,shiny) DO UPDATE SET
                   price=excluded.price, source=excluded.source, recorded_at=excluded.recorded_at
                   WHERE observations.source = 'manual'""",
                (fish_id, day, shiny, price, "manual", utc_stamp(now)),
            ).rowcount)
            if changed:
                self._write_hud_metrics()
            return changed

    def remove_manual(self, fish_id: int, day: str, shiny: int) -> bool:
        """Delete only the user's own manual price; wiki/Tracker rows stay intact."""
        _integer(fish_id)
        _integer(shiny, 0, 1)
        _trade_day(day)
        with self.connection:
            changed = bool(self.connection.execute(
                "DELETE FROM observations WHERE fish_id=? AND day=? AND shiny=? AND source='manual'",
                (fish_id, day, shiny),
            ).rowcount)
            if changed:
                self._write_hud_metrics()
            return changed

    def exception_stats_starts(
        self,
        user_exceptions: ExceptionMap | None = None,
        system_exceptions: ExceptionMap | None = None,
    ) -> dict[int, str]:
        """Per-fish statistics start days supplied by effective exceptions.

        Combined with the global ``stats_start`` via ``max(...)`` so whichever
        date is later limits statistics, while the exception itself stays active.
        """
        exceptions = self.estimate_exceptions() if user_exceptions is None else user_exceptions
        system = self.system_exceptions() if system_exceptions is None else system_exceptions
        starts: dict[int, str] = {}
        for fish_id in set(exceptions) | set(system):
            start = exception_effective_from(effective_exception(fish_id, exceptions, system))
            if start is not None:
                starts[fish_id] = start
        return starts

    def summaries(
        self,
        shiny: int,
        today: str | None = None,
        stats_start: str | None = None,
        fish_stats_starts: Mapping[int, str] | None = None,
    ) -> list[Fish]:
        """Catalog rows with per-day prices, ranges and today's change.

        ``stats_start`` only limits observed/typical statistics; the stored
        observation count and the full graph history remain unchanged. When an
        entry exists in ``fish_stats_starts``, the later of the two dates is
        used for that fish.
        """
        today = today or market_day().isoformat()
        normal: defaultdict[int, dict[str, int]] = defaultdict(dict)
        exact: defaultdict[int, dict[str, int]] = defaultdict(dict)
        query = (
            "SELECT fish_id,day,price,shiny FROM observations WHERE shiny IN (0,1)"
            if shiny else
            "SELECT fish_id,day,price,shiny FROM observations WHERE shiny=0"
        )
        for fish_id, day, price, variant in self.connection.execute(query):
            (exact if variant else normal)[fish_id][day] = price

        result: list[Fish] = []
        for fish_id, cs, en, low, high in self.connection.execute(
            "SELECT catalog.id,name_cs,name_en,low,high FROM catalog LEFT JOIN estimates"
            " ON estimates.fish_id=catalog.id"
        ):
            if shiny:
                # Exact wiki/manual shiny prices win; regular prices fill the
                # remaining days with the documented 3x shiny multiplier.
                merged = {
                    day: shiny_price(price)
                    for day, price in normal[fish_id].items()
                }
                merged.update(exact[fish_id])
                obs = sorted(merged.items())
                estimate = (shiny_price(low), shiny_price(high)) if low is not None else None
            else:
                obs = sorted(normal[fish_id].items())
                estimate = (low, high) if low is not None else None

            prices = [price for _, price in obs]
            exc_start = fish_stats_starts.get(fish_id) if fish_stats_starts is not None else None
            if stats_start and exc_start:
                fish_start: str | None = max(stats_start, exc_start)
            else:
                fish_start = exc_start or stats_start
            stats_prices = [
                price for day, price in obs if not fish_start or day >= fish_start
            ]
            observed, typical = price_stats(stats_prices)
            current = next((price for day, price in obs if day == today), None)
            earlier = max(((day, price) for day, price in obs if day < today), default=None)
            change: float | None = None
            if current is not None and typical:
                change = (current - typical) / typical * 100
            result.append(Fish(
                fish_id, cs, en, estimate, observed, typical, len(prices),
                max((day for day, _ in obs), default=None),
                current, earlier[1] if earlier else None, change,
            ))
        return result

    def _write_hud_metrics(self, today: str | None = None) -> int:
        """Replace ``fish_hud_metrics`` inside the caller's active SQLite transaction."""
        today_day = today or market_day().isoformat()
        stats_start = self.stats_start()
        config = self.custom_estimate_config()
        meta = self.fish_meta()
        factors = self.fish_factors()
        baits = self.fish_baits()
        locations = self.locations()
        fish_locations = self.fish_locations()
        spots = self.location_spots()
        parents = spot_parent_map(spots)
        exceptions = self.estimate_exceptions()
        system_exceptions = self.system_exceptions()
        effective_exceptions: dict[int, ExceptionRule | None] = {
            fish_id: effective_exception(fish_id, exceptions, system_exceptions)
            for fish_id in set(exceptions) | set(system_exceptions)
        }
        fish_stats_starts = self.exception_stats_starts(exceptions, system_exceptions)
        high_threshold = float(self.sale_high_threshold())
        stamp = utc_stamp(datetime.now(UTC))
        records: list[tuple[
            int, int, int | None, int | None, int | None, float | None,
            int | None, int | None, float | None, float | None, str, str,
        ]] = []
        for shiny in (0, 1):
            for fish in self.summaries(
                shiny, today=today_day, stats_start=stats_start,
                fish_stats_starts=fish_stats_starts,
            ):
                fish_meta = meta.get(fish.id)
                custom_range: PriceRange | None
                if fish_meta is not None:
                    factor = factors.get(fish.id, 1.0)
                    fish_baits = baits.get(fish.id, ())
                    exc = effective_exceptions.get(fish.id)
                    location_ids = fish_locations.get(fish.id, ())
                    if exc is not None and "locations" in exc:
                        location_ids = exc["locations"]
                    levels: dict[int, int] = {}
                    for loc in location_ids:
                        if loc in locations:
                            levels[loc] = locations[loc][1]
                        elif loc in parents and parents[loc] in locations:
                            levels[loc] = locations[parents[loc]][1]
                    custom_range = (
                        shiny_estimate(
                            fish_meta[0], fish_meta[1], config, factor, fish_baits, exc, levels,
                            parents,
                        )
                        if shiny
                        else estimate(
                            fish_meta[0], fish_meta[1], config, factor, fish_baits, exc, levels,
                            parents,
                        )
                    )
                else:
                    custom_range = None
                obs_low = fish.observed[0] if fish.observed is not None else None
                obs_high = fish.observed[1] if fish.observed is not None else None
                typical_price = float(fish.typical) if fish.typical is not None else None
                custom_low = custom_range[0] if custom_range is not None else None
                custom_high = custom_range[1] if custom_range is not None else None
                target_val = fish.sale_target_for(custom_range)
                sale_target = float(target_val) if target_val is not None else None
                score_val = fish.sale_score(fish.today, custom_range)
                sale_score = float(score_val) if score_val is not None else None
                records.append((
                    fish.id,
                    shiny,
                    fish.today,
                    obs_low,
                    obs_high,
                    typical_price,
                    custom_low,
                    custom_high,
                    sale_target,
                    sale_score,
                    hud_score_tone(sale_score, high_threshold=high_threshold),
                    stamp,
                ))
        self.connection.execute("DELETE FROM fish_hud_metrics")
        self.connection.executemany(
            "INSERT INTO fish_hud_metrics("
            "fish_id, shiny, today_price, observed_low, observed_high, typical_price, "
            "custom_low, custom_high, sale_target, sale_score, sale_score_tone, updated_at"
            ") VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            records,
        )
        return len(records)

    def refresh_hud_metrics(self, today: str | None = None) -> int:
        """Atomically recompute ``fish_hud_metrics`` for every normal and shiny fish."""
        with self.connection:
            return self._write_hud_metrics(today)

    def hud_metrics(self, shiny: int = 0) -> dict[int, FishHudMetric]:
        """Read materialized HUD metrics for one variant (0 = normal, 1 = shiny)."""
        _integer(shiny, 0, 1)
        rows = self.connection.execute(
            "SELECT fish_id, shiny, today_price, observed_low, observed_high, typical_price, "
            "custom_low, custom_high, sale_target, sale_score, sale_score_tone, updated_at "
            "FROM fish_hud_metrics WHERE shiny=?",
            (shiny,),
        ).fetchall()
        return {
            cast(int, row[0]): FishHudMetric(
                fish_id=cast(int, row[0]),
                shiny=cast(int, row[1]),
                today_price=cast("int | None", row[2]),
                observed_low=cast("int | None", row[3]),
                observed_high=cast("int | None", row[4]),
                typical_price=cast("float | None", row[5]),
                custom_low=cast("int | None", row[6]),
                custom_high=cast("int | None", row[7]),
                sale_target=cast("float | None", row[8]),
                sale_score=cast("float | None", row[9]),
                sale_score_tone=cast(str, row[10]),
                updated_at=cast(str, row[11]),
            )
            for row in rows
        }

    def export(
        self, path: Path, day_from: str | None = None, day_to: str | None = None,
    ) -> None:
        """Write a JSON backup, optionally keeping only prices inside an inclusive range.

        The catalog, estimates and settings are always exported whole; only
        the dated tables (``observations`` and their ``wiki_days``) are
        filtered. A ``range`` key records the bounds so the file validates and
        the import can tell what it contains.
        """
        if path.resolve() == self.path.resolve():
            raise StoreError("A backup cannot overwrite the active database.")
        start = iso_day(day_from) if day_from else None
        end = iso_day(day_to) if day_to else None
        if start is not None and end is not None and start > end:
            raise StoreError("The export range starts after it ends.")
        # Hold a consistent SQLite read snapshot across every table.
        with self.connection:
            self.connection.execute("BEGIN")
            data: BackupData = {"format": FORMAT}
            for table, columns in TABLES.items():
                order = "1,2,3" if table == "observations" else "1"
                query = f"SELECT {','.join(columns)} FROM {table}"
                params: tuple[str, ...] = ()
                if table in ("observations", "wiki_days"):
                    conditions: list[str] = []
                    if start is not None:
                        conditions.append("day >= ?")
                        params += (start.isoformat(),)
                    if end is not None:
                        conditions.append("day <= ?")
                        params += (end.isoformat(),)
                    if conditions:
                        query += " WHERE " + " AND ".join(conditions)
                data[table] = list(self.connection.execute(f"{query} ORDER BY {order}", params))
            data["settings"] = dict(self.connection.execute("SELECT key,value FROM settings ORDER BY key"))
            if start is not None or end is not None:
                data["range"] = {
                    "from": start.isoformat() if start is not None else None,
                    "to": end.isoformat() if end is not None else None,
                }
        atomic_json(path, data)

    def restore(self, path: Path, *, merge: bool = False) -> None:
        """Replace the database with a backup, or merge only its price history."""
        data = read_backup(path)
        if merge:
            self._merge(data)
        else:
            self._replace(data)

    def _merge(self, data: BackupData) -> None:
        """Upsert a backup's catalog and dated prices without deleting anything.

        Settings and estimates stay local, so a ranged backup can be brought
        in from another computer without losing the history outside its range.
        """
        with self.connection:
            # Upsert instead of REPLACE: deleting a catalog row would violate
            # the foreign keys of the observations that reference it.
            self.connection.executemany(
                "INSERT INTO catalog VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET "
                "name_cs=excluded.name_cs, name_en=excluded.name_en",
                cast(Sequence[Sequence[object]], data["catalog"]),
            )
            self.connection.executemany(
                "INSERT OR REPLACE INTO wiki_days VALUES (?,?)",
                cast(Sequence[Sequence[object]], data["wiki_days"]),
            )
            self.connection.executemany(
                "INSERT OR REPLACE INTO observations VALUES (?,?,?,?,?,?)",
                cast(Sequence[Sequence[object]], data["observations"]),
            )
            self._write_hud_metrics()

    def _replace(self, data: BackupData) -> None:
        with self.connection:
            self.connection.execute("DELETE FROM fish_hud_metrics")
            for table in reversed(TABLES):
                self.connection.execute(f"DELETE FROM {table}")
            self.connection.execute("DELETE FROM settings")
            for table, columns in TABLES.items():
                rows = cast(Sequence[Sequence[object]], data[table])
                self.connection.executemany(
                    f"INSERT INTO {table} VALUES ({','.join('?' for _ in columns)})", rows
                )
            settings = cast(dict[str, str], data["settings"])
            self.connection.executemany("INSERT INTO settings VALUES (?,?)", settings.items())
            self._write_hud_metrics()
