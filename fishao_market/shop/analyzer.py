"""Compare recognized live shop rows against local Store history and estimates."""

from __future__ import annotations

import base64
from dataclasses import dataclass

from ..estimate import estimate as compute_custom_estimate
from ..store import Fish
from ..ui.strings import percent as format_percent
from ..ui.strings import price as format_price
from .ocr import RecognizedRow


@dataclass(frozen=True)
class HudRow:
    fish_id: int
    name: str
    count: int | None
    shiny: bool
    live_price: int | None
    min_price: int | None
    max_price: int | None
    typical_price: float | None
    range_is_estimate: bool
    change_pct: float | None
    min_text: str
    change_text: str
    max_text: str
    change_tone: str  # "up", "down", or ""
    change_arrow: str  # "▲", "▼", or ""
    thumbnail_png: bytes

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

    def to_qml_dict(self) -> dict:
        return {
            "fishId": self.fish_id,
            "name": self.name,
            "displayName": self.display_name,
            "count": self.count if self.count is not None else -1,
            "shiny": self.shiny,
            "livePrice": self.live_price if self.live_price is not None else -1,
            "minText": self.min_text,
            "changeText": self.change_text,
            "maxText": self.max_text,
            "changeTone": self.change_tone,
            "changeArrow": self.change_arrow,
            "rangeIsEstimate": self.range_is_estimate,
            "thumbnail": self.thumbnail_data_url,
        }


def _short_price(value: int | None, lang: str, estimated: bool = False) -> str:
    if value is None:
        return "—"
    text = format_price(value, lang)
    return f"~{text}" if estimated else text


def build_hud_rows(
    recognized: list[RecognizedRow],
    normal_rows: dict[int, Fish],
    shiny_rows: dict[int, Fish],
    lang: str,
    meta: dict[int, tuple[int, int]] | None = None,
    custom_config: dict | None = None,
) -> list[HudRow]:
    """Combine live recognized shop rows with local database statistics."""
    meta = meta or {}
    result: list[HudRow] = []

    for item in recognized:
        lookup = shiny_rows if item.shiny else normal_rows
        fish = lookup.get(item.fish_id) or normal_rows.get(item.fish_id)
        if fish is None:
            continue

        name = fish.name_en if lang == "en" else fish.name_cs
        live_price = item.live_price if item.live_price is not None else fish.today
        typical = fish.typical

        # Prefer observed min/max; fall back to Tracker or custom estimate when <2 days.
        range_is_estimate = False
        if fish.observed is not None:
            min_price, max_price = fish.observed
        elif not item.shiny and fish.estimate is not None:
            min_price, max_price = fish.estimate
            range_is_estimate = True
        elif not item.shiny and item.fish_id in meta:
            rating, level = meta[item.fish_id]
            est = compute_custom_estimate(rating, level, custom_config)
            min_price, max_price = est
            range_is_estimate = True
        elif typical is not None:
            rounded = int(round(typical))
            min_price, max_price = rounded, rounded
        else:
            min_price, max_price = None, None

        change_pct = None
        if live_price is not None and typical is not None and typical > 0:
            change_pct = (live_price - typical) / typical * 100.0

        if change_pct is None or abs(change_pct) < 0.05:
            tone, arrow = "", ""
        elif change_pct > 0:
            tone, arrow = "up", "▲"
        else:
            tone, arrow = "down", "▼"

        pct_str = format_percent(change_pct, lang)
        change_text = f"{arrow} {pct_str}" if arrow else pct_str

        result.append(
            HudRow(
                fish_id=fish.id,
                name=name,
                count=item.count,
                shiny=item.shiny,
                live_price=live_price,
                min_price=min_price,
                max_price=max_price,
                typical_price=typical,
                range_is_estimate=range_is_estimate,
                change_pct=change_pct,
                min_text=_short_price(min_price, lang, range_is_estimate),
                change_text=change_text,
                max_text=_short_price(max_price, lang, range_is_estimate),
                change_tone=tone,
                change_arrow=arrow,
                thumbnail_png=item.row.fish_png,
            )
        )
    return result
