#!/usr/bin/env sh
set -eu

# Deploy static FISHAO Market website to /var/www/fishao-market on Ubuntu/Debian
# behind nginx-light (127.0.0.1:8081) and Cloudflare Tunnel.

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname "$0")" && pwd)"
WEB_SRC="$(CDPATH= cd -- "${SCRIPT_DIR}/.." && pwd)"
WEB_DEST="/var/www/fishao-market"
NGINX_SITE="/etc/nginx/sites-available/fishao-web"
NGINX_ENABLED="/etc/nginx/sites-enabled/fishao-web"

echo "[1/4] Ensuring nginx is installed..."
if ! command -v nginx >/dev/null 2>&1; then
    sudo apt-get update -qq
    sudo apt-get install -y -qq nginx-light
fi

echo "[2/4] Syncing static website files to ${WEB_DEST}..."
sudo mkdir -p "${WEB_DEST}/assets" "${WEB_DEST}/downloads"
sudo install -m 0644 "${WEB_SRC}/index.html" "${WEB_SRC}/styles.css" "${WEB_SRC}/app.js" "${WEB_DEST}/"
sudo install -m 0644 "${WEB_SRC}/assets/"* "${WEB_DEST}/assets/"
if [ ! -f "${WEB_DEST}/downloads/latest.json" ]; then
    sudo install -m 0644 "${WEB_SRC}/downloads/latest.json" "${WEB_DEST}/downloads/latest.json"
fi
sudo chown -R www-data:www-data "${WEB_DEST}"

echo "[3/4] Installing Nginx site config (127.0.0.1:8081)..."
sudo install -m 0644 "${SCRIPT_DIR}/fishao-web.nginx.conf" "${NGINX_SITE}"
sudo rm -f /etc/nginx/sites-enabled/default
sudo ln -sf "${NGINX_SITE}" "${NGINX_ENABLED}"
sudo nginx -t
sudo systemctl enable --now nginx
sudo systemctl reload nginx

echo "[4/4] Verifying local static server on 127.0.0.1:8081..."
curl -fsSI http://127.0.0.1:8081/ | head -n 5
echo "Done! Static site is serving on 127.0.0.1:8081."
