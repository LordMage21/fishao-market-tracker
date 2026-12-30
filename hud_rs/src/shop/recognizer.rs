//! Unified single-mode fish recognizer (`IconMatcher` OR `NameMatcher`, never both).
//!
//! Ensures the HUD runs strictly one recognition engine per session:
//! - [`RecognitionMode::Icons`]: uses `FMD3` visual descriptors from an external asset pack.
//! - [`RecognitionMode::Names`]: uses pure-Rust baseline-aligned name matching over `FishHudDb`.
//! - [`RecognitionMode::Auto`]: resolves to `Icons` when a descriptors path is supplied,
//!   otherwise `Names`.

use std::path::Path;

use crate::shop::db::FishHudDb;
use crate::shop::icon_matcher::IconMatcher;
use crate::shop::image::RgbImage;
use crate::shop::name_matcher::NameMatcher;
use crate::shop::segment::DetectedRow;

/// Requested recognition strategy passed via CLI / Python bridge.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum RecognitionMode {
    #[default]
    Auto,
    Icons,
    Names,
}

impl RecognitionMode {
    pub fn parse(raw: &str) -> Option<Self> {
        match raw.trim().to_ascii_lowercase().as_str() {
            "auto" => Some(Self::Auto),
            "icon" | "icons" => Some(Self::Icons),
            "name" | "names" => Some(Self::Names),
            _ => None,
        }
    }

    pub fn as_str(self) -> &'static str {
        match self {
            Self::Auto => "auto",
            Self::Icons => "icons",
            Self::Names => "names",
        }
    }
}

/// Unified row recognition result emitted by [`FishRecognizer`].
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct FishMatch {
    pub fish_id: u16,
    /// Reserved for future shiny-fish detection once in-shop visual/text cues are confirmed.
    pub shiny: bool,
    pub confidence: f32,
}

/// Placeholder hook for future shiny-fish detection in shop rows.
///
/// Keeping shiny detection isolated here ensures neither `IconMatcher` nor
/// `NameMatcher` nor `stream.rs` needs architectural changes once we know how
/// shiny fish are visually or textually marked in the in-game shop dialog.
#[inline]
pub fn detect_shiny_row(_img: &RgbImage, _row: &DetectedRow) -> bool {
    false
}

/// Active fish recognizer: strictly ONE of `Icons` or `Names`.
pub enum FishRecognizer {
    Icons(IconMatcher),
    Names(NameMatcher),
}

impl FishRecognizer {
    /// Construct the single active recognizer for this session.
    ///
    /// Never initializes both engines simultaneously.
    pub fn build(
        mode: RecognitionMode,
        descriptors_path: Option<&Path>,
        db: &FishHudDb,
    ) -> Result<Self, String> {
        match mode {
            RecognitionMode::Icons => {
                let path = descriptors_path.ok_or_else(|| {
                    "icon recognition requested, but no --descriptors path was provided".to_owned()
                })?;
                Ok(Self::Icons(IconMatcher::from_fmd3_file(path)?))
            }
            RecognitionMode::Names => {
                let names = db.catalog_names();
                let fp = db.catalog_names_fingerprint();
                Ok(Self::Names(NameMatcher::from_catalog(&names, fp)?))
            }
            RecognitionMode::Auto => {
                if let Some(path) = descriptors_path {
                    Ok(Self::Icons(IconMatcher::from_fmd3_file(path)?))
                } else {
                    let names = db.catalog_names();
                    let fp = db.catalog_names_fingerprint();
                    Ok(Self::Names(NameMatcher::from_catalog(&names, fp)?))
                }
            }
        }
    }

    /// Wire name reported in `StatusEvent.recognition` (`"icons"` or `"names"`).
    pub fn mode_name(&self) -> &'static str {
        match self {
            Self::Icons(_) => "icons",
            Self::Names(_) => "names",
        }
    }

    /// Number of loaded FMD3 descriptors (0 when running in `Names` mode).
    pub fn descriptor_count(&self) -> usize {
        match self {
            Self::Icons(m) => m.len(),
            Self::Names(_) => 0,
        }
    }

    /// Refresh catalog word templates if running in `Names` mode and catalog names changed.
    pub fn sync_catalog_if_needed(&mut self, db: &FishHudDb) -> Result<bool, String> {
        let Self::Names(matcher) = self else {
            return Ok(false);
        };
        let fp = db.catalog_names_fingerprint();
        if fp == matcher.fingerprint() {
            return Ok(false);
        }
        let names = db.catalog_names();
        *matcher = NameMatcher::from_catalog(&names, fp)?;
        Ok(true)
    }

    /// Recognize one segmented shop row.
    ///
    /// `occluded_from_x` is only used in `Names` mode when an active Monitor-mode
    /// `InlinePills` overlay may overlap the right tail of the name text.
    pub fn recognize_row(
        &self,
        img: &RgbImage,
        row: &DetectedRow,
        occluded_from_x: Option<i32>,
    ) -> Option<FishMatch> {
        let shiny = detect_shiny_row(img, row);
        match self {
            Self::Icons(matcher) => {
                let slot = img.crop(row.icon_rect);
                let best = matcher.match_shop_slot(&slot, 1).into_iter().next()?;
                Some(FishMatch {
                    fish_id: best.fish_id,
                    shiny,
                    confidence: best.confidence,
                })
            }
            Self::Names(matcher) => {
                let best = matcher.match_name_rect(img, row.name_rect, occluded_from_x)?;
                Some(FishMatch {
                    fish_id: best.fish_id,
                    shiny,
                    confidence: best.confidence,
                })
            }
        }
    }
}
