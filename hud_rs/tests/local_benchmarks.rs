//! Local-only exhaustive benchmarks (`#[ignore]` so CI stays green without local assets).
//!
//! Run with:
//! ```sh
//! cargo test --release --all-features --test local_benchmarks -- --ignored --nocapture
//! ```

use std::collections::HashMap;
use std::fs;
#[cfg(any(feature = "ocr-ort", feature = "ocr-ocrs"))]
use std::path::Path;
use std::path::PathBuf;
use std::time::Instant;

use fishao_hud::shop::{
    detect_shop_geometry, normalize_name, CatalogMatcher, FishDescriptor, FishRecognizer,
    IconMatcher, IconMatcherRecognizer, RgbImage, RgbaImage,
};
#[cfg(any(feature = "ocr-ort", feature = "ocr-ocrs"))]
use fishao_hud::shop::{soft_rgb_yellow_with_params, YellowMaskParams};

#[cfg(feature = "ocr-ort")]
use fishao_hud::shop::{OrtOcrConfig, OrtOcrRecognizer};

#[cfg(feature = "ocr-ocrs")]
use fishao_hud::shop::OcrsRecognizer;

const LOCAL_DATA: &str = "/home/nemo/Projects/fishao-market-tracker/local_data";
#[cfg(feature = "ocr-ort")]
const ORT_MODEL: &str = "/home/nemo/Projects/fishao-market-tracker/.venv-linux/lib/python3.14/site-packages/rapidocr_onnxruntime/models/ch_PP-OCRv3_rec_infer.onnx";
#[cfg(feature = "ocr-ort")]
const ORT_DYLIB: &str = "/home/nemo/Projects/fishao-market-tracker/.venv-linux/lib/python3.14/site-packages/onnxruntime/capi/libonnxruntime.so.1.32.0";
#[cfg(feature = "ocr-ocrs")]
const OCRS_DET_MODEL: &str =
    "/home/nemo/Projects/fishao-market-tracker/local_data/models/text-detection.onnx";
#[cfg(feature = "ocr-ocrs")]
const OCRS_REC_MODEL: &str =
    "/home/nemo/Projects/fishao-market-tracker/local_data/models/text-recognition.onnx";
const FONT_PATH: &str = "/usr/share/fonts/noto/NotoSans-Bold.ttf";

fn repo_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..")
}

fn load_catalog() -> CatalogMatcher {
    CatalogMatcher::from_seed_json(repo_root().join("fishao_market/seed.json"))
        .expect("load seed.json")
}

fn resolve_cs_id(catalog: &CatalogMatcher, name_cs: &str) -> u16 {
    let target = normalize_name(name_cs);
    catalog
        .entries()
        .iter()
        .find(|e| normalize_name(&e.name_cs) == target)
        .map(|e| e.id)
        .unwrap_or_else(|| panic!("unknown CS fish name in ground truth: {name_cs}"))
}

struct RealShot {
    label: &'static str,
    path: PathBuf,
    expected_cs: &'static [&'static str],
}

fn all_real_shots() -> Vec<RealShot> {
    let root = repo_root();
    let shots = PathBuf::from(LOCAL_DATA).join("shop_screenshots");
    vec![
        // 7 full 7-row screenshots
        RealShot {
            label: "shop-new-7rows.png",
            path: root.join("tests/fixtures/shop-new-7rows.png"),
            expected_cs: &[
                "Pomec modročelý",
                "Ostenec sargasový",
                "Parma obecná",
                "Cejn velký",
                "Pstruh duhový",
                "Hlaváčovec černoploutvý",
                "Útesník pruhovaný",
            ],
        },
        RealShot {
            label: "shop-hud-ingame.png",
            path: root.join("docs/images/shop-hud-ingame.png"),
            expected_cs: &[
                "Kapr lysec",
                "Pomec modročelý",
                "Ostenec sargasový",
                "Parma obecná",
                "Cejn velký",
                "Pstruh duhový",
                "Hlaváčovec černoploutvý",
            ],
        },
        RealShot {
            label: "shop_pos1_bottom_right.png",
            path: shots.join("shop_pos1_bottom_right.png"),
            expected_cs: &[
                "Kapr lysec",
                "Pomec černý",
                "Ostenec sargasový",
                "Parma obecná",
                "Pomec modročelý",
                "Havýš plástevný",
                "Cejn velký",
            ],
        },
        RealShot {
            label: "shop_pos2_lower_right.png",
            path: shots.join("shop_pos2_lower_right.png"),
            expected_cs: &[
                "Pomec modročelý",
                "Havýš plástevný",
                "Cejn velký",
                "Klaun očkatý",
                "Střevle potoční",
                "Útesník pruhovaný",
                "Havýš hladký",
            ],
        },
        RealShot {
            label: "shop_pos3_fullscreen_hud.png",
            path: shots.join("shop_pos3_fullscreen_hud.png"),
            expected_cs: &[
                "Havýš hladký",
                "Hlaváčovec černoploutvý",
                "Hořavka duhová",
                "Pstruh duhový",
                "Kanic modroskvrnný",
                "Kapr obecný",
                "Vějířovka černoploutvá",
            ],
        },
        RealShot {
            label: "shop_pos4_top_left.png",
            path: shots.join("shop_pos4_top_left.png"),
            expected_cs: &[
                "Kapr obecný",
                "Vějířovka černoploutvá",
                "Mořčák stříbřitý",
                "Perlín ostrobřichý",
                "Plotice obecná",
                "Sardinka oblá",
                "Slunečnice velkoploutvá",
            ],
        },
        RealShot {
            label: "shop_pos5_portrait_bottom.png",
            path: shots.join("shop_pos5_portrait_bottom.png"),
            expected_cs: &[
                "Perlín ostrobřichý",
                "Plotice obecná",
                "Sardinka oblá",
                "Slunečnice velkoploutvá",
                "Chrochtal modropásý",
                "Okounek pstruhový",
                "Ostroretka stěhovavá",
            ],
        },
        // 4 real filtered screenshots (1, 2, 3, 4 rows)
        RealShot {
            label: "shop_filtered_1row_center.png",
            path: shots.join("shop_filtered_1row_center.png"),
            expected_cs: &["Ostroretka stěhovavá"],
        },
        RealShot {
            label: "shop_filtered_2rows_br.png",
            path: shots.join("shop_filtered_2rows_br.png"),
            expected_cs: &["Kapr lysec", "Kapr obecný"],
        },
        RealShot {
            label: "shop_filtered_3rows_fullscreen.png",
            path: shots.join("shop_filtered_3rows_fullscreen.png"),
            expected_cs: &["Pomec černý", "Pomec modročelý", "Střevle potoční"],
        },
        RealShot {
            label: "shop_filtered_4rows_tl.png",
            path: shots.join("shop_filtered_4rows_tl.png"),
            expected_cs: &[
                "Ostenec sargasový",
                "Kanic modroskvrnný",
                "Perlín ostrobřichý",
                "Ostroretka stěhovavá",
            ],
        },
    ]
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

/// Render a fish name using `fontdue` in game style:
/// yellow fill `RGB(251, 206, 0)` + 2px dark brown outline `RGB(84, 49, 1)` on cream `RGB(248, 241, 224)`.
fn render_game_name(font: &fontdue::Font, text: &str, px_size: f32) -> RgbImage {
    let pad_x = 10i32;
    let pad_y = 6i32;
    let baseline = (px_size * 1.05).round() as i32 + pad_y;
    let mut glyphs = Vec::new();
    let mut pen_x = pad_x as f32;

    for ch in text.chars() {
        let (metrics, bitmap) = font.rasterize(ch, px_size);
        glyphs.push((metrics, bitmap, pen_x.round() as i32));
        pen_x += metrics.advance_width;
    }

    let w = (pen_x.ceil() as i32 + pad_x).max(24) as u32;
    let h = (px_size * 1.45).ceil() as u32 + (pad_y as u32) * 2;
    let mut alpha = vec![0.0f32; (w * h) as usize];

    for (m, bmp, gx) in &glyphs {
        let y_top = baseline - m.height as i32 - m.ymin;
        let x_left = *gx + m.xmin;
        for row in 0..m.height {
            let py = y_top + row as i32;
            if py < 0 || py >= h as i32 {
                continue;
            }
            for col in 0..m.width {
                let px = x_left + col as i32;
                if px < 0 || px >= w as i32 {
                    continue;
                }
                let a = bmp[row * m.width + col] as f32 / 255.0;
                let idx = py as usize * w as usize + px as usize;
                if a > alpha[idx] {
                    alpha[idx] = a;
                }
            }
        }
    }

    // Dilate alpha by radius ~2px for dark brown outline.
    let mut outline = vec![0.0f32; (w * h) as usize];
    for y in 0..h as i32 {
        for x in 0..w as i32 {
            let mut m = 0.0f32;
            for dy in -2..=2 {
                for dx in -2..=2 {
                    if dx * dx + dy * dy > 5 {
                        continue;
                    }
                    let nx = x + dx;
                    let ny = y + dy;
                    if nx >= 0 && nx < w as i32 && ny >= 0 && ny < h as i32 {
                        let v = alpha[ny as usize * w as usize + nx as usize];
                        if v > m {
                            m = v;
                        }
                    }
                }
            }
            outline[y as usize * w as usize + x as usize] = m;
        }
    }

    let bg = [248.0f32, 241.0, 224.0];
    let brown = [84.0f32, 49.0, 1.0];
    let yellow = [251.0f32, 206.0, 0.0];

    let mut img = RgbImage::filled(w, h, [248, 241, 224]);
    for y in 0..h {
        for x in 0..w {
            let idx = y as usize * w as usize + x as usize;
            let oa = outline[idx];
            let fa = alpha[idx];
            let mut c = bg;
            for k in 0..3 {
                c[k] = c[k] * (1.0 - oa) + brown[k] * oa;
                c[k] = c[k] * (1.0 - fa) + yellow[k] * fa;
            }
            img.set_pixel(
                x,
                y,
                [
                    c[0].round().clamp(0.0, 255.0) as u8,
                    c[1].round().clamp(0.0, 255.0) as u8,
                    c[2].round().clamp(0.0, 255.0) as u8,
                ],
            );
        }
    }
    img
}

/// Composite an RGBA Wiki fish PNG onto a synthetic shop icon slot with gradient + drop shadow.
fn composite_shop_slot(rgba: &RgbaImage, scale: f32, stretch_x: f32) -> RgbImage {
    let slot_w = 135u32;
    let slot_h = 52u32;
    let mut slot = RgbImage::filled(slot_w, slot_h, [252, 232, 172]);
    for y in 0..slot_h {
        let t = y as f32 / (slot_h - 1) as f32;
        let bg = [
            (254.0 - 3.0 * t).round() as u8,
            (237.0 - 10.0 * t).round() as u8,
            (182.0 - 20.0 * t).round() as u8,
        ];
        for x in 0..slot_w {
            slot.set_pixel(x, y, bg);
        }
    }

    // Tight crop alpha > 8 first.
    let w = rgba.width as usize;
    let h = rgba.height as usize;
    let mut min_x = w;
    let mut max_x = 0usize;
    let mut min_y = h;
    let mut max_y = 0usize;
    let mut any = false;
    for y in 0..h {
        for x in 0..w {
            if rgba.data[(y * w + x) * 4 + 3] > 8 {
                any = true;
                min_x = min_x.min(x);
                max_x = max_x.max(x);
                min_y = min_y.min(y);
                max_y = max_y.max(y);
            }
        }
    }
    if !any {
        return slot;
    }
    let cw = (max_x - min_x + 1) as f32;
    let ch = (max_y - min_y + 1) as f32;

    // Fit within slot (~86% height, ~92% width) starting from requested scale + stretch_x.
    let mut dw = cw * scale * stretch_x;
    let mut dh = ch * scale;
    let fit = ((slot_w as f32 * 0.90) / dw).min((slot_h as f32 * 0.86) / dh);
    if fit < 1.0 {
        dw *= fit;
        dh *= fit;
    }
    let dst_w = dw.round().max(6.0) as u32;
    let dst_h = dh.round().max(6.0) as u32;
    let ox = ((slot_w as i32 - dst_w as i32) / 2).max(0);
    let oy = ((slot_h as i32 - dst_h as i32) / 2).max(0);

    // Draw soft drop shadow (+2, +2).
    for dy in 0..dst_h {
        for dx in 0..dst_w {
            let sx = min_x + ((dx as f32 / dst_w as f32) * cw).floor() as usize;
            let sy = min_y + ((dy as f32 / dst_h as f32) * ch).floor() as usize;
            let sx = sx.min(max_x);
            let sy = sy.min(max_y);
            let a = rgba.data[(sy * w + sx) * 4 + 3] as f32 / 255.0;
            if a <= 0.05 {
                continue;
            }
            let px = ox + dx as i32 + 2;
            let py = oy + dy as i32 + 2;
            if px >= 0 && px < slot_w as i32 && py >= 0 && py < slot_h as i32 {
                let bg = slot.pixel(px as u32, py as u32);
                let sa = a * 0.25;
                let sh = [
                    (bg[0] as f32 * (1.0 - sa)).round() as u8,
                    (bg[1] as f32 * (1.0 - sa)).round() as u8,
                    (bg[2] as f32 * (1.0 - sa)).round() as u8,
                ];
                slot.set_pixel(px as u32, py as u32, sh);
            }
        }
    }

    // Composite sprite.
    for dy in 0..dst_h {
        for dx in 0..dst_w {
            let sx = (min_x + ((dx as f32 / dst_w as f32) * cw).floor() as usize).min(max_x);
            let sy = (min_y + ((dy as f32 / dst_h as f32) * ch).floor() as usize).min(max_y);
            let i = (sy * w + sx) * 4;
            let a = rgba.data[i + 3] as f32 / 255.0;
            if a <= 0.01 {
                continue;
            }
            let px = ox + dx as i32;
            let py = oy + dy as i32;
            if px >= 0 && px < slot_w as i32 && py >= 0 && py < slot_h as i32 {
                let bg = slot.pixel(px as u32, py as u32);
                let r = (rgba.data[i] as f32 * a + bg[0] as f32 * (1.0 - a)).round() as u8;
                let g = (rgba.data[i + 1] as f32 * a + bg[1] as f32 * (1.0 - a)).round() as u8;
                let b = (rgba.data[i + 2] as f32 * a + bg[2] as f32 * (1.0 - a)).round() as u8;
                slot.set_pixel(px as u32, py as u32, [r, g, b]);
            }
        }
    }
    slot
}

#[test]
#[ignore]
fn bench_1_all_11_real_screenshots() {
    let catalog = load_catalog();
    let shots = all_real_shots();
    let mut loaded = Vec::new();

    println!("\n## Benchmark 1 — Segmentace na 11 reálných screenshotech (59 řádků)\n");
    println!("| Screenshot | Rozlišení | Očekáváno | Detekováno | Čas (ms) | Stav |");
    println!("|---|---:|---:|---:|---:|---|");

    let mut total_expected = 0usize;
    let mut seg_ok = 0usize;
    for shot in &shots {
        let img = RgbImage::load_png(&shot.path)
            .unwrap_or_else(|e| panic!("failed to load {}: {e}", shot.path.display()));
        let t0 = Instant::now();
        let geom = detect_shop_geometry(&img);
        let ms = t0.elapsed().as_secs_f64() * 1000.0;
        let got = geom.as_ref().map_or(0, |g| g.rows.len());
        let exp = shot.expected_cs.len();
        total_expected += exp;
        let ok = got == exp;
        if ok {
            seg_ok += 1;
        }
        println!(
            "| {} | {}x{} | {} | {} | {:.2} | {} |",
            shot.label,
            img.width,
            img.height,
            exp,
            got,
            ms,
            if ok { "OK" } else { "FAIL" }
        );
        let expected_ids: Vec<u16> = shot
            .expected_cs
            .iter()
            .map(|n| resolve_cs_id(&catalog, n))
            .collect();
        loaded.push((shot.label, img, geom, expected_ids, shot.expected_cs));
    }
    println!("\nSegmentace celkem: **{seg_ok}/{}** screenshotů přesně ({total_expected} reálných řádků).\n", shots.len());

    // Simulated 1..6 masked rows check on shop-new-7rows.png
    println!("### Simulované 1..6 řádků (maskování krémovou / černou / dřevěnou plochou)\n");
    let (_, ref base_img, ref base_geom_opt, _, _) = loaded[0];
    let base_geom = base_geom_opt.as_ref().expect("base fixture detected");
    let mut mask_ok = 0usize;
    let mut mask_total = 0usize;
    for (label, color) in [
        ("cream", [248, 241, 224]),
        ("black", [0, 0, 0]),
        ("wood", [116, 54, 0]),
    ] {
        let mut line = Vec::new();
        for keep in 1..=6usize {
            mask_total += 1;
            let mut m = base_img.clone();
            let cut_y = base_geom.rows[keep - 1].rect.bottom() as i32;
            fill_rect(
                &mut m,
                base_geom.list_box.x,
                cut_y,
                base_geom.list_box.right() as i32,
                base_geom.list_box.bottom() as i32,
                color,
            );
            let got = detect_shop_geometry(&m).map_or(0, |g| g.rows.len());
            if got == keep {
                mask_ok += 1;
                line.push(format!("{keep}:OK"));
            } else {
                line.push(format!("{keep}:GOT={got}"));
            }
        }
        println!("- `{label}`: {}", line.join(", "));
    }
    println!("Simulované masky: **{mask_ok}/{mask_total}** přesně.\n");

    // Build recognizers
    let mut recognizers: Vec<Box<dyn FishRecognizer>> = Vec::new();
    #[cfg(feature = "ocr-ort")]
    if Path::new(ORT_MODEL).exists() {
        let mut raw_cfg = OrtOcrConfig::new(PathBuf::from(ORT_MODEL));
        raw_cfg.dylib_path = Some(PathBuf::from(ORT_DYLIB));
        raw_cfg.use_yellow_mask = false;
        recognizers.push(Box::new(
            OrtOcrRecognizer::new(raw_cfg, catalog.clone()).expect("init ort raw"),
        ));

        for yb_low in [75.0f32, 90.0, 105.0, 120.0] {
            let mut cfg = OrtOcrConfig::new(PathBuf::from(ORT_MODEL));
            cfg.dylib_path = Some(PathBuf::from(ORT_DYLIB));
            cfg.use_yellow_mask = true;
            cfg.yellow_params = YellowMaskParams {
                yb_low,
                ..YellowMaskParams::default()
            };
            let rec = OrtOcrRecognizer::new(cfg, catalog.clone()).expect("init ort masked");
            if (yb_low - 90.0).abs() < 0.1 {
                recognizers.push(Box::new(rec));
            } else {
                // Quick sweep report directly
                let mut ok = 0usize;
                let mut tot = 0usize;
                let mut errs = Vec::new();
                for (label, img, geom_opt, exp_ids, exp_names) in &loaded {
                    let Some(geom) = geom_opt else { continue };
                    let preds = rec.recognize_rows(img, &geom.rows);
                    for (i, (&eid, &ename)) in exp_ids.iter().zip(exp_names.iter()).enumerate() {
                        tot += 1;
                        let p = preds.get(i);
                        if p.and_then(|x| x.fish_id) == Some(eid) {
                            ok += 1;
                        } else {
                            errs.push(format!(
                                "{label}[{i}]: expected={ename}, got={:?} ({:?})",
                                p.and_then(|x| x.fish_id),
                                p.map(|x| x.raw_text.as_str())
                            ));
                        }
                    }
                }
                println!(
                    "Sweep `soft_rgb_yellow(yb_low={yb_low:.0})` + `ort-ppocrv3`: **{ok}/{tot}** ({:.1}%)",
                    ok as f64 * 100.0 / tot.max(1) as f64
                );
                for e in errs.iter().take(6) {
                    println!("  - {e}");
                }
            }
        }
    }

    #[cfg(feature = "ocr-ocrs")]
    if Path::new(OCRS_REC_MODEL).exists() {
        recognizers.push(Box::new(
            OcrsRecognizer::recognition_only(OCRS_REC_MODEL, catalog.clone(), false)
                .expect("init ocrs rec raw"),
        ));
        recognizers.push(Box::new(
            OcrsRecognizer::recognition_only(OCRS_REC_MODEL, catalog.clone(), true)
                .expect("init ocrs rec masked"),
        ));
        if Path::new(OCRS_DET_MODEL).exists() {
            recognizers.push(Box::new(
                OcrsRecognizer::with_detection(
                    OCRS_DET_MODEL,
                    OCRS_REC_MODEL,
                    catalog.clone(),
                    true,
                )
                .expect("init ocrs det+rec"),
            ));
        }
    }

    let fmd2_path = PathBuf::from(LOCAL_DATA).join("fish_icon_descriptors.bin");
    if fmd2_path.exists() {
        match IconMatcherRecognizer::from_fmd2_file(&fmd2_path) {
            Ok(r) => {
                println!(
                    "Načten FMD2 soubor: {} ({} ryb)",
                    fmd2_path.display(),
                    r.matcher().len()
                );
                recognizers.push(Box::new(r));
            }
            Err(e) => println!("VAROVÁNÍ: FMD2 nelze načíst: {e}"),
        }
    } else {
        println!(
            "Poznámka: {} ještě neexistuje — IconMatcher benchmark na 615 rybách přeskočen.",
            fmd2_path.display()
        );
    }

    println!("\n### Porovnání enginů na 11 reálných screenshotech (59 reálných řádků)\n");
    println!("| Engine | Přesnost | % | Čas / řádek (ms) | Čas / 7 řádků (ms) |");
    println!("|---|---:|---:|---:|---:|");

    for rec in &recognizers {
        // Warm-up on first image
        if let Some(ref g) = loaded[0].2 {
            let _ = rec.recognize_rows(&loaded[0].1, &g.rows);
        }
        let mut ok = 0usize;
        let mut tot = 0usize;
        let mut total_ms = 0.0f64;
        let mut failures = Vec::new();

        for (label, img, geom_opt, exp_ids, exp_names) in &loaded {
            let Some(geom) = geom_opt else {
                tot += exp_ids.len();
                continue;
            };
            let t0 = Instant::now();
            let preds = rec.recognize_rows(img, &geom.rows);
            total_ms += t0.elapsed().as_secs_f64() * 1000.0;

            for (i, (&eid, &ename)) in exp_ids.iter().zip(exp_names.iter()).enumerate() {
                tot += 1;
                let p = preds.get(i);
                let pred_id = p.and_then(|x| x.fish_id);
                if pred_id == Some(eid) {
                    ok += 1;
                } else {
                    let pred_name = pred_id
                        .and_then(|id| catalog.get(id))
                        .map_or("None", |e| e.name_cs.as_str());
                    failures.push(format!(
                        "{label}[{i}]: expected `{ename}` ({eid}), got `{pred_name}` ({pred_id:?}) raw=`{}`",
                        p.map_or("", |x| x.raw_text.as_str())
                    ));
                }
            }
        }
        let per_row = total_ms / tot.max(1) as f64;
        println!(
            "| `{}` | **{ok}/{tot}** | {:.1}% | {:.2} | {:.2} |",
            rec.name(),
            ok as f64 * 100.0 / tot.max(1) as f64,
            per_row,
            per_row * 7.0
        );
        if !failures.is_empty() {
            println!("  > Chyby `{}` ({}):", rec.name(), failures.len());
            for f in failures.iter().take(12) {
                println!("  > - {f}");
            }
        }
    }
}

#[test]
#[ignore]
fn bench_2_all_615_synthetic_names() {
    let catalog = load_catalog();
    let font_bytes = fs::read(FONT_PATH).expect("load NotoSans-Bold.ttf");
    let font =
        fontdue::Font::from_bytes(font_bytes, fontdue::FontSettings::default()).expect("parse TTF");

    let mut samples: Vec<(u16, &'static str, String, RgbImage)> =
        Vec::with_capacity(catalog.len() * 2);
    for entry in catalog.entries() {
        samples.push((
            entry.id,
            "cs",
            entry.name_cs.clone(),
            render_game_name(&font, &entry.name_cs, 20.0),
        ));
        samples.push((
            entry.id,
            "en",
            entry.name_en.clone(),
            render_game_name(&font, &entry.name_en, 20.0),
        ));
    }
    println!(
        "\n## Benchmark 2 — Všech 615 názvů ryb (615 CS + 615 EN = {} vzorků, NotoSans-Bold 20 px)\n",
        samples.len()
    );
    println!("| Engine | CS Top-1 | EN Top-1 | Celkem | ms / řádek |");
    println!("|---|---:|---:|---:|---:|");

    #[cfg(feature = "ocr-ort")]
    if Path::new(ORT_MODEL).exists() {
        for use_mask in [true, false] {
            let mut cfg = OrtOcrConfig::new(PathBuf::from(ORT_MODEL));
            cfg.dylib_path = Some(PathBuf::from(ORT_DYLIB));
            cfg.use_yellow_mask = use_mask;
            let rec = OrtOcrRecognizer::new(cfg, catalog.clone()).expect("init ort");

            let prepared: Vec<RgbImage> = samples
                .iter()
                .map(|(_, _, _, img)| {
                    if use_mask {
                        soft_rgb_yellow_with_params(img, YellowMaskParams::default())
                    } else {
                        img.clone()
                    }
                })
                .collect();

            let t0 = Instant::now();
            let texts = rec.recognize_lines(&prepared).expect("ort batch");
            let total_ms = t0.elapsed().as_secs_f64() * 1000.0;

            let (mut cs_ok, mut cs_tot, mut en_ok, mut en_tot) = (0usize, 0usize, 0usize, 0usize);
            let mut fails = Vec::new();
            for ((eid, lang, expected, _), (raw, _)) in samples.iter().zip(texts.iter()) {
                let got = catalog.match_name(raw);
                let ok = got == Some(*eid);
                if *lang == "cs" {
                    cs_tot += 1;
                    if ok {
                        cs_ok += 1;
                    }
                } else {
                    en_tot += 1;
                    if ok {
                        en_ok += 1;
                    }
                }
                if !ok && fails.len() < 15 {
                    fails.push(format!(
                        "[{lang}] expected=`{expected}` raw=`{raw}` got={got:?}"
                    ));
                }
            }
            let tot_ok = cs_ok + en_ok;
            let tot = cs_tot + en_tot;
            println!(
                "| `{}` | {cs_ok}/{cs_tot} ({:.1}%) | {en_ok}/{en_tot} ({:.1}%) | **{tot_ok}/{tot} ({:.1}%)** | {:.2} |",
                rec.name(),
                cs_ok as f64 * 100.0 / cs_tot as f64,
                en_ok as f64 * 100.0 / en_tot as f64,
                tot_ok as f64 * 100.0 / tot as f64,
                total_ms / tot as f64
            );
            if !fails.is_empty() {
                for f in fails.iter().take(10) {
                    println!("  - {f}");
                }
            }
        }
    }

    #[cfg(feature = "ocr-ocrs")]
    if Path::new(OCRS_REC_MODEL).exists() {
        for (label, use_det, use_mask) in [
            ("ocrs-rec-masked", false, true),
            ("ocrs-rec-raw", false, false),
            ("ocrs-det+rec-masked", true, true),
        ] {
            if use_det && !Path::new(OCRS_DET_MODEL).exists() {
                continue;
            }
            let rec = if use_det {
                OcrsRecognizer::with_detection(
                    OCRS_DET_MODEL,
                    OCRS_REC_MODEL,
                    catalog.clone(),
                    use_mask,
                )
                .expect("init ocrs det+rec")
            } else {
                OcrsRecognizer::recognition_only(OCRS_REC_MODEL, catalog.clone(), use_mask)
                    .expect("init ocrs rec")
            };

            let t0 = Instant::now();
            let (mut cs_ok, mut cs_tot, mut en_ok, mut en_tot) = (0usize, 0usize, 0usize, 0usize);
            let mut fails = Vec::new();
            for (eid, lang, expected, img) in &samples {
                let prep = if use_mask {
                    soft_rgb_yellow_with_params(img, YellowMaskParams::default())
                } else {
                    img.clone()
                };
                let raw = rec.recognize_line(&prep).unwrap_or_default();
                let got = catalog.match_name(&raw);
                let ok = got == Some(*eid);
                if *lang == "cs" {
                    cs_tot += 1;
                    if ok {
                        cs_ok += 1;
                    }
                } else {
                    en_tot += 1;
                    if ok {
                        en_ok += 1;
                    }
                }
                if !ok && fails.len() < 15 {
                    fails.push(format!(
                        "[{lang}] expected=`{expected}` raw=`{raw}` got={got:?}"
                    ));
                }
            }
            let total_ms = t0.elapsed().as_secs_f64() * 1000.0;
            let tot_ok = cs_ok + en_ok;
            let tot = cs_tot + en_tot;
            println!(
                "| `{label}` | {cs_ok}/{cs_tot} ({:.1}%) | {en_ok}/{en_tot} ({:.1}%) | **{tot_ok}/{tot} ({:.1}%)** | {:.2} |",
                cs_ok as f64 * 100.0 / cs_tot as f64,
                en_ok as f64 * 100.0 / en_tot as f64,
                tot_ok as f64 * 100.0 / tot as f64,
                total_ms / tot as f64
            );
            if !fails.is_empty() {
                for f in fails.iter().take(10) {
                    println!("  - {f}");
                }
            }
        }
    }
}

#[test]
#[ignore]
fn bench_3_all_615_fish_icons() {
    let catalog = load_catalog();
    let icons_dir = PathBuf::from(LOCAL_DATA).join("fish_icons");
    let fmd2_path = PathBuf::from(LOCAL_DATA).join("fish_icon_descriptors.bin");

    let mut png_files: Vec<(u16, PathBuf)> = Vec::new();
    if let Ok(rd) = fs::read_dir(&icons_dir) {
        for entry in rd.flatten() {
            let p = entry.path();
            if p.extension().and_then(|s| s.to_str()) == Some("png") {
                if let Some(stem) = p.file_stem().and_then(|s| s.to_str()) {
                    if let Ok(id) = stem.parse::<u16>() {
                        png_files.push((id, p));
                    }
                }
            }
        }
    }
    png_files.sort_by_key(|(id, _)| *id);

    if png_files.is_empty() {
        println!(
            "Benchmark 3 přeskočen: složka {} neobsahuje žádné PNG.",
            icons_dir.display()
        );
        return;
    }

    let (source_label, matcher) = if fmd2_path.exists() {
        (
            "Python FMD2 bin",
            IconMatcher::from_fmd2_file(&fmd2_path).expect("load FMD2"),
        )
    } else {
        let mut descs = Vec::with_capacity(png_files.len());
        for (id, p) in &png_files {
            if let Ok(rgba) = RgbaImage::load_png(p) {
                if let Some(d) = FishDescriptor::from_rgba(*id, &rgba, 16) {
                    descs.push(d);
                }
            }
        }
        ("Rust-built FMD2", IconMatcher::new(descs))
    };

    println!(
        "\n## Benchmark 3 — Všech {} ikon ryb ({source_label}, {} deskriptorů)\n",
        png_files.len(),
        matcher.len()
    );
    println!("| Stretch | Top-1 | Top-3 | Čas / 7 řádků (ms) |");
    println!("|---|---:|---:|---:|");

    // Preload RGBA sprites
    let sprites: Vec<(u16, RgbaImage)> = png_files
        .iter()
        .filter_map(|(id, p)| RgbaImage::load_png(p).ok().map(|img| (*id, img)))
        .collect();

    for stretch_x in [1.0f32, 1.33, 0.75] {
        let slots: Vec<(u16, RgbImage)> = sprites
            .iter()
            .map(|(id, rgba)| (*id, composite_shop_slot(rgba, 0.45, stretch_x)))
            .collect();

        let t0 = Instant::now();
        let mut top1 = 0usize;
        let mut top3 = 0usize;
        let mut collisions: HashMap<(u16, u16), usize> = HashMap::new();
        for (eid, slot) in &slots {
            let matches = matcher.match_shop_slot(slot, 3);
            if matches.first().map(|m| m.fish_id) == Some(*eid) {
                top1 += 1;
            } else if let Some(m) = matches.first() {
                *collisions.entry((*eid, m.fish_id)).or_insert(0) += 1;
            }
            if matches.iter().any(|m| m.fish_id == *eid) {
                top3 += 1;
            }
        }
        let elapsed_ms = t0.elapsed().as_secs_f64() * 1000.0;
        let n = slots.len().max(1);
        println!(
            "| `{stretch_x:.2}x` | **{top1}/{n} ({:.1}%)** | **{top3}/{n} ({:.1}%)** | {:.2} |",
            top1 as f64 * 100.0 / n as f64,
            top3 as f64 * 100.0 / n as f64,
            (elapsed_ms / n as f64) * 7.0
        );
        if !collisions.is_empty() && (stretch_x - 1.0).abs() < 0.01 {
            let mut pairs: Vec<_> = collisions.into_iter().collect();
            pairs.sort_by_key(|&(_, c)| std::cmp::Reverse(c));
            println!("  > Ukázkové záměny (`1.00x`):");
            for ((eid, gid), _) in pairs.iter().take(10) {
                let en = catalog.get(*eid).map_or("?", |e| e.name_cs.as_str());
                let gn = catalog.get(*gid).map_or("?", |e| e.name_cs.as_str());
                println!("  > - `{en}` ({eid}) -> `{gn}` ({gid})");
            }
        }
    }
}
