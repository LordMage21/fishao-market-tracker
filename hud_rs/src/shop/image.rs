//! Pure-Rust image buffers used by shop segmentation and FMD2 matching.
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

    /// Load a PNG file and convert it to 8-bit RGB (compositing alpha over white).
    pub fn load_png<P: AsRef<Path>>(path: P) -> Result<Self, String> {
        let rgba = RgbaImage::load_png(path)?;
        Ok(rgba.to_rgb_on([255, 255, 255]))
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
