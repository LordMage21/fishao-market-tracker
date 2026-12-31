use std::fs;
use std::path::PathBuf;
use std::process::Command;
use std::time::{SystemTime, UNIX_EPOCH};

use fishao_hud::capture::read_png_file;
use fishao_hud::overlay::{HudLang, HudStyle};
use fishao_hud::shop::db::FishHudDb;
use fishao_hud::shop::icon_matcher::IconMatcher;
use fishao_hud::shop::stream::{
    analyze_frame_to_event, parse_control_command, ControlCommand, FrameMeta,
};
use fishao_hud::shop::RgbImage;
use rusqlite::Connection;

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..")
}

fn temp_db_path(label: &str) -> PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_nanos());
    std::env::temp_dir().join(format!(
        "fishao_hud_stream_{label}_{}_{nanos}.sqlite3",
        std::process::id()
    ))
}

fn create_test_db(path: &std::path::Path, fish_ids: &[(u16, &str, &str)]) {
    let _ = fs::remove_file(path);
    let conn = Connection::open(path).expect("create test sqlite db");
    conn.execute_batch(
        "CREATE TABLE catalog(
            id INTEGER PRIMARY KEY CHECK(id > 0),
            name_cs TEXT NOT NULL,
            name_en TEXT NOT NULL
        );
        CREATE TABLE fish_hud_metrics(
            fish_id INTEGER NOT NULL REFERENCES catalog(id),
            shiny INTEGER NOT NULL CHECK(shiny IN (0,1)),
            today_price INTEGER,
            observed_low INTEGER,
            observed_high INTEGER,
            typical_price REAL,
            custom_low INTEGER,
            custom_high INTEGER,
            sale_target REAL,
            sale_score REAL,
            sale_score_tone TEXT NOT NULL DEFAULT 'neutral',
            updated_at TEXT NOT NULL,
            PRIMARY KEY(fish_id, shiny)
        );",
    )
    .expect("create schema");

    for (idx, &(id, name_cs, name_en)) in fish_ids.iter().enumerate() {
        let base = 100i64 + (idx as i64) * 20;
        let today = base + 10;
        let floor = (base - 20) as f64;
        let target = (base + 50) as f64;
        let score = (100.0 * (today as f64 - floor) / (target - floor)).clamp(0.0, 100.0);
        let tone = if score >= 90.0 {
            "good"
        } else if score >= 65.0 {
            "mid"
        } else {
            "low"
        };
        conn.execute(
            "INSERT INTO catalog(id, name_cs, name_en) VALUES (?1, ?2, ?3)",
            rusqlite::params![id as i64, name_cs, name_en],
        )
        .expect("insert catalog");
        conn.execute(
            "INSERT INTO fish_hud_metrics(
                fish_id, shiny, today_price, observed_low, observed_high, typical_price,
                custom_low, custom_high, sale_target, sale_score, sale_score_tone, updated_at
            ) VALUES (?1, 0, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, '2026-12-19T12:00:00+00:00')",
            rusqlite::params![
                id as i64,
                today,
                base - 10,
                base + 50,
                (base + 5) as f64,
                base - 20,
                base + 40,
                target,
                score,
                tone
            ],
        )
        .expect("insert normal metric");
        conn.execute(
            "INSERT INTO fish_hud_metrics(
                fish_id, shiny, today_price, observed_low, observed_high, typical_price,
                custom_low, custom_high, sale_target, sale_score, sale_score_tone, updated_at
            ) VALUES (?1, 1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9, ?10, '2026-12-19T12:00:00+00:00')",
            rusqlite::params![
                id as i64,
                today * 3,
                (base - 10) * 3,
                (base + 50) * 3,
                (base + 5) as f64 * 3.0,
                (base - 20) * 3,
                (base + 40) * 3,
                target * 3.0,
                score,
                tone
            ],
        )
        .expect("insert shiny metric");
    }
}

#[test]
fn db_reads_metrics_and_hot_reloads() {
    let db_path = temp_db_path("reload");
    create_test_db(&db_path, &[(525, "Kapr lysec", "Mirror Carp")]);

    let mut db = FishHudDb::open(&db_path).expect("open read-only db");
    assert_eq!(db.fish_count(), 1);
    let m = db.get(525, false).expect("normal metric");
    assert_eq!(m.name_cs, "Kapr lysec");
    assert_eq!(m.name_en, "Mirror Carp");
    assert_eq!(m.observed_low, Some(90));
    assert_eq!(m.observed_high, Some(150));
    assert_eq!(m.custom_low, Some(80));
    assert_eq!(m.custom_high, Some(140));
    let saved_score = m.sale_score.expect("precomputed score");
    assert!((saved_score - (100.0 * 30.0 / 70.0)).abs() < 0.01);
    assert_eq!(m.sale_score_tone, "low");

    let s = db.get(525, true).expect("shiny metric");
    assert!(s.shiny);
    assert_eq!(s.sale_score, m.sale_score);

    assert!(!db.reload_if_changed().expect("unchanged reload"));

    {
        let writer = Connection::open(&db_path).expect("open writer");
        writer
            .execute(
                "UPDATE fish_hud_metrics SET today_price=150, sale_score=100.0, sale_score_tone='good' \
                 WHERE fish_id=525 AND shiny=0",
                [],
            )
            .expect("update metric");
    }
    assert!(db.reload_if_changed().expect("detect change and reload"));
    let updated = db.get(525, false).expect("updated metric");
    assert_eq!(updated.sale_score, Some(100.0));
    assert_eq!(updated.sale_score_tone, "good");

    let _ = fs::remove_file(&db_path);
}

#[test]
fn hud_stream_replay_emits_7_rows_with_exact_db_metrics() {
    let fixture = repo_root().join("tests/fixtures/shop-new-7rows.png");
    let descriptors = repo_root().join("fishao_market/fish_icon_descriptors.bin");
    let seed = repo_root().join("fishao_market/seed.json");
    if !fixture.exists() || !descriptors.exists() || !seed.exists() {
        eprintln!("skipping replay stream test: fixture/descriptors/seed missing");
        return;
    }

    // Load all 615 fish names from seed.json so every matched row has full DB metrics.
    let seed_json: serde_json::Value =
        serde_json::from_str(&fs::read_to_string(&seed).expect("read seed.json"))
            .expect("parse seed.json");
    let catalog_rows = seed_json["catalog"].as_array().expect("catalog array");
    let owned_fish: Vec<(u16, String, String)> = catalog_rows
        .iter()
        .map(|row| {
            (
                row[0].as_u64().unwrap() as u16,
                row[1].as_str().unwrap().to_owned(),
                row[2].as_str().unwrap().to_owned(),
            )
        })
        .collect();
    let borrowed: Vec<(u16, &str, &str)> = owned_fish
        .iter()
        .map(|(id, cs, en)| (*id, cs.as_str(), en.as_str()))
        .collect();

    let db_path = temp_db_path("replay7");
    create_test_db(&db_path, &borrowed);

    // Direct library call check first.
    let img = RgbImage::load_png(&fixture).expect("load fixture");
    let matcher = IconMatcher::from_fmd3_file(&descriptors).expect("load FMD3");
    let db = FishHudDb::open(&db_path).expect("open db");
    let meta = FrameMeta {
        frame_width: img.width,
        frame_height: img.height,
        dpr: 1.0,
        ..FrameMeta::default()
    };
    let direct_event = analyze_frame_to_event(&img, &matcher, &db, &meta);
    assert!(direct_event.shop_open);
    assert_eq!(direct_event.rows.len(), 7);
    assert!(direct_event.rows.iter().all(|r| r.fish_id != 0));

    // End-to-end CLI check via `fishao-hud-rs --hud-stream --replay ...`.
    let bin = env!("CARGO_BIN_EXE_fishao-hud-rs");
    let output = Command::new(bin)
        .args([
            "--hud-stream",
            "--replay",
            fixture.to_str().unwrap(),
            "--db",
            db_path.to_str().unwrap(),
            "--descriptors",
            descriptors.to_str().unwrap(),
        ])
        .output()
        .expect("spawn fishao-hud-rs --hud-stream");

    assert!(
        output.status.success(),
        "fishao-hud-rs failed: stderr={}",
        String::from_utf8_lossy(&output.stderr)
    );

    let stdout = String::from_utf8(output.stdout).expect("utf-8 stdout");
    let lines: Vec<&str> = stdout.lines().filter(|l| !l.trim().is_empty()).collect();
    assert_eq!(
        lines.len(),
        2,
        "expected status + frame JSON lines, got: {lines:?}"
    );

    let status: serde_json::Value = serde_json::from_str(lines[0]).expect("parse status JSON");
    assert_eq!(status["type"], "status");
    assert_eq!(status["db_fish"], 615);
    assert_eq!(status["descriptors"], 615);

    let frame: serde_json::Value = serde_json::from_str(lines[1]).expect("parse frame JSON");
    assert_eq!(frame["type"], "frame");
    assert_eq!(frame["shop_open"], true);
    let rows = frame["rows"].as_array().expect("rows array");
    assert_eq!(rows.len(), 7);

    for (idx, row) in rows.iter().enumerate() {
        assert_eq!(row["row_index"], idx);
        let fid = row["fish_id"].as_u64().expect("fish_id") as u16;
        assert_ne!(fid, 0, "row {idx} should match a fish");
        let expected = db.get(fid, false).expect("fish in DB");
        assert_eq!(row["name_cs"].as_str(), Some(expected.name_cs.as_str()));
        assert_eq!(row["name_en"].as_str(), Some(expected.name_en.as_str()));
        assert_eq!(row["observed_low"].as_i64(), expected.observed_low);
        assert_eq!(row["observed_high"].as_i64(), expected.observed_high);
        assert_eq!(row["custom_low"].as_i64(), expected.custom_low);
        assert_eq!(row["custom_high"].as_i64(), expected.custom_high);
        assert_eq!(row["sale_score"].as_f64(), expected.sale_score);
        assert_eq!(
            row["sale_score_tone"].as_str(),
            Some(expected.sale_score_tone.as_str())
        );
        assert!(row.get("live_price").is_none());
        assert!(row.get("count").is_none());
        assert!(row.get("today_price").is_none());
        assert!(row.get("sale_target").is_none());
    }

    let _ = fs::remove_file(&db_path);
}

#[test]
fn rainbow_trout_uses_database_sale_score() {
    let fixture = repo_root().join("tests/fixtures/shop-new-7rows.png");
    let descriptors = repo_root().join("fishao_market/fish_icon_descriptors.bin");
    if !fixture.exists() || !descriptors.exists() {
        eprintln!("skipping rainbow trout regression test: fixture/descriptors missing");
        return;
    }

    let db_path = temp_db_path("trout58");
    create_test_db(&db_path, &[(58, "Pstruh duhový", "Rainbow Trout")]);
    {
        let conn = Connection::open(&db_path).expect("open writer");
        conn.execute(
            "UPDATE fish_hud_metrics SET observed_low=11, observed_high=18, typical_price=15.0, \
             custom_low=11, custom_high=18, sale_target=18.0, sale_score=57.142857142857146, \
             sale_score_tone='low' WHERE fish_id=58 AND shiny=0",
            [],
        )
        .expect("update trout metric");
    }

    let img = RgbImage::load_png(&fixture).expect("load fixture");
    let matcher = IconMatcher::from_fmd3_file(&descriptors).expect("load FMD3");
    let db = FishHudDb::open(&db_path).expect("open db");
    let meta = FrameMeta {
        frame_width: img.width,
        frame_height: img.height,
        dpr: 1.0,
        ..FrameMeta::default()
    };
    let event = analyze_frame_to_event(&img, &matcher, &db, &meta);
    let row = event
        .rows
        .iter()
        .find(|row| row.fish_id == 58)
        .expect("Rainbow Trout row");
    assert_eq!(row.observed_low, Some(11));
    assert_eq!(row.observed_high, Some(18));
    let score = row.sale_score.expect("database score");
    assert!((score - 57.142857142857146).abs() < 1e-6);
    assert_eq!(row.sale_score_tone, "low");

    let _ = fs::remove_file(&db_path);
}

#[test]
fn parse_control_command_handles_all_commands_and_rejects_invalid() {
    assert_eq!(
        parse_control_command(r#"{"cmd":"set_style","style":"inline_pills"}"#),
        Some(ControlCommand::SetStyle(HudStyle::InlinePills))
    );
    assert_eq!(
        parse_control_command(r#"{"cmd":"set_style","style":"corner_gauge"}"#),
        Some(ControlCommand::SetStyle(HudStyle::CornerGauge))
    );
    assert_eq!(
        parse_control_command(r#"{"cmd":"set_style","style":"floating_tabs"}"#),
        Some(ControlCommand::SetStyle(HudStyle::FloatingTabs))
    );
    assert_eq!(
        parse_control_command(r#"{"cmd":"set_style","style":"side_panel"}"#),
        Some(ControlCommand::SetStyle(HudStyle::SidePanel))
    );
    assert_eq!(
        parse_control_command(r#"{"cmd":"set_style","style":"unknown"}"#),
        None
    );

    assert_eq!(
        parse_control_command(r#"{"cmd":"set_opacity","opacity":75}"#),
        Some(ControlCommand::SetOpacity(75))
    );
    assert_eq!(
        parse_control_command(r#"{"cmd":"set_opacity","opacity":10}"#),
        Some(ControlCommand::SetOpacity(30))
    );
    assert_eq!(
        parse_control_command(r#"{"cmd":"set_opacity","opacity":150}"#),
        Some(ControlCommand::SetOpacity(100))
    );
    assert_eq!(
        parse_control_command(r#"{"cmd":"set_opacity","opacity":-5}"#),
        Some(ControlCommand::SetOpacity(30))
    );
    assert_eq!(
        parse_control_command(r#"{"cmd":"set_opacity","opacity":"80"}"#),
        None
    );

    assert_eq!(
        parse_control_command(r#"{"cmd":"set_lang","lang":"en"}"#),
        Some(ControlCommand::SetLang(HudLang::En))
    );
    assert_eq!(
        parse_control_command(r#"{"cmd":"set_lang","lang":"CS"}"#),
        Some(ControlCommand::SetLang(HudLang::Cs))
    );
    assert_eq!(
        parse_control_command(r#"{"cmd":"set_lang","lang":"de"}"#),
        None
    );

    assert_eq!(
        parse_control_command(r#"{"cmd":"quit"}"#),
        Some(ControlCommand::Quit)
    );

    assert_eq!(parse_control_command(""), None);
    assert_eq!(parse_control_command("   \n"), None);
    assert_eq!(parse_control_command("not json"), None);
    assert_eq!(parse_control_command("{}"), None);
    assert_eq!(parse_control_command(r#"{"cmd":"bogus"}"#), None);
}

#[test]
fn hud_stream_replay_render_preview_writes_valid_png_for_inline_and_side_panel() {
    let fixture = repo_root().join("tests/fixtures/shop-new-7rows.png");
    let descriptors = repo_root().join("fishao_market/fish_icon_descriptors.bin");
    let seed = repo_root().join("fishao_market/seed.json");
    if !fixture.exists() || !descriptors.exists() || !seed.exists() {
        eprintln!("skipping render-preview test: fixture/descriptors/seed missing");
        return;
    }

    let seed_json: serde_json::Value =
        serde_json::from_str(&fs::read_to_string(&seed).expect("read seed.json"))
            .expect("parse seed.json");
    let catalog_rows = seed_json["catalog"].as_array().expect("catalog array");
    let owned_fish: Vec<(u16, String, String)> = catalog_rows
        .iter()
        .map(|row| {
            (
                row[0].as_u64().unwrap() as u16,
                row[1].as_str().unwrap().to_owned(),
                row[2].as_str().unwrap().to_owned(),
            )
        })
        .collect();
    let borrowed: Vec<(u16, &str, &str)> = owned_fish
        .iter()
        .map(|(id, cs, en)| (*id, cs.as_str(), en.as_str()))
        .collect();

    let db_path = temp_db_path("preview");
    create_test_db(&db_path, &borrowed);

    let orig = read_png_file(&fixture).expect("read fixture png");
    let bin = env!("CARGO_BIN_EXE_fishao-hud-rs");
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_nanos());

    for style in ["inline_pills", "side_panel"] {
        let preview_path = std::env::temp_dir().join(format!(
            "fishao_hud_preview_{style}_{}_{nanos}.png",
            std::process::id()
        ));
        let _ = fs::remove_file(&preview_path);

        let output = Command::new(bin)
            .args([
                "--hud-stream",
                "--replay",
                fixture.to_str().unwrap(),
                "--db",
                db_path.to_str().unwrap(),
                "--descriptors",
                descriptors.to_str().unwrap(),
                "--style",
                style,
                "--opacity",
                "90",
                "--lang",
                "en",
                "--render-preview",
                preview_path.to_str().unwrap(),
            ])
            .output()
            .expect("spawn fishao-hud-rs --render-preview");

        assert!(
            output.status.success(),
            "fishao-hud-rs failed for style={style}: stderr={}",
            String::from_utf8_lossy(&output.stderr)
        );

        let meta = fs::metadata(&preview_path).expect("preview PNG exists");
        assert!(meta.len() > 0, "preview PNG must be non-empty for {style}");

        let rendered = read_png_file(&preview_path).expect("decode preview PNG");
        assert_eq!(rendered.width, orig.width);
        assert_eq!(rendered.height, orig.height);
        assert_ne!(
            rendered.pixels, orig.pixels,
            "preview PNG for {style} should composite visible overlay pixels"
        );

        let stdout = String::from_utf8(output.stdout).expect("utf-8 stdout");
        let lines: Vec<&str> = stdout.lines().filter(|l| !l.trim().is_empty()).collect();
        assert_eq!(lines.len(), 2, "expected status + frame JSON for {style}");

        let status: serde_json::Value = serde_json::from_str(lines[0]).expect("parse status JSON");
        assert_eq!(status["type"], "status");
        assert_eq!(status["db_fish"], 615);

        let frame: serde_json::Value = serde_json::from_str(lines[1]).expect("parse frame JSON");
        assert_eq!(frame["type"], "frame");
        assert_eq!(frame["shop_open"], true);
        assert_eq!(frame["rows"].as_array().expect("rows array").len(), 7);

        let _ = fs::remove_file(&preview_path);
    }

    let _ = fs::remove_file(&db_path);
}

#[test]
fn hud_stream_replay_works_without_descriptors_using_name_recognition() {
    let fixture = repo_root().join("tests/fixtures/shop-new-7rows.png");
    let seed = repo_root().join("fishao_market/seed.json");
    assert!(fixture.exists(), "shop fixture must exist");
    assert!(seed.exists(), "seed.json must exist");

    let seed_json: serde_json::Value =
        serde_json::from_str(&fs::read_to_string(&seed).expect("read seed.json"))
            .expect("parse seed.json");
    let catalog_rows = seed_json["catalog"].as_array().expect("catalog array");
    let owned_fish: Vec<(u16, String, String)> = catalog_rows
        .iter()
        .map(|row| {
            (
                row[0].as_u64().unwrap() as u16,
                row[1].as_str().unwrap().to_owned(),
                row[2].as_str().unwrap().to_owned(),
            )
        })
        .collect();
    let borrowed: Vec<(u16, &str, &str)> = owned_fish
        .iter()
        .map(|(id, cs, en)| (*id, cs.as_str(), en.as_str()))
        .collect();

    let db_path = temp_db_path("replay7_names");
    create_test_db(&db_path, &borrowed);
    let db = FishHudDb::open(&db_path).expect("open db");

    let bin = env!("CARGO_BIN_EXE_fishao-hud-rs");
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0, |d| d.as_nanos());
    let preview_path = std::env::temp_dir().join(format!(
        "fishao_hud_names_preview_{}_{nanos}.png",
        std::process::id()
    ));
    let _ = fs::remove_file(&preview_path);

    let output = Command::new(bin)
        .args([
            "--hud-stream",
            "--replay",
            fixture.to_str().unwrap(),
            "--db",
            db_path.to_str().unwrap(),
            "--style",
            "inline_pills",
            "--lang",
            "cs",
            "--render-preview",
            preview_path.to_str().unwrap(),
        ])
        .output()
        .expect("spawn fishao-hud-rs without --descriptors");

    assert!(
        output.status.success(),
        "fishao-hud-rs failed without descriptors: stderr={}",
        String::from_utf8_lossy(&output.stderr)
    );

    let stdout = String::from_utf8(output.stdout).expect("utf-8 stdout");
    let lines: Vec<&str> = stdout.lines().filter(|l| !l.trim().is_empty()).collect();
    assert_eq!(lines.len(), 2, "expected status + frame JSON lines");

    let status: serde_json::Value = serde_json::from_str(lines[0]).expect("parse status JSON");
    assert_eq!(status["type"], "status");
    assert_eq!(status["db_fish"], 615);
    assert_eq!(status["descriptors"], 0);
    assert_eq!(status["recognition"], "names");

    let frame: serde_json::Value = serde_json::from_str(lines[1]).expect("parse frame JSON");
    assert_eq!(frame["type"], "frame");
    assert_eq!(frame["shop_open"], true);
    let rows = frame["rows"].as_array().expect("rows array");
    assert_eq!(rows.len(), 7);

    let expected_ids: [u64; 7] = [85, 90, 16, 64, 58, 1116, 73];
    for ((idx, row), &expected_id) in rows.iter().enumerate().zip(expected_ids.iter()) {
        assert_eq!(row["row_index"], idx);
        assert_eq!(row["fish_id"], expected_id);
        let expected = db.get(expected_id as u16, false).expect("fish in DB");
        assert_eq!(row["name_cs"].as_str(), Some(expected.name_cs.as_str()));
        assert_eq!(row["observed_low"].as_i64(), expected.observed_low);
        assert_eq!(row["observed_high"].as_i64(), expected.observed_high);
    }

    let orig = read_png_file(&fixture).expect("read fixture");
    let rendered = read_png_file(&preview_path).expect("read rendered preview");
    assert_eq!(rendered.width, orig.width);
    assert_eq!(rendered.height, orig.height);
    assert_ne!(rendered.pixels, orig.pixels);

    // Explicitly requesting icons without --descriptors must fail cleanly.
    let bad = Command::new(bin)
        .args([
            "--hud-stream",
            "--replay",
            fixture.to_str().unwrap(),
            "--db",
            db_path.to_str().unwrap(),
            "--recognition",
            "icons",
        ])
        .output()
        .expect("spawn icons without descriptors");
    assert!(!bad.status.success());

    let _ = fs::remove_file(&preview_path);
    let _ = fs::remove_file(&db_path);
}
