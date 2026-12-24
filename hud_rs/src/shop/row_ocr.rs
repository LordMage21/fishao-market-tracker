//! Lightweight template OCR for the numeric shop values (price and stack count).
//!
//! The game renders prices in a fixed rounded orange font and stack counts in a
//! fixed dark font. Instead of shipping an ML OCR model we segment connected
//! glyphs, normalise every glyph to an 8×12 grid and match it against bundled
//! bitmaps derived from real captures (with synthetic companions for the few
//! digits not present in the fixtures).

use crate::capture::Rect;
use crate::shop::segment::DetectedRow;
use crate::shop::text_mask::RgbImage;

const GRID_W: usize = 8;
const GRID_H: usize = 12;
const MAX_DISTANCE: f32 = 0.45;

struct Template {
    digit: u8,
    rows: [u8; GRID_H],
}

const PRICE_TEMPLATES: [Template; 10] = [
    Template {
        digit: 0,
        rows: [
            0x3c, 0x7e, 0x66, 0xe7, 0xc7, 0xc7, 0xc7, 0xc7, 0xe7, 0xe6, 0x7e, 0x3c,
        ],
    },
    Template {
        digit: 1,
        rows: [
            0xff, 0xff, 0xff, 0x1f, 0x1f, 0x1f, 0x1f, 0x1f, 0x1f, 0x1f, 0x1f, 0x1f,
        ],
    },
    Template {
        digit: 2,
        rows: [
            0x3c, 0xff, 0xff, 0xe7, 0x07, 0x07, 0x1f, 0x3c, 0x3c, 0xf8, 0xff, 0xff,
        ],
    },
    Template {
        digit: 3,
        rows: [
            0xfe, 0xfe, 0xfe, 0x0e, 0x1e, 0x1e, 0x1e, 0x87, 0x87, 0xfe, 0xfe, 0xfe,
        ],
    },
    Template {
        digit: 4,
        rows: [
            0x06, 0x0e, 0x1e, 0x3e, 0x36, 0x66, 0x66, 0xff, 0xff, 0xff, 0x06, 0x06,
        ],
    },
    Template {
        digit: 5,
        rows: [
            0x7e, 0x7e, 0x60, 0x60, 0x7c, 0xfe, 0xe7, 0x07, 0xc7, 0xe6, 0x7e, 0x3c,
        ],
    },
    Template {
        digit: 6,
        rows: [
            0x08, 0x18, 0x18, 0x18, 0x7e, 0x7f, 0x7f, 0xe7, 0xe7, 0x7f, 0x7f, 0x1e,
        ],
    },
    Template {
        digit: 7,
        rows: [
            0xff, 0xff, 0x06, 0x0e, 0x0c, 0x1c, 0x18, 0x38, 0x30, 0x30, 0x30, 0x30,
        ],
    },
    Template {
        digit: 8,
        rows: [
            0x7e, 0x7f, 0x7f, 0x77, 0x7f, 0x7f, 0x7f, 0xf7, 0xf7, 0xff, 0x7f, 0x7e,
        ],
    },
    Template {
        digit: 9,
        rows: [
            0x7e, 0x7f, 0x7f, 0xf7, 0xff, 0xff, 0x7f, 0x0e, 0x0e, 0x18, 0x18, 0x10,
        ],
    },
];

const COUNT_TEMPLATES: [Template; 10] = [
    Template {
        digit: 0,
        rows: [
            0x3c, 0x7e, 0x66, 0xe7, 0xc7, 0xc7, 0xc7, 0xc7, 0xe7, 0xe6, 0x7e, 0x3c,
        ],
    },
    Template {
        digit: 1,
        rows: [
            0xff, 0x1f, 0x1f, 0x1f, 0x1f, 0x1f, 0x1f, 0x1f, 0x1f, 0x1f, 0x1f, 0x1f,
        ],
    },
    Template {
        digit: 2,
        rows: [
            0x3c, 0xff, 0xff, 0xc7, 0x07, 0x04, 0x04, 0x1c, 0x38, 0xf8, 0xf8, 0xff,
        ],
    },
    Template {
        digit: 3,
        rows: [
            0x3c, 0x7e, 0x66, 0x46, 0x0e, 0x1c, 0x06, 0x07, 0xc3, 0xe7, 0x7e, 0x3c,
        ],
    },
    Template {
        digit: 4,
        rows: [
            0x06, 0x0e, 0x1e, 0x3e, 0x36, 0x66, 0x66, 0xff, 0xff, 0xff, 0x06, 0x06,
        ],
    },
    Template {
        digit: 5,
        rows: [
            0x3f, 0xfc, 0xfc, 0xe0, 0xfc, 0xe7, 0xe7, 0x07, 0x07, 0xff, 0xff, 0xfc,
        ],
    },
    Template {
        digit: 6,
        rows: [
            0x3c, 0x7e, 0x67, 0xe0, 0xcc, 0xfe, 0xe7, 0xe3, 0xe3, 0x67, 0x7e, 0x3c,
        ],
    },
    Template {
        digit: 7,
        rows: [
            0xff, 0xff, 0x06, 0x0e, 0x0c, 0x1c, 0x18, 0x38, 0x30, 0x30, 0x30, 0x30,
        ],
    },
    Template {
        digit: 8,
        rows: [
            0x7e, 0xe6, 0xe6, 0xe6, 0x7e, 0x7e, 0xee, 0x87, 0x87, 0xe6, 0x7e, 0x7e,
        ],
    },
    Template {
        digit: 9,
        rows: [
            0x7f, 0xe1, 0xe1, 0xe1, 0x77, 0x77, 0x1f, 0x06, 0x06, 0x08, 0x10, 0x10,
        ],
    },
];

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct Component {
    x0: usize,
    y0: usize,
    x1: usize,
    y1: usize,
    area: usize,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum MaskKind {
    PriceOrange,
    CountDark,
}

/// Recognise the orange unit price inside `rect`, or `None` when unreadable.
pub fn recognize_price(img: &RgbImage, rect: Rect) -> Option<u32> {
    recognize_number(img, rect, MaskKind::PriceOrange)
}

/// Recognise the dark stack count inside the row's `- 1 +` quantity box.
pub fn recognize_count(img: &RgbImage, row: &DetectedRow) -> Option<u32> {
    let r = row.rect;
    let rect = Rect {
        x: r.x + (r.width as f32 * 0.62).round() as i32,
        y: r.y + (r.height as f32 * 0.12).round() as i32,
        width: (r.width as f32 * 0.12).round().max(4.0) as i32,
        height: (r.height as f32 * 0.76).round().max(4.0) as i32,
    };
    recognize_number(img, rect, MaskKind::CountDark).map(|value| value.min(999_999))
}

fn recognize_number(img: &RgbImage, rect: Rect, kind: MaskKind) -> Option<u32> {
    let x0 = rect.x.max(0) as u32;
    let y0 = rect.y.max(0) as u32;
    let x1 = (rect.x + rect.width).clamp(0, img.width as i32) as u32;
    let y1 = (rect.y + rect.height).clamp(0, img.height as i32) as u32;
    let w = x1.saturating_sub(x0) as usize;
    let h = y1.saturating_sub(y0) as usize;
    if w < 2 || h < 2 {
        return None;
    }
    let mut mask = vec![false; w * h];
    for ly in 0..h {
        for lx in 0..w {
            let px = img.pixel(x0 + lx as u32, y0 + ly as u32);
            mask[ly * w + lx] = matches_mask(px, kind);
        }
    }
    let mut glyphs = Vec::new();
    for comp in components(&mask, w, h) {
        split_wide(&mask, w, &comp, &mut glyphs);
    }
    glyphs.sort_by_key(|c| c.x0);
    if glyphs.is_empty() {
        return None;
    }
    let templates = match kind {
        MaskKind::PriceOrange => &PRICE_TEMPLATES,
        MaskKind::CountDark => &COUNT_TEMPLATES,
    };
    let mut digits = Vec::with_capacity(glyphs.len());
    for comp in glyphs {
        let grid = normalize(&mask, w, &comp);
        digits.push(classify(&grid, templates)?);
    }
    if digits.is_empty() || digits.len() > 7 {
        return None;
    }
    let mut value: u32 = 0;
    for digit in digits {
        value = value.checked_mul(10)?.checked_add(u32::from(digit))?;
    }
    if value == 0 || value > 1_000_000_000 {
        return None;
    }
    Some(value)
}

#[inline]
fn matches_mask(px: [u8; 3], kind: MaskKind) -> bool {
    let r = i32::from(px[0]);
    let g = i32::from(px[1]);
    let b = i32::from(px[2]);
    match kind {
        MaskKind::PriceOrange => r > 170 && g > 45 && g < 205 && b < 125 && (r - g) > 35,
        MaskKind::CountDark => r < 145 && g < 115 && b < 105 && (r - g) < 90,
    }
}

fn components(mask: &[bool], w: usize, h: usize) -> Vec<Component> {
    let mut seen = vec![false; w * h];
    let mut out = Vec::new();
    for sy in 0..h {
        for sx in 0..w {
            let idx = sy * w + sx;
            if !mask[idx] || seen[idx] {
                continue;
            }
            let mut stack = vec![(sx, sy)];
            seen[idx] = true;
            let (mut x0, mut y0, mut x1, mut y1, mut area) = (sx, sy, sx, sy, 0usize);
            while let Some((x, y)) = stack.pop() {
                area += 1;
                x0 = x0.min(x);
                y0 = y0.min(y);
                x1 = x1.max(x);
                y1 = y1.max(y);
                for dy in -1i32..=1 {
                    for dx in -1i32..=1 {
                        if dx == 0 && dy == 0 {
                            continue;
                        }
                        let nx = x as i32 + dx;
                        let ny = y as i32 + dy;
                        if nx < 0 || ny < 0 || nx >= w as i32 || ny >= h as i32 {
                            continue;
                        }
                        let nidx = ny as usize * w + nx as usize;
                        if mask[nidx] && !seen[nidx] {
                            seen[nidx] = true;
                            stack.push((nx as usize, ny as usize));
                        }
                    }
                }
            }
            if area >= 4 {
                out.push(Component {
                    x0,
                    y0,
                    x1,
                    y1,
                    area,
                });
            }
        }
    }
    out
}

/// Anti-aliased neighbouring digits can touch diagonally. A merged glyph is
/// wider than it is tall, so split it at the emptiest interior column.
fn split_wide(mask: &[bool], width: usize, comp: &Component, out: &mut Vec<Component>) {
    let bw = comp.x1 - comp.x0 + 1;
    let bh = comp.y1 - comp.y0 + 1;
    if bw <= bh || bw < 6 {
        out.push(*comp);
        return;
    }
    let left_bound = comp.x0 + bw / 3;
    let right_bound = comp.x1.saturating_sub(bw / 3).max(left_bound + 1);
    let mut best_col = left_bound;
    let mut best_ink = usize::MAX;
    for x in left_bound..right_bound {
        let ink = (comp.y0..=comp.y1).filter(|&y| mask[y * width + x]).count();
        if ink < best_ink {
            best_ink = ink;
            best_col = x;
        }
    }
    for (from, to) in [(comp.x0, best_col), (best_col + 1, comp.x1)] {
        if from > to {
            continue;
        }
        let mut x0 = to;
        let mut x1 = from;
        let mut y0 = comp.y1;
        let mut y1 = comp.y0;
        let mut area = 0usize;
        for y in comp.y0..=comp.y1 {
            for x in from..=to {
                if mask[y * width + x] {
                    x0 = x0.min(x);
                    x1 = x1.max(x);
                    y0 = y0.min(y);
                    y1 = y1.max(y);
                    area += 1;
                }
            }
        }
        if area >= 4 {
            out.push(Component {
                x0,
                y0,
                x1,
                y1,
                area,
            });
        }
    }
}

fn normalize(mask: &[bool], width: usize, comp: &Component) -> [u8; GRID_H] {
    let bw = comp.x1 - comp.x0 + 1;
    let bh = comp.y1 - comp.y0 + 1;
    let mut rows = [0u8; GRID_H];
    for (gy, row) in rows.iter_mut().enumerate() {
        let sy = comp.y0
            + (((gy as f32 + 0.5) * bh as f32 / GRID_H as f32).floor() as usize).min(bh - 1);
        let mut bits = 0u8;
        for gx in 0..GRID_W {
            let sx = comp.x0
                + (((gx as f32 + 0.5) * bw as f32 / GRID_W as f32).floor() as usize).min(bw - 1);
            if mask[sy * width + sx] {
                bits |= 1 << (7 - gx);
            }
        }
        *row = bits;
    }
    rows
}

fn classify(grid: &[u8; GRID_H], templates: &[Template]) -> Option<u8> {
    let mut best_digit = None;
    let mut best_distance = f32::MAX;
    for template in templates {
        let mut diff = 0u32;
        for (a, b) in grid.iter().zip(template.rows.iter()) {
            diff += (*a ^ *b).count_ones();
        }
        let distance = diff as f32 / (GRID_W * GRID_H) as f32;
        if distance < best_distance {
            best_distance = distance;
            best_digit = Some(template.digit);
        }
    }
    if best_distance <= MAX_DISTANCE {
        best_digit
    } else {
        None
    }
}
