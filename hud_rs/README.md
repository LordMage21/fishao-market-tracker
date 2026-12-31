# FISHAO Market — nativní Rust HUD (`hud_rs`)

Jediný herní HUD engine aplikace FISHAO Market. Je napsaný v **Rustu** bez
OpenCV, Pythonu, Qt nebo GStreameru. Python aplikace spouští binárku
`fishao-hud-rs --hud-stream --native-overlay` a jen jí předává živé nastavení
přes `stdin`; globální zkratka `Ctrl+Alt+H` je registrovaná platformním
adaptérem v `fishao_market/hud/hotkey.py`.

## Co obsahuje

- **Snímání obrazovky (`src/capture/`):**
  - výchozí režim `auto` preferuje okno hry FISHAO (`window`) a při
    nedostupnosti přepne na celý monitor (`monitor`),
  - Linux Wayland: `ashpd` XDG ScreenCast portal + `pipewire` stream,
  - Linux X11: `x11rb` + MIT-SHM + RandR + EWMH hledání okna
    (`FISHAO_HUD_LINUX_BACKEND=wayland|x11`),
  - Windows: WGC + D3D11 pro okno (bez žlutého rámečku na Win11 22H2+, fallback
    `PrintWindow`/GDI), DXGI Desktop Duplication pro monitor (fallback `BitBlt`),
  - offline `FileReplayBackend` pro PPM/PNG (testy a `--replay`).
- **Segmentace obchodu (`src/shop/segment.rs`):** kotví obchod na červeno-bílé
  markýze, zvládá 1–7 řádků i prázdný/dřevěný prostor pod filtrovaným seznamem.
- **Rozpoznávání ryb (`src/shop/recognizer.rs`, `icon_matcher.rs`,
  `name_matcher.rs`):** v každé relaci běží výhradně **jeden** režim:
  - `names` (výchozí bez deskriptorů): čistě Rustový `NameMatcher` čte žluté
    názvy ryb z pevného rámečku `NAME_FRAME_*` a páruje je proti CZ + EN
    katalogu v `fishao.sqlite3` přes přibalený SIL OFL font `Carlito-Bold.ttf`
    (bit-packované `u32` bitmapy, prefixová odolnost proti překryvu
    `InlinePills` v Monitor módu),
  - `icons` (s externím `fish_icon_descriptors.bin`): čistě Rustový `FMD3`
    matcher nad pevným 32×12 rámečkem (silueta, vážený Lab, sdružený a*×b*
    histogram).
- **SQLite metriky (`src/shop/db.rs`):** read-only čtečka `fishao.sqlite3`
  (`fish_hud_metrics`) s hot-reloadem přes `PRAGMA data_version`. HUD bere
  min, max a výhodnost přímo z těchto předpočítaných metrik; čísla ze obrazovky
  nečte.
- **JSON-lines daemon + nativní overlay (`src/shop/stream.rs`,
  `src/overlay/`):** všechny 4 styly se skládají z jedné řádkové kostičky a kreslí
  do stabilního 7-slotového canvasu v backendu Wayland `zwlr_layer_shell_v1`,
  X11 (`x11rb` ARGB) nebo Win32 (`WS_EX_LAYERED | WS_EX_TRANSPARENT`,
  `UpdateLayeredWindow`, `WDA_EXCLUDEFROMCAPTURE`). Bez animací při změně počtu
  řádků.

## Sestavení a testy

### Windows

```powershell
cd hud_rs
cargo test --locked
cargo build --release
```

Stačí Rustup (výchozí MSVC toolchain); žádné C++ SDK ani OpenCV.

### Linux (Arch / Fedora / Ubuntu)

Vývojové balíčky (Debian/Ubuntu): `pkg-config`, `libpipewire-0.3-dev`,
`libclang-dev`.

```sh
cd hud_rs
cargo test --locked
cargo clippy --all-targets -- -D warnings
cargo fmt --check
cargo build --release
```

## CLI

```sh
# Informace o platformním backendu:
./target/release/fishao-hud-rs --info

# Offline segmentace PNG:
./target/release/fishao-hud-rs --benchmark ../tests/fixtures/shop-new-7rows.png

# Offline replay stream (bez deskriptorů -> rozpoznávání podle názvu):
./target/release/fishao-hud-rs --hud-stream \
  --db ~/.local/share/FishaoMarket/fishao.sqlite3 \
  --replay ../tests/fixtures/shop-new-7rows.png

# Živý stream s nativním overlayem (volitelně --descriptors a --recognition auto|icons|names):
./target/release/fishao-hud-rs --hud-stream --native-overlay \
  --db ~/.local/share/FishaoMarket/fishao.sqlite3 \
  --recognition auto \
  --data-dir ~/.local/share/FishaoMarket \
  --style side_panel --opacity 100 --lang cs --mode auto --fps 30
```

Živé řízení přes `stdin` je JSON po řádcích: `set_style`, `set_opacity`,
`set_lang` a `quit`. Daemon se čistě ukončí při zavření `stdin` nebo na signál.

## Omezení

- HUD je podporovaný na Windows a Linuxu (Wayland s `zwlr_layer_shell_v1` /
  X11); macOS není podporovaný.
- Wayland neumí portabilně zjistit aktivní okno hry; snímání tam zastaví až
  zkratka nebo ukončení hry.
- Bez binárky `fishao-hud-rs` se HUD nespustí a aplikace zobrazí chybu (žádný
  Python fallback neexistuje). Bez `fish_icon_descriptors.bin` HUD automaticky
  používá rozpoznávání podle názvu ryby (CZ i EN).
