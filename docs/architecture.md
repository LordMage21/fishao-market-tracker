# Architektura

Tento dokument popisuje, jak jsou části aplikace propojené. Důvody, proč to tak
je, jsou v [rozhodnutích](decisions.md); konkrétní soubory a symboly najdeš
v [mapě kódu](code-map.md).

## Cíle

Aplikace je **offline-first** desktopový přehled:

- při startu nepotřebuje internet a nic automaticky nestahuje,
- veřejné zdroje čte jen po výslovné akci uživatele,
- uložená data nikdy nezničí kvůli chybě sítě nebo změně formátu na webu,
- celá historie je lokální a přenositelná přes JSON zálohu,
- UI je oddělené od datové logiky a síťových požadavků.

## Vrstvy

```text
main.py
  └─ fishao_market/ui/app.py          start, cesty, QML engine, --check
       ├─ fishao_market/ui/controller.py   stav UI, fronty, cooldowny
       │    ├─ ui/jobs.py                  úlohy na pozadí
       │    │    ├─ store.py               SQLite, zálohy, výpočty
       │    │    └─ sources.py             HTTP + parsery
       │    ├─ ui/catalog.py               model tabulky pro QML
       │    └─ ui/history.py               data a geometrie grafu
       └─ fishao_market/ui/qml/            deklarativní UI
```

QML nikdy nevolá SQLite ani síť přímo. Vidí pouze vlastnosti a sloty objektu
`Market`, který je do QML vložený jako kontextová proměnná `market`. `Market`,
`Catalog`, `History` a `ShopHudService` jsou současně registrované jako QML typy
v modulu `FishaoMarket`, takže je komponenty mohou deklarovat přes
`required property` místo `property var`.

## Moduly

| Modul | Odpovědnost |
|---|---|
| [types.py](../fishao_market/types.py) | Sdílené datové kontrakty: `TypedDict` pro odhad a výjimky, aliasy pro ceny, metadata, JSON a QML mapy. Neobsahuje runtime data ani Qt. |
| [store.py](../fishao_market/store.py) | SQLite schéma, transakce, importy, export/restore záloh, výpočet statistik a sloupců tabulky, cache verzovaných wiki assetů. |
| [sources.py](../fishao_market/sources.py) | Čtení wiki a Trackeru, parsování HTML/JS/CSV, limit velikosti odpovědi, chybové typy. Nikdy nespouští stažené skripty. |
| [estimate.py](../fishao_market/estimate.py) | Vzorec výchozího i vlastního odhadu, vzácnost v kategorii, validace konfigurace, výjimky a načtení přibalených JSON souborů. |
| [timeline.py](../fishao_market/timeline.py) | Vzorkování historie pro vykreslení grafu (`sample_runs`, `nearest`). `Viewport` je testovaná pomocná utilita; aktuální UI zoom nenabízí. |
| [text.py](../fishao_market/text.py) | Společné texty a formátování použitelné i mimo Qt. |
| [ui/app.py](../fishao_market/ui/app.py) | Vytvoření `QGuiApplication`, načtení QML, volba databázových cest, `--check`, volitelný log a preference portálového souborového dialogu jako fallbacku. |
| [ui/kde_dialog.py](../fishao_market/ui/kde_dialog.py) | Čistě stdlib adaptér pro nativní KDE/Dolphin picker (`kdialog`): dostupnost, sestavení příkazu a prostředí, per-theme `XDG_CONFIG_HOME` se sloučeným `kdeglobals` v barvách app tématu (zrcadlí `Theme.qml`). Bez Qt a bez Linux-only importů, takže funguje i na Windows/macOS. |
| [ui/controller.py](../fishao_market/ui/controller.py) | `QObject` `Market`: vlastnosti pro QML, fronty úloh, přepínání jazyka a variant, cooldowny a výběr souboru (`pickFile` přes `kdialog` v `QProcess`, s Qt fallbackem přes signál). |
| [ui/jobs.py](../fishao_market/ui/jobs.py) | Jednotlivé úlohy: start, wiki, Tracker, synchronizace, ruční cena, export/restore, CSV, jazyk, vlastní odhad, výjimky. |
| [ui/catalog.py](../fishao_market/ui/catalog.py) | `QAbstractListModel` s rolemi, filtrováním, řazením a stabilními ID. |
| [ui/history.py](../fishao_market/ui/history.py) | Data pro detail a graf: plná historie, formát data, hover, pásy odhadů. |
| [ui/strings.py](../fishao_market/ui/strings.py) | České a anglické texty UI a formátování cen/procent. |
| [hud/](../fishao_market/hud) | Tenký Python bridge k nativnímu Rust HUDu: lifecycle podprocesu, JSON-lines stav, platformní adaptér globální zkratky. Žádné snímání ani OCR v Pythonu. |
| [hud_rs/](../hud_rs) | Nativní Rust HUD engine: snímání obrazovky, segmentace obchodu, FMD3 matcher v pevném rámečku se sdruženým histogramem, read-only SQLite metriky, JSON-lines daemon a nativní click-through overlay. Snímání se spouští jen po stisku globální zkratky. |
| [server/](../server) | Samostatný C++20 sync server (není součástí klientského buildu): denní stahování cen z wiki/Trackeru, kanonická SQLite historie a HTTPS API `/api/v1/sync` pro desktopové klienty. |
| [scripts/](../scripts) | Ruční údržba přibalených dat (`capture_seed`, `capture_meta`). |

## Souborové dialogy (KDE/Dolphin)

Výběr souboru má dvě úrovně a nikdy neblokuje GUI vlákno:

1. **Nativní KDE picker (primární).** Na KDE/Plasma session s nainstalovaným
   `kdialog` spustí `Market.pickFile` dětský `QProcess` s
   `--getopenfilename`/`--getsavefilename`. Dítě dostane `XDG_CONFIG_HOME`
   na per-theme config dir (`kde_dialog.write_theme_config_dir`), jehož
   `kdeglobals` je uživatelův vlastní soubor se všemi `[Colors:*]` a
   `[General] ColorScheme` přepsanými z aktuálního app tématu
   (`kde_dialog.render_colors` zrcadlí `Theme.qml`); ostatní uživatelský
   config (fonty, widget styl, `breezerc`, `[KFileDialog Settings]`) je
   zachován a sourozenecké soubory jsou symlinkovány na skutečné soubory,
   zatímco `XDG_DATA_HOME` zůstává, takže záložky (`user-places.xbel`)
   fungují dál. `QT_QPA_PLATFORMTHEME` se v dítěti pevně nastaví na `kde`,
   aby `kdialog` použil nativní KDE platform theme místo návratu přes portál.
   `KDE_COLOR_SCHEME_PATH` paletu neovlivňuje: v Plasma 6 je to jen název
   `QCoreApplication` property pro X11 integraci, ne env proměnná pro barvy
   (ověřeno disassembly `KDEPlasmaPlatformTheme6.so` i živě na `kdialog`),
   paleta se staví z `kdeglobals`.
   Zrušení uživatelem (`kdialog` exit 1, prázdný výstup) je tiché; teprve
   chyba startu nebo havárie spouští fallback.
2. **Qt `FileDialog` (fallback).** Když `kdialog` není dostupný nebo selže,
   controller jen emituje `fileDialogFallbackRequested` a QML otevře
   standardní `FileDialog`. Díky `_prefer_portal_file_dialogs` v
   [ui/app.py](../fishao_market/ui/app.py) je to na KDE
   `xdg-desktop-portal-kde` (opět Dolphin styl); explicitní
   `QT_QPA_PLATFORMTHEME` jiného než `kde` se respektuje a headless QPA
   platformy se nemění.

Výsledek z `kdialog` se předává stejným cestám jako z `FileDialogu`
(`fileAction`/`importExceptions` dostávají `QUrl`); obnova zálohy jde přes
signál `restoreChosen` nejprve do potvrzovacího dialogu. Na Windows a
macOS `kde_dialog.is_available()` vrací `False`, takže běží jen Qt fallback
a žádný sdílený kód nepoužívá linuxové cesty ani příkazy.

## Start aplikace

1. [main.py](../main.py) zavolá `fishao_market.ui.app.main`.
2. `_paths()` zjistí datovou složku a připraví cestu k `fishao.sqlite3`.
3. Vytvoří se `Market`, QML engine a okno.
4. `market.start()` pošle do pracovního vlákna `jobs.prepare`.
5. `prepare` publikuje první databázi:
   - použije se přibalený `seed.json` (formát 2),
   - existující databáze se nikdy nepřepíše.
6. `jobs.refresh` načte řádky pro obě varianty, datum poslední wiki/Tracker
   aktualizace, vlastní odhad a metadata.
7. Controller předá data modelům a QML se překreslí.

## Vlákna a úlohy

- `Market` má dva `ThreadPoolExecutor(1)`:
  - **writer** pro zápisy, importy, exporty a síťové aktualizace,
  - **reader** pro načtení detailu ryby, aby pomalý síťový požadavek neblokoval
    otevírání jiné ryby.
- Výsledek úlohy se posílá zpět do GUI vlákna přes Qt signál `_delivered`
  s `QueuedConnection`.
- `_busy` zajišťuje, že v jednu chvíli běží jen jedna zapisující úloha.
- Controller drží 60s cooldowny:
  - wiki aktualizace a synchronizace katalogu sdílejí jeden,
  - Tracker má vlastní.
- Cooldown běží i po chybě a je pouze v paměti; restart ho resetuje.
- Žádné požadavky se neřadí do fronty ani se automaticky neopakují.
- HUD snímání se spouští až globální zkratkou (`RegisterHotKey`, `XGrabKey`,
  nebo Wayland `GlobalShortcuts`). Backend dostává jen aktivaci této zkratky,
  ne ostatní klávesy; na Windows a X11 se při ztrátě fokusu hry snímání pauzne,
  při ukončení hry se zastaví. Wayland nemá portabilní dotaz na aktivní okno,
  takže tam snímání zastaví zkratka nebo ukončení hry.
- HUD je výhradně nativní Rust engine (`fishao-hud-rs --hud-stream
  --native-overlay`), který spouští `fishao_market/hud/service.py` po stisku
  zkratky. Podporuje 7řádkový obchod; detekce, FMD3 rozpoznání ryb, načtení
  min/max/výhodnosti z `fish_hud_metrics` i vykreslení všech 4 stylů běží v
  Rustu. Čísla ze obrazovky se nečtou. Při nezměněném snímku se analýza přeskočí
  pomocí hash gridu.

## Chybový model

- `SourceError` a její podtřídy (`MarketClosed`, `CatalogChanged`,
  `SourceHttpError`) znamenají, že uložená data zůstala nedotčená.
- `jobs.Result` nese seznam zpráv pro UI (`messages`), případně `failed`.
- Controller zobrazí buď stavovou zprávu, nebo chybu; při 403 na wiki přidá
  srozumitelnou zprávu.
- Neplatná záloha se odmítne ještě před zápisem do databáze.
- Při změně katalogu na wiki se cenová aktualizace zastaví a uživatel má
  spustit ruční Synchronizaci.

## Datové hranice

- Veškerý čas se ukládá v UTC a dny ve formátu `YYYY-MM-DD`.
- Nedělní trh je zavřený; „aktuální tržní den“ je v neděli sobota.
- Jeden záznam je unikátní kombinace `(fish_id, day, shiny)`.
- Zdroj ceny je `wiki`, `manual` nebo `tracker`; wiki má při stejném dni
  přednost a same-day update snímek nahradí.
- Zářivá cena se při čtení odvozuje jako `round(3 × běžná cena)`, pokud pro
  daný den chybí přesný záznam. Přesná data mají přednost a derived hodnoty se
  do databáze neukládají. Výchozí i vlastní odhad se pro zářivou variantu
  násobí (výchozí 3×; vlastní odhad používá konfigurovatelný `shiny_factor`).
  Výchozí i vlastní odhad používají mapy `bait_factors` a `location_factors`;
  u návnad je výchozí `{"monster": 2}`, u lokací se chybějící násobek počítá
  z levelu lokace. U ryby s více návnadami nebo lokacemi platí nejnižší násobek,
  chybějící násobek se bere jako `1`. Ziskovost je pozice nabídky v pásmu od
  `min(nejmenší pozorovaná cena, spodní odhad)` do `max(pozorované maximum,
  horní odhad)`.
  `stats_start` omezuje jen Pozorované rozpětí a Typickou cenu; počet záznamů a
  historie v grafu zůstávají celé. Výchozí odhad je ve výchozím stavu skrytý,
  ale výpočty ho nepoužívají.
- Katalog se nikdy nemaže; nové ryby se přidávají s datem `catalog_added`,
  aby zůstaly staré snímky validní.
- Vzácnost v rámci hvězdičkové kategorie je uložená jako `factor` (běžná ryba
  `1`, stokrát vzácnější `0.01`). Ceny a odhady zadané před 1. 12. 2026 se při
  importu ze zdrojů přepočítají na model vzácnosti (`1 / factor`); od 1. 12. 2026
  už trh používá nový model a data se dál nepřepočítávají. Neexistuje
  jednorázová migrace starších databází.
- Výjimky mění jen výpočet. Systémová pravidla jsou data v
  `fish_exceptions.json` s volitelnou serverovou override vrstvou; uživatelská
  výjimka je uložená zvlášť, má přednost a celkové **Obnovit** se vrací
  k systémové hodnotě. Reset jednotlivého pole vrací jeho výchozí hodnotu.
  Stejný verzovaný formát používá import a export uživatelských výjimek.
- Výchozí hodnoty výpočtu a systémové výjimky jdou pro nainstalovanou aplikaci
  aktualizovat ze serveru bez nového buildu; serverové override nikdy
  nepřepisují uživatelský `custom_estimate` ani uživatelské výjimky.

## Kam dál

- [Rozhodnutí](decisions.md)
- [Mapa kódu](code-map.md)
- [Data a zdroje](data-and-sources.md)
- [UI](ui.md)
- [Vývoj](development.md)
