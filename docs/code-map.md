# Mapa kódu

Rychlá orientace pro člověka i agenta. Odkazy míří na soubory; konkrétní
funkci nebo třídu hledej podle názvu symbolu. Čísla řádků záměrně neuvádíme,
protože rychle zastarají.

## Tok aplikace

```text
main.py
  └─ fishao_market/ui/app.py          start, cesty, QML engine, --check
       ├─ ui/controller.py            Market: stav, fronty, cooldowny, API pro QML
       │    ├─ ui/jobs.py             úlohy na pozadí
       │    │    ├─ store.py          SQLite, zálohy, výpočty
       │    │    └─ sources.py        HTTP klienti a parsery
       │    ├─ ui/catalog.py          model tabulky
       │    └─ ui/history.py          data a geometrie grafu
       └─ ui/qml/                     deklarativní UI
```

## Kde co hledat

| Oblast | Soubor | Klíčové symboly |
|---|---|---|
| Vstupní bod aplikace | [main.py](../main.py) | `main` |
| Start, cesty, `--check`, logování | [ui/app.py](../fishao_market/ui/app.py) | `main`, `_paths`, `_prefer_portal_file_dialogs`, `_engine`, `_check`, `_StartupLog`, `register_qml_types` |
| Sdílené typy a datové kontrakty | [types.py](../fishao_market/types.py) | `PriceDefaults`, `EstimateConfig`, `ExceptionRule`, `FishMeta`, `FishFactors`, `FishBaits`, `FishSizes`, `BaitFactors`, `QmlMap` |
| Stav UI a API pro QML | [ui/controller.py](../fishao_market/ui/controller.py) | `Market`, `_receive`, `_job`, `syncServer`, `_start_server_sync`, `_start_pricing_sync`, `syncState`, `syncLabel`, `serverSyncAuto`, `setServerSyncAuto`, `pricingAutoSync`, `setPricingAutoSync`, `hudRecognition`, `setHudRecognition`, `hudHotkey`, `hudHotkeyError`, `hudHotkeyPortalManaged`, `setHudHotkey`, `resetHudHotkey`, `setHotkeyCaptureActive`, `configureWaylandHotkey`, `saleHighThreshold`, `previewSaleHighThreshold`, `setSaleHighThreshold`, `resetSaleHighThreshold`, `assetPackDir`, `setAssetPackDir`, `setAssetPackFolder`, `fishImageSource`, `mapImageSource`, `assetPackMapCount`, `assetRevision`, `locationOptions`, `rarityOptions`, `collectionOptions`, `zoneGuideSpots`, `detailSpotIds`, `detailHasZones`, `detailCollections`, `detailExceptionState`, `detailExceptionSummary`, `customDefaults`, `statsDefaultDay`, `_apply_refreshed_data`, `_apply_asset_pack`, `pickFile`, `fileDialogFallbackRequested`, `restoreChosen`, `fileAction`, `setExportRange`, `restoreBackup`, `importExceptions`, `resolveExceptionImport`, `statsStart`, `showDefaultEstimate`, `manual`, `deleteManualPrice` |
| Nativní KDE souborový dialog | [ui/kde_dialog.py](../fishao_market/ui/kde_dialog.py) | `is_kde_session`, `is_available`, `THEME_PALETTES`, `render_colors`, `write_theme_colors_file`, `write_theme_config_dir`, `build_command`, `build_child_env`, `normalize_selected_path` |
| Fronty, start a datové úlohy | [ui/jobs.py](../fishao_market/ui/jobs.py) | `prepare`, `refresh`, `run_job`, `fetch_server_sync`, `fetch_server_pricing`, `tracker`, `sync_catalog`, `load_history` |
| SQLite schéma | [store.py](../fishao_market/store.py) | `SCHEMA`, `TABLES`, `fish_hud_metrics`, `Store._prepare_schema`, `Store._replace`, `Store.refresh_hud_metrics`, `Store.hud_metrics`, `FishHudMetric`, `hud_score_tone` |
| Zálohy a validace | [store.py](../fishao_market/store.py) | `read_backup`, `validate_backup`, `Store.export` (volitelný rozsah dnů), `Store.restore` (`merge`), `Store._merge`, `Store._replace` |
| Export/import výjimek | [store.py](../fishao_market/store.py), [ui/jobs.py](../fishao_market/ui/jobs.py) | `read_exception_export`, `Store.export_exceptions`, `Store.import_exceptions`, `run_job` |
| Denní ceny a statistiky | [store.py](../fishao_market/store.py) | `Store.add_market`, `Store.add_manual`, `Store.remove_manual`, `Store.add_tracker_history`, `Store.apply_server_sync`, `Store.apply_server_pricing`, `Store.default_estimate_config`, `Store.default_stats_from`, `Store.system_exceptions`, `Store.pricing_auto_sync`, `Store.set_pricing_auto_sync`, `Store.server_sync_auto`, `Store.set_server_sync_auto`, `Store.hud_recognition`, `Store.set_hud_recognition`, `Store.hud_hotkey`, `Store.set_hud_hotkey`, `Store.sale_high_threshold`, `Store.set_sale_high_threshold`, `Store.asset_pack_dir`, `Store.set_asset_pack_dir`, `Store.summaries`, `Store.fish_history` |
| Katalog a synchronizace | [store.py](../fishao_market/store.py), [ui/jobs.py](../fishao_market/ui/jobs.py) | `Store.add_catalog_fish`, `Store.update_catalog_fish`, `sync_catalog` |
| Wiki, Tracker a Sync klienti | [sources.py](../fishao_market/sources.py) | `fetch_market`, `fetch_estimates`, `fetch_tracker_history`, `fetch_catalog_details`, `fetch_server_sync`, `fetch_server_pricing`, `_fetch_server_json`, `resolve_sync_url`, `read_tracker_csv` |
| Parsery a chybové typy | [sources.py](../fishao_market/sources.py) | `parse_market`, `parse_estimates`, `parse_tracker_month`, `parse_server_sync`, `parse_server_pricing`, `SourceError`, `MarketClosed`, `CatalogChanged` |
| Vzorec odhadu, výchozí hodnoty a metadata | [estimate.py](../fishao_market/estimate.py), [price_defaults.json](../fishao_market/defaults/price_defaults.json), [bait_multipliers.json](../fishao_market/defaults/bait_multipliers.json), [location_multipliers.json](../fishao_market/defaults/location_multipliers.json), [location_spots.json](../fishao_market/location_spots.json), [fish_spots.json](../fishao_market/fish_spots.json), [collections.json](../fishao_market/collections.json) | `estimate`, `shiny_estimate`, `location_multiplier`, `spot_parent_map`, `default_config`, `load_default_config`, `load_bait_multipliers`, `load_location_multipliers`, `parse_price_defaults_document`, `parse_bait_multipliers_document`, `parse_location_multipliers_document`, `normalize_location_factors`, `load_meta`, `load_factors`, `load_baits`, `load_sizes`, `validate_sizes`, `load_locations`, `load_fish_locations`, `load_location_spots`, `load_fish_spots`, `load_collections`, `fish_collection_map` |
| Výjimky odhadu | [fish_exceptions.json](../fishao_market/fish_exceptions.json), [estimate.py](../fishao_market/estimate.py), [ui/controller.py](../fishao_market/ui/controller.py) | `load_exception_document`, `load_exception_file`, `load_builtin_exceptions`, `BUILTIN_EXCEPTIONS`, `normalize_exception`, `effective_exception`, `exception_effective_from`, `EXCEPTION_FIELDS`, `exceptionFor`, `exceptionPreview` |
| Uložení výjimek a serverových overridů | [store.py](../fishao_market/store.py) | `read_exception_export`, `Store.estimate_exceptions`, `Store.set_estimate_exception`, `Store.delete_estimate_exception`, `Store.system_exceptions`, `Store.apply_server_pricing` |
| Model tabulky | [ui/catalog.py](../fishao_market/ui/catalog.py) | `Catalog`, `set_system_exceptions`, `set_sale_high_threshold`, `set_spots`, `set_collections`, `set_exception_hints`, `setLocationFilters`, `setBaitFilters`, `setCollectionFilters`, `toggleLocationFilter`, `toggleBaitFilter`, `toggleRarityFilter`, `toggleCollectionFilter`, `clearLocationFilters`, `clearBaitFilters`, `clearRarityFilters`, `clearCollectionFilters`, `removeLocationFilter`, `removeBaitFilter`, `clearFilters`, `locationFilters`, `baitFilters`, `rarityFilters`, `collectionFilters`, `activeFilterCount`, `activeFilterGroupCount`, `_compute_custom`, `replace`, `sortBy` |
| Detail a graf | [ui/history.py](../fishao_market/ui/history.py), [timeline.py](../fishao_market/timeline.py) | `History`, `preserveScroll`, `set_preserve_scroll`, `frame`, `pick`, `sample_runs`, `nearest` |
| Překlady a formátování | [text.py](../fishao_market/text.py), [ui/strings.py](../fishao_market/ui/strings.py) | `TEXT`, `EXTRA`, `strings`, `number`, `price`, `percent` |
| Hlavní okno a dialogy | [ui/qml/main.qml](../fishao_market/ui/qml/main.qml) | `exportChoice`, `exportFromField`, `exportToField`, `importChoice`, `mergeHistoryCheck`, `confirmRestore`, `exceptionsExportDialog`, `exceptionsImportDialog`, `exceptionImportConflictDialog`, `customDialog`, `manualDialog`, `manualDayField`, `exceptionsDialog`, `exceptionEditor`, `baitPicker`, `baitFactorsDialog`, `formulaDialog`, `statsStartField` |
| Sdílené pole dne s kalendářem | [ui/qml/DayField.qml](../fishao_market/ui/qml/DayField.qml), [ui/qml/ExceptionDayField.qml](../fishao_market/ui/qml/ExceptionDayField.qml) | `DayField`, `ExceptionDayField`, `openPicker`, `closePicker`, `chooseDate`, `shiftMonth`, `picked`, `cleared`, `allowClear`, `forbidSundays`, `mutedValue`, `fieldLabel` |
| Stav výjimky v UI | [ui/qml/StateBadge.qml](../fishao_market/ui/qml/StateBadge.qml), [ui/qml/EstimateValueField.qml](../fishao_market/ui/qml/EstimateValueField.qml), [ui/qml/BaitPickerField.qml](../fishao_market/ui/qml/BaitPickerField.qml), [ui/qml/BaitPickerDialog.qml](../fishao_market/ui/qml/BaitPickerDialog.qml) | `StateBadge`, `EstimateValueField`, `BaitPickerField`, `BaitPickerDialog`, `reset`, `resetToInherited` |
| Výpočet cen v UI | [ui/qml/BaitFactorsDialog.qml](../fishao_market/ui/qml/BaitFactorsDialog.qml), [ui/qml/LocationFactorsDialog.qml](../fishao_market/ui/qml/LocationFactorsDialog.qml), [ui/qml/EstimateFormulaDialog.qml](../fishao_market/ui/qml/EstimateFormulaDialog.qml), [ui/qml/DayField.qml](../fishao_market/ui/qml/DayField.qml) | `BaitFactorsDialog`, `LocationFactorsDialog`, `EstimateFormulaDialog`, `DayField`, `setValue`, `resetTo`, `applyValues` |
| Nastavení se 3 bočními vysunutými záložkami (Vzhled / HUD / Synchronizace a data) | [ui/qml/SettingsDialog.qml](../fishao_market/ui/qml/SettingsDialog.qml), [ui/qml/HotkeyCaptureField.qml](../fishao_market/ui/qml/HotkeyCaptureField.qml) | `settingsTabBar`, `settingsTabStack`, `SideBookmarkTab`, `openTab`, `openAssetsTabButton`, `ThemeCard`, `OverlayCard`, `RecognitionCard`, `HotkeyCaptureField`, `hudHotkeyField`, `saleHighThresholdSlider`, `assetPackFolderDialog` |
| Tabulka katalogu | [ui/qml/CatalogPane.qml](../fishao_market/ui/qml/CatalogPane.qml), [ui/qml/FilterDropdown.qml](../fishao_market/ui/qml/FilterDropdown.qml), [ui/qml/SearchIcon.qml](../fishao_market/ui/qml/SearchIcon.qml), [ui/qml/ZoneGuideDialog.qml](../fishao_market/ui/qml/ZoneGuideDialog.qml) | `catalogList`, `catalogSearch`, `catalogSearchIcon`, `catalogSearchHintBadge`, `catalogFilterRow`, `FilterDropdown`, `SearchIcon`, `ZoneGuideDialog`, `catalogLocationFilter`, `catalogBaitFilter`, `catalogRarityFilter`, `catalogCollectionFilter`, `catalogClearFiltersButton`, `fishImage`, `fishExceptionBadge`, `testFishImageSource` |
| Detail a graf | [ui/qml/DetailPane.qml](../fishao_market/ui/qml/DetailPane.qml), [ui/qml/HistoryChart.qml](../fishao_market/ui/qml/HistoryChart.qml) | `detailPage`, `detailFishImage`, `detailFishTitle`, `detailSizeChip`, `detailZoneGuideButton`, `detailCollectionsChip`, `detailExceptionBadge`, `detailEditExceptionButton`, `addManualPriceButton`, `removeManualPriceButton`, `HistoryChart` |
| Externí asset pack (miniatury + mapy zón + HUD deskriptory) | [assets.py](../fishao_market/assets.py), [scripts/build_asset_pack.py](../scripts/build_asset_pack.py), [scripts/make_fish_thumbnails.py](../scripts/make_fish_thumbnails.py) | `resolve_asset_pack`, `inspect_asset_pack`, `thumbnail_path`, `map_image_path`, `AssetPackInfo`, `build_pack`, `build_thumbnails`, `main` |
| Herní HUD (Python bridge) | [hud/service.py](../fishao_market/hud/service.py), [hud/rust_bridge.py](../fishao_market/hud/rust_bridge.py), [hud/hotkey.py](../fishao_market/hud/hotkey.py) | `ShopHudService`, `HudStatus`, `HudFrame`, `RustHudProcess`, `parse_stream_line`, `find_rust_hud_binary`, `find_descriptors_path`, `create_hotkey_backend` |
| Offline deskriptory ikon ryb (`FMD3`, pevný rámeček 32×12) | [scripts/capture_fish_icons.py](../scripts/capture_fish_icons.py) (výstup jen do externího packu) | `FishIconDescriptor`, `compute_descriptor`, `pack_fmd3`, `unpack_fmd3`, `harvest_icons`, `main` |
| Platformní adaptér zkratky | [hud/hotkey.py](../fishao_market/hud/hotkey.py) | `HotkeySpec`, `parse_hotkey`, `normalize_hotkey`, `WindowsHotkeyBackend`, `X11HotkeyBackend`, `WaylandHotkeyBackend`, `UnavailableHotkeyBackend` |
| Build | [build.cmd](../build.cmd), [build.sh](../build.sh), [scripts/FishaoMarket.spec](../scripts/FishaoMarket.spec) | PyInstaller spec (přibaluje i `LICENSE` a `NOTICE`) |
| Release a balíčky | [.github/workflows/release.yml](../.github/workflows/release.yml), [scripts/FishaoMarket.iss](../scripts/FishaoMarket.iss), [scripts/make_appimage.sh](../scripts/make_appimage.sh), [scripts/make_release_manifest.py](../scripts/make_release_manifest.py), [CHANGELOG.md](../CHANGELOG.md) | `build_manifest`, `parse_changelog`, `main`, `FishaoMarket-Setup-<ver>.exe`, `FishaoMarket-<ver>-x86_64.AppImage`, `latest.json` |
| Údržba přibalených dat a lokálního asset packu | [scripts/capture_seed.py](../scripts/capture_seed.py), [scripts/capture_meta.py](../scripts/capture_meta.py), [scripts/capture_fish_icons.py](../scripts/capture_fish_icons.py), [scripts/make_fish_thumbnails.py](../scripts/make_fish_thumbnails.py), [scripts/build_asset_pack.py](../scripts/build_asset_pack.py), [scripts/validate_exceptions.py](../scripts/validate_exceptions.py) | `main`, `fetch`, `load_exception_file`, `build_thumbnails`, `build_pack` |
| Screenshoty pro PR | [scripts/capture_screenshots.py](../scripts/capture_screenshots.py) | `main`, `Capture`, `Task`, `font_dir`, `configure_environment`, `selected_scenes` |
| Testy store a zdrojů | [tests/test_market.py](../tests/test_market.py) | `StoreTests`, `SourceTests` |
| Testy odhadu | [tests/test_estimate.py](../tests/test_estimate.py) | `EstimateTests` |
| Headless UI testy | [tests/test_ui.py](../tests/test_ui.py) | `UiTests`, `PortalFileDialogPreferenceTests` |
| Testy KDE dialog adaptéru | [tests/test_kde_dialog.py](../tests/test_kde_dialog.py) | `KdeSessionTests`, `KdeDialogCommandTests`, `KdeThemeRenderTests` (bez PySide6) |
| Testy HUD bridge | [tests/test_rust_bridge.py](../tests/test_rust_bridge.py) | `RustBridgeTests`, `HudServiceTests` (bridge, lifecycle, hotkey chyby, reset výběru) |
| Testy miniatur ryb a asset packu | [tests/test_fish_thumbnails.py](../tests/test_fish_thumbnails.py), [tests/test_assets.py](../tests/test_assets.py) | `ThumbnailScriptTests`, `BundledThumbnailsTests`, `AssetPackResolverTests`, `AssetPackSettingsTests` |
| Centrální C++20 sync server | [server/](../server/README.md) | `Store` (`server/src/store.cpp`), `PricingConfigStore` (`server/src/pricing_config.cpp`), `HttpServer` (`server/src/http_server.cpp`), `SyncScheduler` (`server/src/scheduler.cpp`), `upstream` (`server/src/upstream.cpp`), `deploy/install.sh` (seed ze `fishao_market/`), `deploy/fishao-sync.service`, `tests/test_server.cpp` |
| Nativní Rust HUD (jediný engine) | [hud_rs/](../hud_rs/README.md) | `CaptureBackend` (`hud_rs/src/capture/mod.rs`), `Frame`/`FrameView`/`CaptureMode` (`hud_rs/src/capture/types.rs`), `FileReplayBackend` (`hud_rs/src/capture/file_replay.rs`), Linux Wayland `ashpd`+`pipewire` & X11 `x11rb` (`hud_rs/src/capture/linux.rs`), Windows WGC+DXGI+GDI (`hud_rs/src/capture/windows.rs`), segmentace obchodu (`hud_rs/src/shop/segment.rs`, `ICON_FRAME_*`, `NAME_FRAME_*`), `IconMatcher` FMD3 s pevným rámečkem a sdruženým barevným histogramem (`hud_rs/src/shop/icon_matcher.rs`), `NameMatcher` pure-Rust rozpoznávání názvů přes přibalený OFL `Carlito-Bold.ttf` (`hud_rs/src/shop/name_matcher.rs`, `hud_rs/assets/Carlito-Bold.ttf`), jednotný `FishRecognizer` / `RecognitionMode` (`hud_rs/src/shop/recognizer.rs`), `RgbImage`/`RgbaImage` (`hud_rs/src/shop/image.rs`), `FishHudDb` read-only SQLite reader (`hud_rs/src/shop/db.rs`), `--hud-stream` / `--native-overlay` daemon s per-row cache (`hud_rs/src/shop/stream.rs`), modulární 1-řádkový 2D renderer a 7-slotový layout (`hud_rs/src/overlay/layout.rs`, `hud_rs/src/overlay/render.rs`), nativní click-through overlay backendy Wayland/X11/Win32 (`hud_rs/src/overlay/wayland.rs`, `hud_rs/src/overlay/x11.rs`, `hud_rs/src/overlay/windows.rs`), testy (`hud_rs/tests/hud_stream_tests.rs`, `hud_rs/tests/overlay_render_tests.rs`, `hud_rs/tests/overlay_backend_tests.rs`, `hud_rs/tests/shop_tests.rs`), CLI (`hud_rs/src/main.rs`) |
| Typová kontrola | [tests/test_typing.py](../tests/test_typing.py), [pyproject.toml](../pyproject.toml) | `TypingTests`, konfigurace `mypy` |
| Licence a právní upozornění | [LICENSE](../LICENSE), [NOTICE](../NOTICE), [tests/test_license.py](../tests/test_license.py) | `LicenseNoticeTests`, rozsah MIT vs. herní obsah GamoVation B.V., balení `LICENSE`/`NOTICE` |

## Typické změny

| Měním… | Začni v… | Nezapomeň |
|---|---|---|
| Nový zdroj nebo parser | [sources.py](../fishao_market/sources.py) | Testy v [test_market.py](../tests/test_market.py), rozpočet požadavků. |
| Novou datovou operaci nebo sloupec | [store.py](../fishao_market/store.py) | `Fish`, `summaries`, `exception_stats_starts`, role v [catalog.py](../fishao_market/ui/catalog.py), QML a zálohu. |
| Novou obrazovku nebo ovládací prvek | [ui/qml/](../fishao_market/ui/qml) | Slot/property v [controller.py](../fishao_market/ui/controller.py), `objectName`, oba jazyky. |
| Vzorec nebo výjimku | [fish_exceptions.json](../fishao_market/fish_exceptions.json), [estimate.py](../fishao_market/estimate.py) | Nová systémová pravidla jako JSON; [controller.py](../fishao_market/ui/controller.py), testy v [test_estimate.py](../tests/test_estimate.py) a [test_ui.py](../tests/test_ui.py). |
| Nové pole výjimky | [ui/controller.py](../fishao_market/ui/controller.py) | `EXCEPTION_FIELDS`, validace v [estimate.py](../fishao_market/estimate.py), QML `EstimateValueField`, `BaitPickerField` nebo `ExceptionDayField`, testy. |
| Násobek návnady nebo lokace | [estimate.py](../fishao_market/estimate.py) | `bait_factors`, `location_factors`, `location_multiplier`, `normalize_config`, `estimate`, QML `BaitFactorsDialog`/`LocationFactorsDialog`, testy. |
| Formát zálohy | [store.py](../fishao_market/store.py) | `FORMAT`, `validate_backup`, test exportu i obnovy. |
| Chování HUDu | [hud/service.py](../fishao_market/hud/service.py), [hud/rust_bridge.py](../fishao_market/hud/rust_bridge.py) | [test_rust_bridge.py](../tests/test_rust_bridge.py), `hud_rs/` a dokumentace omezení. |
| Texty | [text.py](../fishao_market/text.py), [ui/strings.py](../fishao_market/ui/strings.py) | Česká i anglická varianta. |
| Nový datový kontrakt nebo alias | [types.py](../fishao_market/types.py) | `TypedDict`/`Protocol`, anotace a `mypy`. |
| Novou QML property nebo komponentu | [ui/qml/](../fishao_market/ui/qml) | Konkrétní typ, `Qt boundary:` u výjimek, `objectName`, testy. |
| Dokumentaci rozhodnutí | [decisions.md](decisions.md) | Aktualizuj i [README.md](../README.md) a [README.cs.md](../README.cs.md), pokud je změna viditelná uživateli. |

## Užitečné invarianty

- QML nikdy nevolá SQLite ani síť přímo; mluví jen s `Market`.
- Veškerý čas je v UTC, dny ve formátu `YYYY-MM-DD`.
- Jeden záznam ceny je unikátní kombinace `(fish_id, day, shiny)`.
- Wiki cena má přednost před ruční a Tracker cenou. Ruční zápis nepřepíše
  cenu z wiki ani Trackeru; vlastní ruční záznam přepíše automaticky.
- Katalog se nemaže; nové ryby mají `catalog_added`.
- Odvozená zářivá cena se neukládá do databáze.
- Výjimky mění jen výpočet, ne katalog ani historii.
- Export s rozsahem dnů filtruje jen `observations` a `wiki_days`; katalog, odhady a nastavení jsou vždy celé. Obnova s `merge` nemaže ceny mimo zálohu.
- Vrstvení výchozích hodnot: přibalené `fishao_market/defaults/*.json` a `fish_exceptions.json` < serverové override v `settings` < uživatelský `custom_estimate` a uživatelské výjimky. Uživatelská data server nikdy nepřepisuje.
- Chyba zdroje nesmí změnit uložená data.
