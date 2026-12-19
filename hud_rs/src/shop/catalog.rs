//! Bilingual fish catalog loader and `rapidfuzz` fuzzy name matcher.
//!
//! Mirrors the normalization and thresholds of `fishao_market/shop/ocr.py`:
//! - NFKD diacritic folding + lowercase
//! - Exact match (spaced or compact)
//! - Fuzzy Indel ratio: `best >= 0.78 && (best >= 0.90 || best - second >= 0.04)`

use std::collections::{HashMap, HashSet};
use std::fs;
use std::path::Path;

use rapidfuzz::distance::indel;
use serde::Deserialize;
use unicode_normalization::char::is_combining_mark;
use unicode_normalization::UnicodeNormalization;

/// One fish entry in the bilingual catalog.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct CatalogEntry {
    pub id: u16,
    pub name_cs: String,
    pub name_en: String,
}

#[derive(Deserialize)]
struct SeedFile {
    catalog: Vec<(u16, String, String)>,
}

/// Fold case and strip combining diacritical marks using Unicode NFKD.
///
/// Matches `fishao_market.store.normalize()` (`unicodedata.normalize("NFKD", text.casefold())`).
pub fn normalize_name(text: &str) -> String {
    let mut out = String::with_capacity(text.len());
    for ch in text.chars() {
        for lower in ch.to_lowercase() {
            for decomp in lower.nfd() {
                if !is_combining_mark(decomp) {
                    out.push(decomp);
                }
            }
        }
    }
    // Use full NFKD for compatibility characters as well (e.g. ligatures / fullwidth).
    out.nfkd().filter(|&c| !is_combining_mark(c)).collect()
}

fn strip_edge_punctuation(s: &str) -> &str {
    s.trim_matches(|c: char| !c.is_ascii_alphanumeric())
}

/// Result of a catalog match attempt.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct MatchResult {
    pub fish_id: u16,
    pub score: f64,
    pub second_score: f64,
    pub exact: bool,
}

/// Bilingual CS/EN catalog matcher backed by `rapidfuzz` Indel similarity.
#[derive(Debug, Clone)]
pub struct CatalogMatcher {
    entries: Vec<CatalogEntry>,
    by_id: HashMap<u16, usize>,
    exact: HashMap<String, u16>,
    exact_compact: HashMap<String, u16>,
    candidates: Vec<(String, String, u16)>,
}

impl CatalogMatcher {
    /// Load all fish from `fishao_market/seed.json`.
    pub fn from_seed_json<P: AsRef<Path>>(path: P) -> Result<Self, String> {
        let raw = fs::read_to_string(path.as_ref())
            .map_err(|e| format!("failed to read {}: {e}", path.as_ref().display()))?;
        Self::from_seed_json_str(&raw)
    }

    /// Parse a `seed.json` payload directly.
    pub fn from_seed_json_str(json: &str) -> Result<Self, String> {
        let seed: SeedFile =
            serde_json::from_str(json).map_err(|e| format!("invalid seed.json: {e}"))?;
        let entries = seed
            .catalog
            .into_iter()
            .map(|(id, name_cs, name_en)| CatalogEntry {
                id,
                name_cs,
                name_en,
            })
            .collect();
        Ok(Self::new(entries))
    }

    /// Build a matcher from an in-memory list of catalog entries.
    pub fn new(entries: Vec<CatalogEntry>) -> Self {
        let mut by_id = HashMap::with_capacity(entries.len());
        let mut exact = HashMap::with_capacity(entries.len() * 2);
        let mut exact_compact = HashMap::with_capacity(entries.len() * 2);
        let mut seen = HashSet::with_capacity(entries.len() * 2);
        let mut candidates = Vec::with_capacity(entries.len() * 2);

        for (idx, fish) in entries.iter().enumerate() {
            by_id.insert(fish.id, idx);
            for raw in [fish.name_en.as_str(), fish.name_cs.as_str()] {
                let key = normalize_name(raw);
                if key.is_empty() {
                    continue;
                }
                let compact = key.replace(' ', "");
                exact.entry(key.clone()).or_insert(fish.id);
                if !compact.is_empty() {
                    exact_compact.entry(compact.clone()).or_insert(fish.id);
                }
                if seen.insert((key.clone(), fish.id)) {
                    candidates.push((key, compact, fish.id));
                }
            }
        }

        Self {
            entries,
            by_id,
            exact,
            exact_compact,
            candidates,
        }
    }

    pub fn entries(&self) -> &[CatalogEntry] {
        &self.entries
    }

    pub fn len(&self) -> usize {
        self.entries.len()
    }

    pub fn is_empty(&self) -> bool {
        self.entries.is_empty()
    }

    pub fn get(&self, fish_id: u16) -> Option<&CatalogEntry> {
        self.by_id.get(&fish_id).map(|&idx| &self.entries[idx])
    }

    /// Match a raw OCR string against CS and EN fish names.
    ///
    /// Returns the winning `fish_id` if it clears the same threshold as Python's
    /// `FishMatcher`: `best >= 0.78 && (best >= 0.90 || best - second >= 0.04)`.
    pub fn match_name(&self, raw_name: &str) -> Option<u16> {
        self.match_detailed(raw_name).map(|m| m.fish_id)
    }

    /// Match a raw OCR string and return the score details.
    pub fn match_detailed(&self, raw_name: &str) -> Option<MatchResult> {
        let normalized = normalize_name(raw_name);
        let key = strip_edge_punctuation(&normalized);
        if key.len() < 2 {
            return None;
        }
        if let Some(&fid) = self.exact.get(key) {
            return Some(MatchResult {
                fish_id: fid,
                score: 1.0,
                second_score: 0.0,
                exact: true,
            });
        }
        let compact = key.replace(' ', "");
        if compact.len() >= 3 {
            if let Some(&fid) = self.exact_compact.get(&compact) {
                return Some(MatchResult {
                    fish_id: fid,
                    score: 1.0,
                    second_score: 0.0,
                    exact: true,
                });
            }
        }

        let mut best_by_fish: HashMap<u16, f64> = HashMap::new();
        for (cand, cand_compact, fid) in &self.candidates {
            let mut score = indel::normalized_similarity(key.chars(), cand.chars());
            if !cand_compact.is_empty() && !compact.is_empty() {
                let cs = indel::normalized_similarity(compact.chars(), cand_compact.chars());
                if cs > score {
                    score = cs;
                }
            }
            let entry = best_by_fish.entry(*fid).or_insert(-1.0);
            if score > *entry {
                *entry = score;
            }
        }

        let mut best_id: Option<u16> = None;
        let mut best_score = 0.0f64;
        let mut second_score = 0.0f64;
        for (fid, score) in best_by_fish {
            if score > best_score {
                if best_id != Some(fid) {
                    second_score = best_score;
                }
                best_score = score;
                best_id = Some(fid);
            } else if best_id != Some(fid) && score > second_score {
                second_score = score;
            }
        }

        let fish_id = best_id?;
        if best_score >= 0.78 && (best_score >= 0.90 || best_score - second_score >= 0.04) {
            Some(MatchResult {
                fish_id,
                score: best_score,
                second_score,
                exact: false,
            })
        } else {
            None
        }
    }
}
