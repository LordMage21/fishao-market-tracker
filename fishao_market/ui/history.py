"""Chart geometry for the desktop UI: one fixed view of the full history."""

from __future__ import annotations

from datetime import date
from math import ceil, floor, log10
from typing import TypeAlias

from PySide6.QtCore import QObject, Property, Signal, Slot

from ..store import FishHistory, price_stats
from ..timeline import nearest, sample_runs
from ..types import Language, PriceRange, QmlMap
from .strings import price, strings

# A band hover candidate: distance, priority, band key, edge and the band value.
BandHit: TypeAlias = tuple[float, int, str, str, int]


def step(raw: float) -> int:
    """Pick a readable axis step (1, 2, 5 × a power of ten) above ``raw``."""
    if raw <= 1:
        return 1
    base = 10 ** floor(log10(raw))
    return next(round(base * n) for n in (1, 2, 5, 10) if base * n >= raw)


def display_day(day: str) -> str:
    """Format an ISO day as ``DD-MM-YYYY`` for the chart tooltip."""
    return date.fromisoformat(day).strftime("%d-%m-%Y")


def short_day(day: str) -> str:
    """Format an ISO day as ``DD-MM`` for the chart axis."""
    return date.fromisoformat(day).strftime("%d-%m")


class History(QObject):
    """Series, statistics and chart frames for the fish open in the detail pane."""

    changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.lang: Language = "cs"
        self.words: dict[str, str] = strings("cs")
        self.origin: int = 1
        self.total: int = 1
        self.offsets: tuple[float, ...] = ()
        self.prices: tuple[int, ...] = ()
        self.data: FishHistory = FishHistory((), None)
        self.custom_estimate: PriceRange | None = None
        self.observed: PriceRange | None = None
        self.typical: int | float | None = None
        self.stats_start: str | None = None
        self.show_default_estimate: bool = True
        self.keep_scroll: bool = False
        self.load(FishHistory((), None))

    def set_preserve_scroll(self, keep: bool) -> None:
        """Whether the next reloads keep the chart scroll position.

        Set by the controller before a same-fish reload (price added/deleted,
        variant switched); opening another fish resets it so the chart starts
        scrolled to the end. Read by QML on every ``changed`` emission.
        """
        self.keep_scroll = keep

    def language(self, lang: Language) -> None:
        """Switch the localized labels used by tooltips and axis hints."""
        self.lang, self.words = lang, strings(lang)
        self.changed.emit()

    def load(self, data: FishHistory, *, custom: PriceRange | None = None) -> None:
        """Replace the series; the view is always the complete history."""
        self.data = data
        self.custom_estimate = custom
        days = [date.fromisoformat(row.day).toordinal() for row in data.observations]
        self.origin = days[0] if days else 1
        self.total = max(1, days[-1] - self.origin + 1) if days else 1
        self.offsets = tuple(day - self.origin + .5 for day in days)
        self.prices = tuple(row.price for row in data.observations)
        self._recompute_stats()
        self.changed.emit()

    def _recompute_stats(self) -> None:
        stats_prices = [
            row.price for row in self.data.observations
            if not self.stats_start or row.day >= self.stats_start
        ]
        self.observed, self.typical = price_stats(stats_prices)

    def set_stats_start(self, day: str | None) -> None:
        """Limit observed/typical statistics while keeping the chart history intact."""
        self.stats_start = day
        self._recompute_stats()
        self.changed.emit()

    def set_default_estimate_visible(self, visible: bool) -> None:
        """Show or hide the default estimate band and hover without changing calculations."""
        if self.show_default_estimate != visible:
            self.show_default_estimate = visible
            self.changed.emit()

    def set_custom_estimate(self, custom: PriceRange | None) -> None:
        """Replace the custom-estimate band drawn behind the price line."""
        self.custom_estimate = custom
        self.changed.emit()

    preserveScroll = Property(bool, lambda self: self.keep_scroll)
    # Typed for Python callers; QML still sees the runtime Property object.
    pointCount: int = Property(int, lambda self: len(self.prices), notify=changed)  # type: ignore[assignment]
    totalDays = Property(int, lambda self: self.total, notify=changed)
    period = Property(str, lambda self: (display_day(self.data.observations[0].day) + "  –  "
                                         + display_day(self.data.observations[-1].day))
                      if self.prices else "—", notify=changed)

    def x(self, offset: float) -> float:
        """Map a day offset onto the fixed ``0..1`` chart axis."""
        return offset / self.total

    @Slot(float, float, result="QVariantMap")
    def pick(self, fraction: float, tolerance: float) -> QmlMap:
        """Return the observation under the cursor, or an empty map."""
        i = nearest(self.offsets, fraction * self.total)
        if i is None:
            return {}
        x = self.x(self.offsets[i])
        if not 0 <= x <= 1 or abs(x - fraction) > tolerance:
            return {}
        row = self.data.observations[i]
        return {"x": x, "price": row.price,
                "label": f"{display_day(row.day)}  ·  {price(row.price, self.lang)}",
                "value": price(row.price, self.lang),
                "source": self.words["chart_source_" + row.source]}

    @Slot(float, float, result="QVariantMap")
    def band_hover(self, value: float, tolerance: float) -> QmlMap:
        """Describe the estimate band edge nearest to ``value``, if any."""
        hits: list[BandHit] = []
        if self.show_default_estimate and self.data.estimate:
            self._band_hits(hits, self.data.estimate, "estimate", value, tolerance)
        if self.custom_estimate:
            self._band_hits(hits, self.custom_estimate, "custom", value, tolerance)
        if not hits:
            return {}
        _, _, key, edge, amount = min(hits)
        text = price(amount, self.lang)
        return {"price": amount, "value": text,
                "label": self.words[f"chart_{key}_{edge}"].format(price=text),
                "band": key, "edge": edge}

    @staticmethod
    def _band_hits(
        hits: list[BandHit], band: PriceRange, key: str, value: float, tolerance: float,
    ) -> None:
        """Collect band edges close to ``value``; the default band wins ties."""
        priority = 0 if key == "estimate" else 1
        for edge, amount in (("bottom", band[0]), ("top", band[1])):
            distance = abs(value - amount)
            if distance <= tolerance:
                hits.append((distance, priority, key, edge, amount))

    @Slot(int, result="QVariantMap")
    def frame(self, pixels: int) -> QmlMap:
        """Build the complete chart frame for a viewport of ``pixels`` width."""
        pixels = max(1, pixels)
        # The whole history is drawn even when stats_start only limits the
        # observed range, so the vertical scale must cover every price too.
        values = list(self.prices)
        estimate = self.data.estimate if self.show_default_estimate else None
        custom = self.custom_estimate
        if estimate:
            values.extend(estimate)
        if custom:
            values.extend(custom)
        if not values:
            return {}
        # The annotations keep the arithmetic readable for mypy; the runtime
        # values stay the same ints/floats the formatter and QML expect.
        low: float = min(values)
        high: float = max(values)
        pad: float = max(2, (high - low) * .14)
        low, high = max(0, low - pad), high + pad
        yt = step((high - low) / 5)
        dates = range(0, self.total)
        levels: list[list[object]] = []

        def level(value: float, key: str, amount: float) -> None:
            levels.append([value, key, self.words["chart_" + key].format(price=price(amount, self.lang))])

        if self.observed:
            level(self.observed[0], "min", self.observed[0])
            level(self.observed[1], "max", self.observed[1])
        if self.typical is not None:
            level(self.typical, "typical", self.typical)
        if estimate:
            center = sum(estimate) / 2
            level(center, "estimate", center)
        if custom:
            center = sum(custom) / 2
            level(center, "custom", center)
        runs = sample_runs(self.offsets, self.prices, 0, self.total, pixels)
        stats_line: dict[str, object] = {}
        if self.stats_start:
            try:
                stats_day = date.fromisoformat(self.stats_start)
            except ValueError:
                stats_day = None
            if stats_day is not None:
                x = self.x(stats_day.toordinal() - self.origin + .5)
                if 0 <= x <= 1:
                    stats_line = {
                        "x": x,
                        "label": self.words["chart_stats_start"].format(
                            day=display_day(self.stats_start)),
                    }
        return {"low": low, "high": high, "band": list(estimate or ()),
                "customBand": list(custom or ()), "levels": levels,
                "yTicks": list(range(ceil(low / yt) * yt, floor(high / yt) * yt + 1, yt)),
                "xTicks": [[self.x(d + .5), short_day(date.fromordinal(self.origin + d).isoformat())] for d in dates]
                if self.prices else [],
                "runs": [[[self.x(self.offsets[i]), self.prices[i]] for i in run] for run in runs],
                "statsLine": stats_line,
                "markers": self.total / pixels <= .22}
