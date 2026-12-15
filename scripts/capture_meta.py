"""Refresh bundled fish metadata (rarity, locations, rarity factors and baits)."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urljoin
from urllib.request import Request, urlopen

WIKI: str = "https://www.fishao.net"
OUTPUT: Path = Path(__file__).parent.parent / "fishao_market" / "fish_meta.json"
FACTORS: Path = Path(__file__).parent.parent / "fishao_market" / "fish_factors.json"
BAITS: Path = Path(__file__).parent.parent / "fishao_market" / "fish_baits.json"
SEED: Path = Path(__file__).parent.parent / "fishao_market" / "seed.json"
HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "cs,en;q=0.9",
}


def get(url: str) -> str:
    with urlopen(Request(url, headers=HEADERS), timeout=20) as response:
        return response.read().decode("utf-8", "replace")


def fetch() -> tuple[dict[int, list[int]], dict[int, float], dict[int, list[str]]]:
    page = get(f"{WIKI}/wiki/fish?lang=cz")
    core_path = re.search(r'href="(/_app/immutable/nodes/2\.[\w-]+\.js)"', page)
    if core_path is None:
        raise RuntimeError("The wiki catalog asset could not be located.")
    core = get(f"{WIKI}{core_path[1]}")
    for chunk in sorted(set(re.findall(r"\.\./chunks/[\w.-]+\.js", core))):
        body = get(urljoin(f"{WIKI}{core_path[1]}", chunk))
        if "fish:[" in body and "locations:" in body:
            break
    else:
        raise RuntimeError("The wiki catalog data could not be located.")

    start = body.index("fish:[") + len("fish:[")
    end = body.index("],locations:", start)
    block = body[start:end]
    loc_block = body[end + len("],locations:"):]
    levels = {}
    for lid, lock in re.findall(r"\{id:(\d+),name:`[^`]*`,lock:(null|\{[^}]*\})", loc_block):
        level = re.search(r"level:(\d+)", lock)
        levels[int(lid)] = int(level[1]) if level else 0

    result = {}
    factors = {}
    baits = {}
    positions = list(re.finditer(r"\{id:(\d+),name:`", block))
    for index, match in enumerate(positions):
        fish_id = int(match[1])
        segment = block[match.start():positions[index + 1].start() if index + 1 < len(positions) else len(block)]
        rating_match = re.search(r"rating:(\d+)", segment)
        if rating_match is None:
            raise RuntimeError(f"Missing rarity for fish {fish_id}.")
        rating = int(rating_match[1])
        factor_match = re.search(r"\bfactor:([0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?)", segment)
        factor = float(factor_match[1]) if factor_match else 1.0
        if not 0 < factor <= 1:
            raise RuntimeError(f"Invalid rarity factor for fish {fish_id}.")
        if factor < 1:
            factors[fish_id] = factor
        bait_match = re.search(r"baits:\[([^\]]*)\]", segment)
        keys = [value for value in re.findall(r"`([^`]+)`", bait_match[1])] if bait_match else []
        if any(not 0 < len(value) <= 40 for value in keys):
            raise RuntimeError(f"Invalid bait for fish {fish_id}.")
        if keys:
            baits[fish_id] = keys
        locs = re.search(r"locs:\[([^\]]*)\]", segment)
        ids = [int(value) for value in locs[1].split(",") if value.strip()] if locs else []
        # Lucky Raft (level 100) behaves as a base location in Tracker estimates.
        fish_levels = [0 if levels.get(loc, 0) == 100 else levels.get(loc, 0) for loc in ids]
        result[fish_id] = [rating, min(fish_levels) if fish_levels else 0]

    # The Greenland Shark is present in the seed but not in the current JS catalog.
    result.setdefault(1000, [5, 0])
    baits.setdefault(1000, ["monster"])
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    missing = sorted({row[0] for row in seed["catalog"]} - result.keys())
    if missing:
        raise RuntimeError(f"Metadata missing for fish IDs: {missing}")
    return result, factors, baits


def main() -> None:
    fish, factors, baits = fetch()
    captured = datetime.now(UTC).date().isoformat()
    output = {
        "format": 1,
        "source": f"{WIKI}/wiki/fish",
        "captured": captured,
        "fish": {str(fish_id): fish[fish_id] for fish_id in sorted(fish)},
    }
    OUTPUT.write_text(json.dumps(output, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    factor_output = {
        "format": 1,
        "source": f"{WIKI}/wiki/fish",
        "captured": captured,
        "fish": {str(fish_id): factors[fish_id] for fish_id in sorted(factors)},
    }
    FACTORS.write_text(json.dumps(factor_output, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    bait_output = {
        "format": 1,
        "source": f"{WIKI}/wiki/fish",
        "captured": captured,
        "fish": {str(fish_id): baits[fish_id] for fish_id in sorted(baits)},
    }
    BAITS.write_text(json.dumps(bait_output, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(f"{len(fish)} fish, {len(factors)} rarity factors and {len(baits)} bait lists written")


if __name__ == "__main__":
    main()
