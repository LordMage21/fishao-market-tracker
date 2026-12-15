"""Optional maintainer task: refresh the offline snapshot from public sources."""

from __future__ import annotations

from fishao_market.sources import fetch_catalog, fetch_estimates, fetch_market
from fishao_market.store import FORMAT, RARITY_PRICE_KEY, SEED_PATH, atomic_json, validate_backup


def main() -> None:
    names = fetch_catalog()
    ids = set(names)
    estimates = fetch_estimates(ids)
    wiki = fetch_market(ids)
    seed = {
        "format": FORMAT,
        "catalog": [[fish_id, *names[fish_id]] for fish_id in sorted(ids)],
        "estimates": [[fish_id, *estimates.prices[fish_id]] for fish_id in sorted(ids)],
        "wiki_days": [[wiki.day, wiki.recorded_at]],
        "observations": [
            [fish_id, wiki.day, shiny, price, "wiki", wiki.recorded_at]
            for fish_id in sorted(ids) for shiny, price in enumerate(wiki.prices[fish_id])
        ],
        "settings": {"language": "cs", "estimates_at": estimates.recorded_at, RARITY_PRICE_KEY: "1"},
    }
    validate_backup(seed)
    atomic_json(SEED_PATH, seed)
    print(f"{len(ids)} fish, {len(estimates.prices)} estimates, wiki snapshot {wiki.day}")


if __name__ == "__main__":
    main()
