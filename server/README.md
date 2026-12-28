# FISHAO Market Sync Server (C++20)

Lightweight, high-throughput **C++20** synchronization server for FISHAO Market.
It fetches daily market prices, catalog updates, and Tracker data from public
upstream sources on a respectful UTC schedule, stores canonical history in
SQLite (WAL mode), and serves desktop clients directly from an **immutable,
pre-compressed in-memory cache** over a multi-worker `epoll` (`SO_REUSEPORT`)
HTTP/1.1 server.

## Performance Architecture

- **Zero SQLite access on the HTTP hot path:** Whenever data changes, the server
  bumps a monotonic `revision`, pre-serializes and pre-gzips `/api/v1/ping`,
  `/api/v1/sync` (full snapshot), and the last 30 incremental deltas
  (`/api/v1/sync?since=<rev>`), and atomically swaps in a new immutable
  `PublishedState`.
- **Zero-copy response writes (`writev`):** Worker threads serve requests directly
  out of the shared pre-gzipped RAM buffer with HTTP/1.1 keep-alive, `ETag`, and
  instant `304 Not Modified` responses (~100 bytes on the wire when up to date).
- **Hardened:** Bounded request headers (8 KB), read/write/keep-alive timeouts,
  per-IP token-bucket rate limiter (with `--trust-proxy` support for
  `CF-Connecting-IP` / `X-Forwarded-For` from loopback), read-only public API
  (`GET`/`HEAD` only), unprivileged `fishao-sync` systemd user bound to
  `127.0.0.1:8080` behind Cloudflare Tunnel (HTTPS).

## Public HTTP API

| Endpoint | Description |
|---|---|
| `GET /health` | Liveness check (`ok`, `revision`, `last_wiki_day`, `uptime_sec`). |
| `GET /api/v1/ping` | Lightweight metadata & revision check (`ETag`, `304`, gzip). |
| `GET /api/v1/sync` | Full canonical snapshot (catalog + metadata + estimates + wiki days + history). |
| `GET /api/v1/sync?since=<rev>` | `304 Not Modified` if up to date, compact incremental delta if within the last 30 revisions, otherwise full snapshot. |
| `GET /api/v1/pricing` | Combined pricing/defaults JSON (`price_defaults`, `bait_multipliers`, `location_multipliers`, `exceptions`; `ETag`, `304`, gzip, hot-reloaded). |

## Pricing JSON Files

The server does not keep its own copies of pricing defaults. `install.sh` seeds `--pricing-dir` (default: `<db-dir>/pricing`, `/var/lib/fishao-sync/pricing` in production) from the single source of truth in `fishao_market/`:

- `price_defaults.json` — from `fishao_market/defaults/price_defaults.json` (formula constants + `stats_from`)
- `bait_multipliers.json` — from `fishao_market/defaults/bait_multipliers.json` (per-bait `factors`)
- `location_multipliers.json` — from `fishao_market/defaults/location_multipliers.json` (per-location `locations`)
- `fish_exceptions.json` — from `fishao_market/fish_exceptions.json` (system exceptions)

The endpoint wraps valid sections in `{"format":1,"kind":"fishao-market-pricing",...}`. Edits on disk are validated and hot-reloaded into RAM automatically within ~2 seconds without restarting the service; invalid edits are ignored so the last valid snapshot stays online.

## Build & Test (Linux)

Dependencies on Ubuntu/Debian:
```sh
sudo apt-get update
sudo apt-get install -y g++ cmake libsqlite3-dev libcurl4-openssl-dev zlib1g-dev
```

Compile and run the unit & HTTP integration tests:
```sh
cmake -S server -B server/build -DCMAKE_BUILD_TYPE=Release
cmake --build server/build --parallel
ctest --test-dir server/build --output-on-failure
```

## Production Deployment (`systemd`)

```sh
sh server/deploy/install.sh
```

The deploy script seeds an empty database from the catalog-only
`fishao_market/seed.json`; the scheduler fills daily prices and Tracker data
afterwards. See [deploy/fishao-sync.service](deploy/fishao-sync.service) for the
hardened service unit.
