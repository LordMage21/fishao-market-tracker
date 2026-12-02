# Vývoj

## Požadavky

- Python **3.11+**
- PySide6 a závislosti pro herní HUD (`requirements.txt`: `PySide6-Essentials==6.11.3`,
  `Pillow==13.0.0`, `numpy==2.5.5` (na Pythonu 3.11 `2.3.5`), `mss==10.2.0`, `rapidocr-onnxruntime==1.2.3`,
  `onnxruntime==1.32.0`, `opencv-python==5.1.0.95`, `pyclipper==1.4.0`,
  `shapely==2.2.0`; na Linuxu navíc `jeepney==0.9.0` a `python-xlib==0.33`)
- Na Linuxu (Wayland) pro živé snímání herního HUDu navíc `gst-launch-1.0` s pluginy
  `pipewiresrc` a `pnmenc` (GStreamer `good` + `pipewire`) a portál
  `org.freedesktop.portal.GlobalShortcuts` pro globální zkratku
- Pro build: PyInstaller **6.21.0** (instaluje ho build skript)
- Windows nebo Linux; UI testy umí běžet headless

## Nastavení prostředí

### Windows

```powershell
py -3 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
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
.venv/bin/python -m pip install -r requirements.txt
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

- `tests/test_market.py` pokrývá store, zdroje, parsery, zálohy a výpočty.
- `tests/test_estimate.py` pokrývá vzorec a metadata.
- `tests/test_timeline.py` pokrývá vzorkování grafu.
- `tests/test_shop.py` pokrývá detekci obchodu, OCR/párování (včetně jednociferných cen), rozvržení HUDu, renderer, stavový automat zkratky a mockované Windows/Linux adaptéry.
- `tests/test_ui.py` používá Qt Quick v režimu `offscreen`; pokud PySide6 není
  dostupné, testy se přeskočí.

Testy nikdy nesmí volat skutečné weby. Síť se mockuje přes
`patch("fishao_market.sources._get", ...)` nebo přes patch konkrétní `fetch_*`
funkce.

## Kontrola aplikace

`--check` spustí aplikaci bez displeje, načte přibalená data, ověří katalog,
hledání, detail, graf a zavření detailu:

```powershell
py -3 main.py --check
```

Stejná kontrola existuje i v zabalené aplikaci:

```powershell
dist\windows\FishaoMarket\FishaoMarket.exe --check
```

## Build

### Windows

```powershell
.\build.cmd
```

Skript vytvoří `.venv`, nainstaluje závislosti a PyInstaller a sestaví
`dist\windows\FishaoMarket\`. Výsledkem je přenosná složka, ne jeden soubor.
Společný `scripts/FishaoMarket.spec` sbírá Qt podle importovaných modulů. Na Windows
vynechává video plugin FFmpeg: OCR pracuje s jednotlivými RGB snímky. Zabalený
`--check` ověřuje načtení QML i přečtení ceny z testovacího obrázku.
Build záměrně nesbírá celé balíčky `onnxruntime` a `shapely` (jen hooky a
potřebné moduly) a vylučuje jejich testovací/nástrojové části, aby se výsledek
zbytečně nezvětšoval.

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
[data a zdroje](data-and-sources.md)). Pro testování je lepší používat
dočasnou databázi v testech nebo vlastní `TemporaryDirectory`; pracovní
`fishao.sqlite3` do Gitu necommituj. Dlouhodobé datované zálohy patří do
adresáře `data/`.

Při startu se použije:

- existující `fishao.sqlite3`, pokud je,
- jinak starší `quick.sqlite3`, pokud je,
- jinak přibalený `seed.json`.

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

## Údržba přibalených dat

```powershell
py -3 -m scripts.capture_seed
py -3 -m scripts.capture_meta
```

- `capture_seed` stáhne aktuální katalog, odhady a wiki snímek a přepíše
  `fishao_market/seed.json`. Vyžaduje otevřený trh.
- `capture_meta` obnoví `fishao_market/fish_meta.json`, `fish_factors.json` a `fish_baits.json` z wiki assetů.

Tyto skripty jsou určené pro maintainery. Uživatelské databáze nemění. Po
spuštění zkontroluj diff a spusť testy.

## Release checklist

1. `py -3 -m unittest discover -s tests` na Windows.
2. Stejné testy na Linuxu/WSL.
3. `py -3 main.py --check`.
4. Aktualizuj README nebo dokumentaci, pokud se změnilo chování.
5. `.\build.cmd` a `sh build.sh`.
6. `FishaoMarket.exe --check` a linuxový `FishaoMarket --check`.
7. Commitni pouze zdroje, testy a dokumentaci; ne `build/`, `dist/`, databáze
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

- [Architektura](architecture.md)
- [Data a zdroje](data-and-sources.md)
- [UI](ui.md)
- [Přispívání](contributing.md)
