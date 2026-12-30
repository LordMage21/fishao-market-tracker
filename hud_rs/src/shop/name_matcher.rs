//! Pure-Rust fish-name recognizer for descriptor-less HUD mode.
//!
//! Matches the yellow, dark-outlined fish names rendered in FISHAO shop rows
//! against the closed catalog vocabulary (`name_cs` and `name_en` from
//! `fishao.sqlite3`) without any external OCR binary or neural model:
//!
//! 1. **Embedded SIL OFL font (`Carlito-Bold.ttf`)** is rasterized once with
//!    `fontdue` into baseline-aligned, bit-packed `u32` column bitmaps (`H = 20`:
//!    4 rows accents, 12 rows cap-to-baseline body, 4 rows descenders) plus a
//!    1-px cross-dilated `soft_cols` mask.
//! 2. **Deduplicated word table** (~1 370 unique words for 615 CS+EN fish) lets
//!    every query word be scored once per unique dictionary word using pure
//!    register bitwise `AND` + `POPCNT` (~50 ns/word, zero allocations in the
//!    inner loop), followed by O(1) lookups across all 1 230 fish names.
//! 3. **Occlusion awareness (`occluded_from_x`)**: in Linux Monitor capture with
//!    `InlinePills`, long names can extend under the overlay pill (`x >= 0.501`).
//!    The extractor crops strictly before the pill and switches the last word to
//!    prefix-aware matching when the text touches the clipped right boundary.
//! 4. **Whole-line fallback**: if word segmentation differs (e.g. a hyphenated
//!    name or ultra-condensed space), the full baseline-aligned line bitmap is
//!    scored directly against pre-rendered full-line templates.

use std::collections::HashMap;

use fontdue::{Font, FontSettings};

use crate::capture::Rect;
use crate::shop::image::RgbImage;

/// Official unmodified Google Crosextra Carlito Bold (SIL OFL 1.1).
const EMBEDDED_FONT_BYTES: &[u8] = include_bytes!("../../assets/Carlito-Bold.ttf");

/// Rasterization pixel size for reference word templates.
const RENDER_PX: f32 = 24.0;
/// Normalized vertical grid height (fits inside a single `u32` bitmask per column).
const NORM_H: usize = 20;
/// Rows reserved above cap-top for Czech diacritics (`Ú`, `Š`, `Č`, `Ř`, `Ž`, `á`...).
const BODY_TOP: usize = 4;
/// Rows spanning cap-top to baseline (inclusive of body band).
const BODY_H: usize = 12;
/// Bitmask covering the active `NORM_H` vertical bits (`0..20`).
const NORM_MASK: u32 = (1u32 << NORM_H) - 1;

/// Minimum similarity score required to accept a name match (rejects noise/empty rows).
const MIN_MATCH_SCORE: f32 = 0.58;
/// Below this word-by-word score, also evaluate whole-line fallback templates.
const WHOLE_LINE_FALLBACK_THRESHOLD: f32 = 0.74;
/// Minimum zero-shift score required before checking ±1 column shifts.
const SHIFT_REFINE_THRESHOLD: f32 = 0.55;

/// Ranked fish match produced by [`NameMatcher`].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct NameMatch {
    pub fish_id: u16,
    pub score: f32,
    pub confidence: f32,
}

/// Baseline-aligned bit-packed `u32` column bitmap (`height == NORM_H`).
#[derive(Debug, Clone)]
struct WordBitmap {
    width: usize,
    cols: Vec<u32>,
    soft_cols: Vec<u32>,
    ones: u32,
}

impl WordBitmap {
    fn from_columns(cols: Vec<u32>) -> Self {
        let width = cols.len();
        let mut soft_cols = vec![0u32; width];
        let mut ones = 0u32;
        for x in 0..width {
            let c = cols[x] & NORM_MASK;
            ones += c.count_ones();
            let up = (c >> 1) & NORM_MASK;
            let dn = (c << 1) & NORM_MASK;
            let left = if x > 0 { cols[x - 1] & NORM_MASK } else { 0 };
            let right = if x + 1 < width {
                cols[x + 1] & NORM_MASK
            } else {
                0
            };
            soft_cols[x] = (c | up | dn | left | right) & NORM_MASK;
        }
        Self {
            width,
            cols,
            soft_cols,
            ones,
        }
    }

    fn is_empty(&self) -> bool {
        self.width == 0 || self.ones == 0
    }
}

/// One catalog fish name variant (`name_cs` or `name_en`) indexed for fast lookup.
#[derive(Debug, Clone)]
struct NameEntry {
    fish_id: u16,
    word_ids: Vec<usize>,
    full_line: WordBitmap,
}

/// Pure-Rust, closed-vocabulary fish name recognizer backed by `fontdue`.
pub struct NameMatcher {
    words: Vec<WordBitmap>,
    entries: Vec<NameEntry>,
    /// Unique `word_id`s that actually appear at each word position `pos` (`0, 1, 2, ...`).
    words_at_pos: Vec<Vec<usize>>,
    /// Unique `word_id`s that appear at `(word_count, pos)` for exact non-truncated lookups.
    words_by_len_pos: HashMap<(usize, usize), Vec<usize>>,
    fish_count: usize,
    fingerprint: u64,
}

/// Bilinearly resample a vertical window `[vy0..=vy1]` of an 8-bit grayscale mask
/// (`src_w × src_h`) covering horizontal range `[x0..=x1]` onto a `target_w × NORM_H`
/// bit-packed [`WordBitmap`].
#[allow(clippy::too_many_arguments)]
fn resample_band_to_bitmap(
    mask: &[u8],
    src_w: usize,
    src_h: usize,
    x0: usize,
    x1: usize,
    vy0: i32,
    vy1: i32,
    target_w: usize,
    threshold: u8,
) -> WordBitmap {
    let sub_w = x1.saturating_sub(x0) + 1;
    let sub_h = (vy1 - vy0 + 1).max(1) as usize;
    let dst_w = target_w.max(3);
    let mut cols = vec![0u32; dst_w];

    let sample = |sx: i32, sy: i32| -> f32 {
        let gx = x0 as i32 + sx;
        let gy = vy0 + sy;
        if gx < 0 || gy < 0 || gx >= src_w as i32 || gy >= src_h as i32 {
            return 0.0;
        }
        mask[gy as usize * src_w + gx as usize] as f32
    };

    let x_scale = sub_w as f32 / dst_w as f32;
    let y_scale = sub_h as f32 / NORM_H as f32;
    let thresh_f = threshold as f32;

    for (dx, col_out) in cols.iter_mut().enumerate() {
        let src_x = (dx as f32 + 0.5) * x_scale - 0.5;
        let ix0 = src_x.floor() as i32;
        let fx = (src_x - ix0 as f32).clamp(0.0, 1.0);
        let ix1 = ix0 + 1;

        let mut bits = 0u32;
        for dy in 0..NORM_H {
            let src_y = (dy as f32 + 0.5) * y_scale - 0.5;
            let iy0 = src_y.floor() as i32;
            let fy = (src_y - iy0 as f32).clamp(0.0, 1.0);
            let iy1 = iy0 + 1;

            let v00 = sample(ix0, iy0);
            let v10 = sample(ix1, iy0);
            let v01 = sample(ix0, iy1);
            let v11 = sample(ix1, iy1);
            let top = v00 * (1.0 - fx) + v10 * fx;
            let bot = v01 * (1.0 - fx) + v11 * fx;
            let val = top * (1.0 - fy) + bot * fy;
            if val >= thresh_f {
                bits |= 1u32 << dy;
            }
        }
        *col_out = bits;
    }

    WordBitmap::from_columns(cols)
}

/// Cached glyph bitmap rasterized once from the embedded font.
struct CachedGlyph {
    metrics: fontdue::Metrics,
    bitmap: Vec<u8>,
}

/// Helper for rasterizing words and full names from the embedded font on a shared baseline.
struct FontRasterizer {
    font: Font,
    glyphs: HashMap<char, CachedGlyph>,
    scratch: Vec<u8>,
    f_cap_top: i32,
    f_base: i32,
    f_cap_h: f32,
}

impl FontRasterizer {
    fn new() -> Result<Self, String> {
        let font = Font::from_bytes(EMBEDDED_FONT_BYTES, FontSettings::default())
            .map_err(|e| format!("failed to parse embedded Carlito-Bold font: {e}"))?;
        let mut rast = Self {
            font,
            glyphs: HashMap::with_capacity(96),
            scratch: Vec::with_capacity(512 * 64),
            f_cap_top: 0,
            f_base: 0,
            f_cap_h: 12.0,
        };
        // Calibrate true cap-top and baseline from 'H' at RENDER_PX.
        let (h_metrics, h_bmp) = rast.font.rasterize('H', RENDER_PX);
        let baseline_y = 40i32;
        let top_y = baseline_y - h_metrics.ymin - h_metrics.height as i32;
        let mut min_y = i32::MAX;
        let mut max_y = i32::MIN;
        for gy in 0..h_metrics.height {
            for gx in 0..h_metrics.width {
                if h_bmp[gy * h_metrics.width + gx] >= 96 {
                    let py = top_y + gy as i32;
                    min_y = min_y.min(py);
                    max_y = max_y.max(py);
                }
            }
        }
        if min_y <= max_y {
            rast.f_cap_top = min_y;
            rast.f_base = max_y;
            rast.f_cap_h = (max_y - min_y + 1).max(6) as f32;
        } else {
            rast.f_cap_top = baseline_y - 16;
            rast.f_base = baseline_y;
            rast.f_cap_h = 17.0;
        }
        Ok(rast)
    }

    fn glyph(&mut self, ch: char) -> &CachedGlyph {
        let font = &self.font;
        self.glyphs.entry(ch).or_insert_with(|| {
            let (metrics, bitmap) = font.rasterize(ch, RENDER_PX);
            CachedGlyph { metrics, bitmap }
        })
    }

    fn render_normalized(&mut self, text: &str) -> WordBitmap {
        let baseline_y = 40i32;
        let canvas_h = 64usize;

        // First pass: measure width and ensure glyphs are cached.
        let mut pen_x = 4.0f32;
        let mut prev: Option<char> = None;
        for ch in text.chars() {
            if let Some(p) = prev {
                if let Some(k) = self.font.horizontal_kern(p, ch, RENDER_PX) {
                    pen_x += k;
                }
            }
            let adv = self.glyph(ch).metrics.advance_width;
            pen_x += adv;
            prev = Some(ch);
        }
        let canvas_w = (pen_x.ceil() as usize + 12).max(16);
        let needed = canvas_w * canvas_h;
        self.scratch.clear();
        self.scratch.resize(needed, 0);

        // Second pass: blit cached glyphs onto the shared baseline.
        let mut cursor_x = 4.0f32;
        let mut prev_ch: Option<char> = None;
        let mut min_x = usize::MAX;
        let mut max_x = 0usize;
        for ch in text.chars() {
            if let Some(p) = prev_ch {
                if let Some(k) = self.font.horizontal_kern(p, ch, RENDER_PX) {
                    cursor_x += k;
                }
            }
            let g = self.glyphs.get(&ch).expect("glyph cached in pass 1");
            let gx0 = cursor_x.round() as i32 + g.metrics.xmin;
            let gy0 = baseline_y - g.metrics.ymin - g.metrics.height as i32;
            let gw = g.metrics.width;
            let gh = g.metrics.height;
            for ry in 0..gh {
                let dy = gy0 + ry as i32;
                if dy < 0 || dy >= canvas_h as i32 {
                    continue;
                }
                for rx in 0..gw {
                    let dx = gx0 + rx as i32;
                    if dx < 0 || dx >= canvas_w as i32 {
                        continue;
                    }
                    let cov = g.bitmap[ry * gw + rx];
                    if cov > 0 {
                        let idx = dy as usize * canvas_w + dx as usize;
                        if cov > self.scratch[idx] {
                            self.scratch[idx] = cov;
                        }
                        if cov >= 96 {
                            min_x = min_x.min(dx as usize);
                            max_x = max_x.max(dx as usize);
                        }
                    }
                }
            }
            cursor_x += g.metrics.advance_width;
            prev_ch = Some(ch);
        }

        if min_x > max_x {
            return WordBitmap::from_columns(Vec::new());
        }

        let vy0 =
            self.f_cap_top - (self.f_cap_h * (BODY_TOP as f32 / BODY_H as f32)).round() as i32;
        let vy1 = self.f_base
            + (self.f_cap_h * ((NORM_H - BODY_TOP - BODY_H) as f32 / BODY_H as f32)).round() as i32;
        let sub_w = max_x - min_x + 1;
        let target_w = ((sub_w as f32 * BODY_H as f32 / self.f_cap_h).round() as usize).max(4);
        resample_band_to_bitmap(
            &self.scratch,
            canvas_w,
            canvas_h,
            min_x,
            max_x,
            vy0,
            vy1,
            target_w,
            90,
        )
    }
}

/// Extracted query words and full-line bitmap from one shop row's `name_rect`.
struct ExtractedQuery {
    words: Vec<WordBitmap>,
    full_line: WordBitmap,
    truncated_right: bool,
}

#[inline]
fn is_yellow_name_px(r: u8, g: u8, b: u8) -> bool {
    r > 175 && g > 135 && b < 100 && (i16::from(r) - i16::from(b)) > 85
}

/// Extract baseline-aligned yellow text words from `img` inside `name_rect`.
///
/// If `occluded_from_x` cuts into `name_rect` (Monitor-mode `InlinePills`),
/// pixels at or right of `occluded_from_x` are ignored and `truncated_right`
/// is flagged when yellow text reaches the clipped right edge.
fn extract_query(
    img: &RgbImage,
    name_rect: Rect,
    occluded_from_x: Option<i32>,
) -> Option<ExtractedQuery> {
    if name_rect.is_empty() || img.is_empty() {
        return None;
    }
    let mut clipped = name_rect;
    let mut was_clipped = false;
    if let Some(ox) = occluded_from_x {
        if ox < clipped.right() as i32 {
            let new_w = ox - clipped.x;
            if new_w < 12 {
                return None;
            }
            clipped.width = new_w;
            was_clipped = true;
        }
    }

    let crop = img.crop(clipped);
    let w = crop.width as usize;
    let h = crop.height as usize;
    if w < 12 || h < 8 {
        return None;
    }

    let mut mask = vec![0u8; w * h];
    let mut row_sum = vec![0u32; h];
    let mut col_sum = vec![0u32; w];
    let mut total_yellow = 0u32;

    for (y, row_cnt) in row_sum.iter_mut().enumerate() {
        let row_off = y * w;
        for (x, col_cnt) in col_sum.iter_mut().enumerate() {
            let px = crop.pixel(x as u32, y as u32);
            if is_yellow_name_px(px[0], px[1], px[2]) {
                mask[row_off + x] = 255;
                *row_cnt += 1;
                *col_cnt += 1;
                total_yellow += 1;
            }
        }
    }

    let max_row = row_sum.iter().copied().max().unwrap_or(0);
    if total_yellow < 18 || max_row < 4 {
        return None;
    }

    // Isolate the dense main text body band (ignores stray bottom pixels if any).
    let peak_y = row_sum
        .iter()
        .enumerate()
        .max_by_key(|&(_, v)| v)
        .map_or(0, |(y, _)| y);
    let dense_thresh = ((max_row as f32) * 0.35).ceil().max(2.0) as u32;

    // Expand contiguously from peak_y within the non-empty text band.
    let mut band_top = peak_y;
    while band_top > 0 && row_sum[band_top - 1] > 0 {
        band_top -= 1;
    }
    let mut band_bot = peak_y;
    while band_bot + 1 < h && row_sum[band_bot + 1] > 0 {
        band_bot += 1;
    }

    let mut dense_first = band_top;
    let mut dense_last = band_bot;
    let mut found_dense = false;
    for (y, &cnt) in row_sum.iter().enumerate().take(band_bot + 1).skip(band_top) {
        if cnt >= dense_thresh {
            if !found_dense {
                dense_first = y;
                found_dense = true;
            }
            dense_last = y;
        }
    }
    if !found_dense {
        return None;
    }

    let q_base = dense_last;
    let x_h = (dense_last.saturating_sub(dense_first) + 1).max(4);

    // Recompute column sums strictly within the text line (allowing accents slightly above band_top).
    let accent_top = band_top.saturating_sub((x_h / 2).max(4));
    col_sum.fill(0);
    let mut min_nz_x = w;
    let mut max_nz_x = 0usize;
    for y in accent_top..=band_bot {
        let row_off = y * w;
        for x in 0..w {
            if mask[row_off + x] > 0 {
                col_sum[x] += 1;
                min_nz_x = min_nz_x.min(x);
                max_nz_x = max_nz_x.max(x);
            }
        }
    }
    if min_nz_x >= max_nz_x {
        return None;
    }

    // Measure true cap-top from the leftmost uppercase glyph by walking upward from q_base
    // while contiguous (naturally stops below separated acute/caron accents such as `Ú`).
    let first_span = ((x_h as f32 * 1.15).round() as usize).clamp(6, 18);
    let first_x1 = (min_nz_x + first_span).min(w);
    let mut y_walk = q_base;
    while y_walk > 0 {
        let prev_row = (y_walk - 1) * w;
        let has_px = (min_nz_x..first_x1).any(|x| mask[prev_row + x] > 0);
        if has_px {
            y_walk -= 1;
        } else {
            break;
        }
    }
    let raw_cap_h = q_base.saturating_sub(y_walk) + 1;
    let min_cap = x_h.max(6);
    let max_cap = ((x_h as f32 * 1.65).round() as usize).max(min_cap + 2);
    let q_cap_h = raw_cap_h.clamp(min_cap, max_cap);
    let q_cap_top = q_base.saturating_sub(q_cap_h - 1);

    // Detect if the right edge of the text was cut off by an active overlay footprint.
    let trunc_margin = (q_cap_h / 3).max(3);
    let truncated_right = was_clipped && max_nz_x + trunc_margin >= w;

    // Split horizontal span into words using empty column gaps.
    let gap_min = ((q_cap_h as f32 * 0.30).round() as usize).max(3);
    let mut word_spans: Vec<(usize, usize)> = Vec::with_capacity(6);
    let mut in_word = false;
    let mut wx0 = 0usize;
    let mut last_nz = 0usize;
    let mut zero_run = 0usize;
    for (x, &cnt) in col_sum.iter().enumerate() {
        if cnt > 0 {
            if !in_word {
                wx0 = x;
                in_word = true;
            }
            last_nz = x;
            zero_run = 0;
        } else if in_word {
            zero_run += 1;
            if zero_run >= gap_min {
                if last_nz > wx0 {
                    word_spans.push((wx0, last_nz));
                }
                in_word = false;
            }
        }
    }
    if in_word && last_nz > wx0 {
        word_spans.push((wx0, last_nz));
    }
    if word_spans.is_empty() {
        return None;
    }

    let cap_hf = q_cap_h as f32;
    let vy0 = q_cap_top as i32 - (cap_hf * (BODY_TOP as f32 / BODY_H as f32)).round() as i32;
    let vy1 = q_base as i32
        + (cap_hf * ((NORM_H - BODY_TOP - BODY_H) as f32 / BODY_H as f32)).round() as i32;

    let mut words = Vec::with_capacity(word_spans.len());
    for &(a0, a1) in &word_spans {
        let sw = a1 - a0 + 1;
        let nw = ((sw as f32 * BODY_H as f32 / cap_hf).round() as usize).max(4);
        let bmp = resample_band_to_bitmap(&mask, w, h, a0, a1, vy0, vy1, nw, 90);
        if !bmp.is_empty() {
            words.push(bmp);
        }
    }
    if words.is_empty() {
        return None;
    }

    let full_sw = max_nz_x - min_nz_x + 1;
    let full_nw = ((full_sw as f32 * BODY_H as f32 / cap_hf).round() as usize).max(4);
    let full_line = resample_band_to_bitmap(&mask, w, h, min_nz_x, max_nz_x, vy0, vy1, full_nw, 90);

    Some(ExtractedQuery {
        words,
        full_line,
        truncated_right,
    })
}

/// Evaluate one fixed horizontal column shift (`shift == 0` uses a branch-free fast path).
#[inline]
fn score_bitmap_shift(
    q: &WordBitmap,
    t: &WordBitmap,
    tw: usize,
    step_fp: usize,
    shift: i32,
) -> f32 {
    let qw = q.width;
    let mut exact_inter = 0u32;
    let mut exact_union = 0u32;
    let mut q_hit = 0u32;
    let mut t_hit = 0u32;
    let mut t_ones = 0u32;
    let mut acc_fp = 0usize;

    if shift == 0 {
        let last = tw - 1;
        for x in 0..qw {
            let qc = q.cols[x];
            let qs = q.soft_cols[x];
            let u = (acc_fp >> 16).min(last);
            acc_fp += step_fp;
            let tc = t.cols[u];
            let ts = t.soft_cols[u];
            exact_inter += (qc & tc).count_ones();
            exact_union += (qc | tc).count_ones();
            q_hit += (qc & ts).count_ones();
            t_hit += (tc & qs).count_ones();
            t_ones += tc.count_ones();
        }
    } else {
        for x in 0..qw {
            let qc = q.cols[x];
            let qs = q.soft_cols[x];
            let sx = (acc_fp >> 16) as i32 + shift;
            acc_fp += step_fp;
            let (tc, ts) = if sx >= 0 && (sx as usize) < tw {
                let u = sx as usize;
                (t.cols[u], t.soft_cols[u])
            } else {
                (0, 0)
            };
            exact_inter += (qc & tc).count_ones();
            exact_union += (qc | tc).count_ones();
            q_hit += (qc & ts).count_ones();
            t_hit += (tc & qs).count_ones();
            t_ones += tc.count_ones();
        }
    }
    if t_ones == 0 || exact_union == 0 {
        return 0.0;
    }
    let iou = exact_inter as f32 / exact_union as f32;
    let soft_dice = (q_hit + t_hit) as f32 / (q.ones + t_ones) as f32;
    0.35 * iou + 0.65 * soft_dice
}

/// Score one bit-packed query word against a template word (zero allocations).
///
/// Evaluates the branch-free `shift = 0` pass first and only checks ±1 column
/// shifts when `shift = 0` exceeds [`SHIFT_REFINE_THRESHOLD`].
#[inline]
fn score_bitmap_aligned(q: &WordBitmap, t: &WordBitmap, t_effective_w: usize) -> f32 {
    let qw = q.width;
    let tw = t_effective_w.min(t.width);
    if qw == 0 || tw == 0 || q.ones == 0 {
        return 0.0;
    }
    let step_fp = (tw << 16) / qw;
    let mut best = score_bitmap_shift(q, t, tw, step_fp, 0);
    if best >= SHIFT_REFINE_THRESHOLD {
        let s_left = score_bitmap_shift(q, t, tw, step_fp, -1);
        let s_right = score_bitmap_shift(q, t, tw, step_fp, 1);
        best = best.max(s_left).max(s_right);
    }
    best
}

/// Compare query bitmap `q` against template `t`, optionally in right-truncated prefix mode.
#[inline]
fn compare_word(q: &WordBitmap, t: &WordBitmap, is_prefix: bool) -> Option<f32> {
    if q.is_empty() || t.is_empty() {
        return None;
    }
    if is_prefix && t.width > q.width {
        let mut best = 0.0f32;
        for scale in [0.90f32, 1.0, 1.10] {
            let pw = ((q.width as f32 * scale).round() as usize).clamp(4, t.width);
            let s = score_bitmap_aligned(q, t, pw);
            if s > best {
                best = s;
            }
        }
        return Some(best);
    }
    let ratio = t.width as f32 / q.width as f32;
    if !(0.70..=1.42).contains(&ratio) {
        return None;
    }
    let base = score_bitmap_aligned(q, t, t.width);
    Some(base - (ratio - 1.0).abs() * 0.20)
}

impl NameMatcher {
    /// Build a `NameMatcher` from `(fish_id, name_cs, name_en)` catalog entries.
    pub fn from_catalog(
        catalog: &[(u16, String, String)],
        fingerprint: u64,
    ) -> Result<Self, String> {
        let mut rast = FontRasterizer::new()?;
        let mut word_to_id: HashMap<String, usize> = HashMap::with_capacity(catalog.len() * 2);
        let mut words: Vec<WordBitmap> = Vec::with_capacity(catalog.len() * 2);
        let mut entries: Vec<NameEntry> = Vec::with_capacity(catalog.len() * 2);

        for (fish_id, name_cs, name_en) in catalog {
            if *fish_id == 0 {
                continue;
            }
            let cs_trim = name_cs.trim();
            let en_trim = name_en.trim();
            let variants: [&str; 2] = [cs_trim, en_trim];
            for (vi, &name) in variants.iter().enumerate() {
                if name.is_empty() {
                    continue;
                }
                if vi == 1 && name == cs_trim {
                    continue;
                }
                let mut word_ids = Vec::with_capacity(4);
                for raw_w in name.split_whitespace() {
                    let wid = if let Some(&existing) = word_to_id.get(raw_w) {
                        existing
                    } else {
                        let bmp = rast.render_normalized(raw_w);
                        let id = words.len();
                        words.push(bmp);
                        word_to_id.insert(raw_w.to_owned(), id);
                        id
                    };
                    word_ids.push(wid);
                }
                if word_ids.is_empty() {
                    continue;
                }
                let full_line = rast.render_normalized(name);
                if full_line.is_empty() {
                    continue;
                }
                entries.push(NameEntry {
                    fish_id: *fish_id,
                    word_ids,
                    full_line,
                });
            }
        }

        // Pre-index which unique words appear at each (word_count, pos) and at each pos
        // so matching skips dictionary words that can never occupy that slot.
        let mut words_at_pos: Vec<Vec<usize>> = Vec::new();
        let mut words_by_len_pos: HashMap<(usize, usize), Vec<usize>> = HashMap::new();
        for entry in &entries {
            let wlen = entry.word_ids.len();
            if words_at_pos.len() < wlen {
                words_at_pos.resize_with(wlen, Vec::new);
            }
            for (pos, &wid) in entry.word_ids.iter().enumerate() {
                words_at_pos[pos].push(wid);
                words_by_len_pos.entry((wlen, pos)).or_default().push(wid);
            }
        }
        for list in &mut words_at_pos {
            list.sort_unstable();
            list.dedup();
        }
        for list in words_by_len_pos.values_mut() {
            list.sort_unstable();
            list.dedup();
        }

        Ok(Self {
            words,
            entries,
            words_at_pos,
            words_by_len_pos,
            fish_count: catalog.len(),
            fingerprint,
        })
    }

    /// Number of catalog fish indexed by this matcher.
    pub fn len(&self) -> usize {
        self.fish_count
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    /// Catalog fingerprint used to skip unnecessary rebuilds on price-only DB reloads.
    pub fn fingerprint(&self) -> u64 {
        self.fingerprint
    }

    /// Recognize a fish name inside `name_rect` of `img`.
    ///
    /// Pass `occluded_from_x` when an in-shop overlay (such as `InlinePills` in
    /// Linux Monitor mode) may overlap the right tail of the fish name.
    pub fn match_name_rect(
        &self,
        img: &RgbImage,
        name_rect: Rect,
        occluded_from_x: Option<i32>,
    ) -> Option<NameMatch> {
        if self.entries.is_empty() {
            return None;
        }
        let query = extract_query(img, name_rect, occluded_from_x)?;
        let q_len = query.words.len();

        // Memoize unique-word scores per query word position, scoring ONLY words
        // that actually appear at that slot (instead of scanning the entire lexicon).
        let mut word_scores: Vec<Vec<f32>> = Vec::with_capacity(q_len);
        for (wi, qw) in query.words.iter().enumerate() {
            let is_prefix = query.truncated_right && wi + 1 == q_len;
            let mut scores = vec![f32::NEG_INFINITY; self.words.len()];
            let candidate_wids: &[usize] = if query.truncated_right {
                self.words_at_pos.get(wi).map_or(&[], Vec::as_slice)
            } else {
                self.words_by_len_pos
                    .get(&(q_len, wi))
                    .map_or(&[], Vec::as_slice)
            };
            for &wid in candidate_wids {
                if let Some(s) = compare_word(qw, &self.words[wid], is_prefix) {
                    scores[wid] = s;
                }
            }
            word_scores.push(scores);
        }

        // Stage A: word-by-word matching across all catalog entries.
        let mut best_fish: u16 = 0;
        let mut best_score = f32::NEG_INFINITY;
        let mut second_score = f32::NEG_INFINITY;

        let update_top = |best_fish: &mut u16,
                          best_score: &mut f32,
                          second_score: &mut f32,
                          fish_id: u16,
                          score: f32| {
            if fish_id == *best_fish {
                if score > *best_score {
                    *best_score = score;
                }
                return;
            }
            if score > *best_score {
                *second_score = *best_score;
                *best_fish = fish_id;
                *best_score = score;
            } else if score > *second_score {
                *second_score = score;
            }
        };

        for entry in &self.entries {
            if query.truncated_right {
                if entry.word_ids.len() < q_len {
                    continue;
                }
            } else if entry.word_ids.len() != q_len {
                continue;
            }

            let mut total_s = 0.0f32;
            let mut total_w = 0.0f32;
            let mut ok = true;
            for (wi, &wid) in entry.word_ids.iter().take(q_len).enumerate() {
                let s = word_scores[wi][wid];
                if !s.is_finite() {
                    ok = false;
                    break;
                }
                let weight = query.words[wi].width as f32;
                total_s += s * weight;
                total_w += weight;
            }
            if ok && total_w > 0.0 {
                let score = total_s / total_w;
                update_top(
                    &mut best_fish,
                    &mut best_score,
                    &mut second_score,
                    entry.fish_id,
                    score,
                );
            }
        }

        // Stage B: whole-line fallback when word splitting differs (e.g. hyphenated
        // names or ultra-condensed spaces in 28+ char names).
        if best_score < WHOLE_LINE_FALLBACK_THRESHOLD && !query.full_line.is_empty() {
            for entry in &self.entries {
                if let Some(s) =
                    compare_word(&query.full_line, &entry.full_line, query.truncated_right)
                {
                    // Slight discount so clean word-by-word matches remain preferred.
                    update_top(
                        &mut best_fish,
                        &mut best_score,
                        &mut second_score,
                        entry.fish_id,
                        s - 0.02,
                    );
                }
            }
        }

        if best_fish == 0 || best_score < MIN_MATCH_SCORE {
            return None;
        }

        let margin = if second_score.is_finite() {
            (best_score - second_score).max(0.0)
        } else {
            0.15
        };
        let base_conf = ((best_score - 0.50) / 0.40).clamp(0.0, 1.0);
        let margin_boost = (margin / 0.08).clamp(0.0, 1.0);
        let confidence = (0.75 * base_conf + 0.25 * margin_boost).clamp(0.0, 1.0);

        Some(NameMatch {
            fish_id: best_fish,
            score: best_score,
            confidence,
        })
    }
}
