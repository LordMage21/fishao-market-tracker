# FISHAO Market — Rust HUD Capture (`hud_rs`)

Samostatný základ pro budoucí nativní herní HUD v jazyce **Rust** (paralelní vývoj
vedle stávajícího Python HUDu v `fishao_market/shop/` a C++20 verze v `hud_cpp/`).

Tato fáze implementuje **snímání obrazovky bez OpenCV, Pythonu, Qt i GStreameru**:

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
cargo check --target x86_64-pc-windows-msvc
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
# Linux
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
