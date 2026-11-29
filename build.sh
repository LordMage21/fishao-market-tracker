#!/bin/sh
set -eu
cd "$(dirname "$0")"
venv="${FISHAO_BUILD_VENV:-.venv-linux}"
if [ ! -x "$venv/bin/python" ]; then
    "${PYTHON:-python3}" -m venv "$venv"
fi
# Always sync dependencies so a stale venv does not miss newly added packages.
"$venv/bin/python" -m pip install -r requirements.txt PyInstaller==6.21.0
mkdir -p build/linux
"$venv/bin/python" -m PyInstaller \
    --noconfirm --onedir --windowed --name FishaoMarket \
    --distpath dist/linux --workpath build/linux --specpath build/linux \
    --collect-all PySide6 \
    --collect-all rapidocr_onnxruntime \
    --hidden-import mss \
    --hidden-import numpy \
    --hidden-import onnxruntime \
    --hidden-import pyclipper \
    --hidden-import shapely \
    --hidden-import jeepney \
    --hidden-import Xlib \
    --exclude-module shapely.tests \
    --exclude-module shapely.plotting \
    --exclude-module onnxruntime.tools \
    --exclude-module onnxruntime.transformers \
    --exclude-module onnxruntime.quantization \
    --add-data "$PWD/fishao_market/seed.json:fishao_market" \
    --add-data "$PWD/fishao_market/fish_meta.json:fishao_market" \
    --add-data "$PWD/fishao_market/tracker-2026-11-26.csv:fishao_market" \
    --add-data "$PWD/fishao_market/ui/qml:fishao_market/ui/qml" \
    "$PWD/main.py"
