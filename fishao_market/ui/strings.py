"""Localized UI strings plus the shared price and percentage formatters."""

from __future__ import annotations

from typing import TYPE_CHECKING, TypeAlias

from ..text import TEXT
from ..types import Language, PriceRange

if TYPE_CHECKING:
    from ..store import Fish

# Every translation is a ``(Czech, English)`` pair; the language selects one.
LabelPair: TypeAlias = tuple[str, str]

EXTRA: dict[str, LabelPair] = {
    "catalog": ("Katalog ryb", "Fish catalog"),
    "eyebrow": ("TRŽNÍ PŘEHLED", "MARKET OVERVIEW"),
    "detail_eyebrow": ("CENOVÁ HISTORIE", "PRICE HISTORY"),
    "search_hint": ("Český či anglický název, nebo #ID", "Czech or English name, or #ID"),
    "work_busy": ("Zpracovávám data…", "Processing data…"),
    "startup": ("Otevírám lokální katalog…", "Opening your local catalog…"),
    "history_loading": ("Načítám historii…", "Loading history…"),
    "ready": ("Připraveno", "Ready"),
    "operation_error": ("Operace se nezdařila", "Operation failed"),
    "chart_hint": ("Najeď na bod pro datum, cenu a zdroj. Historii posouvej vodorovně.",
                   "Hover over a point for its date, price and source. Scroll horizontally for older data."),
    "days_short": ("Počet záznamů", "Records"),
    "today": ("Dnešní cena", "Today's price"),
    "change_typical": ("Změna vs typická", "Change vs typical"),
    "rarity": ("Vzácnost", "Rarity"),
    "rarity_category": ("V kategorii", "In its tier"),
    "rarity_common_note": ("Běžná v kategorii", "Common in its tier"),
    "rarity_extra_note": ("{multiplier}× vzácnější", "{multiplier}× rarer"),
    "baits": ("Návnady", "Baits"),
    "locations": ("Lokace", "Locations"),
    "collections": ("Sbírky", "Collections"),
    "length": ("Délka", "Length"),
    "size_value": ("{min}–{max} cm (Ø {avg})", "{min}–{max} cm (Ø {avg})"),
    "detail_change": ("Proti typické (v %)", "Against typical (%)"),
    "wiki_wait": ("Wiki za {seconds} s", "Wiki in {seconds} s"),
    "tracker_wait": ("Tracker za {seconds} s", "Tracker in {seconds} s"),
    "cooldown_hint": ("Další aktualizace bude možná za {seconds} s.",
                      "The next update will be available in {seconds} s."),
    "sync_wait": ("Další wiki požadavek za {seconds} s.",
                  "The next wiki request is available in {seconds} s."),
    "custom_estimate": ("Vlastní odhad", "Custom estimate"),
    "custom_pricing": ("Výpočet cen", "Price calculation"),
    "custom_estimate_title": ("Výpočet cen", "Price calculation"),
    "custom_factor": ("Globální koeficient", "Global coefficient"),
    "custom_base": ("Základ {stars}★", "{stars}★ base"),
    "custom_level_step": ("Krok levelu", "Level step"),
    "custom_range_low": ("Násobek spodní hranice", "Lower range multiplier"),
    "custom_range": ("Násobek horní hranice", "Upper range multiplier"),
    "custom_shiny_factor": ("Násobek zářivé ceny", "Shiny price multiplier"),
    "custom_bait_factors": ("Násobky návnad", "Bait multipliers"),
    "custom_location_factors": ("Násobky lokací", "Location multipliers"),
    "custom_menu_note": ("Vyber část, kterou chceš nastavit. Každá se ukládá samostatně.",
                         "Choose the part you want to configure. Each part is saved separately."),
    "custom_close": ("Zavřít", "Close"),
    "stats_from": ("Počítat od", "Calculate from"),
    "stats_default_day": ("Výchozí den", "Default day"),
    "stats_all_days": ("Všechny dny", "All days"),
    "stats_pick_day": ("Vybrat datum", "Pick a date"),
    "stats_show_default": ("Zobrazit výchozí odhad", "Show default estimate"),
    "custom_formula_note": ("Výchozí hodnoty odpovídají výchozímu odhadu aplikace. Po úpravě je můžeš kdykoli obnovit.",
                            "The defaults match the app's default estimate. You can restore them at any time."),
    "custom_formula_invalid": ("Vlastní odhad nelze uložit.", "The custom estimate could not be saved."),
    "custom_note": ("Výchozí hodnoty odpovídají výchozímu odhadu aplikace. Násobky návnad určují vliv jednotlivých návnad; u ryby s více návnadami platí nejnižší násobek. Po úpravě je můžeš kdykoli obnovit.",
                    "The defaults match the app's default estimate. Bait multipliers define each bait's effect; a fish with multiple baits uses the lowest multiplier. You can restore them at any time."),
    "bait_factors_note": ("Každá návnada má násobek ceny. 1 = bez vlivu, hodnota pod 1 cenu snižuje. U ryby s více návnadami se použije nejnižší násobek.",
                          "Each bait has a price multiplier. 1 = no effect, below 1 lowers the price. A fish with multiple baits uses the lowest multiplier."),
    "bait_factors_invalid": ("Zadej kladné číslo u každé návnady.",
                             "Enter a positive number for every bait."),
    "location_factors_note": ("Každá lokace má násobek ceny. Prázdné pole znamená výchozí násobek podle levelu lokace.",
                              "Each location has a price multiplier. An empty field means the default from the location level."),
    "location_factors_invalid": ("Zadej kladné číslo u každé lokace.",
                                 "Enter a positive number for every location."),
    "reset_default": ("Obnovit výchozí", "Reset to default"),
    "custom_saved": ("Výpočet cen uložen.", "Price calculation saved."),
    "custom_reset": ("Výchozí výpočet cen obnoven.", "Default price calculation restored."),
    "custom_restored": ("Výchozí hodnoty obnoveny.", "Default values restored."),
    "custom_invalid": ("Výpočet cen nelze uložit.", "The price calculation could not be saved."),
    "exception_manage": ("Spravovat výjimky…", "Manage exceptions…"),
    "exception_title": ("Výjimky odhadu", "Estimate exceptions"),
    "exception_note": ("Výjimky mění jen výpočet ceny. Katalog, historii ani skutečné údaje ryby neupravují.",
                       "Exceptions change only the price calculation. They do not edit the catalog, history or the fish's real data."),
    "exception_add": ("Přidat rybu…", "Add fish…"),
    "exception_edit": ("Upravit", "Edit"),
    "exception_delete": ("Odstranit", "Delete"),
    "exception_reset": ("Obnovit", "Reset"),
    "exception_system": ("Systémová", "Built-in"),
    "exception_custom": ("Vlastní", "Custom"),
    "exception_system_custom": ("Systémová · Vlastní", "Built-in · Custom"),
    "exception_default": ("Výchozí {value}", "Default {value}"),
    "exception_unlinked": ("Vlastní základ ceny – hvězdičky teď cenu neovlivňují. Kliknutím na hvězdičku je znovu propojíš.",
                           "Custom price base – stars no longer affect the price. Click a star to link them again."),
    "exception_base": ("základ", "base"),
    "exception_factor_value": ("{multiplier}× v kategorii", "{multiplier}× in tier"),
    "exception_baits_value": ("návnady {baits}", "baits {baits}"),
    "exception_locations_value": ("lokace {locations}", "locations {locations}"),
    "exception_none": ("žádné", "none"),
    "exception_range_low": ("spodní", "lower"),
    "exception_range": ("horní", "upper"),
    "exception_shiny": ("zářivé", "shiny"),
    "exception_fish": ("Ryba", "Fish"),
    "exception_rating": ("Vzácnost ★", "Rarity ★"),
    "exception_base_field": ("Základ ceny", "Price base"),
    "exception_factor": ("Vzácnost v kategorii", "Within-tier rarity"),
    "exception_location_factor": ("násobek lokace", "location multiplier"),
    "exception_location_factor_field": ("Vlastní násobek lokace", "Custom location multiplier"),
    "exception_baits": ("Návnady", "Baits"),
    "exception_locations": ("Lokace", "Locations"),
    "exception_locations_title": ("Vybrat lokace", "Select locations"),
    "exception_locations_note": ("Zaškrtni lokace, které má ryba v této výjimce.",
                                 "Check the locations this exception uses."),
    "exception_locations_reset": ("Výchozí lokace", "Default locations"),
    "exception_size_min": ("min", "min"),
    "exception_size_avg": ("Ø", "Ø"),
    "exception_size_max": ("max", "max"),
    "exception_size_min_field": ("Nejmenší délka", "Smallest length"),
    "exception_size_avg_field": ("Průměrná délka", "Average length"),
    "exception_size_max_field": ("Největší délka", "Biggest length"),
    "exception_baits_title": ("Vybrat návnady", "Select baits"),
    "exception_baits_note": ("Zaškrtni všechny návnady, které má ryba v této výjimce.",
                             "Check all baits the fish has in this exception."),
    "exception_baits_select_all": ("Označit vše", "Select all"),
    "exception_baits_clear_all": ("Odznačit vše", "Clear all"),
    "exception_baits_apply": ("Použít", "Apply"),
    "exception_baits_reset": ("Výchozí návnady", "Default baits"),
    "exception_range_low_field": ("Spodní násobek", "Lower multiplier"),
    "exception_range_field": ("Horní násobek", "Upper multiplier"),
    "exception_shiny_field": ("Násobek zářivé ceny", "Shiny price multiplier"),
    "exception_effective_from": ("Platí od", "Effective from"),
    "exception_effective_from_all": ("Bez omezení", "No date limit"),
    "exception_effective_from_value": ("od {day}", "from {day}"),
    "exception_effective_from_reset": ("Výchozí (bez omezení)", "Default (no limit)"),
    "exception_effective_from_future": ("Datum platnosti výjimky nesmí být v budoucnosti.",
                                        "The exception effective date cannot be in the future."),
    "exception_description": ("Popis", "Description"),
    "exception_description_hint": ("Nepovinná poznámka, např. důvod výjimky", "Optional note, e.g. why the exception exists"),
    "exception_preview_none": ("Bez výjimky", "Without exception"),
    "exception_preview_before": ("Aktuální odhad", "Current estimate"),
    "exception_preview_after": ("Po úpravě", "After changes"),
    "exception_search": ("Hledat rybu…", "Find a fish…"),
    "exception_saved": ("Výjimka uložena.", "Exception saved."),
    "exception_deleted": ("Výjimka odstraněna.", "Exception deleted."),
    "exception_invalid": ("Výjimku nelze uložit.", "The exception could not be saved."),
    "exception_empty": ("Zatím žádná výjimka.", "No exceptions yet."),
    "exception_backup": ("Výjimky odhadu", "Estimate exceptions"),
    "exception_export_done": ("Výjimky uloženy: {name}", "Exceptions saved: {name}"),
    "exception_export_failed": ("Export výjimek se nezdařil.", "The exceptions export failed."),
    "exception_import_done": ("Import výjimek: {added} nových, {replaced} přepsaných, {kept} ponechaných, {unknown} neznámých přeskočeno.",
                              "Exception import: {added} new, {replaced} replaced, {kept} kept, {unknown} unknown skipped."),
    "exception_import_conflict": ("Některé výjimky už existují. Vyber, zda je přepsat.",
                                  "Some exceptions already exist. Choose whether to overwrite them."),
    "exception_import_conflict_title": ("Výjimky už existují", "Exceptions already exist"),
    "exception_import_conflict_text": ("Import obsahuje {count} výjimek, které už máš. Přepsat je importovanými, nebo ponechat stávající?",
                                       "The import contains {count} exceptions you already have. Overwrite them with the imported ones, or keep the existing ones?"),
    "exception_import_overwrite": ("Přepsat importem", "Overwrite with import"),
    "exception_import_keep": ("Ponechat stávající", "Keep existing"),
    "exception_import_failed": ("Import výjimek se nezdařil.", "The exceptions import failed."),
    "sync": ("Synchronizace…", "Synchronize…"),
    "sync_title": ("Synchronizace", "Synchronization"),
    "sync_note": ("Načte katalog z wiki jednou. Vyber, co se má aktualizovat. Historie zůstane zachována.",
                  "Fetches the wiki catalog once. Choose what to update. History is preserved."),
    "sync_new_fish": ("Přidat nové ryby z wiki", "Add new fish from the wiki"),
    "sync_update_fish": ("Aktualizovat stávající ryby", "Update existing fish"),
    "sync_start": ("Spustit synchronizaci", "Start synchronization"),
    "sync_busy": ("Synchronizuji katalog…", "Synchronizing the catalog…"),
    "sync_done": ("Přidáno {count} nových ryb.", "Added {count} new fish."),
    "sync_updated": ("Aktualizováno {count} stávajících ryb.", "Updated {count} existing fish."),
    "sync_empty": ("Katalog je aktuální, žádné nové ryby.", "The catalog is up to date."),
    "sync_none": ("Vyber alespoň jednu možnost synchronizace.", "Choose at least one synchronization option."),
    "sync_prices_done": ("Dnešní ceny doplněny.", "Today's prices were updated."),
    "sync_prices_failed": ("Dnešní ceny se nepodařilo doplnit; nové ryby budou dostupné od {day}.",
                           "Today's prices could not be fetched; new fish start on {day}."),
    "sync_failed": ("Synchronizace katalogu se nezdařila.", "Catalog synchronization failed."),
    "server_sync": ("Synchronizovat ze serveru", "Sync from server"),
    "server_sync_wait": ("Server za {seconds} s", "Server in {seconds} s"),
    "server_sync_busy": ("Server: synchronizuji…", "Server: syncing…"),
    "server_sync_ok": ("Server: aktuální", "Server: up to date"),
    "server_sync_offline": ("Server: offline", "Server: offline"),
    "server_sync_error": ("Server: nedostupný", "Server: unavailable"),
    "server_sync_current": ("Lokální data jsou aktuální se serverem.",
                            "Local data is up to date with the server."),
    "server_sync_done": ("Synchronizováno ze serveru: +{prices} cen, +{fish} ryb.",
                         "Synced from server: +{prices} prices, +{fish} fish."),
    "server_sync_prices_done": ("Synchronizováno ze serveru: +{prices} cen.",
                                "Synced from server: +{prices} prices."),
    "server_sync_updated_done": ("Data aktualizována ze serveru.",
                                 "Data updated from the server."),
    "server_sync_failed": ("Synchronizace ze serveru se nezdařila. Lokální data zůstala beze změny.",
                           "Server synchronization failed. Your local data was not changed."),
    "tracker_open": ("Načíst data z Trackeru…", "Load data from Tracker…"),
    "tracker_title": ("Načíst data z Trackeru", "Load data from Tracker"),
    "tracker_note": ("Vyber, co se má z Trackeru načíst. Existující ceny se nepřepisují.",
                     "Choose what to load from the Tracker. Existing prices are not overwritten."),
    "tracker_history": ("Chybějící ceny z historie", "Missing history prices"),
    "tracker_estimates": ("Odhady cen ryb", "Fish price estimates"),
    "tracker_start": ("Načíst z Trackeru", "Load from Tracker"),
    "tracker_none": ("Vyber alespoň jednu možnost načtení.", "Choose at least one option to load."),
    "wiki_catalog_changed": ("Katalog na wiki se změnil. Spusť Synchronizaci…",
                             "The wiki catalog has changed. Run Synchronization…"),
    "close": ("Zavřít detail", "Close details"),
    "clear": ("Vymazat hledání", "Clear search"),
    "filter_locations": ("Lokace", "Locations"),
    "filter_baits": ("Návnady", "Baits"),
    "filter_rarity": ("Vzácnost", "Rarity"),
    "filter_collections": ("Sbírky", "Collections"),
    "filter_all_locations": ("Všechny lokace", "All locations"),
    "filter_all_baits": ("Všechny návnady", "All baits"),
    "filter_all_rarity": ("Všechny vzácnosti", "All rarities"),
    "filter_all_collections": ("Všechny sbírky", "All collections"),
    "filter_clear_locations": ("Vymazat filtr lokací", "Clear location filter"),
    "filter_clear_baits": ("Vymazat filtr návnad", "Clear bait filter"),
    "filter_clear_rarity": ("Vymazat filtr vzácnosti", "Clear rarity filter"),
    "filter_clear_collections": ("Vymazat filtr sbírek", "Clear collection filter"),
    "filter_selected_count": ("Vybráno: {count}", "Selected: {count}"),
    "filter_clear_all": ("Vymazat filtry", "Clear filters"),
    "loc_cat_world": ("Běžné lokace", "Standard locations"),
    "loc_cat_special": ("Speciální lokace", "Special locations"),
    "loc_cat_tournament": ("Turnaje", "Tournaments"),
    "loc_cat_personal": ("Klub a za domem", "Club & Backyard"),
    "zone_guide_button": ("Mapa zón", "Zone map"),
    "zone_guide_title": ("Palm Island — zóny A–H", "Palm Island — zones A–H"),
    "zone_guide_palm_title": ("Palm Island — zóny A–H", "Palm Island — zones A–H"),
    "zone_guide_mode_schematic": ("Schematická mapa", "Schematic map"),
    "zone_guide_mode_pack": ("Obrázek z packu", "Pack image"),
    "zone_guide_fish_note": ("Zvýrazněné zóny označují výskyt vybrané ryby.",
                             "Highlighted zones show where the selected fish can be caught."),
    "zone_guide_click_hint": ("Kliknutím na zónu na mapě ji přepneš.",
                              "Click a zone on the map to toggle it."),
    "detail_edit_exception": ("Upravit výjimku", "Edit exception"),
    "detail_add_exception": ("Přidat výjimku", "Add exception"),
    "exception_badge_short_builtin": ("SYS", "SYS"),
    "exception_badge_short_custom": ("VLA", "USR"),
    "exception_badge_short_both": ("SYS+", "SYS+"),
    "stats_reset_default": ("Výchozí den ({day})", "Default day ({day})"),
    "restore_title": ("Obnovit lokální kopii?", "Restore the local copy?"),
    "hud_button_off": ("Herní HUD: vyp", "Game HUD: off"),
    "hud_button_ready": ("Herní HUD: připraven", "Game HUD: ready"),
    "hud_button_scanning": ("● Herní HUD: snímám", "● Game HUD: scanning"),
    "hud_button_hint": ("HUD zapneš tlačítkem; snímání spustíš a zastavíš zkratkou {hotkey}.",
                        "Turn the HUD on here; press {hotkey} to start and stop capturing."),
    "hud_shortcut_hint": ("Klávesová zkratka pro spuštění a zastavení snímání HUDu: {hotkey}",
                          "Keyboard shortcut to start and stop HUD capture: {hotkey}"),
    "hud_off": ("Herní HUD vypnutý.", "Game HUD is off."),
    "hud_ready": ("HUD připraven – stiskni {hotkey} pro spuštění snímání.",
                  "HUD ready – press {hotkey} to start capturing."),
    "hud_paused": ("Snímání pozastaveno – hra není aktivní.", "Capture paused – the game is not active."),
    "hud_game_closed": ("Snímání zastaveno – hra byla ukončena. Stiskni {hotkey} pro nové spuštění.",
                        "Capture stopped – the game exited. Press {hotkey} to start again."),
    "hud_hotkey_unavailable": ("Globální zkratka pro HUD není dostupná.", "The global HUD shortcut is not available."),
    "hud_hotkey_invalid": ("Neplatná klávesová zkratka. Písmena a číslice vyžadují Ctrl nebo Alt; F1–F12 a Insert/Pause/Home/End/PageUp/PageDown lze použít i samostatně.",
                           "Invalid keyboard shortcut. Letters and numbers require Ctrl or Alt; F1–F12 and Insert/Pause/Home/End/PageUp/PageDown may also be used alone."),
    "hud_selecting": ("HUD: vyber okno nebo obrazovku FISHAO…", "HUD: select the FISHAO window or screen…"),
    "hud_waiting_game": ("HUD aktivní – čekám na spuštění FISHAO.", "HUD active – waiting for FISHAO."),
    "hud_watching": ("HUD aktivní – čekám na otevření obchodu.", "HUD active – waiting for the shop."),
    "hud_open": ("HUD: obchod detekován.", "HUD: shop detected."),
    "hud_error": ("Herní HUD chyba", "Game HUD error"),
    "hud_engine_missing": (
        "Chybí nativní HUD engine (fishao-hud-rs).",
        "The native HUD engine (fishao-hud-rs) is missing.",
    ),
    "hud_descriptors_missing": (
        "Chybí externí asset pack s HUD deskriptory. Nastav ho v Nastavení.",
        "The external fish asset pack with HUD descriptors is missing. Configure it in Settings.",
    ),
    "hud_capture_reset": ("Výběr obrazovky byl resetován.", "Screen selection was reset."),
    "hud_status_label": ("Stav herního HUDu", "Game HUD status"),
    "language_label": ("Jazyk", "Language"),
    "settings_overlay_legend": ("~ = odhad ceny · ★ = zářivá ryba · zelená od {threshold} %",
                                "~ = estimated price · ★ = shiny fish · green from {threshold}%"),
    "settings_hud_section": ("Chování HUDu a průhlednost", "HUD behavior and opacity"),
    "settings_hud_hotkey": ("Klávesová zkratka HUDu", "HUD keyboard shortcut"),
    "settings_hud_hotkey_desc": ("Globální zkratka pro spuštění a zastavení snímání obchodu. Výchozí je Ctrl+Alt+H.",
                                 "Global shortcut to start and stop shop capture. Default is Ctrl+Alt+H."),
    "settings_hud_hotkey_change": ("Změnit zkratku", "Change shortcut"),
    "settings_hud_hotkey_press": ("Stiskni novou kombinaci… (Esc zruší)",
                                  "Press a new combination… (Esc cancels)"),
    "settings_hud_hotkey_cancel": ("Zrušit", "Cancel"),
    "settings_hud_hotkey_portal_note": ("Na Waylandu finální zkratku spravuje systém (kompozitor). Uložená zkratka slouží jako preferovaná volba pro novou relaci.",
                                        "On Wayland the system compositor manages the final shortcut. The saved shortcut is sent as the preferred trigger for new sessions."),
    "settings_hud_hotkey_portal_open": ("Otevřít dialog systému…", "Open system dialog…"),
    "settings_sale_threshold": ("Práh zeleného zvýraznění", "Green highlight threshold"),
    "settings_sale_threshold_desc": ("Platí jednotně pro herní HUD i tabulku katalogu. Výchozí hodnota je 90 % (rozsah 60–100 %).",
                                     "Applies uniformly to both the in-game HUD and the catalog table. Default is 90% (range 60–100%)."),
    "settings_hud_recognition_label": ("Rozpoznávání ryb v HUDu", "HUD fish recognition"),
    "settings_hud_recognition_desc": (
        "Vyber jeden způsob rozpoznávání ryb v herním obchodě. Rozpoznávání podle ikon vyžaduje platný externí asset pack s deskriptory.",
        "Choose a single fish recognition method for the in-game shop. Icon recognition requires a valid external asset pack with descriptors.",
    ),
    "recognition_names_name": ("Podle názvu ryby", "By fish name"),
    "recognition_names_desc": (
        "Čte české i anglické názvy ryb přímo v řádcích obchodu (funguje bez externích obrázků).",
        "Reads Czech and English fish names directly from shop rows (works without external images).",
    ),
    "recognition_icons_name": ("Podle ikon ryb (deskriptory)", "By fish icons (descriptors)"),
    "recognition_icons_desc": (
        "Páruje ikony ryb proti externímu souboru fish_icon_descriptors.bin.",
        "Matches fish icons against an external fish_icon_descriptors.bin file.",
    ),
    "recognition_icons_unavailable": (
        "Vyžaduje externí asset pack s fish_icon_descriptors.bin (nastav v záložce Synchronizace a data).",
        "Requires an external asset pack with fish_icon_descriptors.bin (configure in the Sync & data tab).",
    ),
    "settings_tab_appearance": ("Vzhled", "Appearance"),
    "settings_tab_hud": ("HUD", "HUD"),
    "settings_tab_sync": ("Synchronizace a data", "Sync & data"),
    "settings_open_assets_tab": ("Nastavit asset pack →", "Configure asset pack →"),
    "settings_hud_opacity": ("Průhlednost HUDu", "HUD opacity"),
    "settings_hud_opacity_desc": ("30 % je průhlednější, 100 % je plně krycí. Změna platí okamžitě.",
                                  "30% is more transparent, 100% is fully opaque. Changes apply immediately."),
    "settings_hud_auto_arm": ("Automaticky připravit HUD po spuštění",
                              "Arm the HUD automatically at startup"),
    "settings_hud_auto_arm_desc": ("Po spuštění aplikace se HUD jen aktivuje (zaregistruje zkratku). "
                                   "Snímání se nikdy nespustí samo; spustíš ho klávesovou zkratkou.",
                                   "After startup the HUD is only armed (its shortcut is registered). "
                                   "Capture never starts by itself; start it with the keyboard shortcut."),
    "settings_reset_capture": ("Resetovat výběr obrazovky", "Reset screen selection"),
    "settings_reset_capture_desc": ("Zastaví aktivní snímání a zruší uložený výběr okna či obrazovky pro HUD.",
                                    "Stops active capture and clears the saved window or screen selection for the HUD."),
    "settings_reset_capture_done": ("Výběr obrazovky byl resetován.", "Screen selection was reset."),
    "settings_sync_section": ("Synchronizace cen", "Price synchronization"),
    "settings_server_sync_auto": ("Automaticky synchronizovat ceny ze serveru při spuštění",
                                  "Automatically sync prices from the server at startup"),
    "settings_server_sync_auto_desc": ("Při startu na pozadí stáhne nové ceny z centrálního HTTPS serveru. "
                                       "Po vypnutí se aplikace na server nikdy sama nepřipojuje; ruční aktualizace zůstávají k dispozici.",
                                       "Fetches new prices in the background from the central HTTPS server at startup. "
                                       "When turned off, the app never contacts the server automatically; manual updates remain available."),
    "settings_pricing_auto_sync": ("Automaticky synchronizovat výchozí hodnoty výpočtu ze serveru při spuštění",
                                   "Automatically sync pricing defaults from the server at startup"),
    "settings_pricing_auto_sync_desc": ("Při startu načte výchozí vzorec, násobky návnad a lokací a systémové výjimky. "
                                        "Vlastní uložený výpočet cen i uživatelské výjimky mají vždy přednost.",
                                        "Fetches the default formula, bait and location multipliers and system exceptions at startup. "
                                        "Your own saved price calculation and user exceptions always take precedence."),
    "settings_assets_section": ("Externí assety", "External assets"),
    "settings_assets_desc": ("Repozitář neobsahuje herní obrázky. Vyber složku s vlastním kompatibilním asset packem (fish_assets/, map_assets/ a fish_icon_descriptors.bin).",
                             "This repository does not bundle FISHAO artwork. Choose a folder with your own compatible asset pack (fish_assets/, map_assets/ and fish_icon_descriptors.bin)."),
    "settings_assets_choose": ("Vybrat složku…", "Choose folder…"),
    "settings_assets_clear": ("Zrušit cestu", "Clear path"),
    "settings_assets_auto": ("Automatická detekce (nic nenalezeno)", "Auto-detect (none found)"),
    "settings_assets_selected": ("Vybraná cesta:", "Selected path:"),
    "settings_assets_auto_found": ("Automaticky nalezeno:", "Auto-detected:"),
    "settings_assets_invalid": ("Vybraná složka není platný asset pack.", "Selected folder is not a usable asset pack."),
    "settings_assets_none": ("Žádný funkční asset pack nenalezen. Obrázky ryb se zobrazí jako placeholder a HUD používá rozpoznávání podle názvu.",
                             "No usable asset pack found. Fish images use a placeholder and the HUD uses name recognition."),
    "settings_assets_found": ("Nalezeno: {count} miniatur, {maps} map, HUD deskriptory: {desc}",
                              "Found: {count} thumbnails, {maps} maps, HUD descriptors: {desc}"),
    "settings_assets_yes": ("ano", "yes"),
    "settings_assets_no": ("ne", "no"),
    "chart_accessible": ("Graf cenové historie", "Price history chart"),
    "sale_heading": ("Dnešní ziskovost", "Today's sale value"),
    "sale_hint": ("{offer} v pásmu {low}–{high}. Pozorované maximum: {observed}. Horní vlastní odhad: {custom}.",
                  "{offer} within the {low}–{high} band. Observed maximum: {observed}. Upper custom estimate: {custom}."),
    "settings_button": ("Nastavení", "Settings"),
    "settings_title": ("Nastavení", "Settings"),
    "settings_hint": ("Otevřít nastavení vzhledu a herního překryvu", "Open appearance and game overlay settings"),
    "settings_theme_section": ("Vzhled aplikace", "App appearance"),
    "settings_theme_note": ("Vyber si světlý nebo tmavý motiv aplikace. Změna se projeví okamžitě.", "Choose a light or dark app theme. Changes apply immediately."),
    "settings_dark_tag": ("Tmavý", "Dark"),
    "settings_light_tag": ("Světlý", "Light"),
    "theme_deep_ocean_name": ("Deep Ocean Glass", "Deep Ocean Glass"),
    "theme_deep_ocean_desc": ("Noční oceánská břidlice se skleněnými panely a tyrkysovými akcenty.", "Midnight ocean slate with glass cards and bioluminescent teal accents."),
    "theme_dark_wood_name": ("Warm Dark Wood / Tavern", "Warm Dark Wood / Tavern"),
    "theme_dark_wood_desc": ("Tmavý ořech, mosazné linky a teplý krémový text sladěný s obchodem.", "Dark walnut panels, brass trim, and warm cream text matching the shop."),
    "theme_alpine_lake_name": ("Crisp Alpine Lake", "Crisp Alpine Lake"),
    "theme_alpine_lake_desc": ("Vzdušný moderní světlý vzhled s jemnou tyrkysovou hlavičkou.", "Clean modern daylight light theme with a soft frost-teal header."),
    "settings_overlay_section": ("Překryv v obchodě (FISHAO)", "In-game shop overlay (FISHAO)"),
    "settings_overlay_note": ("Vyber styl zobrazení výhodnosti a cenového rozpětí přímo při otevřeném obchodě.", "Choose how sale value and price ranges are shown while the shop is open."),
    "overlay_inline_pills_name": ("Čisté inline pilulky uvnitř řádku", "Clean inline pills inside rows"),
    "overlay_inline_pills_desc": ("Kompaktní pilulka s % výhodnosti a rozpětím přímo v volné kapse řádku.", "Compact % value pill and min–max range inside each row's open pocket."),
    "overlay_corner_gauge_name": ("Rohový štítek na ikoně ryby + spodní teploměr ceny", "Corner badge on fish icon + bottom price gauge"),
    "overlay_corner_gauge_desc": ("Štítek % v rohu ikonky ryby, rozpětí u ceny a tenký barevný ukazatel dole.", "Corner % badge on the fish icon, range near price, and slim bottom gauge bar."),
    "overlay_floating_tabs_name": ("Bezrámové vysunuté záložky přímo u řádků", "Frameless floating row tabs"),
    "overlay_floating_tabs_desc": ("Tenké samostatné záložky přilepené zprava ke každému řádku bez vnějšího okna.", "Individual slim bookmark tabs docked to the right of each row with no outer box."),
    "overlay_side_panel_name": ("Klasický boční panel", "Classic side panel"),
    "overlay_side_panel_desc": ("Plný dřevěný boční panel se všemi sloupci přilepený vpravo.", "Full wooden side panel with all columns attached flush on the right."),
    "settings_close": ("Zavřít", "Close"),
}


def strings(language: Language) -> dict[str, str]:
    """Return every UI word for ``language`` as one flat mapping."""
    english = language == "en"
    return {key: pair[english] for key, pair in (TEXT | EXTRA).items()}


BAIT_LABELS: dict[str, LabelPair] = {
    "fish": ("Ryby", "Fish"),
    "insects": ("Hmyz", "Insects"),
    "dough": ("Těsta", "Dough"),
    "meat": ("Masné", "Meat"),
    "vegetal": ("Rostlinné", "Vegetal"),
    "lures": ("Nástrahy", "Lures"),
    "hook": ("Háčky", "Hook"),
    "barracuda": ("Návnada na soltýny", "Barracuda Lure"),
    "marlin": ("Návnada na marlíny", "Marlin Lure"),
    "monkfish": ("Ďasí návnada", "Monkfish Lure"),
    "monster": ("Monstrum", "Monster"),
    "pelican": ("Šírotlamčí návnada", "Pelican Lure"),
    "prehistoric": ("Prehistorické", "Prehistoric"),
    "shark": ("Žraločí", "Shark Bait"),
    "star": ("Svítivčí návnada", "Star Lure"),
    "tuna": ("Návnada na tuňáky", "Tuna Lure"),
}


def bait_label(key: str, lang: Language) -> str:
    """Localize a bait key, falling back to a readable form for unknown keys."""
    pair = BAIT_LABELS.get(key)
    if pair is not None:
        return pair[lang == "en"]
    return key.replace("_", " ").title()


def number(value: int | float, lang: Language) -> str:
    """Format a number for the current UI language without a unit."""
    if isinstance(value, int) or value == int(value):
        text = str(int(value))
    else:
        text = f"{value:.1f}"
    return text.replace(".", ",") if lang == "cs" else text


def price(value: int | float | tuple[int, int] | None, lang: Language) -> str:
    """Format a price or an estimated ``(low, high)`` range with its unit."""
    if value is None:
        return "—"
    if isinstance(value, tuple):
        return f"{value[0]}–{value[1]} FB"
    return number(value, lang) + " FB"


def percent(value: float | None, lang: Language) -> str:
    """Format a signed percentage, keeping ``−`` as a non-colour cue."""
    if value is None:
        return "—"
    if abs(value) < 0.05:
        return "0 %"
    number = f"{abs(value):.1f}"
    if lang == "cs":
        number = number.replace(".", ",")
    return ("+" if value > 0 else "−") + number + " %"


def sale_score_text(
    fish: Fish, offer: float | None, lang: Language, estimate: PriceRange | None = None,
) -> str:
    """Format today's sale value as a percentage of the selected target estimate."""
    score = fish.sale_score(offer, estimate)
    if score is None:
        return "—"
    # Reserve 100 % for offers that actually meet the target.
    displayed = 100 if score == 100 else min(round(score, 1), 99.9)
    number = f"{displayed:g}"
    if lang == "cs":
        number = number.replace(".", ",")
    prefix = "~" if fish.sale_observed_high is None else ""
    return f"{prefix}{number} %"


SALE_HIGH_THRESHOLD: float = 90.0


def sale_score_tone(
    fish: Fish | None,
    offer: float | None,
    threshold: float = SALE_HIGH_THRESHOLD,
    estimate: PriceRange | None = None,
) -> str:
    """Highlight sale values from 90 % in green."""
    score = fish.sale_score(offer, estimate) if fish is not None else None
    if score is None or score < threshold:
        return ""
    return "up"
