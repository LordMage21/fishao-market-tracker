//! Headless tests for native overlay backends and protocol helpers.

use fishao_hud::overlay::{NullOverlayBackend, OverlayBackend, OverlayCanvas, OverlayPlacement};

#[test]
fn null_overlay_backend_tracks_present_hide_close() {
    let mut backend = NullOverlayBackend::default();
    assert_eq!(backend.name(), "null");
    assert_eq!(backend.presents, 0);
    assert_eq!(backend.hides, 0);
    assert!(backend.last_placement.is_none());
    assert!(backend.last_canvas_size.is_none());

    let placement = OverlayPlacement {
        x: 120,
        y: 240,
        width: 300,
        height: 420,
        monitor_x: Some(0),
        monitor_y: Some(0),
        dpr: 1.0,
    };
    let canvas = OverlayCanvas::new(300, 420);
    backend.present(placement, &canvas).expect("present ok");
    assert_eq!(backend.presents, 1);
    assert_eq!(backend.last_placement, Some(placement));
    assert_eq!(backend.last_canvas_size, Some((300, 420)));

    backend.hide().expect("hide ok");
    assert_eq!(backend.hides, 1);
    backend.close();
}

#[cfg(target_os = "linux")]
mod linux_wayland_tests {
    use std::env;

    use fishao_hud::overlay::wayland::{
        encode_msg, pack_string, pick_output, select_free_slot, unpack_string, OutputInfo,
        WaylandOverlayBackend,
    };

    #[test]
    fn wayland_string_pack_unpack_roundtrip() {
        for text in ["", "wl_shm", "wl_compositor", "fishao-market-hud", "zwlr_layer_shell_v1"] {
            let packed = pack_string(Some(text));
            assert_eq!(packed.len() % 4, 0, "Wayland strings must be 4-byte aligned");
            let (decoded, next_offset) = unpack_string(&packed, 0).expect("unpack ok");
            assert_eq!(decoded, text);
            assert_eq!(next_offset, packed.len());
        }

        let null_packed = pack_string(None);
        assert_eq!(null_packed, vec![0, 0, 0, 0]);
        let (decoded, next_offset) = unpack_string(&null_packed, 0).expect("unpack null ok");
        assert_eq!(decoded, "");
        assert_eq!(next_offset, 4);

        let mut combined = Vec::new();
        combined.extend_from_slice(&pack_string(Some("ab")));
        combined.extend_from_slice(&pack_string(Some("hello")));
        let (first, off) = unpack_string(&combined, 0).expect("unpack first");
        let (second, end) = unpack_string(&combined, off).expect("unpack second");
        assert_eq!(first, "ab");
        assert_eq!(second, "hello");
        assert_eq!(end, combined.len());

        assert!(unpack_string(&[1, 0], 0).is_err());
        assert!(unpack_string(&[8, 0, 0, 0, b'a', b'b'], 0).is_err());
    }

    #[test]
    fn wayland_encode_msg_framing() {
        let body = [0x01, 0x02, 0x03, 0x04];
        let msg = encode_msg(42, 7, &body);
        assert_eq!(msg.len(), 12);
        let obj_id = u32::from_ne_bytes(msg[0..4].try_into().unwrap());
        let size_op = u32::from_ne_bytes(msg[4..8].try_into().unwrap());
        assert_eq!(obj_id, 42);
        assert_eq!(size_op >> 16, 12);
        assert_eq!(size_op & 0xFFFF, 7);
        assert_eq!(&msg[8..], &body);

        let empty = encode_msg(1, 6, &[]);
        assert_eq!(empty.len(), 8);
        let size_op_empty = u32::from_ne_bytes(empty[4..8].try_into().unwrap());
        assert_eq!(size_op_empty >> 16, 8);
        assert_eq!(size_op_empty & 0xFFFF, 6);
    }

    #[test]
    fn wayland_pick_output_multi_monitor() {
        let mut left = OutputInfo::new(10, 3, 100);
        left.x = 0;
        left.y = 0;
        left.width = 1920;
        left.height = 1080;
        left.scale = 1;

        let mut right = OutputInfo::new(11, 3, 101);
        right.x = 1920;
        right.y = 0;
        right.width = 3840;
        right.height = 2160;
        right.scale = 2;

        let outputs = [left, right];
        assert_eq!(pick_output(&outputs, Some(0), Some(0)), (100, 0, 0, 1));
        assert_eq!(pick_output(&outputs, Some(1920), Some(0)), (101, 1920, 0, 2));
        assert_eq!(pick_output(&outputs, Some(9999), Some(0)), (0, 0, 0, 1));
        assert_eq!(pick_output(&outputs, None, None), (0, 0, 0, 1));
    }

    #[test]
    fn wayland_double_buffer_slot_selection() {
        let mut busy = [false, false];
        let first = select_free_slot(&busy).expect("slot 0 available");
        assert_eq!(first, 0);
        busy[first] = true;

        let second = select_free_slot(&busy).expect("slot 1 available");
        assert_eq!(second, 1);
        busy[second] = true;

        assert_eq!(select_free_slot(&busy), None);

        // Compositor releases slot 0 -> ring reuses it.
        busy[0] = false;
        assert_eq!(select_free_slot(&busy), Some(0));

        // Mark slot 0 busy again, release slot 1 -> ring reuses slot 1.
        busy[0] = true;
        busy[1] = false;
        assert_eq!(select_free_slot(&busy), Some(1));
    }

    #[test]
    fn wayland_connect_fails_gracefully_on_missing_socket() {
        let prev = env::var_os("WAYLAND_DISPLAY");
        env::set_var("WAYLAND_DISPLAY", "/tmp/fishao-nonexistent-wayland-socket-test");
        let res = WaylandOverlayBackend::connect();
        match prev {
            Some(v) => env::set_var("WAYLAND_DISPLAY", v),
            None => env::remove_var("WAYLAND_DISPLAY"),
        }
        assert!(res.is_err(), "missing Wayland socket must return Err");
    }
}
