"""Entry point for the FISHAO Market desktop app."""

from __future__ import annotations

import os
import sys
import threading
import traceback
from collections.abc import MutableMapping
from pathlib import Path
from types import TracebackType
from typing import TYPE_CHECKING, TextIO, TypedDict

if TYPE_CHECKING:
    from PySide6.QtCore import QMessageLogContext, QtMsgType
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtQml import QQmlApplicationEngine, QQmlError

    from .controller import Market


def _paths() -> tuple[Path, Path]:
    """Return the live and legacy database paths, handover included."""
    from contextlib import closing
    import sqlite3

    from ..store import Store, data_dir

    base = data_dir()
    current = base / "fishao.sqlite3"
    legacy = base / "quick.sqlite3"
    # One-time handover from the former preview database. A SQLite backup keeps
    # committed WAL pages; the legacy file stays as a safety copy.
    if not current.exists() and legacy.exists():
        try:
            with closing(Store(legacy, read_only=True)) as old, \
                    closing(sqlite3.connect(current)) as new:
                old.connection.backup(new)
        except (OSError, sqlite3.Error):
            current = legacy
    return current, base / "market.sqlite3"


class _StartupLog:
    """Optional file log for launch problems: set FISHAO_LOG=<path>."""

    def __init__(self, path: str | Path) -> None:
        self.handle: TextIO = open(path, "a", encoding="utf-8", buffering=1)
        from PySide6.QtCore import qInstallMessageHandler

        qInstallMessageHandler(self._qt_message)
        sys.excepthook = self._exception
        threading.excepthook = self._thread_exception

    def __call__(self, *parts: object) -> None:
        self.handle.write(" ".join(str(part) for part in parts) + "\n")

    def _qt_message(self, mode: QtMsgType, context: QMessageLogContext, message: str) -> None:
        self("qt:", mode, context.category or "", message)

    def _exception(self, kind: type[BaseException], value: BaseException, tb: TracebackType | None) -> None:
        self("PYTHON EXCEPTION:", "".join(traceback.format_exception(kind, value, tb)))

    def _thread_exception(self, args: threading.ExceptHookArgs) -> None:
        self("THREAD EXCEPTION:", "".join(traceback.format_exception(
            args.exc_type, args.exc_value, args.exc_traceback)))


def _diagnose(log: _StartupLog, market: Market, engine: QQmlApplicationEngine, app: QGuiApplication) -> None:
    """Log engine, window and market state shortly after startup."""
    from PySide6.QtCore import QTimer

    def snapshot(label: str) -> None:
        from PySide6.QtGui import QGuiApplication

        try:
            roots = engine.rootObjects()
            windows = [(w.title(), w.isVisible(), w.winId()) for w in QGuiApplication.allWindows()]
            log(f"{label}: roots={len(roots)} ready={market.ready} busy={market.busy} "
                f"detail={market.detailId} windows={windows}")
            if roots:
                log(f"{label}: root visible={roots[0].property('visible')} "
                    f"title={roots[0].property('title')}")
        except Exception as exc:
            log(f"{label}: diagnose failed: {exc!r}")

    QTimer.singleShot(200, lambda: snapshot("at 200ms"))
    QTimer.singleShot(2000, lambda: snapshot("at 2s"))


def _prefer_portal_file_dialogs(env: MutableMapping[str, str] | None = None, platform: str | None = None) -> bool:
    """Prefer the desktop's native file picker on KDE, keeping Qt as fallback.

    This is the fallback tier of the KDE/Dolphin strategy (see
    ``kde_dialog.py``): when ``kdialog`` is unavailable the controller asks
    QML to open the standard Qt ``FileDialog``, and this setting makes that
    dialog the Dolphin-backed ``xdg-desktop-portal-kde`` picker instead of
    the small built-in Qt Quick popup.  The built-in KDE platform theme
    cannot supply a native dialog through the bundled PySide6-Essentials
    build, so an unset value or an explicit ``kde`` is replaced with
    ``xdgdesktopportal``.  Any other explicit ``QT_QPA_PLATFORMTHEME``
    (``qt6ct``, ``gtk3``, ``xdgdesktopportal`` itself, ...) is respected,
    as are non-KDE sessions and headless QPA platforms.
    """
    from .kde_dialog import is_kde_session

    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if not is_kde_session(env, platform):
        return False
    current = str(env.get("QT_QPA_PLATFORMTHEME") or "").strip()
    if current and current.lower() != "kde":
        return False
    env["QT_QPA_PLATFORMTHEME"] = "xdgdesktopportal"
    return True


def _make_app(argv: list[str]) -> QGuiApplication:
    """Create the shared Qt application with its identity and icon."""
    from PySide6.QtGui import QGuiApplication, QIcon
    from PySide6.QtQuickControls2 import QQuickStyle

    _prefer_portal_file_dialogs()
    QQuickStyle.setStyle("Fusion")  # the native style ignores custom backgrounds
    app = QGuiApplication([argv[0] if argv else "FishaoMarket"])
    app.setApplicationName("FISHAO Market")
    app.setOrganizationName("FishaoMarket")
    icon_path = Path(__file__).with_name("assets") / "app-icon.png"
    if icon_path.is_file():
        app.setWindowIcon(QIcon(str(icon_path)))
    if sys.platform.startswith("linux"):
        app.setDesktopFileName("net.fishao.Market")
    return app


# Register once; a second call is a no-op because Qt warns about duplicates.
_QML_TYPES_REGISTERED: bool = False


def register_qml_types() -> None:
    """Expose the UI controllers to QML as the ``FishaoMarket`` 1.0 module.

    These objects are supplied by Python (the root context property or a
    property on ``Market``), so QML must not create its own instances.
    """
    global _QML_TYPES_REGISTERED
    if _QML_TYPES_REGISTERED:
        return
    from PySide6.QtCore import QObject
    from PySide6.QtQml import qmlRegisterUncreatableType

    from ..shop.service import ShopHudService
    from .catalog import Catalog
    from .controller import Market
    from .history import History

    types: tuple[tuple[type[QObject], str], ...] = (
        (Market, "Market"),
        (Catalog, "Catalog"),
        (History, "History"),
        (ShopHudService, "ShopHudService"),
    )
    for type_obj, name in types:
        qmlRegisterUncreatableType(
            type_obj,
            "FishaoMarket",
            1,
            0,
            name,  # type: ignore[arg-type]  # PySide6 stubs say bytes; runtime wants str.
            "Provided by the FISHAO Market Python application.",  # type: ignore[arg-type]
        )
    _QML_TYPES_REGISTERED = True


def _engine(market: Market) -> QQmlApplicationEngine | None:
    """Register the QML types, load the main window and return its engine."""
    from PySide6.QtCore import QUrl
    from PySide6.QtQml import QQmlApplicationEngine

    register_qml_types()
    engine = QQmlApplicationEngine()
    engine.rootContext().setContextProperty("market", market)
    # ``QQmlApplicationEngine.warnings`` is a signal; collect the load errors
    # before loading so a broken QML file can be reported.
    warnings: list[QQmlError] = []
    engine.warnings.connect(warnings.extend)
    engine.load(QUrl.fromLocalFile(str(Path(__file__).with_name("qml") / "main.qml")))
    if not engine.rootObjects():
        for warning in warnings:
            print(warning.toString(), file=sys.stderr)
        return None
    return engine


class _CheckOutcome(TypedDict):
    """Result of the headless ``--check`` run: exit code plus the failure."""

    code: int
    error: BaseException | None


def _check() -> int:
    """Run the headless smoke check used by packaging and CI."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from tempfile import TemporaryDirectory

    from PySide6.QtCore import QObject, QTimer

    from .controller import Market

    app = _make_app(sys.argv)
    outcome: _CheckOutcome = {"code": 1, "error": None}
    with TemporaryDirectory() as folder:
        base = Path(folder)
        # The bundled seed is catalog-only; give the chart one price to draw.
        from contextlib import closing

        from ..store import Store

        with closing(Store(base / "fishao.sqlite3")) as store:
            store.add_manual(17, "2026-12-19", 0, 20)
        market = Market(base / "fishao.sqlite3", base / "market.sqlite3", auto_sync=False)
        engine = _engine(market)
        if engine is None:
            return 1
        root = engine.rootObjects()[0]
        market.start()

        def finish(error: BaseException | None = None) -> None:
            outcome["error"] = error
            outcome["code"] = 0 if error is None else 1
            market.shutdown()
            app.quit()

        def pump() -> None:
            try:
                app.processEvents()
                if not market.ready:
                    QTimer.singleShot(20, pump)
                    return
                if market.catalog.rowCount() < 600:
                    raise RuntimeError("The offline catalog did not load.")
                if len(market.catalog.meta) < 600:
                    raise RuntimeError("The bundled custom estimate metadata did not load.")
                custom_role = next(
                    role for role, name in market.catalog._roles.items() if name == "customText"
                )
                if market.catalog.data(market.catalog.index(0), custom_role) == "—":
                    raise RuntimeError("The custom estimate column is empty.")
                market.catalog.filter("#17")
                if market.catalog.rowCount() != 1 or market.catalog.idAt(0) != 17:
                    raise RuntimeError("Search did not isolate fish #17.")
                market.catalog.filter("")
                market.openFish(17)
                QTimer.singleShot(20, pump2)
            except Exception as exc:
                finish(exc)

        def pump2() -> None:
            try:
                app.processEvents()
                if market.historyLoading:
                    QTimer.singleShot(20, pump2)
                    return
                if market.history.pointCount < 1:
                    raise RuntimeError("The chart history did not load.")
                if hasattr(market.history, "zoom") or hasattr(market.history, "fit"):
                    raise RuntimeError("The fixed chart still exposes zoom controls.")
                frame = market.history.frame(800)
                if not frame or not frame.get("runs"):
                    raise RuntimeError("The price chart did not produce runs.")
                page = root.findChild(QObject, "detailPage")
                if page is None or not page.property("visible"):
                    raise RuntimeError("The detail page did not appear in the main window.")
                market.closeDetail()
                if market.detailId != -1 or market.selectedId != 17:
                    raise RuntimeError("Closing the detail lost the selection.")
                if page.property("visible"):
                    raise RuntimeError("The detail page stayed visible after closing.")
                if root.findChild(QObject, "catalogSearch") is None or \
                        root.findChild(QObject, "catalogList") is None:
                    raise RuntimeError("The QML catalog widgets are missing.")
                if root.findChild(QObject, "hudToggle") is None:
                    raise RuntimeError("The QML HUD toggle widget is missing.")
                if getattr(sys, "frozen", False):
                    import numpy as np
                    from PIL import Image, ImageDraw, ImageFont
                    from ..shop.ocr import RapidOcrEngine

                    sample = Image.new("RGB", (180, 64), "white")
                    ImageDraw.Draw(sample).text((12, 4), "Sell: 23", fill="black",
                                                font=ImageFont.load_default(size=38))
                    boxes = RapidOcrEngine().read(np.asarray(sample))
                    if "23" not in " ".join(box.text for box in boxes):
                        raise RuntimeError("Bundled OCR did not recognize the test price.")
                print("check ok:", market.catalog.rowCount(), "fish,",
                      market.history.pointCount, "points for fish #17")
                finish()
            except Exception as exc:
                finish(exc)

        QTimer.singleShot(0, pump)
        app.exec()
    error = outcome["error"]
    if error is not None:
        raise error
    return outcome["code"]


def main(argv: list[str] | None = None) -> int:
    """Start the desktop app, or run ``--check`` when requested."""
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv == ["--check"]:
        return _check()
    log: _StartupLog | None = None
    if os.environ.get("FISHAO_LOG"):
        try:
            log = _StartupLog(os.environ["FISHAO_LOG"])
            log("=== FISHAO Market startup ===")
        except OSError:
            log = None
    app = _make_app(sys.argv)
    from .controller import Market

    database, classic = _paths()
    if log:
        log("app created; data:", database, "classic:", classic)
    market = Market(database, classic)
    if log:
        log("market created")
    engine = _engine(market)
    if log:
        log("engine:", engine is not None, "roots:", len(engine.rootObjects()) if engine else 0)
    if engine is None:
        return 1
    if log:
        _diagnose(log, market, engine, app)
    market.start()
    if log:
        log("start submitted; entering exec")
    code = app.exec()
    if log:
        log("exec finished:", code)
    market.shutdown()
    return code
