"""Disk and network work for the desktop UI. Connections belong to the calling worker."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory

from .. import sources
from ..store import (
    DEFAULT_HUD_AUTO_ARM, DEFAULT_HUD_OPACITY, DEFAULT_HUD_STYLE, DEFAULT_THEME, HUD_STYLES,
    THEMES, Fish, Store, StoreError, market_day,
)


@dataclass
class Result:
    messages: list = field(default_factory=list)
    failed: bool = False
    rows: tuple[list[Fish], list[Fish]] | None = None
    language: str = ""
    theme: str = ""
    hud_style: str = ""
    hud_opacity: int = DEFAULT_HUD_OPACITY
    hud_auto_arm: bool = DEFAULT_HUD_AUTO_ARM
    wiki: str = ""
    tracker: str = ""
    custom_config: dict | None = None
    meta: dict | None = None
    factors: dict | None = None
    baits: dict | None = None
    exceptions: dict | None = None
    exception_conflicts: tuple[int, ...] | None = None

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
            else:
                Store(stage).close()  # Creates and seeds the initial catalog.
            try:
                os.link(stage, path)
            except FileExistsError:
                pass  # Another first launch already published its copy.
    with closing(Store(path)) as store:
        store.connection.execute("PRAGMA journal_mode=WAL")
        return refresh(store, Result(), language=True)


def refresh(store, result, *, language=False):
    today = market_day().isoformat()
    result.rows = store.summaries(0, today), store.summaries(1, today)
    result.wiki = store.last_wiki_day() or ""
    result.tracker = store.setting("estimates_at")[:10]
    result.custom_config = store.custom_estimate_config()
    result.meta = store.fish_meta()
    result.factors = store.fish_factors()
    result.baits = store.fish_baits()
    result.exceptions = store.estimate_exceptions()
    if language:
        result.language = store.setting("language", "cs")
        theme_val = store.setting("theme", DEFAULT_THEME)
        result.theme = theme_val if theme_val in THEMES else DEFAULT_THEME
        style_val = store.setting("hud_style", DEFAULT_HUD_STYLE)
        result.hud_style = style_val if style_val in HUD_STYLES else DEFAULT_HUD_STYLE
    result.hud_opacity = store.hud_opacity()
    result.hud_auto_arm = store.hud_auto_arm()
    return result


def tracker(store, result, history_enabled=True, estimates_enabled=True):
    # Independent results: losing the archive must not discard new estimates, or vice versa.
    ids, months = store.ids(), store.tracker_archived_months()
    optional = store.catalog_added_ids() & ids
    success = False
    with ThreadPoolExecutor(max_workers=2) as network:
        history = (
            network.submit(sources.fetch_tracker_history, ids, months)
            if history_enabled else None
        )
        estimates = (
            network.submit(sources.fetch_estimates, ids, optional)
            if estimates_enabled else None
        )
        if history is not None:
            try:
                snapshot = history.result()
                report = store.add_tracker_history(snapshot)
                result.note("tracker_history_done", count=report.added,
                            conflicts=report.conflicts + snapshot.ambiguous,
                            unknown=snapshot.unknown)
                if snapshot.interruption:
                    result.note("tracker_history_partial")
                    if getattr(snapshot.interruption, "status", None) == 429:
                        result.note("tracker_history_quota")
                success = True
            except Exception as exc:
                result.note("tracker_history_quota" if getattr(exc, "status", None) == 429
                            else "tracker_history_failed")
        if estimates is not None:
            try:
                store.set_estimates(estimates.result())
                result.note("tracker_estimates_done")
                success = True
            except Exception:
                result.note("tracker_estimates_failed")
    result.failed = not success


def sync_catalog(store, result, add_new=True, update_existing=False):
    if not add_new and not update_existing:
        result.note("sync_none")
        result.failed = True
        return
    try:
        cache = sources.CatalogAssetCache(
            store.source_asset, store.save_source_asset, store.keep_source_assets
        )
        names, meta, factors, baits = sources.fetch_catalog_details(cache)
    except Exception:
        result.note("sync_failed")
        result.failed = True
        return
    known = store.ids()
    new_ids = sorted(set(names) - known) if add_new else []
    update_ids = (set(names) & known) if update_existing else set()
    if add_new and not new_ids:
        result.note("sync_empty")
    if new_ids:
        rows = [(fish_id, names[fish_id][0], names[fish_id][1]) for fish_id in new_ids]
        new_meta = {fish_id: meta[fish_id] for fish_id in new_ids}
        new_factors = {fish_id: factors[fish_id] for fish_id in new_ids if fish_id in factors}
        new_baits = {fish_id: baits[fish_id] for fish_id in new_ids if fish_id in baits}
        today = datetime.now(UTC).date()
        snapshot = None
        added_day = today
        if store.has_wiki_day(today.isoformat()):
            try:
                snapshot = sources.fetch_market(known | set(new_ids))
            except (sources.MarketClosed, sources.SourceError):
                # Keep today's complete snapshot valid; the new fish start later.
                added_day = today + timedelta(days=1)
                while added_day.weekday() == 6:
                    added_day += timedelta(days=1)
                result.note("sync_prices_failed", day=added_day.isoformat())
        try:
            count = store.add_catalog_fish(
                rows, new_meta, added_day.isoformat(), snapshot, new_factors, new_baits,
            )
            result.note("sync_done", count=count, day=added_day.isoformat())
            if snapshot is not None:
                result.note("sync_prices_done")
        except Exception:
            result.note("sync_failed")
            result.failed = True
            return
    if update_ids:
        try:
            count = store.update_catalog_fish(names, meta, factors, baits, update_ids)
            result.note("sync_updated", count=count)
        except Exception:
            result.note("sync_failed")
            result.failed = True


def run_job(path: Path, action: str, args: tuple) -> Result:
    result = Result()
    with closing(Store(path)) as store:
        if action == "language":
            store.set_language(args[0])
            return result
        if action == "theme":
            store.set_theme(args[0])
            return result
        if action == "hud_style":
            store.set_hud_style(args[0])
            return result
        if action == "hud_opacity":
            store.set_hud_opacity(args[0])
            return result
        if action == "hud_auto_arm":
            store.set_hud_auto_arm(args[0])
            return result
        if action == "custom_estimate":
            if args and args[0] is not None:
                result.custom_config = store.set_custom_estimate(args[0])
                result.note("custom_saved")
            else:
                result.custom_config = store.reset_custom_estimate()
                result.note("custom_reset")
            return result
        if action == "exception_save":
            result.exceptions = store.set_estimate_exception(args[0], args[1])
            result.note("exception_saved")
            return refresh(store, result)
        if action == "exception_delete":
            result.exceptions = store.delete_estimate_exception(args[0])
            result.note("exception_deleted")
            return refresh(store, result)
        if action == "sync_catalog":
            add_new, update_existing = args if args else (True, False)
            sync_catalog(store, result, add_new, update_existing)
            return refresh(store, result)
        if action == "export":
            store.export(Path(args[0]))
            result.note("export_done", name=Path(args[0]).name)
            return result
        if action == "export_exceptions":
            store.export_exceptions(Path(args[0]))
            result.note("exception_export_done", name=Path(args[0]).name)
            return result
        if action == "import_exceptions":
            path, overwrite = args
            report = store.import_exceptions(Path(path), overwrite)
            result.exception_conflicts = report.conflicts if not report.applied else None
            if not report.applied:
                result.note("exception_import_conflict", count=len(report.conflicts))
                return result
            result.exceptions = store.estimate_exceptions()
            result.note(
                "exception_import_done",
                added=report.added,
                replaced=report.replaced,
                kept=report.kept,
                unknown=report.unknown,
            )
            return refresh(store, result)
        if action == "restore":
            store.restore(Path(args[0]))
            result.note("restore_done")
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
            had_day = store.has_wiki_day(today.isoformat())
            try:
                snapshot = sources.fetch_market(store.ids())
            except sources.CatalogChanged:
                result.note("wiki_catalog_changed")
                return result
            except sources.MarketClosed:
                result.note("wiki_closed")
                return result
            store.add_market(snapshot)
            result.note("wiki_updated" if had_day else "wiki_done",
                        day=snapshot.day, count=len(snapshot.prices))
        elif action == "tracker":
            history, estimates = args if args else (True, True)
            tracker(store, result, history, estimates)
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
