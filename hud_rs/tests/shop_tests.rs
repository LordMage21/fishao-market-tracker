use std::path::PathBuf;

use fishao_hud::shop::{
    decode_fmd3, detect_shop_geometry, encode_fmd3, srgb_to_lab, FishDescriptor, IconMatcher,
    RgbImage, RgbaImage, FMD3_HEADER_LEN, FMD3_RECORD_LEN,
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
    for (i, r) in geom.rows.iter().enumerate() {
        assert_eq!(r.index, i);
        assert!(r.icon_rect.width > 40 && r.icon_rect.height > 25);
        assert!(r.name_rect.width > 80 && r.name_rect.height > 15);
        // Icon frame is anchored to the fixed row pitch, not detected slice height.
        assert_eq!(r.icon_rect.width, first_icon.width);
        assert_eq!(r.icon_rect.height, first_icon.height);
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
