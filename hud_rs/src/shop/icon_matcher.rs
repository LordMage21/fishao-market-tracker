//! Pure-Rust, language- and aspect-ratio-invariant fish icon matcher (`FMD2`).
//!
//! Reads the exact `FMD2` binary descriptor format produced by
//! `scripts/capture_fish_icons.py`:
//! - Header (16 B, little-endian): `magic = b"FMD2"`, `version: u16 = 2`,
//!   `count: u16`, `flags: u32`, `reserved: [u8; 4]`.
//! - Per record (1408 B fixed): `fish_id: u16`, `orig_aspect_milli: u16`,
//!   `flags: u16`, `reserved: u16`, `sil_16x8: [u8; 128]`, `lab_8x4: [u8; 96]`,
//!   `hist_lab: [u8; 24]`, `fine_24x12_occ: [u8; 288]`, `fine_24x12_lab: [u8; 864]`.

use std::collections::VecDeque;
use std::fs;
use std::path::Path;

use crate::shop::segment::DetectedRow;
use crate::shop::text_mask::{RgbImage, RgbaImage};
use crate::shop::{FishRecognizer, RowPrediction};

pub const FMD2_MAGIC: [u8; 4] = *b"FMD2";
pub const FMD2_VERSION: u16 = 2;
pub const FMD2_HEADER_LEN: usize = 16;
pub const FMD2_RECORD_LEN: usize = 1408;

/// Fixed-size `FMD2` visual descriptor for a single fish species (1408 bytes on disk).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FishDescriptor {
    pub fish_id: u16,
    pub orig_aspect_milli: u16,
    pub flags: u16,
    pub reserved: u16,
    pub sil_16x8: [u8; 128],
    pub lab_8x4: [u8; 96],
    pub hist_lab: [u8; 24],
    pub fine_24x12_occ: [u8; 288],
    pub fine_24x12_lab: [u8; 864],
}

/// Ranked match returned by [`IconMatcher::match_top_k`].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct IconMatch {
    pub fish_id: u16,
    pub distance: f32,
    pub stage1_distance: f32,
    pub confidence: f32,
}

impl FishDescriptor {
    /// Serialize this descriptor into its exact 1408-byte little-endian `FMD2` record.
    pub fn write_record(&self, out: &mut Vec<u8>) {
        out.extend_from_slice(&self.fish_id.to_le_bytes());
        out.extend_from_slice(&self.orig_aspect_milli.to_le_bytes());
        out.extend_from_slice(&self.flags.to_le_bytes());
        out.extend_from_slice(&self.reserved.to_le_bytes());
        out.extend_from_slice(&self.sil_16x8);
        out.extend_from_slice(&self.lab_8x4);
        out.extend_from_slice(&self.hist_lab);
        out.extend_from_slice(&self.fine_24x12_occ);
        out.extend_from_slice(&self.fine_24x12_lab);
    }

    /// Deserialize a single 1408-byte little-endian `FMD2` record.
    pub fn read_record(bytes: &[u8]) -> Result<Self, String> {
        if bytes.len() != FMD2_RECORD_LEN {
            return Err(format!(
                "invalid FMD2 record length: got {}, expected {FMD2_RECORD_LEN}",
                bytes.len()
            ));
        }
        let fish_id = u16::from_le_bytes([bytes[0], bytes[1]]);
        let orig_aspect_milli = u16::from_le_bytes([bytes[2], bytes[3]]);
        let flags = u16::from_le_bytes([bytes[4], bytes[5]]);
        let reserved = u16::from_le_bytes([bytes[6], bytes[7]]);
        let mut sil_16x8 = [0u8; 128];
        let mut lab_8x4 = [0u8; 96];
        let mut hist_lab = [0u8; 24];
        let mut fine_24x12_occ = [0u8; 288];
        let mut fine_24x12_lab = [0u8; 864];
        sil_16x8.copy_from_slice(&bytes[8..136]);
        lab_8x4.copy_from_slice(&bytes[136..232]);
        hist_lab.copy_from_slice(&bytes[232..256]);
        fine_24x12_occ.copy_from_slice(&bytes[256..544]);
        fine_24x12_lab.copy_from_slice(&bytes[544..1408]);
        Ok(Self {
            fish_id,
            orig_aspect_milli,
            flags,
            reserved,
            sil_16x8,
            lab_8x4,
            hist_lab,
            fine_24x12_occ,
            fine_24x12_lab,
        })
    }

    /// Build a descriptor directly from an RGBA PNG image (e.g. Wiki fish sprite).
    pub fn from_rgba(fish_id: u16, rgba: &RgbaImage, alpha_threshold: u8) -> Option<Self> {
        let w = rgba.width as usize;
        let h = rgba.height as usize;
        if w == 0 || h == 0 {
            return None;
        }
        // Tight-crop to pixels with alpha > threshold.
        let mut min_x = w;
        let mut max_x = 0usize;
        let mut min_y = h;
        let mut max_y = 0usize;
        let mut any = false;
        for y in 0..h {
            for x in 0..w {
                let a = rgba.data[(y * w + x) * 4 + 3];
                if a > alpha_threshold {
                    any = true;
                    min_x = min_x.min(x);
                    max_x = max_x.max(x);
                    min_y = min_y.min(y);
                    max_y = max_y.max(y);
                }
            }
        }
        if !any {
            return None;
        }
        let cw = max_x - min_x + 1;
        let ch = max_y - min_y + 1;
        let mut rgb = Vec::with_capacity(cw * ch * 3);
        let mut mask = Vec::with_capacity(cw * ch);
        for y in min_y..=max_y {
            for x in min_x..=max_x {
                let i = (y * w + x) * 4;
                rgb.push(rgba.data[i]);
                rgb.push(rgba.data[i + 1]);
                rgb.push(rgba.data[i + 2]);
                mask.push(rgba.data[i + 3] > alpha_threshold);
            }
        }
        build_descriptor_from_masked(fish_id, &rgb, &mask, cw, ch)
    }

    /// Extract a query descriptor from an in-game shop icon slot (`icon_rect` RGB crop).
    ///
    /// Uses:
    /// 1. Per-scanline background estimation (median of left 3 px + right 3 px per row),
    ///    falling back to global border median when row median differs by `L1 >= 40`.
    /// 2. 4-connected BFS flood fill from slot borders (`L1(pixel, row_bg) < 36`) so bright
    ///    fish bellies stay opaque.
    /// 3. Largest 4-connected foreground component (drops rounded slot corners / noise),
    ///    tight-cropped to its foreground bounding box.
    pub fn from_shop_slot(slot: &RgbImage) -> Option<Self> {
        let w = slot.width as usize;
        let h = slot.height as usize;
        if w < 8 || h < 8 {
            return None;
        }

        // Global border median (top + bottom + left + right borders).
        let mut global_samples = Vec::with_capacity((w + h) * 2);
        for x in 0..w {
            global_samples.push(slot_px(slot, x, 0));
            global_samples.push(slot_px(slot, x, h - 1));
        }
        for y in 0..h {
            global_samples.push(slot_px(slot, 0, y));
            global_samples.push(slot_px(slot, w - 1, y));
        }
        let global_bg = median_rgb(&mut global_samples);

        // Per-scanline background median of left 3 px + right 3 px.
        let mut row_bg = vec![global_bg; h];
        let mut row_samples = Vec::with_capacity(6);
        for (y, bg_out) in row_bg.iter_mut().enumerate() {
            row_samples.clear();
            for x in 0..3.min(w) {
                row_samples.push(slot_px(slot, x, y));
            }
            for x in w.saturating_sub(3)..w {
                row_samples.push(slot_px(slot, x, y));
            }
            let cand = median_rgb(&mut row_samples);
            if l1_rgb(cand, global_bg) < 40 {
                *bg_out = cand;
            }
        }

        // 4-connected BFS flood fill from slot borders (`L1(px, row_bg[y]) < 36`).
        let total = w * h;
        let mut bg_visited = vec![false; total];
        let mut queue = VecDeque::with_capacity(total / 2);

        let try_seed =
            |x: usize, y: usize, bg_visited: &mut [bool], queue: &mut VecDeque<(usize, usize)>| {
                let idx = y * w + x;
                if bg_visited[idx] {
                    return;
                }
                if l1_rgb(slot_px(slot, x, y), row_bg[y]) < 36 {
                    bg_visited[idx] = true;
                    queue.push_back((x, y));
                }
            };

        for x in 0..w {
            try_seed(x, 0, &mut bg_visited, &mut queue);
            try_seed(x, h - 1, &mut bg_visited, &mut queue);
        }
        for y in 0..h {
            try_seed(0, y, &mut bg_visited, &mut queue);
            try_seed(w - 1, y, &mut bg_visited, &mut queue);
        }

        while let Some((x, y)) = queue.pop_front() {
            let neighbors = [
                (x.wrapping_sub(1), y, x > 0),
                (x + 1, y, x + 1 < w),
                (x, y.wrapping_sub(1), y > 0),
                (x, y + 1, y + 1 < h),
            ];
            for (nx, ny, ok) in neighbors {
                if !ok {
                    continue;
                }
                let nidx = ny * w + nx;
                if !bg_visited[nidx] && l1_rgb(slot_px(slot, nx, ny), row_bg[ny]) < 36 {
                    bg_visited[nidx] = true;
                    queue.push_back((nx, ny));
                }
            }
        }

        // Keep only the largest 4-connected foreground component.
        let mut comp_id = vec![0u32; total];
        let mut cur_id = 0u32;
        let mut best_id = 0u32;
        let mut best_size = 0usize;

        for y in 0..h {
            for x in 0..w {
                let idx = y * w + x;
                if bg_visited[idx] || comp_id[idx] != 0 {
                    continue;
                }
                cur_id += 1;
                let mut size = 0usize;
                comp_id[idx] = cur_id;
                queue.push_back((x, y));
                while let Some((cx, cy)) = queue.pop_front() {
                    size += 1;
                    let neighbors = [
                        (cx.wrapping_sub(1), cy, cx > 0),
                        (cx + 1, cy, cx + 1 < w),
                        (cx, cy.wrapping_sub(1), cy > 0),
                        (cx, cy + 1, cy + 1 < h),
                    ];
                    for (nx, ny, ok) in neighbors {
                        if !ok {
                            continue;
                        }
                        let nidx = ny * w + nx;
                        if !bg_visited[nidx] && comp_id[nidx] == 0 {
                            comp_id[nidx] = cur_id;
                            queue.push_back((nx, ny));
                        }
                    }
                }
                if size > best_size {
                    best_size = size;
                    best_id = cur_id;
                }
            }
        }

        if best_id == 0 || best_size < 12 {
            return None;
        }

        // Tight crop to largest foreground component bbox.
        let mut min_x = w;
        let mut max_x = 0usize;
        let mut min_y = h;
        let mut max_y = 0usize;
        for y in 0..h {
            for x in 0..w {
                if comp_id[y * w + x] == best_id {
                    min_x = min_x.min(x);
                    max_x = max_x.max(x);
                    min_y = min_y.min(y);
                    max_y = max_y.max(y);
                }
            }
        }

        let cw = max_x - min_x + 1;
        let ch = max_y - min_y + 1;
        let mut rgb = Vec::with_capacity(cw * ch * 3);
        let mut mask = Vec::with_capacity(cw * ch);
        for y in min_y..=max_y {
            for x in min_x..=max_x {
                let px = slot_px(slot, x, y);
                rgb.extend_from_slice(&px);
                mask.push(comp_id[y * w + x] == best_id);
            }
        }
        build_descriptor_from_masked(0, &rgb, &mask, cw, ch)
    }
}

#[inline]
fn slot_px(img: &RgbImage, x: usize, y: usize) -> [u8; 3] {
    let i = (y * img.width as usize + x) * 3;
    [img.data[i], img.data[i + 1], img.data[i + 2]]
}

#[inline]
fn l1_rgb(a: [u8; 3], b: [u8; 3]) -> i32 {
    (a[0] as i32 - b[0] as i32).abs()
        + (a[1] as i32 - b[1] as i32).abs()
        + (a[2] as i32 - b[2] as i32).abs()
}

fn median_rgb(samples: &mut [[u8; 3]]) -> [u8; 3] {
    if samples.is_empty() {
        return [251, 232, 172];
    }
    let mut rs: Vec<u8> = samples.iter().map(|p| p[0]).collect();
    let mut gs: Vec<u8> = samples.iter().map(|p| p[1]).collect();
    let mut bs: Vec<u8> = samples.iter().map(|p| p[2]).collect();
    rs.sort_unstable();
    gs.sort_unstable();
    bs.sort_unstable();
    let mid = samples.len() / 2;
    [rs[mid], gs[mid], bs[mid]]
}

/// Convert sRGB `[0..255]` to IEC 61966-2-1 CIELAB D65 `(L [0..100], a [-86..98], b [-108..95])`.
#[inline]
pub fn srgb_to_lab(rgb: [u8; 3]) -> [f32; 3] {
    #[inline]
    fn to_linear(v: u8) -> f32 {
        let c = v as f32 / 255.0;
        if c <= 0.04045 {
            c / 12.92
        } else {
            ((c + 0.055) / 1.055).powf(2.4)
        }
    }
    #[inline]
    fn lab_f(t: f32) -> f32 {
        const EPS: f32 = 216.0 / 24389.0; // (6/29)^3
        const KAPPA_INV: f32 = 1.0 / (3.0 * (6.0 / 29.0) * (6.0 / 29.0));
        if t > EPS {
            t.cbrt()
        } else {
            t * KAPPA_INV + 4.0 / 29.0
        }
    }

    let r = to_linear(rgb[0]);
    let g = to_linear(rgb[1]);
    let b = to_linear(rgb[2]);

    let x = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047;
    let y = 0.2126729 * r + 0.7151522 * g + 0.0721750 * b;
    let z = (0.0193339 * r + 0.119_192 * g + 0.9503041 * b) / 1.08883;

    let fx = lab_f(x);
    let fy = lab_f(y);
    let fz = lab_f(z);

    let l = 116.0 * fy - 16.0;
    let a = 500.0 * (fx - fy);
    let b_ch = 200.0 * (fy - fz);
    [l, a, b_ch]
}

#[inline]
fn quantize_lab(lab: [f32; 3]) -> [u8; 3] {
    [
        (lab[0] * 2.55).round().clamp(0.0, 255.0) as u8,
        (lab[1] + 128.0).round().clamp(0.0, 255.0) as u8,
        (lab[2] + 128.0).round().clamp(0.0, 255.0) as u8,
    ]
}

/// Area-average pool a foreground-masked CIELAB image onto a `(grid_w, grid_h)` grid.
fn pool_occ_and_lab(
    labs: &[[f32; 3]],
    mask: &[bool],
    src_w: usize,
    src_h: usize,
    grid_w: usize,
    grid_h: usize,
) -> (Vec<u8>, Vec<u8>) {
    let mut occ = Vec::with_capacity(grid_w * grid_h);
    let mut lab_out = Vec::with_capacity(grid_w * grid_h * 3);
    let sx_scale = src_w as f32 / grid_w as f32;
    let sy_scale = src_h as f32 / grid_h as f32;

    for gy in 0..grid_h {
        let sy0 = gy as f32 * sy_scale;
        let sy1 = (gy + 1) as f32 * sy_scale;
        let iy0 = sy0.floor() as usize;
        let iy1 = (sy1.ceil() as usize).min(src_h);

        for gx in 0..grid_w {
            let sx0 = gx as f32 * sx_scale;
            let sx1 = (gx + 1) as f32 * sx_scale;
            let ix0 = sx0.floor() as usize;
            let ix1 = (sx1.ceil() as usize).min(src_w);

            let mut w_total = 0.0f32;
            let mut w_fg = 0.0f32;
            let mut sum_l = 0.0f32;
            let mut sum_a = 0.0f32;
            let mut sum_b = 0.0f32;

            for y in iy0..iy1 {
                let wy = (sy1.min((y + 1) as f32) - sy0.max(y as f32)).max(0.0);
                if wy == 0.0 {
                    continue;
                }
                let row = y * src_w;
                for x in ix0..ix1 {
                    let wx = (sx1.min((x + 1) as f32) - sx0.max(x as f32)).max(0.0);
                    let w = wx * wy;
                    if w == 0.0 {
                        continue;
                    }
                    let idx = row + x;
                    w_total += w;
                    if mask[idx] {
                        w_fg += w;
                        sum_l += labs[idx][0] * w;
                        sum_a += labs[idx][1] * w;
                        sum_b += labs[idx][2] * w;
                    }
                }
            }

            let occ_f = if w_total > 0.0 { w_fg / w_total } else { 0.0 };
            occ.push((occ_f * 255.0).round().clamp(0.0, 255.0) as u8);
            if w_fg > 0.0 {
                let q = quantize_lab([sum_l / w_fg, sum_a / w_fg, sum_b / w_fg]);
                lab_out.extend_from_slice(&q);
            } else {
                lab_out.extend_from_slice(&[0, 128, 128]);
            }
        }
    }
    (occ, lab_out)
}

fn build_descriptor_from_masked(
    fish_id: u16,
    rgb: &[u8],
    mask: &[bool],
    w: usize,
    h: usize,
) -> Option<FishDescriptor> {
    if w == 0 || h == 0 || mask.len() != w * h || rgb.len() != w * h * 3 {
        return None;
    }

    let mut labs = Vec::with_capacity(w * h);
    let mut l_bins = [0u32; 8];
    let mut a_bins = [0u32; 8];
    let mut b_bins = [0u32; 8];
    let mut fg_count = 0u32;

    for (idx, &is_fg) in mask.iter().enumerate() {
        if is_fg {
            let lab = srgb_to_lab([rgb[idx * 3], rgb[idx * 3 + 1], rgb[idx * 3 + 2]]);
            labs.push(lab);
            fg_count += 1;
            let bl = ((lab[0] / 100.0) * 8.0).floor().clamp(0.0, 7.0) as usize;
            let ba = (((lab[1] + 86.0) / 184.0) * 8.0).floor().clamp(0.0, 7.0) as usize;
            let bb = (((lab[2] + 108.0) / 203.0) * 8.0).floor().clamp(0.0, 7.0) as usize;
            l_bins[bl] += 1;
            a_bins[ba] += 1;
            b_bins[bb] += 1;
        } else {
            labs.push([0.0, 0.0, 0.0]);
        }
    }
    if fg_count == 0 {
        return None;
    }

    let mut hist_lab = [0u8; 24];
    let inv = 255.0 / fg_count as f32;
    for i in 0..8 {
        hist_lab[i] = (l_bins[i] as f32 * inv).round().clamp(0.0, 255.0) as u8;
        hist_lab[8 + i] = (a_bins[i] as f32 * inv).round().clamp(0.0, 255.0) as u8;
        hist_lab[16 + i] = (b_bins[i] as f32 * inv).round().clamp(0.0, 255.0) as u8;
    }

    let (sil_vec, _) = pool_occ_and_lab(&labs, mask, w, h, 16, 8);
    let (_, lab8_vec) = pool_occ_and_lab(&labs, mask, w, h, 8, 4);
    let (fine_occ_vec, fine_lab_vec) = pool_occ_and_lab(&labs, mask, w, h, 24, 12);

    let mut sil_16x8 = [0u8; 128];
    let mut lab_8x4 = [0u8; 96];
    let mut fine_24x12_occ = [0u8; 288];
    let mut fine_24x12_lab = [0u8; 864];
    sil_16x8.copy_from_slice(&sil_vec);
    lab_8x4.copy_from_slice(&lab8_vec);
    fine_24x12_occ.copy_from_slice(&fine_occ_vec);
    fine_24x12_lab.copy_from_slice(&fine_lab_vec);

    let orig_aspect_milli = ((w as f32 / h as f32) * 1000.0)
        .round()
        .clamp(1.0, u16::MAX as f32) as u16;

    Some(FishDescriptor {
        fish_id,
        orig_aspect_milli,
        flags: 0,
        reserved: 0,
        sil_16x8,
        lab_8x4,
        hist_lab,
        fine_24x12_occ,
        fine_24x12_lab,
    })
}

/// Downsample `16×8` silhouette to `8×4` average occupancy for weighting `lab_8x4`.
#[inline]
fn sil_16x8_to_8x4(sil: &[u8; 128]) -> [f32; 32] {
    let mut out = [0.0f32; 32];
    for gy in 0..4 {
        for gx in 0..8 {
            let a = sil[(gy * 2) * 16 + gx * 2] as f32;
            let b = sil[(gy * 2) * 16 + gx * 2 + 1] as f32;
            let c = sil[(gy * 2 + 1) * 16 + gx * 2] as f32;
            let d = sil[(gy * 2 + 1) * 16 + gx * 2 + 1] as f32;
            out[gy * 8 + gx] = (a + b + c + d) / (4.0 * 255.0);
        }
    }
    out
}

/// Serialize a list of descriptors into an `FMD2` byte buffer.
pub fn encode_fmd2(descriptors: &[FishDescriptor]) -> Vec<u8> {
    let mut out = Vec::with_capacity(FMD2_HEADER_LEN + descriptors.len() * FMD2_RECORD_LEN);
    out.extend_from_slice(&FMD2_MAGIC);
    out.extend_from_slice(&FMD2_VERSION.to_le_bytes());
    out.extend_from_slice(&(descriptors.len() as u16).to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes()); // flags
    out.extend_from_slice(&[0u8; 4]); // reserved
    for desc in descriptors {
        desc.write_record(&mut out);
    }
    out
}

/// Deserialize an `FMD2` byte buffer into fish descriptors.
pub fn decode_fmd2(bytes: &[u8]) -> Result<Vec<FishDescriptor>, String> {
    if bytes.len() < FMD2_HEADER_LEN {
        return Err(format!(
            "FMD2 buffer too short: {} bytes (expected >= {FMD2_HEADER_LEN})",
            bytes.len()
        ));
    }
    if bytes[0..4] != FMD2_MAGIC {
        return Err(format!(
            "invalid FMD2 magic: {:?} (expected b\"FMD2\")",
            &bytes[0..4]
        ));
    }
    let version = u16::from_le_bytes([bytes[4], bytes[5]]);
    if version != FMD2_VERSION {
        return Err(format!(
            "unsupported FMD2 version: {version} (expected {FMD2_VERSION})"
        ));
    }
    let count = u16::from_le_bytes([bytes[6], bytes[7]]) as usize;
    let expected = FMD2_HEADER_LEN + count * FMD2_RECORD_LEN;
    if bytes.len() != expected {
        return Err(format!(
            "FMD2 size mismatch: got {} bytes, expected {expected} for {count} records",
            bytes.len()
        ));
    }
    let mut out = Vec::with_capacity(count);
    for i in 0..count {
        let start = FMD2_HEADER_LEN + i * FMD2_RECORD_LEN;
        out.push(FishDescriptor::read_record(
            &bytes[start..start + FMD2_RECORD_LEN],
        )?);
    }
    Ok(out)
}

/// Two-stage, aspect-ratio-invariant fish icon matcher backed by `FMD2` descriptors.
#[derive(Debug, Clone)]
pub struct IconMatcher {
    descriptors: Vec<FishDescriptor>,
    occ_8x4: Vec<[f32; 32]>,
}

impl IconMatcher {
    pub fn new(descriptors: Vec<FishDescriptor>) -> Self {
        let occ_8x4 = descriptors
            .iter()
            .map(|d| sil_16x8_to_8x4(&d.sil_16x8))
            .collect();
        Self {
            descriptors,
            occ_8x4,
        }
    }

    pub fn from_fmd2_file<P: AsRef<Path>>(path: P) -> Result<Self, String> {
        let bytes = fs::read(path.as_ref())
            .map_err(|e| format!("failed to read {}: {e}", path.as_ref().display()))?;
        Self::from_fmd2_bytes(&bytes)
    }

    pub fn from_fmd2_bytes(bytes: &[u8]) -> Result<Self, String> {
        Ok(Self::new(decode_fmd2(bytes)?))
    }

    pub fn descriptors(&self) -> &[FishDescriptor] {
        &self.descriptors
    }

    pub fn len(&self) -> usize {
        self.descriptors.len()
    }

    pub fn is_empty(&self) -> bool {
        self.descriptors.is_empty()
    }

    /// Match a query descriptor against all loaded descriptors using two-stage scoring:
    /// - Stage 1 (all fish): `d1 = 0.30 * sil_16x8 + 0.45 * lab_8x4 + 0.25 * hist_lab` -> Top-15
    /// - Stage 2 (Top-15): `24×12` masked CIELAB + `24×12` silhouette + soft aspect guard.
    pub fn match_top_k(&self, query: &FishDescriptor, k: usize) -> Vec<IconMatch> {
        if self.descriptors.is_empty() || k == 0 {
            return Vec::new();
        }
        let q_occ8 = sil_16x8_to_8x4(&query.sil_16x8);

        // Stage 1: coarse scan over all descriptors.
        let mut stage1: Vec<(usize, f32)> = Vec::with_capacity(self.descriptors.len());
        for (idx, cand) in self.descriptors.iter().enumerate() {
            let d_sil = l1_slice(&query.sil_16x8, &cand.sil_16x8) / (128.0 * 255.0);
            let d_lab =
                weighted_lab_dist_8x4(&query.lab_8x4, &q_occ8, &cand.lab_8x4, &self.occ_8x4[idx]);
            let d_hist = l1_slice(&query.hist_lab, &cand.hist_lab) / (6.0 * 255.0);
            let d1 = 0.30 * d_sil + 0.45 * d_lab + 0.25 * d_hist;
            stage1.push((idx, d1));
        }

        let top_n = 15.min(stage1.len());
        stage1.sort_by(|a, b| a.1.total_cmp(&b.1));
        stage1.truncate(top_n);

        // Stage 2: fine 24×12 masked CIELAB + silhouette refinement on Top-15.
        let q_asp = (query.orig_aspect_milli as f32).max(1.0);
        let mut stage2: Vec<IconMatch> = Vec::with_capacity(top_n);
        for (idx, d1) in stage1 {
            let cand = &self.descriptors[idx];
            let d_occ = l1_slice(&query.fine_24x12_occ, &cand.fine_24x12_occ) / (288.0 * 255.0);
            let d_lab_fine = weighted_lab_dist_24x12(
                &query.fine_24x12_lab,
                &query.fine_24x12_occ,
                &cand.fine_24x12_lab,
                &cand.fine_24x12_occ,
            );
            let d_hist = l1_slice(&query.hist_lab, &cand.hist_lab) / (6.0 * 255.0);

            // Soft aspect penalty only on extreme mismatches (zero penalty across 0.60x..1.65x).
            let c_asp = (cand.orig_aspect_milli as f32).max(1.0);
            let log_diff = (q_asp / c_asp).ln().abs();
            let d_aspect = if log_diff > 0.55 {
                (log_diff - 0.55) * 0.08
            } else {
                0.0
            };

            let d2 = 0.25 * d_occ + 0.58 * d_lab_fine + 0.17 * d_hist + d_aspect;
            let conf = (1.0 - d2 * 2.5).clamp(0.0, 1.0);
            stage2.push(IconMatch {
                fish_id: cand.fish_id,
                distance: d2,
                stage1_distance: d1,
                confidence: conf,
            });
        }

        stage2.sort_by(|a, b| a.distance.total_cmp(&b.distance));
        stage2.truncate(k.min(stage2.len()));
        stage2
    }

    pub fn match_best(&self, query: &FishDescriptor) -> Option<IconMatch> {
        self.match_top_k(query, 1).into_iter().next()
    }

    pub fn match_shop_slot(&self, slot: &RgbImage, k: usize) -> Vec<IconMatch> {
        match FishDescriptor::from_shop_slot(slot) {
            Some(q) => self.match_top_k(&q, k),
            None => Vec::new(),
        }
    }
}

#[inline]
fn l1_slice(a: &[u8], b: &[u8]) -> f32 {
    let mut sum = 0u32;
    for (&x, &y) in a.iter().zip(b.iter()) {
        sum += x.abs_diff(y) as u32;
    }
    sum as f32
}

#[inline]
fn weighted_lab_dist_8x4(
    q_lab: &[u8; 96],
    q_occ: &[f32; 32],
    c_lab: &[u8; 96],
    c_occ: &[f32; 32],
) -> f32 {
    let mut w_sum = 0.0f32;
    let mut d_sum = 0.0f32;
    for i in 0..32 {
        let w = q_occ[i].min(c_occ[i]);
        if w <= 0.05 {
            continue;
        }
        let off = i * 3;
        let dl = (q_lab[off] as f32 - c_lab[off] as f32) / 2.55;
        let da = q_lab[off + 1] as f32 - c_lab[off + 1] as f32;
        let db = q_lab[off + 2] as f32 - c_lab[off + 2] as f32;
        let de = (dl * dl + da * da + db * db).sqrt() / 100.0;
        d_sum += w * de;
        w_sum += w;
    }
    if w_sum > 0.0 {
        (d_sum / w_sum).clamp(0.0, 1.5)
    } else {
        1.0
    }
}

#[inline]
fn weighted_lab_dist_24x12(
    q_lab: &[u8; 864],
    q_occ: &[u8; 288],
    c_lab: &[u8; 864],
    c_occ: &[u8; 288],
) -> f32 {
    let mut w_sum = 0.0f32;
    let mut d_sum = 0.0f32;
    for i in 0..288 {
        let qo = q_occ[i] as f32 / 255.0;
        let co = c_occ[i] as f32 / 255.0;
        let w = qo.min(co);
        if w <= 0.12 {
            continue;
        }
        let off = i * 3;
        let dl = (q_lab[off] as f32 - c_lab[off] as f32) / 2.55;
        let da = q_lab[off + 1] as f32 - c_lab[off + 1] as f32;
        let db = q_lab[off + 2] as f32 - c_lab[off + 2] as f32;
        let de = (dl * dl + da * da + db * db).sqrt() / 100.0;
        d_sum += w * de;
        w_sum += w;
    }
    if w_sum > 0.0 {
        (d_sum / w_sum).clamp(0.0, 1.5)
    } else {
        1.0
    }
}

/// [`FishRecognizer`] adapter backed by [`IconMatcher`].
pub struct IconMatcherRecognizer {
    matcher: IconMatcher,
}

impl IconMatcherRecognizer {
    pub fn new(matcher: IconMatcher) -> Self {
        Self { matcher }
    }

    pub fn from_fmd2_file<P: AsRef<Path>>(path: P) -> Result<Self, String> {
        Ok(Self::new(IconMatcher::from_fmd2_file(path)?))
    }

    pub fn matcher(&self) -> &IconMatcher {
        &self.matcher
    }
}

impl FishRecognizer for IconMatcherRecognizer {
    fn name(&self) -> &'static str {
        "icon-matcher-fmd2"
    }

    fn recognize_rows(&self, frame: &RgbImage, rows: &[DetectedRow]) -> Vec<RowPrediction> {
        rows.iter()
            .map(|row| {
                let slot = frame.crop(row.icon_rect);
                let best = self.matcher.match_shop_slot(&slot, 1).into_iter().next();
                let count = crate::shop::row_ocr::recognize_count(frame, row);
                let price = crate::shop::row_ocr::recognize_price(frame, row.price_rect);
                match best {
                    Some(m) => RowPrediction {
                        row_index: row.index,
                        fish_id: Some(m.fish_id),
                        raw_text: format!("icon_dist={:.4}", m.distance),
                        confidence: m.confidence,
                        count,
                        shiny: false,
                        price,
                    },
                    None => RowPrediction {
                        row_index: row.index,
                        fish_id: None,
                        raw_text: String::new(),
                        confidence: 0.0,
                        count,
                        shiny: false,
                        price,
                    },
                }
            })
            .collect()
    }
}
