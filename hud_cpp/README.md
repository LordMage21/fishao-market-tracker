# FISHAO Market — C++20 HUD Capture (`hud_cpp`)

Samostatný C++20 základ pro budoucí nativní herní HUD (paralelní vývoj vedle
stávajícího Python HUDu v `fishao_market/shop/`).

Tato první fáze implementuje **čistě nativní snímání obrazovky** (bez Pythonu,
bez GStreameru, bez OpenCV závislosti při sestavení):

- **Linux (Wayland):** `org.freedesktop.portal.ScreenCast` přes `gio-2.0` +
  nativní `libpipewire-0.3` push stream s perzistencí `restore_token`. Vždy
  snímá přímo **okno FISHAO** (`Window`), protože Wayland nepřidává žlutý
  rámeček a kompozitor vynechává náš overlay.
- **Linux (X11):** `xcb` + `xcb-shm` (MIT-SHM sdílená paměť) + `xcb-randr`.
- **Windows — výchozí režim (`monitor`):** celý monitor přes **DXGI Desktop
  Duplication** (s automatickým fallbackem na Win32 GDI `BitBlt`). Žádný
  systémový rámeček.
- **Windows — volitelný režim (`window`):** jen okno hry FISHAO přes **Windows
  Graphics Capture (WGC)** (s automatickým fallbackem na `PrintWindow`/GDI).
  *Poznámka:* na starších verzích Windows 10 může WGC kolem snímaného okna
  zobrazovat žlutý rámeček; na Windows 11 22H2+ se vypíná automaticky.

---

## Sestavení a spuštění testů

### Linux (Arch / Fedora / Ubuntu)

Potřebné vývojové balíčky: `cmake`, `ninja` (nebo `make`), `g++`/`clang++`,
`libpipewire-0.3`, `gio-2.0`, `gio-unix-2.0`, `xcb`, `xcb-shm`, `xcb-randr`.

```sh
cmake -S hud_cpp -B hud_cpp/build -G Ninja
cmake --build hud_cpp/build
ctest --test-dir hud_cpp/build --output-on-failure
```

### Windows (Visual Studio / MSVC Build Tools + CMake)

Žádné třetí knihovny (vcpkg/NuGet/OpenCV) nejsou potřeba — stačí standardní
MSVC C++20 a Windows 10/11 SDK.

```powershell
cmake -S hud_cpp -B hud_cpp\build
cmake --build hud_cpp\build --config Release
ctest --test-dir hud_cpp\build -C Release --output-on-failure
```

---

## Diagnostické CLI (`fishao-hud-capture`)

### Základní informace a detekce hry

```sh
# Linux
./hud_cpp/build/fishao-hud-capture --info

# Windows
.\hud_cpp\build\Release\fishao-hud-capture.exe --info
```

### Živé testování snímání

```powershell
# Windows — výchozí režim (celý monitor, DXGI / GDI fallback), i bez spuštěné hry:
.\hud_cpp\build\Release\fishao-hud-capture.exe --live --mode monitor --any-screen --seconds 5 --save-ppm monitor.ppm

# Windows — režim okna hry (WGC / PrintWindow fallback; vyžaduje běžící FISHAO):
.\hud_cpp\build\Release\fishao-hud-capture.exe --live --mode window --seconds 5 --save-ppm window.ppm

# Windows — test režimu okna na libovolném jiném okně (např. Poznámkový blok):
.\hud_cpp\build\Release\fishao-hud-capture.exe --live --mode window --window-title "Notepad" --seconds 5 --save-ppm window.ppm
```

```sh
# Linux (Wayland PipeWire vždy snímá vybrané okno FISHAO; uloží token portálu):
./hud_cpp/build/fishao-hud-capture --live --data-dir /tmp/fishao-hud --seconds 5 --save-ppm linux.ppm

# Linux — vynucení X11 backendu (pokud běží X11):
FISHAO_HUD_LINUX_BACKEND=x11 ./hud_cpp/build/fishao-hud-capture --live --mode monitor --any-screen --seconds 5
```
