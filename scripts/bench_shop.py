"""Micro-benchmark for the shop detector, row splitter and fast-path signatures.

Run from the repository root:

    python scripts/bench_shop.py
    python scripts/bench_shop.py path/to/shop.png

The fixture is a real 7-row shop capture.  OCR is warmed up first so the model
load time does not hide the per-frame cost.
"""

from __future__ import annotations

import argparse
import inspect
import json
import statistics
import sys
import time
from collections.abc import Callable
from pathlib import Path

import numpy as np
from PIL import Image

ROOT: Path = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fishao_market.shop import (
    FishMatcher,
    RapidOcrEngine,
    RecognizedRow,
    detect_shop_geometry,
    extract_rows_with_ocr,
    list_grid,
    list_signature,
    list_value_edges,
    segment_shop_rows,
    title_grid,
)
from fishao_market.shop.ocr import (
    RowOcrCache,
    _crop_digest,
    _import_cv2,
    _row_name_raw_crop,
    _row_price_raw_crop,
)
from fishao_market.store import Fish

DEFAULT_FIXTURE: Path = ROOT / "tests" / "fixtures" / "shop-new-7rows.png"


def _catalog() -> list[Fish]:
    seed = json.loads((ROOT / "fishao_market" / "seed.json").read_text(encoding="utf-8"))
    return [Fish(row[0], row[1], row[2], None, None, None, 0, None) for row in seed["catalog"]]


def _measure(label: str, fn: Callable[[], object], repeats: int) -> None:
    samples: list[float] = []
    for _ in range(repeats):
        started = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - started) * 1000.0)
    print(
        f"| {label} | {statistics.median(samples):.3f} | "
        f"{min(samples):.3f} | {max(samples):.3f} |"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("fixture", nargs="?", type=Path, default=DEFAULT_FIXTURE)
    args = parser.parse_args()
    rgb = np.asarray(Image.open(args.fixture).convert("RGB"))
    print(f"fixture: {args.fixture} ({rgb.shape[1]}x{rgb.shape[0]})")
    print()
    print("| measurement | median ms | min ms | max ms |")
    print("|---|---:|---:|---:|")

    geom = detect_shop_geometry(rgb)
    if geom is None:
        raise SystemExit("fixture was not detected as a shop")
    rows = segment_shop_rows(rgb, geom)
    _measure("detect_shop_geometry", lambda: detect_shop_geometry(rgb), 40)
    if "include_thumbnails" in inspect.signature(segment_shop_rows).parameters:
        _measure(
            "segment_shop_rows (overlay, no thumbs)",
            lambda: segment_shop_rows(rgb, geom, include_thumbnails=False),
            40,
        )
        _measure(
            "segment_shop_rows (side_panel, thumbs)",
            lambda: segment_shop_rows(rgb, geom, include_thumbnails=True),
            40,
        )
    else:
        _measure("segment_shop_rows", lambda: segment_shop_rows(rgb, geom), 40)
    _measure("frame fast-path grids", lambda: (list_grid(rgb, geom), title_grid(rgb, geom)), 40)
    _measure("list_signature", lambda: list_signature(rgb, geom), 40)
    _measure(
        "list_value_edges",
        lambda: list_value_edges(rgb, geom, rows),
        40,
    )

    ocr = RapidOcrEngine()
    matcher = FishMatcher(_catalog())
    print(f"FishMatcher rapidfuzz: {matcher.use_rapidfuzz}")
    _measure(
        "FishMatcher.match (garbled Czech fuzzy name)",
        lambda: matcher.match("Hlavacovec Gernoplouty"),
        40,
    )
    first = extract_rows_with_ocr(rgb, geom, rows, ocr, matcher)
    print()
    print(f"recognized rows: {len(first)}")
    _measure(
        "extract_rows_with_ocr (warm, uncached)",
        lambda: extract_rows_with_ocr(rgb, geom, rows, ocr, matcher),
        5,
    )

    # Cached variants: prime the cache with the unmodified frame first.
    cache = RowOcrCache()
    extract_rows_with_ocr(rgb, geom, rows, ocr, matcher, cache=cache)
    _measure(
        "extract_rows_with_ocr (cached, all 7 rows hit)",
        lambda: extract_rows_with_ocr(rgb, geom, rows, ocr, matcher, cache=cache),
        20,
    )

    changed = rgb.copy()
    if len(rows) > 1:
        lb = geom.list_box
        target = rows[1]
        rr = target.row_rect
        # Tint (not black-out) the changed row: pixels differ so the cache
        # misses, but OCR still reads the same fish/price without falling
        # back to the slow full detector on an unreadable crop.
        y0 = lb.y + rr.y + int(rr.height * 0.04)
        y1 = lb.y + rr.y + max(6, int(rr.height * 0.58))
        x0 = lb.x + rr.x + int(rr.width * 0.235)
        x1 = lb.x + rr.x + int(rr.width * 0.595)
        changed[y0:y1, x0:x1] = np.clip(
            changed[y0:y1, x0:x1].astype(np.int16) + 8, 0, 255
        ).astype(changed.dtype)
        if target.price_box is not None:
            pb = target.price_box
            region = changed[lb.y + pb.y:lb.y + pb.bottom, lb.x + pb.x:lb.x + pb.right]
            changed[lb.y + pb.y:lb.y + pb.bottom, lb.x + pb.x:lb.x + pb.right] = np.clip(
                region.astype(np.int16) + 8, 0, 255
            ).astype(changed.dtype)
        changed_name_digest = _crop_digest(_row_name_raw_crop(changed, lb, target))
        changed_price_digest = _crop_digest(_row_price_raw_crop(changed, lb, target))

        def _one_row_changed() -> list[RecognizedRow]:
            # Re-evict the changed row so every repeat re-OCRs exactly that row.
            cache.name_cache.pop(changed_name_digest, None)
            cache.price_cache.pop(changed_price_digest, None)
            return extract_rows_with_ocr(
                changed, geom, rows, ocr, matcher, cache=cache
            )

        _measure(
            "extract_rows_with_ocr (cached, 1 row changed)",
            _one_row_changed,
            5,
        )

    bgra = np.dstack([rgb, np.full(rgb.shape[:2] + (1,), 255, dtype=rgb.dtype)])
    cv2 = _import_cv2()
    if cv2 is not None:
        _measure(
            "BGRA -> RGB (cv2)",
            lambda: cv2.cvtColor(bgra, cv2.COLOR_BGRA2RGB),
            20,
        )
    _measure(
        "BGRA -> RGB (numpy)",
        lambda: bgra[:, :, [2, 1, 0]].copy(),
        20,
    )


if __name__ == "__main__":
    main()
