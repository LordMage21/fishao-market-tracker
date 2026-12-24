//! Pure-Rust (zero OpenCV) shop segmentation, `FMD2` icon matcher and SQLite metrics.

pub mod db;
pub mod icon_matcher;
pub mod image;
pub mod segment;
pub mod stream;

pub use db::{FishHudDb, FishHudMetric};
pub use icon_matcher::{
    decode_fmd2, encode_fmd2, srgb_to_lab, FishDescriptor, IconMatch, IconMatcher, FMD2_HEADER_LEN,
    FMD2_MAGIC, FMD2_RECORD_LEN, FMD2_VERSION,
};
pub use image::{RgbImage, RgbaImage};
pub use segment::{detect_shop_geometry, segment_shop_rows, DetectedRow, ShopGeometry};
pub use stream::{
    analyze_frame_to_event, run_hud_stream, FrameEvent, FrameMeta, StreamConfig, StreamRow,
};
