//! Windows screen capture backends:
//! - Window mode (preferred for FISHAO / `auto`): Windows Graphics Capture (WGC)
//!   with D3D11 + automatic fallback to Win32 `PrintWindow` / GDI `BitBlt`.
//! - Monitor mode: DXGI Desktop Duplication (`IDXGIOutputDuplication` + D3D11)
//!   with automatic fallback to Win32 GDI `BitBlt` (no yellow capture border).
//! - Auto mode: tries `window` when the FISHAO window is found and WGC /
//!   `PrintWindow` succeeds, otherwise falls back cleanly to `monitor`.

use std::ffi::c_void;
use std::mem;
use std::ptr;
use std::thread;
use std::time::Duration;

use windows::core::{Interface, BOOL, HSTRING, PCWSTR};
use windows::Graphics::Capture::{
    Direct3D11CaptureFramePool, GraphicsCaptureItem, GraphicsCaptureSession,
};
use windows::Graphics::DirectX::Direct3D11::IDirect3DDevice;
use windows::Graphics::DirectX::DirectXPixelFormat;
use windows::Graphics::SizeInt32;
use windows::Win32::Foundation::{HMODULE, HWND, LPARAM, POINT, RECT, RPC_E_CHANGED_MODE};
use windows::Win32::Graphics::Direct3D::{
    D3D_DRIVER_TYPE_HARDWARE, D3D_DRIVER_TYPE_UNKNOWN, D3D_DRIVER_TYPE_WARP,
    D3D_FEATURE_LEVEL_10_0, D3D_FEATURE_LEVEL_10_1, D3D_FEATURE_LEVEL_11_0, D3D_FEATURE_LEVEL_11_1,
};
use windows::Win32::Graphics::Direct3D11::{
    D3D11CreateDevice, ID3D11Device, ID3D11DeviceContext, ID3D11Texture2D, D3D11_CPU_ACCESS_READ,
    D3D11_CREATE_DEVICE_BGRA_SUPPORT, D3D11_MAPPED_SUBRESOURCE, D3D11_MAP_READ, D3D11_SDK_VERSION,
    D3D11_TEXTURE2D_DESC, D3D11_USAGE_STAGING,
};
use windows::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_EXTENDED_FRAME_BOUNDS};
use windows::Win32::Graphics::Dxgi::Common::{
    DXGI_FORMAT, DXGI_FORMAT_B8G8R8A8_UNORM, DXGI_FORMAT_B8G8R8X8_UNORM, DXGI_SAMPLE_DESC,
};
use windows::Win32::Graphics::Dxgi::{
    CreateDXGIFactory1, IDXGIAdapter1, IDXGIDevice, IDXGIFactory1, IDXGIOutput, IDXGIOutput1,
    IDXGIOutputDuplication, IDXGIResource, DXGI_ERROR_ACCESS_LOST, DXGI_ERROR_INVALID_CALL,
    DXGI_ERROR_NOT_FOUND, DXGI_ERROR_WAIT_TIMEOUT, DXGI_OUTDUPL_FRAME_INFO,
};
use windows::Win32::Graphics::Gdi::{
    BitBlt, ClientToScreen, CreateCompatibleDC, CreateDIBSection, DeleteDC, DeleteObject, GdiFlush,
    GetDC, GetDeviceCaps, GetMonitorInfoW, MonitorFromPoint, MonitorFromWindow, ReleaseDC,
    SelectObject, BITMAPINFO, BITMAPINFOHEADER, BI_RGB, DIB_RGB_COLORS, HBITMAP, HDC, HGDIOBJ,
    HMONITOR, LOGPIXELSX, MONITORINFOEXW, MONITOR_DEFAULTTONEAREST, MONITOR_DEFAULTTOPRIMARY,
    SRCCOPY,
};
use windows::Win32::Storage::Xps::{PrintWindow, PRINT_WINDOW_FLAGS};
use windows::Win32::System::WinRT::Direct3D11::{
    CreateDirect3D11DeviceFromDXGIDevice, IDirect3DDxgiInterfaceAccess,
};
use windows::Win32::System::WinRT::Graphics::Capture::IGraphicsCaptureItemInterop;
use windows::Win32::System::WinRT::{RoInitialize, RoUninitialize, RO_INIT_MULTITHREADED};
use windows::Win32::UI::HiDpi::{GetDpiForMonitor, GetDpiForWindow, MDT_EFFECTIVE_DPI};
use windows::Win32::UI::WindowsAndMessaging::{
    EnumWindows, FindWindowW, GetClientRect, GetForegroundWindow, GetWindowRect,
    GetWindowTextLengthW, GetWindowTextW, IsIconic, IsWindowVisible,
};

use super::types::{
    monotonic_seconds, CaptureConfig, CaptureError, CaptureMode, Frame, GameWindowInfo,
    PixelFormat, Rect,
};
use super::{CaptureBackend, ErrorCallback, FrameCallback, ReadyCallback};

const EXACT_GAME_TITLE: &str = "FISHAO - Reborn";
const PW_RENDERFULLCONTENT_FLAG: PRINT_WINDOW_FLAGS = PRINT_WINDOW_FLAGS(0x0000_0002);
const MIN_VALID_DPI: u32 = 48;
const MAX_VALID_DPI: u32 = 960;

// Kept in sync with fishao_market/shop/platform/windows.py and hud_cpp.
const EXCLUDED_TITLE_SUBSTRINGS: &[&str] = &[
    "market",
    "wiki",
    "chrome",
    "firefox",
    "edge",
    "brave",
    "opera",
    "discord",
    "explorer",
    "visual studio",
    "code",
    "t3 code",
];

const FEATURE_LEVELS: &[windows::Win32::Graphics::Direct3D::D3D_FEATURE_LEVEL] = &[
    D3D_FEATURE_LEVEL_11_1,
    D3D_FEATURE_LEVEL_11_0,
    D3D_FEATURE_LEVEL_10_1,
    D3D_FEATURE_LEVEL_10_0,
];

// ---------------------------------------------------------------------------
// Public testable Windows helpers
// ---------------------------------------------------------------------------

/// Return `true` if `title` matches the FISHAO game window.
///
/// Matches exact `"FISHAO - Reborn"` (case-insensitive) or any title containing
/// `hint` (case-insensitive) that does not contain known non-game substrings.
pub fn is_matching_game_title(title: &str, hint: &str) -> bool {
    if title.is_empty() {
        return false;
    }
    if title.eq_ignore_ascii_case(EXACT_GAME_TITLE) {
        return true;
    }
    if hint.is_empty() {
        return false;
    }
    let lower = title.to_ascii_lowercase();
    let hint_lower = hint.to_ascii_lowercase();
    if !lower.contains(&hint_lower) {
        return false;
    }
    !EXCLUDED_TITLE_SUBSTRINGS
        .iter()
        .any(|ex| lower.contains(ex))
}

/// User-facing warning for WGC window capture on older Windows 10 builds.
pub fn window_mode_warning_text() -> String {
    "Window-only capture (WGC) may display a yellow capture border around \
     the FISHAO window on older Windows 10 builds (automatically disabled on \
     Windows 11 22H2+ via IsBorderRequired=false). Use --mode monitor to avoid \
     the border on Windows 10."
        .to_owned()
}

// ---------------------------------------------------------------------------
// Win32 / D3D11 / DXGI / WGC helpers
// ---------------------------------------------------------------------------

fn rect_from_win32(r: RECT) -> Rect {
    Rect {
        x: r.left,
        y: r.top,
        width: (r.right - r.left).max(0),
        height: (r.bottom - r.top).max(0),
    }
}

fn is_supported_dxgi_format(fmt: DXGI_FORMAT) -> bool {
    fmt == DXGI_FORMAT_B8G8R8A8_UNORM || fmt == DXGI_FORMAT_B8G8R8X8_UNORM
}

fn read_window_title(hwnd: HWND) -> String {
    unsafe {
        let len = GetWindowTextLengthW(hwnd);
        if len <= 0 {
            return String::new();
        }
        let mut buf = vec![0u16; len as usize + 1];
        let copied = GetWindowTextW(hwnd, &mut buf);
        if copied <= 0 {
            return String::new();
        }
        String::from_utf16_lossy(&buf[..copied as usize])
    }
}

#[derive(Clone, Default)]
struct MonitorDetails {
    handle: Option<HMONITOR>,
    rect: Rect,
    name: String,
}

fn query_monitor_details(hmon: HMONITOR) -> MonitorDetails {
    if hmon.0.is_null() {
        return MonitorDetails::default();
    }
    unsafe {
        let mut mi = MONITORINFOEXW::default();
        mi.monitorInfo.cbSize = mem::size_of::<MONITORINFOEXW>() as u32;
        if !GetMonitorInfoW(hmon, &mut mi.monitorInfo).as_bool() {
            return MonitorDetails::default();
        }
        let nul = mi
            .szDevice
            .iter()
            .position(|&c| c == 0)
            .unwrap_or(mi.szDevice.len());
        MonitorDetails {
            handle: Some(hmon),
            rect: rect_from_win32(mi.monitorInfo.rcMonitor),
            name: String::from_utf16_lossy(&mi.szDevice[..nul]),
        }
    }
}

fn monitor_for_window(hwnd: HWND) -> MonitorDetails {
    unsafe { query_monitor_details(MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)) }
}

fn primary_monitor_details() -> MonitorDetails {
    unsafe {
        query_monitor_details(MonitorFromPoint(
            POINT { x: 0, y: 0 },
            MONITOR_DEFAULTTOPRIMARY,
        ))
    }
}

fn query_dpi_scale(hwnd: Option<HWND>, hmon: Option<HMONITOR>) -> f32 {
    unsafe {
        if let Some(h) = hwnd {
            let dpi = GetDpiForWindow(h);
            if (MIN_VALID_DPI..=MAX_VALID_DPI).contains(&dpi) {
                return dpi as f32 / 96.0;
            }
        }
        if let Some(m) = hmon {
            let mut dpi_x = 0u32;
            let mut dpi_y = 0u32;
            if GetDpiForMonitor(m, MDT_EFFECTIVE_DPI, &mut dpi_x, &mut dpi_y).is_ok()
                && (MIN_VALID_DPI..=MAX_VALID_DPI).contains(&dpi_x)
            {
                return dpi_x as f32 / 96.0;
            }
        }
        let dc = GetDC(None);
        if !dc.0.is_null() {
            let dpi = GetDeviceCaps(Some(dc), LOGPIXELSX);
            let _ = ReleaseDC(None, dc);
            if dpi >= MIN_VALID_DPI as i32 && dpi <= MAX_VALID_DPI as i32 {
                return dpi as f32 / 96.0;
            }
        }
    }
    1.0
}

fn query_window_capture_bounds(hwnd: HWND) -> Rect {
    unsafe {
        let mut rc = RECT::default();
        if DwmGetWindowAttribute(
            hwnd,
            DWMWA_EXTENDED_FRAME_BOUNDS,
            &mut rc as *mut RECT as *mut c_void,
            mem::size_of::<RECT>() as u32,
        )
        .is_ok()
        {
            let ext = rect_from_win32(rc);
            if !ext.is_empty() {
                return ext;
            }
        }
        if GetWindowRect(hwnd, &mut rc).is_ok() {
            return rect_from_win32(rc);
        }
    }
    Rect::default()
}

struct EnumWindowsCtx<'a> {
    hint: &'a str,
    found: Option<HWND>,
}

unsafe extern "system" fn enum_windows_proc(hwnd: HWND, lparam: LPARAM) -> BOOL {
    let ctx = &mut *(lparam.0 as *mut EnumWindowsCtx<'_>);
    if !IsWindowVisible(hwnd).as_bool() {
        return BOOL(1);
    }
    let title = read_window_title(hwnd);
    if is_matching_game_title(&title, ctx.hint) {
        ctx.found = Some(hwnd);
        return BOOL(0);
    }
    BOOL(1)
}

#[derive(Default)]
struct FoundGameWindow {
    hwnd: Option<HWND>,
    info: GameWindowInfo,
    monitor: MonitorDetails,
}

fn build_game_window(hwnd: HWND) -> FoundGameWindow {
    unsafe {
        let visible_flag = IsWindowVisible(hwnd).as_bool() && !IsIconic(hwnd).as_bool();
        let focused = GetForegroundWindow() == hwnd;
        let window_title = read_window_title(hwnd);

        let mut client_rc = RECT::default();
        if GetClientRect(hwnd, &mut client_rc).is_err() {
            return FoundGameWindow {
                hwnd: Some(hwnd),
                info: GameWindowInfo {
                    running: true,
                    visible: visible_flag,
                    focused,
                    window_title,
                    ..GameWindowInfo::default()
                },
                monitor: MonitorDetails::default(),
            };
        }

        let mut top_left = POINT {
            x: client_rc.left,
            y: client_rc.top,
        };
        if !ClientToScreen(hwnd, &mut top_left).as_bool() {
            return FoundGameWindow::default();
        }
        let width = (client_rc.right - client_rc.left).max(0);
        let height = (client_rc.bottom - client_rc.top).max(0);
        let monitor = monitor_for_window(hwnd);

        FoundGameWindow {
            hwnd: Some(hwnd),
            info: GameWindowInfo {
                running: true,
                visible: visible_flag && width > 0 && height > 0,
                focused,
                client_rect: Rect {
                    x: top_left.x,
                    y: top_left.y,
                    width,
                    height,
                },
                has_monitor_origin: monitor.handle.is_some(),
                monitor_origin_x: monitor.rect.x,
                monitor_origin_y: monitor.rect.y,
                monitor_name: monitor.name.clone(),
                window_title,
            },
            monitor,
        }
    }
}

fn find_fishao_window(hint: &str) -> FoundGameWindow {
    unsafe {
        let exact_w = HSTRING::from(EXACT_GAME_TITLE);
        if let Ok(exact) = FindWindowW(PCWSTR::null(), &exact_w) {
            if !exact.0.is_null()
                && IsWindowVisible(exact).as_bool()
                && is_matching_game_title(EXACT_GAME_TITLE, hint)
            {
                return build_game_window(exact);
            }
        }
        let mut ctx = EnumWindowsCtx { hint, found: None };
        let _ = EnumWindows(Some(enum_windows_proc), LPARAM(&mut ctx as *mut _ as isize));
        if let Some(hwnd) = ctx.found {
            return build_game_window(hwnd);
        }
    }
    FoundGameWindow::default()
}

fn ensure_staging_texture(
    device: &ID3D11Device,
    staging: &mut Option<ID3D11Texture2D>,
    width: u32,
    height: u32,
    format: DXGI_FORMAT,
) -> Result<(), CaptureError> {
    if width == 0 || height == 0 {
        return Err(CaptureError::InvalidFrame(
            "empty staging texture size".into(),
        ));
    }
    if let Some(ref tex) = staging {
        let mut desc = D3D11_TEXTURE2D_DESC::default();
        unsafe { tex.GetDesc(&mut desc) };
        if desc.Width == width && desc.Height == height && desc.Format == format {
            return Ok(());
        }
        *staging = None;
    }

    let desc = D3D11_TEXTURE2D_DESC {
        Width: width,
        Height: height,
        MipLevels: 1,
        ArraySize: 1,
        Format: format,
        SampleDesc: DXGI_SAMPLE_DESC {
            Count: 1,
            Quality: 0,
        },
        Usage: D3D11_USAGE_STAGING,
        BindFlags: 0,
        CPUAccessFlags: D3D11_CPU_ACCESS_READ.0 as u32,
        MiscFlags: 0,
    };
    let mut created = None;
    unsafe { device.CreateTexture2D(&desc, None, Some(&mut created)) }
        .map_err(|e| CaptureError::Backend(format!("CreateTexture2D staging failed: {e}")))?;
    *staging = created;
    Ok(())
}

fn copy_texture_to_staging(
    device: &ID3D11Device,
    context: &ID3D11DeviceContext,
    src_tex: &ID3D11Texture2D,
    staging: &mut Option<ID3D11Texture2D>,
) -> Result<D3D11_TEXTURE2D_DESC, CaptureError> {
    let mut desc = D3D11_TEXTURE2D_DESC::default();
    unsafe { src_tex.GetDesc(&mut desc) };
    if !is_supported_dxgi_format(desc.Format)
        || desc.SampleDesc.Count != 1
        || desc.Width == 0
        || desc.Height == 0
    {
        return Err(CaptureError::InvalidFrame(
            "unsupported DXGI capture texture format".into(),
        ));
    }
    ensure_staging_texture(device, staging, desc.Width, desc.Height, desc.Format)?;
    if let Some(ref dst) = staging {
        unsafe { context.CopyResource(dst, src_tex) };
    }
    Ok(desc)
}

fn read_staging_to_frame(
    context: &ID3D11DeviceContext,
    staging: &ID3D11Texture2D,
    copy_width: u32,
    copy_height: u32,
) -> Result<Frame, CaptureError> {
    if copy_width == 0 || copy_height == 0 {
        return Err(CaptureError::InvalidFrame("empty copy dimensions".into()));
    }
    let mut mapped = D3D11_MAPPED_SUBRESOURCE::default();
    unsafe { context.Map(staging, 0, D3D11_MAP_READ, 0, Some(&mut mapped)) }
        .map_err(|e| CaptureError::Backend(format!("D3D11 Map failed: {e}")))?;

    let result = (|| {
        if mapped.pData.is_null() {
            return Err(CaptureError::InvalidFrame("mapped pointer is null".into()));
        }
        let tight_stride = copy_width as usize * 4;
        let row_pitch = mapped.RowPitch as usize;
        if row_pitch < tight_stride {
            return Err(CaptureError::InvalidFrame(
                "mapped RowPitch smaller than row".into(),
            ));
        }
        let total = tight_stride * copy_height as usize;
        let mut pixels = vec![0u8; total];
        let src_base = mapped.pData as *const u8;
        for y in 0..copy_height as usize {
            unsafe {
                let src = src_base.add(y * row_pitch);
                let dst = pixels.as_mut_ptr().add(y * tight_stride);
                ptr::copy_nonoverlapping(src, dst, tight_stride);
            }
        }
        Ok(Frame {
            pixels,
            width: copy_width,
            height: copy_height,
            stride: tight_stride,
            format: PixelFormat::Bgra8,
            ..Frame::default()
        })
    })();

    unsafe { context.Unmap(staging, 0) };
    result
}

// ---------------------------------------------------------------------------
// GDI DIBSection buffer
// ---------------------------------------------------------------------------

struct GdiBuffer {
    mem_dc: HDC,
    bitmap: HBITMAP,
    prev_obj: HGDIOBJ,
    bits: *mut c_void,
    width: i32,
    height: i32,
}

unsafe impl Send for GdiBuffer {}

impl Default for GdiBuffer {
    fn default() -> Self {
        Self {
            mem_dc: HDC::default(),
            bitmap: HBITMAP::default(),
            prev_obj: HGDIOBJ::default(),
            bits: ptr::null_mut(),
            width: 0,
            height: 0,
        }
    }
}

impl GdiBuffer {
    fn reset(&mut self) {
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
        self.width = 0;
        self.height = 0;
    }

    fn ensure(&mut self, w: i32, h: i32) -> Result<(), CaptureError> {
        if w <= 0 || h <= 0 {
            return Err(CaptureError::InvalidFrame("empty GDI buffer size".into()));
        }
        if !self.mem_dc.0.is_null()
            && !self.bitmap.0.is_null()
            && !self.bits.is_null()
            && self.width == w
            && self.height == h
        {
            return Ok(());
        }
        self.reset();

        unsafe {
            let screen_dc = GetDC(None);
            if screen_dc.0.is_null() {
                return Err(CaptureError::Backend("GetDC(None) failed".into()));
            }
            let mem_dc = CreateCompatibleDC(Some(screen_dc));
            let mut bmi = BITMAPINFO::default();
            bmi.bmiHeader.biSize = mem::size_of::<BITMAPINFOHEADER>() as u32;
            bmi.bmiHeader.biWidth = w;
            // Negative height requests top-down DIB matching BGRA8 memory order.
            bmi.bmiHeader.biHeight = -h;
            bmi.bmiHeader.biPlanes = 1;
            bmi.bmiHeader.biBitCount = 32;
            bmi.bmiHeader.biCompression = BI_RGB.0;
            let mut bits = ptr::null_mut();
            let bitmap_res =
                CreateDIBSection(Some(screen_dc), &bmi, DIB_RGB_COLORS, &mut bits, None, 0);
            let _ = ReleaseDC(None, screen_dc);

            let bitmap = match bitmap_res {
                Ok(b) if !b.0.is_null() && !bits.is_null() && !mem_dc.0.is_null() => b,
                _ => {
                    if !mem_dc.0.is_null() {
                        let _ = DeleteDC(mem_dc);
                    }
                    return Err(CaptureError::Backend("CreateDIBSection failed".into()));
                }
            };
            let prev = SelectObject(mem_dc, bitmap.into());
            if prev.0.is_null() {
                let _ = DeleteObject(bitmap.into());
                let _ = DeleteDC(mem_dc);
                return Err(CaptureError::Backend("SelectObject failed".into()));
            }
            self.mem_dc = mem_dc;
            self.bitmap = bitmap;
            self.prev_obj = prev;
            self.bits = bits;
            self.width = w;
            self.height = h;
        }
        Ok(())
    }

    fn copy_to_frame(&self) -> Result<Frame, CaptureError> {
        if self.bits.is_null() || self.width <= 0 || self.height <= 0 {
            return Err(CaptureError::InvalidFrame(
                "GDI buffer uninitialized".into(),
            ));
        }
        let stride = self.width as usize * 4;
        let total = stride * self.height as usize;
        let mut pixels = vec![0u8; total];
        unsafe {
            let _ = GdiFlush();
            ptr::copy_nonoverlapping(self.bits as *const u8, pixels.as_mut_ptr(), total);
        }
        Ok(Frame {
            pixels,
            width: self.width as u32,
            height: self.height as u32,
            stride,
            format: PixelFormat::Bgra8,
            ..Frame::default()
        })
    }
}

impl Drop for GdiBuffer {
    fn drop(&mut self) {
        self.reset();
    }
}

// ---------------------------------------------------------------------------
// DXGI Desktop Duplication state
// ---------------------------------------------------------------------------

#[derive(Default)]
struct DxgiState {
    device: Option<ID3D11Device>,
    context: Option<ID3D11DeviceContext>,
    duplication: Option<IDXGIOutputDuplication>,
    staging: Option<ID3D11Texture2D>,
    monitor_rect: Rect,
    requested_monitor_rect: Rect,
}

impl DxgiState {
    fn reset(&mut self) {
        self.staging = None;
        self.duplication = None;
        self.context = None;
        self.device = None;
        self.monitor_rect = Rect::default();
        self.requested_monitor_rect = Rect::default();
    }

    fn init_for_monitor(&mut self, target_rect: Rect) -> Result<(), CaptureError> {
        self.reset();
        unsafe {
            let factory: IDXGIFactory1 = CreateDXGIFactory1()
                .map_err(|e| CaptureError::Backend(format!("CreateDXGIFactory1 failed: {e}")))?;

            let center_x = target_rect.x + target_rect.width / 2;
            let center_y = target_rect.y + target_rect.height / 2;

            let mut matched: Option<(IDXGIAdapter1, IDXGIOutput, Rect)> = None;
            let mut fallback: Option<(IDXGIAdapter1, IDXGIOutput, Rect)> = None;

            for ai in 0u32.. {
                let adapter = match factory.EnumAdapters1(ai) {
                    Ok(a) => a,
                    Err(e) if e.code() == DXGI_ERROR_NOT_FOUND => break,
                    Err(_) => break,
                };
                for oi in 0u32.. {
                    let output = match adapter.EnumOutputs(oi) {
                        Ok(o) => o,
                        Err(e) if e.code() == DXGI_ERROR_NOT_FOUND => break,
                        Err(_) => break,
                    };
                    let Ok(desc) = output.GetDesc() else {
                        continue;
                    };
                    if !desc.AttachedToDesktop.as_bool() {
                        continue;
                    }
                    let out_rect = rect_from_win32(desc.DesktopCoordinates);
                    if fallback.is_none() {
                        fallback = Some((adapter.clone(), output.clone(), out_rect));
                    }
                    if !target_rect.is_empty() {
                        if out_rect == target_rect
                            || (out_rect.x == target_rect.x && out_rect.y == target_rect.y)
                        {
                            matched = Some((adapter.clone(), output, out_rect));
                            break;
                        }
                        if matched.is_none() && out_rect.contains(center_x, center_y) {
                            matched = Some((adapter.clone(), output, out_rect));
                        }
                    } else if out_rect.x == 0 && out_rect.y == 0 {
                        matched = Some((adapter.clone(), output, out_rect));
                        break;
                    }
                }
                if let Some((_, _, mr)) = matched {
                    if target_rect.is_empty()
                        || mr == target_rect
                        || (mr.x == target_rect.x && mr.y == target_rect.y)
                    {
                        break;
                    }
                }
            }

            let Some((adapter, output, matched_rect)) = matched.or(fallback) else {
                return Err(CaptureError::Backend(
                    "no attached DXGI desktop output found".into(),
                ));
            };

            let mut device = None;
            let mut context = None;
            D3D11CreateDevice(
                &adapter,
                D3D_DRIVER_TYPE_UNKNOWN,
                HMODULE::default(),
                D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                Some(FEATURE_LEVELS),
                D3D11_SDK_VERSION,
                Some(&mut device),
                None,
                Some(&mut context),
            )
            .map_err(|e| CaptureError::Backend(format!("D3D11CreateDevice (DXGI) failed: {e}")))?;
            let (Some(device), Some(context)) = (device, context) else {
                return Err(CaptureError::Backend(
                    "D3D11CreateDevice returned null".into(),
                ));
            };

            let output1: IDXGIOutput1 = output
                .cast()
                .map_err(|e| CaptureError::Backend(format!("IDXGIOutput1 unavailable: {e}")))?;
            let duplication = output1
                .DuplicateOutput(&device)
                .map_err(|e| CaptureError::Backend(format!("DuplicateOutput failed: {e}")))?;

            self.device = Some(device);
            self.context = Some(context);
            self.duplication = Some(duplication);
            self.monitor_rect = matched_rect;
            self.requested_monitor_rect = target_rect;
            Ok(())
        }
    }
}

// ---------------------------------------------------------------------------
// Windows Graphics Capture (WGC) state
// ---------------------------------------------------------------------------

#[derive(Default)]
struct WgcState {
    device: Option<ID3D11Device>,
    context: Option<ID3D11DeviceContext>,
    staging: Option<ID3D11Texture2D>,
    winrt_device: Option<IDirect3DDevice>,
    frame_pool: Option<Direct3D11CaptureFramePool>,
    session: Option<GraphicsCaptureSession>,
    pool_size: SizeInt32,
    target_hwnd: Option<HWND>,
}

impl WgcState {
    fn close_session(&mut self) {
        if let Some(session) = self.session.take() {
            let _ = session.Close();
        }
        if let Some(pool) = self.frame_pool.take() {
            let _ = pool.Close();
        }
        self.staging = None;
        self.pool_size = SizeInt32::default();
        self.target_hwnd = None;
    }

    fn reset(&mut self) {
        self.close_session();
        self.winrt_device = None;
        self.context = None;
        self.device = None;
    }

    fn init_runtime(&mut self) -> Result<(), CaptureError> {
        self.reset();
        unsafe {
            let mut device = None;
            let mut context = None;
            let hw = D3D11CreateDevice(
                None,
                D3D_DRIVER_TYPE_HARDWARE,
                HMODULE::default(),
                D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                Some(FEATURE_LEVELS),
                D3D11_SDK_VERSION,
                Some(&mut device),
                None,
                Some(&mut context),
            );
            if hw.is_err() || device.is_none() || context.is_none() {
                D3D11CreateDevice(
                    None,
                    D3D_DRIVER_TYPE_WARP,
                    HMODULE::default(),
                    D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                    Some(FEATURE_LEVELS),
                    D3D11_SDK_VERSION,
                    Some(&mut device),
                    None,
                    Some(&mut context),
                )
                .map_err(|e| {
                    CaptureError::Backend(format!("D3D11CreateDevice (WGC) failed: {e}"))
                })?;
            }
            let (Some(device), Some(context)) = (device, context) else {
                return Err(CaptureError::Backend(
                    "D3D11CreateDevice (WGC) returned null".into(),
                ));
            };
            let dxgi_device: IDXGIDevice = device
                .cast()
                .map_err(|e| CaptureError::Backend(format!("IDXGIDevice cast failed: {e}")))?;
            let inspectable = CreateDirect3D11DeviceFromDXGIDevice(&dxgi_device).map_err(|e| {
                CaptureError::Backend(format!("CreateDirect3D11DeviceFromDXGIDevice failed: {e}"))
            })?;
            let winrt_device: IDirect3DDevice = inspectable
                .cast()
                .map_err(|e| CaptureError::Backend(format!("IDirect3DDevice cast failed: {e}")))?;

            self.device = Some(device);
            self.context = Some(context);
            self.winrt_device = Some(winrt_device);
            Ok(())
        }
    }

    fn start_session_for_hwnd(&mut self, hwnd: HWND) -> Result<(), CaptureError> {
        self.close_session();
        let winrt_device = self
            .winrt_device
            .as_ref()
            .ok_or_else(|| CaptureError::Backend("WGC runtime not initialized".into()))?;
        unsafe {
            let interop: IGraphicsCaptureItemInterop = windows::core::factory::<
                GraphicsCaptureItem,
                IGraphicsCaptureItemInterop,
            >()
            .map_err(|e| {
                CaptureError::Backend(format!("IGraphicsCaptureItemInterop unavailable: {e}"))
            })?;
            let item: GraphicsCaptureItem = interop
                .CreateForWindow(hwnd)
                .map_err(|e| CaptureError::Backend(format!("CreateForWindow failed: {e}")))?;
            let size = item.Size().map_err(|e| {
                CaptureError::Backend(format!("GraphicsCaptureItem::Size failed: {e}"))
            })?;
            if size.Width <= 0 || size.Height <= 0 {
                return Err(CaptureError::InvalidFrame(
                    "WGC item returned empty size".into(),
                ));
            }

            let pool = Direct3D11CaptureFramePool::CreateFreeThreaded(
                winrt_device,
                DirectXPixelFormat::B8G8R8A8UIntNormalized,
                2,
                size,
            )
            .map_err(|e| CaptureError::Backend(format!("CreateFreeThreaded failed: {e}")))?;
            let session = pool
                .CreateCaptureSession(&item)
                .map_err(|e| CaptureError::Backend(format!("CreateCaptureSession failed: {e}")))?;

            // Best-effort: hide cursor and remove the yellow capture border on Win11 22H2+.
            // Both return errors on older Windows 10 builds and are safely ignored.
            let _ = session.SetIsCursorCaptureEnabled(false);
            let _ = session.SetIsBorderRequired(false);

            session
                .StartCapture()
                .map_err(|e| CaptureError::Backend(format!("StartCapture failed: {e}")))?;

            self.frame_pool = Some(pool);
            self.session = Some(session);
            self.pool_size = size;
            self.target_hwnd = Some(hwnd);
            Ok(())
        }
    }
}

// ---------------------------------------------------------------------------
// Unified Windows capture backend (auto | window | monitor)
// ---------------------------------------------------------------------------

pub struct WindowsCaptureBackend {
    config: CaptureConfig,
    active_mode: CaptureMode,
    backend_name: String,
    last_error: Option<String>,
    ready: bool,
    use_dxgi: bool,
    use_wgc: bool,
    ro_initialized: bool,
    ro_thread: Option<thread::ThreadId>,
    dxgi: DxgiState,
    wgc: WgcState,
    gdi: GdiBuffer,
    last_frame: Option<Frame>,
    last_frame_rect: Rect,
    seq: u64,
}

// Safety: all raw Win32/COM handles are accessed exclusively via &mut self and
// RoUninitialize is strictly guarded by `ro_thread`.
unsafe impl Send for WindowsCaptureBackend {}

impl WindowsCaptureBackend {
    pub fn new(config: CaptureConfig) -> Self {
        let initial_mode = match config.mode {
            CaptureMode::Auto | CaptureMode::Window => CaptureMode::Window,
            CaptureMode::Monitor => CaptureMode::Monitor,
        };
        let initial_name = match initial_mode {
            CaptureMode::Window => "windows-wgc",
            _ => "windows-dxgi",
        };
        Self {
            config,
            active_mode: initial_mode,
            backend_name: initial_name.to_owned(),
            last_error: None,
            ready: false,
            use_dxgi: false,
            use_wgc: false,
            ro_initialized: false,
            ro_thread: None,
            dxgi: DxgiState::default(),
            wgc: WgcState::default(),
            gdi: GdiBuffer::default(),
            last_frame: None,
            last_frame_rect: Rect::default(),
            seq: 0,
        }
    }

    fn ensure_ro_initialized(&mut self) -> bool {
        if self.ro_initialized {
            return true;
        }
        match unsafe { RoInitialize(RO_INIT_MULTITHREADED) } {
            Ok(()) => {
                // Covers both S_OK and S_FALSE; both increment the apartment refcount.
                self.ro_initialized = true;
                self.ro_thread = Some(thread::current().id());
                true
            }
            // Caller already initialized STA COM on this thread; do not call RoUninitialize.
            Err(err) => err.code() == RPC_E_CHANGED_MODE,
        }
    }

    fn uninit_ro_if_owned(&mut self) {
        if self.ro_initialized && self.ro_thread == Some(thread::current().id()) {
            unsafe { RoUninitialize() };
            self.ro_initialized = false;
            self.ro_thread = None;
        }
    }

    fn start_monitor(&mut self) {
        let game = find_fishao_window(&self.config.window_title_hint);
        let target_mon = if game.hwnd.is_some() && game.monitor.handle.is_some() {
            game.monitor
        } else {
            primary_monitor_details()
        };
        self.active_mode = CaptureMode::Monitor;
        match self.dxgi.init_for_monitor(target_mon.rect) {
            Ok(()) => {
                self.use_dxgi = true;
                self.backend_name = "windows-dxgi".to_owned();
                self.last_error = None;
            }
            Err(err) => {
                self.use_dxgi = false;
                self.backend_name = "windows-gdi-monitor".to_owned();
                self.last_error = Some(err.to_string());
            }
        }
    }

    fn start_window(&mut self) -> bool {
        self.active_mode = CaptureMode::Window;
        if !self.ensure_ro_initialized() {
            self.use_wgc = false;
            self.backend_name = "windows-gdi-window".to_owned();
            self.last_error = Some("RoInitialize failed; falling back to GDI PrintWindow".into());
            return true;
        }
        if let Err(err) = self.wgc.init_runtime() {
            self.use_wgc = false;
            self.backend_name = "windows-gdi-window".to_owned();
            self.last_error = Some(err.to_string());
            return true;
        }

        let game = find_fishao_window(&self.config.window_title_hint);
        if let Some(hwnd) = game.hwnd {
            if game.info.visible {
                if let Err(err) = self.wgc.start_session_for_hwnd(hwnd) {
                    self.wgc.reset();
                    self.use_wgc = false;
                    self.backend_name = "windows-gdi-window".to_owned();
                    self.last_error = Some(err.to_string());
                    return true;
                }
            }
        }
        self.use_wgc = true;
        self.backend_name = "windows-wgc".to_owned();
        self.last_error = None;
        true
    }

    fn stamp_metadata(
        &mut self,
        frame: &mut Frame,
        origin_rect: Rect,
        monitor: &MonitorDetails,
        hwnd: Option<HWND>,
    ) {
        self.seq += 1;
        frame.origin_x = origin_rect.x;
        frame.origin_y = origin_rect.y;
        frame.has_monitor_origin = monitor.handle.is_some();
        frame.monitor_origin_x = monitor.rect.x;
        frame.monitor_origin_y = monitor.rect.y;
        frame.monitor_name = monitor.name.clone();
        frame.dpr = query_dpi_scale(hwnd, monitor.handle);
        frame.seq = self.seq;
        frame.captured_at_sec = monotonic_seconds();
    }

    fn return_cached_frame(&mut self, expected_rect: Rect) -> Result<Frame, CaptureError> {
        let Some(ref mut cached) = self.last_frame else {
            return Err(CaptureError::NoFrameAvailable);
        };
        if cached.is_empty() || self.last_frame_rect != expected_rect {
            return Err(CaptureError::NoFrameAvailable);
        }
        self.seq += 1;
        cached.seq = self.seq;
        cached.captured_at_sec = monotonic_seconds();
        Ok(cached.clone())
    }

    fn grab_monitor(&mut self) -> Result<Frame, CaptureError> {
        let game = find_fishao_window(&self.config.window_title_hint);
        let game_ready = game.info.running && game.info.visible && game.info.focused;
        if !self.config.allow_without_game && !game_ready {
            return Err(CaptureError::GameNotRunning);
        }
        let target_mon =
            if game.hwnd.is_some() && game.info.visible && game.monitor.handle.is_some() {
                game.monitor.clone()
            } else {
                primary_monitor_details()
            };
        if target_mon.rect.is_empty() {
            return Err(CaptureError::Backend(
                "no active Windows monitor found".into(),
            ));
        }

        if self.use_dxgi && self.dxgi.requested_monitor_rect != target_mon.rect {
            self.last_frame = None;
            self.last_frame_rect = Rect::default();
            if let Err(err) = self.dxgi.init_for_monitor(target_mon.rect) {
                self.use_dxgi = false;
                self.backend_name = "windows-gdi-monitor".to_owned();
                self.last_error = Some(err.to_string());
            }
        }

        if self.use_dxgi {
            match self.grab_monitor_dxgi(&target_mon, game.hwnd) {
                Ok(frame) => return Ok(frame),
                Err(err) if self.use_dxgi => return Err(err),
                Err(_) => {
                    // Fell back to GDI during this call; complete immediately via BitBlt.
                }
            }
        }

        self.grab_monitor_gdi(&target_mon, game.hwnd)
    }

    fn grab_monitor_dxgi(
        &mut self,
        target_mon: &MonitorDetails,
        hwnd: Option<HWND>,
    ) -> Result<Frame, CaptureError> {
        let (Some(dup), Some(device), Some(context)) = (
            self.dxgi.duplication.as_ref(),
            self.dxgi.device.as_ref(),
            self.dxgi.context.as_ref(),
        ) else {
            return Err(CaptureError::NotReady);
        };

        let mut frame_info = DXGI_OUTDUPL_FRAME_INFO::default();
        let mut resource: Option<IDXGIResource> = None;
        let acquire_res = unsafe { dup.AcquireNextFrame(16, &mut frame_info, &mut resource) };

        if let Err(err) = acquire_res {
            let code = err.code();
            if code == DXGI_ERROR_WAIT_TIMEOUT {
                return self.return_cached_frame(target_mon.rect);
            }
            if code == DXGI_ERROR_ACCESS_LOST || code == DXGI_ERROR_INVALID_CALL {
                self.dxgi.reset();
                if let Err(reinit_err) = self.dxgi.init_for_monitor(target_mon.rect) {
                    self.use_dxgi = false;
                    self.backend_name = "windows-gdi-monitor".to_owned();
                    self.last_error = Some(reinit_err.to_string());
                }
                return Err(CaptureError::NoFrameAvailable);
            }
            let e = CaptureError::Backend(format!("AcquireNextFrame failed: {err}"));
            self.last_error = Some(e.to_string());
            return Err(e);
        }

        let Some(resource) = resource else {
            return Err(CaptureError::NoFrameAvailable);
        };

        if frame_info.LastPresentTime == 0
            && self.last_frame.is_some()
            && self.last_frame_rect == target_mon.rect
        {
            drop(resource);
            unsafe {
                let _ = dup.ReleaseFrame();
            }
            return self.return_cached_frame(target_mon.rect);
        }

        let copy_res = resource
            .cast::<ID3D11Texture2D>()
            .map_err(|e| CaptureError::Backend(format!("ID3D11Texture2D cast failed: {e}")))
            .and_then(|tex| copy_texture_to_staging(device, context, &tex, &mut self.dxgi.staging));

        // Release DXGI surface references and call ReleaseFrame() before CPU mapping.
        drop(resource);
        unsafe {
            let _ = dup.ReleaseFrame();
        }

        let desc = match copy_res {
            Ok(d) => d,
            Err(err) => {
                self.dxgi.reset();
                self.use_dxgi = false;
                self.backend_name = "windows-gdi-monitor".to_owned();
                self.last_error = Some(err.to_string());
                return Err(err);
            }
        };

        let staging = self
            .dxgi
            .staging
            .as_ref()
            .ok_or_else(|| CaptureError::Backend("missing DXGI staging texture".into()))?;
        let mut frame = read_staging_to_frame(context, staging, desc.Width, desc.Height)?;
        self.stamp_metadata(&mut frame, target_mon.rect, target_mon, hwnd);
        self.last_frame = Some(frame.clone());
        self.last_frame_rect = target_mon.rect;
        Ok(frame)
    }

    fn grab_monitor_gdi(
        &mut self,
        target_mon: &MonitorDetails,
        hwnd: Option<HWND>,
    ) -> Result<Frame, CaptureError> {
        self.gdi
            .ensure(target_mon.rect.width, target_mon.rect.height)?;
        unsafe {
            let screen_dc = GetDC(None);
            if screen_dc.0.is_null() {
                return Err(CaptureError::Backend("GetDC(None) failed".into()));
            }
            let ok = BitBlt(
                self.gdi.mem_dc,
                0,
                0,
                target_mon.rect.width,
                target_mon.rect.height,
                Some(screen_dc),
                target_mon.rect.x,
                target_mon.rect.y,
                SRCCOPY,
            )
            .is_ok();
            let _ = ReleaseDC(None, screen_dc);
            if !ok {
                return Err(CaptureError::Backend(
                    "GDI BitBlt monitor capture failed".into(),
                ));
            }
        }
        let mut frame = self.gdi.copy_to_frame()?;
        self.stamp_metadata(&mut frame, target_mon.rect, target_mon, hwnd);
        self.last_frame = Some(frame.clone());
        self.last_frame_rect = target_mon.rect;
        Ok(frame)
    }

    fn grab_window(&mut self) -> Result<Frame, CaptureError> {
        let game = find_fishao_window(&self.config.window_title_hint);
        let Some(hwnd) = game.hwnd.filter(|_| game.info.visible) else {
            if self.wgc.target_hwnd.is_some() {
                self.wgc.close_session();
                self.last_frame = None;
                self.last_frame_rect = Rect::default();
            }
            return Err(CaptureError::WindowNotFound(
                self.config.window_title_hint.clone(),
            ));
        };

        if self.use_wgc && self.wgc.target_hwnd != Some(hwnd) {
            self.last_frame = None;
            self.last_frame_rect = Rect::default();
            if let Err(err) = self.wgc.start_session_for_hwnd(hwnd) {
                self.wgc.reset();
                self.use_wgc = false;
                self.backend_name = "windows-gdi-window".to_owned();
                self.last_error = Some(err.to_string());
            }
        }

        if self.use_wgc {
            match self.grab_window_wgc(&game, hwnd) {
                Ok(frame) => return Ok(frame),
                Err(err) if self.use_wgc => return Err(err),
                Err(_) => {}
            }
        }

        self.grab_window_gdi(&game, hwnd)
    }

    fn grab_window_wgc(
        &mut self,
        game: &FoundGameWindow,
        hwnd: HWND,
    ) -> Result<Frame, CaptureError> {
        let (Some(pool), Some(device), Some(context), Some(winrt_device)) = (
            self.wgc.frame_pool.as_ref(),
            self.wgc.device.as_ref(),
            self.wgc.context.as_ref(),
            self.wgc.winrt_device.as_ref(),
        ) else {
            return Err(CaptureError::NotReady);
        };

        let mut cap_frame = pool.TryGetNextFrame().ok();
        if cap_frame.is_none() && self.last_frame.is_none() {
            let deadline = monotonic_seconds() + 0.016;
            while cap_frame.is_none() && monotonic_seconds() < deadline {
                thread::sleep(Duration::from_millis(2));
                cap_frame = pool.TryGetNextFrame().ok();
            }
        }

        let win_bounds = query_window_capture_bounds(hwnd);
        let Some(cap_frame) = cap_frame else {
            if let Some(ref mut cached) = self.last_frame {
                self.seq += 1;
                cached.seq = self.seq;
                cached.captured_at_sec = monotonic_seconds();
                if !win_bounds.is_empty() {
                    cached.origin_x = win_bounds.x;
                    cached.origin_y = win_bounds.y;
                }
                return Ok(cached.clone());
            }
            return Err(CaptureError::NoFrameAvailable);
        };

        let content_size = cap_frame
            .ContentSize()
            .map_err(|e| CaptureError::Backend(format!("ContentSize failed: {e}")))?;
        if content_size.Width <= 0 || content_size.Height <= 0 {
            let _ = cap_frame.Close();
            return Err(CaptureError::InvalidFrame(
                "empty WGC frame content size".into(),
            ));
        }
        let need_recreate = content_size.Width != self.wgc.pool_size.Width
            || content_size.Height != self.wgc.pool_size.Height;

        let copy_res = cap_frame
            .Surface()
            .map_err(|e| CaptureError::Backend(format!("Surface failed: {e}")))
            .and_then(|s| {
                s.cast::<IDirect3DDxgiInterfaceAccess>().map_err(|e| {
                    CaptureError::Backend(format!("IDirect3DDxgiInterfaceAccess cast failed: {e}"))
                })
            })
            .and_then(|access| unsafe {
                access.GetInterface::<ID3D11Texture2D>().map_err(|e| {
                    CaptureError::Backend(format!("GetInterface<ID3D11Texture2D> failed: {e}"))
                })
            })
            .and_then(|tex| copy_texture_to_staging(device, context, &tex, &mut self.wgc.staging));

        let _ = cap_frame.Close();

        if need_recreate
            && pool
                .Recreate(
                    winrt_device,
                    DirectXPixelFormat::B8G8R8A8UIntNormalized,
                    2,
                    content_size,
                )
                .is_ok()
        {
            self.wgc.pool_size = content_size;
        }

        let desc = match copy_res {
            Ok(d) => d,
            Err(err) => {
                self.wgc.reset();
                self.use_wgc = false;
                self.backend_name = "windows-gdi-window".to_owned();
                self.last_error = Some(err.to_string());
                return Err(err);
            }
        };

        let copy_w = desc.Width.min(content_size.Width as u32);
        let copy_h = desc.Height.min(content_size.Height as u32);
        let staging = self
            .wgc
            .staging
            .as_ref()
            .ok_or_else(|| CaptureError::Backend("missing WGC staging texture".into()))?;
        let mut frame = read_staging_to_frame(context, staging, copy_w, copy_h)?;
        let origin_rect = if !win_bounds.is_empty() {
            win_bounds
        } else {
            game.info.client_rect
        };
        self.stamp_metadata(&mut frame, origin_rect, &game.monitor, Some(hwnd));
        self.last_frame = Some(frame.clone());
        self.last_frame_rect = origin_rect;
        Ok(frame)
    }

    fn grab_window_gdi(
        &mut self,
        game: &FoundGameWindow,
        hwnd: HWND,
    ) -> Result<Frame, CaptureError> {
        let mut win_rc = RECT::default();
        unsafe {
            GetWindowRect(hwnd, &mut win_rc)
                .map_err(|e| CaptureError::Backend(format!("GetWindowRect failed: {e}")))?;
        }
        let rect = rect_from_win32(win_rc);
        if rect.is_empty() {
            return Err(CaptureError::InvalidFrame("window rect is empty".into()));
        }
        self.gdi.ensure(rect.width, rect.height)?;

        let captured = unsafe {
            let pw_ok = PrintWindow(hwnd, self.gdi.mem_dc, PW_RENDERFULLCONTENT_FLAG).as_bool();
            if pw_ok {
                true
            } else {
                let screen_dc = GetDC(None);
                if screen_dc.0.is_null() {
                    false
                } else {
                    let blt_ok = BitBlt(
                        self.gdi.mem_dc,
                        0,
                        0,
                        rect.width,
                        rect.height,
                        Some(screen_dc),
                        rect.x,
                        rect.y,
                        SRCCOPY,
                    )
                    .is_ok();
                    let _ = ReleaseDC(None, screen_dc);
                    blt_ok
                }
            }
        };
        if !captured {
            return Err(CaptureError::Backend(
                "GDI PrintWindow/BitBlt window capture failed".into(),
            ));
        }

        let mut frame = self.gdi.copy_to_frame()?;
        self.stamp_metadata(&mut frame, rect, &game.monitor, Some(hwnd));
        self.last_frame = Some(frame.clone());
        self.last_frame_rect = rect;
        Ok(frame)
    }
}

impl CaptureBackend for WindowsCaptureBackend {
    fn backend_name(&self) -> String {
        self.backend_name.clone()
    }

    fn requested_mode(&self) -> CaptureMode {
        self.config.mode
    }

    fn active_mode(&self) -> CaptureMode {
        self.active_mode
    }

    fn is_push_streaming(&self) -> bool {
        false
    }

    fn mode_warning(&self) -> Option<String> {
        if self.active_mode == CaptureMode::Window {
            Some(window_mode_warning_text())
        } else {
            None
        }
    }

    fn start(
        &mut self,
        on_ready: Option<ReadyCallback>,
        _on_frame: Option<FrameCallback>,
        _on_error: Option<ErrorCallback>,
    ) -> Result<(), CaptureError> {
        self.stop();
        self.last_error = None;

        match self.config.mode {
            CaptureMode::Monitor => self.start_monitor(),
            CaptureMode::Window => {
                self.start_window();
            }
            CaptureMode::Auto => {
                let game = find_fishao_window(&self.config.window_title_hint);
                if game.hwnd.is_some() && game.info.visible {
                    self.start_window();
                } else {
                    self.start_monitor();
                }
            }
        }
        self.ready = true;
        if let Some(cb) = on_ready {
            cb();
        }
        Ok(())
    }

    fn stop(&mut self) {
        self.ready = false;
        self.wgc.reset();
        self.dxgi.reset();
        self.gdi.reset();
        self.last_frame = None;
        self.last_frame_rect = Rect::default();
        self.use_dxgi = false;
        self.use_wgc = false;
        self.uninit_ro_if_owned();
    }

    fn is_ready(&self) -> bool {
        self.ready
    }

    fn poll_game_state(&mut self) -> GameWindowInfo {
        find_fishao_window(&self.config.window_title_hint).info
    }

    fn grab_frame(&mut self) -> Result<Frame, CaptureError> {
        if !self.ready {
            return Err(CaptureError::NotReady);
        }
        match self.active_mode {
            CaptureMode::Monitor => self.grab_monitor(),
            CaptureMode::Window | CaptureMode::Auto => self.grab_window(),
        }
    }

    fn last_error(&self) -> Option<String> {
        self.last_error.clone()
    }
}

impl Drop for WindowsCaptureBackend {
    fn drop(&mut self) {
        self.stop();
    }
}

/// Create the native Windows capture backend.
pub fn create_windows_capture_backend(config: CaptureConfig) -> Box<dyn CaptureBackend> {
    Box::new(WindowsCaptureBackend::new(config))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn matching_game_title_filters_non_game_windows() {
        assert!(is_matching_game_title("FISHAO - Reborn", "FISHAO"));
        assert!(is_matching_game_title("fishao - reborn", "CustomHint"));
        assert!(is_matching_game_title("FISHAO", "FISHAO"));
        assert!(is_matching_game_title("My fishao window", "FISHAO"));
        assert!(is_matching_game_title("Custom Game Window", "custom game"));

        assert!(!is_matching_game_title("", "FISHAO"));
        assert!(!is_matching_game_title("FISHAO", ""));
        assert!(!is_matching_game_title("Notepad", "FISHAO"));
        assert!(!is_matching_game_title("FISHAO Market", "FISHAO"));
        assert!(!is_matching_game_title(
            "FISHAO Wiki - Google Chrome",
            "FISHAO"
        ));
        assert!(!is_matching_game_title(
            "FISHAO - Mozilla Firefox",
            "FISHAO"
        ));
        assert!(!is_matching_game_title("FISHAO - Microsoft Edge", "FISHAO"));
        assert!(!is_matching_game_title("FISHAO - Brave", "FISHAO"));
        assert!(!is_matching_game_title("FISHAO - Opera", "FISHAO"));
        assert!(!is_matching_game_title("Discord - FISHAO", "FISHAO"));
        assert!(!is_matching_game_title("FISHAO - File Explorer", "FISHAO"));
        assert!(!is_matching_game_title(
            "Visual Studio Code - fishao",
            "FISHAO"
        ));
        assert!(!is_matching_game_title("T3 Code - fishao", "FISHAO"));
    }

    #[test]
    fn warning_mentions_yellow_border() {
        let warn = window_mode_warning_text();
        assert!(warn.contains("yellow"));
        assert!(warn.contains("border"));
        assert!(warn.contains("IsBorderRequired"));
    }

    #[test]
    fn windows_backend_construction_and_safe_stop() {
        let mut mon = create_windows_capture_backend(CaptureConfig {
            mode: CaptureMode::Monitor,
            ..CaptureConfig::default()
        });
        assert_eq!(mon.active_mode(), CaptureMode::Monitor);
        assert!(mon.mode_warning().is_none());
        assert!(!mon.is_push_streaming());
        assert!(!mon.is_ready());
        mon.stop();

        let mut win = create_windows_capture_backend(CaptureConfig {
            mode: CaptureMode::Window,
            ..CaptureConfig::default()
        });
        assert_eq!(win.active_mode(), CaptureMode::Window);
        assert!(win.mode_warning().is_some());
        assert!(!win.is_ready());
        win.stop();
    }
}
