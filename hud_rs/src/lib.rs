//! Standalone cross-platform screen capture foundation for FISHAO Market.
//!
//! No Python, Qt, GStreamer, or OpenCV dependencies are required.

pub mod capture;
pub mod shop;

pub use capture::{
    create_platform_capture_backend, BackendInfo, CaptureBackend, CaptureConfig, CaptureError,
    CaptureMode, ErrorCallback, FileReplayBackend, Frame, FrameCallback, FrameView, GameWindowInfo,
    PixelFormat, ReadyCallback, Rect,
};
pub use shop::{
    detect_shop_geometry, segment_shop_rows, CatalogEntry, CatalogMatcher, DetectedRow,
    FishDescriptor, FishRecognizer, IconMatch, IconMatcher, IconMatcherRecognizer, RgbImage,
    RgbaImage, RowPrediction, ShopGeometry,
};
