# Vývoj

Příkazy, testy, build a release. Pravidla pro přispívání jsou v
[přispívání](contributing.md), rozhodnutí projektu v [rozhodnutích](decisions.md)
a orientace v kódu v [mapě kódu](code-map.md).

## Požadavky

- Python **3.11+**
- Závislosti z [requirements.txt](../requirements.txt); zdrojem pravdy jsou
  přesné verze tam, ne v dokumentaci.
- PySide6, Pillow, numpy, mss a OCR závislosti pro HUD.
- Na Linuxu (Wayland) navíc `gst-launch-1.0` s pluginy `pipewiresrc` a `pnmenc`
  a portál `org.freedesktop.portal.GlobalShortcuts` pro globální zkratku.
- Pro build PyInstaller (instaluje ho build skript).
- Windows nebo Linux; UI testy umí běžet headless.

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

| Testy | Co pokrývají |
|---|---|
| [test_market.py](../tests/test_market.py) | Store, zdroje, parsery, zálohy a výpočty. |
| [test_estimate.py](../tests/test_estimate.py) | Vzorec, metadata, výjimky. |
| [test_timeline.py](../tests/test_timeline.py) | Vzorkování grafu. |
| [test_shop.py](../tests/test_shop.py) | Detekce obchodu, OCR/párování, layout HUDu, renderer, stavový automat zkratky a mockované platformní adaptéry. |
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
hledání, detail, graf a zavření detailu:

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

Skript vytvoří `.venv`, nainstaluje závislosti a PyInstaller a sestaví
`dist\windows\FishaoMarket\`. Výsledkem je přenosná složka, ne jeden soubor.
Společný [scripts/FishaoMarket.spec](../scripts/FishaoMarket.spec) sbírá Qt
podle importovaných modulů. Na Windows vynechává video plugin FFmpeg: OCR
pracuje s jednotlivými RGB snímky. Zabalený `--check` ověřuje načtení QML i
přečtení ceny z testovacího obrázku.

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
[data a zdroje](data-and-sources.md)). Pro testování je lepší používat dočasnou
databázi v testech nebo vlastní `TemporaryDirectory`; pracovní `fishao.sqlite3`
do Gitu necommituj. Dlouhodobé datované zálohy patří do adresáře `data/`.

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

Kód: [ui/app.py](../fishao_market/ui/app.py) (`_StartupLog`, `_diagnose`).

## Údržba přibalených dat

```powershell
py -3 -m scripts.capture_seed
py -3 -m scripts.capture_meta
```

- `capture_seed` stáhne aktuální katalog, odhady a wiki snímek a přepíše
  `fishao_market/seed.json`. Vyžaduje otevřený trh.
- `capture_meta` obnoví `fishao_market/fish_meta.json`, `fish_factors.json` a
  `fish_baits.json` z wiki assetů.

Tyto skripty jsou určené pro maintainery. Uživatelské databáze nemění. Po
spuštění zkontroluj diff a spusť testy.

## Release checklist

1. `py -3 -m unittest discover -s tests` na cílové platformě.
2. `py -3 main.py --check`.
3. Aktualizuj README nebo dokumentaci, pokud se změnilo chování nebo rozhodnutí.
4. Build jen pro cílovou platformu:
   - Windows: `.\build.cmd` a `FishaoMarket.exe --check`,
   - Linux: `sh build.sh` a `FishaoMarket --check`.
5. Commitni pouze zdroje, testy a dokumentaci; ne `build/`, `dist/`, databáze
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
