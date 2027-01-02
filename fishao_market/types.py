"""Shared type aliases and typed dictionaries for FISHAO Market.

The module intentionally contains no runtime data, network access or Qt code.
Everything here is importable by the domain layer and the UI adapters without
creating a dependency between them.
"""

from __future__ import annotations

from typing import Literal, TypedDict, TypeAlias

Language: TypeAlias = Literal["cs", "en"]
SourceName: TypeAlias = Literal["wiki", "manual", "tracker", "derived"]
PriceRange: TypeAlias = tuple[int, int]
FishMeta: TypeAlias = dict[int, tuple[int, int]]
FishFactors: TypeAlias = dict[int, float]
FishBaits: TypeAlias = dict[int, tuple[str, ...]]
# (smallest, average, biggest) length in cm; the average is stored explicitly
# because it is not always the midpoint of the bounds.
FishSizes: TypeAlias = dict[int, tuple[int, int, int]]
BaitFactors: TypeAlias = dict[str, float]
LocationId: TypeAlias = int
# English wiki name and the player level at which the location unlocks.
LocationInfo: TypeAlias = tuple[str, int]
LocationCatalog: TypeAlias = dict[LocationId, LocationInfo]
FishLocations: TypeAlias = dict[int, tuple[LocationId, ...]]
# Keyed by the string form of a location ID because the map is stored in JSON.
LocationFactors: TypeAlias = dict[str, float]
SpotId: TypeAlias = int
LocationSpot = TypedDict(
    "LocationSpot",
    {
        "id": SpotId,
        "parent_id": LocationId,
        "code": str,
        "wiki_key": str,
        "name_cs": str,
        "name_en": str,
        "hint_cs": str,
        "hint_en": str,
        "map_group": str,
    },
    total=False,
)
SpotCatalog: TypeAlias = dict[SpotId, LocationSpot]
FishSpots: TypeAlias = dict[int, tuple[SpotId, ...]]
CollectionId: TypeAlias = str
CollectionEntry = TypedDict(
    "CollectionEntry",
    {
        "id": CollectionId,
        "name_cs": str,
        "name_en": str,
        "fish": tuple[int, ...],
    },
)
CollectionCatalog: TypeAlias = dict[CollectionId, CollectionEntry]
FishCollections: TypeAlias = dict[int, tuple[CollectionId, ...]]
JsonObject: TypeAlias = dict[str, object]
QmlMap: TypeAlias = dict[str, object]
QmlList: TypeAlias = list[QmlMap]
Message: TypeAlias = tuple[str, dict[str, object]]
CatalogRow: TypeAlias = tuple[int, str, str]
ObservationRow: TypeAlias = tuple[int, str, int, int, str, str]

# ``global`` is a Python keyword, so the typed dictionary uses the functional
# form instead of class syntax.  Values are normalized to floats by
# ``estimate.normalize_config``; the default literal keeps ints because they
# are JSON-friendly and compare equal to their float counterparts.
# Parsed price-defaults document: formula constants plus the default first
# statistics day. Kept separate from ``EstimateConfig`` because ``stats_from``
# is UI configuration rather than part of the estimate formula.
PriceDefaults = TypedDict(
    "PriceDefaults",
    {
        "global": float,
        "base": list[float],
        "level_step": float,
        "range_low": float,
        "range_high": float,
        "shiny_factor": float,
        "stats_from": str | None,
    },
)

EstimateConfig = TypedDict(
    "EstimateConfig",
    {
        "global": float,
        "base": list[float],
        "level_step": float,
        "range_low": float,
        "range_high": float,
        "shiny_factor": float,
        "bait_factors": BaitFactors,
        "location_factors": LocationFactors,
    },
)

# A missing key means "inherit the catalog or custom value".  Only explicitly
# stored overrides are present, which is why every field is optional.
ExceptionRule = TypedDict(
    "ExceptionRule",
    {
        "rating": int,
        "base": float,
        "factor": float,
        "locations": tuple[int, ...],
        "location_factor": float,
        "baits": tuple[str, ...],
        "range_low": float,
        "range_high": float,
        "shiny": float,
        "size_min": int,
        "size_avg": int,
        "size_max": int,
        "effective_from": str | None,
        "description": str,
    },
    total=False,
)
ExceptionMap: TypeAlias = dict[int, ExceptionRule]


BackupData: TypeAlias = dict[str, object]
