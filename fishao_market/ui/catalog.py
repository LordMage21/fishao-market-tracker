"""A virtual list with stable fish IDs. Delegates exist only for rows on screen."""

from PySide6.QtCore import QAbstractListModel, QModelIndex, Property, Qt, Signal, Slot

from ..store import normalize
from .strings import price


class Catalog(QAbstractListModel):
    countsChanged = Signal()
    sortChanged = Signal()
    # Preserve the top fish and its pixel offset when a refresh reorders a sorted list.
    reordering = Signal()
    reordered = Signal()
    _roles = {int(Qt.ItemDataRole.UserRole) + i: name for i, name in enumerate(
        ("fishId", "fishName", "otherName", "observedText", "typicalText", "estimateText", "days", "latest"), 1
    )}

    def __init__(self, parent=None):
        super().__init__(parent)
        self.rows, self.keys, self.visible, self.positions = {}, {}, [], {}
        self.lang, self.query, self.key, self.desc = "cs", "", "name", False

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
        if name == "days":
            return row.days
        if name == "latest":
            return row.latest or "—"
        if name in ("observedText", "typicalText", "estimateText"):
            return price(getattr(row, name.removesuffix("Text")), self.lang)
        return None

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
        if key not in ("name", "typical", "observed", "estimate", "days", "latest"):
            return
        self.desc = not self.desc if self.key == key else key != "name"
        self.key = key
        # Sorting starts at the top instead of anchoring to a fish from the old order.
        self._update(set(), preserve=False)
        self.sortChanged.emit()

    def replace(self, rows, lang):
        new = {row.id: row for row in rows}
        changed = {k for k, row in new.items() if self.rows.get(k) != row or lang != self.lang}
        for k in new.keys() - self.keys.keys() | changed:
            row = new[k]
            self.keys[k] = normalize(row.name_cs), normalize(row.name_en), str(k)
        for k in self.rows.keys() - new.keys():
            self.keys.pop(k, None)
        old_count = len(self.rows)
        self.rows, self.lang = new, lang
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
                (absent if getattr(self.rows[k], self.key) is None else present).append(k)
            ids = sorted(present, key=lambda k: getattr(self.rows[k], self.key), reverse=self.desc) + absent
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
