import os
import re
import tempfile
import time
import unittest
from contextlib import closing
from datetime import UTC, date, datetime, timedelta
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Fusion")

PY_SIDE = find_spec("PySide6")

if PY_SIDE:
    from PySide6.QtCore import QCoreApplication, QEvent, QObject, QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine

    from fishao_market.ui import jobs
    from fishao_market.ui.app import _paths
    from fishao_market.ui.catalog import Catalog
    from fishao_market.ui.controller import Market
    from fishao_market.ui.strings import percent
    from fishao_market.sources import CatalogChanged, Estimates, MarketSnapshot, SourceError, TrackerHistory
    from fishao_market.store import Fish, Store, price_stats, read_exception_export

APP = None


class FridayDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return datetime(2026, 11, 27, 12, tzinfo=UTC)


def pump(condition, timeout=10.0):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("Timed out waiting for the desktop UI worker.")
        APP.processEvents()
        time.sleep(0.01)


@unittest.skipUnless(PY_SIDE, "PySide6 is unavailable")
class UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global APP
        APP = QGuiApplication.instance() or QGuiApplication(["tests"])

    def setUp(self):
        # Destroy QML engines from the previous test before creating a new one.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        APP.processEvents()
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.base = Path(self.folder.name)
        self.database = self.base / "fishao.sqlite3"
        self.classic = self.base / "market.sqlite3"
        self.market = Market(self.database, self.classic)
        self.addCleanup(self.market.shutdown)

    def start(self):
        self.market.start()
        pump(lambda: self.market.ready)

    def open_fish(self, fish=17):
        self.market.openFish(fish)
        pump(lambda: not self.market.historyLoading)

    def add_history(self, fish=17, days=12):
        with closing(Store(self.database)) as store:
            day = date(2026, 11, 10)
            added = 0
            while added < days:
                if day.weekday() != 6:
                    store.add_manual(fish, day.isoformat(), 0, 18 + added)
                    added += 1
                day += timedelta(days=1)

    def test_first_run_copies_the_classic_database_and_keeps_the_database(self):
        with closing(Store(self.classic)) as classic:
            classic.add_manual(17, "2026-11-24", 0, 42)
        jobs.prepare(self.database, self.classic)
        with closing(Store(self.database, read_only=True)) as database:
            self.assertEqual(database.observation(17, "2026-11-24", 0), (42, "manual"))
        second = jobs.prepare(self.database, self.classic)
        with closing(Store(self.database, read_only=True)) as database:
            self.assertEqual(database.observation(17, "2026-11-24", 0), (42, "manual"))
            self.assertEqual(len(database.summaries(0)), len(second.rows[0]))

    def test_legacy_database_is_taken_over_without_losing_rows(self):
        appdata = self.base / "appdata"
        legacy = appdata / "FishaoMarket" / "quick.sqlite3"
        legacy.parent.mkdir(parents=True)
        with closing(Store(legacy)) as store:
            store.connection.execute("PRAGMA journal_mode=WAL")
            store.add_manual(17, "2026-11-11", 0, 77)
        with patch.dict(os.environ, {"LOCALAPPDATA": str(appdata), "XDG_DATA_HOME": str(appdata)}):
            current, _ = _paths()
        self.assertEqual(current, legacy.with_name("fishao.sqlite3"))
        self.assertTrue(current.is_file())
        self.assertTrue(legacy.is_file())  # the old file stays as a safety copy
        with closing(Store(current, read_only=True)) as store:
            self.assertEqual(store.observation(17, "2026-11-11", 0), (77, "manual"))

    def test_first_run_without_classic_seeds_the_catalog(self):
        result = jobs.prepare(self.database, self.classic)
        self.assertEqual(len(result.rows[0]), 615)
        with closing(Store(self.database, read_only=True)) as database:
            self.assertIsNone(database.observation(17, "2026-11-10", 0))
            self.assertEqual(database.observation(17, "2026-11-26", 0), (20, "wiki"))

    def test_catalog_filters_bilingually_and_sorts(self):
        self.start()
        catalog = self.market.catalog
        self.assertEqual(catalog.rowCount(), 615)
        catalog.filter("#17")
        self.assertEqual(catalog.rowCount(), 1)
        self.assertEqual(catalog.idAt(0), 17)
        catalog.filter("acanthodes")
        self.assertEqual(catalog.idAt(0), 310)
        catalog.filter("")
        self.assertEqual(catalog.rowCount(), 615)
        catalog.sortBy("days")
        self.assertGreaterEqual(catalog.indexOf(17), 0)
        catalog.sortBy("name")
        self.assertLess(catalog.indexOf(310), catalog.indexOf(17))
        # Sorting must not emit the viewport-anchor signals used by data refreshes.
        anchors = []
        catalog.reordering.connect(lambda: anchors.append("reordering"))
        catalog.reordered.connect(lambda: anchors.append("reordered"))
        catalog.sortBy("typical")
        self.assertEqual(anchors, [])
        self.assertEqual(catalog.sortKey, "typical")

    def test_today_and_change_columns_format_and_sort(self):
        catalog = Catalog()
        rising = Fish(2, "Rostoucí", "Rising", (8, 20), (10, 20), 15, 4, "2026-01-04",
                      today=20, previous=10, change=33.3)
        falling = Fish(1, "Klesající", "Falling", (8, 20), (10, 20), 15, 4, "2026-01-04",
                       today=10, previous=20, change=-33.3)
        missing = Fish(3, "Bez ceny", "No price", None, None, None, 0, None)
        catalog.set_meta({2: (4, 0), 1: (2, 0), 3: (5, 0)})
        catalog.replace([rising, falling, missing], "cs", 0)
        roles = {name: role for role, name in catalog._roles.items()}

        def value(fish_id, name):
            return catalog.data(catalog.index(catalog.indexOf(fish_id)), roles[name])

        self.assertEqual(value(2, "todayText"), "▲ 20 FB")
        self.assertEqual(value(2, "changeText"), "+33,3 %")
        self.assertEqual((value(2, "todayTone"), value(2, "changeTone")), ("up", "up"))
        self.assertEqual(value(1, "todayText"), "▼ 10 FB")
        self.assertEqual(value(1, "changeText"), "−33,3 %")
        self.assertEqual((value(1, "todayTone"), value(1, "changeTone")), ("down", "down"))
        self.assertEqual((value(3, "todayText"), value(3, "changeText")), ("—", "—"))
        self.assertEqual((value(3, "todayTone"), value(3, "changeTone")), ("", ""))
        self.assertEqual(value(2, "saleText"), "100 %")
        self.assertEqual(value(1, "saleText"), "50 %")
        self.assertEqual(value(3, "saleText"), "—")
        self.assertIn("10 FB z cílových 20 FB", value(1, "saleHint"))
        catalog.sortBy("sale")
        self.assertEqual(catalog.visible, [2, 1, 3])
        catalog.sortBy("sale")
        self.assertEqual(catalog.visible, [1, 2, 3])
        self.assertEqual((value(2, "rarity"), value(1, "rarity"), value(3, "rarity")), (4, 2, 5))

        catalog.sortBy("today")
        self.assertEqual(catalog.idAt(0), 2)
        catalog.sortBy("today")
        self.assertEqual(catalog.idAt(0), 1)
        catalog.sortBy("change")
        self.assertEqual(catalog.idAt(0), 2)
        catalog.sortBy("rarity")
        self.assertEqual(catalog.idAt(0), 3)
        catalog.sortBy("rarity")
        self.assertEqual(catalog.idAt(0), 1)

    def test_percent_formatting(self):
        self.assertEqual(percent(12.34, "cs"), "+12,3 %")
        self.assertEqual(percent(-8.1, "en"), "−8.1 %")
        self.assertEqual(percent(0, "cs"), "0 %")
        self.assertEqual(percent(None, "cs"), "—")

    def test_custom_estimate_defaults_change_and_reset(self):
        self.start()
        market = self.market
        role = next(role for role, name in market.catalog._roles.items() if name == "customText")
        def custom_text(fish_id):
            row = market.catalog.indexOf(fish_id)
            return market.catalog.data(market.catalog.index(row), role)
        self.assertEqual(market.words["days_short"], "Počet záznamů")
        self.assertEqual(market.words["wiki"], "Aktualizovat ceny z wiki")
        self.assertEqual(market.customConfig["global"], 0.9)
        self.assertEqual(market.customConfig["shiny_factor"], 3.0)
        self.assertEqual(market.customConfig["monster_factor"], 2.0)
        self.assertFalse(market.customModified)
        self.assertEqual(custom_text(17), "8–20 FB")
        market.setVariant(1)
        self.assertEqual(custom_text(17), "24–60 FB")
        market.setVariant(0)
        self.assertTrue(market.saveCustomEstimate(1.0, 3, 9, 24, 72, 240, 40, 2.5, 2.0, 3.0))
        pump(lambda: not market.busy)
        self.assertTrue(market.customModified)
        self.assertEqual(custom_text(17), "9–23 FB")
        market.setVariant(1)
        self.assertEqual(custom_text(17), "18–46 FB")
        market.setVariant(0)
        with closing(Store(self.database, read_only=True)) as store:
            self.assertEqual(store.custom_estimate_config()["global"], 1.0)
            self.assertEqual(store.custom_estimate_config()["shiny_factor"], 2.0)
        market.resetCustomEstimate()
        pump(lambda: not market.busy)
        self.assertFalse(market.customModified)
        self.assertEqual(custom_text(17), "8–20 FB")
        market.setVariant(1)
        self.assertEqual(custom_text(17), "24–60 FB")
        self.assertEqual(market.customConfig["global"], 0.9)
        self.assertEqual(market.customConfig["shiny_factor"], 3.0)

    def test_custom_dialog_reset_restores_defaults_and_stays_open(self):
        from PySide6.QtCore import QMetaObject

        self.start()
        self.assertTrue(self.market.saveCustomEstimate(1.0, 3, 9, 24, 72, 240, 40, 2.5, 3.0, 2.0))
        pump(lambda: not self.market.busy)
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        root = engine.rootObjects()[0]
        dialog = root.findChild(QObject, "customDialog")
        factor = root.findChild(QObject, "customFactor")
        shiny = root.findChild(QObject, "customShinyFactor")
        monster = root.findChild(QObject, "customMonsterFactor")
        reset = root.findChild(QObject, "customReset")
        self.assertIsNotNone(dialog)
        self.assertIsNotNone(factor)
        self.assertIsNotNone(shiny)
        self.assertIsNotNone(monster)
        self.assertIsNotNone(reset)
        QMetaObject.invokeMethod(dialog, "open")
        APP.processEvents()
        self.assertEqual(factor.property("text"), "1")
        self.assertEqual(shiny.property("text"), "3")
        self.assertEqual(monster.property("text"), "2")
        QMetaObject.invokeMethod(reset, "click")
        APP.processEvents()
        pump(lambda: not self.market.busy)
        self.assertTrue(dialog.property("visible"))
        self.assertEqual(factor.property("text"), "0.9")
        self.assertEqual(shiny.property("text"), "3")
        self.assertEqual(monster.property("text"), "2")
        self.assertFalse(self.market.customModified)
        engine.deleteLater()
        APP.processEvents()

    def test_exception_manager_and_editor_open(self):
        from PySide6.QtCore import QMetaObject
        from PySide6.QtQml import QQmlExpression

        self.start()
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        root = engine.rootObjects()[0]
        manager = root.findChild(QObject, "exceptionsDialog")
        add = root.findChild(QObject, "exceptionAdd")
        manage = root.findChild(QObject, "exceptionsManage")
        editor = root.findChild(QObject, "exceptionEditor")
        form = root.findChild(QObject, "exceptionForm")
        popup = root.findChild(QObject, "exceptionFishPopup")
        self.assertIsNotNone(manager)
        self.assertIsNotNone(add)
        self.assertIsNotNone(manage)
        self.assertIsNotNone(editor)
        self.assertIsNotNone(form)
        self.assertIsNotNone(popup)
        QMetaObject.invokeMethod(manage, "click")
        APP.processEvents()
        self.assertTrue(manager.property("visible"))
        QMetaObject.invokeMethod(add, "click")
        APP.processEvents()
        self.assertTrue(manager.property("visible"))
        self.assertTrue(editor.property("visible"))
        self.assertEqual(editor.property("fishId"), -1)
        self.assertFalse(form.property("visible"))
        self.assertTrue(popup.property("opened"))
        note = root.findChild(QObject, "exceptionBuiltinNote")
        self.assertIsNotNone(note)
        self.assertFalse(note.property("visible"))
        self.assertEqual(note.property("text"), "")
        QQmlExpression(engine.rootContext(), editor, "loadFish(184)").evaluate()
        APP.processEvents()
        self.assertEqual(editor.property("fishId"), 184)
        self.assertTrue(form.property("visible"))
        rating = root.findChild(QObject, "exceptionRating")
        base = root.findChild(QObject, "exceptionBase")
        level = root.findChild(QObject, "exceptionLevel")
        preview_default = root.findChild(QObject, "exceptionPreviewDefault")
        preview_before = root.findChild(QObject, "exceptionPreviewBefore")
        preview_after = root.findChild(QObject, "exceptionPreviewAfter")
        self.assertIsNotNone(rating)
        self.assertIsNotNone(base)
        self.assertIsNotNone(level)
        self.assertIsNotNone(preview_default)
        self.assertIsNotNone(preview_before)
        self.assertIsNotNone(preview_after)
        self.assertEqual(preview_default.property("text"), "Běžné: 20–51 FB")
        self.assertEqual(preview_before.property("text"), "Běžné: 8–20 FB")
        self.assertEqual(preview_after.property("text"), "Běžné: 8–20 FB")
        self.assertEqual(level.property("value"), "0")
        self.assertEqual(level.property("resetValue"), "0")
        self.assertEqual(level.property("defaultValue"), "60")
        self.assertTrue(level.property("inherited"))
        self.assertTrue(level.property("canReset"))
        self.assertEqual(level.property("resetLabel"), "Výchozí 60")
        badge = root.findChild(QObject, "exceptionBadge")
        self.assertIsNotNone(badge)
        self.assertEqual(badge.property("state"), "builtin")
        self.assertEqual(badge.property("text"), "Systémová")
        self.assertTrue(rating.property("linked"))
        base_input = root.findChild(QObject, "exceptionBaseInput")
        self.assertIsNotNone(base_input)
        base_input.setProperty("text", "9")
        QMetaObject.invokeMethod(base_input, "textEdited")
        APP.processEvents()
        self.assertTrue(base.property("inherited"))
        self.assertFalse(base.property("canReset"))
        self.assertTrue(rating.property("linked"))
        base_input.setProperty("text", "10")
        QMetaObject.invokeMethod(base_input, "textEdited")
        APP.processEvents()
        self.assertFalse(base.property("inherited"))
        self.assertFalse(rating.property("linked"))
        base_input.setProperty("text", "9")
        QMetaObject.invokeMethod(base_input, "textEdited")
        APP.processEvents()
        self.assertTrue(base.property("inherited"))
        self.assertTrue(rating.property("linked"))
        QQmlExpression(engine.rootContext(), editor, "chooseRating(3)").evaluate()
        APP.processEvents()
        self.assertFalse(editor.property("ratingInherited"))
        self.assertEqual(base.property("resetValue"), "24")
        self.assertEqual(base.property("defaultValue"), "24")
        self.assertTrue(base.property("inherited"))
        base.setProperty("inherited", False)
        APP.processEvents()
        self.assertFalse(rating.property("linked"))
        QQmlExpression(engine.rootContext(), editor, "chooseRating(2)").evaluate()
        APP.processEvents()
        self.assertTrue(editor.property("ratingInherited"))
        self.assertTrue(base.property("inherited"))
        self.assertEqual(base.property("resetValue"), "9")
        self.assertEqual(base.property("defaultValue"), "9")
        engine.deleteLater()
        APP.processEvents()

    def test_exception_editor_restores_default_without_cycling(self):
        from PySide6.QtCore import QMetaObject
        from PySide6.QtQml import QQmlExpression

        self.start()
        self.assertTrue(self.market.saveEstimateException(184, {"level": 70}))
        pump(lambda: not self.market.busy)
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        root = engine.rootObjects()[0]
        editor = root.findChild(QObject, "exceptionEditor")
        level = root.findChild(QObject, "exceptionLevel")
        badge = root.findChild(QObject, "exceptionBadge")
        preview_after = root.findChild(QObject, "exceptionPreviewAfter")
        QQmlExpression(engine.rootContext(), editor, "loadFish(184)").evaluate()
        APP.processEvents()
        self.assertEqual(level.property("value"), "70")
        self.assertFalse(level.property("inherited"))
        self.assertEqual(level.property("resetValue"), "0")
        self.assertEqual(level.property("defaultValue"), "60")
        self.assertTrue(level.property("canReset"))
        self.assertEqual(level.property("resetLabel"), "Výchozí 60")
        self.assertEqual(badge.property("state"), "builtin_fixed")
        self.assertEqual(badge.property("text"), "Systémová · Vlastní")
        QMetaObject.invokeMethod(level, "reset")
        APP.processEvents()
        self.assertEqual(level.property("value"), "60")
        self.assertFalse(level.property("inherited"))
        self.assertFalse(level.property("canReset"))
        self.assertEqual(level.property("resetLabel"), "Výchozí 60")
        self.assertEqual(badge.property("text"), "Systémová · Vlastní")
        self.assertEqual(preview_after.property("text"), "Běžné: 20–51 FB")
        engine.deleteLater()
        APP.processEvents()

    def test_exception_editor_resets_system_value_to_default(self):
        from PySide6.QtCore import QMetaObject
        from PySide6.QtQml import QQmlExpression

        self.start()
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        root = engine.rootObjects()[0]
        editor = root.findChild(QObject, "exceptionEditor")
        level = root.findChild(QObject, "exceptionLevel")
        badge = root.findChild(QObject, "exceptionBadge")
        preview_after = root.findChild(QObject, "exceptionPreviewAfter")
        QQmlExpression(engine.rootContext(), editor, "loadFish(184)").evaluate()
        APP.processEvents()
        self.assertEqual(level.property("value"), "0")
        self.assertTrue(level.property("inherited"))
        self.assertTrue(level.property("canReset"))
        self.assertEqual(level.property("resetLabel"), "Výchozí 60")
        QMetaObject.invokeMethod(level, "reset")
        APP.processEvents()
        self.assertEqual(level.property("value"), "60")
        self.assertFalse(level.property("inherited"))
        self.assertFalse(level.property("canReset"))
        self.assertEqual(badge.property("text"), "Systémová · Vlastní")
        self.assertEqual(preview_after.property("text"), "Běžné: 20–51 FB")
        engine.deleteLater()
        APP.processEvents()

    def test_exception_layers_cover_every_field(self):
        from fishao_market import estimate as estimate_module

        self.start()
        original = estimate_module.BUILTIN_EXCEPTIONS.get(184)
        try:
            estimate_module.BUILTIN_EXCEPTIONS[184] = {
                "rating": 3,
                "base": 12,
                "factor": 0.5,
                "level": 0,
                "baits": ["monster"],
                "range": 2.0,
                "shiny": 4,
                "description": "test",
            }
            info = self.market.exceptionFor(184)
            self.assertEqual((info["rating"], info["ratingDefault"], info["ratingReset"]), (3, 2, 3))
            self.assertEqual(info["ratingMode"], "builtin")
            self.assertEqual((info["base"], info["baseDefault"], info["baseReset"]), (12, 24, 12))
            self.assertEqual(info["baseMode"], "builtin")
            self.assertEqual((info["factor"], info["factorDefault"], info["factorReset"]), (2.0, 1.0, 2.0))
            self.assertEqual(info["factorMode"], "builtin")
            self.assertEqual((info["level"], info["levelDefault"], info["levelReset"]), (0, 60, 0))
            self.assertEqual(info["levelMode"], "builtin")
            self.assertEqual((info["baits"], info["baitsDefault"], info["baitsReset"]),
                             ("monster", "dough, insects", "monster"))
            self.assertEqual(info["baitsMode"], "builtin")
            self.assertEqual((info["range"], info["rangeDefault"], info["rangeReset"]), (2.0, 2.5, 2.0))
            self.assertEqual(info["rangeMode"], "builtin")
            self.assertEqual((info["shiny"], info["shinyDefault"], info["shinyReset"]), (4, 3, 4))
            self.assertEqual(info["shinyMode"], "builtin")
            self.assertEqual(info["state"], "builtin")
        finally:
            if original is None:
                estimate_module.BUILTIN_EXCEPTIONS.pop(184, None)
            else:
                estimate_module.BUILTIN_EXCEPTIONS[184] = original

    def test_export_choice_and_exception_import_conflict_dialog(self):
        from PySide6.QtCore import QMetaObject

        self.start()
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        root = engine.rootObjects()[0]
        choice = root.findChild(QObject, "exportChoice")
        import_choice = root.findChild(QObject, "importChoice")
        open_import = root.findChild(QObject, "importChoiceOpen")
        self.assertIsNotNone(choice)
        self.assertIsNotNone(import_choice)
        self.assertIsNotNone(open_import)
        self.assertIsNotNone(root.findChild(QObject, "exportPricesChoice"))
        self.assertIsNotNone(root.findChild(QObject, "exportExceptionsChoice"))
        QMetaObject.invokeMethod(choice, "open")
        APP.processEvents()
        self.assertTrue(choice.property("visible"))
        self.assertLess(root.findChild(QObject, "exportPricesNote").property("y"),
                        root.findChild(QObject, "exportPricesChoice").property("y"))
        self.assertLess(root.findChild(QObject, "exportExceptionsNote").property("y"),
                        root.findChild(QObject, "exportExceptionsChoice").property("y"))
        QMetaObject.invokeMethod(choice, "close")
        APP.processEvents()

        self.assertIsNotNone(root.findChild(QObject, "importPricesChoice"))
        self.assertIsNotNone(root.findChild(QObject, "importExceptionsChoice"))
        QMetaObject.invokeMethod(import_choice, "open")
        APP.processEvents()
        self.assertTrue(import_choice.property("visible"))
        self.assertLess(root.findChild(QObject, "importPricesNote").property("y"),
                        root.findChild(QObject, "importPricesChoice").property("y"))
        self.assertLess(root.findChild(QObject, "importExceptionsNote").property("y"),
                        root.findChild(QObject, "importExceptionsChoice").property("y"))
        QMetaObject.invokeMethod(import_choice, "close")
        APP.processEvents()

        self.assertTrue(self.market.saveEstimateException(17, {"level": 10}))
        pump(lambda: not self.market.busy)
        path = self.base / "exceptions.json"
        self.market.fileAction("export_exceptions", QUrl.fromLocalFile(str(path)))
        pump(lambda: not self.market.busy)
        self.assertEqual(read_exception_export(path)[17]["level"], 10)
        dialog = root.findChild(QObject, "exceptionImportConflictDialog")
        keep = root.findChild(QObject, "exceptionImportKeep")
        self.assertIsNotNone(dialog)
        self.assertIsNotNone(keep)

        self.assertTrue(self.market.deleteEstimateException(17))
        pump(lambda: not self.market.busy)
        self.market.importExceptions(QUrl.fromLocalFile(str(path)))
        pump(lambda: not self.market.busy)
        self.assertFalse(dialog.property("visible"))
        self.assertEqual(self.market.exceptionFor(17)["level"], 10)

        self.assertTrue(self.market.saveEstimateException(17, {"level": 20}))
        pump(lambda: not self.market.busy)
        self.market.importExceptions(QUrl.fromLocalFile(str(path)))
        pump(lambda: not self.market.busy)
        self.assertTrue(dialog.property("visible"))
        self.assertEqual(dialog.property("conflictCount"), 1)
        QMetaObject.invokeMethod(keep, "click")
        pump(lambda: not self.market.busy)
        self.assertFalse(dialog.property("visible"))
        self.assertEqual(self.market.exceptionFor(17)["level"], 20)
        engine.deleteLater()
        APP.processEvents()

    def test_language_combo_keeps_the_selected_language_first(self):
        self.start()
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        root = engine.rootObjects()[0]
        box = root.findChild(QObject, "languageBox")
        self.assertIsNotNone(box)
        self.assertEqual(box.property("currentIndex"), 0)
        self.assertEqual(box.property("currentText"), "Čeština")

        self.market.setLanguage("en")
        APP.processEvents()
        self.assertEqual(box.property("currentIndex"), 0)
        self.assertEqual(box.property("currentText"), "English")
        engine.deleteLater()
        APP.processEvents()

    def test_update_cooldown_blocks_repeated_requests(self):
        self.start()
        now = [1000.0]
        calls = []

        def job(action, *args):
            calls.append(action)
            return True

        with patch("fishao_market.ui.controller.monotonic", lambda: now[0]), \
             patch.object(self.market, "_job", side_effect=job):
            self.market.updateFrom("wiki")
            self.assertEqual(calls, ["wiki"])
            self.assertEqual(self.market.wikiCooldown, 60)
            self.market.updateFrom("wiki")
            self.assertEqual(calls, ["wiki"])
            self.market.loadTracker(True, True)
            self.assertEqual(calls, ["wiki", "tracker"])
            self.assertEqual(self.market.trackerCooldown, 60)
            now[0] += 30
            self.market._tick_cooldowns()
            self.assertEqual((self.market.wikiCooldown, self.market.trackerCooldown), (30, 30))
            self.market.syncCatalog(True, False)
            self.assertEqual(calls, ["wiki", "tracker"])
            now[0] += 31
            self.market._tick_cooldowns()
            self.assertEqual((self.market.wikiCooldown, self.market.trackerCooldown), (0, 0))
            self.market.syncCatalog(True, False)
            self.assertEqual(calls, ["wiki", "tracker", "sync_catalog"])
            self.assertEqual(self.market.wikiCooldown, 60)
            self.market.loadTracker(False, True)
            self.assertEqual(calls, ["wiki", "tracker", "sync_catalog", "tracker"])
            self.assertEqual(self.market.trackerCooldown, 60)
            self.market.loadTracker(False, True)
            self.assertEqual(calls, ["wiki", "tracker", "sync_catalog", "tracker"])

    def test_sync_catalog_adds_new_fish(self):
        jobs.prepare(self.database, self.classic)
        names = {9999: ("Nová ryba", "New fish")}
        meta = {9999: (5, 0)}
        factors = {606: 0.01, 9999: 0.5}
        baits = {9999: ("fish", "lures")}
        with patch("fishao_market.sources.fetch_catalog_details",
                   return_value=(names, meta, factors, baits)):
            result = jobs.run_job(self.database, "sync_catalog", ())
        self.assertFalse(result.failed)
        self.assertIn("sync_done", [key for key, _ in result.messages])
        self.assertIn(9999, result.meta)
        with closing(Store(self.database, read_only=True)) as store:
            self.assertIn(9999, store.ids())
            self.assertEqual(store.fish_meta()[9999], (5, 0))
            self.assertEqual(store.fish_factors()[9999], 0.5)
            self.assertEqual(store.fish_factors()[606], 0.01)
            self.assertEqual(store.fish_baits()[9999], ("fish", "lures"))
            row = {item.id: item for item in store.summaries(0)}[9999]
            self.assertEqual(row.days, 0)

        # The Tracker does not know the new fish yet; that must not block its estimates.
        def fake_estimates(ids, optional=()):
            self.assertIn(9999, optional)
            return Estimates("2026-11-26T12:00:00+00:00", {14: (8, 20)})

        with patch("fishao_market.sources.fetch_tracker_history",
                   return_value=TrackerHistory("2026-11-26T12:00:00+00:00", {})), \
             patch("fishao_market.sources.fetch_estimates", side_effect=fake_estimates):
            out = jobs.run_job(self.database, "tracker", ())
        self.assertFalse(out.failed)
        self.assertIn("tracker_estimates_done", [key for key, _ in out.messages])
        with closing(Store(self.database, read_only=True)) as store:
            rows = {item.id: item for item in store.summaries(0)}
            self.assertEqual(rows[14].estimate, (8, 20))
            self.assertIsNone(rows[9999].estimate)

    def test_sync_catalog_updates_existing_fish_without_touching_history(self):
        jobs.prepare(self.database, self.classic)
        with closing(Store(self.database, read_only=True)) as store:
            before = store.fish_history(17, 0).observations
        names = {17: ("Hořavka nová", "New bitterling")}
        meta = {17: (3, 20)}
        baits = {17: ("dough",)}
        with patch("fishao_market.sources.fetch_catalog_details",
                   return_value=(names, meta, {}, baits)):
            result = jobs.run_job(self.database, "sync_catalog", (False, True))
        self.assertFalse(result.failed)
        self.assertEqual(dict(result.messages)["sync_updated"], {"count": 1})
        with closing(Store(self.database, read_only=True)) as store:
            self.assertEqual(store.fish_history(17, 0).observations, before)
            self.assertEqual({row.id: row for row in store.summaries(0)}[17].name_cs, "Hořavka nová")
            self.assertEqual(store.fish_meta()[17], (3, 20))
            self.assertEqual(store.fish_baits()[17], ("dough",))

    def test_tracker_options_only_request_selected_parts(self):
        jobs.prepare(self.database, self.classic)
        stamp = "2026-11-26T12:00:00+00:00"
        with closing(Store(self.database, read_only=True)) as store:
            ids = store.ids()
        with patch("fishao_market.sources.fetch_tracker_history",
                   return_value=TrackerHistory(stamp, {})) as history, \
             patch("fishao_market.sources.fetch_estimates") as estimates:
            result = jobs.run_job(self.database, "tracker", (True, False))
            self.assertFalse(result.failed)
            history.assert_called_once()
            estimates.assert_not_called()
        with patch("fishao_market.sources.fetch_estimates",
                   return_value=Estimates(stamp, {i: (6, 24) for i in ids})) as estimates, \
             patch("fishao_market.sources.fetch_tracker_history") as history:
            result = jobs.run_job(self.database, "tracker", (False, True))
            self.assertFalse(result.failed)
            estimates.assert_called_once()
            history.assert_not_called()

    def test_sync_catalog_defers_new_fish_when_today_prices_fail(self):
        jobs.prepare(self.database, self.classic)
        with closing(Store(self.database)) as store:
            ids = store.ids()
            store.add_market(MarketSnapshot(
                "2026-11-27", "2026-11-27T12:00:00+00:00",
                {fish: (10, 30) for fish in ids},
            ))
        with patch("fishao_market.ui.jobs.datetime", FridayDatetime), \
             patch("fishao_market.sources.fetch_catalog_details",
                   return_value=({9999: ("Nová ryba", "New fish")}, {9999: (5, 0)}, {}, {})), \
             patch("fishao_market.sources.fetch_market", side_effect=SourceError("offline")):
            result = jobs.run_job(self.database, "sync_catalog", ())
        self.assertFalse(result.failed)
        messages = dict(result.messages)
        self.assertEqual(messages["sync_prices_failed"], {"day": "2026-11-28"})
        self.assertEqual(messages["sync_done"], {"count": 1, "day": "2026-11-28"})
        backup = self.base / "fallback.json"
        with closing(Store(self.database)) as store:
            self.assertIn(9999, store.ids())
            self.assertEqual(store.last_wiki_day(), "2026-11-27")
            store.export(backup)
        restored = Store(self.base / "restored.sqlite3")
        try:
            restored.restore(backup)
            self.assertIn(9999, restored.ids())
            self.assertEqual(restored.last_wiki_day(), "2026-11-27")
        finally:
            restored.close()

    def test_detail_always_shows_the_full_history_and_close_keeps_selection(self):
        self.add_history()
        self.start()
        self.market.selectFish(17)
        self.open_fish()
        history = self.market.history
        with closing(Store(self.database, read_only=True)) as store:
            expected = len(store.fish_history(17, 0).observations)
        self.assertEqual(history.pointCount, expected)
        self.assertGreaterEqual(history.pointCount, 10)
        full = history.frame(800)
        self.assertTrue(full["runs"])
        # The default estimate and the custom estimate each get a line and band.
        self.assertTrue(any(level[1] == "estimate" for level in full["levels"]))
        self.assertTrue(any(level[1] == "custom" for level in full["levels"]))
        labels = {level[1]: level[2] for level in full["levels"]}
        self.assertTrue(labels["estimate"].startswith("Výchozí odhad "))
        self.assertTrue(labels["custom"].startswith("Vlastní odhad "))
        self.assertNotIn("–", labels["estimate"])
        self.assertEqual(full["customBand"], list(history.data.estimate))
        self.assertTrue(all(re.fullmatch(r"\d{2}-\d{2}", tick[1]) for tick in full["xTicks"]))
        self.assertEqual(len(full["xTicks"]), history.totalDays)
        # The chart has no zoom, pan or fit controls any more.
        for name in ("zoom", "pan", "moveTo", "fit", "canZoom", "position", "fraction"):
            self.assertFalse(hasattr(history, name), name)
        # The rendered range never changes with the window width.
        narrow = history.frame(320)
        self.assertEqual(narrow["runs"], full["runs"])
        with closing(Store(self.database, read_only=True)) as store:
            data = store.fish_history(17, 0)
        self.assertEqual((history.observed, history.typical),
                         price_stats([row.price for row in data.observations]))
        self.assertIsNotNone(history.observed)
        self.assertIsNotNone(history.typical)
        hover = history.pick(0.0, 0.2)
        self.assertIn("label", hover)
        self.assertRegex(hover["label"], r"^\d{2}-\d{2}-\d{4}")
        self.assertRegex(history.period, r"^\d{2}-\d{2}-\d{4}  –  \d{2}-\d{2}-\d{4}$")
        self.assertTrue(hover["value"].endswith(" FB"))
        self.assertTrue(self.market.saveCustomEstimate(1.0, 3, 9, 24, 72, 240, 40, 2.5, 3.0, 2.0))
        pump(lambda: not self.market.busy)
        changed = history.frame(800)
        self.assertEqual(changed["customBand"], [9, 23])
        self.assertNotEqual(changed["customBand"], changed["band"])
        self.market.resetCustomEstimate()
        pump(lambda: not self.market.busy)
        self.market.closeDetail()
        self.assertEqual(self.market.detailId, -1)
        self.assertEqual(self.market.selectedId, 17)
        self.assertGreaterEqual(self.market.catalog.indexOf(17), 0)

    def test_estimate_exception_changes_custom_only(self):
        self.start()
        self.assertEqual(self.market.catalog.custom_values[184], (8, 20))
        self.assertEqual(self.market.catalog.rows[184].estimate, (8, 20))
        self.assertIn(184, [row["fishId"] for row in self.market.estimateExceptions])
        options = {row["fishId"]: row for row in self.market.exceptionFishOptions}
        self.assertTrue(options[184]["builtin"])
        self.assertFalse(options[184]["custom"])
        self.assertEqual(options[184]["state"], "builtin")
        info = self.market.exceptionFor(184)
        self.assertEqual(info["level"], 0)
        self.assertEqual(info["levelDefault"], 60)
        self.assertEqual(info["levelReset"], 0)
        self.assertEqual(info["levelMode"], "builtin")
        self.assertEqual(info["levelResetMode"], "builtin")
        self.assertEqual(info["state"], "builtin")
        self.assertTrue(info["builtin"])
        self.assertFalse(info["hasUser"])
        preview = self.market.exceptionPreview(184, {"level": 60})
        self.assertEqual(preview["default"], "20–51 FB")
        self.assertEqual(preview["shinyDefault"], "60–153 FB")
        self.assertEqual((preview["before"], preview["after"]), ("8–20 FB", "20–51 FB"))
        self.assertEqual(preview["state"], "builtin_fixed")
        self.assertEqual(self.market.exceptionPreview(184, {"level": 60.0})["after"], "20–51 FB")
        self.assertTrue(self.market.saveEstimateException(184, {"level": 60.0, "description": "test"}))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(184)
        self.assertTrue(info["builtin"])
        self.assertTrue(info["hasUser"])
        self.assertEqual(info["level"], 60)
        self.assertEqual(info["levelDefault"], 60)
        self.assertEqual(info["levelReset"], 0)
        self.assertEqual(info["levelMode"], "fixed")
        self.assertEqual(info["state"], "builtin_fixed")
        rows = {row["fishId"]: row for row in self.market.estimateExceptions}
        self.assertTrue(rows[184]["builtin"])
        self.assertTrue(rows[184]["custom"])
        self.assertEqual(rows[184]["state"], "builtin_fixed")
        self.assertEqual(self.market.catalog.custom_values[184], (20, 51))
        self.assertEqual(self.market.catalog.rows[184].estimate, (8, 20))
        self.assertTrue(self.market.deleteEstimateException(184))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(184)
        self.assertTrue(info["builtin"])
        self.assertFalse(info["hasUser"])
        self.assertEqual(info["level"], 0)
        self.assertEqual(info["levelDefault"], 60)
        self.assertEqual(info["levelReset"], 0)
        self.assertEqual(info["levelMode"], "builtin")
        self.assertEqual(info["state"], "builtin")
        self.assertEqual(self.market.catalog.custom_values[184], (8, 20))

    def test_default_equal_values_are_not_stored(self):
        self.start()
        defaults = self.market.exceptionFor(17)
        self.assertTrue(self.market.saveEstimateException(17, {
            "rating": defaults["ratingDefault"],
            "base": defaults["baseDefault"],
            "level": defaults["levelDefault"],
        }))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(17)
        self.assertFalse(info["hasUser"])
        self.assertEqual(info["ratingMode"], "default")
        self.assertEqual(info["baseMode"], "default")
        self.assertEqual(info["levelMode"], "default")

        self.assertTrue(self.market.saveEstimateException(184, {"level": 0}))
        pump(lambda: not self.market.busy)
        self.assertFalse(self.market.exceptionFor(184)["hasUser"])

        self.assertTrue(self.market.saveEstimateException(184, {"level": 60}))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(184)
        self.assertTrue(info["hasUser"])
        self.assertEqual(info["level"], 60)
        self.assertEqual(info["levelMode"], "fixed")

    def test_legacy_inherited_values_are_ignored(self):
        jobs.prepare(self.database, self.classic)
        with closing(Store(self.database)) as store:
            store.set_estimate_exception(17, {"level": 0})
        self.start()
        self.assertNotIn(17, [row["fishId"] for row in self.market.estimateExceptions])
        self.assertFalse(self.market.exceptionFor(17)["hasUser"])

    def test_monster_bait_scales_default_estimate(self):
        self.start()
        roles = {name: role for role, name in self.market.catalog._roles.items()}

        def text(name, fish_id):
            index = self.market.catalog.index(self.market.catalog.indexOf(fish_id))
            return self.market.catalog.data(index, roles[name])

        self.assertEqual(text("estimateText", 1000), "432–1080 FB")
        self.assertEqual(text("customText", 1000), "432–1080 FB")
        self.open_fish(1000)
        self.assertEqual(self.market.history.data.estimate, (432, 1080))
        self.assertEqual(self.market.history.custom_estimate, (432, 1080))
        self.assertEqual(self.market.detailBaits, "Návnada na monstra")

    def test_detail_shows_the_within_rarity_multiplier(self):
        self.start()
        self.open_fish(606)
        self.assertEqual(self.market.detailRating, 4)
        self.assertAlmostEqual(self.market.detailFactor, 0.01)
        self.assertEqual(self.market.detailRarityNote, "100× vzácnější")
        self.assertEqual(self.market.detailBaits, "Ryba, Hmyz")
        self.assertEqual(self.market.history.data.estimate, (6_500, 16_200))
        custom = self.market.catalog.custom_values[606]
        self.assertEqual(custom, (6_500, 16_200))

    def test_band_hover_labels_and_tracker_preference(self):
        self.start()
        self.open_fish()
        history = self.market.history
        estimate = history.data.estimate
        top = history.band_hover(estimate[1], 0.01)
        self.assertEqual((top["band"], top["edge"]), ("estimate", "top"))
        self.assertIn("Horní výchozí odhad", top["label"])
        self.assertTrue(top["label"].endswith("FB"))
        bottom = history.band_hover(estimate[0], 0.01)
        self.assertEqual((bottom["band"], bottom["edge"]), ("estimate", "bottom"))
        self.assertIn("Spodní výchozí odhad", bottom["label"])
        self.assertTrue(self.market.saveCustomEstimate(1.2, 3, 9, 24, 72, 240, 40, 2.5, 3.0, 2.0))
        pump(lambda: not self.market.busy)
        custom = history.custom_estimate
        self.assertNotEqual(custom, estimate)
        high = history.band_hover(custom[1], 0.01)
        self.assertEqual((high["band"], high["edge"]), ("custom", "top"))
        self.assertIn("Horní vlastní odhad", high["label"])
        low = history.band_hover(custom[0], 0.01)
        self.assertEqual((low["band"], low["edge"]), ("custom", "bottom"))
        self.assertIn("Spodní vlastní odhad", low["label"])

    def test_detail_variant_switch_keeps_separate_histories(self):
        self.add_history()
        self.start()
        self.open_fish()
        regular = self.market.history.pointCount
        stats = self.market.detailStats
        self.assertEqual(stats["days"], regular)
        self.assertTrue(stats["typicalText"].endswith("FB"))
        self.assertIsNotNone(self.market.history.data.estimate)
        self.market.setDetailVariant(1)
        pump(lambda: not self.market.historyLoading)
        self.assertEqual(self.market.history.pointCount, regular)
        self.assertEqual(self.market.history.data.estimate, (24, 60))
        self.assertTrue(any(item.source == "derived" for item in self.market.history.data.observations))
        self.assertIn("Odvozeno", self.market.history.pick(0.0, 1.0)["source"])
        shiny = self.market.detailStats
        self.assertEqual(shiny["days"], self.market.history.pointCount)
        self.assertEqual(shiny["days"], stats["days"])
        self.market.setDetailVariant(0)
        pump(lambda: not self.market.historyLoading)
        self.assertEqual(self.market.history.pointCount, regular)

    def test_jobs_manual_language_and_tracker_parts(self):
        jobs.prepare(self.database, self.classic)
        # manual entry validates the day and stores the price
        out = jobs.run_job(self.database, "manual", (17, "2026-11-11", 0, 33, False))
        self.assertEqual(out.messages[0][0], "manual_done")
        # a second manual price without confirmation is not replaced
        out = jobs.run_job(self.database, "manual", (17, "2026-11-11", 0, 34, False))
        self.assertEqual(out.messages[0][0], "manual_replace")
        out = jobs.run_job(self.database, "manual", (17, "2026-11-11", 0, 34, True))
        self.assertEqual(out.messages[0][0], "manual_done")
        with closing(Store(self.database, read_only=True)) as store:
            self.assertEqual(store.observation(17, "2026-11-11", 0), (34, "manual"))
        jobs.run_job(self.database, "language", ("en",))
        with closing(Store(self.database, read_only=True)) as store:
            self.assertEqual(store.setting("language"), "en")
        stamp = "2026-11-26T12:00:00+00:00"
        history = TrackerHistory(stamp, {(17, "2026-11-25"): 21})
        with closing(Store(self.database)) as store:
            store.add_tracker_history(history)
        with closing(Store(self.database, read_only=True)) as store:
            ids = store.ids()
        with patch("fishao_market.sources.fetch_tracker_history", return_value=history), \
             patch("fishao_market.sources.fetch_estimates",
                   return_value=Estimates(stamp, {i: (6, 24) for i in ids})):
            out = jobs.run_job(self.database, "tracker", ())
        self.assertFalse(out.failed)
        keys = [key for key, _ in out.messages]
        self.assertIn("tracker_history_done", keys)
        self.assertIn("tracker_estimates_done", keys)

    def test_wiki_same_day_refresh_and_catalog_change_message(self):
        jobs.prepare(self.database, self.classic)
        with closing(Store(self.database, read_only=True)) as store:
            ids = store.ids()
        day, stamp = "2026-11-27", "2026-11-27T12:00:00+00:00"
        first = MarketSnapshot(day, stamp, {fish: (10, 30) for fish in ids})
        second = MarketSnapshot(day, stamp, {fish: (12, 36) for fish in ids})

        with patch("fishao_market.ui.jobs.datetime", FridayDatetime), \
             patch("fishao_market.sources.fetch_market", return_value=first):
            result = jobs.run_job(self.database, "wiki", ())
        self.assertEqual(result.messages[0][0], "wiki_done")
        with patch("fishao_market.ui.jobs.datetime", FridayDatetime), \
             patch("fishao_market.sources.fetch_market", return_value=second):
            result = jobs.run_job(self.database, "wiki", ())
        self.assertEqual(result.messages[0][0], "wiki_updated")
        with closing(Store(self.database, read_only=True)) as store:
            self.assertEqual(store.observation(17, day, 0), (12, "wiki"))
            self.assertEqual(store.observation(17, day, 1), (36, "wiki"))

        with patch("fishao_market.ui.jobs.datetime", FridayDatetime), \
             patch("fishao_market.sources.fetch_market", side_effect=CatalogChanged(0, 1)):
            result = jobs.run_job(self.database, "wiki", ())
        self.assertEqual(result.messages[0][0], "wiki_catalog_changed")
        self.assertFalse(result.failed)

    def test_search_stays_responsive_during_a_slow_tracker_update(self):
        import threading
        self.start()
        started = threading.Event()
        release = threading.Event()

        def slow_fetch(ids, months=()):
            started.set()
            release.wait(5)
            return TrackerHistory("2026-11-26T12:00:00+00:00", {(17, "2026-11-11"): 21})

        with patch("fishao_market.sources.fetch_tracker_history", side_effect=slow_fetch), \
             patch("fishao_market.sources.fetch_estimates", side_effect=lambda ids, optional=(): release.wait(5) or Estimates(
                 "2026-11-26T12:00:00+00:00", {i: (6, 24) for i in ids})):
            self.market.loadTracker(True, True)
            self.assertTrue(started.wait(5))
            self.assertTrue(self.market.busy)
            # The UI thread is free while the network worker sleeps.
            t0 = time.perf_counter()
            for i in range(30):
                self.market.catalog.filter("#17" if i % 2 else "")
                APP.processEvents()
            elapsed_ms = (time.perf_counter() - t0) / 30 * 1000
            self.assertLess(elapsed_ms, 50, f"filtering 615 rows took {elapsed_ms:.1f} ms per keystroke")
            self.market.catalog.filter("")
            self.assertEqual(self.market.catalog.rowCount(), 615)
            release.set()
            pump(lambda: not self.market.busy)
        self.assertFalse(self.market.failed)
        self.assertEqual(self.market.catalog.rowCount(), 615)

    def test_chart_scrolls_with_a_fixed_day_width(self):
        jobs.prepare(self.database, self.classic)
        with closing(Store(self.database)) as store:
            day = date(2026, 1, 1)
            for index in range(60):
                if day.weekday() != 6:
                    store.add_manual(17, day.isoformat(), 0, 10 + index % 7)
                day += timedelta(days=1)
        self.start()
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        root = engine.rootObjects()[0]
        self.market.openFish(17)
        pump(lambda: not self.market.historyLoading)
        APP.processEvents()
        chart = root.findChild(QObject, "historyChart")
        scroller = root.findChild(QObject, "historyScroller")
        self.assertIsNotNone(chart)
        self.assertIsNotNone(scroller)
        self.assertEqual(chart.property("plotWidth"),
                         self.market.history.totalDays * chart.property("dayWidth"))
        self.assertGreater(chart.property("plotWidth"), scroller.property("width"))
        self.assertGreater(scroller.property("contentX"), 0)
        scroller.setProperty("contentX", 0)
        APP.processEvents()
        self.assertEqual(scroller.property("contentX"), 0)
        engine.deleteLater()
        APP.processEvents()

    def test_qml_single_click_opens_the_detail_page_in_the_main_window(self):
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtTest import QTest

        self.start()
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        problems = []
        engine.warnings.connect(lambda warnings: problems.extend(w.toString() for w in warnings))
        engine.load(QUrl.fromLocalFile(str(qml)))
        self.assertTrue(engine.rootObjects(), problems)
        root = engine.rootObjects()[0]
        search = root.findChild(QObject, "catalogSearch")
        pane = root.findChild(QObject, "catalogPane")
        detail = root.findChild(QObject, "detailPage")
        self.assertIsNotNone(search)
        self.assertIsNotNone(pane)
        self.assertIsNotNone(detail)
        self.assertIsNotNone(root.findChild(QObject, "customDialog"))
        self.assertIsNotNone(root.findChild(QObject, "syncDialog"))
        self.assertIsNotNone(root.findChild(QObject, "syncCooldown"))
        self.assertIsNotNone(root.findChild(QObject, "syncUpdateFish"))
        self.assertIsNotNone(root.findChild(QObject, "trackerDialog"))
        self.assertIsNotNone(root.findChild(QObject, "trackerCooldown"))
        self.assertIsNotNone(root.findChild(QObject, "trackerHistory"))
        self.assertIsNotNone(root.findChild(QObject, "trackerEstimates"))
        self.assertIsNotNone(root.findChild(QObject, "trackerOpen"))
        for name in ("wikiAction", "customAction", "exceptionsManage"):
            self.assertIsNotNone(root.findChild(QObject, name), name)
        self.assertIsNone(root.findChild(QObject, "trackerAction"))
        self.assertIsNotNone(root.findChild(QObject, "todayHeading"))
        self.assertIsNotNone(root.findChild(QObject, "saleHeading"))
        self.assertIsNotNone(root.findChild(QObject, "changeHeading"))
        wiki = root.findChild(QObject, "wikiAction")
        variant = root.findChild(QObject, "variantSwitch")
        actions = root.findChild(QObject, "catalogActions")
        self.assertIsNotNone(variant)
        self.assertIsNotNone(actions)
        self.assertLess(variant.property("x"), search.property("x"))
        self.assertLess(search.property("x"), actions.property("x"))
        root.setProperty("width", 900)
        APP.processEvents()
        self.assertLessEqual(actions.property("x") + actions.property("width"), pane.property("width"))
        root.setProperty("width", 1180)
        APP.processEvents()
        pump(lambda: wiki.property("visible"))
        now = [1000.0]
        with patch("fishao_market.ui.controller.monotonic", lambda: now[0]), \
             patch.object(self.market, "_job", return_value=True):
            self.market.updateFrom("wiki")
            pump(lambda: not wiki.property("enabled"))
            self.assertEqual(wiki.property("text"), "Wiki za 60 s")
            self.assertTrue(root.findChild(QObject, "trackerOpen").property("enabled"))
            now[0] += 30
            self.market._tick_cooldowns()
            pump(lambda: wiki.property("text") == "Wiki za 30 s")
            now[0] += 31
            self.market._tick_cooldowns()
            pump(lambda: wiki.property("enabled"))
        pump(lambda: self.market.catalog.rowCount() == 615)
        search.setProperty("text", "#17")
        pump(lambda: self.market.catalog.rowCount() == 1)
        pump(lambda: pane.property("visible") and not detail.property("visible"))

        # A single click on the row opens the detail page in this window.
        APP.processEvents()
        pane.setProperty("testIndex", 0)
        APP.processEvents()
        center = pane.property("testRowCenter")
        self.assertRegex(center, r"^-?\d+(\.\d+)?,-?\d+(\.\d+)?$"), center
        x, y = (float(value) for value in center.split(","))
        QTest.mouseClick(root, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(int(x), int(y)))
        pump(lambda: detail.property("visible") and not pane.property("visible"))

        self.assertTrue(detail.property("visible"))
        self.assertFalse(pane.property("visible"))
        self.assertTrue(root.property("title").startswith("#17"))
        self.assertEqual(self.market.detailRating, 2)
        rarity = root.findChild(QObject, "detailRarity")
        self.assertIsNotNone(rarity)
        self.assertEqual(rarity.property("rating"), 2)
        category = root.findChild(QObject, "detailCategoryRarity")
        self.assertIsNotNone(category)
        self.assertEqual(category.property("text"), self.market.detailRarityNote)
        self.assertEqual(self.market.detailRarityNote, "Běžná v kategorii")
        self.assertFalse(root.findChild(QObject, "detailCategoryLabel").property("visible"))
        baits = root.findChild(QObject, "detailBaits")
        self.assertIsNotNone(baits)
        self.assertEqual(baits.property("text"), self.market.detailBaits)
        for name in ("detailStatToday", "detailStatChange", "detailStatTypical", "detailStatDays"):
            self.assertIsNotNone(root.findChild(QObject, name), name)
        self.assertEqual(root.findChild(QObject, "detailStatDays").property("value"),
                         str(self.market.detailStats["days"]))
        self.assertEqual(root.findChild(QObject, "detailStatChange").property("value"),
                         self.market.detailStats["changeText"])
        chart = root.findChild(QObject, "historyChart")
        self.assertEqual(chart.property("plotWidth"),
                         self.market.history.totalDays * chart.property("dayWidth"))
        self.assertGreaterEqual(chart.property("contentWidth"), chart.property("plotWidth"))
        # No separate OS window exists any more.
        self.assertFalse([w for w in QGuiApplication.allWindows() if w.objectName() == "detailWindow"])

        self.market.closeDetail()
        APP.processEvents()
        self.assertFalse(detail.property("visible"))
        self.assertTrue(pane.property("visible"))
        self.assertEqual(self.market.detailId, -1)
        self.assertEqual(self.market.selectedId, 17)
        search.setProperty("text", "")
        pump(lambda: self.market.catalog.rowCount() == 615)
        self.assertFalse(problems)


if __name__ == "__main__":
    unittest.main()
