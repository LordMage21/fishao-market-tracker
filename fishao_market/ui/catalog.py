"""A virtual list with stable fish IDs. Delegates exist only for rows on screen."""

from __future__ import annotations

from typing import ClassVar, TypeAlias, cast

from PySide6.QtCore import (
    QAbstractListModel, QByteArray, QModelIndex, QObject, QPersistentModelIndex, Property, Qt,
    Signal, Slot,
)

from ..estimate import (
    BUILTIN_EXCEPTIONS, default_config, effective_exception, estimate, shiny_estimate,
    spot_parent_map,
)
from ..store import DEFAULT_SALE_HIGH_THRESHOLD, Fish, normalize
from ..types import (
    EstimateConfig, ExceptionMap, ExceptionRule, FishBaits, FishCollections, FishFactors,
    FishLocations, FishMeta, FishSpots, Language, LocationCatalog, PriceRange, SpotCatalog,
)
from .strings import EXTRA, percent, price, sale_score_text, sale_score_tone

# Values the table can sort by. ``None`` means "no value" and always sorts last.
SortValue: TypeAlias = int | float | str | PriceRange


class Catalog(QAbstractListModel):
    """Sorted, filtered and localized view of the fish catalog."""

    countsChanged = Signal()
    sortChanged = Signal()
    filtersChanged = Signal()
    # Preserve the top fish and its pixel offset when a refresh reorders a sorted list.
    reordering = Signal()
    reordered = Signal()
    _roles: ClassVar[dict[int, str]] = {
        int(Qt.ItemDataRole.UserRole) + i: name for i, name in enumerate(
            ("fishId", "fishName", "otherName", "observedText", "typicalText", "estimateText",
             "customText", "days", "latest", "todayText", "changeText", "todayTone", "changeTone",
             "rarity", "saleText", "saleHint", "saleTone", "exceptionState", "exceptionHint"), 1
        )
    }

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.rows: dict[int, Fish] = {}
        self.keys: dict[int, tuple[str, str, str]] = {}
        self.visible: list[int] = []
        self.positions: dict[int, int] = {}
        self.meta: FishMeta = {}
        self.factors: FishFactors = {}
        self.baits: FishBaits = {}
        self.fish_locations: FishLocations = {}
        self.location_catalog: LocationCatalog = {}
        self.location_spots: SpotCatalog = {}
        self.spot_parents: dict[int, int] = {}
        self.fish_spots: FishSpots = {}
        self.fish_collections: FishCollections = {}
        self.custom_values: dict[int, PriceRange] = {}
        self.exceptions: ExceptionMap = {}
        self.system_exceptions: ExceptionMap = BUILTIN_EXCEPTIONS
        self.exception_hints: dict[int, str] = {}
        self.custom_config: EstimateConfig = default_config()
        self.lang: Language = "cs"
        self.query: str = ""
        self.location_filters: tuple[int, ...] = ()
        self.bait_filters: tuple[str, ...] = ()
        self.rarity_filters: tuple[int, ...] = ()
        self.collection_filters: tuple[str, ...] = ()
        self.key: str = "name"
        self.desc: bool = False
        self.variant: int = 0
        self.sale_high_threshold: int = DEFAULT_SALE_HIGH_THRESHOLD

    def roleNames(self) -> dict[int, QByteArray]:
        """Expose the stable role names that the QML delegates reference."""
        return {role: QByteArray(name.encode("ascii")) for role, name in self._roles.items()}

    def rowCount(self, parent: QModelIndex | QPersistentModelIndex = QModelIndex()) -> int:
        """Rows are flat, so a valid parent never has children of its own."""
        return 0 if parent.isValid() else len(self.visible)

    def data(
        self, index: QModelIndex | QPersistentModelIndex, role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object | None:
        """Return one formatted cell; Qt's model boundary is intentionally untyped."""
        if not index.isValid() or not 0 <= index.row() < len(self.visible):
            return None
        row = self.rows[self.visible[index.row()]]
        name = self._roles.get(role)
        if name == "fishName" or role == Qt.ItemDataRole.DisplayRole:
            return row.name_cs if self.lang == "cs" else row.name_en
        if name == "otherName":
            return row.name_en if self.lang == "cs" else row.name_cs
        if name == "fishId":
            return row.id
        if name == "rarity":
            meta = self.meta.get(row.id)
            return meta[0] if meta else 0
        if name == "days":
            return row.days
        if name == "latest":
            return row.latest or "—"
        if name == "customText":
            custom = self.custom_values.get(row.id)
            return price(custom, self.lang) if custom else "—"
        if name == "todayText":
            if row.today is None:
                return "—"
            tone = self._tone(row.today, row.previous)
            arrow = "▲ " if tone == "up" else "▼ " if tone == "down" else ""
            return arrow + price(row.today, self.lang)
        if name == "changeText":
            return percent(row.change, self.lang) if row.change is not None else "—"
        custom = self.custom_values.get(row.id)
        if name == "saleText":
            return sale_score_text(row, row.today, self.lang, custom)
        if name == "saleHint":
            return EXTRA["sale_hint"][self.lang == "en"].format(
                offer=price(row.today, self.lang),
                low=price(row.sale_floor_for(custom), self.lang),
                high=price(row.sale_target_for(custom), self.lang),
                observed=price(row.sale_observed_high, self.lang),
                custom=price(custom[1] if custom else None, self.lang),
            )
        if name == "saleTone":
            return sale_score_tone(
                row, row.today, threshold=float(self.sale_high_threshold), estimate=custom,
            )
        if name == "todayTone":
            return self._tone(row.today, row.previous)
        if name == "changeTone":
            return self._tone(round(row.change, 1) if row.change is not None else None, 0)
        if name == "exceptionState":
            builtin = row.id in self.system_exceptions
            user = row.id in self.exceptions
            if builtin and user:
                return "builtin_fixed"
            if user:
                return "fixed"
            return "builtin" if builtin else ""
        if name == "exceptionHint":
            return self.exception_hints.get(row.id, "")
        if name in ("observedText", "typicalText", "estimateText"):
            return price(getattr(row, name.removesuffix("Text")), self.lang)
        return None

    @staticmethod
    def _tone(value: int | float | None, reference: int | float | None) -> str:
        """Return up/down/empty for a value compared with its reference."""
        if value is None or reference is None:
            return ""
        return "up" if value > reference else "down" if value < reference else ""

    count = Property(int, lambda self: len(self.visible), notify=countsChanged)
    total = Property(int, lambda self: len(self.rows), notify=countsChanged)
    sortKey = Property(str, lambda self: self.key, notify=sortChanged)
    descending = Property(bool, lambda self: self.desc, notify=sortChanged)
    locationFilters = Property(
        "QVariantList",  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
        lambda self: [str(location_id) for location_id in self.location_filters],
        notify=filtersChanged,
    )
    baitFilters = Property(
        "QVariantList",  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
        lambda self: list(self.bait_filters),
        notify=filtersChanged,
    )
    rarityFilters = Property(
        "QVariantList",  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
        lambda self: [str(rating) for rating in self.rarity_filters],
        notify=filtersChanged,
    )
    collectionFilters = Property(
        "QVariantList",  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
        lambda self: list(self.collection_filters),
        notify=filtersChanged,
    )
    activeFilterCount = Property(
        int,
        lambda self: (
            len(self.location_filters)
            + len(self.bait_filters)
            + len(self.rarity_filters)
            + len(self.collection_filters)
        ),
        notify=filtersChanged,
    )
    activeFilterGroupCount = Property(
        int,
        lambda self: sum(
            bool(group)
            for group in (
                self.location_filters,
                self.bait_filters,
                self.rarity_filters,
                self.collection_filters,
            )
        ),
        notify=filtersChanged,
    )

    @Slot(int, result=int)
    def idAt(self, index: int) -> int:
        """Stable fish ID at a visible row, or ``-1``."""
        return self.visible[index] if 0 <= index < len(self.visible) else -1

    @Slot(int, result=int)
    def indexOf(self, fish: int) -> int:
        """Visible row of a fish, or ``-1`` when it is filtered out."""
        return self.positions.get(fish, -1)

    @Slot(str)
    def filter(self, text: str) -> None:
        """Filter by a normalized Czech/English name or a ``#ID`` query."""
        query = normalize(text).strip().lstrip("#")
        if query != self.query:
            self.query = query
            self._update(set(), preserve=False)

    @Slot("QVariantList")
    def setLocationFilters(self, keys: list[str]) -> None:
        """Filter rows to fish occurring in at least one selected catalog location."""
        parsed: list[int] = []
        seen: set[int] = set()
        for raw in keys:
            try:
                location_id = int(str(raw).strip())
            except ValueError:
                continue
            if location_id not in seen:
                seen.add(location_id)
                parsed.append(location_id)
        updated = tuple(parsed)
        if updated != self.location_filters:
            self.location_filters = updated
            self._update(set(), preserve=False)
            self.filtersChanged.emit()

    @Slot("QVariantList")
    def setBaitFilters(self, keys: list[str]) -> None:
        """Filter rows to fish catching at least one selected catalog bait."""
        parsed: list[str] = []
        seen: set[str] = set()
        for raw in keys:
            key = str(raw).strip()
            if key and key not in seen:
                seen.add(key)
                parsed.append(key)
        updated = tuple(parsed)
        if updated != self.bait_filters:
            self.bait_filters = updated
            self._update(set(), preserve=False)
            self.filtersChanged.emit()

    @Slot(str)
    def toggleLocationFilter(self, key: str) -> None:
        """Toggle a single location ID in the active catalog filter."""
        try:
            target = int(str(key).strip())
        except ValueError:
            return
        if target in self.location_filters:
            updated = tuple(loc for loc in self.location_filters if loc != target)
        else:
            updated = (*self.location_filters, target)
        self.location_filters = updated
        self._update(set(), preserve=False)
        self.filtersChanged.emit()

    @Slot(str)
    def toggleBaitFilter(self, key: str) -> None:
        """Toggle a single bait key in the active catalog filter."""
        target = str(key).strip()
        if not target:
            return
        if target in self.bait_filters:
            updated = tuple(bait for bait in self.bait_filters if bait != target)
        else:
            updated = (*self.bait_filters, target)
        self.bait_filters = updated
        self._update(set(), preserve=False)
        self.filtersChanged.emit()

    @Slot()
    def clearLocationFilters(self) -> None:
        """Clear all active location filters."""
        if not self.location_filters:
            return
        self.location_filters = ()
        self._update(set(), preserve=False)
        self.filtersChanged.emit()

    @Slot()
    def clearBaitFilters(self) -> None:
        """Clear all active bait filters."""
        if not self.bait_filters:
            return
        self.bait_filters = ()
        self._update(set(), preserve=False)
        self.filtersChanged.emit()

    @Slot(str)
    def removeLocationFilter(self, key: str) -> None:
        """Remove a single location ID from the active catalog filter."""
        try:
            target = int(str(key).strip())
        except ValueError:
            return
        updated = tuple(loc for loc in self.location_filters if loc != target)
        if updated != self.location_filters:
            self.location_filters = updated
            self._update(set(), preserve=False)
            self.filtersChanged.emit()

    @Slot(str)
    def removeBaitFilter(self, key: str) -> None:
        """Remove a single bait key from the active catalog filter."""
        target = str(key).strip()
        updated = tuple(bait for bait in self.bait_filters if bait != target)
        if updated != self.bait_filters:
            self.bait_filters = updated
            self._update(set(), preserve=False)
            self.filtersChanged.emit()

    @Slot(str)
    def toggleRarityFilter(self, key: str) -> None:
        """Toggle a single rarity star tier (1-5) in the active catalog filter."""
        try:
            target = int(str(key).strip())
        except ValueError:
            return
        if not 1 <= target <= 5:
            return
        if target in self.rarity_filters:
            updated = tuple(rating for rating in self.rarity_filters if rating != target)
        else:
            updated = (*self.rarity_filters, target)
        self.rarity_filters = updated
        self._update(set(), preserve=False)
        self.filtersChanged.emit()

    @Slot()
    def clearRarityFilters(self) -> None:
        """Clear all active rarity filters."""
        if not self.rarity_filters:
            return
        self.rarity_filters = ()
        self._update(set(), preserve=False)
        self.filtersChanged.emit()

    @Slot("QVariantList")
    def setCollectionFilters(self, keys: list[str]) -> None:
        """Filter rows to fish belonging to at least one selected collection."""
        parsed: list[str] = []
        seen: set[str] = set()
        for raw in keys:
            key = str(raw).strip()
            if key and key not in seen:
                seen.add(key)
                parsed.append(key)
        updated = tuple(parsed)
        if updated != self.collection_filters:
            self.collection_filters = updated
            self._update(set(), preserve=False)
            self.filtersChanged.emit()

    @Slot(str)
    def toggleCollectionFilter(self, key: str) -> None:
        """Toggle a single collection ID in the active catalog filter."""
        target = str(key).strip()
        if not target:
            return
        if target in self.collection_filters:
            updated = tuple(cid for cid in self.collection_filters if cid != target)
        else:
            updated = (*self.collection_filters, target)
        self.collection_filters = updated
        self._update(set(), preserve=False)
        self.filtersChanged.emit()

    @Slot()
    def clearCollectionFilters(self) -> None:
        """Clear all active collection filters."""
        if not self.collection_filters:
            return
        self.collection_filters = ()
        self._update(set(), preserve=False)
        self.filtersChanged.emit()

    @Slot()
    def clearFilters(self) -> None:
        """Clear all catalog filters while keeping the search text."""
        if (
            not self.location_filters
            and not self.bait_filters
            and not self.rarity_filters
            and not self.collection_filters
        ):
            return
        self.location_filters = ()
        self.bait_filters = ()
        self.rarity_filters = ()
        self.collection_filters = ()
        self._update(set(), preserve=False)
        self.filtersChanged.emit()

    @Slot(str)
    def sortBy(self, key: str) -> None:
        """Toggle the sort direction of a supported column."""
        if key not in ("name", "typical", "observed", "estimate", "custom", "days", "latest",
                       "today", "change", "rarity", "sale"):
            return
        self.desc = not self.desc if self.key == key else key != "name"
        self.key = key
        # Sorting starts at the top instead of anchoring to a fish from the old order.
        self._update(set(), preserve=False)
        self.sortChanged.emit()

    def set_meta(self, meta: FishMeta) -> None:
        """Replace rarity metadata and refresh the affected columns."""
        self.meta = dict(meta)
        self._compute_custom()
        if self.key in ("custom", "rarity"):
            before = list(self.visible)
            self._update(set(), preserve=True)
            if self.visible == before and self.visible:
                self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])
        elif self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def set_custom(self, config: EstimateConfig) -> None:
        """Replace the custom estimate configuration."""
        self.custom_config = config
        self._compute_custom()
        if self.key == "custom":
            before = list(self.visible)
            self._update(set(), preserve=True)
            if self.visible == before and self.visible:
                self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])
        elif self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def set_factors(self, factors: FishFactors) -> None:
        """Replace within-rarity factors used by the custom estimate."""
        self.factors = dict(factors)
        self._compute_custom()
        if self.key == "custom":
            before = list(self.visible)
            self._update(set(), preserve=True)
            if self.visible == before and self.visible:
                self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])
        elif self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def set_baits(self, baits: FishBaits) -> None:
        """Replace the baits known per fish."""
        self.baits = dict(baits)
        self._compute_custom()
        if self.bait_filters:
            before = list(self.visible)
            self._update(set(), preserve=True)
            if self.visible == before and self.visible:
                self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])
        elif self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def set_locations(self, locations: FishLocations, catalog: LocationCatalog) -> None:
        """Replace locations per fish and their names/levels."""
        self.fish_locations = dict(locations)
        self.location_catalog = dict(catalog)
        self._compute_custom()
        if self.location_filters:
            before = list(self.visible)
            self._update(set(), preserve=True)
            if self.visible == before and self.visible:
                self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])
        elif self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def set_spots(self, spots: SpotCatalog, fish_spots: FishSpots) -> None:
        """Replace sub-location definitions and per-fish spot memberships."""
        self.location_spots = dict(spots)
        self.spot_parents = spot_parent_map(self.location_spots)
        self.fish_spots = dict(fish_spots)
        self._compute_custom()
        if self.location_filters:
            before = list(self.visible)
            self._update(set(), preserve=True)
            if self.visible == before and self.visible:
                self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])
        elif self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def set_collections(self, fish_collections: FishCollections) -> None:
        """Replace per-fish species collection memberships."""
        self.fish_collections = dict(fish_collections)
        if self.collection_filters:
            self._update(set(), preserve=True)

    def set_exception_hints(self, hints: dict[int, str]) -> None:
        """Replace localized tooltip summaries shown on exception badges."""
        self.exception_hints = dict(hints)
        if self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def set_exceptions(self, exceptions: ExceptionMap | None) -> None:
        """Replace the user estimate exceptions that override the custom estimate."""
        self.exceptions = dict(exceptions) if exceptions is not None else {}
        self._compute_custom()
        if self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def set_system_exceptions(self, exceptions: ExceptionMap) -> None:
        """Replace the effective system (bundled or server-synced) exceptions."""
        self.system_exceptions = exceptions
        self._compute_custom()
        if self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def set_sale_high_threshold(self, threshold: int) -> None:
        """Update the green sale-value highlight threshold without reordering rows."""
        if threshold == self.sale_high_threshold:
            return
        self.sale_high_threshold = threshold
        if self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def _compute_custom(self) -> None:
        """Recompute the custom estimate column, user exceptions included."""
        values: dict[int, PriceRange] = {}
        for fish_id in self.rows:
            meta = self.meta.get(fish_id)
            if meta is None:
                continue
            factor = self.factors.get(fish_id, 1.0)
            baits = self.baits.get(fish_id, ())
            locations = self._location_levels(fish_id)
            values[fish_id] = (
                shiny_estimate(meta[0], meta[1], self.custom_config, factor, baits,
                               locations=locations, spot_parents=self.spot_parents)
                if self.variant
                else estimate(meta[0], meta[1], self.custom_config, factor, baits,
                              locations=locations, spot_parents=self.spot_parents)
            )
        # Exceptions are rare: apply them after the normal table is built.
        for fish_id in set(self.exceptions) | set(self.system_exceptions):
            meta = self.meta.get(fish_id)
            if fish_id not in values or meta is None:
                continue
            factor = self.factors.get(fish_id, 1.0)
            baits = self.baits.get(fish_id, ())
            exception = effective_exception(
                fish_id, self.exceptions, self.system_exceptions)
            locations = self._location_levels(fish_id, exception)
            values[fish_id] = (
                shiny_estimate(meta[0], meta[1], self.custom_config, factor, baits, exception,
                               locations, self.spot_parents)
                if self.variant
                else estimate(meta[0], meta[1], self.custom_config, factor, baits, exception,
                              locations, self.spot_parents)
            )
        self.custom_values = values

    def _location_levels(
        self, fish_id: int, exception: ExceptionRule | None = None,
    ) -> dict[int, int]:
        ids = self.fish_locations.get(fish_id, ())
        if exception is not None and "locations" in exception:
            ids = exception["locations"]
        levels: dict[int, int] = {}
        for location in ids:
            if location in self.location_catalog:
                levels[location] = self.location_catalog[location][1]
            else:
                parent_id = self.spot_parents.get(location)
                if parent_id is not None and parent_id in self.location_catalog:
                    levels[location] = self.location_catalog[parent_id][1]
        return levels

    def replace(self, rows: list[Fish], lang: Language, variant: int | None = None) -> None:
        """Replace all rows, keeping the current sort and filter applied."""
        if variant is not None:
            self.variant = variant
        new = {row.id: row for row in rows}
        changed = {k for k, row in new.items() if self.rows.get(k) != row or lang != self.lang}
        for k in new.keys() - self.keys.keys() | changed:
            row = new[k]
            self.keys[k] = normalize(row.name_cs), normalize(row.name_en), str(k)
        for k in self.rows.keys() - new.keys():
            self.keys.pop(k, None)
        old_count = len(self.rows)
        self.rows, self.lang = new, lang
        self._compute_custom()
        self._update(changed, preserve=True)
        if old_count != len(new):
            self.countsChanged.emit()

    def _update(self, changed: set[int], *, preserve: bool) -> None:
        """Rebuild the visible order and notify delegates about changed rows."""
        q = self.query
        loc_filter = set(self.location_filters)
        bait_filter = set(self.bait_filters)
        rarity_filter = set(self.rarity_filters)
        collection_filter = set(self.collection_filters)
        ids: list[int] = []
        for k, (cs, en, number) in self.keys.items():
            if not (q in cs or q in en or q == number):
                continue
            # Filter strictly by real catalog data (never estimate exceptions).
            if loc_filter:
                parent_ids = set(self.fish_locations.get(k, ()))
                spot_ids = set(self.fish_spots.get(k, ()))
                # A parent location ID also matches fish assigned only via its
                # sub-locations (e.g. tournament fish caught in Palm Island zones).
                spot_parent_ids = {
                    self.spot_parents[sid] for sid in spot_ids if sid in self.spot_parents
                }
                if not loc_filter.intersection(parent_ids | spot_ids | spot_parent_ids):
                    continue
            if bait_filter and not bait_filter.intersection(self.baits.get(k, ())):
                continue
            if rarity_filter:
                meta = self.meta.get(k)
                if (meta[0] if meta else 0) not in rarity_filter:
                    continue
            if collection_filter and not collection_filter.intersection(
                self.fish_collections.get(k, ())
            ):
                continue
            ids.append(k)
        ids.sort(key=lambda k: (self.keys[k][self.lang == "en"], k), reverse=self.desc and self.key == "name")
        if self.key != "name":
            present: list[int] = []
            absent: list[int] = []
            for k in ids:
                (absent if self._sort_value(k) is None else present).append(k)

            def sort_value(fish_id: int) -> SortValue:
                # ``present`` only holds IDs whose sort value is not None.
                return cast(SortValue, self._sort_value(fish_id))

            ids = sorted(present, key=sort_value, reverse=self.desc) + absent
        if ids != self.visible:
            if preserve:
                self.reordering.emit()
            self.beginResetModel()
            self.visible, self.positions = ids, {k: i for i, k in enumerate(ids)}
            self.endResetModel()
            self.countsChanged.emit()
            if preserve:
                self.reordered.emit()
        elif changed:
            indices = sorted(self.positions[k] for k in changed if k in self.positions)
            start: int | None = None
            previous: int | None = None
            for index in indices:
                if previous is not None and index != previous + 1:
                    if start is not None:
                        self.dataChanged.emit(self.index(start), self.index(previous), [])
                    start = None
                start = index if start is None else start
                previous = index
            if start is not None and previous is not None:
                self.dataChanged.emit(self.index(start), self.index(previous), [])

    def _sort_value(self, fish_id: int) -> SortValue | None:
        """Comparable value of the active sort column, or ``None`` if missing."""
        if self.key == "sale":
            row = self.rows[fish_id]
            return row.sale_score(row.today, self.custom_values.get(fish_id))
        if self.key == "rarity":
            meta = self.meta.get(fish_id)
            return meta[0] if meta else None
        if self.key == "custom":
            custom = self.custom_values.get(fish_id)
            return custom[0] if custom else None
        return getattr(self.rows[fish_id], self.key)
