from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_all

root = Path(SPECPATH).parent
package = root / "fishao_market"
# RapidOCR imports the detector, classifier and recognizer named in config.yaml.
datas, binaries, hiddenimports = collect_all("rapidocr_onnxruntime")
for filename in ("seed.json", "fish_meta.json", "fish_factors.json", "fish_baits.json",
                 "fish_sizes.json", "locations.json", "fish_locations.json",
                 "fish_exceptions.json", "fish_icon_descriptors.bin"):
    datas.append((str(package / filename), "fishao_market"))
for filename in ("price_defaults.json", "bait_multipliers.json",
                 "location_multipliers.json"):
    datas.append((str(package / "defaults" / filename), "fishao_market/defaults"))
datas.append((str(package / "ui" / "qml"), "fishao_market/ui/qml"))
datas.append((str(package / "ui" / "assets"), "fishao_market/ui/assets"))

rust_hud_name = "fishao-hud-rs.exe" if sys.platform == "win32" else "fishao-hud-rs"
rust_hud_bin = root / "hud_rs" / "target" / "release" / rust_hud_name
if rust_hud_bin.is_file():
    binaries.append((str(rust_hud_bin), "."))

# RapidFuzz is imported lazily in fishao_market/shop/ocr.py. Its C++
# extension variants (fuzz_cpp/process_cpp_impl, AVX2/SSE2) are referenced by
# static imports inside rapidfuzz.fuzz / rapidfuzz.process, so PyInstaller
# collects them from these hiddenimports without needing collect_all (which
# would also bundle the C headers and packaging tests).
hiddenimports.extend(["rapidfuzz", "rapidfuzz.fuzz", "rapidfuzz.process"])

# Standard Qt hooks collect the plugins and QML runtime for the imported modules.
hiddenimports.append("PySide6.QtQuick")
excludes = ["shapely.tests", "shapely.plotting", "onnxruntime.tools",
            "onnxruntime.transformers", "onnxruntime.quantization"]
if sys.platform == "win32":
    excludes.append("Xlib")

analysis = Analysis([str(root / "main.py")], datas=datas, binaries=binaries,
                    hiddenimports=hiddenimports, excludes=excludes)
if sys.platform == "win32":
    # OCR consumes RGB arrays. OpenCV loads this video I/O plugin only for video files.
    analysis.binaries = [item for item in analysis.binaries
                         if not Path(item[0]).match("opencv_videoio_ffmpeg*.dll")]

pyz = PYZ(analysis.pure)
exe_kwargs = {"exclude_binaries": True, "name": "FishaoMarket", "console": False}
if sys.platform == "win32":
    exe_kwargs["icon"] = str(package / "ui" / "assets" / "app-icon.ico")
exe = EXE(pyz, analysis.scripts, [], **exe_kwargs)
app = COLLECT(exe, analysis.binaries, analysis.datas, name="FishaoMarket")
