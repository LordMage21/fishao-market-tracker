use std::fs;
use std::path::PathBuf;

use fishao_hud::capture::Rect;
use fishao_hud::shop::{
    decode_fmd3, detect_shop_geometry, encode_fmd3, srgb_to_lab, FishDescriptor, IconMatcher,
    NameMatcher, RgbImage, RgbaImage, FMD3_HEADER_LEN, FMD3_RECORD_LEN,
};

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..")
}

fn fill_rect(img: &mut RgbImage, x0: i32, y0: i32, x1: i32, y1: i32, rgb: [u8; 3]) {
    let sx0 = x0.max(0) as u32;
    let sy0 = y0.max(0) as u32;
    let sx1 = (x1 as u32).min(img.width);
    let sy1 = (y1 as u32).min(img.height);
    for y in sy0..sy1 {
        for x in sx0..sx1 {
            img.set_pixel(x, y, rgb);
        }
    }
}

#[test]
fn segment_fixture_shop_new_7rows() {
    let fixture = repo_root().join("tests/fixtures/shop-new-7rows.png");
    let img = RgbImage::load_png(&fixture).expect("load fixture");
    let geom = detect_shop_geometry(&img).expect("detect shop in shop-new-7rows.png");
    assert_eq!(
        geom.rows.len(),
        7,
        "expected 7 rows in shop-new-7rows.png, got {}",
        geom.rows.len()
    );
    let first_icon = geom.rows[0].icon_rect;
    let first_name = geom.rows[0].name_rect;
    for (i, r) in geom.rows.iter().enumerate() {
        assert_eq!(r.index, i);
        assert!(r.icon_rect.width > 40 && r.icon_rect.height > 25);
        assert!(r.name_rect.width > 80 && r.name_rect.height > 15);
        // Both frames are anchored to the fixed row pitch, not detected slice height.
        assert_eq!(r.icon_rect.width, first_icon.width);
        assert_eq!(r.icon_rect.height, first_icon.height);
        assert_eq!(r.name_rect.width, first_name.width);
        assert_eq!(r.name_rect.height, first_name.height);
    }
}

#[test]
fn segment_synthetic_masked_1_to_6_rows_cream_black_and_wood() {
    let fixture = repo_root().join("tests/fixtures/shop-new-7rows.png");
    let img = RgbImage::load_png(&fixture).expect("load fixture");
    let base = detect_shop_geometry(&img).expect("detect base 7 rows");
    assert_eq!(base.rows.len(), 7);

    let overlays = [
        ("cream", [248, 241, 224]),
        ("black", [0, 0, 0]),
        ("wood", [116, 54, 0]),
    ];

    for (label, color) in overlays {
        for keep in 1..=6usize {
            let mut masked = img.clone();
            let cut_y = base.rows[keep - 1].rect.bottom() as i32;
            fill_rect(
                &mut masked,
                base.list_box.x,
                cut_y,
                base.list_box.right() as i32,
                base.list_box.bottom() as i32,
                color,
            );
            let det = detect_shop_geometry(&masked)
                .unwrap_or_else(|| panic!("failed to detect shop with {keep} rows ({label})"));
            assert_eq!(
                det.rows.len(),
                keep,
                "expected {keep} rows with {label} mask, got {}",
                det.rows.len()
            );
        }
    }
}

#[test]
fn gradient_background_with_edge_touching_fish_is_removed() {
    // Vertical card gradient (extremes differ from the global median by > 36,
    // the flood-fill threshold) with a wide fish touching both frame edges.
    let w = 145u32;
    let h = 53u32;
    let mut slot = RgbImage::new(w, h, vec![0u8; (w * h * 3) as usize]).unwrap();
    for y in 0..h {
        let t = y as f32 / (h - 1) as f32;
        let rgb = [
            (255.0 * (1.0 - t) + 240.0 * t).round() as u8,
            (245.0 * (1.0 - t) + 215.0 * t).round() as u8,
            (220.0 * (1.0 - t) + 140.0 * t).round() as u8,
        ];
        for x in 0..w {
            slot.set_pixel(x, y, rgb);
        }
    }
    // Fish spans the full frame width in the middle rows (touches both borders).
    for y in 20..33 {
        for x in 0..w {
            slot.set_pixel(x, y, [80, 80, 90]);
        }
    }
    let desc = FishDescriptor::from_shop_slot(&slot).expect("extract query descriptor");
    // Top and bottom rows contain only card background and must be empty.
    let top: u32 = desc.occ_32x12[0..32].iter().map(|&v| v as u32).sum();
    let bottom: u32 = desc.occ_32x12[(11 * 32)..(12 * 32)].iter().map(|&v| v as u32).sum();
    assert_eq!(top, 0, "gradient background leaked into top occupancy row");
    assert_eq!(bottom, 0, "gradient background leaked into bottom occupancy row");
    let middle: u32 = desc.occ_32x12[(5 * 32)..(6 * 32)].iter().map(|&v| v as u32).sum();
    assert!(middle > 0, "fish body should be present in middle rows");
}

#[test]
fn fmd3_roundtrip_and_fixed_frame_matching() {
    // Verify sRGB->CIELAB reference points (black, white).
    let black = srgb_to_lab([0, 0, 0]);
    assert!(black[0].abs() < 0.01);
    let white = srgb_to_lab([255, 255, 255]);
    assert!((white[0] - 100.0).abs() < 0.05);

    // Build two distinct synthetic RGBA fish sprites.
    let make_sprite = |w: u32, h: u32, body: [u8; 3], stripe: [u8; 3]| -> RgbaImage {
        let mut data = vec![0u8; (w * h * 4) as usize];
        let cx = w as f32 / 2.0;
        let cy = h as f32 / 2.0;
        for y in 0..h {
            for x in 0..w {
                let dx = (x as f32 - cx) / (cx * 0.85);
                let dy = (y as f32 - cy) / (cy * 0.70);
                if dx * dx + dy * dy <= 1.0 {
                    let c = if (x / 10) % 2 == 0 { body } else { stripe };
                    let i = ((y * w + x) * 4) as usize;
                    data[i] = c[0];
                    data[i + 1] = c[1];
                    data[i + 2] = c[2];
                    data[i + 3] = 255;
                }
            }
        }
        RgbaImage::new(w, h, data).unwrap()
    };

    let fish_a = make_sprite(120, 60, [220, 60, 40], [250, 220, 180]); // orange/white clownfish-like
    let fish_b = make_sprite(120, 60, [40, 110, 210], [80, 180, 240]); // blue fish
    let desc_a = FishDescriptor::from_rgba(102, &fish_a, 16).unwrap();
    let desc_b = FishDescriptor::from_rgba(85, &fish_b, 16).unwrap();

    // Round-trip FMD3 encoding/decoding.
    let encoded = encode_fmd3(&[desc_a.clone(), desc_b.clone()]);
    assert_eq!(encoded.len(), FMD3_HEADER_LEN + 2 * FMD3_RECORD_LEN);
    let decoded = decode_fmd3(&encoded).expect("decode FMD3");
    assert_eq!(decoded.len(), 2);
    assert_eq!(decoded[0], desc_a);
    assert_eq!(decoded[1], desc_b);

    let matcher = IconMatcher::from_fmd3_bytes(&encoded).unwrap();

    // Composite stretched fish_a onto a yellow gradient shop slot.
    let mut slot = RgbImage::filled(140, 60, [252, 232, 172]);
    for y in 0..slot.height {
        let t = y as f32 / (slot.height - 1) as f32;
        let bg = [
            (254.0 - 3.0 * t).round() as u8,
            (237.0 - 10.0 * t).round() as u8,
            (182.0 - 20.0 * t).round() as u8,
        ];
        for x in 0..slot.width {
            slot.set_pixel(x, y, bg);
        }
    }
    // Stretch horizontally 1.33x and draw onto slot center.
    let q_sprite = make_sprite(100, 40, [220, 60, 40], [250, 220, 180]);
    for y in 0..q_sprite.height {
        for x in 0..q_sprite.width {
            let i = ((y * q_sprite.width + x) * 4) as usize;
            if q_sprite.data[i + 3] > 0 {
                slot.set_pixel(
                    x + 20,
                    y + 10,
                    [q_sprite.data[i], q_sprite.data[i + 1], q_sprite.data[i + 2]],
                );
            }
        }
    }

    let best = matcher
        .match_shop_slot(&slot, 1)
        .into_iter()
        .next()
        .expect("match slot");
    assert_eq!(best.fish_id, 102);
}

fn load_seed_catalog() -> Vec<(u16, String, String)> {
    let seed = repo_root().join("fishao_market/seed.json");
    let parsed: serde_json::Value =
        serde_json::from_str(&fs::read_to_string(&seed).expect("read seed.json"))
            .expect("parse seed.json");
    parsed["catalog"]
        .as_array()
        .expect("catalog array")
        .iter()
        .map(|row| {
            (
                row[0].as_u64().unwrap() as u16,
                row[1].as_str().unwrap().to_owned(),
                row[2].as_str().unwrap().to_owned(),
            )
        })
        .collect()
}

fn draw_synthetic_name_row(text: &str, px_size: f32) -> RgbImage {
    let font_bytes = include_bytes!("../assets/Carlito-Bold.ttf");
    let font = fontdue::Font::from_bytes(font_bytes as &[u8], fontdue::FontSettings::default())
        .expect("load Carlito-Bold");
    let w = 240u32;
    let h = 32u32;
    let mut img = RgbImage::filled(w, h, [248, 241, 224]);
    let baseline = 21i32;
    let mut pen_x = 4.0f32;
    let mut prev: Option<char> = None;
    for ch in text.chars() {
        if let Some(p) = prev {
            if let Some(k) = font.horizontal_kern(p, ch, px_size) {
                pen_x += k;
            }
        }
        let (m, bmp) = font.rasterize(ch, px_size);
        let gx0 = pen_x.round() as i32 + m.xmin;
        let gy0 = baseline - m.ymin - m.height as i32;
        for ry in 0..m.height {
            let dy = gy0 + ry as i32;
            if dy < 0 || dy >= h as i32 {
                continue;
            }
            for rx in 0..m.width {
                let dx = gx0 + rx as i32;
                if dx < 0 || dx >= w as i32 {
                    continue;
                }
                let cov = bmp[ry * m.width + rx];
                if cov >= 96 {
                    img.set_pixel(dx as u32, dy as u32, [245, 200, 18]);
                } else if cov >= 36 {
                    img.set_pixel(dx as u32, dy as u32, [50, 32, 12]);
                }
            }
        }
        pen_x += m.advance_width;
        prev = Some(ch);
    }
    img
}

#[test]
fn name_matcher_recognizes_all_7_rows_in_shop_fixture() {
    let fixture = repo_root().join("tests/fixtures/shop-new-7rows.png");
    let img = RgbImage::load_png(&fixture).expect("load fixture");
    let geom = detect_shop_geometry(&img).expect("detect shop");
    assert_eq!(geom.rows.len(), 7);

    let catalog = load_seed_catalog();
    let matcher = NameMatcher::from_catalog(&catalog, 1).expect("build NameMatcher");
    assert_eq!(matcher.len(), 615);

    let expected_ids: [u16; 7] = [85, 90, 16, 64, 58, 1116, 73];
    for (row, &expected_id) in geom.rows.iter().zip(expected_ids.iter()) {
        let matched = matcher
            .match_name_rect(&img, row.name_rect, None)
            .unwrap_or_else(|| panic!("row {} should match fish #{expected_id}", row.index));
        assert_eq!(
            matched.fish_id, expected_id,
            "row {} mismatched: got #{} (score={:.3}, conf={:.2}), expected #{expected_id}",
            row.index, matched.fish_id, matched.score, matched.confidence
        );
        assert!(matched.confidence >= 0.50);
    }
}

#[test]
fn name_matcher_survives_inline_pills_occlusion() {
    let fixture = repo_root().join("tests/fixtures/shop-new-7rows.png");
    let mut img = RgbImage::load_png(&fixture).expect("load fixture");
    let geom = detect_shop_geometry(&img).expect("detect shop");
    assert_eq!(geom.rows.len(), 7);

    // Paint synthetic InlinePills pastel rectangles over x >= 0.501 * rw on every row,
    // covering the right tail of long names such as "Hlaváčovec černoploutvý".
    for row in &geom.rows {
        let rw = row.rect.width as f32;
        let px0 = row.rect.x + (rw * 0.501).round() as i32;
        let px1 = row.rect.x + (rw * 0.592).round() as i32;
        fill_rect(
            &mut img,
            px0,
            row.rect.y,
            px1,
            row.rect.bottom() as i32,
            [0xdf, 0xf6, 0xea],
        );
    }

    let catalog = load_seed_catalog();
    let matcher = NameMatcher::from_catalog(&catalog, 2).expect("build NameMatcher");
    let expected_ids: [u16; 7] = [85, 90, 16, 64, 58, 1116, 73];
    for (row, &expected_id) in geom.rows.iter().zip(expected_ids.iter()) {
        let occ_x = row.rect.x + (row.rect.width as f32 * 0.501).round() as i32;
        let matched = matcher
            .match_name_rect(&img, row.name_rect, Some(occ_x))
            .unwrap_or_else(|| {
                panic!(
                    "occluded row {} should still match fish #{expected_id}",
                    row.index
                )
            });
        assert_eq!(
            matched.fish_id, expected_id,
            "occluded row {} mismatched: got #{}, expected #{expected_id}",
            row.index, matched.fish_id
        );
    }
}

#[test]
fn name_matcher_handles_english_long_seadragon_and_rejects_empty() {
    let catalog = load_seed_catalog();
    let matcher = NameMatcher::from_catalog(&catalog, 3).expect("build NameMatcher");

    let cases: [(&str, u16, f32, Option<i32>); 6] = [
        ("Řasovník rozedraný", 271, 17.0, None),
        ("Řasovník rozedraný", 271, 17.0, Some(126)),
        ("Řasovník protáhlý", 726, 17.0, Some(126)),
        ("Leafy Seadragon", 271, 18.0, None),
        ("Rainbow Trout", 58, 18.0, None),
        ("Brown Trout", 128, 18.0, None),
    ];
    for (text, expected_id, px, occ) in cases {
        let img = draw_synthetic_name_row(text, px);
        let rect = Rect {
            x: 0,
            y: 0,
            width: img.width as i32,
            height: img.height as i32,
        };
        let matched = matcher
            .match_name_rect(&img, rect, occ)
            .unwrap_or_else(|| panic!("expected match for '{text}' (occ={occ:?})"));
        assert_eq!(
            matched.fish_id, expected_id,
            "for '{text}' (occ={occ:?}): got #{}, expected #{expected_id}",
            matched.fish_id
        );
    }

    // Empty cream row and non-yellow noise must return None.
    let empty = RgbImage::filled(180, 26, [248, 241, 224]);
    let full = Rect {
        x: 0,
        y: 0,
        width: 180,
        height: 26,
    };
    assert!(matcher.match_name_rect(&empty, full, None).is_none());
}
