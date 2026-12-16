"""Pure-Python offline OCR wrapper and bilingual fish name matcher."""

from __future__ import annotations

import contextlib
import hashlib
import os
import re
import threading
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Protocol, TypeAlias, cast

from ..store import Fish, normalize
from ..types import ImageArray
from .detector import DetectedRow, Rect, ShopGeometry

# ---------------------------------------------------------------------------
# Lazy optional dependencies (RapidFuzz, OpenCV).
#
# Both are attempted exactly once per process and cached at module level, so
# the hot paths never pay an import-check cost and a missing optional package
# seamlessly degrades to the pure-Python / PIL fallbacks.  Importing OpenCV
# can mutate Qt plugin environment variables on Linux, so its import is
# wrapped in the same preservation guard used for RapidOCR below.
# ---------------------------------------------------------------------------


class _FuzzModule(Protocol):
    """Subset of ``rapidfuzz.fuzz`` used by the matcher."""

    def ratio(self, s1: str, s2: str) -> float: ...


class _ProcessModule(Protocol):
    """Subset of ``rapidfuzz.process`` used by the matcher."""

    def extract(
        self,
        query: str,
        choices: Sequence[str],
        *,
        scorer: Callable[[str, str], float],
        limit: int | None = None,
    ) -> Sequence[tuple[str, float, int]]: ...


class _Cv2Module(Protocol):
    """Subset of the OpenCV module used for fast crop upscaling."""

    INTER_CUBIC: int
    COLOR_RGB2BGR: int
    COLOR_BGRA2RGB: int

    def resize(
        self,
        src: ImageArray,
        dsize: tuple[int, int],
        interpolation: int = ...,
    ) -> ImageArray: ...

    def cvtColor(self, src: ImageArray, code: int) -> ImageArray: ...


# One raw (quad points, text, score) row returned by RapidOCR.
_RawOcrItem: TypeAlias = tuple[Sequence[Sequence[float]], str, float]


class _RapidRecognizer(Protocol):
    """Recognition-only RapidOCR entry point (``engine.text_recognizer``)."""

    def __call__(
        self, images: Sequence[ImageArray]
    ) -> tuple[list[_RawOcrItem] | None, object]: ...


class _RapidEngine(Protocol):
    """Callable RapidOCR engine returned by ``RapidOCR(...)``."""

    def __call__(self, image: ImageArray) -> tuple[list[_RawOcrItem] | None, object]: ...


_RAPIDFUZZ_TRIED: bool = False
_RAPIDFUZZ_FUZZ: _FuzzModule | None = None
_RAPIDFUZZ_PROCESS: _ProcessModule | None = None


def _load_rapidfuzz() -> tuple[_FuzzModule | None, _ProcessModule | None]:
    """Return ``(fuzz, process)`` from RapidFuzz, or ``(None, None)`` if absent."""
    global _RAPIDFUZZ_TRIED, _RAPIDFUZZ_FUZZ, _RAPIDFUZZ_PROCESS
    if not _RAPIDFUZZ_TRIED:
        _RAPIDFUZZ_TRIED = True
        try:
            from rapidfuzz import fuzz, process

            _RAPIDFUZZ_FUZZ = cast(_FuzzModule, fuzz)
            _RAPIDFUZZ_PROCESS = cast(_ProcessModule, process)
        except Exception:
            _RAPIDFUZZ_FUZZ = None
            _RAPIDFUZZ_PROCESS = None
    return _RAPIDFUZZ_FUZZ, _RAPIDFUZZ_PROCESS


@contextlib.contextmanager
def _preserve_qt_env() -> Iterator[None]:
    """Restore Qt plugin env vars that an OpenCV import may mutate (Linux)."""
    saved_plugin = os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH")
    saved_font = os.environ.get("QT_QPA_FONTDIR")
    try:
        yield
    finally:
        if saved_plugin is None:
            os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)
        else:
            os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = saved_plugin
        if saved_font is None:
            os.environ.pop("QT_QPA_FONTDIR", None)
        else:
            os.environ["QT_QPA_FONTDIR"] = saved_font


_CV2_TRIED: bool = False
_CV2: _Cv2Module | None = None


def _import_cv2() -> _Cv2Module | None:
    """Return the OpenCV module, or ``None`` when unavailable (lazy, cached)."""
    global _CV2_TRIED, _CV2
    if not _CV2_TRIED:
        _CV2_TRIED = True
        try:
            with _preserve_qt_env():
                import cv2

                _CV2 = cast(_Cv2Module, cv2)
        except Exception:
            _CV2 = None
    return _CV2


def _rgb_to_bgr(img: ImageArray | None) -> ImageArray | None:
    """Convert an RGB array to BGR channel order (OpenCV when available)."""
    if img is None:
        return img
    try:
        if img.size == 0 or img.ndim != 3 or img.shape[2] < 3:
            return img.copy() if hasattr(img, "copy") else img
    except Exception:
        return img
    cv2 = _import_cv2()
    if cv2 is not None:
        try:
            return cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
        except Exception:
            pass
    return img[:, :, ::-1].copy()


@dataclass(frozen=True)
class OcrBox:
    """One OCR text box with its pixel bounds, text and confidence."""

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
    """A detected shop row matched to a catalog fish and live unit price."""

    row: DetectedRow
    fish_id: int
    raw_name: str
    count: int | None
    shiny: bool
    live_price: int | None
    row_index: int = 0


class OcrEngine(Protocol):
    """Minimal OCR contract the HUD service depends on."""

    def read(self, rgb: ImageArray) -> list[OcrBox]:
        """Run OCR on an (H, W, 3) RGB numpy array."""
        ...


def _tune_recognizer_session(engine: object) -> bool:
    """Recreate the recognizer ONNX session with physical-core thread tuning.

    ``rapidocr-onnxruntime==1.2.3`` layout (verified in the installed wheel):
    ``engine.text_recognizer`` is a ``TextRecognizer`` whose ``session``
    attribute is an ``OrtInferSession`` wrapper, and the wrapper's ``session``
    attribute is the real ``onnxruntime.InferenceSession``.  The wrapper does
    not retain the model path, so it is rediscovered next to the installed
    ``rapidocr_onnxruntime`` package.  Every step is guarded: any layout
    change in a future version simply leaves the default session untouched.
    Returns ``True`` when a tuned session was installed.
    """
    try:
        import onnxruntime as ort
    except Exception:
        return False
    try:
        recognizer = getattr(engine, "text_recognizer", None)
        if recognizer is None:
            return False
        # Keep the empirically optimal recognizer batch size (config default).
        try:
            if getattr(recognizer, "rec_batch_num", None) != 6:
                recognizer.rec_batch_num = 6
        except Exception:
            pass
        wrapper = getattr(recognizer, "session", None)
        if wrapper is None:
            return False
        inner = getattr(wrapper, "session", wrapper)

        model_path = None
        for candidate_attr in ("model_path", "_model_path", "model_file"):
            value = getattr(wrapper, candidate_attr, None) or getattr(
                inner, candidate_attr, None
            )
            if value:
                model_path = str(value)
                break
        if model_path is None:
            try:
                import rapidocr_onnxruntime as _rapidocr_pkg
                from pathlib import Path as _Path

                pkg_dir = _Path(_rapidocr_pkg.__file__).resolve().parent
            except Exception:
                return False
            for rel in (
                "models/ch_PP-OCRv3_rec_infer.onnx",
                "ch_PP-OCRv3_rec_infer.onnx",
            ):
                candidate = pkg_dir / rel
                if candidate.is_file():
                    model_path = str(candidate)
                    break
        if not model_path or not os.path.isfile(model_path):
            return False

        intra = min(8, max(2, (os.cpu_count() or 4) // 2))
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = intra
        opts.inter_op_num_threads = 1
        opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
        opts.log_severity_level = 4
        try:
            opts.enable_cpu_mem_arena = False
        except Exception:
            pass
        new_inner = ort.InferenceSession(
            model_path,
            sess_options=opts,
            providers=["CPUExecutionProvider"],
        )
        if wrapper is inner:
            recognizer.session = new_inner
        else:
            wrapper.session = new_inner
            with contextlib.suppress(Exception):
                wrapper.have_key()
        return True
    except Exception:
        return False


class RapidOcrEngine:
    """Lazy-loaded offline RapidOCR (ONNX Runtime) wrapper.

    Preserves Qt plugin environment variables because ``opencv-python`` can
    mutate ``QT_QPA_PLATFORM_PLUGIN_PATH`` upon import on Linux.

    Recognition-only entry points (``read_line`` / ``read_lines``) lazily
    build a recognizer-only engine (``use_text_det=False``,
    ``use_angle_cls=False``), which measured ~47 ms vs ~246 ms cold start for
    the full engine in ``rapidocr-onnxruntime==1.2.3``.  The full detector
    engine is built only when ``read()`` is actually called; if it already
    exists its (identically tuned) recognizer is reused.  Any failure in the
    recognizer-only path falls back to the full engine.
    """

    def __init__(self) -> None:
        self._engine: _RapidEngine | None = None
        self._rec_engine: _RapidEngine | None = None

    def _make_engine(self, **kwargs: object) -> _RapidEngine:
        with _preserve_qt_env():
            from rapidocr_onnxruntime import RapidOCR

            engine = RapidOCR(**kwargs)
        _tune_recognizer_session(engine)
        return engine

    def _ensure_loaded(self) -> _RapidEngine:
        if self._engine is not None:
            return self._engine
        self._engine = self._make_engine()
        # The full engine supersedes the recognizer-only one; release it so
        # only one recognizer session stays alive in the common mixed path.
        self._rec_engine = None
        return self._engine

    def _ensure_recognizer_engine(self) -> _RapidEngine:
        """Return an engine exposing a tuned ``text_recognizer`` (lazy)."""
        if self._engine is not None:
            return self._engine
        if self._rec_engine is not None:
            return self._rec_engine
        try:
            self._rec_engine = self._make_engine(
                use_text_det=False, use_angle_cls=False
            )
        except Exception:
            self._rec_engine = None
            return self._ensure_loaded()
        return self._rec_engine

    def read(self, rgb: ImageArray) -> list[OcrBox]:
        engine = self._ensure_loaded()
        # Convert RGB -> BGR because RapidOCR / OpenCV models expect BGR channel order.
        bgr = cast(ImageArray, _rgb_to_bgr(rgb))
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

    def read_line(self, rgb: ImageArray) -> str:
        """Recognition-only pass (bypasses DBNet detector for reliable single-digit OCR)."""
        engine = self._ensure_recognizer_engine()
        bgr = cast(ImageArray, _rgb_to_bgr(rgb))
        recognizer = cast("_RapidRecognizer | None", getattr(engine, "text_recognizer", None))
        if recognizer is not None:
            result, _ = recognizer([bgr])
            if result and result[0]:
                return str(result[0][0]).strip()
            return ""
        boxes = self.read(rgb)
        return " ".join(b.text for b in boxes).strip()

    def read_lines(self, images: list[ImageArray]) -> list[str]:
        """Batched recognition-only pass over multiple cropped text strips."""
        if not images:
            return []
        engine = self._ensure_recognizer_engine()
        recognizer = cast("_RapidRecognizer | None", getattr(engine, "text_recognizer", None))
        if recognizer is not None:
            bgrs = [cast(ImageArray, _rgb_to_bgr(img)) for img in images]
            result, _ = recognizer(bgrs)
            texts = [
                str(item[0]).strip() if item and item[0] else ""
                for item in (result or [])
            ]
            if len(texts) < len(images):
                texts.extend([""] * (len(images) - len(texts)))
            return texts[: len(images)]
        return [self.read_line(img) for img in images]


_COUNT_TAIL: re.Pattern[str] = re.compile(r"\s*[\(\[]\s*(\d{1,5})\s*[\)\]]\s*$")
_SHINY_WORD: re.Pattern[str] = re.compile(r"(?:\bshiny\b|\bzariv\w*\b|\b★+\b)", re.IGNORECASE)
_PRICE_DIGITS: re.Pattern[str] = re.compile(r"\b(\d{1,7})\b")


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
    """Resolve OCR fish names against both English and Czech catalog entries.

    Fuzzy scoring uses RapidFuzz (``fuzz.ratio``, Indel similarity) when the
    package is available, with a byte-for-byte identical ``difflib`` fallback.
    The eligibility rule is shared by both paths: ``best >= 0.78`` and
    (``best >= 0.90`` or ``best - second_distinct_fish >= 0.04``).  The
    RapidFuzz path was validated against the ``difflib`` path on the full
    seed catalog (exact, compact, diacritic-folded, OCR-garbled and garbage
    names) before these thresholds were kept unchanged.  Pass
    ``use_rapidfuzz=False`` to force the ``difflib`` path (tests, debugging);
    ``use_rapidfuzz=None`` (default) enables RapidFuzz only when importable.
    """

    def __init__(self, catalog: Iterable[Fish], use_rapidfuzz: bool | None = None) -> None:
        self._exact: dict[str, int] = {}
        self._exact_compact: dict[str, int] = {}
        self._entries: list[tuple[str, str, int]] = []
        self.use_rapidfuzz: bool
        seen: set[tuple[str, int]] = set()
        fingerprint_parts: list[tuple[int, str]] = []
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
                    fingerprint_parts.append((fish.id, key))
        # Stable catalog fingerprint (guards RowOcrCache against id() reuse).
        self._fingerprint: int = hash(tuple(sorted(fingerprint_parts)))
        # Precomputed candidate lists: zero per-call list construction.
        self._candidates: list[str] = [cand for cand, _compact, _fid in self._entries]
        self._candidates_compact: list[str] = [
            compact for _cand, compact, _fid in self._entries
        ]
        self._candidate_ids: list[int] = [fid for _cand, _compact, fid in self._entries]
        if use_rapidfuzz is None:
            fuzz_mod, _process_mod = _load_rapidfuzz()
            self.use_rapidfuzz = fuzz_mod is not None
        else:
            self.use_rapidfuzz = bool(use_rapidfuzz)

    def _best_and_second_rapidfuzz(
        self, key: str, compact: str, fuzz_mod: _FuzzModule, process_mod: _ProcessModule
    ) -> tuple[int | None, float, float]:
        if not self._candidates:
            return None, 0.0, 0.0

        def _merge_best_per_fish(limit: int | None) -> tuple[int | None, float, float]:
            best_by_fish: dict[int, float] = {}
            spaced_res = process_mod.extract(
                key, self._candidates, scorer=fuzz_mod.ratio, limit=limit
            )
            for _choice, score, idx in spaced_res:
                fid = self._candidate_ids[idx]
                scaled = score / 100.0
                if scaled > best_by_fish.get(fid, -1.0):
                    best_by_fish[fid] = scaled
            if compact:
                compact_res = process_mod.extract(
                    compact, self._candidates_compact, scorer=fuzz_mod.ratio, limit=limit
                )
                for _choice, score, idx in compact_res:
                    if not self._candidates_compact[idx]:
                        continue
                    fid = self._candidate_ids[idx]
                    scaled = score / 100.0
                    if scaled > best_by_fish.get(fid, -1.0):
                        best_by_fish[fid] = scaled
            best_id: int | None = None
            best_score = 0.0
            second_score = 0.0
            for fid, scaled in best_by_fish.items():
                if scaled > best_score:
                    if fid != best_id:
                        second_score = best_score
                    best_score = scaled
                    best_id = fid
                elif fid != best_id and scaled > second_score:
                    second_score = scaled
            return best_id, best_score, second_score

        limit = 32
        best_id, best_score, second_score = _merge_best_per_fish(limit)
        if second_score == 0.0 and len(self._candidates) > limit:
            best_id, best_score, second_score = _merge_best_per_fish(None)
        return best_id, best_score, second_score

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

        if self.use_rapidfuzz:
            fuzz_mod, process_mod = _load_rapidfuzz()
            if fuzz_mod is not None and process_mod is not None:
                try:
                    best_id, best_score, second_score = (
                        self._best_and_second_rapidfuzz(key, compact, fuzz_mod, process_mod)
                    )
                except Exception:
                    # Fall back to difflib on any RapidFuzz failure.
                    return self._match_difflib(key, compact)
                if (
                    best_id is not None
                    and best_score >= 0.78
                    and (best_score >= 0.90 or best_score - second_score >= 0.04)
                ):
                    return best_id
                return None
        return self._match_difflib(key, compact)

    def _match_difflib(self, key: str, compact: str) -> int | None:
        """Original ``difflib.SequenceMatcher`` fuzzy match (fallback path)."""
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
    substitutions: dict[str, str | int | None] = {
        "O": "0",
        "o": "0",
        "l": "1",
        "I": "1",
        "S": "5",
        "B": "8",
    }
    fixed = text.translate(str.maketrans(substitutions))
    matches = _PRICE_DIGITS.findall(fixed)
    if not matches:
        return None
    # Prefer the last number (e.g. "Sell: 23" -> 23).
    value = int(matches[-1])
    return value if 1 <= value <= 1_000_000_000 else None


def _upscale_for_ocr(
    crop: ImageArray | None, min_height: int = 44
) -> ImageArray | None:
    """Upscale small text crops so RapidOCR reads low-resolution text reliably.

    Uses OpenCV ``INTER_CUBIC`` resize when available (measured ~12x faster
    than the PIL LANCZOS path) and falls back to PIL on any failure.
    """
    if crop is None or crop.size == 0 or crop.shape[0] <= 0 or crop.shape[1] <= 0:
        return crop
    h, w = crop.shape[:2]
    if h >= min_height:
        return crop
    scale = max(2, (min_height + h - 1) // h)
    cv2 = _import_cv2()
    if cv2 is not None:
        try:
            return cv2.resize(
                crop, (w * scale, h * scale), interpolation=cv2.INTER_CUBIC
            )
        except Exception:
            pass
    import numpy as np
    from PIL import Image

    pil = Image.fromarray(crop)
    resized = pil.resize((w * scale, h * scale), Image.Resampling.LANCZOS)
    return np.asarray(resized)


class RowOcrCache:
    """Bounded per-row incremental OCR cache (LRU, thread-safe).

    Keys are ``blake2b(digest_size=12)`` digests of the raw (pre-upscale)
    name/price crops.  Only successful results are stored: matched fish ids
    in ``name_cache`` (never misses, so an occluded row always retries) and
    parsed prices in ``price_cache``.  When the matcher object changes, the
    name cache is cleared immediately so catalog updates take effect; the
    price cache is matcher-independent and survives.
    """

    def __init__(self, max_entries: int = 256) -> None:
        self.max_entries: int = max(1, int(max_entries))
        self.name_cache: OrderedDict[bytes, tuple[int, str, int | None, bool]] = (
            OrderedDict()
        )
        self.price_cache: OrderedDict[bytes, int] = OrderedDict()
        self.catalog_key: tuple[int, int] | None = None
        self.hits: int = 0
        self.misses: int = 0
        self._lock: threading.Lock = threading.Lock()

    @staticmethod
    def _key_for(matcher: object) -> tuple[int, int]:
        return (id(matcher), getattr(matcher, "_fingerprint", 0))

    def note_matcher(self, matcher: object | None) -> None:
        """Invalidate ``name_cache`` when the matcher (catalog) changes."""
        if matcher is None:
            return
        key = self._key_for(matcher)
        with self._lock:
            if self.catalog_key is not None and self.catalog_key != key:
                self.name_cache.clear()
            self.catalog_key = key

    # ``invalidate_if_matcher_changed`` alias with the explicit name.
    def invalidate_if_matcher_changed(self, matcher: object | None) -> None:
        self.note_matcher(matcher)

    def get_name(self, digest: bytes) -> tuple[int, str, int | None, bool] | None:
        with self._lock:
            value = self.name_cache.get(digest)
            if value is not None:
                self.name_cache.move_to_end(digest)
                self.hits += 1
            else:
                self.misses += 1
            return value

    def put_name(self, digest: bytes, value: tuple[int, str, int | None, bool]) -> None:
        if value is None:
            return
        with self._lock:
            self.name_cache[digest] = value
            self.name_cache.move_to_end(digest)
            while len(self.name_cache) > self.max_entries:
                self.name_cache.popitem(last=False)

    def get_price(self, digest: bytes) -> int | None:
        with self._lock:
            value = self.price_cache.get(digest)
            if value is not None:
                self.price_cache.move_to_end(digest)
                self.hits += 1
            else:
                self.misses += 1
            return value

    def put_price(self, digest: bytes, value: int) -> None:
        if value is None:
            return
        with self._lock:
            self.price_cache[digest] = value
            self.price_cache.move_to_end(digest)
            while len(self.price_cache) > self.max_entries:
                self.price_cache.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self.name_cache.clear()
            self.price_cache.clear()
            self.catalog_key = None
            self.hits = 0
            self.misses = 0

    def __len__(self) -> int:
        with self._lock:
            return len(self.name_cache) + len(self.price_cache)


def _crop_digest(crop: ImageArray | None) -> bytes:
    """Cheap content digest of a raw crop (shape + dtype + bytes)."""
    if crop is None:
        return hashlib.blake2b(digest_size=12).digest()
    try:
        header = f"{crop.shape}|{crop.dtype}|".encode()
        body = crop.tobytes()
    except Exception:
        return hashlib.blake2b(digest_size=12).digest()
    return hashlib.blake2b(header + body, digest_size=12).digest()


def _slice_rgb(rgb: ImageArray, y0: int, y1: int, x0: int, x1: int) -> ImageArray:
    """Safely slice a region from an RGB array (clamped, no upscale)."""
    img_h, img_w = rgb.shape[:2]
    cy0 = max(0, min(img_h, y0))
    cy1 = max(cy0, min(img_h, y1))
    cx0 = max(0, min(img_w, x0))
    cx1 = max(cx0, min(img_w, x1))
    return rgb[cy0:cy1, cx0:cx1, :3]


def _crop_upscaled(
    rgb: ImageArray, y0: int, y1: int, x0: int, x1: int, min_height: int = 44
) -> ImageArray:
    """Safely slice a region from an RGB array and upscale it if shorter than min_height."""
    return cast(
        ImageArray, _upscale_for_ocr(_slice_rgb(rgb, y0, y1, x0, x1), min_height=min_height)
    )


def _row_name_raw_crop(rgb: ImageArray, lb: Rect, row: DetectedRow) -> ImageArray:
    rr = row.row_rect
    return _slice_rgb(
        rgb,
        lb.y + rr.y + int(rr.height * 0.04),
        lb.y + rr.y + max(6, int(rr.height * 0.58)),
        lb.x + rr.x + int(rr.width * 0.235),
        lb.x + rr.x + int(rr.width * 0.595),
    )


def _row_price_raw_crop(rgb: ImageArray, lb: Rect, row: DetectedRow) -> ImageArray:
    rr = row.row_rect
    if row.price_box is not None:
        pb = row.price_box
        return _slice_rgb(
            rgb,
            lb.y + pb.y,
            lb.y + pb.bottom,
            lb.x + pb.x,
            lb.x + pb.right,
        )
    return _slice_rgb(
        rgb,
        lb.y + rr.y + int(rr.height * 0.52),
        lb.y + rr.y + int(rr.height * 0.94),
        lb.x + rr.x + int(rr.width * 0.41),
        lb.x + rr.x + int(rr.width * 0.59),
    )


def _row_icon_raw_crop(rgb: ImageArray, lb: Rect, row: DetectedRow) -> ImageArray:
    rr = row.row_rect
    return _slice_rgb(
        rgb,
        lb.y + rr.y + int(rr.height * 0.04),
        lb.y + rr.y + max(6, int(rr.height * 0.96)),
        lb.x + rr.x + int(rr.width * 0.02),
        lb.x + rr.x + max(6, int(rr.width * 0.23)),
    )


def _extract_rows_cached(
    rgb: ImageArray,
    geom: ShopGeometry,
    rows: list[DetectedRow],
    ocr: OcrEngine,
    matcher: FishMatcher,
    cache: RowOcrCache,
    read_lines: Callable[[list[ImageArray]], list[str]],
) -> list[RecognizedRow]:
    """Batched OCR with per-row cache: only changed crops reach ONNX."""
    lb = geom.list_box
    cache.note_matcher(matcher)

    raw_names: list[ImageArray] = []
    raw_prices: list[ImageArray] = []
    name_digests: list[bytes] = []
    price_digests: list[bytes] = []
    name_hits: list[tuple[int, str, int | None, bool] | None] = []
    price_hits: list[int | None] = []
    for row in rows:
        raw_name_crop = _row_name_raw_crop(rgb, lb, row)
        raw_icon = _row_icon_raw_crop(rgb, lb, row)
        raw_price = _row_price_raw_crop(rgb, lb, row)
        raw_names.append(raw_name_crop)
        raw_prices.append(raw_price)
        nd = hashlib.blake2b(
            _crop_digest(raw_name_crop) + _crop_digest(raw_icon), digest_size=12
        ).digest()
        pd = _crop_digest(raw_price)
        name_digests.append(nd)
        price_digests.append(pd)
        name_hits.append(cache.get_name(nd) if raw_name_crop.size > 0 else None)
        price_hits.append(cache.get_price(pd) if raw_price.size > 0 else None)

    # Send only uncached, non-empty crops in one batched call (names, then prices).
    pending_names: list[int] = []
    pending_prices: list[int] = []
    pending_crops: list[ImageArray] = []
    upscaled_names: dict[int, ImageArray | None] = {}
    upscaled_prices: dict[int, ImageArray | None] = {}
    for idx, raw in enumerate(raw_names):
        if name_hits[idx] is None and raw.size > 0:
            up = _upscale_for_ocr(raw, min_height=44)
            upscaled_names[idx] = up
            pending_names.append(idx)
            pending_crops.append(cast(ImageArray, up))
    for idx, raw in enumerate(raw_prices):
        if price_hits[idx] is None and raw.size > 0:
            up = _upscale_for_ocr(raw, min_height=44)
            upscaled_prices[idx] = up
            pending_prices.append(idx)
            pending_crops.append(cast(ImageArray, up))

    name_texts: dict[int, str] = {}
    price_texts: dict[int, str] = {}
    if pending_crops:
        texts = read_lines(pending_crops)
        n_names = len(pending_names)
        for pos, idx in enumerate(pending_names):
            name_texts[idx] = texts[pos] if pos < len(texts) else ""
        for pos, idx in enumerate(pending_prices):
            src = n_names + pos
            price_texts[idx] = texts[src] if src < len(texts) else ""

    recognized: list[RecognizedRow] = []
    for row_index, row in enumerate(rows):
        fish_id: int | None
        hit = name_hits[row_index]
        if hit is not None:
            fish_id, raw_name, count, shiny = hit
        else:
            name_crop = upscaled_names.get(row_index)
            if name_crop is None:
                continue
            raw_name, count, shiny = parse_name_and_count(name_texts.get(row_index, ""))
            fish_id = matcher.match(raw_name)
            if fish_id is None and name_crop.size > 0:
                fb_boxes = sorted(ocr.read(name_crop), key=lambda b: b.x0)
                fb_text = " ".join(b.text for b in fb_boxes).strip()
                raw_name, count, shiny = parse_name_and_count(fb_text)
                fish_id = matcher.match(raw_name)
            if fish_id is None:
                continue  # never negatively cached: next frame retries
            cache.put_name(
                name_digests[row_index], (fish_id, raw_name, count, shiny)
            )

        live_price = price_hits[row_index]
        if live_price is None:
            price_crop = upscaled_prices.get(row_index)
            if price_crop is not None:
                live_price = _extract_price_from_text(price_texts.get(row_index, ""))
                if live_price is None and price_crop.size > 0:
                    for box in ocr.read(price_crop):
                        live_price = _extract_price_from_text(box.text)
                        if live_price is not None:
                            break
                if live_price is not None:
                    cache.put_price(price_digests[row_index], live_price)
        recognized.append(
            RecognizedRow(row, fish_id, raw_name, count, shiny, live_price, row_index=row_index)
        )
    return recognized


def _ocr_isolated_price(
    rgb: ImageArray, geom: ShopGeometry, row: DetectedRow, ocr: OcrEngine
) -> int | None:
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
    rgb: ImageArray,
    geom: ShopGeometry,
    rows: list[DetectedRow],
    ocr: OcrEngine,
    matcher: FishMatcher,
    *,
    cache: RowOcrCache | None = None,
) -> list[RecognizedRow]:
    """Run OCR on the segmented shop rows and match each row to a fish + unit price.

    With ``cache=None`` (default) behavior is identical to the original
    implementation.  When a ``RowOcrCache`` is supplied and the engine exposes
    ``read_lines``, only crops whose raw-content digest is not cached are sent
    to OCR (one batched call); a fully cached frame makes zero OCR calls.
    """
    if not rows:
        return []
    lb = geom.list_box
    recognized: list[RecognizedRow] = []
    read_lines = getattr(ocr, "read_lines", None)

    if cache is not None and callable(read_lines):
        return _extract_rows_cached(rgb, geom, rows, ocr, matcher, cache, read_lines)

    if callable(read_lines):
        name_crops: list[ImageArray] = []
        price_crops: list[ImageArray] = []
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
