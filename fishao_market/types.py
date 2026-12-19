"""Shared type aliases and typed dictionaries for FISHAO Market.

The module intentionally contains no runtime data, network access or Qt code.
Everything here is importable by the domain layer, the UI adapters and the
offline shop HUD without creating a dependency between them.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, TypedDict, TypeAlias

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    # RGB image used by the shop detector and OCR.  The alias keeps numpy's
    # shape parameter out of every annotation while still rejecting object
    # arrays at type-check time.
    ImageArray: TypeAlias = NDArray[np.uint8]
else:  # pragma: no cover - imported only for runtime annotation names
    ImageArray = object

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
        "description": str,
    },
    total=False,
)
ExceptionMap: TypeAlias = dict[int, ExceptionRule]


class HudRowDict(TypedDict):
    """One JSON-compatible HUD row passed to QML."""

    fishId: int
    name: str
    displayName: str
    count: int
    shiny: bool
    livePrice: int
    minText: str
    scoreText: str
    scoreTone: str
    scoreValue: float | None
    compactRangeText: str
    overlayTier: str
    isPlaceholder: bool
    maxText: str
    rangeIsEstimate: bool
    thumbnail: str


BackupData: TypeAlias = dict[str, object]
