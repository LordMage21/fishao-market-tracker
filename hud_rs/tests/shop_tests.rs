use std::path::PathBuf;

use fishao_hud::shop::{
    decode_fmd2, detect_shop_geometry, encode_fmd2, extract_price_from_text, normalize_name,
    orange_price_mask, parse_name_and_count, soft_rgb_yellow, srgb_to_lab, CatalogMatcher,
    FishDescriptor, IconMatcher, RgbImage, RgbaImage, FMD2_HEADER_LEN, FMD2_RECORD_LEN,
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
fn catalog_matches_all_615_cs_and_en_names() {
    let seed_path = repo_root().join("fishao_market/seed.json");
    let matcher = CatalogMatcher::from_seed_json(&seed_path).expect("load seed.json");
    assert_eq!(matcher.len(), 615, "expected 615 fish in seed.json");

    for entry in matcher.entries() {
        assert_eq!(
            matcher.match_name(&entry.name_cs),
            Some(entry.id),
            "CS exact failed for {} ({})",
            entry.id,
            entry.name_cs
        );
        assert_eq!(
            matcher.match_name(&entry.name_en),
            Some(entry.id),
            "EN exact failed for {} ({})",
            entry.id,
            entry.name_en
        );
        let folded = normalize_name(&entry.name_cs);
        assert_eq!(
            matcher.match_name(&folded),
            Some(entry.id),
            "CS folded failed for {} ({folded})",
            entry.id
        );
    }

    // Fuzzy matches with minor OCR errors.
    assert_eq!(
        matcher.match_name("Kapr lyse"),
        Some(matcher.match_name("Kapr lysec").unwrap())
    );
    assert_eq!(matcher.match_name("Parma obecna"), Some(16));
    assert_eq!(matcher.match_name("Common Carp"), Some(28));
    assert_eq!(matcher.match_name("x"), None);
    assert_eq!(matcher.match_name("zzzzzzqqqqq"), None);
}

#[test]
fn text_helpers_parse_count_shiny_and_price() {
    let (name, count, shiny) = parse_name_and_count("Barbel (3)");
    assert_eq!(name, "Barbel");
    assert_eq!(count, Some(3));
    assert!(!shiny);

    let (name, count, shiny) = parse_name_and_count("Zářivý Kapr obecný [12]");
    assert_eq!(name, "Kapr obecný");
    assert_eq!(count, Some(12));
    assert!(shiny);

    assert_eq!(extract_price_from_text("23"), Some(23));
    assert_eq!(extract_price_from_text("Sell: lO5"), Some(105));
    assert_eq!(extract_price_from_text("no digits"), None);
}

#[test]
fn soft_rgb_yellow_and_orange_price_mask_isolate_ink() {
    // Yellow fill with brown outline on cream background.
    let mut img = RgbImage::filled(40, 20, [248, 241, 224]);
    fill_rect(&mut img, 9, 4, 21, 16, [84, 49, 1]);
    fill_rect(&mut img, 11, 6, 19, 14, [251, 206, 0]);
    let masked = soft_rgb_yellow(&img);
    assert!(masked.width > 0 && masked.height > 0);
    // Center pixel should be dark ink (low gray value), border should be white (255).
    assert!(masked.pixel(masked.width / 2, masked.height / 2)[0] < 40);
    assert_eq!(masked.pixel(0, 0), [255, 255, 255]);

    // Orange price digit on cream background.
    let mut pimg = RgbImage::filled(40, 20, [248, 241, 224]);
    fill_rect(&mut pimg, 12, 6, 20, 14, [253, 137, 50]);
    let pmasked = orange_price_mask(&pimg);
    assert!(pmasked.pixel(pmasked.width / 2, pmasked.height / 2)[0] < 60);
    assert_eq!(pmasked.pixel(0, 0), [255, 255, 255]);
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
    for (i, r) in geom.rows.iter().enumerate() {
        assert_eq!(r.index, i);
        assert!(r.icon_rect.width > 40 && r.icon_rect.height > 25);
        assert!(r.name_rect.width > 80 && r.name_rect.height > 15);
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
fn fmd2_roundtrip_and_aspect_invariant_matching() {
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

    // Round-trip FMD2 encoding/decoding.
    let encoded = encode_fmd2(&[desc_a.clone(), desc_b.clone()]);
    assert_eq!(encoded.len(), FMD2_HEADER_LEN + 2 * FMD2_RECORD_LEN);
    let decoded = decode_fmd2(&encoded).expect("decode FMD2");
    assert_eq!(decoded.len(), 2);
    assert_eq!(decoded[0], desc_a);
    assert_eq!(decoded[1], desc_b);

    let matcher = IconMatcher::from_fmd2_bytes(&encoded).unwrap();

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
