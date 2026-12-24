@echo off
setlocal
cd /d "%~dp0"
where cargo >nul 2>nul
if errorlevel 1 (
    echo Rust toolchain is required to build the native HUD.
    exit /b 1
)
cargo build --release --manifest-path hud_rs\Cargo.toml
if errorlevel 1 exit /b 1
if not exist "hud_rs\target\release\fishao-hud-rs.exe" (
    echo Native HUD binary was not produced.
    exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv
    if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt PyInstaller==6.21.0
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean ^
  --distpath "dist\windows" --workpath "build\windows" scripts\FishaoMarket.spec
if errorlevel 1 exit /b 1
if not exist "dist\windows\FishaoMarket\fishao-hud-rs.exe" if not exist "dist\windows\FishaoMarket\_internal\fishao-hud-rs.exe" (
    echo Built package is missing fishao-hud-rs.exe.
    exit /b 1
)
exit /b 0
