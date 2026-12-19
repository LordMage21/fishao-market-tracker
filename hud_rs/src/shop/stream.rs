//! JSON-lines live HUD stream daemon (`--hud-stream`).
//!
//! Captures frames (or replays a single image via `--replay`), runs pure-Rust
//! `detect_shop_geometry` + `FMD2` `IconMatcher`, enriches every row from
//! `fishao.sqlite3` (`fish_hud_metrics`), and writes single-line JSON events
//! to stdout. Shuts down cleanly when stdin closes (parent exits) or on signal.

use std::io::{self, Read, Write};
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Condvar, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use serde::Serialize;

use crate::capture::{
    create_platform_capture_backend, CaptureBackend, CaptureConfig, FileReplayBackend, Frame,
};
use crate::shop::db::{compute_live_score, FishHudDb};
use crate::shop::icon_matcher::{IconMatcher, IconMatcherRecognizer};
use crate::shop::segment::detect_shop_geometry;
use crate::shop::text_mask::RgbImage;
use crate::shop::FishRecognizer;

/// Configuration for [`run_hud_stream`].
#[derive(Debug, Clone)]
pub struct StreamConfig {
    pub db_path: PathBuf,
    pub descriptors_path: PathBuf,
    pub replay_path: Option<PathBuf>,
    pub capture_config: CaptureConfig,
    pub fps: u32,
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
    pub live_price: Option<i64>,
    pub count: Option<u32>,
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

/// Analyze one RGB frame against the `FMD2` icon matcher and SQLite metrics.
pub fn analyze_frame_to_event(
    img: &RgbImage,
    matcher: &IconMatcher,
    db: &FishHudDb,
    meta: &FrameMeta,
) -> FrameEvent {
    let Some(geom) = detect_shop_geometry(img) else {
        return FrameEvent {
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
        };
    };

    let recognizer = IconMatcherRecognizer::new(matcher.clone());
    let preds = recognizer.recognize_rows(img, &geom.rows);
    let mut out_rows = Vec::with_capacity(geom.rows.len());

    for (row, pred) in geom.rows.iter().zip(preds) {
        let rect = [row.rect.x, row.rect.y, row.rect.width, row.rect.height];
        let fish_id = pred.fish_id.unwrap_or(0);
        let shiny = pred.shiny;
        let live_price = pred.price.map(i64::from);

        let (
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
        ) = if fish_id != 0 {
            if let Some(m) = db.get(fish_id, shiny) {
                let (score, tone) = compute_live_score(live_price, m);
                (
                    m.name_cs.clone(),
                    m.name_en.clone(),
                    m.today_price,
                    m.observed_low,
                    m.observed_high,
                    m.typical_price,
                    m.custom_low,
                    m.custom_high,
                    m.sale_target,
                    score,
                    tone,
                )
            } else {
                (
                    String::new(),
                    String::new(),
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    None,
                    "neutral".to_owned(),
                )
            }
        } else {
            (
                String::new(),
                String::new(),
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                None,
                "neutral".to_owned(),
            )
        };

        out_rows.push(StreamRow {
            row_index: row.index,
            rect,
            fish_id,
            name_cs,
            name_en,
            shiny,
            confidence: pred.confidence,
            live_price,
            count: pred.count,
            today_price,
            observed_low,
            observed_high,
            typical_price,
            custom_low,
            custom_high,
            sale_target,
            sale_score,
            sale_score_tone,
        });
    }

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
    }
}

/// Fast 24×16 grid FNV-1a hash for skipping duplicate frames without full recognition.
fn hash_rgb_grid(img: &RgbImage) -> u64 {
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

fn spawn_stdin_eof_watcher(stop: Arc<AtomicBool>) {
    let _ = thread::Builder::new()
        .name("hud-stdin-watch".into())
        .spawn(move || {
            let mut stdin = io::stdin();
            let mut buf = [0u8; 64];
            loop {
                match stdin.read(&mut buf) {
                    Ok(0) | Err(_) => {
                        stop.store(true, Ordering::SeqCst);
                        break;
                    }
                    Ok(_) => {
                        // Parent may write keepalives; ignore until EOF.
                    }
                }
            }
        });
}

#[derive(Default)]
struct StreamShared {
    ready: bool,
    failed: bool,
    error_msg: Option<String>,
    latest_frame: Option<Frame>,
    frame_seq: u64,
}

/// Run the `--hud-stream` JSON-lines daemon (or single-shot `--replay` stream).
pub fn run_hud_stream(cfg: StreamConfig) -> Result<ExitCode, String> {
    let stdout = io::stdout();
    let mut out = stdout.lock();

    let mut db = FishHudDb::open(&cfg.db_path)?;
    let matcher = IconMatcher::from_fmd2_file(&cfg.descriptors_path)?;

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
                descriptors: matcher.len(),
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
        let event = analyze_frame_to_event(&img, &matcher, &db, &meta);
        emit_json_line(&mut out, &event)?;
        return Ok(ExitCode::SUCCESS);
    }

    SIGNAL_STOP.store(false, Ordering::SeqCst);
    install_signal_handlers();
    let stop = Arc::new(AtomicBool::new(false));
    spawn_stdin_eof_watcher(Arc::clone(&stop));

    let mut capture_cfg = cfg.capture_config.clone();
    capture_cfg.max_fps = cfg.fps.clamp(1, 30);

    let mut backend = create_platform_capture_backend(capture_cfg)
        .map_err(|e| format!("no capture backend available: {e}"))?;
    let info = backend.info();
    emit_json_line(
        &mut out,
        &StatusEvent {
            kind: "status",
            backend: &info.name,
            active_mode: info.active_mode.as_str(),
            warning: info.mode_warning.as_deref(),
            db_fish: db.fish_count(),
            descriptors: matcher.len(),
        },
    )?;

    let shared = Arc::new((Mutex::new(StreamShared::default()), Condvar::new()));
    let shared_ready = Arc::clone(&shared);
    let shared_frame = Arc::clone(&shared);
    let shared_err = Arc::clone(&shared);

    backend
        .start(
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
        )
        .map_err(|e| format!("failed to start capture: {e}"))?;

    // Wait for capture readiness (portal dialog on Wayland may take user interaction).
    let wait_deadline = Instant::now() + Duration::from_secs(90);
    loop {
        if stop.load(Ordering::SeqCst) || SIGNAL_STOP.load(Ordering::SeqCst) {
            backend.stop();
            return Ok(ExitCode::SUCCESS);
        }
        let (mu, cv) = &*shared;
        let guard = mu.lock().map_err(|_| "mutex poisoned".to_owned())?;
        if guard.failed {
            let msg = guard.error_msg.clone().unwrap_or_default();
            drop(guard);
            backend.stop();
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
            return Err("timed out waiting for capture to become ready".to_owned());
        }
        let _ = cv.wait_timeout(guard, Duration::from_millis(100));
    }

    let is_push = backend.is_push_streaming();
    let period = Duration::from_micros(1_000_000 / u64::from(cfg.fps.clamp(1, 30)));
    let mut last_seq = 0u64;
    let mut last_hash: Option<u64> = None;
    let mut last_emit_json = String::new();
    let mut last_db_check = Instant::now();
    let mut last_img_meta: Option<(RgbImage, FrameMeta)> = None;

    while !stop.load(Ordering::SeqCst) && !SIGNAL_STOP.load(Ordering::SeqCst) {
        let loop_start = Instant::now();

        let mut db_reloaded = false;
        if last_db_check.elapsed() >= Duration::from_millis(250) {
            last_db_check = Instant::now();
            if let Ok(true) = db.reload_if_changed() {
                db_reloaded = true;
            }
        }

        let next_frame: Option<Frame> = if is_push {
            let (mu, cv) = &*shared;
            let guard = mu.lock().map_err(|_| "mutex poisoned".to_owned())?;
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
            if guard.frame_seq != last_seq {
                let frame = guard.latest_frame.clone();
                last_seq = guard.frame_seq;
                frame
            } else {
                let _ = cv.wait_timeout(guard, Duration::from_millis(100));
                None
            }
        } else {
            match backend.grab_frame() {
                Ok(f) if !f.is_empty() => Some(f),
                _ => None,
            }
        };

        let to_analyze = if let Some(frame) = next_frame {
            let meta = FrameMeta::from_frame(&frame);
            let img = RgbImage::from_frame_view(&frame.view());
            let hash = hash_rgb_grid(&img);
            if Some(hash) == last_hash && !db_reloaded {
                None
            } else {
                last_hash = Some(hash);
                last_img_meta = Some((img.clone(), meta.clone()));
                Some((img, meta))
            }
        } else if db_reloaded {
            last_img_meta.clone()
        } else {
            None
        };

        if let Some((img, meta)) = to_analyze {
            let event = analyze_frame_to_event(&img, &matcher, &db, &meta);
            let json =
                serde_json::to_string(&event).map_err(|e| format!("JSON serialize failed: {e}"))?;
            if json != last_emit_json || db_reloaded {
                if writeln!(out, "{json}").is_err() || out.flush().is_err() {
                    // Downstream pipe closed; exit cleanly.
                    break;
                }
                last_emit_json = json;
            }
        }

        if !is_push {
            let elapsed = loop_start.elapsed();
            if elapsed < period {
                thread::sleep(period - elapsed);
            }
        }
    }

    backend.stop();
    Ok(ExitCode::SUCCESS)
}
