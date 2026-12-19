# FISHAO Market — Rust HUD (`hud_rs`)

Samostatný základ pro budoucí nativní herní HUD v jazyce **Rust** (paralelní vývoj
vedle stávajícího Python HUDu v `fishao_market/shop/` a C++20 verze v `hud_cpp/`).

Kromě snímání obrazovky obsahuje **čistě Rustovou (bez OpenCV)** segmentaci
obchodu, oba OCR enginy i jazykově a aspect-ratio nezávislý `IconMatcher` (`FMD2`):

## 1. Snímání obrazovky (bez OpenCV, Pythonu, Qt i GStreameru)

- **Výchozí režim (`auto`):** preferuje snímání **jen okna hry FISHAO** a pokud
  okno není dostupné nebo snímání okna není podporováno, čistě spadne na snímání
  celého monitoru.
- **Linux (Wayland):** `ashpd` (XDG Desktop Portal `ScreenCast`) + `pipewire-rs`
  push stream s perzistencí `restore_token` do `--data-dir`. V režimech `auto` a
  `window` žádá o `SourceType::Window` (bez žlutého rámečku, kompozitor vynechá
  náš overlay); při explicitním `--mode monitor` žádá o `SourceType::Monitor`.
- **Linux (X11):** čistý Rust `x11rb` + MIT-SHM (`xcb-shm` protokol přes SysV
  sdílenou paměť) + RandR + EWMH vyhledávání okna FISHAO (podle titulku i
  `WM_CLASS`). Výběr backendu lze vynutit přes
  `FISHAO_HUD_LINUX_BACKEND=wayland|x11`.
- **Windows — režim okna (`window`, preferovaný pro `auto`):** vyhledá okno hry
  FISHAO (nebo `--window-title`) a snímá ho přes **Windows Graphics Capture
  (WGC)** + D3D11 s automatickým fallbackem na Win32 `PrintWindow` / GDI
  `BitBlt`. Na Windows 11 22H2+ vypíná žlutý rámeček automaticky
  (`IsBorderRequired = false`). Na starších verzích Windows 10 vrací
  upozornění v `mode_warning()`.
- **Windows — režim monitoru (`monitor`):** **DXGI Desktop Duplication**
  (`IDXGIOutputDuplication` + D3D11) s automatickým fallbackem na Win32 GDI
  `BitBlt` (bez systémového rámečku).
- **Offline replay (`FileReplayBackend`):** načítá PPM (P6) i PNG (např.
  `tests/fixtures/shop-new-7rows.png`) pro headless testy bez běžící hry.

## 2. Segmentace obchodu a rozpoznávání ryb (`src/shop/`, bez OpenCV)

- **`shop/segment.rs`:** kotví obchod na unikátní **červenobílé markýze** nad
  dřevěnou lištou `DNES CENY`, takže funguje v libovolné pozici (vlevo nahoře,
  vpravo dole, fullscreen, portrait) i při kolizi s HUD overlayem. Výšku řádku
  odvozuje ze šířky seznamu (`list_box.width * 0.0984`), přeskočí prázdný krémový
  prostor, černé překrytí i **tmavohnědé dřevěné palubky** pod posledním řádkem
  u filtrovaného obchodu s 1–6 rybami (oprava Issue #17).
- **`shop/catalog.rs`:** načítá všech 615 ryb (`fishao_market/seed.json`),
  NFKD skládání diakritiky + `rapidfuzz` Indel fuzzy shoda se stejnými prahy
  jako Python (`best >= 0.78 && (best >= 0.90 || best - second >= 0.04)`).
- **`shop/text_mask.rs`:** `soft_rgb_yellow` izolace žlutého textu
  (`RGB ≈ (251, 206, 0)`) bez tmavohnědého obrysu (`RGB ≈ (84, 49, 1)`) a
  `orange_price_mask` pro oranžové číslice jednotkových cen.
- **`shop/icon_matcher.rs` (`FMD2`):** čistě Rustový, jazykově a poměrově
  nezávislý dvoufázový matcher (sRGB → CIELAB D65, per-scanline pozadí +
  4-connected BFS flood fill + největší komponenta, `16×8` silueta + `8×4` LAB +
  24-bin LAB histogram → Top-15 → jemné `24×12` LAB + silueta). Čte přesný
  binární formát `FMD2` (16 B hlavička + 1408 B/ryba).
- **`shop/ocr_ort.rs` (feature `ocr-ort`):** recognition-only `PP-OCRv3` přes
  `ort` (`load-dynamic`, bez C++ linkování), `character` slovník z ONNX metadat,
  shodný preprocessing s RapidOCR (BGR, výška 48, `(x/255-0.5)/0.5`, CTC decode).
- **`shop/ocr_ocrs.rs` (feature `ocr-ocrs`):** čistě Rustový `ocrs` + `rten`
  (bez C++ DLL), výchozí režim recognition-only (volitelně i `det+rec`).

### Lokální benchmarky (`#[ignore]`, nevyžadují CI soubory)

```sh
cd hud_rs
cargo test --release --all-features --test local_benchmarks -- --ignored --nocapture --test-threads=1
```

Naměřené výsledky na tomto stroji (11 reálných screenshotů / 59 řádků včetně
1/2/3/4 filtrovaných, 615 CS + 615 EN syntetických názvů `NotoSans-Bold.ttf`
a všech 615/615 Wiki PNG proti `fish_icon_descriptors.bin`):

| Engine | Reálné (59 řádků) | Čas / 7 řádků | Synt. názvy (1230) | Čas / řádek |
|---|---:|---:|---:|---:|
| `ort-ppocrv3-masked` | **59/59 (100,0 %)** | 32,14 ms | **1230/1230 (100,0 %)** | 4,67 ms |
| `icon-matcher-fmd2` | **59/59 (100,0 %)** | **3,41 ms** | — (615 ikon: 99,3–99,5 %) | **0,49 ms** |
| `ort-ppocrv3-raw` | 58/59 (98,3 %) | 33,35 ms | 1228/1230 (99,8 %) | 2,88 ms |
| `ocrs-det+rec-masked` | 58/59 (98,3 %) | 671,87 ms | 1209/1230 (98,3 %) | 91,01 ms |
| `ocrs-rec-masked` | 54/59 (91,5 %) | 59,31 ms | 1199/1230 (97,5 %) | 9,54 ms |
| `ocrs-rec-raw` | 49/59 (83,1 %) | 67,89 ms | 1110/1230 (90,2 %) | 7,18 ms |

---

## Sestavení a spuštění testů

### Windows (Rustup + `cargo`)

Žádné C++ SDK konfigurace ani třetí knihovny (vcpkg/NuGet/OpenCV) nejsou potřeba —
stačí nainstalovat [Rustup](https://rustup.rs/) (výchozí MSVC toolchain):

```powershell
cd hud_rs
cargo test
cargo build --release
```

### Linux (Arch / Fedora / Ubuntu)

Potřebné vývojové balíčky (Debian/Ubuntu): `pkg-config`, `libpipewire-0.3-dev`,
`libclang-dev` (pro generování PipeWire FFI vazeb). X11 (`x11rb`) i portál
(`ashpd` přes `zbus`) jsou v čistém Rustu.

```sh
cd hud_rs
cargo test
cargo clippy --all-targets -- -D warnings
cargo fmt --check
cargo build --release
```

### Křížová kontrola Windows cíle z Linuxu

```sh
rustup target add x86_64-pc-windows-msvc
cd hud_rs
LIBSQLITE3_SYS_USE_PKG_CONFIG=1 cargo check --target x86_64-pc-windows-msvc
LIBSQLITE3_SYS_USE_PKG_CONFIG=1 cargo check --target x86_64-pc-windows-msvc --all-features
```

---

## Diagnostické CLI (`fishao-hud-rs`)

### Základní informace a detekce hry

```sh
# Linux
./target/release/fishao-hud-rs --info

# Windows
.\target\release\fishao-hud-rs.exe --info
```

### Offline test z obrázku (PNG / PPM)

```sh
# Linux — diagnostika segmentace obchodu na PNG
./target/release/fishao-hud-rs --benchmark ../tests/fixtures/shop-new-7rows.png

# Linux — offline test z obrázku (PNG / PPM)
./target/release/fishao-hud-rs --replay ../tests/fixtures/shop-new-7rows.png --seconds 1 --save-ppm /tmp/test_replay.ppm --save-png /tmp/test_replay.png

# Windows
.\target\release\fishao-hud-rs.exe --replay ..\tests\fixtures\shop-new-7rows.png --seconds 1 --save-png replay.png
```

### Živé testování snímání

```powershell
# Windows — automatický režim (preferuje okno FISHAO, jinak monitor):
.\target\release\fishao-hud-rs.exe --live --mode auto --any-screen --seconds 5 --save-png auto.png

# Windows — režim okna hry (WGC / PrintWindow fallback):
.\target\release\fishao-hud-rs.exe --live --mode window --seconds 5 --save-png window.png

# Windows — test režimu okna na jiném okně (např. Poznámkový blok):
.\target\release\fishao-hud-rs.exe --live --mode window --window-title "Notepad" --seconds 5 --save-png notepad.png

# Windows — režim celého monitoru (DXGI / GDI fallback, bez žlutého rámečku):
.\target\release\fishao-hud-rs.exe --live --mode monitor --any-screen --seconds 5 --save-png monitor.png
```

```sh
# Linux (Wayland PipeWire — uloží restore_token do --data-dir):
./target/release/fishao-hud-rs --live --mode auto --data-dir /tmp/fishao-hud --seconds 5 --save-png linux.png

# Smazání uloženého tokenu portálu:
./target/release/fishao-hud-rs --reset-selection --data-dir /tmp/fishao-hud

# Vynucení X11 backendu:
FISHAO_HUD_LINUX_BACKEND=x11 ./target/release/fishao-hud-rs --live --mode monitor --any-screen --seconds 5
```

### Živý JSON-lines HUD daemon (`--hud-stream`)

Hlavní aplikace (`ShopHudService`) při stisku **`Ctrl+Alt+H`** (nebo tlačítka
**Herní HUD**) automaticky spouští `fishao-hud-rs --hud-stream`, pokud je
binárka i `fishao_market/fish_icon_descriptors.bin` dostupná (přepínatelné přes
`FISHAO_HUD_ENGINE=auto|rust|python` a `FISHAO_HUD_RUST_BIN`). Databáze
`fishao.sqlite3` se otevírá výhradně pro čtení (`SQLITE_OPEN_READ_ONLY`) a
daemon čte předpočítané ceny a skóre přímo z tabulky `fish_hud_metrics`
(automatický hot-reload přes `PRAGMA data_version`):

```sh
# Deterministický offline replay stream (vypíše status + frame JSON řádky a skončí):
./target/release/fishao-hud-rs --hud-stream \
  --db ~/.local/share/FishaoMarket/fishao.sqlite3 \
  --descriptors ../fishao_market/fish_icon_descriptors.bin \
  --replay ../tests/fixtures/shop-new-7rows.png

# Živý stream (běží do zavření stdin nebo Ctrl+C / SIGTERM):
./target/release/fishao-hud-rs --hud-stream \
  --db ~/.local/share/FishaoMarket/fishao.sqlite3 \
  --descriptors ../fishao_market/fish_icon_descriptors.bin \
  --data-dir ~/.local/share/FishaoMarket \
  --mode auto --fps 10
```
