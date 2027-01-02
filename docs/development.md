# Vývoj

Příkazy, testy, build a release. Pravidla pro přispívání jsou v
[přispívání](contributing.md), rozhodnutí projektu v [rozhodnutích](decisions.md)
a orientace v kódu v [mapě kódu](code-map.md).

## Požadavky

- Python **3.11+**
- Závislosti z [requirements.txt](../requirements.txt); zdrojem pravdy jsou
  přesné verze tam, ne v dokumentaci.
- Rust toolchain (`cargo`) pro nativní HUD engine `hud_rs/`.
- Na Linuxu (Wayland) portál `org.freedesktop.portal.GlobalShortcuts` pro
  globální zkratku a vývojové balíčky `pkg-config`, `libpipewire-0.3-dev`,
  `libclang-dev` pro build Rust HUDu.
- Pro build PyInstaller (instaluje ho build skript) a pro testy/skripty
  `requirements-dev.txt` (Pillow).
- Windows nebo Linux; UI testy umí běžet headless.

## Nastavení prostředí

### Windows

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
cargo build --release --manifest-path hud_rs\Cargo.toml
```

Spuštění:

```powershell
.\run.cmd
# nebo
.\.venv\Scripts\python.exe main.py
```

### Linux

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-dev.txt
cargo build --release --manifest-path hud_rs/Cargo.toml
```

Spuštění:

```sh
sh run.sh
# nebo
.venv/bin/python main.py
```

## Testy

```powershell
py -3 -m unittest discover -s tests
py -3 -m unittest discover -s tests -v
```

Na Linuxu obdobně:

```sh
python3 -m unittest discover -s tests
```

| Testy | Co pokrývají |
|---|---|
| [test_market.py](../tests/test_market.py) | Store, zdroje, parsery, zálohy a výpočty. |
| [test_estimate.py](../tests/test_estimate.py) | Vzorec, metadata, výjimky. |
| [test_timeline.py](../tests/test_timeline.py) | Vzorkování grafu. |
| [test_capture.py](../tests/test_capture.py) | Screenshot helper pro PR (prostředí a výběr scén). |
| [test_fish_icon_descriptors.py](../tests/test_fish_icon_descriptors.py) | Generování deskriptorů ikon ryb (`scripts/capture_fish_icons.py`). |
| [test_fish_thumbnails.py](../tests/test_fish_thumbnails.py) | Generování WebP miniatur a lokálního asset packu; veřejný balík bez herních assetů. |
| [test_assets.py](../tests/test_assets.py) | Hledání externího asset packu, nastavení cesty a validace zálohy. |
| [test_kde_dialog.py](../tests/test_kde_dialog.py) | KDE souborový dialog (bez PySide6). |
| [test_rust_bridge.py](../tests/test_rust_bridge.py) | Rust HUD bridge, lifecycle subprocessu, hotkey chyby a reset výběru obrazovky. |
| [test_ui.py](../tests/test_ui.py) | Qt Quick v režimu `offscreen`; bez PySide6 se přeskočí. |
| [test_typing.py](../tests/test_typing.py) | Anotace všech Python souborů, `Any`, modulové/class proměnné a QML `Qt boundary:` výjimky. |

Testy nikdy nesmí volat skutečné weby. Síť se mockuje přes
`patch("fishao_market.sources._get", ...)` nebo přes patch konkrétní `fetch_*`
funkce.

## Typová kontrola

Produkční kód se kontroluje přes `mypy`; konfigurace je v
[pyproject.toml](../pyproject.toml). Testy a skripty hlídá
[test_typing.py](../tests/test_typing.py), protože plný `mypy` na PySide6
testovacích dvojnících produkuje mnoho falešných poplachů.

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m mypy
.\.venv\Scripts\python.exe -m unittest tests.test_typing
```

Na Linuxu:

```sh
.venv/bin/python -m pip install -r requirements-dev.txt
.venv/bin/python -m mypy
.venv/bin/python -m unittest tests.test_typing
```

Stejné kontroly běží v GitHub Actions
([tests.yml](../.github/workflows/tests.yml)) na Windows i Linuxu: krok
`mypy` a celá testovací sada včetně `tests.test_typing`.

Pravidla pro QML: `property var` je povolen jen pro `QVariantMap`,
JavaScriptový objekt, polymorfní `QObject` nebo `modelData` delegáta. Každý
takový řádek musí mít na stejném nebo předchozím řádku komentář
`// Qt boundary: <důvod>`. `test_typing.py` to ověřuje společně s anotacemi
všech funkcí a modulových proměnných.

## Systémové výjimky

Systémová pravidla výpočtu jsou data v
[fishao_market/fish_exceptions.json](../fishao_market/fish_exceptions.json).
Soubor používá stejný verzovaný formát jako export uživatelských výjimek
(`format`, `kind`, `exceptions`). Novou výjimku přidávej sem; validuj ji před
buildem:

```powershell
py -3 -m scripts.validate_exceptions fishao_market/fish_exceptions.json
```

Skript ověří formát, ID ryb i jednotlivá pole. Stejný soubor lze importovat
v aplikaci jako uživatelské výjimky, takže se dá použít i pro ruční testování
nebo distribuci uživatelům bez nové verze.

## Kontrola aplikace

`--check` spustí aplikaci bez displeje, načte přibalená data, ověří katalog,
hledání, detail, graf, zavření detailu a přítomnost nativní Rust HUD binárky i
deskriptorů:

```powershell
py -3 main.py --check
```

Stejná kontrola existuje i v zabalené aplikaci:

```powershell
dist\windows\FishaoMarket\FishaoMarket.exe --check
```

Kód: [ui/app.py](../fishao_market/ui/app.py) (`_check`).

## Build

Build se dělá vždy jen pro platformu, na které aplikaci používáš nebo vydáváš.
Není nutné sestavovat Windows i Linux současně; linuxový build slouží linuxovým
uživatelům.

### Windows

```powershell
.\build.cmd
```

Skript nejdřív sestaví `fishao-hud-rs.exe` přes `cargo build --release`, pak
vytvoří `.venv`, nainstaluje závislosti a PyInstaller a sestaví
`dist\windows\FishaoMarket\`. Výsledkem je přenosná složka, ne jeden soubor.
Společný [scripts/FishaoMarket.spec](../scripts/FishaoMarket.spec) sbírá Qt
podle importovaných modulů a binárku `fishao-hud-rs.exe`; bez ní build skončí
chybou. Zabalený `--check` ověřuje načtení QML, přítomnost HUD binárky a
deskriptorů.

Python runtime už neobsahuje OpenCV, ONNX Runtime ani RapidOCR; nativní HUD je
jediný engine a jeho binárka má jen ~2,5 MiB.

### Linux

```sh
sh build.sh
```

Používá `.venv-linux`, nebo virtuální prostředí z `FISHAO_BUILD_VENV`:

```sh
FISHAO_BUILD_VENV=/cesta/k/venv sh build.sh
```

Výsledek je `dist/linux/FishaoMarket/` pro danou architekturu a distribuci.
Build pod WSL je praktický, ale výsledná binárka je vázaná na linuxové
knihovny.

### Čistý build

PyInstaller umí znovu použít starou analýzu. Pokud se změna v balíčku neprojeví,
smaž `build/windows/FishaoMarket` nebo `build/linux/FishaoMarket` a spusť build
znovu. `dist/` a `build/` jsou v `.gitignore`.

## Data při vývoji

Aplikace používá skutečnou datovou složku podle platformy (viz
[data a zdroje](data-and-sources.md)). Pro testování je lepší používat dočasnou
databázi v testech nebo vlastní `TemporaryDirectory`; pracovní `fishao.sqlite3`
do Gitu necommituj. Dlouhodobé datované zálohy patří do adresáře `data/`.

Při startu se použije existující `fishao.sqlite3`, jinak přibalený
`seed.json` (formát 2, catalog-only). Starší databázové soubory se nepřebírají.

## Logování a diagnostika

Problémy při startu lze zapsat do souboru:

```powershell
$env:FISHAO_LOG = "$PWD\startup.log"
.\run.cmd
```

Log obsahuje kroky startu, Qt zprávy, výjimky a stav oken. Neobsahuje ceny ani
uživatelská data nad rámec názvů oken.

QML chyby se vypisují na `stderr`; při pádu se vyplatí zkontrolovat i
`QT_QUICK_CONTROLS_STYLE` a dostupnost Qt pluginů.

Kód: [ui/app.py](../fishao_market/ui/app.py) (`_StartupLog`, `_diagnose`).

## Screenshoty do PR

Screenshoty k UI změnám patří do **popisu pull requestu**, ne jako nový komentář
a už vůbec ne jako PNG commitnuté do repozitáře. Repozitář je soukromý, takže
odkazy na `raw.githubusercontent.com` se reviewerům bez přístupu nezobrazí
a binární soubory by se hromadily v historii Gitu. Obrázky se proto nahrávají do
secret Gistu a do PR se vloží raw odkaz.

### Automatické snímky

Skript vykreslí UI headless a uloží PNG mimo repozitář:

```powershell
py -3 scripts\capture_screenshots.py --out "$env:TEMP\fishao-shots"
```

```sh
python3 scripts/capture_screenshots.py --out /tmp/fishao-shots
```

- Pro plné grafy a ceny přidej `--db` s kopií své `fishao.sqlite3` (originál
  zůstane nedotčený) nebo `--backup` s aktuální zálohou, kterou aplikace umí
  načíst.
- `--scene catalog|detail|exceptions` vybere scény (lze opakovat), `--fish`,
  `--width` a `--height` doladí obsah a velikost okna.
- Na Windows skript sám nastaví `QT_QPA_FONTDIR` na systémovou složku fontů,
  protože offscreen platforma tam jinak nemá žádné fonty a text se vykreslí
  jako čtverečky. Na Linuxu fonty dodá fontconfig. Pokud Qt fonty nevidí,
  skript skončí s jasnou chybou místo rozbitého obrázku.

### Živé snímky okna na Linuxu

Pro okenní rám, nativní dialogy nebo overlay spusť aplikaci v běžící grafické
session a vyfoť aktivní okno:

- KDE Plasma (Wayland): `spectacle -b -n -a -o /tmp/shot.png`
- X11: `maim -i $(xdotool getactivewindow) /tmp/shot.png` (případně `scrot -u`)

### Nahrání do Gistu a vložení do PR

```sh
printf "PR screenshots\n" > /tmp/shots.md
GIST_URL=$(gh gist create /tmp/shots.md --desc "FISHAO Market PR screenshots")
GIST_ID=$(basename "$GIST_URL")
gh gist clone "$GIST_ID" /tmp/pr-gist
cp /tmp/fishao-shots/*.png /tmp/pr-gist/
cd /tmp/pr-gist
git add *.png && git commit -m "Add PR screenshots" && git push
git rev-parse HEAD
```

Na Windows fungují stejné příkazy v Git Bash; v PowerShellu jen nahraď
`$(...)` za `$GistUrl = gh gist create ...` a `$GistId = Split-Path $GistUrl -Leaf`.
Do popisu PR pak vlož stabilní raw odkaz s commitem:

```markdown
![Detail ryby](https://gist.githubusercontent.com/<nick>/<GIST_ID>/raw/<COMMIT>/detail-17.png)
```

Gist je „secret“ jen v tom smyslu, že nejde veřejně vyhledat; kdo má odkaz,
obrázek uvidí – přesně to reviewer potřebuje.

## Údržba přibalených dat a lokálního asset packu

```powershell
py -3 -m scripts.capture_seed
py -3 -m scripts.capture_meta
py -3 scripts/build_asset_pack.py
```

- `build_asset_pack` vytvoří lokální externí pack v `assets/`
  (`assets/fish_assets/` s WebP miniaturami a `fish_icon_descriptors.bin`,
  `assets/map_assets/` pro volitelné mapy zón typu `palm_island.webp` a
  `assets/manifest.json`). Přepínače `--icons`, `--palm-map` a `--maps`
  umožňují vygenerovat jen ikony, jen mapy, nebo obojí najednou. Do veřejného
  repozitáře se nic z toho necommituje (`assets/` je v `.gitignore`).
- `capture_seed` stáhne aktuální katalog a přepíše `fishao_market/seed.json`.
  Seed je záměrně jen katalog — bez historie cen i odhadů.
- `capture_meta` obnoví `fishao_market/fish_meta.json`, `fish_factors.json`,
  `fish_baits.json`, `fish_sizes.json`, `locations.json` a `fish_locations.json`
  z wiki assetů.

Tyto skripty jsou určené pro maintainery. Uživatelské databáze nemění. Po
spuštění zkontroluj diff a spusť testy. Veřejný repozitář nesmí obsahovat herní
artwork ani FMD3 deskriptory — hlídají to `tests/test_fish_thumbnails.py`,
`tests/test_fish_icon_descriptors.py`, `tests/test_assets.py` a kontrola v
`scripts/FishaoMarket.spec`.

## Verzování a release

Projekt používá **SemVer** `MAJOR.MINOR.PATCH` a tagy `vX.Y.Z`. Zdroj pravdy je
`__version__` v [fishao_market/__init__.py](../fishao_market/__init__.py); stejnou
verzi musí mít `hud_rs/Cargo.toml` a sekce v [CHANGELOG.md](../CHANGELOG.md)
(hlídá `tests/test_version.py`).

- **MAJOR:** nekompatibilní změna `FORMAT` zálohy nebo synchronizačního API.
- **MINOR:** nová zpětně kompatibilní funkce.
- **PATCH:** oprava chyby.

Postup vydání:

1. Zvedni verzi v `fishao_market/__init__.py`, `hud_rs/Cargo.toml` a doplň
   `CHANGELOG.md` (sekce `## [X.Y.Z] - YYYY-MM-DD`, podsekce `### English` a
   `### Czech`). Ověř `python -m unittest tests.test_version`.
2. Otestuj a sestav lokálně (`build.cmd` / `build.sh`) nebo počkej na zelené CI.
3. Vytvoř a pushni tag `vX.Y.Z` (anotovaný). Workflow
   [release.yml](../.github/workflows/release.yml) ověří verzi, sestaví Windows
   instalátor (`scripts/FishaoMarket.iss`) a Linux AppImage
   (`scripts/make_appimage.sh`), spočítá SHA-256, vygeneruje `latest.json` a
   vytvoří **draft** GitHub Release.
4. Zkontroluj assety a draft publikuj. Soubor `latest.json` z releasu zkopíruj na
   web `fishao.kvalitak.me` do `downloads/latest.json`.

## Release checklist

1. `py -3 -m unittest discover -s tests` na cílové platformě (včetně `tests/test_license.py`).
2. `py -3 main.py --check` a `cargo test --locked` v `hud_rs/`.
3. Aktualizuj README nebo dokumentaci, pokud se změnilo chování nebo rozhodnutí.
4. Build jen pro cílovou platformu:
   - Windows: `.\build.cmd` a `FishaoMarket.exe --check`,
   - Linux: `sh build.sh` a `FishaoMarket --check`.
   Build ověřuje, že balík obsahuje spustitelnou binárku `fishao-hud-rs`.
5. Ověř, že Windows instalátor i Linux AppImage obsahují `LICENSE` a `NOTICE`.
6. Commitni pouze zdroje, testy a dokumentaci; ne `build/`, `dist/`, databáze
   ani logy.

## Časté problémy

| Problém | Řešení |
|---|---|
| `ModuleNotFoundError: PySide6` | Nainstaluj `requirements.txt` do správného venv. |
| UI testy se přeskočí | PySide6 není dostupné nebo chybí Qt knihovny. |
| Aplikace nejde spustit z buildu | Spouštěj celou složku `FishaoMarket`, ne jen EXE bez `_internal`. |
| Wiki vrací 403 | Cloudflare změnil pravidla; zkontroluj hlavičky v `sources.py`. |
| Stará verze se neaktualizovala | Zavři běžící aplikaci a smaž build cache. |
| Linux binárka nefunguje jinde | Build je vázaný na distribuci; použij spuštění ze zdrojů. |
| Zaseknutá databáze | Ukonči aplikaci; SQLite používá WAL. Zálohu dělej z aplikace. |

## Kam dál

- [Rozhodnutí](decisions.md)
- [Mapa kódu](code-map.md)
- [Architektura](architecture.md)
- [Data a zdroje](data-and-sources.md)
- [UI](ui.md)
- [Přispívání](contributing.md)
