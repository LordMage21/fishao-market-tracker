"""Platform-independent Phase 1 shop detection and Phase 2 row segmentation."""

from __future__ import annotations

import hashlib
import io
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypeAlias

from ..store import normalize
from ..types import ImageArray

if TYPE_CHECKING:
    import numpy as np
    from numpy.typing import NDArray

    # Boolean detections and coarse uint8 sample grids stay 2-D; the RGB frames
    # themselves use the shared ``ImageArray`` alias.
    _BoolMask: TypeAlias = NDArray[np.bool_]
    _UInt8Grid: TypeAlias = NDArray[np.uint8]


@dataclass(frozen=True)
class Rect:
    """Integer rectangle in physical capture pixels."""

    x: int
    y: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.x + self.width

    @property
    def bottom(self) -> int:
        return self.y + self.height

    @property
    def center_y(self) -> float:
        return self.y + self.height / 2.0


@dataclass(frozen=True)
class ShopGeometry:
    """Detected shop dialog frame, fish list and title strip rectangles."""

    frame: Rect
    list_box: Rect
    title_box: Rect
    frame_width: int
    frame_height: int


@dataclass(frozen=True)
class DetectedRow:
    """One visible shop row split out of the fish list."""

    row_rect: Rect  # Coordinates relative to list_box
    fish_png: bytes
    price_box: Rect | None  # Unit price rect relative to list_box, if visible


_TITLE_KEYWORDS: tuple[str, ...] = (
    "dnes",
    "ceny",
    "price",
    "daily",
)


def is_shop_title(text: str) -> bool:
    """Confirm the modal title belongs to the redesigned Fishmarket sell dialog."""
    folded = normalize(text)
    if not folded:
        return False
    return any(keyword in folded for keyword in _TITLE_KEYWORDS)


def _cream_mask(arr: ImageArray) -> _BoolMask:
    """Identify the light-cream background of the shop's fish list."""
    r = arr[:, :, 0]
    g = arr[:, :, 1]
    b = arr[:, :, 2]
    return (r > 218) & (g > 208) & (b > 182) & ((r.astype("int16") - b.astype("int16")) >= 8)


def _wood_mask(arr: ImageArray) -> _BoolMask:
    """Identify warm wooden pixels forming the shop dialog frame."""
    r = arr[:, :, 0].astype("int16")
    g = arr[:, :, 1].astype("int16")
    b = arr[:, :, 2].astype("int16")
    return (r > 95) & (g > 35) & (g < 170) & (b < 72) & ((r - g) > 18) & ((g - b) > 12)


def _dark_brown_mask(arr: ImageArray) -> _BoolMask:
    """Identify dark-brown borders and dividers inside the shop dialog."""
    r = arr[:, :, 0].astype("int16")
    g = arr[:, :, 1].astype("int16")
    b = arr[:, :, 2].astype("int16")
    return (r > 40) & (r < 155) & (g > 15) & (g < 95) & (b < 48) & ((r - g) > 20)


def _card_mask(arr: ImageArray) -> _BoolMask:
    """Identify cream card rows and warm light-yellow fish icon boxes."""
    r = arr[:, :, 0].astype("int16")
    g = arr[:, :, 1].astype("int16")
    b = arr[:, :, 2].astype("int16")
    return (r > 212) & (g > 198) & (b > 148) & ((r - b) >= 8)


def _header_signature_valid(hdr: ImageArray) -> bool:
    """Confirm the top modal strip holds the red/white awning and wooden plaque."""
    if hdr.size == 0:
        return False
    hr = hdr[:, :, 0].astype("int16")
    hg = hdr[:, :, 1].astype("int16")
    hb = hdr[:, :, 2].astype("int16")
    red_ratio = float(((hr > 165) & (hg < 95) & (hb < 80)).mean())
    white_ratio = float(((hr > 210) & (hg > 200) & (hb > 185)).mean())
    wood_ratio = float(_wood_mask(hdr).mean())
    return red_ratio >= 0.025 and white_ratio >= 0.015 and wood_ratio >= 0.12


def _longest_run(indices: NDArray[np.intp], max_gap: int = 4) -> tuple[int, int] | None:
    """Return (start, end) of the longest nearly-contiguous index run."""
    if len(indices) == 0:
        return None
    best_start = cur_start = int(indices[0])
    best_end = cur_end = int(indices[0])
    for value in indices[1:]:
        v = int(value)
        if v <= cur_end + max_gap:
            cur_end = v
        else:
            if (cur_end - cur_start) > (best_end - best_start):
                best_start, best_end = cur_start, cur_end
            cur_start = cur_end = v
    if (cur_end - cur_start) > (best_end - best_start):
        best_start, best_end = cur_start, cur_end
    return best_start, best_end


def detect_shop_geometry(rgb: ImageArray | None) -> ShopGeometry | None:
    """Phase 1 detector (<2 ms, no OCR): locate the Fishmarket dialog in an RGB frame.

    Expects an (H, W, 3) uint8 numpy array. Works proportionally across resolutions,
    including ultrawide aspect ratios.
    """
    import numpy as np

    if rgb is None or rgb.ndim != 3 or rgb.shape[2] < 3:
        return None
    height, width = rgb.shape[:2]
    if width < 400 or height < 240:
        return None

    # Downsample large frames (4x on QHD/4K, 2x on HD/FHD) for fast Phase 1 scanning (<2 ms).
    step = 4 if width >= 2200 and height >= 1200 else (2 if width >= 1200 and height >= 700 else 1)
    small = rgb[::step, ::step, :3]
    sh, sw = small.shape[:2]
    eff_sw = min(sw, int(sh * 2.0))
    eff_w = min(width, int(height * 2.0))

    # Step 1: Locate the bright cream core of the fish list.
    cream = _cream_mask(small)
    row_hits = np.where(cream.sum(axis=1) > eff_sw * 0.11)[0]
    y_run = _longest_run(row_hits, max_gap=max(4, sh // 50))
    if y_run is None:
        return None
    cy0, cy1 = y_run
    ch = cy1 - cy0
    if not (sh * 0.14 <= ch <= sh * 0.72):
        return None

    col_hits = np.where(cream[cy0:cy1 + 1, :].mean(axis=0) > 0.35)[0]
    x_run = _longest_run(col_hits, max_gap=max(3, eff_sw // 60))
    if x_run is None:
        return None
    cx0, cx1 = x_run
    cw = cx1 - cx0
    if not (eff_sw * 0.10 <= cw <= eff_sw * 0.55):
        return None
    if float(cream[cy0:cy1 + 1, cx0:cx1 + 1].mean()) < 0.38:
        return None

    # Step 2 (full resolution): Snap to exact dark-brown inner list borders.
    f_cy0, f_cy1 = cy0 * step, min(height - 1, (cy1 + 1) * step)
    f_cx0, f_cx1 = cx0 * step, min(width - 1, (cx1 + 1) * step)
    f_cw, f_ch = f_cx1 - f_cx0, f_cy1 - f_cy0

    vy0 = f_cy0 + max(4, f_ch // 10)
    vy1 = max(vy0 + 1, f_cy1 - max(4, f_ch // 10))

    l_scan_x0 = max(0, f_cx0 - int(f_cw * 0.65))
    l_hits = np.where(
        _dark_brown_mask(rgb[vy0:vy1, l_scan_x0:min(width, f_cx0 + 4), :3]).mean(axis=0) > 0.65
    )[0]
    if len(l_hits) == 0:
        return None
    list_x0 = l_scan_x0 + int(l_hits[-1]) + 1

    r_base = max(0, f_cx1 - 4)
    r_scan_x1 = min(width, f_cx1 + int(f_cw * 0.45))
    r_hits = np.where(
        _dark_brown_mask(rgb[vy0:vy1, r_base:r_scan_x1, :3]).mean(axis=0) > 0.65
    )[0]
    if len(r_hits) == 0:
        return None
    list_x1 = r_base + int(r_hits[0])

    hx0 = f_cx0 + max(2, f_cw // 10)
    hx1 = max(hx0 + 1, f_cx1 - max(2, f_cw // 10))

    t_scan_y0 = max(0, f_cy0 - max(12, f_ch // 12))
    t_scan_y1 = min(height, f_cy0 + max(10, int(f_ch * 0.08)))
    t_hits = np.where(
        _dark_brown_mask(rgb[t_scan_y0:t_scan_y1, hx0:hx1, :3]).mean(axis=1) > 0.65
    )[0]
    list_y0 = (t_scan_y0 + int(t_hits[-1]) + 1) if len(t_hits) > 0 else f_cy0

    b_scan_y0 = max(0, f_cy1 - max(10, int(f_ch * 0.08)))
    b_scan_y1 = min(height, f_cy1 + max(14, f_ch // 10))
    b_hits = np.where(
        _dark_brown_mask(rgb[b_scan_y0:b_scan_y1, hx0:hx1, :3]).mean(axis=1) > 0.65
    )[0]
    list_y1 = (b_scan_y0 + int(b_hits[0])) if len(b_hits) > 0 else f_cy1

    lw, lh = list_x1 - list_x0, list_y1 - list_y0
    if lw < eff_w * 0.16 or lh < height * 0.18:
        return None

    # Step 3: Locate the outer wooden modal frame around the list.
    ol_x0 = max(0, list_x0 - max(12, int(lw * 0.14)))
    ol_strip = rgb[list_y0:list_y1, ol_x0:list_x0, :3]
    if ol_strip.size == 0:
        return None
    ol_hits = np.where(
        (_wood_mask(ol_strip) | _dark_brown_mask(ol_strip)).mean(axis=0) > 0.50
    )[0]
    if len(ol_hits) == 0:
        return None
    fx0 = ol_x0 + int(ol_hits[0])

    or_x1 = min(width, list_x1 + max(16, int(lw * 0.16)))
    or_strip = rgb[list_y0:list_y1, list_x1:or_x1, :3]
    if or_strip.size == 0:
        return None
    or_hits = np.where(
        (_wood_mask(or_strip) | _dark_brown_mask(or_strip)).mean(axis=0) > 0.50
    )[0]
    if len(or_hits) == 0:
        return None
    fx1 = list_x1 + int(or_hits[-1]) + 1

    ob_y1 = min(height, list_y1 + max(12, int(lh * 0.16)))
    ob_strip = rgb[list_y1:ob_y1, list_x0:list_x1, :3]
    if ob_strip.size == 0:
        return None
    ob_hits = np.where(
        (_wood_mask(ob_strip) | _dark_brown_mask(ob_strip)).mean(axis=1) > 0.50
    )[0]
    if len(ob_hits) == 0:
        return None
    fy1 = list_y1 + int(ob_hits[-1]) + 1

    ot_y0 = max(0, list_y0 - int(lh * 0.36))
    ot_y1 = max(ot_y0 + 1, list_y0 - int(lh * 0.12))
    ot_strip = rgb[ot_y0:ot_y1, fx0:fx1, :3]
    if ot_strip.size == 0:
        return None
    ot_wood = _wood_mask(ot_strip)
    ot_mid0 = int((fx1 - fx0) * 0.22)
    ot_mid1 = max(ot_mid0 + 1, (fx1 - fx0) - ot_mid0)
    top_rows = np.where(
        (ot_wood.mean(axis=1) > 0.28) | (ot_wood[:, ot_mid0:ot_mid1].mean(axis=1) > 0.45)
    )[0]
    if len(top_rows) == 0:
        return None
    fy0 = ot_y0 + int(top_rows[0])

    fw, fh = fx1 - fx0, fy1 - fy0
    if not (eff_w * 0.20 <= fw <= width * 0.80 and height * 0.26 <= fh <= height * 0.85):
        return None
    if not (0.90 <= fw / max(1, fh) <= 1.75):
        return None

    # Step 4: Validate the red-and-white awning and wooden title plaque signature.
    hdr = rgb[fy0:min(list_y0, fy0 + max(12, int(fh * 0.14))), fx0:fx1, :3]
    if not _header_signature_valid(hdr):
        return None

    # Step 5: Assemble output rectangles.
    frame_rect = Rect(fx0, fy0, fw, fh)
    list_rect = Rect(list_x0, list_y0, lw, lh)
    ty0 = max(0, fy0 - max(4, fh // 80))
    ty1 = min(list_y0, fy0 + max(24, int(fh * 0.14)))
    title_rect = Rect(fx0, ty0, fw, max(1, ty1 - ty0))

    return ShopGeometry(frame_rect, list_rect, title_rect, width, height)


def geometry_still_valid(rgb: ImageArray | None, geom: ShopGeometry) -> bool:
    """Cheaply verify that a previously detected shop is still on screen.

    While the HUD is visible it overlaps the dark margin next to the shop and can
    confuse the full frame scan.  The shop's own card list and awning header are
    left untouched, so they are a reliable anchor for keeping the panel stable
    instead of treating a detector glitch as "shop closed".
    """
    if rgb is None or geom is None or getattr(rgb, "ndim", 0) != 3 or rgb.shape[2] < 3:
        return False
    height, width = rgb.shape[:2]
    lb = geom.list_box
    if lb.width < 60 or lb.height < 80:
        return False
    if lb.x < 0 or lb.y < 0 or lb.right > width or lb.bottom > height:
        return False

    crop = rgb[lb.y:lb.bottom, lb.x:lb.right, :3]
    if crop.size == 0 or float(_card_mask(crop).mean()) < 0.35:
        return False

    tb = geom.title_box
    if tb.width <= 0 or tb.height <= 0:
        return False
    tb = Rect(
        max(0, tb.x),
        max(0, tb.y),
        min(tb.width, width - max(0, tb.x)),
        min(tb.height, height - max(0, tb.y)),
    )
    title = rgb[tb.y:tb.bottom, tb.x:tb.right, :3]
    return _header_signature_valid(title)


def _apply_ignore_mask(
    grid: _UInt8Grid,
    sample_xs: NDArray[np.intp],
    sample_ys: NDArray[np.intp],
    origin_x: int,
    origin_y: int,
    ignore_rects: Sequence[Rect] | None,
) -> None:
    """Zero grid cells whose list-box-relative sampled position is ignored.

    ``sample_xs`` / ``sample_ys`` are the crop-relative sampled coordinates of
    each grid column / row; ``origin_*`` is the crop origin relative to
    ``list_box`` so absolute positions are ``origin + sample``.
    """
    import numpy as np

    if not ignore_rects or grid is None or getattr(grid, "size", 0) == 0:
        return
    xs = np.asarray(sample_xs, dtype=np.int64)
    ys = np.asarray(sample_ys, dtype=np.int64)
    if xs.size == 0 or ys.size == 0:
        return
    lx = origin_x + xs[np.newaxis, :]
    ly = origin_y + ys[:, np.newaxis]
    rows = min(grid.shape[0], ly.shape[0])
    cols = min(grid.shape[1], lx.shape[1])
    if rows <= 0 or cols <= 0:
        return
    lx = lx[:, :cols]
    ly = ly[:rows, :]
    mask = np.zeros((rows, cols), dtype=bool)
    for rect in ignore_rects:
        mask |= (lx >= rect.x) & (lx < rect.right) & (ly >= rect.y) & (ly < rect.bottom)
    if mask.any():
        sub = grid[:rows, :cols]
        sub[mask] = 0


def list_content_hash(
    rgb: ImageArray, geom: ShopGeometry, ignore_rects: Sequence[Rect] | None = None
) -> bytes:
    """Fast perceptual digest of the cream list box to skip OCR when unchanged."""
    import numpy as np

    lb = geom.list_box
    crop = rgb[lb.y:lb.bottom, lb.x:lb.right, :3]
    if crop.size == 0:
        return b""
    # Subsample to a coarse ~48x48 quantized grid so tiny video compression noise
    # does not trigger spurious re-OCR while any scroll/sell changes the digest.
    ys = np.linspace(0, crop.shape[0] - 1, 48).astype(int)
    xs = np.linspace(0, crop.shape[1] - 1, 48).astype(int)
    grid = (crop[np.ix_(ys, xs)] >> 4).astype(np.uint8)
    _apply_ignore_mask(grid, xs, ys, 0, 0, ignore_rects)
    return hashlib.blake2b(grid.tobytes(), digest_size=16).digest()


def _strided_crop_grid(
    frame_rgb: ImageArray,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    rows: int,
    cols: int,
) -> _UInt8Grid:
    """Clamp a crop to ``frame_rgb`` bounds and downsample via strided slicing."""
    import numpy as np

    h, w = frame_rgb.shape[:2]
    cy0 = max(0, min(h, y0))
    cy1 = max(cy0, min(h, y1))
    cx0 = max(0, min(w, x0))
    cx1 = max(cx0, min(w, x1))
    crop = frame_rgb[cy0:cy1, cx0:cx1]
    ch, cw = crop.shape[:2]
    if ch == 0 or cw == 0:
        return np.ascontiguousarray(crop, dtype=np.uint8)
    y_step = max(1, ch // max(1, rows))
    x_step = max(1, cw // max(1, cols))
    return np.ascontiguousarray(crop[::y_step, ::x_step], dtype=np.uint8)


def frame_grid(frame_rgb: ImageArray, rows: int = 36, cols: int = 64) -> _UInt8Grid:
    """Downsample a full RGB frame to a coarse resolution-independent uint8 grid."""
    import numpy as np

    h, w = frame_rgb.shape[:2]
    y_step = max(1, h // max(1, rows))
    x_step = max(1, w // max(1, cols))
    return np.ascontiguousarray(frame_rgb[::y_step, ::x_step], dtype=np.uint8)


def list_grid(
    frame_rgb: ImageArray,
    geom: ShopGeometry,
    rows: int = 24,
    cols: int = 32,
    ignore_rects: Sequence[Rect] | None = None,
) -> _UInt8Grid:
    """Sample the left 59.2% of ``geom.list_box`` (icons, names, stars, unit prices)."""
    import numpy as np

    lb = geom.list_box
    x0 = lb.x
    x1 = x0 + max(1, int(lb.width * 0.592)) if lb.width > 0 else x0
    grid = _strided_crop_grid(frame_rgb, x0, lb.y, x1, lb.bottom, rows, cols)
    if ignore_rects:
        ch = max(0, lb.height)
        cw = max(0, x1 - x0)
        y_step = max(1, ch // max(1, rows)) if ch else 1
        x_step = max(1, cw // max(1, cols)) if cw else 1
        ys: NDArray[np.intp] = np.arange(grid.shape[0]) * y_step
        xs: NDArray[np.intp] = np.arange(grid.shape[1]) * x_step
        grid = grid.copy()
        _apply_ignore_mask(grid, xs, ys, 0, 0, ignore_rects)
    return grid


def list_signature(
    frame_rgb: ImageArray,
    geom: ShopGeometry,
    rows: int = 64,
    cols: int = 64,
    ignore_rects: Sequence[Rect] | None = None,
) -> bytes:
    """Perceptual digest of the left 59.2% of the list, including unit prices.

    The coarse ``list_grid`` comparison is deliberately tolerant of tiny video
    noise, which also makes it blind to a single changed price digit.  This
    denser quantized digest is cheap (~0.1 ms) but sensitive enough to notice
    text and value changes, while still ignoring the right-side total price and
    ``PRODAT`` hover states.
    """
    import numpy as np

    lb = geom.list_box
    x1 = lb.x + max(1, int(lb.width * 0.592)) if lb.width > 0 else lb.x
    crop = frame_rgb[lb.y:lb.bottom, lb.x:x1, :3]
    if crop.size == 0:
        return b""
    ys = np.linspace(0, crop.shape[0] - 1, min(rows, crop.shape[0])).astype(int)
    xs = np.linspace(0, crop.shape[1] - 1, min(cols, crop.shape[1])).astype(int)
    grid = (crop[np.ix_(ys, xs)] >> 4).astype(np.uint8)
    _apply_ignore_mask(grid, xs, ys, 0, 0, ignore_rects)
    return hashlib.blake2b(grid.tobytes(), digest_size=16).digest()


def _edge_grid(crop: ImageArray, rows: int, cols: int) -> _UInt8Grid:
    """Local-contrast grid that ignores uniform background/hover tints."""
    import numpy as np

    if crop.size == 0 or crop.shape[0] < 2 or crop.shape[1] < 2:
        return np.zeros((0, 0), dtype=np.uint8)
    rgb = crop.astype(np.int32)
    gray = (rgb[:, :, 0] * 77 + rgb[:, :, 1] * 150 + rgb[:, :, 2] * 29) >> 8
    gx = np.abs(np.diff(gray, axis=1))[:-1, :]
    gy = np.abs(np.diff(gray, axis=0))[:, :-1]
    edges = np.clip(gx + gy, 0, 255).astype(np.uint8)
    h, w = edges.shape
    ys = np.linspace(0, h - 1, min(rows, h)).astype(int)
    xs = np.linspace(0, w - 1, min(cols, w)).astype(int)
    return np.ascontiguousarray(edges[np.ix_(ys, xs)], dtype=np.uint8)


def list_value_edges(
    frame_rgb: ImageArray,
    geom: ShopGeometry,
    rows: list[DetectedRow],
    rows_n: int = 12,
    cols_n: int = 32,
    ignore_rects: Sequence[Rect] | None = None,
) -> tuple[_UInt8Grid, ...]:
    """Edge grids for the name, unit-price and fish-icon area of each row.

    A price digit change creates strong local edges; a uniform hover/background
    tint does not.  Comparing these grids lets the service skip OCR for visual
    hover noise without missing a changed value.  The icon-zone grid ensures a
    shiny-star toggle or fish icon change is never silently swallowed; cells
    inside ``ignore_rects`` (e.g. the corner-gauge badge) are masked out.
    """
    import numpy as np

    lb = geom.list_box
    height, width = frame_rgb.shape[:2]
    result: list[_UInt8Grid] = []

    def _masked_edge_grid(x0: int, y0: int, x1: int, y1: int) -> _UInt8Grid:
        cx0, cx1 = max(0, x0), min(width, x1)
        cy0, cy1 = max(0, y0), min(height, y1)
        crop = frame_rgb[cy0:cy1, cx0:cx1, :3]
        grid = _edge_grid(crop, rows_n, cols_n)
        if ignore_rects and grid.size and crop.shape[0] >= 2 and crop.shape[1] >= 2:
            eh, ew = crop.shape[0] - 1, crop.shape[1] - 1
            ys = np.linspace(0, eh - 1, min(rows_n, eh)).astype(int)
            xs = np.linspace(0, ew - 1, min(cols_n, ew)).astype(int)
            grid = grid.copy()
            _apply_ignore_mask(grid, xs, ys, cx0 - lb.x, cy0 - lb.y, ignore_rects)
        return grid

    for row in rows:
        rr = row.row_rect
        name_y0 = lb.y + rr.y + int(rr.height * 0.04)
        name_y1 = lb.y + rr.y + max(6, int(rr.height * 0.58))
        name_x0 = lb.x + rr.x + int(rr.width * 0.235)
        name_x1 = lb.x + rr.x + int(rr.width * 0.595)
        result.append(_masked_edge_grid(name_x0, name_y0, name_x1, name_y1))
        if row.price_box is not None:
            pb = row.price_box
            price_y0, price_y1 = lb.y + pb.y, lb.y + pb.bottom
            price_x0, price_x1 = lb.x + pb.x, lb.x + pb.right
        else:
            price_y0 = lb.y + rr.y + int(rr.height * 0.52)
            price_y1 = lb.y + rr.y + int(rr.height * 0.94)
            price_x0 = lb.x + rr.x + int(rr.width * 0.41)
            price_x1 = lb.x + rr.x + int(rr.width * 0.59)
        result.append(_masked_edge_grid(price_x0, price_y0, price_x1, price_y1))
        icon_y0 = lb.y + rr.y + int(rr.height * 0.04)
        icon_y1 = lb.y + rr.y + int(rr.height * 0.96)
        icon_x0 = lb.x + rr.x + int(rr.width * 0.02)
        icon_x1 = lb.x + rr.x + int(rr.width * 0.23)
        result.append(_masked_edge_grid(icon_x0, icon_y0, icon_x1, icon_y1))
    return tuple(result)


def edge_signatures_changed(
    current: tuple[_UInt8Grid, ...],
    cached: tuple[_UInt8Grid, ...],
    threshold: int = 40,
) -> bool:
    """Return True when text/value edges changed beyond capture noise."""
    import numpy as np

    if not current or not cached or len(current) != len(cached):
        return True
    for left, right in zip(current, cached):
        if left.shape != right.shape:
            return True
        if np.any(np.abs(left.astype(np.int16) - right.astype(np.int16)) > threshold):
            return True
    return False


def title_grid(frame_rgb: ImageArray, geom: ShopGeometry, rows: int = 8, cols: int = 24) -> _UInt8Grid:
    """Sample ``geom.title_box`` via strided slicing to detect shop close/movement."""
    tb = geom.title_box
    return _strided_crop_grid(frame_rgb, tb.x, tb.y, tb.right, tb.bottom, rows, cols)


def grids_similar(
    a: _UInt8Grid | None,
    b: _UInt8Grid | None,
    max_mean_abs_diff: float = 2.0,
) -> bool:
    """Return True when two strided uint8 grids have matching shape and low MAD."""
    import numpy as np

    if a is None or b is None or a.shape != b.shape or a.size == 0:
        return False
    return float(np.abs(a.astype(np.int16) - b.astype(np.int16)).mean()) <= max_mean_abs_diff


def _find_divider_centers(list_rgb: ImageArray) -> list[int]:
    """Find Y coordinates of the dark-brown horizontal row dividers inside the list."""
    import numpy as np

    lh, lw = list_rgb.shape[:2]
    x0 = max(2, int(lw * 0.24))
    x1 = max(x0 + 10, int(lw * 0.88))
    strip = list_rgb[:, x0:x1]
    r = strip[:, :, 0].astype(np.int16)
    g = strip[:, :, 1].astype(np.int16)
    b = strip[:, :, 2].astype(np.int16)
    is_div = (r < 215) & (g < 185) & (b < 155) & ((r - b) >= 25) & ((r - g) >= 15)
    row_frac = is_div.mean(axis=1)
    ys = np.where(row_frac > 0.72)[0]
    centers: list[int] = []
    if len(ys) == 0:
        return centers
    edge_margin = max(4, lh // 45)
    max_thickness = max(8, lh // 30)
    start = prev = int(ys[0])
    for y in ys[1:]:
        yi = int(y)
        if yi <= prev + 2:
            prev = yi
        else:
            if (prev - start) <= max_thickness:
                center = (start + prev) // 2
                if edge_margin <= center <= lh - 1 - edge_margin:
                    centers.append(center)
            start = prev = yi
    if (prev - start) <= max_thickness:
        center = (start + prev) // 2
        if edge_margin <= center <= lh - 1 - edge_margin:
            centers.append(center)
    return centers


def _find_unit_price_box(row_rgb: ImageArray) -> Rect:
    """Locate the unit price digit area to the right of the green banknote icon."""
    import numpy as np

    rh, rw = row_rgb.shape[:2]
    sy0 = int(rh * 0.52)
    sy1 = min(rh, int(rh * 0.94))
    sx0 = int(rw * 0.30)
    sx1 = int(rw * 0.56)
    sub = row_rgb[sy0:sy1, sx0:sx1]
    px0 = int(rw * 0.415)
    if sub.size > 0:
        r = sub[:, :, 0].astype(np.int16)
        g = sub[:, :, 1].astype(np.int16)
        b = sub[:, :, 2].astype(np.int16)
        green = (g > 105) & ((g - r) > 22) & ((g - b) > 12)
        gx = np.where(green.sum(axis=0) >= max(2, (sy1 - sy0) // 10))[0]
        if len(gx) > 0:
            px0 = sx0 + int(gx[-1]) + 1
    px1 = min(int(rw * 0.59), px0 + max(36, int(rw * 0.14)))
    return Rect(px0, sy0, max(8, px1 - px0), max(8, sy1 - sy0))


def _crop_fish_thumbnail_png(row_rgb: ImageArray) -> bytes:
    """Crop the fish sprite from the left icon box and key out the background cleanly."""
    import numpy as np
    from PIL import Image

    rh, rw = row_rgb.shape[:2]
    y0 = max(0, int(rh * 0.04))
    y1 = min(rh, int(rh * 0.96))
    x0 = max(0, int(rw * 0.01))
    x1 = min(rw, int(rw * 0.22))
    crop = row_rgb[y0:y1, x0:x1, :3]
    if crop.size == 0 or crop.shape[0] < 8 or crop.shape[1] < 8:
        return b""

    ch, cw = crop.shape[:2]
    # Estimate cream background from crop border pixels.
    border = np.concatenate([crop[0, :], crop[-1, :], crop[:, 0], crop[:, -1]], axis=0)
    bg = np.median(border, axis=0).astype(np.int16)
    dist = np.abs(crop.astype(np.int16) - bg).sum(axis=2)
    is_bg_color = dist < 42

    # Flood-fill transparency from border-connected background components.
    # OpenCV's connected components is much faster than the former Python BFS
    # (about 20 ms saved for a seven-row list) and keeps light fish bellies opaque.
    import cv2

    _, labels = cv2.connectedComponents(is_bg_color.astype(np.uint8), connectivity=4)
    border_labels = np.unique(
        np.concatenate((labels[0, :], labels[-1, :], labels[:, 0], labels[:, -1]))
    )
    bg_labels = border_labels[border_labels != 0]
    visited = np.isin(labels, bg_labels) if bg_labels.size else np.zeros((ch, cw), dtype=bool)

    rgba = np.empty((ch, cw, 4), dtype=np.uint8)
    rgba[:, :, :3] = crop
    rgba[:, :, 3] = np.where(visited, 0, 255)

    # Trim transparent margins around the fish sprite.
    fg_y, fg_x = np.where(rgba[:, :, 3] > 0)
    if len(fg_y) >= 16:
        pad = 2
        ty0 = max(0, int(fg_y.min()) - pad)
        ty1 = min(ch, int(fg_y.max()) + pad + 1)
        tx0 = max(0, int(fg_x.min()) - pad)
        tx1 = min(cw, int(fg_x.max()) + pad + 1)
        rgba = rgba[ty0:ty1, tx0:tx1]

    pil = Image.fromarray(rgba, mode="RGBA")
    # Downscale thumbnail nicely for crisp HUD rendering.
    pil.thumbnail((96, 40), Image.Resampling.LANCZOS)
    buf = io.BytesIO()
    pil.save(buf, format="PNG", compress_level=1)
    return buf.getvalue()


def segment_shop_rows(
    rgb: ImageArray, geom: ShopGeometry, *, include_thumbnails: bool = True
) -> list[DetectedRow]:
    """Phase 2 row splitter: divide the card list into complete visible fish rows."""
    import numpy as np

    lb = geom.list_box
    list_rgb = rgb[lb.y:lb.bottom, lb.x:lb.right, :3]
    lh, lw = list_rgb.shape[:2]
    if lh < 60 or lw < 120:
        return []

    dividers = _find_divider_centers(list_rgb)
    # Infer standard row height from spacing between consecutive dividers,
    # falling back to 7 rows per list height.
    gaps = [b - a for a, b in zip(dividers, dividers[1:]) if lh * 0.08 <= (b - a) <= lh * 0.28]
    std_row_h = float(np.median(gaps)) if gaps else (lh / 7.0)

    boundaries = [0, *dividers, lh]
    rows: list[DetectedRow] = []
    min_visible_h = int(std_row_h * 0.60)
    content_w = lw

    for y0, y1 in zip(boundaries, boundaries[1:]):
        slice_h = y1 - y0
        if slice_h < min_visible_h:
            continue
        row_rgb = list_rgb[y0:y1, :content_w]
        # Skip empty trailing cream area when the player has fewer than 7 fish.
        if float(_card_mask(row_rgb).mean()) > 0.95:
            continue
        if slice_h > std_row_h * 1.65:
            btn_area = row_rgb[:, int(lw * 0.82):]
            br = btn_area[:, :, 0].astype(np.int16)
            bg = btn_area[:, :, 1].astype(np.int16)
            bb = btn_area[:, :, 2].astype(np.int16)
            blue_mask = (bb > 165) & (bg > 120) & (br < 120) & ((bb - br) > 55)
            if int(blue_mask.sum()) < max(12, int(lw * std_row_h * 0.008)):
                continue
        unit_box = _find_unit_price_box(row_rgb)
        price_box = Rect(unit_box.x, y0 + unit_box.y, unit_box.width, unit_box.height)
        fish_png = _crop_fish_thumbnail_png(row_rgb) if include_thumbnails else b""
        rows.append(DetectedRow(Rect(0, y0, content_w, slice_h), fish_png, price_box))
    return rows
