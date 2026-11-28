"""Pure-Python offline OCR wrapper and bilingual fish name matcher."""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Protocol

from ..store import Fish, normalize
from .detector import DetectedRow, ShopGeometry


@dataclass(frozen=True)
class OcrBox:
    x0: float
    y0: float
    x1: float
    y1: float
    text: str
    score: float

    @property
    def center_x(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def center_y(self) -> float:
        return (self.y0 + self.y1) / 2.0


@dataclass(frozen=True)
class RecognizedRow:
    row: DetectedRow
    fish_id: int
    raw_name: str
    count: int | None
    shiny: bool
    live_price: int | None


class OcrEngine(Protocol):
    def read(self, rgb) -> list[OcrBox]:
        """Run OCR on an (H, W, 3) RGB numpy array."""
        ...


class RapidOcrEngine:
    """Lazy-loaded offline RapidOCR (ONNX Runtime) wrapper.

    Preserves Qt plugin environment variables because ``opencv-python`` can
    mutate ``QT_QPA_PLATFORM_PLUGIN_PATH`` upon import on Linux.
    """

    def __init__(self):
        self._engine = None

    def _ensure_loaded(self):
        if self._engine is not None:
            return self._engine
        saved_qt_plugin = os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH")
        saved_qt_font = os.environ.get("QT_QPA_FONTDIR")
        try:
            from rapidocr_onnxruntime import RapidOCR

            self._engine = RapidOCR()
        finally:
            if saved_qt_plugin is None:
                os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
            else:
                os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = saved_qt_plugin
            if saved_qt_font is None:
                os.environ.pop("QT_QPA_FONTDIR", None)
            else:
                os.environ["QT_QPA_FONTDIR"] = saved_qt_font
        return self._engine

    def read(self, rgb) -> list[OcrBox]:
        engine = self._ensure_loaded()
        # Convert RGB -> BGR because RapidOCR / OpenCV models expect BGR channel order.
        bgr = rgb[:, :, ::-1].copy()
        result, _ = engine(bgr)
        boxes: list[OcrBox] = []
        for item in result or []:
            points, text, score = item[0], str(item[1]).strip(), float(item[2])
            if not text:
                continue
            xs = [float(p[0]) for p in points]
            ys = [float(p[1]) for p in points]
            boxes.append(OcrBox(min(xs), min(ys), max(xs), max(ys), text, score))
        return boxes

    def read_line(self, rgb) -> str:
        """Recognition-only pass (bypasses DBNet detector for reliable single-digit OCR)."""
        engine = self._ensure_loaded()
        bgr = rgb[:, :, ::-1].copy()
        recognizer = getattr(engine, "text_recognizer", None)
        if recognizer is not None:
            result, _ = recognizer([bgr])
            if result and result[0]:
                return str(result[0][0]).strip()
            return ""
        boxes = self.read(rgb)
        return " ".join(b.text for b in boxes).strip()


_COUNT_TAIL = re.compile(r"\s*[\(\[]\s*(\d{1,5})\s*[\)\]]\s*$")
_SHINY_WORD = re.compile(r"(?:\bshiny\b|\bzariv\w*\b|\b★+\b)", re.IGNORECASE)
_PRICE_DIGITS = re.compile(r"\b(\d{1,7})\b")


def parse_name_and_count(text: str) -> tuple[str, int | None, bool]:
    """Split a header string like ``'Barbel (3)'`` into ``(name, count, shiny)``."""
    cleaned = text.strip()
    count = None
    match = _COUNT_TAIL.search(cleaned)
    if match:
        count = int(match.group(1))
        cleaned = cleaned[:match.start()].strip()
    folded = normalize(cleaned)
    shiny = bool(_SHINY_WORD.search(folded))
    if shiny:
        cleaned = re.sub(r"\(\s*(?:shiny|zářiv\w*|zariv\w*)\s*\)", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\b(?:shiny|zářiv\w*|zariv\w*)\b", "", cleaned, flags=re.IGNORECASE)
        cleaned = " ".join(cleaned.split())
    return cleaned, count, shiny


class FishMatcher:
    """Resolve OCR fish names against both English and Czech catalog entries."""

    def __init__(self, catalog: Iterable[Fish]):
        self._exact: dict[str, int] = {}
        self._entries: list[tuple[str, int]] = []
        seen: set[tuple[str, int]] = set()
        for fish in catalog:
            for raw in (fish.name_en, fish.name_cs):
                key = normalize(raw)
                if not key:
                    continue
                self._exact.setdefault(key, fish.id)
                if (key, fish.id) not in seen:
                    seen.add((key, fish.id))
                    self._entries.append((key, fish.id))

    def match(self, raw_name: str) -> int | None:
        key = normalize(raw_name)
        # Strip stray leading/trailing punctuation from OCR.
        key = re.sub(r"^[^a-z0-9]+|[^a-z0-9]+$", "", key)
        if len(key) < 2:
            return None
        if key in self._exact:
            return self._exact[key]

        # Fuzzy match against all Czech and English names.
        best_id: int | None = None
        best_score = 0.0
        second_score = 0.0
        for candidate, fish_id in self._entries:
            if abs(len(candidate) - len(key)) > max(5, len(key) // 2):
                continue
            score = SequenceMatcher(None, key, candidate).ratio()
            if score > best_score:
                if fish_id != best_id:
                    second_score = best_score
                best_score = score
                best_id = fish_id
            elif fish_id != best_id and score > second_score:
                second_score = score

        if best_id is not None and best_score >= 0.78 and (best_score >= 0.90 or best_score - second_score >= 0.04):
            return best_id
        return None


def _extract_price_from_text(text: str) -> int | None:
    """Parse an integer FB price from OCR text like ``'23'`` or ``'Sell: 23'``."""
    # Common OCR letter-for-digit substitutions in short numeric buttons.
    fixed = text.translate(str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "S": "5", "B": "8"}))
    matches = _PRICE_DIGITS.findall(fixed)
    if not matches:
        return None
    # Prefer the last number (e.g. "Sell: 23" -> 23).
    value = int(matches[-1])
    return value if 1 <= value <= 1_000_000_000 else None


def _ocr_isolated_price(rgb, geom: ShopGeometry, row: DetectedRow, ocr: OcrEngine) -> int | None:
    """Fallback recognition-only OCR on just the orange Sell button digits.

    DBNet text detection routinely skips 1-digit numbers (e.g. ``5`` or ``6``);
    tightly cropping the white digits inside the inset orange button and running
    ``read_line`` (CRNN recognizer directly) reads single digits reliably.
    """
    import numpy as np

    if row.price_box is None:
        return None
    pb = row.price_box
    lb = geom.list_box
    # Inset from button bevels and stop before the green banknote icon (~64% width).
    inset_x = min(4, max(1, pb.width // 16))
    inset_y = min(4, max(1, pb.height // 10))
    x0 = lb.x + pb.x + inset_x
    x1 = lb.x + pb.x + max(inset_x + 10, int(pb.width * 0.64))
    y0 = lb.y + pb.y + inset_y
    y1 = lb.y + pb.bottom - inset_y
    crop = rgb[y0:y1, x0:x1, :3]
    if crop.size == 0 or crop.shape[0] < 6 or crop.shape[1] < 6:
        return None

    # Tightly frame the bright white digits (keeping their dark drop-shadow intact).
    white = (crop[:, :, 0] > 200) & (crop[:, :, 1] > 200) & (crop[:, :, 2] > 175)
    ys, xs = np.where(white)
    if len(ys) > 0:
        wy0 = max(0, int(ys.min()) - 4)
        wy1 = min(crop.shape[0], int(ys.max()) + 5)
        wx0 = max(0, int(xs.min()) - 5)
        wx1 = min(crop.shape[1], int(xs.max()) + 6)
        tight = crop[wy0:wy1, wx0:wx1]
    else:
        tight = crop

    read_line = getattr(ocr, "read_line", None)
    if callable(read_line):
        text = read_line(tight)
        price = _extract_price_from_text(text)
        if price is not None:
            return price

    for box in ocr.read(tight):
        price = _extract_price_from_text(box.text)
        if price is not None:
            return price
    return None


def extract_rows_with_ocr(
    rgb,
    geom: ShopGeometry,
    rows: list[DetectedRow],
    ocr: OcrEngine,
    matcher: FishMatcher,
) -> list[RecognizedRow]:
    """Run one OCR pass on the cream fish list and match each row to a fish + price."""
    if not rows:
        return []
    lb = geom.list_box
    content_w = max(40, int(lb.width * 0.94))
    list_crop = rgb[lb.y:lb.bottom, lb.x:lb.x + content_w, :3]
    boxes = ocr.read(list_crop)

    recognized: list[RecognizedRow] = []
    for row in rows:
        rr = row.row_rect
        row_boxes = [b for b in boxes if rr.y - 4 <= b.center_y <= rr.bottom + 4]
        # Name header lives in the upper ~40% of the row.
        header_limit = rr.y + rr.height * 0.44
        header_boxes = sorted(
            (b for b in row_boxes if b.center_y <= header_limit),
            key=lambda b: b.x0,
        )
        header_text = " ".join(b.text for b in header_boxes).strip()
        raw_name, count, shiny = parse_name_and_count(header_text)
        fish_id = matcher.match(raw_name)
        if fish_id is None:
            continue

        # Price lives in the lower-right area (orange Sell button).
        live_price = None
        price_candidates = [
            b for b in row_boxes
            if b.center_y > header_limit and b.center_x >= rr.width * 0.55
        ]
        # Prefer boxes that overlap the orange button, else rightmost numeric box.
        if row.price_box is not None:
            pb = row.price_box
            in_btn = [
                b for b in price_candidates
                if pb.x - 10 <= b.center_x <= pb.right + 10 and pb.y - 8 <= b.center_y <= pb.bottom + 8
            ]
            for box in sorted(in_btn, key=lambda b: b.score, reverse=True):
                live_price = _extract_price_from_text(box.text)
                if live_price is not None:
                    break
        if live_price is None:
            for box in sorted(price_candidates, key=lambda b: b.x0, reverse=True):
                live_price = _extract_price_from_text(box.text)
                if live_price is not None:
                    break
        if live_price is None and row.price_box is not None:
            live_price = _ocr_isolated_price(rgb, geom, row, ocr)

        recognized.append(RecognizedRow(row, fish_id, raw_name, count, shiny, live_price))
    return recognized
