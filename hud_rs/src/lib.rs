//! Standalone cross-platform screen capture foundation for FISHAO Market.
//!
//! No Python, Qt, GStreamer, or OpenCV dependencies are required.

pub mod capture;

pub use capture::{
    create_platform_capture_backend, BackendInfo, CaptureBackend, CaptureConfig, CaptureError,
    CaptureMode, ErrorCallback, FileReplayBackend, Frame, FrameCallback, FrameView, GameWindowInfo,
    PixelFormat, ReadyCallback, Rect,
};
