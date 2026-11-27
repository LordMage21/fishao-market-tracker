"""Disk and network work for the desktop UI. Connections belong to the calling worker."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import sources
from ..store import Fish, Store, StoreError


@dataclass
class Result:
    messages: list = field(default_factory=list)
    failed: bool = False
    rows: tuple[list[Fish], list[Fish]] | None = None
    language: str = ""
    wiki: str = ""
    tracker: str = ""
    custom_config: dict | None = None

    def note(self, key, **values):
        self.messages.append((key, values))


def prepare(path: Path, classic: Path) -> Result:
    """Publish a *complete* first-run database without replacing an existing one."""
    if path.resolve() == classic.resolve():
        raise StoreError("The app needs its own database.")
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as tmp:
            stage = Path(tmp) / "catalog.sqlite3"
            if classic.is_file():
                # SQLite's backup API includes committed WAL pages, unlike copying the file.
                import sqlite3
                with closing(Store(classic, read_only=True)) as old, closing(sqlite3.connect(stage)) as new:
                    old.connection.backup(new)
            with closing(Store(stage)) as store:
                if not classic.is_file():
                    add_bundle(store)
            try:
                os.link(stage, path)
            except FileExistsError:
                pass  # Another first launch already published its copy.
    with closing(Store(path)) as store:
        store.connection.execute("PRAGMA journal_mode=WAL")
        return refresh(store, Result(), language=True)


def refresh(store, result, *, language=False):
    result.rows = store.summaries(0), store.summaries(1)
    result.wiki = store.last_wiki_day() or ""
    result.tracker = store.setting("estimates_at")[:10]
    result.custom_config = store.custom_estimate_config()
    if language:
        result.language = store.setting("language", "cs")
    return result


def add_bundle(store):
    snapshot = sources.read_tracker_csv(sources.TRACKER_BUNDLE, store.ids())
    return store.add_tracker_history(snapshot, bundled=True)


def tracker(store, result):
    # Independent results: losing the archive must not discard new estimates, or vice versa.
    ids, months = store.ids(), store.tracker_archived_months()
    success = False
    with ThreadPoolExecutor(max_workers=2) as network:
        history = network.submit(sources.fetch_tracker_history, ids, months)
        estimates = network.submit(sources.fetch_estimates, ids)
        try:
            snapshot = history.result()
            report = store.add_tracker_history(snapshot)
            result.note("tracker_history_done", count=report.added, conflicts=report.conflicts + snapshot.ambiguous,
                        unknown=snapshot.unknown)
            if snapshot.interruption:
                result.note("tracker_history_partial")
                if getattr(snapshot.interruption, "status", None) == 429:
                    result.note("tracker_history_quota")
            success = True
        except Exception as exc:
            result.note("tracker_history_quota" if getattr(exc, "status", None) == 429 else "tracker_history_failed")
        if not store.has_tracker_bundle():
            try:
                result.note("tracker_bundle_done", count=add_bundle(store).added)
                success = True
            except Exception:
                result.note("tracker_bundle_failed")
        try:
            store.set_estimates(estimates.result())
            result.note("tracker_estimates_done")
            success = True
        except Exception:
            result.note("tracker_estimates_failed")
    result.failed = not success


def run_job(path: Path, action: str, args: tuple) -> Result:
    result = Result()
    with closing(Store(path)) as store:
        if action == "language":
            store.set_language(args[0])
            return result
        if action == "custom_estimate":
            if args and args[0] is not None:
                result.custom_config = store.set_custom_estimate(args[0])
                result.note("custom_saved")
            else:
                result.custom_config = store.reset_custom_estimate()
                result.note("custom_reset")
            return result
        if action == "export":
            store.export(Path(args[0]))
            result.note("export_done", name=Path(args[0]).name)
            return result
        if action == "restore":
            store.restore(Path(args[0]))
            result.note("restore_done")
        elif action == "bundle":
            result.note("tracker_bundle_done", count=add_bundle(store).added)
        elif action == "csv":
            snapshot = sources.read_tracker_csv(Path(args[0]), store.ids())
            report = store.add_tracker_history(snapshot)
            result.note("tracker_history_done", count=report.added, conflicts=report.conflicts + snapshot.ambiguous,
                        unknown=snapshot.unknown)
        elif action == "wiki":
            today = datetime.now(UTC).date()
            if today.weekday() == 6:
                result.note("wiki_closed")
                return result
            if store.has_wiki_day(today.isoformat()):
                result.note("wiki_duplicate", day=today.isoformat())
                return result
            try:
                snapshot = sources.fetch_market(store.ids())
            except sources.MarketClosed:
                result.note("wiki_closed")
                return result
            saved = store.add_market(snapshot)
            result.note("wiki_done" if saved else "wiki_duplicate", day=snapshot.day, count=len(snapshot.prices))
        elif action == "tracker":
            tracker(store, result)
        elif action == "manual":
            fish, day, shiny, amount, replace = args
            existing = store.observation(fish, day, shiny)
            if existing and existing[1] == "wiki":
                result.note("manual_exists")
                return result
            if existing and not replace:
                result.note("manual_replace", price=existing[0])
                return result
            if not store.add_manual(fish, day, shiny, amount):
                result.note("manual_exists")
                return result
            result.note("manual_done")
        else:
            raise ValueError(f"Unknown job: {action}")
        return refresh(store, result, language=action == "restore")


def load_history(path, fish_id, shiny):
    with closing(Store(path, read_only=True)) as store:
        return store.fish_history(fish_id, shiny)
