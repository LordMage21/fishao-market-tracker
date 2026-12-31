# FISHAO Market

**English** | [Čeština](README.cs.md)

Offline-first buyback price overview for the fan-made FISHAO remake. The app
opens immediately from your local database without requiring an account or
internet connection; when online, it automatically checks the central sync
server in the background on startup to pull the latest daily prices and catalog
updates (and silently stays offline when disconnected). Every fish shows a
thumbnail from an optional user-supplied asset pack, or a neutral placeholder
when no pack is configured. The interface is built with **PySide6 + Qt Quick
(QML)**.

## Documentation

Documentation for developers, maintainers, and agents is in [`docs/`](docs/README.md)
(written in Czech): lasting architectural decisions and project direction, code
map, architecture, data model and sources, UI, development, and contribution
guidelines. To find files and symbols quickly, start with the
[code map](docs/code-map.md); for the rationale behind design choices, see
[project decisions](docs/decisions.md).

## Running the App

Prebuilt **Windows installer** (`.exe`) and **Linux AppImage** for the latest
version are available on [GitHub Releases](../../releases) and at
<https://fishao.kvalitak.me/>. The current version is `2.0.0`.

**Windows**

- **Without Python:** run `dist\windows\FishaoMarket\FishaoMarket.exe`.
  The entire `FishaoMarket` folder is portable, not just a single file. If an
  older version is running, close it first.
- **From source:** with Python 3.11+ and Rust (`cargo`), first build the native
  HUD binary with `cargo build --release --manifest-path hud_rs\Cargo.toml`,
  then run `run.cmd`, or after installing dependencies with
  `py -3 -m pip install -r requirements.txt`, run `py -3 main.py`.

**Linux**

- **Binary:** run `./dist/linux/FishaoMarket/FishaoMarket`. If the executable
  bit was lost while copying, restore it with
  `chmod +x dist/linux/FishaoMarket/FishaoMarket`.
- **From source:** with Python 3.11+, run `sh run.sh`, or after installing
  dependencies with `python3 -m pip install -r requirements.txt`, run
  `python3 main.py`.

User data is stored in `$XDG_DATA_HOME/FishaoMarket` (defaults to
`~/.local/share/FishaoMarket`) on Linux and `%LOCALAPPDATA%\FishaoMarket` on
Windows. Moving history between Windows and Linux works via JSON backups.

## How to Use the App

- Search by English or Czech name (diacritics optional) or by fish ID. You can
  switch both the UI and table language in the top right. Regular and shiny fish
  keep separate price histories. A shiny price is derived as three times the
  regular price, with exact wiki shiny prices taking precedence. Both the
  default and custom estimates are multiplied for shiny variants (by `3` by
  default, configurable in the custom estimate).
- Next to the fish name is a sortable **Rarity** column with five stars. The
  same stars appear in the detail view above the chart, alongside an
  **In its tier** badge showing e.g. `100× rarer` for rarer fish or
  `Common in its tier` for regular ones, and a **Baits** badge listing the
  fish's baits (e.g. `Fish, Insects`) next to a **Length** badge with the range
  and average (e.g. `24–58 cm (Ø 40)`). This metadata is bundled and works
  offline.
- **Clicking a fish** opens its detail page and price history chart inside the
  main window. Clicking **×** or pressing **Esc** returns to the same scroll
  position with the fish still selected. Changing the sort order resets scroll
  to the top so the list does not jump after the selected fish.
  The chart displays the full saved history; scroll horizontally for longer
  histories (no zoom). Above the chart are four summary cards: **Today's price**,
  **Against typical (%)**, **Typical price**, and **Records**.
  Hovering over a point shows the date (`DD-MM-YYYY`), price, source, and a
  horizontal value line; missing days remain gaps. The blue **Custom estimate**
  band is always shown on the chart; the purple **Default estimate** band
  appears only when enabled in **Price calculation**. Hovering over a band edge
  shows its upper or lower bound.

- **Observed range** shows the minimum to maximum once at least two market days
  have been recorded. **Typical price** is the median of records starting from
  the **Calculate from** date (the default is the last pricing-model change,
  marked in the calendar and settable with **Default day**; clearing it uses
  the entire history). Neither is a
  forecast of today's price nor a guaranteed in-game limit. On the chart, min,
  max, and median are shown as horizontal lines, the selected start date as a
  vertical line, and the estimate as a separate shaded band. The full history
  line remains visible; statistics are computed only from the chosen date
  onward, and estimates are not counted in them. **Records** always shows the
  total count.
- **Today's price** is the current market day's price for the selected variant;
  on Sundays, Saturday's price is held because the market is closed. It is
  highlighted green with an upward arrow when higher than the previous record,
  and red with a downward arrow when lower. **Change vs typical** calculates
  `(today − typical) / typical × 100` using the same color coding. When either
  price is missing, the column shows `—`. Both columns are sortable and require
  no extra network requests.
- **Today's sale value** shows where today's offer sits inside the sale band:
  `0%` is the band's lower edge, `100%` its upper edge. The lower edge is the
  lower of the custom estimate's bottom and the smallest observed price; the
  upper edge is the higher of the estimate's top and the observed maximum. For
  example, with an observed range of 100–150 FB the offer of 100 FB scores
  **0%** and 150 FB scores **100%**. A lower estimate never pulls down an
  already observed maximum. Without an estimate, the observed range is used;
  without comparable history, only the estimate is used (marked
  with `~`). Shiny fish fall back to the price derived from regular history when
  no exact shiny record exists. A single first-day record is not enough as a
  reference. Missing prices or targets show `—`. Values from 90% upward are
  highlighted in green. Click the column header to sort offers, and hover over a
  value to inspect the calculation. **100% means reaching the target**, not a
  guarantee that a better offer cannot appear later.
- **Default estimate** is the purple column and chart band. It uses the same
  formula as **Custom estimate**, but always with the app's built-in default
  constants. It is hidden by default and can be toggled with **Show default
  estimate** inside **Price calculation**; hiding it does not change any
  calculations. **Custom estimate** is a separate column next to it:

  ```text
  raw  = 0.9 × base[rarity] × (1 + lowest_location_level / 40)
  low  = round_half_up(0.8 × raw)
  high = round_half_up(1.3 × raw)
  low_final  = round_half_up(low / factor)
  high_final = round_half_up(high / factor)
  if the fish has any baits:
      bait = min(multiplier[b] for each b in fish baits, missing = 1)
      low_final  = round_half_up(bait × low_final)
      high_final = round_half_up(bait × high_final)
  shiny = round_half_up(shiny_factor × low_final/high_final)
  ```

  The base values are `5, 15, 40, 120, 400` for 1★–5★. A fish's price is
  always rolled between `0.8` and `1.3` times the base (the current game
  range since December 14, 2026). Rarity, baits and locations are bundled from the wiki so
  calculations work offline. A fish with locations uses the cheapest one
  (`location_factors`, otherwise `1 + location level / 40`); `factor` is the
  within-tier rarity from the wiki: `1` for a common fish, `0.01` for a 100×
  rarer fish. For 47 such fish, both bounds are multiplied by `1 / factor`. For
  the three **Monster** bait fish (`#1000`–`#1002`), since December 1, 2026 both
  bounds are additionally multiplied by a default factor of `2` because Tracker
  does not include them. For all other fish, the default formula reproduces
  Tracker's estimates. The **Price calculation** button opens a menu with two
  options: **Custom estimate** edits the global coefficient (default `0.9`),
  star bases, level step, lower and upper range multipliers (default `0.8`
  and `1.3`), and shiny price multiplier (default `3`); **Bait multipliers**
  edits the multiplier for each bait (default `1`, `2` for Monster);
  **Location multipliers** edits the multiplier for each location. Values below `1` lower the
  price; for fish with multiple baits or locations, the lowest multiplier
  applies, including unmodified values of `1`. Each sub-dialog has its own **Reset to default**, **Cancel**,
  and **Save** buttons; the menu itself only has **Close**. Settings are also
  included in JSON backups. The resulting column remains named **Custom
  estimate**. Default values can also be updated from the central server
  without reinstalling the app (Settings → **Automatically sync pricing defaults
  from the server at startup**); a saved user calculation always takes priority,
  and **Reset to default** restores the current server default.
- **Manage exceptions…** next to **Price calculation** lets you override
  selected calculation inputs for a single fish: stars and price base,
  within-tier rarity, baits, locations, custom location multiplier, lower and
  upper range multipliers, and shiny price multiplier. Fish length has its own row with
  three fields (smallest, average and biggest); the average is never derived
  from the bounds. Each field can either inherit its default value or use
  a fixed override; a value equal to the inherited one is not treated as a
  change and is not saved. Baits are selected via a checkbox dialog of all known
  bait types rather than free text; **Default baits** restores the fish's
  default baits, and changes are written only after confirming and saving the
  exception.
  Built-in rules live in `fishao_market/fish_exceptions.json` (the offline
  baseline; the server can update them through the same pricing-sync payload)
  and use the same JSON format as user exception exports. User exceptions
  always take priority over the built-in layer. The built-in `#184 Flying Fish`
  exception gives the fish its own location multiplier of `2.0×` per the
  December 19, 2026 game rule (it was `1.0×`); it overrides the Seagull Harbor
  location multiplier (`2.5×`) and applies to both Default and Custom estimates.
  A custom location multiplier of `1` means "no override" and falls back to the
  fish's locations; any other value overrides them. The editor displays the
  combined status as **Built-in**, **Custom**, or **Built-in · Custom**. Resetting
  an individual field restores its true catalog default (`1` for the custom
  location multiplier) and disables the reset button (no toggling between `2.0`
  and `1`). The overall **Reset** button removes the user override and restores
  the built-in value (`2.0`). Exceptions affect only
  price calculation, never the catalog or price history.
- **Game HUD (Fishmarket):** the **Game HUD** button in the top bar arms the HUD
  without capturing the screen yet. Start and stop capturing with the global
  shortcut **`Ctrl+Alt+H`**: walk up to John, press the shortcut, and as soon as
  you open the shop (`OUR TODAY'S PRICES` / `NAŠE DNEŠNÍ CENY`), a compact
  click-through overlay appears on the right with seven rows: **fish icon →
  name → min → sale value → max**. Min, max and sale value are read directly
  from the application's local metrics (sale value from 90% is highlighted
  green; missing values show `—`); the HUD does not read prices from the game
  screen. When the shop closes, the overlay disappears while
  capture keeps running; pressing the shortcut again stops capture. On Windows
  and X11, capture pauses when the game loses focus or is minimized, and stops
  automatically when the game exits while leaving the HUD armed. Wayland cannot
  portably detect the active window, so capture stops only via the shortcut or
  when the game exits.

  - The shortcut is registered natively (`RegisterHotKey` on Windows, `XGrabKey`
    on X11, `GlobalShortcuts` portal on Wayland). The app **does not install a
    global keyboard hook** and never receives other keystrokes—only
    notifications for this shortcut.
  - It works 100% passively from window/screen captures (never touches game
    memory, files, or network). The HUD engine is the bundled native Rust
    binary `fishao-hud-rs`: it recognizes fish offline either by reading Czech
    and English fish names directly in shop rows (works out of the box without
    any external asset pack) or by matching icons (`FMD3`) when an external
    asset pack is configured (selectable in **Settings**, never both at once).
    Min, max and sale value come from the local SQLite metrics in read-only
    mode; no numbers are read from the screen. No Python OCR, OpenCV,
    or GStreamer is required.
  - **Windows:** automatically finds the `FISHAO - Reborn` window and shows a
    native transparent click-through overlay. Coordinates scale with monitor
    DPI (125%, 150%, etc.), and the HUD is excluded from screen capture
    (`WDA_EXCLUDEFROMCAPTURE`) so the detector never sees itself.
  - **Linux (Wayland / X11):** on Wayland, the Rust engine uses the native
    `xdg-desktop-portal` ScreenCast (one-time monitor/window picker + PipeWire
    stream) and a `zwlr_layer_shell_v1` overlay; on X11, it uses native X11
    capture and an override-redirect ARGB overlay. Global shortcuts on Wayland
    go through `org.freedesktop.portal.GlobalShortcuts` (when run outside a
    sandbox, the app registers `app_id` `net.fishao.Market` via
    `org.freedesktop.host.portal.Registry` and a hidden `.desktop` entry); if
    the portal or compositor does not support it, the app notifies you and does
    not start the HUD.
    - The Wayland overlay requires a compositor supporting `zwlr_layer_shell_v1`
      (KDE Plasma, Hyprland, Sway, …); without it the HUD reports an error.
    - On X11, capture and overlay run natively through `x11rb`; the helper
      `xdotool` is not required. You can force the Linux backend with
      `FISHAO_HUD_LINUX_BACKEND=wayland|x11`.
- **Update wiki prices** loads the entire market in a single request and saves
  prices for the current UTC market day. Clicking again on the same day replaces
  today's snapshot with newer prices. A closed market, missing fish, or stale
  response leaves your history unchanged. If the wiki adds a new fish, the price
  update stops and offers **Synchronize…**.
- **Data & backups → Load data from Tracker…** opens a dialog where you can
  independently select **Missing history prices** and **Fish price estimates**.
  History fills in available dated prices since the **November 10, 2026** reset
  without overwriting existing records. The live archive is read one month per
  request for all fish; already fetched closed months are not downloaded again.
  On HTTP `429` rate limits, remaining archive requests in that run are skipped.
  Estimates are downloaded only when checked and replace the Tracker estimates
  table.
- **Update wiki prices** has a 60-second cooldown after each request to prevent
  repeated clicks. Loading from Tracker has its own cooldown. During cooldown
  the button is disabled and the dialog shows a countdown; the state resets on
  app restart.
- The app does not bundle the Tracker archive. All fetched data stays in the
  local database, and JSON backups provide long-term storage; dated exports are
  kept in [`data/`](data/README.md).
- Each fish and variant can have only one price per day. If Tracker lists
  multiple conflicting prices for the same day, the app does not guess between
  them. Tracker imports never overwrite existing records. Wiki prices take
  precedence and replace a Tracker price for the same day if fetched later.
- If Tracker hits its rate limit or is unavailable, you can still add prices
  manually in the open fish detail via **Add in-game price** (bottom right,
  next to **Delete own price** for removing them again; a day with a wiki or
  Tracker price cannot be entered manually, your own earlier entry for the
  same day is replaced automatically), or use
  **Data & backups → Import history from CSV…**. The CSV file must be
  UTF-8 encoded with market day date, fish ID, and price in FB:

  ```csv
  date,fish_id,price
  2026-11-25,310,14
  ```

- **Data & backups → Synchronize…** opens the manual catalog refresh dialog.
  **Add new fish from the wiki** inserts only previously unknown IDs. **Update
  existing fish** refreshes Czech and English names, stars, within-tier rarity,
  baits, locations, and lowest location level for known IDs. Both options can be combined
  while fetching the catalog only once, and price history is preserved. If
  today's wiki snapshot already exists when new fish are added, synchronization
  also fetches today's prices so the snapshot stays complete. Fish not yet known
  to Tracker receive a custom estimate and do not block Tracker estimate
  updates. Versioned catalog assets are cached by their exact URL: the first
  sync or a wiki version bump makes four requests, while repeating on the same
  version makes only one (the entry page). A cached version never skips the
  chosen action—it simply avoids re-downloading the asset.
- **Data & backups → Export…** lets you choose what to save. **Prices &
  settings** exports the full catalog, estimates, daily prices, and settings as
  JSON; the optional **From** and **To** fields limit the exported prices to
  that range (empty fields mean the full history). **Estimate exceptions**
  exports only user exceptions; built-in rules remain part of the app. The same
  versioned JSON format is used by `fishao_market/fish_exceptions.json`, so a
  file created by a maintainer can be used both as built-in rules and imported
  as user exceptions. **Import…** lets you choose what to load: **Prices &
  settings** restores a backup after validation and confirmation; with **Merge
  price history** checked its prices are merged into the existing history while
  local settings and estimates stay, unchecked the backup replaces all data.
  **Estimate exceptions** adds new exceptions, skips unknown fish, and asks
  whether to overwrite or keep existing ones on conflict. The database file is
  `fishao.sqlite3`; this first release starts a fresh current schema and does
  not take over any older database files.

The bundled baseline is catalog-only: 615 fish names from the
[remake wiki](https://www.fishao.net/wiki/fish) plus bundled rarity and
location metadata for custom estimates and 47 rarer-fish factors. A fresh
database starts without price history or Tracker estimates; those arrive
through the first synchronization, and estimates are computed from the
bundled defaults until then. Prices and estimates dated
through November 30, 2026 that arrive from sources are converted to the
within-tier rarity model on import; from December 1, 2026 onward the market uses
the new model and saved prices are not altered further. Full history is built
locally—past prices are never
back-calculated from percentage changes. If an upstream site changes its format
or catalog, saved data remains accessible, though the parser may need an update.

## Public Source Requests

| Action | Request count |
|---|---:|
| Automatic startup / manual server sync | **2** – prices plus pricing defaults/system exceptions (`304 Not Modified` each when up to date; defaults can be turned off in Settings, or a compact gzipped delta/snapshot comes from the [C++20 sync server](server/README.md)) |
| Update wiki prices | **1** (entire market) |
| Catalog synchronization | **4** assets, **1** if wiki version is unchanged (+1 for today's prices if today's snapshot already exists), manual only |
| Tracker – estimates | **2** (page + one data file) |
| Tracker – history | **1 per unclosed month** |

The app never queries individual fish. Versioned catalog assets are not
re-downloaded until their exact URL changes. Closed Tracker months are not
fetched again, and failed requests are never retried automatically. Wiki
responses use gzip compression, and a 4 MB limit applies after decompression.

## External fish asset pack

The public repository ships **no FISHAO fish artwork or HUD icon descriptors**.
If you have your own compatible local asset pack, select its folder in
**Settings → External fish assets** (or let the app auto-detect
`local_data/fish_assets/` when running from source). Expected contents:

```text
fish_assets/
  fish/<fish_id>.webp            # 160 px thumbnails, one per fish ID
  fish_icon_descriptors.bin      # optional FMD3 descriptors for HUD recognition
  manifest.json                  # optional
```

Without a pack the catalog and detail show the original neutral placeholder,
while the **in-game HUD still works out of the box** by recognizing Czech and
English fish names directly in shop rows. When a pack with
`fish_icon_descriptors.bin` is configured, you can switch between name and icon
recognition in **Settings**. Applying a path
in Settings takes effect without restart. The public package does not include
these files; you are responsible for making sure you have the right to use
them.

### Building a pack from your own PNG images

If you have your own fish PNGs, you can turn them into a compatible pack. The
helper script is part of the source repository (not the installed app), so
clone or download the repository first; it never downloads images and works
only with the files you provide.

1. **Name the images by fish ID.** Every fish ID from `fishao_market/seed.json`
   (currently 615 fish) needs a matching PNG: `17.png` for fish `#17`,
   `184.png` for fish `#184`, etc. Missing files stop the build and the script
   lists their IDs.
2. **Use RGBA PNGs with transparent background.** The script crops to the
   visible (non-transparent) area, scales the image to 160 px wide, converts it
   to WebP and computes the FMD3 HUD descriptors from the same sprite. A solid
   white or otherwise opaque background will remain in the thumbnail.
3. **Install the development dependencies** (Pillow is the only extra package
   needed). From the repository root:

   Windows (PowerShell):
   ```powershell
   py -3 -m pip install -r requirements-dev.txt
   ```
   Linux:
   ```sh
   python3 -m pip install -r requirements-dev.txt
   ```
   If your Linux distribution blocks system-wide pip installs, create a
   virtual environment first (`python3 -m venv .venv`, then
   `. .venv/bin/activate`) and run the install command inside it.
4. **Build the pack.** Run from the repository root:
   ```powershell
   py -3 scripts\build_asset_pack.py --cache-dir C:\path\to\pngs --output-dir C:\path\to\fish_assets
   ```
   ```sh
   python3 scripts/build_asset_pack.py --cache-dir /path/to/pngs --output-dir /path/to/fish_assets
   ```
   Without the options it reads `local_data/fish_icons/` and writes
   `local_data/fish_assets/`. The output contains
   `fish/<id>.webp`, `fish_icon_descriptors.bin` and `manifest.json`.
5. **Connect it in the app.** Open **Settings → External fish assets**, click
   **Choose folder…** and select the `fish_assets` folder. The status should
   show the number of thumbnails and `HUD descriptors: yes`; the change applies
   without restart. The app also auto-detects `local_data/fish_assets/` when
   running from source.
6. **If something goes wrong:** “not a usable fish asset pack” means the
   selected folder has no `fish/` subfolder with WebP files and no
   `fish_icon_descriptors.bin`; a build error prints the missing PNG IDs or the
   missing input folder. Check that the PNGs are not fully transparent and are
   named by numeric fish ID.

## License and third-party content

The source code and original project assets created for FISHAO Market are
licensed under the [MIT License](LICENSE). **That license does not cover FISHAO
game content**: FISHAO is a registered trademark of GamoVation B.V., and fish
artwork, names, game data, and optional user-supplied asset packs remain the
property of GamoVation B.V. or their respective owners. FISHAO Market is an
unofficial non-commercial fan project and is not affiliated with, sponsored,
endorsed, or approved by GamoVation B.V.

See [NOTICE](NOTICE) for the exact scope. Release packages ship `LICENSE` and
`NOTICE` alongside the application.

## Development

Build only for the platform you run or release on—you do not need to build
Windows and Linux simultaneously.

**Windows:**

```powershell
py -3 -m unittest discover -s tests
py -3 main.py --check
.\build.cmd
dist\windows\FishaoMarket\FishaoMarket.exe --check
```

`build.cmd` uses PyInstaller in a local `.venv` and creates the portable folder
`dist\windows\FishaoMarket\`.

**Linux:**

```sh
python3 -m unittest discover -s tests
sh run.sh --check
sh build.sh
dist/linux/FishaoMarket/FishaoMarket --check
```

`build.sh` requires the `venv` module (`python3-venv` on Debian/Ubuntu) and
creates `dist/linux/FishaoMarket/` for the current architecture and
distribution; on other distributions, running from source is recommended. When
building under WSL, you can set `FISHAO_BUILD_VENV` to a virtual environment
path on the Linux filesystem.

More detailed developer guides, architecture, data model, and contribution rules
are in [`docs/`](docs/README.md) (in Czech). Project direction and decisions are
summarized in [project decisions](docs/decisions.md), and files/symbols are
indexed in the [code map](docs/code-map.md).

UI source files live in `fishao_market/ui/` and QML components in
`fishao_market/ui/qml/`. UI tests (`tests/test_ui.py`) run headless and are
skipped if PySide6 is not installed.

To diagnose startup issues, set the environment variable `FISHAO_LOG=<file>`.
The app logs each startup step, Qt messages, and unhandled exceptions to that
file.

The maintenance command `py -3 -m scripts.capture_seed` fetches baseline data
from both public sources (only while the market is open) and updates the bundled
`seed.json`. `py -3 -m scripts.capture_meta` refreshes bundled rarity and
location metadata from the wiki. Neither command overwrites existing user
databases.
