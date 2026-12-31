//! Pure-Rust (zero OpenCV) shop segmentation, `FMD3` icon matcher,
//! pure-Rust name matcher, and SQLite metrics.

pub mod db;
pub mod icon_matcher;
pub mod image;
pub mod name_matcher;
pub mod recognizer;
pub mod segment;
pub mod stream;

pub use db::{FishHudDb, FishHudMetric};
pub use icon_matcher::{
    decode_fmd3, encode_fmd3, srgb_to_lab, FishDescriptor, IconMatch, IconMatcher, FMD3_HEADER_LEN,
    FMD3_MAGIC, FMD3_RECORD_LEN, FMD3_VERSION, GRID_CELLS, GRID_H, GRID_W, HIST_L_BINS,
    JOINT_AB_BINS,
};
pub use image::{RgbImage, RgbaImage};
pub use name_matcher::{NameMatch, NameMatcher};
pub use recognizer::{detect_shiny_row, FishMatch, FishRecognizer, RecognitionMode};
pub use segment::{
    detect_shop_geometry, segment_shop_rows, DetectedRow, ShopGeometry, ICON_FRAME_BOTTOM,
    ICON_FRAME_LEFT, ICON_FRAME_RIGHT, ICON_FRAME_TOP, NAME_FRAME_BOTTOM, NAME_FRAME_LEFT,
    NAME_FRAME_RIGHT, NAME_FRAME_TOP,
};
pub use stream::{
    analyze_frame_to_event, analyze_frame_with_recognizer, run_hud_stream, FrameEvent, FrameMeta,
    StreamConfig, StreamRow,
};
