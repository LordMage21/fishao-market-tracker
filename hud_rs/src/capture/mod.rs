//! Cross-platform capture backend contract and factory.

pub mod file_replay;
pub mod types;

#[cfg(target_os = "linux")]
pub mod linux;
#[cfg(target_os = "windows")]
pub mod windows;

pub use file_replay::FileReplayBackend;
pub use types::{
    monotonic_seconds, read_image_file, read_png_file, read_ppm_file, resolve_effective_mode,
    write_frame_png, write_frame_ppm, BackendInfo, CaptureConfig, CaptureError, CaptureMode, Frame,
    FrameView, GameWindowInfo, PixelFormat, Rect,
};

/// Invoked once the capture backend has initialized and is ready to deliver frames.
pub type ReadyCallback = Box<dyn Fn() + Send + Sync + 'static>;
/// Invoked for each frame delivered asynchronously by push backends.
pub type FrameCallback = Box<dyn Fn(&FrameView<'_>) + Send + Sync + 'static>;
/// Invoked when an asynchronous backend error occurs (e.g. portal cancelled).
pub type ErrorCallback = Box<dyn Fn(CaptureError) + Send + Sync + 'static>;

/// Cross-platform contract for passive game detection and screen capture.
///
/// Push backends (Wayland PipeWire) deliver frames asynchronously through
/// [`FrameCallback`] and also retain the newest frame for [`Self::grab_frame`].
/// Pull backends (X11 MIT-SHM, Windows WGC / DXGI / GDI) produce frames on
/// demand when [`Self::grab_frame`] is called.
pub trait CaptureBackend: Send {
    /// Human-readable backend identifier (e.g. `"linux-wayland-pipewire"`, `"windows-wgc"`).
    fn backend_name(&self) -> String;

    /// Requested capture mode (`auto`, `window`, or `monitor`).
    fn requested_mode(&self) -> CaptureMode;

    /// Effective capture mode currently active (`window` or `monitor`).
    fn active_mode(&self) -> CaptureMode;

    /// True when frames are pushed asynchronously via [`FrameCallback`].
    fn is_push_streaming(&self) -> bool;

    /// Optional user-facing caveat for the active mode (e.g. yellow border on older Win10 WGC).
    fn mode_warning(&self) -> Option<String> {
        None
    }

    /// Snapshot of backend metadata for diagnostics and UI.
    fn info(&self) -> BackendInfo {
        BackendInfo {
            name: self.backend_name(),
            requested_mode: self.requested_mode(),
            active_mode: self.active_mode(),
            is_push_streaming: self.is_push_streaming(),
            has_saved_selection_support: self.has_saved_selection_support(),
            mode_warning: self.mode_warning(),
        }
    }

    /// Start the capture backend; invokes `on_ready` or `on_error`.
    fn start(
        &mut self,
        on_ready: Option<ReadyCallback>,
        on_frame: Option<FrameCallback>,
        on_error: Option<ErrorCallback>,
    ) -> Result<(), CaptureError>;

    /// Stop capture and release all OS handles, threads, and sessions.
    fn stop(&mut self);

    /// True once [`Self::start`] succeeded and capture is active.
    fn is_ready(&self) -> bool;

    /// Lightweight Phase 0 check whether FISHAO is running / visible / focused.
    fn poll_game_state(&mut self) -> GameWindowInfo;

    /// Grab a frame (pull) or fetch a copy of the newest frame (push).
    fn grab_frame(&mut self) -> Result<Frame, CaptureError>;

    /// True when the backend persists an OS capture selection (Wayland portal token).
    fn has_saved_selection_support(&self) -> bool {
        false
    }

    /// Forget any persisted capture selection token. Returns `true` if anything was deleted.
    fn clear_saved_selection(&mut self) -> bool {
        false
    }

    /// Last error recorded by the backend, if any.
    fn last_error(&self) -> Option<String>;
}

/// Instantiate the native capture backend for the current OS.
pub fn create_platform_capture_backend(
    config: CaptureConfig,
) -> Result<Box<dyn CaptureBackend>, CaptureError> {
    #[cfg(target_os = "linux")]
    {
        Ok(linux::create_linux_capture_backend(config))
    }
    #[cfg(target_os = "windows")]
    {
        Ok(windows::create_windows_capture_backend(config))
    }
    #[cfg(not(any(target_os = "linux", target_os = "windows")))]
    {
        let _ = config;
        Err(CaptureError::UnsupportedPlatform(
            std::env::consts::OS.to_owned(),
        ))
    }
}
