//! Headless integration tests for `fishao-hud-rs`.

use std::env;
use std::fs;
use std::path::PathBuf;

use fishao_hud::capture::{read_image_file, write_frame_png, write_frame_ppm};
use fishao_hud::{
    create_platform_capture_backend, CaptureBackend, CaptureConfig, CaptureMode, FileReplayBackend,
    PixelFormat,
};

fn fixture_path(name: &str) -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR"))
        .join("..")
        .join("tests")
        .join("fixtures")
        .join(name)
}

#[test]
fn replay_loads_shop_fixture_png_and_roundtrips_ppm_and_png() {
    let path = fixture_path("shop-new-7rows.png");
    assert!(path.exists(), "fixture missing: {}", path.display());

    let mut replay = FileReplayBackend::from_image_file(&path).expect("load fixture png");
    replay.start(None, None, None).expect("start replay");

    let frame = replay.grab_frame().expect("grab fixture frame");
    assert!(frame.width > 0);
    assert!(frame.height > 0);
    assert_eq!(frame.format, PixelFormat::Rgb8);
    assert_eq!(frame.stride, frame.width as usize * 3);
    assert_eq!(frame.pixels.len(), frame.stride * frame.height as usize);
    assert_eq!(frame.seq, 1);

    let tmp_ppm = env::temp_dir().join("fishao_hud_rs_fixture_test.ppm");
    let tmp_png = env::temp_dir().join("fishao_hud_rs_fixture_test.png");
    let view = frame.view();
    write_frame_ppm(&view, &tmp_ppm).expect("save ppm");
    write_frame_png(&view, &tmp_png).expect("save png");

    let reloaded_ppm = read_image_file(&tmp_ppm).expect("reload ppm");
    let reloaded_png = read_image_file(&tmp_png).expect("reload png");
    let _ = fs::remove_file(&tmp_ppm);
    let _ = fs::remove_file(&tmp_png);

    assert_eq!(reloaded_ppm.width, frame.width);
    assert_eq!(reloaded_ppm.height, frame.height);
    assert_eq!(reloaded_ppm.pixels, frame.pixels);

    assert_eq!(reloaded_png.width, frame.width);
    assert_eq!(reloaded_png.height, frame.height);
    assert_eq!(reloaded_png.pixels, frame.pixels);

    replay.stop();
}

#[test]
fn platform_factory_defaults_to_auto_preferring_window() {
    let cfg = CaptureConfig::default();
    assert_eq!(cfg.mode, CaptureMode::Auto);

    let backend = create_platform_capture_backend(cfg).expect("platform backend");
    let info = backend.info();
    assert!(!info.name.is_empty());
    assert_eq!(info.requested_mode, CaptureMode::Auto);
    assert_eq!(info.active_mode, CaptureMode::Window);
}
