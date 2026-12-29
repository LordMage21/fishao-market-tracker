"""Build a complete local external fish asset pack from cached PNGs.

The pack is written outside the public repository, by default to
``local_data/fish_assets/``::

    fish_assets/
      fish/<fish_id>.webp
      fish_icon_descriptors.bin
      manifest.json

No network access is performed; the maintainer supplies PNGs in the gitignored
``local_data/fish_icons/`` cache. The application can then select this folder
in Settings.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from pathlib import Path

ROOT: Path = Path(__file__).resolve().parent.parent
SCRIPT_DIR: Path = Path(__file__).resolve().parent
for entry in (str(ROOT), str(SCRIPT_DIR)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import capture_fish_icons as icons  # noqa: E402
import make_fish_thumbnails as thumbs  # noqa: E402
from fishao_market.assets import FISH_DIR  # noqa: E402

DEFAULT_SEED: Path = Path("fishao_market/seed.json")
DEFAULT_CACHE_DIR: Path = Path("local_data/fish_icons")
DEFAULT_OUTPUT_DIR: Path = Path("local_data/fish_assets")


def build_pack(
    seed: Path,
    cache_dir: Path,
    output_dir: Path,
    width: int = thumbs.DEFAULT_WIDTH,
    quality: int = thumbs.DEFAULT_QUALITY,
) -> tuple[int, int]:
    """Write thumbnails, descriptors and manifest; return ``(fish_count, descriptor_bytes)``."""
    fish_ids = icons.load_seed_fish_ids(seed)
    missing_png = [fish_id for fish_id in fish_ids if not (cache_dir / f"{fish_id}.png").is_file()]
    if missing_png:
        raise ValueError(f"Missing cached PNGs in {cache_dir}: {missing_png[:20]}")
    thumb_missing, total_bytes = thumbs.build_thumbnails(
        fish_ids, cache_dir, output_dir / FISH_DIR, width, quality
    )
    if thumb_missing:
        raise ValueError(f"Missing thumbnails: {thumb_missing[:20]}")
    records, cache_missing = icons.build_descriptors_from_cache(fish_ids, cache_dir)
    if cache_missing:
        raise ValueError(f"Missing descriptors for: {cache_missing[:20]}")
    payload = icons.pack_fmd3(records)
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / FISH_DIR).mkdir(parents=True, exist_ok=True)
    (output_dir / icons.DEFAULT_OUTPUT.name).write_bytes(payload)
    manifest = {
        "format": 1,
        "fish_count": len(fish_ids),
        "thumbnail_bytes": total_bytes,
        "descriptor_bytes": len(payload),
        "has_descriptors": True,
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return len(fish_ids), len(payload)


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a local external fish asset pack from cached PNGs (no network)."
    )
    parser.add_argument("--seed", type=Path, default=DEFAULT_SEED)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--width", type=int, default=thumbs.DEFAULT_WIDTH)
    parser.add_argument("--quality", type=int, default=thumbs.DEFAULT_QUALITY)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    args = _parse_args(argv)
    if args.width <= 0 or not 1 <= args.quality <= 100:
        print("Error: width must be > 0 and quality in 1..100.", file=sys.stderr)
        return 2
    try:
        count, payload_bytes = build_pack(
            args.seed, args.cache_dir, args.output_dir, args.width, args.quality
        )
    except (OSError, ValueError) as exc:
        print(f"ERROR building asset pack: {exc}", file=sys.stderr)
        return 1
    print(f"Built asset pack in {args.output_dir}: {count} fish, {payload_bytes} descriptor bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
