from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from math import ceil
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QObject, Property, QTimer, Qt, QUrl, Signal, Slot

from ..estimate import (
    default_config, estimate, load_baits, load_factors, load_meta, normalize_config, shiny_estimate,
)
from ..shop.service import ShopHudService
from ..store import MAX_PRICE, FishHistory, market_day
from . import jobs
from .catalog import Catalog
from .history import History
from .strings import bait_label, percent, price, strings


class Market(QObject):
    stateChanged = Signal()
    languageChanged = Signal()
    selectionChanged = Signal()
    detailChanged = Signal()
    detailClosed = Signal()
    customChanged = Signal()
    cooldownChanged = Signal()
    _delivered = Signal(object)

    def __init__(self, path, classic):
        super().__init__()
        self.path, self.classic = path, classic
        self._list, self._history = Catalog(self), History(self)
        self._shop_hud = ShopHudService(self, data_dir=Path(path).parent)
        try:
            self._meta = load_meta()
        except Exception:
            self._meta = {}
        try:
            self._factors = load_factors()
        except Exception:
            self._factors = {}
        try:
            self._baits = load_baits()
        except Exception:
            self._baits = {}
        self._list.set_meta(self._meta)
        self._list.set_factors(self._factors)
        self._list.set_baits(self._baits)
        self._custom = default_config()
        self._rows = [], []
        self._lang, self._words = "cs", strings("cs")
        self._busy, self._ready, self._error = "startup", False, False
        self._messages, self._dates = [], ("", "")
        self._selected = self._detail = -1
        self._variant = self._detail_variant = 0
        self._loading, self._ticket = False, 0
        # A slow network request never sits ahead of opening another fish.
        self._writer = ThreadPoolExecutor(1, thread_name_prefix="market-update")
        self._reader = ThreadPoolExecutor(1, thread_name_prefix="market-detail")
        self._pending_read = None
        self._closed = False
        self._cooldown_until = {"wiki": 0.0, "tracker": 0.0}
        self._cooldown_seen = (0, 0)
        self._cooldown_timer = QTimer(self)
        self._cooldown_timer.setInterval(250)
        self._cooldown_timer.timeout.connect(self._tick_cooldowns)
        self._delivered.connect(self._receive, Qt.ConnectionType.QueuedConnection)

    catalog = Property(QObject, lambda self: self._list, constant=True)
    history = Property(QObject, lambda self: self._history, constant=True)
    shopHud = Property(QObject, lambda self: self._shop_hud, constant=True)
    words = Property("QVariantMap", lambda self: self._words, notify=languageChanged)
    language = Property(str, lambda self: self._lang, notify=languageChanged)
    ready = Property(bool, lambda self: self._ready, notify=stateChanged)
    busy = Property(bool, lambda self: bool(self._busy), notify=stateChanged)
    failed = Property(bool, lambda self: self._error, notify=stateChanged)
    selectedId = Property(int, lambda self: self._selected, notify=selectionChanged)
    variant = Property(int, lambda self: self._variant, notify=selectionChanged)
    detailId = Property(int, lambda self: self._detail, notify=detailChanged)
    detailVariant = Property(int, lambda self: self._detail_variant, notify=detailChanged)
    historyLoading = Property(bool, lambda self: self._loading, notify=detailChanged)
    fishName = Property(str, lambda self: self._name(False), notify=detailChanged)
    otherName = Property(str, lambda self: self._name(True), notify=detailChanged)
    detailRating = Property(int, lambda self: self._detail_rating(), notify=detailChanged)
    detailFactor = Property(float, lambda self: self._detail_factor(), notify=detailChanged)
    detailRarityNote = Property(str, lambda self: self._detail_rarity_note(), notify=detailChanged)
    detailBaits = Property(str, lambda self: self._detail_baits(), notify=detailChanged)
    detailStats = Property("QVariantMap", lambda self: self._detail_stats(), notify=detailChanged)
    customConfig = Property("QVariantMap", lambda self: self._custom, notify=customChanged)
    customDefaults = Property("QVariantMap", lambda self: default_config(), constant=True)
    customModified = Property(
        bool, lambda self: self._custom != normalize_config(default_config()),
        notify=customChanged,
    )
    wikiCooldown = Property(int, lambda self: self._remaining("wiki"), notify=cooldownChanged)
    trackerCooldown = Property(int, lambda self: self._remaining("tracker"), notify=cooldownChanged)

    def _name(self, alternate):
        row = self._list.rows.get(self._detail)
        if not row:
            return ""
        return row.name_en if (self._lang == "en") != alternate else row.name_cs

    def _detail_rating(self):
        meta = self._meta.get(self._detail)
        return meta[0] if meta else 0

    def _detail_factor(self):
        return self._factors.get(self._detail, 1.0)

    def _detail_rarity_note(self):
        factor = self._detail_factor()
        if factor >= 1:
            return self._words["rarity_common_note"]
        number = f"{1 / factor:g}"
        if self._lang == "cs":
            number = number.replace(".", ",")
        return self._words["rarity_extra_note"].format(multiplier=number)

    def _detail_baits(self):
        baits = self._baits.get(self._detail, ())
        if not baits:
            return "—"
        return ", ".join(bait_label(key, self._lang) for key in baits)

    @staticmethod
    def _tone(value, reference):
        if value is None or reference is None:
            return ""
        return "up" if value > reference else "down" if value < reference else ""

    def _detail_stats(self):
        row = None
        if self._detail >= 0:
            row = next((item for item in self._rows[self._detail_variant]
                        if item.id == self._detail), None)
        change = row.change if row else None
        return {
            "todayText": price(row.today if row else None, self._lang),
            "todayTone": self._tone(row.today, row.previous) if row else "",
            "changeText": percent(change, self._lang),
            "changeTone": self._tone(round(change, 1) if change is not None else None, 0),
            "typicalText": price(row.typical if row else None, self._lang),
            "days": row.days if row else 0,
        }

    @Property(str, notify=stateChanged)
    def sourceLine(self):
        wiki, tracker = (value or self._words["absent"] for value in self._dates)
        return self._words["source_line"].format(wiki=wiki, tracker=tracker)

    @Property(str, notify=stateChanged)
    def status(self):
        if self._busy:
            key = {"startup": "startup", "wiki": "wiki_busy", "tracker": "tracker_busy",
                   "sync_catalog": "sync_busy"}.get(self._busy, "work_busy")
            return self._words[key]
        return " ".join(self._words[key].format(**values) + (": " + values["reason"] if "reason" in values else "")
                        for key, values in self._messages) or self._words["ready"]

    @Slot()
    def start(self):
        self._submit(self._writer, ("job", "startup"), jobs.prepare, self.path, self.classic)

    def _submit(self, executor, tag, fn, *args):
        def work():
            try:
                packet = tag, fn(*args), None
            except Exception as exc:
                packet = tag, None, exc
            if not self._closed:
                self._delivered.emit(packet)
        return executor.submit(work)

    def _set_language(self, lang):
        self._lang, self._words = lang, strings(lang)
        self._history.language(lang)
        self._shop_hud.set_language(lang, self._words)
        self.languageChanged.emit()

    def _apply_custom(self, config):
        self._custom = normalize_config(config)
        self._list.set_custom(self._custom)
        if self._detail >= 0:
            self._history.set_custom_estimate(self._custom_for(self._detail))
        if self._rows[0]:
            self._shop_hud.update_catalog_data(
                self._rows[0], self._rows[1], self._lang, self._words, self._meta,
                self._factors, self._custom
            )
        self.customChanged.emit()

    def _estimate_for(self, fish_id, variant, config):
        meta = self._meta.get(fish_id)
        if meta is None:
            return None
        factor = self._factors.get(fish_id, 1.0)
        baits = self._baits.get(fish_id, ())
        calculator = shiny_estimate if variant else estimate
        return calculator(meta[0], meta[1], config, factor, baits)

    def _default_for(self, fish_id, variant):
        return self._estimate_for(fish_id, variant, default_config())

    def _custom_for(self, fish_id):
        return self._estimate_for(fish_id, self._detail_variant, self._custom)

    def _with_default_estimates(self, rows, variant):
        result = []
        for row in rows:
            default = self._default_for(row.id, variant)
            result.append(replace(row, estimate=default) if default is not None else row)
        return result

    @Slot(bool, bool)
    def syncCatalog(self, add_new, update_existing):
        if not add_new and not update_existing:
            return
        if self._remaining("wiki") > 0:
            return
        if self._job("sync_catalog", bool(add_new), bool(update_existing)):
            self._start_cooldown("wiki")

    @Slot(bool, bool)
    def loadTracker(self, history, estimates):
        if not history and not estimates:
            return
        if self._remaining("tracker") > 0:
            return
        if self._job("tracker", bool(history), bool(estimates)):
            self._start_cooldown("tracker")

    @Slot(float, float, float, float, float, float, float, float, float, float, result=bool)
    def saveCustomEstimate(self, global_factor, base1, base2, base3, base4, base5,
                           level_step, range_factor, shiny_factor, monster_factor):
        if not self._ready or self._busy:
            return False
        config = {
            "global": global_factor,
            "base": [base1, base2, base3, base4, base5],
            "level_step": level_step,
            "range": range_factor,
            "shiny_factor": shiny_factor,
            "monster_factor": monster_factor,
        }
        try:
            normalize_config(config)
        except ValueError as exc:
            self._fail("custom_invalid", exc)
            return False
        self._job("custom_estimate", config)
        return True

    @Slot()
    def resetCustomEstimate(self):
        if self._ready and not self._busy:
            self._job("custom_estimate", None)

    @Slot(str)
    def setLanguage(self, lang):
        if not self._ready or lang not in ("cs", "en") or lang == self._lang:
            return
        self._set_language(lang)
        self._list.replace(self._rows[self._variant], lang, self._variant)
        self.detailChanged.emit()
        self.stateChanged.emit()
        self._submit(self._writer, ("setting",), jobs.run_job, self.path, "language", (lang,))

    @Slot(int)
    def setVariant(self, shiny):
        if shiny in (0, 1) and shiny != self._variant:
            self._variant = shiny
            self._list.replace(self._rows[shiny], self._lang, shiny)
            self.selectionChanged.emit()

    @Slot(int)
    def selectFish(self, fish):
        if fish in self._list.rows:
            self._selected = fish
            self.selectionChanged.emit()
            if self._detail >= 0 and self._detail != fish:
                self.openFish(fish)

    @Slot(int)
    def openFish(self, fish):
        if fish not in self._list.rows or fish == self._detail:
            return
        self._detail = self._selected = fish
        self._detail_variant = self._variant
        self.selectionChanged.emit()
        self._read()

    @Slot(int)
    def setDetailVariant(self, shiny):
        if shiny in (0, 1) and self._detail >= 0 and shiny != self._detail_variant:
            self._detail_variant = shiny
            self._read()

    @Slot()
    def closeDetail(self):
        if self._detail < 0:
            return
        self._ticket += 1
        self._detail, self._loading = -1, False
        self.detailChanged.emit()
        self.detailClosed.emit()

    def _read(self):
        self._ticket += 1
        if self._pending_read:
            self._pending_read.cancel()
        self._history.load(FishHistory((), None))
        self._loading = True
        self.detailChanged.emit()
        self._pending_read = self._submit(self._reader, ("detail", self._ticket), jobs.load_history,
                                          self.path, self._detail, self._detail_variant)

    def _remaining(self, source):
        return max(0, ceil(self._cooldown_until[source] - monotonic()))

    def _start_cooldown(self, source):
        self._cooldown_until[source] = monotonic() + 60
        self._cooldown_timer.start()
        self.cooldownChanged.emit()

    def _tick_cooldowns(self):
        values = (self._remaining("wiki"), self._remaining("tracker"))
        if values != self._cooldown_seen:
            self._cooldown_seen = values
            self.cooldownChanged.emit()
        if not any(values):
            self._cooldown_timer.stop()

    def _job(self, action, *args):
        if self._busy or not self._ready:
            return False
        self._busy, self._error = action, False
        self.stateChanged.emit()
        self._submit(self._writer, ("job", action), jobs.run_job, self.path, action, args)
        return True

    @Slot(str)
    def updateFrom(self, action):
        if action == "wiki":
            if self._remaining(action) > 0:
                return
            if self._job(action):
                self._start_cooldown(action)

    @Slot(str, QUrl)
    def fileAction(self, action, url):
        if action not in ("csv", "export", "restore") or not url.isLocalFile():
            return
        path = Path(url.toLocalFile())
        if action == "export" and path.resolve() == self.classic.resolve():
            self._fail("backup_failed")
            return
        self._job(action, path)

    @Slot(result=str)
    def tradeDay(self):
        return market_day().isoformat()

    @Slot(str, str, bool)
    def manual(self, day, amount, replace):
        fish = self._selected if self._selected >= 0 else self._detail
        if fish < 0:
            return
        try:
            value = int(amount)
            if not 1 <= value <= MAX_PRICE:
                raise ValueError
        except ValueError:
            self._fail("bad_price")
            return
        self._job("manual", fish, day.strip(), self._variant, value, replace)

    def _fail(self, key, reason=None):
        self._error = True
        self._messages = [(key, {"reason": str(reason)} if reason else {})]
        self.stateChanged.emit()

    @Slot(object)
    def _receive(self, packet):
        if self._closed:
            return
        tag, result, error = packet
        if tag[0] == "detail":
            if tag[1] != self._ticket:
                return
            self._loading = False
            if error:
                self._fail("operation_error", error)
            else:
                default = self._default_for(self._detail, self._detail_variant)
                if default is not None:
                    result = FishHistory(result.observations, default)
                self._history.load(result)
                self._history.set_custom_estimate(self._custom_for(self._detail))
            self.detailChanged.emit()
            return
        if tag[0] == "setting":
            if error:
                self._fail("local_error", error)
            return
        self._busy = ""
        if error:
            key = "bad_day" if tag[1] == "manual" and isinstance(error, ValueError) else "operation_error"
            if tag[1] == "wiki" and getattr(error, "status", None) == 403:
                key = "source_forbidden"
            self._fail(key, error)
            return
        self._ready, self._error, self._messages = True, result.failed, result.messages
        if result.meta is not None:
            self._meta = result.meta
            self._list.set_meta(self._meta)
        if result.factors is not None:
            self._factors = result.factors
            self._list.set_factors(self._factors)
        if result.baits is not None:
            self._baits = result.baits
            self._list.set_baits(self._baits)
        if result.custom_config is not None:
            try:
                self._apply_custom(result.custom_config)
            except ValueError as exc:
                self._fail("custom_invalid", exc)
                return
        if result.rows is not None:
            self._rows = (self._with_default_estimates(result.rows[0], 0),
                          self._with_default_estimates(result.rows[1], 1))
            self._dates = (result.wiki, result.tracker)
            if result.language and result.language != self._lang:
                self._set_language(result.language)
            self._list.replace(self._rows[self._variant], self._lang, self._variant)
            if self._selected not in self._list.rows:
                self._selected = -1
                self.selectionChanged.emit()
            if self._detail in self._list.rows:
                self._read()
            elif self._detail >= 0:
                self.closeDetail()
        if self._rows[0]:
            self._shop_hud.update_catalog_data(
                self._rows[0], self._rows[1], self._lang, self._words, self._meta,
                self._factors, self._custom
            )
        self.stateChanged.emit()

    def shutdown(self):
        self._closed = True
        self._cooldown_timer.stop()
        self._shop_hud.shutdown()
        self._reader.shutdown(wait=True, cancel_futures=True)
        # Finish any committed user operation/language write before the process exits.
        self._writer.shutdown(wait=True)
