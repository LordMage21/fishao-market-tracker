//! Pure-Rust, fixed-frame fish icon matcher (`FMD3`).
//!
//! Reads the `FMD3` binary descriptor format produced by
//! `scripts/capture_fish_icons.py`:
//! - Header (16 B, little-endian): `magic = b"FMD3"`, `version: u16 = 3`,
//!   `count: u16`, `flags: u32`, `reserved: [u8; 4]`.
//! - Per record (1600 B fixed): `fish_id: u16`, `src_aspect_milli: u16`,
//!   `flags: u16`, `reserved: u16`, `occ_32x12: [u8; 384]`,
//!   `lab_32x12: [u8; 1152]`, `joint_ab: [u8; 48]`, `hist_l: [u8; 8]`.
//!
//! Both references and shop queries are measured in the *same fixed frame*
//! (the game's icon box inside a row, see `segment.rs`): no tight crop and no
//! stretch-to-grid, so silhouette length and thickness stay comparable. Colours
//! come from the eroded, background-distant "core" of the fish so antialiased
//! card edges, shadows and white sheen do not dominate thin fish icons.
//! The colour descriptor is a joint a*×b* histogram (which hues coexist), not
//! three independent marginal histograms.

use std::collections::VecDeque;
use std::fs;
use std::path::Path;

use crate::shop::image::{RgbImage, RgbaImage};

pub const FMD3_MAGIC: [u8; 4] = *b"FMD3";
pub const FMD3_VERSION: u16 = 3;
pub const FMD3_HEADER_LEN: usize = 16;
pub const FMD3_RECORD_LEN: usize = 1600;

pub const GRID_W: usize = 32;
pub const GRID_H: usize = 12;
pub const GRID_CELLS: usize = GRID_W * GRID_H;
pub const JOINT_AB_BINS: usize = 48; // 6 a* bins × 8 b* bins
pub const HIST_L_BINS: usize = 8;

const COARSE_W: usize = 16;
const COARSE_H: usize = 6;
const COARSE_CELLS: usize = COARSE_W * COARSE_H;

/// Fixed-size `FMD3` visual descriptor for a single fish species (1600 bytes on disk).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct FishDescriptor {
    pub fish_id: u16,
    /// Aspect ratio of the source sprite (diagnostic only; matching uses fixed frame).
    pub src_aspect_milli: u16,
    pub flags: u16,
    pub reserved: u16,
    pub occ_32x12: [u8; GRID_CELLS],
    pub lab_32x12: [u8; GRID_CELLS * 3],
    pub joint_ab: [u8; JOINT_AB_BINS],
    pub hist_l: [u8; HIST_L_BINS],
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
    /// Serialize this descriptor into its exact 1600-byte little-endian `FMD3` record.
    pub fn write_record(&self, out: &mut Vec<u8>) {
        out.extend_from_slice(&self.fish_id.to_le_bytes());
        out.extend_from_slice(&self.src_aspect_milli.to_le_bytes());
        out.extend_from_slice(&self.flags.to_le_bytes());
        out.extend_from_slice(&self.reserved.to_le_bytes());
        out.extend_from_slice(&self.occ_32x12);
        out.extend_from_slice(&self.lab_32x12);
        out.extend_from_slice(&self.joint_ab);
        out.extend_from_slice(&self.hist_l);
    }

    /// Deserialize a single 1600-byte little-endian `FMD3` record.
    pub fn read_record(bytes: &[u8]) -> Result<Self, String> {
        if bytes.len() != FMD3_RECORD_LEN {
            return Err(format!(
                "invalid FMD3 record length: got {}, expected {FMD3_RECORD_LEN}",
                bytes.len()
            ));
        }
        let fish_id = u16::from_le_bytes([bytes[0], bytes[1]]);
        let src_aspect_milli = u16::from_le_bytes([bytes[2], bytes[3]]);
        let flags = u16::from_le_bytes([bytes[4], bytes[5]]);
        let reserved = u16::from_le_bytes([bytes[6], bytes[7]]);
        let mut occ_32x12 = [0u8; GRID_CELLS];
        let mut lab_32x12 = [0u8; GRID_CELLS * 3];
        let mut joint_ab = [0u8; JOINT_AB_BINS];
        let mut hist_l = [0u8; HIST_L_BINS];
        occ_32x12.copy_from_slice(&bytes[8..8 + GRID_CELLS]);
        let lab_start = 8 + GRID_CELLS;
        lab_32x12.copy_from_slice(&bytes[lab_start..lab_start + GRID_CELLS * 3]);
        let joint_start = lab_start + GRID_CELLS * 3;
        joint_ab.copy_from_slice(&bytes[joint_start..joint_start + JOINT_AB_BINS]);
        let hist_start = joint_start + JOINT_AB_BINS;
        hist_l.copy_from_slice(&bytes[hist_start..hist_start + HIST_L_BINS]);
        Ok(Self {
            fish_id,
            src_aspect_milli,
            flags,
            reserved,
            occ_32x12,
            lab_32x12,
            joint_ab,
            hist_l,
        })
    }

    /// Build a reference descriptor from a tightly-cropped RGBA sprite (e.g. Wiki PNG).
    ///
    /// The sprite is fitted into the fixed frame with its aspect ratio preserved
    /// and centred, exactly how the game draws it inside a shop row.
    pub fn from_rgba(fish_id: u16, rgba: &RgbaImage, alpha_threshold: u8) -> Option<Self> {
        let w = rgba.width as usize;
        let h = rgba.height as usize;
        if w == 0 || h == 0 {
            return None;
        }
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
        let aspect = cw as f32 / ch as f32;
        let frame_aspect = GRID_W as f32 / GRID_H as f32;
        let (nw, nh) = if aspect >= frame_aspect {
            (GRID_W, ((GRID_W as f32 / aspect).round() as usize).max(1))
        } else {
            (((GRID_H as f32 * aspect).round() as usize).max(1), GRID_H)
        };
        let ox = (GRID_W - nw) / 2;
        let oy = (GRID_H - nh) / 2;

        // Pool the tight sprite onto the fitted nw×nh sub-grid.
        let mut sub_occ = vec![0u8; nw * nh];
        let mut sub_lab = vec![[0u8; 3]; nw * nh];
        let sx_scale = cw as f32 / nw as f32;
        let sy_scale = ch as f32 / nh as f32;
        for gy in 0..nh {
            let sy0 = gy as f32 * sy_scale;
            let sy1 = (gy + 1) as f32 * sy_scale;
            let iy0 = sy0.floor() as usize;
            let iy1 = (sy1.ceil() as usize).min(ch);
            for gx in 0..nw {
                let sx0 = gx as f32 * sx_scale;
                let sx1 = (gx + 1) as f32 * sx_scale;
                let ix0 = sx0.floor() as usize;
                let ix1 = (sx1.ceil() as usize).min(cw);
                let mut w_total = 0.0f32;
                let mut w_fg = 0.0f32;
                let mut sum = [0.0f32; 3];
                for y in iy0..iy1 {
                    let wy = (sy1.min((y + 1) as f32) - sy0.max(y as f32)).max(0.0);
                    if wy == 0.0 {
                        continue;
                    }
                    for x in ix0..ix1 {
                        let wx = (sx1.min((x + 1) as f32) - sx0.max(x as f32)).max(0.0);
                        let weight = wx * wy;
                        if weight == 0.0 {
                            continue;
                        }
                        w_total += weight;
                        let i = ((min_y + y) * w + min_x + x) * 4;
                        let a = rgba.data[i + 3];
                        if a > alpha_threshold {
                            let aw = weight * (a as f32 / 255.0);
                            w_fg += aw;
                            let lab =
                                srgb_to_lab([rgba.data[i], rgba.data[i + 1], rgba.data[i + 2]]);
                            sum[0] += lab[0] * aw;
                            sum[1] += lab[1] * aw;
                            sum[2] += lab[2] * aw;
                        }
                    }
                }
                let idx = gy * nw + gx;
                sub_occ[idx] = if w_total > 0.0 {
                    ((w_fg / w_total).clamp(0.0, 1.0) * 255.0).round() as u8
                } else {
                    0
                };
                sub_lab[idx] = if w_fg > 0.0 {
                    quantize_lab([sum[0] / w_fg, sum[1] / w_fg, sum[2] / w_fg])
                } else {
                    [0, 128, 128]
                };
            }
        }

        let mut occ = [0u8; GRID_CELLS];
        let mut lab = [[0u8; 3]; GRID_CELLS];
        for y in 0..GRID_H {
            for x in 0..GRID_W {
                lab[y * GRID_W + x] = [0, 128, 128];
            }
        }
        for gy in 0..nh {
            for gx in 0..nw {
                let src = gy * nw + gx;
                let dst = (oy + gy) * GRID_W + ox + gx;
                occ[dst] = sub_occ[src];
                lab[dst] = sub_lab[src];
            }
        }

        // Joint a*×b* histogram and L histogram from the opaque sprite pixels.
        let mut joint_w = [0.0f32; JOINT_AB_BINS];
        let mut hist_w = [0.0f32; HIST_L_BINS];
        let mut total_w = 0.0f32;
        for y in min_y..=max_y {
            for x in min_x..=max_x {
                let i = (y * w + x) * 4;
                let a = rgba.data[i + 3];
                if a <= alpha_threshold {
                    continue;
                }
                let weight = a as f32 / 255.0;
                let l = srgb_to_lab([rgba.data[i], rgba.data[i + 1], rgba.data[i + 2]]);
                let (ia, ib) = ab_bins(l[1], l[2]);
                joint_w[ib * 6 + ia] += weight;
                let lb = ((l[0] / 100.0) * 8.0).floor().clamp(0.0, 7.0) as usize;
                hist_w[lb] += weight;
                total_w += weight;
            }
        }
        let mut joint_ab = [0u8; JOINT_AB_BINS];
        let mut hist_l = [0u8; HIST_L_BINS];
        if total_w > 0.0 {
            for i in 0..JOINT_AB_BINS {
                joint_ab[i] = ((joint_w[i] / total_w).clamp(0.0, 1.0) * 255.0).round() as u8;
            }
            for i in 0..HIST_L_BINS {
                hist_l[i] = ((hist_w[i] / total_w).clamp(0.0, 1.0) * 255.0).round() as u8;
            }
        }

        Some(Self {
            fish_id,
            src_aspect_milli: ((aspect * 1000.0).round().clamp(1.0, u16::MAX as f32) as u16),
            flags: 0,
            reserved: 0,
            occ_32x12: occ,
            lab_32x12: flatten_lab(&lab),
            joint_ab,
            hist_l,
        })
    }

    /// Extract a query descriptor from the fixed icon frame of a shop row.
    ///
    /// Background is flood-filled from the frame border; the largest 4-connected
    /// foreground component is kept. Occupancy covers the whole fixed frame (no
    /// tight crop). Colours are pooled from the eroded "core" of the mask whose
    /// pixels are clearly distinct from the cream card background.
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

        // Per-row card background: use the full-row median when the row is mostly
        // card (clean), and linearly interpolate over rows covered by the fish.
        //
        // Old code sampled only 3 px at the left/right edges and fell back to the
        // global median when a fish touched an edge. The card has a vertical
        // gradient, so the global median differs from top/bottom rows by more
        // than the flood-fill threshold: cream bands stayed in the mask and merged
        // with long fish (shark/pipefish/seadragon), depending on row position.
        let mut row_fit: Vec<Option<[u8; 3]>> = vec![None; h];
        let mut row_samples = Vec::with_capacity(w);
        for (y, fit) in row_fit.iter_mut().enumerate() {
            row_samples.clear();
            for x in 0..w {
                row_samples.push(slot_px(slot, x, y));
            }
            let cand = median_rgb(&mut row_samples);
            if l1_rgb(cand, global_bg) < 90 {
                *fit = Some(cand);
            }
        }
        let known: Vec<usize> = row_fit
            .iter()
            .enumerate()
            .filter_map(|(y, v)| v.map(|_| y))
            .collect();
        let mut row_bg = vec![global_bg; h];
        for (y, bg_out) in row_bg.iter_mut().enumerate() {
            if let Some(c) = row_fit[y] {
                *bg_out = c;
                continue;
            }
            let prev = known.iter().copied().rev().find(|&k| k < y);
            let next = known.iter().copied().find(|&k| k > y);
            *bg_out = match (prev, next) {
                (Some(p), Some(n)) => {
                    let t = (y - p) as f32 / (n - p) as f32;
                    let a = row_fit[p].unwrap_or(global_bg);
                    let b = row_fit[n].unwrap_or(global_bg);
                    [
                        (a[0] as f32 * (1.0 - t) + b[0] as f32 * t).round() as u8,
                        (a[1] as f32 * (1.0 - t) + b[1] as f32 * t).round() as u8,
                        (a[2] as f32 * (1.0 - t) + b[2] as f32 * t).round() as u8,
                    ]
                }
                (Some(p), None) => row_fit[p].unwrap_or(global_bg),
                (None, Some(n)) => row_fit[n].unwrap_or(global_bg),
                (None, None) => global_bg,
            };
        }

        // 4-connected BFS flood fill from frame borders (`L1(px, row_bg[y]) < 36`).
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

        let mut mask = vec![false; total];
        for (idx, &id) in comp_id.iter().enumerate() {
            mask[idx] = id == best_id;
        }

        // Core = mask eroded by 4-neighbours AND clearly different from card background.
        let mut core = vec![false; total];
        let mut any_core = false;
        for (y, bg_row) in row_bg.iter().enumerate() {
            for x in 0..w {
                let idx = y * w + x;
                if !mask[idx] {
                    continue;
                }
                let interior = (x > 0 && mask[idx - 1])
                    && (x + 1 < w && mask[idx + 1])
                    && (y > 0 && mask[idx - w])
                    && (y + 1 < h && mask[idx + w]);
                if interior && l1_rgb(slot_px(slot, x, y), *bg_row) >= 80 {
                    core[idx] = true;
                    any_core = true;
                }
            }
        }
        if !any_core {
            core.copy_from_slice(&mask);
        }

        // Cache per-pixel Lab values (foreground only) for pooling.
        let mut labs = vec![[0.0f32; 3]; total];
        for y in 0..h {
            for x in 0..w {
                let idx = y * w + x;
                if mask[idx] {
                    labs[idx] = srgb_to_lab(slot_px(slot, x, y));
                }
            }
        }

        // Pool occupancy over the WHOLE fixed frame; colours from core with per-cell fallback.
        let mut occ = [0u8; GRID_CELLS];
        let mut lab = [[0u8; 3]; GRID_CELLS];
        let sx_scale = w as f32 / GRID_W as f32;
        let sy_scale = h as f32 / GRID_H as f32;
        for gy in 0..GRID_H {
            let sy0 = gy as f32 * sy_scale;
            let sy1 = (gy + 1) as f32 * sy_scale;
            let iy0 = sy0.floor() as usize;
            let iy1 = (sy1.ceil() as usize).min(h);
            for gx in 0..GRID_W {
                let sx0 = gx as f32 * sx_scale;
                let sx1 = (gx + 1) as f32 * sx_scale;
                let ix0 = sx0.floor() as usize;
                let ix1 = (sx1.ceil() as usize).min(w);
                let mut w_total = 0.0f32;
                let mut w_fg = 0.0f32;
                let mut w_core = 0.0f32;
                let mut sum = [0.0f32; 3];
                for y in iy0..iy1 {
                    let wy = (sy1.min((y + 1) as f32) - sy0.max(y as f32)).max(0.0);
                    if wy == 0.0 {
                        continue;
                    }
                    for x in ix0..ix1 {
                        let wx = (sx1.min((x + 1) as f32) - sx0.max(x as f32)).max(0.0);
                        let weight = wx * wy;
                        if weight == 0.0 {
                            continue;
                        }
                        w_total += weight;
                        let idx = y * w + x;
                        if mask[idx] {
                            w_fg += weight;
                        }
                        if core[idx] {
                            w_core += weight;
                            sum[0] += labs[idx][0] * weight;
                            sum[1] += labs[idx][1] * weight;
                            sum[2] += labs[idx][2] * weight;
                        }
                    }
                }
                // Sparse cell without core pixels: fall back to full mask colours.
                if w_core == 0.0 && w_fg > 0.0 {
                    for y in iy0..iy1 {
                        let wy = (sy1.min((y + 1) as f32) - sy0.max(y as f32)).max(0.0);
                        if wy == 0.0 {
                            continue;
                        }
                        for x in ix0..ix1 {
                            let wx = (sx1.min((x + 1) as f32) - sx0.max(x as f32)).max(0.0);
                            let weight = wx * wy;
                            if weight == 0.0 {
                                continue;
                            }
                            let idx = y * w + x;
                            if mask[idx] {
                                w_core += weight;
                                sum[0] += labs[idx][0] * weight;
                                sum[1] += labs[idx][1] * weight;
                                sum[2] += labs[idx][2] * weight;
                            }
                        }
                    }
                }
                let cell = gy * GRID_W + gx;
                occ[cell] = if w_total > 0.0 {
                    ((w_fg / w_total).clamp(0.0, 1.0) * 255.0).round() as u8
                } else {
                    0
                };
                lab[cell] = if w_core > 0.0 {
                    quantize_lab([sum[0] / w_core, sum[1] / w_core, sum[2] / w_core])
                } else {
                    [0, 128, 128]
                };
            }
        }

        // Joint a*×b* and L histograms from core pixels (fallback already applied to core).
        let mut joint_w = [0.0f32; JOINT_AB_BINS];
        let mut hist_w = [0.0f32; HIST_L_BINS];
        let mut total_w = 0.0f32;
        for y in 0..h {
            for x in 0..w {
                let idx = y * w + x;
                if !core[idx] {
                    continue;
                }
                let l = labs[idx];
                let (ia, ib) = ab_bins(l[1], l[2]);
                joint_w[ib * 6 + ia] += 1.0;
                let lb = ((l[0] / 100.0) * 8.0).floor().clamp(0.0, 7.0) as usize;
                hist_w[lb] += 1.0;
                total_w += 1.0;
            }
        }
        let mut joint_ab = [0u8; JOINT_AB_BINS];
        let mut hist_l = [0u8; HIST_L_BINS];
        if total_w > 0.0 {
            for i in 0..JOINT_AB_BINS {
                joint_ab[i] = ((joint_w[i] / total_w).clamp(0.0, 1.0) * 255.0).round() as u8;
            }
            for i in 0..HIST_L_BINS {
                hist_l[i] = ((hist_w[i] / total_w).clamp(0.0, 1.0) * 255.0).round() as u8;
            }
        }

        Some(Self {
            fish_id: 0,
            src_aspect_milli: 0,
            flags: 0,
            reserved: 0,
            occ_32x12: occ,
            lab_32x12: flatten_lab(&lab),
            joint_ab,
            hist_l,
        })
    }
}

#[inline]
fn flatten_lab(lab: &[[u8; 3]; GRID_CELLS]) -> [u8; GRID_CELLS * 3] {
    let mut out = [0u8; GRID_CELLS * 3];
    for (i, px) in lab.iter().enumerate() {
        out[i * 3] = px[0];
        out[i * 3 + 1] = px[1];
        out[i * 3 + 2] = px[2];
    }
    out
}

/// Bin Lab a*/b* into the joint 6×8 hue histogram (consistent with Python generator).
#[inline]
fn ab_bins(a: f32, b: f32) -> (usize, usize) {
    let ia = (((a + 86.0) / 184.0) * 6.0).floor().clamp(0.0, 5.0) as usize;
    let ib = (((b + 108.0) / 203.0) * 8.0).floor().clamp(0.0, 7.0) as usize;
    (ia, ib)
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

    [116.0 * fy - 16.0, 500.0 * (fx - fy), 200.0 * (fy - fz)]
}

#[inline]
fn quantize_lab(lab: [f32; 3]) -> [u8; 3] {
    [
        (lab[0] * 2.55).round().clamp(0.0, 255.0) as u8,
        (lab[1] + 128.0).round().clamp(0.0, 255.0) as u8,
        (lab[2] + 128.0).round().clamp(0.0, 255.0) as u8,
    ]
}

/// Serialize a list of descriptors into an `FMD3` byte buffer.
pub fn encode_fmd3(descriptors: &[FishDescriptor]) -> Vec<u8> {
    let mut out = Vec::with_capacity(FMD3_HEADER_LEN + descriptors.len() * FMD3_RECORD_LEN);
    out.extend_from_slice(&FMD3_MAGIC);
    out.extend_from_slice(&FMD3_VERSION.to_le_bytes());
    out.extend_from_slice(&(descriptors.len() as u16).to_le_bytes());
    out.extend_from_slice(&0u32.to_le_bytes()); // flags
    out.extend_from_slice(&[0u8; 4]); // reserved
    for desc in descriptors {
        desc.write_record(&mut out);
    }
    out
}

/// Deserialize an `FMD3` byte buffer.
pub fn decode_fmd3(bytes: &[u8]) -> Result<Vec<FishDescriptor>, String> {
    if bytes.len() < FMD3_HEADER_LEN {
        return Err(format!(
            "FMD3 buffer too short: {} bytes (expected >= {FMD3_HEADER_LEN})",
            bytes.len()
        ));
    }
    if bytes[0..4] != FMD3_MAGIC {
        return Err(format!(
            "invalid FMD3 magic: {:?} (expected b\"FMD3\"; regenerate fish_icon_descriptors.bin)",
            &bytes[0..4]
        ));
    }
    let version = u16::from_le_bytes([bytes[4], bytes[5]]);
    if version != FMD3_VERSION {
        return Err(format!(
            "unsupported FMD3 version: {version} (expected {FMD3_VERSION}; regenerate fish_icon_descriptors.bin)"
        ));
    }
    let count = u16::from_le_bytes([bytes[6], bytes[7]]) as usize;
    let expected = FMD3_HEADER_LEN + count * FMD3_RECORD_LEN;
    if bytes.len() != expected {
        return Err(format!(
            "FMD3 size mismatch: got {} bytes, expected {expected} for {count} records",
            bytes.len()
        ));
    }
    let mut out = Vec::with_capacity(count);
    for i in 0..count {
        let start = FMD3_HEADER_LEN + i * FMD3_RECORD_LEN;
        out.push(FishDescriptor::read_record(
            &bytes[start..start + FMD3_RECORD_LEN],
        )?);
    }
    Ok(out)
}

/// Two-stage fixed-frame fish icon matcher backed by `FMD3` descriptors.
#[derive(Debug, Clone)]
pub struct IconMatcher {
    descriptors: Vec<FishDescriptor>,
    coarse_occ: Vec<[u8; COARSE_CELLS]>,
}

fn coarse_occ_16x6(occ: &[u8; GRID_CELLS]) -> [u8; COARSE_CELLS] {
    let mut out = [0u8; COARSE_CELLS];
    for gy in 0..COARSE_H {
        for gx in 0..COARSE_W {
            let mut sum = 0u32;
            for dy in 0..2 {
                for dx in 0..2 {
                    sum += occ[(gy * 2 + dy) * GRID_W + gx * 2 + dx] as u32;
                }
            }
            out[gy * COARSE_W + gx] = ((sum + 2) / 4) as u8;
        }
    }
    out
}

impl IconMatcher {
    pub fn new(descriptors: Vec<FishDescriptor>) -> Self {
        let coarse_occ = descriptors
            .iter()
            .map(|d| coarse_occ_16x6(&d.occ_32x12))
            .collect();
        Self {
            descriptors,
            coarse_occ,
        }
    }

    pub fn from_fmd3_file<P: AsRef<Path>>(path: P) -> Result<Self, String> {
        let bytes = fs::read(path.as_ref())
            .map_err(|e| format!("failed to read {}: {e}", path.as_ref().display()))?;
        Self::from_fmd3_bytes(&bytes)
    }

    pub fn from_fmd3_bytes(bytes: &[u8]) -> Result<Self, String> {
        Ok(Self::new(decode_fmd3(bytes)?))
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
    /// - Stage 1 (all fish): coarse 16×6 occupancy + joint a*×b* + L histogram -> Top-64.
    /// - Stage 2 (Top-64): fixed-frame 32×12 occupancy + weighted Lab + joint a*×b* + L histogram.
    ///
    /// The candidate pool is deliberately wider than the old Top-24: slender fish with
    /// slightly degraded occupancy (e.g. pipefish) can land around rank 30 in the coarse
    /// pass while still winning cleanly once the fine Lab/joint features are scored.
    pub fn match_top_k(&self, query: &FishDescriptor, k: usize) -> Vec<IconMatch> {
        if self.descriptors.is_empty() || k == 0 {
            return Vec::new();
        }
        let q_coarse = coarse_occ_16x6(&query.occ_32x12);

        let mut stage1: Vec<(usize, f32)> = Vec::with_capacity(self.descriptors.len());
        for (idx, cand) in self.descriptors.iter().enumerate() {
            let d_occ = l1_slice(&q_coarse, &self.coarse_occ[idx]) / (COARSE_CELLS as f32 * 255.0);
            let d_joint =
                l1_slice(&query.joint_ab, &cand.joint_ab) / (JOINT_AB_BINS as f32 * 255.0);
            let d_hist = l1_slice(&query.hist_l, &cand.hist_l) / (HIST_L_BINS as f32 * 255.0);
            let d1 = 0.50 * d_occ + 0.35 * d_joint + 0.15 * d_hist;
            stage1.push((idx, d1));
        }

        let top_n = 64.min(stage1.len());
        stage1.sort_by(|a, b| a.1.total_cmp(&b.1));
        stage1.truncate(top_n);

        let mut stage2: Vec<IconMatch> = Vec::with_capacity(top_n);
        for (idx, d1) in stage1 {
            let cand = &self.descriptors[idx];
            let d_occ = l1_slice(&query.occ_32x12, &cand.occ_32x12) / (GRID_CELLS as f32 * 255.0);
            let d_lab = weighted_lab_dist(
                &query.lab_32x12,
                &query.occ_32x12,
                &cand.lab_32x12,
                &cand.occ_32x12,
            );
            let d_joint =
                l1_slice(&query.joint_ab, &cand.joint_ab) / (JOINT_AB_BINS as f32 * 255.0);
            let d_hist = l1_slice(&query.hist_l, &cand.hist_l) / (HIST_L_BINS as f32 * 255.0);
            let d2 = 0.30 * d_occ + 0.30 * d_lab + 0.30 * d_joint + 0.10 * d_hist;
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

/// Occupancy-weighted Lab distance over the fixed frame; cells present in both masks only.
#[inline]
fn weighted_lab_dist(q_lab: &[u8], q_occ: &[u8], c_lab: &[u8], c_occ: &[u8]) -> f32 {
    let mut w_sum = 0.0f32;
    let mut d_sum = 0.0f32;
    for i in 0..GRID_CELLS {
        let w = (q_occ[i] as f32 / 255.0).min(c_occ[i] as f32 / 255.0);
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
