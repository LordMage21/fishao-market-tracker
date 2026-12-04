"""A virtual list with stable fish IDs. Delegates exist only for rows on screen."""

from PySide6.QtCore import QAbstractListModel, QModelIndex, Property, Qt, Signal, Slot

from ..estimate import (
    BUILTIN_EXCEPTIONS, default_config, effective_exception, estimate, shiny_estimate,
)
from ..store import normalize
from .strings import EXTRA, percent, price, sale_score_text, sale_score_tone


class Catalog(QAbstractListModel):
    countsChanged = Signal()
    sortChanged = Signal()
    # Preserve the top fish and its pixel offset when a refresh reorders a sorted list.
    reordering = Signal()
    reordered = Signal()
    _roles = {int(Qt.ItemDataRole.UserRole) + i: name for i, name in enumerate(
        ("fishId", "fishName", "otherName", "observedText", "typicalText", "estimateText",
         "customText", "days", "latest", "todayText", "changeText", "todayTone", "changeTone",
         "rarity", "saleText", "saleHint", "saleTone"), 1
    )}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows, self.keys, self.visible, self.positions = {}, {}, [], {}
        self.meta, self.factors, self.baits, self.custom_values = {}, {}, {}, {}
        self.exceptions = {}
        self.custom_config = default_config()
        self.lang, self.query, self.key, self.desc = "cs", "", "name", False
        self.variant = 0

    def roleNames(self):
        return {role: name.encode("ascii") for role, name in self._roles.items()}

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.visible)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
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
        if name == "saleText":
            return sale_score_text(row, row.today, self.lang)
        if name == "saleHint":
            return EXTRA["sale_hint"][self.lang == "en"].format(
                offer=price(row.today, self.lang), target=price(row.sale_target, self.lang),
                observed=price(row.sale_observed_high, self.lang),
                tracker=price(row.estimate[1] if row.estimate else None, self.lang),
            )
        if name == "saleTone":
            return sale_score_tone(row, row.today)
        if name == "todayTone":
            return self._tone(row.today, row.previous)
        if name == "changeTone":
            return self._tone(round(row.change, 1) if row.change is not None else None, 0)
        if name in ("observedText", "typicalText", "estimateText"):
            return price(getattr(row, name.removesuffix("Text")), self.lang)
        return None

    @staticmethod
    def _tone(value, reference):
        if value is None or reference is None:
            return ""
        return "up" if value > reference else "down" if value < reference else ""

    count = Property(int, lambda self: len(self.visible), notify=countsChanged)
    total = Property(int, lambda self: len(self.rows), notify=countsChanged)
    sortKey = Property(str, lambda self: self.key, notify=sortChanged)
    descending = Property(bool, lambda self: self.desc, notify=sortChanged)

    @Slot(int, result=int)
    def idAt(self, index):
        return self.visible[index] if 0 <= index < len(self.visible) else -1

    @Slot(int, result=int)
    def indexOf(self, fish):
        return self.positions.get(fish, -1)

    @Slot(str)
    def filter(self, text):
        query = normalize(text).strip().lstrip("#")
        if query != self.query:
            self.query = query
            self._update(set(), preserve=False)

    @Slot(str)
    def sortBy(self, key):
        if key not in ("name", "typical", "observed", "estimate", "custom", "days", "latest",
                       "today", "change", "rarity", "sale"):
            return
        self.desc = not self.desc if self.key == key else key != "name"
        self.key = key
        # Sorting starts at the top instead of anchoring to a fish from the old order.
        self._update(set(), preserve=False)
        self.sortChanged.emit()

    def set_meta(self, meta):
        self.meta = dict(meta)
        self._compute_custom()
        if self.key in ("custom", "rarity"):
            before = list(self.visible)
            self._update(set(), preserve=True)
            if self.visible == before and self.visible:
                self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])
        elif self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def set_custom(self, config):
        self.custom_config = config
        self._compute_custom()
        if self.key == "custom":
            before = list(self.visible)
            self._update(set(), preserve=True)
            if self.visible == before and self.visible:
                self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])
        elif self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def set_factors(self, factors):
        self.factors = dict(factors)
        self._compute_custom()
        if self.key == "custom":
            before = list(self.visible)
            self._update(set(), preserve=True)
            if self.visible == before and self.visible:
                self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])
        elif self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def set_baits(self, baits):
        self.baits = dict(baits)
        self._compute_custom()
        if self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def set_exceptions(self, exceptions):
        self.exceptions = dict(exceptions or {})
        self._compute_custom()
        if self.visible:
            self.dataChanged.emit(self.index(0), self.index(len(self.visible) - 1), [])

    def _compute_custom(self):
        values = {}
        for fish_id in self.rows:
            meta = self.meta.get(fish_id)
            if meta is None:
                continue
            factor = self.factors.get(fish_id, 1.0)
            baits = self.baits.get(fish_id, ())
            values[fish_id] = (
                shiny_estimate(meta[0], meta[1], self.custom_config, factor, baits)
                if self.variant
                else estimate(meta[0], meta[1], self.custom_config, factor, baits)
            )
        # Exceptions are rare: apply them after the normal table is built.
        for fish_id in set(self.exceptions) | set(BUILTIN_EXCEPTIONS):
            meta = self.meta.get(fish_id)
            if fish_id not in values or meta is None:
                continue
            factor = self.factors.get(fish_id, 1.0)
            baits = self.baits.get(fish_id, ())
            exception = effective_exception(fish_id, self.exceptions)
            values[fish_id] = (
                shiny_estimate(meta[0], meta[1], self.custom_config, factor, baits, exception)
                if self.variant
                else estimate(meta[0], meta[1], self.custom_config, factor, baits, exception)
            )
        self.custom_values = values

    def replace(self, rows, lang, variant=None):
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

    def _update(self, changed, *, preserve):
        q = self.query
        ids = [k for k, (cs, en, number) in self.keys.items() if q in cs or q in en or q == number]
        ids.sort(key=lambda k: (self.keys[k][self.lang == "en"], k), reverse=self.desc and self.key == "name")
        if self.key != "name":
            present, absent = [], []
            for k in ids:
                (absent if self._sort_value(k) is None else present).append(k)
            ids = sorted(present, key=self._sort_value, reverse=self.desc) + absent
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
            start = previous = None
            for index in indices:
                if previous is not None and index != previous + 1:
                    self.dataChanged.emit(self.index(start), self.index(previous), [])
                    start = None
                start = index if start is None else start
                previous = index
            if start is not None:
                self.dataChanged.emit(self.index(start), self.index(previous), [])

    def _sort_value(self, fish_id):
        if self.key == "sale":
            row = self.rows[fish_id]
            return row.sale_score(row.today)
        if self.key == "rarity":
            meta = self.meta.get(fish_id)
            return meta[0] if meta else None
        if self.key == "custom":
            custom = self.custom_values.get(fish_id)
            return custom[0] if custom else None
        return getattr(self.rows[fish_id], self.key)
