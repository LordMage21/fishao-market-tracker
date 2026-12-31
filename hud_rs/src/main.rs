//! Diagnostic CLI for testing FISHAO Market Rust screen capture backends.

use std::env;
use std::path::PathBuf;
use std::process::ExitCode;
use std::sync::{Arc, Condvar, Mutex};
use std::thread;
use std::time::{Duration, Instant};

use fishao_hud::{
    capture::{monotonic_seconds, write_frame_png, write_frame_ppm},
    create_platform_capture_backend, run_hud_stream, CaptureBackend, CaptureConfig, CaptureMode,
    FileReplayBackend, FishHudDb, FishRecognizer, GameWindowInfo, HudLang, HudStyle, PixelFormat,
    RecognitionMode, StreamConfig,
};

struct CliArgs {
    mode_info: bool,
    mode_live: bool,
    mode_stream: bool,
    reset_selection: bool,
    benchmark: Option<PathBuf>,
    db_path: Option<PathBuf>,
    descriptors_path: Option<PathBuf>,
    recognition_mode: RecognitionMode,
    fps_override: Option<u32>,
    duration_sec: u64,
    save_ppm: Option<PathBuf>,
    save_png: Option<PathBuf>,
    replay: Option<PathBuf>,
    native_overlay: bool,
    style: HudStyle,
    opacity: u8,
    lang: HudLang,
    render_preview: Option<PathBuf>,
    config: CaptureConfig,
}

fn print_usage(prog: &str) {
    println!(
        "Usage: {prog} [options]\n\
         \x20 --info                  Print backend info and current FISHAO game state.\n\
         \x20 --live                  Run live screen capture benchmark.\n\
         \x20 --hud-stream            Run live JSON-lines HUD daemon (SQLite + icons or names).\n\
         \x20 --db <sqlite-path>      Path to fishao.sqlite3 (required for --hud-stream).\n\
         \x20 --descriptors <fmd3>    Optional path to fish_icon_descriptors.bin (icon recognition).\n\
         \x20 --recognition <mode>    Recognition mode: auto|icons|names (default: auto).\n\
         \x20 --native-overlay        Render native click-through HUD overlay in --hud-stream.\n\
         \x20 --style <name>          HUD style: inline_pills|corner_gauge|floating_tabs|side_panel.\n\
         \x20 --opacity <30..100>     Overlay opacity percentage (default: 100).\n\
         \x20 --lang <cs|en>          HUD language (default: cs).\n\
         \x20 --render-preview <png>  Composite overlay onto --replay frame and save as PNG.\n\
         \x20 --mode auto|window|monitor\n\
         \x20                         Capture mode (default: auto = prefer window, fallback to monitor).\n\
         \x20 --seconds N             Live capture duration in seconds (default: 5).\n\
         \x20 --fps N                 Target max FPS (default: 60 --live, 30 --native-overlay, 10 --hud-stream).\n\
         \x20 --save-ppm <path>       Save the first non-empty frame as a PPM (P6) image.\n\
         \x20 --save-png <path>       Save the first non-empty frame as a PNG image.\n\
         \x20 --data-dir <path>       Directory for persisted Wayland ScreenCast restore token.\n\
         \x20 --window-title <title>  Override target window title substring (default: FISHAO).\n\
         \x20 --any-screen            Allow Monitor capture even when FISHAO is not running.\n\
         \x20 --reset-selection       Clear saved OS screen capture selection (Wayland).\n\
         \x20 --replay <path>         Run offline replay capture check from a PPM or PNG file.\n\
         \x20 --benchmark <png>       Run pure-Rust shop segmentation & recognition benchmark on PNG.\n\
         \x20 -h, --help              Show this help."
    );
}

fn parse_args() -> Result<Option<CliArgs>, String> {
    let args: Vec<String> = env::args().collect();
    let prog = args.first().map_or("fishao-hud-rs", String::as_str);

    let mut out = CliArgs {
        mode_info: false,
        mode_live: false,
        mode_stream: false,
        reset_selection: false,
        benchmark: None,
        db_path: None,
        descriptors_path: None,
        recognition_mode: RecognitionMode::Auto,
        fps_override: None,
        duration_sec: 5,
        save_ppm: None,
        save_png: None,
        replay: None,
        native_overlay: false,
        style: HudStyle::default(),
        opacity: 100,
        lang: HudLang::default(),
        render_preview: None,
        config: CaptureConfig::default(),
    };

    let mut i = 1;
    while i < args.len() {
        let arg = args[i].as_str();
        let next = |flag: &str, idx: &mut usize| -> Result<String, String> {
            *idx += 1;
            args.get(*idx)
                .cloned()
                .ok_or_else(|| format!("missing value for {flag}"))
        };

        match arg {
            "-h" | "--help" => {
                print_usage(prog);
                return Ok(None);
            }
            "--info" => out.mode_info = true,
            "--live" => out.mode_live = true,
            "--hud-stream" => out.mode_stream = true,
            "--native-overlay" => out.native_overlay = true,
            "--reset-selection" => out.reset_selection = true,
            "--any-screen" => out.config.allow_without_game = true,
            "--mode" => {
                let raw = next(arg, &mut i)?;
                out.config.mode = CaptureMode::parse(&raw).ok_or_else(|| {
                    format!("unknown --mode value '{raw}' (use auto, window, or monitor)")
                })?;
            }
            "--style" => {
                let raw = next(arg, &mut i)?;
                out.style = HudStyle::parse(&raw).ok_or_else(|| {
                    format!(
                        "unknown --style value '{raw}' (use inline_pills, corner_gauge, floating_tabs, or side_panel)"
                    )
                })?;
            }
            "--opacity" => {
                let raw = next(arg, &mut i)?;
                let parsed = raw
                    .parse::<i64>()
                    .map_err(|_| format!("invalid --opacity value '{raw}'"))?;
                out.opacity = parsed.clamp(30, 100) as u8;
            }
            "--lang" => {
                let raw = next(arg, &mut i)?;
                out.lang = match raw.trim().to_ascii_lowercase().as_str() {
                    "cs" => HudLang::Cs,
                    "en" => HudLang::En,
                    _ => {
                        return Err(format!("unknown --lang value '{raw}' (use cs or en)"));
                    }
                };
            }
            "--render-preview" => out.render_preview = Some(PathBuf::from(next(arg, &mut i)?)),
            "--seconds" => {
                let raw = next(arg, &mut i)?;
                out.duration_sec = raw
                    .parse::<u64>()
                    .map_err(|_| format!("invalid --seconds value '{raw}'"))?
                    .max(1);
            }
            "--fps" => {
                let raw = next(arg, &mut i)?;
                let parsed = raw
                    .parse::<u32>()
                    .map_err(|_| format!("invalid --fps value '{raw}'"))?
                    .clamp(1, 240);
                out.fps_override = Some(parsed);
                out.config.max_fps = parsed;
            }
            "--db" => out.db_path = Some(PathBuf::from(next(arg, &mut i)?)),
            "--descriptors" => out.descriptors_path = Some(PathBuf::from(next(arg, &mut i)?)),
            "--recognition" => {
                let raw = next(arg, &mut i)?;
                out.recognition_mode = RecognitionMode::parse(&raw).ok_or_else(|| {
                    format!("unknown --recognition value '{raw}' (use auto, icons, or names)")
                })?;
            }
            "--save-ppm" => out.save_ppm = Some(PathBuf::from(next(arg, &mut i)?)),
            "--save-png" => out.save_png = Some(PathBuf::from(next(arg, &mut i)?)),
            "--data-dir" => out.config.data_dir = Some(PathBuf::from(next(arg, &mut i)?)),
            "--window-title" => out.config.window_title_hint = next(arg, &mut i)?,
            "--replay" => out.replay = Some(PathBuf::from(next(arg, &mut i)?)),
            "--benchmark" => out.benchmark = Some(PathBuf::from(next(arg, &mut i)?)),
            other => return Err(format!("unknown option '{other}' (try --help)")),
        }
        i += 1;
    }

    if !out.mode_info
        && !out.mode_live
        && !out.mode_stream
        && !out.reset_selection
        && out.replay.is_none()
        && out.benchmark.is_none()
    {
        out.mode_info = true;
    }
    Ok(Some(out))
}

fn percentile(mut values: Vec<f64>, p: f64) -> f64 {
    if values.is_empty() {
        return 0.0;
    }
    values.sort_by(|a, b| a.total_cmp(b));
    let idx = ((p * (values.len() - 1) as f64) as usize).min(values.len() - 1);
    values[idx]
}

fn print_game_state(gs: &GameWindowInfo) {
    println!("Game state:");
    println!("  running: {}", if gs.running { "yes" } else { "no" });
    println!("  visible: {}", if gs.visible { "yes" } else { "no" });
    println!("  focused: {}", if gs.focused { "yes" } else { "no" });
    if !gs.window_title.is_empty() {
        println!("  title:   {}", gs.window_title);
    }
    if !gs.client_rect.is_empty() {
        println!(
            "  rect:    {},{} {}x{}",
            gs.client_rect.x, gs.client_rect.y, gs.client_rect.width, gs.client_rect.height
        );
    }
    if !gs.monitor_name.is_empty() {
        if gs.has_monitor_origin {
            println!(
                "  monitor: {} ({},{})",
                gs.monitor_name, gs.monitor_origin_x, gs.monitor_origin_y
            );
        } else {
            println!("  monitor: {}", gs.monitor_name);
        }
    }
}

#[derive(Default)]
struct PushStats {
    ready: bool,
    failed: bool,
    error_msg: Option<String>,
    frames: u64,
    saved_ppm: bool,
    saved_png: bool,
    last_w: u32,
    last_h: u32,
    last_fmt: Option<PixelFormat>,
    last_dpr: f32,
    last_ox: i32,
    last_oy: i32,
    intervals_ms: Vec<f64>,
    prev_push_sec: f64,
}

fn run_benchmark(
    png_path: &std::path::Path,
    db_path: Option<&std::path::Path>,
    descriptors_path: Option<&std::path::Path>,
    recognition_mode: RecognitionMode,
) -> Result<ExitCode, String> {
    let img = fishao_hud::RgbImage::load_png(png_path)?;
    let t0 = Instant::now();
    let geom = fishao_hud::detect_shop_geometry(&img);
    let seg_ms = t0.elapsed().as_secs_f64() * 1000.0;
    println!(
        "Image: {} ({}x{})",
        png_path.display(),
        img.width,
        img.height
    );
    match geom {
        Some(g) => {
            println!(
                "Shop detected in {:.2} ms | frame=({},{},{}x{}) list=({},{},{}x{}) rows={}",
                seg_ms,
                g.frame.x,
                g.frame.y,
                g.frame.width,
                g.frame.height,
                g.list_box.x,
                g.list_box.y,
                g.list_box.width,
                g.list_box.height,
                g.rows.len()
            );
            let recognizer_and_db = if let Some(db_p) = db_path {
                let db = FishHudDb::open(db_p)?;
                let t_init = Instant::now();
                let rec = FishRecognizer::build(recognition_mode, descriptors_path, &db)?;
                let init_ms = t_init.elapsed().as_secs_f64() * 1000.0;
                println!(
                    "Recognizer: {} (init {:.2} ms, db_fish={}, descriptors={})",
                    rec.mode_name(),
                    init_ms,
                    db.fish_count(),
                    rec.descriptor_count()
                );
                Some((rec, db))
            } else {
                None
            };
            let t_rec = Instant::now();
            for r in &g.rows {
                let mut suffix = String::new();
                if let Some((ref rec, ref db)) = recognizer_and_db {
                    match rec.recognize_row(&img, r, None) {
                        Some(m) => {
                            let label = db
                                .get(m.fish_id, m.shiny)
                                .map_or("?", |metric| metric.name_cs.as_str());
                            suffix = format!(
                                " => #{} '{}' (conf={:.2})",
                                m.fish_id, label, m.confidence
                            );
                        }
                        None => suffix = " => <unrecognized>".to_owned(),
                    }
                }
                println!(
                    "  row {}: rect=({},{},{}x{}) icon=({},{},{}x{}) name=({},{},{}x{}){}",
                    r.index,
                    r.rect.x,
                    r.rect.y,
                    r.rect.width,
                    r.rect.height,
                    r.icon_rect.x,
                    r.icon_rect.y,
                    r.icon_rect.width,
                    r.icon_rect.height,
                    r.name_rect.x,
                    r.name_rect.y,
                    r.name_rect.width,
                    r.name_rect.height,
                    suffix
                );
            }
            if recognizer_and_db.is_some() {
                println!(
                    "Recognized {} rows in {:.2} ms.",
                    g.rows.len(),
                    t_rec.elapsed().as_secs_f64() * 1000.0
                );
            }
            Ok(ExitCode::SUCCESS)
        }
        None => {
            println!("No shop detected ({:.2} ms).", seg_ms);
            Ok(ExitCode::FAILURE)
        }
    }
}

fn run() -> Result<ExitCode, String> {
    let Some(mut args) = parse_args()? else {
        return Ok(ExitCode::SUCCESS);
    };

    if let Some(ref png_path) = args.benchmark {
        return run_benchmark(
            png_path,
            args.db_path.as_deref(),
            args.descriptors_path.as_deref(),
            args.recognition_mode,
        );
    }

    if args.mode_stream {
        let db_path = args
            .db_path
            .ok_or_else(|| "--hud-stream requires --db <sqlite-path>".to_owned())?;
        let default_fps = if args.native_overlay { 30 } else { 10 };
        let fps = args.fps_override.unwrap_or(default_fps).clamp(1, 60);
        return run_hud_stream(StreamConfig {
            db_path,
            descriptors_path: args.descriptors_path,
            recognition_mode: args.recognition_mode,
            replay_path: args.replay,
            capture_config: args.config,
            fps,
            native_overlay: args.native_overlay,
            style: args.style,
            opacity: args.opacity,
            lang: args.lang,
            render_preview: args.render_preview,
        });
    }

    let mut backend: Box<dyn CaptureBackend> = if let Some(ref replay_path) = args.replay {
        args.mode_live = true;
        Box::new(
            FileReplayBackend::from_image_file(replay_path)
                .map_err(|e| format!("replay error: {e}"))?,
        )
    } else {
        create_platform_capture_backend(args.config.clone())
            .map_err(|e| format!("no capture backend available: {e}"))?
    };

    if args.reset_selection {
        if !backend.has_saved_selection_support() {
            println!(
                "Saved selection reset is not applicable on {}.",
                backend.backend_name()
            );
        } else if backend.clear_saved_selection() {
            println!("Cleared saved capture selection.");
        } else {
            println!("No saved capture selection found (or failed to clear).");
        }
        if !args.mode_info && !args.mode_live {
            return Ok(ExitCode::SUCCESS);
        }
    }

    let info = backend.info();
    println!(
        "Backend: {} | requested={} | active={} | push={}",
        info.name,
        info.requested_mode,
        info.active_mode,
        if info.is_push_streaming { "yes" } else { "no" }
    );
    if let Some(note) = info.mode_warning {
        println!("Note: {note}");
    }

    let gs = backend.poll_game_state();
    print_game_state(&gs);

    if !args.mode_live {
        return Ok(ExitCode::SUCCESS);
    }

    let state = Arc::new((Mutex::new(PushStats::default()), Condvar::new()));
    let state_ready = Arc::clone(&state);
    let state_err = Arc::clone(&state);
    let state_frame = Arc::clone(&state);
    let save_ppm = args.save_ppm.clone();
    let save_png = args.save_png.clone();

    backend
        .start(
            Some(Box::new(move || {
                let (mu, cv) = &*state_ready;
                if let Ok(mut st) = mu.lock() {
                    st.ready = true;
                }
                cv.notify_all();
            })),
            Some(Box::new(move |fv| {
                if fv.is_empty() {
                    return;
                }
                let now = monotonic_seconds();
                let (mu, _) = &*state_frame;
                if let Ok(mut st) = mu.lock() {
                    st.frames += 1;
                    st.last_w = fv.width;
                    st.last_h = fv.height;
                    st.last_fmt = Some(fv.format);
                    st.last_dpr = fv.dpr;
                    st.last_ox = fv.origin_x;
                    st.last_oy = fv.origin_y;
                    if st.prev_push_sec > 0.0 {
                        let dt = (now - st.prev_push_sec) * 1000.0;
                        st.intervals_ms.push(dt);
                    }
                    st.prev_push_sec = now;
                    if let Some(ref p) = save_ppm {
                        if !st.saved_ppm {
                            match write_frame_ppm(fv, p) {
                                Ok(()) => {
                                    st.saved_ppm = true;
                                    println!("Saved PPM frame to {}", p.display());
                                }
                                Err(e) => eprintln!("PPM save failed: {e}"),
                            }
                        }
                    }
                    if let Some(ref p) = save_png {
                        if !st.saved_png {
                            match write_frame_png(fv, p) {
                                Ok(()) => {
                                    st.saved_png = true;
                                    println!("Saved PNG frame to {}", p.display());
                                }
                                Err(e) => eprintln!("PNG save failed: {e}"),
                            }
                        }
                    }
                }
            })),
            Some(Box::new(move |err| {
                let (mu, cv) = &*state_err;
                if let Ok(mut st) = mu.lock() {
                    st.failed = true;
                    st.error_msg = Some(err.to_string());
                }
                cv.notify_all();
            })),
        )
        .map_err(|e| format!("failed to start capture: {e}"))?;

    // Wait up to 90s for interactive portal pickers (Wayland ScreenCast).
    {
        let (mu, cv) = &*state;
        let guard = mu.lock().map_err(|_| "mutex poisoned".to_owned())?;
        let (guard, _) = cv
            .wait_timeout_while(guard, Duration::from_secs(90), |st| !st.ready && !st.failed)
            .map_err(|_| "condvar wait failed".to_owned())?;
        if guard.failed {
            let msg = guard.error_msg.clone().unwrap_or_default();
            drop(guard);
            backend.stop();
            return Err(format!("capture error: {msg}"));
        }
        if !guard.ready {
            drop(guard);
            backend.stop();
            return Err("timed out waiting for capture to become ready".to_owned());
        }
    }

    let is_push = backend.is_push_streaming();
    println!(
        "Capture ready ({} | mode={}). Measuring for {}s...",
        backend.backend_name(),
        backend.active_mode(),
        args.duration_sec
    );

    let started = Instant::now();
    let deadline = started + Duration::from_secs(args.duration_sec);
    let mut pulled_frames = 0u64;
    let mut grab_ms = Vec::new();
    let mut saved_ppm = false;
    let mut saved_png = false;
    let mut last_w = 0u32;
    let mut last_h = 0u32;
    let mut last_fmt = None;
    let mut last_dpr = 1.0f32;
    let mut last_ox = 0i32;
    let mut last_oy = 0i32;

    if is_push {
        while Instant::now() < deadline {
            if let Ok(st) = state.0.lock() {
                if st.failed {
                    break;
                }
            }
            thread::sleep(Duration::from_millis(50));
        }
    } else {
        let period = Duration::from_micros(1_000_000 / args.config.max_fps.max(1) as u64);
        while Instant::now() < deadline {
            let t0 = Instant::now();
            if let Ok(frame) = backend.grab_frame() {
                if !frame.is_empty() {
                    grab_ms.push(t0.elapsed().as_secs_f64() * 1000.0);
                    pulled_frames += 1;
                    last_w = frame.width;
                    last_h = frame.height;
                    last_fmt = Some(frame.format);
                    last_dpr = frame.dpr;
                    last_ox = frame.origin_x;
                    last_oy = frame.origin_y;
                    let view = frame.view();
                    if let Some(ref p) = args.save_ppm {
                        if !saved_ppm {
                            match write_frame_ppm(&view, p) {
                                Ok(()) => {
                                    saved_ppm = true;
                                    println!("Saved PPM frame to {}", p.display());
                                }
                                Err(e) => eprintln!("PPM save failed: {e}"),
                            }
                        }
                    }
                    if let Some(ref p) = args.save_png {
                        if !saved_png {
                            match write_frame_png(&view, p) {
                                Ok(()) => {
                                    saved_png = true;
                                    println!("Saved PNG frame to {}", p.display());
                                }
                                Err(e) => eprintln!("PNG save failed: {e}"),
                            }
                        }
                    }
                }
            }
            let elapsed = t0.elapsed();
            if elapsed < period {
                thread::sleep(period - elapsed);
            }
        }
    }

    let elapsed_sec = started.elapsed().as_secs_f64().max(0.001);
    backend.stop();

    let (total_frames, err_msg, intervals_ms) = if is_push {
        let st = state.0.lock().map_err(|_| "mutex poisoned".to_owned())?;
        last_w = st.last_w;
        last_h = st.last_h;
        last_fmt = st.last_fmt;
        last_dpr = st.last_dpr;
        last_ox = st.last_ox;
        last_oy = st.last_oy;
        (st.frames, st.error_msg.clone(), st.intervals_ms.clone())
    } else {
        (pulled_frames, None, Vec::new())
    };

    println!("Summary:");
    println!("  backend:  {}", backend.backend_name());
    println!("  mode:     {}", backend.active_mode());
    println!(
        "  frames:   {} in {:.2}s ({:.2} FPS)",
        total_frames,
        elapsed_sec,
        total_frames as f64 / elapsed_sec
    );
    if total_frames > 0 {
        println!(
            "  frame:    {}x{} {} origin=({},{}) dpr={:.2}",
            last_w,
            last_h,
            last_fmt.map_or("UNKNOWN", PixelFormat::as_str),
            last_ox,
            last_oy,
            last_dpr
        );
    }
    if !grab_ms.is_empty() {
        println!(
            "  grab ms:  min={:.2} median={:.2} p95={:.2} max={:.2}",
            percentile(grab_ms.clone(), 0.0),
            percentile(grab_ms.clone(), 0.5),
            percentile(grab_ms.clone(), 0.95),
            percentile(grab_ms, 1.0)
        );
    }
    if !intervals_ms.is_empty() {
        println!(
            "  push dt:  min={:.2} median={:.2} max={:.2} ms",
            percentile(intervals_ms.clone(), 0.0),
            percentile(intervals_ms.clone(), 0.5),
            percentile(intervals_ms, 1.0)
        );
    }
    if let Some(err) = err_msg {
        eprintln!("  error:    {err}");
        return Ok(ExitCode::FAILURE);
    }
    if total_frames > 0 {
        Ok(ExitCode::SUCCESS)
    } else {
        Ok(ExitCode::FAILURE)
    }
}

fn main() -> ExitCode {
    match run() {
        Ok(code) => code,
        Err(msg) => {
            eprintln!("{msg}");
            ExitCode::from(1)
        }
    }
}
