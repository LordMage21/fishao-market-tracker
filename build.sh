#!/bin/sh
set -eu
cd "$(dirname "$0")"
if ! command -v cargo >/dev/null 2>&1; then
    echo "Rust toolchain is required to build the native HUD." >&2
    exit 1
fi
cargo build --release --manifest-path hud_rs/Cargo.toml
if [ ! -x "hud_rs/target/release/fishao-hud-rs" ]; then
    echo "Native HUD binary was not produced or is not executable." >&2
    exit 1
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
if [ ! -x "dist/linux/FishaoMarket/fishao-hud-rs" ] && [ ! -x "dist/linux/FishaoMarket/_internal/fishao-hud-rs" ]; then
    echo "Built package is missing an executable fishao-hud-rs." >&2
    exit 1
fi
