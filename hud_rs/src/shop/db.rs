//! Read-only SQLite reader for `fishao.sqlite3` and materialized `fish_hud_metrics`.

use std::collections::HashMap;
use std::fs;
use std::path::{Path, PathBuf};
use std::time::{Duration, SystemTime};

use rusqlite::{Connection, OpenFlags};

/// Threshold matching `fishao_market/ui/strings.py` (`SALE_HIGH_THRESHOLD`).
pub const SALE_HIGH_THRESHOLD: f64 = 90.0;
/// Threshold matching `fishao_market/shop/analyzer.py` (`overlay_tier == "mid"`).
pub const SALE_MID_THRESHOLD: f64 = 65.0;

/// Classify a 0..100 sale score matching Python's `hud_score_tone`.
pub fn score_tone(score: Option<f64>) -> &'static str {
    match score {
        None => "neutral",
        Some(s) if s >= SALE_HIGH_THRESHOLD => "good",
        Some(s) if s >= SALE_MID_THRESHOLD => "mid",
        Some(_) => "low",
    }
}

/// One fish variant's catalog names plus precomputed pricing metrics from `fish_hud_metrics`.
#[derive(Debug, Clone, PartialEq)]
pub struct FishHudMetric {
    pub fish_id: u16,
    pub shiny: bool,
    pub name_cs: String,
    pub name_en: String,
    pub today_price: Option<i64>,
    pub observed_low: Option<i64>,
    pub observed_high: Option<i64>,
    pub typical_price: Option<f64>,
    pub custom_low: Option<i64>,
    pub custom_high: Option<i64>,
    pub sale_target: Option<f64>,
    pub sale_score: Option<f64>,
    pub sale_score_tone: String,
}

/// Compute live profitability inside the normalized sale band matching Python's `Fish.sale_score`.
///
/// The band runs from `min(observed_low, custom_low)` (0 %) to `sale_target` (100 %);
/// a zero-width/point band scores 100 % only for offers at or above `sale_target`.
/// Falls back to the DB's precomputed `sale_score` & `sale_score_tone` when
/// `live_price` is unavailable or `sale_target` is missing/non-positive.
pub fn compute_live_score(
    live_price: Option<i64>,
    metric: &FishHudMetric,
) -> (Option<f64>, String) {
    if let (Some(price), Some(target)) = (live_price, metric.sale_target) {
        if target > 0.0 {
            let floor = match (metric.observed_low, metric.custom_low) {
                (Some(obs), Some(cust)) => Some(obs.min(cust) as f64),
                (Some(obs), None) => Some(obs as f64),
                (None, Some(cust)) => Some(cust as f64),
                (None, None) => None,
            };
            let score = match floor {
                Some(f) if target > f => {
                    (100.0 * (price as f64 - f) / (target - f)).clamp(0.0, 100.0)
                }
                // A point band (or missing floor) has no width: only >= target is 100 %.
                _ => {
                    if (price as f64) >= target {
                        100.0
                    } else {
                        0.0
                    }
                }
            };
            return (Some(score), score_tone(Some(score)).to_owned());
        }
    }
    (metric.sale_score, metric.sale_score_tone.clone())
}

/// Read-only handle to `fishao.sqlite3` with `PRAGMA data_version` + mtime hot reload.
pub struct FishHudDb {
    path: PathBuf,
    conn: Connection,
    data_version: i64,
    db_mtime: Option<SystemTime>,
    wal_mtime: Option<SystemTime>,
    normal: HashMap<u16, FishHudMetric>,
    shiny: HashMap<u16, FishHudMetric>,
}

fn file_mtime(path: &Path) -> Option<SystemTime> {
    fs::metadata(path).ok()?.modified().ok()
}

fn wal_path(db_path: &Path) -> PathBuf {
    let mut os = db_path.as_os_str().to_os_string();
    os.push("-wal");
    PathBuf::from(os)
}

impl FishHudDb {
    /// Open `fishao.sqlite3` in read-only mode (`SQLITE_OPEN_READ_ONLY | SQLITE_OPEN_NO_MUTEX`).
    pub fn open<P: AsRef<Path>>(path: P) -> Result<Self, String> {
        let path_buf = path.as_ref().to_path_buf();
        let flags = OpenFlags::SQLITE_OPEN_READ_ONLY | OpenFlags::SQLITE_OPEN_NO_MUTEX;
        let conn = Connection::open_with_flags(&path_buf, flags)
            .map_err(|e| format!("failed to open SQLite DB {}: {e}", path_buf.display()))?;
        conn.busy_timeout(Duration::from_millis(200))
            .map_err(|e| format!("failed to set SQLite busy_timeout: {e}"))?;

        let mut db = Self {
            path: path_buf,
            conn,
            data_version: -1,
            db_mtime: None,
            wal_mtime: None,
            normal: HashMap::new(),
            shiny: HashMap::new(),
        };
        db.reload_all()?;
        Ok(db)
    }

    /// Re-read metrics if another connection committed changes (`PRAGMA data_version` or mtime).
    pub fn reload_if_changed(&mut self) -> Result<bool, String> {
        let current_version: i64 = self
            .conn
            .query_row("PRAGMA data_version", [], |row| row.get(0))
            .unwrap_or(self.data_version);
        let cur_db_mtime = file_mtime(&self.path);
        let cur_wal_mtime = file_mtime(&wal_path(&self.path));

        if current_version == self.data_version
            && cur_db_mtime == self.db_mtime
            && cur_wal_mtime == self.wal_mtime
        {
            return Ok(false);
        }
        self.reload_all()?;
        Ok(true)
    }

    /// Force a full read of `catalog` joined with `fish_hud_metrics`.
    pub fn reload_all(&mut self) -> Result<(), String> {
        let has_metrics: bool = self
            .conn
            .query_row(
                "SELECT EXISTS(SELECT 1 FROM sqlite_master WHERE type='table' AND name='fish_hud_metrics')",
                [],
                |row| row.get(0),
            )
            .map_err(|e| format!("failed to inspect SQLite schema: {e}"))?;

        let mut normal = HashMap::new();
        let mut shiny = HashMap::new();

        if has_metrics {
            let mut stmt = self
                .conn
                .prepare(
                    "SELECT c.id, c.name_cs, c.name_en, m.shiny, \
                            m.today_price, m.observed_low, m.observed_high, m.typical_price, \
                            m.custom_low, m.custom_high, m.sale_target, m.sale_score, \
                            COALESCE(m.sale_score_tone, 'neutral') \
                     FROM catalog c \
                     LEFT JOIN fish_hud_metrics m ON m.fish_id = c.id",
                )
                .map_err(|e| format!("failed to prepare fish_hud_metrics query: {e}"))?;

            let rows = stmt
                .query_map([], |row| {
                    let raw_id: i64 = row.get(0)?;
                    let fish_id = u16::try_from(raw_id).unwrap_or(0);
                    let name_cs: String = row.get(1)?;
                    let name_en: String = row.get(2)?;
                    let shiny_opt: Option<i64> = row.get(3)?;
                    let today_price: Option<i64> = row.get(4)?;
                    let observed_low: Option<i64> = row.get(5)?;
                    let observed_high: Option<i64> = row.get(6)?;
                    let typical_price: Option<f64> = row.get(7)?;
                    let custom_low: Option<i64> = row.get(8)?;
                    let custom_high: Option<i64> = row.get(9)?;
                    let sale_target: Option<f64> = row.get(10)?;
                    let sale_score: Option<f64> = row.get(11)?;
                    let sale_score_tone: String = row.get(12)?;
                    Ok((
                        shiny_opt,
                        FishHudMetric {
                            fish_id,
                            shiny: shiny_opt == Some(1),
                            name_cs,
                            name_en,
                            today_price,
                            observed_low,
                            observed_high,
                            typical_price,
                            custom_low,
                            custom_high,
                            sale_target,
                            sale_score,
                            sale_score_tone,
                        },
                    ))
                })
                .map_err(|e| format!("failed to query fish_hud_metrics: {e}"))?;

            for item in rows {
                let (shiny_opt, metric) =
                    item.map_err(|e| format!("failed to decode fish_hud_metrics row: {e}"))?;
                if metric.fish_id == 0 {
                    continue;
                }
                match shiny_opt {
                    Some(1) => {
                        shiny.insert(metric.fish_id, metric);
                    }
                    Some(0) => {
                        normal.insert(metric.fish_id, metric);
                    }
                    _ => {
                        let mut shiny_placeholder = metric.clone();
                        shiny_placeholder.shiny = true;
                        normal.entry(metric.fish_id).or_insert(metric);
                        shiny
                            .entry(shiny_placeholder.fish_id)
                            .or_insert(shiny_placeholder);
                    }
                }
            }
        } else {
            // Backward-compatible fallback for older DBs before migration.
            let mut stmt = self
                .conn
                .prepare("SELECT id, name_cs, name_en FROM catalog")
                .map_err(|e| format!("failed to prepare catalog query: {e}"))?;
            let rows = stmt
                .query_map([], |row| {
                    let raw_id: i64 = row.get(0)?;
                    let fish_id = u16::try_from(raw_id).unwrap_or(0);
                    let name_cs: String = row.get(1)?;
                    let name_en: String = row.get(2)?;
                    Ok((fish_id, name_cs, name_en))
                })
                .map_err(|e| format!("failed to query catalog: {e}"))?;
            for item in rows {
                let (fish_id, name_cs, name_en) =
                    item.map_err(|e| format!("failed to decode catalog row: {e}"))?;
                if fish_id == 0 {
                    continue;
                }
                let base = FishHudMetric {
                    fish_id,
                    shiny: false,
                    name_cs,
                    name_en,
                    today_price: None,
                    observed_low: None,
                    observed_high: None,
                    typical_price: None,
                    custom_low: None,
                    custom_high: None,
                    sale_target: None,
                    sale_score: None,
                    sale_score_tone: "neutral".to_owned(),
                };
                let mut shiny_base = base.clone();
                shiny_base.shiny = true;
                normal.insert(fish_id, base);
                shiny.insert(fish_id, shiny_base);
            }
        }

        self.data_version = self
            .conn
            .query_row("PRAGMA data_version", [], |row| row.get(0))
            .unwrap_or(0);
        self.db_mtime = file_mtime(&self.path);
        self.wal_mtime = file_mtime(&wal_path(&self.path));
        self.normal = normal;
        self.shiny = shiny;
        Ok(())
    }

    /// Look up metrics for one fish ID and variant.
    pub fn get(&self, fish_id: u16, is_shiny: bool) -> Option<&FishHudMetric> {
        if is_shiny {
            self.shiny
                .get(&fish_id)
                .or_else(|| self.normal.get(&fish_id))
        } else {
            self.normal.get(&fish_id)
        }
    }

    /// Number of unique normal catalog fish loaded.
    pub fn fish_count(&self) -> usize {
        self.normal.len()
    }

    /// Path to the opened SQLite file.
    pub fn path(&self) -> &Path {
        &self.path
    }
}
