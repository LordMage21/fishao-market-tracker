"""Chart geometry for the desktop UI: one fixed view of the full history."""

from datetime import date
from math import ceil, floor, log10

from PySide6.QtCore import QObject, Property, Signal, Slot

from ..store import FishHistory, price_stats
from ..timeline import nearest, sample_runs
from .strings import price, strings


def step(raw):
    if raw <= 1:
        return 1
    base = 10 ** floor(log10(raw))
    return next(round(base * n) for n in (1, 2, 5, 10) if base * n >= raw)


def display_day(day):
    return date.fromisoformat(day).strftime("%d-%m-%Y")


def short_day(day):
    return date.fromisoformat(day).strftime("%d-%m")


class History(QObject):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.lang = "cs"
        self.words = strings("cs")
        self.origin, self.total = 1, 1
        self.offsets, self.prices = (), ()
        self.data = FishHistory((), None)
        self.custom_estimate = None
        self.observed = self.typical = None
        self.load(FishHistory((), None))

    def language(self, lang):
        self.lang, self.words = lang, strings(lang)
        self.changed.emit()

    def load(self, data, *, custom=None):
        """Replace the series; the view is always the complete history."""
        self.data = data
        self.custom_estimate = custom
        days = [date.fromisoformat(row.day).toordinal() for row in data.observations]
        self.origin = days[0] if days else 1
        self.total = max(1, days[-1] - self.origin + 1) if days else 1
        self.offsets = tuple(day - self.origin + .5 for day in days)
        self.prices = tuple(row.price for row in data.observations)
        self.observed, self.typical = price_stats(self.prices)
        self.changed.emit()

    def set_custom_estimate(self, custom):
        self.custom_estimate = custom
        self.changed.emit()

    pointCount = Property(int, lambda self: len(self.prices), notify=changed)
    totalDays = Property(int, lambda self: self.total, notify=changed)
    period = Property(str, lambda self: (display_day(self.data.observations[0].day) + "  –  "
                                         + display_day(self.data.observations[-1].day))
                      if self.prices else "—", notify=changed)

    def x(self, offset):
        return offset / self.total

    @Slot(float, float, result="QVariantMap")
    def pick(self, fraction, tolerance):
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
    def band_hover(self, value, tolerance):
        hits = []
        if self.data.estimate:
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
    def _band_hits(hits, band, key, value, tolerance):
        priority = 0 if key == "estimate" else 1
        for edge, amount in (("bottom", band[0]), ("top", band[1])):
            distance = abs(value - amount)
            if distance <= tolerance:
                hits.append((distance, priority, key, edge, amount))

    @Slot(int, result="QVariantMap")
    def frame(self, pixels):
        pixels = max(1, pixels)
        values = list(self.observed or self.prices)
        estimate = self.data.estimate
        custom = self.custom_estimate
        if estimate:
            values.extend(estimate)
        if custom:
            values.extend(custom)
        if not values:
            return {}
        low, high = min(values), max(values)
        pad = max(2, (high - low) * .14)
        low, high = max(0, low - pad), high + pad
        yt = step((high - low) / 5)
        dates = range(0, self.total)
        levels = []
        def level(value, key, amount):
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
        return {"low": low, "high": high, "band": list(estimate or ()),
                "customBand": list(custom or ()), "levels": levels,
                "yTicks": list(range(ceil(low / yt) * yt, floor(high / yt) * yt + 1, yt)),
                "xTicks": [[self.x(d + .5), short_day(date.fromordinal(self.origin + d).isoformat())] for d in dates]
                if self.prices else [],
                "runs": [[[self.x(self.offsets[i]), self.prices[i]] for i in run] for run in runs],
                "markers": self.total / pixels <= .22}
