"""Passive Fishmarket shop detection, OCR and floating HUD support."""

from __future__ import annotations

from .analyzer import HudRow, build_hud_rows
from .detector import (
    DetectedRow,
    Rect,
    ShopGeometry,
    detect_shop_geometry,
    frame_grid,
    grids_similar,
    is_shop_title,
    list_content_hash,
    list_grid,
    list_signature,
    list_value_edges,
    segment_shop_rows,
    title_grid,
)
from .layout import (
    HUD_STYLES,
    HUD_STYLE_CORNER_GAUGE,
    HUD_STYLE_FLOATING_TABS,
    HUD_STYLE_INLINE_PILLS,
    HUD_STYLE_SIDE_PANEL,
    compute_hud_rect,
)
from .ocr import FishMatcher, OcrBox, OcrEngine, RapidOcrEngine, RecognizedRow, extract_rows_with_ocr, parse_name_and_count

__all__: list[str] = [
    "HUD_STYLES",
    "HUD_STYLE_CORNER_GAUGE",
    "HUD_STYLE_FLOATING_TABS",
    "HUD_STYLE_INLINE_PILLS",
    "HUD_STYLE_SIDE_PANEL",
    "DetectedRow",
    "FishMatcher",
    "HudRow",
    "OcrBox",
    "OcrEngine",
    "RapidOcrEngine",
    "RecognizedRow",
    "Rect",
    "ShopGeometry",
    "build_hud_rows",
    "compute_hud_rect",
    "detect_shop_geometry",
    "extract_rows_with_ocr",
    "frame_grid",
    "grids_similar",
    "is_shop_title",
    "list_content_hash",
    "list_grid",
    "list_signature",
    "list_value_edges",
    "parse_name_and_count",
    "segment_shop_rows",
    "title_grid",
]
