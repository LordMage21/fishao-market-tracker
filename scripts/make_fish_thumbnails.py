"""Build bundled 160 px WebP fish thumbnails from the local Wiki PNG cache.

The source PNGs stay in the gitignored ``local_data/fish_icons`` cache; only the
compact WebP thumbnails under ``fishao_market/ui/assets/fish/`` are committed and
packaged into the application (offline, no runtime downloads).

Example usage:

    python3 scripts/make_fish_thumbnails.py
    python3 scripts/make_fish_thumbnails.py --download --delay 0.05
"""

from __future__ import annotations

import argparse
import io
import sys
from collections.abc import Sequence
from pathlib import Path

from PIL import Image

ROOT: Path = Path(__file__).resolve().parent.parent
SCRIPT_DIR: Path = Path(__file__).resolve().parent
for entry in (str(ROOT), str(SCRIPT_DIR)):
    if entry not in sys.path:
        sys.path.insert(0, entry)

import capture_fish_icons as icons  # noqa: E402

DEFAULT_SEED: Path = Path("fishao_market/seed.json")
DEFAULT_CACHE_DIR: Path = Path("local_data/fish_icons")
DEFAULT_OUTPUT_DIR: Path = Path("fishao_market/ui/assets/fish")
DEFAULT_WIDTH: int = 160
DEFAULT_QUALITY: int = 85


def build_thumbnail_bytes(source: Path, width: int, quality: int) -> bytes:
    """Crop a Wiki PNG to its alpha bbox, resize to ``width`` and encode WebP."""
    with Image.open(source) as image:
        rgba = image.convert("RGBA")
    alpha = rgba.getchannel("A").point(lambda value: 255 if value > icons.ALPHA_THRESHOLD else 0)
    bbox = alpha.getbbox()
    if bbox is not None:
        rgba = rgba.crop(bbox)
    if rgba.width > width:
        height = max(1, round(rgba.height * width / rgba.width))
        rgba = rgba.resize((width, height), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    rgba.save(buffer, format="WEBP", quality=quality, method=6)
    return buffer.getvalue()


def make_thumbnail(source: Path, target: Path, width: int, quality: int) -> bytes:
    """Crop to the alpha bbox, resize to ``width`` and save a WebP thumbnail."""
    payload = build_thumbnail_bytes(source, width, quality)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(payload)
    return payload


def build_thumbnails(
    fish_ids: Sequence[int],
    cache_dir: Path,
    output_dir: Path,
    width: int,
    quality: int,
) -> tuple[list[int], int]:
    """Write thumbnails for all cached IDs; return ``(missing_ids, total_bytes)``."""
    missing = [fish_id for fish_id in fish_ids if not (cache_dir / f"{fish_id}.png").is_file()]
    if missing:
        return missing, 0
    total = 0
    for fish_id in fish_ids:
        source = cache_dir / f"{fish_id}.png"
        target = output_dir / f"{fish_id}.webp"
        total += len(make_thumbnail(source, target, width, quality))
    return [], total


def _parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Build bundled WebP fish thumbnails from the local Wiki PNG cache."
    )
    parser.add_argument("--seed", type=Path, default=DEFAULT_SEED)
    parser.add_argument("--cache-dir", type=Path, default=DEFAULT_CACHE_DIR)
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR)
    parser.add_argument("--width", type=int, default=DEFAULT_WIDTH)
    parser.add_argument("--quality", type=int, default=DEFAULT_QUALITY)
    parser.add_argument("--delay", type=float, default=0.30)
    parser.add_argument("--download", action="store_true", help="Download missing Wiki PNGs first.")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entry point."""
    args = _parse_args(argv)
    if args.width <= 0 or not 1 <= args.quality <= 100:
        print("Error: width must be > 0 and quality in 1..100.", file=sys.stderr)
        return 2
    fish_ids = icons.load_seed_fish_ids(args.seed)
    if args.download:
        try:
            icons.harvest_icons(fish_ids, args.cache_dir, args.delay)
        except icons.HarvestAbortError as exc:
            print(f"ABORTED (thumbnails untouched): {exc}", file=sys.stderr)
            return 1
    missing, total = build_thumbnails(
        fish_ids, args.cache_dir, args.output_dir, args.width, args.quality
    )
    if missing:
        print(
            f"ERROR: {len(missing)} cached PNGs missing in {args.cache_dir}: {missing[:20]}",
            file=sys.stderr,
        )
        return 1
    print(
        f"Wrote {len(fish_ids)} thumbnails to {args.output_dir}: "
        f"{total} bytes ({total / 1024.0:.1f} KiB)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
