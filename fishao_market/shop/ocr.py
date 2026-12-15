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
    row_index: int = 0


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

    def read_lines(self, images: list) -> list[str]:
        """Batched recognition-only pass over multiple cropped text strips."""
        if not images:
            return []
        engine = self._ensure_loaded()
        recognizer = getattr(engine, "text_recognizer", None)
        if recognizer is not None:
            bgrs = [img[:, :, ::-1].copy() for img in images]
            result, _ = recognizer(bgrs)
            texts = [
                str(item[0]).strip() if item and item[0] else ""
                for item in (result or [])
            ]
            if len(texts) < len(images):
                texts.extend([""] * (len(images) - len(texts)))
            return texts[: len(images)]
        return [self.read_line(img) for img in images]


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
        self._exact_compact: dict[str, int] = {}
        self._entries: list[tuple[str, str, int]] = []
        seen: set[tuple[str, int]] = set()
        for fish in catalog:
            for raw in (fish.name_en, fish.name_cs):
                key = normalize(raw)
                if not key:
                    continue
                compact = key.replace(" ", "")
                self._exact.setdefault(key, fish.id)
                if compact:
                    self._exact_compact.setdefault(compact, fish.id)
                if (key, fish.id) not in seen:
                    seen.add((key, fish.id))
                    self._entries.append((key, compact, fish.id))

    def match(self, raw_name: str) -> int | None:
        key = normalize(raw_name)
        # Strip stray leading/trailing punctuation from OCR.
        key = re.sub(r"^[^a-z0-9]+|[^a-z0-9]+$", "", key)
        if len(key) < 2:
            return None
        if key in self._exact:
            return self._exact[key]
        compact = key.replace(" ", "")
        if len(compact) >= 3 and compact in self._exact_compact:
            return self._exact_compact[compact]

        # Fuzzy match against all Czech and English names.
        best_id: int | None = None
        best_score = 0.0
        second_score = 0.0
        for candidate, cand_compact, fish_id in self._entries:
            if (
                abs(len(candidate) - len(key)) > max(5, len(key) // 2)
                and abs(len(cand_compact) - len(compact)) > max(5, len(compact) // 2)
            ):
                continue
            score = SequenceMatcher(None, key, candidate).ratio()
            if cand_compact and compact:
                score = max(score, SequenceMatcher(None, compact, cand_compact).ratio())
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


def _upscale_for_ocr(crop, min_height: int = 44):
    """Upscale small text crops so RapidOCR reads low-resolution text reliably."""
    if crop is None or crop.size == 0 or crop.shape[0] <= 0 or crop.shape[1] <= 0:
        return crop
    h, w = crop.shape[:2]
    if h >= min_height:
        return crop
    import numpy as np
    from PIL import Image

    scale = max(2, (min_height + h - 1) // h)
    pil = Image.fromarray(crop)
    resized = pil.resize((w * scale, h * scale), Image.Resampling.LANCZOS)
    return np.asarray(resized)


def _crop_upscaled(rgb, y0: int, y1: int, x0: int, x1: int, min_height: int = 44):
    """Safely slice a region from an RGB array and upscale it if shorter than min_height."""
    img_h, img_w = rgb.shape[:2]
    cy0 = max(0, min(img_h, y0))
    cy1 = max(cy0, min(img_h, y1))
    cx0 = max(0, min(img_w, x0))
    cx1 = max(cx0, min(img_w, x1))
    return _upscale_for_ocr(rgb[cy0:cy1, cx0:cx1, :3], min_height=min_height)


def _ocr_isolated_price(rgb, geom: ShopGeometry, row: DetectedRow, ocr: OcrEngine) -> int | None:
    """Fallback recognition-only OCR on just the brown-on-cream unit price digits."""
    if row.price_box is None:
        return None
    pb = row.price_box
    lb = geom.list_box
    tight = _crop_upscaled(
        rgb,
        lb.y + pb.y,
        lb.y + pb.bottom,
        lb.x + pb.x,
        lb.x + pb.right,
        min_height=44,
    )
    if tight.size == 0 or tight.shape[0] < 4 or tight.shape[1] < 4:
        return None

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
    """Run OCR on the segmented shop rows and match each row to a fish + unit price."""
    if not rows:
        return []
    lb = geom.list_box
    recognized: list[RecognizedRow] = []
    read_lines = getattr(ocr, "read_lines", None)

    if callable(read_lines):
        name_crops = []
        price_crops = []
        for row in rows:
            rr = row.row_rect
            name_crops.append(
                _crop_upscaled(
                    rgb,
                    lb.y + rr.y + int(rr.height * 0.04),
                    lb.y + rr.y + max(6, int(rr.height * 0.58)),
                    lb.x + rr.x + int(rr.width * 0.235),
                    lb.x + rr.x + int(rr.width * 0.595),
                    min_height=44,
                )
            )
            if row.price_box is not None:
                pb = row.price_box
                price_crops.append(
                    _crop_upscaled(
                        rgb,
                        lb.y + pb.y,
                        lb.y + pb.bottom,
                        lb.x + pb.x,
                        lb.x + pb.right,
                        min_height=44,
                    )
                )
            else:
                price_crops.append(
                    _crop_upscaled(
                        rgb,
                        lb.y + rr.y + int(rr.height * 0.52),
                        lb.y + rr.y + int(rr.height * 0.94),
                        lb.x + rr.x + int(rr.width * 0.41),
                        lb.x + rr.x + int(rr.width * 0.59),
                        min_height=44,
                    )
                )

        texts = read_lines(name_crops + price_crops)
        name_texts = texts[: len(rows)]
        price_texts = texts[len(rows) :]

        for row_index, (row, name_crop, name_text, price_crop, price_text) in enumerate(
            zip(rows, name_crops, name_texts, price_crops, price_texts)
        ):
            raw_name, count, shiny = parse_name_and_count(name_text)
            fish_id = matcher.match(raw_name)
            if fish_id is None and name_crop.size > 0:
                fb_boxes = sorted(ocr.read(name_crop), key=lambda b: b.x0)
                fb_text = " ".join(b.text for b in fb_boxes).strip()
                raw_name, count, shiny = parse_name_and_count(fb_text)
                fish_id = matcher.match(raw_name)
            if fish_id is None:
                continue

            live_price = _extract_price_from_text(price_text)
            if live_price is None and price_crop.size > 0:
                for box in ocr.read(price_crop):
                    live_price = _extract_price_from_text(box.text)
                    if live_price is not None:
                        break
            recognized.append(
                RecognizedRow(row, fish_id, raw_name, count, shiny, live_price, row_index=row_index)
            )
        return recognized

    list_crop = rgb[lb.y:lb.bottom, lb.x:lb.right, :3]
    boxes = ocr.read(list_crop)
    for row_index, row in enumerate(rows):
        rr = row.row_rect
        row_boxes = [b for b in boxes if rr.y - 4 <= b.center_y <= rr.bottom + 4]
        header_limit = rr.y + rr.height * 0.56
        header_boxes = sorted(
            (
                b
                for b in row_boxes
                if rr.y <= b.center_y <= header_limit
                and rr.width * 0.18 <= b.center_x <= rr.width * 0.62
            ),
            key=lambda b: b.x0,
        )
        header_text = " ".join(b.text for b in header_boxes).strip()
        raw_name, count, shiny = parse_name_and_count(header_text)
        fish_id = matcher.match(raw_name)
        if fish_id is None:
            continue

        live_price = None
        if row.price_box is not None:
            pb = row.price_box
            in_box = [
                b
                for b in row_boxes
                if pb.x - 10 <= b.center_x <= pb.right + 10
                and pb.y - 6 <= b.center_y <= pb.bottom + 6
            ]
            for box in sorted(in_box, key=lambda b: b.score, reverse=True):
                live_price = _extract_price_from_text(box.text)
                if live_price is not None:
                    break
        if live_price is None:
            unit_candidates = [
                b
                for b in row_boxes
                if rr.width * 0.34 <= b.center_x <= rr.width * 0.60
                and b.center_y > rr.y + rr.height * 0.45
            ]
            for box in sorted(unit_candidates, key=lambda b: b.x0, reverse=True):
                live_price = _extract_price_from_text(box.text)
                if live_price is not None:
                    break
        if live_price is None and row.price_box is not None:
            live_price = _ocr_isolated_price(rgb, geom, row, ocr)

        recognized.append(
            RecognizedRow(row, fish_id, raw_name, count, shiny, live_price, row_index=row_index)
        )
    return recognized
