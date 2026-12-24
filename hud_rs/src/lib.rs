//! Standalone cross-platform screen capture foundation for FISHAO Market.
//!
//! No Python, Qt, GStreamer, or OpenCV dependencies are required.

pub mod capture;
pub mod overlay;
pub mod shop;

pub use capture::{
    create_platform_capture_backend, BackendInfo, CaptureBackend, CaptureConfig, CaptureError,
    CaptureMode, ErrorCallback, FileReplayBackend, Frame, FrameCallback, FrameView, GameWindowInfo,
    PixelFormat, ReadyCallback, Rect,
};
pub use overlay::{
    HudLang, HudStyle, NullOverlayBackend, OverlayBackend, OverlayCanvas, OverlayPlacement,
    OverlayRow,
};
pub use shop::{
    analyze_frame_to_event, compute_live_score, detect_shop_geometry, recognize_count,
    recognize_price, run_hud_stream, segment_shop_rows, DetectedRow, FishDescriptor, FishHudDb,
    FishHudMetric, FishRecognizer, FrameEvent, FrameMeta, IconMatch, IconMatcher,
    IconMatcherRecognizer, RgbImage, RgbaImage, RowPrediction, ShopGeometry, StreamConfig,
    StreamRow,
};
