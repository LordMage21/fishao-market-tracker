//! Pure-Rust image buffer utilities and anti-aliased text isolation masks.
//!
//! No OpenCV is used anywhere.

use std::fs::File;
use std::io::BufReader;
use std::path::Path;

use crate::capture::Rect;

/// Tightly-packed 8-bit RGB image buffer (`width * height * 3` bytes).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RgbImage {
    pub width: u32,
    pub height: u32,
    pub data: Vec<u8>,
}

/// Tightly-packed 8-bit RGBA image buffer (`width * height * 4` bytes).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct RgbaImage {
    pub width: u32,
    pub height: u32,
    pub data: Vec<u8>,
}

/// Parameters controlling [`soft_rgb_yellow_with_params`].
#[derive(Debug, Clone, Copy)]
pub struct YellowMaskParams {
    /// Lower cutoff for yellow brightness `min(R, G)`.
    /// Pixels at or below this value (e.g. dark brown outline `RGB(85,45,0)`) map to 0.
    pub yb_low: f32,
    /// Upper cutoff where yellow brightness reaches full opacity.
    pub yb_high: f32,
    /// Lower cutoff for yellow chroma excess `min(R, G) - B`.
    /// Excludes cream/white background (`RGB(248,241,224)` has excess ~17).
    pub ye_low: f32,
    /// Upper cutoff where yellow chroma excess reaches full opacity.
    pub ye_high: f32,
    /// Horizontal white padding around the output strip (pixels).
    pub pad_x: u32,
    /// Vertical white padding around the output strip (pixels).
    pub pad_y: u32,
    /// Optional binary/gamma exponent (<1.0 thickens strokes, >1.0 thins strokes).
    pub gamma: f32,
}

impl Default for YellowMaskParams {
    fn default() -> Self {
        Self {
            // Game yellow fill is ~(255,210,0), dark brown outline is ~(85,45,0).
            // Keeping yb_low=90 preserves rounded leading strokes ('O', 'Ú', 'P')
            // while completely rejecting the dark outline (yb ~ 45).
            yb_low: 90.0,
            yb_high: 185.0,
            ye_low: 55.0,
            ye_high: 145.0,
            pad_x: 6,
            pad_y: 4,
            gamma: 0.85,
        }
    }
}

impl RgbImage {
    pub fn new(width: u32, height: u32, data: Vec<u8>) -> Result<Self, String> {
        let expected = (width as usize)
            .checked_mul(height as usize)
            .and_then(|n| n.checked_mul(3))
            .ok_or_else(|| "RGB image dimensions overflow".to_owned())?;
        if data.len() != expected {
            return Err(format!(
                "RGB buffer length mismatch: got {}, expected {expected} ({width}x{height}x3)",
                data.len()
            ));
        }
        Ok(Self {
            width,
            height,
            data,
        })
    }

    pub fn filled(width: u32, height: u32, rgb: [u8; 3]) -> Self {
        let pixels = width as usize * height as usize;
        let mut data = Vec::with_capacity(pixels * 3);
        for _ in 0..pixels {
            data.extend_from_slice(&rgb);
        }
        Self {
            width,
            height,
            data,
        }
    }

    #[inline]
    pub fn is_empty(&self) -> bool {
        self.width == 0 || self.height == 0
    }

    #[inline]
    pub fn pixel(&self, x: u32, y: u32) -> [u8; 3] {
        let idx = (y as usize * self.width as usize + x as usize) * 3;
        [self.data[idx], self.data[idx + 1], self.data[idx + 2]]
    }

    #[inline]
    pub fn set_pixel(&mut self, x: u32, y: u32, rgb: [u8; 3]) {
        let idx = (y as usize * self.width as usize + x as usize) * 3;
        self.data[idx] = rgb[0];
        self.data[idx + 1] = rgb[1];
        self.data[idx + 2] = rgb[2];
    }

    /// Crop a rectangle clamped to image bounds.
    pub fn crop(&self, rect: Rect) -> RgbImage {
        let iw = self.width as i64;
        let ih = self.height as i64;
        let x0 = (rect.x as i64).clamp(0, iw) as u32;
        let y0 = (rect.y as i64).clamp(0, ih) as u32;
        let x1 = rect.right().clamp(x0 as i64, iw) as u32;
        let y1 = rect.bottom().clamp(y0 as i64, ih) as u32;
        let cw = x1 - x0;
        let ch = y1 - y0;
        if cw == 0 || ch == 0 {
            return RgbImage {
                width: 0,
                height: 0,
                data: Vec::new(),
            };
        }
        let mut out = Vec::with_capacity(cw as usize * ch as usize * 3);
        let row_bytes = cw as usize * 3;
        let src_stride = self.width as usize * 3;
        for y in y0..y1 {
            let start = y as usize * src_stride + x0 as usize * 3;
            out.extend_from_slice(&self.data[start..start + row_bytes]);
        }
        RgbImage {
            width: cw,
            height: ch,
            data: out,
        }
    }

    /// Pad the image on left/right/top/bottom with a constant RGB color.
    pub fn pad(&self, pad_x: u32, pad_y: u32, fill: [u8; 3]) -> RgbImage {
        if pad_x == 0 && pad_y == 0 {
            return self.clone();
        }
        let nw = self.width + pad_x * 2;
        let nh = self.height + pad_y * 2;
        let mut out = RgbImage::filled(nw, nh, fill);
        let src_stride = self.width as usize * 3;
        let dst_stride = nw as usize * 3;
        for y in 0..self.height {
            let src_start = y as usize * src_stride;
            let dst_start = (y + pad_y) as usize * dst_stride + pad_x as usize * 3;
            out.data[dst_start..dst_start + src_stride]
                .copy_from_slice(&self.data[src_start..src_start + src_stride]);
        }
        out
    }

    /// Load a PNG file and convert it to 8-bit RGB (compositing alpha over white).
    pub fn load_png<P: AsRef<Path>>(path: P) -> Result<Self, String> {
        let rgba = RgbaImage::load_png(path)?;
        Ok(rgba.to_rgb_on([255, 255, 255]))
    }

    /// Bilinear resize to exact `(dst_w, dst_h)`.
    pub fn resize_bilinear(&self, dst_w: u32, dst_h: u32) -> RgbImage {
        if self.is_empty() || dst_w == 0 || dst_h == 0 {
            return RgbImage {
                width: dst_w,
                height: dst_h,
                data: vec![0; dst_w as usize * dst_h as usize * 3],
            };
        }
        if self.width == dst_w && self.height == dst_h {
            return self.clone();
        }
        let mut out = Vec::with_capacity(dst_w as usize * dst_h as usize * 3);
        let sw = self.width as f32;
        let sh = self.height as f32;
        let scale_x = sw / dst_w as f32;
        let scale_y = sh / dst_h as f32;
        let max_x = self.width - 1;
        let max_y = self.height - 1;

        for dy in 0..dst_h {
            let sy = ((dy as f32 + 0.5) * scale_y - 0.5).clamp(0.0, max_y as f32);
            let y0 = sy.floor() as u32;
            let y1 = (y0 + 1).min(max_y);
            let fy = sy - y0 as f32;
            let wy0 = 1.0 - fy;
            let row0 = y0 as usize * self.width as usize * 3;
            let row1 = y1 as usize * self.width as usize * 3;

            for dx in 0..dst_w {
                let sx = ((dx as f32 + 0.5) * scale_x - 0.5).clamp(0.0, max_x as f32);
                let x0 = sx.floor() as u32;
                let x1 = (x0 + 1).min(max_x);
                let fx = sx - x0 as f32;
                let wx0 = 1.0 - fx;

                let i00 = row0 + x0 as usize * 3;
                let i10 = row0 + x1 as usize * 3;
                let i01 = row1 + x0 as usize * 3;
                let i11 = row1 + x1 as usize * 3;

                let w00 = wx0 * wy0;
                let w10 = fx * wy0;
                let w01 = wx0 * fy;
                let w11 = fx * fy;

                for c in 0..3 {
                    let v = self.data[i00 + c] as f32 * w00
                        + self.data[i10 + c] as f32 * w10
                        + self.data[i01 + c] as f32 * w01
                        + self.data[i11 + c] as f32 * w11;
                    out.push(v.round().clamp(0.0, 255.0) as u8);
                }
            }
        }

        RgbImage {
            width: dst_w,
            height: dst_h,
            data: out,
        }
    }

    /// Convert a [`crate::capture::FrameView`] into an owned `RgbImage`.
    pub fn from_frame_view(fv: &crate::capture::FrameView<'_>) -> RgbImage {
        let w = fv.width;
        let h = fv.height;
        let mut data = Vec::with_capacity(w as usize * h as usize * 3);
        let bpp = fv.format.bytes_per_pixel();
        for y in 0..h {
            let row_start = y as usize * fv.stride;
            let row = &fv.data[row_start..row_start + w as usize * bpp];
            for x in 0..w as usize {
                let off = x * bpp;
                let (r, g, b) = match fv.format {
                    crate::capture::PixelFormat::Rgb8 => (row[off], row[off + 1], row[off + 2]),
                    crate::capture::PixelFormat::Rgba8 => (row[off], row[off + 1], row[off + 2]),
                    crate::capture::PixelFormat::Bgra8 | crate::capture::PixelFormat::Bgrx8 => {
                        (row[off + 2], row[off + 1], row[off])
                    }
                };
                data.push(r);
                data.push(g);
                data.push(b);
            }
        }
        RgbImage {
            width: w,
            height: h,
            data,
        }
    }
}

impl RgbaImage {
    pub fn new(width: u32, height: u32, data: Vec<u8>) -> Result<Self, String> {
        let expected = (width as usize)
            .checked_mul(height as usize)
            .and_then(|n| n.checked_mul(4))
            .ok_or_else(|| "RGBA image dimensions overflow".to_owned())?;
        if data.len() != expected {
            return Err(format!(
                "RGBA buffer length mismatch: got {}, expected {expected}",
                data.len()
            ));
        }
        Ok(Self {
            width,
            height,
            data,
        })
    }

    /// Load a PNG file as 8-bit RGBA (handling RGB, RGBA, Grayscale, GrayAlpha, Indexed).
    pub fn load_png<P: AsRef<Path>>(path: P) -> Result<Self, String> {
        let file = File::open(path.as_ref())
            .map_err(|e| format!("failed to open {}: {e}", path.as_ref().display()))?;
        let mut decoder = png::Decoder::new(BufReader::new(file));
        decoder.set_transformations(png::Transformations::EXPAND | png::Transformations::STRIP_16);
        let mut reader = decoder
            .read_info()
            .map_err(|e| format!("failed to read PNG {}: {e}", path.as_ref().display()))?;
        let buf_size = reader
            .output_buffer_size()
            .ok_or_else(|| format!("PNG buffer size overflow: {}", path.as_ref().display()))?;
        let mut buf = vec![0u8; buf_size];
        let info = reader
            .next_frame(&mut buf)
            .map_err(|e| format!("failed to decode PNG {}: {e}", path.as_ref().display()))?;
        let bytes = &buf[..info.buffer_size()];
        let w = info.width;
        let h = info.height;
        let pixels = w as usize * h as usize;
        let mut rgba = Vec::with_capacity(pixels * 4);
        match info.color_type {
            png::ColorType::Rgba => {
                rgba.extend_from_slice(&bytes[..pixels * 4]);
            }
            png::ColorType::Rgb => {
                for px in bytes[..pixels * 3].as_chunks::<3>().0 {
                    rgba.extend_from_slice(&[px[0], px[1], px[2], 255]);
                }
            }
            png::ColorType::GrayscaleAlpha => {
                for px in bytes[..pixels * 2].as_chunks::<2>().0 {
                    rgba.extend_from_slice(&[px[0], px[0], px[0], px[1]]);
                }
            }
            png::ColorType::Grayscale => {
                for &g in &bytes[..pixels] {
                    rgba.extend_from_slice(&[g, g, g, 255]);
                }
            }
            other => {
                return Err(format!("unsupported PNG color type: {other:?}"));
            }
        }
        Ok(Self {
            width: w,
            height: h,
            data: rgba,
        })
    }

    pub fn to_rgb_on(&self, bg: [u8; 3]) -> RgbImage {
        let pixels = self.width as usize * self.height as usize;
        let mut out = Vec::with_capacity(pixels * 3);
        for px in self.data.as_chunks::<4>().0 {
            let a = px[3] as u32;
            if a == 255 {
                out.extend_from_slice(&px[..3]);
            } else if a == 0 {
                out.extend_from_slice(&bg);
            } else {
                let inv = 255 - a;
                let r = (px[0] as u32 * a + bg[0] as u32 * inv + 127) / 255;
                let g = (px[1] as u32 * a + bg[1] as u32 * inv + 127) / 255;
                let b = (px[2] as u32 * a + bg[2] as u32 * inv + 127) / 255;
                out.extend_from_slice(&[r as u8, g as u8, b as u8]);
            }
        }
        RgbImage {
            width: self.width,
            height: self.height,
            data: out,
        }
    }
}

/// Isolate anti-aliased yellow fish-name text (`RGB ≈ (251, 206, 0)`) as black ink
/// on a crisp white background, excluding both the dark brown outline (`RGB ≈ (84, 49, 1)`)
/// and the cream row background (`RGB ≈ (248, 241, 224)`).
pub fn soft_rgb_yellow(crop: &RgbImage) -> RgbImage {
    soft_rgb_yellow_with_params(crop, YellowMaskParams::default())
}

/// Same as [`soft_rgb_yellow`], with tunable threshold parameters.
pub fn soft_rgb_yellow_with_params(crop: &RgbImage, p: YellowMaskParams) -> RgbImage {
    if crop.is_empty() {
        return crop.clone();
    }
    let w = crop.width;
    let h = crop.height;
    let mut ink = vec![0.0f32; (w as usize) * (h as usize)];
    let yb_span = (p.yb_high - p.yb_low).max(1.0);
    let ye_span = (p.ye_high - p.ye_low).max(1.0);

    let mut min_x = w;
    let mut max_x = 0u32;
    let mut min_y = h;
    let mut max_y = 0u32;
    let mut any = false;

    for y in 0..h {
        for x in 0..w {
            let idx = y as usize * w as usize + x as usize;
            let r = crop.data[idx * 3] as f32;
            let g = crop.data[idx * 3 + 1] as f32;
            let b = crop.data[idx * 3 + 2] as f32;
            let yb = r.min(g);
            let ye = yb - b;
            let t_bright = ((yb - p.yb_low) / yb_span).clamp(0.0, 1.0);
            let t_chroma = ((ye - p.ye_low) / ye_span).clamp(0.0, 1.0);
            let mut val = t_bright * t_chroma;
            if val > 0.0 && (p.gamma - 1.0).abs() > 1e-4 {
                val = val.powf(p.gamma);
            }
            // Reject tiny noise specks on the cream background.
            if val < 0.04 {
                val = 0.0;
            }
            ink[idx] = val;
            if val >= 0.12 {
                any = true;
                min_x = min_x.min(x);
                max_x = max_x.max(x);
                min_y = min_y.min(y);
                max_y = max_y.max(y);
            }
        }
    }

    let (cx0, cy0, cx1, cy1) = if any {
        (min_x, min_y, max_x + 1, max_y + 1)
    } else {
        (0, 0, w, h)
    };
    let cw = cx1 - cx0;
    let ch = cy1 - cy0;
    let ow = cw + p.pad_x * 2;
    let oh = ch + p.pad_y * 2;
    let mut out = RgbImage::filled(ow, oh, [255, 255, 255]);
    for dy in 0..ch {
        let sy = cy0 + dy;
        let dst_y = dy + p.pad_y;
        for dx in 0..cw {
            let sx = cx0 + dx;
            let v = ink[sy as usize * w as usize + sx as usize];
            let gray = ((1.0 - v) * 255.0).round().clamp(0.0, 255.0) as u8;
            out.set_pixel(dx + p.pad_x, dst_y, [gray, gray, gray]);
        }
    }
    out
}

/// Isolate anti-aliased orange unit-price digits (`RGB ≈ (255, 108, 0)` / `(253, 137, 50)`)
/// as black ink on a white background, rejecting cream background and yellow text.
pub fn orange_price_mask(crop: &RgbImage) -> RgbImage {
    if crop.is_empty() {
        return crop.clone();
    }
    let w = crop.width;
    let h = crop.height;
    let mut ink = vec![0.0f32; (w as usize) * (h as usize)];
    let mut min_x = w;
    let mut max_x = 0u32;
    let mut min_y = h;
    let mut max_y = 0u32;
    let mut any = false;

    for y in 0..h {
        for x in 0..w {
            let idx = y as usize * w as usize + x as usize;
            let r = crop.data[idx * 3] as f32;
            let g = crop.data[idx * 3 + 1] as f32;
            let b = crop.data[idx * 3 + 2] as f32;
            let t_r = ((r - 135.0) / 85.0).clamp(0.0, 1.0);
            let t_rg = ((r - g - 35.0) / 65.0).clamp(0.0, 1.0);
            let t_rb = ((r - b - 75.0) / 100.0).clamp(0.0, 1.0);
            let mut val = t_r * t_rg * t_rb;
            if val < 0.05 {
                val = 0.0;
            }
            ink[idx] = val;
            if val >= 0.15 {
                any = true;
                min_x = min_x.min(x);
                max_x = max_x.max(x);
                min_y = min_y.min(y);
                max_y = max_y.max(y);
            }
        }
    }

    let (cx0, cy0, cx1, cy1) = if any {
        (min_x, min_y, max_x + 1, max_y + 1)
    } else {
        (0, 0, w, h)
    };
    let cw = cx1 - cx0;
    let ch = cy1 - cy0;
    let pad_x = 6u32;
    let pad_y = 4u32;
    let mut out = RgbImage::filled(cw + pad_x * 2, ch + pad_y * 2, [255, 255, 255]);
    for dy in 0..ch {
        for dx in 0..cw {
            let v = ink[(cy0 + dy) as usize * w as usize + (cx0 + dx) as usize];
            let gray = ((1.0 - v) * 255.0).round().clamp(0.0, 255.0) as u8;
            out.set_pixel(dx + pad_x, dy + pad_y, [gray, gray, gray]);
        }
    }
    out
}

/// Trim trailing ` (...)` / ` [...]` count suffix and detect shiny marker in OCR text.
pub fn parse_name_and_count(text: &str) -> (String, Option<u32>, bool) {
    let trimmed = text.trim();
    let mut count = None;
    let mut cleaned = trimmed;

    // Strip trailing "(123)" or "[123]".
    if let Some(end_idx) = trimmed.rfind([')', ']']) {
        if end_idx + 1 == trimmed.len() {
            let open = if trimmed.ends_with(')') { '(' } else { '[' };
            if let Some(start_idx) = trimmed[..end_idx].rfind(open) {
                let inner = trimmed[start_idx + 1..end_idx].trim();
                if !inner.is_empty()
                    && inner.len() <= 5
                    && inner.chars().all(|c| c.is_ascii_digit())
                {
                    count = inner.parse::<u32>().ok();
                    cleaned = trimmed[..start_idx].trim();
                }
            }
        }
    }

    let folded = crate::shop::catalog::normalize_name(cleaned);
    let shiny = folded.contains("shiny") || folded.contains("zariv") || cleaned.contains('★');
    let out = if shiny {
        cleaned
            .split_whitespace()
            .filter(|tok| {
                let t = crate::shop::catalog::normalize_name(tok);
                let t = t.trim_matches(|c: char| !c.is_alphanumeric());
                t != "shiny" && !t.starts_with("zariv") && !tok.contains('★')
            })
            .collect::<Vec<_>>()
            .join(" ")
    } else {
        cleaned.to_owned()
    };
    (out, count, shiny)
}

/// Parse an integer price from OCR text with common digit substitutions.
pub fn extract_price_from_text(text: &str) -> Option<u32> {
    let fixed: String = text
        .chars()
        .map(|c| match c {
            'O' | 'o' => '0',
            'l' | 'I' => '1',
            'S' => '5',
            'B' => '8',
            other => other,
        })
        .collect();
    let mut last_num: Option<u32> = None;
    let mut cur = String::new();
    for ch in fixed.chars() {
        if ch.is_ascii_digit() {
            cur.push(ch);
        } else if !cur.is_empty() {
            if cur.len() <= 7 {
                if let Ok(v) = cur.parse::<u32>() {
                    last_num = Some(v);
                }
            }
            cur.clear();
        }
    }
    if !cur.is_empty() && cur.len() <= 7 {
        if let Ok(v) = cur.parse::<u32>() {
            last_num = Some(v);
        }
    }
    last_num.filter(|&v| (1..=1_000_000_000).contains(&v))
}
