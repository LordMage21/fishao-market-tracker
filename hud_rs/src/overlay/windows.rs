//! Pure-Rust Win32 layered click-through overlay backend.
//!
//! Creates a `WS_POPUP` window with
//! `WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOPMOST | WS_EX_TOOLWINDOW`,
//! excludes it from screen captures (`WDA_EXCLUDEFROMCAPTURE` with `WDA_MONITOR`
//! fallback), and updates premultiplied BGRA pixels into a reusable top-down
//! 32bpp DIB section via `UpdateLayeredWindow(ULW_ALPHA)`.

use std::ffi::c_void;
use std::mem;
use std::ptr;

use windows::core::{HSTRING, PCWSTR};
use windows::Win32::Foundation::{
    COLORREF, ERROR_CLASS_ALREADY_EXISTS, GetLastError, HINSTANCE, HWND, LPARAM, LRESULT, POINT,
    SIZE, WPARAM,
};
use windows::Win32::Graphics::Gdi::{
    AC_SRC_ALPHA, AC_SRC_OVER, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, BLENDFUNCTION,
    CreateCompatibleDC, CreateDIBSection, DIB_RGB_COLORS, DeleteDC, DeleteObject, GdiFlush, GetDC,
    HBITMAP, HDC, HGDIOBJ, ReleaseDC, SelectObject,
};
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::HiDpi::{
    DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, SetProcessDpiAwarenessContext,
};
use windows::Win32::UI::WindowsAndMessaging::{
    CreateWindowExW, DefWindowProcW, DestroyWindow, DispatchMessageW, HWND_TOPMOST, MSG,
    PM_REMOVE, PeekMessageW, RegisterClassExW, SWP_NOACTIVATE, SWP_NOMOVE, SWP_NOSIZE,
    SW_SHOWNOACTIVATE, SetWindowDisplayAffinity, SetWindowPos, ShowWindow, TranslateMessage,
    ULW_ALPHA, UpdateLayeredWindow, WDA_EXCLUDEFROMCAPTURE, WDA_MONITOR, WNDCLASSEXW,
    WS_EX_LAYERED, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_EX_TRANSPARENT,
    WS_POPUP,
};

use super::{OverlayBackend, OverlayCanvas, OverlayPlacement};

const OVERLAY_CLASS_NAME: &str = "FishaoMarketHudOverlay";

unsafe extern "system" fn overlay_wndproc(
    hwnd: HWND,
    msg: u32,
    wparam: WPARAM,
    lparam: LPARAM,
) -> LRESULT {
    DefWindowProcW(hwnd, msg, wparam, lparam)
}

/// Win32 click-through layered HUD overlay window.
pub struct WindowsOverlayBackend {
    hwnd: HWND,
    mem_dc: HDC,
    bitmap: HBITMAP,
    prev_obj: HGDIOBJ,
    bits: *mut c_void,
    dib_width: u32,
    dib_height: u32,
    last_pos: (i32, i32),
    visible: bool,
    hidden: bool,
}

// Safety: all raw Win32/GDI handles are owned exclusively by this struct and
// accessed only via &mut self (never shared across threads).
unsafe impl Send for WindowsOverlayBackend {}

impl WindowsOverlayBackend {
    /// Register the overlay window class and create a hidden layered HUD window.
    pub fn new() -> Result<Self, String> {
        let class_name = HSTRING::from(OVERLAY_CLASS_NAME);
        let window_name = HSTRING::from("FISHAO Market HUD");

        // Safety: Win32 DPI awareness, window class registration, and creation with valid NUL-terminated names.
        let hwnd = unsafe {
            // Ensure standalone child process uses physical pixels matching DXGI/WGC capture.
            let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);

            let hmod = GetModuleHandleW(PCWSTR::null())
                .map_err(|e| format!("GetModuleHandleW failed: {e}"))?;
            let hinstance = HINSTANCE(hmod.0);

            let wc = WNDCLASSEXW {
                cbSize: mem::size_of::<WNDCLASSEXW>() as u32,
                lpfnWndProc: Some(overlay_wndproc),
                hInstance: hinstance,
                lpszClassName: PCWSTR(class_name.as_ptr()),
                ..WNDCLASSEXW::default()
            };
            if RegisterClassExW(&wc) == 0 {
                let err = GetLastError();
                if err != ERROR_CLASS_ALREADY_EXISTS {
                    return Err(format!("RegisterClassExW failed: {err:?}"));
                }
            }

            let ex_style = WS_EX_LAYERED
                | WS_EX_TRANSPARENT
                | WS_EX_NOACTIVATE
                | WS_EX_TOPMOST
                | WS_EX_TOOLWINDOW;
            let hwnd = CreateWindowExW(
                ex_style,
                &class_name,
                &window_name,
                WS_POPUP,
                0,
                0,
                1,
                1,
                None,
                None,
                Some(hinstance),
                None,
            )
            .map_err(|e| format!("CreateWindowExW failed: {e}"))?;
            if hwnd.0.is_null() {
                return Err("CreateWindowExW returned null HWND".to_owned());
            }

            // Exclude HUD from DXGI/WGC/BitBlt captures to avoid feedback loops.
            // Older Windows 10 builds (<2004) fall back to WDA_MONITOR.
            if SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE).is_err() {
                let _ = SetWindowDisplayAffinity(hwnd, WDA_MONITOR);
            }
            hwnd
        };

        Ok(Self {
            hwnd,
            mem_dc: HDC::default(),
            bitmap: HBITMAP::default(),
            prev_obj: HGDIOBJ::default(),
            bits: ptr::null_mut(),
            dib_width: 0,
            dib_height: 0,
            last_pos: (0, 0),
            visible: false,
            hidden: false,
        })
    }

    fn release_dib(&mut self) {
        // Safety: restores the original DC object before deleting our DIB and memory DC.
        unsafe {
            if !self.mem_dc.0.is_null() && !self.prev_obj.0.is_null() {
                let _ = SelectObject(self.mem_dc, self.prev_obj);
            }
            self.prev_obj = HGDIOBJ::default();
            if !self.bitmap.0.is_null() {
                let _ = DeleteObject(self.bitmap.into());
                self.bitmap = HBITMAP::default();
            }
            if !self.mem_dc.0.is_null() {
                let _ = DeleteDC(self.mem_dc);
                self.mem_dc = HDC::default();
            }
        }
        self.bits = ptr::null_mut();
        self.dib_width = 0;
        self.dib_height = 0;
    }

    fn ensure_dib(&mut self, width: u32, height: u32) -> Result<(), String> {
        if self.dib_width == width
            && self.dib_height == height
            && !self.bits.is_null()
            && !self.mem_dc.0.is_null()
            && !self.bitmap.0.is_null()
        {
            return Ok(());
        }
        self.release_dib();

        // Safety: creates a top-down 32bpp DIB section matching premultiplied BGRA layout.
        unsafe {
            let screen_dc = GetDC(None);
            if screen_dc.0.is_null() {
                return Err("GetDC(None) failed".to_owned());
            }
            let mem_dc = CreateCompatibleDC(Some(screen_dc));
            let mut bmi = BITMAPINFO::default();
            bmi.bmiHeader.biSize = mem::size_of::<BITMAPINFOHEADER>() as u32;
            bmi.bmiHeader.biWidth = width as i32;
            // Negative height selects top-down row order (row 0 = top-left).
            bmi.bmiHeader.biHeight = -(height as i32);
            bmi.bmiHeader.biPlanes = 1;
            bmi.bmiHeader.biBitCount = 32;
            bmi.bmiHeader.biCompression = BI_RGB.0;

            let mut bits = ptr::null_mut();
            let bitmap_res =
                CreateDIBSection(Some(screen_dc), &bmi, DIB_RGB_COLORS, &mut bits, None, 0);
            let _ = ReleaseDC(None, screen_dc);

            let bitmap = match bitmap_res {
                Ok(b) if !b.0.is_null() && !bits.is_null() && !mem_dc.0.is_null() => b,
                Ok(b) => {
                    if !b.0.is_null() {
                        let _ = DeleteObject(b.into());
                    }
                    if !mem_dc.0.is_null() {
                        let _ = DeleteDC(mem_dc);
                    }
                    return Err("CreateDIBSection failed".to_owned());
                }
                Err(_) => {
                    if !mem_dc.0.is_null() {
                        let _ = DeleteDC(mem_dc);
                    }
                    return Err("CreateDIBSection failed".to_owned());
                }
            };
            let prev = SelectObject(mem_dc, bitmap.into());
            if prev.0.is_null() || prev.0 == (-1isize as *mut c_void) {
                let _ = DeleteObject(bitmap.into());
                let _ = DeleteDC(mem_dc);
                return Err("SelectObject failed".to_owned());
            }

            self.mem_dc = mem_dc;
            self.bitmap = bitmap;
            self.prev_obj = prev;
            self.bits = bits;
            self.dib_width = width;
            self.dib_height = height;
        }
        Ok(())
    }

    fn update_layered(&self, x: i32, y: i32, width: u32, height: u32) -> Result<(), String> {
        let pt_dst = POINT { x, y };
        let size = SIZE {
            cx: width as i32,
            cy: height as i32,
        };
        let pt_src = POINT { x: 0, y: 0 };
        let blend = BLENDFUNCTION {
            BlendOp: AC_SRC_OVER as u8,
            BlendFlags: 0,
            SourceConstantAlpha: 255,
            AlphaFormat: AC_SRC_ALPHA as u8,
        };

        // Safety: mem_dc holds a valid 32bpp premultiplied BGRA DIB of `size`.
        unsafe {
            UpdateLayeredWindow(
                self.hwnd,
                None,
                Some(&pt_dst),
                Some(&size),
                Some(self.mem_dc),
                Some(&pt_src),
                COLORREF(0),
                Some(&blend),
                ULW_ALPHA,
            )
            .map_err(|e| format!("UpdateLayeredWindow failed: {e}"))
        }
    }

    fn pump_messages(&self) {
        // Safety: drains queued thread messages without blocking.
        unsafe {
            let mut msg = MSG::default();
            while PeekMessageW(&mut msg, None, 0, 0, PM_REMOVE).as_bool() {
                let _ = TranslateMessage(&msg);
                DispatchMessageW(&msg);
            }
        }
    }
}

impl OverlayBackend for WindowsOverlayBackend {
    fn name(&self) -> &'static str {
        "win32-layered"
    }

    fn present(&mut self, placement: OverlayPlacement, canvas: &OverlayCanvas) -> Result<(), String> {
        if self.hwnd.0.is_null() {
            return Err("Win32 overlay window is closed".to_owned());
        }
        if canvas.width == 0 || canvas.height == 0 {
            return Err("invalid or empty overlay canvas".to_owned());
        }
        if canvas.width > i32::MAX as u32 || canvas.height > i32::MAX as u32 {
            return Err("overlay canvas exceeds Win32 i32 dimensions".to_owned());
        }
        let expected_len = (canvas.width as usize)
            .checked_mul(canvas.height as usize)
            .and_then(|px| px.checked_mul(4))
            .ok_or("overlay canvas size overflow")?;
        if canvas.data.len() < expected_len {
            return Err("overlay canvas buffer is smaller than width * height * 4".to_owned());
        }

        self.ensure_dib(canvas.width, canvas.height)?;
        // Safety: flush pending GDI ops before writing DIB bits directly.
        unsafe {
            let _ = GdiFlush();
            ptr::copy_nonoverlapping(canvas.data.as_ptr(), self.bits as *mut u8, expected_len);
        }

        self.update_layered(placement.x, placement.y, canvas.width, canvas.height)?;

        // Safety: show and assert topmost without stealing focus from the game window.
        unsafe {
            if !self.visible {
                let _ = ShowWindow(self.hwnd, SW_SHOWNOACTIVATE);
                self.visible = true;
            }
            let _ = SetWindowPos(
                self.hwnd,
                Some(HWND_TOPMOST),
                0,
                0,
                0,
                0,
                SWP_NOACTIVATE | SWP_NOMOVE | SWP_NOSIZE,
            );
        }

        self.last_pos = (placement.x, placement.y);
        self.hidden = false;
        self.pump_messages();
        Ok(())
    }

    fn hide(&mut self) -> Result<(), String> {
        if self.hwnd.0.is_null() || !self.visible || self.hidden {
            self.pump_messages();
            return Ok(());
        }
        if !self.bits.is_null() && self.dib_width > 0 && self.dib_height > 0 {
            let total = (self.dib_width as usize) * (self.dib_height as usize) * 4;
            // Safety: flush pending GDI ops before zeroing DIB bits directly.
            unsafe {
                let _ = GdiFlush();
                ptr::write_bytes(self.bits as *mut u8, 0, total);
            }
            self.update_layered(self.last_pos.0, self.last_pos.1, self.dib_width, self.dib_height)?;
        }
        self.hidden = true;
        self.pump_messages();
        Ok(())
    }

    fn close(&mut self) {
        self.release_dib();
        if !self.hwnd.0.is_null() {
            // Safety: destroys the window created by `new()`.
            unsafe {
                let _ = DestroyWindow(self.hwnd);
            }
            self.hwnd = HWND::default();
        }
        self.visible = false;
        self.hidden = false;
    }
}

impl Drop for WindowsOverlayBackend {
    fn drop(&mut self) {
        self.close();
    }
}
