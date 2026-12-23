//! Stable 7-slot overlay placement and frame-hash footprint geometry.
//!
//! All 4 HUD styles allocate a single unified canvas whose body height stays
//! pinned to [`stable_seven_slot_height`] even when the user filters 7 → 1
//! rows, eliminating compositor resize animations on Wayland, X11, and Win32.

use crate::capture::Rect;
use crate::overlay::{HudStyle, OverlayPlacement};
use crate::shop::segment::ShopGeometry;
use crate::shop::stream::FrameMeta;

/// Outer wooden frame border thickness in logical pixels (`SidePanel`).
pub const HUD_FRAME_BORDER: i32 = 6;
/// Header bar height inside the `SidePanel` frame in logical pixels.
pub const HUD_HEADER_HEIGHT: i32 = 28;
/// Maximum visible fish rows in the FISHAO shop list.
pub const HUD_MAX_SLOTS: usize = 7;

/// Standard single-row height derived from `list_box.width * 0.0984`.
#[inline]
pub fn standard_row_height(list_box: Rect) -> f32 {
    (list_box.width as f32 * 0.0984).max(16.0)
}

/// Stable 7-slot overlay body height that never shrinks when rows are filtered.
#[inline]
pub fn stable_seven_slot_height(list_box: Rect) -> i32 {
    ((standard_row_height(list_box) * HUD_MAX_SLOTS as f32).round() as i32).max(list_box.height)
}

/// Resolve the right-docked width using the safe right-margin rules from
/// `fishao_market/shop/layout.py` so the overlay avoids right-side game HUD icons.
fn dock_right_width(
    frame_right: i32,
    frame_w: i32,
    preferred_w: i32,
    min_safe_w: i32,
    narrow_min_w: i32,
    scale: f32,
) -> (i32, i32) {
    let mut rel_x = frame_right;
    let right_safe = (frame_w as f32 * 0.942) as i32;
    let avail_right = (right_safe - rel_x).max(0);

    let hud_w = if avail_right >= min_safe_w {
        preferred_w.min(avail_right)
    } else {
        let tight_margin = (8.0 * scale).round().max(8.0) as i32;
        let tight_right = rel_x.max(frame_w - tight_margin);
        let tight_avail = tight_right - rel_x;
        if tight_avail >= min_safe_w {
            preferred_w.min(tight_avail)
        } else {
            let max_avail = ((frame_w - 4) - rel_x).max(0);
            if max_avail >= narrow_min_w {
                preferred_w.min(max_avail)
            } else {
                let w = preferred_w.min(narrow_min_w.max(frame_w - 8));
                rel_x = (frame_w - w - 4).max(4);
                w
            }
        }
    };
    (rel_x, hud_w)
}

/// Compute the physical screen placement of the single unified 7-slot canvas.
///
/// The vertical origin stays anchored to `geom.list_box.y` (or shifted up by
/// `border + header` for `SidePanel`) and only the height is clamped to the
/// frame bounds so individual row tiles align 1:1 with `row.rect.y - geom.list_box.y`.
pub fn compute_overlay_placement(
    geom: &ShopGeometry,
    meta: &FrameMeta,
    style: HudStyle,
) -> OverlayPlacement {
    let dpr = if meta.dpr > 0.0 { meta.dpr.max(1.0) } else { 1.0 };
    let frame_w = if meta.frame_width > 0 {
        meta.frame_width as i32
    } else {
        geom.frame.right().max(geom.list_box.right()) as i32
    };
    let frame_h = if meta.frame_height > 0 {
        meta.frame_height as i32
    } else {
        geom.frame.bottom().max(geom.list_box.bottom()) as i32
    };
    let body_h = stable_seven_slot_height(geom.list_box);

    let (rel_x, rel_y, hud_w, hud_h) = match style {
        HudStyle::InlinePills | HudStyle::CornerGauge => {
            let w = geom.list_box.width.max(24);
            let h = body_h.min((frame_h - geom.list_box.y).max(24)).max(24);
            (geom.list_box.x, geom.list_box.y, w, h)
        }
        HudStyle::FloatingTabs => {
            let preferred_w = (108.0 * dpr)
                .round()
                .max((geom.frame.width as f32 * 0.170).round()) as i32;
            let min_safe_w = (92.0 * dpr).round() as i32;
            let (rx, w) = dock_right_width(
                geom.frame.right() as i32,
                frame_w,
                preferred_w,
                min_safe_w,
                80,
                dpr,
            );
            let ry = geom.list_box.y;
            let h = body_h.min((frame_h - ry).max(24)).max(24);
            (rx, ry, w.max(80), h)
        }
        HudStyle::SidePanel => {
            let border_px = (HUD_FRAME_BORDER as f32 * dpr).round() as i32;
            let header_px = (HUD_HEADER_HEIGHT as f32 * dpr).round() as i32;
            let min_pref_w = (280.0 * dpr).round() as i32;
            let max_pref_w = (480.0 * dpr).round() as i32;
            let preferred_w = ((geom.frame.width as f32 * 0.74) as i32).clamp(min_pref_w, max_pref_w);
            let min_safe_w = (220.0 * dpr).round() as i32;
            let (rx, w) = dock_right_width(
                geom.frame.right() as i32,
                frame_w,
                preferred_w,
                min_safe_w,
                160,
                dpr,
            );
            let ry = (geom.list_box.y - border_px - header_px).max(0);
            let full_h = body_h + border_px * 2 + header_px;
            let h = full_h.min((frame_h - ry).max(80)).max(80);
            (rx, ry, w.max(160), h)
        }
    };

    OverlayPlacement {
        x: meta.origin_x + rel_x,
        y: meta.origin_y + rel_y,
        width: hud_w as u32,
        height: hud_h as u32,
        monitor_x: meta.monitor_x,
        monitor_y: meta.monitor_y,
        dpr,
    }
}

/// Full-frame rectangles covered by in-shop overlays (`InlinePills`, `CornerGauge`).
///
/// Mirrors the relative element positions in `fishao_market/shop/layout.py` plus
/// 3px antialiasing padding so Monitor-mode frame hashing can mask overlay pixels
/// without triggering false change events. Docked styles (`FloatingTabs`,
/// `SidePanel`) return an empty vector.
pub fn overlay_footprint_rects(style: HudStyle, geom: &ShopGeometry, dpr: f32) -> Vec<Rect> {
    if !style.is_in_shop_overlay() || geom.rows.is_empty() || geom.list_box.is_empty() {
        return Vec::new();
    }
    let scale = dpr.max(1.0);
    let pad = 3;
    let bounds = geom.list_box;
    let mut out = Vec::with_capacity(match style {
        HudStyle::InlinePills => geom.rows.len(),
        HudStyle::CornerGauge => geom.rows.len() * 3,
        _ => 0,
    });

    let push_clamped = |out: &mut Vec<Rect>, x0: i32, y0: i32, x1: i32, y1: i32| {
        let r = Rect {
            x: x0 - pad,
            y: y0 - pad,
            width: (x1 - x0) + pad * 2,
            height: (y1 - y0) + pad * 2,
        }
        .clamp_to(bounds);
        if !r.is_empty() {
            out.push(r);
        }
    };

    for row in &geom.rows {
        let r = row.rect;
        if r.is_empty() {
            continue;
        }
        let rw = r.width as f32;
        let rh = r.height as f32;
        match style {
            HudStyle::InlinePills => {
                push_clamped(
                    &mut out,
                    r.x + (rw * 0.501).round() as i32,
                    r.y + (rh * 0.14).round() as i32,
                    r.x + (rw * 0.592).round() as i32,
                    r.y + (rh * 0.87).round() as i32,
                );
            }
            HudStyle::CornerGauge => {
                let bx = r.x + (rw * 0.008).round() as i32;
                let by = r.y + (rh * 0.065).round().max(2.0) as i32;
                let bw = (26.0 * scale).round().max((rw * 0.072).round()) as i32;
                let bh = (13.0 * scale).round().max((rh * 0.275).round()) as i32;
                push_clamped(&mut out, bx, by, bx + bw, by + bh);

                push_clamped(
                    &mut out,
                    r.x + (rw * 0.444).round() as i32,
                    r.y + (rh * 0.49).round() as i32,
                    r.x + (rw * 0.586).round() as i32,
                    r.y + (rh * 0.79).round() as i32,
                );
                push_clamped(
                    &mut out,
                    r.x + (rw * 0.248).round() as i32,
                    r.y + (rh * 0.84).round() as i32,
                    r.x + (rw * 0.984).round() as i32,
                    r.y + (rh * 0.93).round() as i32,
                );
            }
            HudStyle::FloatingTabs | HudStyle::SidePanel => {}
        }
    }

    out
}
