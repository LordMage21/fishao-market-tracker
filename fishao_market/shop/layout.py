"""Cross-platform HUD window placement beside the Fishmarket dialog."""

from __future__ import annotations

from .detector import Rect, ShopGeometry

HUD_FRAME_BORDER: int = 6
HUD_HEADER_HEIGHT: int = 28
HUD_MAX_VISIBLE_ROWS: int = 8
HUD_VERTICAL_PADDING: int = 0

HUD_STYLE_INLINE_PILLS: str = "inline_pills"
HUD_STYLE_CORNER_GAUGE: str = "corner_gauge"
HUD_STYLE_FLOATING_TABS: str = "floating_tabs"
HUD_STYLE_SIDE_PANEL: str = "side_panel"
HUD_STYLES: tuple[str, ...] = (
    HUD_STYLE_INLINE_PILLS,
    HUD_STYLE_CORNER_GAUGE,
    HUD_STYLE_FLOATING_TABS,
    HUD_STYLE_SIDE_PANEL,
)


def _body_height(list_box: Rect, row_count: int) -> int:
    """Scale the row body height for the number of visible rows (max 8)."""
    count = max(1, min(row_count, HUD_MAX_VISIBLE_ROWS))
    if count == 7:
        return list_box.height
    if count < 7 and list_box.width > 0:
        # Rust segment.rs crops list_box tightly to the visible rows
        # (standard row height ~ 0.0984 * width); avoid shrinking it twice.
        expected_row_h = list_box.width * 0.0984
        expected_full_h = expected_row_h * 7.0
        expected_rows_h = expected_row_h * count
        if abs(list_box.height - expected_rows_h) < abs(list_box.height - expected_full_h):
            return list_box.height
    return round(list_box.height * (count / 7.0))


def compute_hud_rect(
    origin_x: int,
    origin_y: int,
    geom: ShopGeometry,
    row_count: int,
    dpr: float = 1.0,
    style: str = HUD_STYLE_SIDE_PANEL,
) -> Rect:
    """Place a compact HUD panel flush against the shop dialog's outer right edge.

    All returned coordinates are in physical pixels relative to ``(origin_x, origin_y)``:
    - ``side_panel``: ``x`` attaches flush at ``geom.frame.right`` (0 px gap) while staying left of
      the right-side game HUD icons (``0.942 * frame_width``), falling back cleanly
      on tight or narrow frames; ``y`` and ``height`` align HUD rows 1-to-1 with
      ``geom.list_box``.
    - ``inline_pills`` / ``corner_gauge``: the transparent overlay canvas sits
      directly over ``geom.list_box`` and rows distribute across its height.
    - ``floating_tabs``: docked flush at ``geom.frame.right`` (0 px gap) with no
      header or border, vertically aligned 1:1 with the visible fish rows.
    """
    frame = geom.frame
    list_box = geom.list_box
    fw = geom.frame_width
    fh = geom.frame_height
    scale = max(1.0, float(dpr or 1.0))

    if style in (HUD_STYLE_INLINE_PILLS, HUD_STYLE_CORNER_GAUGE):
        body_px = _body_height(list_box, row_count)
        return Rect(
            origin_x + list_box.x,
            origin_y + list_box.y,
            list_box.width,
            max(24, body_px),
        )

    if style == HUD_STYLE_FLOATING_TABS:
        rel_x = frame.right
        right_safe = int(fw * 0.942)
        avail_right = max(0, right_safe - rel_x)
        preferred_w = max(
            round(108 * scale),
            round(frame.width * 0.170),
        )
        min_safe_w = round(92 * scale)
        if avail_right >= min_safe_w:
            hud_w = min(preferred_w, avail_right)
        else:
            tight_right = max(rel_x, fw - max(8, round(8 * scale)))
            tight_avail = tight_right - rel_x
            if tight_avail >= min_safe_w:
                hud_w = min(preferred_w, tight_avail)
            else:
                max_avail = max(0, (fw - 4) - rel_x)
                if max_avail >= 80:
                    hud_w = min(preferred_w, max_avail)
                else:
                    hud_w = min(preferred_w, max(80, fw - 8))
                    rel_x = max(4, fw - hud_w - 4)

        hud_h = max(24, _body_height(list_box, row_count))
        rel_y = list_box.y

        margin_y = 4
        max_h = max(24, fh - margin_y * 2)
        if hud_h > max_h:
            hud_h = max_h
        if rel_y < margin_y:
            rel_y = margin_y
        elif rel_y + hud_h > fh - margin_y:
            rel_y = max(margin_y, fh - hud_h - margin_y)

        return Rect(origin_x + rel_x, origin_y + rel_y, hud_w, hud_h)

    # side_panel (default): exact existing geometry.
    border_px = round(HUD_FRAME_BORDER * scale)
    header_px = round(HUD_HEADER_HEIGHT * scale)

    rel_x = frame.right
    right_safe = int(fw * 0.942)
    avail_right = max(0, right_safe - rel_x)

    min_pref_w = round(280 * scale)
    max_pref_w = round(480 * scale)
    preferred_w = max(min_pref_w, min(max_pref_w, int(frame.width * 0.74)))
    min_safe_w = round(220 * scale)

    if avail_right >= min_safe_w:
        hud_w = min(preferred_w, avail_right)
    else:
        tight_right = max(rel_x, fw - max(8, round(8 * scale)))
        tight_avail = tight_right - rel_x
        if tight_avail >= min_safe_w:
            hud_w = min(preferred_w, tight_avail)
        else:
            max_avail = max(0, (fw - 4) - rel_x)
            if max_avail >= 160:
                hud_w = min(preferred_w, max_avail)
            else:
                hud_w = min(preferred_w, max(160, fw - 8))
                rel_x = max(4, fw - hud_w - 4)

    body_px = _body_height(list_box, row_count)

    hud_h = body_px + border_px * 2 + header_px
    rel_y = list_box.y - border_px - header_px

    margin_y = 4
    max_h = max(80, fh - margin_y * 2)
    if hud_h > max_h:
        hud_h = max_h
    if rel_y < margin_y:
        rel_y = margin_y
    elif rel_y + hud_h > fh - margin_y:
        rel_y = max(margin_y, fh - hud_h - margin_y)

    return Rect(origin_x + rel_x, origin_y + rel_y, hud_w, hud_h)


def overlay_footprint_rects(
    style: str, list_box: Rect, row_count: int, dpr: float = 1.0
) -> list[Rect]:
    """List-box-relative rects covered by an in-shop overlay style.

    Rects mirror the renderer geometry for ``inline_pills`` / ``corner_gauge``
    (plus antialiasing/border fringe) and are clamped to
    ``(0, 0, list_box.width, list_box.height)`` so detection can mask overlay
    pixels out of list signatures. ``dpr`` scales the renderer's minimum
    badge sizes in physical capture pixels. Styles that never cover the list
    box (``floating_tabs``, ``side_panel``) return ``[]``.
    """
    if row_count <= 0 or style not in (HUD_STYLE_INLINE_PILLS, HUD_STYLE_CORNER_GAUGE):
        return []
    w = list_box.width
    h = list_box.height
    if w <= 0 or h <= 0:
        return []
    scale = max(1.0, float(dpr or 1.0))
    body_h = _body_height(list_box, row_count)
    n = row_count

    def _inflate_clamp(x0: int, y0: int, x1: int, y1: int, pad: int = 3) -> Rect | None:
        cx0 = max(0, x0 - pad)
        cy0 = max(0, y0 - pad)
        cx1 = min(w, x1 + pad)
        cy1 = min(h, y1 + pad)
        if cx1 <= cx0 or cy1 <= cy0:
            return None
        return Rect(cx0, cy0, cx1 - cx0, cy1 - cy0)

    rects: list[Rect] = []
    for idx in range(n):
        ry = round(idx * body_h / n)
        ry_next = round((idx + 1) * body_h / n)
        row_h = ry_next - ry
        if row_h <= 0:
            continue
        candidates: list[tuple[int, int, int, int, int]] = []
        if style == HUD_STYLE_INLINE_PILLS:
            candidates.append(
                (
                    round(w * 0.501),
                    ry + round(row_h * 0.14),
                    round(w * 0.592),
                    ry + round(row_h * 0.87),
                    3,
                )
            )
        else:
            bx = round(w * 0.008)
            by = ry + max(2, round(row_h * 0.065))
            bw = max(round(26 * scale), round(w * 0.072))
            bh = max(round(13 * scale), round(row_h * 0.275))
            candidates.append((bx, by, bx + bw, by + bh, 3))
            candidates.append(
                (
                    round(w * 0.444),
                    ry + round(row_h * 0.49),
                    round(w * 0.586),
                    ry + round(row_h * 0.79),
                    2,
                )
            )
            candidates.append(
                (
                    round(w * 0.248),
                    ry + round(row_h * 0.84),
                    round(w * 0.984),
                    ry + round(row_h * 0.93),
                    3,
                )
            )
        for x0, y0, x1, y1, pad in candidates:
            rect = _inflate_clamp(x0, y0, x1, y1, pad=pad)
            if rect is not None:
                rects.append(rect)
    return rects
