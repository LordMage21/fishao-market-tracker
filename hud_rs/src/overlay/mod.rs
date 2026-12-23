//! Pure-Rust modular HUD overlay renderer and native platform overlay backends.
//!
//! Architecture ("1 tile × N → 1 unified overlay"):
//! - Every style renders individual fish rows as modular single-row tiles into
//!   one stable 7-slot ARGB32 premultiplied canvas (`[B, G, R, A]` bytes in
//!   memory, native to Wayland `ARGB8888`, X11 32-bit BGRA, and Win32
//!   `UpdateLayeredWindow` `AC_SRC_ALPHA`).
//! - Unused row slots (`N+1..7`) stay fully transparent (`0x00000000`) so the
//!   native surface never resizes or unmaps when filtering 1..7 fish — zero
//!   compositor animations and instant frame updates.

pub mod layout;
pub mod render;

#[cfg(target_os = "linux")]
pub mod wayland;
#[cfg(target_os = "linux")]
pub mod x11;
#[cfg(target_os = "windows")]
pub mod windows;

use crate::capture::Rect;

/// Selectable HUD presentation styles matching `fishao_market/shop/layout.py`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default)]
pub enum HudStyle {
    InlinePills,
    CornerGauge,
    FloatingTabs,
    #[default]
    SidePanel,
}

impl HudStyle {
    pub const ALL: [HudStyle; 4] = [
        HudStyle::InlinePills,
        HudStyle::CornerGauge,
        HudStyle::FloatingTabs,
        HudStyle::SidePanel,
    ];

    pub fn parse(raw: &str) -> Option<Self> {
        match raw.trim().to_ascii_lowercase().as_str() {
            "inline_pills" => Some(Self::InlinePills),
            "corner_gauge" => Some(Self::CornerGauge),
            "floating_tabs" => Some(Self::FloatingTabs),
            "side_panel" => Some(Self::SidePanel),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::InlinePills => "inline_pills",
            Self::CornerGauge => "corner_gauge",
            Self::FloatingTabs => "floating_tabs",
            Self::SidePanel => "side_panel",
        }
    }

    /// True for styles that draw directly over the shop fish rows.
    pub fn is_in_shop_overlay(self) -> bool {
        matches!(self, Self::InlinePills | Self::CornerGauge)
    }
}

/// UI language for HUD headers and formatted numbers.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, Default)]
pub enum HudLang {
    #[default]
    Cs,
    En,
}

impl HudLang {
    pub fn parse(raw: &str) -> Self {
        if raw.trim().eq_ignore_ascii_case("en") {
            Self::En
        } else {
            Self::Cs
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Cs => "cs",
            Self::En => "en",
        }
    }
}

/// Visual score tier used by all overlay styles.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum ScoreTier {
    High,
    Mid,
    Low,
}

impl ScoreTier {
    pub fn from_score(score: f64) -> Self {
        if score >= 90.0 {
            Self::High
        } else if score >= 65.0 {
            Self::Mid
        } else {
            Self::Low
        }
    }
}

/// One recognized fish row ready to be rendered as a single modular HUD tile.
#[derive(Debug, Clone, PartialEq)]
pub struct OverlayRow {
    pub row_index: usize,
    /// Exact row rectangle in full-frame physical coordinates.
    pub rect: Rect,
    /// Exact fish icon rectangle in full-frame physical coordinates (for `SidePanel`).
    pub icon_rect: Rect,
    pub fish_id: u16,
    pub display_name: String,
    pub shiny: bool,
    pub live_price: Option<i64>,
    pub min_price: Option<i64>,
    pub max_price: Option<i64>,
    pub range_is_estimate: bool,
    pub score_value: Option<f64>,
    pub tier: Option<ScoreTier>,
    pub compact_range_text: String,
    pub min_text: String,
    pub score_text: String,
    pub max_text: String,
    pub score_is_high: bool,
}

/// Premultiplied ARGB32 pixel buffer (`[B, G, R, A]` little-endian per pixel).
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct OverlayCanvas {
    pub width: u32,
    pub height: u32,
    /// Tightly packed `width * height * 4` bytes in premultiplied BGRA (little-endian ARGB8888).
    pub data: Vec<u8>,
}

impl OverlayCanvas {
    /// Allocate a fully transparent (`0x00000000`) canvas.
    pub fn new(width: u32, height: u32) -> Self {
        let len = (width as usize).saturating_mul(height as usize).saturating_mul(4);
        Self {
            width,
            height,
            data: vec![0u8; len],
        }
    }

    /// Clear every pixel to fully transparent (`alpha = 0`).
    pub fn clear(&mut self) {
        self.data.fill(0);
    }

    pub fn is_empty(&self) -> bool {
        self.width == 0 || self.height == 0 || self.data.is_empty()
    }
}

/// Screen placement of the single unified overlay canvas (physical screen coordinates).
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct OverlayPlacement {
    /// Physical screen X of the overlay canvas top-left.
    pub x: i32,
    /// Physical screen Y of the overlay canvas top-left.
    pub y: i32,
    /// Canvas width in physical pixels.
    pub width: u32,
    /// Canvas height in physical pixels.
    pub height: u32,
    /// Optional monitor origin X in physical/compositor coordinates.
    pub monitor_x: Option<i32>,
    /// Optional monitor origin Y in physical/compositor coordinates.
    pub monitor_y: Option<i32>,
    /// Display scale factor (`>= 1.0`).
    pub dpr: f32,
}

/// Native platform click-through overlay backend.
pub trait OverlayBackend: Send {
    fn name(&self) -> &'static str;
    fn present(&mut self, placement: OverlayPlacement, canvas: &OverlayCanvas) -> Result<(), String>;
    fn hide(&mut self) -> Result<(), String>;
    fn close(&mut self);
}

/// Headless no-op overlay backend for unit tests and `--replay` preview runs.
#[derive(Debug, Default)]
pub struct NullOverlayBackend {
    pub presents: usize,
    pub hides: usize,
    pub last_placement: Option<OverlayPlacement>,
    pub last_canvas_size: Option<(u32, u32)>,
}

impl OverlayBackend for NullOverlayBackend {
    fn name(&self) -> &'static str {
        "null"
    }

    fn present(&mut self, placement: OverlayPlacement, canvas: &OverlayCanvas) -> Result<(), String> {
        self.presents += 1;
        self.last_placement = Some(placement);
        self.last_canvas_size = Some((canvas.width, canvas.height));
        Ok(())
    }

    fn hide(&mut self) -> Result<(), String> {
        self.hides += 1;
        Ok(())
    }

    fn close(&mut self) {}
}

/// Create the best available native click-through overlay backend for this OS/session.
pub fn create_platform_overlay_backend() -> Result<Box<dyn OverlayBackend>, String> {
    #[cfg(target_os = "linux")]
    {
        let use_wayland = crate::capture::linux::is_wayland_session();
        if use_wayland {
            match wayland::WaylandOverlayBackend::connect() {
                Ok(wl) => return Ok(Box::new(wl)),
                Err(wl_err) => {
                    if let Ok(x11_backend) = x11::X11OverlayBackend::connect() {
                        return Ok(Box::new(x11_backend));
                    }
                    return Err(format!("Wayland overlay unavailable: {wl_err}"));
                }
            }
        }
        match x11::X11OverlayBackend::connect() {
            Ok(x11_backend) => return Ok(Box::new(x11_backend)),
            Err(x11_err) => {
                if let Ok(wl) = wayland::WaylandOverlayBackend::connect() {
                    return Ok(Box::new(wl));
                }
                return Err(format!("X11 overlay unavailable: {x11_err}"));
            }
        }
    }

    #[cfg(target_os = "windows")]
    {
        let backend = windows::WindowsOverlayBackend::new()?;
        Ok(Box::new(backend))
    }

    #[cfg(not(any(target_os = "linux", target_os = "windows")))]
    {
        Err("Native HUD overlay is only supported on Linux and Windows".to_owned())
    }
}
