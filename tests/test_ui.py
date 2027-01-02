"""Headless Qt Quick tests for the `Market` controller and QML screens."""

from __future__ import annotations

import os
import re
import tempfile
import time
import unittest
from collections.abc import Callable, Iterable
from contextlib import closing
from datetime import UTC, date, datetime, timedelta, tzinfo
from importlib.machinery import ModuleSpec
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Fusion")
os.environ.setdefault("FISHAO_SYNC_URL", "off")
os.environ.setdefault("FISHAO_ASSET_PACK", "off")

from fishao_market.ui.app import _prefer_portal_file_dialogs

PY_SIDE: ModuleSpec | None = find_spec("PySide6")

if PY_SIDE:
    from PySide6.QtCore import QCoreApplication, QEvent, QObject, QProcess, QProcessEnvironment, QUrl
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine

    from fishao_market.ui import jobs
    from fishao_market.ui.app import _paths, register_qml_types
    from fishao_market.ui.catalog import Catalog
    from fishao_market.ui.controller import Market
    from fishao_market.ui.strings import percent
    from fishao_market.sources import (
        CatalogChanged, Estimates, MarketSnapshot, ServerSyncPayload, SourceError, TrackerHistory,
    )
    from fishao_market.store import (
        DEFAULT_HUD_STYLE, DEFAULT_THEME, HUD_STYLES, THEMES, Fish, Store, StoreError,
        price_stats, read_exception_export, validate_backup,
    )
    from fishao_market.types import JsonObject

APP: QGuiApplication | None = None

if PY_SIDE:

    class _FakeSignal:
        def __init__(self) -> None:
            self.callbacks: list[Callable[..., object]] = []

        def connect(self, callback: Callable[..., object]) -> None:
            self.callbacks.append(callback)

        def emit(self, *args: object) -> None:
            for callback in list(self.callbacks):
                callback(*args)

    class _FakeProcess:
        """Minimal QProcess stand-in recording the kdialog invocation."""

        instances = []
        ProcessState = QProcess.ProcessState
        ExitStatus = QProcess.ExitStatus
        ProcessError = QProcess.ProcessError

        def __init__(self, parent: object = None) -> None:
            self.parent = parent
            self._program = ""
            self._arguments = []
            self._environment = None
            self.finished = _FakeSignal()
            self.errorOccurred = _FakeSignal()
            self.stdout = b""
            self.started = False
            self.killed = False
            self.deleted = False
            self._state = QProcess.ProcessState.NotRunning
            _FakeProcess.instances.append(self)

        def setProgram(self, program: str) -> None:
            self._program = program

        def program(self) -> str:
            return self._program

        def setArguments(self, arguments: Iterable[str]) -> None:
            self._arguments = list(arguments)

        def arguments(self) -> list[str]:
            return list(self._arguments)

        def setProcessEnvironment(self, environment: QProcessEnvironment) -> None:
            self._environment = environment

        def environment_dict(self) -> dict[str, str]:
            if self._environment is None:
                return {}
            return {key: self._environment.value(key)
                    for key in self._environment.keys()}

        def start(self) -> None:
            self.started = True
            self._state = QProcess.ProcessState.Running

        def readAllStandardOutput(self) -> bytes:
            return self.stdout

        def state(self) -> QProcess.ProcessState:
            return self._state

        def kill(self) -> None:
            self.killed = True
            self._state = QProcess.ProcessState.NotRunning

        def terminate(self) -> None:
            self.killed = True

        def deleteLater(self) -> None:
            self.deleted = True

        def emit_finished(self, exit_code: int, exit_status: QProcess.ExitStatus) -> None:
            self._state = QProcess.ProcessState.NotRunning
            self.finished.emit(exit_code, exit_status)

        def emit_error(self, error: QProcess.ProcessError) -> None:
            self.errorOccurred.emit(error)


class FridayDatetime(datetime):
    @classmethod
    def now(cls, tz: tzinfo | None = None) -> datetime:
        return datetime(2026, 11, 27, 12, tzinfo=UTC)


def pump(condition: Callable[[], object], timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("Timed out waiting for the desktop UI worker.")
        APP.processEvents()
        time.sleep(0.01)


class PortalFileDialogPreferenceTests(unittest.TestCase):
    def test_kde_prefers_portal_file_dialogs(self) -> None:
        for env in (
            {"XDG_CURRENT_DESKTOP": "KDE"},
            {"XDG_CURRENT_DESKTOP": "plasma"},
            {"KDE_FULL_SESSION": "true"},
            {"XDG_CURRENT_DESKTOP": "ubuntu:GNOME", "KDE_FULL_SESSION": "TRUE"},
        ):
            with self.subTest(env=env):
                target = dict(env)
                self.assertTrue(_prefer_portal_file_dialogs(target, "linux"))
                self.assertEqual(target["QT_QPA_PLATFORMTHEME"], "xdgdesktopportal")

    def test_kde_platform_theme_is_replaced_with_portal(self) -> None:
        # The bundled PySide6-Essentials build cannot load the system KDE
        # platform plugin, so an explicit "kde" must become the portal theme.
        for theme in ("kde", "KDE", "Kde"):
            with self.subTest(theme=theme):
                target = {"XDG_CURRENT_DESKTOP": "KDE",
                          "QT_QPA_PLATFORMTHEME": theme}
                self.assertTrue(_prefer_portal_file_dialogs(target, "linux"))
                self.assertEqual(target["QT_QPA_PLATFORMTHEME"], "xdgdesktopportal")

    def test_explicit_platform_theme_and_other_desktops_are_unchanged(self) -> None:
        cases = (
            ({"XDG_CURRENT_DESKTOP": "KDE", "QT_QPA_PLATFORMTHEME": "qt6ct"}, "linux"),
            ({"XDG_CURRENT_DESKTOP": "KDE", "QT_QPA_PLATFORMTHEME": "gtk3"}, "linux"),
            ({"XDG_CURRENT_DESKTOP": "KDE",
              "QT_QPA_PLATFORMTHEME": "xdgdesktopportal"}, "linux"),
            ({"XDG_CURRENT_DESKTOP": "GNOME"}, "linux"),
            ({"XDG_CURRENT_DESKTOP": "KDE"}, "win32"),
            ({"XDG_CURRENT_DESKTOP": "KDE"}, "darwin"),
        )
        for env, platform in cases:
            with self.subTest(env=env, platform=platform):
                target = dict(env)
                self.assertFalse(_prefer_portal_file_dialogs(target, platform))
                self.assertEqual(target, env)

    def test_headless_qpa_does_not_get_portal_theme(self) -> None:
        for qpa in ("offscreen", "minimal", "wayland;offscreen", "xcb;minimal"):
            with self.subTest(qpa=qpa):
                target = {"XDG_CURRENT_DESKTOP": "KDE", "QT_QPA_PLATFORM": qpa}
                self.assertFalse(_prefer_portal_file_dialogs(target, "linux"))
                self.assertNotIn("QT_QPA_PLATFORMTHEME", target)


@unittest.skipUnless(PY_SIDE, "PySide6 is unavailable")
class UiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        global APP
        APP = QGuiApplication.instance() or QGuiApplication(["tests"])
        register_qml_types()

    def setUp(self) -> None:
        # Destroy QML engines from the previous test before creating a new one.
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        APP.processEvents()
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.base = Path(self.folder.name)
        self.database = self.base / "fishao.sqlite3"
        self.market = Market(self.database)
        self.addCleanup(self.market.shutdown)

    def start(self) -> None:
        self.market.start()
        pump(lambda: self.market.ready)

    def _begin_pick(self, action: str, available: bool = True) -> _FakeProcess | None:
        """Call pickFile with a fake QProcess; return the created process."""
        config_dir = self.base / "fishao-config-test"
        with patch("fishao_market.ui.kde_dialog.is_available",
                   return_value=available), \
                patch("fishao_market.ui.kde_dialog.write_theme_config_dir",
                      return_value=config_dir), \
                patch("fishao_market.ui.controller.QProcess", _FakeProcess):
            self.market.pickFile(action)
        return _FakeProcess.instances[-1] if _FakeProcess.instances else None

    def open_exception_ui(self) -> tuple[QQmlApplicationEngine, QObject]:
        self.start()
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        return engine, engine.rootObjects()[0]

    def open_fish(self, fish: int = 17) -> None:
        self.market.openFish(fish)
        pump(lambda: not self.market.historyLoading)

    def add_history(self, fish: int = 17, days: int = 12) -> None:
        with closing(Store(self.database)) as store:
            day = date(2026, 11, 10)
            added = 0
            while added < days:
                if day.weekday() != 6:
                    store.add_manual(fish, day.isoformat(), 0, 18 + added)
                    added += 1
                day += timedelta(days=1)

    def test_first_run_seeds_the_catalog(self) -> None:
        result = jobs.prepare(self.database)
        self.assertEqual(len(result.rows[0]), 615)
        with closing(Store(self.database, read_only=True)) as database:
            self.assertIsNone(database.observation(17, "2026-11-10", 0))
            self.assertIsNone(database.observation(17, "2026-11-26", 0))

    def test_catalog_filters_bilingually_and_sorts(self) -> None:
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

    def test_catalog_sale_uses_the_custom_estimate(self) -> None:
        from fishao_market.estimate import default_config

        catalog = Catalog()
        catalog.set_meta({1: (2, 0)})
        custom = default_config()
        custom["base"] = [5, 20, 40, 120, 400]
        catalog.set_custom(custom)
        fish = Fish(1, "Ryba", "Fish", (8, 20), (10, 20), 15, 4, "2026-01-04",
                    today=20, previous=10, change=33.3)
        catalog.replace([fish], "cs", 0)
        roles = {name: role for role, name in catalog._roles.items()}

        def value(name: str) -> object:
            return catalog.data(catalog.index(catalog.indexOf(1)), roles[name])

        self.assertEqual(value("saleText"), "76,9 %")
        self.assertIn("v pásmu 10 FB–23 FB", value("saleHint"))
        self.assertIn("Horní vlastní odhad: 23 FB", value("saleHint"))

    def test_today_and_change_columns_format_and_sort(self) -> None:
        catalog = Catalog()
        rising = Fish(2, "Rostoucí", "Rising", (8, 20), (10, 20), 15, 4, "2026-01-04",
                      today=20, previous=10, change=33.3)
        falling = Fish(1, "Klesající", "Falling", (8, 20), (10, 20), 15, 4, "2026-01-04",
                       today=10, previous=20, change=-33.3)
        missing = Fish(3, "Bez ceny", "No price", None, None, None, 0, None)
        catalog.set_meta({2: (2, 0), 1: (2, 0), 3: (5, 0)})
        catalog.replace([rising, falling, missing], "cs", 0)
        roles = {name: role for role, name in catalog._roles.items()}

        def value(fish_id: int, name: str) -> object:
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
        self.assertEqual(value(1, "saleText"), "0 %")
        self.assertEqual(value(3, "saleText"), "—")
        self.assertIn("10 FB v pásmu 10 FB–20 FB", value(1, "saleHint"))
        catalog.sortBy("sale")
        self.assertEqual(catalog.visible, [2, 1, 3])
        catalog.sortBy("sale")
        self.assertEqual(catalog.visible, [1, 2, 3])
        self.assertEqual((value(2, "rarity"), value(1, "rarity"), value(3, "rarity")), (2, 2, 5))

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

    def test_percent_formatting(self) -> None:
        self.assertEqual(percent(12.34, "cs"), "+12,3 %")
        self.assertEqual(percent(-8.1, "en"), "−8.1 %")
        self.assertEqual(percent(0, "cs"), "0 %")
        self.assertEqual(percent(None, "cs"), "—")

    def test_custom_estimate_defaults_change_and_reset(self) -> None:
        self.start()
        market = self.market
        role = next(role for role, name in market.catalog._roles.items() if name == "customText")
        def custom_text(fish_id: int) -> object:
            row = market.catalog.indexOf(fish_id)
            return market.catalog.data(market.catalog.index(row), role)
        self.assertEqual(market.words["days_short"], "Počet záznamů")
        self.assertEqual(market.words["wiki"], "Aktualizovat ceny z wiki")
        self.assertEqual(market.customConfig["global"], 0.9)
        self.assertEqual(market.customConfig["shiny_factor"], 3.0)
        self.assertEqual(market.customConfig["bait_factors"], {"monster": 2.0})
        self.assertFalse(market.customModified)
        self.assertEqual(custom_text(17), "11–18 FB")
        market.setVariant(1)
        self.assertEqual(custom_text(17), "33–54 FB")
        market.setVariant(0)
        self.assertTrue(market.saveCustomEstimate(
            1.0, 5, 15, 40, 120, 400, 40, 0.6, 1.5, 2.0, {"monster": 3.0}))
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
        self.assertEqual(custom_text(17), "11–18 FB")
        market.setVariant(1)
        self.assertEqual(custom_text(17), "33–54 FB")
        self.assertEqual(market.customConfig["global"], 0.9)
        self.assertEqual(market.customConfig["shiny_factor"], 3.0)

    def test_custom_menu_edits_formula_and_bait_factors(self) -> None:
        from PySide6.QtCore import QMetaObject
        from PySide6.QtQml import QQmlExpression

        self.start()
        self.assertTrue(self.market.saveCustomEstimate(
            1.0, 5, 15, 40, 120, 400, 40, 0.6, 1.5, 3.0, {"monster": 2.0}))
        pump(lambda: not self.market.busy)
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        root = engine.rootObjects()[0]
        dialog = root.findChild(QObject, "customDialog")
        formula_button = root.findChild(QObject, "customFormulaButton")
        bait_button = root.findChild(QObject, "customBaitFactors")
        stats_start = root.findChild(QObject, "statsStartField")
        show_default = root.findChild(QObject, "showDefaultEstimate")
        for item in (dialog, formula_button, bait_button, stats_start, show_default):
            self.assertIsNotNone(item)
        self.assertIsNone(root.findChild(QObject, "customSave"))
        self.assertIsNone(root.findChild(QObject, "customReset"))

        def variant(value: object) -> object:
            return value.toVariant() if hasattr(value, "toVariant") else value

        QMetaObject.invokeMethod(dialog, "open")
        APP.processEvents()
        self.assertEqual(formula_button.property("text"), "Vlastní odhad")
        self.assertEqual(bait_button.property("text"), "Násobky návnad")
        self.assertEqual(stats_start.property("value"), "2026-12-14")
        self.assertFalse(show_default.property("checked"))
        QMetaObject.invokeMethod(show_default, "click")
        APP.processEvents()
        self.assertTrue(self.market.showDefaultEstimate)
        QMetaObject.invokeMethod(show_default, "click")
        APP.processEvents()
        self.assertFalse(self.market.showDefaultEstimate)

        QQmlExpression(engine.rootContext(), stats_start, "openPicker()").evaluate()
        APP.processEvents()
        calendar = root.findChild(QObject, "statsStartDialog")
        self.assertTrue(calendar.property("visible"))
        default_button = root.findChild(QObject, "statsDefaultDayButton")
        self.assertIsNotNone(default_button)
        self.assertEqual(default_button.property("text"), "Výchozí den")
        QMetaObject.invokeMethod(default_button, "click")
        pump(lambda: not self.market.busy)
        self.assertFalse(calendar.property("visible"))
        self.assertEqual(self.market.statsStart, "2026-12-14")
        self.assertEqual(stats_start.property("value"), "2026-12-14")

        QMetaObject.invokeMethod(formula_button, "click")
        APP.processEvents()
        formula_dialog = root.findChild(QObject, "estimateFormulaDialog")
        factor = root.findChild(QObject, "customFactor")
        shiny = root.findChild(QObject, "customShinyFactor")
        range_low = root.findChild(QObject, "customRangeLow")
        range_high = root.findChild(QObject, "customRangeHigh")
        self.assertTrue(formula_dialog.property("visible"))
        for item in (range_low, range_high):
            self.assertIsNotNone(item)
        self.assertEqual(factor.property("text"), "1")
        self.assertEqual(range_low.property("text"), "0,6")
        self.assertEqual(range_high.property("text"), "1,5")
        self.assertEqual(shiny.property("text"), "3")
        factor.setProperty("text", "1.2")
        QMetaObject.invokeMethod(root.findChild(QObject, "customFormulaSave"), "click")
        pump(lambda: not self.market.busy)
        self.assertFalse(formula_dialog.property("visible"))
        self.assertEqual(self.market.customConfig["global"], 1.2)
        self.assertEqual(self.market.customConfig["bait_factors"], {"monster": 2.0})

        QMetaObject.invokeMethod(bait_button, "click")
        APP.processEvents()
        bait_dialog = root.findChild(QObject, "baitFactorsDialog")
        self.assertTrue(bait_dialog.property("visible"))
        options = variant(bait_dialog.property("mergedOptions"))
        self.assertEqual(len(options), 16)
        draft = variant(bait_dialog.property("draftValues"))
        self.assertEqual((draft["monster"], draft["fish"]), ("2", "1"))
        QQmlExpression(engine.rootContext(), bait_dialog, "setValue('monster', '1.5')").evaluate()
        QQmlExpression(engine.rootContext(), bait_dialog, "setValue('fish', '0.8')").evaluate()
        apply = root.findChild(QObject, "baitFactorsApply")
        QMetaObject.invokeMethod(apply, "click")
        pump(lambda: not self.market.busy)
        self.assertFalse(bait_dialog.property("visible"))
        self.assertEqual(self.market.customConfig["global"], 1.2)
        self.assertEqual(self.market.customConfig["bait_factors"],
                         {"monster": 1.5, "fish": 0.8})

        QMetaObject.invokeMethod(formula_button, "click")
        APP.processEvents()
        QMetaObject.invokeMethod(root.findChild(QObject, "customFormulaReset"), "click")
        APP.processEvents()
        self.assertEqual(factor.property("text"), "0,9")
        self.assertEqual(shiny.property("text"), "3")
        QMetaObject.invokeMethod(root.findChild(QObject, "customFormulaCancel"), "click")
        APP.processEvents()
        self.assertEqual(self.market.customConfig["global"], 1.2)

        QMetaObject.invokeMethod(bait_button, "click")
        APP.processEvents()
        QQmlExpression(engine.rootContext(), bait_dialog, "setValue('monster', '0')").evaluate()
        QMetaObject.invokeMethod(apply, "click")
        APP.processEvents()
        self.assertTrue(bait_dialog.property("visible"))
        self.assertTrue(root.findChild(QObject, "baitFactorsError").property("visible"))
        QMetaObject.invokeMethod(root.findChild(QObject, "baitFactorsCancel"), "click")
        APP.processEvents()

        location_button = root.findChild(QObject, "customLocationFactors")
        self.assertIsNotNone(location_button)
        QMetaObject.invokeMethod(location_button, "click")
        APP.processEvents()
        location_dialog = root.findChild(QObject, "locationFactorsDialog")
        self.assertTrue(location_dialog.property("visible"))
        rows = {row["key"]: row for row in variant(location_dialog.property("rows"))}
        self.assertEqual(len(rows), 24)
        self.assertEqual((rows["9"]["value"], rows["9"]["fallback"]), (2.7, 3.0))
        self.assertEqual((rows["10"]["value"], rows["10"]["fallback"]), (3.7, 4.0))
        QQmlExpression(engine.rootContext(), location_dialog, "setValue('9', '2.9')").evaluate()
        QMetaObject.invokeMethod(root.findChild(QObject, "locationFactorsApply"), "click")
        pump(lambda: not self.market.busy)
        self.assertFalse(location_dialog.property("visible"))
        self.assertEqual(self.market.customConfig["location_factors"]["9"], 2.9)
        QMetaObject.invokeMethod(location_button, "click")
        APP.processEvents()
        QMetaObject.invokeMethod(root.findChild(QObject, "locationFactorsReset"), "click")
        APP.processEvents()
        QMetaObject.invokeMethod(root.findChild(QObject, "locationFactorsApply"), "click")
        pump(lambda: not self.market.busy)
        from fishao_market.estimate import default_config

        self.assertEqual(
            self.market.customConfig["location_factors"],
            default_config()["location_factors"])

        engine.deleteLater()
        APP.processEvents()

    def test_exception_manager_and_editor_open(self) -> None:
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
        location_factor = root.findChild(QObject, "exceptionLocationFactor")
        locations = root.findChild(QObject, "exceptionLocations")
        preview_default = root.findChild(QObject, "exceptionPreviewDefault")
        preview_before = root.findChild(QObject, "exceptionPreviewBefore")
        preview_after = root.findChild(QObject, "exceptionPreviewAfter")
        for item in (rating, base, location_factor, locations,
                     preview_default, preview_before, preview_after):
            self.assertIsNotNone(item)
        self.assertEqual(preview_default.property("text"), "Běžné: 27–44 FB")
        self.assertEqual(preview_before.property("text"), "Běžné: 22–35 FB")
        self.assertEqual(preview_after.property("text"), "Běžné: 22–35 FB")
        self.assertEqual(location_factor.property("value"), "2")
        self.assertEqual(location_factor.property("resetValue"), "2")
        self.assertEqual(location_factor.property("defaultValue"), "1")
        self.assertTrue(location_factor.property("inherited"))
        self.assertTrue(location_factor.property("canReset"))
        self.assertEqual(location_factor.property("resetLabel"), "Výchozí 1×")
        badge = root.findChild(QObject, "exceptionBadge")
        self.assertIsNotNone(badge)
        self.assertEqual(badge.property("state"), "builtin")
        self.assertEqual(badge.property("text"), "Systémová")
        self.assertTrue(rating.property("linked"))
        base_input = root.findChild(QObject, "exceptionBaseInput")
        self.assertIsNotNone(base_input)
        base_input.setProperty("text", "15")
        QMetaObject.invokeMethod(base_input, "textEdited")
        APP.processEvents()
        self.assertTrue(base.property("inherited"))
        self.assertFalse(base.property("canReset"))
        self.assertTrue(rating.property("linked"))
        base_input.setProperty("text", "16")
        QMetaObject.invokeMethod(base_input, "textEdited")
        APP.processEvents()
        self.assertFalse(base.property("inherited"))
        self.assertFalse(rating.property("linked"))
        base_input.setProperty("text", "15")
        QMetaObject.invokeMethod(base_input, "textEdited")
        APP.processEvents()
        self.assertTrue(base.property("inherited"))
        self.assertTrue(rating.property("linked"))
        QQmlExpression(engine.rootContext(), editor, "chooseRating(3)").evaluate()
        APP.processEvents()
        self.assertFalse(editor.property("ratingInherited"))
        self.assertEqual(base.property("resetValue"), "40")
        self.assertEqual(base.property("defaultValue"), "40")
        self.assertTrue(base.property("inherited"))
        base.setProperty("inherited", False)
        APP.processEvents()
        self.assertFalse(rating.property("linked"))
        QQmlExpression(engine.rootContext(), editor, "chooseRating(2)").evaluate()
        APP.processEvents()
        self.assertTrue(editor.property("ratingInherited"))
        self.assertTrue(base.property("inherited"))
        self.assertEqual(base.property("resetValue"), "15")
        self.assertEqual(base.property("defaultValue"), "15")
        engine.deleteLater()
        APP.processEvents()

    def test_exception_editor_restores_default_without_cycling(self) -> None:
        from PySide6.QtCore import QMetaObject
        from PySide6.QtQml import QQmlExpression

        self.start()
        self.assertTrue(self.market.saveEstimateException(184, {"location_factor": 3.5}))
        pump(lambda: not self.market.busy)
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        root = engine.rootObjects()[0]
        editor = root.findChild(QObject, "exceptionEditor")
        location_factor = root.findChild(QObject, "exceptionLocationFactor")
        badge = root.findChild(QObject, "exceptionBadge")
        preview_after = root.findChild(QObject, "exceptionPreviewAfter")
        QQmlExpression(engine.rootContext(), editor, "loadFish(184)").evaluate()
        APP.processEvents()
        self.assertEqual(location_factor.property("value"), "3,5")
        self.assertFalse(location_factor.property("inherited"))
        self.assertEqual(location_factor.property("resetValue"), "2")
        self.assertEqual(location_factor.property("defaultValue"), "1")
        self.assertTrue(location_factor.property("canReset"))
        self.assertEqual(location_factor.property("resetLabel"), "Výchozí 1×")
        self.assertEqual(badge.property("state"), "builtin_fixed")
        self.assertEqual(badge.property("text"), "Systémová · Vlastní")
        QMetaObject.invokeMethod(location_factor, "reset")
        APP.processEvents()
        self.assertEqual(location_factor.property("value"), "1")
        self.assertFalse(location_factor.property("inherited"))
        self.assertFalse(location_factor.property("canReset"))
        self.assertEqual(location_factor.property("resetLabel"), "Výchozí 1×")
        self.assertEqual(badge.property("text"), "Systémová · Vlastní")
        self.assertEqual(preview_after.property("text"), "Běžné: 27–44 FB")
        engine.deleteLater()
        APP.processEvents()

    def test_exception_editor_resets_system_value_to_default(self) -> None:
        from PySide6.QtCore import QMetaObject
        from PySide6.QtQml import QQmlExpression

        self.start()
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        root = engine.rootObjects()[0]
        editor = root.findChild(QObject, "exceptionEditor")
        location_factor = root.findChild(QObject, "exceptionLocationFactor")
        badge = root.findChild(QObject, "exceptionBadge")
        preview_after = root.findChild(QObject, "exceptionPreviewAfter")
        QQmlExpression(engine.rootContext(), editor, "loadFish(184)").evaluate()
        APP.processEvents()
        self.assertEqual(location_factor.property("value"), "2")
        self.assertTrue(location_factor.property("inherited"))
        self.assertTrue(location_factor.property("canReset"))
        self.assertEqual(location_factor.property("resetLabel"), "Výchozí 1×")
        QMetaObject.invokeMethod(location_factor, "reset")
        APP.processEvents()
        self.assertEqual(location_factor.property("value"), "1")
        self.assertFalse(location_factor.property("inherited"))
        self.assertFalse(location_factor.property("canReset"))
        self.assertEqual(badge.property("text"), "Systémová · Vlastní")
        self.assertEqual(preview_after.property("text"), "Běžné: 27–44 FB")
        engine.deleteLater()
        APP.processEvents()

    def test_exception_layers_cover_every_field(self) -> None:
        from fishao_market import estimate as estimate_module

        self.start()
        original = estimate_module.BUILTIN_EXCEPTIONS.get(184)
        try:
            estimate_module.BUILTIN_EXCEPTIONS[184] = {
                "rating": 3,
                "base": 12,
                "factor": 0.5,
                "locations": [1, 9],
                "location_factor": 1.8,
                "baits": ["monster"],
                "range_low": 0.5,
                "range_high": 2.0,
                "shiny": 4,
                "description": "test",
            }
            info = self.market.exceptionFor(184)
            self.assertEqual((info["rating"], info["ratingDefault"], info["ratingReset"]), (3, 2, 3))
            self.assertEqual(info["ratingMode"], "builtin")
            self.assertEqual((info["base"], info["baseDefault"], info["baseReset"]), (12, 40, 12))
            self.assertEqual(info["baseMode"], "builtin")
            self.assertEqual((info["factor"], info["factorDefault"], info["factorReset"]), (2.0, 1.0, 2.0))
            self.assertEqual(info["factorMode"], "builtin")
            self.assertEqual((info["locations"], info["locationsDefault"], info["locationsReset"]),
                             ([1, 9], [8], [1, 9]))
            self.assertEqual(info["locationsMode"], "builtin")
            self.assertEqual(
                (info["location_factor"], info["location_factorDefault"],
                 info["location_factorReset"]),
                (1.8, 1.0, 1.8))
            self.assertEqual(info["location_factorMode"], "builtin")
            self.assertEqual((info["baits"], info["baitsDefault"], info["baitsReset"]),
                             (["monster"], ["dough", "insects"], ["monster"]))
            self.assertEqual(info["baitsMode"], "builtin")
            self.assertEqual((info["range_low"], info["range_lowDefault"], info["range_lowReset"]),
                             (0.5, 0.8, 0.5))
            self.assertEqual(info["range_lowMode"], "builtin")
            self.assertEqual((info["range_high"], info["range_highDefault"], info["range_highReset"]),
                             (2.0, 1.3, 2.0))
            self.assertEqual(info["range_highMode"], "builtin")
            self.assertEqual((info["shiny"], info["shinyDefault"], info["shinyReset"]), (4, 3, 4))
            self.assertEqual(info["shinyMode"], "builtin")
            self.assertEqual(info["state"], "builtin")
        finally:
            if original is None:
                estimate_module.BUILTIN_EXCEPTIONS.pop(184, None)
            else:
                estimate_module.BUILTIN_EXCEPTIONS[184] = original

    def test_exception_bait_picker_selects_baits_for_a_user_exception(self) -> None:
        from PySide6.QtCore import QMetaObject
        from PySide6.QtQml import QQmlExpression

        engine, root = self.open_exception_ui()
        editor = root.findChild(QObject, "exceptionEditor")
        field = root.findChild(QObject, "exceptionBaits")
        preview_after = root.findChild(QObject, "exceptionPreviewAfter")
        self.assertIsNotNone(field)
        QQmlExpression(engine.rootContext(), editor, "loadFish(17)").evaluate()
        APP.processEvents()
        self.assertEqual(field.property("previewText"), "Těsta, Hmyz")
        self.assertTrue(field.property("inherited"))
        self.assertFalse(field.property("canReset"))
        preview = root.findChild(QObject, "exceptionBaitsPreview")
        strip = root.findChild(QObject, "exceptionBaitsStrip")
        self.assertIsNotNone(preview)
        self.assertIsNotNone(strip)
        self.assertEqual(strip.property("width"), 34)
        self.assertEqual(strip.property("height"), preview.property("height"))

        QQmlExpression(engine.rootContext(), field, "openPicker()").evaluate()
        APP.processEvents()
        dialog = root.findChild(QObject, "baitPickerDialog")
        self.assertTrue(dialog.property("visible"))
        self.assertEqual(dialog.property("title"), "Vybrat návnady")
        options = dialog.property("mergedOptions").toVariant()
        self.assertEqual(len(options), 16)
        labels = {item["key"]: item["label"] for item in options}
        self.assertEqual(labels["fish"], "Ryby")
        self.assertEqual(labels["monster"], "Monstrum")
        toggle = root.findChild(QObject, "baitPickerToggleAll")
        self.assertEqual(toggle.property("text"), "Označit vše")
        self.assertFalse(dialog.property("allChecked"))

        QQmlExpression(engine.rootContext(), dialog, "toggleAll()").evaluate()
        APP.processEvents()
        self.assertTrue(dialog.property("allChecked"))
        self.assertEqual(toggle.property("text"), "Odznačit vše")
        QQmlExpression(engine.rootContext(), dialog, "toggleAll()").evaluate()
        APP.processEvents()
        self.assertFalse(dialog.property("allChecked"))
        self.assertEqual(toggle.property("text"), "Označit vše")

        QQmlExpression(engine.rootContext(), dialog, "setItemChecked('monster', true)").evaluate()
        APP.processEvents()
        apply = root.findChild(QObject, "baitPickerApply")
        QMetaObject.invokeMethod(apply, "click")
        APP.processEvents()
        self.assertFalse(dialog.property("visible"))
        self.assertEqual(field.property("previewText"), "Monstrum")
        self.assertFalse(field.property("inherited"))
        self.assertTrue(field.property("canReset"))
        self.assertEqual(preview_after.property("text"), "Běžné: 22–36 FB")

        QMetaObject.invokeMethod(field, "reset")
        APP.processEvents()
        self.assertEqual(field.property("previewText"), "Těsta, Hmyz")
        self.assertTrue(field.property("inherited"))
        self.assertFalse(field.property("canReset"))
        self.assertEqual(preview_after.property("text"), "Běžné: 11–18 FB")

        QQmlExpression(engine.rootContext(), field, "openPicker()").evaluate()
        APP.processEvents()
        QQmlExpression(engine.rootContext(), dialog, "setItemChecked('monster', true)").evaluate()
        APP.processEvents()
        cancel = root.findChild(QObject, "baitPickerCancel")
        QMetaObject.invokeMethod(cancel, "click")
        APP.processEvents()
        self.assertEqual(field.property("previewText"), "Těsta, Hmyz")
        self.assertTrue(field.property("inherited"))
        self.assertEqual(preview_after.property("text"), "Běžné: 11–18 FB")

        self.assertTrue(self.market.saveEstimateException(17, {"baits": ["mystery_bait"]}))
        pump(lambda: not self.market.busy)
        QQmlExpression(engine.rootContext(), editor, "loadFish(17)").evaluate()
        APP.processEvents()
        self.assertEqual(field.property("previewText"), "Mystery Bait")
        QQmlExpression(engine.rootContext(), field, "openPicker()").evaluate()
        APP.processEvents()
        options = dialog.property("mergedOptions").toVariant()
        self.assertEqual(len(options), 17)
        self.assertEqual(options[-1], {"key": "mystery_bait", "label": "Mystery Bait"})
        QMetaObject.invokeMethod(cancel, "click")
        APP.processEvents()
        self.assertTrue(self.market.deleteEstimateException(17))
        pump(lambda: not self.market.busy)

        engine.deleteLater()
        APP.processEvents()

    def test_exception_bait_picker_keeps_width_and_resets_to_defaults(self) -> None:
        from PySide6.QtCore import QMetaObject
        from PySide6.QtQml import QQmlExpression

        engine, root = self.open_exception_ui()
        editor = root.findChild(QObject, "exceptionEditor")
        field = root.findChild(QObject, "exceptionBaits")
        preview = root.findChild(QObject, "exceptionBaitsPreview")
        QQmlExpression(engine.rootContext(), editor, "loadFish(17)").evaluate()
        QMetaObject.invokeMethod(editor, "open")
        pump(lambda: editor.property("width") >= 839)
        APP.processEvents()
        for name, width in {
            "exceptionBaseInput": 324,
            "exceptionFactorInput": 288,
            "exceptionLocationsPreview": 257,
            "exceptionBaitsPreview": 258,
            "exceptionLocationFactorInput": 257,
            "exceptionRangeLowInput": 257,
            "exceptionRangeInput": 257,
            "exceptionShinyInput": 257,
        }.items():
            item = root.findChild(QObject, name)
            self.assertIsNotNone(item, name)
            self.assertEqual(item.property("width"), width, name)
        initial_width = preview.property("width")

        QQmlExpression(engine.rootContext(), field, "openPicker()").evaluate()
        APP.processEvents()
        dialog = root.findChild(QObject, "baitPickerDialog")
        QQmlExpression(engine.rootContext(), dialog, "toggleAll()").evaluate()
        APP.processEvents()
        apply = root.findChild(QObject, "baitPickerApply")
        QMetaObject.invokeMethod(apply, "click")
        APP.processEvents()
        self.assertEqual(preview.property("width"), initial_width)
        self.assertTrue(field.property("previewText").startswith("Těsta, Hmyz"))
        QMetaObject.invokeMethod(field, "reset")
        APP.processEvents()

        QQmlExpression(engine.rootContext(), field, "openPicker()").evaluate()
        APP.processEvents()
        QQmlExpression(engine.rootContext(), dialog, "setItemChecked('monster', true)").evaluate()
        APP.processEvents()
        reset = root.findChild(QObject, "baitPickerReset")
        self.assertIsNotNone(reset)
        self.assertEqual(reset.property("text"), "Obnovit")
        QMetaObject.invokeMethod(reset, "click")
        APP.processEvents()
        self.assertTrue(dialog.property("visible"))
        checked = dialog.property("checkedMap").toVariant()
        self.assertEqual(sorted(key for key, value in checked.items() if value),
                         ["dough", "insects"])
        self.assertFalse(dialog.property("allChecked"))
        QMetaObject.invokeMethod(apply, "click")
        APP.processEvents()
        self.assertEqual(field.property("previewText"), "Těsta, Hmyz")
        self.assertTrue(field.property("inherited"))
        self.assertFalse(dialog.property("visible"))

        engine.deleteLater()
        APP.processEvents()

    def test_exception_location_picker_selects_locations(self) -> None:
        from PySide6.QtCore import QMetaObject
        from PySide6.QtQml import QQmlExpression

        engine, root = self.open_exception_ui()
        editor = root.findChild(QObject, "exceptionEditor")
        field = root.findChild(QObject, "exceptionLocations")
        QQmlExpression(engine.rootContext(), editor, "loadFish(17)").evaluate()
        APP.processEvents()
        fish_locations = [str(location) for location in self.market.exceptionFor(17)["locationsDefault"]]
        option_keys = [item["key"] for item in field.property("options")]
        # Every location is offered, not just the ones the fish lives in by default.
        self.assertEqual(len(option_keys), 24)
        # World map first, then hidden places, tournaments, club and home.
        self.assertLess(option_keys.index("12"), option_keys.index("101"))
        self.assertLess(option_keys.index("101"), option_keys.index("201"))
        self.assertLess(option_keys.index("201"), option_keys.index("112"))
        self.assertLess(option_keys.index("112"), option_keys.index("300"))
        outside = next(key for key in option_keys if key not in fish_locations)
        QQmlExpression(engine.rootContext(), field, "openPicker()").evaluate()
        APP.processEvents()
        dialog = root.findChild(QObject, "locationPickerDialog")
        self.assertEqual(dialog.property("title"), "Vybrat lokace")
        QQmlExpression(engine.rootContext(), dialog, f"setItemChecked('{outside}', true)").evaluate()
        APP.processEvents()
        QMetaObject.invokeMethod(root.findChild(QObject, "locationPickerApply"), "click")
        APP.processEvents()
        self.assertFalse(field.property("inherited"))
        engine.deleteLater()
        APP.processEvents()

    def test_exception_location_outside_defaults_changes_estimate(self) -> None:
        self.start()
        self.assertNotIn(9, self.market.exceptionFor(17)["locationsDefault"])
        self.assertTrue(self.market.saveEstimateException(17, {"locations": [9]}))
        pump(lambda: not self.market.busy)
        self.assertEqual(self.market.exceptionFor(17)["locations"], [9])
        # Thombani Town has its own multiplier, so the estimate moves with it.
        self.assertEqual(self.market.catalog.custom_values[17], (29, 47))

    def test_exception_bait_picker_applies_monster_for_a_builtin_exception(self) -> None:
        from PySide6.QtCore import QMetaObject
        from PySide6.QtQml import QQmlExpression

        engine, root = self.open_exception_ui()
        editor = root.findChild(QObject, "exceptionEditor")
        field = root.findChild(QObject, "exceptionBaits")
        badge = root.findChild(QObject, "exceptionBadge")
        preview_after = root.findChild(QObject, "exceptionPreviewAfter")
        QQmlExpression(engine.rootContext(), editor, "loadFish(184)").evaluate()
        APP.processEvents()
        self.assertEqual(field.property("previewText"), "Těsta, Hmyz")
        self.assertEqual(badge.property("state"), "builtin")

        QQmlExpression(engine.rootContext(), field, "openPicker()").evaluate()
        APP.processEvents()
        dialog = root.findChild(QObject, "baitPickerDialog")
        QQmlExpression(engine.rootContext(), dialog, "setItemChecked('dough', false)").evaluate()
        QQmlExpression(engine.rootContext(), dialog, "setItemChecked('insects', false)").evaluate()
        QQmlExpression(engine.rootContext(), dialog, "setItemChecked('monster', true)").evaluate()
        APP.processEvents()
        apply = root.findChild(QObject, "baitPickerApply")
        QMetaObject.invokeMethod(apply, "click")
        APP.processEvents()
        self.assertEqual(field.property("previewText"), "Monstrum")
        self.assertFalse(field.property("inherited"))
        self.assertEqual(badge.property("state"), "builtin_fixed")
        self.assertEqual(preview_after.property("text"), "Běžné: 44–70 FB")

        QMetaObject.invokeMethod(field, "reset")
        APP.processEvents()
        self.assertEqual(field.property("previewText"), "Těsta, Hmyz")
        self.assertTrue(field.property("inherited"))
        self.assertEqual(badge.property("state"), "builtin")
        self.assertEqual(preview_after.property("text"), "Běžné: 22–35 FB")

        engine.deleteLater()
        APP.processEvents()

    def test_export_choice_and_exception_import_conflict_dialog(self) -> None:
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
        range_row = root.findChild(QObject, "exportRangeRow")
        export_from = root.findChild(QObject, "exportFromField")
        export_to = root.findChild(QObject, "exportToField")
        merge_check = root.findChild(QObject, "mergeHistoryCheck")
        confirm_text = root.findChild(QObject, "restoreConfirmText")
        for item in (range_row, export_from, export_to, merge_check, confirm_text):
            self.assertIsNotNone(item)
        QMetaObject.invokeMethod(choice, "open")
        APP.processEvents()
        self.assertTrue(choice.property("visible"))
        self.assertLess(range_row.property("y"),
                        root.findChild(QObject, "exportPricesChoice").property("y"))
        self.assertLess(root.findChild(QObject, "exportPricesNote").property("y"),
                        range_row.property("y"))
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
                        merge_check.property("y"))
        self.assertLess(merge_check.property("y"),
                        root.findChild(QObject, "importPricesChoice").property("y"))
        self.assertLess(root.findChild(QObject, "importExceptionsNote").property("y"),
                        root.findChild(QObject, "importExceptionsChoice").property("y"))
        QMetaObject.invokeMethod(import_choice, "close")
        APP.processEvents()

        # The merge option is on by default and drives the restore confirmation.
        self.assertTrue(merge_check.property("checked"))
        self.assertTrue(root.property("mergeHistory"))
        self.assertEqual(confirm_text.property("text"),
                         self.market.words["restore_merge_confirm"])
        QMetaObject.invokeMethod(merge_check, "click")
        APP.processEvents()
        self.assertFalse(root.property("mergeHistory"))
        self.assertEqual(confirm_text.property("text"), self.market.words["restore_confirm"])
        QMetaObject.invokeMethod(merge_check, "click")
        APP.processEvents()
        self.assertTrue(root.property("mergeHistory"))

        self.assertTrue(self.market.saveEstimateException(17, {"location_factor": 1.5}))
        pump(lambda: not self.market.busy)
        path = self.base / "exceptions.json"
        self.market.fileAction("export_exceptions", QUrl.fromLocalFile(str(path)))
        pump(lambda: not self.market.busy)
        self.assertEqual(read_exception_export(path)[17]["location_factor"], 1.5)
        dialog = root.findChild(QObject, "exceptionImportConflictDialog")
        keep = root.findChild(QObject, "exceptionImportKeep")
        self.assertIsNotNone(dialog)
        self.assertIsNotNone(keep)

        self.assertTrue(self.market.deleteEstimateException(17))
        pump(lambda: not self.market.busy)
        self.market.importExceptions(QUrl.fromLocalFile(str(path)))
        pump(lambda: not self.market.busy)
        self.assertFalse(dialog.property("visible"))
        self.assertEqual(self.market.exceptionFor(17)["location_factor"], 1.5)

        self.assertTrue(self.market.saveEstimateException(17, {"location_factor": 2.0}))
        pump(lambda: not self.market.busy)
        self.market.importExceptions(QUrl.fromLocalFile(str(path)))
        pump(lambda: not self.market.busy)
        self.assertTrue(dialog.property("visible"))
        self.assertEqual(dialog.property("conflictCount"), 1)
        QMetaObject.invokeMethod(keep, "click")
        pump(lambda: not self.market.busy)
        self.assertFalse(dialog.property("visible"))
        self.assertEqual(self.market.exceptionFor(17)["location_factor"], 2.0)
        engine.deleteLater()
        APP.processEvents()

    def test_export_range_and_merge_restore_reach_the_job(self) -> None:
        self.start()
        with patch.object(self.market, "_job", return_value=True) as job:
            self.market.setExportRange("2026-01-01", "2026-01-31")
            self.market.fileAction("export", QUrl.fromLocalFile("/tmp/prices.json"))
            job.assert_called_once_with(
                "export", Path("/tmp/prices.json"), "2026-01-01", "2026-01-31")
            job.reset_mock()
            self.market.setExportRange("", "")
            self.market.fileAction("export", QUrl.fromLocalFile("/tmp/all.json"))
            job.assert_called_once_with("export", Path("/tmp/all.json"))
            job.reset_mock()
            self.market.restoreBackup(QUrl.fromLocalFile("/tmp/backup.json"), True)
            job.assert_called_once_with("restore", Path("/tmp/backup.json"), True)

    def test_language_combo_keeps_the_selected_language_first(self) -> None:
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

    def test_update_cooldown_blocks_repeated_requests(self) -> None:
        self.start()
        now = [1000.0]
        calls = []

        def job(action: str, *args: object) -> bool:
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

    def test_sync_catalog_adds_new_fish(self) -> None:
        jobs.prepare(self.database)
        names = {9999: ("Nová ryba", "New fish")}
        meta = {9999: (5, 0)}
        factors = {606: 0.01, 9999: 0.5}
        baits = {9999: ("fish", "lures")}
        sizes = {9999: (30, 60, 120)}
        locations = {1: ("Laketown", 0)}
        fish_locations = {9999: (1,)}
        with patch("fishao_market.sources.fetch_catalog_details",
                   return_value=(names, meta, factors, baits, sizes, locations, fish_locations)):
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
            self.assertEqual(store.fish_sizes()[9999], (30, 60, 120))
            self.assertEqual(store.fish_locations()[9999], (1,))
            row = {item.id: item for item in store.summaries(0)}[9999]
            self.assertEqual(row.days, 0)

        # The Tracker does not know the new fish yet; that must not block its estimates.
        def fake_estimates(ids: set[int], optional: Iterable[int] = ()) -> Estimates:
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

    def test_sync_catalog_updates_existing_fish_without_touching_history(self) -> None:
        jobs.prepare(self.database)
        with closing(Store(self.database, read_only=True)) as store:
            before = store.fish_history(17, 0).observations
        names = {17: ("Hořavka nová", "New bitterling")}
        meta = {17: (3, 20)}
        baits = {17: ("dough",)}
        locations = {1: ("Laketown", 0), 8: ("Seagull Harbor", 60)}
        fish_locations = {17: (8,)}
        with patch("fishao_market.sources.fetch_catalog_details",
                   return_value=(names, meta, {}, baits, {17: (20, 50, 100)},
                                 locations, fish_locations)):
            result = jobs.run_job(self.database, "sync_catalog", (False, True))
        self.assertFalse(result.failed)
        self.assertEqual(dict(result.messages)["sync_updated"], {"count": 1})
        with closing(Store(self.database, read_only=True)) as store:
            self.assertEqual(store.fish_history(17, 0).observations, before)
            self.assertEqual({row.id: row for row in store.summaries(0)}[17].name_cs, "Hořavka nová")
            self.assertEqual(store.fish_meta()[17], (3, 20))
            self.assertEqual(store.fish_baits()[17], ("dough",))
            self.assertEqual(store.fish_locations()[17], (8,))

    def test_tracker_options_only_request_selected_parts(self) -> None:
        jobs.prepare(self.database)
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

    def test_sync_catalog_defers_new_fish_when_today_prices_fail(self) -> None:
        jobs.prepare(self.database)
        with closing(Store(self.database)) as store:
            ids = store.ids()
            store.add_market(MarketSnapshot(
                "2026-11-27", "2026-11-27T12:00:00+00:00",
                {fish: (10, 30) for fish in ids},
            ))
        with patch("fishao_market.ui.jobs.datetime", FridayDatetime), \
             patch("fishao_market.sources.fetch_catalog_details",
                   return_value=({9999: ("Nová ryba", "New fish")}, {9999: (5, 0)}, {}, {},
                                 {9999: (10, 20, 30)}, {1: ("Laketown", 0)}, {9999: (1,)})), \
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

    def test_detail_always_shows_the_full_history_and_close_keeps_selection(self) -> None:
        self.add_history()
        self.start()
        self.market.setStatsStart("")
        pump(lambda: not self.market.busy)
        self.market.setShowDefaultEstimate(True)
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
        self.assertTrue(self.market.saveCustomEstimate(
            1.0, 5, 15, 40, 120, 400, 40, 0.6, 1.5, 3.0, {"monster": 2.0}))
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

    def test_estimate_exception_changes_custom_only(self) -> None:
        self.start()
        self.assertEqual(self.market.catalog.custom_values[184], (22, 35))
        self.assertEqual(self.market.catalog.rows[184].estimate, (22, 35))
        self.assertIn(184, [row["fishId"] for row in self.market.estimateExceptions])
        options = {row["fishId"]: row for row in self.market.exceptionFishOptions}
        self.assertTrue(options[184]["builtin"])
        self.assertFalse(options[184]["custom"])
        self.assertEqual(options[184]["state"], "builtin")
        info = self.market.exceptionFor(184)
        self.assertEqual(info["location_factor"], 2.0)
        self.assertEqual(info["location_factorDefault"], 1.0)
        self.assertEqual(info["location_factorReset"], 2.0)
        self.assertEqual(info["location_factorMode"], "builtin")
        self.assertEqual(info["location_factorResetMode"], "builtin")
        self.assertEqual(info["effective_from"], "2026-12-19")
        self.assertEqual(info["effective_fromDefault"], "")
        self.assertEqual(info["effective_fromReset"], "2026-12-19")
        self.assertEqual(info["effective_fromMode"], "builtin")
        self.assertEqual(info["state"], "builtin")
        self.assertTrue(info["builtin"])
        self.assertFalse(info["hasUser"])
        rows_before = {row["fishId"]: row for row in self.market.estimateExceptions}
        self.assertIn("od 19-12-2026", rows_before[184]["summary"])
        preview = self.market.exceptionPreview(184, {"location_factor": 2.5})
        self.assertEqual(preview["default"], "27–44 FB")
        self.assertEqual(preview["shinyDefault"], "81–132 FB")
        self.assertEqual((preview["before"], preview["after"]), ("22–35 FB", "27–44 FB"))
        self.assertEqual(preview["state"], "builtin_fixed")
        self.assertEqual(
            self.market.exceptionPreview(184, {"location_factor": 2.5})["after"], "27–44 FB")
        self.assertTrue(self.market.saveEstimateException(
            184, {"location_factor": 2.5, "description": "test"}))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(184)
        self.assertTrue(info["builtin"])
        self.assertTrue(info["hasUser"])
        self.assertEqual(info["location_factor"], 2.5)
        self.assertEqual(info["location_factorDefault"], 1.0)
        self.assertEqual(info["location_factorReset"], 2.0)
        self.assertEqual(info["location_factorMode"], "fixed")
        self.assertEqual(info["state"], "builtin_fixed")
        rows = {row["fishId"]: row for row in self.market.estimateExceptions}
        self.assertTrue(rows[184]["builtin"])
        self.assertTrue(rows[184]["custom"])
        self.assertEqual(rows[184]["state"], "builtin_fixed")
        self.assertEqual(self.market.catalog.custom_values[184], (27, 44))
        self.assertEqual(self.market.catalog.rows[184].estimate, (22, 35))
        self.assertTrue(self.market.deleteEstimateException(184))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(184)
        self.assertTrue(info["builtin"])
        self.assertFalse(info["hasUser"])
        self.assertEqual(info["location_factor"], 2.0)
        self.assertEqual(info["location_factorDefault"], 1.0)
        self.assertEqual(info["location_factorReset"], 2.0)
        self.assertEqual(info["location_factorMode"], "builtin")
        self.assertEqual(info["state"], "builtin")
        self.assertEqual(self.market.catalog.custom_values[184], (22, 35))

    def test_user_exception_baits_are_localized_saved_and_pruned(self) -> None:
        self.start()
        options = {item["key"]: item["label"] for item in self.market.baitOptions}
        self.assertEqual(len(options), 16)
        self.assertEqual(options["monster"], "Monstrum")
        info = self.market.exceptionFor(17)
        self.assertEqual((info["baits"], info["baitsDefault"], info["baitsReset"]),
                         (["dough", "insects"], ["dough", "insects"], ["dough", "insects"]))
        self.assertEqual(info["baitsMode"], "default")

        self.assertTrue(self.market.saveEstimateException(17, {"baits": ["monster"]}))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(17)
        self.assertEqual(info["baits"], ["monster"])
        self.assertEqual(info["baitsMode"], "fixed")
        self.assertTrue(info["hasUser"])
        self.assertEqual(self.market.catalog.custom_values[17], (22, 36))
        rows = {row["fishId"]: row for row in self.market.estimateExceptions}
        self.assertIn("návnady Monstrum", rows[17]["summary"])

        self.assertTrue(self.market.saveEstimateException(17, {"baits": []}))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(17)
        self.assertEqual(info["baits"], [])
        self.assertEqual(info["baitsMode"], "fixed")
        rows = {row["fishId"]: row for row in self.market.estimateExceptions}
        self.assertIn("návnady žádné", rows[17]["summary"])

        self.assertTrue(self.market.saveEstimateException(17, {"baits": ["dough", "insects"]}))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(17)
        self.assertFalse(info["hasUser"])
        self.assertEqual(info["baitsMode"], "default")

    def test_invalid_merged_range_is_rejected(self) -> None:
        self.start()
        self.assertEqual(self.market.exceptionPreview(17, {"range_low": 5}), {})
        self.assertFalse(self.market.saveEstimateException(17, {"range_low": 5}))
        self.assertFalse(self.market.exceptionFor(17)["hasUser"])

    def test_exception_size_fields_are_editable_and_validated(self) -> None:
        self.start()
        info = self.market.exceptionFor(17)
        self.assertEqual((info["size_min"], info["size_avg"], info["size_max"]), (4, 6, 9))
        self.assertEqual(info["size_minMode"], "default")
        # One overridden bound is checked against the inherited triple.
        self.assertEqual(self.market.exceptionPreview(17, {"size_min": 20}), {})
        self.assertFalse(self.market.saveEstimateException(17, {"size_min": 20}))
        self.assertTrue(self.market.saveEstimateException(
            17, {"size_min": 2, "size_avg": 7, "size_max": 30}))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(17)
        self.assertEqual((info["size_min"], info["size_avg"], info["size_max"]), (2, 7, 30))
        self.assertEqual(info["size_minMode"], "fixed")
        rows = {row["fishId"]: row for row in self.market.estimateExceptions}
        self.assertIn("min 2 cm", rows[17]["summary"])
        # Values equal to the inherited triple are pruned again.
        self.assertTrue(self.market.saveEstimateException(
            17, {"size_min": 4, "size_avg": 6, "size_max": 9}))
        pump(lambda: not self.market.busy)
        self.assertFalse(self.market.exceptionFor(17)["hasUser"])

    def test_default_equal_values_are_not_stored(self) -> None:
        self.start()
        defaults = self.market.exceptionFor(17)
        self.assertTrue(self.market.saveEstimateException(17, {
            "rating": defaults["ratingDefault"],
            "base": defaults["baseDefault"],
            "locations": defaults["locationsDefault"],
            "location_factor": defaults["location_factorDefault"],
        }))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(17)
        self.assertFalse(info["hasUser"])
        self.assertEqual(info["ratingMode"], "default")
        self.assertEqual(info["baseMode"], "default")
        self.assertEqual(info["locationsMode"], "default")
        self.assertEqual(info["location_factorMode"], "default")

        self.assertTrue(self.market.saveEstimateException(184, {"location_factor": 2.0}))
        pump(lambda: not self.market.busy)
        self.assertFalse(self.market.exceptionFor(184)["hasUser"])

        # 1 means "no custom multiplier" and overrides the built-in 2.0 back to
        # the fish's Seagull Harbor location (2.5).
        self.assertTrue(self.market.saveEstimateException(184, {"location_factor": 1.0}))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(184)
        self.assertTrue(info["hasUser"])
        self.assertEqual(info["location_factor"], 1.0)
        self.assertEqual(info["location_factorMode"], "fixed")
        self.assertEqual(self.market.catalog.custom_values[184], (27, 44))

        self.assertTrue(self.market.saveEstimateException(184, {"location_factor": 2.5}))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(184)
        self.assertTrue(info["hasUser"])
        self.assertEqual(info["location_factor"], 2.5)
        self.assertEqual(info["location_factorMode"], "fixed")

    def test_monster_bait_scales_default_estimate(self) -> None:
        self.start()
        roles = {name: role for role, name in self.market.catalog._roles.items()}

        def text(name: str, fish_id: int) -> object:
            index = self.market.catalog.index(self.market.catalog.indexOf(fish_id))
            return self.market.catalog.data(index, roles[name])

        self.assertEqual(text("estimateText", 1000), "576–936 FB")
        self.assertEqual(text("customText", 1000), "576–936 FB")
        self.open_fish(1000)
        self.assertEqual(self.market.history.data.estimate, (576, 936))
        self.assertEqual(self.market.history.custom_estimate, (576, 936))
        self.assertEqual(self.market.detailBaits, "Monstrum")
        self.assertEqual(self.market.detailLocations, "Club area (Slaný rybník)")
        self.assertEqual(self.market.detailSize, "502–730 cm (Ø 640)")

    def test_detail_shows_the_within_rarity_multiplier(self) -> None:
        self.start()
        self.open_fish(606)
        self.assertEqual(self.market.detailRating, 4)
        self.assertAlmostEqual(self.market.detailFactor, 0.01)
        self.assertEqual(self.market.detailRarityNote, "100× vzácnější")
        self.assertEqual(self.market.detailBaits, "Ryby, Hmyz")
        self.assertEqual(self.market.detailSize, "13–80 cm (Ø 48)")
        self.assertEqual(self.market.history.data.estimate, (8_600, 14_000))
        custom = self.market.catalog.custom_values[606]
        self.assertEqual(custom, (8_600, 14_000))

    def test_stats_start_filters_detail_statistics_and_marks_chart(self) -> None:
        self.add_history()
        self.start()
        self.market.setStatsStart("2026-11-16")
        pump(lambda: not self.market.busy)
        self.open_fish(17)
        history = self.market.history
        with closing(Store(self.database, read_only=True)) as store:
            prices = [
                row.price for row in store.fish_history(17, 0).observations
                if row.day >= "2026-11-16"
            ]
        self.assertEqual((history.observed, history.typical), price_stats(prices))
        frame = history.frame(800)
        self.assertIn("statsLine", frame)
        self.assertIn("16-11-2026", frame["statsLine"]["label"])
        self.market.setStatsStart("")
        pump(lambda: not self.market.busy)
        pump(lambda: not self.market.historyLoading
             and bool(history.frame(800).get("runs"))
             and not history.frame(800).get("statsLine"))
        self.assertFalse(history.frame(800)["statsLine"])

    def test_exception_effective_from_editor_and_chart_split(self) -> None:
        from datetime import UTC, datetime, timedelta
        from PySide6.QtCore import QMetaObject
        from PySide6.QtQml import QQmlExpression
        from fishao_market.store import FishHistory, Observation
        from fishao_market.ui.history import History

        self.start()
        # Reject future dates on save.
        future = (datetime.now(UTC).date() + timedelta(days=2)).isoformat()
        self.assertFalse(self.market.saveEstimateException(17, {"effective_from": future}))
        self.assertTrue(self.market.failed)
        self.assertIn("budoucnosti", self.market.status)

        # QML editor shows built-in date on Flying Fish and resets to empty.
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        root = engine.rootObjects()[0]
        editor = root.findChild(QObject, "exceptionEditor")
        effective_field = root.findChild(QObject, "exceptionEffectiveFrom")
        self.assertIsNotNone(effective_field)
        QQmlExpression(engine.rootContext(), editor, "loadFish(184)").evaluate()
        APP.processEvents()
        self.assertEqual(effective_field.property("value"), "2026-12-19")
        self.assertEqual(effective_field.property("resetValue"), "2026-12-19")
        self.assertEqual(effective_field.property("defaultValue"), "")
        self.assertTrue(effective_field.property("inherited"))
        self.assertTrue(effective_field.property("canReset"))
        QMetaObject.invokeMethod(effective_field, "reset")
        APP.processEvents()
        self.assertEqual(effective_field.property("value"), "")
        self.assertFalse(effective_field.property("inherited"))
        self.assertFalse(effective_field.property("canReset"))
        engine.deleteLater()
        APP.processEvents()

        # Clearing a built-in date persists as a user override and restores cleanly.
        self.assertTrue(self.market.saveEstimateException(184, {"effective_from": ""}))
        pump(lambda: not self.market.busy)
        info = self.market.exceptionFor(184)
        self.assertEqual(info["effective_from"], "")
        self.assertEqual(info["effective_fromMode"], "fixed")
        self.assertTrue(info["hasUser"])
        self.assertEqual(info["state"], "builtin_fixed")
        self.assertTrue(self.market.deleteEstimateException(184))
        pump(lambda: not self.market.busy)
        self.assertEqual(self.market.exceptionFor(184)["effective_from"], "2026-12-19")

        # History splits bands, overrides statsLine and switches hover by x.
        history = History()
        history.set_stats_start("2026-12-14")
        history.load(
            FishHistory((
                Observation("2026-12-17", 10, "manual"),
                Observation("2026-12-18", 20, "manual"),
                Observation("2026-12-19", 30, "manual"),
                Observation("2026-12-21", 40, "manual"),
            ), (22, 35)),
            custom=(22, 35),
            exception_from="2026-12-19",
            system_exception_from="2026-12-19",
            base_estimate=(27, 44),
            base_custom_estimate=(27, 44),
        )
        self.assertEqual((history.observed, history.typical), ((30, 40), 35))
        frame = history.frame(800)
        self.assertFalse(frame["statsLine"])
        self.assertIn("19-12-2026", frame["exceptionLine"]["label"])
        self.assertEqual(frame["band"], [22, 35])
        self.assertEqual(frame["bandBefore"], [27, 44])
        self.assertEqual(frame["customBand"], [22, 35])
        self.assertEqual(frame["customBandBefore"], [27, 44])
        self.assertAlmostEqual(frame["customBandSplitX"], frame["exceptionLine"]["x"])
        self.assertGreaterEqual(frame["high"], 44)
        # Left of the split reports the pre-exception band; right reports the active band.
        left = history.band_hover(44, 0.5, 0.1)
        self.assertEqual((left["price"], left["edge"]), (44, "top"))
        right = history.band_hover(35, 0.5, 0.8)
        self.assertEqual((right["price"], right["edge"]), (35, "top"))
        # When global stats_start is later than effective_from, statistics use the
        # later date and both lines appear while the exception band stays active.
        history.set_stats_start("2026-12-21")
        self.assertEqual((history.observed, history.typical), (None, 40))
        later_frame = history.frame(800)
        self.assertIn("19-12-2026", later_frame["exceptionLine"]["label"])
        self.assertIn("21-12-2026", later_frame["statsLine"]["label"])
        self.assertEqual(later_frame["customBand"], [22, 35])
        self.assertEqual(later_frame["customBandBefore"], [27, 44])

    def test_chart_scale_covers_the_whole_history_with_stats_start(self) -> None:
        from fishao_market.store import FishHistory, Observation
        from fishao_market.ui.history import History

        history = History()
        history.load(FishHistory((
            Observation("2026-11-10", 100, "manual"),
            Observation("2026-11-11", 100, "manual"),
            Observation("2026-11-20", 10, "manual"),
            Observation("2026-11-21", 10, "manual"),
        ), None), custom=(8, 12))
        history.set_stats_start("2026-11-20")
        # Statistics start narrows observed/typical, but the chart still draws
        # the full history, so the vertical scale must keep the old prices.
        self.assertEqual(history.observed, (10, 10))
        frame = history.frame(800)
        self.assertLessEqual(frame["low"], 10)
        self.assertGreaterEqual(frame["high"], 100)

    def test_default_estimate_is_hidden_until_enabled(self) -> None:
        self.add_history()
        self.start()
        self.open_fish(17)
        history = self.market.history
        self.assertFalse(self.market.showDefaultEstimate)
        self.assertFalse(history.frame(800)["band"])
        self.assertFalse(any(level[1] == "estimate" for level in history.frame(800)["levels"]))
        self.market.setShowDefaultEstimate(True)
        self.assertTrue(self.market.showDefaultEstimate)
        self.assertEqual(history.frame(800)["band"], list(history.data.estimate))
        self.assertTrue(any(level[1] == "estimate" for level in history.frame(800)["levels"]))

    def test_band_hover_labels_and_tracker_preference(self) -> None:
        self.start()
        self.market.setShowDefaultEstimate(True)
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
        self.assertTrue(self.market.saveCustomEstimate(
            1.5, 5, 15, 40, 120, 400, 40, 0.6, 1.5, 3.0, {"monster": 2.0}))
        pump(lambda: not self.market.busy)
        custom = history.custom_estimate
        self.assertNotEqual(custom, estimate)
        high = history.band_hover(custom[1], 0.01)
        self.assertEqual((high["band"], high["edge"]), ("custom", "top"))
        self.assertIn("Horní vlastní odhad", high["label"])
        low = history.band_hover(custom[0], 0.01)
        self.assertEqual((low["band"], low["edge"]), ("custom", "bottom"))
        self.assertIn("Spodní vlastní odhad", low["label"])

    def test_detail_variant_switch_keeps_separate_histories(self) -> None:
        self.add_history()
        self.start()
        self.market.setStatsStart("")
        pump(lambda: not self.market.busy)
        self.open_fish()
        regular = self.market.history.pointCount
        stats = self.market.detailStats
        self.assertEqual(stats["days"], regular)
        self.assertTrue(stats["typicalText"].endswith("FB"))
        self.assertIsNotNone(self.market.history.data.estimate)
        self.market.setDetailVariant(1)
        pump(lambda: not self.market.historyLoading)
        self.assertEqual(self.market.history.pointCount, regular)
        self.assertEqual(self.market.history.data.estimate, (33, 54))
        self.assertTrue(any(item.source == "derived" for item in self.market.history.data.observations))
        self.assertIn("Odvozeno", self.market.history.pick(0.0, 1.0)["source"])
        shiny = self.market.detailStats
        self.assertEqual(shiny["days"], self.market.history.pointCount)
        self.assertEqual(shiny["days"], stats["days"])
        self.market.setDetailVariant(0)
        pump(lambda: not self.market.historyLoading)
        self.assertEqual(self.market.history.pointCount, regular)

    def test_jobs_manual_language_and_tracker_parts(self) -> None:
        jobs.prepare(self.database)
        # manual entry validates the day and stores the price
        out = jobs.run_job(self.database, "manual", (17, "2026-11-11", 0, 33))
        self.assertEqual(out.messages[0][0], "manual_done")
        # a second manual price replaces the own record automatically
        out = jobs.run_job(self.database, "manual", (17, "2026-11-11", 0, 34))
        self.assertEqual(out.messages[0][0], "manual_done")
        with closing(Store(self.database, read_only=True)) as store:
            self.assertEqual(store.observation(17, "2026-11-11", 0), (34, "manual"))
        # deleting removes only the own manual price, a second delete reports none left
        out = jobs.run_job(self.database, "manual_delete", (17, "2026-11-11", 0))
        self.assertEqual(out.messages[0][0], "manual_deleted")
        out = jobs.run_job(self.database, "manual_delete", (17, "2026-11-11", 0))
        self.assertEqual(out.messages[0][0], "manual_delete_none")
        with closing(Store(self.database, read_only=True)) as store:
            self.assertIsNone(store.observation(17, "2026-11-11", 0))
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
        # a Tracker price is protected like a wiki price: manual entry cannot replace it
        with closing(Store(self.database, read_only=True)) as store:
            tracker_price = store.observation(17, "2026-11-25", 0)
        out = jobs.run_job(self.database, "manual", (17, "2026-11-25", 0, 99))
        self.assertEqual(out.messages[0][0], "manual_exists")
        with closing(Store(self.database, read_only=True)) as store:
            self.assertEqual(store.observation(17, "2026-11-25", 0), tracker_price)

    def test_wiki_same_day_refresh_and_catalog_change_message(self) -> None:
        jobs.prepare(self.database)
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

    def test_search_stays_responsive_during_a_slow_tracker_update(self) -> None:
        import threading
        self.start()
        started = threading.Event()
        release = threading.Event()

        def slow_fetch(ids: set[int], months: Iterable[str] = ()) -> TrackerHistory:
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

    def test_chart_scrolls_with_a_fixed_day_width(self) -> None:
        jobs.prepare(self.database)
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

    def test_chart_keeps_scroll_position_when_price_changes(self) -> None:
        jobs.prepare(self.database)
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
        try:
            self.market.openFish(17)
            pump(lambda: not self.market.historyLoading)
            chart = root.findChild(QObject, "historyChart")
            scroller = root.findChild(QObject, "historyScroller")
            self.assertIsNotNone(chart)
            self.assertIsNotNone(scroller)
            assert chart is not None and scroller is not None
            pump(lambda: scroller.property("atXEnd"))
            max_x = chart.property("contentWidth") - scroller.property("width")
            self.assertGreater(max_x, 100)
            target = max_x // 3
            scroller.setProperty("contentX", target)
            APP.processEvents()
            self.assertAlmostEqual(scroller.property("contentX"), target, delta=1)

            # Adding a price reloads the same fish: the position must stay put.
            self.market.manual(17, 0, "2026-03-10", "42")
            pump(lambda: not self.market.busy and not self.market.historyLoading)
            APP.processEvents()
            self.assertAlmostEqual(scroller.property("contentX"), target, delta=1)

            # Deleting it afterwards likewise keeps the position.
            self.market.deleteManualPrice(17, 0, "2026-03-10")
            pump(lambda: not self.market.busy and not self.market.historyLoading)
            APP.processEvents()
            self.assertAlmostEqual(scroller.property("contentX"), target, delta=1)

            # Whoever sits at the end stays at the end, so the newest point shows.
            scroller.setProperty("contentX", chart.property("contentWidth"))
            APP.processEvents()
            self.assertTrue(scroller.property("atXEnd"))
            self.market.manual(17, 0, "2026-03-11", "43")
            pump(lambda: not self.market.busy and not self.market.historyLoading)
            APP.processEvents()
            self.assertTrue(scroller.property("atXEnd"))
            expected_end = chart.property("contentWidth") - scroller.property("width")
            self.assertAlmostEqual(scroller.property("contentX"), expected_end, delta=1)
        finally:
            del engine
            pump(lambda: True)

    def test_qml_single_click_opens_the_detail_page_in_the_main_window(self) -> None:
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
        size = root.findChild(QObject, "detailSize")
        self.assertIsNotNone(size)
        self.assertEqual(size.property("text"), self.market.detailSize)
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
        # Tear the engine down cleanly and require zero QML warnings even
        # after teardown (the bindings are guarded against null context).
        engine.deleteLater()
        for _ in range(5):
            APP.processEvents()
            time.sleep(0.01)
        self.assertEqual(problems, [])


    def test_store_theme_and_hud_style_persistence_and_rejection(self) -> None:
        jobs.prepare(self.database)
        with closing(Store(self.database)) as store:
            for theme in THEMES:
                self.assertEqual(store.set_theme(theme), theme)
                self.assertEqual(store.setting("theme"), theme)
            for style in HUD_STYLES:
                self.assertEqual(store.set_hud_style(style), style)
                self.assertEqual(store.setting("hud_style"), style)
            for invalid in ("neon", "", None, 42):
                with self.assertRaises(StoreError, msg=repr(invalid)):
                    store.set_theme(invalid)
                with self.assertRaises(StoreError, msg=repr(invalid)):
                    store.set_hud_style(invalid)
            # Rejected values must not overwrite the last valid settings.
            self.assertEqual(store.setting("theme"), THEMES[-1])
            self.assertEqual(store.setting("hud_style"), HUD_STYLES[-1])
        with closing(Store(self.database, read_only=True)) as store:
            self.assertEqual(store.setting("theme"), THEMES[-1])
            self.assertEqual(store.setting("hud_style"), HUD_STYLES[-1])

    def test_validate_backup_theme_and_hud_style_compatibility(self) -> None:
        def backup(settings: JsonObject) -> JsonObject:
            return {
                "format": 2,
                "catalog": [[17, "Hořavka duhová", "Bitterling"]],
                "estimates": [],
                "wiki_days": [],
                "observations": [],
                "settings": dict(settings),
            }

        # Older backups without theme/hud_style stay valid.
        validate_backup(backup({}))
        validate_backup(backup({"language": "en"}))
        for theme in THEMES:
            validate_backup(backup({"theme": theme}))
        for style in HUD_STYLES:
            validate_backup(backup({"hud_style": style}))
        validate_backup(backup({"theme": "deep_ocean", "hud_style": "corner_gauge"}))
        for bad in ({"theme": "neon"}, {"theme": 42}, {"hud_style": "banner"},
                    {"hud_style": 42}):
            with self.assertRaises(StoreError, msg=repr(bad)):
                validate_backup(backup(bad))

    def test_market_theme_and_hud_style_properties_signals_and_reload(self) -> None:
        self.start()
        market = self.market
        self.assertEqual(market.themeName, DEFAULT_THEME)
        self.assertEqual(market.hudStyle, DEFAULT_HUD_STYLE)
        self.assertEqual(market.shopHud.property("hudStyle"), DEFAULT_HUD_STYLE)

        themes, styles = [], []
        market.themeChanged.connect(lambda: themes.append(market.themeName))
        market.hudStyleChanged.connect(lambda: styles.append(market.hudStyle))

        def wait_setting(key: str, value: str) -> None:
            def done() -> bool:
                try:
                    with closing(Store(self.database, read_only=True)) as store:
                        return store.setting(key) == value
                except Exception:
                    return False
            pump(done)

        market.setTheme("deep_ocean")
        APP.processEvents()
        self.assertEqual(market.themeName, "deep_ocean")
        self.assertEqual(themes, ["deep_ocean"])
        wait_setting("theme", "deep_ocean")

        market.setHudStyle("corner_gauge")
        APP.processEvents()
        self.assertEqual(market.hudStyle, "corner_gauge")
        self.assertEqual(market.shopHud.property("hudStyle"), "corner_gauge")
        self.assertEqual(styles, ["corner_gauge"])
        wait_setting("hud_style", "corner_gauge")

        # Same-value and invalid switches are silent no-ops.
        market.setTheme("deep_ocean")
        market.setTheme("neon")
        market.setHudStyle("corner_gauge")
        market.setHudStyle("bogus")
        APP.processEvents()
        self.assertEqual(themes, ["deep_ocean"])
        self.assertEqual(styles, ["corner_gauge"])
        self.assertEqual(market.themeName, "deep_ocean")
        self.assertEqual(market.hudStyle, "corner_gauge")

        # A fresh Market on the same database restores both settings cleanly.
        second = Market(self.database)
        self.addCleanup(second.shutdown)
        second.start()
        pump(lambda: second.ready)
        self.assertEqual(second.themeName, "deep_ocean")
        self.assertEqual(second.hudStyle, "corner_gauge")
        self.assertEqual(second.shopHud.property("hudStyle"), "corner_gauge")

    def test_settings_dialog_themes_and_overlay_styles_qml_offscreen(self) -> None:
        from PySide6.QtCore import QMetaObject
        from PySide6.QtGui import QColor
        from PySide6.QtQml import QQmlExpression

        self.start()
        engine = QQmlApplicationEngine()
        problems = []
        engine.warnings.connect(lambda warnings: problems.extend(w.toString() for w in warnings))
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        try:
            self.assertTrue(engine.rootObjects(), problems)
            root = engine.rootObjects()[0]
            expected_names = (
                "settingsButton", "settingsDialog",
                "settingsTabBar", "settingsTabStack",
                "settingsTab_appearance", "settingsTab_hud", "settingsTab_sync",
                "appearanceTabFlick", "hudTabFlick", "syncTabFlick",
                "themeOption_deep_ocean", "themeOption_dark_wood", "themeOption_alpine_lake",
                "overlayOption_inline_pills", "overlayOption_corner_gauge",
                "overlayOption_floating_tabs", "overlayOption_side_panel",
                "openAssetsTabButton",
            )
            for name in expected_names:
                self.assertIsNotNone(root.findChild(QObject, name), name)
            dialog = root.findChild(QObject, "settingsDialog")
            tab_bar = root.findChild(QObject, "settingsTabBar")
            tab_stack = root.findChild(QObject, "settingsTabStack")
            open_assets_btn = root.findChild(QObject, "openAssetsTabButton")
            assert dialog is not None and tab_bar is not None and tab_stack is not None
            assert open_assets_btn is not None
            QMetaObject.invokeMethod(dialog, "open")
            APP.processEvents()
            self.assertEqual(int(tab_bar.property("currentIndex")), 0)
            self.assertEqual(int(tab_stack.property("currentIndex")), 0)

            QQmlExpression(engine.rootContext(), dialog, "openTab(1)").evaluate()
            APP.processEvents()
            self.assertEqual(int(tab_bar.property("currentIndex")), 1)
            self.assertEqual(int(tab_stack.property("currentIndex")), 1)

            # Without descriptors, shortcut button in HUD tab switches to Sync & data tab.
            self.assertTrue(bool(open_assets_btn.property("visible")))
            QMetaObject.invokeMethod(open_assets_btn, "clicked")
            APP.processEvents()
            self.assertEqual(int(tab_bar.property("currentIndex")), 2)
            self.assertEqual(int(tab_stack.property("currentIndex")), 2)

            QQmlExpression(engine.rootContext(), dialog, "openTab(0)").evaluate()
            APP.processEvents()
            self.assertEqual(int(tab_stack.property("currentIndex")), 0)

            ground = {"deep_ocean": "#0D1821", "dark_wood": "#1F150E", "alpine_lake": "#F4F7FA"}
            paper = {"deep_ocean": "#13222E", "dark_wood": "#2A1C13", "alpine_lake": "#FFFFFF"}
            for theme in ("deep_ocean", "dark_wood", "alpine_lake"):
                self.market.setTheme(theme)
                APP.processEvents()
                pump(lambda: root.property("color").name() == QColor(ground[theme]).name())
                bg_color, _undefined = QQmlExpression(
                    engine.rootContext(), dialog, "background.color"
                ).evaluate()
                self.assertEqual(bg_color.name(), QColor(paper[theme]).name())
                self.assertEqual(problems, [])

            for style in ("inline_pills", "corner_gauge", "floating_tabs", "side_panel"):
                self.market.setHudStyle(style)
                APP.processEvents()
                self.assertEqual(self.market.hudStyle, style)
                self.assertEqual(self.market.shopHud.property("hudStyle"), style)
                self.assertEqual(problems, [])
            self.assertEqual(problems, [])
        finally:
            engine.deleteLater()
            for _ in range(5):
                APP.processEvents()
                time.sleep(0.01)
            self.assertEqual(problems, [])

    def test_store_hud_opacity_and_auto_arm_persistence_and_rejection(self) -> None:
        jobs.prepare(self.database)
        with closing(Store(self.database)) as store:
            self.assertEqual(store.hud_opacity(), 100)
            self.assertFalse(store.hud_auto_arm())
            for value in (30, 55, 100):
                self.assertEqual(store.set_hud_opacity(value), value)
                self.assertEqual(store.setting("hud_opacity"), str(value))
                self.assertEqual(store.hud_opacity(), value)
            for invalid in (29, 101, 0, -5, "80", 80.0, True, None):
                with self.assertRaises(ValueError, msg=repr(invalid)):
                    store.set_hud_opacity(invalid)
            self.assertEqual(store.hud_opacity(), 100)
            self.assertTrue(store.set_hud_auto_arm(True))
            self.assertEqual(store.setting("hud_auto_arm"), "1")
            self.assertTrue(store.hud_auto_arm())
            self.assertFalse(store.set_hud_auto_arm(False))
            self.assertEqual(store.setting("hud_auto_arm"), "0")
            self.assertFalse(store.hud_auto_arm())
            for invalid in (1, 0, "true", None):
                with self.assertRaises(ValueError, msg=repr(invalid)):
                    store.set_hud_auto_arm(invalid)
            self.assertFalse(store.hud_auto_arm())

    def test_validate_backup_hud_opacity_and_auto_arm(self) -> None:
        def backup(settings: JsonObject) -> JsonObject:
            return {
                "format": 2,
                "catalog": [[17, "Hořavka duhová", "Bitterling"]],
                "estimates": [],
                "wiki_days": [],
                "observations": [],
                "settings": dict(settings),
            }

        validate_backup(backup({}))
        for value in ("30", "55", "100"):
            validate_backup(backup({"hud_opacity": value}))
        for value in ("0", "1"):
            validate_backup(backup({"hud_auto_arm": value}))
        validate_backup(backup({"hud_opacity": "80", "hud_auto_arm": "1"}))
        for bad in ({"hud_opacity": "29"}, {"hud_opacity": "101"}, {"hud_opacity": "abc"},
                    {"hud_opacity": "80.5"}, {"hud_opacity": ""}, {"hud_opacity": 80},
                    {"hud_auto_arm": "2"}, {"hud_auto_arm": "true"}, {"hud_auto_arm": ""},
                    {"hud_auto_arm": True}):
            with self.assertRaises(StoreError, msg=repr(bad)):
                validate_backup(backup(bad))

    def test_market_hud_opacity_preview_persist_auto_arm_and_reset_delegation(self) -> None:
        self.start()
        market = self.market
        self.assertEqual(market.hudOpacity, 100)
        self.assertFalse(market.hudAutoArm)
        self.assertEqual(market.shopHud.property("hudOpacity"), 100)

        opacities, arms = [], []
        market.hudOpacityChanged.connect(lambda: opacities.append(market.hudOpacity))
        market.hudAutoArmChanged.connect(lambda: arms.append(market.hudAutoArm))

        def wait_setting(key: str, value: str) -> None:
            def done() -> bool:
                try:
                    with closing(Store(self.database, read_only=True)) as store:
                        return store.setting(key) == value
                except Exception:
                    return False
            pump(done)

        # Live preview updates the HUD without writing to SQLite.
        market.previewHudOpacity(55)
        APP.processEvents()
        self.assertEqual(market.hudOpacity, 55)
        self.assertEqual(market.shopHud.property("hudOpacity"), 55)
        with closing(Store(self.database, read_only=True)) as store:
            self.assertEqual(store.setting("hud_opacity"), "")
        APP.processEvents()
        time.sleep(0.05)
        APP.processEvents()
        with closing(Store(self.database, read_only=True)) as store:
            self.assertEqual(store.setting("hud_opacity"), "")

        # Clamped preview, then a persisting set.
        market.previewHudOpacity(10)
        self.assertEqual(market.hudOpacity, 30)
        market.setHudOpacity(150)
        APP.processEvents()
        self.assertEqual(market.hudOpacity, 100)
        self.assertEqual(market.shopHud.property("hudOpacity"), 100)
        wait_setting("hud_opacity", "100")
        market.setHudOpacity(60)
        APP.processEvents()
        self.assertEqual(market.hudOpacity, 60)
        wait_setting("hud_opacity", "60")

        market.setHudAutoArm(True)
        APP.processEvents()
        self.assertTrue(market.hudAutoArm)
        self.assertEqual(arms, [True])
        wait_setting("hud_auto_arm", "1")

        # Reset delegates to the HUD service and reports its result.
        calls = []
        with patch.object(market._shop_hud, "resetCaptureSelection",
                          lambda: calls.append(True) or True):
            self.assertTrue(market.resetCaptureSelection())
        self.assertEqual(calls, [True])

        # A fresh Market restores opacity and arms (never starts scanning).
        class FakeHotkey:
            text: str = "Ctrl+Alt+H"
            error: str = ""

            def register(self, callback: Callable[[], None],
                         on_error: Callable[[str], None] | None = None) -> bool:
                return True

            def unregister(self) -> None:
                pass

        with patch("fishao_market.hud.service.create_hotkey_backend", return_value=FakeHotkey()):
            second = Market(self.database)
            self.addCleanup(second.shutdown)
            second.start()
            pump(lambda: second.ready)
        self.assertEqual(second.hudOpacity, 60)
        self.assertTrue(second.hudAutoArm)
        self.assertTrue(second.shopHud.property("enabled"))
        self.assertFalse(second.shopHud.property("scanning"))

    def test_detail_today_text_includes_trend_arrows(self) -> None:
        self.start()
        rising = Fish(2, "Rostoucí", "Rising", (8, 20), (10, 20), 15, 4, "2026-01-04",
                      today=20, previous=10, change=33.3)
        falling = Fish(1, "Klesající", "Falling", (8, 20), (10, 20), 15, 4, "2026-01-04",
                       today=10, previous=20, change=-33.3)
        self.market._rows = ([rising, falling], [])
        self.market._detail = 2
        self.assertEqual(self.market.detailStats["todayText"], "▲ 20 FB")
        self.assertEqual(self.market.detailStats["todayTone"], "up")
        self.market._detail = 1
        self.assertEqual(self.market.detailStats["todayText"], "▼ 10 FB")
        self.assertEqual(self.market.detailStats["todayTone"], "down")

    def test_settings_dialog_hud_controls_and_main_shortcuts_qml_offscreen(self) -> None:
        from PySide6.QtCore import QMetaObject, Qt
        from PySide6.QtQml import QQmlExpression
        from PySide6.QtTest import QTest

        self.start()
        engine = QQmlApplicationEngine()
        problems = []
        engine.warnings.connect(lambda warnings: problems.extend(w.toString() for w in warnings))
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        try:
            self.assertTrue(engine.rootObjects(), problems)
            root = engine.rootObjects()[0]
            dialog = root.findChild(QObject, "settingsDialog")
            slider = root.findChild(QObject, "hudOpacitySlider")
            arm_box = root.findChild(QObject, "hudAutoArmBox")
            reset_button = root.findChild(QObject, "resetCaptureButton")
            legend = root.findChild(QObject, "overlayLegend")
            for obj, name in ((slider, "hudOpacitySlider"), (arm_box, "hudAutoArmBox"),
                              (reset_button, "resetCaptureButton"), (legend, "overlayLegend")):
                self.assertIsNotNone(obj, name)
            self.assertEqual(slider.property("from"), 30)
            self.assertEqual(slider.property("to"), 100)
            self.assertEqual(slider.property("stepSize"), 5)
            self.assertEqual(slider.property("value"), self.market.hudOpacity)
            self.assertEqual(arm_box.property("checked"), self.market.hudAutoArm)
            QMetaObject.invokeMethod(dialog, "open")
            APP.processEvents()
            self.assertEqual(bool(reset_button.property("visible")),
                             bool(self.market.captureResetAvailable))
            self.assertIn("★", legend.property("text"))
            self.assertIn("90", legend.property("text"))
            self.assertEqual(problems, [])

            # Sale high threshold slider (60-100%) updates legend and catalog tone live.
            threshold_slider = root.findChild(QObject, "saleHighThresholdSlider")
            threshold_reset = root.findChild(QObject, "saleHighThresholdResetButton")
            hotkey_value = root.findChild(QObject, "hudHotkeyValue")
            hotkey_reset = root.findChild(QObject, "hudHotkeyResetButton")
            self.assertIsNotNone(threshold_slider)
            self.assertIsNotNone(threshold_reset)
            self.assertIsNotNone(hotkey_value)
            self.assertIsNotNone(hotkey_reset)
            assert threshold_slider is not None and threshold_reset is not None
            assert hotkey_value is not None and hotkey_reset is not None
            self.assertEqual(threshold_slider.property("from"), 60)
            self.assertEqual(threshold_slider.property("to"), 100)
            self.assertEqual(threshold_slider.property("stepSize"), 1)
            self.assertFalse(bool(threshold_reset.property("enabled")))
            self.assertEqual(hotkey_value.property("text"), "Ctrl+Alt+H")
            self.assertFalse(bool(hotkey_reset.property("enabled")))

            # Verify catalog saleTone reacts to threshold changes including 60% (< SALE_MID_THRESHOLD).
            orig_rows = list(self.market.catalog.rows.values())
            fish_row = Fish(9999, "Test", "Test", (10, 110), (10, 110), 60, 2, "2026-01-04", today=70)
            self.market.catalog.replace([fish_row], "cs", 0)
            self.market.setSaleHighThreshold(60)
            pump(lambda: self.market.saleHighThreshold == 60 and not self.market.busy)
            self.assertIn("60", legend.property("text"))
            self.assertTrue(bool(threshold_reset.property("enabled")))
            tone_role = next(r for r, n in self.market.catalog.roleNames().items() if bytes(n) == b"saleTone")
            self.assertEqual(self.market.catalog.data(self.market.catalog.index(0), tone_role), "up")
            self.market.setSaleHighThreshold(75)
            pump(lambda: self.market.saleHighThreshold == 75 and not self.market.busy)
            self.assertEqual(self.market.catalog.data(self.market.catalog.index(0), tone_role), "")
            self.market.resetSaleHighThreshold()
            pump(lambda: self.market.saleHighThreshold == 90 and not self.market.busy)
            self.assertFalse(bool(threshold_reset.property("enabled")))
            self.market.catalog.replace(orig_rows, "cs", 0)

            # Changing and resetting the global HUD shortcut updates Settings UI.
            self.assertTrue(self.market.setHudHotkey("Ctrl+Shift+F9"))
            pump(lambda: self.market.hudHotkey == "Ctrl+Shift+F9" and not self.market.busy)
            self.assertEqual(hotkey_value.property("text"), "Ctrl+Shift+F9")
            self.assertTrue(bool(hotkey_reset.property("enabled")))
            self.assertFalse(self.market.setHudHotkey("A"))
            self.assertEqual(hotkey_value.property("text"), "Ctrl+Shift+F9")
            self.assertTrue(self.market.resetHudHotkey())
            pump(lambda: self.market.hudHotkey == "Ctrl+Alt+H" and not self.market.busy)
            self.assertFalse(bool(hotkey_reset.property("enabled")))

            # Cancelling hotkey capture via Cancel button (real mouse click) and Esc key.
            from PySide6.QtQuick import QQuickItem

            hotkey_field = root.findChild(QObject, "hudHotkeyField")
            capture_btn = root.findChild(QQuickItem, "hudHotkeyCaptureButton")
            hud_tab_btn = root.findChild(QObject, "settingsTab_hud")
            hud_flick = root.findChild(QObject, "hudTabFlick")
            assert hotkey_field is not None and capture_btn is not None
            assert hud_tab_btn is not None and hud_flick is not None
            hud_tab_btn.clicked.emit()
            APP.processEvents()
            hud_flick.setProperty(
                "contentY",
                max(0, float(hud_flick.property("contentHeight")) - float(hud_flick.property("height"))),
            )
            APP.processEvents()
            # Click "Change shortcut" to start, then click "Cancel" with a real mouse press+release.
            center = capture_btn.mapToItem(None, capture_btn.width() / 2, capture_btn.height() / 2)
            QTest.mouseClick(root, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center.toPoint())
            APP.processEvents()
            self.assertTrue(bool(hotkey_field.property("capturing")))
            center = capture_btn.mapToItem(None, capture_btn.width() / 2, capture_btn.height() / 2)
            QTest.mouseClick(root, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, center.toPoint())
            APP.processEvents()
            self.assertFalse(bool(hotkey_field.property("capturing")))
            self.assertTrue(bool(dialog.property("visible")))
            # Start capture again, then press Esc — must cancel capture without closing Settings.
            QMetaObject.invokeMethod(hotkey_field, "startCapture")
            APP.processEvents()
            self.assertTrue(bool(hotkey_field.property("capturing")))
            QTest.keyClick(root, Qt.Key_Escape)
            APP.processEvents()
            self.assertFalse(bool(hotkey_field.property("capturing")))
            self.assertTrue(bool(dialog.property("visible")))
            self.assertEqual(self.market.hudHotkey, "Ctrl+Alt+H")

            # Live preview moves both the controller and the slider binding.
            self.market.previewHudOpacity(55)
            APP.processEvents()
            self.assertEqual(slider.property("value"), 55)

            # Ctrl+, opens settings; Esc must not close a modal dialog.
            QMetaObject.invokeMethod(dialog, "close")
            APP.processEvents()
            QTest.keyClick(root, Qt.Key_Comma, Qt.KeyboardModifier.ControlModifier)
            APP.processEvents()
            self.assertTrue(dialog.property("visible"), problems)
            QQmlExpression(engine.rootContext(), root, "handleEscape()").evaluate()
            APP.processEvents()
            self.assertTrue(dialog.property("visible"))
            QMetaObject.invokeMethod(dialog, "close")
            APP.processEvents()
            self.assertFalse(dialog.property("visible"))

            # Arrow-key navigation moves focus between settings cards.
            QMetaObject.invokeMethod(dialog, "open")
            APP.processEvents()
            from PySide6.QtQuick import QQuickItem
            theme_card = root.findChild(QQuickItem, "themeOption_deep_ocean")
            QQmlExpression(engine.rootContext(), theme_card, "forceActiveFocus()").evaluate()
            APP.processEvents()
            self.assertTrue(theme_card.property("activeFocus"))
            QTest.keyClick(root, Qt.Key_Down)
            APP.processEvents()
            self.assertFalse(theme_card.property("activeFocus"))
            QMetaObject.invokeMethod(dialog, "close")
            APP.processEvents()

            # Ctrl+F with detail open closes it and focuses search.
            self.market.openFish(17)
            pump(lambda: not self.market.historyLoading)
            self.assertEqual(self.market.detailId, 17)
            QTest.keyClick(root, Qt.Key_F, Qt.KeyboardModifier.ControlModifier)
            APP.processEvents()
            self.assertEqual(self.market.detailId, -1)
            search = root.findChild(QObject, "catalogSearch")
            self.assertTrue(search.property("activeFocus"))

            # Esc closes detail first, then clears a non-empty search.
            self.market.openFish(17)
            pump(lambda: not self.market.historyLoading)
            QQmlExpression(engine.rootContext(), root, "handleEscape()").evaluate()
            APP.processEvents()
            self.assertEqual(self.market.detailId, -1)
            search.setProperty("text", "#17")
            APP.processEvents()
            QQmlExpression(engine.rootContext(), root, "handleEscape()").evaluate()
            APP.processEvents()
            self.assertEqual(search.property("text"), "")
            self.assertEqual(problems, [])
        finally:
            engine.deleteLater()
            for _ in range(5):
                APP.processEvents()
                time.sleep(0.01)
            self.assertEqual(problems, [])

    def test_pick_file_fallback_when_kdialog_unavailable(self) -> None:
        fallbacks = []
        self.market.fileDialogFallbackRequested.connect(fallbacks.append)
        _FakeProcess.instances.clear()
        actions = ("export", "export_exceptions", "exceptions_import",
                   "restore", "csv")
        with patch("fishao_market.ui.kde_dialog.is_available", return_value=False), \
                patch("fishao_market.ui.controller.QProcess", _FakeProcess):
            for action in actions:
                self.market.pickFile(action)
        self.assertEqual(fallbacks, list(actions))
        self.assertEqual(_FakeProcess.instances, [])
        # Unknown actions are silent no-ops even when kdialog is available.
        self.assertIsNone(self._begin_pick("bogus"))
        self.assertEqual(fallbacks, list(actions))

    def test_pick_file_dispatches_all_actions(self) -> None:
        self.start()
        fallbacks, restored = [], []
        self.market.fileDialogFallbackRequested.connect(fallbacks.append)
        self.market.restoreChosen.connect(restored.append)
        normal = QProcess.ExitStatus.NormalExit

        # The kdialog child is pinned to the KDE platform theme with the
        # per-theme XDG_CONFIG_HOME (the portal theme must not leak in).
        _FakeProcess.instances.clear()
        with patch.dict(os.environ, {"QT_QPA_PLATFORMTHEME": "xdgdesktopportal"}):
            proc = self._begin_pick("export")
        self.assertEqual(proc.environment_dict()["QT_QPA_PLATFORMTHEME"], "kde")
        proc.emit_finished(1, normal)  # cancel, release the guard

        cases = (
            ("export", b"/tmp/picked-backup\n",
             ("export", Path("/tmp/picked-backup.json"))),
            ("export_exceptions", b"/tmp/picked-exceptions.json\n",
             ("export_exceptions", Path("/tmp/picked-exceptions.json"))),
            ("exceptions_import", b"/tmp/picked-exceptions.json\n",
             ("import_exceptions", Path("/tmp/picked-exceptions.json"), None)),
            ("csv", b"/tmp/picked.csv\n", ("csv", Path("/tmp/picked.csv"))),
        )
        with patch.object(self.market, "_job", return_value=True) as job:
            for action, stdout, expected in cases:
                with self.subTest(action=action):
                    _FakeProcess.instances.clear()
                    proc = self._begin_pick(action)
                    self.assertIsNotNone(proc)
                    self.assertTrue(proc.started)
                    self.assertEqual(proc.program(), "kdialog")
                    joined = " ".join(proc.arguments())
                    flag = ("--getsavefilename" if action in
                            ("export", "export_exceptions")
                            else "--getopenfilename")
                    self.assertIn(flag, joined)
                    child_env = proc.environment_dict()
                    self.assertTrue(child_env["XDG_CONFIG_HOME"]
                                    .endswith("fishao-config-test"))
                    self.assertEqual(child_env["QT_QPA_PLATFORMTHEME"], "kde")
                    self.assertNotIn("KDE_COLOR_SCHEME_PATH", child_env)
                    proc.stdout = stdout
                    proc.emit_finished(0, normal)
                    self.assertIsNone(self.market._file_dialog_process)
                    job.assert_any_call(*expected)
            self.assertEqual(fallbacks, [])
            self.assertEqual(restored, [])
            # Restore goes through the signal (QML confirm dialog), not _job.
            _FakeProcess.instances.clear()
            proc = self._begin_pick("restore")
            proc.stdout = b"/tmp/picked-backup.json\n"
            proc.emit_finished(0, normal)
            self.assertEqual(restored, ["file:///tmp/picked-backup.json"])
            job_actions = [call[0][0] for call in job.call_args_list]
            self.assertNotIn("restore", job_actions)
            self.assertEqual(fallbacks, [])

    def test_pick_file_cancel_is_silent(self) -> None:
        fallbacks = []
        self.market.fileDialogFallbackRequested.connect(fallbacks.append)
        _FakeProcess.instances.clear()
        proc = self._begin_pick("export")
        proc.stdout = b""
        with patch.object(self.market, "_job", return_value=True) as job:
            proc.emit_finished(1, QProcess.ExitStatus.NormalExit)
        job.assert_not_called()
        self.assertEqual(fallbacks, [])
        self.assertIsNone(self.market._file_dialog_process)
        self.assertTrue(proc.deleted)

    def test_pick_file_spawn_failure_falls_back_once(self) -> None:
        fallbacks = []
        self.market.fileDialogFallbackRequested.connect(fallbacks.append)
        _FakeProcess.instances.clear()
        proc = self._begin_pick("csv")
        with patch.object(self.market, "_job", return_value=True) as job:
            proc.emit_error(QProcess.ProcessError.FailedToStart)
            self.assertEqual(fallbacks, ["csv"])
            self.assertIsNone(self.market._file_dialog_process)
            # A late finished() must neither dispatch nor fall back again.
            proc.stdout = b"/tmp/picked.csv\n"
            proc.emit_finished(0, QProcess.ExitStatus.NormalExit)
        job.assert_not_called()
        self.assertEqual(fallbacks, ["csv"])

    def test_pick_file_crash_falls_back_without_dispatch(self) -> None:
        fallbacks, restored = [], []
        self.market.fileDialogFallbackRequested.connect(fallbacks.append)
        self.market.restoreChosen.connect(restored.append)
        _FakeProcess.instances.clear()
        proc = self._begin_pick("restore")
        proc.stdout = b"/tmp/picked-backup.json\n"
        with patch.object(self.market, "_job", return_value=True) as job:
            proc.emit_finished(139, QProcess.ExitStatus.CrashExit)
        job.assert_not_called()
        self.assertEqual(fallbacks, ["restore"])
        self.assertEqual(restored, [])

    def test_pick_file_failed_to_start_deletes_process_once(self) -> None:
        fallbacks = []
        self.market.fileDialogFallbackRequested.connect(fallbacks.append)
        _FakeProcess.instances.clear()
        proc = self._begin_pick("csv")
        deletes = []
        original_delete = proc.deleteLater

        def counting_delete() -> None:
            deletes.append(1)
            original_delete()

        proc.deleteLater = counting_delete
        proc.emit_error(QProcess.ProcessError.FailedToStart)
        # FailedToStart is not followed by finished(); the process must
        # still be released for deletion (no leaked child QProcess).
        self.assertEqual(deletes, [1])
        self.assertTrue(proc.deleted)
        self.assertEqual(fallbacks, ["csv"])
        self.assertIsNone(self.market._file_dialog_process)
        # A late finished() must not delete (or fall back) a second time.
        proc.stdout = b"/tmp/picked.csv\n"
        with patch.object(self.market, "_job", return_value=True) as job:
            proc.emit_finished(0, QProcess.ExitStatus.NormalExit)
        job.assert_not_called()
        self.assertEqual(deletes, [1])
        self.assertEqual(fallbacks, ["csv"])

    def test_pick_file_shutdown_discards_in_flight_dialog(self) -> None:
        variants = (
            ("normal", 0, QProcess.ExitStatus.NormalExit),
            ("crash", 2, QProcess.ExitStatus.CrashExit),
        )
        for name, code, status in variants:
            with self.subTest(variant=name):
                market = Market(self.database)
                self.addCleanup(market.shutdown)
                fallbacks, restored = [], []
                market.fileDialogFallbackRequested.connect(fallbacks.append)
                market.restoreChosen.connect(restored.append)
                _FakeProcess.instances.clear()
                config_dir = self.base / "fishao-config-test"
                with patch("fishao_market.ui.kde_dialog.is_available",
                           return_value=True), \
                        patch("fishao_market.ui.kde_dialog.write_theme_config_dir",
                              return_value=config_dir), \
                        patch("fishao_market.ui.controller.QProcess", _FakeProcess):
                    market.pickFile("restore")
                proc = _FakeProcess.instances[-1]
                proc.stdout = b"/tmp/picked-backup.json\n"
                with patch.object(market, "_job", return_value=True) as job:
                    market.shutdown()
                    self.assertTrue(proc.killed)
                    self.assertTrue(proc.deleted)
                    self.assertIsNone(market._file_dialog_process)
                    # A late finished()/error after shutdown must neither
                    # fall back nor dispatch the picked file.
                    proc.emit_finished(code, status)
                    proc.emit_error(QProcess.ProcessError.FailedToStart)
                job.assert_not_called()
                self.assertEqual(fallbacks, [])
                self.assertEqual(restored, [])

    def test_pick_file_remembers_last_directory(self) -> None:
        self.assertIsNone(self.market._last_dialog_dir)
        _FakeProcess.instances.clear()
        proc = self._begin_pick("export")
        self.assertTrue(any(str(Path.home()) in arg for arg in proc.arguments()))
        with patch.object(self.market, "_job", return_value=True) as job:
            proc.stdout = b"/tmp/fishao-picked/my-backup.json\n"
            proc.emit_finished(0, QProcess.ExitStatus.NormalExit)
        job.assert_called_once_with("export", Path("/tmp/fishao-picked/my-backup.json"))
        self.assertEqual(self.market._last_dialog_dir, Path("/tmp/fishao-picked"))
        _FakeProcess.instances.clear()
        proc2 = self._begin_pick("csv")
        self.assertIn(str(Path("/tmp/fishao-picked")), proc2.arguments())
        proc2.emit_finished(1, QProcess.ExitStatus.NormalExit)

    def test_pick_file_double_open_guard(self) -> None:
        fallbacks = []
        self.market.fileDialogFallbackRequested.connect(fallbacks.append)
        _FakeProcess.instances.clear()
        first = self._begin_pick("export")
        self.market.pickFile("csv")  # ignored while the first picker runs
        self.assertEqual(_FakeProcess.instances, [first])
        self.assertEqual(fallbacks, [])
        self.assertIs(self.market._file_dialog_process, first)
        first.emit_finished(1, QProcess.ExitStatus.NormalExit)
        second = self._begin_pick("csv")
        self.assertEqual(_FakeProcess.instances, [first, second])
        second.emit_finished(1, QProcess.ExitStatus.NormalExit)

    def test_pick_file_theme_config_failure_falls_back(self) -> None:
        fallbacks = []
        self.market.fileDialogFallbackRequested.connect(fallbacks.append)
        _FakeProcess.instances.clear()
        with patch("fishao_market.ui.kde_dialog.is_available", return_value=True), \
                patch("fishao_market.ui.kde_dialog.write_theme_config_dir",
                      side_effect=OSError("disk full")), \
                patch("fishao_market.ui.controller.QProcess", _FakeProcess):
            self.market.pickFile("export")
        self.assertEqual(fallbacks, ["export"])
        self.assertEqual(_FakeProcess.instances, [])

    def test_file_dialog_fallbacks_and_restore_chosen_qml_offscreen(self) -> None:
        from PySide6.QtCore import QMetaObject

        self.start()
        engine = QQmlApplicationEngine()
        problems = []
        engine.warnings.connect(
            lambda warnings: problems.extend(w.toString() for w in warnings))
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        try:
            self.assertTrue(engine.rootObjects(), problems)
            root = engine.rootObjects()[0]
            names = ("exportDialog", "exceptionsExportDialog",
                     "exceptionsImportDialog", "restoreDialog", "csvDialog",
                     "confirmRestore")
            dialogs = {name: root.findChild(QObject, name) for name in names}
            for name, dialog in dialogs.items():
                self.assertIsNotNone(dialog, name)

            # Unavailable kdialog: pickFile falls back to the QML dialogs.
            with patch("fishao_market.ui.kde_dialog.is_available",
                       return_value=False):
                self.market.pickFile("csv")
                APP.processEvents()
                self.assertTrue(dialogs["csvDialog"].property("visible"), problems)
                QMetaObject.invokeMethod(dialogs["csvDialog"], "close")
                APP.processEvents()
                self.market.pickFile("restore")
                APP.processEvents()
                self.assertTrue(dialogs["restoreDialog"].property("visible"),
                                problems)
                QMetaObject.invokeMethod(dialogs["restoreDialog"], "close")
                APP.processEvents()

            # The native-picker restore path lands in the confirm dialog.
            self.market.restoreChosen.emit("file:///tmp/fishao-backup.json")
            APP.processEvents()
            self.assertEqual(dialogs["restoreDialog"].property("chosen"),
                             QUrl("file:///tmp/fishao-backup.json"))
            self.assertTrue(dialogs["confirmRestore"].property("visible"), problems)
            QMetaObject.invokeMethod(dialogs["confirmRestore"], "close")
            APP.processEvents()
            self.assertEqual(problems, [])
        finally:
            engine.deleteLater()
            for _ in range(5):
                APP.processEvents()
                time.sleep(0.01)
            self.assertEqual(problems, [])

    def test_auto_startup_sync_applies_updates_and_handles_offline(self) -> None:
        import gzip
        import json
        import socket
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        payload_body = gzip.compress(json.dumps({
            "format": 1,
            "mode": "delta",
            "revision": 4,
            "generated_at": "2026-12-16T12:00:00+00:00",
            "estimates_at": "2026-12-16T12:00:00+00:00",
            "catalog": [],
            "estimates": [],
            "wiki_days": [["2026-12-16", "2026-12-16T12:00:00+00:00"]],
            "observations": [
                [17, "2026-12-16", 0, 77, "wiki", "2026-12-16T12:00:00+00:00"],
                [17, "2026-12-16", 1, 231, "wiki", "2026-12-16T12:00:00+00:00"],
            ],
        }).encode("utf-8"))
        requests_seen: list[str] = []

        class MockSyncHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                requests_seen.append(self.path)
                if self.headers.get("If-None-Match") == '"rev-4"' or "since=4" in self.path:
                    self.send_response(304)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Encoding", "gzip")
                self.send_header("ETag", '"rev-4"')
                self.send_header("Content-Length", str(len(payload_body)))
                self.end_headers()
                self.wfile.write(payload_body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), MockSyncHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                base = Path(folder)
                ctrl = Market(
                    base / "fishao.sqlite3",
                    sync_url=f"http://127.0.0.1:{port}",
                    auto_sync=True,
                )
                try:
                    ctrl.start()
                    pump(lambda: ctrl.ready and ctrl.syncState == "synced")
                    self.assertFalse(ctrl.failed)
                    self.assertIn("2026-12-16", ctrl.sourceLine)
                    sync_reqs = [p for p in requests_seen if p.startswith("/api/v1/sync")]
                    self.assertEqual(len(sync_reqs), 1)
                    # Manual sync now gets 304 Not Modified without altering local data.
                    ctrl.syncServer()
                    pump(lambda: not ctrl.syncing)
                    self.assertEqual(ctrl.syncState, "synced")
                    sync_reqs = [p for p in requests_seen if p.startswith("/api/v1/sync")]
                    self.assertEqual(len(sync_reqs), 2)
                finally:
                    ctrl.shutdown()
        finally:
            server.shutdown()
            server.server_close()

        # Offline fallback: find an unused closed localhost port.
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
        sock.close()

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            offline = Market(
                base / "fishao.sqlite3",
                sync_url=f"http://127.0.0.1:{closed_port}",
                auto_sync=True,
            )
            try:
                offline.start()
                pump(lambda: offline.ready and offline.syncState == "offline")
                # Automatic startup offline fallback must stay silent (no red error state).
                self.assertFalse(offline.failed)
                self.assertGreaterEqual(offline.catalog.rowCount(), 600)
                # Explicit manual sync against unreachable server DOES surface an error.
                offline.syncServer()
                pump(lambda: not offline.syncing)
                self.assertEqual(offline.syncState, "error")
                self.assertTrue(offline.failed)
            finally:
                offline.shutdown()

    def test_auto_sync_offline_leaves_database_unchanged_and_wiki_still_works(self) -> None:
        import socket

        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        closed_port = sock.getsockname()[1]
        sock.close()

        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)
            db_path = base / "fishao.sqlite3"
            jobs.prepare(db_path)
            with closing(Store(db_path)) as store:
                store.add_manual(17, "2026-11-11", 0, 42)
                ids = store.ids()

            ctrl = Market(db_path, sync_url=f"http://127.0.0.1:{closed_port}")
            try:
                ctrl.start()
                pump(lambda: ctrl.ready and ctrl.syncState == "offline")
                self.assertFalse(ctrl.failed)
                with closing(Store(db_path, read_only=True)) as store:
                    self.assertEqual(store.observation(17, "2026-11-11", 0), (42, "manual"))
                    self.assertEqual(store.server_sync_revision(), 0)

                snap = MarketSnapshot("2026-11-27", "2026-11-27T12:00:00+00:00", {i: (11, 33) for i in ids})
                with patch("fishao_market.ui.jobs.datetime", FridayDatetime), \
                     patch("fishao_market.sources.fetch_market", return_value=snap):
                    ctrl.updateFrom("wiki")
                    pump(lambda: not ctrl.busy)
                self.assertFalse(ctrl.failed)
                with closing(Store(db_path, read_only=True)) as store:
                    self.assertEqual(store.observation(17, "2026-11-27", 0), (11, "wiki"))
                    self.assertEqual(store.observation(17, "2026-11-11", 0), (42, "manual"))
            finally:
                ctrl.shutdown()

    def test_auto_sync_invalid_payload_rolls_back(self) -> None:
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        bad_body = b'{"format": 1, "mode": "delta", "revision": 9, "observations": [[17, "2026-01-04", 0, 10, "wiki", "2026-01-04T12:00:00+00:00"]]}'

        class BadSyncHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(bad_body)))
                self.end_headers()
                self.wfile.write(bad_body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), BadSyncHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                base = Path(folder)
                db_path = base / "fishao.sqlite3"
                jobs.prepare(db_path)
                with closing(Store(db_path)) as store:
                    store.add_manual(17, "2026-11-11", 0, 55)
                ctrl = Market(db_path, sync_url=f"http://127.0.0.1:{port}")
                try:
                    ctrl.start()
                    pump(lambda: ctrl.ready and ctrl.syncState == "offline")
                    self.assertFalse(ctrl.failed)
                    with closing(Store(db_path, read_only=True)) as store:
                        self.assertEqual(store.server_sync_revision(), 0)
                        self.assertEqual(store.observation(17, "2026-11-11", 0), (55, "manual"))
                        self.assertIsNone(store.observation(17, "2026-01-04", 0))
                finally:
                    ctrl.shutdown()
        finally:
            server.shutdown()
            server.server_close()

    def test_auto_sync_ignores_stale_revision(self) -> None:
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        stale_body = json.dumps({
            "format": 1,
            "mode": "delta",
            "revision": 3,
            "generated_at": "2026-12-15T12:00:00+00:00",
            "estimates_at": "",
            "catalog": [],
            "estimates": [],
            "wiki_days": [["2026-12-15", "2026-12-15T12:00:00+00:00"]],
            "observations": [[17, "2026-12-15", 0, 999, "wiki", "2026-12-15T12:00:00+00:00"]],
        }).encode("utf-8")

        class StaleHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(stale_body)))
                self.end_headers()
                self.wfile.write(stale_body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), StaleHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                base = Path(folder)
                db_path = base / "fishao.sqlite3"
                jobs.prepare(db_path)
                with closing(Store(db_path)) as store:
                    store.apply_server_sync(ServerSyncPayload(
                        revision=6,
                        mode="delta",
                        generated_at="2026-12-16T12:00:00+00:00",
                        estimates_at="",
                        catalog=(),
                        estimates=(),
                        wiki_days=(("2026-12-15", "2026-12-15T12:00:00+00:00"),),
                        observations=((17, "2026-12-15", 0, 44, "wiki", "2026-12-15T12:00:00+00:00"),),
                    ))
                ctrl = Market(db_path, sync_url=f"http://127.0.0.1:{port}")
                try:
                    ctrl.start()
                    pump(lambda: ctrl.ready and ctrl.syncState == "synced")
                    with closing(Store(db_path, read_only=True)) as store:
                        self.assertEqual(store.server_sync_revision(), 6)
                        self.assertEqual(store.observation(17, "2026-12-15", 0), (44, "wiki"))
                finally:
                    ctrl.shutdown()
        finally:
            server.shutdown()
            server.server_close()

    def test_auto_sync_respects_disabled_setting(self) -> None:
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        requests_seen: list[str] = []

        class CountingHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                requests_seen.append(self.path)
                self.send_response(304)
                self.end_headers()

        server = ThreadingHTTPServer(("127.0.0.1", 0), CountingHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                base = Path(folder)
                db_path = base / "fishao.sqlite3"
                jobs.prepare(db_path)
                with closing(Store(db_path)) as store:
                    store.set_server_sync_auto(False)

                ctrl = Market(db_path, sync_url=f"http://127.0.0.1:{port}")
                try:
                    ctrl.start()
                    pump(lambda: ctrl.ready)
                    self.assertFalse(ctrl.serverSyncAuto)
                    self.assertFalse(ctrl.syncing)
                    self.assertEqual(ctrl.syncState, "idle")
                    self.assertEqual(requests_seen, [])
                    # Direct automatic trigger is also blocked when disabled.
                    self.assertFalse(ctrl._start_server_sync(manual=False))
                    self.assertEqual(requests_seen, [])
                    # Toggling via SettingsDialog QML persists to SQLite.
                    engine = QQmlApplicationEngine()
                    engine.rootContext().setContextProperty("market", ctrl)
                    qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
                    engine.load(QUrl.fromLocalFile(str(qml)))
                    try:
                        self.assertTrue(engine.rootObjects())
                        root = engine.rootObjects()[0]
                        box = root.findChild(QObject, "serverSyncAuto")
                        self.assertIsNotNone(box)
                        assert box is not None
                        self.assertFalse(box.property("checked"))
                        ctrl.setServerSyncAuto(True)
                        pump(lambda: ctrl.serverSyncAuto)
                        self.assertTrue(box.property("checked"))
                    finally:
                        del engine
                        pump(lambda: True)
                finally:
                    ctrl.shutdown()
                with closing(Store(db_path, read_only=True)) as store:
                    self.assertTrue(store.server_sync_auto())
        finally:
            server.shutdown()
            server.server_close()

    def test_auto_sync_does_not_overwrite_user_messages(self) -> None:
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        release = threading.Event()
        fetched = threading.Event()
        payload_body = json.dumps({
            "format": 1,
            "mode": "delta",
            "revision": 2,
            "generated_at": "2026-12-16T12:00:00+00:00",
            "estimates_at": "",
            "catalog": [],
            "estimates": [],
            "wiki_days": [["2026-12-16", "2026-12-16T12:00:00+00:00"]],
            "observations": [[17, "2026-12-16", 0, 77, "wiki", "2026-12-16T12:00:00+00:00"]],
        }).encode("utf-8")

        class DelayedHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                fetched.set()
                release.wait(5)
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload_body)))
                self.end_headers()
                self.wfile.write(payload_body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), DelayedHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                base = Path(folder)
                ctrl = Market(
                    base / "fishao.sqlite3",
                    sync_url=f"http://127.0.0.1:{port}",
                )
                try:
                    ctrl.start()
                    pump(lambda: ctrl.ready)
                    self.assertTrue(fetched.wait(5))
                    # User runs an action while background auto-sync is in flight.
                    ctrl.openFish(17)
                    pump(lambda: not ctrl.historyLoading)
                    ctrl.manual(17, 0, "2026-11-11", "33")
                    pump(lambda: not ctrl.busy)
                    user_status = ctrl.status
                    self.assertTrue(user_status)
                    # Now let the automatic sync finish and apply new data.
                    release.set()
                    pump(lambda: ctrl.syncState == "synced")
                    self.assertEqual(ctrl.status, user_status)
                    self.assertFalse(ctrl.failed)
                finally:
                    release.set()
                    ctrl.shutdown()
        finally:
            server.shutdown()
            server.server_close()

    def test_catalog_and_detail_show_fish_thumbnails(self) -> None:
        from PIL import Image

        self.start()
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        problems = []
        engine.warnings.connect(lambda warnings: problems.extend(w.toString() for w in warnings))
        engine.load(QUrl.fromLocalFile(str(qml)))
        self.assertTrue(engine.rootObjects(), problems)
        root = engine.rootObjects()[0]
        try:
            pane = root.findChild(QObject, "catalogPane")
            detail = root.findChild(QObject, "detailPage")
            search = root.findChild(QObject, "catalogSearch")
            self.assertIsNotNone(pane)
            self.assertIsNotNone(detail)
            self.assertIsNotNone(search)
            assert search is not None
            pump(lambda: self.market.catalog.rowCount() == 615)
            search.setProperty("text", "#17")
            pump(lambda: self.market.catalog.rowCount() == 1)
            APP.processEvents()
            assert pane is not None
            pane.setProperty("testIndex", 0)
            pump(lambda: str(pane.property("testFishImageSource")).endswith("fish-placeholder.png"))
            self.assertTrue(
                str(pane.property("testFishImageSource")).endswith("fish-placeholder.png"),
                pane.property("testFishImageSource"),
            )

            self.market.openFish(17)
            pump(lambda: not self.market.historyLoading)
            pump(lambda: detail.property("visible"))
            detail_image = root.findChild(QObject, "detailFishImage")
            title = root.findChild(QObject, "detailFishTitle")
            self.assertIsNotNone(detail_image)
            self.assertIsNotNone(title)
            assert detail_image is not None and title is not None
            self.assertTrue(
                detail_image.property("source").toString().endswith("fish-placeholder.png"))
            self.assertGreater(detail_image.property("width"), 100)
            self.assertGreater(detail_image.property("height"), title.property("height"))

            # Choosing a user-supplied pack switches the images without restart.
            pack = self.base / "external-pack"
            (pack / "fish").mkdir(parents=True)
            Image.new("RGBA", (16, 12), (30, 120, 140, 255)).save(
                pack / "fish" / "17.webp", "WEBP")
            self.market.setAssetPackDir(str(pack))
            pump(lambda: self.market.assetPackRoot == str(pack.resolve()))
            pane.setProperty("testIndex", -1)
            pane.setProperty("testIndex", 0)
            pump(lambda: str(pane.property("testFishImageSource")).endswith("/17.webp"))
            self.assertTrue(str(pane.property("testFishImageSource")).endswith("/17.webp"))
            pump(lambda: detail_image.property("source").toString().endswith("/17.webp"))
            self.assertTrue(detail_image.property("source").toString().endswith("/17.webp"))
            self.assertEqual(self.market.assetPackFishCount, 1)
            self.assertFalse(self.market.assetPackHasDescriptors)
        finally:
            del engine
            pump(lambda: True)

    def test_settings_dialog_external_asset_pack_controls(self) -> None:
        from PySide6.QtCore import QMetaObject
        from PySide6.QtQml import QQmlExpression

        self.start()
        pack = self.base / "external-pack"
        (pack / "fish").mkdir(parents=True)
        (pack / "fish" / "17.webp").write_bytes(b"webp")
        (pack / "fish_icon_descriptors.bin").write_bytes(b"fmd3")
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        try:
            self.assertTrue(engine.rootObjects())
            root = engine.rootObjects()[0]
            dialog = root.findChild(QObject, "settingsDialog")
            choose = root.findChild(QObject, "assetPackChooseButton")
            clear = root.findChild(QObject, "assetPackClearButton")
            folder = root.findChild(QObject, "assetPackFolderDialog")
            path_label = root.findChild(QObject, "assetPackPathLabel")
            status_label = root.findChild(QObject, "assetPackStatusLabel")
            for item, name in (
                (dialog, "settingsDialog"), (choose, "assetPackChooseButton"),
                (clear, "assetPackClearButton"), (folder, "assetPackFolderDialog"),
                (path_label, "assetPackPathLabel"), (status_label, "assetPackStatusLabel"),
            ):
                self.assertIsNotNone(item, name)
            assert dialog is not None and clear is not None
            assert path_label is not None and status_label is not None
            QMetaObject.invokeMethod(dialog, "open")
            QQmlExpression(engine.rootContext(), dialog, "openTab(2)").evaluate()
            APP.processEvents()
            self.assertFalse(bool(clear.property("enabled")))
            self.market.setAssetPackDir(str(pack))
            pump(lambda: self.market.assetPackRoot == str(pack.resolve()))
            pump(lambda: str(path_label.property("text")).endswith(str(pack.resolve())))
            self.assertTrue(str(path_label.property("text")).endswith(str(pack.resolve())))
            self.assertIn("1", str(status_label.property("text")))
            self.assertTrue(bool(clear.property("enabled")))
            self.market.setAssetPackDir("")
            pump(lambda: self.market.assetPackRoot == "")
            pump(lambda: str(path_label.property("text")) != "Selected path: " + str(pack.resolve()))
            self.assertFalse(bool(clear.property("enabled")))

            # An empty/invalid folder is rejected and does not replace the state.
            bad = self.base / "not-a-pack"
            bad.mkdir()
            self.market.setAssetPackDir(str(bad))
            pump(lambda: self.market.assetPackError != "")
            self.assertEqual(self.market.assetPackRoot, "")
            error_label = root.findChild(QObject, "assetPackErrorLabel")
            self.assertIsNotNone(error_label)
            assert error_label is not None
            pump(lambda: bool(error_label.property("visible")))
            self.assertTrue(bool(error_label.property("visible")))
            pump(lambda: bool(clear.property("enabled")))
            self.assertTrue(bool(clear.property("enabled")))
            self.market.setAssetPackDir("")
            pump(lambda: self.market.assetPackError == "")
            self.assertFalse(bool(clear.property("enabled")))

            # Switch to HUD tab to verify recognition mode selector and asset-tab shortcut.
            QQmlExpression(engine.rootContext(), dialog, "openTab(1)").evaluate()
            APP.processEvents()

            # HUD recognition mode selector: icons requires descriptors, names is always enabled.
            rec_names = root.findChild(QObject, "recognitionOption_names")
            rec_icons = root.findChild(QObject, "recognitionOption_icons")
            self.assertIsNotNone(rec_names)
            self.assertIsNotNone(rec_icons)
            assert rec_names is not None and rec_icons is not None
            self.assertEqual(self.market.hudRecognition, "names")
            self.assertTrue(bool(rec_names.property("optionEnabled")))
            self.assertFalse(bool(rec_icons.property("optionEnabled")))
            self.market.setHudRecognition("icons")
            APP.processEvents()
            self.assertEqual(self.market.hudRecognition, "names")

            # Adding descriptors enables icon recognition, hides shortcut button, and defaults to icons.
            open_assets_btn = root.findChild(QObject, "openAssetsTabButton")
            self.assertIsNotNone(open_assets_btn)
            assert open_assets_btn is not None
            self.assertTrue(bool(open_assets_btn.property("visible")))
            desc_pack = self.base / "desc-pack"
            desc_pack.mkdir()
            (desc_pack / "fish_icon_descriptors.bin").write_bytes(b"FMD3")
            self.market.setAssetPackDir(str(desc_pack))
            pump(lambda: self.market.assetPackHasDescriptors)
            self.assertTrue(bool(rec_icons.property("optionEnabled")))
            self.assertFalse(bool(open_assets_btn.property("visible")))
            self.assertEqual(self.market.hudRecognition, "icons")

            # User can explicitly switch to name recognition even when descriptors exist.
            self.market.setHudRecognition("names")
            APP.processEvents()
            self.assertEqual(self.market.hudRecognition, "names")

            # Switching back to icons works while descriptors are present, then clearing falls back.
            self.market.setHudRecognition("icons")
            APP.processEvents()
            self.assertEqual(self.market.hudRecognition, "icons")
            self.market.setAssetPackDir("")
            pump(lambda: not self.market.assetPackHasDescriptors)
            self.assertEqual(self.market.hudRecognition, "names")
            self.assertFalse(bool(rec_icons.property("optionEnabled")))
        finally:
            del engine
            pump(lambda: True)

    def test_detail_add_and_remove_own_price_buttons(self) -> None:
        from PySide6.QtCore import QMetaObject
        from PySide6.QtQml import QQmlExpression

        self.start()
        engine = QQmlApplicationEngine()
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        problems = []
        engine.warnings.connect(lambda warnings: problems.extend(w.toString() for w in warnings))
        engine.load(QUrl.fromLocalFile(str(qml)))
        self.assertTrue(engine.rootObjects(), problems)
        root = engine.rootObjects()[0]
        try:
            pump(lambda: self.market.catalog.rowCount() == 615)
            self.market.setVariant(0)
            self.market.openFish(17)
            pump(lambda: not self.market.historyLoading)
            self.market.setDetailVariant(1)
            pump(lambda: not self.market.historyLoading)
            add_button = root.findChild(QObject, "addManualPriceButton")
            remove_button = root.findChild(QObject, "removeManualPriceButton")
            dialog = root.findChild(QObject, "manualDialog")
            header = root.findChild(QObject, "manualDialogHeader")
            self.assertIsNotNone(add_button)
            self.assertIsNotNone(remove_button)
            self.assertIsNotNone(dialog)
            self.assertIsNotNone(header)
            assert add_button is not None and remove_button is not None
            assert dialog is not None and header is not None
            self.assertTrue(add_button.property("visible"))
            self.assertTrue(remove_button.property("visible"))
            pump(lambda: add_button.property("enabled") and remove_button.property("enabled"))

            # The dialog targets the fish/variant shown in the detail, not the catalog switch.
            QMetaObject.invokeMethod(add_button, "click")
            pump(lambda: dialog.property("visible"))
            self.assertEqual(dialog.property("mode"), "add")
            self.assertEqual(dialog.property("targetFishId"), 17)
            self.assertEqual(dialog.property("targetVariant"), 1)
            self.assertTrue(str(header.property("text")).startswith("#17"))
            self.assertTrue(root.findChild(QObject, "manualSaveButton").property("visible"))
            self.assertFalse(root.findChild(QObject, "manualSaveButton").property("enabled"))

            # The day comes from the shared calendar field, preset to the trade day.
            manual_day = root.findChild(QObject, "manualDayField")
            self.assertIsNotNone(manual_day)
            assert manual_day is not None
            self.assertEqual(manual_day.property("value"), self.market.tradeDay())
            self.assertFalse(manual_day.property("allowClear"))
            self.assertTrue(manual_day.property("forbidSundays"))
            QQmlExpression(engine.rootContext(), manual_day, "openPicker()").evaluate()
            APP.processEvents()
            calendar = root.findChild(QObject, "manualDayDialog")
            self.assertIsNotNone(calendar)
            assert calendar is not None
            self.assertTrue(calendar.property("visible"))
            # 2026-11-15 is a Sunday: the market is closed, so it cannot be picked.
            QQmlExpression(engine.rootContext(), manual_day,
                           "chooseDate(new Date(2026, 10, 15))").evaluate()
            APP.processEvents()
            self.assertEqual(manual_day.property("value"), self.market.tradeDay())
            self.assertTrue(calendar.property("visible"))
            QQmlExpression(engine.rootContext(), manual_day,
                           "chooseDate(new Date(2026, 10, 11))").evaluate()
            APP.processEvents()
            self.assertEqual(manual_day.property("value"), "2026-11-11")
            self.assertFalse(calendar.property("visible"))
            self.assertTrue(dialog.property("visible"))
            QMetaObject.invokeMethod(dialog, "close")
            pump(lambda: not dialog.property("visible"))

            QMetaObject.invokeMethod(remove_button, "click")
            pump(lambda: dialog.property("visible"))
            self.assertEqual(dialog.property("mode"), "delete")
            self.assertEqual(dialog.property("targetVariant"), 1)
            self.assertTrue(root.findChild(QObject, "manualRemoveButton").property("visible"))
            self.assertFalse(root.findChild(QObject, "manualSaveButton").property("visible"))
            self.assertEqual(root.findChild(QObject, "manualDayField").property("value"),
                             self.market.tradeDay())
            QMetaObject.invokeMethod(dialog, "close")
            pump(lambda: not dialog.property("visible"))

            # End to end: an own shiny price is stored and removed, other variants stay.
            self.market.manual(17, 1, "2026-11-11", "99")
            pump(lambda: not self.market.busy)
            with closing(Store(self.database, read_only=True)) as store:
                self.assertEqual(store.observation(17, "2026-11-11", 1), (99, "manual"))
            self.market.deleteManualPrice(17, 0, "2026-11-11")
            pump(lambda: not self.market.busy)
            with closing(Store(self.database, read_only=True)) as store:
                self.assertEqual(store.observation(17, "2026-11-11", 1), (99, "manual"))
            self.market.deleteManualPrice(17, 1, "2026-11-11")
            pump(lambda: not self.market.busy)
            with closing(Store(self.database, read_only=True)) as store:
                self.assertIsNone(store.observation(17, "2026-11-11", 1))
        finally:
            del engine
            pump(lambda: True)

    def test_app_icon_assets(self) -> None:
        from PIL import Image

        assets = Path(__file__).parent.parent / "fishao_market" / "ui" / "assets"
        with Image.open(assets / "app-icon.png") as png:
            self.assertEqual(png.size, (256, 256))
            self.assertEqual(png.mode, "RGBA")
            for corner in ((0, 0), (255, 0), (0, 255), (255, 255)):
                self.assertEqual(png.getpixel(corner)[3], 0, f"corner {corner} must be transparent")
        with Image.open(assets / "app-icon.ico") as ico:
            sizes = set(ico.info.get("sizes", set()))
            self.assertIn((16, 16), sizes)
            self.assertIn((256, 256), sizes)

    def test_startup_pricing_sync_and_settings_checkbox(self) -> None:
        import json
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        requested: list[tuple[str, str]] = []
        etag = '"pricing-1"'
        pricing_payload = json.dumps({
            "format": 1,
            "kind": "fishao-market-pricing",
            "price_defaults": {
                "format": 1,
                "kind": "fishao-market-price-defaults",
                "global": 0.85,
                "base": [6, 16, 42, 125, 410],
                "level_step": 40,
                "range_low": 0.75,
                "range_high": 1.35,
                "shiny_factor": 3.0,
                "stats_from": "2026-12-20",
            },
            "bait_multipliers": {
                "format": 1,
                "kind": "fishao-market-bait-multipliers",
                "factors": {"monster": 2.5},
            },
            "location_multipliers": {
                "format": 1,
                "kind": "fishao-market-location-multipliers",
                "locations": [
                    {"id": 1, "name": "Laketown", "factor": 1.0},
                    {"id": 9, "name": "Thombani Town", "factor": 3.2},
                ],
            },
            "exceptions": {
                "format": 2,
                "kind": "fishao-market-exceptions",
                "exceptions": {
                    "184": {"location_factor": 2.5, "description": "Server rule"},
                },
            },
        }).encode("utf-8")

        class PricingSyncHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                requested.append((self.path, self.headers.get("If-None-Match", "")))
                if self.path.startswith("/api/v1/sync"):
                    self.send_response(304)
                    self.end_headers()
                elif self.path == "/api/v1/pricing":
                    if self.headers.get("If-None-Match") == etag:
                        self.send_response(304)
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("ETag", etag)
                    self.send_header("Content-Length", str(len(pricing_payload)))
                    self.end_headers()
                    self.wfile.write(pricing_payload)
                else:
                    self.send_response(404)
                    self.end_headers()

        server = ThreadingHTTPServer(("127.0.0.1", 0), PricingSyncHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            with tempfile.TemporaryDirectory() as folder:
                base = Path(folder)
                db_path = base / "fishao.sqlite3"
                ctrl = Market(db_path, sync_url=f"http://127.0.0.1:{port}")
                try:
                    ctrl.start()
                    pump(
                        lambda: ctrl.ready
                        and ctrl.customDefaults["global"] == 0.85
                        and not ctrl._pricing_sync_in_flight
                        and ctrl.syncState == "synced"
                    )
                    self.assertEqual(ctrl.customConfig["global"], 0.85)
                    self.assertEqual(ctrl.customDefaults["global"], 0.85)
                    self.assertEqual(ctrl.customConfig["bait_factors"], {"monster": 2.5})
                    self.assertEqual(ctrl.customConfig["location_factors"]["9"], 3.2)
                    self.assertFalse(ctrl.customModified)
                    self.assertEqual(ctrl.statsDefaultDay, "2026-12-20")
                    self.assertEqual(ctrl.statsStart, "2026-12-20")
                    self.assertEqual(ctrl._system_exceptions[184]["location_factor"], 2.5)
                    self.assertEqual(ctrl.exceptionFor(184)["location_factorReset"], 2.5)
                    self.assertTrue(ctrl.pricingAutoSync)
                    self.assertIn("/api/v1/pricing", [path for path, _ in requested])

                    # One setting checkbox in Settings; the three dialogs have none.
                    engine = QQmlApplicationEngine()
                    engine.rootContext().setContextProperty("market", ctrl)
                    qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
                    engine.load(QUrl.fromLocalFile(str(qml)))
                    try:
                        self.assertTrue(engine.rootObjects())
                        root = engine.rootObjects()[0]
                        box = root.findChild(QObject, "pricingAutoSync")
                        self.assertIsNotNone(box)
                        assert box is not None
                        self.assertTrue(box.property("checked"))
                        for old_name in (
                            "customEstimateAutoSync",
                            "baitMultipliersAutoSync",
                            "locationMultipliersAutoSync",
                        ):
                            self.assertIsNone(root.findChild(QObject, old_name))
                        ctrl.setPricingAutoSync(False)
                        pump(lambda: not ctrl.pricingAutoSync)
                        self.assertFalse(box.property("checked"))
                    finally:
                        del engine
                        pump(lambda: True)

                    # Saving then resetting a user calculation restores server defaults.
                    self.assertTrue(ctrl.saveCustomEstimate(
                        1.25, 5, 15, 40, 120, 400, 40, 0.8, 1.3, 3.0, {"monster": 3.5}))
                    pump(lambda: not ctrl.busy)
                    self.assertTrue(ctrl.customModified)
                    ctrl.resetCustomEstimate()
                    pump(lambda: not ctrl.busy)
                    self.assertFalse(ctrl.customModified)
                    self.assertEqual(ctrl.customConfig["global"], 0.85)
                    self.assertEqual(ctrl.customConfig["bait_factors"], {"monster": 2.5})
                finally:
                    ctrl.shutdown()

                # Disabled auto-sync: no pricing request on startup, user config wins.
                with closing(Store(db_path)) as store:
                    self.assertFalse(store.pricing_auto_sync())
                    manual = store.default_estimate_config()
                    manual["global"] = 1.25
                    manual["bait_factors"] = {"monster": 3.5}
                    store.set_custom_estimate(manual)

                requested.clear()
                ctrl2 = Market(db_path, sync_url=f"http://127.0.0.1:{port}")
                try:
                    ctrl2.start()
                    pump(lambda: ctrl2.ready and ctrl2.syncState == "synced")
                    self.assertNotIn("/api/v1/pricing", [path for path, _ in requested])
                    self.assertEqual(ctrl2.customConfig["global"], 1.25)
                    self.assertEqual(ctrl2.customConfig["bait_factors"], {"monster": 3.5})
                    self.assertEqual(ctrl2.customDefaults["global"], 0.85)
                    self.assertEqual(ctrl2.customDefaults["bait_factors"], {"monster": 2.5})
                finally:
                    ctrl2.shutdown()

                # Re-enabled startup sends the stored ETag and handles 304 cleanly.
                with closing(Store(db_path)) as store:
                    store.set_pricing_auto_sync(True)
                requested.clear()
                ctrl3 = Market(db_path, sync_url=f"http://127.0.0.1:{port}")
                try:
                    ctrl3.start()
                    pump(
                        lambda: ctrl3.ready
                        and ctrl3.syncState == "synced"
                        and not ctrl3._pricing_sync_in_flight
                    )
                    pricing_requests = [item for item in requested if item[0] == "/api/v1/pricing"]
                    self.assertTrue(pricing_requests)
                    self.assertEqual(pricing_requests[-1][1], etag)
                    self.assertEqual(ctrl3.customConfig["global"], 1.25)
                    self.assertEqual(ctrl3.customDefaults["global"], 0.85)
                    self.assertEqual(ctrl3._system_exceptions[184]["location_factor"], 2.5)
                finally:
                    ctrl3.shutdown()
        finally:
            server.shutdown()
            server.server_close()

    def test_catalog_location_and_bait_filters(self) -> None:
        self.start()
        cat = self.market.catalog
        fish_rows = [
            Fish(1, "Alfa", "Alpha", None, None, None, 0, None),
            Fish(2, "Beta", "Beta", None, None, None, 0, None),
            Fish(3, "Gama", "Gamma", None, None, None, 0, None),
            Fish(4, "Delta", "Delta", None, None, None, 0, None),
        ]
        cat.replace(fish_rows, "cs", 0)
        cat.set_locations(
            {1: (1,), 2: (2,), 3: (1, 2), 4: (3,)},
            {1: ("Laketown", 0), 2: ("Rio", 0), 3: ("Sea", 0)},
        )
        cat.set_baits({1: ("dough",), 2: ("fish",), 3: ("dough", "monster"), 4: ("fish",)})
        # Estimate exceptions must NOT affect catalog location/bait filtering.
        cat.set_exceptions({4: {"locations": (1,), "baits": ("dough",)}})

        # OR within locations.
        cat.setLocationFilters(["1", "1"])
        self.assertEqual(list(cat.visible), [1, 3])
        cat.setLocationFilters(["1", "2"])
        self.assertEqual(list(cat.visible), [1, 2, 3])

        # AND across location and bait dimensions, OR within baits.
        cat.setBaitFilters(["dough", "monster"])
        self.assertEqual(list(cat.visible), [1, 3])
        self.assertEqual(cat.activeFilterCount, 4)

        # Combine with text query.
        cat.filter("gam")
        self.assertEqual(list(cat.visible), [3])
        cat.filter("")
        self.assertEqual(list(cat.visible), [1, 3])

        # Removing one filter updates immediately, and toggling works live.
        cat.removeLocationFilter("1")
        self.assertEqual(list(cat.visible), [3])
        cat.removeBaitFilter("monster")
        self.assertEqual(list(cat.visible), [3])
        cat.toggleLocationFilter("1")
        self.assertEqual(list(cat.visible), [1, 3])
        cat.toggleLocationFilter("1")
        self.assertEqual(list(cat.visible), [3])
        cat.toggleBaitFilter("fish")
        self.assertEqual(list(cat.visible), [2, 3])
        cat.clearBaitFilters()
        self.assertEqual(cat.baitFilters, [])
        cat.clearLocationFilters()
        self.assertEqual(cat.locationFilters, [])

        # Updating metadata re-evaluates active filters.
        cat.setLocationFilters(["2"])
        cat.set_locations(
            {1: (1,), 2: (2,), 3: (9,), 4: (3,)},
            {1: ("Laketown", 0), 2: ("Rio", 0), 3: ("Sea", 0), 9: ("New", 0)},
        )
        self.assertEqual(list(cat.visible), [2])

        cat.clearFilters()
        self.assertEqual(cat.activeFilterCount, 0)
        self.assertEqual(len(cat.visible), 4)

    def test_catalog_filter_bar_and_pickers_qml_offscreen(self) -> None:
        self.start()
        engine = QQmlApplicationEngine()
        problems: list[str] = []
        engine.warnings.connect(lambda warnings: problems.extend(w.toString() for w in warnings))
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        try:
            self.assertTrue(engine.rootObjects(), problems)
            root = engine.rootObjects()[0]
            loc_dropdown = root.findChild(QObject, "catalogLocationFilter")
            bait_dropdown = root.findChild(QObject, "catalogBaitFilter")
            loc_btn = root.findChild(QObject, "catalogLocationFilterButton")
            loc_label = root.findChild(QObject, "catalogLocationFilterLabel")
            loc_clear = root.findChild(QObject, "catalogLocationFilterClear")
            loc_popup = root.findChild(QObject, "catalogLocationFilterPopup")
            bait_btn = root.findChild(QObject, "catalogBaitFilterButton")
            bait_label = root.findChild(QObject, "catalogBaitFilterLabel")
            bait_popup = root.findChild(QObject, "catalogBaitFilterPopup")
            clear_all_btn = root.findChild(QObject, "catalogClearFiltersButton")
            for obj, name in (
                (loc_dropdown, "catalogLocationFilter"),
                (bait_dropdown, "catalogBaitFilter"),
                (loc_btn, "catalogLocationFilterButton"),
                (loc_label, "catalogLocationFilterLabel"),
                (loc_clear, "catalogLocationFilterClear"),
                (loc_popup, "catalogLocationFilterPopup"),
                (bait_btn, "catalogBaitFilterButton"),
                (bait_label, "catalogBaitFilterLabel"),
                (bait_popup, "catalogBaitFilterPopup"),
                (clear_all_btn, "catalogClearFiltersButton"),
            ):
                self.assertIsNotNone(obj, name)
            assert loc_dropdown is not None and bait_dropdown is not None
            assert loc_btn is not None and loc_label is not None and loc_clear is not None
            assert loc_popup is not None and bait_btn is not None and bait_label is not None
            assert bait_popup is not None and clear_all_btn is not None

            # Verify anchored non-modal multi-column popup configuration.
            self.assertEqual(loc_dropdown.property("columns"), 3)
            self.assertEqual(bait_dropdown.property("columns"), 2)
            self.assertFalse(bool(loc_popup.property("modal")))
            self.assertFalse(bool(loc_popup.property("dim")))
            self.assertFalse(bool(loc_clear.property("visible")))
            self.assertFalse(bool(clear_all_btn.property("visible")))

            # Opening location popup stays anchored and clicking again toggles it closed.
            loc_btn.clicked.emit()
            APP.processEvents()
            self.assertTrue(bool(loc_popup.property("visible")))
            self.assertEqual(loc_popup.property("x"), 0)

            # Selecting 1, then 2, then 3 locations live keeps popup open and formats "First +N".
            total = self.market.catalog.total
            loc0 = self.market.locationOptions[0]
            loc1 = self.market.locationOptions[1]
            loc2 = self.market.locationOptions[2]
            self.market.catalog.toggleLocationFilter(str(loc0["key"]))
            APP.processEvents()
            self.assertTrue(bool(loc_popup.property("visible")))
            self.assertEqual(str(loc_label.property("text")), str(loc0["label"]))
            self.assertTrue(bool(loc_clear.property("visible")))
            self.assertLessEqual(self.market.catalog.count, total)

            self.market.catalog.toggleLocationFilter(str(loc1["key"]))
            self.market.catalog.toggleLocationFilter(str(loc2["key"]))
            APP.processEvents()
            self.assertEqual(str(loc_label.property("text")), f"{loc0['label']} +2")
            self.assertIn(str(loc1["label"]), str(loc_dropdown.property("tooltipText")))

            # Opening bait dropdown closes location dropdown; clear-all appears when both active.
            bait_btn.clicked.emit()
            APP.processEvents()
            self.assertFalse(bool(loc_popup.property("visible")))
            self.assertTrue(bool(bait_popup.property("visible")))
            bait0 = self.market.baitOptions[0]
            self.market.catalog.toggleBaitFilter(str(bait0["key"]))
            APP.processEvents()
            self.assertEqual(str(bait_label.property("text")), str(bait0["label"]))
            self.assertTrue(bool(clear_all_btn.property("visible")))

            # Inline clear button clears only locations without opening the popup.
            loc_clear.clicked.emit()
            APP.processEvents()
            self.assertEqual(self.market.catalog.locationFilters, [])
            self.assertEqual(self.market.catalog.baitFilters, [str(bait0["key"])])
            self.assertFalse(bool(loc_popup.property("visible")))
            self.assertFalse(bool(clear_all_btn.property("visible")))

            # Clicking bait trigger toggles its popup closed.
            bait_btn.clicked.emit()
            APP.processEvents()
            self.assertFalse(bool(bait_popup.property("visible")))
            self.market.catalog.clearFilters()
            APP.processEvents()
            self.assertEqual(self.market.catalog.count, total)
            self.assertEqual(problems, [])
        finally:
            del engine
            pump(lambda: True)

    def test_v210_sublocations_collections_search_and_qol(self) -> None:
        self.start()
        engine = QQmlApplicationEngine()
        problems: list[str] = []
        engine.warnings.connect(lambda warnings: problems.extend(w.toString() for w in warnings))
        engine.rootContext().setContextProperty("market", self.market)
        qml = Path(__file__).parent.parent / "fishao_market" / "ui" / "qml" / "main.qml"
        engine.load(QUrl.fromLocalFile(str(qml)))
        try:
            self.assertTrue(engine.rootObjects(), problems)
            root = engine.rootObjects()[0]

            # 1. Search icon & Ctrl+F hint badge exist in catalog and exception search.
            self.assertIsNotNone(root.findChild(QObject, "catalogSearchIcon"))
            self.assertIsNotNone(root.findChild(QObject, "catalogSearchHintBadge"))
            self.assertIsNotNone(root.findChild(QObject, "exceptionSearchIcon"))

            # 2. Location dropdown has 4 category sections and expandable sub-locations.
            loc_dropdown = root.findChild(QObject, "catalogLocationFilter")
            loc_btn = root.findChild(QObject, "catalogLocationFilterButton")
            loc_popup = root.findChild(QObject, "catalogLocationFilterPopup")
            assert loc_dropdown is not None and loc_btn is not None and loc_popup is not None
            loc_btn.clicked.emit()
            APP.processEvents()
            sections_raw = loc_dropdown.property("sections")
            sections = sections_raw.toVariant() if hasattr(sections_raw, "toVariant") else sections_raw
            self.assertEqual(
                [str(sec["category"]) for sec in sections],
                ["world", "special", "tournament", "personal"],
            )
            # Club area (112) must live in "personal" (Klub a za domem), never "tournament".
            tournament_keys = [str(item["key"]) for item in sections[2]["items"]]
            personal_keys = [str(item["key"]) for item in sections[3]["items"]]
            self.assertNotIn("112", tournament_keys)
            self.assertEqual(personal_keys, ["112", "300"])
            palm_items = [
                item for item in sections[0]["items"] if str(item["key"]) == "11"
            ]
            self.assertEqual(len(palm_items), 1)
            self.assertEqual(
                [str(s["code"]) for s in palm_items[0]["spots"]],
                list("ABCDEFGH"),
            )
            loc_dropdown.setProperty("expandedParentKey", "11")
            APP.processEvents()
            self.assertEqual(str(loc_dropdown.property("expandedParentKey")), "11")
            # Moray tournament fish #500 matches Zone D (1114), Palm island (11), and Moray (204).
            self.market.catalog.toggleLocationFilter("1114")
            APP.processEvents()
            self.assertGreaterEqual(self.market.catalog.indexOf(500), 0)
            self.market.catalog.clearLocationFilters()
            self.market.catalog.toggleLocationFilter("11")
            APP.processEvents()
            self.assertGreaterEqual(self.market.catalog.indexOf(500), 0)
            self.market.catalog.clearLocationFilters()
            APP.processEvents()

            # 3. Rarity & collection filters work and clear-all appears at >= 2 active groups.
            clear_all_btn = root.findChild(QObject, "catalogClearFiltersButton")
            self.assertIsNotNone(root.findChild(QObject, "catalogRarityFilter"))
            self.assertIsNotNone(root.findChild(QObject, "catalogCollectionFilter"))
            assert clear_all_btn is not None
            self.market.catalog.toggleRarityFilter("5")
            APP.processEvents()
            self.assertFalse(bool(clear_all_btn.property("visible")))
            self.market.catalog.toggleLocationFilter("11")
            APP.processEvents()
            self.assertTrue(bool(clear_all_btn.property("visible")))
            self.market.catalog.clearFilters()
            APP.processEvents()

            # Collection filter narrows catalog cleanly (exact counts: 18 / 47 / 13 / 3).
            self.market.catalog.toggleCollectionFilter("catfish")
            APP.processEvents()
            self.assertEqual(self.market.catalog.count, 18)
            self.assertGreaterEqual(self.market.catalog.indexOf(208), 0)
            self.assertEqual(self.market.catalog.indexOf(14), -1)
            self.market.catalog.toggleCollectionFilter("monster_fish")
            APP.processEvents()
            self.assertEqual(self.market.catalog.count, 21)
            self.assertGreaterEqual(self.market.catalog.indexOf(1000), 0)
            self.market.catalog.clearCollectionFilters()
            APP.processEvents()
            self.market.catalog.toggleCollectionFilter("sharks")
            APP.processEvents()
            self.assertEqual(self.market.catalog.count, 47)
            self.assertEqual(self.market.catalog.indexOf(1000), -1)
            self.assertEqual(self.market.catalog.indexOf(700), -1)
            self.assertEqual(self.market.catalog.indexOf(1194), -1)
            self.assertEqual(self.market.catalog.indexOf(245), -1)
            self.market.catalog.clearCollectionFilters()
            APP.processEvents()

            # 4. statsStartField inline button shows ↺ and resets to defaultDay (not empty history).
            custom_dialog = root.findChild(QObject, "customDialog")
            stats_clear = root.findChild(QObject, "statsStartFieldClearButton")
            assert custom_dialog is not None and stats_clear is not None
            self.market.setStatsStart("2026-11-20")
            pump(lambda: not self.market.busy)
            custom_dialog.open()
            APP.processEvents()
            self.assertEqual(str(stats_clear.property("text")), "\u21BA")
            self.assertTrue(bool(stats_clear.property("visible")))
            stats_clear.clicked.emit()
            pump(lambda: not self.market.busy)
            self.assertEqual(self.market.statsStart, self.market.statsDefaultDay)
            self.assertFalse(bool(stats_clear.property("visible")))
            custom_dialog.close()
            APP.processEvents()

            # 5. Detail pane: Flying Fish (#184) has builtin exception, no Palm Island zone guide,
            #    and no species collection chip.
            self.open_fish(184)
            APP.processEvents()
            self.assertEqual(self.market.detailExceptionState, "builtin")
            zone_btn = root.findChild(QObject, "detailZoneGuideButton")
            ex_badge = root.findChild(QObject, "detailExceptionBadge")
            ex_edit_btn = root.findChild(QObject, "detailEditExceptionButton")
            col_chip = root.findChild(QObject, "detailCollectionsChip")
            assert zone_btn is not None and ex_badge is not None and ex_edit_btn is not None
            assert col_chip is not None
            self.assertFalse(bool(self.market.detailHasZones))
            self.assertEqual(self.market.detailSpotIds, ["1081"])
            self.assertEqual(self.market.detailCollections, "")
            self.assertFalse(bool(col_chip.property("visible")))

            # Wels Catfish (#32) shows collection chip in CS and EN.
            self.open_fish(32)
            APP.processEvents()
            self.assertEqual(self.market.detailCollections, "Sumec")
            self.assertTrue(bool(col_chip.property("visible")))
            self.market.setLanguage("en")
            pump(lambda: not self.market.busy)
            self.assertEqual(self.market.detailCollections, "Catfish")
            self.market.setLanguage("cs")
            pump(lambda: not self.market.busy)
            self.assertEqual(self.market.detailCollections, "Sumec")

            # Zebra Moray (#500) has Palm Island zone D -> detailHasZones is True.
            self.open_fish(500)
            APP.processEvents()
            self.assertTrue(bool(self.market.detailHasZones))
            self.assertEqual(self.market.detailSpotIds, ["1114"])

            # 6. Modular ZoneGuideDialog toggles zones in exception locationPicker too!
            loc_picker = root.findChild(QObject, "locationPickerDialog")
            zone_dialog = root.findChild(QObject, "zoneGuideDialog")
            assert loc_picker is not None and zone_dialog is not None
            loc_picker.openFor(["1114"])
            APP.processEvents()
            zone_dialog.openGuide(["1114"], True, "exception_picker")
            APP.processEvents()
            self.assertTrue(bool(zone_dialog.property("visible")))
            self.assertEqual(float(zone_dialog.property("gridViewSize")), 12.5)
            self.assertIsNotNone(root.findChild(QObject, "palmIslandSchematicCanvas"))
            zone_dialog.zoneToggled.emit("1113", "exception_picker")
            APP.processEvents()
            selected_after = loc_picker.selectedKeys()
            if hasattr(selected_after, "toVariant"):
                selected_after = selected_after.toVariant()
            self.assertIn("1113", selected_after)
            self.assertIn("1114", selected_after)
            zone_dialog.close()
            loc_picker.close()
            APP.processEvents()

            self.assertEqual(problems, [])
        finally:
            del engine
            pump(lambda: True)


if __name__ == "__main__":
    unittest.main()
