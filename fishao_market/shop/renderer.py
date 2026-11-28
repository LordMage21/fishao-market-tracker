"""Offscreen ARGB32 QImage renderer for the passive Fishmarket HUD panel.

Styled to match John's FISHAO shop dialog: sharp 90-degree corners, warm wooden
bevel frame, cream/skin-tone parchment body (#F8F1E0) and high-contrast warm
brown typography.
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QLinearGradient, QPainter, QPen

from .analyzer import HudRow
from .layout import HUD_FRAME_BORDER, HUD_HEADER_HEIGHT, HUD_ROW_HEIGHT, HUD_VERTICAL_PADDING

# Warm wooden frame & skin/cream shop palette sampled directly from John's dialog.
_WOOD_OUTER = QColor(89, 41, 0)         # #592900 crisp dark outer outline
_WOOD_HIGHLIGHT = QColor(238, 186, 107) # #EEBA6B warm bevel highlight
_WOOD_TOP = QColor(186, 98, 10)         # #BA620A rich warm wood top
_WOOD_BOTTOM = QColor(139, 69, 0)       # #8B4500 deep wood bottom
_WOOD_INNER = QColor(112, 52, 8)        # #703408 inner trim line

_BG_CREAM = QColor(248, 241, 224)       # #F8F1E0 exact shop list cream/skin tone
_BG_HEADER = QColor(239, 224, 182)      # #EFE0B6 warm parchment header
_BG_ROW_ALT = QColor(242, 232, 204)     # #F2E8CC subtle alternating row
_DIVIDER = QColor(224, 204, 148)        # #E0CC94 shop-style horizontal divider

_TEXT_HEADER = QColor(94, 54, 16)       # #5E3610 header brown
_TEXT_MAIN = QColor(58, 32, 10)         # #3A200A crisp dark espresso
_TEXT_MUTED = QColor(122, 91, 58)       # #7A5B3A muted brown for estimated ranges

_COLOR_UP = QColor(24, 110, 62)         # #186E3E high-contrast forest green
_PILL_UP = QColor(218, 242, 224)        # #DAF2E0 soft warm green tint
_PILL_UP_BORDER = QColor(148, 204, 166)

_COLOR_DOWN = QColor(174, 46, 36)       # #AE2E24 high-contrast warm red
_PILL_DOWN = QColor(250, 222, 216)      # #FADED8 soft warm coral tint
_PILL_DOWN_BORDER = QColor(226, 160, 150)

_COLOR_NEUTRAL = QColor(102, 76, 46)
_PILL_NEUTRAL = QColor(234, 222, 192)
_PILL_NEUTRAL_BORDER = QColor(204, 186, 142)


def render_hud_image(
    rows: list[HudRow],
    width: int,
    height: int,
    headers: dict[str, str],
    empty_text: str = "",
) -> QImage:
    """Render the sharp-edged cream/wood HUD panel into an ARGB32 premultiplied QImage.

    Column order strictly left-to-right:
    Fish thumbnail -> Fish name -> Min price -> % vs typical -> Max price.
    """
    width = max(260, int(width))
    height = max(100, int(height))
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    b = HUD_FRAME_BORDER

    # 1. Sharp 90-degree wooden outer frame matching FISHAO's shop dialog.
    wood_grad = QLinearGradient(0, 0, 0, height)
    wood_grad.setColorAt(0.0, _WOOD_TOP)
    wood_grad.setColorAt(1.0, _WOOD_BOTTOM)
    painter.fillRect(QRect(0, 0, width, height), wood_grad)

    # Outer 1px dark outline + 1px warm inner bevel highlight on top/left.
    painter.setPen(QPen(_WOOD_OUTER, 1))
    painter.drawRect(0, 0, width - 1, height - 1)
    painter.setPen(QPen(_WOOD_HIGHLIGHT, 1))
    painter.drawLine(1, 1, width - 2, 1)
    painter.drawLine(1, 1, 1, height - 2)

    # 2. Inner sharp cream/skin parchment surface.
    inner_x = b
    inner_y = b
    inner_w = width - b * 2
    inner_h = height - b * 2
    painter.fillRect(QRect(inner_x, inner_y, inner_w, inner_h), _BG_CREAM)

    # Inner dark trim right around the cream surface.
    painter.setPen(QPen(_WOOD_INNER, 1))
    painter.drawRect(inner_x - 1, inner_y - 1, inner_w + 1, inner_h + 1)

    # 3. Header bar inside the wooden frame.
    painter.fillRect(QRect(inner_x, inner_y, inner_w, HUD_HEADER_HEIGHT), _BG_HEADER)
    painter.setPen(QPen(_DIVIDER, 1))
    painter.drawLine(inner_x, inner_y + HUD_HEADER_HEIGHT - 1, inner_x + inner_w - 1, inner_y + HUD_HEADER_HEIGHT - 1)

    # Compute cleanly aligned column positions inside inner_w.
    pad = 10
    thumb_w = 54
    min_w = 54
    pct_w = 84
    max_w = 54
    gap = 6
    right_cols = min_w + pct_w + max_w + gap * 3
    name_w = max(68, inner_w - pad * 2 - thumb_w - right_cols - gap)

    x_thumb = inner_x + pad
    x_name = x_thumb + thumb_w + gap
    x_min = x_name + name_w + gap
    x_pct = x_min + min_w + gap
    x_max = x_pct + pct_w + gap

    hdr_font = QFont()
    hdr_font.setPixelSize(11)
    hdr_font.setBold(True)
    painter.setFont(hdr_font)
    painter.setPen(_TEXT_HEADER)
    painter.drawText(
        QRect(x_thumb, inner_y, thumb_w + gap + name_w, HUD_HEADER_HEIGHT),
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
        headers.get("fish", "Ryba"),
    )
    painter.drawText(
        QRect(x_min, inner_y, min_w, HUD_HEADER_HEIGHT),
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
        headers.get("min", "Min"),
    )
    painter.drawText(
        QRect(x_pct, inner_y, pct_w, HUD_HEADER_HEIGHT),
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter,
        headers.get("change", "vs. typická"),
    )
    painter.drawText(
        QRect(x_max, inner_y, max_w, HUD_HEADER_HEIGHT),
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
        headers.get("max", "Max"),
    )

    body_top = inner_y + HUD_HEADER_HEIGHT + HUD_VERTICAL_PADDING // 2
    body_bottom = inner_y + inner_h - HUD_VERTICAL_PADDING // 2
    if not rows:
        info_font = QFont()
        info_font.setPixelSize(12)
        painter.setFont(info_font)
        painter.setPen(_TEXT_MUTED)
        painter.drawText(
            QRect(inner_x + pad, inner_y + HUD_HEADER_HEIGHT, inner_w - pad * 2, inner_h - HUD_HEADER_HEIGHT),
            Qt.AlignmentFlag.AlignCenter,
            empty_text or "—",
        )
    else:
        avail_h = max(HUD_ROW_HEIGHT, body_bottom - body_top)
        row_h = min(HUD_ROW_HEIGHT, max(36, avail_h // len(rows)))

        name_font = QFont()
        name_font.setPixelSize(13)
        name_font.setWeight(QFont.Weight.DemiBold)
        name_metrics = QFontMetrics(name_font)

        num_font = QFont()
        num_font.setPixelSize(12)
        num_font.setWeight(QFont.Weight.Medium)

        pct_font = QFont()
        pct_font.setPixelSize(12)
        pct_font.setBold(True)

        for idx, row in enumerate(rows):
            ry = body_top + idx * row_h
            if ry + row_h > inner_y + inner_h:
                break
            if idx % 2 == 1:
                painter.fillRect(QRect(inner_x, ry, inner_w, row_h), _BG_ROW_ALT)
            if idx > 0:
                painter.setPen(QPen(_DIVIDER, 1))
                painter.drawLine(inner_x + pad, ry, inner_x + inner_w - pad, ry)

            # 1. Fish thumbnail
            if row.thumbnail_png:
                thumb = QImage()
                if thumb.loadFromData(QByteArray(row.thumbnail_png), "PNG") and not thumb.isNull():
                    scaled = thumb.scaled(
                        thumb_w,
                        row_h - 10,
                        Qt.AspectRatioMode.KeepAspectRatio,
                        Qt.TransformationMode.SmoothTransformation,
                    )
                    tx = x_thumb + (thumb_w - scaled.width()) // 2
                    ty = ry + (row_h - scaled.height()) // 2
                    painter.drawImage(tx, ty, scaled)

            # 2. Fish name
            painter.setFont(name_font)
            painter.setPen(_TEXT_MAIN)
            elided = name_metrics.elidedText(row.display_name, Qt.TextElideMode.ElideRight, name_w)
            painter.drawText(
                QRect(x_name, ry, name_w, row_h),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                elided,
            )

            # 3. Minimum price
            painter.setFont(num_font)
            painter.setPen(_TEXT_MUTED if row.range_is_estimate else _TEXT_MAIN)
            painter.drawText(
                QRect(x_min, ry, min_w, row_h),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                row.min_text,
            )

            # 4. % vs typical badge (sharp rectangle, color + arrow + sign)
            if row.change_tone == "up":
                pill_bg, pill_border, pct_fg = _PILL_UP, _PILL_UP_BORDER, _COLOR_UP
            elif row.change_tone == "down":
                pill_bg, pill_border, pct_fg = _PILL_DOWN, _PILL_DOWN_BORDER, _COLOR_DOWN
            else:
                pill_bg, pill_border, pct_fg = _PILL_NEUTRAL, _PILL_NEUTRAL_BORDER, _COLOR_NEUTRAL

            pill_h = min(24, row_h - 12)
            pill_rect = QRect(x_pct + 2, ry + (row_h - pill_h) // 2, pct_w - 4, pill_h)
            painter.fillRect(pill_rect, pill_bg)
            painter.setPen(QPen(pill_border, 1))
            painter.drawRect(pill_rect.adjusted(0, 0, -1, -1))
            painter.setFont(pct_font)
            painter.setPen(pct_fg)
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, row.change_text)

            # 5. Maximum price
            painter.setFont(num_font)
            painter.setPen(_TEXT_MUTED if row.range_is_estimate else _TEXT_MAIN)
            painter.drawText(
                QRect(x_max, ry, max_w, row_h),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                row.max_text,
            )

    painter.end()
    return image
