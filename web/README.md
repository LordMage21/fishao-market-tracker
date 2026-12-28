# FISHAO Market — Statický web (`fishao.kvalitak.me`)

Lehká statická prezentační a download stránka (čisté HTML + CSS + vanilla JS bez build kroku) s tmavým výchozím rozhraním a přepínačem na světlé téma, přepínačem `CZ / EN`, 3D perspektivní ukázkou s 5 záložkami (aplikace + 4 styly herního HUD overlaye) a živým stavem sync serveru.

## Lokální náhled

```sh
python3 -m http.server -d web 8081
```

Poté otevři `http://127.0.0.1:8081`.

## Nasazení na Oracle server vedle `fishao-sync-server`

C++20 sync server zůstává beze změny na `127.0.0.1:8080`. Statický web z `web/` stačí servírovat lehkým web serverem (např. Caddy nebo Nginx na `127.0.0.1:8081`) a v konfiguraci Cloudflare Tunnelu (nebo přímo v Caddy) směrovat:

- `/api/*` a `/health` → `http://127.0.0.1:8080` (`fishao-sync-server`)
- vše ostatní (`/*`) → `http://127.0.0.1:8081` (složka `web/`)

## Vydání nové verze ke stažení

1. Nahraj výsledné soubory do `web/downloads/`:
   - Windows: `FishaoMarket-Setup-<verze>.exe`
   - Linux: `FishaoMarket-<verze>-x86_64.AppImage`
2. V `web/downloads/latest.json` nastav `available: true`, velikost, SHA-256 a záznam do `changelog`.
