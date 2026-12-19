//! Optional pure-Rust `ocrs` OCR engine backed by `rten` (no C++ DLLs!).
//!
//! Feeds pre-cropped single text lines directly into `OcrEngine::recognize_text`
//! (skipping detection overhead by default) or optionally runs the full
//! `detect_words -> find_text_lines -> recognize_text` pipeline.

use std::path::Path;

use ocrs::{ImageSource, OcrEngine, OcrEngineParams};
use rten::Model;
use rten_imageproc::{RectF, RotatedRect};

use crate::shop::catalog::CatalogMatcher;
use crate::shop::segment::DetectedRow;
use crate::shop::text_mask::{
    parse_name_and_count, soft_rgb_yellow_with_params, RgbImage, YellowMaskParams,
};
use crate::shop::{FishRecognizer, RowPrediction};

/// Pure-Rust `ocrs` fish name recognizer.
pub struct OcrsRecognizer {
    engine: OcrEngine,
    catalog: CatalogMatcher,
    use_yellow_mask: bool,
    use_detection: bool,
    yellow_params: YellowMaskParams,
}

impl OcrsRecognizer {
    /// Load a recognition-only `ocrs` engine (zero detection overhead).
    pub fn recognition_only<P: AsRef<Path>>(
        rec_model_path: P,
        catalog: CatalogMatcher,
        use_yellow_mask: bool,
    ) -> Result<Self, String> {
        let rec_model = Model::load_file(rec_model_path.as_ref()).map_err(|e| {
            format!(
                "failed to load ocrs rec model {}: {e}",
                rec_model_path.as_ref().display()
            )
        })?;
        let engine = OcrEngine::new(OcrEngineParams {
            detection_model: None,
            recognition_model: Some(rec_model),
            ..Default::default()
        })
        .map_err(|e| format!("failed to build ocrs engine: {e}"))?;
        Ok(Self {
            engine,
            catalog,
            use_yellow_mask,
            use_detection: false,
            yellow_params: YellowMaskParams::default(),
        })
    }

    /// Load a full detect + recognize `ocrs` engine.
    pub fn with_detection<P: AsRef<Path>>(
        det_model_path: P,
        rec_model_path: P,
        catalog: CatalogMatcher,
        use_yellow_mask: bool,
    ) -> Result<Self, String> {
        let det_model = Model::load_file(det_model_path.as_ref()).map_err(|e| {
            format!(
                "failed to load ocrs det model {}: {e}",
                det_model_path.as_ref().display()
            )
        })?;
        let rec_model = Model::load_file(rec_model_path.as_ref()).map_err(|e| {
            format!(
                "failed to load ocrs rec model {}: {e}",
                rec_model_path.as_ref().display()
            )
        })?;
        let engine = OcrEngine::new(OcrEngineParams {
            detection_model: Some(det_model),
            recognition_model: Some(rec_model),
            ..Default::default()
        })
        .map_err(|e| format!("failed to build ocrs engine: {e}"))?;
        Ok(Self {
            engine,
            catalog,
            use_yellow_mask,
            use_detection: true,
            yellow_params: YellowMaskParams::default(),
        })
    }

    pub fn with_yellow_params(mut self, params: YellowMaskParams) -> Self {
        self.yellow_params = params;
        self
    }

    /// Recognize text in a pre-cropped single-line RGB strip.
    pub fn recognize_line(&self, img: &RgbImage) -> Result<String, String> {
        if img.is_empty() {
            return Ok(String::new());
        }
        // Upscale very short crops slightly for cleaner recognition.
        let prepared = if img.height < 36 {
            let scale = 36.0 / img.height as f32;
            let nw = (img.width as f32 * scale).round().max(1.0) as u32;
            let nh = 36u32;
            img.resize_bilinear(nw, nh)
        } else {
            img.clone()
        };

        let src = ImageSource::from_bytes(&prepared.data, (prepared.width, prepared.height))
            .map_err(|e| format!("ocrs ImageSource error: {e}"))?;
        let input = self
            .engine
            .prepare_input(src)
            .map_err(|e| format!("ocrs prepare_input error: {e}"))?;

        if self.use_detection {
            self.engine
                .get_text(&input)
                .map_err(|e| format!("ocrs get_text error: {e}"))
        } else {
            let full_rect = RotatedRect::from_rect(RectF::from_tlhw(
                0.0,
                0.0,
                prepared.height as f32,
                prepared.width as f32,
            ));
            let lines = self
                .engine
                .recognize_text(&input, &[vec![full_rect]])
                .map_err(|e| format!("ocrs recognize_text error: {e}"))?;
            let text = lines
                .into_iter()
                .flatten()
                .map(|l| l.to_string())
                .collect::<Vec<_>>()
                .join(" ");
            Ok(text)
        }
    }
}

impl FishRecognizer for OcrsRecognizer {
    fn name(&self) -> &'static str {
        match (self.use_detection, self.use_yellow_mask) {
            (false, true) => "ocrs-rec-masked",
            (false, false) => "ocrs-rec-raw",
            (true, true) => "ocrs-det+rec-masked",
            (true, false) => "ocrs-det+rec-raw",
        }
    }

    fn recognize_rows(&self, frame: &RgbImage, rows: &[DetectedRow]) -> Vec<RowPrediction> {
        rows.iter()
            .map(|row| {
                let raw_crop = frame.crop(row.name_rect);
                let crop = if self.use_yellow_mask {
                    soft_rgb_yellow_with_params(&raw_crop, self.yellow_params)
                } else {
                    raw_crop
                };
                let raw_text = self.recognize_line(&crop).unwrap_or_default();
                let (name_part, count, shiny) = parse_name_and_count(&raw_text);
                let fish_id = self.catalog.match_name(&name_part);
                RowPrediction {
                    row_index: row.index,
                    fish_id,
                    raw_text,
                    confidence: if fish_id.is_some() { 1.0 } else { 0.0 },
                    count,
                    shiny,
                    price: None,
                }
            })
            .collect()
    }
}
