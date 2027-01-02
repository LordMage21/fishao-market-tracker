"""Qt-facing state controller (`Market`) and the QML exception-field schema."""

from __future__ import annotations

import os
import re
from collections.abc import Buffer
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, date, datetime
from math import ceil
from pathlib import Path
from time import monotonic
from typing import Literal, Mapping, NamedTuple, TypeAlias, cast

from PySide6.QtCore import (
    QByteArray, QObject, Property, QProcess, QProcessEnvironment, QTimer, Qt, QUrl, Signal, Slot,
)

from .. import __version__
from ..assets import AssetPackInfo, map_image_path, thumbnail_path
from ..estimate import (
    BUILTIN_EXCEPTIONS, DEFAULT_STATS_FROM, default_config, effective_exception, estimate,
    exception_effective_from, fish_collection_map, load_baits, load_collections, load_factors,
    load_fish_locations, load_fish_spots, load_location_spots, load_locations, load_meta,
    load_sizes, normalize_config, normalize_exception, shiny_estimate, spot_parent_map,
    validate_sizes,
)
from ..hud.hotkey import DEFAULT_HOTKEY, normalize_hotkey
from ..hud.service import ShopHudService
from ..sources import ServerPricingPayload, ServerSyncPayload, resolve_sync_url
from ..store import (
    DEFAULT_HUD_AUTO_ARM, DEFAULT_HUD_OPACITY, DEFAULT_HUD_STYLE, DEFAULT_PRICING_AUTO_SYNC,
    DEFAULT_SALE_HIGH_THRESHOLD, DEFAULT_SERVER_SYNC_AUTO, DEFAULT_THEME, HUD_RECOGNITION_MODES,
    HUD_STYLES, MAX_HUD_OPACITY, MAX_PRICE, MAX_SALE_HIGH_THRESHOLD, MIN_HUD_OPACITY,
    MIN_SALE_HIGH_THRESHOLD, THEMES, Fish, FishHistory, market_day, normalize,
)
from ..types import (
    BaitFactors, CollectionCatalog, EstimateConfig, ExceptionMap, ExceptionRule, FishBaits,
    FishCollections, FishFactors, FishLocations, FishMeta, FishSizes, FishSpots, Language,
    LocationCatalog, LocationFactors, LocationSpot, Message, PriceRange, QmlList, QmlMap,
    SpotCatalog,
)
from . import jobs, kde_dialog
from .catalog import Catalog
from .history import History
from .strings import BAIT_LABELS, bait_label, number, percent, price, strings

# A background packet: the job tag, its payload and an optional failure.
JobTag: TypeAlias = tuple[object, ...]
JobPacket: TypeAlias = tuple[JobTag, object, BaseException | None]


class ExceptionField(NamedTuple):
    """One editable field in the QML estimate-exception editor."""

    key: str
    summary_label: str | None
    suffix: str
    kind: Literal["number", "factor", "baits", "locations", "day"]
    summary: Literal["suffix", "label", "factor", "baits", "locations", "day"]


EXCEPTION_FIELDS: tuple[ExceptionField, ...] = (
    ExceptionField("size_min", "exception_size_min", " cm", "number", "label"),
    ExceptionField("size_avg", "exception_size_avg", " cm", "number", "label"),
    ExceptionField("size_max", "exception_size_max", " cm", "number", "label"),
    ExceptionField("rating", None, "★", "number", "suffix"),
    ExceptionField("base", "exception_base", "", "number", "label"),
    ExceptionField("factor", None, "×", "factor", "factor"),
    ExceptionField("baits", None, "", "baits", "baits"),
    ExceptionField("locations", None, "", "locations", "locations"),
    ExceptionField("location_factor", "exception_location_factor", "×", "number", "label"),
    ExceptionField("range_low", "exception_range_low", "×", "number", "label"),
    ExceptionField("range_high", "exception_range", "×", "number", "label"),
    ExceptionField("shiny", "exception_shiny", "×", "number", "label"),
    ExceptionField("effective_from", None, "", "day", "day"),
)

# File-picker actions: (is_save, extension, title string key, filter string
# key, default filename for save dialogs).  Titles/filters reuse existing
# localized strings; the filter key's trailing " (.json)"/" (.csv)" is
# stripped because kde_dialog.build_command adds the suffix itself.
_FILE_PICKERS: dict[str, tuple[bool, str, str, str, str | None]] = {
    "export": (True, "json", "export", "backups", "fishao-backup.json"),
    "export_exceptions": (
        True, "json", "export_choice_exceptions", "exception_backup",
        "fishao-exceptions.json"),
    "exceptions_import": (
        False, "json", "import_choice_exceptions", "exception_backup", None),
    "restore": (False, "json", "restore_title", "backups", None),
    "csv": (False, "csv", "tracker_csv", "tracker_csv_type", None),
}

# Captured at import time so enum comparisons keep working when tests patch
# controller.QProcess with a fake process class.
_CRASH_EXIT: QProcess.ExitStatus = QProcess.ExitStatus.CrashExit
_FAILED_TO_START: QProcess.ProcessError = QProcess.ProcessError.FailedToStart


def _picker_filter_label(text: str) -> str:
    """Drop a trailing ``(.json)``/``(.csv)`` hint from a filter label."""
    label = re.sub(r"\s*\([^()]*\)\s*$", "", str(text or "")).strip()
    return label or str(text or "")


def _enum_matches(value: object, candidate: object) -> bool:
    """Enum equality tolerant of plain-Enum/int/fake-process values."""
    if value is candidate:
        return True
    try:
        if value == candidate:
            return True
    except Exception:
        pass
    candidate_number = getattr(candidate, "value", None)
    if candidate_number is None:
        return False
    try:
        number = int(value)  # type: ignore[call-overload]  # tolerant of fake enum values
    except (TypeError, ValueError):
        number = getattr(value, "value", None)
    return number is not None and number == candidate_number


class Market(QObject):
    """The single API QML uses: state, queues, cooldowns and background jobs."""

    stateChanged = Signal()
    languageChanged = Signal()
    themeChanged = Signal()
    hudStyleChanged = Signal()
    hudRecognitionChanged = Signal()
    hudHotkeyChanged = Signal()
    hudOpacityChanged = Signal()
    hudAutoArmChanged = Signal()
    saleHighThresholdChanged = Signal()
    selectionChanged = Signal()
    detailChanged = Signal()
    detailClosed = Signal()
    customChanged = Signal()
    statsChanged = Signal()
    displayChanged = Signal()
    exceptionsChanged = Signal()
    baitOptionsChanged = Signal()
    locationOptionsChanged = Signal()
    exceptionImportReady = Signal(int)
    fileDialogFallbackRequested = Signal(str)
    restoreChosen = Signal(str)
    cooldownChanged = Signal()
    syncChanged = Signal()
    assetsChanged = Signal()
    _delivered = Signal(object)

    def __init__(
        self,
        path: Path,
        *,
        sync_url: str | None = None,
        auto_sync: bool | None = None,
    ) -> None:
        super().__init__()
        self.path: Path = path
        self._sync_url: str = resolve_sync_url(sync_url)
        self._auto_sync_override: bool | None = auto_sync
        self._server_sync_auto: bool = (
            DEFAULT_SERVER_SYNC_AUTO if auto_sync is None else bool(auto_sync)
        )
        self._sync_state: str = "idle"
        self._sync_revision: int = 0
        self._sync_at: str = ""
        self._sync_in_flight: bool = False
        self._sync_started_once: bool = False
        self._pricing_auto_sync: bool = DEFAULT_PRICING_AUTO_SYNC
        self._pricing_etag: str = ""
        self._pricing_sync_in_flight: bool = False
        self._asset_pack_dir: str = ""
        self._asset_pack: AssetPackInfo = AssetPackInfo()
        self._asset_pack_error: str = ""
        self._asset_revision: int = 0
        self._list: Catalog = Catalog(self)
        self._history: History = History(self)
        self._shop_hud: ShopHudService = ShopHudService(
            self,
            data_dir=Path(path).parent,
            db_path=Path(path),
        )
        try:
            self._meta: FishMeta = load_meta()
        except Exception:
            self._meta = {}
        try:
            self._factors: FishFactors = load_factors()
        except Exception:
            self._factors = {}
        try:
            self._baits: FishBaits = load_baits()
        except Exception:
            self._baits = {}
        try:
            self._sizes: FishSizes = load_sizes()
        except Exception:
            self._sizes = {}
        try:
            self._locations: LocationCatalog = load_locations()
        except Exception:
            self._locations = {}
        try:
            self._fish_locations: FishLocations = load_fish_locations()
        except Exception:
            self._fish_locations = {}
        try:
            self._location_spots: SpotCatalog = load_location_spots()
        except Exception:
            self._location_spots = {}
        try:
            self._fish_spots: FishSpots = load_fish_spots()
        except Exception:
            self._fish_spots = {}
        try:
            self._collections: CollectionCatalog = load_collections()
        except Exception:
            self._collections = {}
        self._fish_collections: FishCollections = fish_collection_map(self._collections)
        self._list.set_meta(self._meta)
        self._list.set_factors(self._factors)
        self._list.set_baits(self._baits)
        self._list.set_locations(self._fish_locations, self._locations)
        self._list.set_spots(self._location_spots, self._fish_spots)
        self._list.set_collections(self._fish_collections)
        self._exceptions: ExceptionMap = {}
        self._system_exceptions: ExceptionMap = BUILTIN_EXCEPTIONS
        self._list.set_exceptions(self._exceptions)
        self._list.set_system_exceptions(self._system_exceptions)
        self._exception_import_path: Path | None = None
        self._file_dialog_process: QProcess | None = None
        self._file_dialog_state: dict[str, bool] | None = None
        self._last_dialog_dir: Path | None = None
        self._defaults: EstimateConfig = default_config()
        self._custom: EstimateConfig = default_config()
        self._stats_default_day: str = DEFAULT_STATS_FROM or ""
        self._stats_start: str | None = None
        self._show_default_estimate: bool = False
        # Inclusive day range for the next prices export; empty means open.
        self._export_range: tuple[str, str] = ("", "")
        self._rows: tuple[list[Fish], list[Fish]] = ([], [])
        self._lang: Language = "cs"
        self._words: dict[str, str] = strings("cs")
        self._sync_exception_hints()
        self._theme: str = DEFAULT_THEME
        self._hud_style: str = DEFAULT_HUD_STYLE
        self._hud_recognition: str = ""
        self._hud_hotkey: str = DEFAULT_HOTKEY
        self._hud_hotkey_error: str = ""
        self._hud_opacity: int = DEFAULT_HUD_OPACITY
        self._hud_auto_arm: bool = DEFAULT_HUD_AUTO_ARM
        self._sale_high_threshold: int = DEFAULT_SALE_HIGH_THRESHOLD
        self._auto_arm_applied: bool = False
        self._busy: str = "startup"
        self._ready: bool = False
        self._error: bool = False
        self._messages: list[Message] = []
        self._dates: tuple[str, str] = ("", "")
        self._selected: int = -1
        self._detail: int = -1
        self._variant: int = 0
        self._detail_variant: int = 0
        self._loading: bool = False
        self._ticket: int = 0
        # A slow network request never sits ahead of opening another fish.
        self._writer: ThreadPoolExecutor = ThreadPoolExecutor(1, thread_name_prefix="market-update")
        self._reader: ThreadPoolExecutor = ThreadPoolExecutor(1, thread_name_prefix="market-detail")
        self._sync_net: ThreadPoolExecutor = ThreadPoolExecutor(1, thread_name_prefix="market-sync")
        self._pending_read: Future[None] | None = None
        self._closed: bool = False
        self._cooldown_until: dict[str, float] = {"wiki": 0.0, "tracker": 0.0, "server": 0.0}
        self._cooldown_seen: tuple[int, int, int] = (0, 0, 0)
        self._cooldown_timer: QTimer = QTimer(self)
        self._cooldown_timer.setInterval(250)
        self._cooldown_timer.timeout.connect(self._tick_cooldowns)
        self._delivered.connect(self._receive, Qt.ConnectionType.QueuedConnection)
        self.destroyed.connect(self._discard_file_dialog_process)
        # Propagate HUD capture-reset availability changes to QML.
        try:
            self._shop_hud.stateChanged.connect(lambda: self.stateChanged.emit())
        except Exception:
            pass

    # Annotating the QML handles with their concrete controllers keeps the rest
    # of the app typed; PySide6's Property descriptor is only a runtime detail.
    catalog: Catalog = Property(QObject, lambda self: self._list, constant=True)  # type: ignore[assignment]
    history: History = Property(QObject, lambda self: self._history, constant=True)  # type: ignore[assignment]
    shopHud: ShopHudService = Property(QObject, lambda self: self._shop_hud, constant=True)  # type: ignore[assignment]
    words = Property("QVariantMap", lambda self: self._words, notify=languageChanged)  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
    language = Property(str, lambda self: self._lang, notify=languageChanged)
    themeName = Property(str, lambda self: self._theme, notify=themeChanged)
    appVersion = Property(str, lambda self: __version__, constant=True)
    hudStyle = Property(str, lambda self: self._hud_style, notify=hudStyleChanged)
    hudRecognition = Property(
        str, lambda self: self._effective_hud_recognition(), notify=hudRecognitionChanged
    )
    hudHotkey = Property(str, lambda self: self._effective_hud_hotkey(), notify=hudHotkeyChanged)
    hudHotkeyError = Property(str, lambda self: self._hud_hotkey_error, notify=hudHotkeyChanged)
    hudHotkeyPortalManaged = Property(
        bool, lambda self: bool(getattr(self._shop_hud, "hotkeyPortalManaged", False)),
        notify=stateChanged,
    )
    hudOpacity = Property(int, lambda self: self._hud_opacity, notify=hudOpacityChanged)
    hudAutoArm = Property(bool, lambda self: self._hud_auto_arm, notify=hudAutoArmChanged)
    saleHighThreshold = Property(
        int, lambda self: self._sale_high_threshold, notify=saleHighThresholdChanged,
    )
    captureResetAvailable = Property(
        bool, lambda self: bool(getattr(self._shop_hud, "captureResetAvailable", False)),
        notify=stateChanged,
    )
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
    detailSize = Property(str, lambda self: self._detail_size(), notify=detailChanged)
    detailLocations = Property(str, lambda self: self._detail_locations(), notify=detailChanged)
    detailCollections = Property(str, lambda self: self._detail_collections(), notify=detailChanged)
    detailSpotIds = Property(
        "QVariantList",  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
        lambda self: self._detail_spot_ids(),
        notify=detailChanged,
    )
    detailHasZones = Property(bool, lambda self: self._detail_has_zones(), notify=detailChanged)
    detailExceptionState = Property(
        str, lambda self: self._detail_exception_state(), notify=detailChanged,
    )
    detailExceptionSummary = Property(
        str, lambda self: self._detail_exception_summary(), notify=detailChanged,
    )
    detailStats = Property("QVariantMap", lambda self: self._detail_stats(), notify=detailChanged)  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
    customConfig = Property("QVariantMap", lambda self: self._custom, notify=customChanged)  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
    customDefaults = Property("QVariantMap", lambda self: self._defaults, notify=customChanged)  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
    pricingAutoSync = Property(bool, lambda self: self._pricing_auto_sync, notify=syncChanged)
    statsStart = Property(str, lambda self: self._stats_start or "", notify=statsChanged)
    statsDefaultDay = Property(str, lambda self: self._stats_default_day, notify=statsChanged)
    showDefaultEstimate = Property(
        bool, lambda self: self._show_default_estimate, notify=displayChanged,
    )
    customModified = Property(
        bool, lambda self: self._custom != normalize_config(self._defaults),
        notify=customChanged,
    )
    estimateExceptions = Property("QVariantList", lambda self: self._exception_rows(),  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
                                  notify=exceptionsChanged)
    exceptionFishOptions = Property("QVariantList", lambda self: self._fish_options(),  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
                                     notify=exceptionsChanged)
    baitOptions = Property("QVariantList", lambda self: self._bait_options(),  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
                           notify=baitOptionsChanged)
    locationOptions = Property("QVariantList", lambda self: self._location_options(),  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
                               notify=locationOptionsChanged)
    rarityOptions = Property(
        "QVariantList",  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
        lambda self: [{"key": str(rating), "label": f"{rating}★"} for rating in range(1, 6)],
        notify=languageChanged,
    )
    collectionOptions = Property(
        "QVariantList",  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
        lambda self: self._collection_options(),
        notify=languageChanged,
    )
    zoneGuideSpots = Property("QVariantList", lambda self: self._zone_guide_spots(),  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
                              notify=locationOptionsChanged)
    locationFactorRows = Property("QVariantList", lambda self: self._location_factor_rows(),  # type: ignore[arg-type]  # PySide6 stubs only accept type objects; QML needs the string.
                                  notify=customChanged)
    wikiCooldown = Property(int, lambda self: self._remaining("wiki"), notify=cooldownChanged)
    trackerCooldown = Property(int, lambda self: self._remaining("tracker"), notify=cooldownChanged)
    serverSyncCooldown = Property(int, lambda self: self._remaining("server"), notify=cooldownChanged)
    syncState = Property(str, lambda self: self._sync_state, notify=syncChanged)
    syncing = Property(bool, lambda self: self._sync_in_flight, notify=syncChanged)
    serverSyncAvailable = Property(bool, lambda self: bool(self._sync_url), constant=True)
    serverSyncAuto = Property(bool, lambda self: self._server_sync_auto, notify=syncChanged)
    assetPackDir = Property(str, lambda self: self._asset_pack_dir, notify=assetsChanged)
    assetPackRoot = Property(
        str, lambda self: str(self._asset_pack.root) if self._asset_pack.root else "",
        notify=assetsChanged,
    )
    assetPackSource = Property(str, lambda self: self._asset_pack.source, notify=assetsChanged)
    assetPackFishCount = Property(
        int, lambda self: self._asset_pack.fish_count, notify=assetsChanged,
    )
    assetPackMapCount = Property(
        int, lambda self: self._asset_pack.map_count, notify=assetsChanged,
    )
    assetPackHasDescriptors = Property(
        bool, lambda self: self._asset_pack.descriptors is not None, notify=assetsChanged,
    )
    assetPackError = Property(str, lambda self: self._asset_pack_error, notify=assetsChanged)
    assetRevision = Property(int, lambda self: self._asset_revision, notify=assetsChanged)

    def _name(self, alternate: bool) -> str:
        row = self._list.rows.get(self._detail)
        if not row:
            return ""
        return row.name_en if (self._lang == "en") != alternate else row.name_cs

    def _detail_rating(self) -> int:
        meta = self._meta.get(self._detail)
        return meta[0] if meta else 0

    def _detail_factor(self) -> float:
        return self._factors.get(self._detail, 1.0)

    def _detail_rarity_note(self) -> str:
        factor = self._detail_factor()
        if factor >= 1:
            return self._words["rarity_common_note"]
        number = f"{1 / factor:g}"
        if self._lang == "cs":
            number = number.replace(".", ",")
        return self._words["rarity_extra_note"].format(multiplier=number)

    def _detail_baits(self) -> str:
        baits = self._baits.get(self._detail, ())
        if not baits:
            return "—"
        return ", ".join(bait_label(key, self._lang) for key in baits)

    def _detail_size(self) -> str:
        sizes = self._sizes.get(self._detail)
        if not sizes:
            return "—"
        minimum, average, maximum = sizes
        return self._words["size_value"].format(min=minimum, avg=average, max=maximum)

    def _spots_by_parent(self) -> dict[int, list[LocationSpot]]:
        """Group known sub-locations under their parent location ID in stable ID order."""
        grouped: dict[int, list[LocationSpot]] = {}
        for spot in sorted(self._location_spots.values(), key=lambda item: item["id"]):
            grouped.setdefault(spot["parent_id"], []).append(spot)
        return grouped

    def _format_locations_with_spots(
        self, locations: tuple[int, ...], spots: tuple[int, ...] = (),
    ) -> str:
        """Render locations with child spots grouped under their parent location."""
        en = self._lang == "en"
        all_by_parent = self._spots_by_parent()
        ordered_loc_ids: list[int] = []
        present_spot_ids: list[int] = []
        seen_spots: set[int] = set()
        for loc_id in locations:
            if loc_id in self._location_spots:
                if loc_id not in seen_spots:
                    seen_spots.add(loc_id)
                    present_spot_ids.append(loc_id)
            else:
                ordered_loc_ids.append(loc_id)
        for spot_id in spots:
            if spot_id in self._location_spots and spot_id not in seen_spots:
                seen_spots.add(spot_id)
                present_spot_ids.append(spot_id)
        spots_for_parent: dict[int, list[LocationSpot]] = {}
        for spot_id in sorted(present_spot_ids):
            spot = self._location_spots[spot_id]
            spots_for_parent.setdefault(spot["parent_id"], []).append(spot)

        def format_parent(parent_id: int) -> str:
            parent_name = self._locations.get(parent_id, (f"#{parent_id}", 0))[0]
            child_spots = spots_for_parent.get(parent_id)
            if not child_spots:
                return parent_name
            total_for_parent = len(all_by_parent.get(parent_id, ()))
            # When every sub-location of a multi-zone area is covered, show just the parent.
            if total_for_parent > 1 and len(child_spots) == total_for_parent:
                return parent_name
            labels = [
                spot["code"]
                if spot.get("map_group") == "palm_island"
                else spot["name_en"] if en else spot["name_cs"]
                for spot in child_spots
            ]
            return f"{parent_name} ({', '.join(labels)})"

        parts: list[str] = []
        emitted: set[int] = set()
        for loc_id in ordered_loc_ids:
            if loc_id in emitted:
                continue
            emitted.add(loc_id)
            parts.append(format_parent(loc_id))
        for parent_id in spots_for_parent:
            if parent_id in emitted:
                continue
            emitted.add(parent_id)
            parts.append(format_parent(parent_id))
        return ", ".join(parts)

    def _detail_locations(self) -> str:
        locations = self._fish_locations.get(self._detail, ())
        spots = self._fish_spots.get(self._detail, ())
        if not locations and not spots:
            return "—"
        return self._format_locations_with_spots(locations, spots)

    def _detail_collections(self) -> str:
        cids = self._fish_collections.get(self._detail, ())
        if not cids:
            return ""
        en = self._lang == "en"
        labels: list[str] = []
        for cid in cids:
            entry = self._collections.get(cid)
            if entry is not None:
                labels.append(entry["name_en"] if en else entry["name_cs"])
        return ", ".join(labels)

    def _collection_options(self) -> QmlList:
        """All non-location species collections in bundled JSON order."""
        en = self._lang == "en"
        return [
            {
                "key": cid,
                "label": entry["name_en"] if en else entry["name_cs"],
            }
            for cid, entry in self._collections.items()
        ]

    def _detail_spot_ids(self) -> list[str]:
        return [str(spot_id) for spot_id in self._fish_spots.get(self._detail, ())]

    def _detail_has_zones(self) -> bool:
        return any(
            self._location_spots.get(spot_id, {}).get("map_group") == "palm_island"
            for spot_id in self._fish_spots.get(self._detail, ())
        )

    def _detail_exception_state(self) -> str:
        if self._detail < 0:
            return ""
        return self._exception_state(
            self._detail in self._system_exceptions,
            self._detail in self._exceptions,
        )

    def _detail_exception_summary(self) -> str:
        if self._detail < 0:
            return ""
        merged = effective_exception(self._detail, self._exceptions, self._system_exceptions)
        if not merged:
            return ""
        return self._exception_summary(merged)

    def _bait_options(self) -> QmlList:
        """All known bait types in a stable, localized order."""
        keys = list(BAIT_LABELS)
        known = set(keys)
        extras = {
            key for values in self._baits.values() for key in values if key not in known
        }
        keys.extend(sorted(extras))
        return [{"key": key, "label": bait_label(key, self._lang)} for key in keys]

    @staticmethod
    def _location_rank(location_id: int) -> int:
        """World map first, then hidden places, tournaments, club and home."""
        if location_id < 100:
            return 0
        if location_id < 200:
            return 3 if location_id == 112 else 1
        if location_id < 300:
            return 2
        return 4

    def _location_category(self, location_id: int) -> tuple[str, str, int]:
        """Return ``(category_key, localized_heading, sort_rank)`` for a location ID."""
        if location_id < 100:
            return ("world", self._words["loc_cat_world"], 0)
        if location_id == 112 or location_id >= 300:
            return ("personal", self._words["loc_cat_personal"], 3)
        if location_id < 200:
            return ("special", self._words["loc_cat_special"], 1)
        return ("tournament", self._words["loc_cat_tournament"], 2)

    def _location_options(self) -> QmlList:
        """Every known location in map order with category metadata and child spots."""
        en = self._lang == "en"
        grouped = self._spots_by_parent()
        options: QmlList = []
        for location_id, (name, level) in sorted(
            self._locations.items(),
            key=lambda item: (
                self._location_category(item[0])[2],
                self._location_rank(item[0]),
                item[0],
            ),
        ):
            cat_key, cat_label, _rank = self._location_category(location_id)
            options.append({
                "key": str(location_id),
                "label": name,
                "level": level,
                "category": cat_key,
                "categoryLabel": cat_label,
                "spots": [
                    {
                        "key": str(spot["id"]),
                        "code": spot["code"],
                        "label": spot["name_en"] if en else spot["name_cs"],
                        "hint": spot["hint_en"] if en else spot["hint_cs"],
                        "mapGroup": spot.get("map_group", ""),
                    }
                    for spot in grouped.get(location_id, ())
                ],
            })
        return options

    def _zone_guide_spots(self) -> QmlList:
        """All sub-locations sorted by ID for the zone guide modal."""
        en = self._lang == "en"
        spots: QmlList = []
        for spot_id, spot in sorted(self._location_spots.items()):
            parent_id = spot["parent_id"]
            spots.append({
                "id": str(spot_id),
                "parentId": str(parent_id),
                "parentName": self._locations.get(parent_id, (f"#{parent_id}", 0))[0],
                "code": spot["code"],
                "label": spot["name_en"] if en else spot["name_cs"],
                "hint": spot["hint_en"] if en else spot["hint_cs"],
                "mapGroup": spot.get("map_group", ""),
            })
        return spots

    def _location_factor_rows(self) -> QmlList:
        """Current, fallback and effective multiplier for every location and its spots."""
        config = self._custom
        en = self._lang == "en"
        grouped = self._spots_by_parent()
        rows: QmlList = []
        known = set(self._locations)
        known_spots = set(self._location_spots)
        extras = sorted(
            {int(key) for key in config["location_factors"]} - known - known_spots
        )
        entries = [(location_id, *self._locations[location_id])
                   for location_id in sorted(
                       known,
                       key=lambda lid: (
                           self._location_category(lid)[2],
                           self._location_rank(lid),
                           lid,
                       ))
                   ] + [(location_id, f"#{location_id}", 0) for location_id in extras]
        for location_id, name, level in entries:
            cat_key, cat_label, _rank = self._location_category(location_id)
            fallback = 1 + (0 if level == 100 else level) / config["level_step"]
            value = config["location_factors"].get(str(location_id), fallback)
            spot_rows: QmlList = []
            for spot in grouped.get(location_id, ()):
                spot_key = str(spot["id"])
                direct = config["location_factors"].get(spot_key)
                spot_rows.append({
                    "key": spot_key,
                    "parentKey": str(location_id),
                    "label": spot["name_en"] if en else spot["name_cs"],
                    "code": spot["code"],
                    "value": value if direct is None else direct,
                    "fallback": value,
                    "inherited": direct is None,
                })
            rows.append({
                "key": str(location_id),
                "parentKey": "",
                "code": "",
                "label": name,
                "category": cat_key,
                "categoryLabel": cat_label,
                "value": value,
                "fallback": fallback,
                "spots": spot_rows,
            })
        return rows

    def _bait_text(self, baits: tuple[str, ...]) -> str:
        labels = ", ".join(bait_label(key, self._lang) for key in baits)
        return labels or self._words["exception_none"]

    def _location_text(self, locations: tuple[int, ...]) -> str:
        if not locations:
            return self._words["exception_none"]
        return self._format_locations_with_spots(locations) or self._words["exception_none"]

    def _fish_name(self, fish_id: int) -> str:
        row = self._list.rows.get(fish_id)
        if row is None:
            return f"#{fish_id}"
        return row.name_en if self._lang == "en" else row.name_cs

    def _fish_options(self) -> QmlList:
        rows = sorted(
            self._list.rows.items(),
            key=lambda item: (
                normalize(item[1].name_en if self._lang == "en" else item[1].name_cs),
                item[0],
            ),
        )
        return [
            {"fishId": fish_id, "name": self._fish_name(fish_id),
             "search": normalize(f"{row.name_cs} {row.name_en} #{fish_id}"),
             "builtin": fish_id in self._system_exceptions,
             "custom": fish_id in self._exceptions,
             "state": self._exception_state(
                 fish_id in self._system_exceptions, fish_id in self._exceptions)}
            for fish_id, row in rows
        ]

    @staticmethod
    def _exception_state(builtin: bool, user: bool) -> str:
        if builtin and user:
            return "builtin_fixed"
        if user:
            return "fixed"
        return "builtin" if builtin else ""

    def _format_exception_value(self, field: ExceptionField, value: object) -> str:
        # Exception rules are JSON data; ``field.kind`` says which JSON type the
        # value has, so the casts only restate that contract for mypy.
        if field.kind == "factor":
            return number(1 / cast(float, value), self._lang) + field.suffix
        if field.kind == "baits":
            return self._bait_text(cast("tuple[str, ...]", value))
        return number(cast("int | float", value), self._lang) + field.suffix

    @staticmethod
    def _format_day(day: str) -> str:
        try:
            return date.fromisoformat(day).strftime("%d-%m-%Y")
        except ValueError:
            return day

    def _exception_summary(self, exception: Mapping[str, object]) -> str:
        parts: list[str] = []
        for field in EXCEPTION_FIELDS:
            if field.key not in exception:
                continue
            value = exception[field.key]
            if field.summary == "suffix":
                parts.append(self._format_exception_value(field, value))
            elif field.summary == "factor":
                parts.append(self._words["exception_factor_value"].format(
                    multiplier=number(1 / cast(float, value), self._lang)))
            elif field.summary == "baits":
                parts.append(self._words["exception_baits_value"].format(
                    baits=self._bait_text(cast("tuple[str, ...]", value))))
            elif field.summary == "locations":
                parts.append(self._words["exception_locations_value"].format(
                    locations=self._location_text(cast("tuple[int, ...]", value))))
            elif field.summary == "day":
                if isinstance(value, str) and value:
                    parts.append(self._words["exception_effective_from_value"].format(
                        day=self._format_day(value)))
            else:
                assert field.summary_label is not None  # "label" fields name a word key.
                parts.append(f"{self._words[field.summary_label]} "
                             f"{self._format_exception_value(field, value)}")
        return " · ".join(parts)

    def _exception_rows(self) -> QmlList:
        ids = sorted(set(self._system_exceptions) | set(self._exceptions))
        rows: QmlList = []
        for fish_id in ids:
            if fish_id not in self._meta:
                continue
            user = self._exceptions.get(fish_id, {})
            merged = effective_exception(
                fish_id, self._exceptions, self._system_exceptions) or {}
            builtin = self._system_exceptions.get(fish_id, {})
            rows.append({
                "fishId": fish_id,
                "name": self._fish_name(fish_id),
                "description": user.get("description", builtin.get("description", "")),
                "summary": self._exception_summary(merged),
                "builtin": bool(builtin),
                "custom": bool(user),
                "state": self._exception_state(bool(builtin), bool(user)),
            })
        return rows

    @staticmethod
    def _exception_field(
        user: ExceptionRule, builtin: ExceptionRule, key: str, default: object, reset: object,
    ) -> QmlMap:
        """Return one field with the fish, built-in and user layers kept apart."""
        system = key in builtin
        value = user.get(key, reset)
        fixed = key in user and value != reset
        return {
            key: value,
            f"{key}Default": default,
            f"{key}Reset": reset,
            f"{key}Mode": "fixed" if fixed else "builtin" if system else "default",
            f"{key}ResetMode": "builtin" if system else "default",
        }

    def _exception_resets(self, fish_id: int, user: ExceptionRule) -> QmlMap:
        """Values inherited by a field when the user layer is removed."""
        meta = self._meta.get(fish_id)
        if meta is None:
            return {}
        fish_rating, fish_level = meta
        builtin = self._system_exceptions.get(fish_id, {})
        config = self._custom
        sizes = self._sizes.get(fish_id)
        rating = user.get("rating", builtin.get("rating", fish_rating))
        return {
            "size_min": builtin.get("size_min", sizes[0] if sizes else ""),
            "size_avg": builtin.get("size_avg", sizes[1] if sizes else ""),
            "size_max": builtin.get("size_max", sizes[2] if sizes else ""),
            "rating": builtin.get("rating", fish_rating),
            "base": builtin.get("base", config["base"][rating - 1]),
            "factor": builtin.get("factor", self._factors.get(fish_id, 1.0)),
            "baits": builtin.get("baits", self._baits.get(fish_id, ())),
            "locations": builtin.get("locations", self._fish_locations.get(fish_id, ())),
            # 1 means "no custom multiplier": the fish's locations apply.
            "location_factor": builtin.get("location_factor", 1.0),
            "range_low": builtin.get("range_low", config["range_low"]),
            "range_high": builtin.get("range_high", config["range_high"]),
            "shiny": builtin.get("shiny", config["shiny_factor"]),
            "effective_from": builtin.get("effective_from") or "",
        }

    def _prune_inherited(self, fish_id: int, data: ExceptionRule) -> ExceptionRule:
        """Drop user values that only repeat the inherited value."""
        # ``dict`` loses the TypedDict shape; ``clean`` only ever keeps keys that
        # came from the validated rule, so the casts document that invariant.
        clean: dict[str, object] = dict(data)
        resets = self._exception_resets(fish_id, cast(ExceptionRule, clean))
        if not resets:
            return cast(ExceptionRule, clean)
        if clean.get("rating") == resets["rating"]:
            clean.pop("rating", None)
            resets = self._exception_resets(fish_id, cast(ExceptionRule, clean))
        for key in ("base", "factor", "baits", "locations", "location_factor",
                    "range_low", "range_high", "shiny", "size_min", "size_avg", "size_max"):
            if key in clean and clean[key] == resets[key]:
                clean.pop(key)
        if "effective_from" in clean and (clean["effective_from"] or "") == resets["effective_from"]:
            clean.pop("effective_from")
        return cast(ExceptionRule, clean)

    def _clean_exceptions(self, exceptions: ExceptionMap) -> ExceptionMap:
        cleaned: ExceptionMap = {}
        for fish_id, exception in exceptions.items():
            rule = self._prune_inherited(fish_id, exception)
            if rule:
                cleaned[fish_id] = rule
        return cleaned

    @Slot(int, result="QVariantMap")
    def exceptionFor(self, fish_id: int) -> QmlMap:
        """Return the editor values and layer state of one fish's exception."""
        meta = self._meta.get(int(fish_id))
        if meta is None:
            return {}
        fish_id = int(fish_id)
        user = self._exceptions.get(fish_id, {})
        builtin = self._system_exceptions.get(fish_id, {})
        config = self._custom
        fish_rating, fish_level = meta
        fish_factor = self._factors.get(fish_id, 1.0)
        fish_baits = self._baits.get(fish_id, ())
        fish_sizes = self._sizes.get(fish_id)
        fish_locations = self._fish_locations.get(fish_id, ())
        rating = user.get("rating", builtin.get("rating", fish_rating))
        defaults: QmlMap = {
            "size_min": fish_sizes[0] if fish_sizes else "",
            "size_avg": fish_sizes[1] if fish_sizes else "",
            "size_max": fish_sizes[2] if fish_sizes else "",
            "rating": fish_rating,
            "base": config["base"][rating - 1],
            "factor": fish_factor,
            "baits": fish_baits,
            "locations": fish_locations,
            # 1 means "no custom multiplier": the fish's locations apply.
            "location_factor": 1.0,
            "range_low": config["range_low"],
            "range_high": config["range_high"],
            "shiny": config["shiny_factor"],
            "effective_from": "",
        }
        resets = self._exception_resets(fish_id, user)
        result: QmlMap = {
            "fishId": fish_id,
            "name": self._fish_name(fish_id),
        }
        for field in EXCEPTION_FIELDS:
            result.update(self._exception_field(
                user, builtin, field.key, defaults[field.key], resets[field.key]))
        if result["effective_from"] is None:
            result["effective_from"] = ""
        for key in ("factor", "factorDefault", "factorReset"):
            result[key] = 1 / cast(float, result[key])
        for key in ("baits", "baitsDefault", "baitsReset"):
            result[key] = list(cast("tuple[str, ...]", result[key]))
        for key in ("locations", "locationsDefault", "locationsReset"):
            result[key] = list(cast("tuple[int, ...]", result[key]))
        result.update({
            "description": user.get("description", ""),
            "builtinDescription": builtin.get("description", ""),
            "builtin": bool(builtin),
            "hasUser": bool(user),
            "state": self._exception_state(bool(builtin), bool(user)),
        })
        return result

    def _draft_exception(self, draft: QmlMap) -> ExceptionRule:
        """Normalize a QML exception draft into a validated rule."""
        # QML sends numbers or numeric strings; the casts document that contract.
        data: dict[str, object] = {}
        for key in ("rating", "base", "range_low", "range_high", "shiny", "location_factor"):
            if key in draft and draft[key] is not None:
                data[key] = draft[key]
        if "locations" in draft and draft["locations"] is not None:
            data["locations"] = draft["locations"]
        for key in ("size_min", "size_avg", "size_max"):
            if key in draft and draft[key] is not None:
                try:
                    size = int(cast("int | float | str", draft[key]))
                except (TypeError, ValueError) as exc:
                    raise ValueError("Invalid exception size.") from exc
                if size != draft[key]:
                    raise ValueError("Invalid exception size.")
                data[key] = size
        if "factor" in draft and draft["factor"] is not None:
            try:
                multiplier = float(cast("int | float | str", draft["factor"]))
            except (TypeError, ValueError) as exc:
                raise ValueError("Invalid exception rarity multiplier.") from exc
            if multiplier <= 0:
                raise ValueError("Invalid exception rarity multiplier.")
            data["factor"] = 1 / multiplier
        if "baits" in draft and draft["baits"] is not None:
            data["baits"] = draft["baits"]
        if "effective_from" in draft:
            raw_day = draft["effective_from"]
            data["effective_from"] = None if raw_day is None or raw_day == "" else raw_day
        if "description" in draft and draft["description"]:
            data["description"] = draft["description"]
        return normalize_exception(data)

    def _merged_sizes(self, fish_id: int, rule: Mapping[str, object]) -> tuple[int, int, int] | None:
        """The effective size triple after user, built-in and catalog layers."""
        default = self._sizes.get(fish_id)
        builtin = self._system_exceptions.get(fish_id, {})
        values: list[int] = []
        for index, key in enumerate(("size_min", "size_avg", "size_max")):
            fallback = default[index] if default else None
            value = rule.get(key, builtin.get(key, fallback))
            if value is None or value == "":
                return None
            values.append(int(cast("int | float", value)))
        return values[0], values[1], values[2]

    @Slot(int, "QVariantMap", result="QVariantMap")
    def exceptionPreview(self, fish_id: int, draft: QmlMap) -> QmlMap:
        """Compare the price without, with the current and with the draft exception."""
        fish_id = int(fish_id)
        if fish_id not in self._meta:
            return {}
        try:
            user_draft = self._draft_exception(draft)
            sizes = self._merged_sizes(fish_id, user_draft)
            if sizes is not None:
                validate_sizes(*sizes)
            before = effective_exception(
                fish_id, self._exceptions, self._system_exceptions)
            after = effective_exception(
                fish_id, {fish_id: user_draft}, self._system_exceptions)
            plain = self._estimate_for(fish_id, 0, self._custom, None)
            old = self._estimate_for(fish_id, 0, self._custom, before)
            new = self._estimate_for(fish_id, 0, self._custom, after)
            shiny_plain = self._estimate_for(fish_id, 1, self._custom, None)
            shiny_old = self._estimate_for(fish_id, 1, self._custom, before)
            shiny_new = self._estimate_for(fish_id, 1, self._custom, after)
        except ValueError:
            # An invalid draft (e.g. a lower bound above the upper one) has no preview.
            return {}
        return {
            "default": price(plain, self._lang),
            "before": price(old, self._lang),
            "after": price(new, self._lang),
            "shinyDefault": price(shiny_plain, self._lang),
            "shinyBefore": price(shiny_old, self._lang),
            "shinyAfter": price(shiny_new, self._lang),
            "state": self._exception_state(
                bool(self._system_exceptions.get(fish_id, {})), bool(user_draft)),
        }

    @Slot(int, "QVariantMap", result=bool)
    def saveEstimateException(self, fish_id: int, draft: QmlMap) -> bool:
        """Store a user exception, dropping values equal to the inherited ones."""
        if not self._ready or self._busy:
            return False
        try:
            data = self._prune_inherited(int(fish_id), self._draft_exception(draft))
            sizes = self._merged_sizes(int(fish_id), data)
            if sizes is not None:
                validate_sizes(*sizes)
            # Validate the merged rule, not just the draft: one bound may be
            # inherited from the catalog and end up below the other.
            self._estimate_for(
                int(fish_id), 0, self._custom,
                effective_exception(
                    int(fish_id), {int(fish_id): data}, self._system_exceptions),
            )
        except ValueError as exc:
            self._fail("exception_invalid", exc)
            return False
        effective_from = exception_effective_from(data)
        if effective_from is not None and effective_from > datetime.now(UTC).date().isoformat():
            self._fail("exception_effective_from_future")
            return False
        if not data:
            return self.deleteEstimateException(fish_id)
        return self._job("exception_save", int(fish_id), data)

    @Slot(int, result=bool)
    def deleteEstimateException(self, fish_id: int) -> bool:
        """Remove the user layer of one fish's exception."""
        if not self._ready or self._busy:
            return False
        return self._job("exception_delete", int(fish_id))

    @staticmethod
    def _tone(value: int | float | None, reference: int | float | None) -> str:
        if value is None or reference is None:
            return ""
        return "up" if value > reference else "down" if value < reference else ""

    def _detail_stats(self) -> QmlMap:
        row: Fish | None = None
        if self._detail >= 0:
            row = next((item for item in self._rows[self._detail_variant]
                        if item.id == self._detail), None)
        change = row.change if row else None
        tone = self._tone(row.today, row.previous) if row else ""
        arrow = "▲ " if tone == "up" else "▼ " if tone == "down" else ""
        return {
            "todayText": arrow + price(row.today if row else None, self._lang),
            "todayTone": self._tone(row.today, row.previous) if row else "",
            "changeText": percent(change, self._lang),
            "changeTone": self._tone(round(change, 1) if change is not None else None, 0),
            "typicalText": price(row.typical if row else None, self._lang),
            "days": row.days if row else 0,
        }

    @Property(str, notify=syncChanged)
    def syncLabel(self) -> str:
        """Compact localized server-sync indicator for the footer."""
        key = {
            "syncing": "server_sync_busy",
            "synced": "server_sync_ok",
            "offline": "server_sync_offline",
            "error": "server_sync_error",
        }.get(self._sync_state)
        return self._words[key] if key else ""

    @Property(str, notify=stateChanged)
    def sourceLine(self) -> str:
        wiki, tracker = (value or self._words["absent"] for value in self._dates)
        return self._words["source_line"].format(wiki=wiki, tracker=tracker)

    @Property(str, notify=stateChanged)
    def status(self) -> str:
        if self._busy:
            key = {"startup": "startup", "wiki": "wiki_busy", "tracker": "tracker_busy",
                   "sync_catalog": "sync_busy"}.get(self._busy, "work_busy")
            return self._words[key]
        return " ".join(self._words[key].format(**values)
                        + (": " + cast(str, values["reason"]) if "reason" in values else "")
                        for key, values in self._messages) or self._words["ready"]

    @Slot()
    def start(self) -> None:
        """Prepare and load the local database on first use."""
        self._submit(self._writer, ("job", "startup"), jobs.prepare, self.path)

    def _submit(
        self,
        executor: ThreadPoolExecutor,
        tag: JobTag,
        fn: object,
        *args: object,
    ) -> Future[None]:
        """Run ``fn`` on a worker and queue its packet back onto the UI thread."""
        if not callable(fn):
            raise TypeError("Background work must be callable.")

        def work() -> None:
            packet: JobPacket
            try:
                packet = tag, fn(*args), None
            except Exception as exc:
                packet = tag, None, exc
            if not self._closed:
                self._delivered.emit(packet)
        return executor.submit(work)

    def _sync_exception_hints(self) -> None:
        """Publish localized exception summaries onto the catalog model for badge tooltips."""
        hints: dict[int, str] = {}
        for fish_id in set(self._system_exceptions) | set(self._exceptions):
            merged = effective_exception(fish_id, self._exceptions, self._system_exceptions)
            if merged:
                hints[fish_id] = self._exception_summary(merged)
        self._list.set_exception_hints(hints)

    def _set_language(self, lang: str) -> None:
        # The database and the QML combo box are the only sources; both use "cs"/"en".
        self._lang = cast(Language, lang)
        self._words = strings(self._lang)
        self._history.language(self._lang)
        self._shop_hud.set_language(self._lang, self._words)
        self._sync_exception_hints()
        self.languageChanged.emit()
        self.baitOptionsChanged.emit()
        self.locationOptionsChanged.emit()
        self.exceptionsChanged.emit()
        self.syncChanged.emit()

    def _apply_custom(self, config: EstimateConfig) -> None:
        self._custom = normalize_config(config)
        self._list.set_custom(self._custom)
        if self._detail >= 0:
            self._history.set_custom_estimate(
                self._custom_for(self._detail),
                base_custom=self._estimate_for(self._detail, self._detail_variant, self._custom, None),
            )
        self.customChanged.emit()

    def _estimate_for(
        self, fish_id: int, variant: int, config: EstimateConfig | None,
        exception: ExceptionRule | None = None,
    ) -> PriceRange | None:
        meta = self._meta.get(fish_id)
        if meta is None:
            return None
        factor = self._factors.get(fish_id, 1.0)
        baits = self._baits.get(fish_id, ())
        spot_parents = spot_parent_map(self._location_spots)
        location_ids = self._fish_locations.get(fish_id, ())
        if exception is not None and "locations" in exception:
            location_ids = exception["locations"]
        locations: dict[int, int] = {}
        for location in location_ids:
            if location in self._locations:
                locations[location] = self._locations[location][1]
            else:
                parent_id = spot_parents.get(location)
                if parent_id is not None and parent_id in self._locations:
                    locations[location] = self._locations[parent_id][1]
        calculator = shiny_estimate if variant else estimate
        return calculator(
            meta[0], meta[1], config, factor, baits, exception, locations, spot_parents,
        )

    def _default_for(self, fish_id: int, variant: int) -> PriceRange | None:
        return self._estimate_for(
            fish_id, variant, self._defaults,
            effective_exception(fish_id, None, self._system_exceptions),
        )

    def _custom_for(self, fish_id: int) -> PriceRange | None:
        return self._estimate_for(
            fish_id, self._detail_variant, self._custom,
            effective_exception(fish_id, self._exceptions, self._system_exceptions),
        )

    def _with_default_estimates(self, rows: list[Fish], variant: int) -> list[Fish]:
        result = []
        for row in rows:
            default = self._default_for(row.id, variant)
            result.append(replace(row, estimate=default) if default is not None else row)
        return result

    @Slot(bool, bool)
    def syncCatalog(self, add_new: bool, update_existing: bool) -> None:
        """Add new wiki fish and/or refresh existing catalog entries."""
        if not add_new and not update_existing:
            return
        if self._remaining("wiki") > 0:
            return
        if self._job("sync_catalog", bool(add_new), bool(update_existing)):
            self._start_cooldown("wiki")

    @Slot(bool, bool)
    def loadTracker(self, history: bool, estimates: bool) -> None:
        """Fetch the Tracker archive and/or estimates, behind their own cooldown."""
        if not history and not estimates:
            return
        if self._remaining("tracker") > 0:
            return
        if self._job("tracker", bool(history), bool(estimates)):
            self._start_cooldown("tracker")

    @Slot(float, float, float, float, float, float, float, float, float, float, "QVariantMap", result=bool)
    def saveCustomEstimate(
        self, global_factor: float, base1: float, base2: float, base3: float, base4: float,
        base5: float, level_step: float, range_low: float, range_high: float, shiny_factor: float,
        bait_factors: BaitFactors,
    ) -> bool:
        """Validate and store the custom estimate configuration."""
        if not self._ready or self._busy:
            return False
        config: EstimateConfig = {
            "global": global_factor,
            "base": [base1, base2, base3, base4, base5],
            "level_step": level_step,
            "range_low": range_low,
            "range_high": range_high,
            "shiny_factor": shiny_factor,
            "bait_factors": bait_factors,
            "location_factors": dict(self._custom["location_factors"]),
        }
        return self._save_custom_config(config)

    def _save_custom_config(self, config: EstimateConfig) -> bool:
        if not self._ready or self._busy:
            return False
        try:
            normalize_config(config)
        except ValueError as exc:
            self._fail("custom_invalid", exc)
            return False
        self._job("custom_estimate", config)
        return True

    @Slot(float, float, float, float, float, float, float, float, float, float, result=bool)
    def saveCustomFormula(
        self, global_factor: float, base1: float, base2: float, base3: float, base4: float,
        base5: float, level_step: float, range_low: float, range_high: float, shiny_factor: float,
    ) -> bool:
        """Save only the formula constants and keep the bait multipliers."""
        config = normalize_config(self._custom)
        config.update({
            "global": global_factor,
            "base": [base1, base2, base3, base4, base5],
            "level_step": level_step,
            "range_low": range_low,
            "range_high": range_high,
            "shiny_factor": shiny_factor,
        })
        return self._save_custom_config(config)

    @Slot("QVariantMap", result=bool)
    def saveBaitFactors(self, bait_factors: BaitFactors) -> bool:
        """Save only the bait multipliers and keep the formula constants."""
        config = normalize_config(self._custom)
        config["bait_factors"] = bait_factors
        return self._save_custom_config(config)

    @Slot("QVariantMap", result=bool)
    def saveLocationFactors(self, factors: Mapping[str, object]) -> bool:
        """Save per-location and optional per-spot multipliers.

        Values equal to the default (for main locations) or inherited parent
        effective value (for sub-locations) are dropped instead of stored.
        """
        config = normalize_config(self._custom)
        defaults = self._defaults["location_factors"]
        location_factors: LocationFactors = {}
        spot_entries: list[tuple[int, object]] = []
        for raw_id, value in factors.items():
            try:
                location_id = int(raw_id)
            except (TypeError, ValueError):
                return False
            if location_id in self._location_spots:
                spot_entries.append((location_id, value))
                continue
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            try:
                multiplier = float(cast("int | float | str", value))
            except (TypeError, ValueError):
                return False
            if multiplier <= 0:
                return False
            if multiplier == defaults.get(str(location_id)):
                continue
            location_factors[str(location_id)] = multiplier
        for spot_id, value in spot_entries:
            if value is None or (isinstance(value, str) and not value.strip()):
                continue
            try:
                multiplier = float(cast("int | float | str", value))
            except (TypeError, ValueError):
                return False
            if multiplier <= 0:
                return False
            parent_id = self._location_spots[spot_id]["parent_id"]
            parent_level = self._locations.get(parent_id, ("", 0))[1]
            parent_fallback = 1 + (0 if parent_level == 100 else parent_level) / config["level_step"]
            parent_effective = location_factors.get(
                str(parent_id), defaults.get(str(parent_id), parent_fallback),
            )
            if multiplier == parent_effective:
                continue
            location_factors[str(spot_id)] = multiplier
        config["location_factors"] = location_factors
        return self._save_custom_config(config)

    @Slot()
    def resetCustomEstimate(self) -> None:
        """Restore the app's default estimate configuration."""
        if self._ready and not self._busy:
            self._job("custom_estimate", None)

    @Slot(str)
    def setStatsStart(self, day: str) -> None:
        """Rebuild statistics from a new inclusive start day (empty means all history)."""
        if self._ready and not self._busy:
            self._job("stats_start", day)

    @Slot(str, str)
    def setExportRange(self, day_from: str, day_to: str) -> None:
        """Remember the inclusive day range used by the next prices export."""
        self._export_range = (str(day_from), str(day_to))

    @Slot(bool)
    def setShowDefaultEstimate(self, enabled: bool) -> None:
        """Show or hide the default estimate without changing any calculation."""
        if not self._ready:
            return
        value = bool(enabled)
        if value != self._show_default_estimate:
            self._show_default_estimate = value
            self._history.set_default_estimate_visible(value)
            self.displayChanged.emit()
        self._submit(self._writer, ("setting",), jobs.run_job, self.path,
                     "show_default_estimate", (value,))

    @Slot(str)
    def setLanguage(self, lang: str) -> None:
        """Switch the UI language and persist the choice."""
        if not self._ready or lang not in ("cs", "en") or lang == self._lang:
            return
        self._set_language(lang)
        self._list.replace(self._rows[self._variant], self._lang, self._variant)
        self.detailChanged.emit()
        self.stateChanged.emit()
        self._submit(self._writer, ("setting",), jobs.run_job, self.path, "language", (lang,))

    @Slot(str)
    def setTheme(self, theme: str) -> None:
        """Switch the application theme."""
        if theme not in THEMES or theme == self._theme:
            return
        self._theme = theme
        self.themeChanged.emit()
        self._submit(self._writer, ("setting",), jobs.run_job, self.path, "theme", (theme,))

    @Slot(str)
    def setHudStyle(self, style: str) -> None:
        """Switch the HUD presentation style live and persist it."""
        if style not in HUD_STYLES or style == self._hud_style:
            return
        self._hud_style = style
        set_fn = getattr(self._shop_hud, "set_hud_style", None)
        if callable(set_fn):
            set_fn(style)
        self.hudStyleChanged.emit()
        self._submit(self._writer, ("setting",), jobs.run_job, self.path, "hud_style", (style,))

    def _effective_hud_recognition(self) -> str:
        """Resolve the single active HUD recognition mode ('icons' or 'names')."""
        has_descriptors = self._asset_pack.descriptors is not None
        if self._hud_recognition == "names":
            return "names"
        if has_descriptors:
            return "icons"
        return "names"

    @Slot(str)
    def setHudRecognition(self, mode: str) -> None:
        """Select a single HUD recognition mode ('names' or 'icons').

        Icon recognition can only be selected when valid external HUD
        descriptors are available.
        """
        if mode not in HUD_RECOGNITION_MODES:
            return
        if mode == "icons" and self._asset_pack.descriptors is None:
            return
        prev_effective = self._effective_hud_recognition()
        self._hud_recognition = mode
        set_fn = getattr(self._shop_hud, "set_hud_recognition", None)
        if callable(set_fn):
            set_fn(mode)
        if self._effective_hud_recognition() != prev_effective:
            self.hudRecognitionChanged.emit()
        self._submit(
            self._writer, ("setting",), jobs.run_job, self.path, "hud_recognition", (mode,),
        )

    @staticmethod
    def _clamp_hud_opacity(opacity: int) -> int:
        try:
            value = int(opacity)
        except (TypeError, ValueError):
            return DEFAULT_HUD_OPACITY
        return max(MIN_HUD_OPACITY, min(MAX_HUD_OPACITY, value))

    def _apply_hud_opacity_live(self, value: int) -> None:
        set_fn = getattr(self._shop_hud, "set_hud_opacity", None)
        if callable(set_fn):
            try:
                set_fn(value)
            except Exception:
                pass

    @Slot(int)
    def previewHudOpacity(self, opacity: int) -> None:
        """Apply the opacity slider value without storing it yet."""
        value = self._clamp_hud_opacity(opacity)
        if value != self._hud_opacity:
            self._hud_opacity = value
            self.hudOpacityChanged.emit()
        self._apply_hud_opacity_live(value)

    @Slot(int)
    def setHudOpacity(self, opacity: int) -> None:
        """Apply and persist the clamped HUD opacity."""
        value = self._clamp_hud_opacity(opacity)
        changed = value != self._hud_opacity
        self._hud_opacity = value
        self._apply_hud_opacity_live(value)
        if changed:
            self.hudOpacityChanged.emit()
        self._submit(self._writer, ("setting",), jobs.run_job, self.path, "hud_opacity", (value,))

    def _effective_hud_hotkey(self) -> str:
        live = getattr(self._shop_hud, "hotkeyText", "")
        if isinstance(live, str) and live.strip():
            return live
        return self._hud_hotkey

    @Slot(str, result=bool)
    def setHudHotkey(self, hotkey: str) -> bool:
        """Validate, apply and persist a new global HUD keyboard shortcut."""
        try:
            normalized = normalize_hotkey(hotkey)
        except ValueError:
            self._hud_hotkey_error = self._words.get(
                "hud_hotkey_invalid", "Invalid keyboard shortcut."
            )
            self.hudHotkeyChanged.emit()
            return False

        set_fn = getattr(self._shop_hud, "set_hud_hotkey", None)
        if callable(set_fn):
            ok, reason = set_fn(normalized)
            if not ok:
                self._hud_hotkey_error = reason or self._words.get(
                    "hud_hotkey_unavailable", "Global HUD shortcut could not be registered."
                )
                self.hudHotkeyChanged.emit()
                return False

        self._hud_hotkey = normalized
        self._hud_hotkey_error = ""
        self.hudHotkeyChanged.emit()
        self.stateChanged.emit()
        self._submit(self._writer, ("setting",), jobs.run_job, self.path, "hud_hotkey", (normalized,))
        return True

    @Slot(result=bool)
    def resetHudHotkey(self) -> bool:
        """Restore the default global HUD shortcut (Ctrl+Alt+H)."""
        return self.setHudHotkey(DEFAULT_HOTKEY)

    @Slot(bool)
    def setHotkeyCaptureActive(self, active: bool) -> None:
        """Pause the OS shortcut grab while the Settings dialog captures a new key."""
        fn = getattr(self._shop_hud, "set_hotkey_capture_active", None)
        if callable(fn):
            fn(bool(active))

    @Slot(result=bool)
    def configureWaylandHotkey(self) -> bool:
        """Open the Wayland compositor shortcut dialog when supported."""
        fn = getattr(self._shop_hud, "configure_portal_shortcuts", None)
        if not callable(fn):
            return False
        return bool(fn())

    @staticmethod
    def _clamp_sale_high_threshold(threshold: int) -> int:
        try:
            value = int(threshold)
        except (TypeError, ValueError):
            return DEFAULT_SALE_HIGH_THRESHOLD
        return max(MIN_SALE_HIGH_THRESHOLD, min(MAX_SALE_HIGH_THRESHOLD, value))

    @Slot(int)
    def previewSaleHighThreshold(self, threshold: int) -> None:
        """Preview the green highlight threshold in the UI and catalog table."""
        value = self._clamp_sale_high_threshold(threshold)
        if value != self._sale_high_threshold:
            self._sale_high_threshold = value
            self._list.set_sale_high_threshold(value)
            self.saleHighThresholdChanged.emit()

    @Slot(int)
    def setSaleHighThreshold(self, threshold: int) -> None:
        """Apply, persist and rematerialize HUD metrics for the green threshold."""
        value = self._clamp_sale_high_threshold(threshold)
        changed = value != self._sale_high_threshold
        self._sale_high_threshold = value
        self._list.set_sale_high_threshold(value)
        if changed:
            self.saleHighThresholdChanged.emit()
        self._submit(
            self._writer, ("setting",), jobs.run_job, self.path, "sale_high_threshold", (value,),
        )

    @Slot()
    def resetSaleHighThreshold(self) -> None:
        """Restore the default 90% green highlight threshold."""
        self.setSaleHighThreshold(DEFAULT_SALE_HIGH_THRESHOLD)

    @Slot(bool)
    def setHudAutoArm(self, enabled: bool) -> None:
        """Persist whether the HUD is armed after startup."""
        value = bool(enabled)
        if value != self._hud_auto_arm:
            self._hud_auto_arm = value
            self.hudAutoArmChanged.emit()
        self._submit(self._writer, ("setting",), jobs.run_job, self.path, "hud_auto_arm", (value,))

    @Slot(bool)
    def setServerSyncAuto(self, enabled: bool) -> None:
        """Persist whether startup automatically contacts the central sync server."""
        value = bool(enabled)
        if value != self._server_sync_auto:
            self._server_sync_auto = value
            self.syncChanged.emit()
        self._submit(self._writer, ("setting",), jobs.run_job, self.path, "server_sync_auto", (value,))

    @Slot(bool)
    def setPricingAutoSync(self, enabled: bool) -> None:
        """Persist whether startup automatically updates pricing defaults from the server."""
        value = bool(enabled)
        if value != self._pricing_auto_sync:
            self._pricing_auto_sync = value
            self.syncChanged.emit()
        self._submit(
            self._writer, ("setting",), jobs.run_job, self.path,
            "pricing_auto_sync", (value,),
        )

    @Slot(str)
    def setAssetPackDir(self, path: str) -> None:
        """Persist the external fish asset pack directory (empty clears it)."""
        if not self._ready:
            return
        self._submit(
            self._writer, ("asset_pack",), jobs.run_job, self.path,
            "asset_pack_dir", (path,),
        )

    @Slot(QUrl)
    def setAssetPackFolder(self, url: QUrl) -> None:
        """Persist a folder chosen by the QML FolderDialog."""
        if url.isLocalFile():
            self.setAssetPackDir(url.toLocalFile())

    @Slot(int, int, result=str)
    def fishImageSource(self, fish_id: int, revision: int = 0) -> str:
        """Local URL of one fish thumbnail from the external pack or our placeholder."""
        del revision
        path = thumbnail_path(self._asset_pack, int(fish_id))
        if path is None:
            path = Path(__file__).resolve().parent / "assets" / "fish-placeholder.png"
        return QUrl.fromLocalFile(str(path)).toString()

    @Slot(str, result=str)
    @Slot(str, int, result=str)
    def mapImageSource(self, map_name: str, revision: int = 0) -> str:
        """Local URL of an optional zone map image from the external pack, or empty."""
        del revision
        path = map_image_path(self._asset_pack, str(map_name))
        if path is None:
            return ""
        return QUrl.fromLocalFile(str(path)).toString()

    @Slot(result=bool)
    def resetCaptureSelection(self) -> bool:
        """Forget the saved HUD capture target; return whether it worked."""
        fn = getattr(self._shop_hud, "resetCaptureSelection", None)
        if not callable(fn):
            return False
        try:
            result = bool(fn())
        except Exception:
            return False
        self.stateChanged.emit()
        return result

    @Slot(int)
    def setVariant(self, shiny: int) -> None:
        """Switch the catalog table between regular and shiny prices."""
        if shiny in (0, 1) and shiny != self._variant:
            self._variant = shiny
            self._list.replace(self._rows[shiny], self._lang, shiny)
            self.selectionChanged.emit()

    @Slot(int)
    def selectFish(self, fish: int) -> None:
        """Select a fish without opening its detail page."""
        if fish in self._list.rows:
            self._selected = fish
            self.selectionChanged.emit()
            if self._detail >= 0 and self._detail != fish:
                self.openFish(fish)

    @Slot(int)
    def openFish(self, fish: int) -> None:
        """Open the detail page and load the fish's history."""
        if fish not in self._list.rows or fish == self._detail:
            return
        self._detail = self._selected = fish
        self._detail_variant = self._variant
        self.selectionChanged.emit()
        self._read()

    @Slot(int)
    def setDetailVariant(self, shiny: int) -> None:
        """Switch the open detail between regular and shiny prices."""
        if shiny in (0, 1) and self._detail >= 0 and shiny != self._detail_variant:
            self._detail_variant = shiny
            self._read(keep_scroll=True)

    @Slot()
    def closeDetail(self) -> None:
        """Close the detail page but keep the current selection."""
        if self._detail < 0:
            return
        self._ticket += 1
        self._detail, self._loading = -1, False
        self.detailChanged.emit()
        self.detailClosed.emit()

    def _read(self, keep_scroll: bool = False) -> None:
        self._ticket += 1
        if self._pending_read:
            self._pending_read.cancel()
        # Same-fish reloads (job results, variant switch) keep the chart
        # position; opening a fish starts scrolled to the end.
        self._history.set_preserve_scroll(keep_scroll)
        self._history.load(FishHistory((), None))
        self._history.set_stats_start(self._stats_start)
        self._history.set_default_estimate_visible(self._show_default_estimate)
        self._loading = True
        self.detailChanged.emit()
        self._pending_read = self._submit(self._reader, ("detail", self._ticket), jobs.load_history,
                                          self.path, self._detail, self._detail_variant)

    def _remaining(self, source: str) -> int:
        return max(0, ceil(self._cooldown_until[source] - monotonic()))

    def _start_cooldown(self, source: str, seconds: int = 60) -> None:
        self._cooldown_until[source] = monotonic() + seconds
        self._cooldown_timer.start()
        self.cooldownChanged.emit()

    def _tick_cooldowns(self) -> None:
        values = (self._remaining("wiki"), self._remaining("tracker"), self._remaining("server"))
        if values != self._cooldown_seen:
            self._cooldown_seen = values
            self.cooldownChanged.emit()
        if not any(values):
            self._cooldown_timer.stop()

    def _effective_auto_sync(self) -> bool:
        if self._auto_sync_override is not None:
            return self._auto_sync_override
        return self._server_sync_auto

    def _start_server_sync(self, *, manual: bool) -> bool:
        """Run the non-blocking server sync check on the dedicated sync worker."""
        if not manual and not self._effective_auto_sync():
            return False
        if not self._sync_url or self._sync_in_flight or self._closed:
            return False
        self._sync_in_flight = True
        self._sync_state = "syncing"
        self.syncChanged.emit()
        self._submit(
            self._sync_net, ("sync_fetch", manual), jobs.fetch_server_sync,
            self._sync_url, self._sync_revision,
        )
        return True

    def _start_pricing_sync(self, *, manual: bool = False) -> bool:
        """Fetch the combined pricing/defaults payload on the background sync worker."""
        if not manual and (
            not self._effective_auto_sync() or not self._pricing_auto_sync
        ):
            return False
        if not self._sync_url or self._pricing_sync_in_flight or self._closed:
            return False
        self._pricing_sync_in_flight = True
        self._submit(
            self._sync_net,
            ("pricing_sync_fetch", manual),
            jobs.fetch_server_pricing,
            self._sync_url,
            self._pricing_etag,
        )
        return True

    @Slot()
    def syncServer(self) -> None:
        """Manually trigger synchronization from the central price server."""
        if not self._ready or not self._sync_url or self._sync_in_flight or self._remaining("server") > 0:
            return
        if self._start_server_sync(manual=True):
            self._start_pricing_sync(manual=True)
            self._start_cooldown("server", 15)

    def _job(self, action: str, *args: object) -> bool:
        if self._busy or not self._ready:
            return False
        self._busy, self._error = action, False
        self.stateChanged.emit()
        self._submit(self._writer, ("job", action), jobs.run_job, self.path, action, args)
        return True

    @Slot(str)
    def updateFrom(self, action: str) -> None:
        """Run the wiki price update when its cooldown has expired."""
        if action == "wiki":
            if self._remaining(action) > 0:
                return
            if self._job(action):
                self._start_cooldown(action)

    @Slot(str, QUrl)
    def fileAction(self, action: str, url: QUrl) -> None:
        """Run an export, restore or CSV import for a local file URL."""
        if action not in ("csv", "export", "export_exceptions", "restore") or not url.isLocalFile():
            return
        path = Path(url.toLocalFile())
        if action == "export" and any(self._export_range):
            self._job(action, path, *self._export_range)
        else:
            self._job(action, path)

    @Slot(QUrl, bool)
    def restoreBackup(self, url: QUrl, merge_history: bool) -> None:
        """Restore a prices backup, optionally merging only its price history.

        Merging upserts the catalog, wiki days and observations from the file
        and leaves the local settings and estimates untouched; without it the
        whole database is replaced by the backup.
        """
        if not url.isLocalFile():
            return
        self._job("restore", Path(url.toLocalFile()), bool(merge_history))

    @Slot(QUrl)
    def importExceptions(self, url: QUrl) -> None:
        """Start importing a standalone user-exceptions file."""
        if not url.isLocalFile() or not self._ready or self._busy:
            return
        path = Path(url.toLocalFile())
        if self._job("import_exceptions", path, None):
            self._exception_import_path = path

    @Slot(bool)
    def resolveExceptionImport(self, overwrite: bool) -> None:
        """Overwrite or keep conflicting exceptions after an import."""
        path = self._exception_import_path
        if path is None:
            return
        if self._job("import_exceptions", path, bool(overwrite)):
            self._exception_import_path = None

    @Slot()
    def cancelExceptionImport(self) -> None:
        """Forget a pending exceptions import."""
        self._exception_import_path = None

    @Slot(str)
    def pickFile(self, action: str) -> None:
        """Open a file picker for ``action`` (KDE ``kdialog`` first, Qt fallback).

        Never blocks the GUI thread: ``kdialog`` runs in a child ``QProcess``
        and its result is dispatched from the finished handler.  When the
        KDE adapter is unavailable (or ``kdialog`` cannot be started) the
        ``fileDialogFallbackRequested`` signal asks QML to open the matching
        standard ``FileDialog`` instead.  A user cancel (exit code 1 with
        empty output) does nothing.
        """
        spec = _FILE_PICKERS.get(action)
        if spec is None or self._file_dialog_process is not None:
            return
        if not kde_dialog.is_available():
            self.fileDialogFallbackRequested.emit(action)
            return
        is_save, ext, title_key, filter_key, default_filename = spec
        try:
            config_dir = kde_dialog.write_theme_config_dir(self._theme)
        except OSError:
            self.fileDialogFallbackRequested.emit(action)
            return
        command = kde_dialog.build_command(
            action, str(self._last_dialog_dir or Path.home()),
            _picker_filter_label(self._words.get(filter_key, "")),
            ext, self._words.get(title_key, ""), default_filename)
        child_env = kde_dialog.build_child_env(os.environ, config_dir)
        state = {"fallback_sent": False, "discarded": False, "deleted": False}
        process = QProcess(self)
        process.setProgram(command[0])
        process.setArguments(command[1:])
        environment = QProcessEnvironment.systemEnvironment()
        for key in list(environment.keys()):
            if key not in child_env:
                environment.remove(key)
        for key, value in child_env.items():
            environment.insert(key, str(value))
        process.setProcessEnvironment(environment)
        process.finished.connect(
            lambda code, status, p=process, a=action, s=state:
                self._file_dialog_finished(p, a, s, code, status))
        process.errorOccurred.connect(
            lambda error, p=process, a=action, s=state:
                self._file_dialog_error(p, a, s, error))
        self._file_dialog_process = process
        self._file_dialog_state = state
        try:
            process.start()
        except Exception:
            self._release_file_dialog(process)
            self._delete_file_dialog_process(process, state)
            self._emit_file_dialog_fallback(action, state)

    def _file_dialog_discarded(self, state: dict[str, bool] | None) -> bool:
        return bool(state is not None and state.get("discarded")) or bool(
            getattr(self, "_closed", False))

    def _delete_file_dialog_process(self, process: QProcess, state: dict[str, bool] | None) -> None:
        if state is not None:
            if state.get("deleted"):
                return
            state["deleted"] = True
        try:
            process.deleteLater()
        except Exception:
            pass

    def _emit_file_dialog_fallback(self, action: str, state: dict[str, bool]) -> None:
        if self._file_dialog_discarded(state):
            return
        if not state["fallback_sent"]:
            state["fallback_sent"] = True
            self.fileDialogFallbackRequested.emit(action)

    def _release_file_dialog(self, process: QProcess) -> None:
        if self._file_dialog_process is process:
            self._file_dialog_process = None
            self._file_dialog_state = None

    def _discard_file_dialog_process(self, *_args: object) -> None:
        process = self._file_dialog_process
        state = self._file_dialog_state
        self._file_dialog_process = None
        self._file_dialog_state = None
        if state is not None:
            state["discarded"] = True
        if process is None:
            return
        try:
            if process.state() != QProcess.ProcessState.NotRunning:
                process.kill()
        except Exception:
            try:
                process.kill()
            except Exception:
                pass
        self._delete_file_dialog_process(process, state)

    def _file_dialog_error(self, process: QProcess, action: str, state: dict[str, bool],
                           error: QProcess.ProcessError) -> None:
        if self._file_dialog_discarded(state):
            self._release_file_dialog(process)
            self._delete_file_dialog_process(process, state)
            return
        # FailedToStart may not be followed by finished(); release and fall
        # back now (the once-guard in state prevents a second fallback if
        # finished() still arrives).  Other errors are resolved there.
        if _enum_matches(error, _FAILED_TO_START):
            self._release_file_dialog(process)
            self._delete_file_dialog_process(process, state)
            self._emit_file_dialog_fallback(action, state)

    def _file_dialog_finished(self, process: QProcess, action: str, state: dict[str, bool],
                              exit_code: int, exit_status: QProcess.ExitStatus) -> None:
        if self._file_dialog_discarded(state):
            self._release_file_dialog(process)
            self._delete_file_dialog_process(process, state)
            return
        try:
            raw: QByteArray | bytes | str = process.readAllStandardOutput()
        except Exception:
            raw = b""
        if isinstance(raw, str):
            text = raw
        else:
            try:
                text = bytes(cast("Buffer", raw)).decode("utf-8", "replace")
            except Exception:
                text = ""
        self._release_file_dialog(process)
        self._delete_file_dialog_process(process, state)
        if state["fallback_sent"]:
            return
        if _enum_matches(exit_status, _CRASH_EXIT):
            self._emit_file_dialog_fallback(action, state)
            return
        spec = _FILE_PICKERS.get(action)
        if spec is None:
            return
        is_save, ext = spec[0], spec[1]
        path = kde_dialog.normalize_selected_path(
            text, is_save=is_save, default_suffix=ext if is_save else "")
        if path is not None and exit_code == 0:
            try:
                self._last_dialog_dir = Path(path).parent
            except Exception:
                pass
            self._dispatch_picked_file(action, path)
        elif exit_code == 1 and path is None:
            return  # clean cancel: never reopen the Qt dialog
        else:
            self._emit_file_dialog_fallback(action, state)

    def _dispatch_picked_file(self, action: str, path: str) -> None:
        # fileAction/importExceptions are QUrl slots and PySide6 does not
        # convert str -> QUrl, so pass the QUrl object itself; only
        # restoreChosen (Signal(str)) receives the URL string for QML.
        url = QUrl.fromLocalFile(path)
        if action == "export":
            self.fileAction("export", url)
        elif action == "export_exceptions":
            self.fileAction("export_exceptions", url)
        elif action == "exceptions_import":
            self.importExceptions(url)
        elif action == "restore":
            self.restoreChosen.emit(url.toString())
        elif action == "csv":
            self.fileAction("csv", url)

    @Slot(result=str)
    def tradeDay(self) -> str:
        """The current market day; Sunday keeps Saturday's prices."""
        return market_day().isoformat()

    @Slot(int, int, str, str)
    def manual(self, fish_id: int, variant: int, day: str, amount: str) -> None:
        """Store a manual price for the given fish, variant and day."""
        if fish_id < 0 or variant not in (0, 1):
            return
        try:
            value = int(amount)
            if not 1 <= value <= MAX_PRICE:
                raise ValueError
        except ValueError:
            self._fail("bad_price")
            return
        self._job("manual", fish_id, day.strip(), variant, value)

    @Slot(int, int, str)
    def deleteManualPrice(self, fish_id: int, variant: int, day: str) -> None:
        """Delete the user's own manual price for the given fish, variant and day."""
        if fish_id < 0 or variant not in (0, 1):
            return
        self._job("manual_delete", fish_id, day.strip(), variant)

    def _apply_asset_pack(self, job: jobs.Result) -> None:
        """Apply asset pack status from a job and refresh QML image bindings."""
        if job.asset_pack_dir is None and job.asset_pack is None:
            return
        old = (
            self._asset_pack_dir,
            self._asset_pack.root,
            self._asset_pack.fish_count,
            self._asset_pack.map_count,
            self._asset_pack.descriptors,
            self._asset_pack.source,
            self._asset_pack_error,
        )
        prev_recognition = self._effective_hud_recognition()
        if job.asset_pack_dir is not None:
            self._asset_pack_dir = job.asset_pack_dir
        if job.asset_pack is not None:
            self._asset_pack = job.asset_pack
        if job.asset_pack_dir is not None:
            self._asset_pack_error = ""
        self._shop_hud.set_asset_pack_dir(self._asset_pack_dir)
        new = (
            self._asset_pack_dir,
            self._asset_pack.root,
            self._asset_pack.fish_count,
            self._asset_pack.map_count,
            self._asset_pack.descriptors,
            self._asset_pack.source,
            self._asset_pack_error,
        )
        if new != old:
            self._asset_revision += 1
            self.assetsChanged.emit()
        if self._effective_hud_recognition() != prev_recognition:
            self.hudRecognitionChanged.emit()

    def _apply_refreshed_data(self, job: jobs.Result) -> bool:
        """Apply refreshed catalog, pricing defaults, exceptions and HUD data from a job.

        Returns False when a stored custom estimate is invalid (the failure was
        already reported via ``_fail``).
        """
        self._apply_asset_pack(job)
        if job.has_stats_start:
            self._stats_start = job.stats_start
            self._history.set_stats_start(self._stats_start)
            self.statsChanged.emit()
        if job.show_default_estimate is not None:
            self._show_default_estimate = job.show_default_estimate
            self._history.set_default_estimate_visible(self._show_default_estimate)
            self.displayChanged.emit()
        if job.meta is not None:
            self._meta = job.meta
            self._list.set_meta(self._meta)
        if job.factors is not None:
            self._factors = job.factors
            self._list.set_factors(self._factors)
        hints_dirty = False
        if job.baits is not None:
            self._baits = job.baits
            self._list.set_baits(self._baits)
            self.baitOptionsChanged.emit()
            hints_dirty = True
        if job.sizes is not None:
            self._sizes = job.sizes
        location_options_dirty = False
        if job.locations is not None:
            self._locations = job.locations
            self._list.set_locations(self._fish_locations, self._locations)
            location_options_dirty = True
            hints_dirty = True
        if job.fish_locations is not None:
            self._fish_locations = job.fish_locations
            self._list.set_locations(self._fish_locations, self._locations)
        spots_dirty = False
        if job.location_spots is not None:
            self._location_spots = job.location_spots
            spots_dirty = True
            location_options_dirty = True
            hints_dirty = True
        if job.fish_spots is not None:
            self._fish_spots = job.fish_spots
            spots_dirty = True
        if spots_dirty:
            self._list.set_spots(self._location_spots, self._fish_spots)
        if location_options_dirty:
            self.locationOptionsChanged.emit()
        previous_defaults = self._defaults
        if job.custom_defaults is not None:
            self._defaults = job.custom_defaults
        defaults_changed = self._defaults != previous_defaults
        if job.stats_default_day is not None and job.stats_default_day != self._stats_default_day:
            self._stats_default_day = job.stats_default_day
            self.statsChanged.emit()
        if job.system_exceptions is not None:
            self._system_exceptions = job.system_exceptions
            self._list.set_system_exceptions(self._system_exceptions)
            hints_dirty = True
        if job.pricing_etag is not None:
            self._pricing_etag = job.pricing_etag
        if job.custom_config is not None:
            try:
                self._apply_custom(job.custom_config)
            except ValueError as exc:
                self._fail("custom_invalid", exc)
                return False
        elif defaults_changed:
            self.customChanged.emit()
        if job.exceptions is not None:
            self._exceptions = self._clean_exceptions(job.exceptions)
            self._list.set_exceptions(self._exceptions)
            hints_dirty = True
            self.exceptionsChanged.emit()
        if hints_dirty:
            self._sync_exception_hints()
        if job.rows is not None:
            self._sync_revision = job.server_sync_revision
            self._sync_at = job.server_sync_at
            if job.server_sync_auto != self._server_sync_auto:
                self._server_sync_auto = job.server_sync_auto
                self.syncChanged.emit()
            if job.pricing_auto_sync != self._pricing_auto_sync:
                self._pricing_auto_sync = job.pricing_auto_sync
                self.syncChanged.emit()
            self._rows = (self._with_default_estimates(job.rows[0], 0),
                          self._with_default_estimates(job.rows[1], 1))
            self._dates = (job.wiki, job.tracker)
            if job.language and job.language != self._lang:
                self._set_language(job.language)
            self._list.replace(self._rows[self._variant], self._lang, self._variant)
            self.exceptionsChanged.emit()
            if self._selected not in self._list.rows:
                self._selected = -1
                self.selectionChanged.emit()
            if self._detail in self._list.rows:
                self._read(keep_scroll=True)
            elif self._detail >= 0:
                self.closeDetail()
        return True
    def _fail(self, key: str, reason: object | None = None) -> None:
        self._error = True
        self._messages = [(key, {"reason": str(reason)} if reason else {})]
        self.stateChanged.emit()

    @Slot(object)
    def _receive(self, packet: JobPacket) -> None:
        """Apply one completed background packet on the UI thread."""
        if self._closed:
            return
        tag, payload, error = packet
        if tag[0] == "detail":
            if tag[1] != self._ticket:
                return
            self._loading = False
            if error:
                self._fail("operation_error", error)
            else:
                # Detail jobs always deliver a fish history.
                history = cast(FishHistory, payload)
                default = self._default_for(self._detail, self._detail_variant)
                plain_default = self._estimate_for(
                    self._detail, self._detail_variant, self._defaults, None)
                plain_custom = self._estimate_for(
                    self._detail, self._detail_variant, self._custom, None)
                system_rule = effective_exception(self._detail, None, self._system_exceptions)
                effective_rule = effective_exception(
                    self._detail, self._exceptions, self._system_exceptions)
                if default is not None:
                    history = FishHistory(history.observations, default)
                self._history.set_stats_start(self._stats_start)
                self._history.set_default_estimate_visible(self._show_default_estimate)
                self._history.load(
                    history,
                    custom=self._custom_for(self._detail),
                    exception_from=exception_effective_from(effective_rule),
                    system_exception_from=exception_effective_from(system_rule),
                    base_estimate=plain_default,
                    base_custom_estimate=plain_custom,
                )
            self.detailChanged.emit()
            return
        if tag[0] == "setting":
            if error:
                self._fail("local_error", error)
            return
        if tag[0] == "asset_pack":
            if error:
                self._asset_pack_error = str(error) or "invalid"
                self.assetsChanged.emit()
                return
            self._apply_asset_pack(cast(jobs.Result, payload))
            self.stateChanged.emit()
            return
        if tag[0] == "pricing_sync_fetch":
            if error:
                self._pricing_sync_in_flight = False
                return
            pricing_payload = cast("ServerPricingPayload | None", payload)
            if pricing_payload is None or pricing_payload.is_empty:
                self._pricing_sync_in_flight = False
                return
            manual = bool(tag[1]) if len(tag) > 1 else False
            self._submit(
                self._writer, ("pricing_sync_apply", manual), jobs.run_job,
                self.path, "server_pricing_apply", (pricing_payload, manual),
            )
            return
        if tag[0] == "pricing_sync_apply":
            self._pricing_sync_in_flight = False
            if error:
                return
            pricing_job = cast(jobs.Result, payload)
            self._apply_refreshed_data(pricing_job)
            return
        if tag[0] == "sync_fetch":
            manual = bool(tag[1])
            if error:
                self._sync_in_flight = False
                if manual:
                    self._sync_state = "error"
                    self._fail("server_sync_failed")
                else:
                    # Automatic startup sync silently falls back to local offline data.
                    self._sync_state = "offline"
                self.syncChanged.emit()
                return
            sync_payload = cast("ServerSyncPayload | None", payload)
            if sync_payload is None:
                self._sync_in_flight = False
                self._sync_state = "synced"
                if manual:
                    self._error = False
                    self._messages = [("server_sync_current", {})]
                    self.stateChanged.emit()
                self.syncChanged.emit()
                return
            self._submit(
                self._writer, ("sync_apply", manual), jobs.run_job,
                self.path, "server_sync_apply", (sync_payload,),
            )
            return
        if tag[0] == "sync_apply":
            manual = bool(tag[1])
            self._sync_in_flight = False
            if error:
                self._sync_state = "error" if manual else "offline"
                if manual:
                    self._fail("server_sync_failed", error)
                self.syncChanged.emit()
                return
            sync_job = cast(jobs.Result, payload)
            self._sync_revision = sync_job.server_sync_revision
            self._sync_at = sync_job.server_sync_at
            self._sync_state = "synced"
            self._apply_refreshed_data(sync_job)
            # Automatic background sync only updates the status indicator so it
            # never overwrites a message from an in-progress user action.
            if manual:
                self._error = sync_job.failed
                self._messages = sync_job.messages
            self.syncChanged.emit()
            self.stateChanged.emit()
            return
        # Only job tags carry a ``jobs.Result`` payload past this point.
        job = cast(jobs.Result, payload)
        self._busy = ""
        if error:
            if tag[0] == "job" and tag[1] == "import_exceptions":
                self._exception_import_path = None
            key = "bad_day" if tag[1] in ("manual", "manual_delete") and isinstance(error, ValueError) else "operation_error"
            if tag[1] == "wiki" and getattr(error, "status", None) == 403:
                key = "source_forbidden"
            elif tag[1] == "import_exceptions":
                key = "exception_import_failed"
            elif tag[1] == "export_exceptions":
                key = "exception_export_failed"
            self._fail(key, error)
            return
        if tag[0] == "job" and tag[1] == "import_exceptions" and job.exception_conflicts is not None:
            self._ready, self._error, self._messages = True, job.failed, job.messages
            self.stateChanged.emit()
            self.exceptionImportReady.emit(len(job.exception_conflicts))
            return
        if tag[0] == "job" and tag[1] == "import_exceptions":
            self._exception_import_path = None
        self._ready, self._error, self._messages = True, job.failed, job.messages
        if not self._apply_refreshed_data(job):
            return
        theme = job.theme
        if theme and theme in THEMES and theme != self._theme:
            self._theme = theme
            self.themeChanged.emit()
        hud_style = job.hud_style
        if hud_style and hud_style in HUD_STYLES:
            set_fn = getattr(self._shop_hud, "set_hud_style", None)
            if callable(set_fn):
                set_fn(hud_style)
            if hud_style != self._hud_style:
                self._hud_style = hud_style
                self.hudStyleChanged.emit()
        prev_recognition = self._effective_hud_recognition()
        stored_recognition = job.hud_recognition if job.hud_recognition in HUD_RECOGNITION_MODES else ""
        self._hud_recognition = stored_recognition
        set_rec = getattr(self._shop_hud, "set_hud_recognition", None)
        if callable(set_rec):
            set_rec(stored_recognition)
        if self._effective_hud_recognition() != prev_recognition:
            self.hudRecognitionChanged.emit()
        hud_opacity = job.hud_opacity
        value = self._clamp_hud_opacity(hud_opacity)
        if value != self._hud_opacity:
            self._hud_opacity = value
            self.hudOpacityChanged.emit()
        self._apply_hud_opacity_live(value)
        if job.hud_auto_arm != self._hud_auto_arm:
            self._hud_auto_arm = job.hud_auto_arm
            self.hudAutoArmChanged.emit()
        threshold = self._clamp_sale_high_threshold(job.sale_high_threshold)
        if threshold != self._sale_high_threshold:
            self._sale_high_threshold = threshold
            self._list.set_sale_high_threshold(threshold)
            self.saleHighThresholdChanged.emit()
        stored_hotkey = job.hud_hotkey or DEFAULT_HOTKEY
        if stored_hotkey != self._hud_hotkey:
            set_hk = getattr(self._shop_hud, "set_hud_hotkey", None)
            if callable(set_hk):
                ok, reason = set_hk(stored_hotkey)
                if ok:
                    self._hud_hotkey = stored_hotkey
                    self._hud_hotkey_error = ""
                else:
                    self._hud_hotkey_error = reason
            else:
                self._hud_hotkey = stored_hotkey
                self._hud_hotkey_error = ""
            self.hudHotkeyChanged.emit()
        if not self._auto_arm_applied and self._hud_auto_arm:
            self._auto_arm_applied = True
            set_enabled = getattr(self._shop_hud, "setEnabled", None)
            if callable(set_enabled):
                try:
                    set_enabled(True)
                except Exception:
                    pass
        else:
            self._auto_arm_applied = True
        self.stateChanged.emit()
        if tag == ("job", "startup") and not self._sync_started_once:
            self._sync_started_once = True
            if self._effective_auto_sync() and self._sync_url:
                self._start_server_sync(manual=False)
            self._start_pricing_sync(manual=False)

    def shutdown(self) -> None:
        """Stop timers and workers once the main window has closed."""
        self._closed = True
        self._discard_file_dialog_process()
        self._cooldown_timer.stop()
        self._shop_hud.shutdown()
        self._sync_net.shutdown(wait=False, cancel_futures=True)
        self._reader.shutdown(wait=True, cancel_futures=True)
        # Finish any committed user operation/language write before the process exits.
        self._writer.shutdown(wait=True)
