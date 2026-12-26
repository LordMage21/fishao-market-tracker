//! Pure-Rust (zero OpenCV) shop segmentation, `FMD3` icon matcher and SQLite metrics.

pub mod db;
pub mod icon_matcher;
pub mod image;
pub mod segment;
pub mod stream;

pub use db::{FishHudDb, FishHudMetric};
pub use icon_matcher::{
    decode_fmd3, encode_fmd3, srgb_to_lab, FishDescriptor, IconMatch, IconMatcher, FMD3_HEADER_LEN,
    FMD3_MAGIC, FMD3_RECORD_LEN, FMD3_VERSION, GRID_CELLS, GRID_H, GRID_W, HIST_L_BINS,
    JOINT_AB_BINS,
};
pub use image::{RgbImage, RgbaImage};
pub use segment::{
    detect_shop_geometry, segment_shop_rows, DetectedRow, ShopGeometry, ICON_FRAME_BOTTOM,
    ICON_FRAME_LEFT, ICON_FRAME_RIGHT, ICON_FRAME_TOP,
};
pub use stream::{
    analyze_frame_to_event, run_hud_stream, FrameEvent, FrameMeta, StreamConfig, StreamRow,
};
