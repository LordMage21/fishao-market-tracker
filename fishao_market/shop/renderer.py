"""Offscreen ARGB32 QImage renderer for the passive Fishmarket HUD panel.

Styled to match the FISHAO Fishmarket shop dialog: sharp 90-degree corners, warm wooden
bevel frame, cream/skin-tone parchment body (#F8F1E0) and high-contrast warm
brown typography.
"""

from __future__ import annotations

from PySide6.QtCore import QByteArray, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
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
_WOOD_OUTER: QColor = QColor(89, 41, 0)         # #592900 crisp dark outer outline
_WOOD_HIGHLIGHT: QColor = QColor(238, 186, 107) # #EEBA6B warm bevel highlight
_WOOD_TOP: QColor = QColor(186, 98, 10)         # #BA620A rich warm wood top
_WOOD_BOTTOM: QColor = QColor(139, 69, 0)       # #8B4500 deep wood bottom
_WOOD_INNER: QColor = QColor(112, 52, 8)        # #703408 inner trim line

_BG_CREAM: QColor = QColor(248, 241, 224)       # #F8F1E0 exact shop list cream/skin tone
_BG_HEADER: QColor = QColor(239, 224, 182)      # #EFE0B6 warm parchment header
_BG_ROW_ALT: QColor = QColor(242, 232, 204)     # #F2E8CC subtle alternating row
_DIVIDER: QColor = QColor(224, 204, 148)        # #E0CC94 shop-style horizontal divider

_TEXT_HEADER: QColor = QColor(94, 54, 16)       # #5E3610 header brown
_TEXT_MAIN: QColor = QColor(58, 32, 10)         # #3A200A crisp dark espresso
_TEXT_MUTED: QColor = QColor(122, 91, 58)       # #7A5B3A muted brown for estimated ranges

_COLOR_UP: QColor = QColor(24, 110, 62)         # #186E3E high-contrast forest green (>=90%)
_PILL_UP: QColor = QColor(218, 242, 224)        # #DAF2E0 soft warm green tint
_PILL_UP_BORDER: QColor = QColor(148, 204, 166)

_COLOR_NEUTRAL: QColor = QColor(102, 76, 46)
_PILL_NEUTRAL: QColor = QColor(234, 222, 192)
_PILL_NEUTRAL_BORDER: QColor = QColor(204, 186, 142)

# Overlay tier palettes sampled from the Nano Banana target mockups.
# inline_pills: warm harmonized pastels with subtle borders.
# floating_tabs: crisper saturated borders on a pale fill.
_TIER_COLORS: dict[str, tuple[QColor, QColor, QColor, QColor]] = {
    "high": (QColor(220, 252, 231), QColor(22, 163, 74), QColor(6, 95, 70), QColor(16, 185, 129)),
    "mid": (QColor(254, 243, 199), QColor(217, 119, 6), QColor(146, 64, 14), QColor(245, 158, 11)),
    "low": (QColor(254, 226, 226), QColor(220, 38, 38), QColor(153, 27, 27), QColor(239, 68, 68)),
}
_INLINE_PILL_COLORS: dict[str, tuple[QColor, QColor, QColor]] = {
    "high": (QColor("#dff6ea"), QColor("#9cd5b7"), QColor("#115e43")),
    "mid": (QColor("#fef1d1"), QColor("#e4cb8e"), QColor("#6f4908")),
    "low": (QColor("#fde2df"), QColor("#e3b0aa"), QColor("#8c2b29")),
}
_FLOATING_PILL_COLORS: dict[str, tuple[QColor, QColor, QColor]] = {
    "high": (QColor("#d6f5e8"), QColor("#24a276"), QColor("#096644")),
    "mid": (QColor("#fdf0d0"), QColor("#c88922"), QColor("#8d560c")),
    "low": (QColor("#fbe2e2"), QColor("#cd5656"), QColor("#a02828")),
}
# corner_gauge: solid badge fill (white text) and bottom gauge fill.
_BADGE_COLORS: dict[str, QColor] = {
    "high": QColor("#4ba35f"),
    "mid": QColor("#e89f28"),
    "low": QColor("#df6557"),
}
_BAR_COLORS: dict[str, QColor] = {
    "high": QColor("#5ba362"),
    "mid": QColor("#e5b34c"),
    "low": QColor("#d57363"),
}
_BAR_TRACK: QColor = QColor("#e2d7c3")
_RANGE_INLINE: QColor = QColor("#73614c")
_RANGE_CORNER: QColor = QColor("#73634b")
_RANGE_FLOATING: QColor = QColor("#613e1f")
_TAB_BORDER: QColor = QColor("#a45817")
_TAB_GRADIENT_TOP: QColor = QColor("#f5efdf")
_TAB_GRADIENT_BOTTOM: QColor = QColor("#ebe0c7")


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


def _format_pill_pct(row: HudRow, tier: str) -> str:
    """Percent label for ``inline_pills`` / ``floating_tabs`` with tier arrow.

    ``high`` gets ``▲``, ``mid`` gets no arrow and ``low`` gets ``▼``; a
    shiny fish additionally gets the ``★`` prefix (``★ ▲ 100%``).
    """
    core = _format_overlay_pct(row)
    if core.startswith("★ "):
        core = core[2:]
    core = core.lstrip()
    while core[:1] in ("▲", "▼", "★"):
        core = core[1:].lstrip()
    arrow = "▲ " if tier == "high" else ("▼ " if tier == "low" else "")
    prefix = "★ " if row.shiny else ""
    return f"{prefix}{arrow}{core}"


def _fit_pixel_size(
    font: QFont,
    text: str,
    max_width: int,
    target_px: int,
    min_px: int = 6,
) -> int:
    """Shrink-to-fit pixel size so ``text`` fits ``max_width`` (never elide)."""
    if not text or max_width <= 0:
        return max(min_px, target_px)
    size = max(min_px, int(target_px))
    while size > min_px:
        probe = QFont(font)
        probe.setPixelSize(size)
        if QFontMetrics(probe).horizontalAdvance(text) <= max_width:
            break
        size -= 1
    return size


def _make_font(
    pixel_size: int, bold: bool = False, weight: QFont.Weight | None = None
) -> QFont:
    """Build a font at ``pixel_size`` with an explicit bold flag or weight."""
    font = QFont()
    font.setPixelSize(max(1, int(pixel_size)))
    if weight is not None:
        font.setWeight(weight)
    elif bold:
        font.setBold(True)
    return font


def _pill_digits_text(row: HudRow) -> str:
    """Bare percent digits (``100%``) without star or tier arrow."""
    core = _format_overlay_pct(row)
    if core.startswith("★ "):
        core = core[2:]
    core = core.lstrip()
    while core[:1] in ("▲", "▼", "★"):
        core = core[1:].lstrip()
    return core


def _draw_pill_badge_content(
    painter: QPainter,
    rect: QRect,
    row: HudRow,
    tier: str,
    color: QColor,
    base_px: int,
    scale: float,
) -> None:
    """Draw shiny star, sleek vector triangle and bold digits as one centred unit.

    The triangle (``high`` up, ``low`` down, none for ``mid``) is a crisp
    antialiased ``QPolygonF`` at about 62% of the digit cap height,
    vertically centred with the digits, instead of the blockier Unicode
    arrow glyphs. ``px`` shrinks from ``base_px`` until the whole unit
    fits ``rect.width() - pad*2``.
    """
    digits = _pill_digits_text(row)
    show_star = bool(row.shiny)
    show_tri = tier in ("high", "low")
    pad = max(3.0, 3.0 * float(scale or 1.0))
    avail_w = max(1.0, float(rect.width()) - pad * 2)
    px = max(6, int(base_px))

    def _measure(
        size: int,
    ) -> tuple[QFont, float, float, float, float, float, float, float]:
        font = _make_font(size, bold=True)
        metrics = QFontMetrics(font)
        cap_h = float(metrics.capHeight()) if metrics.capHeight() > 0 else size * 0.72
        tri_h = max(4.0, cap_h * 0.62) if show_tri else 0.0
        tri_w = tri_h * 1.15
        gap = max(2.0, cap_h * 0.28)
        star_w = float(metrics.horizontalAdvance("★")) if show_star else 0.0
        digits_w = float(metrics.horizontalAdvance(digits))
        gaps = gap * ((1 if show_star else 0) + (1 if show_tri else 0))
        total = star_w + tri_w + digits_w + gaps
        return font, cap_h, tri_h, tri_w, gap, star_w, digits_w, total

    font, cap_h, tri_h, tri_w, gap, star_w, digits_w, total = _measure(px)
    while px > 6 and total > avail_w:
        px -= 1
        font, cap_h, tri_h, tri_w, gap, star_w, digits_w, total = _measure(px)

    painter.setFont(font)
    painter.setPen(color)
    center_x = float(rect.center().x())
    center_y = float(rect.center().y())
    cur_x = center_x - total / 2.0
    rect_y = float(rect.y())
    rect_h = float(rect.height())

    if show_star:
        painter.drawText(
            QRectF(cur_x, rect_y, star_w, rect_h),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            "★",
        )
        cur_x += star_w + gap

    if show_tri:
        cx = cur_x + tri_w / 2.0
        top = center_y - tri_h / 2.0
        bottom = center_y + tri_h / 2.0
        if tier == "high":
            poly = QPolygonF(
                [QPointF(cx, top), QPointF(cur_x, bottom), QPointF(cur_x + tri_w, bottom)]
            )
        else:
            poly = QPolygonF(
                [QPointF(cur_x, top), QPointF(cur_x + tri_w, top), QPointF(cx, bottom)]
            )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawPolygon(poly)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(color)
        cur_x += tri_w + gap

    painter.drawText(
        QRectF(cur_x, rect_y, max(0.0, digits_w), rect_h),
        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
        digits,
    )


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
            text_pad = max(4, round(4 * scale))

            if style == HUD_STYLE_INLINE_PILLS:
                bg, border, fg = _INLINE_PILL_COLORS[tier]
                x0 = round(width * 0.507)
                x1 = round(width * 0.586)
                y0 = ry + round(row_h * 0.16)
                y1 = ry + round(row_h * 0.53)
                pill_w = max(1, x1 - x0)
                pill_h = max(1, y1 - y0)
                if pill_w < 8 or pill_h < 8:
                    continue
                radius = max(2, min(round(8 * scale), round(pill_h * 0.34)))
                rect = QRect(x0, y0, pill_w, pill_h)
                painter.setPen(QPen(border, max(1.0, 1.0 * scale)))
                painter.setBrush(bg)
                painter.drawRoundedRect(rect, radius, radius)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                target_px = max(6, round(pill_h * 0.52))
                _draw_pill_badge_content(painter, rect, row, tier, fg, target_px, scale)

                if row.compact_range_text:
                    ext = round(width * 0.004)
                    rx0 = x0 - ext
                    rx1 = x1 + ext
                    ry0 = ry + round(row_h * 0.58)
                    ry1 = ry + round(row_h * 0.85)
                    rect2 = QRect(rx0, ry0, max(1, rx1 - rx0), max(1, ry1 - ry0))
                    if rect2.width() >= 8 and rect2.height() >= 6:
                        rtarget = max(6, round(row_h * 0.20))
                        rbase = _make_font(rtarget, weight=QFont.Weight.Medium)
                        rfit = _fit_pixel_size(rbase, row.compact_range_text, max(1, rect2.width() - 2), rtarget)
                        painter.setFont(_make_font(rfit, weight=QFont.Weight.Medium))
                        painter.setPen(_RANGE_INLINE)
                        painter.drawText(
                            rect2,
                            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter,
                            row.compact_range_text,
                        )

            elif style == HUD_STYLE_CORNER_GAUGE:
                # 1. Compact solid top-left corner badge (no arrows).
                bw = max(round(26 * scale), round(width * 0.056))
                if row.shiny:
                    bw = max(bw, round(width * 0.072))
                bh = max(round(13 * scale), round(row_h * 0.275))
                bx = round(width * 0.008)
                by = ry + max(2, round(row_h * 0.065))
                badge = QRect(bx, by, bw, bh)
                bradius = max(2, min(round(4 * scale), round(bh * 0.26)))
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(_BADGE_COLORS[tier])
                painter.drawRoundedRect(badge, bradius, bradius)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                badge_label = _format_overlay_pct(row)
                btarget = max(6, round(bh * 0.60))
                bbase = _make_font(btarget, bold=True)
                bfit = _fit_pixel_size(bbase, badge_label, max(1, bw - text_pad * 2), btarget)
                painter.setFont(_make_font(bfit, bold=True))
                painter.setPen(Qt.GlobalColor.white)
                painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, badge_label)

                # 2. Plain parenthesized range right after the unit price.
                if row.compact_range_text:
                    live = row.live_price
                    if live is None or live < 0:
                        frac = 0.453
                    elif live < 10:
                        frac = 0.445
                    elif live < 100:
                        frac = 0.453
                    elif live < 1000:
                        frac = 0.466
                    else:
                        frac = 0.480
                    rx0 = round(width * frac)
                    rx1 = round(width * 0.584)
                    ry0 = ry + round(row_h * 0.50)
                    ry1 = ry + round(row_h * 0.78)
                    rect2 = QRect(rx0, ry0, max(1, rx1 - rx0), max(1, ry1 - ry0))
                    if rect2.width() >= 12 and rect2.height() >= 6:
                        range_text = f"({row.compact_range_text})"
                        rtarget = max(6, round(row_h * 0.205))
                        rbase = _make_font(rtarget, weight=QFont.Weight.Medium)
                        rfit = _fit_pixel_size(rbase, range_text, max(1, rect2.width() - 2), rtarget)
                        painter.setFont(_make_font(rfit, weight=QFont.Weight.Medium))
                        painter.setPen(_RANGE_CORNER)
                        painter.drawText(
                            rect2,
                            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                            range_text,
                        )

                # 3. Slim bottom horizontal price gauge bar.
                gx0 = round(width * 0.250)
                gx1 = round(width * 0.980)
                track_w = max(1, gx1 - gx0)
                gh = max(2, round(row_h * 0.055))
                gy = ry + round(row_h * 0.858)
                track = QRect(gx0, gy, track_w, gh)
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(_BAR_TRACK)
                painter.drawRoundedRect(track, gh / 2, gh / 2)
                fill_w = max(1, int(track_w * max(0.06, min(1.0, score / 100.0))))
                painter.setBrush(_BAR_COLORS[tier])
                painter.drawRoundedRect(QRect(gx0, gy, fill_w, gh), gh / 2, gh / 2)
                painter.setBrush(Qt.BrushStyle.NoBrush)

            elif style == HUD_STYLE_FLOATING_TABS:
                bg, border, fg = _FLOATING_PILL_COLORS[tier]
                pad_top = max(2, round(row_h * 0.052))
                pad_bot = max(2, round(row_h * 0.072))
                y0 = ry + pad_top
                y1 = ry_next - pad_bot
                tab_h = y1 - y0
                if tab_h < 8 or width < 24:
                    continue
                r = max(2, min(round(11 * scale), round(tab_h * 0.14), max(2, width // 3)))
                gradient = QLinearGradient(0, y0, 0, y1)
                gradient.setColorAt(0.0, _TAB_GRADIENT_TOP)
                gradient.setColorAt(1.0, _TAB_GRADIENT_BOTTOM)
                path = QPainterPath()
                path.moveTo(0, y0)
                path.lineTo(width - r, y0)
                path.quadTo(width, y0, width, y0 + r)
                path.lineTo(width, y1 - r)
                path.quadTo(width, y1, width - r, y1)
                path.lineTo(0, y1)
                path.closeSubpath()
                border_w = max(1.5, min(3.0 * scale, tab_h * 0.032))
                painter.setPen(QPen(_TAB_BORDER, border_w))
                painter.setBrush(gradient)
                painter.drawPath(path)
                painter.setBrush(Qt.BrushStyle.NoBrush)

                pill_x = max(5, round(width * 0.062))
                pill_w = max(36, round(width * 0.515))
                pill_w = min(pill_w, max(8, width - pill_x - 2))
                pill_h = min(tab_h, max(14, round(tab_h * 0.43)))
                pill_y = y0 + (tab_h - pill_h) // 2
                pill = QRect(pill_x, pill_y, pill_w, pill_h)
                pradius = max(3, min(round(11 * scale), round(pill_h * 0.34)))
                pill_border_w = max(1.2, min(2.2 * scale, tab_h * 0.025))
                painter.setPen(QPen(border, pill_border_w))
                painter.setBrush(bg)
                painter.drawRoundedRect(pill, pradius, pradius)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                ptarget = max(6, round(pill_h * 0.52))
                _draw_pill_badge_content(painter, pill, row, tier, fg, ptarget, scale)

                if row.compact_range_text:
                    range_x = pill_x + pill_w + max(4, round(width * 0.048))
                    range_w = max(12, width - range_x - max(4, round(width * 0.04)))
                    if range_x + range_w > width:
                        range_w = max(8, width - range_x)
                    rtarget = max(6, round(tab_h * 0.235))
                    rbase = _make_font(rtarget, weight=QFont.Weight.DemiBold)
                    rfit = _fit_pixel_size(rbase, row.compact_range_text, max(1, range_w - 2), rtarget)
                    painter.setFont(_make_font(rfit, weight=QFont.Weight.DemiBold))
                    painter.setPen(_RANGE_FLOATING)
                    painter.drawText(
                        QRect(range_x, y0, range_w, tab_h),
                        Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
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
        min_w = 80 if style == HUD_STYLE_FLOATING_TABS else 120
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
