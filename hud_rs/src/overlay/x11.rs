//! Pure-Rust X11 32-bit ARGB override-redirect click-through overlay backend.
//!
//! Uses `x11rb` + `shape` extension to present premultiplied BGRA pixels with
//! an empty input shape (100% click-through) and zero window-manager animations.

use std::env;

use x11rb::connection::{Connection, RequestConnection};
use x11rb::protocol::shape;
use x11rb::protocol::xproto::{
    ClipOrdering, Colormap, ColormapAlloc, ConfigureWindowAux, ConnectionExt, CreateGCAux,
    CreateWindowAux, Gcontext, ImageFormat, Screen, StackMode, VisualClass, Window, WindowClass,
};
use x11rb::rust_connection::RustConnection;

use super::{OverlayBackend, OverlayCanvas, OverlayPlacement};

/// Overhead bytes reserved for the X11 `PutImage` fixed header and alignment.
const PUT_IMAGE_HEADER_RESERVE: usize = 64;

/// Find a 32-bit TrueColor ARGB visual on the given X11 screen.
fn find_argb_visual(screen: &Screen) -> Option<u32> {
    for depth in &screen.allowed_depths {
        if depth.depth == 32 {
            for visual in &depth.visuals {
                if visual.class == VisualClass::TRUE_COLOR {
                    return Some(visual.visual_id);
                }
            }
        }
    }
    None
}

/// X11 click-through 32-bit ARGB overlay window.
pub struct X11OverlayBackend {
    conn: Option<RustConnection>,
    window: Window,
    colormap: Colormap,
    gc: Gcontext,
    geom: Option<(i32, i32, u32, u32)>,
    mapped: bool,
    hidden: bool,
    transparent_row: Vec<u8>,
}

impl X11OverlayBackend {
    /// Connect to `DISPLAY` and create a hidden 32-bit ARGB click-through window.
    pub fn connect() -> Result<Self, String> {
        let display = env::var("DISPLAY").unwrap_or_default();
        if display.is_empty() {
            return Err("DISPLAY is not set".to_owned());
        }

        let (conn, screen_num) = RustConnection::connect(None)
            .map_err(|e| format!("failed to connect to X11 display {display}: {e}"))?;
        let screen = conn
            .setup()
            .roots
            .get(screen_num)
            .ok_or_else(|| "default X11 screen missing".to_owned())?
            .clone();

        let visual_id = find_argb_visual(&screen)
            .ok_or_else(|| "X11 screen does not expose a 32-bit TrueColor ARGB visual".to_owned())?;

        shape::query_version(&conn)
            .map_err(|e| format!("X11 SHAPE extension request failed: {e}"))?
            .reply()
            .map_err(|e| format!("X11 SHAPE extension unavailable: {e}"))?;

        let colormap = conn
            .generate_id()
            .map_err(|e| format!("failed to allocate X11 colormap id: {e}"))?;
        let window = conn
            .generate_id()
            .map_err(|e| format!("failed to allocate X11 window id: {e}"))?;
        let gc = conn
            .generate_id()
            .map_err(|e| format!("failed to allocate X11 GC id: {e}"))?;

        conn.create_colormap(ColormapAlloc::NONE, colormap, screen.root, visual_id)
            .map_err(|e| format!("X11 create_colormap failed: {e}"))?;

        // Depth-32 child on a depth-24 root requires background_pixel, border_pixel, and colormap.
        let aux = CreateWindowAux::new()
            .background_pixel(0)
            .border_pixel(0)
            .colormap(colormap)
            .override_redirect(1);
        conn.create_window(
            32,
            window,
            screen.root,
            0,
            0,
            1,
            1,
            0,
            WindowClass::INPUT_OUTPUT,
            visual_id,
            &aux,
        )
        .map_err(|e| format!("X11 create_window failed: {e}"))?;

        // Empty INPUT shape => 100% click-through.
        shape::rectangles(
            &conn,
            shape::SO::SET,
            shape::SK::INPUT,
            ClipOrdering::UNSORTED,
            window,
            0,
            0,
            &[],
        )
        .map_err(|e| format!("X11 shape::rectangles (empty input) failed: {e}"))?;

        conn.create_gc(gc, window, &CreateGCAux::new())
            .map_err(|e| format!("X11 create_gc failed: {e}"))?;
        conn.flush()
            .map_err(|e| format!("X11 flush failed: {e}"))?;

        Ok(Self {
            conn: Some(conn),
            window,
            colormap,
            gc,
            geom: None,
            mapped: false,
            hidden: false,
            transparent_row: Vec::new(),
        })
    }

    fn upload_pixels(&self, width: u32, height: u32, pixels: &[u8]) -> Result<(), String> {
        let Some(ref conn) = self.conn else {
            return Err("X11 connection is closed".to_owned());
        };
        let row_bytes = (width as usize)
            .checked_mul(4)
            .ok_or("X11 row byte overflow")?;
        if row_bytes == 0 || height == 0 {
            return Ok(());
        }
        let max_req = conn.maximum_request_bytes();
        let max_payload = max_req.saturating_sub(PUT_IMAGE_HEADER_RESERVE).max(row_bytes);
        let rows_per_chunk = (max_payload / row_bytes).max(1).min(height as usize);

        let mut y = 0usize;
        while y < height as usize {
            let chunk_rows = rows_per_chunk.min(height as usize - y);
            let start = y * row_bytes;
            let end = start + chunk_rows * row_bytes;
            conn.put_image(
                ImageFormat::Z_PIXMAP,
                self.window,
                self.gc,
                width as u16,
                chunk_rows as u16,
                0,
                y as i16,
                0,
                32,
                &pixels[start..end],
            )
            .map_err(|e| format!("X11 put_image failed: {e}"))?;
            y += chunk_rows;
        }
        conn.flush()
            .map_err(|e| format!("X11 flush failed: {e}"))?;
        Ok(())
    }
}

impl OverlayBackend for X11OverlayBackend {
    fn name(&self) -> &'static str {
        "x11-argb"
    }

    fn present(&mut self, placement: OverlayPlacement, canvas: &OverlayCanvas) -> Result<(), String> {
        let expected_len = (canvas.width as usize)
            .checked_mul(canvas.height as usize)
            .and_then(|px| px.checked_mul(4))
            .ok_or("overlay canvas size overflow")?;
        if canvas.width == 0 || canvas.height == 0 || canvas.data.len() < expected_len {
            return Err("invalid or empty overlay canvas".to_owned());
        }
        if canvas.width > u16::MAX as u32 || canvas.height > i16::MAX as u32 {
            return Err("overlay canvas exceeds X11 dimensions".to_owned());
        }
        if self.conn.is_none() {
            *self = Self::connect()?;
        }

        let target_geom = (placement.x, placement.y, canvas.width, canvas.height);
        if self.geom != Some(target_geom) {
            let res: Result<(), String> = if let Some(ref conn) = self.conn {
                let aux = ConfigureWindowAux::new()
                    .x(placement.x)
                    .y(placement.y)
                    .width(canvas.width)
                    .height(canvas.height)
                    .stack_mode(StackMode::ABOVE);
                conn.configure_window(self.window, &aux)
                    .map(|_| ())
                    .map_err(|e| format!("X11 configure_window failed: {e}"))
            } else {
                Ok(())
            };
            if let Err(err) = res {
                self.conn = None;
                self.mapped = false;
                self.hidden = false;
                self.geom = None;
                return Err(err);
            }
            self.geom = Some(target_geom);
        }

        if !self.mapped {
            let res: Result<(), String> = if let Some(ref conn) = self.conn {
                conn.map_window(self.window)
                    .map(|_| ())
                    .map_err(|e| format!("X11 map_window failed: {e}"))
            } else {
                Ok(())
            };
            if let Err(err) = res {
                self.conn = None;
                self.mapped = false;
                self.hidden = false;
                self.geom = None;
                return Err(err);
            }
            self.mapped = true;
        }

        if let Err(err) = self.upload_pixels(canvas.width, canvas.height, &canvas.data[..expected_len]) {
            self.conn = None;
            self.mapped = false;
            self.hidden = false;
            self.geom = None;
            return Err(err);
        }
        self.hidden = false;
        Ok(())
    }

    fn hide(&mut self) -> Result<(), String> {
        if self.hidden || !self.mapped {
            return Ok(());
        }
        let Some((_x, _y, width, height)) = self.geom else {
            return Ok(());
        };
        let total = (width as usize) * (height as usize) * 4;
        if self.transparent_row.len() < total {
            self.transparent_row.resize(total, 0);
        }
        self.upload_pixels(width, height, &self.transparent_row[..total])?;
        self.hidden = true;
        Ok(())
    }

    fn close(&mut self) {
        if let Some(conn) = self.conn.take() {
            let _ = conn.free_gc(self.gc);
            let _ = conn.destroy_window(self.window);
            let _ = conn.free_colormap(self.colormap);
            let _ = conn.flush();
        }
        self.mapped = false;
        self.hidden = false;
        self.geom = None;
        self.transparent_row.clear();
    }
}

impl Drop for X11OverlayBackend {
    fn drop(&mut self) {
        self.close();
    }
}
