"""Disk and network work for the desktop UI. Connections belong to the calling worker."""

from __future__ import annotations

import os
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal, cast

from .. import sources
from ..assets import AssetPackInfo, resolve_asset_pack
from ..hud.hotkey import DEFAULT_HOTKEY
from ..store import (
    DEFAULT_HUD_AUTO_ARM, DEFAULT_HUD_OPACITY, DEFAULT_HUD_STYLE, DEFAULT_PRICING_AUTO_SYNC,
    DEFAULT_SALE_HIGH_THRESHOLD, DEFAULT_SERVER_SYNC_AUTO, DEFAULT_THEME, HUD_STYLES, THEMES,
    Fish, FishHistory, Store, StoreError, market_day,
)
from ..types import (
    EstimateConfig, ExceptionMap, FishBaits, FishFactors, FishLocations, FishMeta, FishSizes,
    FishSpots, Language, LocationCatalog, Message, SpotCatalog,
)


@dataclass
class Result:
    """Everything one background job hands back to the UI thread."""

    messages: list[Message] = field(default_factory=list)
    failed: bool = False
    rows: tuple[list[Fish], list[Fish]] | None = None
    language: Language | Literal[""] = ""
    theme: str = ""
    hud_style: str = ""
    hud_recognition: str = ""
    hud_hotkey: str = DEFAULT_HOTKEY
    hud_opacity: int = DEFAULT_HUD_OPACITY
    hud_auto_arm: bool = DEFAULT_HUD_AUTO_ARM
    sale_high_threshold: int = DEFAULT_SALE_HIGH_THRESHOLD
    wiki: str = ""
    tracker: str = ""
    stats_start: str | None = None
    # stats_start is None both for "whole history" and "not refreshed"; this
    # flag tells the controller which meaning a completed job carries.
    has_stats_start: bool = False
    show_default_estimate: bool | None = None
    custom_config: EstimateConfig | None = None
    custom_defaults: EstimateConfig | None = None
    stats_default_day: str | None = None
    system_exceptions: ExceptionMap | None = None
    meta: FishMeta | None = None
    factors: FishFactors | None = None
    baits: FishBaits | None = None
    sizes: FishSizes | None = None
    locations: LocationCatalog | None = None
    fish_locations: FishLocations | None = None
    location_spots: SpotCatalog | None = None
    fish_spots: FishSpots | None = None
    exceptions: ExceptionMap | None = None
    exception_conflicts: tuple[int, ...] | None = None
    server_sync_revision: int = 0
    server_sync_at: str = ""
    server_sync_auto: bool = DEFAULT_SERVER_SYNC_AUTO
    pricing_auto_sync: bool = DEFAULT_PRICING_AUTO_SYNC
    pricing_etag: str | None = None
    asset_pack_dir: str | None = None
    asset_pack: AssetPackInfo | None = None

    def note(self, key: str, **values: object) -> None:
        """Append one localized status line for the UI thread to render."""
        self.messages.append((key, values))


def _job_path(value: object) -> Path:
    """The controller always dispatches local paths as ``Path`` objects."""
    return Path(cast("str | Path", value))


def _refresh_asset_pack(store: Store, result: Result) -> None:
    """Resolve the configured/detected asset pack and publish its status."""
    configured = store.asset_pack_dir()
    result.asset_pack_dir = configured
    result.asset_pack = resolve_asset_pack(
        configured, data_dir=Path(store.path).parent
    )


def prepare(path: Path) -> Result:
    """Publish a *complete* first-run database without replacing an existing one."""
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as tmp:
            stage = Path(tmp) / "catalog.sqlite3"
            Store(stage).close()  # Creates and seeds the initial catalog.
            try:
                os.link(stage, path)
            except FileExistsError:
                pass  # Another first launch already published its copy.
    with closing(Store(path)) as store:
        store.connection.execute("PRAGMA journal_mode=WAL")
        store.refresh_hud_metrics(market_day().isoformat())
        return refresh(store, Result(), language=True)


def refresh(store: Store, result: Result, *, language: bool = False) -> Result:
    """Reload every catalog value the UI shows from the local database."""
    today = market_day().isoformat()
    stats_start = store.stats_start()
    result.system_exceptions = store.system_exceptions()
    result.exceptions = store.estimate_exceptions()
    fish_stats_starts = store.exception_stats_starts(result.exceptions, result.system_exceptions)
    result.rows = (
        store.summaries(0, today, stats_start, fish_stats_starts),
        store.summaries(1, today, stats_start, fish_stats_starts),
    )
    result.stats_start = stats_start
    result.has_stats_start = True
    result.show_default_estimate = store.show_default_estimate()
    result.wiki = store.last_wiki_day() or ""
    result.tracker = store.setting("estimates_at")[:10]
    result.custom_config = store.custom_estimate_config()
    result.custom_defaults = store.default_estimate_config()
    result.stats_default_day = store.default_stats_from() or ""
    result.meta = store.fish_meta()
    result.factors = store.fish_factors()
    result.baits = store.fish_baits()
    result.sizes = store.fish_sizes()
    result.locations = store.locations()
    result.fish_locations = store.fish_locations()
    result.location_spots = store.location_spots()
    result.fish_spots = store.fish_spots()
    if language:
        # Stored settings are written through the validated UI slots.
        result.language = cast(Language, store.setting("language", "cs"))
        theme_val = store.setting("theme", DEFAULT_THEME)
        result.theme = theme_val if theme_val in THEMES else DEFAULT_THEME
        style_val = store.setting("hud_style", DEFAULT_HUD_STYLE)
        result.hud_style = style_val if style_val in HUD_STYLES else DEFAULT_HUD_STYLE
    result.hud_recognition = store.hud_recognition()
    result.hud_hotkey = store.hud_hotkey()
    result.hud_opacity = store.hud_opacity()
    result.hud_auto_arm = store.hud_auto_arm()
    result.sale_high_threshold = store.sale_high_threshold()
    result.server_sync_revision = store.server_sync_revision()
    result.server_sync_at = store.server_sync_at()
    result.server_sync_auto = store.server_sync_auto()
    result.pricing_auto_sync = store.pricing_auto_sync()
    result.pricing_etag = store.server_pricing_etag()
    _refresh_asset_pack(store, result)
    return result


def tracker(
    store: Store, result: Result, history_enabled: bool = True, estimates_enabled: bool = True,
) -> None:
    """Fetch the Tracker archive and/or its estimates without cross-contamination."""
    # Independent results: losing the archive must not discard new estimates, or vice versa.
    ids, months = store.ids(), store.tracker_archived_months()
    optional = store.catalog_added_ids() & ids
    success = False
    with ThreadPoolExecutor(max_workers=2) as network:
        history_future: Future[sources.TrackerHistory] | None = (
            network.submit(sources.fetch_tracker_history, ids, months)
            if history_enabled else None
        )
        estimates_future: Future[sources.Estimates] | None = (
            network.submit(sources.fetch_estimates, ids, optional)
            if estimates_enabled else None
        )
        if history_future is not None:
            try:
                archive = history_future.result()
                tracker_report = store.add_tracker_history(archive)
                result.note("tracker_history_done", count=tracker_report.added,
                            conflicts=tracker_report.conflicts + archive.ambiguous,
                            unknown=archive.unknown)
                if archive.interruption:
                    result.note("tracker_history_partial")
                    if getattr(archive.interruption, "status", None) == 429:
                        result.note("tracker_history_quota")
                success = True
            except Exception as exc:
                result.note("tracker_history_quota" if getattr(exc, "status", None) == 429
                            else "tracker_history_failed")
        if estimates_future is not None:
            try:
                store.set_estimates(estimates_future.result())
                result.note("tracker_estimates_done")
                success = True
            except Exception:
                result.note("tracker_estimates_failed")
    result.failed = not success


def sync_catalog(
    store: Store, result: Result, add_new: bool = True, update_existing: bool = False,
) -> None:
    """Add or update catalog entries from the versioned wiki assets."""
    if not add_new and not update_existing:
        result.note("sync_none")
        result.failed = True
        return
    try:
        cache = sources.CatalogAssetCache(
            store.source_asset, store.save_source_asset, store.keep_source_assets
        )
        names, meta, factors, baits, sizes, location_catalog, fish_locations = (
            sources.fetch_catalog_details(cache)
        )
    except Exception:
        result.note("sync_failed")
        result.failed = True
        return
    known = store.ids()
    new_ids = sorted(set(names) - known) if add_new else []
    update_ids: set[int] = (set(names) & known) if update_existing else set()
    if add_new and not new_ids:
        result.note("sync_empty")
    if new_ids:
        rows = [(fish_id, names[fish_id][0], names[fish_id][1]) for fish_id in new_ids]
        new_meta: FishMeta = {fish_id: meta[fish_id] for fish_id in new_ids}
        new_factors: FishFactors = {fish_id: factors[fish_id] for fish_id in new_ids if fish_id in factors}
        new_baits: FishBaits = {fish_id: baits[fish_id] for fish_id in new_ids if fish_id in baits}
        new_sizes: FishSizes = {fish_id: sizes[fish_id] for fish_id in new_ids if fish_id in sizes}
        new_locations: FishLocations = {
            fish_id: fish_locations[fish_id] for fish_id in new_ids if fish_id in fish_locations
        }
        today = datetime.now(UTC).date()
        snapshot: sources.MarketSnapshot | None = None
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
                new_sizes, new_locations, location_catalog,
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
            count = store.update_catalog_fish(
                names, meta, factors, baits, sizes, fish_locations, location_catalog, update_ids)
            result.note("sync_updated", count=count)
        except Exception:
            result.note("sync_failed")
            result.failed = True


def run_job(path: Path, action: str, args: tuple[object, ...]) -> Result:
    """Open the database once, run one controller job and collect its result."""
    result = Result()
    with closing(Store(path)) as store:
        # ``args`` is positional so the controller can submit any slot payload;
        # the casts document the shape each action expects.
        if action == "language":
            store.set_language(cast(str, args[0]))
            return result
        if action == "theme":
            store.set_theme(cast(str, args[0]))
            return result
        if action == "hud_style":
            store.set_hud_style(cast(str, args[0]))
            return result
        if action == "hud_recognition":
            store.set_hud_recognition(cast(str, args[0]))
            return result
        if action == "hud_hotkey":
            result.hud_hotkey = store.set_hud_hotkey(cast(str, args[0]))
            return result
        if action == "hud_opacity":
            store.set_hud_opacity(cast(int, args[0]))
            return result
        if action == "hud_auto_arm":
            store.set_hud_auto_arm(cast(bool, args[0]))
            return result
        if action == "sale_high_threshold":
            result.sale_high_threshold = store.set_sale_high_threshold(cast(int, args[0]))
            return result
        if action == "server_sync_auto":
            result.server_sync_auto = store.set_server_sync_auto(cast(bool, args[0]))
            return result
        if action == "pricing_auto_sync":
            result.pricing_auto_sync = store.set_pricing_auto_sync(cast(bool, args[0]))
            return result
        if action == "asset_pack_dir":
            store.set_asset_pack_dir(cast("str | None", args[0]))
            _refresh_asset_pack(store, result)
            return result
        if action == "server_pricing_apply":
            pricing_payload = cast(sources.ServerPricingPayload, args[0])
            manual = bool(args[1]) if len(args) > 1 else False
            if not manual and not (store.pricing_auto_sync() and store.server_sync_auto()):
                result.pricing_etag = store.server_pricing_etag()
                return result
            changed = store.apply_server_pricing(pricing_payload)
            result.pricing_etag = store.server_pricing_etag()
            if changed:
                return refresh(store, result)
            return result
        if action == "stats_start":
            store.set_stats_start(cast("str | None", args[0]))
            return refresh(store, result)
        if action == "show_default_estimate":
            result.show_default_estimate = store.set_show_default_estimate(cast(bool, args[0]))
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
            result.exceptions = store.set_estimate_exception(cast(int, args[0]), args[1])
            result.note("exception_saved")
            return refresh(store, result)
        if action == "exception_delete":
            result.exceptions = store.delete_estimate_exception(cast(int, args[0]))
            result.note("exception_deleted")
            return refresh(store, result)
        if action == "sync_catalog":
            add_new, update_existing = args if args else (True, False)
            sync_catalog(store, result, bool(add_new), bool(update_existing))
            return refresh(store, result)
        if action == "export":
            target = _job_path(args[0])
            day_from = cast(str, args[1]) if len(args) > 1 else ""
            day_to = cast(str, args[2]) if len(args) > 2 else ""
            store.export(target, day_from or None, day_to or None)
            result.note("export_done", name=target.name)
            return result
        if action == "export_exceptions":
            target = _job_path(args[0])
            store.export_exceptions(target)
            result.note("exception_export_done", name=target.name)
            return result
        if action == "import_exceptions":
            source, overwrite = args
            import_report = store.import_exceptions(_job_path(source), cast("bool | None", overwrite))
            result.exception_conflicts = import_report.conflicts if not import_report.applied else None
            if not import_report.applied:
                result.note("exception_import_conflict", count=len(import_report.conflicts))
                return result
            result.exceptions = store.estimate_exceptions()
            result.note(
                "exception_import_done",
                added=import_report.added,
                replaced=import_report.replaced,
                kept=import_report.kept,
                unknown=import_report.unknown,
            )
            return refresh(store, result)
        if action == "restore":
            merge = bool(args[1]) if len(args) > 1 else False
            store.restore(_job_path(args[0]), merge=merge)
            result.note("restore_merged_done" if merge else "restore_done")
        elif action == "csv":
            csv_snapshot = sources.read_tracker_csv(_job_path(args[0]), store.ids())
            csv_report = store.add_tracker_history(csv_snapshot)
            result.note("tracker_history_done", count=csv_report.added,
                        conflicts=csv_report.conflicts + csv_snapshot.ambiguous,
                        unknown=csv_snapshot.unknown)
        elif action == "wiki":
            today = datetime.now(UTC).date()
            if today.weekday() == 6:
                result.note("wiki_closed")
                return result
            had_day = store.has_wiki_day(today.isoformat())
            try:
                market_snapshot = sources.fetch_market(store.ids())
            except sources.CatalogChanged:
                result.note("wiki_catalog_changed")
                return result
            except sources.MarketClosed:
                result.note("wiki_closed")
                return result
            store.add_market(market_snapshot)
            result.note("wiki_updated" if had_day else "wiki_done",
                        day=market_snapshot.day, count=len(market_snapshot.prices))
        elif action == "tracker":
            history, estimates = args if args else (True, True)
            tracker(store, result, bool(history), bool(estimates))
        elif action == "manual":
            fish, day, shiny, amount = args
            # add_manual replaces only an existing manual row; a wiki or
            # Tracker price for the day is protected and reported here.
            if not store.add_manual(cast(int, fish), cast(str, day), cast(int, shiny), cast(int, amount)):
                result.note("manual_exists")
                return result
            result.note("manual_done")
        elif action == "manual_delete":
            fish, day, shiny = args
            if store.remove_manual(cast(int, fish), cast(str, day), cast(int, shiny)):
                result.note("manual_deleted")
            else:
                result.note("manual_delete_none")
        elif action == "server_sync_apply":
            sync_payload = cast(sources.ServerSyncPayload, args[0])
            sync_report = store.apply_server_sync(sync_payload)
            total_prices = sync_report.added_prices + sync_report.updated_prices
            if total_prices > 0 and sync_report.added_fish > 0:
                result.note("server_sync_done", prices=total_prices, fish=sync_report.added_fish)
            elif total_prices > 0:
                result.note("server_sync_prices_done", prices=total_prices)
            elif sync_report.added_fish > 0 or sync_report.updated_fish > 0 or sync_report.estimates_updated:
                result.note("server_sync_updated_done")
            else:
                result.note("server_sync_current")
        else:
            raise ValueError(f"Unknown job: {action}")
        return refresh(store, result, language=action == "restore")


def fetch_server_sync(base_url: str, since_revision: int) -> sources.ServerSyncPayload | None:
    """Fetch full or incremental updates from the sync server without touching SQLite."""
    return sources.fetch_server_sync(base_url, since_revision)


def fetch_server_pricing(
    base_url: str,
    etag: str,
) -> sources.ServerPricingPayload | None:
    """Fetch the combined pricing payload without touching SQLite."""
    return sources.fetch_server_pricing(base_url, etag)


def load_history(path: Path, fish_id: int, shiny: int) -> FishHistory:
    """Read one fish's chart history without locking the main database."""
    with closing(Store(path, read_only=True)) as store:
        return store.fish_history(fish_id, shiny)
