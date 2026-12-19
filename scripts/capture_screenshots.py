"""Capture offscreen screenshots of the app for pull request descriptions.

Screenshots for a PR are not committed to the repository: the repository is
private, so ``raw.githubusercontent.com`` links do not render for reviewers
without access, and binary PNGs would pile up in the git history.  This script
renders the UI offscreen and writes the PNGs to ``--out``; upload them to a
secret gist and paste the raw URLs into the PR description instead.

The offscreen Qt platform does not inherit the desktop's fonts.  On Windows its
font database stays empty until ``QT_QPA_FONTDIR`` points at the system font
folder; on Linux fontconfig already provides the fonts.  Both cases are handled
before the Qt application is created.
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Mapping, MutableMapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path

ROOT: Path = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    # ``python scripts/capture_screenshots.py`` puts scripts/ first on sys.path,
    # so the application package next to it would not be importable otherwise.
    sys.path.insert(0, str(ROOT))

# The sys.path fix above must run before these imports.
from PySide6.QtCore import QMetaObject, QObject, QTimer
from PySide6.QtGui import QFontDatabase, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine, QQmlExpression
from PySide6.QtQuick import QQuickWindow

from fishao_market.store import Store, StoreError
from fishao_market.ui.app import _engine, _make_app
from fishao_market.ui.controller import Market

SCENES: tuple[str, ...] = ("catalog", "detail", "exceptions", "locations")
DEFAULT_FISH: int = 17
DEFAULT_WIDTH: int = 1280
DEFAULT_HEIGHT: int = 760
POLL_MS: int = 100
TIMEOUT_MS: int = 30_000
SETTLE_MS: int = 700
# The editor animates to 920 px when it edits an existing fish (620 when adding).
EDITOR_WIDTH: int = 919


def font_dir(platform: str, environ: Mapping[str, str]) -> Path | None:
    """Return the font folder the offscreen platform must scan, if any.

    Qt's basic font database is empty on Windows unless ``QT_QPA_FONTDIR`` is
    set; on Linux fontconfig supplies the fonts, so nothing is needed there.
    """
    if platform != "win32" or "QT_QPA_FONTDIR" in environ:
        return None
    fonts = Path(environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    return fonts if fonts.is_dir() else None


def configure_environment(
    environ: MutableMapping[str, str] | None = None,
    platform: str | None = None,
) -> None:
    """Prepare Qt for deterministic, font-capable offscreen rendering."""
    env = os.environ if environ is None else environ
    env.setdefault("QT_QPA_PLATFORM", "offscreen")
    env.setdefault("QT_QUICK_CONTROLS_STYLE", "Fusion")
    env.setdefault("FISHAO_SYNC_URL", "off")
    fonts = font_dir(sys.platform if platform is None else platform, env)
    if fonts is not None:
        env["QT_QPA_FONTDIR"] = str(fonts)


def selected_scenes(names: Sequence[str] | None) -> list[str]:
    """Return the requested scenes in canonical order, or all of them."""
    if not names:
        return list(SCENES)
    return [scene for scene in SCENES if scene in names]


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse the command line of the screenshot tool."""
    parser = argparse.ArgumentParser(
        description="Capture offscreen screenshots of the app for a pull request."
    )
    parser.add_argument(
        "--out",
        type=Path,
        required=True,
        help="folder for the generated PNG files (keep it outside the repository)",
    )
    parser.add_argument(
        "--scene",
        action="append",
        choices=SCENES,
        help="scene to capture; repeat the option for more (default: all)",
    )
    parser.add_argument(
        "--fish",
        type=int,
        default=DEFAULT_FISH,
        help=f"fish id shown in the detail and exception scenes (default: {DEFAULT_FISH})",
    )
    parser.add_argument(
        "--width",
        type=int,
        default=DEFAULT_WIDTH,
        help=f"window width in pixels (default: {DEFAULT_WIDTH})",
    )
    parser.add_argument(
        "--height",
        type=int,
        default=DEFAULT_HEIGHT,
        help=f"window height in pixels (default: {DEFAULT_HEIGHT})",
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument(
        "--backup",
        type=Path,
        help="backup JSON restored into the temporary database for realistic prices",
    )
    source.add_argument(
        "--db",
        type=Path,
        help="existing fishao.sqlite3 copied into the temporary folder (the original is untouched)",
    )
    return parser.parse_args(argv)


@dataclass
class Task:
    """One named step run on the Qt event loop until it reports completion."""

    name: str
    run: Callable[[], bool]


@dataclass
class Capture:
    """Drive the app through the requested scenes and save PNG files."""

    app: QGuiApplication
    window: QQuickWindow
    engine: QQmlApplicationEngine
    market: Market
    out: Path
    fish: int
    scenes: Sequence[str]
    tasks: list[Task] = field(default_factory=list)
    saved: list[Path] = field(default_factory=list)
    error: str | None = None

    def run(self) -> int:
        """Execute the planned scenes and return a process exit code."""
        self.out.mkdir(parents=True, exist_ok=True)
        self.tasks = self._plan()
        QTimer.singleShot(0, self._next)
        self.app.exec()
        if self.error is not None:
            print(f"error: {self.error}", file=sys.stderr)
            return 1
        if not self.saved:
            print("error: no screenshot was saved", file=sys.stderr)
            return 1
        for path in self.saved:
            print(path)
        return 0

    def _plan(self) -> list[Task]:
        """Build the step list from the selected scenes."""
        tasks: list[Task] = [Task("load the offline data", self._ready)]
        builders: dict[str, Callable[[], list[Task]]] = {
            "catalog": self._catalog,
            "detail": self._detail,
            "exceptions": self._exceptions,
            "locations": self._locations,
        }
        for scene in self.scenes:
            tasks.extend(builders[scene]())
        return tasks

    def _next(self) -> None:
        if self.error is not None:
            return
        if not self.tasks:
            self.market.shutdown()
            self.app.quit()
            return
        self._poll(self.tasks[0], time.monotonic())

    def _poll(self, task: Task, started: float) -> None:
        """Run one step; poll again, move on, or fail on timeout."""
        if self.error is not None:
            return
        try:
            done = task.run()
        except Exception as exc:  # A failing step ends the run with its message instead of crashing Qt.
            self._fail(f"{task.name}: {exc}")
            return
        if self.error is not None:
            return
        if time.monotonic() - started > TIMEOUT_MS / 1000:
            self._fail(f"timed out: {task.name}")
            return
        if done:
            self.tasks.pop(0)
            QTimer.singleShot(0, self._next)
        else:
            QTimer.singleShot(POLL_MS, lambda: self._poll(task, started))

    def _fail(self, message: str) -> None:
        self.error = message
        self.market.shutdown()
        self.app.quit()

    def _pause(self, milliseconds: int) -> Callable[[], bool]:
        """Wait a while so the scene can finish painting before a grab."""
        waited = [0]

        def step() -> bool:
            waited[0] += POLL_MS
            return waited[0] >= milliseconds

        return step

    def _save(self, name: str) -> Callable[[], bool]:
        def step() -> bool:
            path = self.out / f"{name}.png"
            if not self.window.grabWindow().save(str(path)):
                self._fail(f"could not save {path}")
            else:
                self.saved.append(path)
            return True

        return step

    def _ready(self) -> bool:
        return bool(self.market.ready) and not bool(self.market.busy)

    def _catalog(self) -> list[Task]:
        return [
            Task("render the catalog", self._pause(SETTLE_MS)),
            Task("save the catalog", self._save("catalog")),
        ]

    def _detail(self) -> list[Task]:
        return [
            Task("open the fish detail", self._open_fish),
            Task("load the price history", self._history_loaded),
            Task("render the fish detail", self._pause(SETTLE_MS)),
            Task("save the fish detail", self._save(f"detail-{self.fish}")),
        ]

    def _exceptions(self) -> list[Task]:
        return [
            Task("open the exceptions manager", self._open_exceptions),
            Task("open the exception editor", self._open_editor),
            Task("render the exception editor", self._editor_visible),
            Task("settle the exception editor", self._pause(SETTLE_MS)),
            Task("save the exception editor", self._save(f"exceptions-{self.fish}")),
        ]

    def _locations(self) -> list[Task]:
        return [
            Task("return to the catalog", self._close_views),
            Task("open the price menu", self._open_price_menu),
            Task("open the location multipliers", self._open_location_factors),
            Task("render the location multipliers", self._location_factors_visible),
            Task("settle the location multipliers", self._pause(SETTLE_MS)),
            Task("save the location multipliers", self._save("locations")),
        ]

    def _close_views(self) -> bool:
        for name in ("exceptionEditor", "exceptionsDialog"):
            view = self.window.findChild(QObject, name)
            if view is not None:
                QMetaObject.invokeMethod(view, "close")
        # closeDetail() is a no-op when no detail is open.
        self.market.closeDetail()
        return True

    def _open_price_menu(self) -> bool:
        button = self.window.findChild(QObject, "customAction")
        if button is None:
            self._fail("the price calculation button was not found")
            return True
        QMetaObject.invokeMethod(button, "click")
        return True

    def _open_location_factors(self) -> bool:
        button = self.window.findChild(QObject, "customLocationFactors")
        if button is None:
            self._fail("the location multipliers button was not found")
            return True
        QMetaObject.invokeMethod(button, "click")
        return True

    def _location_factors_visible(self) -> bool:
        dialog = self.window.findChild(QObject, "locationFactorsDialog")
        return dialog is not None and bool(dialog.property("opened"))

    def _open_fish(self) -> bool:
        self.market.openFish(self.fish)
        if self.market.detailId != self.fish:
            self._fail(f"fish #{self.fish} is not in the catalog")
        return True

    def _history_loaded(self) -> bool:
        return not self.market.historyLoading

    def _open_exceptions(self) -> bool:
        manage = self.window.findChild(QObject, "exceptionsManage")
        if manage is None:
            self._fail("the exceptions manager button was not found")
            return True
        QMetaObject.invokeMethod(manage, "click")
        return True

    def _open_editor(self) -> bool:
        editor = self.window.findChild(QObject, "exceptionEditor")
        if editor is None:
            self._fail("the exception editor was not found")
            return True
        QQmlExpression(self.engine.rootContext(), editor, f"loadFish({self.fish})").evaluate()
        QMetaObject.invokeMethod(editor, "open")
        return True

    def _editor_visible(self) -> bool:
        editor = self.window.findChild(QObject, "exceptionEditor")
        if editor is None:
            return False
        return bool(editor.property("opened")) and int(editor.property("width")) >= EDITOR_WIDTH


def main(argv: Sequence[str] | None = None) -> int:
    """Capture the requested screens; return a process exit code."""
    options = parse_args(argv)
    configure_environment()

    app = _make_app([sys.argv[0]])
    if not QFontDatabase.families():
        print(
            "error: Qt sees no fonts; set QT_QPA_FONTDIR to the system font folder",
            file=sys.stderr,
        )
        return 1

    out = Path(options.out)
    scenes = selected_scenes(options.scene)
    with tempfile.TemporaryDirectory(prefix="fishao-shots-") as folder:
        base = Path(folder)
        database = base / "fishao.sqlite3"
        if options.db is not None:
            source = Path(options.db)
            shutil.copyfile(source, database)
            wal = source.with_name(source.name + "-wal")
            if wal.is_file():
                # A live SQLite database keeps its newest rows in the WAL file.
                shutil.copyfile(wal, database.with_name(database.name + "-wal"))
        else:
            store = Store(database)
            try:
                if options.backup is not None:
                    store.restore(Path(options.backup))
            except StoreError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 1
            finally:
                store.close()

        market = Market(database, base / "market.sqlite3", auto_sync=False)
        engine = _engine(market)
        if engine is None:
            return 1
        window = engine.rootObjects()[0]
        if not isinstance(window, QQuickWindow):
            print("error: the main QML object is not a window", file=sys.stderr)
            return 1
        window.resize(int(options.width), int(options.height))
        window.show()
        market.start()
        capture = Capture(app, window, engine, market, out, int(options.fish), scenes)
        return capture.run()


if __name__ == "__main__":
    raise SystemExit(main())
