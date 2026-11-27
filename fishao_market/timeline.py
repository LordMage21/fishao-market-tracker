"""Calendar-axis navigation and bounded sampling for the desktop chart."""

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from math import floor
from typing import Sequence


@dataclass
class Viewport:
    total: int
    start: float = 0
    span: float | None = None

    def __post_init__(self):
        if self.total < 1:
            raise ValueError("A timeline needs at least one day.")
        self.set(self.start, self.total if self.span is None else self.span)

    @property
    def end(self) -> float:
        return self.start + self.span

    @property
    def thumb(self) -> tuple[float, float]:
        return self.start / self.total, self.end / self.total

    def set(self, start: float, span: float) -> bool:
        span = min(max(1, span), self.total)
        start = min(max(start, 0), self.total - span)
        changed = (start, span) != (self.start, self.span)
        self.start, self.span = start, span
        return changed

    def scroll(self, count: float, units: str = "units") -> bool:
        distance = self.span * 0.9 if units == "pages" else max(0.25, self.span * 0.10)
        return self.set(self.start + distance * count, self.span)

    def zoom(self, factor: float, anchor: float) -> bool:
        span = min(max(1, self.span * factor), self.total)
        anchor = min(1, max(0, anchor))
        return self.set(self.start + (self.span - span) * anchor, span)


def nearest(offsets: Sequence[float], x: float) -> int | None:
    if not offsets:
        return None
    index = bisect_left(offsets, x)
    if index == 0 or index == len(offsets):
        return min(index, len(offsets) - 1)
    return index - 1 if x - offsets[index - 1] <= offsets[index] - x else index


def sample_runs(
    offsets: Sequence[float], prices: Sequence[int], start: float, end: float, width: int,
) -> list[list[int]]:
    """Keep each pixel bucket's first, low, high and last, without bridging missing days.

    At close zoom one neighboring observation from either edge is included so a
    continuous line can be clipped precisely where it leaves the viewport.
    """
    if not offsets or width < 1 or end <= start:
        return []
    first, last = bisect_left(offsets, start), bisect_right(offsets, end)
    runs: list[list[int]] = []
    joined = False

    def add(indices: list[int], previous: int) -> None:
        nonlocal joined
        if not indices:
            return
        if joined and previous >= 0 and offsets[indices[0]] - offsets[previous] == 1:
            runs[-1].extend(indices)
        else:
            runs.append(indices)
        joined = True

    if end - start <= width:
        for i in range(max(0, first - 1), min(len(offsets), last + 1)):
            add([i], i - 1)
        return runs

    # In dense views group only the visible days by horizontal pixel. If there
    # is a gap inside a bucket, use symbols and break the line across that gap.
    scale = width / (end - start)
    index = first
    while index < last:
        begin = low = high = index
        column = min(width - 1, floor((offsets[index] - start) * scale))
        gap = False
        index += 1
        while index < last and min(width - 1, floor((offsets[index] - start) * scale)) == column:
            if prices[index] < prices[low]:
                low = index
            if prices[index] > prices[high]:
                high = index
            gap |= offsets[index] - offsets[index - 1] > 1
            index += 1
        keep = sorted({begin, low, high, index - 1})
        if gap:
            add([keep[0]], begin - 1)
            runs.extend([i] for i in keep[1:])
        else:
            add(keep, begin - 1)
    return runs
