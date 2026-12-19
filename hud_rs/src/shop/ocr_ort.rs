//! Optional recognition-only `PP-OCRv3` engine backed by `ort` (`load-dynamic`).
//!
//! Matches `rapidocr_onnxruntime` preprocessing & postprocessing 100%:
//! - BGR channel order
//! - Resize height to 48 preserving aspect ratio (`resized_w = ceil(48 * w / h)`)
//! - `(x / 255.0 - 0.5) / 0.5` normalization
//! - Right zero-padding to batch `max_wh_ratio * 48`
//! - Character table loaded from ONNX custom metadata key `"character"`, with
//!   `"blank"` at index `0` and `' '` appended at the end
//! - CTC greedy decode with duplicate collapse and confidence averaging.

use std::path::{Path, PathBuf};
use std::sync::{Mutex, OnceLock};

use ndarray::Array4;
use ort::environment::Environment;
use ort::session::builder::GraphOptimizationLevel;
use ort::session::Session;
use ort::value::Tensor;

use crate::shop::catalog::CatalogMatcher;
use crate::shop::segment::DetectedRow;
use crate::shop::text_mask::{
    extract_price_from_text, orange_price_mask, parse_name_and_count, soft_rgb_yellow, RgbImage,
    YellowMaskParams,
};
use crate::shop::{FishRecognizer, RowPrediction};

const REC_IMG_HEIGHT: u32 = 48;
static ORT_ENV: OnceLock<Result<Environment, String>> = OnceLock::new();

/// Configuration for [`OrtOcrRecognizer`].
#[derive(Debug, Clone)]
pub struct OrtOcrConfig {
    pub model_path: PathBuf,
    pub dylib_path: Option<PathBuf>,
    pub use_yellow_mask: bool,
    pub yellow_params: YellowMaskParams,
    pub intra_threads: usize,
    pub batch_size: usize,
}

impl OrtOcrConfig {
    pub fn new(model_path: PathBuf) -> Self {
        let cores = std::thread::available_parallelism()
            .map(|n| n.get())
            .unwrap_or(4);
        Self {
            model_path,
            dylib_path: std::env::var_os("ORT_DYLIB_PATH").map(PathBuf::from),
            use_yellow_mask: true,
            yellow_params: YellowMaskParams::default(),
            intra_threads: (cores / 2).clamp(2, 8),
            batch_size: 6,
        }
    }
}

/// Recognition-only PP-OCRv3 engine running on ONNX Runtime (`load-dynamic`).
pub struct OrtOcrRecognizer {
    session: Mutex<Session>,
    charset: Vec<String>,
    input_name: String,
    catalog: CatalogMatcher,
    config: OrtOcrConfig,
}

impl OrtOcrRecognizer {
    pub fn new(config: OrtOcrConfig, catalog: CatalogMatcher) -> Result<Self, String> {
        let env = ORT_ENV
            .get_or_init(|| {
                let builder = if let Some(ref dylib) = config.dylib_path {
                    ort::init_from(dylib).map_err(|e| {
                        format!("failed to load ONNX Runtime from {}: {e}", dylib.display())
                    })?
                } else {
                    ort::init()
                };
                builder
                    .with_name("fishao-hud-rs")
                    .build()
                    .map_err(|e| format!("failed to build ORT environment: {e}"))
            })
            .as_ref()
            .map_err(Clone::clone)?;

        let session = Session::builder(env)
            .map_err(|e| format!("ORT session builder error: {e}"))?
            .with_optimization_level(GraphOptimizationLevel::Level3)
            .map_err(|e| format!("ORT optimization level error: {e}"))?
            .with_intra_threads(config.intra_threads)
            .map_err(|e| format!("ORT intra_threads error: {e}"))?
            .commit_from_file(&config.model_path)
            .map_err(|e| {
                format!(
                    "failed to load ONNX model {}: {e}",
                    config.model_path.display()
                )
            })?;

        let meta = session
            .metadata()
            .map_err(|e| format!("ORT metadata error: {e}"))?;
        let raw_chars = meta
            .custom("character")
            .ok_or_else(|| "ONNX model missing custom metadata key 'character'".to_owned())?;
        drop(meta);

        // RapidOCR CTCLabelDecode layout: ['blank'] + lines + [' ']
        let mut charset = Vec::with_capacity(6625);
        charset.push(String::new()); // index 0 = CTC blank
        for line in raw_chars.lines() {
            charset.push(line.trim_end_matches('\r').to_owned());
        }
        charset.push(" ".to_owned());

        let input_name = session
            .inputs()
            .first()
            .map(|i| i.name().to_owned())
            .unwrap_or_else(|| "x".to_owned());

        Ok(Self {
            session: Mutex::new(session),
            charset,
            input_name,
            catalog,
            config,
        })
    }

    pub fn from_paths<P: AsRef<Path>>(
        model_path: P,
        dylib_path: Option<P>,
        catalog: CatalogMatcher,
    ) -> Result<Self, String> {
        let mut cfg = OrtOcrConfig::new(model_path.as_ref().to_path_buf());
        if let Some(p) = dylib_path {
            cfg.dylib_path = Some(p.as_ref().to_path_buf());
        }
        Self::new(cfg, catalog)
    }

    /// Preprocess and recognize a single text strip, returning `(text, mean_conf)`.
    pub fn recognize_line(&self, img: &RgbImage) -> Result<(String, f32), String> {
        let res = self.recognize_lines(std::slice::from_ref(img))?;
        Ok(res.into_iter().next().unwrap_or_default())
    }

    /// Batched recognition-only pass matching `RapidOCR` `TextRecognizer.__call__`.
    pub fn recognize_lines(&self, images: &[RgbImage]) -> Result<Vec<(String, f32)>, String> {
        if images.is_empty() {
            return Ok(Vec::new());
        }
        let mut indices: Vec<usize> = (0..images.len()).collect();
        indices.sort_by(|&a, &b| {
            let ra = images[a].width as f32 / images[a].height.max(1) as f32;
            let rb = images[b].width as f32 / images[b].height.max(1) as f32;
            ra.total_cmp(&rb)
        });

        let mut results = vec![(String::new(), 0.0f32); images.len()];
        let batch_num = self.config.batch_size.max(1);
        let mut session = self
            .session
            .lock()
            .map_err(|_| "ORT session mutex poisoned".to_owned())?;

        for chunk in indices.chunks(batch_num) {
            let mut max_wh = 0.0f32;
            for &idx in chunk {
                let im = &images[idx];
                if im.height > 0 && im.width > 0 {
                    let wh = im.width as f32 / im.height as f32;
                    if wh > max_wh {
                        max_wh = wh;
                    }
                }
            }
            if max_wh <= 0.0 {
                continue;
            }
            let target_w = ((REC_IMG_HEIGHT as f32 * max_wh).floor() as u32).max(1);
            let mut batch =
                Array4::<f32>::zeros((chunk.len(), 3, REC_IMG_HEIGHT as usize, target_w as usize));

            for (b_idx, &img_idx) in chunk.iter().enumerate() {
                let im = &images[img_idx];
                if im.is_empty() {
                    continue;
                }
                let ratio = im.width as f32 / im.height as f32;
                let resized_w = ((REC_IMG_HEIGHT as f32 * ratio).ceil() as u32).clamp(1, target_w);
                let resized = im.resize_bilinear(resized_w, REC_IMG_HEIGHT);
                for y in 0..REC_IMG_HEIGHT as usize {
                    for x in 0..resized_w as usize {
                        let off = (y * resized_w as usize + x) * 3;
                        // RapidOCR feeds BGR order into PP-OCRv3.
                        let r = resized.data[off] as f32;
                        let g = resized.data[off + 1] as f32;
                        let b = resized.data[off + 2] as f32;
                        batch[[b_idx, 0, y, x]] = (b / 255.0 - 0.5) / 0.5;
                        batch[[b_idx, 1, y, x]] = (g / 255.0 - 0.5) / 0.5;
                        batch[[b_idx, 2, y, x]] = (r / 255.0 - 0.5) / 0.5;
                    }
                }
            }

            let tensor =
                Tensor::from_array(batch).map_err(|e| format!("ORT input tensor error: {e}"))?;
            let outputs = session
                .run(ort::inputs![self.input_name.as_str() => tensor])
                .map_err(|e| format!("ORT inference error: {e}"))?;
            let preds = outputs[0]
                .try_extract_array::<f32>()
                .map_err(|e| format!("ORT output extract error: {e}"))?;
            let shape = preds.shape();
            if shape.len() != 3 {
                return Err(format!("unexpected PP-OCRv3 output shape: {shape:?}"));
            }
            let seq_len = shape[1];
            let num_cls = shape[2];

            for (b_idx, &img_idx) in chunk.iter().enumerate() {
                let mut text = String::new();
                let mut conf_sum = 0.0f32;
                let mut conf_cnt = 0usize;
                let mut prev_idx = usize::MAX;

                for t in 0..seq_len {
                    let mut best_c = 0usize;
                    let mut best_p = f32::NEG_INFINITY;
                    for c in 0..num_cls {
                        let p = preds[[b_idx, t, c]];
                        if p > best_p {
                            best_p = p;
                            best_c = c;
                        }
                    }
                    if best_c != 0 && best_c != prev_idx {
                        if let Some(ch) = self.charset.get(best_c) {
                            text.push_str(ch);
                        }
                        conf_sum += best_p;
                        conf_cnt += 1;
                    }
                    prev_idx = best_c;
                }
                let mean_conf = if conf_cnt > 0 {
                    conf_sum / conf_cnt as f32
                } else {
                    0.0
                };
                results[img_idx] = (text, mean_conf);
            }
        }

        Ok(results)
    }

    pub fn read_price(&self, price_crop: &RgbImage) -> Option<u32> {
        let masked = orange_price_mask(price_crop);
        let (text, _) = self.recognize_line(&masked).ok()?;
        extract_price_from_text(&text)
    }
}

impl FishRecognizer for OrtOcrRecognizer {
    fn name(&self) -> &'static str {
        if self.config.use_yellow_mask {
            "ort-ppocrv3-masked"
        } else {
            "ort-ppocrv3-raw"
        }
    }

    fn recognize_rows(&self, frame: &RgbImage, rows: &[DetectedRow]) -> Vec<RowPrediction> {
        let crops: Vec<RgbImage> = rows
            .iter()
            .map(|r| {
                let raw = frame.crop(r.name_rect);
                if self.config.use_yellow_mask {
                    soft_rgb_yellow_with_params_wrap(&raw, self.config.yellow_params)
                } else {
                    raw
                }
            })
            .collect();

        let ocr_out = self
            .recognize_lines(&crops)
            .unwrap_or_else(|_| vec![(String::new(), 0.0); rows.len()]);

        rows.iter()
            .zip(ocr_out)
            .map(|(row, (raw_text, conf))| {
                let (name_part, count, shiny) = parse_name_and_count(&raw_text);
                let fish_id = self.catalog.match_name(&name_part);
                RowPrediction {
                    row_index: row.index,
                    fish_id,
                    raw_text,
                    confidence: conf,
                    count,
                    shiny,
                    price: None,
                }
            })
            .collect()
    }
}

#[inline]
fn soft_rgb_yellow_with_params_wrap(raw: &RgbImage, params: YellowMaskParams) -> RgbImage {
    let _ = soft_rgb_yellow;
    crate::shop::text_mask::soft_rgb_yellow_with_params(raw, params)
}
