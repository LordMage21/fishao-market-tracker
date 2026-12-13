"""Micro-benchmark for the shop detector, row splitter and fast-path signatures.

Run from the repository root:

    python scripts/bench_shop.py
    python scripts/bench_shop.py path/to/shop.png

The fixture is a real 7-row shop capture.  OCR is warmed up first so the model
load time does not hide the per-frame cost.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fishao_market.shop import (
    FishMatcher,
    RapidOcrEngine,
    detect_shop_geometry,
    extract_rows_with_ocr,
    list_grid,
    list_signature,
    list_value_edges,
    segment_shop_rows,
    title_grid,
)
from fishao_market.store import Fish

DEFAULT_FIXTURE = ROOT / "tests" / "fixtures" / "shop-new-7rows.png"


def _catalog() -> list[Fish]:
    seed = json.loads((ROOT / "fishao_market" / "seed.json").read_text(encoding="utf-8"))
    return [Fish(row[0], row[1], row[2], None, None, None, 0, None) for row in seed["catalog"]]


def _measure(label: str, fn, repeats: int) -> None:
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
    first = extract_rows_with_ocr(rgb, geom, rows, ocr, matcher)
    print()
    print(f"recognized rows: {len(first)}")
    _measure(
        "extract_rows_with_ocr (warm)",
        lambda: extract_rows_with_ocr(rgb, geom, rows, ocr, matcher),
        5,
    )


if __name__ == "__main__":
    main()
