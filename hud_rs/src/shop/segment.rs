//! Pure-Rust (zero OpenCV) shop dialog detector and 1..7 row segmenter.
//!
//! Anchors on the unique **red-and-white awning** (`markýza`) above the wooden
//! header plaque so detection works:
//! - At ANY screen position (top-left, bottom-right, fullscreen, portrait)
//! - Even when the HUD overlay sits beside or near the shop dialog
//! - With **1 to 7 visible rows** (fixes Issue #17) by deriving standard row
//!   height from `list_box.width * 0.0984` rather than `list_box.height`.

use crate::capture::Rect;
use crate::shop::image::RgbImage;

/// Fixed icon frame inside a shop row (fractions of row width/height).
///
/// Measured from the game's fit-box: sprites are drawn centred at
/// `cx ≈ 0.123 * rw, cy ≈ 0.50 * rh`, never wider than `0.226 * rw` and no
/// taller than `~0.85 * rh`. The left/right limits leave a tiny safety inset
/// from the card border and the slanted name-tab edge (the old right limit
/// `0.222` clipped long fish like pipefish). Keeping the frame fixed means
/// every fish is measured with the same distortion (none), so silhouette
/// thickness and length stay comparable between references and shop queries.
pub const ICON_FRAME_LEFT: f32 = 0.010;
pub const ICON_FRAME_RIGHT: f32 = 0.236;
pub const ICON_FRAME_TOP: f32 = 0.075;
pub const ICON_FRAME_BOTTOM: f32 = 0.925;

/// Fixed fish-name frame inside a shop row (fractions of row width / pitch).
///
/// Measured from in-game shop screenshots: yellow fish names start at
/// `x ≈ 0.250 * rw` (dark outline at `0.248 * rw`), reach up to `~0.588 * rw`
/// right before the quantity widget border (`0.590 * rw`), and sit cleanly
/// above the rarity stars (`y >= 0.57 * row_pitch`) including tall Czech
/// diacritics (`Ú` at `y ≈ 0.10 * row_pitch`) and descenders (`y ≈ 0.47`).
pub const NAME_FRAME_LEFT: f32 = 0.244;
pub const NAME_FRAME_RIGHT: f32 = 0.588;
pub const NAME_FRAME_TOP: f32 = 0.040;
pub const NAME_FRAME_BOTTOM: f32 = 0.530;

/// Detected outer shop frame, inner cream fish list box, and segmented rows.
#[derive(Debug, Clone)]
pub struct ShopGeometry {
    pub frame: Rect,
    pub list_box: Rect,
    pub title_box: Rect,
    pub rows: Vec<DetectedRow>,
}

/// One visible shop row with precomputed sub-rectangles in **full-frame** coordinates.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct DetectedRow {
    /// Full row rectangle inside the input image.
    pub rect: Rect,
    /// Fixed fish icon frame (`x = 0.010..0.236 * rw`, `y = 0.075..0.925 * row_pitch`).
    pub icon_rect: Rect,
    /// Yellow fish-name text rectangle (`x = 0.244..0.588 * rw`, `y = 0.040..0.530 * row_pitch`).
    pub name_rect: Rect,
    /// Row index (0-based from top).
    pub index: usize,
}

impl DetectedRow {
    pub fn from_row_rect(rect: Rect, index: usize) -> Self {
        Self::from_row_rect_with_pitch(rect, index, rect.height as f32)
    }

    /// Build a row whose icon/name frames are measured against a fixed row pitch
    /// (`std_row_h` from list width) instead of the variable detected slice height.
    ///
    /// Detected row slices differ by position: a single filtered row is ~60 px,
    /// interior rows ~63 px and the trailing row ~68 px. Using the constant pitch
    /// for both frames makes crops pixel-identical for any row of the same shop
    /// size, independent of fish order or how many rows are visible.
    pub fn from_row_rect_with_pitch(rect: Rect, index: usize, row_pitch: f32) -> Self {
        let rx = rect.x;
        let ry = rect.y;
        let rw = rect.width as f32;
        let frame_h = row_pitch.max(1.0);

        let icon_rect = Rect {
            x: rx + (rw * ICON_FRAME_LEFT).round() as i32,
            y: ry + (frame_h * ICON_FRAME_TOP).round() as i32,
            width: (rw * (ICON_FRAME_RIGHT - ICON_FRAME_LEFT)).round().max(4.0) as i32,
            height: (frame_h * (ICON_FRAME_BOTTOM - ICON_FRAME_TOP)).round().max(4.0) as i32,
        };
        let name_rect = Rect {
            x: rx + (rw * NAME_FRAME_LEFT).round() as i32,
            y: ry + (frame_h * NAME_FRAME_TOP).round() as i32,
            width: (rw * (NAME_FRAME_RIGHT - NAME_FRAME_LEFT)).round().max(8.0) as i32,
            height: (frame_h * (NAME_FRAME_BOTTOM - NAME_FRAME_TOP)).round().max(6.0) as i32,
        };
        Self {
            rect,
            icon_rect,
            name_rect,
            index,
        }
    }
}

#[inline]
fn is_true_red(r: i16, g: i16, b: i16) -> bool {
    r > 155 && g < 78 && b < 68 && (r - g) > 90
}

#[inline]
fn is_awning_white(r: i16, g: i16, b: i16) -> bool {
    r > 190 && g > 175 && b > 160 && (r - b) < 48
}

#[inline]
fn is_wood(r: i16, g: i16, b: i16) -> bool {
    r > 95 && g > 35 && g < 170 && b < 72 && (r - g) > 18 && (g - b) > 12
}

#[inline]
fn is_dark_brown(r: i16, g: i16, b: i16) -> bool {
    r > 40 && r < 155 && g > 15 && g < 95 && b < 48 && (r - g) > 20
}

#[inline]
fn is_card(r: i16, g: i16, b: i16) -> bool {
    r > 212 && g > 198 && b > 148 && (r - b) >= 8
}

#[inline]
fn is_divider_px(r: i16, g: i16, b: i16) -> bool {
    r < 215 && g < 185 && b < 155 && (r - b) >= 25 && (r - g) >= 15
}

#[inline]
fn is_blue_button(r: i16, g: i16, b: i16) -> bool {
    b > 165 && g > 120 && r < 120 && (b - r) > 55
}

#[inline]
fn px_i16(img: &RgbImage, x: u32, y: u32) -> (i16, i16, i16) {
    let i = (y as usize * img.width as usize + x as usize) * 3;
    (
        img.data[i] as i16,
        img.data[i + 1] as i16,
        img.data[i + 2] as i16,
    )
}

#[derive(Debug, Clone, Copy)]
struct AwningSpan {
    y: u32,
    x0: u32,
    x1: u32, // inclusive
    score: u32,
}

/// Find the horizontal span of the red-and-white striped awning across the top of the shop.
///
/// The awning has alternating red (`RGB≈(193,45,36)`) and off-white (`RGB≈(220,204,189)`)
/// stripes flanking the center wooden `DNES CENY` plaque (`RGB≈(173,79,0)`).
fn find_awning(img: &RgbImage) -> Option<AwningSpan> {
    let w = img.width;
    let h = img.height;
    let min_awning_w = (w as f32 * 0.16).max(160.0) as u32;
    let max_awning_w = (w as f32 * 0.96) as u32;

    // Scan rows (step 2 for speed, then refine vertically).
    let mut best: Option<AwningSpan> = None;
    let mut y = 0u32;
    while y < h {
        let mut red_count = 0u32;
        let mut min_r = w;
        let mut max_r = 0u32;
        let mut first_red = false;

        let mut x = 0u32;
        while x < w {
            let (r, g, b) = px_i16(img, x, y);
            if is_true_red(r, g, b) {
                red_count += 1;
                if !first_red {
                    min_r = x;
                    first_red = true;
                }
                max_r = x;
            }
            x += 2;
        }

        if red_count >= 25 && max_r > min_r {
            // Refine the awning cluster on this row: count red<->white transitions
            // while allowing the central wooden plaque gap (up to 45% of span).
            let mut seg_start = None;
            let mut seg_end = 0u32;
            let mut cur_red = 0u32;
            let mut cur_white = 0u32;
            let mut cur_wood = 0u32;
            let mut transitions = 0u32;
            let mut prev_kind = 0u8; // 0=other, 1=red, 2=white
            let mut last_rw = 0u32;
            let max_gap = (w / 4).max(160);

            let check_cluster = |best: &mut Option<AwningSpan>,
                                 s: u32,
                                 e: u32,
                                 rc: u32,
                                 wc: u32,
                                 wdc: u32,
                                 tr: u32| {
                let span = e.saturating_sub(s) + 1;
                if span >= min_awning_w
                    && span <= max_awning_w
                    && rc >= 40
                    && wc >= 40
                    && tr >= 8
                    && wdc >= 20
                {
                    let score = rc + tr * 12;
                    if best.is_none_or(|b| score > b.score) {
                        *best = Some(AwningSpan {
                            y,
                            x0: s,
                            x1: e,
                            score,
                        });
                    }
                }
            };

            for x in min_r..=max_r.min(w - 1) {
                let (r, g, b) = px_i16(img, x, y);
                let red = is_true_red(r, g, b);
                let wht = !red && is_awning_white(r, g, b);
                let wd = !red && !wht && is_wood(r, g, b);

                if red || wht {
                    if let Some(s) = seg_start {
                        if x - last_rw > max_gap {
                            check_cluster(
                                &mut best,
                                s,
                                seg_end,
                                cur_red,
                                cur_white,
                                cur_wood,
                                transitions,
                            );
                            seg_start = Some(x);
                            cur_red = 0;
                            cur_white = 0;
                            cur_wood = 0;
                            transitions = 0;
                            prev_kind = 0;
                        }
                    } else {
                        seg_start = Some(x);
                    }
                    let kind = if red { 1 } else { 2 };
                    if prev_kind != 0 && prev_kind != kind {
                        transitions += 1;
                    }
                    prev_kind = kind;
                    if red {
                        cur_red += 1;
                    } else {
                        cur_white += 1;
                    }
                    last_rw = x;
                    seg_end = x;
                } else if wd && seg_start.is_some() {
                    cur_wood += 1;
                }
            }
            if let Some(s) = seg_start {
                check_cluster(
                    &mut best,
                    s,
                    seg_end,
                    cur_red,
                    cur_white,
                    cur_wood,
                    transitions,
                );
            }
        }
        y += 2;
    }

    // Also trim any stray far red/white pixel on the selected row by verifying a true
    // left/right edge of the awning using vertical red density over a small band.
    let mut awning = best?;
    let band_y0 = awning.y.saturating_sub(4);
    let band_y1 = (awning.y + 4).min(h - 1);
    let band_h = band_y1 - band_y0 + 1;
    let mut first_col = None;
    let mut last_col = 0u32;
    for x in awning.x0..=awning.x1 {
        let mut rw = 0u32;
        for yy in band_y0..=band_y1 {
            let (r, g, b) = px_i16(img, x, yy);
            if is_true_red(r, g, b) || is_awning_white(r, g, b) {
                rw += 1;
            }
        }
        if rw * 2 >= band_h {
            if first_col.is_none() {
                first_col = Some(x);
            }
            last_col = x;
        }
    }
    if let Some(fc) = first_col {
        if last_col > fc {
            awning.x0 = fc;
            awning.x1 = last_col;
        }
    }
    Some(awning)
}

/// Detect the Fishmarket sell dialog and segment 1..7 visible rows (pure Rust, zero OpenCV).
pub fn detect_shop_geometry(img: &RgbImage) -> Option<ShopGeometry> {
    let w = img.width;
    let h = img.height;
    if w < 300 || h < 200 {
        return None;
    }

    let awning = find_awning(img)?;
    let aw = (awning.x1 - awning.x0 + 1) as f32;

    // Approximate top of the inner list box right below the awning/header plaque.
    // Measured across all screenshots: list_y0 is ~0.075..0.145 * awning_width below awning.y.
    let top_scan_y0 = (awning.y as f32 + aw * 0.045).round().max(0.0) as u32;
    let top_scan_y1 = (awning.y as f32 + aw * 0.165).round().min((h - 1) as f32) as u32;
    let hx0 = (awning.x0 as f32 + aw * 0.20).round() as u32;
    let hx1 = (awning.x0 as f32 + aw * 0.80).round().min(w as f32) as u32;
    if hx1 <= hx0 + 20 || top_scan_y1 <= top_scan_y0 {
        return None;
    }

    // Look for the dark-brown horizontal inner top border separating header from list_box.
    let mut top_border_y = None;
    let hx_span = (hx1 - hx0) as f32;
    for y in top_scan_y0..=top_scan_y1 {
        let mut hits = 0u32;
        for x in hx0..hx1 {
            let (r, g, b) = px_i16(img, x, y);
            if is_dark_brown(r, g, b) {
                hits += 1;
            }
        }
        if hits as f32 / hx_span > 0.62 {
            // Take the bottommost row of the top border line (inner edge).
            top_border_y = Some(y);
        }
    }
    let list_y0 = top_border_y.map_or((awning.y as f32 + aw * 0.105).round() as u32, |y| {
        (y + 1).min(h - 1)
    });

    // Estimate the vertical span to scan for left/right dark-brown inner borders.
    // Allow as little as ~1 row (0.098 * aw) so partial/short shops work cleanly!
    let approx_lw = aw * 0.94;
    let std_row_h_est = approx_lw * 0.0984;
    let v_y0 = list_y0 + (std_row_h_est * 0.15).round() as u32;
    let v_y1 = (list_y0 + (std_row_h_est * 1.15).round() as u32).min(h);
    if v_y1 <= v_y0 + 8 {
        return None;
    }

    // Find inner left dark-brown border near awning.x0.
    let l_scan_x0 = awning.x0.saturating_sub((aw * 0.08).round() as u32);
    let l_scan_x1 = (awning.x0 + (aw * 0.14).round() as u32).min(w);
    let v_len = (v_y1 - v_y0) as f32;
    let mut left_border_x = None;
    for x in l_scan_x0..l_scan_x1 {
        let mut hits = 0u32;
        for y in v_y0..v_y1 {
            let (r, g, b) = px_i16(img, x, y);
            if is_dark_brown(r, g, b) {
                hits += 1;
            }
        }
        if hits as f32 / v_len > 0.58 {
            left_border_x = Some(x);
        }
    }
    let list_x0 = left_border_x.map_or(awning.x0, |x| (x + 1).min(w - 1));

    // Find inner right dark-brown border near awning.x1.
    let r_scan_x0 = awning.x1.saturating_sub((aw * 0.14).round() as u32);
    let r_scan_x1 = (awning.x1 + (aw * 0.10).round() as u32).min(w);
    let mut right_border_x = None;
    for x in r_scan_x0..r_scan_x1 {
        let mut hits = 0u32;
        for y in v_y0..v_y1 {
            let (r, g, b) = px_i16(img, x, y);
            if is_dark_brown(r, g, b) {
                hits += 1;
            }
        }
        if hits as f32 / v_len > 0.58 {
            right_border_x = Some(x);
            break;
        }
    }
    let list_x1 = right_border_x.unwrap_or(awning.x1.min(w));
    if list_x1 <= list_x0 + 120 {
        return None;
    }
    let lw = list_x1 - list_x0;
    if (lw as f32) < (w.min(h) as f32 * 0.22) {
        return None;
    }

    // Standard row height derived strictly from list_box WIDTH (fixes Issue #17!).
    let std_row_h = lw as f32 * 0.0984;

    // Scan downward from `list_y0` up to max 7.3 rows to find the actual bottom of the
    // active card list. When fewer than 7 rows are present, the area below the last card
    // is solid dark-brown wooden planks (`RGB≈(116,54,0)`, cream ≈ 0%, wood > 90%).
    let min_list_h = (lw as f32 * 0.08).round() as u32;
    let max_list_y1 = (list_y0 + (lw as f32 * 0.72).round() as u32).min(h);
    let bhx0 = list_x0 + (lw as f32 * 0.12).round() as u32;
    let bhx1 = list_x0 + (lw as f32 * 0.88).round() as u32;
    let bh_span = (bhx1 - bhx0).max(1) as f32;

    let mut list_y1 = max_list_y1;
    let mut consecutive_non_card = 0u32;
    let mut last_card_y = list_y0;
    for y in list_y0..max_list_y1 {
        let mut cream = 0u32;
        let mut wood = 0u32;
        let mut dark = 0u32;
        for x in bhx0..bhx1 {
            let (r, g, b) = px_i16(img, x, y);
            if is_card(r, g, b) {
                cream += 1;
            }
            if is_wood(r, g, b) || is_dark_brown(r, g, b) {
                wood += 1;
            }
            if r < 24 && g < 24 && b < 24 {
                dark += 1;
            }
        }
        let cr = cream as f32 / bh_span;
        let wr = wood as f32 / bh_span;
        let dr = dark as f32 / bh_span;
        if cr >= 0.14 {
            last_card_y = y + 1;
            consecutive_non_card = 0;
        } else if wr >= 0.65 || dr >= 0.85 {
            consecutive_non_card += 1;
            // After a divider (4-6 px), a full plank/black region means no more rows below.
            if consecutive_non_card >= (std_row_h * 0.35).round().max(12.0) as u32
                && last_card_y >= list_y0 + (std_row_h * 0.65).round() as u32
            {
                list_y1 = last_card_y;
                break;
            }
        } else {
            consecutive_non_card = 0;
        }
    }
    if last_card_y >= list_y0 + min_list_h && list_y1 == max_list_y1 {
        list_y1 = last_card_y;
    }

    let lh = list_y1.saturating_sub(list_y0);
    if lh < min_list_h {
        return None;
    }

    // Refine outer wooden frame bounds around list_box and awning.
    let ol_x0 = list_x0.saturating_sub((lw as f32 * 0.14).round().max(12.0) as u32);
    let mut fx0 = ol_x0;
    let mut found_ol = false;
    for x in ol_x0..list_x0 {
        let mut hits = 0u32;
        for y in v_y0..v_y1 {
            let (r, g, b) = px_i16(img, x, y);
            if is_wood(r, g, b) || is_dark_brown(r, g, b) {
                hits += 1;
            }
        }
        if hits as f32 / v_len > 0.45 {
            fx0 = x;
            found_ol = true;
            break;
        }
    }
    if !found_ol {
        fx0 = awning.x0.saturating_sub((aw * 0.04).round() as u32);
    }

    let or_x1 = (list_x1 + (lw as f32 * 0.16).round().max(16.0) as u32).min(w);
    let mut fx1 = awning.x1.min(w);
    let mut found_or = false;
    let mut x = or_x1;
    while x > list_x1 {
        let xx = x - 1;
        let mut hits = 0u32;
        for y in v_y0..v_y1 {
            let (r, g, b) = px_i16(img, xx, y);
            if is_wood(r, g, b) || is_dark_brown(r, g, b) {
                hits += 1;
            }
        }
        if hits as f32 / v_len > 0.45 {
            fx1 = x;
            found_or = true;
            break;
        }
        x -= 1;
    }
    if !found_or {
        fx1 = (awning.x1 + (aw * 0.04).round() as u32).min(w);
    }

    let fy0 = awning.y.saturating_sub((aw * 0.055).round() as u32);
    // Keep outer shop frame bottom static (full 7-row dialog height) even when
    // fewer than 7 fish rows are currently visible inside the list box.
    let full_list_bottom = (list_y0 + (std_row_h * 7.0).round() as u32).max(list_y1);
    let fy1 = (full_list_bottom + (lw as f32 * 0.075).round() as u32).min(h);

    let list_box = Rect {
        x: list_x0 as i32,
        y: list_y0 as i32,
        width: lw as i32,
        height: lh as i32,
    };
    let frame = Rect {
        x: fx0 as i32,
        y: fy0 as i32,
        width: fx1.saturating_sub(fx0) as i32,
        height: fy1.saturating_sub(fy0) as i32,
    };
    let title_box = Rect {
        x: fx0 as i32,
        y: fy0 as i32,
        width: frame.width,
        height: list_y0.saturating_sub(fy0).max(1) as i32,
    };

    let rows = segment_shop_rows(img, list_box, std_row_h);
    if rows.is_empty() {
        return None;
    }

    Some(ShopGeometry {
        frame,
        list_box,
        title_box,
        rows,
    })
}

/// Find horizontal dark-brown row divider centers inside `list_box`.
fn find_divider_centers(img: &RgbImage, list_box: Rect, std_row_h: f32) -> Vec<u32> {
    let lx0 = list_box.x.max(0) as u32;
    let ly0 = list_box.y.max(0) as u32;
    let lw = list_box.width.max(0) as u32;
    let lh = list_box.height.max(0) as u32;
    let x0 = lx0 + (lw as f32 * 0.24).round().max(2.0) as u32;
    let x1 = lx0 + (lw as f32 * 0.88).round().min(lw as f32) as u32;
    if x1 <= x0 + 10 || lh < 20 {
        return Vec::new();
    }
    let span = (x1 - x0) as f32;
    let edge_margin = (std_row_h * 0.22).round().max(4.0) as u32;
    let max_thickness = (std_row_h * 0.35).round().max(8.0) as u32;

    let mut centers = Vec::new();
    let mut run_start: Option<u32> = None;
    let mut run_end = 0u32;

    for dy in 0..lh {
        let y = ly0 + dy;
        let mut hits = 0u32;
        for x in x0..x1 {
            let (r, g, b) = px_i16(img, x, y);
            if is_divider_px(r, g, b) {
                hits += 1;
            }
        }
        let is_div = (hits as f32 / span) > 0.72;
        if is_div {
            if let Some(s) = run_start {
                if dy <= run_end + 2 {
                    run_end = dy;
                } else {
                    if run_end - s <= max_thickness {
                        let c = (s + run_end) / 2;
                        if c >= edge_margin && c + edge_margin < lh {
                            centers.push(c);
                        }
                    }
                    run_start = Some(dy);
                    run_end = dy;
                }
            } else {
                run_start = Some(dy);
                run_end = dy;
            }
        }
    }
    if let Some(s) = run_start {
        if run_end - s <= max_thickness {
            let c = (s + run_end) / 2;
            if c >= edge_margin && c + edge_margin < lh {
                centers.push(c);
            }
        }
    }
    centers
}

/// Check if a candidate row slice contains a valid blue `PRODAT`/Sell button (`x > 0.82 * lw`).
fn has_blue_sell_button(img: &RgbImage, row_rect: Rect, std_row_h: f32) -> bool {
    let x0 = (row_rect.x + (row_rect.width as f32 * 0.82).round() as i32).max(0) as u32;
    let x1 = (row_rect.right()).min(img.width as i64).max(x0 as i64) as u32;
    let y0 = row_rect.y.max(0) as u32;
    let y1 = row_rect.bottom().min(img.height as i64).max(y0 as i64) as u32;
    let mut blue_px = 0u32;
    for y in y0..y1 {
        for x in x0..x1 {
            let (r, g, b) = px_i16(img, x, y);
            if is_blue_button(r, g, b) {
                blue_px += 1;
            }
        }
    }
    let min_blue = ((row_rect.width as f32 * std_row_h * 0.008).round() as u32).max(12);
    blue_px >= min_blue
}

/// Segment 1..7 visible fish rows inside `list_box` using width-derived `std_row_h`.
pub fn segment_shop_rows(img: &RgbImage, list_box: Rect, std_row_h: f32) -> Vec<DetectedRow> {
    let lw = list_box.width.max(0) as u32;
    let lh = list_box.height.max(0) as u32;
    if lh < (std_row_h * 0.55) as u32 || lw < 120 {
        return Vec::new();
    }

    let dividers = find_divider_centers(img, list_box, std_row_h);

    // Refine row height slightly when 2+ consecutive dividers are present.
    let mut gaps: Vec<u32> = dividers
        .windows(2)
        .map(|w| w[1] - w[0])
        .filter(|&g| (g as f32) >= std_row_h * 0.78 && (g as f32) <= std_row_h * 1.25)
        .collect();
    let row_h = if !gaps.is_empty() {
        gaps.sort_unstable();
        gaps[gaps.len() / 2] as f32
    } else {
        std_row_h
    };

    let mut boundaries = Vec::with_capacity(dividers.len() + 2);
    boundaries.push(0u32);
    boundaries.extend(dividers);
    boundaries.push(lh);

    let min_visible_h = (row_h * 0.60).round() as u32;
    let mut rows = Vec::new();

    for pair in boundaries.windows(2) {
        let y0 = pair[0];
        let y1 = pair[1];
        let slice_h = y1.saturating_sub(y0);
        if slice_h < min_visible_h {
            continue;
        }

        // Clamp oversized trailing slice to standard row height for button/content checking
        // when there are fewer than 7 rows and no divider after the last real row.
        let check_h = if (slice_h as f32) > row_h * 1.40 {
            row_h.round() as u32
        } else {
            slice_h
        };
        let row_rect = Rect {
            x: list_box.x,
            y: list_box.y + y0 as i32,
            width: lw as i32,
            height: check_h as i32,
        };

        // Measure cream (empty trailing space), wood planks (filtered <7 rows),
        // and black/dark (masked overlay) ratios.
        let rx0 = row_rect.x.max(0) as u32;
        let rx1 = (row_rect.right()).min(img.width as i64).max(rx0 as i64) as u32;
        let ry0 = row_rect.y.max(0) as u32;
        let ry1 = (row_rect.bottom()).min(img.height as i64).max(ry0 as i64) as u32;
        let total = ((rx1 - rx0) * (ry1 - ry0)).max(1) as f32;
        let mut cream_px = 0u32;
        let mut wood_px = 0u32;
        let mut dark_px = 0u32;
        for y in ry0..ry1 {
            for x in rx0..rx1 {
                let (r, g, b) = px_i16(img, x, y);
                if is_card(r, g, b) {
                    cream_px += 1;
                }
                if is_wood(r, g, b) || is_dark_brown(r, g, b) {
                    wood_px += 1;
                }
                if r < 24 && g < 24 && b < 24 {
                    dark_px += 1;
                }
            }
        }
        // Skip empty trailing cream area, wooden planks below the last row, or blacked-out mask.
        if (cream_px as f32 / total) > 0.94
            || (cream_px as f32 / total) < 0.14
            || (wood_px as f32 / total) > 0.55
            || (dark_px as f32 / total) > 0.85
        {
            continue;
        }
        // Validate presence of blue sell button on non-standard slices (or when ambiguous).
        let has_btn = has_blue_sell_button(img, row_rect, row_h);
        if !has_btn && ((slice_h as f32) > row_h * 1.40 || (cream_px as f32 / total) > 0.80) {
            continue;
        }

        // Also skip rows where the icon+name region is essentially flat/empty/masked.
        if !has_btn {
            let mut non_bg_name = 0u32;
            let nr = DetectedRow::from_row_rect(row_rect, 0).name_rect;
            let nx0 = nr.x.max(0) as u32;
            let nx1 = (nr.right()).min(img.width as i64).max(nx0 as i64) as u32;
            let ny0 = nr.y.max(0) as u32;
            let ny1 = (nr.bottom()).min(img.height as i64).max(ny0 as i64) as u32;
            for y in ny0..ny1 {
                for x in nx0..nx1 {
                    let (r, g, b) = px_i16(img, x, y);
                    if r > 200 && g > 165 && b < 60 {
                        non_bg_name += 1;
                    }
                }
            }
            if non_bg_name < 15 {
                continue;
            }
        }

        rows.push(DetectedRow::from_row_rect_with_pitch(
            row_rect,
            rows.len(),
            std_row_h,
        ));
        if rows.len() >= 7 {
            break;
        }
    }

    rows
}
