"""Platform-independent Phase 1 shop detection and Phase 2 row segmentation."""

from __future__ import annotations

import hashlib
import io
from collections import deque
from dataclasses import dataclass

from ..store import normalize


@dataclass(frozen=True)
class Rect:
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
    frame: Rect
    list_box: Rect
    title_box: Rect
    frame_width: int
    frame_height: int
    right_bg_edge: int = 0  # X coordinate where the room background behind the modal ends


@dataclass(frozen=True)
class DetectedRow:
    row_rect: Rect  # Coordinates relative to list_box
    fish_png: bytes
    price_box: Rect | None  # Orange sell button rect relative to list_box, if visible


_TITLE_KEYWORDS = (
    "bids",
    "john",
    "today",
    "nabidk",
    "dnes",
    "prodej",
    "market",
    "shop",
    "trh",
    "obchod",
)


def is_shop_title(text: str) -> bool:
    """Confirm the modal title belongs to John's Fishmarket sell dialog."""
    folded = normalize(text)
    if not folded:
        return False
    return any(keyword in folded for keyword in _TITLE_KEYWORDS)


def _cream_mask(arr):
    """Identify the light-cream background of the shop's fish list."""
    r = arr[:, :, 0]
    g = arr[:, :, 1]
    b = arr[:, :, 2]
    return (r > 230) & (g > 222) & (b > 188) & ((r.astype("int16") - b.astype("int16")) >= 10)


def _wood_mask(arr):
    """Identify warm wooden pixels forming the shop dialog frame."""
    r = arr[:, :, 0].astype("int16")
    g = arr[:, :, 1].astype("int16")
    b = arr[:, :, 2].astype("int16")
    return (r > 95) & (g > 35) & (g < 170) & (b < 72) & ((r - g) > 18) & ((g - b) > 12)


def _longest_run(indices, max_gap: int = 4):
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


def detect_shop_geometry(rgb) -> ShopGeometry | None:
    """Phase 1 detector (<2 ms, no OCR): locate John's shop dialog in an RGB frame.

    Expects an (H, W, 3) uint8 numpy array. Works proportionally across resolutions.
    """
    import numpy as np

    if rgb is None or rgb.ndim != 3 or rgb.shape[2] < 3:
        return None
    height, width = rgb.shape[:2]
    if width < 400 or height < 240:
        return None

    # Downsample large frames by 2x for fast Phase 1 scanning (<2 ms).
    step = 2 if width >= 1200 and height >= 700 else 1
    small = rgb[::step, ::step, :3]
    sh, sw = small.shape[:2]

    # Step 1: Locate the bright cream interior of the shop dialog.
    cream = _cream_mask(small)
    row_hits = np.where(cream.sum(axis=1) > sw * 0.10)[0]
    col_hits = np.where(cream.sum(axis=0) > sh * 0.16)[0]
    y_run = _longest_run(row_hits, max_gap=max(12, sh // 12))
    x_run = _longest_run(col_hits, max_gap=max(12, sw // 16))
    if y_run is None or x_run is None:
        return None

    cy0, cy1 = y_run
    cx0, cx1 = x_run
    cw, ch = cx1 - cx0, cy1 - cy0
    if not (sw * 0.15 <= cw <= sw * 0.65 and sh * 0.24 <= ch <= sh * 0.80):
        return None
    if float(cream[cy0:cy1, cx0:cx1].mean()) < 0.35:
        return None

    # Step 2: Scan outward from the cream interior to find the nearest wooden frame band
    # on all 4 sides (avoids matching the top status bar or bottom wooden dock).
    wood = _wood_mask(small)

    def _nearest_wood_band(indices: range, axis: str) -> tuple[int, int] | None:
        band_start = band_end = None
        for idx in indices:
            if axis == "y":
                frac = float(wood[idx, cx0:cx1].mean())
            else:
                frac = float(wood[sy0:sy1, idx].mean())
            if frac > 0.45:
                if band_start is None:
                    band_start = band_end = idx
                else:
                    band_end = idx
            elif band_start is not None:
                break
        if band_start is None:
            return None
        return (min(band_start, band_end), max(band_start, band_end))

    mid_y = (cy0 + cy1) // 2
    top_search_start = max(0, cy0 + max(4, ch // 12))
    top_search_end = max(-1, cy0 - int(sh * 0.24))
    top_band = _nearest_wood_band(range(top_search_start, top_search_end, -1), "y")

    bot_search_start = min(sh - 1, cy1 - max(2, ch // 20))
    bot_search_end = min(sh, cy1 + int(sh * 0.14))
    bot_band = _nearest_wood_band(range(bot_search_start, bot_search_end), "y")
    if top_band is None or bot_band is None:
        return None

    sy0, sy1 = top_band[0], bot_band[1]
    frame_h = sy1 - sy0
    if not (sh * 0.30 <= frame_h <= sh * 0.88):
        return None

    # Scan left from cx0 (past John's portrait) and right from cx1 for vertical wood borders.
    left_wood_cols = [
        x for x in range(max(0, cx0 - int(sw * 0.30)), min(sw, cx0 + max(2, cw // 10)))
        if float(wood[sy0:sy1, x].mean()) > 0.45
    ]
    right_band = _nearest_wood_band(
        range(max(0, cx1 - max(2, cw // 12)), min(sw, cx1 + int(sw * 0.12))), "x"
    )
    if not left_wood_cols or right_band is None:
        return None
    # Left wood border is the outermost contiguous vertical wood strip inside the scan range.
    left_run = _longest_run(left_wood_cols, max_gap=3)
    if left_run is None:
        return None
    sx0, sx1 = left_run[0], right_band[1]
    frame_w = sx1 - sx0
    if not (sw * 0.22 <= frame_w <= sw * 0.85):
        return None
    frame_aspect = frame_w / max(1, frame_h)
    if not (0.95 <= frame_aspect <= 1.75):
        return None

    # Step 3: Validate the yellow title lettering in the top strip inside the wooden frame.
    title_y0 = sy0 + max(3, int(frame_h * 0.03))
    title_y1 = sy0 + max(title_y0 - sy0 + 4, int(frame_h * 0.17))
    title_x0 = sx0 + max(4, int(frame_w * 0.05))
    title_x1 = sx1 - max(4, int(frame_w * 0.05))
    title_strip = small[title_y0:title_y1, title_x0:title_x1]
    if title_strip.size == 0:
        return None
    yellow = (title_strip[:, :, 0] > 210) & (title_strip[:, :, 1] > 180) & (title_strip[:, :, 2] < 125)
    yellow_ratio = float(yellow.mean())
    if not (0.015 <= yellow_ratio <= 0.35):
        return None

    # Step 4: Pinpoint the cream fish list rectangle inside the lower-right interior of the frame.
    inner_x0 = sx0 + int(frame_w * 0.20)
    inner_x1 = sx0 + int(frame_w * 0.96)
    inner_y0 = title_y1
    inner_y1 = sy0 + int(frame_h * 0.98)
    inner_cream = cream[inner_y0:inner_y1, inner_x0:inner_x1]
    if inner_cream.size == 0 or float(inner_cream.mean()) < 0.38:
        return None

    ir_rows = np.where(inner_cream.mean(axis=1) > 0.30)[0]
    ir_cols = np.where(inner_cream.mean(axis=0) > 0.30)[0]
    if len(ir_rows) == 0 or len(ir_cols) == 0:
        return None
    ly0 = inner_y0 + int(ir_rows[0])
    ly1 = inner_y0 + int(ir_rows[-1])
    lx0 = inner_x0 + int(ir_cols[0])
    lx1 = inner_x0 + int(ir_cols[-1])
    if (lx1 - lx0) < frame_w * 0.45 or (ly1 - ly0) < frame_h * 0.55:
        return None

    # Scale coordinates back to full image coordinates.
    def scale(val: int, limit: int) -> int:
        return max(0, min(limit, val * step))

    fx0, fx1 = scale(sx0, width), scale(sx1 + 1, width)
    fy0, fy1 = scale(sy0, height), scale(sy1 + 1, height)
    clx0, clx1 = scale(lx0, width), scale(lx1 + 1, width)
    cly0, cly1 = scale(ly0, height), scale(ly1 + 1, height)

    frame_rect = Rect(fx0, fy0, fx1 - fx0, fy1 - fy0)
    list_rect = Rect(clx0, cly0, clx1 - clx0, cly1 - cly0)
    title_rect = Rect(fx0, fy0, fx1 - fx0, max(1, cly0 - fy0))

    # Measure where the brighter Fishmarket room backdrop behind the wooden modal ends
    # so the HUD sits cleanly in the dark margin without overlapping the room wall.
    scan_x0 = frame_rect.right
    scan_x1 = min(width, frame_rect.right + max(20, int(frame_rect.width * 0.14)))
    scan_y0 = frame_rect.y + max(8, frame_rect.height // 10)
    scan_y1 = max(scan_y0 + 1, frame_rect.bottom - max(8, frame_rect.height // 10))
    right_bg_edge = frame_rect.right
    if scan_x1 > scan_x0:
        strip = rgb[scan_y0:scan_y1, scan_x0:scan_x1, :3]
        col_bright = strip.mean(axis=(0, 2))
        dark_cols = np.where(col_bright < 26.0)[0]
        if len(dark_cols) > 0:
            right_bg_edge = scan_x0 + int(dark_cols[0])
        else:
            right_bg_edge = frame_rect.right + int(frame_rect.width * 0.055)

    return ShopGeometry(frame_rect, list_rect, title_rect, width, height, right_bg_edge)


def geometry_still_valid(rgb, geom: ShopGeometry) -> bool:
    """Cheaply verify that a previously detected shop is still on screen.

    While the HUD is visible it overlaps the dark margin next to the shop and can
    confuse the full frame scan.  The shop's own cream list and yellow title are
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
    if crop.size == 0 or float(_cream_mask(crop).mean()) < 0.35:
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
    if title.size == 0:
        return False
    yellow = (title[:, :, 0] > 210) & (title[:, :, 1] > 180) & (title[:, :, 2] < 125)
    return 0.005 <= float(yellow.mean()) <= 0.40


def list_content_hash(rgb, geom: ShopGeometry) -> bytes:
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
    return hashlib.blake2b(grid.tobytes(), digest_size=16).digest()


def _find_divider_centers(list_rgb) -> list[int]:
    """Find Y coordinates of the beige horizontal row dividers inside the cream list."""
    import numpy as np

    lh, lw = list_rgb.shape[:2]
    # Exclude left padding and right scrollbar (~7% width on right).
    x0 = max(2, int(lw * 0.03))
    x1 = max(x0 + 10, int(lw * 0.90))
    strip = list_rgb[:, x0:x1]
    # Divider pixels are warm beige/tan: noticeably darker than cream [248, 241, 224],
    # specifically R ~ 215..242, G ~ 195..228, B ~ 135..185 across >65% of row width.
    r = strip[:, :, 0].astype(np.int16)
    g = strip[:, :, 1].astype(np.int16)
    b = strip[:, :, 2].astype(np.int16)
    is_div = (
        (r >= 205) & (r <= 244)
        & (g >= 185) & (g <= 230)
        & (b >= 125) & (b <= 185)
        & ((r - b) >= 42)
        & ((g - b) >= 28)
    )
    row_frac = is_div.mean(axis=1)
    ys = np.where(row_frac > 0.62)[0]
    centers: list[int] = []
    if len(ys) == 0:
        return centers
    start = prev = int(ys[0])
    for y in ys[1:]:
        yi = int(y)
        if yi <= prev + 2:
            prev = yi
        else:
            if (prev - start) <= max(10, lh // 30):
                centers.append((start + prev) // 2)
            start = prev = yi
    if (prev - start) <= max(10, lh // 30):
        centers.append((start + prev) // 2)
    return centers


def _find_sell_button(row_rgb) -> Rect | None:
    """Locate the orange Sell price button within a single row slice (relative coords)."""
    import numpy as np

    rh, rw = row_rgb.shape[:2]
    if rh < 24 or rw < 80:
        return None
    # Orange Sell button lives in the right half of the row.
    x_start = int(rw * 0.58)
    sub = row_rgb[:, x_start:]
    r = sub[:, :, 0]
    g = sub[:, :, 1]
    b = sub[:, :, 2]
    orange = (r > 215) & (g > 105) & (g < 215) & (b < 65)
    min_w = max(14, int(rw * 0.06))
    min_h = max(10, int(rh * 0.14))
    y_hits = np.where(orange.sum(axis=1) >= min_w)[0]
    y_run = _longest_run(y_hits, max_gap=3)
    if y_run is None or (y_run[1] - y_run[0]) < min_h:
        return None
    by0, by1 = y_run
    x_hits = np.where(orange[by0:by1 + 1, :].sum(axis=0) >= max(6, (by1 - by0) // 2))[0]
    x_run = _longest_run(x_hits, max_gap=5)
    if x_run is None or (x_run[1] - x_run[0]) < min_w:
        return None
    bx0, bx1 = x_run
    return Rect(x_start + bx0, by0, bx1 - bx0 + 1, by1 - by0 + 1)


def _crop_fish_thumbnail_png(row_rgb) -> bytes:
    """Crop the fish sprite from a shop row and key out the cream border cleanly."""
    import numpy as np
    from PIL import Image

    rh, rw = row_rgb.shape[:2]
    # Fish image sits on the left/center-left cleanly below the title text descenders.
    y0 = int(rh * 0.32)
    y1 = min(rh, int(rh * 0.96))
    x0 = max(0, int(rw * 0.02))
    x1 = min(rw, int(rw * 0.56))
    crop = row_rgb[y0:y1, x0:x1, :3]
    if crop.size == 0 or crop.shape[0] < 8 or crop.shape[1] < 8:
        return b""

    ch, cw = crop.shape[:2]
    # Estimate cream background from crop border pixels.
    border = np.concatenate([crop[0, :], crop[-1, :], crop[:, 0], crop[:, -1]], axis=0)
    bg = np.median(border, axis=0).astype(np.int16)
    dist = np.abs(crop.astype(np.int16) - bg).sum(axis=2)
    is_bg_color = dist < 42

    # Flood-fill transparency strictly from border pixels so light fish bellies stay opaque.
    visited = np.zeros((ch, cw), dtype=bool)
    queue: deque[tuple[int, int]] = deque()
    for x in range(cw):
        if is_bg_color[0, x]:
            visited[0, x] = True
            queue.append((0, x))
        if is_bg_color[ch - 1, x] and not visited[ch - 1, x]:
            visited[ch - 1, x] = True
            queue.append((ch - 1, x))
    for y in range(ch):
        if is_bg_color[y, 0] and not visited[y, 0]:
            visited[y, 0] = True
            queue.append((y, 0))
        if is_bg_color[y, cw - 1] and not visited[y, cw - 1]:
            visited[y, cw - 1] = True
            queue.append((y, cw - 1))

    while queue:
        cy, cx = queue.popleft()
        for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
            if 0 <= ny < ch and 0 <= nx < cw and not visited[ny, nx] and is_bg_color[ny, nx]:
                visited[ny, nx] = True
                queue.append((ny, nx))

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
    pil.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def segment_shop_rows(rgb, geom: ShopGeometry) -> list[DetectedRow]:
    """Phase 2 row splitter: divide the cream list into complete visible fish rows."""
    import numpy as np

    lb = geom.list_box
    list_rgb = rgb[lb.y:lb.bottom, lb.x:lb.right, :3]
    lh, lw = list_rgb.shape[:2]
    if lh < 60 or lw < 120:
        return []

    dividers = _find_divider_centers(list_rgb)
    # Infer standard row height from spacing between consecutive dividers,
    # falling back to John's dialog ratio (~3.26 rows per list height).
    gaps = [b - a for a, b in zip(dividers, dividers[1:]) if b - a >= lh * 0.18]
    if gaps:
        std_row_h = float(np.median(gaps))
    else:
        std_row_h = lh / 3.26

    boundaries = [0, *dividers, lh]
    rows: list[DetectedRow] = []
    min_visible_h = int(std_row_h * 0.58)
    content_w = max(40, int(lw * 0.94))

    for y0, y1 in zip(boundaries, boundaries[1:]):
        slice_h = y1 - y0
        if slice_h < min_visible_h:
            continue
        row_rgb = list_rgb[y0:y1, :content_w]
        # Skip empty cream tail when player has fewer than 3 fish.
        cream_frac = float(_cream_mask(row_rgb).mean())
        if cream_frac > 0.96:
            continue
        sell_btn = _find_sell_button(row_rgb)
        price_box = (
            Rect(sell_btn.x, y0 + sell_btn.y, sell_btn.width, sell_btn.height)
            if sell_btn is not None
            else None
        )
        fish_png = _crop_fish_thumbnail_png(row_rgb)
        rows.append(DetectedRow(Rect(0, y0, content_w, slice_h), fish_png, price_box))
    return rows
