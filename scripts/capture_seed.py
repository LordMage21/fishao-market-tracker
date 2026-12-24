"""Refresh the bundled seed catalog from the wiki.

The seed is catalog-only by design: a fresh database starts without price
history, and estimates come from the bundled defaults (or a later Tracker
sync), not from a stale snapshot baked into the repository.
"""

from __future__ import annotations

from fishao_market.sources import fetch_catalog
from fishao_market.store import FORMAT, SEED_PATH, atomic_json, validate_backup


def main() -> None:
    names = fetch_catalog()
    seed = {
        "format": FORMAT,
        "catalog": [[fish_id, *names[fish_id]] for fish_id in sorted(names)],
        "estimates": [],
        "wiki_days": [],
        "observations": [],
        "settings": {"language": "cs"},
    }
    validate_backup(seed)
    atomic_json(SEED_PATH, seed)
    print(f"{len(names)} fish written to the seed catalog")


if __name__ == "__main__":
    main()
