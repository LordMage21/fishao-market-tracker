"""Cross-platform HUD window placement beside the Fishmarket dialog."""

from __future__ import annotations

from .detector import Rect, ShopGeometry

HUD_FRAME_BORDER = 6
HUD_HEADER_HEIGHT = 28
HUD_ROW_HEIGHT = 50
HUD_MAX_VISIBLE_ROWS = 8
HUD_VERTICAL_PADDING = 0


def compute_hud_rect(
    origin_x: int,
    origin_y: int,
    geom: ShopGeometry,
    row_count: int,
    dpr: float = 1.0,
) -> Rect:
    """Place a compact HUD panel flush against the shop dialog's outer right edge.

    All returned coordinates are in physical pixels relative to ``(origin_x, origin_y)``:
    - ``x`` attaches flush at ``geom.frame.right`` (0 px gap) while staying left of
      the right-side game HUD icons (``0.942 * frame_width``), falling back cleanly
      on tight or narrow frames.
    - ``y`` and ``height`` align HUD rows 1-to-1 horizontally with ``geom.list_box``
      across arbitrary monitor resolutions and Windows DPI scales.
    """
    frame = geom.frame
    list_box = geom.list_box
    fw = geom.frame_width
    fh = geom.frame_height
    scale = max(1.0, float(dpr or 1.0))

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

    count = max(1, min(row_count, HUD_MAX_VISIBLE_ROWS))
    if count == 7:
        body_px = list_box.height
    else:
        body_px = round(list_box.height * (count / 7.0))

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
