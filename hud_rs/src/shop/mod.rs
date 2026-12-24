//! Pure-Rust (zero OpenCV) shop segmentation, OCR engines, and `FMD2` icon matcher.

pub mod db;
pub mod icon_matcher;
pub mod row_ocr;
pub mod segment;
pub mod stream;
pub mod text_mask;

pub use db::{
    compute_live_score, score_tone, FishHudDb, FishHudMetric, SALE_HIGH_THRESHOLD,
    SALE_MID_THRESHOLD,
};
pub use icon_matcher::{
    decode_fmd2, encode_fmd2, srgb_to_lab, FishDescriptor, IconMatch, IconMatcher,
    IconMatcherRecognizer, FMD2_HEADER_LEN, FMD2_MAGIC, FMD2_RECORD_LEN, FMD2_VERSION,
};
pub use row_ocr::{recognize_count, recognize_price};
pub use segment::{detect_shop_geometry, segment_shop_rows, DetectedRow, ShopGeometry};
pub use stream::{
    analyze_frame_to_event, run_hud_stream, FrameEvent, FrameMeta, StreamConfig, StreamRow,
};
pub use text_mask::{
    orange_price_mask, soft_rgb_yellow, soft_rgb_yellow_with_params, RgbImage, RgbaImage,
    YellowMaskParams,
};

/// Prediction produced by a [`FishRecognizer`] for a single detected shop row.
#[derive(Debug, Clone)]
pub struct RowPrediction {
    pub row_index: usize,
    pub fish_id: Option<u16>,
    pub raw_text: String,
    pub confidence: f32,
    pub count: Option<u32>,
    pub shiny: bool,
    pub price: Option<u32>,
}

/// Shared trait implemented by recognizers producing per-row predictions.
pub trait FishRecognizer: Send + Sync {
    /// Human-readable engine name for logs and benchmark tables.
    fn name(&self) -> &'static str;

    /// Recognize fish species for all segmented rows in `frame`.
    fn recognize_rows(&self, frame: &RgbImage, rows: &[DetectedRow]) -> Vec<RowPrediction>;
}
