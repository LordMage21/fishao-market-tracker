"""Compare recognized live shop rows against local Store history and estimates."""

from __future__ import annotations

import base64
from dataclasses import dataclass

from ..estimate import effective_exception
from ..estimate import estimate as compute_custom_estimate
from ..estimate import shiny_estimate as compute_shiny_estimate
from ..store import Fish
from ..types import (
    EstimateConfig, ExceptionMap, FishBaits, FishLocations, HudRowDict, Language,
    LocationCatalog, PriceRange,
)
from ..ui.strings import SALE_HIGH_THRESHOLD, sale_score_text, sale_score_tone
from ..ui.strings import price as format_price
from .ocr import RecognizedRow


@dataclass(frozen=True)
class HudRow:
    """One analyzed shop row combining live values with local statistics."""

    fish_id: int
    name: str
    count: int | None
    shiny: bool
    live_price: int | None
    min_price: int | None
    max_price: int | None
    range_is_estimate: bool
    min_text: str
    score_text: str
    max_text: str
    thumbnail_png: bytes
    score_tone: str = ""
    score_value: float | None = None
    compact_range_text: str = ""
    overlay_tier: str = ""

    @property
    def display_name(self) -> str:
        prefix = "★ " if self.shiny else ""
        return f"{prefix}{self.name}"

    @property
    def thumbnail_data_url(self) -> str:
        if not self.thumbnail_png:
            return ""
        encoded = base64.b64encode(self.thumbnail_png).decode("ascii")
        return f"data:image/png;base64,{encoded}"

    def to_qml_dict(self) -> HudRowDict:
        """Convert the row to the JSON-compatible mapping consumed by QML."""
        return {
            "fishId": self.fish_id,
            "name": self.name,
            "displayName": self.display_name,
            "count": self.count if self.count is not None else -1,
            "shiny": self.shiny,
            "livePrice": self.live_price if self.live_price is not None else -1,
            "minText": self.min_text,
            "scoreText": self.score_text,
            "scoreTone": self.score_tone,
            "scoreValue": self.score_value,
            "compactRangeText": self.compact_range_text,
            "overlayTier": self.overlay_tier,
            "isPlaceholder": self.fish_id == 0,
            "maxText": self.max_text,
            "rangeIsEstimate": self.range_is_estimate,
            "thumbnail": self.thumbnail_data_url,
        }


def _short_price(value: int | None, lang: Language, estimated: bool = False) -> str:
    """Format one price for the HUD, marking estimated ranges with a tilde."""
    if value is None:
        return "—"
    text: str = format_price(value, lang)
    return f"~{text}" if estimated else text


def _placeholder_row() -> HudRow:
    """Keep an empty row slot so later fish stay aligned with the game list."""
    return HudRow(
        fish_id=0,
        name="",
        count=None,
        shiny=False,
        live_price=None,
        min_price=None,
        max_price=None,
        range_is_estimate=False,
        min_text="—",
        score_text="—",
        max_text="—",
        thumbnail_png=b"",
        score_value=None,
        compact_range_text="",
        overlay_tier="",
    )


def _row_slots(
    recognized: list[RecognizedRow],
    row_count: int,
) -> list[RecognizedRow | None]:
    """Map recognized rows back to their original visible row positions."""
    slots: list[RecognizedRow | None] = [None] * max(0, row_count)
    if not slots:
        return slots
    for item in recognized:
        index = getattr(item, "row_index", None)
        if index is None or not (0 <= index < len(slots)) or slots[index] is not None:
            index = next((idx for idx, slot in enumerate(slots) if slot is None), None)
        if index is not None:
            slots[index] = item
    return slots


def _custom_estimate(
    fish_id: int,
    shiny: bool,
    meta: dict[int, tuple[int, int]] | None,
    factors: dict[int, float] | None,
    baits: FishBaits | None,
    custom_config: EstimateConfig | None,
    exceptions: ExceptionMap | None,
    fish_locations: FishLocations | None = None,
    location_catalog: LocationCatalog | None = None,
) -> PriceRange | None:
    """Compute the user's estimate for one HUD row, including exceptions and baits."""
    if custom_config is None or not meta or fish_id not in meta:
        return None
    rating, level = meta[fish_id]
    factor = factors.get(fish_id, 1.0) if factors else 1.0
    fish_baits = baits.get(fish_id, ()) if baits else ()
    exception = effective_exception(fish_id, exceptions)
    catalog = location_catalog or {}
    location_ids = (fish_locations or {}).get(fish_id, ())
    if exception is not None and "locations" in exception:
        location_ids = exception["locations"]
    levels = {
        location: catalog[location][1]
        for location in location_ids if location in catalog
    }
    calculator = compute_shiny_estimate if shiny else compute_custom_estimate
    return calculator(rating, level, custom_config, factor, fish_baits, exception, levels)


def build_hud_rows(
    recognized: list[RecognizedRow],
    normal_rows: dict[int, Fish],
    shiny_rows: dict[int, Fish],
    lang: Language,
    meta: dict[int, tuple[int, int]] | None = None,
    factors: dict[int, float] | None = None,
    custom_config: EstimateConfig | None = None,
    baits: FishBaits | None = None,
    exceptions: ExceptionMap | None = None,
    locations: LocationCatalog | None = None,
    fish_locations: FishLocations | None = None,
    row_count: int | None = None,
) -> list[HudRow]:
    """Combine live recognized shop rows with local database statistics.

    When ``row_count`` is provided, the result keeps one entry per visible shop
    row, using an empty placeholder for a fish that could not be recognized or
    matched.  This keeps the HUD's 1:1 row alignment intact.
    """
    meta = meta or {}
    factors = factors or {}
    result: list[HudRow] = []
    sparse = row_count is not None and row_count > 0
    items: list[RecognizedRow | None]
    if sparse and row_count is not None:
        items = _row_slots(recognized, row_count)
    else:
        items = list(recognized)

    for item in items:
        if item is None:
            result.append(_placeholder_row())
            continue
        lookup = shiny_rows if item.shiny else normal_rows
        fish = lookup.get(item.fish_id)
        # The normal catalog can supply the name of a shiny fish, never its prices.
        catalog_fish = fish or normal_rows.get(item.fish_id)
        if catalog_fish is None:
            if sparse:
                result.append(_placeholder_row())
            continue

        name = catalog_fish.name_en if lang == "en" else catalog_fish.name_cs
        live_price = item.live_price
        typical = fish.typical if fish else None
        custom = _custom_estimate(
            item.fish_id, item.shiny, meta, factors, baits, custom_config, exceptions,
            fish_locations, locations,
        )

        # Prefer observed min/max; fall back to the user's estimate for short histories.
        range_is_estimate = False
        min_price: int | None
        max_price: int | None
        if fish is None:
            min_price, max_price = None, None
        elif fish.observed is not None:
            min_price, max_price = fish.observed
        elif custom is not None:
            min_price, max_price = custom
            range_is_estimate = True
        elif fish.estimate is not None:
            min_price, max_price = fish.estimate
            range_is_estimate = True
        elif typical is not None:
            rounded = int(round(typical))
            min_price, max_price = rounded, rounded
        else:
            min_price, max_price = None, None

        score_value = fish.sale_score(live_price, custom) if fish else None
        if score_value is None:
            overlay_tier = ""
        elif score_value >= SALE_HIGH_THRESHOLD:
            overlay_tier = "high"
        elif score_value >= 65.0:
            overlay_tier = "mid"
        else:
            overlay_tier = "low"
        if min_price is not None and max_price is not None:
            prefix = "~" if range_is_estimate else ""
            compact_range_text = f"{prefix}{min_price}–{max_price}"
        else:
            compact_range_text = ""

        result.append(
            HudRow(
                fish_id=item.fish_id,
                name=name,
                count=item.count,
                shiny=item.shiny,
                live_price=live_price,
                min_price=min_price,
                max_price=max_price,
                range_is_estimate=range_is_estimate,
                min_text=_short_price(min_price, lang, range_is_estimate),
                score_text=sale_score_text(fish, live_price, lang, custom) if fish else "—",
                max_text=_short_price(max_price, lang, range_is_estimate),
                thumbnail_png=item.row.fish_png,
                score_tone=sale_score_tone(fish, live_price, estimate=custom),
                score_value=score_value,
                compact_range_text=compact_range_text,
                overlay_tier=overlay_tier,
            )
        )
    return result
