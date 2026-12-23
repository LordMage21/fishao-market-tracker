//! Pure-Rust premultiplied ARGB32 (`[B, G, R, A]`) software renderer for the HUD overlay.
//!
//! Renders each recognized fish row as an independent modular tile into one
//! stable 7-slot [`OverlayCanvas`] using only `std` and `fontdue` (with a tiny
//! 5×7 ASCII bitmap fallback when no system TrueType fonts are available).

use std::env;
use std::fs;
use std::path::Path;

use fontdue::{Font, FontSettings};

use crate::capture::Rect;
use crate::overlay::layout::{HUD_FRAME_BORDER, HUD_HEADER_HEIGHT};
use crate::overlay::{HudLang, HudStyle, OverlayCanvas, OverlayPlacement, OverlayRow, ScoreTier};
use crate::shop::segment::ShopGeometry;
use crate::shop::stream::StreamRow;
use crate::shop::text_mask::RgbImage;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct Color {
    r: u8,
    g: u8,
    b: u8,
    a: u8,
}

impl Color {
    const fn rgb(r: u8, g: u8, b: u8) -> Self {
        Self { r, g, b, a: 255 }
    }
}

// Palette matching `fishao_market/shop/renderer.py` verbatim.
const WOOD_OUTER: Color = Color::rgb(89, 41, 0); // #592900
const WOOD_HIGHLIGHT: Color = Color::rgb(238, 186, 107); // #EEBA6B
const WOOD_TOP: Color = Color::rgb(186, 98, 10); // #BA620A
const WOOD_BOTTOM: Color = Color::rgb(139, 69, 0); // #8B4500
const WOOD_INNER: Color = Color::rgb(112, 52, 8); // #703408

const BG_CREAM: Color = Color::rgb(248, 241, 224); // #F8F1E0
const BG_HEADER: Color = Color::rgb(239, 224, 182); // #EFE0B6
const BG_ROW_ALT: Color = Color::rgb(242, 232, 204); // #F2E8CC
const DIVIDER: Color = Color::rgb(224, 204, 148); // #E0CC94

const TEXT_HEADER: Color = Color::rgb(94, 54, 16); // #5E3610
const TEXT_MAIN: Color = Color::rgb(58, 32, 10); // #3A200A
const TEXT_MUTED: Color = Color::rgb(122, 91, 58); // #7A5B3A

const COLOR_UP: Color = Color::rgb(24, 110, 62); // #186E3E
const PILL_UP: Color = Color::rgb(218, 242, 224); // #DAF2E0
const PILL_UP_BORDER: Color = Color::rgb(148, 204, 166);

const COLOR_NEUTRAL: Color = Color::rgb(102, 76, 46);
const PILL_NEUTRAL: Color = Color::rgb(234, 222, 192);
const PILL_NEUTRAL_BORDER: Color = Color::rgb(204, 186, 142);

const BAR_TRACK: Color = Color::rgb(226, 215, 195); // #e2d7c3
const RANGE_INLINE: Color = Color::rgb(115, 97, 76); // #73614c
const RANGE_CORNER: Color = Color::rgb(115, 99, 75); // #73634b
const RANGE_FLOATING: Color = Color::rgb(97, 62, 31); // #613e1f
const TAB_BORDER: Color = Color::rgb(164, 88, 23); // #a45817
const TAB_GRAD_TOP: Color = Color::rgb(245, 239, 223); // #f5efdf
const TAB_GRAD_BOT: Color = Color::rgb(235, 224, 199); // #ebe0c7
const WHITE: Color = Color::rgb(255, 255, 255);

#[inline]
fn inline_pill_colors(tier: ScoreTier) -> (Color, Color, Color) {
    match tier {
        ScoreTier::High => (
            Color::rgb(0xdf, 0xf6, 0xea),
            Color::rgb(0x9c, 0xd5, 0xb7),
            Color::rgb(0x11, 0x5e, 0x43),
        ),
        ScoreTier::Mid => (
            Color::rgb(0xfe, 0xf1, 0xd1),
            Color::rgb(0xe4, 0xcb, 0x8e),
            Color::rgb(0x6f, 0x49, 0x08),
        ),
        ScoreTier::Low => (
            Color::rgb(0xfd, 0xe2, 0xdf),
            Color::rgb(0xe3, 0xb0, 0xaa),
            Color::rgb(0x8c, 0x2b, 0x29),
        ),
    }
}

#[inline]
fn floating_pill_colors(tier: ScoreTier) -> (Color, Color, Color) {
    match tier {
        ScoreTier::High => (
            Color::rgb(0xd6, 0xf5, 0xe8),
            Color::rgb(0x24, 0xa2, 0x76),
            Color::rgb(0x09, 0x66, 0x44),
        ),
        ScoreTier::Mid => (
            Color::rgb(0xfd, 0xf0, 0xd0),
            Color::rgb(0xc8, 0x89, 0x22),
            Color::rgb(0x8d, 0x56, 0x0c),
        ),
        ScoreTier::Low => (
            Color::rgb(0xfb, 0xe2, 0xe2),
            Color::rgb(0xcd, 0x56, 0x56),
            Color::rgb(0xa0, 0x28, 0x28),
        ),
    }
}

#[inline]
fn badge_color(tier: ScoreTier) -> Color {
    match tier {
        ScoreTier::High => Color::rgb(0x4b, 0xa3, 0x5f),
        ScoreTier::Mid => Color::rgb(0xe8, 0x9f, 0x28),
        ScoreTier::Low => Color::rgb(0xdf, 0x65, 0x57),
    }
}

#[inline]
fn bar_color(tier: ScoreTier) -> Color {
    match tier {
        ScoreTier::High => Color::rgb(0x5b, 0xa3, 0x62),
        ScoreTier::Mid => Color::rgb(0xe5, 0xb3, 0x4c),
        ScoreTier::Low => Color::rgb(0xd5, 0x73, 0x63),
    }
}

/// Pure-Rust software HUD renderer with cached regular and bold system fonts.
pub struct HudRenderer {
    regular: Option<Font>,
    bold: Option<Font>,
}

impl Default for HudRenderer {
    fn default() -> Self {
        Self::new()
    }
}

impl HudRenderer {
    /// Discover system sans-serif TTF fonts (honoring `FISHAO_HUD_FONT_REGULAR` / `BOLD`).
    pub fn new() -> Self {
        let regular_candidates: &[&str] = &[
            "/usr/share/fonts/TTF/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
            "/usr/share/fonts/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/liberation-sans/LiberationSans-Regular.ttf",
            "/usr/share/fonts/Adwaita/AdwaitaSans-Regular.ttf",
            r"C:\Windows\Fonts\segoeui.ttf",
            r"C:\Windows\Fonts\arial.ttf",
        ];
        let bold_candidates: &[&str] = &[
            "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
            "/usr/share/fonts/liberation-sans/LiberationSans-Bold.ttf",
            "/usr/share/fonts/Adwaita/AdwaitaSans-Regular.ttf",
            r"C:\Windows\Fonts\segoeuib.ttf",
            r"C:\Windows\Fonts\arialbd.ttf",
        ];

        let regular = load_font_from_env_or_paths("FISHAO_HUD_FONT_REGULAR", regular_candidates);
        let bold = load_font_from_env_or_paths("FISHAO_HUD_FONT_BOLD", bold_candidates);
        Self { regular, bold }
    }

    /// Format a SQLite-enriched [`StreamRow`] identically to
    /// `fishao_market/shop/rust_bridge.py::build_hud_rows_from_rust`.
    pub fn build_overlay_row(row: &StreamRow, icon_rect: Rect, lang: HudLang) -> OverlayRow {
        let rect = Rect {
            x: row.rect[0],
            y: row.rect[1],
            width: row.rect[2],
            height: row.rect[3],
        };
        if row.fish_id == 0 {
            return OverlayRow {
                row_index: row.row_index,
                rect,
                icon_rect,
                fish_id: 0,
                display_name: String::new(),
                shiny: row.shiny,
                live_price: row.live_price,
                min_price: None,
                max_price: None,
                range_is_estimate: false,
                score_value: None,
                tier: None,
                compact_range_text: String::new(),
                min_text: "—".to_owned(),
                score_text: "—".to_owned(),
                max_text: "—".to_owned(),
                score_is_high: false,
            };
        }

        let display_name = match lang {
            HudLang::En => {
                if !row.name_en.is_empty() {
                    row.name_en.clone()
                } else if !row.name_cs.is_empty() {
                    row.name_cs.clone()
                } else {
                    format!("#{}", row.fish_id)
                }
            }
            HudLang::Cs => {
                if !row.name_cs.is_empty() {
                    row.name_cs.clone()
                } else if !row.name_en.is_empty() {
                    row.name_en.clone()
                } else {
                    format!("#{}", row.fish_id)
                }
            }
        };

        let (min_price, max_price, range_is_estimate) =
            if let (Some(lo), Some(hi)) = (row.observed_low, row.observed_high) {
                (Some(lo), Some(hi), false)
            } else if let (Some(lo), Some(hi)) = (row.custom_low, row.custom_high) {
                (Some(lo), Some(hi), true)
            } else if let Some(tp) = row.typical_price {
                let rounded = tp.round() as i64;
                (Some(rounded), Some(rounded), false)
            } else {
                (None, None, false)
            };

        let score_value = row.sale_score;
        let tier = score_value.map(ScoreTier::from_score);
        let score_is_high = matches!(tier, Some(ScoreTier::High));

        let est_prefix = if range_is_estimate { "~" } else { "" };
        let compact_range_text = match (min_price, max_price) {
            (Some(lo), Some(hi)) => format!("{est_prefix}{lo}–{hi}"),
            _ => String::new(),
        };
        let min_text = min_price.map_or_else(|| "—".to_owned(), |v| format!("{est_prefix}{v} FB"));
        let max_text = max_price.map_or_else(|| "—".to_owned(), |v| format!("{est_prefix}{v} FB"));
        let score_text = format_score_text(score_value, lang, row.observed_high.is_none());

        OverlayRow {
            row_index: row.row_index,
            rect,
            icon_rect,
            fish_id: row.fish_id,
            display_name,
            shiny: row.shiny,
            live_price: row.live_price.or(row.today_price),
            min_price,
            max_price,
            range_is_estimate,
            score_value,
            tier,
            compact_range_text,
            min_text,
            score_text,
            max_text,
            score_is_high,
        }
    }

    /// Render the requested style into `canvas` as premultiplied ARGB32 (`[B, G, R, A]`).
    ///
    /// Unused slots below the active `N` rows always remain fully transparent (`alpha == 0`).
    #[allow(clippy::too_many_arguments)]
    pub fn render(
        &self,
        canvas: &mut OverlayCanvas,
        placement: OverlayPlacement,
        geom: &ShopGeometry,
        rows: &[OverlayRow],
        frame_rgb: Option<&RgbImage>,
        style: HudStyle,
        lang: HudLang,
        opacity: f32,
    ) {
        if canvas.width != placement.width || canvas.height != placement.height {
            *canvas = OverlayCanvas::new(placement.width, placement.height);
        } else {
            canvas.clear();
        }
        if canvas.is_empty() {
            return;
        }

        let scale = placement.dpr.max(1.0);
        let eff_opacity = if opacity.is_finite() {
            opacity.clamp(0.3, 1.0)
        } else {
            1.0
        };

        // Render at full alpha first so overlapping layers in SidePanel / pills never
        // double-blend; scale premultiplied BGRA bytes uniformly at the end.
        match style {
            HudStyle::InlinePills | HudStyle::CornerGauge | HudStyle::FloatingTabs => {
                for row in rows {
                    if row.fish_id == 0 {
                        continue;
                    }
                    let (Some(score), Some(tier)) = (row.score_value, row.tier) else {
                        continue;
                    };
                    let ry = row.rect.y - geom.list_box.y;
                    let rh = row.rect.height;
                    if rh <= 0 || ry >= canvas.height as i32 || ry + rh <= 0 {
                        continue;
                    }
                    match style {
                        HudStyle::InlinePills => {
                            self.render_inline_pills_tile(canvas, row, tier, ry, rh, scale);
                        }
                        HudStyle::CornerGauge => {
                            self.render_corner_gauge_tile(canvas, row, score, tier, ry, rh, scale);
                        }
                        HudStyle::FloatingTabs => {
                            self.render_floating_tabs_tile(canvas, row, tier, ry, rh, scale);
                        }
                        HudStyle::SidePanel => {}
                    }
                }
            }
            HudStyle::SidePanel => {
                self.render_side_panel(canvas, geom, rows, frame_rgb, lang, scale);
            }
        }

        if eff_opacity < 0.999 {
            for byte in &mut canvas.data {
                *byte = (*byte as f32 * eff_opacity + 0.5).clamp(0.0, 255.0) as u8;
            }
        }
    }

    fn font_for(&self, bold: bool) -> Option<&Font> {
        if bold {
            self.bold.as_ref().or(self.regular.as_ref())
        } else {
            self.regular.as_ref().or(self.bold.as_ref())
        }
    }

    fn render_inline_pills_tile(
        &self,
        canvas: &mut OverlayCanvas,
        row: &OverlayRow,
        tier: ScoreTier,
        ry: i32,
        row_h: i32,
        scale: f32,
    ) {
        let w = canvas.width as f32;
        let rh = row_h as f32;
        let (bg, border, fg) = inline_pill_colors(tier);

        let x0 = (w * 0.507).round() as i32;
        let x1 = (w * 0.586).round() as i32;
        let y0 = ry + (rh * 0.16).round() as i32;
        let y1 = ry + (rh * 0.53).round() as i32;
        let pill_w = x1 - x0;
        let pill_h = y1 - y0;
        if pill_w < 8 || pill_h < 8 {
            return;
        }

        let radius = (8.0 * scale).round().min((pill_h as f32 * 0.34).round()).max(2.0);
        let bw = scale.max(1.0);
        fill_stroke_rounded_rect(
            canvas,
            x0 as f32,
            y0 as f32,
            x1 as f32,
            y1 as f32,
            radius,
            radius,
            Some(bg),
            None,
            border,
            bw,
        );

        let base_px = (pill_h as f32 * 0.52).round().max(6.0);
        self.draw_pill_badge_content(
            canvas,
            Rect {
                x: x0,
                y: y0,
                width: pill_w,
                height: pill_h,
            },
            row,
            tier,
            fg,
            base_px,
            scale,
        );

        if !row.compact_range_text.is_empty() {
            let ext = (w * 0.004).round() as i32;
            let rx0 = x0 - ext;
            let rx1 = x1 + ext;
            let ry0 = ry + (rh * 0.58).round() as i32;
            let ry1 = ry + (rh * 0.85).round() as i32;
            let rw = rx1 - rx0;
            let rrect_h = ry1 - ry0;
            if rw >= 8 && rrect_h >= 6 {
                let target_px = (rh * 0.20).round().max(6.0);
                let px = self.fit_font_size(
                    &row.compact_range_text,
                    false,
                    (rw - 2).max(1) as f32,
                    target_px,
                    6.0,
                );
                self.draw_text(
                    canvas,
                    rx0,
                    ry0,
                    rw,
                    rrect_h,
                    &row.compact_range_text,
                    px,
                    false,
                    RANGE_INLINE,
                    Align::Center,
                    false,
                );
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn render_corner_gauge_tile(
        &self,
        canvas: &mut OverlayCanvas,
        row: &OverlayRow,
        score: f64,
        tier: ScoreTier,
        ry: i32,
        row_h: i32,
        scale: f32,
    ) {
        let w = canvas.width as f32;
        let rh = row_h as f32;

        // 1. Solid top-left corner badge (no arrows).
        let mut bw = (26.0 * scale).round().max((w * 0.056).round()) as i32;
        if row.shiny {
            bw = bw.max((w * 0.072).round() as i32);
        }
        let bh = (13.0 * scale).round().max((rh * 0.275).round()) as i32;
        let bx = (w * 0.008).round() as i32;
        let by = ry + (rh * 0.065).round().max(2.0) as i32;
        let bradius = (4.0 * scale).round().min((bh as f32 * 0.26).round()).max(2.0);
        fill_rounded_rect(
            canvas,
            bx as f32,
            by as f32,
            (bx + bw) as f32,
            (by + bh) as f32,
            bradius,
            bradius,
            badge_color(tier),
        );

        let digits = format_overlay_pct(score);
        let pad = (3.0 * scale).max(3.0);
        let avail_w = (bw as f32 - pad * 2.0).max(1.0);
        let btarget = (bh as f32 * 0.60).round().max(6.0);
        self.draw_badge_text(
            canvas,
            Rect {
                x: bx,
                y: by,
                width: bw,
                height: bh,
            },
            row.shiny,
            None,
            &digits,
            WHITE,
            btarget,
            avail_w,
        );

        // 2. Parenthesized range beside the live unit price.
        if !row.compact_range_text.is_empty() {
            let frac = match row.live_price {
                None | Some(..0) => 0.453,
                Some(0..10) => 0.445,
                Some(10..100) => 0.453,
                Some(100..1000) => 0.466,
                Some(_) => 0.480,
            };
            let rx0 = (w * frac).round() as i32;
            let rx1 = (w * 0.584).round() as i32;
            let ry0 = ry + (rh * 0.50).round() as i32;
            let ry1 = ry + (rh * 0.78).round() as i32;
            let rw = rx1 - rx0;
            let rrect_h = ry1 - ry0;
            if rw >= 12 && rrect_h >= 6 {
                let text = format!("({})", row.compact_range_text);
                let target_px = (rh * 0.205).round().max(6.0);
                let px =
                    self.fit_font_size(&text, false, (rw - 2).max(1) as f32, target_px, 6.0);
                self.draw_text(
                    canvas,
                    rx0,
                    ry0,
                    rw,
                    rrect_h,
                    &text,
                    px,
                    false,
                    RANGE_CORNER,
                    Align::Left,
                    false,
                );
            }
        }

        // 3. Slim bottom horizontal price gauge bar.
        let gx0 = (w * 0.250).round() as i32;
        let gx1 = (w * 0.980).round() as i32;
        let track_w = (gx1 - gx0).max(1);
        let gh = (rh * 0.055).round().max(2.0) as i32;
        let gy = ry + (rh * 0.858).round() as i32;
        let gr = gh as f32 * 0.5;
        fill_rounded_rect(
            canvas,
            gx0 as f32,
            gy as f32,
            (gx0 + track_w) as f32,
            (gy + gh) as f32,
            gr,
            gr,
            BAR_TRACK,
        );
        let fill_frac = (score / 100.0).clamp(0.06, 1.0) as f32;
        let fill_w = (track_w as f32 * fill_frac).max(1.0).round() as i32;
        fill_rounded_rect(
            canvas,
            gx0 as f32,
            gy as f32,
            (gx0 + fill_w) as f32,
            (gy + gh) as f32,
            gr,
            gr,
            bar_color(tier),
        );
    }

    fn render_floating_tabs_tile(
        &self,
        canvas: &mut OverlayCanvas,
        row: &OverlayRow,
        tier: ScoreTier,
        ry: i32,
        row_h: i32,
        scale: f32,
    ) {
        let width = canvas.width as i32;
        let (bg, border, fg) = floating_pill_colors(tier);
        let rh = row_h as f32;
        let pad_top = (rh * 0.052).round().max(2.0) as i32;
        let pad_bot = (rh * 0.072).round().max(2.0) as i32;
        let y0 = ry + pad_top;
        let y1 = ry + row_h - pad_bot;
        let tab_h = y1 - y0;
        if tab_h < 8 || width < 24 {
            return;
        }

        // Flush-left straight edge, rounded right corners.
        let r = (11.0 * scale)
            .round()
            .min((tab_h as f32 * 0.14).round())
            .min((width / 3).max(2) as f32)
            .max(2.0);
        let border_w = (3.0 * scale).min(tab_h as f32 * 0.032).max(1.5);
        fill_stroke_rounded_rect(
            canvas,
            0.0,
            y0 as f32,
            width as f32,
            y1 as f32,
            0.0,
            r,
            None,
            Some((TAB_GRAD_TOP, TAB_GRAD_BOT)),
            TAB_BORDER,
            border_w,
        );

        let wf = width as f32;
        let pill_x = (wf * 0.062).round().max(5.0) as i32;
        let pill_w = (wf * 0.515)
            .round()
            .max(36.0)
            .min((width - pill_x - 2).max(8) as f32) as i32;
        let pill_h = ((tab_h as f32 * 0.43).round().max(14.0) as i32).min(tab_h);
        let pill_y = y0 + (tab_h - pill_h) / 2;
        let pradius = (11.0 * scale)
            .round()
            .min((pill_h as f32 * 0.34).round())
            .max(3.0);
        let pill_bw = (2.2 * scale).min(tab_h as f32 * 0.025).max(1.2);
        fill_stroke_rounded_rect(
            canvas,
            pill_x as f32,
            pill_y as f32,
            (pill_x + pill_w) as f32,
            (pill_y + pill_h) as f32,
            pradius,
            pradius,
            Some(bg),
            None,
            border,
            pill_bw,
        );

        let ptarget = (pill_h as f32 * 0.52).round().max(6.0);
        self.draw_pill_badge_content(
            canvas,
            Rect {
                x: pill_x,
                y: pill_y,
                width: pill_w,
                height: pill_h,
            },
            row,
            tier,
            fg,
            ptarget,
            scale,
        );

        if !row.compact_range_text.is_empty() {
            let range_x = pill_x + pill_w + (wf * 0.048).round().max(4.0) as i32;
            let right_pad = (wf * 0.04).round().max(4.0) as i32;
            let range_w = (width - range_x - right_pad).max(8).min((width - range_x).max(0));
            if range_w >= 8 {
                let rtarget = (tab_h as f32 * 0.235).round().max(6.0);
                let px = self.fit_font_size(
                    &row.compact_range_text,
                    true,
                    (range_w - 2).max(1) as f32,
                    rtarget,
                    6.0,
                );
                self.draw_text(
                    canvas,
                    range_x,
                    y0,
                    range_w,
                    tab_h,
                    &row.compact_range_text,
                    px,
                    true,
                    RANGE_FLOATING,
                    Align::Left,
                    false,
                );
            }
        }
    }

    fn render_side_panel(
        &self,
        canvas: &mut OverlayCanvas,
        geom: &ShopGeometry,
        rows: &[OverlayRow],
        frame_rgb: Option<&RgbImage>,
        lang: HudLang,
        scale: f32,
    ) {
        let width = canvas.width as i32;
        let max_h = canvas.height as i32;
        if width < 80 || max_h < 40 {
            return;
        }

        let b = (HUD_FRAME_BORDER as f32 * scale).round().max(4.0) as i32;
        let header_h = (HUD_HEADER_HEIGHT as f32 * scale).round().max(22.0) as i32;

        let active_rows: Vec<&OverlayRow> = rows.iter().filter(|r| r.fish_id != 0).collect();
        let active_bottom = active_rows
            .iter()
            .map(|r| (r.rect.y - geom.list_box.y + r.rect.height).max(0))
            .max()
            .unwrap_or(0);
        // Leave unused 7-slot canvas area below active rows completely transparent.
        let panel_h = (b * 2 + header_h + active_bottom.max(if active_rows.is_empty() { 36 } else { 0 }))
            .min(max_h)
            .max((b * 2 + header_h).min(max_h));

        // 1. Sharp 90-degree wooden outer frame with bevel highlight.
        fill_rect_vgrad(canvas, 0, 0, width, panel_h, WOOD_TOP, WOOD_BOTTOM);
        stroke_rect(canvas, 0, 0, width, panel_h, WOOD_OUTER);
        fill_rect(canvas, 1, 1, width - 2, 1, WOOD_HIGHLIGHT);
        fill_rect(canvas, 1, 1, 1, panel_h - 2, WOOD_HIGHLIGHT);

        // 2. Cream inner parchment body + inner dark wood trim.
        let inner_x = b;
        let inner_y = b;
        let inner_w = (width - b * 2).max(16);
        let inner_h = (panel_h - b * 2).max(16);
        fill_rect(canvas, inner_x, inner_y, inner_w, inner_h, BG_CREAM);
        stroke_rect(
            canvas,
            inner_x - 1,
            inner_y - 1,
            inner_w + 2,
            inner_h + 2,
            WOOD_INNER,
        );

        // 3. Parchment header bar + divider line.
        let hdr_h = header_h.min(inner_h);
        fill_rect(canvas, inner_x, inner_y, inner_w, hdr_h, BG_HEADER);
        fill_rect(canvas, inner_x, inner_y + hdr_h - 1, inner_w, 1, DIVIDER);

        let body_top = inner_y + hdr_h;
        let body_bottom = inner_y + inner_h;
        // Derive typography & thumbnail width from standard row height so unrecognized
        // leading rows never inflate column sizing.
        let avg_row_h = (geom.list_box.width as f32 * 0.0984).max(24.0);

        // Proportional column layout matching `fishao_market/shop/renderer.py`.
        let inner_wf = inner_w as f32;
        let pad = (inner_wf * 0.025).round().max(6.0) as i32;
        let gap = (inner_wf * 0.015).round().max(4.0) as i32;
        let thumb_w = ((avg_row_h * 1.15).round())
            .min((inner_wf * 0.135).round())
            .max(34.0) as i32;
        let min_w = (inner_wf * 0.135).round().max(40.0) as i32;
        let max_w = min_w;
        let pct_w = (inner_wf * 0.21).round().max(58.0) as i32;
        let right_cols = min_w + pct_w + max_w + gap * 3;
        let name_w = (inner_w - pad * 2 - thumb_w - right_cols - gap).max(48);

        let x_thumb = inner_x + pad;
        let x_name = x_thumb + thumb_w + gap;
        let x_min = x_name + name_w + gap;
        let x_pct = x_min + min_w + gap;
        let x_max = x_pct + pct_w + gap;

        let logical_w = inner_wf / scale;
        let logical_row_h = avg_row_h / scale;
        let name_px = ((9.0 + logical_row_h * 0.075).clamp(11.0, 16.0) * scale)
            .round()
            .min(avg_row_h * 0.52)
            .max(11.0);
        let num_px = ((8.2 + logical_row_h * 0.068).clamp(10.0, 14.0) * scale)
            .round()
            .min(avg_row_h * 0.46)
            .max(10.0);
        let hdr_px = ((if logical_w < 300.0 { 10.0 } else { 11.0 }) * scale)
            .round()
            .min(hdr_h as f32 * 0.55)
            .max(10.0);

        let (hdr_fish, hdr_min, hdr_score, hdr_max) = match lang {
            HudLang::Cs => ("Ryba", "Min", "Výhodnost", "Max"),
            HudLang::En => ("Fish", "Min", "Value", "Max"),
        };
        self.draw_text(
            canvas,
            x_thumb,
            inner_y,
            thumb_w + gap + name_w,
            hdr_h,
            hdr_fish,
            hdr_px,
            true,
            TEXT_HEADER,
            Align::Left,
            true,
        );
        self.draw_text(
            canvas,
            x_min,
            inner_y,
            min_w,
            hdr_h,
            hdr_min,
            hdr_px,
            true,
            TEXT_HEADER,
            Align::Right,
            true,
        );
        self.draw_text(
            canvas,
            x_pct,
            inner_y,
            pct_w,
            hdr_h,
            hdr_score,
            hdr_px,
            true,
            TEXT_HEADER,
            Align::Center,
            true,
        );
        self.draw_text(
            canvas,
            x_max,
            inner_y,
            max_w,
            hdr_h,
            hdr_max,
            hdr_px,
            true,
            TEXT_HEADER,
            Align::Right,
            true,
        );

        if active_rows.is_empty() {
            let empty_h = (body_bottom - body_top).max(1);
            self.draw_text(
                canvas,
                inner_x + pad,
                body_top,
                (inner_w - pad * 2).max(1),
                empty_h,
                "—",
                (12.0 * scale).max(11.0),
                false,
                TEXT_MUTED,
                Align::Center,
                false,
            );
            return;
        }

        for (idx, row) in active_rows.iter().enumerate() {
            let ry = body_top + (row.rect.y - geom.list_box.y);
            let rh = row.rect.height.min(body_bottom - ry);
            if rh <= 0 || ry < body_top || ry >= body_bottom {
                continue;
            }
            self.render_side_panel_row_tile(
                canvas,
                row,
                idx,
                inner_x,
                inner_w,
                pad,
                ry,
                rh,
                x_thumb,
                thumb_w,
                x_name,
                name_w,
                x_min,
                min_w,
                x_pct,
                pct_w,
                x_max,
                max_w,
                name_px,
                num_px,
                frame_rgb,
            );
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn render_side_panel_row_tile(
        &self,
        canvas: &mut OverlayCanvas,
        row: &OverlayRow,
        idx: usize,
        inner_x: i32,
        inner_w: i32,
        pad: i32,
        ry: i32,
        row_h: i32,
        x_thumb: i32,
        thumb_w: i32,
        x_name: i32,
        name_w: i32,
        x_min: i32,
        min_w: i32,
        x_pct: i32,
        pct_w: i32,
        x_max: i32,
        max_w: i32,
        name_px: f32,
        num_px: f32,
        frame_rgb: Option<&RgbImage>,
    ) {
        if idx % 2 == 1 {
            fill_rect(canvas, inner_x, ry, inner_w, row_h, BG_ROW_ALT);
        }
        if idx > 0 {
            fill_rect(canvas, inner_x + pad, ry, (inner_w - pad * 2).max(1), 1, DIVIDER);
        }

        // 1. Live fish thumbnail cropped from `frame_rgb`.
        if let Some(frame) = frame_rgb {
            let max_th = (row_h - (row_h as f32 * 0.16).round().max(6.0) as i32).max(16);
            blit_rgb_fit(canvas, frame, row.icon_rect, x_thumb, ry, thumb_w, row_h, max_th);
        }

        // 2. Fish name (with shiny star prefix if applicable).
        let name_x = if row.shiny {
            let star_r = (name_px * 0.36).max(3.5);
            let scx = x_name as f32 + star_r;
            let scy = ry as f32 + row_h as f32 * 0.5;
            fill_star(canvas, scx, scy, star_r, COLOR_UP);
            x_name + (star_r * 2.0 + 4.0).round() as i32
        } else {
            x_name
        };
        let eff_name_w = (name_w - (name_x - x_name)).max(12);
        self.draw_text(
            canvas,
            name_x,
            ry,
            eff_name_w,
            row_h,
            &row.display_name,
            name_px,
            false,
            TEXT_MAIN,
            Align::Left,
            true,
        );

        let price_color = if row.range_is_estimate {
            TEXT_MUTED
        } else {
            TEXT_MAIN
        };

        // 3. Minimum price.
        self.draw_text(
            canvas,
            x_min,
            ry,
            min_w,
            row_h,
            &row.min_text,
            num_px,
            false,
            price_color,
            Align::Right,
            false,
        );

        // 4. Sharp rectangular score box (green from 90%).
        let (pbg, pborder, pfg) = if row.score_is_high {
            (PILL_UP, PILL_UP_BORDER, COLOR_UP)
        } else {
            (PILL_NEUTRAL, PILL_NEUTRAL_BORDER, COLOR_NEUTRAL)
        };
        let pad_v = (row_h as f32 * 0.18).round().max(6.0) as i32;
        let pill_h = (num_px * 2.0).round().min((row_h - pad_v).max(16) as f32).max(16.0) as i32;
        let pill_x = x_pct + 2;
        let pill_y = ry + (row_h - pill_h) / 2;
        let pill_w = (pct_w - 4).max(8);
        fill_rect(canvas, pill_x, pill_y, pill_w, pill_h, pbg);
        stroke_rect(canvas, pill_x, pill_y, pill_w, pill_h, pborder);
        self.draw_text(
            canvas,
            pill_x,
            pill_y,
            pill_w,
            pill_h,
            &row.score_text,
            num_px,
            true,
            pfg,
            Align::Center,
            false,
        );

        // 5. Maximum price.
        self.draw_text(
            canvas,
            x_max,
            ry,
            max_w,
            row_h,
            &row.max_text,
            num_px,
            false,
            price_color,
            Align::Right,
            false,
        );
    }

    #[allow(clippy::too_many_arguments)]
    fn draw_pill_badge_content(
        &self,
        canvas: &mut OverlayCanvas,
        rect: Rect,
        row: &OverlayRow,
        tier: ScoreTier,
        color: Color,
        base_px: f32,
        scale: f32,
    ) {
        let Some(score) = row.score_value else {
            return;
        };
        let digits = format_overlay_pct(score);
        let pad = (3.0 * scale).max(3.0);
        let avail_w = (rect.width as f32 - pad * 2.0).max(1.0);
        let tri_dir = match tier {
            ScoreTier::High => Some(true),
            ScoreTier::Low => Some(false),
            ScoreTier::Mid => None,
        };
        self.draw_badge_text(canvas, rect, row.shiny, tri_dir, &digits, color, base_px, avail_w);
    }

    #[allow(clippy::too_many_arguments)]
    fn draw_badge_text(
        &self,
        canvas: &mut OverlayCanvas,
        rect: Rect,
        show_star: bool,
        tri_up: Option<bool>,
        digits: &str,
        color: Color,
        base_px: f32,
        avail_w: f32,
    ) {
        let mut px = base_px.max(6.0);
        let measure = |size: f32| -> (f32, f32, f32, f32, f32, f32, f32) {
            let cap_h = (size * 0.72).max(4.0);
            let tri_h = if tri_up.is_some() { (cap_h * 0.62).max(4.0) } else { 0.0 };
            let tri_w = tri_h * 1.15;
            let star_w = if show_star { (cap_h * 0.92).max(5.0) } else { 0.0 };
            let gap = (cap_h * 0.28).max(2.0);
            let digits_w = self.measure_text_width(digits, size, true);
            let n_gaps = usize::from(show_star) + usize::from(tri_up.is_some());
            let total = star_w + tri_w + digits_w + gap * n_gaps as f32;
            (cap_h, tri_h, tri_w, star_w, gap, digits_w, total)
        };

        let (mut cap_h, mut tri_h, mut tri_w, mut star_w, mut gap, mut digits_w, mut total) =
            measure(px);
        while px > 6.0 && total > avail_w {
            px -= 1.0;
            (cap_h, tri_h, tri_w, star_w, gap, digits_w, total) = measure(px);
        }

        let cy = rect.y as f32 + rect.height as f32 * 0.5;
        let mut cur_x = rect.x as f32 + (rect.width as f32 - total) * 0.5;

        if show_star {
            let outer_r = star_w * 0.5;
            fill_star(canvas, cur_x + outer_r, cy, outer_r, color);
            cur_x += star_w + gap;
        }
        if let Some(is_up) = tri_up {
            let top = cy - tri_h * 0.5;
            let bot = cy + tri_h * 0.5;
            let mid_x = cur_x + tri_w * 0.5;
            if is_up {
                fill_triangle(canvas, (mid_x, top), (cur_x, bot), (cur_x + tri_w, bot), color);
            } else {
                fill_triangle(canvas, (cur_x, top), (cur_x + tri_w, top), (mid_x, bot), color);
            }
            cur_x += tri_w + gap;
        }
        let _ = cap_h;
        self.draw_text_at(
            canvas,
            cur_x,
            rect.y,
            rect.height,
            digits,
            px,
            true,
            color,
            digits_w,
        );
    }

    fn measure_text_width(&self, text: &str, px: f32, bold: bool) -> f32 {
        if let Some(font) = self.font_for(bold) {
            text.chars()
                .map(|ch| font.metrics(ch, px).advance_width)
                .sum()
        } else {
            bitmap_text_width(text, px)
        }
    }

    fn fit_font_size(
        &self,
        text: &str,
        bold: bool,
        max_w: f32,
        target_px: f32,
        min_px: f32,
    ) -> f32 {
        let mut px = target_px.max(min_px);
        while px > min_px && self.measure_text_width(text, px, bold) > max_w {
            px -= 1.0;
        }
        px
    }

    fn elide_text(&self, text: &str, px: f32, bold: bool, max_w: f32) -> String {
        if max_w <= 0.0 || self.measure_text_width(text, px, bold) <= max_w {
            return text.to_owned();
        }
        let ellipsis = match self.font_for(bold) {
            Some(font) if font.lookup_glyph_index('…') != 0 => "…",
            _ => "...",
        };
        let ell_w = self.measure_text_width(ellipsis, px, bold);
        if ell_w >= max_w {
            return ellipsis.to_owned();
        }
        let mut out = String::new();
        let mut used = 0.0;
        for ch in text.chars() {
            let cw = if let Some(font) = self.font_for(bold) {
                font.metrics(ch, px).advance_width
            } else {
                bitmap_char_advance(px)
            };
            if used + cw + ell_w > max_w {
                break;
            }
            out.push(ch);
            used += cw;
        }
        out.push_str(ellipsis);
        out
    }

    #[allow(clippy::too_many_arguments)]
    fn draw_text(
        &self,
        canvas: &mut OverlayCanvas,
        x: i32,
        y: i32,
        width: i32,
        height: i32,
        text: &str,
        px: f32,
        bold: bool,
        color: Color,
        align: Align,
        elide: bool,
    ) {
        if text.is_empty() || width <= 0 || height <= 0 {
            return;
        }
        let owned;
        let drawn = if elide {
            owned = self.elide_text(text, px, bold, width as f32);
            owned.as_str()
        } else {
            text
        };
        let tw = self.measure_text_width(drawn, px, bold);
        let start_x = match align {
            Align::Left => x as f32,
            Align::Center => x as f32 + (width as f32 - tw) * 0.5,
            Align::Right => x as f32 + (width as f32 - tw),
        };
        self.draw_text_at(canvas, start_x, y, height, drawn, px, bold, color, tw);
    }

    #[allow(clippy::too_many_arguments)]
    fn draw_text_at(
        &self,
        canvas: &mut OverlayCanvas,
        start_x: f32,
        box_y: i32,
        box_h: i32,
        text: &str,
        px: f32,
        bold: bool,
        color: Color,
        _measured_w: f32,
    ) {
        if let Some(font) = self.font_for(bold) {
            let cap_h = font
                .horizontal_line_metrics(px)
                .map_or(px * 0.72, |m| (m.ascent * 0.72).max(px * 0.62));
            let baseline_y = box_y as f32 + (box_h as f32 + cap_h) * 0.5;
            let mut pen_x = start_x;
            for ch in text.chars() {
                let (metrics, bitmap) = font.rasterize(ch, px);
                let gx0 = pen_x.round() as i32 + metrics.xmin;
                let gy0 = baseline_y.round() as i32 - metrics.height as i32 - metrics.ymin;
                for by in 0..metrics.height {
                    let py = gy0 + by as i32;
                    for bx in 0..metrics.width {
                        let cov = bitmap[by * metrics.width + bx];
                        if cov > 0 {
                            blend_pixel(canvas, gx0 + bx as i32, py, color, cov as f32 / 255.0);
                        }
                    }
                }
                pen_x += metrics.advance_width;
            }
        } else {
            draw_bitmap_text(canvas, start_x, box_y, box_h, text, px, color);
        }
    }
}

/// Alpha-composite a premultiplied ARGB32 [`OverlayCanvas`] over an RGB frame.
pub fn composite_over_rgb(
    bg: &RgbImage,
    canvas: &OverlayCanvas,
    rel_x: i32,
    rel_y: i32,
) -> RgbImage {
    let mut out = bg.clone();
    let bw = bg.width as i32;
    let bh = bg.height as i32;
    for cy in 0..canvas.height as i32 {
        let dy = rel_y + cy;
        if dy < 0 || dy >= bh {
            continue;
        }
        for cx in 0..canvas.width as i32 {
            let dx = rel_x + cx;
            if dx < 0 || dx >= bw {
                continue;
            }
            let cidx = (cy as usize * canvas.width as usize + cx as usize) * 4;
            let ca = canvas.data[cidx + 3];
            if ca == 0 {
                continue;
            }
            let bidx = (dy as usize * bg.width as usize + dx as usize) * 3;
            let inv = 1.0 - ca as f32 / 255.0;
            let r = canvas.data[cidx + 2] as f32 + out.data[bidx] as f32 * inv;
            let g = canvas.data[cidx + 1] as f32 + out.data[bidx + 1] as f32 * inv;
            let b = canvas.data[cidx] as f32 + out.data[bidx + 2] as f32 * inv;
            out.data[bidx] = (r + 0.5).clamp(0.0, 255.0) as u8;
            out.data[bidx + 1] = (g + 0.5).clamp(0.0, 255.0) as u8;
            out.data[bidx + 2] = (b + 0.5).clamp(0.0, 255.0) as u8;
        }
    }
    out
}

#[derive(Debug, Clone, Copy)]
enum Align {
    Left,
    Center,
    Right,
}

fn load_font_from_env_or_paths(env_key: &str, fallbacks: &[&str]) -> Option<Font> {
    if let Ok(raw) = env::var(env_key) {
        let trimmed = raw.trim();
        if !trimmed.is_empty() {
            if let Some(font) = try_load_font(Path::new(trimmed)) {
                return Some(font);
            }
        }
    }
    for candidate in fallbacks {
        if let Some(font) = try_load_font(Path::new(candidate)) {
            return Some(font);
        }
    }
    None
}

fn try_load_font(path: &Path) -> Option<Font> {
    let bytes = fs::read(path).ok()?;
    Font::from_bytes(bytes, FontSettings::default()).ok()
}

#[inline]
fn format_overlay_pct(score: f64) -> String {
    if score >= 100.0 {
        "100%".to_owned()
    } else {
        format!("{}%", (score.round() as i32).clamp(0, 99))
    }
}

/// Mirror `fishao_market/shop/rust_bridge.py::_format_score`.
fn format_score_text(score: Option<f64>, lang: HudLang, estimated: bool) -> String {
    let Some(s) = score else {
        return "—".to_owned();
    };
    let displayed = if (s - 100.0).abs() < f64::EPSILON {
        100.0
    } else {
        ((s * 10.0).round() / 10.0).min(99.9)
    };
    let mut num = if (displayed - displayed.round()).abs() < 1e-6 {
        format!("{}", displayed.round() as i64)
    } else {
        format!("{displayed:.1}")
    };
    if lang == HudLang::Cs {
        num = num.replace('.', ",");
    }
    let prefix = if estimated { "~" } else { "" };
    format!("{prefix}{num} %")
}

#[inline]
fn lerp_color(a: Color, b: Color, t: f32) -> Color {
    let t = t.clamp(0.0, 1.0);
    let ch = |u: u8, v: u8| -> u8 { (u as f32 + (v as f32 - u as f32) * t + 0.5) as u8 };
    Color {
        r: ch(a.r, b.r),
        g: ch(a.g, b.g),
        b: ch(a.b, b.b),
        a: ch(a.a, b.a),
    }
}

#[inline]
fn blend_pixel(canvas: &mut OverlayCanvas, x: i32, y: i32, src: Color, cov: f32) {
    if x < 0 || y < 0 || x >= canvas.width as i32 || y >= canvas.height as i32 {
        return;
    }
    let sa = (src.a as f32 / 255.0) * cov.clamp(0.0, 1.0);
    if sa <= 0.001 {
        return;
    }
    let idx = (y as usize * canvas.width as usize + x as usize) * 4;
    if sa >= 0.999 {
        canvas.data[idx] = src.b;
        canvas.data[idx + 1] = src.g;
        canvas.data[idx + 2] = src.r;
        canvas.data[idx + 3] = 255;
        return;
    }
    let inv = 1.0 - sa;
    let db = canvas.data[idx] as f32 / 255.0;
    let dg = canvas.data[idx + 1] as f32 / 255.0;
    let dr = canvas.data[idx + 2] as f32 / 255.0;
    let da = canvas.data[idx + 3] as f32 / 255.0;
    let out_b = (src.b as f32 / 255.0) * sa + db * inv;
    let out_g = (src.g as f32 / 255.0) * sa + dg * inv;
    let out_r = (src.r as f32 / 255.0) * sa + dr * inv;
    let out_a = sa + da * inv;
    canvas.data[idx] = (out_b * 255.0 + 0.5).clamp(0.0, 255.0) as u8;
    canvas.data[idx + 1] = (out_g * 255.0 + 0.5).clamp(0.0, 255.0) as u8;
    canvas.data[idx + 2] = (out_r * 255.0 + 0.5).clamp(0.0, 255.0) as u8;
    canvas.data[idx + 3] = (out_a * 255.0 + 0.5).clamp(0.0, 255.0) as u8;
}

fn fill_rect(canvas: &mut OverlayCanvas, x: i32, y: i32, w: i32, h: i32, color: Color) {
    if w <= 0 || h <= 0 {
        return;
    }
    let x0 = x.max(0);
    let y0 = y.max(0);
    let x1 = (x + w).min(canvas.width as i32);
    let y1 = (y + h).min(canvas.height as i32);
    for py in y0..y1 {
        for px in x0..x1 {
            blend_pixel(canvas, px, py, color, 1.0);
        }
    }
}

fn fill_rect_vgrad(
    canvas: &mut OverlayCanvas,
    x: i32,
    y: i32,
    w: i32,
    h: i32,
    top: Color,
    bot: Color,
) {
    if w <= 0 || h <= 0 {
        return;
    }
    let x0 = x.max(0);
    let y0 = y.max(0);
    let x1 = (x + w).min(canvas.width as i32);
    let y1 = (y + h).min(canvas.height as i32);
    let denom = (h - 1).max(1) as f32;
    for py in y0..y1 {
        let c = lerp_color(top, bot, (py - y) as f32 / denom);
        for px in x0..x1 {
            blend_pixel(canvas, px, py, c, 1.0);
        }
    }
}

fn stroke_rect(canvas: &mut OverlayCanvas, x: i32, y: i32, w: i32, h: i32, color: Color) {
    if w <= 0 || h <= 0 {
        return;
    }
    fill_rect(canvas, x, y, w, 1, color);
    fill_rect(canvas, x, y + h - 1, w, 1, color);
    fill_rect(canvas, x, y, 1, h, color);
    fill_rect(canvas, x + w - 1, y, 1, h, color);
}

#[inline]
fn sd_rounded_rect(px: f32, py: f32, cx: f32, cy: f32, hw: f32, hh: f32, r_left: f32, r_right: f32) -> f32 {
    let dx = px - cx;
    let dy = py - cy;
    let r = if dx < 0.0 { r_left } else { r_right }.min(hw).min(hh).max(0.0);
    let qx = dx.abs() - (hw - r);
    let qy = dy.abs() - (hh - r);
    let outside = (qx.max(0.0) * qx.max(0.0) + qy.max(0.0) * qy.max(0.0)).sqrt();
    let inside = qx.max(qy).min(0.0);
    outside + inside - r
}

#[allow(clippy::too_many_arguments)]
fn fill_rounded_rect(
    canvas: &mut OverlayCanvas,
    x0: f32,
    y0: f32,
    x1: f32,
    y1: f32,
    r_left: f32,
    r_right: f32,
    color: Color,
) {
    if x1 <= x0 || y1 <= y0 {
        return;
    }
    let cx = (x0 + x1) * 0.5;
    let cy = (y0 + y1) * 0.5;
    let hw = (x1 - x0) * 0.5;
    let hh = (y1 - y0) * 0.5;
    let bx0 = (x0.floor() as i32 - 1).max(0);
    let by0 = (y0.floor() as i32 - 1).max(0);
    let bx1 = (x1.ceil() as i32 + 1).min(canvas.width as i32);
    let by1 = (y1.ceil() as i32 + 1).min(canvas.height as i32);
    for py in by0..by1 {
        let fy = py as f32 + 0.5;
        for px in bx0..bx1 {
            let d = sd_rounded_rect(px as f32 + 0.5, fy, cx, cy, hw, hh, r_left, r_right);
            let cov = (0.5 - d).clamp(0.0, 1.0);
            if cov > 0.0 {
                blend_pixel(canvas, px, py, color, cov);
            }
        }
    }
}

#[allow(clippy::too_many_arguments)]
fn fill_stroke_rounded_rect(
    canvas: &mut OverlayCanvas,
    x0: f32,
    y0: f32,
    x1: f32,
    y1: f32,
    r_left: f32,
    r_right: f32,
    solid_fill: Option<Color>,
    vgrad_fill: Option<(Color, Color)>,
    border: Color,
    border_w: f32,
) {
    if x1 <= x0 || y1 <= y0 {
        return;
    }
    let cx = (x0 + x1) * 0.5;
    let cy = (y0 + y1) * 0.5;
    let hw = (x1 - x0) * 0.5;
    let hh = (y1 - y0) * 0.5;
    let h = (y1 - y0).max(1.0);
    let bx0 = (x0.floor() as i32 - 1).max(0);
    let by0 = (y0.floor() as i32 - 1).max(0);
    let bx1 = (x1.ceil() as i32 + 1).min(canvas.width as i32);
    let by1 = (y1.ceil() as i32 + 1).min(canvas.height as i32);
    for py in by0..by1 {
        let fy = py as f32 + 0.5;
        let fill_color = match (solid_fill, vgrad_fill) {
            (_, Some((t, b))) => Some(lerp_color(t, b, (fy - y0) / h)),
            (Some(c), None) => Some(c),
            (None, None) => None,
        };
        for px in bx0..bx1 {
            let d = sd_rounded_rect(px as f32 + 0.5, fy, cx, cy, hw, hh, r_left, r_right);
            let outer_cov = (0.5 - d).clamp(0.0, 1.0);
            if outer_cov <= 0.0 {
                continue;
            }
            let inner_cov = (0.5 - (d + border_w)).clamp(0.0, 1.0);
            let ring_cov = (outer_cov - inner_cov).max(0.0);
            if let Some(fc) = fill_color {
                if inner_cov > 0.0 {
                    blend_pixel(canvas, px, py, fc, inner_cov);
                }
            }
            if ring_cov > 0.0 {
                blend_pixel(canvas, px, py, border, ring_cov);
            }
        }
    }
}

fn fill_triangle(
    canvas: &mut OverlayCanvas,
    p0: (f32, f32),
    p1: (f32, f32),
    p2: (f32, f32),
    color: Color,
) {
    let min_x = p0.0.min(p1.0).min(p2.0).floor() as i32 - 1;
    let max_x = p0.0.max(p1.0).max(p2.0).ceil() as i32 + 1;
    let min_y = p0.1.min(p1.1).min(p2.1).floor() as i32 - 1;
    let max_y = p0.1.max(p1.1).max(p2.1).ceil() as i32 + 1;

    let area = (p1.0 - p0.0) * (p2.1 - p0.1) - (p2.0 - p0.0) * (p1.1 - p0.1);
    if area.abs() < 1e-4 {
        return;
    }
    let sign = if area > 0.0 { 1.0 } else { -1.0 };

    let signed_dist = |px: f32, py: f32, a: (f32, f32), b: (f32, f32)| -> f32 {
        let ex = b.0 - a.0;
        let ey = b.1 - a.1;
        let len = (ex * ex + ey * ey).sqrt().max(1e-4);
        sign * (ex * (py - a.1) - ey * (px - a.0)) / len
    };

    for py in min_y.max(0)..max_y.min(canvas.height as i32) {
        let fy = py as f32 + 0.5;
        for px in min_x.max(0)..max_x.min(canvas.width as i32) {
            let fx = px as f32 + 0.5;
            let d = signed_dist(fx, fy, p0, p1)
                .min(signed_dist(fx, fy, p1, p2))
                .min(signed_dist(fx, fy, p2, p0));
            let cov = (0.5 + d).clamp(0.0, 1.0);
            if cov > 0.0 {
                blend_pixel(canvas, px, py, color, cov);
            }
        }
    }
}

/// Draw a crisp antialiased 5-pointed star (used for shiny fish without relying on font glyphs).
fn fill_star(canvas: &mut OverlayCanvas, cx: f32, cy: f32, outer_r: f32, color: Color) {
    if outer_r < 1.5 {
        return;
    }
    let inner_r = outer_r * 0.42;
    let mut verts = [(0.0f32, 0.0f32); 10];
    for (i, v) in verts.iter_mut().enumerate() {
        let angle = -std::f32::consts::FRAC_PI_2 + i as f32 * std::f32::consts::PI / 5.0;
        let r = if i % 2 == 0 { outer_r } else { inner_r };
        *v = (cx + angle.cos() * r, cy + angle.sin() * r);
    }
    let x0 = (cx - outer_r).floor() as i32 - 1;
    let x1 = (cx + outer_r).ceil() as i32 + 1;
    let y0 = (cy - outer_r).floor() as i32 - 1;
    let y1 = (cy + outer_r).ceil() as i32 + 1;

    // 4×4 supersampling over the tiny star bounding box gives clean AA with zero fan seams.
    for py in y0.max(0)..y1.min(canvas.height as i32) {
        for px in x0.max(0)..x1.min(canvas.width as i32) {
            let mut hits = 0u32;
            for sy in 0..4 {
                let fy = py as f32 + (sy as f32 + 0.5) * 0.25;
                for sx in 0..4 {
                    let fx = px as f32 + (sx as f32 + 0.5) * 0.25;
                    if point_in_poly(fx, fy, &verts) {
                        hits += 1;
                    }
                }
            }
            if hits > 0 {
                blend_pixel(canvas, px, py, color, hits as f32 / 16.0);
            }
        }
    }
}

#[inline]
fn point_in_poly(x: f32, y: f32, verts: &[(f32, f32)]) -> bool {
    let mut inside = false;
    let mut j = verts.len() - 1;
    for i in 0..verts.len() {
        let (xi, yi) = verts[i];
        let (xj, yj) = verts[j];
        if ((yi > y) != (yj > y)) && (x < (xj - xi) * (y - yi) / (yj - yi) + xi) {
            inside = !inside;
        }
        j = i;
    }
    inside
}

/// Bilinearly resample `src_rect` from `frame` preserving aspect ratio inside the thumbnail box.
#[allow(clippy::too_many_arguments)]
fn blit_rgb_fit(
    canvas: &mut OverlayCanvas,
    frame: &RgbImage,
    src_rect: Rect,
    box_x: i32,
    box_y: i32,
    box_w: i32,
    box_h: i32,
    max_h: i32,
) {
    let bounds = Rect {
        x: 0,
        y: 0,
        width: frame.width as i32,
        height: frame.height as i32,
    };
    let src = src_rect.clamp_to(bounds);
    if src.is_empty() || box_w <= 0 || box_h <= 0 || max_h <= 0 {
        return;
    }
    let fit_h = max_h.min(box_h);
    let scale = (box_w as f32 / src.width as f32).min(fit_h as f32 / src.height as f32);
    let dst_w = (src.width as f32 * scale).round().max(1.0) as i32;
    let dst_h = (src.height as f32 * scale).round().max(1.0) as i32;
    let dx0 = box_x + (box_w - dst_w) / 2;
    let dy0 = box_y + (box_h - dst_h) / 2;

    for dy in 0..dst_h {
        let sy = src.y as f32 + (dy as f32 + 0.5) * src.height as f32 / dst_h as f32 - 0.5;
        let sy0 = (sy.floor() as i32).clamp(src.y, src.bottom() as i32 - 1);
        let sy1 = (sy0 + 1).min(src.bottom() as i32 - 1);
        let fy = (sy - sy0 as f32).clamp(0.0, 1.0);
        for dx in 0..dst_w {
            let sx = src.x as f32 + (dx as f32 + 0.5) * src.width as f32 / dst_w as f32 - 0.5;
            let sx0 = (sx.floor() as i32).clamp(src.x, src.right() as i32 - 1);
            let sx1 = (sx0 + 1).min(src.right() as i32 - 1);
            let fx = (sx - sx0 as f32).clamp(0.0, 1.0);

            let p00 = frame.pixel(sx0 as u32, sy0 as u32);
            let p10 = frame.pixel(sx1 as u32, sy0 as u32);
            let p01 = frame.pixel(sx0 as u32, sy1 as u32);
            let p11 = frame.pixel(sx1 as u32, sy1 as u32);
            let bilerp = |ch: usize| -> u8 {
                let top = p00[ch] as f32 + (p10[ch] as f32 - p00[ch] as f32) * fx;
                let bot = p01[ch] as f32 + (p11[ch] as f32 - p01[ch] as f32) * fx;
                (top + (bot - top) * fy + 0.5).clamp(0.0, 255.0) as u8
            };
            blend_pixel(
                canvas,
                dx0 + dx,
                dy0 + dy,
                Color::rgb(bilerp(0), bilerp(1), bilerp(2)),
                1.0,
            );
        }
    }
}

// --- Tiny built-in 5×7 ASCII bitmap fallback when zero system TTFs exist ---

#[inline]
fn bitmap_char_advance(px: f32) -> f32 {
    (px * 0.62).max(4.0)
}

fn bitmap_text_width(text: &str, px: f32) -> f32 {
    text.chars().count() as f32 * bitmap_char_advance(px)
}

fn draw_bitmap_text(
    canvas: &mut OverlayCanvas,
    start_x: f32,
    box_y: i32,
    box_h: i32,
    text: &str,
    px: f32,
    color: Color,
) {
    let cell = (px / 7.0).max(1.0);
    let draw_h = cell * 7.0;
    let y0 = box_y as f32 + (box_h as f32 - draw_h) * 0.5;
    let adv = bitmap_char_advance(px);
    let mut cx = start_x;
    for ch in text.chars() {
        let rows = glyph_5x7(ch);
        for (ry, bits) in rows.iter().enumerate() {
            for rx in 0..5u8 {
                if (bits >> (4 - rx)) & 1 == 1 {
                    fill_rect(
                        canvas,
                        (cx + rx as f32 * cell).round() as i32,
                        (y0 + ry as f32 * cell).round() as i32,
                        cell.ceil() as i32,
                        cell.ceil() as i32,
                        color,
                    );
                }
            }
        }
        cx += adv;
    }
}

fn glyph_5x7(ch: char) -> [u8; 7] {
    match ch.to_ascii_uppercase() {
        '0' => [0x0E, 0x11, 0x13, 0x15, 0x19, 0x11, 0x0E],
        '1' => [0x04, 0x0C, 0x04, 0x04, 0x04, 0x04, 0x0E],
        '2' => [0x0E, 0x11, 0x01, 0x02, 0x04, 0x08, 0x1F],
        '3' => [0x1F, 0x02, 0x04, 0x02, 0x01, 0x11, 0x0E],
        '4' => [0x02, 0x06, 0x0A, 0x12, 0x1F, 0x02, 0x02],
        '5' => [0x1F, 0x10, 0x1E, 0x01, 0x01, 0x11, 0x0E],
        '6' => [0x06, 0x08, 0x10, 0x1E, 0x11, 0x11, 0x0E],
        '7' => [0x1F, 0x01, 0x02, 0x04, 0x08, 0x08, 0x08],
        '8' => [0x0E, 0x11, 0x11, 0x0E, 0x11, 0x11, 0x0E],
        '9' => [0x0E, 0x11, 0x11, 0x0F, 0x01, 0x02, 0x0C],
        '%' => [0x18, 0x19, 0x02, 0x04, 0x08, 0x13, 0x03],
        '~' => [0x00, 0x00, 0x08, 0x15, 0x02, 0x00, 0x00],
        '-' | '–' | '—' => [0x00, 0x00, 0x00, 0x1F, 0x00, 0x00, 0x00],
        '(' => [0x02, 0x04, 0x08, 0x08, 0x08, 0x04, 0x02],
        ')' => [0x08, 0x04, 0x02, 0x02, 0x02, 0x04, 0x08],
        '.' => [0x00, 0x00, 0x00, 0x00, 0x00, 0x0C, 0x0C],
        ',' => [0x00, 0x00, 0x00, 0x00, 0x04, 0x04, 0x08],
        '#' => [0x0A, 0x0A, 0x1F, 0x0A, 0x1F, 0x0A, 0x0A],
        'A' => [0x0E, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11],
        'B' => [0x1E, 0x11, 0x11, 0x1E, 0x11, 0x11, 0x1E],
        'C' => [0x0E, 0x11, 0x10, 0x10, 0x10, 0x11, 0x0E],
        'D' => [0x1C, 0x12, 0x11, 0x11, 0x11, 0x12, 0x1C],
        'E' => [0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x1F],
        'F' => [0x1F, 0x10, 0x10, 0x1E, 0x10, 0x10, 0x10],
        'G' => [0x0E, 0x11, 0x10, 0x17, 0x11, 0x11, 0x0F],
        'H' => [0x11, 0x11, 0x11, 0x1F, 0x11, 0x11, 0x11],
        'I' => [0x0E, 0x04, 0x04, 0x04, 0x04, 0x04, 0x0E],
        'J' => [0x07, 0x02, 0x02, 0x02, 0x12, 0x12, 0x0C],
        'K' => [0x11, 0x12, 0x14, 0x18, 0x14, 0x12, 0x11],
        'L' => [0x10, 0x10, 0x10, 0x10, 0x10, 0x10, 0x1F],
        'M' => [0x11, 0x1B, 0x15, 0x15, 0x11, 0x11, 0x11],
        'N' => [0x11, 0x19, 0x15, 0x13, 0x11, 0x11, 0x11],
        'O' => [0x0E, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E],
        'P' => [0x1E, 0x11, 0x11, 0x1E, 0x10, 0x10, 0x10],
        'Q' => [0x0E, 0x11, 0x11, 0x11, 0x15, 0x12, 0x0D],
        'R' => [0x1E, 0x11, 0x11, 0x1E, 0x14, 0x12, 0x11],
        'S' => [0x0F, 0x10, 0x10, 0x0E, 0x01, 0x01, 0x1E],
        'T' => [0x1F, 0x04, 0x04, 0x04, 0x04, 0x04, 0x04],
        'U' => [0x11, 0x11, 0x11, 0x11, 0x11, 0x11, 0x0E],
        'V' => [0x11, 0x11, 0x11, 0x11, 0x11, 0x0A, 0x04],
        'W' => [0x11, 0x11, 0x11, 0x15, 0x15, 0x1B, 0x11],
        'X' => [0x11, 0x11, 0x0A, 0x04, 0x0A, 0x11, 0x11],
        'Y' => [0x11, 0x11, 0x0A, 0x04, 0x04, 0x04, 0x04],
        'Z' => [0x1F, 0x01, 0x02, 0x04, 0x08, 0x10, 0x1F],
        ' ' => [0; 7],
        _ => [0x00, 0x0E, 0x11, 0x06, 0x04, 0x00, 0x04],
    }
}
