//! JSON-lines live HUD stream daemon (`--hud-stream`).
//!
//! Captures frames (or replays a single image via `--replay`), runs pure-Rust
//! `detect_shop_geometry` + `FMD3` `IconMatcher`, enriches every row from
//! `fishao.sqlite3` (`fish_hud_metrics`), and writes single-line JSON events
//! to stdout. Shuts down cleanly when stdin closes (parent exits) or on signal.

use std::io::{self, BufRead, BufReader, Write};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde::Serialize;

use crate::capture::{
    create_platform_capture_backend, write_frame_png, CaptureBackend, CaptureConfig, CaptureMode,
    FileReplayBackend, Frame, FrameView, PixelFormat, Rect,
};
use crate::overlay::layout::{compute_overlay_placement, overlay_footprint_rects};
use crate::overlay::render::{composite_over_rgb, HudRenderer};
use crate::overlay::{
    create_platform_overlay_backend, HudLang, HudStyle, OverlayBackend, OverlayCanvas, OverlayRow,
};
use crate::shop::db::FishHudDb;
use crate::shop::icon_matcher::IconMatcher;
use crate::shop::image::RgbImage;
use crate::shop::recognizer::{FishMatch, FishRecognizer, RecognitionMode};
use crate::shop::segment::{detect_shop_geometry, ShopGeometry};

/// Configuration for [`run_hud_stream`].
#[derive(Debug, Clone)]
pub struct StreamConfig {
    pub db_path: PathBuf,
    pub descriptors_path: Option<PathBuf>,
    pub recognition_mode: RecognitionMode,
    pub replay_path: Option<PathBuf>,
    pub capture_config: CaptureConfig,
    pub fps: u32,
    pub native_overlay: bool,
    pub style: HudStyle,
    pub opacity: u8,
    pub lang: HudLang,
    pub render_preview: Option<PathBuf>,
}

/// Live control command accepted as a JSON line on stdin during `--hud-stream`.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ControlCommand {
    SetStyle(HudStyle),
    SetOpacity(u8),
    SetLang(HudLang),
    Quit,
}

/// Parse a single JSON control line from stdin.
///
/// Returns `None` for empty, malformed, or unrecognized commands so the daemon
/// can ignore keepalives and bad input without interrupting the stream.
pub fn parse_control_command(line: &str) -> Option<ControlCommand> {
    let trimmed = line.trim();
    if trimmed.is_empty() {
        return None;
    }
    let value: serde_json::Value = serde_json::from_str(trimmed).ok()?;
    match value.get("cmd")?.as_str()? {
        "set_style" => {
            let raw = value.get("style")?.as_str()?;
            HudStyle::parse(raw).map(ControlCommand::SetStyle)
        }
        "set_opacity" => {
            let raw = value.get("opacity")?.as_i64()?;
            Some(ControlCommand::SetOpacity(raw.clamp(30, 100) as u8))
        }
        "set_lang" => {
            let raw = value.get("lang")?.as_str()?;
            match raw.trim().to_ascii_lowercase().as_str() {
                "cs" => Some(ControlCommand::SetLang(HudLang::Cs)),
                "en" => Some(ControlCommand::SetLang(HudLang::En)),
                _ => None,
            }
        }
        "quit" => Some(ControlCommand::Quit),
        _ => None,
    }
}

/// Frame coordinate metadata emitted alongside shop recognition results.
#[derive(Debug, Clone, Default)]
pub struct FrameMeta {
    pub frame_width: u32,
    pub frame_height: u32,
    pub origin_x: i32,
    pub origin_y: i32,
    pub dpr: f32,
    pub monitor_x: Option<i32>,
    pub monitor_y: Option<i32>,
    pub monitor_name: String,
}

impl FrameMeta {
    pub fn from_frame(frame: &Frame) -> Self {
        Self {
            frame_width: frame.width,
            frame_height: frame.height,
            origin_x: frame.origin_x,
            origin_y: frame.origin_y,
            dpr: if frame.dpr > 0.0 { frame.dpr } else { 1.0 },
            monitor_x: if frame.has_monitor_origin {
                Some(frame.monitor_origin_x)
            } else {
                None
            },
            monitor_y: if frame.has_monitor_origin {
                Some(frame.monitor_origin_y)
            } else {
                None
            },
            monitor_name: frame.monitor_name.clone(),
        }
    }
}

#[derive(Debug, Serialize)]
struct StatusEvent<'a> {
    #[serde(rename = "type")]
    kind: &'static str,
    backend: &'a str,
    active_mode: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    warning: Option<&'a str>,
    db_fish: usize,
    descriptors: usize,
    recognition: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    overlay_backend: Option<&'a str>,
}

#[derive(Debug, Serialize)]
struct ErrorEvent<'a> {
    #[serde(rename = "type")]
    kind: &'static str,
    message: &'a str,
}

#[derive(Debug, Serialize, Clone)]
pub struct StreamRow {
    pub row_index: usize,
    pub rect: [i32; 4],
    pub fish_id: u16,
    pub name_cs: String,
    pub name_en: String,
    pub shiny: bool,
    pub confidence: f32,
    pub observed_low: Option<i64>,
    pub observed_high: Option<i64>,
    pub typical_price: Option<f64>,
    pub custom_low: Option<i64>,
    pub custom_high: Option<i64>,
    pub sale_score: Option<f64>,
    pub sale_score_tone: String,
}

#[derive(Debug, Serialize, Clone)]
pub struct FrameEvent {
    #[serde(rename = "type")]
    pub kind: &'static str,
    pub shop_open: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub frame: Option<[i32; 4]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub list_box: Option<[i32; 4]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub title_box: Option<[i32; 4]>,
    pub frame_width: u32,
    pub frame_height: u32,
    pub origin_x: i32,
    pub origin_y: i32,
    pub dpr: f32,
    pub monitor_x: Option<i32>,
    pub monitor_y: Option<i32>,
    pub monitor_name: String,
    pub rows: Vec<StreamRow>,
}

/// Small fixed-capacity cache for recently recognized row crops.
///
/// Scrolling by 1 row or clicking quantity `+/-` leaves most rows untouched;
/// caching `(crop_hash, width, height) -> Option<FishMatch>` skips redundant
/// recognition for unchanged rows in both icon and name modes.
#[derive(Debug, Default)]
struct RowRecognitionCache {
    entries: Vec<(u64, i32, i32, Option<FishMatch>)>,
}

impl RowRecognitionCache {
    const MAX_ENTRIES: usize = 16;

    fn clear(&mut self) {
        self.entries.clear();
    }

    fn get(&self, key: (u64, i32, i32)) -> Option<Option<FishMatch>> {
        self.entries
            .iter()
            .rev()
            .find(|&&(h, w, hh, _)| h == key.0 && w == key.1 && hh == key.2)
            .map(|&(_, _, _, m)| m)
    }

    fn insert(&mut self, key: (u64, i32, i32), value: Option<FishMatch>) {
        if let Some(pos) = self
            .entries
            .iter()
            .position(|&(h, w, hh, _)| h == key.0 && w == key.1 && hh == key.2)
        {
            self.entries.remove(pos);
        } else if self.entries.len() >= Self::MAX_ENTRIES {
            self.entries.remove(0);
        }
        self.entries.push((key.0, key.1, key.2, value));
    }
}

/// Fast FNV-1a hash of a rectangular region sampled every 2 pixels.
fn hash_rect_rgb(img: &RgbImage, rect: Rect) -> (u64, i32, i32) {
    const FNV_OFFSET: u64 = 0xcbf29ce484222325;
    const FNV_PRIME: u64 = 0x100000001b3;
    let iw = img.width as i64;
    let ih = img.height as i64;
    let x0 = (rect.x as i64).clamp(0, iw) as u32;
    let y0 = (rect.y as i64).clamp(0, ih) as u32;
    let x1 = rect.right().clamp(x0 as i64, iw) as u32;
    let y1 = rect.bottom().clamp(y0 as i64, ih) as u32;
    let cw = (x1 - x0) as i32;
    let ch = (y1 - y0) as i32;
    let mut h = FNV_OFFSET;
    let mut feed = |b: u8| {
        h ^= u64::from(b);
        h = h.wrapping_mul(FNV_PRIME);
    };
    let mut y = y0;
    while y < y1 {
        let mut x = x0;
        while x < x1 {
            let px = img.pixel(x, y);
            feed(px[0]);
            feed(px[1]);
            feed(px[2]);
            x += 2;
        }
        y += 2;
    }
    (h, cw, ch)
}

/// Find the leftmost X where an active overlay footprint overlaps `name_rect`.
fn occluded_from_x_for_row(name_rect: Rect, footprints: &[Rect]) -> Option<i32> {
    let mut min_x: Option<i32> = None;
    for f in footprints {
        if f.is_empty() {
            continue;
        }
        let v_overlap = (f.y as i64) < name_rect.bottom() && f.bottom() > (name_rect.y as i64);
        let h_overlap = (f.x as i64) < name_rect.right() && f.right() > (name_rect.x as i64);
        if v_overlap && h_overlap {
            let ox = f.x.max(name_rect.x);
            min_x = Some(min_x.map_or(ox, |cur| cur.min(ox)));
        }
    }
    min_x
}

fn enrich_row(
    row_index: usize,
    rect: [i32; 4],
    matched: Option<FishMatch>,
    db: &FishHudDb,
) -> StreamRow {
    let fish_id = matched.map_or(0, |m| m.fish_id);
    let shiny = matched.is_some_and(|m| m.shiny);
    let confidence = matched.map_or(0.0, |m| m.confidence);

    let metric = if fish_id != 0 {
        db.get(fish_id, shiny)
    } else {
        None
    };
    let (
        name_cs,
        name_en,
        observed_low,
        observed_high,
        typical_price,
        custom_low,
        custom_high,
        sale_score,
        sale_score_tone,
    ) = match metric {
        Some(m) => (
            m.name_cs.clone(),
            m.name_en.clone(),
            m.observed_low,
            m.observed_high,
            m.typical_price,
            m.custom_low,
            m.custom_high,
            m.sale_score,
            m.sale_score_tone.clone(),
        ),
        None => (
            String::new(),
            String::new(),
            None,
            None,
            None,
            None,
            None,
            None,
            "neutral".to_owned(),
        ),
    };

    StreamRow {
        row_index,
        rect,
        fish_id,
        name_cs,
        name_en,
        shiny,
        confidence,
        observed_low,
        observed_high,
        typical_price,
        custom_low,
        custom_high,
        sale_score,
        sale_score_tone,
    }
}

/// Re-enrich already recognized rows after a price-only DB reload without re-scanning pixels.
fn refresh_event_metrics(event: &mut FrameEvent, db: &FishHudDb) {
    for row in &mut event.rows {
        if row.fish_id == 0 {
            continue;
        }
        let matched = Some(FishMatch {
            fish_id: row.fish_id,
            shiny: row.shiny,
            confidence: row.confidence,
        });
        *row = enrich_row(row.row_index, row.rect, matched, db);
    }
}

fn analyze_frame_internal(
    img: &RgbImage,
    recognizer: &FishRecognizer,
    db: &FishHudDb,
    meta: &FrameMeta,
    overlay_footprints: &[Rect],
    mut cache: Option<&mut RowRecognitionCache>,
) -> (FrameEvent, Option<ShopGeometry>) {
    let Some(geom) = detect_shop_geometry(img) else {
        return (
            FrameEvent {
                kind: "frame",
                shop_open: false,
                frame: None,
                list_box: None,
                title_box: None,
                frame_width: meta.frame_width,
                frame_height: meta.frame_height,
                origin_x: meta.origin_x,
                origin_y: meta.origin_y,
                dpr: meta.dpr,
                monitor_x: meta.monitor_x,
                monitor_y: meta.monitor_y,
                monitor_name: meta.monitor_name.clone(),
                rows: Vec::new(),
            },
            None,
        );
    };

    let mut out_rows = Vec::with_capacity(geom.rows.len());

    for row in &geom.rows {
        let rect = [row.rect.x, row.rect.y, row.rect.width, row.rect.height];
        let occluded_from_x = match recognizer {
            FishRecognizer::Names(_) => occluded_from_x_for_row(row.name_rect, overlay_footprints),
            FishRecognizer::Icons(_) => None,
        };
        let roi = match recognizer {
            FishRecognizer::Icons(_) => row.icon_rect,
            FishRecognizer::Names(_) => {
                let mut r = row.name_rect;
                if let Some(ox) = occluded_from_x {
                    if ox < r.right() as i32 {
                        r.width = (ox - r.x).max(0);
                    }
                }
                r
            }
        };
        let matched = if let Some(ref mut c) = cache {
            let key = hash_rect_rgb(img, roi);
            if let Some(hit) = c.get(key) {
                hit
            } else {
                let res = recognizer.recognize_row(img, row, occluded_from_x);
                c.insert(key, res);
                res
            }
        } else {
            recognizer.recognize_row(img, row, occluded_from_x)
        };

        out_rows.push(enrich_row(row.index, rect, matched, db));
    }

    (
        FrameEvent {
            kind: "frame",
            shop_open: true,
            frame: Some([
                geom.frame.x,
                geom.frame.y,
                geom.frame.width,
                geom.frame.height,
            ]),
            list_box: Some([
                geom.list_box.x,
                geom.list_box.y,
                geom.list_box.width,
                geom.list_box.height,
            ]),
            title_box: Some([
                geom.title_box.x,
                geom.title_box.y,
                geom.title_box.width,
                geom.title_box.height,
            ]),
            frame_width: meta.frame_width,
            frame_height: meta.frame_height,
            origin_x: meta.origin_x,
            origin_y: meta.origin_y,
            dpr: meta.dpr,
            monitor_x: meta.monitor_x,
            monitor_y: meta.monitor_y,
            monitor_name: meta.monitor_name.clone(),
            rows: out_rows,
        },
        Some(geom),
    )
}

/// Analyze one RGB frame using any active [`FishRecognizer`] (icons or names).
pub fn analyze_frame_with_recognizer(
    img: &RgbImage,
    recognizer: &FishRecognizer,
    db: &FishHudDb,
    meta: &FrameMeta,
) -> (FrameEvent, Option<ShopGeometry>) {
    analyze_frame_internal(img, recognizer, db, meta, &[], None)
}

/// Analyze one RGB frame and return both the JSON event and detected shop geometry (`FMD3` icons).
pub fn analyze_frame_with_geom(
    img: &RgbImage,
    matcher: &IconMatcher,
    db: &FishHudDb,
    meta: &FrameMeta,
) -> (FrameEvent, Option<ShopGeometry>) {
    let Some(geom) = detect_shop_geometry(img) else {
        return (
            FrameEvent {
                kind: "frame",
                shop_open: false,
                frame: None,
                list_box: None,
                title_box: None,
                frame_width: meta.frame_width,
                frame_height: meta.frame_height,
                origin_x: meta.origin_x,
                origin_y: meta.origin_y,
                dpr: meta.dpr,
                monitor_x: meta.monitor_x,
                monitor_y: meta.monitor_y,
                monitor_name: meta.monitor_name.clone(),
                rows: Vec::new(),
            },
            None,
        );
    };

    let mut out_rows = Vec::with_capacity(geom.rows.len());
    for row in &geom.rows {
        let rect = [row.rect.x, row.rect.y, row.rect.width, row.rect.height];
        let slot = img.crop(row.icon_rect);
        let matched = matcher
            .match_shop_slot(&slot, 1)
            .into_iter()
            .next()
            .map(|m| FishMatch {
                fish_id: m.fish_id,
                shiny: false,
                confidence: m.confidence,
            });
        out_rows.push(enrich_row(row.index, rect, matched, db));
    }

    (
        FrameEvent {
            kind: "frame",
            shop_open: true,
            frame: Some([
                geom.frame.x,
                geom.frame.y,
                geom.frame.width,
                geom.frame.height,
            ]),
            list_box: Some([
                geom.list_box.x,
                geom.list_box.y,
                geom.list_box.width,
                geom.list_box.height,
            ]),
            title_box: Some([
                geom.title_box.x,
                geom.title_box.y,
                geom.title_box.width,
                geom.title_box.height,
            ]),
            frame_width: meta.frame_width,
            frame_height: meta.frame_height,
            origin_x: meta.origin_x,
            origin_y: meta.origin_y,
            dpr: meta.dpr,
            monitor_x: meta.monitor_x,
            monitor_y: meta.monitor_y,
            monitor_name: meta.monitor_name.clone(),
            rows: out_rows,
        },
        Some(geom),
    )
}

/// Analyze one RGB frame against the `FMD3` icon matcher and SQLite metrics.
pub fn analyze_frame_to_event(
    img: &RgbImage,
    matcher: &IconMatcher,
    db: &FishHudDb,
    meta: &FrameMeta,
) -> FrameEvent {
    analyze_frame_with_geom(img, matcher, db, meta).0
}

fn build_overlay_rows(
    event_rows: &[StreamRow],
    geom: &ShopGeometry,
    lang: HudLang,
) -> Vec<OverlayRow> {
    event_rows
        .iter()
        .zip(geom.rows.iter())
        .map(|(row, det)| HudRenderer::build_overlay_row(row, det.icon_rect, lang))
        .collect()
}

fn write_rgb_png(img: &RgbImage, path: &Path) -> Result<(), String> {
    let view = FrameView {
        data: &img.data,
        width: img.width,
        height: img.height,
        stride: img.width as usize * 3,
        format: PixelFormat::Rgb8,
        origin_x: 0,
        origin_y: 0,
        has_monitor_origin: false,
        monitor_origin_x: 0,
        monitor_origin_y: 0,
        monitor_name: "",
        dpr: 1.0,
        seq: 0,
        captured_at_sec: 0.0,
    };
    write_frame_png(&view, path).map_err(|e| format!("failed to save preview PNG: {e}"))
}

/// Fast 24×16 grid FNV-1a hash for skipping duplicate frames without full recognition.
///
/// Sample points falling inside `ignore_rects` are skipped so in-shop monitor-mode
/// overlays do not trigger self-induced frame hash churn.
fn hash_rgb_grid(img: &RgbImage, ignore_rects: &[Rect]) -> u64 {
    const FNV_OFFSET: u64 = 0xcbf29ce484222325;
    const FNV_PRIME: u64 = 0x100000001b3;
    let mut h = FNV_OFFSET;
    let feed = |h: &mut u64, byte: u8| {
        *h ^= u64::from(byte);
        *h = h.wrapping_mul(FNV_PRIME);
    };
    for v in img.width.to_le_bytes() {
        feed(&mut h, v);
    }
    for v in img.height.to_le_bytes() {
        feed(&mut h, v);
    }
    if img.width == 0 || img.height == 0 {
        return h;
    }
    let cols = 24u32.min(img.width);
    let rows = 16u32.min(img.height);
    for gy in 0..rows {
        let y = (gy * img.height) / rows;
        for gx in 0..cols {
            let x = (gx * img.width) / cols;
            if ignore_rects
                .iter()
                .any(|r| r.contains(x as i32, y as i32))
            {
                continue;
            }
            let px = img.pixel(x, y);
            feed(&mut h, px[0]);
            feed(&mut h, px[1]);
            feed(&mut h, px[2]);
        }
    }
    h
}

fn emit_json_line<T: Serialize>(writer: &mut impl Write, event: &T) -> Result<(), String> {
    let line = serde_json::to_string(event).map_err(|e| format!("JSON serialize failed: {e}"))?;
    writeln!(writer, "{line}").map_err(|e| format!("stdout write failed: {e}"))?;
    writer
        .flush()
        .map_err(|e| format!("stdout flush failed: {e}"))?;
    Ok(())
}

static SIGNAL_STOP: AtomicBool = AtomicBool::new(false);

#[cfg(target_os = "linux")]
extern "C" fn handle_stop_signal(_sig: libc::c_int) {
    SIGNAL_STOP.store(true, Ordering::SeqCst);
}

#[cfg(target_os = "linux")]
fn install_signal_handlers() {
    unsafe {
        libc::signal(
            libc::SIGINT,
            handle_stop_signal as *const () as libc::sighandler_t,
        );
        libc::signal(
            libc::SIGTERM,
            handle_stop_signal as *const () as libc::sighandler_t,
        );
    }
}

#[cfg(not(target_os = "linux"))]
fn install_signal_handlers() {}

fn spawn_stdin_command_watcher(
    stop: Arc<AtomicBool>,
    shared: Arc<(Mutex<StreamShared>, Condvar)>,
) {
    let _ = thread::Builder::new()
        .name("hud-stdin-watch".into())
        .spawn(move || {
            let stdin = io::stdin();
            let reader = BufReader::new(stdin.lock());
            for line in reader.lines() {
                let Ok(line) = line else {
                    break;
                };
                if let Some(cmd) = parse_control_command(&line) {
                    let (mu, cv) = &*shared;
                    match cmd {
                        ControlCommand::SetStyle(style) => {
                            if let Ok(mut st) = mu.lock() {
                                if st.style != style {
                                    st.style = style;
                                    st.settings_dirty = true;
                                }
                            }
                            cv.notify_all();
                        }
                        ControlCommand::SetOpacity(opacity) => {
                            if let Ok(mut st) = mu.lock() {
                                if st.opacity != opacity {
                                    st.opacity = opacity;
                                    st.settings_dirty = true;
                                }
                            }
                            cv.notify_all();
                        }
                        ControlCommand::SetLang(lang) => {
                            if let Ok(mut st) = mu.lock() {
                                if st.lang != lang {
                                    st.lang = lang;
                                    st.settings_dirty = true;
                                }
                            }
                            cv.notify_all();
                        }
                        ControlCommand::Quit => {
                            break;
                        }
                    }
                }
            }
            stop.store(true, Ordering::SeqCst);
            let (_, cv) = &*shared;
            cv.notify_all();
        });
}

struct StreamShared {
    ready: bool,
    failed: bool,
    error_msg: Option<String>,
    latest_frame: Option<Frame>,
    frame_seq: u64,
    style: HudStyle,
    opacity: u8,
    lang: HudLang,
    settings_dirty: bool,
}

impl StreamShared {
    fn new(style: HudStyle, opacity: u8, lang: HudLang) -> Self {
        Self {
            ready: false,
            failed: false,
            error_msg: None,
            latest_frame: None,
            frame_seq: 0,
            style,
            opacity,
            lang,
            settings_dirty: false,
        }
    }
}

/// Run the `--hud-stream` JSON-lines daemon (or single-shot `--replay` stream).
pub fn run_hud_stream(cfg: StreamConfig) -> Result<ExitCode, String> {
    let stdout = io::stdout();
    let mut out = stdout.lock();

    let mut db = FishHudDb::open(&cfg.db_path)?;
    let mut recognizer =
        FishRecognizer::build(cfg.recognition_mode, cfg.descriptors_path.as_deref(), &db)?;
    let initial_opacity = cfg.opacity.clamp(30, 100);

    if let Some(ref replay_path) = cfg.replay_path {
        let mut backend = FileReplayBackend::from_image_file(replay_path)
            .map_err(|e| format!("replay error: {e}"))?;
        let info = backend.info();
        emit_json_line(
            &mut out,
            &StatusEvent {
                kind: "status",
                backend: &info.name,
                active_mode: info.active_mode.as_str(),
                warning: info.mode_warning.as_deref(),
                db_fish: db.fish_count(),
                descriptors: recognizer.descriptor_count(),
                recognition: recognizer.mode_name(),
                overlay_backend: None,
            },
        )?;
        backend
            .start(None, None, None)
            .map_err(|e| format!("failed to start replay backend: {e}"))?;
        let frame = backend
            .grab_frame()
            .map_err(|e| format!("failed to read replay frame: {e}"))?;
        backend.stop();
        let meta = FrameMeta::from_frame(&frame);
        let img = RgbImage::from_frame_view(&frame.view());
        let (event, geom_opt) = analyze_frame_with_recognizer(&img, &recognizer, &db, &meta);

        if let Some(ref preview_path) = cfg.render_preview {
            let preview_img = if let Some(ref geom) = geom_opt {
                let renderer = HudRenderer::new();
                let mut canvas = OverlayCanvas::new(0, 0);
                let placement = compute_overlay_placement(geom, &meta, cfg.style);
                let overlay_rows = build_overlay_rows(&event.rows, geom, cfg.lang);
                renderer.render(
                    &mut canvas,
                    placement,
                    geom,
                    &overlay_rows,
                    Some(&img),
                    cfg.style,
                    cfg.lang,
                    initial_opacity as f32 / 100.0,
                );
                composite_over_rgb(
                    &img,
                    &canvas,
                    placement.x - meta.origin_x,
                    placement.y - meta.origin_y,
                )
            } else {
                img.clone()
            };
            write_rgb_png(&preview_img, preview_path)?;
        }

        emit_json_line(&mut out, &event)?;
        return Ok(ExitCode::SUCCESS);
    }

    SIGNAL_STOP.store(false, Ordering::SeqCst);
    install_signal_handlers();
    let stop = Arc::new(AtomicBool::new(false));
    let shared = Arc::new((
        Mutex::new(StreamShared::new(cfg.style, initial_opacity, cfg.lang)),
        Condvar::new(),
    ));
    spawn_stdin_command_watcher(Arc::clone(&stop), Arc::clone(&shared));

    let eff_fps = cfg.fps.clamp(1, 60);
    let mut capture_cfg = cfg.capture_config.clone();
    capture_cfg.max_fps = eff_fps;

    let mut overlay: Option<Box<dyn OverlayBackend>> = if cfg.native_overlay {
        match create_platform_overlay_backend() {
            Ok(b) => Some(b),
            Err(err) => {
                eprintln!("native overlay unavailable, falling back to JSON stream: {err}");
                None
            }
        }
    } else {
        None
    };
    let overlay_name = overlay.as_deref().map(OverlayBackend::name);

    let mut backend = match create_platform_capture_backend(capture_cfg) {
        Ok(b) => b,
        Err(e) => {
            if let Some(ref mut ov) = overlay {
                ov.close();
            }
            return Err(format!("no capture backend available: {e}"));
        }
    };
    let info = backend.info();
    emit_json_line(
        &mut out,
        &StatusEvent {
            kind: "status",
            backend: &info.name,
            active_mode: info.active_mode.as_str(),
            warning: info.mode_warning.as_deref(),
            db_fish: db.fish_count(),
            descriptors: recognizer.descriptor_count(),
            recognition: recognizer.mode_name(),
            overlay_backend: overlay_name,
        },
    )?;

    let shared_ready = Arc::clone(&shared);
    let shared_frame = Arc::clone(&shared);
    let shared_err = Arc::clone(&shared);

    if let Err(e) = backend.start(
        Some(Box::new(move || {
            let (mu, cv) = &*shared_ready;
            if let Ok(mut st) = mu.lock() {
                st.ready = true;
            }
            cv.notify_all();
        })),
        Some(Box::new(move |fv| {
            if fv.is_empty() {
                return;
            }
            if let Ok(frame) = Frame::from_view_rgb24(fv) {
                let (mu, cv) = &*shared_frame;
                if let Ok(mut st) = mu.lock() {
                    st.frame_seq = st.frame_seq.wrapping_add(1);
                    st.latest_frame = Some(frame);
                }
                cv.notify_all();
            }
        })),
        Some(Box::new(move |err| {
            let (mu, cv) = &*shared_err;
            if let Ok(mut st) = mu.lock() {
                st.failed = true;
                st.error_msg = Some(err.to_string());
            }
            cv.notify_all();
        })),
    ) {
        if let Some(ref mut ov) = overlay {
            ov.close();
        }
        return Err(format!("failed to start capture: {e}"));
    }

    // Wait for capture readiness (portal dialog on Wayland may take user interaction).
    let wait_deadline = Instant::now() + Duration::from_secs(90);
    loop {
        if stop.load(Ordering::SeqCst) || SIGNAL_STOP.load(Ordering::SeqCst) {
            backend.stop();
            if let Some(ref mut ov) = overlay {
                ov.close();
            }
            return Ok(ExitCode::SUCCESS);
        }
        let (mu, cv) = &*shared;
        let guard = mu.lock().map_err(|_| "mutex poisoned".to_owned())?;
        if guard.failed {
            let msg = guard.error_msg.clone().unwrap_or_default();
            drop(guard);
            backend.stop();
            if let Some(ref mut ov) = overlay {
                ov.close();
            }
            let _ = emit_json_line(
                &mut out,
                &ErrorEvent {
                    kind: "error",
                    message: &msg,
                },
            );
            return Err(format!("capture error: {msg}"));
        }
        if guard.ready {
            break;
        }
        if Instant::now() >= wait_deadline {
            drop(guard);
            backend.stop();
            if let Some(ref mut ov) = overlay {
                ov.close();
            }
            return Err("timed out waiting for capture to become ready".to_owned());
        }
        let _ = cv.wait_timeout(guard, Duration::from_millis(100));
    }

    let renderer = overlay.as_ref().map(|_| HudRenderer::new());
    let mut canvas = OverlayCanvas::new(0, 0);
    let is_push = backend.is_push_streaming();
    let period = Duration::from_micros(1_000_000 / u64::from(eff_fps));
    let mut last_seq = 0u64;
    let mut last_hash: Option<u64> = None;
    let mut last_emit_json = String::new();
    let mut last_db_check = Instant::now();
    let mut last_img_meta: Option<(RgbImage, FrameMeta)> = None;
    let mut last_event_geom: Option<(FrameEvent, Option<ShopGeometry>)> = None;
    let mut row_cache = RowRecognitionCache::default();
    let mut active_overlay_footprints: Vec<Rect> = Vec::new();
    let mut cur_style = cfg.style;
    let mut cur_opacity = initial_opacity;
    let mut cur_lang = cfg.lang;

    while !stop.load(Ordering::SeqCst) && !SIGNAL_STOP.load(Ordering::SeqCst) {
        let loop_start = Instant::now();

        let mut db_reloaded = false;
        let mut catalog_changed = false;
        if last_db_check.elapsed() >= Duration::from_millis(250) {
            last_db_check = Instant::now();
            if let Ok(true) = db.reload_if_changed() {
                db_reloaded = true;
                if let Ok(true) = recognizer.sync_catalog_if_needed(&db) {
                    catalog_changed = true;
                    row_cache.clear();
                }
            }
        }

        let mut settings_dirty = false;
        let prev_style = cur_style;
        let next_frame: Option<Frame> = if is_push {
            let (mu, cv) = &*shared;
            let mut guard = mu.lock().map_err(|_| "mutex poisoned".to_owned())?;
            if guard.failed {
                let msg = guard.error_msg.clone().unwrap_or_default();
                drop(guard);
                let _ = emit_json_line(
                    &mut out,
                    &ErrorEvent {
                        kind: "error",
                        message: &msg,
                    },
                );
                break;
            }
            if guard.settings_dirty {
                cur_style = guard.style;
                cur_opacity = guard.opacity;
                cur_lang = guard.lang;
                guard.settings_dirty = false;
                settings_dirty = true;
            }
            if guard.frame_seq != last_seq {
                let frame = guard.latest_frame.take();
                last_seq = guard.frame_seq;
                frame
            } else if settings_dirty || db_reloaded {
                None
            } else {
                let _ = cv.wait_timeout(guard, Duration::from_millis(100));
                None
            }
        } else {
            {
                let (mu, _) = &*shared;
                if let Ok(mut guard) = mu.lock() {
                    if guard.settings_dirty {
                        cur_style = guard.style;
                        cur_opacity = guard.opacity;
                        cur_lang = guard.lang;
                        guard.settings_dirty = false;
                        settings_dirty = true;
                    }
                }
            }
            match backend.grab_frame() {
                Ok(f) if !f.is_empty() => Some(f),
                _ => None,
            }
        };

        let is_monitor_mode = backend.active_mode() == CaptureMode::Monitor;
        if settings_dirty && cur_style != prev_style {
            // Recompute cached hash under the new style's footprint when we have
            // the last clean frame, avoiding a spurious re-analysis on contaminated pixels.
            last_hash = if overlay.is_some() && is_monitor_mode {
                if let (Some((ref img, ref meta)), Some((_, Some(ref geom)))) =
                    (&last_img_meta, &last_event_geom)
                {
                    let mask = if cur_style.is_in_shop_overlay() {
                        overlay_footprint_rects(cur_style, geom, meta.dpr)
                    } else {
                        Vec::new()
                    };
                    Some(hash_rgb_grid(img, &mask))
                } else {
                    None
                }
            } else {
                None
            };
        }

        let to_analyze = if let Some(frame) = next_frame {
            let meta = FrameMeta::from_frame(&frame);
            let img = RgbImage::from_frame_view(&frame.view());
            let ignore_rects = if overlay.is_some()
                && cur_style.is_in_shop_overlay()
                && is_monitor_mode
            {
                last_event_geom
                    .as_ref()
                    .and_then(|(_, g)| g.as_ref())
                    .map(|g| overlay_footprint_rects(cur_style, g, meta.dpr))
                    .unwrap_or_default()
            } else {
                Vec::new()
            };
            let hash = hash_rgb_grid(&img, &ignore_rects);
            if Some(hash) == last_hash && !catalog_changed {
                None
            } else {
                last_hash = Some(hash);
                last_img_meta = Some((img.clone(), meta.clone()));
                Some((img, meta))
            }
        } else if catalog_changed {
            last_img_meta.clone()
        } else {
            None
        };

        let mut analyzed_new = false;
        if let Some((img, meta)) = to_analyze {
            let footprints = if is_monitor_mode && overlay.is_some() {
                active_overlay_footprints.as_slice()
            } else {
                &[]
            };
            let (event, geom_opt) = analyze_frame_internal(
                &img,
                &recognizer,
                &db,
                &meta,
                footprints,
                Some(&mut row_cache),
            );
            // Re-hash under the newly detected geometry's overlay footprint so the
            // very next Monitor-mode frame (which contains our overlay) matches!
            if overlay.is_some() && cur_style.is_in_shop_overlay() && is_monitor_mode {
                if let Some(ref geom) = geom_opt {
                    let mask = overlay_footprint_rects(cur_style, geom, meta.dpr);
                    last_hash = Some(hash_rgb_grid(&img, &mask));
                }
            }
            let json =
                serde_json::to_string(&event).map_err(|e| format!("JSON serialize failed: {e}"))?;
            if json != last_emit_json || db_reloaded {
                if writeln!(out, "{json}").is_err() || out.flush().is_err() {
                    // Downstream pipe closed; exit cleanly.
                    break;
                }
                last_emit_json = json;
            }
            last_event_geom = Some((event, geom_opt));
            analyzed_new = true;
        } else if db_reloaded {
            // Price/estimate-only DB update: refresh row metrics in place without re-scanning pixels.
            if let Some((ref mut event, _)) = last_event_geom {
                refresh_event_metrics(event, &db);
                let json = serde_json::to_string(event)
                    .map_err(|e| format!("JSON serialize failed: {e}"))?;
                if writeln!(out, "{json}").is_err() || out.flush().is_err() {
                    break;
                }
                last_emit_json = json;
            }
        }

        if (analyzed_new || db_reloaded || settings_dirty) && overlay.is_some() {
            if let (Some(ref mut ov), Some(ref rend)) = (&mut overlay, &renderer) {
                if let Some((ref event, ref geom_opt)) = last_event_geom {
                    if event.shop_open {
                        if let (Some(ref geom), Some((ref img, ref meta))) =
                            (geom_opt, &last_img_meta)
                        {
                            let placement = compute_overlay_placement(geom, meta, cur_style);
                            let overlay_rows = build_overlay_rows(&event.rows, geom, cur_lang);
                            rend.render(
                                &mut canvas,
                                placement,
                                geom,
                                &overlay_rows,
                                Some(img),
                                cur_style,
                                cur_lang,
                                cur_opacity as f32 / 100.0,
                            );
                            if let Err(err) = ov.present(placement, &canvas) {
                                eprintln!("overlay present failed: {err}");
                                active_overlay_footprints.clear();
                            } else if is_monitor_mode && cur_style.is_in_shop_overlay() {
                                active_overlay_footprints =
                                    overlay_footprint_rects(cur_style, geom, meta.dpr);
                            } else {
                                active_overlay_footprints.clear();
                            }
                        } else {
                            active_overlay_footprints.clear();
                            if let Err(err) = ov.hide() {
                                eprintln!("overlay hide failed: {err}");
                            }
                        }
                    } else {
                        active_overlay_footprints.clear();
                        if let Err(err) = ov.hide() {
                            eprintln!("overlay hide failed: {err}");
                        }
                    }
                }
            }
        }

        if !is_push {
            let elapsed = loop_start.elapsed();
            if elapsed < period {
                let (mu, cv) = &*shared;
                if let Ok(guard) = mu.lock() {
                    if !guard.settings_dirty && !stop.load(Ordering::SeqCst) {
                        let _ = cv.wait_timeout(guard, period - elapsed);
                    }
                }
            }
        }
    }

    backend.stop();
    if let Some(ref mut ov) = overlay {
        ov.close();
    }
    Ok(ExitCode::SUCCESS)
}
