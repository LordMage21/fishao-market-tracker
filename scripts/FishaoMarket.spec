from pathlib import Path
import sys

from PyInstaller.utils.hooks import collect_all

root = Path(SPECPATH).parent
package = root / "fishao_market"
# RapidOCR imports the detector, classifier and recognizer named in config.yaml.
datas, binaries, hiddenimports = collect_all("rapidocr_onnxruntime")
for filename in ("seed.json", "fish_meta.json", "fish_factors.json", "fish_baits.json",
                 "tracker-2026-11-26.csv"):
    datas.append((str(package / filename), "fishao_market"))
datas.append((str(package / "ui" / "qml"), "fishao_market/ui/qml"))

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
exe = EXE(pyz, analysis.scripts, [], exclude_binaries=True, name="FishaoMarket", console=False)
app = COLLECT(exe, analysis.binaries, analysis.datas, name="FishaoMarket")
