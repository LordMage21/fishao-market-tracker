# Changelog

All notable changes to FISHAO Market are documented in this file.
The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and this project adheres to [Semantic Versioning](https://semver.org/).

## [2.0.0] - 2026-12-29

### English

- **Breaking:** bundled FISHAO fish thumbnails and HUD icon descriptors were
  removed from the repository and release packages. Without an external asset
  pack, fish images use the original neutral placeholder and HUD fish
  recognition is disabled.
- You can select a compatible external asset pack in **Settings → External fish
  assets** or let the app auto-detect `local_data/fish_assets/` when running
  from source. Applying it updates thumbnails and HUD support without restart;
  the public repository ships no third-party artwork.
- Added `NOTICE` and packaged `LICENSE` and `NOTICE` in the Windows installer
  and Linux AppImage. The MIT license applies only to original project code and
  assets; FISHAO game content and user-supplied asset packs are excluded.
- `main.py --check` succeeds without HUD descriptors and prints an informational
  note; the HUD reports a dedicated missing asset-pack message.
- Local helper scripts build an asset pack only into the gitignored
  `local_data/` directory; `make_fish_thumbnails.py` no longer downloads PNGs.

### Czech

- **Breaking:** přibalené miniatury ryb FISHAO a HUD deskriptory byly
  odstraněny z repozitáře i release balíčků. Bez externího asset packu se
  zobrazuje původní neutrální placeholder a HUD rozpoznávání ryb je vypnuté.
- V **Nastavení → Externí assety ryb** lze vybrat kompatibilní externí asset
  pack, případně ho aplikace sama najde v `local_data/fish_assets/` při běhu
  ze zdrojů. Projeví se bez restartu; veřejný repozitář neobsahuje žádný herní
  artwork.
- Přidán `NOTICE` a do Windows instalátoru i Linux AppImage se přibalují
  `LICENSE` a `NOTICE`. MIT licence se vztahuje jen na původní kód a assety
  projektu; herní obsah FISHAO a uživatelské asset packy jsou vyloučeny.
- `main.py --check` projde i bez HUD deskriptorů a vypíše informativní
  poznámku; HUD hlásí vlastní hlášku o chybějícím asset packu.
- Lokální pomocné skripty vytvářejí asset pack jen v ignorovaném
  `local_data/`; `make_fish_thumbnails.py` už nestahuje PNG.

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
