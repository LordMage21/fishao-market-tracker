use std::path::PathBuf;

use fishao_hud::capture::Rect;
use fishao_hud::overlay::layout::{
    compute_overlay_placement, overlay_footprint_rects, stable_seven_slot_height,
    standard_row_height, HUD_FRAME_BORDER, HUD_HEADER_HEIGHT,
};
use fishao_hud::overlay::render::{composite_over_rgb, HudRenderer};
use fishao_hud::overlay::{HudLang, HudStyle, OverlayCanvas, OverlayRow, ScoreTier};
use fishao_hud::shop::segment::{detect_shop_geometry, DetectedRow, ShopGeometry};
use fishao_hud::shop::stream::{FrameMeta, StreamRow};
use fishao_hud::shop::text_mask::RgbImage;

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..")
}

fn synthetic_geom(row_count: usize) -> (ShopGeometry, FrameMeta) {
    let list_x = 120;
    let list_y = 140;
    let list_w = 500;
    let row_h = (list_w as f32 * 0.0984).round() as i32; // 49 px
    let list_h = row_h * row_count as i32;
    let list_box = Rect {
        x: list_x,
        y: list_y,
        width: list_w,
        height: list_h,
    };
    let frame = Rect {
        x: list_x - 20,
        y: list_y - 70,
        width: list_w + 40,
        height: list_h + 100,
    };
    let title_box = Rect {
        x: frame.x,
        y: frame.y,
        width: frame.width,
        height: 70,
    };
    let rows = (0..row_count)
        .map(|i| {
            DetectedRow::from_row_rect(
                Rect {
                    x: list_x,
                    y: list_y + i as i32 * row_h,
                    width: list_w,
                    height: row_h,
                },
                i,
            )
        })
        .collect();
    let meta = FrameMeta {
        frame_width: 1280,
        frame_height: 800,
        origin_x: 100,
        origin_y: 50,
        dpr: 1.0,
        monitor_x: Some(0),
        monitor_y: Some(0),
        monitor_name: "TEST".to_owned(),
    };
    (
        ShopGeometry {
            frame,
            list_box,
            title_box,
            rows,
        },
        meta,
    )
}

fn sample_stream_row(det: &DetectedRow, score: f64, shiny: bool, estimated: bool) -> StreamRow {
    StreamRow {
        row_index: det.index,
        rect: [det.rect.x, det.rect.y, det.rect.width, det.rect.height],
        fish_id: (det.index + 1) as u16,
        name_cs: "Kapr obecný".to_owned(),
        name_en: "Common Carp".to_owned(),
        shiny,
        confidence: 0.96,
        live_price: Some(18),
        count: Some(3),
        today_price: Some(18),
        observed_low: if estimated { None } else { Some(8) },
        observed_high: if estimated { None } else { Some(20) },
        typical_price: Some(14.0),
        custom_low: Some(7),
        custom_high: Some(21),
        sale_target: Some(20.0),
        sale_score: Some(score),
        sale_score_tone: if score >= 90.0 {
            "good".to_owned()
        } else if score >= 65.0 {
            "mid".to_owned()
        } else {
            "low".to_owned()
        },
    }
}

fn make_rows(geom: &ShopGeometry, lang: HudLang) -> Vec<OverlayRow> {
    let scores = [96.0, 74.0, 42.0, 100.0, 88.5, 65.0, 50.0];
    geom.rows
        .iter()
        .enumerate()
        .map(|(i, det)| {
            let sr = sample_stream_row(det, scores[i % scores.len()], i == 1, i % 3 == 2);
            HudRenderer::build_overlay_row(&sr, det.icon_rect, lang)
        })
        .collect()
}

fn count_visible_pixels(canvas: &OverlayCanvas, y0: u32, y1: u32) -> usize {
    let y_start = y0.min(canvas.height);
    let y_end = y1.min(canvas.height);
    let mut count = 0usize;
    for y in y_start..y_end {
        for x in 0..canvas.width {
            let idx = (y as usize * canvas.width as usize + x as usize) * 4;
            if canvas.data[idx + 3] > 0 {
                count += 1;
            }
        }
    }
    count
}

fn assert_premultiplied_invariant(canvas: &OverlayCanvas) {
    for px in canvas.data.chunks_exact(4) {
        let (b, g, r, a) = (px[0], px[1], px[2], px[3]);
        assert!(
            b <= a && g <= a && r <= a,
            "premultiplied invariant violated: BGRA=({b},{g},{r},{a})"
        );
    }
}

#[test]
fn build_overlay_row_matches_rust_bridge_formatting() {
    let (geom, _) = synthetic_geom(3);

    // High observed score, Czech decimal formatting is integer when exact.
    let sr_high = sample_stream_row(&geom.rows[0], 95.0, false, false);
    let row_high = HudRenderer::build_overlay_row(&sr_high, geom.rows[0].icon_rect, HudLang::Cs);
    assert_eq!(row_high.display_name, "Kapr obecný");
    assert_eq!(row_high.tier, Some(ScoreTier::High));
    assert!(row_high.score_is_high);
    assert_eq!(row_high.compact_range_text, "8–20");
    assert_eq!(row_high.min_text, "8 FB");
    assert_eq!(row_high.max_text, "20 FB");
    assert_eq!(row_high.score_text, "95 %");

    // Estimated score (no observed_high) uses '~' prefix and Czech comma.
    let sr_est = sample_stream_row(&geom.rows[1], 74.3, true, true);
    let row_est = HudRenderer::build_overlay_row(&sr_est, geom.rows[1].icon_rect, HudLang::Cs);
    assert_eq!(row_est.tier, Some(ScoreTier::Mid));
    assert!(!row_est.score_is_high);
    assert!(row_est.range_is_estimate);
    assert_eq!(row_est.compact_range_text, "~7–21");
    assert_eq!(row_est.min_text, "~7 FB");
    assert_eq!(row_est.max_text, "~21 FB");
    assert_eq!(row_est.score_text, "~74,3 %");

    // English language uses dot decimal and EN name; 100 stays exact 100 %.
    let sr_100 = sample_stream_row(&geom.rows[2], 100.0, false, false);
    let row_100 = HudRenderer::build_overlay_row(&sr_100, geom.rows[2].icon_rect, HudLang::En);
    assert_eq!(row_100.display_name, "Common Carp");
    assert_eq!(row_100.score_text, "100 %");

    let sr_low = sample_stream_row(&geom.rows[2], 64.9, false, true);
    let row_low = HudRenderer::build_overlay_row(&sr_low, geom.rows[2].icon_rect, HudLang::En);
    assert_eq!(row_low.tier, Some(ScoreTier::Low));
    assert_eq!(row_low.score_text, "~64.9 %");
}

#[test]
fn placement_height_is_stable_across_1_2_4_7_rows() {
    for style in HudStyle::ALL {
        let mut expected_h = None;
        for n in [1, 2, 4, 7] {
            let (geom, meta) = synthetic_geom(n);
            let placement = compute_overlay_placement(&geom, &meta, style);
            let expected_body = stable_seven_slot_height(geom.list_box);
            match style {
                HudStyle::SidePanel => {
                    assert_eq!(
                        placement.height as i32,
                        expected_body + HUD_FRAME_BORDER * 2 + HUD_HEADER_HEIGHT
                    );
                }
                _ => assert_eq!(placement.height as i32, expected_body),
            }
            if let Some(prev) = expected_h {
                assert_eq!(
                    placement.height, prev,
                    "style {style:?} resized between row counts (n={n})"
                );
            } else {
                expected_h = Some(placement.height);
            }
        }
    }
}

#[test]
fn all_styles_render_and_leave_unused_slots_transparent() {
    let renderer = HudRenderer::new();
    let frame_bg = RgbImage::filled(1280, 800, [240, 232, 210]);

    for style in HudStyle::ALL {
        for n in [1, 2, 4, 7] {
            let (geom, meta) = synthetic_geom(n);
            let placement = compute_overlay_placement(&geom, &meta, style);
            let rows = make_rows(&geom, HudLang::Cs);
            let mut canvas = OverlayCanvas::new(placement.width, placement.height);

            renderer.render(
                &mut canvas,
                placement,
                &geom,
                &rows,
                Some(&frame_bg),
                style,
                HudLang::Cs,
                1.0,
            );

            assert_eq!(canvas.width, placement.width);
            assert_eq!(canvas.height, placement.height);
            assert_premultiplied_invariant(&canvas);

            let active_visible = count_visible_pixels(&canvas, 0, canvas.height);
            assert!(
                active_visible > 100,
                "expected visible pixels for {style:?} n={n}, got {active_visible}"
            );

            if n < 7 {
                let row_h = standard_row_height(geom.list_box).round() as u32;
                let unused_start = match style {
                    HudStyle::SidePanel => {
                        (HUD_FRAME_BORDER * 2 + HUD_HEADER_HEIGHT) as u32 + n as u32 * row_h + 2
                    }
                    _ => n as u32 * row_h + 2,
                };
                let unused_visible = count_visible_pixels(&canvas, unused_start, canvas.height);
                assert_eq!(
                    unused_visible, 0,
                    "unused slots below n={n} must stay alpha=0 for {style:?} (y={unused_start}..{})",
                    canvas.height
                );
            }
        }
    }

    // Opacity clamping scales premultiplied alpha cleanly.
    let (geom, meta) = synthetic_geom(2);
    let placement = compute_overlay_placement(&geom, &meta, HudStyle::InlinePills);
    let rows = make_rows(&geom, HudLang::En);
    let mut full_canvas = OverlayCanvas::new(placement.width, placement.height);
    let mut dim_canvas = OverlayCanvas::new(placement.width, placement.height);
    renderer.render(
        &mut full_canvas,
        placement,
        &geom,
        &rows,
        None,
        HudStyle::InlinePills,
        HudLang::En,
        1.0,
    );
    renderer.render(
        &mut dim_canvas,
        placement,
        &geom,
        &rows,
        None,
        HudStyle::InlinePills,
        HudLang::En,
        0.5,
    );
    assert_premultiplied_invariant(&dim_canvas);
    let max_full_a = full_canvas.data.iter().skip(3).step_by(4).copied().max().unwrap_or(0);
    let max_dim_a = dim_canvas.data.iter().skip(3).step_by(4).copied().max().unwrap_or(0);
    assert_eq!(max_full_a, 255);
    assert!((126..=130).contains(&max_dim_a), "unexpected dimmed alpha {max_dim_a}");
}

#[test]
fn overlay_footprint_rects_match_style_visibility() {
    let (geom, _) = synthetic_geom(3);

    let inline = overlay_footprint_rects(HudStyle::InlinePills, &geom, 1.0);
    assert_eq!(inline.len(), 3);
    for (det, r) in geom.rows.iter().zip(&inline) {
        assert!(!r.is_empty());
        assert!(r.x >= geom.list_box.x && r.right() <= geom.list_box.right());
        assert!(r.y >= det.rect.y - 3 && r.bottom() <= det.rect.bottom() + 3);
    }

    let corner = overlay_footprint_rects(HudStyle::CornerGauge, &geom, 1.0);
    assert_eq!(corner.len(), 9);
    for r in &corner {
        assert!(!r.is_empty());
        assert!(r.x >= geom.list_box.x && r.right() <= geom.list_box.right());
        assert!(r.y >= geom.list_box.y && r.bottom() <= geom.list_box.bottom());
    }

    assert!(overlay_footprint_rects(HudStyle::FloatingTabs, &geom, 1.0).is_empty());
    assert!(overlay_footprint_rects(HudStyle::SidePanel, &geom, 1.0).is_empty());
}

#[test]
fn renders_real_shop_fixtures_end_to_end() {
    let renderer = HudRenderer::new();
    let fixture_paths = [
        repo_root().join("tests/fixtures/shop-new-7rows.png"),
        repo_root().join("local_data/shop_screenshots/shop_filtered_2rows_br.png"),
    ];

    for (idx, path) in fixture_paths.iter().enumerate() {
        if !path.is_file() {
            assert_ne!(idx, 0, "required fixture missing: {}", path.display());
            continue;
        }
        let img = RgbImage::load_png(path).expect("load fixture PNG");
        let geom = detect_shop_geometry(&img)
            .unwrap_or_else(|| panic!("failed to detect shop geometry in {}", path.display()));
        assert!(!geom.rows.is_empty());

        let meta = FrameMeta {
            frame_width: img.width,
            frame_height: img.height,
            origin_x: 0,
            origin_y: 0,
            dpr: 1.0,
            monitor_x: Some(0),
            monitor_y: Some(0),
            monitor_name: "FIXTURE".to_owned(),
        };
        let rows = make_rows(&geom, HudLang::Cs);

        for style in HudStyle::ALL {
            let placement = compute_overlay_placement(&geom, &meta, style);
            let mut canvas = OverlayCanvas::new(placement.width, placement.height);
            renderer.render(
                &mut canvas,
                placement,
                &geom,
                &rows,
                Some(&img),
                style,
                HudLang::Cs,
                0.95,
            );
            assert_premultiplied_invariant(&canvas);
            assert!(
                count_visible_pixels(&canvas, 0, canvas.height) > 100,
                "empty render for {style:?} on {}",
                path.display()
            );

            let composited = composite_over_rgb(&img, &canvas, placement.x, placement.y);
            assert_eq!(composited.width, img.width);
            assert_eq!(composited.height, img.height);
            assert_ne!(
                composited.data, img.data,
                "composite produced no visible change for {style:?} on {}",
                path.display()
            );
        }
    }
}
