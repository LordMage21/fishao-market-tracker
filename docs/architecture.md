# Architektura

## Cíle

Aplikace je navržená jako **offline-first** desktopový přehled:

- při startu nepotřebuje internet a nic automaticky nestahuje,
- veřejné zdroje čte jen po výslovné akci uživatele,
- uložená data nikdy nezničí kvůli chybě sítě nebo změně formátu na webu,
- všechna historie je lokální a přenositelná přes JSON zálohu,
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
`Market`, který je do QML vložený jako kontextová proměnná `market`.

## Moduly

| Modul | Odpovědnost |
|---|---|
| `fishao_market/store.py` | SQLite schéma, transakce, importy, export/restore záloh, výpočet statistik a sloupců tabulky, cache verzovaných wiki assetů. |
| `fishao_market/sources.py` | Čtení wiki a Trackeru, parsování HTML/JS/CSV, limit velikosti odpovědi, chybové typy. Nikdy nespouští stažené skripty. |
| `fishao_market/estimate.py` | Vzorec vlastního odhadu, vzácnost v kategorii, validace konfigurace a načtení `fish_meta.json` / `fish_factors.json` / `fish_baits.json`. |
| `fishao_market/timeline.py` | Vzorkování historie pro vykreslení grafu (`sample_runs`, `nearest`). `Viewport` je testovaná pomocná utilita; aktuální UI zoom nenabízí, historii posouvá vodorovně. |
| `fishao_market/text.py` | Společné texty a formátování použitelné i mimo Qt. |
| `fishao_market/ui/app.py` | Vytvoření `QGuiApplication`, načtení QML, volba databázových cest, `--check`, volitelný log. |
| `fishao_market/ui/controller.py` | `QObject` `Market`: vlastnosti pro QML, fronty úloh, přepínání jazyka a variant, 60s cooldowny. |
| `fishao_market/ui/jobs.py` | Jednotlivé úlohy: start, wiki, Tracker, synchronizace, ruční cena, export/restore, CSV, jazyk, vlastní odhad. |
| `fishao_market/ui/catalog.py` | `QAbstractListModel` s rolemi, filtrováním, řazením a stabilními ID. |
| `fishao_market/ui/history.py` | Data pro detail a graf: plná historie, formát data, hover, pásy odhadů. |
| `fishao_market/ui/strings.py` | České a anglické texty UI a formátování cen/procent. |
| `fishao_market/shop/` | Pasivní detekce herního obchodu (Fáze 0/1/2), offline OCR (`rapidocr-onnxruntime`), výpočet hodnot, geometrie a renderer HUDu + tenké OS adaptéry (`platform/windows.py`, `platform/linux.py`, `platform/wayland_overlay.py`, `platform/hotkey.py`). Snímání se spouští jen po stisku globální zkratky. |
| `scripts/` | Ruční údržba přibalených dat (`capture_seed`, `capture_meta`). |

## Start aplikace

1. `main.py` zavolá `fishao_market.ui.app.main`.
2. `_paths()` zjistí datovou složku a připraví cestu k `fishao.sqlite3`.
   Pokud existuje starší `quick.sqlite3`, jednorázově ji převezme přes SQLite
   backup API a původní soubor ponechá.
3. Vytvoří se `Market`, QML engine a okno.
4. `market.start()` pošle do pracovního vlákna `jobs.prepare`.
5. `prepare` publikuje první databázi:
   - pokud existuje databáze z původní Tk verze (`market.sqlite3`), použije se
     jako zdroj,
   - jinak se použije přibalený `seed.json`,
   - existující databáze se nikdy nepřepíše.
6. `jobs.refresh` načte řádky pro obě varianty, datum poslední wiki/Tracker
   aktualizace, vlastní odhad a metadata.
7. Controller předá data modelům a QML se překreslí.

## Vlákna a úlohy

- `Market` má dva `ThreadPoolExecutor(1)`:
  - **writer** pro zápisy, importy, exporty a síťové aktualizace,
  - **reader** pro načtení detailu ryby, aby pomalý síťový požadavek neblokoval
    otevírání jiné ryby.
- Výsledek úlohy se posílá zpět do GUI vlákna přes Qt signál
  `_delivered` s `QueuedConnection`.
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
- HUD podporuje nový 7řádkový obchod; starý 3řádkový vzhled se záměrně
  nepodporuje. Detekce běží na 10 Hz a při nezměněném titulku a levých 62 %
  seznamu přeskočí segmentaci i OCR. Změna pozadí/hoveru ani celkové ceny
  vpravo se nepočítá, změna jména nebo jednotkové ceny ano.
- Při částečném OCR zůstávají prázdné sloty řádků, aby HUD zůstal zarovnaný
  1:1 s herním seznamem.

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
- Jeden záznam je unikátní kombinací `(fish_id, day, shiny)`.
- Zdroj ceny je `wiki`, `manual` nebo `tracker`; wiki má při stejném dni
  přednost a same-day update snímek nahradí.
- Zářivá cena se při čtení odvozuje jako `round(3 × běžná cena)`, pokud pro
  daný den chybí přesný záznam. Přesná data mají přednost a derived hodnoty se
  do databáze neukládají. Výchozí i vlastní odhad se pro zářivou variantu
  násobí (`shiny_factor`, výchozí 3). Výchozí odhad navíc násobí ryby
  s Monster Baitem (`monster_factor`, výchozí 2).
- Katalog se nikdy nemaže; nové ryby se přidávají se datem `catalog_added`,
  aby zůstaly staré snímky validní.
- Vzácnost v rámci hvězdičkové kategorie je uložená jako `factor` (běžná ryba
  `1`, stokrát vzácnější `0.01`). Ceny a odhady do 30. 11. 2026 se při prvním
  otevření starší databáze jednorázově vynásobí `1 / factor`; od 1. 12. 2026
  už trh používá nový model a data se dál nepřepočítávají.

## Kde co měnit

- **Nový zdroj nebo parser:** `sources.py` + testy v `tests/test_market.py`.
- **Nová datová operace nebo sloupec:** `store.py`, `ui/catalog.py`,
  `ui/jobs.py` a odpovídající testy.
- **Nová obrazovka nebo ovládací prvek:** `ui/qml/`, případně vlastnosti
  v `ui/controller.py`.
- **Texty a překlady:** `ui/strings.py` a `text.py`.
- **Build a cesty:** `ui/app.py`, `build.cmd`, `build.sh`.

Konkrétní pravidla pro změny jsou v [přispívání](contributing.md).
