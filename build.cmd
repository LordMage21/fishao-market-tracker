@echo off
setlocal
cd /d "%~dp0"
where cargo >nul 2>nul
if %errorlevel%==0 (
    if exist "hud_rs\Cargo.toml" (
        cargo build --release --manifest-path hud_rs\Cargo.toml
        if errorlevel 1 exit /b 1
    )
)
if not exist ".venv\Scripts\python.exe" (
    py -3 -m venv .venv
    if errorlevel 1 exit /b 1
)
".venv\Scripts\python.exe" -m pip install -r requirements.txt PyInstaller==6.21.0
if errorlevel 1 exit /b 1
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean ^
  --distpath "dist\windows" --workpath "build\windows" scripts\FishaoMarket.spec
exit /b %errorlevel%
