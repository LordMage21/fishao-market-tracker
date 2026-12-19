//! Linux screen capture backends:
//! - Wayland: XDG Desktop Portal `ScreenCast` (`ashpd`) + native PipeWire (`pipewire-rs`)
//! - X11: pure-Rust `x11rb` + MIT-SHM + RandR + EWMH window lookup

use std::collections::HashSet;
use std::env;
use std::fs;
use std::os::fd::OwnedFd;
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::{Arc, Mutex, Once};
use std::thread::{self, JoinHandle};

use ashpd::desktop::screencast::{
    CursorMode, OpenPipeWireRemoteOptions, Screencast, SelectSourcesOptions, SourceType,
    StartCastOptions,
};
use ashpd::desktop::PersistMode;
use pipewire as pw;
use pw::properties::properties;
use pw::spa;
use spa::param::format::{MediaSubtype, MediaType};
use spa::param::format_utils;
use spa::param::video::{VideoFormat, VideoInfoRaw};
use spa::param::ParamType;
use spa::pod::serialize::PodSerializer;
use spa::pod::{ChoiceValue, Object, Pod, Property, PropertyFlags, Value};
use spa::utils::{Choice, ChoiceEnum, ChoiceFlags, Fraction, Id, Rectangle, SpaTypes};
use x11rb::connection::Connection;
use x11rb::protocol::randr;
use x11rb::protocol::shm;
use x11rb::protocol::xproto::{
    Atom, AtomEnum, ConnectionExt, ImageFormat, MapState, Screen, Window,
};
use x11rb::rust_connection::RustConnection;

use super::types::{
    monotonic_seconds, resolve_effective_mode, CaptureConfig, CaptureError, CaptureMode, Frame,
    FrameView, GameWindowInfo, PixelFormat, Rect,
};
use super::{CaptureBackend, ErrorCallback, FrameCallback, ReadyCallback};

// ---------------------------------------------------------------------------
// Public testable Linux helpers
// ---------------------------------------------------------------------------

/// Determine whether the session should use Wayland capture.
///
/// When `backend_override` is `"wayland"` or `"x11"` (case-insensitive), it
/// takes precedence. Otherwise returns `true` when `wayland_display` is
/// non-empty and `xdg_session_type` is not `"x11"`.
pub fn is_wayland_session_from_env(
    wayland_display: &str,
    xdg_session_type: &str,
    backend_override: &str,
) -> bool {
    if !backend_override.is_empty() {
        if backend_override.eq_ignore_ascii_case("wayland") {
            return true;
        }
        if backend_override.eq_ignore_ascii_case("x11") {
            return false;
        }
    }
    !wayland_display.is_empty() && !xdg_session_type.eq_ignore_ascii_case("x11")
}

/// Read `WAYLAND_DISPLAY`, `XDG_SESSION_TYPE`, and `FISHAO_HUD_LINUX_BACKEND` from env.
pub fn is_wayland_session() -> bool {
    let wayland_display = env::var("WAYLAND_DISPLAY").unwrap_or_default();
    let xdg_session_type = env::var("XDG_SESSION_TYPE").unwrap_or_default();
    let backend_override = env::var("FISHAO_HUD_LINUX_BACKEND").unwrap_or_default();
    is_wayland_session_from_env(&wayland_display, &xdg_session_type, &backend_override)
}

/// Cheap Phase 0 check: scan `<proc_root>/<pid>/cmdline` for a case-insensitive
/// match of `process_name_hint`. Never panics on missing/unreadable entries.
pub fn is_fishao_running(proc_root: &Path, process_name_hint: &str) -> bool {
    if process_name_hint.is_empty() {
        return false;
    }
    let needle = process_name_hint.to_ascii_lowercase();
    let Ok(entries) = fs::read_dir(proc_root) else {
        return false;
    };
    for entry in entries.flatten() {
        let name = entry.file_name();
        let Some(name_str) = name.to_str() else {
            continue;
        };
        if name_str.is_empty() || !name_str.bytes().all(|b| b.is_ascii_digit()) {
            continue;
        }
        let Ok(raw) = fs::read(entry.path().join("cmdline")) else {
            continue;
        };
        if raw.is_empty() {
            continue;
        }
        let haystack = String::from_utf8_lossy(&raw).to_ascii_lowercase();
        if haystack.contains(&needle) {
            return true;
        }
    }
    false
}

/// Return the persisted Wayland ScreenCast restore-token file path for `mode`.
pub fn screencast_token_path(data_dir: Option<&Path>, mode: CaptureMode) -> Option<PathBuf> {
    let dir = data_dir?;
    if dir.as_os_str().is_empty() {
        return None;
    }
    let filename = match mode {
        CaptureMode::Window | CaptureMode::Auto => "screencast_token_window",
        CaptureMode::Monitor => "screencast_token",
    };
    Some(dir.join(filename))
}

/// Load a persisted Wayland ScreenCast restore token.
pub fn load_screencast_token(data_dir: Option<&Path>, mode: CaptureMode) -> Option<String> {
    let path = screencast_token_path(data_dir, mode)?;
    let raw = fs::read_to_string(path).ok()?;
    let trimmed = raw.trim();
    if trimmed.is_empty() {
        None
    } else {
        Some(trimmed.to_owned())
    }
}

/// Save a non-empty restore token for `mode`, creating parent directories as needed.
pub fn save_screencast_token(
    data_dir: Option<&Path>,
    mode: CaptureMode,
    token: &str,
) -> Result<(), CaptureError> {
    let Some(path) = screencast_token_path(data_dir, mode) else {
        return Ok(());
    };
    let trimmed = token.trim();
    if trimmed.is_empty() {
        return Err(CaptureError::InvalidFrame("restore token is empty".into()));
    }
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    fs::write(path, trimmed)?;
    Ok(())
}

/// Remove persisted Wayland ScreenCast restore-token files for both window and monitor modes.
pub fn clear_screencast_tokens(data_dir: Option<&Path>) -> bool {
    let mut removed_any = false;
    for mode in [CaptureMode::Window, CaptureMode::Monitor] {
        if let Some(path) = screencast_token_path(data_dir, mode) {
            if path.exists() && fs::remove_file(path).is_ok() {
                removed_any = true;
            }
        }
    }
    removed_any
}

/// Map a PipeWire/SPA [`VideoFormat`] value to our normalized [`PixelFormat`].
pub fn spa_video_format_to_pixel_format(format: VideoFormat) -> Option<PixelFormat> {
    match format {
        VideoFormat::BGRx => Some(PixelFormat::Bgrx8),
        VideoFormat::BGRA => Some(PixelFormat::Bgra8),
        VideoFormat::RGBx | VideoFormat::RGBA => Some(PixelFormat::Rgba8),
        VideoFormat::RGB => Some(PixelFormat::Rgb8),
        _ => None,
    }
}

/// Resolve the XDG portal `SourceType` for a requested [`CaptureMode`].
///
/// `Auto` and `Window` both request `SourceType::WINDOW` (preferred for FISHAO,
/// no yellow border, compositor omits overlay). Explicit `Monitor` requests
/// `SourceType::MONITOR`.
pub fn wayland_portal_source_type(mode: CaptureMode) -> SourceType {
    match mode {
        CaptureMode::Monitor => SourceType::MONITOR,
        CaptureMode::Auto | CaptureMode::Window => SourceType::WINDOW,
    }
}

/// Excluded title substrings kept in sync across platforms.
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

/// Return `true` if an X11 window title or `WM_CLASS` matches the FISHAO game window.
pub fn is_matching_x11_window(title: &str, wm_class: &str, hint: &str) -> bool {
    let title_lower = title.to_ascii_lowercase();
    let class_lower = wm_class.to_ascii_lowercase();
    if title_lower == "fishao - reborn" {
        return true;
    }
    let hint_lower = hint.trim().to_ascii_lowercase();
    if !hint_lower.is_empty() && title_lower.contains(&hint_lower) {
        if EXCLUDED_TITLE_SUBSTRINGS
            .iter()
            .any(|ex| title_lower.contains(ex))
        {
            return false;
        }
        return true;
    }
    class_lower.contains("fishaogame") || class_lower.contains("fishao")
}

// ---------------------------------------------------------------------------
// Wayland ScreenCast Portal + PipeWire backend
// ---------------------------------------------------------------------------

enum PwControl {
    Stop,
}

fn ensure_pipewire_init() {
    static INIT: Once = Once::new();
    INIT.call_once(pw::init);
}

struct MmapRegion {
    ptr: *mut libc::c_void,
    len: usize,
    delta: usize,
    avail: usize,
}

impl MmapRegion {
    unsafe fn map_readonly(fd: libc::c_int, map_offset: u32, maxsize: u32) -> Option<Self> {
        let page_size_raw = libc::sysconf(libc::_SC_PAGESIZE);
        let page_size = if page_size_raw > 0 {
            page_size_raw as usize
        } else {
            4096
        };
        let raw_off = map_offset as usize;
        let aligned_off = raw_off & !(page_size - 1);
        let delta = raw_off - aligned_off;
        let map_len = (maxsize as usize).checked_add(delta)?;
        let ptr = libc::mmap(
            std::ptr::null_mut(),
            map_len,
            libc::PROT_READ,
            libc::MAP_SHARED,
            fd,
            aligned_off as libc::off_t,
        );
        if ptr == libc::MAP_FAILED || ptr.is_null() {
            return None;
        }
        Some(Self {
            ptr,
            len: map_len,
            delta,
            avail: maxsize as usize,
        })
    }

    fn as_slice(&self) -> &[u8] {
        unsafe {
            let start = (self.ptr as *const u8).add(self.delta);
            std::slice::from_raw_parts(start, self.avail)
        }
    }
}

impl Drop for MmapRegion {
    fn drop(&mut self) {
        if !self.ptr.is_null() && self.ptr != libc::MAP_FAILED && self.len > 0 {
            unsafe {
                libc::munmap(self.ptr, self.len);
            }
        }
    }
}

fn build_video_format_pod(max_fps: u32) -> Result<Vec<u8>, CaptureError> {
    let fps = if max_fps > 0 { max_fps } else { 60 };
    let obj = Object {
        type_: SpaTypes::ObjectParamFormat.as_raw(),
        id: ParamType::EnumFormat.as_raw(),
        properties: vec![
            Property {
                key: spa::param::format::FormatProperties::MediaType.as_raw(),
                flags: PropertyFlags::empty(),
                value: Value::Id(Id(MediaType::Video.as_raw())),
            },
            Property {
                key: spa::param::format::FormatProperties::MediaSubtype.as_raw(),
                flags: PropertyFlags::empty(),
                value: Value::Id(Id(MediaSubtype::Raw.as_raw())),
            },
            Property {
                key: spa::param::format::FormatProperties::VideoFormat.as_raw(),
                flags: PropertyFlags::empty(),
                value: Value::Choice(ChoiceValue::Id(Choice(
                    ChoiceFlags::empty(),
                    ChoiceEnum::Enum {
                        default: Id(VideoFormat::BGRx.as_raw()),
                        alternatives: vec![
                            Id(VideoFormat::BGRx.as_raw()),
                            Id(VideoFormat::BGRA.as_raw()),
                            Id(VideoFormat::RGBx.as_raw()),
                            Id(VideoFormat::RGBA.as_raw()),
                            Id(VideoFormat::RGB.as_raw()),
                        ],
                    },
                ))),
            },
            Property {
                key: spa::param::format::FormatProperties::VideoSize.as_raw(),
                flags: PropertyFlags::empty(),
                value: Value::Choice(ChoiceValue::Rectangle(Choice(
                    ChoiceFlags::empty(),
                    ChoiceEnum::Range {
                        default: Rectangle {
                            width: 1920,
                            height: 1080,
                        },
                        min: Rectangle {
                            width: 1,
                            height: 1,
                        },
                        max: Rectangle {
                            width: 16384,
                            height: 16384,
                        },
                    },
                ))),
            },
            Property {
                key: spa::param::format::FormatProperties::VideoFramerate.as_raw(),
                flags: PropertyFlags::empty(),
                value: Value::Choice(ChoiceValue::Fraction(Choice(
                    ChoiceFlags::empty(),
                    ChoiceEnum::Range {
                        default: Fraction { num: fps, denom: 1 },
                        min: Fraction { num: 0, denom: 1 },
                        max: Fraction { num: fps, denom: 1 },
                    },
                ))),
            },
        ],
    };

    let (cursor, _) =
        PodSerializer::serialize(std::io::Cursor::new(Vec::new()), &Value::Object(obj)).map_err(
            |e| CaptureError::Portal(format!("failed to serialize PipeWire format pod: {e}")),
        )?;
    Ok(cursor.into_inner())
}

struct WaylandSharedState {
    latest_frame: Mutex<Option<Frame>>,
    last_error: Mutex<Option<String>>,
    origin: Mutex<Option<(i32, i32)>>,
    ready: AtomicBool,
    stopping: AtomicBool,
    seq: AtomicU64,
}

impl WaylandSharedState {
    fn new() -> Self {
        Self {
            latest_frame: Mutex::new(None),
            last_error: Mutex::new(None),
            origin: Mutex::new(None),
            ready: AtomicBool::new(false),
            stopping: AtomicBool::new(false),
            seq: AtomicU64::new(0),
        }
    }

    fn set_error(&self, err: &CaptureError) {
        if let Ok(mut guard) = self.last_error.lock() {
            *guard = Some(err.to_string());
        }
    }
}

struct WaylandStreamState {
    video_info: VideoInfoRaw,
    pixel_format: Option<PixelFormat>,
    last_emit_sec: f64,
    max_fps: u32,
    shared: Arc<WaylandSharedState>,
    on_frame: Option<Arc<FrameCallback>>,
    on_error: Option<Arc<ErrorCallback>>,
    mainloop: pw::main_loop::MainLoopWeak,
}

pub struct WaylandPipeWireBackend {
    config: CaptureConfig,
    effective_mode: CaptureMode,
    shared: Arc<WaylandSharedState>,
    pw_sender: Option<pw::channel::Sender<PwControl>>,
    worker: Option<JoinHandle<()>>,
}

struct PortalSession {
    pw_fd: OwnedFd,
    node_id: u32,
    position: Option<(i32, i32)>,
    runtime: tokio::runtime::Runtime,
    session: ashpd::desktop::Session<Screencast>,
}

struct PwLoopArgs {
    pw_fd: OwnedFd,
    node_id: u32,
    max_fps: u32,
    shared: Arc<WaylandSharedState>,
    receiver: pw::channel::Receiver<PwControl>,
    on_ready: Option<ReadyCallback>,
    on_frame: Option<Arc<FrameCallback>>,
    on_error: Option<Arc<ErrorCallback>>,
}

impl WaylandPipeWireBackend {
    pub fn new(config: CaptureConfig) -> Self {
        // Auto prefers Window on Wayland (no border, clean compositor output).
        let effective_mode = match config.mode {
            CaptureMode::Monitor => CaptureMode::Monitor,
            CaptureMode::Auto | CaptureMode::Window => CaptureMode::Window,
        };
        Self {
            config,
            effective_mode,
            shared: Arc::new(WaylandSharedState::new()),
            pw_sender: None,
            worker: None,
        }
    }

    fn negotiate_portal(
        mode: CaptureMode,
        data_dir: Option<&Path>,
        stopping: &AtomicBool,
    ) -> Result<PortalSession, CaptureError> {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .map_err(|e| CaptureError::Portal(format!("failed to create async runtime: {e}")))?;

        let (pw_fd, node_id, pos, session) = rt.block_on(async {
            if stopping.load(Ordering::Acquire) {
                return Err(CaptureError::Cancelled("stopped before portal init".into()));
            }

            let proxy = Screencast::new()
                .await
                .map_err(|e| CaptureError::Portal(format!("ScreenCast proxy unavailable: {e}")))?;
            let session = proxy
                .create_session(Default::default())
                .await
                .map_err(|e| CaptureError::Portal(format!("CreateSession failed: {e}")))?;

            let source_type = wayland_portal_source_type(mode);
            let saved_token = load_screencast_token(data_dir, mode);

            let mut select_opts = SelectSourcesOptions::default()
                .set_sources(source_type)
                .set_multiple(false)
                .set_cursor_mode(CursorMode::HIDDEN)
                .set_persist_mode(PersistMode::ExplicitlyRevoked);
            if let Some(ref tok) = saved_token {
                select_opts = select_opts.set_restore_token(tok.as_str());
            }

            proxy
                .select_sources(&session, select_opts)
                .await
                .map_err(|e| CaptureError::Portal(format!("SelectSources call failed: {e}")))?
                .response()
                .map_err(|e| CaptureError::Cancelled(format!("SelectSources rejected: {e}")))?;

            if stopping.load(Ordering::Acquire) {
                let _ = session.close().await;
                return Err(CaptureError::Cancelled(
                    "stopped during SelectSources".into(),
                ));
            }

            let response = match proxy
                .start(&session, None, StartCastOptions::default())
                .await
            {
                Ok(req) => match req.response() {
                    Ok(r) => r,
                    Err(e) => {
                        if saved_token.is_some() {
                            if let Some(path) = screencast_token_path(data_dir, mode) {
                                let _ = fs::remove_file(path);
                            }
                        }
                        let _ = session.close().await;
                        return Err(CaptureError::Cancelled(format!(
                            "ScreenCast selection cancelled: {e}"
                        )));
                    }
                },
                Err(e) => {
                    let _ = session.close().await;
                    return Err(CaptureError::Portal(format!("Start call failed: {e}")));
                }
            };

            if let Some(new_token) = response.restore_token() {
                let _ = save_screencast_token(data_dir, mode, new_token);
            }

            let stream = response.streams().first().ok_or_else(|| {
                CaptureError::Portal("no PipeWire stream returned by ScreenCast portal".into())
            })?;
            let node_id = stream.pipe_wire_node_id();
            let pos = stream.position();

            let pw_fd = proxy
                .open_pipe_wire_remote(&session, OpenPipeWireRemoteOptions::default())
                .await
                .map_err(|e| CaptureError::Portal(format!("OpenPipeWireRemote failed: {e}")))?;

            Ok((pw_fd, node_id, pos, session))
        })?;
        Ok(PortalSession {
            pw_fd,
            node_id,
            position: pos,
            runtime: rt,
            session,
        })
    }

    fn run_pipewire_loop(args: PwLoopArgs) -> Result<(), CaptureError> {
        let PwLoopArgs {
            pw_fd,
            node_id,
            max_fps,
            shared,
            receiver,
            on_ready,
            on_frame,
            on_error,
        } = args;
        ensure_pipewire_init();

        let mainloop = pw::main_loop::MainLoopRc::new(None)
            .map_err(|e| CaptureError::Backend(format!("PipeWire main loop failed: {e}")))?;
        let context = pw::context::ContextRc::new(&mainloop, None)
            .map_err(|e| CaptureError::Backend(format!("PipeWire context failed: {e}")))?;
        let core = context
            .connect_fd_rc(pw_fd, None)
            .map_err(|e| CaptureError::Backend(format!("PipeWire connect_fd failed: {e}")))?;

        let mainloop_weak = mainloop.downgrade();
        let _receiver = receiver.attach(mainloop.loop_(), move |msg| match msg {
            PwControl::Stop => {
                if let Some(ml) = mainloop_weak.upgrade() {
                    ml.quit();
                }
            }
        });

        let props = properties! {
            *pw::keys::MEDIA_TYPE => "Video",
            *pw::keys::MEDIA_CATEGORY => "Capture",
            *pw::keys::MEDIA_ROLE => "Screen",
        };
        let stream = pw::stream::StreamRc::new(core.clone(), "fishao-hud-rs", props)
            .map_err(|e| CaptureError::Backend(format!("PipeWire stream creation failed: {e}")))?;

        let state = WaylandStreamState {
            video_info: Default::default(),
            pixel_format: None,
            last_emit_sec: 0.0,
            max_fps,
            shared: Arc::clone(&shared),
            on_frame,
            on_error: on_error.clone(),
            mainloop: mainloop.downgrade(),
        };

        let _core_listener = {
            let shared_err = Arc::clone(&shared);
            let on_err = on_error.clone();
            let ml_weak = mainloop.downgrade();
            core.add_listener_local()
                .error(move |id, seq, res, message| {
                    if shared_err.stopping.load(Ordering::Acquire) {
                        return;
                    }
                    if id == pw::core::PW_ID_CORE {
                        shared_err.ready.store(false, Ordering::Release);
                        let err = CaptureError::Backend(format!(
                            "PipeWire core error (seq={seq}, res={res}): {message}"
                        ));
                        shared_err.set_error(&err);
                        if let Some(cb) = on_err.as_ref() {
                            cb(err);
                        }
                        if let Some(ml) = ml_weak.upgrade() {
                            ml.quit();
                        }
                    }
                })
                .register()
        };

        let _stream_listener = stream
            .add_local_listener_with_user_data(state)
            .state_changed(|_, user_data, _old, new_state| {
                if user_data.shared.stopping.load(Ordering::Acquire) {
                    return;
                }
                if let pw::stream::StreamState::Error(msg) = new_state {
                    user_data.shared.ready.store(false, Ordering::Release);
                    let err = CaptureError::Backend(format!("PipeWire stream error: {msg}"));
                    user_data.shared.set_error(&err);
                    if let Some(cb) = user_data.on_error.as_ref() {
                        cb(err);
                    }
                    if let Some(ml) = user_data.mainloop.upgrade() {
                        ml.quit();
                    }
                }
            })
            .param_changed(|_, user_data, id, param| {
                let Some(param) = param else {
                    return;
                };
                if id != ParamType::Format.as_raw() {
                    return;
                }
                let Ok((media_type, media_subtype)) = format_utils::parse_format(param) else {
                    return;
                };
                if media_type != MediaType::Video || media_subtype != MediaSubtype::Raw {
                    return;
                }
                if user_data.video_info.parse(param).is_err() {
                    return;
                }
                let size = user_data.video_info.size();
                match spa_video_format_to_pixel_format(user_data.video_info.format()) {
                    Some(fmt) if size.width > 0 && size.height > 0 => {
                        user_data.pixel_format = Some(fmt);
                    }
                    _ => {
                        let err = CaptureError::InvalidFrame(
                            "negotiated PipeWire video format is unsupported".into(),
                        );
                        user_data.shared.set_error(&err);
                        if let Some(cb) = user_data.on_error.as_ref() {
                            cb(err);
                        }
                    }
                }
            })
            .process(|stream, user_data| {
                if user_data.shared.stopping.load(Ordering::Acquire) {
                    return;
                }
                // Drain queued buffers so we always process the freshest compositor frame.
                let mut latest = None;
                while let Some(buf) = stream.dequeue_buffer() {
                    latest = Some(buf);
                }
                let Some(mut buffer) = latest else {
                    return;
                };
                let Some(fmt) = user_data.pixel_format else {
                    return;
                };
                let size = user_data.video_info.size();
                if size.width == 0 || size.height == 0 {
                    return;
                }

                let now = monotonic_seconds();
                if user_data.max_fps > 0 && user_data.last_emit_sec > 0.0 {
                    let min_interval = (1.0 / user_data.max_fps as f64) * 0.9;
                    if (now - user_data.last_emit_sec) < min_interval {
                        return;
                    }
                }

                let datas = buffer.datas_mut();
                if datas.is_empty() {
                    return;
                }
                let data = &mut datas[0];
                let chunk = data.chunk();
                let bpp = fmt.bytes_per_pixel();
                let stride = if chunk.stride() > 0 {
                    chunk.stride() as usize
                } else {
                    size.width as usize * bpp
                };
                let offset = chunk.offset() as usize;
                let chunk_size = chunk.size() as usize;

                let raw_fd = data.as_raw().fd;
                let map_offset = data.as_raw().mapoffset;
                let maxsize = data.as_raw().maxsize;
                let data_type = data.type_();

                let mmap_guard;
                let bytes: &[u8] = if let Some(slice) = data.data() {
                    slice
                } else if data_type == spa::buffer::DataType::MemFd && raw_fd >= 0 && maxsize > 0 {
                    mmap_guard = unsafe {
                        MmapRegion::map_readonly(raw_fd as libc::c_int, map_offset, maxsize)
                    };
                    let Some(ref region) = mmap_guard else {
                        return;
                    };
                    region.as_slice()
                } else {
                    return;
                };

                if offset > bytes.len() {
                    return;
                }
                let avail = bytes.len() - offset;
                let usable = if chunk_size > 0 {
                    chunk_size.min(avail)
                } else {
                    avail
                };
                let slice = &bytes[offset..offset + usable];

                let (has_origin, origin_x, origin_y) =
                    match user_data.shared.origin.lock().ok().and_then(|g| *g) {
                        Some((ox, oy)) => (true, ox, oy),
                        None => (false, 0, 0),
                    };

                let seq = user_data.shared.seq.fetch_add(1, Ordering::Relaxed) + 1;
                let view = FrameView {
                    data: slice,
                    width: size.width,
                    height: size.height,
                    stride,
                    format: fmt,
                    origin_x,
                    origin_y,
                    has_monitor_origin: has_origin,
                    monitor_origin_x: origin_x,
                    monitor_origin_y: origin_y,
                    monitor_name: "",
                    dpr: 1.0,
                    seq,
                    captured_at_sec: now,
                };
                if view.is_empty() {
                    return;
                }

                user_data.last_emit_sec = now;
                if let Ok(mut guard) = user_data.shared.latest_frame.lock() {
                    *guard = Some(Frame::from_view(&view));
                }
                if let Some(cb) = user_data.on_frame.as_ref() {
                    cb(&view);
                }
            })
            .register()
            .map_err(|e| CaptureError::Backend(format!("PipeWire listener failed: {e}")))?;

        let pod_bytes = build_video_format_pod(max_fps)?;
        let pod = Pod::from_bytes(&pod_bytes)
            .ok_or_else(|| CaptureError::Backend("serialized PipeWire pod is invalid".into()))?;
        let mut params = [pod];

        stream
            .connect(
                spa::utils::Direction::Input,
                Some(node_id),
                pw::stream::StreamFlags::AUTOCONNECT | pw::stream::StreamFlags::MAP_BUFFERS,
                &mut params,
            )
            .map_err(|e| CaptureError::Backend(format!("PipeWire stream connect failed: {e}")))?;

        if !shared.stopping.load(Ordering::Acquire) {
            shared.ready.store(true, Ordering::Release);
            if let Some(cb) = on_ready {
                cb();
            }
            mainloop.run();
        }
        shared.ready.store(false, Ordering::Release);
        Ok(())
    }
}

impl CaptureBackend for WaylandPipeWireBackend {
    fn backend_name(&self) -> String {
        "linux-wayland-pipewire".to_owned()
    }

    fn requested_mode(&self) -> CaptureMode {
        self.config.mode
    }

    fn active_mode(&self) -> CaptureMode {
        self.effective_mode
    }

    fn is_push_streaming(&self) -> bool {
        true
    }

    fn has_saved_selection_support(&self) -> bool {
        true
    }

    fn clear_saved_selection(&mut self) -> bool {
        clear_screencast_tokens(self.config.data_dir.as_deref())
    }

    fn is_ready(&self) -> bool {
        self.shared.ready.load(Ordering::Acquire)
    }

    fn last_error(&self) -> Option<String> {
        self.shared.last_error.lock().ok().and_then(|g| g.clone())
    }

    fn poll_game_state(&mut self) -> GameWindowInfo {
        let running = is_fishao_running(Path::new("/proc"), &self.config.process_name_hint);
        if !running {
            return GameWindowInfo::default();
        }
        let origin = self.shared.origin.lock().ok().and_then(|g| *g);
        GameWindowInfo {
            running: true,
            // Wayland provides no portable active-window / geometry query.
            visible: true,
            focused: true,
            client_rect: Rect::default(),
            has_monitor_origin: origin.is_some(),
            monitor_origin_x: origin.map_or(0, |o| o.0),
            monitor_origin_y: origin.map_or(0, |o| o.1),
            monitor_name: String::new(),
            window_title: String::new(),
        }
    }

    fn start(
        &mut self,
        on_ready: Option<ReadyCallback>,
        on_frame: Option<FrameCallback>,
        on_error: Option<ErrorCallback>,
    ) -> Result<(), CaptureError> {
        self.stop();

        self.shared.stopping.store(false, Ordering::Release);
        self.shared.ready.store(false, Ordering::Release);
        self.shared.seq.store(0, Ordering::Release);
        if let Ok(mut g) = self.shared.last_error.lock() {
            *g = None;
        }
        if let Ok(mut g) = self.shared.latest_frame.lock() {
            *g = None;
        }
        if let Ok(mut g) = self.shared.origin.lock() {
            *g = None;
        }

        let (sender, receiver) = pw::channel::channel::<PwControl>();
        self.pw_sender = Some(sender);

        let shared = Arc::clone(&self.shared);
        let mode = self.effective_mode;
        let data_dir = self.config.data_dir.clone();
        let max_fps = self.config.max_fps;
        let on_frame_arc = on_frame.map(Arc::new);
        let on_error_arc = on_error.map(Arc::new);

        let handle = thread::Builder::new()
            .name("fishao-wayland-pw".to_owned())
            .spawn(move || {
                let portal =
                    match Self::negotiate_portal(mode, data_dir.as_deref(), &shared.stopping) {
                        Ok(res) => res,
                        Err(err) => {
                            shared.set_error(&err);
                            if !shared.stopping.load(Ordering::Acquire) {
                                if let Some(cb) = on_error_arc.as_ref() {
                                    cb(err);
                                }
                            }
                            return;
                        }
                    };

                if let Ok(mut g) = shared.origin.lock() {
                    *g = portal.position;
                }

                if shared.stopping.load(Ordering::Acquire) {
                    let _ = portal.runtime.block_on(portal.session.close());
                    return;
                }

                if let Err(err) = Self::run_pipewire_loop(PwLoopArgs {
                    pw_fd: portal.pw_fd,
                    node_id: portal.node_id,
                    max_fps,
                    shared: Arc::clone(&shared),
                    receiver,
                    on_ready,
                    on_frame: on_frame_arc,
                    on_error: on_error_arc.clone(),
                }) {
                    shared.set_error(&err);
                    if !shared.stopping.load(Ordering::Acquire) {
                        if let Some(cb) = on_error_arc.as_ref() {
                            cb(err);
                        }
                    }
                }
                let _ = portal.runtime.block_on(portal.session.close());
            })
            .map_err(|e| CaptureError::Backend(format!("failed to spawn Wayland thread: {e}")))?;

        self.worker = Some(handle);
        Ok(())
    }

    fn stop(&mut self) {
        self.shared.stopping.store(true, Ordering::Release);
        self.shared.ready.store(false, Ordering::Release);
        if let Some(sender) = self.pw_sender.take() {
            let _ = sender.send(PwControl::Stop);
        }
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
        if let Ok(mut g) = self.shared.latest_frame.lock() {
            *g = None;
        }
        self.shared.seq.store(0, Ordering::Release);
    }

    fn grab_frame(&mut self) -> Result<Frame, CaptureError> {
        if !self.is_ready() {
            return Err(CaptureError::NotReady);
        }
        self.shared
            .latest_frame
            .lock()
            .ok()
            .and_then(|g| g.clone())
            .ok_or(CaptureError::NoFrameAvailable)
    }
}

impl Drop for WaylandPipeWireBackend {
    fn drop(&mut self) {
        self.stop();
    }
}

// ---------------------------------------------------------------------------
// X11 pure-Rust x11rb + MIT-SHM + RandR backend
// ---------------------------------------------------------------------------

#[derive(Debug, Clone)]
struct X11MonitorInfo {
    rect: Rect,
    name: String,
    primary: bool,
}

struct EwmhAtoms {
    net_active_window: Atom,
    net_client_list: Atom,
    net_wm_name: Atom,
    utf8_string: Atom,
    wm_name: Atom,
    wm_class: Atom,
}

struct ShmSegment {
    seg: shm::Seg,
    addr: *mut libc::c_void,
    width: i32,
    height: i32,
    bytes: usize,
}

// Safety: ShmSegment is owned exclusively inside X11XShmBackend behind &mut self.
unsafe impl Send for ShmSegment {}

struct X11State {
    conn: RustConnection,
    root: Window,
    root_bounds: Rect,
    pixel_format: PixelFormat,
    bpp: u8,
    atoms: EwmhAtoms,
    monitors: Vec<X11MonitorInfo>,
    shm_available: bool,
    shm: Option<ShmSegment>,
}

impl X11State {
    fn destroy_shm(&mut self) {
        if let Some(shm) = self.shm.take() {
            let _ = shm::detach(&self.conn, shm.seg);
            let _ = self.conn.flush();
            if !shm.addr.is_null() && shm.addr != libc::MAP_FAILED {
                unsafe {
                    libc::shmdt(shm.addr);
                }
            }
        }
    }

    fn ensure_shm(&mut self, width: i32, height: i32) -> bool {
        let Some(bytes) = (width as usize)
            .checked_mul(height as usize)
            .and_then(|n| n.checked_mul(4))
        else {
            return false;
        };
        if let Some(ref existing) = self.shm {
            if existing.width == width && existing.height == height && existing.bytes == bytes {
                return true;
            }
        }
        self.destroy_shm();

        unsafe {
            let shmid = libc::shmget(libc::IPC_PRIVATE, bytes, libc::IPC_CREAT | 0o600);
            if shmid < 0 {
                self.shm_available = false;
                return false;
            }
            let addr = libc::shmat(shmid, std::ptr::null(), 0);
            if addr.is_null() || addr == libc::MAP_FAILED {
                libc::shmctl(shmid, libc::IPC_RMID, std::ptr::null_mut());
                self.shm_available = false;
                return false;
            }
            let Ok(seg) = self.conn.generate_id() else {
                libc::shmdt(addr);
                libc::shmctl(shmid, libc::IPC_RMID, std::ptr::null_mut());
                self.shm_available = false;
                return false;
            };
            let attached = shm::attach(&self.conn, seg, shmid as u32, false)
                .ok()
                .and_then(|c| c.check().ok())
                .is_some();
            // Always mark segment for kernel cleanup once both X server and process detach.
            libc::shmctl(shmid, libc::IPC_RMID, std::ptr::null_mut());
            if !attached {
                libc::shmdt(addr);
                self.shm_available = false;
                return false;
            }
            self.shm = Some(ShmSegment {
                seg,
                addr,
                width,
                height,
                bytes,
            });
            true
        }
    }
}

impl Drop for X11State {
    fn drop(&mut self) {
        self.destroy_shm();
    }
}

pub struct X11XShmBackend {
    config: CaptureConfig,
    active_mode: CaptureMode,
    state: Option<X11State>,
    seq: u64,
    last_error: Option<String>,
}

impl X11XShmBackend {
    pub fn new(config: CaptureConfig) -> Self {
        let active_mode = match config.mode {
            CaptureMode::Auto => CaptureMode::Window,
            other => other,
        };
        Self {
            config,
            active_mode,
            state: None,
            seq: 0,
            last_error: None,
        }
    }

    fn intern_atom(conn: &RustConnection, name: &str) -> Atom {
        conn.intern_atom(false, name.as_bytes())
            .ok()
            .and_then(|c| c.reply().ok())
            .map_or(AtomEnum::NONE.into(), |r| r.atom)
    }

    fn intern_atoms(conn: &RustConnection) -> EwmhAtoms {
        EwmhAtoms {
            net_active_window: Self::intern_atom(conn, "_NET_ACTIVE_WINDOW"),
            net_client_list: Self::intern_atom(conn, "_NET_CLIENT_LIST"),
            net_wm_name: Self::intern_atom(conn, "_NET_WM_NAME"),
            utf8_string: Self::intern_atom(conn, "UTF8_STRING"),
            wm_name: AtomEnum::WM_NAME.into(),
            wm_class: AtomEnum::WM_CLASS.into(),
        }
    }

    fn detect_bpp(conn: &RustConnection, depth: u8) -> u8 {
        for fmt in &conn.setup().pixmap_formats {
            if fmt.depth == depth {
                return fmt.bits_per_pixel;
            }
        }
        32
    }

    fn discover_monitors(conn: &RustConnection, screen: &Screen) -> Vec<X11MonitorInfo> {
        let mut mons = Vec::new();
        if let Ok(cookie) = randr::get_monitors(conn, screen.root, true) {
            if let Ok(reply) = cookie.reply() {
                for m in reply.monitors {
                    if m.width == 0 || m.height == 0 {
                        continue;
                    }
                    let name = conn
                        .get_atom_name(m.name)
                        .ok()
                        .and_then(|c| c.reply().ok())
                        .map(|r| String::from_utf8_lossy(&r.name).into_owned())
                        .filter(|s| !s.is_empty())
                        .unwrap_or_else(|| format!("X11-Monitor-{}", mons.len()));
                    mons.push(X11MonitorInfo {
                        rect: Rect {
                            x: m.x as i32,
                            y: m.y as i32,
                            width: m.width as i32,
                            height: m.height as i32,
                        },
                        name,
                        primary: m.primary,
                    });
                }
            }
        }
        if mons.is_empty() {
            mons.push(X11MonitorInfo {
                rect: Rect {
                    x: 0,
                    y: 0,
                    width: screen.width_in_pixels as i32,
                    height: screen.height_in_pixels as i32,
                },
                name: "X11-Root".to_owned(),
                primary: true,
            });
        }
        mons
    }

    fn read_string_prop(conn: &RustConnection, win: Window, prop: Atom, ty: Atom) -> String {
        if prop == u32::from(AtomEnum::NONE) || ty == u32::from(AtomEnum::NONE) {
            return String::new();
        }
        conn.get_property(false, win, prop, ty, 0, 256)
            .ok()
            .and_then(|c| c.reply().ok())
            .map(|r| String::from_utf8_lossy(&r.value).into_owned())
            .unwrap_or_default()
    }

    fn window_title(conn: &RustConnection, atoms: &EwmhAtoms, win: Window) -> String {
        let title = Self::read_string_prop(conn, win, atoms.net_wm_name, atoms.utf8_string);
        if !title.is_empty() {
            return title;
        }
        Self::read_string_prop(conn, win, atoms.wm_name, AtomEnum::STRING.into())
    }

    fn window_class(conn: &RustConnection, atoms: &EwmhAtoms, win: Window) -> String {
        Self::read_string_prop(conn, win, atoms.wm_class, AtomEnum::STRING.into())
    }

    fn query_window_geometry(
        conn: &RustConnection,
        root: Window,
        win: Window,
    ) -> Option<(Rect, bool)> {
        let geo = conn.get_geometry(win).ok()?.reply().ok()?;
        let viewable = conn
            .get_window_attributes(win)
            .ok()
            .and_then(|c| c.reply().ok())
            .is_none_or(|a| a.map_state == MapState::VIEWABLE);
        let (x, y) = conn
            .translate_coordinates(win, root, 0, 0)
            .ok()
            .and_then(|c| c.reply().ok())
            .map_or((geo.x as i32, geo.y as i32), |t| {
                (t.dst_x as i32, t.dst_y as i32)
            });
        let rect = Rect {
            x,
            y,
            width: geo.width as i32,
            height: geo.height as i32,
        };
        if rect.is_empty() {
            None
        } else {
            Some((rect, viewable))
        }
    }

    fn monitor_for_point(mons: &[X11MonitorInfo], px: i32, py: i32) -> Option<&X11MonitorInfo> {
        mons.iter().find(|m| m.rect.contains(px, py))
    }

    fn pick_monitor(mons: &[X11MonitorInfo], game_rect: Rect) -> Option<&X11MonitorInfo> {
        if mons.is_empty() {
            return None;
        }
        if let Ok(raw) = env::var("FISHAO_X11_MONITOR") {
            if let Ok(idx) = raw.trim().parse::<usize>() {
                if let Some(mon) = mons.get(idx) {
                    return Some(mon);
                }
            }
        }
        if !game_rect.is_empty() {
            let cx = game_rect.x + game_rect.width / 2;
            let cy = game_rect.y + game_rect.height / 2;
            if let Some(mon) = Self::monitor_for_point(mons, cx, cy) {
                return Some(mon);
            }
        }
        mons.iter().find(|m| m.primary).or_else(|| mons.first())
    }

    fn populate_ewmh_state(
        conn: &RustConnection,
        root: Window,
        atoms: &EwmhAtoms,
        mons: &[X11MonitorInfo],
        hint: &str,
        info: &mut GameWindowInfo,
    ) {
        let active_win = conn
            .get_property(false, root, atoms.net_active_window, AtomEnum::WINDOW, 0, 1)
            .ok()
            .and_then(|c| c.reply().ok())
            .and_then(|r| r.value32().and_then(|mut it| it.next()))
            .unwrap_or(0);

        let mut seen = HashSet::new();
        let mut candidates = Vec::new();
        if active_win != 0 {
            candidates.push(active_win);
            seen.insert(active_win);
        }
        if atoms.net_client_list != u32::from(AtomEnum::NONE) {
            if let Some(reply) = conn
                .get_property(false, root, atoms.net_client_list, AtomEnum::WINDOW, 0, 512)
                .ok()
                .and_then(|c| c.reply().ok())
            {
                if let Some(iter) = reply.value32() {
                    for win in iter {
                        if seen.insert(win) {
                            candidates.push(win);
                        }
                    }
                }
            }
        }

        let mut matched: Option<(Window, String)> = None;
        for win in candidates {
            let title = Self::window_title(conn, atoms, win);
            let wm_class = Self::window_class(conn, atoms, win);
            if is_matching_x11_window(&title, &wm_class, hint) {
                matched = Some((win, title));
                break;
            }
        }

        let Some((game_win, game_title)) = matched else {
            return;
        };
        info.running = true;
        info.window_title = game_title;
        info.focused = active_win == 0 || active_win == game_win;
        if let Some((rect, viewable)) = Self::query_window_geometry(conn, root, game_win) {
            info.visible = viewable;
            info.client_rect = rect;
            if let Some(mon) =
                Self::monitor_for_point(mons, rect.x + rect.width / 2, rect.y + rect.height / 2)
            {
                info.has_monitor_origin = true;
                info.monitor_origin_x = mon.rect.x;
                info.monitor_origin_y = mon.rect.y;
                info.monitor_name = mon.name.clone();
            }
        }
    }
}

impl CaptureBackend for X11XShmBackend {
    fn backend_name(&self) -> String {
        "linux-x11-xshm".to_owned()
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

    fn is_ready(&self) -> bool {
        self.state.is_some()
    }

    fn last_error(&self) -> Option<String> {
        self.last_error.clone()
    }

    fn poll_game_state(&mut self) -> GameWindowInfo {
        let proc_running = is_fishao_running(Path::new("/proc"), &self.config.process_name_hint);
        let mut info = GameWindowInfo {
            running: proc_running,
            visible: proc_running,
            focused: proc_running,
            ..GameWindowInfo::default()
        };

        if let Some(ref st) = self.state {
            Self::populate_ewmh_state(
                &st.conn,
                st.root,
                &st.atoms,
                &st.monitors,
                &self.config.window_title_hint,
                &mut info,
            );
            return info;
        }

        // Allow --info before start() to report X11 geometry/focus.
        if let Ok((conn, screen_num)) = RustConnection::connect(None) {
            if let Some(screen) = conn.setup().roots.get(screen_num) {
                let atoms = Self::intern_atoms(&conn);
                let mons = Self::discover_monitors(&conn, screen);
                Self::populate_ewmh_state(
                    &conn,
                    screen.root,
                    &atoms,
                    &mons,
                    &self.config.window_title_hint,
                    &mut info,
                );
            }
        }
        info
    }

    fn start(
        &mut self,
        on_ready: Option<ReadyCallback>,
        _on_frame: Option<FrameCallback>,
        on_error: Option<ErrorCallback>,
    ) -> Result<(), CaptureError> {
        self.stop();

        let (conn, screen_num) = match RustConnection::connect(None) {
            Ok(pair) => pair,
            Err(e) => {
                let err = CaptureError::Backend(format!("failed to connect to X11 display: {e}"));
                self.last_error = Some(err.to_string());
                if let Some(cb) = on_error {
                    cb(err.clone());
                }
                return Err(err);
            }
        };
        let screen = conn
            .setup()
            .roots
            .get(screen_num)
            .ok_or_else(|| CaptureError::Backend("default X11 screen missing".into()))?
            .clone();

        let atoms = Self::intern_atoms(&conn);
        let monitors = Self::discover_monitors(&conn, &screen);
        let pixel_format = if screen.root_depth == 32 {
            PixelFormat::Bgra8
        } else {
            PixelFormat::Bgrx8
        };
        let bpp = Self::detect_bpp(&conn, screen.root_depth);
        let shm_available = shm::query_version(&conn)
            .ok()
            .and_then(|c| c.reply().ok())
            .is_some();

        let mut gs = GameWindowInfo::default();
        Self::populate_ewmh_state(
            &conn,
            screen.root,
            &atoms,
            &monitors,
            &self.config.window_title_hint,
            &mut gs,
        );
        self.active_mode = resolve_effective_mode(self.config.mode, !gs.client_rect.is_empty());

        self.state = Some(X11State {
            conn,
            root: screen.root,
            root_bounds: Rect {
                x: 0,
                y: 0,
                width: screen.width_in_pixels as i32,
                height: screen.height_in_pixels as i32,
            },
            pixel_format,
            bpp,
            atoms,
            monitors,
            shm_available,
            shm: None,
        });
        self.seq = 0;
        self.last_error = None;
        if let Some(cb) = on_ready {
            cb();
        }
        Ok(())
    }

    fn stop(&mut self) {
        self.state = None;
        self.seq = 0;
    }

    fn grab_frame(&mut self) -> Result<Frame, CaptureError> {
        let Some(ref mut st) = self.state else {
            return Err(CaptureError::NotReady);
        };
        if st.bpp != 32 {
            let err = CaptureError::Backend(format!(
                "unsupported X11 pixmap bpp {} (expected 32)",
                st.bpp
            ));
            self.last_error = Some(err.to_string());
            return Err(err);
        }

        let proc_running = is_fishao_running(Path::new("/proc"), &self.config.process_name_hint);
        let mut gs = GameWindowInfo {
            running: proc_running,
            visible: proc_running,
            focused: proc_running,
            ..GameWindowInfo::default()
        };
        Self::populate_ewmh_state(
            &st.conn,
            st.root,
            &st.atoms,
            &st.monitors,
            &self.config.window_title_hint,
            &mut gs,
        );

        if !self.config.allow_without_game && (!gs.running || !gs.visible || !gs.focused) {
            return Err(CaptureError::GameNotRunning);
        }

        let effective = resolve_effective_mode(self.config.mode, !gs.client_rect.is_empty());
        self.active_mode = effective;

        let (cap_rect, mon_origin_x, mon_origin_y, mon_name) = match effective {
            CaptureMode::Window => {
                if gs.client_rect.is_empty() {
                    return Err(CaptureError::WindowNotFound(
                        "FISHAO window geometry not available on X11".into(),
                    ));
                }
                let rect = gs.client_rect.clamp_to(st.root_bounds);
                if rect.is_empty() {
                    return Err(CaptureError::WindowNotFound(
                        "FISHAO window lies outside X11 root screen bounds".into(),
                    ));
                }
                let mon = Self::monitor_for_point(
                    &st.monitors,
                    rect.x + rect.width / 2,
                    rect.y + rect.height / 2,
                );
                (
                    rect,
                    mon.map_or(0, |m| m.rect.x),
                    mon.map_or(0, |m| m.rect.y),
                    mon.map(|m| m.name.clone()).unwrap_or_default(),
                )
            }
            CaptureMode::Monitor | CaptureMode::Auto => {
                let mon = Self::pick_monitor(&st.monitors, gs.client_rect)
                    .ok_or_else(|| CaptureError::Backend("no X11 monitors available".into()))?;
                let rect = mon.rect.clamp_to(st.root_bounds);
                if rect.is_empty() {
                    return Err(CaptureError::Backend(
                        "selected X11 monitor lies outside root bounds".into(),
                    ));
                }
                (rect, mon.rect.x, mon.rect.y, mon.name.clone())
            }
        };

        let width = cap_rect.width as u32;
        let height = cap_rect.height as u32;
        let stride = width as usize * 4;
        let required = stride * height as usize;

        let mut pixels: Option<Vec<u8>> = None;
        if st.shm_available && st.ensure_shm(cap_rect.width, cap_rect.height) {
            if let Some(ref shm_seg) = st.shm {
                if let Some(reply) = shm::get_image(
                    &st.conn,
                    st.root,
                    cap_rect.x as i16,
                    cap_rect.y as i16,
                    cap_rect.width as u16,
                    cap_rect.height as u16,
                    !0u32,
                    ImageFormat::Z_PIXMAP.into(),
                    shm_seg.seg,
                    0,
                )
                .ok()
                .and_then(|c| c.reply().ok())
                {
                    let _ = reply;
                    let src =
                        unsafe { std::slice::from_raw_parts(shm_seg.addr as *const u8, required) };
                    pixels = Some(src.to_vec());
                } else {
                    st.destroy_shm();
                    st.shm_available = false;
                }
            }
        }

        let pixels = match pixels {
            Some(buf) => buf,
            None => {
                let reply = st
                    .conn
                    .get_image(
                        ImageFormat::Z_PIXMAP,
                        st.root,
                        cap_rect.x as i16,
                        cap_rect.y as i16,
                        cap_rect.width as u16,
                        cap_rect.height as u16,
                        !0u32,
                    )
                    .map_err(|e| CaptureError::Backend(format!("X11 get_image failed: {e}")))?
                    .reply()
                    .map_err(|e| {
                        CaptureError::Backend(format!("X11 get_image reply failed: {e}"))
                    })?;
                if reply.data.len() < required {
                    return Err(CaptureError::InvalidFrame(
                        "X11 get_image returned truncated buffer".into(),
                    ));
                }
                reply.data[..required].to_vec()
            }
        };

        self.seq += 1;
        Ok(Frame {
            pixels,
            width,
            height,
            stride,
            format: st.pixel_format,
            origin_x: cap_rect.x,
            origin_y: cap_rect.y,
            has_monitor_origin: true,
            monitor_origin_x: mon_origin_x,
            monitor_origin_y: mon_origin_y,
            monitor_name: mon_name,
            dpr: 1.0,
            seq: self.seq,
            captured_at_sec: monotonic_seconds(),
        })
    }
}

/// Explicitly construct the Wayland ScreenCast + PipeWire backend.
pub fn create_linux_wayland_capture_backend(config: CaptureConfig) -> Box<dyn CaptureBackend> {
    Box::new(WaylandPipeWireBackend::new(config))
}

/// Explicitly construct the X11 MIT-SHM / `x11rb` backend.
pub fn create_linux_x11_capture_backend(config: CaptureConfig) -> Box<dyn CaptureBackend> {
    Box::new(X11XShmBackend::new(config))
}

/// Select Wayland or X11 backend based on environment and optional override.
pub fn create_linux_capture_backend(config: CaptureConfig) -> Box<dyn CaptureBackend> {
    if is_wayland_session() {
        create_linux_wayland_capture_backend(config)
    } else {
        create_linux_x11_capture_backend(config)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn unique_temp_dir(label: &str) -> PathBuf {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .unwrap_or_default()
            .as_nanos();
        let dir = env::temp_dir().join(format!(
            "fishao_hud_rs_{label}_{}_{nanos}",
            std::process::id()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).expect("create temp dir");
        dir
    }

    #[test]
    fn session_detection_and_override() {
        assert!(is_wayland_session_from_env("wayland-0", "wayland", ""));
        assert!(is_wayland_session_from_env("wayland-0", "", ""));
        assert!(!is_wayland_session_from_env("wayland-0", "x11", ""));
        assert!(!is_wayland_session_from_env("", "wayland", ""));
        assert!(!is_wayland_session_from_env("", "x11", ""));

        assert!(is_wayland_session_from_env("", "x11", "wayland"));
        assert!(is_wayland_session_from_env("", "x11", "WAYLAND"));
        assert!(!is_wayland_session_from_env("wayland-0", "wayland", "x11"));
        assert!(!is_wayland_session_from_env("wayland-0", "wayland", "X11"));
        assert!(is_wayland_session_from_env(
            "wayland-0",
            "wayland",
            "unknown"
        ));
    }

    #[test]
    fn portal_source_type_prefers_window_in_auto() {
        assert_eq!(
            wayland_portal_source_type(CaptureMode::Auto),
            SourceType::WINDOW
        );
        assert_eq!(
            wayland_portal_source_type(CaptureMode::Window),
            SourceType::WINDOW
        );
        assert_eq!(
            wayland_portal_source_type(CaptureMode::Monitor),
            SourceType::MONITOR
        );
    }

    #[test]
    fn proc_detection_handles_wine_cmdline() {
        let tmp = unique_temp_dir("proc");
        assert!(!is_fishao_running(&tmp.join("missing"), "fishaogame.exe"));

        fs::create_dir_all(tmp.join("101")).unwrap();
        fs::write(tmp.join("101/cmdline"), b"/usr/bin/bash\0-l\0").unwrap();
        fs::create_dir_all(tmp.join("self")).unwrap();
        fs::write(tmp.join("self/cmdline"), b"fishaogame.exe\0").unwrap();
        fs::create_dir_all(tmp.join("202")).unwrap(); // no cmdline
        assert!(!is_fishao_running(&tmp, "fishaogame.exe"));

        fs::create_dir_all(tmp.join("303")).unwrap();
        fs::write(
            tmp.join("303/cmdline"),
            b"wine-preloader\0C:\\Games\\FISHAO\\FishaoGame.EXE\0",
        )
        .unwrap();
        assert!(is_fishao_running(&tmp, "fishaogame.exe"));
        assert!(!is_fishao_running(&tmp, "othergame.exe"));

        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn restore_token_roundtrip_and_clear() {
        assert!(screencast_token_path(None, CaptureMode::Monitor).is_none());
        assert!(load_screencast_token(None, CaptureMode::Window).is_none());
        assert!(!clear_screencast_tokens(None));

        let tmp = unique_temp_dir("tokens");
        let dir = tmp.join("nested");
        assert_eq!(
            screencast_token_path(Some(&dir), CaptureMode::Monitor)
                .unwrap()
                .file_name()
                .unwrap(),
            "screencast_token"
        );
        assert_eq!(
            screencast_token_path(Some(&dir), CaptureMode::Window)
                .unwrap()
                .file_name()
                .unwrap(),
            "screencast_token_window"
        );
        assert!(save_screencast_token(Some(&dir), CaptureMode::Monitor, "  ").is_err());

        save_screencast_token(Some(&dir), CaptureMode::Monitor, "  mon-123\n").unwrap();
        save_screencast_token(Some(&dir), CaptureMode::Window, "win-456").unwrap();
        assert_eq!(
            load_screencast_token(Some(&dir), CaptureMode::Monitor).as_deref(),
            Some("mon-123")
        );
        assert_eq!(
            load_screencast_token(Some(&dir), CaptureMode::Window).as_deref(),
            Some("win-456")
        );

        assert!(clear_screencast_tokens(Some(&dir)));
        assert!(load_screencast_token(Some(&dir), CaptureMode::Monitor).is_none());
        assert!(load_screencast_token(Some(&dir), CaptureMode::Window).is_none());
        assert!(!clear_screencast_tokens(Some(&dir)));

        let _ = fs::remove_dir_all(&tmp);
    }

    #[test]
    fn x11_window_matching_filters_browsers_and_matches_class() {
        assert!(is_matching_x11_window("FISHAO - Reborn", "", "FISHAO"));
        assert!(is_matching_x11_window("My FISHAO", "", "FISHAO"));
        assert!(is_matching_x11_window("Game", "fishaogame.exe", "FISHAO"));
        assert!(!is_matching_x11_window("FISHAO Market", "", "FISHAO"));
        assert!(!is_matching_x11_window(
            "FISHAO Wiki - Google Chrome",
            "",
            "FISHAO"
        ));
        assert!(!is_matching_x11_window("Notepad", "", "FISHAO"));
    }

    #[test]
    fn spa_format_mapping() {
        assert_eq!(
            spa_video_format_to_pixel_format(VideoFormat::BGRx),
            Some(PixelFormat::Bgrx8)
        );
        assert_eq!(
            spa_video_format_to_pixel_format(VideoFormat::BGRA),
            Some(PixelFormat::Bgra8)
        );
        assert_eq!(
            spa_video_format_to_pixel_format(VideoFormat::RGBx),
            Some(PixelFormat::Rgba8)
        );
        assert_eq!(
            spa_video_format_to_pixel_format(VideoFormat::RGBA),
            Some(PixelFormat::Rgba8)
        );
        assert_eq!(
            spa_video_format_to_pixel_format(VideoFormat::RGB),
            Some(PixelFormat::Rgb8)
        );
        assert_eq!(spa_video_format_to_pixel_format(VideoFormat::I420), None);
    }

    #[test]
    fn backend_construction_and_safe_stop() {
        let tmp = unique_temp_dir("backend");
        let mut wl = create_linux_wayland_capture_backend(CaptureConfig {
            mode: CaptureMode::Auto,
            data_dir: Some(tmp.clone()),
            ..CaptureConfig::default()
        });
        assert_eq!(wl.backend_name(), "linux-wayland-pipewire");
        assert_eq!(wl.active_mode(), CaptureMode::Window);
        assert!(wl.is_push_streaming());
        assert!(wl.has_saved_selection_support());
        assert!(!wl.is_ready());
        save_screencast_token(Some(&tmp), CaptureMode::Window, "tok").unwrap();
        assert!(wl.clear_saved_selection());
        assert!(matches!(wl.grab_frame(), Err(CaptureError::NotReady)));
        wl.stop();
        wl.stop();

        let mut x11 = create_linux_x11_capture_backend(CaptureConfig {
            mode: CaptureMode::Monitor,
            data_dir: Some(tmp.clone()),
            ..CaptureConfig::default()
        });
        assert_eq!(x11.backend_name(), "linux-x11-xshm");
        assert_eq!(x11.active_mode(), CaptureMode::Monitor);
        assert!(!x11.is_push_streaming());
        assert!(!x11.has_saved_selection_support());
        assert!(!x11.clear_saved_selection());
        assert!(!x11.is_ready());
        assert!(matches!(x11.grab_frame(), Err(CaptureError::NotReady)));
        x11.stop();
        x11.stop();

        let _ = fs::remove_dir_all(&tmp);
    }
}
