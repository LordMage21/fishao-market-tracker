@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv
    if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt PyInstaller==6.21.0
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --onedir --windowed --name FishaoMarket ^
  --distpath "dist\windows" --workpath "build\windows" --specpath "build\windows" ^
  --collect-all PySide6 ^
  --collect-all rapidocr_onnxruntime ^
  --hidden-import mss ^
  --hidden-import numpy ^
  --hidden-import onnxruntime ^
  --hidden-import pyclipper ^
  --hidden-import shapely ^
  --exclude-module Xlib ^
  --exclude-module shapely.tests ^
  --exclude-module shapely.plotting ^
  --exclude-module onnxruntime.tools ^
  --exclude-module onnxruntime.transformers ^
  --exclude-module onnxruntime.quantization ^
  --add-data "%CD%\fishao_market\seed.json;fishao_market" ^
  --add-data "%CD%\fishao_market\fish_meta.json;fishao_market" ^
  --add-data "%CD%\fishao_market\tracker-2026-11-26.csv;fishao_market" ^
  --add-data "%CD%\fishao_market\ui\qml;fishao_market\ui\qml" main.py
exit /b %errorlevel%
