#!/bin/sh
# Build a self-contained Linux AppImage from the PyInstaller onedir output.
#
# Usage: scripts/make_appimage.sh [version]
# Env:
#   DIST_DIR      PyInstaller onedir folder (default: dist/linux/FishaoMarket)
#   APPIMAGETOOL  path to appimagetool (default: downloaded to local_data/)
#   OUT_DIR       output folder (default: dist/release)
set -eu

ROOT="$(CDPATH= cd -- "$(dirname "$0")/.." && pwd)"
VERSION="${1:-}"
if [ -z "$VERSION" ]; then
    VERSION="$(cd "$ROOT" && python3 -c 'from fishao_market import __version__; print(__version__)')"
fi

DIST_DIR="${DIST_DIR:-$ROOT/dist/linux/FishaoMarket}"
OUT_DIR="${OUT_DIR:-$ROOT/dist/release}"
ARCH="${ARCH:-x86_64}"
APPDIR="${APPDIR:-$ROOT/build/appimage/AppDir}"
TOOL="${APPIMAGETOOL:-$ROOT/local_data/appimagetool-$ARCH.AppImage}"
OUT="$OUT_DIR/FishaoMarket-$VERSION-$ARCH.AppImage"

if [ ! -x "$DIST_DIR/FishaoMarket" ]; then
    echo "error: $DIST_DIR/FishaoMarket not found; run PyInstaller first" >&2
    exit 1
fi

rm -rf "$APPDIR"
mkdir -p "$APPDIR" "$OUT_DIR"
cp -a "$DIST_DIR/." "$APPDIR/"

cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/FishaoMarket" "$@"
EOF
chmod +x "$APPDIR/AppRun"

cat > "$APPDIR/fishao-market.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=FISHAO Market
Comment=Offline fish price journal and in-game HUD for FISHAO
Exec=FishaoMarket
Icon=fishao-market
Terminal=false
Categories=Game;Utility;
X-AppImage-Version=$VERSION
EOF

ICON="$ROOT/fishao_market/ui/assets/app-icon.png"
cp "$ICON" "$APPDIR/fishao-market.png"
cp "$ICON" "$APPDIR/.DirIcon"
cp "$ROOT/LICENSE" "$APPDIR/LICENSE"
cp "$ROOT/NOTICE" "$APPDIR/NOTICE"

if [ ! -x "$TOOL" ]; then
    mkdir -p "$(dirname "$TOOL")"
    URL="https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-$ARCH.AppImage"
    echo "Downloading appimagetool: $URL"
    if command -v curl >/dev/null 2>&1; then
        curl -fsSL "$URL" -o "$TOOL"
    elif command -v wget >/dev/null 2>&1; then
        wget -q "$URL" -O "$TOOL"
    else
        echo "error: curl or wget is required to download appimagetool" >&2
        exit 1
    fi
    chmod +x "$TOOL"
fi

# appimagetool is itself an AppImage; extract-and-run avoids requiring FUSE on CI.
APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" --no-appstream "$APPDIR" "$OUT"
echo "Built $OUT"
