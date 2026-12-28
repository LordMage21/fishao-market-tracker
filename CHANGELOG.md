# Changelog

All notable changes to FISHAO Market are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and this project adheres to [Semantic Versioning](https://semver.org/).

## [1.1.0] - 2026-12-28

### English

- Pricing defaults, bait and location multipliers and system exceptions are
  synced from the central server, so game changes arrive without a new app
  release; user overrides still take precedence.
- Manual in-game prices are now added from the open fish detail
  (**Add in-game price**, bottom right) instead of the Data & backups menu,
  always targeting the exact fish and variant shown there. The day is picked
  from a calendar (preset to the current market day, Sundays blocked).
- Own manual prices can be removed again via **Delete own price** in the
  fish detail; wiki and Tracker prices cannot be deleted or replaced
  manually, while re-adding a day with your own earlier entry replaces it
  automatically.
- The price history chart keeps its scroll position after adding or deleting
  a price for the same fish.

### Czech

- Výchozí hodnoty výpočtu cen, násobky návnad a lokací a systémové výjimky se
  synchronizují z centrálního serveru, takže herní změny dorazí bez nového
  vydání aplikace; uživatelské úpravy mají dál přednost.
- Ceny ze hry se nově přidávají z otevřeného detailu ryby (**Přidat cenu ze
  hry** vpravo dole) místo nabídky Data a zálohy, vždy pro přesně tu rybu
  a variantu, která je v detailu zobrazená. Den se vybírá z kalendáře
  (předvyplněný aktuálním tržním dnem, neděle zablokované).
- Vlastní ruční ceny lze v detailu ryby opět odstranit tlačítkem **Smazat
  vlastní cenu**; ceny z wiki a Trackeru smazat ani ručně přepsat nelze,
  zatímco opakované zadání dne s vlastním dřívějším záznamem ho přepíše
  automaticky.
- Graf historie cen si po přidání nebo smazání ceny téže ryby drží scroll
  pozici.

## [1.0.0] - 2026-12-27

### English

- First public release of FISHAO Market for Windows and Linux.
- Offline catalog of all 615 fish with bundled thumbnails, rarity, baits, locations and sizes.
- Daily price history, observed range, typical price and profitability with configurable estimates and exceptions.
- Native Rust in-game HUD overlay (Ctrl+Alt+H) using FMD3 icon matching and local SQLite metrics; no screen price OCR.
- Central C++20 sync server with incremental updates, plus JSON backup export/import and standalone exception sharing.
- Windows installer and self-contained Linux AppImage.

### Czech

- První veřejné vydání FISHAO Market pro Windows a Linux.
- Offline katalog všech 615 ryb s přibalenými miniaturami, vzácností, návnadami, lokacemi a velikostmi.
- Denní historie cen, pozorované rozpětí, typická cena a ziskovost s nastavitelným odhadem a výjimkami.
- Nativní Rust HUD overlay (Ctrl+Alt+H) s FMD3 párováním ikon a místními SQLite metrikami; žádné OCR ceny z obrazovky.
- Centrální C++20 sync server s inkrementálními aktualizacemi, JSON zálohy a sdílení výjimek.
- Windows instalátor a samostatný Linux AppImage.
