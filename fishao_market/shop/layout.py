"""Cross-platform HUD window placement beside the Fishmarket dialog."""

from __future__ import annotations

from .detector import Rect, ShopGeometry

HUD_FRAME_BORDER = 6
HUD_HEADER_HEIGHT = 32
HUD_ROW_HEIGHT = 52
HUD_VERTICAL_PADDING = 8


def compute_hud_rect(
    origin_x: int,
    origin_y: int,
    geom: ShopGeometry,
    row_count: int,
) -> Rect:
    """Place a compact HUD panel cleanly in the dark margin to the right of the shop.

    - Strictly smaller than the shop frame (both narrower and shorter).
    - Clears the Fishmarket room overhang behind the wooden modal (``right_bg_edge``).
    - Stops cleanly before the right-edge ROD / BAIT / LINE widgets.
    - Vertically centered on ``shop.frame.center_y``.
    """
    frame = geom.frame
    fw = geom.frame_width
    fh = geom.frame_height

    room_edge = max(frame.right, geom.right_bg_edge)
    side_margin = max(14, int(fw * 0.010))
    left_limit = room_edge + side_margin
    right_limit = int(fw * 0.942) - side_margin
    avail_right = max(0, right_limit - left_limit)

    preferred_w = min(int(frame.width * 0.58), 424)
    if avail_right >= 280:
        hud_w = max(280, min(preferred_w, avail_right))
        # Center horizontally within the dark margin between room edge and right-side HUD.
        rel_x = left_limit + (avail_right - hud_w) // 2
    else:
        hud_w = max(260, min(preferred_w, max(260, fw - 24)))
        rel_x = max(12, fw - hud_w - 12)

    visible_rows = max(1, min(row_count, 5))
    desired_h = (
        HUD_FRAME_BORDER * 2
        + HUD_HEADER_HEIGHT
        + visible_rows * HUD_ROW_HEIGHT
        + HUD_VERTICAL_PADDING
    )
    max_h = max(120, int(frame.height * 0.78))
    hud_h = min(desired_h, max_h)

    # Align vertical centers of the HUD panel and the shop dialog.
    rel_y = int(round(frame.center_y - hud_h / 2.0))
    rel_y = max(8, min(max(8, fh - hud_h - 8), rel_y))

    return Rect(origin_x + rel_x, origin_y + rel_y, hud_w, hud_h)
