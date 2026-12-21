#!/bin/sh
set -eu
cd "$(dirname "$0")"
if command -v cargo >/dev/null 2>&1 && [ -f "hud_rs/Cargo.toml" ]; then
    cargo build --release --manifest-path hud_rs/Cargo.toml
fi
venv="${FISHAO_BUILD_VENV:-.venv-linux}"
if [ ! -x "$venv/bin/python" ]; then
    "${PYTHON:-python3}" -m venv "$venv"
fi
# Always sync dependencies so a stale venv does not miss newly added packages.
"$venv/bin/python" -m pip install -r requirements.txt PyInstaller==6.21.0
mkdir -p build/linux
"$venv/bin/python" -m PyInstaller \
    --clean --noconfirm --distpath dist/linux --workpath build/linux scripts/FishaoMarket.spec
