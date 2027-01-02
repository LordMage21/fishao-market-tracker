from pathlib import Path
import sys

root = Path(SPECPATH).parent
package = root / "fishao_market"
for forbidden in (package / "ui" / "assets" / "fish", package / "fish_icon_descriptors.bin"):
    if forbidden.exists():
        raise SystemExit(f"Third-party fish assets must not be packaged: {forbidden}")
datas: list[tuple[str, str]] = []
binaries: list[tuple[str, str]] = []
for filename in ("seed.json", "fish_meta.json", "fish_factors.json", "fish_baits.json",
                 "fish_sizes.json", "locations.json", "fish_locations.json",
                 "location_spots.json", "fish_spots.json", "collections.json",
                 "fish_exceptions.json"):
    datas.append((str(package / filename), "fishao_market"))
for filename in ("price_defaults.json", "bait_multipliers.json",
                 "location_multipliers.json"):
    datas.append((str(package / "defaults" / filename), "fishao_market/defaults"))
datas.append((str(package / "ui" / "qml"), "fishao_market/ui/qml"))
datas.append((str(package / "ui" / "assets"), "fishao_market/ui/assets"))
for filename in ("LICENSE", "NOTICE"):
    datas.append((str(root / filename), "."))

rust_hud_name = "fishao-hud-rs.exe" if sys.platform == "win32" else "fishao-hud-rs"
rust_hud_bin = root / "hud_rs" / "target" / "release" / rust_hud_name
if not rust_hud_bin.is_file():
    raise SystemExit(f"Native HUD binary is missing: {rust_hud_bin} (run build script with cargo)")
binaries.append((str(rust_hud_bin), "."))

hiddenimports = ["PySide6.QtQuick"]

analysis = Analysis([str(root / "main.py")], datas=datas, binaries=binaries,
                    hiddenimports=hiddenimports)
pyz = PYZ(analysis.pure)
exe_kwargs = {"exclude_binaries": True, "name": "FishaoMarket", "console": False}
if sys.platform == "win32":
    exe_kwargs["icon"] = str(package / "ui" / "assets" / "app-icon.ico")
exe = EXE(pyz, analysis.scripts, [], **exe_kwargs)
app = COLLECT(exe, analysis.binaries, analysis.datas, name="FishaoMarket")
