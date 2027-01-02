"""Build a local external asset pack (fish thumbnails, HUD descriptors, zone maps).

Writes into the gitignored ``assets/`` directory by default::

    assets/
      fish_assets/
        <fish_id>.webp
        fish_icon_descriptors.bin
      map_assets/
        palm_island.webp
      manifest.json

No network access is performed: supply your own fish icon PNG folder via
``--icons`` (or ``--cache-dir``), a maps folder via ``--maps`` (or
``--maps-dir``), and/or a single Palm Island image via ``--palm-map``.
You can build fish assets, map assets, or both in a single run.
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
from fishao_market.assets import (  # noqa: E402
    ASSET_ROOT_DIRNAME, FISH_ASSETS_DIR, MAP_ASSETS_DIR, MAP_IMAGE_SUFFIXES,
)

DEFAULT_SEED: Path = Path("fishao_market/seed.json")
DEFAULT_CACHE_DIR: Path = Path("local_data/fish_icons")
DEFAULT_MAPS_DIR: Path = Path("local_data/maps")
DEFAULT_OUTPUT_DIR: Path = Path(ASSET_ROOT_DIRNAME)


def _save_map_image(source: Path, target_dir: Path, stem: str | None = None) -> Path:
    """Convert/copy one map image into ``target_dir`` as WebP."""
    target_dir.mkdir(parents=True, exist_ok=True)
    name = stem or source.stem
    if source.suffix.lower() == ".webp":
        target = target_dir / f"{name}.webp"
        target.write_bytes(source.read_bytes())
        return target
    from PIL import Image
    target = target_dir / f"{name}.webp"
    with Image.open(source) as img:
        img.save(target, format="WEBP", quality=90)
    return target


def _copy_optional_maps(
    maps_dir: Path | None,
    output_dir: Path,
    palm_map: Path | None = None,
) -> int:
    """Convert/copy optional user-supplied zone map images into ``<output>/map_assets/``."""
    target_dir = output_dir / MAP_ASSETS_DIR
    written = 0
    if maps_dir is not None and maps_dir.is_dir():
        sources = sorted(
            path for path in maps_dir.iterdir()
            if path.is_file() and path.suffix.lower() in MAP_IMAGE_SUFFIXES
        )
        for source in sources:
            _save_map_image(source, target_dir)
            written += 1
    if palm_map is not None:
        if not palm_map.is_file():
            raise ValueError(f"Palm Island map image not found: {palm_map}")
        _save_map_image(palm_map, target_dir, stem="palm_island")
        written += 1
    return written


def build_pack(
    seed: Path,
    cache_dir: Path | None,
    output_dir: Path,
    width: int = thumbs.DEFAULT_WIDTH,
    quality: int = thumbs.DEFAULT_QUALITY,
    maps_dir: Path | None = DEFAULT_MAPS_DIR,
    palm_map: Path | None = None,
) -> tuple[int, int]:
    """Write fish thumbnails/descriptors and/or map assets; return ``(fish_count, descriptor_bytes)``."""
    fish_count = 0
    total_bytes = 0
    descriptor_bytes = 0
    fish_out = output_dir / FISH_ASSETS_DIR

    if cache_dir is not None:
        fish_ids = icons.load_seed_fish_ids(seed)
        missing_png = [
            fish_id for fish_id in fish_ids if not (cache_dir / f"{fish_id}.png").is_file()
        ]
        if missing_png:
            raise ValueError(f"Missing cached PNGs in {cache_dir}: {missing_png[:20]}")
        thumb_missing, total_bytes = thumbs.build_thumbnails(
            fish_ids, cache_dir, fish_out, width, quality
        )
        if thumb_missing:
            raise ValueError(f"Missing thumbnails: {thumb_missing[:20]}")
        records, cache_missing = icons.build_descriptors_from_cache(fish_ids, cache_dir)
        if cache_missing:
            raise ValueError(f"Missing descriptors for: {cache_missing[:20]}")
        payload = icons.pack_fmd3(records)
        output_dir.mkdir(parents=True, exist_ok=True)
        fish_out.mkdir(parents=True, exist_ok=True)
        (fish_out / icons.DEFAULT_OUTPUT.name).write_bytes(payload)
        fish_count = len(fish_ids)
        descriptor_bytes = len(payload)

    map_count = _copy_optional_maps(maps_dir, output_dir, palm_map=palm_map)
    if fish_count == 0 and map_count == 0:
        raise ValueError("No fish icons or map images found to package.")

    output_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = output_dir / "manifest.json"
    manifest: dict[str, object] = {}
    if manifest_path.is_file():
        try:
            loaded = json.loads(manifest_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                manifest = loaded
        except (OSError, ValueError):
            manifest = {}
    manifest["format"] = 2
    if fish_count > 0:
        manifest["fish_count"] = fish_count
        manifest["thumbnail_bytes"] = total_bytes
        manifest["descriptor_bytes"] = descriptor_bytes
        manifest["has_descriptors"] = True
    if map_count > 0:
        manifest["map_count"] = len(list((output_dir / MAP_ASSETS_DIR).glob("*.webp")))
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return fish_count, descriptor_bytes


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build a local external asset pack (fish_assets/ and map_assets/, no network)."
    )
    parser.add_argument("--seed", type=Path, default=DEFAULT_SEED)
    parser.add_argument(
        "--icons", "--cache-dir", dest="cache_dir", type=Path, default=None,
        help="Folder containing <fish_id>.png icons (defaults to local_data/fish_icons when no map-only flag is used).",
    )
    parser.add_argument(
        "--maps", "--maps-dir", dest="maps_dir", type=Path, default=None,
        help="Folder containing zone map images (e.g. palm_island.png/jpg/webp).",
    )
    parser.add_argument(
        "--palm-map", type=Path, default=None,
        help="Path to a single Palm Island map image (saved as map_assets/palm_island.webp).",
    )
    parser.add_argument(
        "-o", "--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR,
        help="Output asset root directory (default: assets).",
    )
    parser.add_argument("--width", type=int, default=thumbs.DEFAULT_WIDTH)
    parser.add_argument("--quality", type=int, default=thumbs.DEFAULT_QUALITY)
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    args = _parse_args(argv)
    if args.width <= 0 or not 1 <= args.quality <= 100:
        print("Error: width must be > 0 and quality in 1..100.", file=sys.stderr)
        return 2
    cache_dir: Path | None = args.cache_dir
    maps_dir: Path | None = args.maps_dir
    if cache_dir is None and maps_dir is None and args.palm_map is None:
        if DEFAULT_CACHE_DIR.is_dir():
            cache_dir = DEFAULT_CACHE_DIR
        if DEFAULT_MAPS_DIR.is_dir():
            maps_dir = DEFAULT_MAPS_DIR
    elif maps_dir is None and args.palm_map is None and DEFAULT_MAPS_DIR.is_dir():
        maps_dir = DEFAULT_MAPS_DIR
    try:
        count, payload_bytes = build_pack(
            args.seed, cache_dir, args.output_dir, args.width, args.quality,
            maps_dir=maps_dir, palm_map=args.palm_map,
        )
    except (OSError, ValueError) as exc:
        print(f"ERROR building asset pack: {exc}", file=sys.stderr)
        return 1
    print(f"Built asset pack in {args.output_dir}: {count} fish, {payload_bytes} descriptor bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
