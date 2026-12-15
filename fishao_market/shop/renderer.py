"""Offscreen ARGB32 QImage renderer for the passive Fishmarket HUD panel.

Styled to match the FISHAO Fishmarket shop dialog: sharp 90-degree corners, warm wooden
bevel frame, cream/skin-tone parchment body (#F8F1E0) and high-contrast warm
brown typography.
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QRect, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
)

from .analyzer import HudRow
from .layout import (
    HUD_FRAME_BORDER,
    HUD_HEADER_HEIGHT,
    HUD_STYLES,
    HUD_STYLE_CORNER_GAUGE,
    HUD_STYLE_FLOATING_TABS,
    HUD_STYLE_INLINE_PILLS,
    HUD_STYLE_SIDE_PANEL,
    HUD_VERTICAL_PADDING,
)

# Warm wooden frame & skin/cream shop palette sampled directly from the shop dialog.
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

_COLOR_UP = QColor(24, 110, 62)         # #186E3E high-contrast forest green (>=90%)
_PILL_UP = QColor(218, 242, 224)        # #DAF2E0 soft warm green tint
_PILL_UP_BORDER = QColor(148, 204, 166)

_COLOR_NEUTRAL = QColor(102, 76, 46)
_PILL_NEUTRAL = QColor(234, 222, 192)
_PILL_NEUTRAL_BORDER = QColor(204, 186, 142)

# Overlay tier palette: tier -> (background, border, foreground, bar).
_TIER_COLORS = {
    "high": (QColor(220, 252, 231), QColor(22, 163, 74), QColor(6, 95, 70), QColor(16, 185, 129)),
    "mid": (QColor(254, 243, 199), QColor(217, 119, 6), QColor(146, 64, 14), QColor(245, 158, 11)),
    "low": (QColor(254, 226, 226), QColor(220, 38, 38), QColor(153, 27, 27), QColor(239, 68, 68)),
}


def _tier_for_score(score: float) -> str:
    if score >= 90.0:
        return "high"
    if score >= 65.0:
        return "mid"
    return "low"


def _row_score(row: HudRow) -> float | None:
    if row.score_value is not None:
        try:
            return float(row.score_value)
        except (TypeError, ValueError):
            return None
    text = (row.score_text or "").strip().replace(",", ".")
    text = text.replace("▲", "").replace("▼", "").replace("~", "").replace("%", "").strip()
    if not text or text == "—":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _row_tier(row: HudRow, score: float) -> str:
    if row.overlay_tier in _TIER_COLORS:
        return row.overlay_tier
    return _tier_for_score(score)


def _format_overlay_pct(row: HudRow) -> str:
    """Compact integer percent for in-shop overlays (never raw decimal scores)."""
    prefix = "★ " if row.shiny else ""
    if row.score_value is not None:
        try:
            value = float(row.score_value)
        except (TypeError, ValueError):
            return prefix + (row.score_text or "")
        if value >= 100.0:
            return prefix + "100%"
        return prefix + f"{min(99, round(value))}%"
    return prefix + (row.score_text or "")


def _clamp_opacity(opacity: float) -> float:
    try:
        value = float(opacity)
    except (TypeError, ValueError):
        return 1.0
    return max(0.3, min(1.0, value))


def _render_overlay_image(
    rows: list[HudRow],
    width: int,
    height: int,
    scale: float,
    style: str,
    opacity: float = 1.0,
) -> QImage:
    """Render a fully transparent in-shop overlay (pills, corner gauge or tabs)."""
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setOpacity(_clamp_opacity(opacity))
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    n = len(rows)
    if n:
        cream_backing = QColor(253, 245, 224, 210)
        track_color = QColor(120, 90, 50, 90)
        for idx, row in enumerate(rows):
            ry = round(idx * height / n)
            ry_next = round((idx + 1) * height / n)
            row_h = ry_next - ry
            if row_h <= 0 or row.fish_id == 0:
                continue
            score = _row_score(row)
            if score is None:
                continue
            tier = _row_tier(row, score)
            bg, border, fg, bar = _TIER_COLORS[tier]
            logical_row_h = row_h / scale

            if style == HUD_STYLE_INLINE_PILLS:
                x0 = round(width * 0.472)
                x1 = round(width * 0.596)
                y0 = ry + round(row_h * 0.43)
                y1 = ry_next - max(2, round(row_h * 0.06))
                rect = QRect(x0, y0, max(1, x1 - x0), max(1, y1 - y0))
                if rect.width() < 8 or rect.height() < 8:
                    continue
                radius = max(1, min(round(9 * scale), rect.height() // 2))
                painter.setPen(QPen(border, max(1.0, 1.0 * scale)))
                painter.setBrush(bg)
                painter.drawRoundedRect(rect, radius, radius)
                painter.setBrush(Qt.BrushStyle.NoBrush)

                show_range = bool(row.compact_range_text) and rect.height() >= round(26 * scale)
                top_h = int(rect.height() * 0.58) if show_range else rect.height()
                logical_top_px = max(10, min(15, round(8.5 + logical_row_h * 0.095)))
                top_px = max(9, min(round(logical_top_px * scale), max(9, int(top_h * 0.95))))
                top_px = min(top_px, max(9, int(row_h * 0.34)))
                top_font = QFont()
                top_font.setPixelSize(top_px)
                top_font.setBold(True)
                painter.setFont(top_font)
                painter.setPen(fg)
                painter.drawText(
                    QRect(rect.x(), rect.y(), rect.width(), top_h),
                    Qt.AlignmentFlag.AlignCenter,
                    _format_overlay_pct(row),
                )
                if show_range:
                    bot_px = max(8, min(round(10 * scale), max(8, int((rect.height() - top_h) * 0.95))))
                    bot_font = QFont()
                    bot_font.setPixelSize(bot_px)
                    bot_font.setWeight(QFont.Weight.Medium)
                    painter.setFont(bot_font)
                    painter.setPen(_TEXT_MUTED)
                    painter.drawText(
                        QRect(rect.x(), rect.y() + top_h, rect.width(), rect.height() - top_h),
                        Qt.AlignmentFlag.AlignCenter,
                        row.compact_range_text,
                    )

            elif style == HUD_STYLE_CORNER_GAUGE:
                # 1. Solid top-left corner % badge.
                bx = round(width * 0.012)
                by = ry + max(2, round(row_h * 0.06))
                bw = max(round(32 * scale), round(width * 0.088))
                bh = max(round(14 * scale), round(row_h * 0.34))
                badge = QRect(bx, by, bw, bh)
                bradius = max(1, min(round(4 * scale), bh // 2))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(fg)
                painter.drawRoundedRect(badge, bradius, bradius)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                logical_badge_px = max(9, min(13, round(7.5 + logical_row_h * 0.085)))
                badge_px = max(8, min(round(logical_badge_px * scale), max(8, int(bh * 0.85))))
                badge_font = QFont()
                badge_font.setPixelSize(badge_px)
                badge_font.setBold(True)
                painter.setFont(badge_font)
                painter.setPen(Qt.GlobalColor.white)
                painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, _format_overlay_pct(row))

                # 2. Muted range inside the lower pocket beside the unit price.
                if row.compact_range_text:
                    rx0 = round(width * 0.468)
                    rx1 = round(width * 0.596)
                    ry0 = ry + round(row_h * 0.48)
                    ry1 = ry_next - max(4, round(row_h * 0.14))
                    rect2 = QRect(rx0, ry0, max(1, rx1 - rx0), max(1, ry1 - ry0))
                    if rect2.width() >= 12 and rect2.height() >= 8:
                        rradius = max(1, min(round(4 * scale), rect2.height() // 2))
                        painter.setPen(QPen(QColor(122, 91, 58, 90), 1))
                        painter.setBrush(cream_backing)
                        painter.drawRoundedRect(rect2, rradius, rradius)
                        painter.setBrush(Qt.BrushStyle.NoBrush)
                        logical_range_px = max(10, min(14, round(logical_row_h * 0.24)))
                        range_px = max(10, min(round(logical_range_px * scale), max(10, int(rect2.height() * 0.9))))
                        range_font = QFont()
                        range_font.setPixelSize(range_px)
                        range_font.setWeight(QFont.Weight.Medium)
                        painter.setFont(range_font)
                        painter.setPen(_TEXT_MUTED)
                        painter.drawText(rect2, Qt.AlignmentFlag.AlignCenter, row.compact_range_text)

                # 3. Sleek bottom horizontal price gauge bar.
                gx0 = round(width * 0.235)
                gx1 = round(width * 0.96)
                track_w = max(1, gx1 - gx0)
                gh = max(2, round(3 * scale))
                gy = ry_next - max(2, round(2 * scale)) - gh
                track = QRect(gx0, gy, track_w, gh)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(track_color)
                painter.drawRoundedRect(track, gh / 2, gh / 2)
                fill_w = max(1, int(track_w * max(0.06, min(1.0, score / 100.0))))
                painter.setBrush(bar)
                painter.drawRoundedRect(QRect(gx0, gy, fill_w, gh), gh / 2, gh / 2)
                painter.setBrush(Qt.BrushStyle.NoBrush)

            elif style == HUD_STYLE_FLOATING_TABS:
                pad_v = max(2, round(row_h * 0.09))
                y0 = ry + pad_v
                y1 = ry_next - pad_v
                tab_h = y1 - y0
                if tab_h < 8 or width < 24:
                    continue
                r = max(1, min(round(10 * scale), tab_h // 2, width // 2))
                gradient = QLinearGradient(0, y0, 0, y1)
                gradient.setColorAt(0.0, QColor(253, 247, 232))
                gradient.setColorAt(1.0, QColor(244, 232, 206))
                path = QPainterPath()
                path.moveTo(0, y0)
                path.lineTo(width - r, y0)
                path.quadTo(width, y0, width, y0 + r)
                path.lineTo(width, y1 - r)
                path.quadTo(width, y1, width - r, y1)
                path.lineTo(0, y1)
                path.closeSubpath()
                painter.setPen(QPen(QColor(165, 84, 16), max(1.0, 1.5 * scale)))
                painter.setBrush(gradient)
                painter.drawPath(path)
                painter.setBrush(Qt.BrushStyle.NoBrush)

                pill_x = max(2, round(width * 0.03))
                pill_w = max(16, round(width * 0.52) - pill_x)
                pill_inset = max(2, round(tab_h * 0.16))
                pill = QRect(pill_x, y0 + pill_inset, pill_w, max(1, tab_h - pill_inset * 2))
                pradius = max(1, min(round(7 * scale), pill.height() // 2))
                painter.setPen(QPen(border, max(1.0, 1.0 * scale)))
                painter.setBrush(bg)
                painter.drawRoundedRect(pill, pradius, pradius)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                logical_pill_px = max(10, min(15, round(8.5 + logical_row_h * 0.095)))
                pill_px = max(9, min(round(logical_pill_px * scale), max(9, int(pill.height() * 0.95))))
                pill_font = QFont()
                pill_font.setPixelSize(pill_px)
                pill_font.setBold(True)
                painter.setFont(pill_font)
                painter.setPen(fg)
                painter.drawText(pill, Qt.AlignmentFlag.AlignCenter, _format_overlay_pct(row))

                if row.compact_range_text:
                    range_x = round(width * 0.56)
                    range_w = max(8, width - range_x - max(2, round(width * 0.03)))
                    logical_range_px = max(10, min(14, round(logical_row_h * 0.24)))
                    range_px = max(10, min(round(logical_range_px * scale), max(10, int(tab_h * 0.55))))
                    range_font = QFont()
                    range_font.setPixelSize(range_px)
                    range_font.setWeight(QFont.Weight.Medium)
                    painter.setFont(range_font)
                    painter.setPen(_TEXT_MUTED)
                    painter.drawText(
                        QRect(range_x, y0, range_w, tab_h),
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                        row.compact_range_text,
                    )

    painter.end()
    return image


def render_hud_image(
    rows: list[HudRow],
    width: int,
    height: int,
    headers: dict[str, str],
    empty_text: str = "",
    dpr: float = 1.0,
    style: str = HUD_STYLE_SIDE_PANEL,
    opacity: float = 1.0,
) -> QImage:
    """Render the sharp-edged cream/wood HUD panel into an ARGB32 premultiplied QImage.

    ``style="side_panel"`` keeps the wooden panel (columns left-to-right:
    Fish thumbnail -> Fish name -> Min price -> % vs typical -> Max price);
    the overlay styles render transparent pills, gauges or tabs instead.
    """
    scale = max(1.0, float(dpr or 1.0))
    if style not in HUD_STYLES:
        style = HUD_STYLE_SIDE_PANEL
    if style == HUD_STYLE_SIDE_PANEL:
        width = max(200, int(width))
        height = max(80, int(height))
    else:
        min_w = 120
        width = max(min_w, int(width))
        height = max(24, int(height))
        return _render_overlay_image(rows, width, height, scale, style, opacity=opacity)
    image = QImage(width, height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    painter.setOpacity(_clamp_opacity(opacity))
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
    painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    b = max(4, round(HUD_FRAME_BORDER * scale))
    header_h = max(22, round(HUD_HEADER_HEIGHT * scale))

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
    inner_w = max(80, width - b * 2)
    inner_h = max(40, height - b * 2)
    painter.fillRect(QRect(inner_x, inner_y, inner_w, inner_h), _BG_CREAM)

    # Inner dark trim right around the cream surface.
    painter.setPen(QPen(_WOOD_INNER, 1))
    painter.drawRect(inner_x - 1, inner_y - 1, inner_w + 1, inner_h + 1)

    # 3. Header bar inside the wooden frame.
    painter.fillRect(QRect(inner_x, inner_y, inner_w, header_h), _BG_HEADER)
    painter.setPen(QPen(_DIVIDER, 1))
    painter.drawLine(inner_x, inner_y + header_h - 1, inner_x + inner_w - 1, inner_y + header_h - 1)

    body_top = inner_y + header_h + HUD_VERTICAL_PADDING // 2
    body_bottom = inner_y + inner_h - HUD_VERTICAL_PADDING // 2
    avail_h = max(24, body_bottom - body_top)
    avg_row_h = avail_h / len(rows) if rows else float(avail_h)

    # Compute cleanly aligned proportional column positions inside inner_w.
    pad = max(6, round(inner_w * 0.025))
    gap = max(4, round(inner_w * 0.015))
    thumb_w = max(34, min(round(avg_row_h * 1.15), round(inner_w * 0.135)))
    min_w = max(40, round(inner_w * 0.135))
    max_w = min_w
    pct_w = max(58, round(inner_w * 0.21))
    right_cols = min_w + pct_w + max_w + gap * 3
    name_w = max(48, inner_w - pad * 2 - thumb_w - right_cols - gap)

    x_thumb = inner_x + pad
    x_name = x_thumb + thumb_w + gap
    x_min = x_name + name_w + gap
    x_pct = x_min + min_w + gap
    x_max = x_pct + pct_w + gap

    logical_w = inner_w / scale
    logical_row_h = avg_row_h / scale
    logical_name_px = max(11.0, min(16.0, 9.0 + logical_row_h * 0.075))
    logical_num_px = max(10.0, min(14.0, 8.2 + logical_row_h * 0.068))
    name_px = max(11, min(int(avg_row_h * 0.52), round(logical_name_px * scale)))
    num_px = max(10, min(int(avg_row_h * 0.46), round(logical_num_px * scale)))
    hdr_px = max(10, min(int(header_h * 0.55), round((10.0 if logical_w < 300 else 11.0) * scale)))

    hdr_font = QFont()
    hdr_font.setPixelSize(hdr_px)
    hdr_font.setBold(True)
    hdr_metrics = QFontMetrics(hdr_font)
    painter.setFont(hdr_font)
    painter.setPen(_TEXT_HEADER)
    painter.drawText(
        QRect(x_thumb, inner_y, thumb_w + gap + name_w, header_h),
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
        hdr_metrics.elidedText(headers.get("fish", "Ryba"), Qt.TextElideMode.ElideRight, thumb_w + gap + name_w),
    )
    painter.drawText(
        QRect(x_min, inner_y, min_w, header_h),
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
        hdr_metrics.elidedText(headers.get("min", "Min"), Qt.TextElideMode.ElideRight, min_w),
    )
    painter.drawText(
        QRect(x_pct, inner_y, pct_w, header_h),
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter,
        hdr_metrics.elidedText(headers.get("score", "Výhodnost"), Qt.TextElideMode.ElideRight, pct_w),
    )
    painter.drawText(
        QRect(x_max, inner_y, max_w, header_h),
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
        hdr_metrics.elidedText(headers.get("max", "Max"), Qt.TextElideMode.ElideRight, max_w),
    )

    if not rows:
        info_font = QFont()
        info_font.setPixelSize(max(11, round(12 * scale)))
        painter.setFont(info_font)
        painter.setPen(_TEXT_MUTED)
        painter.drawText(
            QRect(inner_x + pad, body_top, inner_w - pad * 2, avail_h),
            Qt.AlignmentFlag.AlignCenter,
            empty_text or "—",
        )
    else:
        name_font = QFont()
        name_font.setPixelSize(name_px)
        name_font.setWeight(QFont.Weight.DemiBold)
        name_metrics = QFontMetrics(name_font)

        num_font = QFont()
        num_font.setPixelSize(num_px)
        num_font.setWeight(QFont.Weight.Medium)

        pct_font = QFont()
        pct_font.setPixelSize(num_px)
        pct_font.setBold(True)

        n = len(rows)
        for idx, row in enumerate(rows):
            ry = body_top + round(idx * avail_h / n)
            ry_next = body_top + round((idx + 1) * avail_h / n)
            row_h = max(1, ry_next - ry)
            if ry >= body_bottom:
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
                    thumb_max_h = max(16, row_h - max(6, round(row_h * 0.16)))
                    scaled = thumb.scaled(
                        thumb_w,
                        thumb_max_h,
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

            # 4. Sale value relative to the target price (green from 90 %)
            if row.score_tone == "up":
                pill_bg, pill_border, pill_fg = _PILL_UP, _PILL_UP_BORDER, _COLOR_UP
            else:
                pill_bg, pill_border, pill_fg = _PILL_NEUTRAL, _PILL_NEUTRAL_BORDER, _COLOR_NEUTRAL
            pill_h = max(16, min(round(num_px * 2.0), row_h - max(6, round(row_h * 0.18))))
            pill_rect = QRect(x_pct + 2, ry + (row_h - pill_h) // 2, pct_w - 4, pill_h)
            painter.fillRect(pill_rect, pill_bg)
            painter.setPen(QPen(pill_border, 1))
            painter.drawRect(pill_rect.adjusted(0, 0, -1, -1))
            painter.setFont(pct_font)
            painter.setPen(pill_fg)
            painter.drawText(pill_rect, Qt.AlignmentFlag.AlignCenter, row.score_text)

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
