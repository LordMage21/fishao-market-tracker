//! Core capture data types, errors, and image I/O (PPM P6 and PNG).

use std::fmt;
use std::fs::{self, File};
use std::io::{BufReader, BufWriter, Read, Write};
use std::path::Path;
use std::sync::OnceLock;
use std::time::Instant;

/// Raw pixel memory layout of a captured frame.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum PixelFormat {
    Bgra8,
    Bgrx8,
    Rgba8,
    Rgb8,
}

impl PixelFormat {
    /// Number of bytes per pixel.
    #[inline]
    pub const fn bytes_per_pixel(self) -> usize {
        match self {
            Self::Rgb8 => 3,
            Self::Bgra8 | Self::Bgrx8 | Self::Rgba8 => 4,
        }
    }

    /// Human-readable format name matching `hud_cpp` diagnostics.
    #[inline]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Bgra8 => "BGRA8",
            Self::Bgrx8 => "BGRX8",
            Self::Rgba8 => "RGBA8",
            Self::Rgb8 => "RGB8",
        }
    }
}

impl fmt::Display for PixelFormat {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// Capture target mode.
///
/// - [`CaptureMode::Auto`] (default): prefers capturing only the FISHAO game
///   window when available, and falls back cleanly to full-monitor capture.
/// - [`CaptureMode::Window`]: captures only the game window.
/// - [`CaptureMode::Monitor`]: captures the monitor hosting the game (or the
///   primary monitor in `--any-screen` diagnostic mode).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default)]
pub enum CaptureMode {
    #[default]
    Auto,
    Window,
    Monitor,
}

impl CaptureMode {
    /// Canonical lowercase mode name.
    #[inline]
    pub const fn as_str(self) -> &'static str {
        match self {
            Self::Auto => "auto",
            Self::Window => "window",
            Self::Monitor => "monitor",
        }
    }

    /// Parse a CLI or config string into a [`CaptureMode`].
    pub fn parse(text: &str) -> Option<Self> {
        match text.trim().to_ascii_lowercase().as_str() {
            "auto" => Some(Self::Auto),
            "window" => Some(Self::Window),
            "monitor" | "screen" | "fullscreen" => Some(Self::Monitor),
            _ => None,
        }
    }
}

impl fmt::Display for CaptureMode {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.as_str())
    }
}

/// Integer rectangle in physical desktop pixels.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct Rect {
    pub x: i32,
    pub y: i32,
    pub width: i32,
    pub height: i32,
}

impl Rect {
    #[inline]
    pub const fn is_empty(&self) -> bool {
        self.width <= 0 || self.height <= 0
    }

    #[inline]
    pub const fn right(&self) -> i64 {
        self.x as i64 + self.width as i64
    }

    #[inline]
    pub const fn bottom(&self) -> i64 {
        self.y as i64 + self.height as i64
    }

    #[inline]
    pub const fn contains(&self, px: i32, py: i32) -> bool {
        let x = px as i64;
        let y = py as i64;
        x >= self.x as i64 && x < self.right() && y >= self.y as i64 && y < self.bottom()
    }

    /// Clamp `self` to lie within `bounds`; returns an empty [`Rect`] if disjoint.
    pub fn clamp_to(&self, bounds: Rect) -> Rect {
        if self.is_empty() || bounds.is_empty() {
            return Rect::default();
        }
        let left = (self.x as i64).max(bounds.x as i64);
        let top = (self.y as i64).max(bounds.y as i64);
        let right = self.right().min(bounds.right());
        let bottom = self.bottom().min(bounds.bottom());
        if right <= left || bottom <= top {
            return Rect::default();
        }
        Rect {
            x: left as i32,
            y: top as i32,
            width: (right - left) as i32,
            height: (bottom - top) as i32,
        }
    }
}

/// Snapshot of the FISHAO game process / window state.
#[derive(Debug, Clone, PartialEq, Eq, Default)]
pub struct GameWindowInfo {
    pub running: bool,
    pub visible: bool,
    pub focused: bool,
    pub client_rect: Rect,
    pub has_monitor_origin: bool,
    pub monitor_origin_x: i32,
    pub monitor_origin_y: i32,
    pub monitor_name: String,
    pub window_title: String,
}

/// Static + live metadata describing a capture backend.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct BackendInfo {
    pub name: String,
    pub requested_mode: CaptureMode,
    pub active_mode: CaptureMode,
    pub is_push_streaming: bool,
    pub has_saved_selection_support: bool,
    pub mode_warning: Option<String>,
}

/// Non-owning zero-copy view of one captured frame.
#[derive(Debug, Clone, Copy)]
pub struct FrameView<'a> {
    pub data: &'a [u8],
    pub width: u32,
    pub height: u32,
    pub stride: usize,
    pub format: PixelFormat,
    pub origin_x: i32,
    pub origin_y: i32,
    pub has_monitor_origin: bool,
    pub monitor_origin_x: i32,
    pub monitor_origin_y: i32,
    pub monitor_name: &'a str,
    pub dpr: f32,
    pub seq: u64,
    pub captured_at_sec: f64,
}

impl<'a> FrameView<'a> {
    /// True if the view has zero dimensions, insufficient stride, or truncated bytes.
    pub fn is_empty(&self) -> bool {
        if self.width == 0 || self.height == 0 {
            return true;
        }
        let Some(row_bytes) = (self.width as usize).checked_mul(self.format.bytes_per_pixel())
        else {
            return true;
        };
        if self.stride < row_bytes {
            return true;
        }
        let Some(prefix) = (self.height as usize - 1).checked_mul(self.stride) else {
            return true;
        };
        let Some(required) = prefix.checked_add(row_bytes) else {
            return true;
        };
        self.data.len() < required
    }

    /// Convert a single row into tightly packed RGB24 bytes (`width * 3`).
    pub fn copy_row_to_rgb24(&self, y: u32, dst: &mut [u8]) -> Result<(), CaptureError> {
        let w = self.width as usize;
        let expected_dst = w
            .checked_mul(3)
            .ok_or_else(|| CaptureError::InvalidFrame("row size overflow".into()))?;
        if self.is_empty() || y >= self.height || dst.len() < expected_dst {
            return Err(CaptureError::InvalidFrame(
                "invalid frame view or destination row buffer".into(),
            ));
        }

        let bpp = self.format.bytes_per_pixel();
        let row_start = (y as usize) * self.stride;
        let src = &self.data[row_start..row_start + w * bpp];
        let out = &mut dst[..expected_dst];

        match self.format {
            PixelFormat::Rgb8 => out.copy_from_slice(src),
            PixelFormat::Rgba8 => {
                for x in 0..w {
                    out[x * 3] = src[x * 4];
                    out[x * 3 + 1] = src[x * 4 + 1];
                    out[x * 3 + 2] = src[x * 4 + 2];
                }
            }
            PixelFormat::Bgra8 | PixelFormat::Bgrx8 => {
                for x in 0..w {
                    out[x * 3] = src[x * 4 + 2];
                    out[x * 3 + 1] = src[x * 4 + 1];
                    out[x * 3 + 2] = src[x * 4];
                }
            }
        }
        Ok(())
    }

    /// Normalize the entire frame into tightly packed RGB24 bytes (`width * height * 3`).
    pub fn to_rgb24_bytes(&self) -> Result<Vec<u8>, CaptureError> {
        if self.is_empty() {
            return Err(CaptureError::InvalidFrame(
                "cannot convert empty frame".into(),
            ));
        }
        let row_bytes = (self.width as usize)
            .checked_mul(3)
            .ok_or_else(|| CaptureError::InvalidFrame("row size overflow".into()))?;
        let total = row_bytes
            .checked_mul(self.height as usize)
            .ok_or_else(|| CaptureError::InvalidFrame("frame size overflow".into()))?;
        let mut rgb = vec![0u8; total];
        for y in 0..self.height {
            let start = y as usize * row_bytes;
            self.copy_row_to_rgb24(y, &mut rgb[start..start + row_bytes])?;
        }
        Ok(rgb)
    }
}

/// Owning copy of a captured frame (stride is always tightly packed on construction).
#[derive(Debug, Clone)]
pub struct Frame {
    pub pixels: Vec<u8>,
    pub width: u32,
    pub height: u32,
    pub stride: usize,
    pub format: PixelFormat,
    pub origin_x: i32,
    pub origin_y: i32,
    pub has_monitor_origin: bool,
    pub monitor_origin_x: i32,
    pub monitor_origin_y: i32,
    pub monitor_name: String,
    pub dpr: f32,
    pub seq: u64,
    pub captured_at_sec: f64,
}

impl Default for Frame {
    fn default() -> Self {
        Self {
            pixels: Vec::new(),
            width: 0,
            height: 0,
            stride: 0,
            format: PixelFormat::Bgra8,
            origin_x: 0,
            origin_y: 0,
            has_monitor_origin: false,
            monitor_origin_x: 0,
            monitor_origin_y: 0,
            monitor_name: String::new(),
            dpr: 1.0,
            seq: 0,
            captured_at_sec: 0.0,
        }
    }
}

impl Frame {
    /// True if the frame contains no usable pixels.
    #[inline]
    pub fn is_empty(&self) -> bool {
        self.view().is_empty()
    }

    /// Borrow a zero-copy [`FrameView`] referencing this frame's pixel buffer.
    #[inline]
    pub fn view(&self) -> FrameView<'_> {
        FrameView {
            data: &self.pixels,
            width: self.width,
            height: self.height,
            stride: self.stride,
            format: self.format,
            origin_x: self.origin_x,
            origin_y: self.origin_y,
            has_monitor_origin: self.has_monitor_origin,
            monitor_origin_x: self.monitor_origin_x,
            monitor_origin_y: self.monitor_origin_y,
            monitor_name: &self.monitor_name,
            dpr: self.dpr,
            seq: self.seq,
            captured_at_sec: self.captured_at_sec,
        }
    }

    /// Deep-copy from a [`FrameView`], stripping any row-padding bytes to a tight stride.
    pub fn from_view(src: &FrameView<'_>) -> Self {
        if src.is_empty() {
            return Self::default();
        }
        let bpp = src.format.bytes_per_pixel();
        let tight_stride = src.width as usize * bpp;
        let total = tight_stride * src.height as usize;
        let mut pixels = vec![0u8; total];
        for y in 0..src.height as usize {
            let src_off = y * src.stride;
            let dst_off = y * tight_stride;
            pixels[dst_off..dst_off + tight_stride]
                .copy_from_slice(&src.data[src_off..src_off + tight_stride]);
        }
        Self {
            pixels,
            width: src.width,
            height: src.height,
            stride: tight_stride,
            format: src.format,
            origin_x: src.origin_x,
            origin_y: src.origin_y,
            has_monitor_origin: src.has_monitor_origin,
            monitor_origin_x: src.monitor_origin_x,
            monitor_origin_y: src.monitor_origin_y,
            monitor_name: src.monitor_name.to_owned(),
            dpr: src.dpr,
            seq: src.seq,
            captured_at_sec: src.captured_at_sec,
        }
    }

    /// Copy and normalize a [`FrameView`] directly to tightly packed [`PixelFormat::Rgb8`].
    pub fn from_view_rgb24(src: &FrameView<'_>) -> Result<Self, CaptureError> {
        let pixels = src.to_rgb24_bytes()?;
        let stride = src.width as usize * 3;
        Ok(Self {
            pixels,
            width: src.width,
            height: src.height,
            stride,
            format: PixelFormat::Rgb8,
            origin_x: src.origin_x,
            origin_y: src.origin_y,
            has_monitor_origin: src.has_monitor_origin,
            monitor_origin_x: src.monitor_origin_x,
            monitor_origin_y: src.monitor_origin_y,
            monitor_name: src.monitor_name.to_owned(),
            dpr: src.dpr,
            seq: src.seq,
            captured_at_sec: src.captured_at_sec,
        })
    }

    /// Return a new [`Frame`] normalized to [`PixelFormat::Rgb8`].
    pub fn to_rgb24(&self) -> Result<Self, CaptureError> {
        Self::from_view_rgb24(&self.view())
    }
}

/// Runtime configuration passed to a capture backend.
#[derive(Debug, Clone)]
pub struct CaptureConfig {
    pub mode: CaptureMode,
    pub data_dir: Option<std::path::PathBuf>,
    pub max_fps: u32,
    pub window_title_hint: String,
    pub process_name_hint: String,
    /// When true (CLI diagnostics), monitor capture may proceed even if FISHAO
    /// is not currently running. Production HUD leaves this false.
    pub allow_without_game: bool,
}

impl Default for CaptureConfig {
    fn default() -> Self {
        Self {
            mode: CaptureMode::Auto,
            data_dir: None,
            max_fps: 60,
            window_title_hint: "FISHAO".to_owned(),
            process_name_hint: "fishaogame.exe".to_owned(),
            allow_without_game: false,
        }
    }
}

/// Errors produced by capture backends and frame I/O.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum CaptureError {
    UnsupportedPlatform(String),
    NotReady,
    GameNotRunning,
    WindowNotFound(String),
    NoFrameAvailable,
    Cancelled(String),
    InvalidFrame(String),
    Io(String),
    Portal(String),
    Backend(String),
}

impl fmt::Display for CaptureError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::UnsupportedPlatform(msg) => write!(f, "unsupported platform: {msg}"),
            Self::NotReady => f.write_str("capture backend is not ready"),
            Self::GameNotRunning => f.write_str("FISHAO game window is not running or focused"),
            Self::WindowNotFound(msg) => write!(f, "window not found: {msg}"),
            Self::NoFrameAvailable => f.write_str("no frame available"),
            Self::Cancelled(msg) => write!(f, "capture cancelled: {msg}"),
            Self::InvalidFrame(msg) => write!(f, "invalid frame: {msg}"),
            Self::Io(msg) => write!(f, "I/O error: {msg}"),
            Self::Portal(msg) => write!(f, "portal error: {msg}"),
            Self::Backend(msg) => write!(f, "backend error: {msg}"),
        }
    }
}

impl std::error::Error for CaptureError {}

impl From<std::io::Error> for CaptureError {
    fn from(err: std::io::Error) -> Self {
        Self::Io(err.to_string())
    }
}

/// Monotonic timestamp in seconds relative to first call in this process.
pub fn monotonic_seconds() -> f64 {
    static START: OnceLock<Instant> = OnceLock::new();
    START.get_or_init(Instant::now).elapsed().as_secs_f64()
}

/// Resolve [`CaptureMode`] when auto mode is requested.
///
/// Prefers [`CaptureMode::Window`] when window capture is available, falling
/// back cleanly to [`CaptureMode::Monitor`].
pub const fn resolve_effective_mode(requested: CaptureMode, window_available: bool) -> CaptureMode {
    match requested {
        CaptureMode::Auto => {
            if window_available {
                CaptureMode::Window
            } else {
                CaptureMode::Monitor
            }
        }
        CaptureMode::Window => CaptureMode::Window,
        CaptureMode::Monitor => CaptureMode::Monitor,
    }
}

/// Write any supported [`FrameView`] to a binary PPM (P6) RGB24 image.
pub fn write_frame_ppm(frame: &FrameView<'_>, path: &Path) -> Result<(), CaptureError> {
    if frame.is_empty() {
        return Err(CaptureError::InvalidFrame(
            "cannot write empty frame to PPM".into(),
        ));
    }
    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() {
            fs::create_dir_all(parent)?;
        }
    }
    let file = File::create(path)?;
    let mut writer = BufWriter::new(file);
    write!(writer, "P6\n{} {}\n255\n", frame.width, frame.height)?;

    let mut row_rgb = vec![0u8; frame.width as usize * 3];
    for y in 0..frame.height {
        frame.copy_row_to_rgb24(y, &mut row_rgb)?;
        writer.write_all(&row_rgb)?;
    }
    writer.flush()?;
    Ok(())
}

fn read_ppm_token<R: Read>(reader: &mut R) -> Result<String, CaptureError> {
    let mut byte = [0u8; 1];
    let mut token = Vec::new();

    loop {
        match reader.read(&mut byte)? {
            0 => {
                if token.is_empty() {
                    return Err(CaptureError::InvalidFrame(
                        "unexpected EOF in PPM header".into(),
                    ));
                }
                break;
            }
            _ => {
                let ch = byte[0];
                if ch == b'#' {
                    // Skip until newline.
                    loop {
                        if reader.read(&mut byte)? == 0 || byte[0] == b'\n' {
                            break;
                        }
                    }
                    if !token.is_empty() {
                        break;
                    }
                    continue;
                }
                if ch.is_ascii_whitespace() {
                    if !token.is_empty() {
                        break;
                    }
                    continue;
                }
                token.push(ch);
            }
        }
    }

    String::from_utf8(token)
        .map_err(|_| CaptureError::InvalidFrame("non-UTF-8 token in PPM header".into()))
}

/// Read a binary PPM (P6) RGB24 image into an owning [`Frame`].
pub fn read_ppm_file(path: &Path) -> Result<Frame, CaptureError> {
    let file = File::open(path)?;
    let mut reader = BufReader::new(file);

    let magic = read_ppm_token(&mut reader)?;
    if magic != "P6" {
        return Err(CaptureError::InvalidFrame(format!(
            "unsupported PPM magic '{magic}', expected 'P6'"
        )));
    }
    let width: u32 = read_ppm_token(&mut reader)?
        .parse()
        .map_err(|_| CaptureError::InvalidFrame("invalid PPM width".into()))?;
    let height: u32 = read_ppm_token(&mut reader)?
        .parse()
        .map_err(|_| CaptureError::InvalidFrame("invalid PPM height".into()))?;
    let maxval: u32 = read_ppm_token(&mut reader)?
        .parse()
        .map_err(|_| CaptureError::InvalidFrame("invalid PPM maxval".into()))?;

    if width == 0 || height == 0 || maxval != 255 || width > 16384 || height > 16384 {
        return Err(CaptureError::InvalidFrame(format!(
            "unsupported PPM dimensions {width}x{height} maxval={maxval}"
        )));
    }

    let stride = (width as usize)
        .checked_mul(3)
        .ok_or_else(|| CaptureError::InvalidFrame("PPM stride overflow".into()))?;
    let total = stride
        .checked_mul(height as usize)
        .ok_or_else(|| CaptureError::InvalidFrame("PPM size overflow".into()))?;
    let mut pixels = vec![0u8; total];
    reader.read_exact(&mut pixels).map_err(|_| {
        CaptureError::InvalidFrame(format!("truncated PPM payload in {}", path.display()))
    })?;

    Ok(Frame {
        pixels,
        width,
        height,
        stride,
        format: PixelFormat::Rgb8,
        origin_x: 0,
        origin_y: 0,
        has_monitor_origin: false,
        monitor_origin_x: 0,
        monitor_origin_y: 0,
        monitor_name: String::new(),
        dpr: 1.0,
        seq: 0,
        captured_at_sec: 0.0,
    })
}

/// Write any supported [`FrameView`] to a PNG (RGB8) image.
pub fn write_frame_png(frame: &FrameView<'_>, path: &Path) -> Result<(), CaptureError> {
    if frame.is_empty() {
        return Err(CaptureError::InvalidFrame(
            "cannot write empty frame to PNG".into(),
        ));
    }
    if let Some(parent) = path.parent() {
        if !parent.as_os_str().is_empty() {
            fs::create_dir_all(parent)?;
        }
    }
    let rgb = frame.to_rgb24_bytes()?;
    let file = File::create(path)?;
    let writer = BufWriter::new(file);
    let mut encoder = png::Encoder::new(writer, frame.width, frame.height);
    encoder.set_color(png::ColorType::Rgb);
    encoder.set_depth(png::BitDepth::Eight);
    let mut png_writer = encoder
        .write_header()
        .map_err(|e| CaptureError::Io(format!("PNG header encode failed: {e}")))?;
    png_writer
        .write_image_data(&rgb)
        .map_err(|e| CaptureError::Io(format!("PNG data encode failed: {e}")))?;
    Ok(())
}

/// Read a PNG image into an owning [`Frame`] normalized to [`PixelFormat::Rgb8`] or [`PixelFormat::Rgba8`].
pub fn read_png_file(path: &Path) -> Result<Frame, CaptureError> {
    let file = File::open(path)?;
    let mut decoder = png::Decoder::new(BufReader::new(file));
    decoder.set_transformations(png::Transformations::normalize_to_color8());
    let mut reader = decoder
        .read_info()
        .map_err(|e| CaptureError::InvalidFrame(format!("invalid PNG {}: {e}", path.display())))?;
    let mut buf =
        vec![
            0u8;
            reader
                .output_buffer_size()
                .ok_or_else(|| CaptureError::InvalidFrame("PNG output buffer overflow".into()))?
        ];
    let info = reader
        .next_frame(&mut buf)
        .map_err(|e| CaptureError::InvalidFrame(format!("PNG decode failed: {e}")))?;
    let bytes = &buf[..info.buffer_size()];

    let (format, pixels) = match info.color_type {
        png::ColorType::Rgb => (PixelFormat::Rgb8, bytes.to_vec()),
        png::ColorType::Rgba => {
            let view = FrameView {
                data: bytes,
                width: info.width,
                height: info.height,
                stride: info.line_size,
                format: PixelFormat::Rgba8,
                origin_x: 0,
                origin_y: 0,
                has_monitor_origin: false,
                monitor_origin_x: 0,
                monitor_origin_y: 0,
                monitor_name: "",
                dpr: 1.0,
                seq: 0,
                captured_at_sec: 0.0,
            };
            (PixelFormat::Rgb8, view.to_rgb24_bytes()?)
        }
        other => {
            return Err(CaptureError::InvalidFrame(format!(
                "unexpected decoded PNG color type: {other:?}"
            )));
        }
    };

    Ok(Frame {
        pixels,
        width: info.width,
        height: info.height,
        stride: info.width as usize * format.bytes_per_pixel(),
        format,
        origin_x: 0,
        origin_y: 0,
        has_monitor_origin: false,
        monitor_origin_x: 0,
        monitor_origin_y: 0,
        monitor_name: String::new(),
        dpr: 1.0,
        seq: 0,
        captured_at_sec: 0.0,
    })
}

/// Detect whether `path` is a PNG or PPM file (by magic bytes, falling back to extension).
pub fn read_image_file(path: &Path) -> Result<Frame, CaptureError> {
    let mut file = File::open(path)?;
    let mut magic = [0u8; 8];
    let n = file.read(&mut magic)?;
    if n >= 8 && magic == [0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A] {
        return read_png_file(path);
    }
    if n >= 2 && &magic[..2] == b"P6" {
        return read_ppm_file(path);
    }
    match path
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase())
        .as_deref()
    {
        Some("png") => read_png_file(path),
        Some("ppm") => read_ppm_file(path),
        _ => Err(CaptureError::InvalidFrame(format!(
            "unsupported replay image format: {}",
            path.display()
        ))),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::env;

    #[test]
    fn pixel_format_and_modes() {
        assert_eq!(PixelFormat::Bgra8.bytes_per_pixel(), 4);
        assert_eq!(PixelFormat::Bgrx8.bytes_per_pixel(), 4);
        assert_eq!(PixelFormat::Rgba8.bytes_per_pixel(), 4);
        assert_eq!(PixelFormat::Rgb8.bytes_per_pixel(), 3);
        assert_eq!(PixelFormat::Bgra8.as_str(), "BGRA8");

        assert_eq!(CaptureMode::default(), CaptureMode::Auto);
        assert_eq!(CaptureMode::parse("auto"), Some(CaptureMode::Auto));
        assert_eq!(CaptureMode::parse("WINDOW"), Some(CaptureMode::Window));
        assert_eq!(CaptureMode::parse("monitor"), Some(CaptureMode::Monitor));
        assert_eq!(CaptureMode::parse("fullscreen"), Some(CaptureMode::Monitor));
        assert_eq!(CaptureMode::parse("screen"), Some(CaptureMode::Monitor));
        assert_eq!(CaptureMode::parse("invalid"), None);
    }

    #[test]
    fn auto_mode_prefers_window_with_monitor_fallback() {
        assert_eq!(
            resolve_effective_mode(CaptureMode::Auto, true),
            CaptureMode::Window
        );
        assert_eq!(
            resolve_effective_mode(CaptureMode::Auto, false),
            CaptureMode::Monitor
        );
        assert_eq!(
            resolve_effective_mode(CaptureMode::Window, false),
            CaptureMode::Window
        );
        assert_eq!(
            resolve_effective_mode(CaptureMode::Monitor, true),
            CaptureMode::Monitor
        );
    }

    #[test]
    fn rect_clamp_handles_negative_and_disjoint() {
        let bounds = Rect {
            x: 0,
            y: 0,
            width: 1920,
            height: 1080,
        };
        let inside = Rect {
            x: 100,
            y: 200,
            width: 800,
            height: 600,
        };
        assert_eq!(inside.clamp_to(bounds), inside);

        let clipped = Rect {
            x: -50,
            y: -30,
            width: 200,
            height: 100,
        }
        .clamp_to(bounds);
        assert_eq!(
            clipped,
            Rect {
                x: 0,
                y: 0,
                width: 150,
                height: 70
            }
        );

        let left_mon = Rect {
            x: -1920,
            y: 0,
            width: 1920,
            height: 1080,
        };
        let left_clip = Rect {
            x: -2000,
            y: -10,
            width: 500,
            height: 300,
        }
        .clamp_to(left_mon);
        assert_eq!(
            left_clip,
            Rect {
                x: -1920,
                y: 0,
                width: 420,
                height: 290
            }
        );

        assert!(Rect {
            x: 2000,
            y: 0,
            width: 100,
            height: 100
        }
        .clamp_to(bounds)
        .is_empty());
        assert!(Rect {
            x: 0,
            y: 0,
            width: 0,
            height: 100
        }
        .clamp_to(bounds)
        .is_empty());
    }

    #[test]
    fn stride_padded_bgra_normalizes_and_roundtrips_ppm_and_png() {
        let w = 4u32;
        let h = 3u32;
        let padded_stride = w as usize * 4 + 12;
        let mut raw = vec![0xAAu8; padded_stride * h as usize];
        for y in 0..h as usize {
            for x in 0..w as usize {
                let off = y * padded_stride + x * 4;
                raw[off] = (10 + x) as u8; // B
                raw[off + 1] = (50 + y) as u8; // G
                raw[off + 2] = (200 + x) as u8; // R
                raw[off + 3] = 255; // A
            }
        }

        let view = FrameView {
            data: &raw,
            width: w,
            height: h,
            stride: padded_stride,
            format: PixelFormat::Bgra8,
            origin_x: 100,
            origin_y: 200,
            has_monitor_origin: true,
            monitor_origin_x: 0,
            monitor_origin_y: 0,
            monitor_name: "DP-1",
            dpr: 1.5,
            seq: 42,
            captured_at_sec: 1.0,
        };
        assert!(!view.is_empty());

        let tight = Frame::from_view(&view);
        assert_eq!(tight.stride, w as usize * 4);
        assert_eq!(tight.origin_x, 100);
        assert_eq!(tight.origin_y, 200);
        assert_eq!(tight.seq, 42);

        let rgb = tight.to_rgb24().expect("bgra -> rgb24");
        assert_eq!(rgb.format, PixelFormat::Rgb8);
        assert_eq!(rgb.stride, w as usize * 3);
        let px_off = (w as usize + 2) * 3;
        assert_eq!(&rgb.pixels[px_off..px_off + 3], &[202, 51, 12]);

        let tmp_ppm = env::temp_dir().join("fishao_hud_rs_roundtrip.ppm");
        let tmp_png = env::temp_dir().join("fishao_hud_rs_roundtrip.png");
        write_frame_ppm(&view, &tmp_ppm).expect("write ppm");
        write_frame_png(&view, &tmp_png).expect("write png");

        let from_ppm = read_image_file(&tmp_ppm).expect("read ppm");
        let from_png = read_image_file(&tmp_png).expect("read png");
        let _ = fs::remove_file(&tmp_ppm);
        let _ = fs::remove_file(&tmp_png);

        assert_eq!(from_ppm.width, w);
        assert_eq!(from_ppm.height, h);
        assert_eq!(&from_ppm.pixels[px_off..px_off + 3], &[202, 51, 12]);

        assert_eq!(from_png.width, w);
        assert_eq!(from_png.height, h);
        assert_eq!(&from_png.pixels[px_off..px_off + 3], &[202, 51, 12]);
    }
}
