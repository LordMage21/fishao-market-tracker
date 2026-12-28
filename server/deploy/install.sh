#!/usr/bin/env sh
set -eu

# Build and install fishao-sync-server as a systemd service on Ubuntu/Debian.
# Run from the repository root with sudo privileges.

REPO_ROOT="$(CDPATH= cd -- "$(dirname "$0")/../.." && pwd)"
BUILD_DIR="${REPO_ROOT}/server/build"
BIN_DEST="/usr/local/bin/fishao-sync-server"
DATA_DIR="/var/lib/fishao-sync"
SERVICE_DEST="/etc/systemd/system/fishao-sync.service"

echo "[1/5] Building fishao-sync-server (Release)..."
cmake -S "${REPO_ROOT}/server" -B "${BUILD_DIR}" -DCMAKE_BUILD_TYPE=Release
cmake --build "${BUILD_DIR}" --parallel
ctest --test-dir "${BUILD_DIR}" --output-on-failure

echo "[2/5] Creating dedicated service user and data directory..."
if ! id -u fishao-sync >/dev/null 2>&1; then
    sudo useradd --system --no-create-home --shell /usr/sbin/nologin fishao-sync
fi
sudo mkdir -p "${DATA_DIR}" "${DATA_DIR}/pricing"
sudo chown -R fishao-sync:fishao-sync "${DATA_DIR}"
sudo chmod 0750 "${DATA_DIR}" "${DATA_DIR}/pricing"

# Seed standalone pricing JSON files only if missing so operator edits are preserved on upgrade.
if [ ! -f "${DATA_DIR}/pricing/custom_estimate.json" ] && [ -f "${REPO_ROOT}/server/defaults/custom_estimate.json" ]; then
    sudo install -o fishao-sync -g fishao-sync -m 0644 \
        "${REPO_ROOT}/server/defaults/custom_estimate.json" \
        "${DATA_DIR}/pricing/custom_estimate.json"
fi
if [ ! -f "${DATA_DIR}/pricing/bait_multipliers.json" ] && [ -f "${REPO_ROOT}/fishao_market/defaults/bait_multipliers.json" ]; then
    sudo install -o fishao-sync -g fishao-sync -m 0644 \
        "${REPO_ROOT}/fishao_market/defaults/bait_multipliers.json" \
        "${DATA_DIR}/pricing/bait_multipliers.json"
fi
if [ ! -f "${DATA_DIR}/pricing/location_multipliers.json" ] && [ -f "${REPO_ROOT}/fishao_market/defaults/location_multipliers.json" ]; then
    sudo install -o fishao-sync -g fishao-sync -m 0644 \
        "${REPO_ROOT}/fishao_market/defaults/location_multipliers.json" \
        "${DATA_DIR}/pricing/location_multipliers.json"
fi

echo "[3/5] Installing binary and seeding database if empty..."
sudo systemctl stop fishao-sync.service 2>/dev/null || true
sudo install -m 0755 "${BUILD_DIR}/fishao-sync-server" "${BIN_DEST}"
if [ -f "${REPO_ROOT}/fishao_market/seed.json" ]; then
    sudo -u fishao-sync "${BIN_DEST}" \
        --db "${DATA_DIR}/fishao_server.sqlite3" \
        --seed "${REPO_ROOT}/fishao_market/seed.json" \
        --meta-dir "${REPO_ROOT}/fishao_market" \
        --sync-only
fi

echo "[4/5] Installing systemd unit..."
sudo install -m 0644 "${REPO_ROOT}/server/deploy/fishao-sync.service" "${SERVICE_DEST}"
sudo systemctl daemon-reload
sudo systemctl enable --now fishao-sync.service

echo "[5/5] Verifying local health endpoint..."
sleep 1
curl -fsS http://127.0.0.1:8080/health
echo ""
echo "Done! Server listens on 127.0.0.1:8080 behind Cloudflare Tunnel (HTTPS)."
