//! Deterministic offline capture backend backed by an in-memory frame, PPM, or PNG.

use std::path::Path;

use super::types::{
    monotonic_seconds, read_image_file, read_png_file, read_ppm_file, CaptureError, CaptureMode,
    Frame, GameWindowInfo, Rect,
};
use super::{CaptureBackend, ErrorCallback, FrameCallback, ReadyCallback};

/// Offline replay backend for headless tests, benchmarks, and detector development.
pub struct FileReplayBackend {
    frame: Frame,
    mode: CaptureMode,
    active: bool,
    seq: u64,
    last_error: Option<String>,
}

impl FileReplayBackend {
    pub fn new(frame: Frame, mode: CaptureMode) -> Self {
        Self {
            frame,
            mode: if mode == CaptureMode::Auto {
                CaptureMode::Window
            } else {
                mode
            },
            active: false,
            seq: 0,
            last_error: None,
        }
    }

    /// Load a binary PPM (P6) file as a replay source.
    pub fn from_ppm_file(path: &Path) -> Result<Self, CaptureError> {
        Ok(Self::new(read_ppm_file(path)?, CaptureMode::Window))
    }

    /// Load a PNG file as a replay source.
    pub fn from_png_file(path: &Path) -> Result<Self, CaptureError> {
        Ok(Self::new(read_png_file(path)?, CaptureMode::Window))
    }

    /// Auto-detect PNG or PPM (P6) by magic bytes or extension.
    pub fn from_image_file(path: &Path) -> Result<Self, CaptureError> {
        Ok(Self::new(read_image_file(path)?, CaptureMode::Window))
    }
}

impl CaptureBackend for FileReplayBackend {
    fn backend_name(&self) -> String {
        "file-replay".to_owned()
    }

    fn requested_mode(&self) -> CaptureMode {
        self.mode
    }

    fn active_mode(&self) -> CaptureMode {
        self.mode
    }

    fn is_push_streaming(&self) -> bool {
        false
    }

    fn start(
        &mut self,
        on_ready: Option<ReadyCallback>,
        _on_frame: Option<FrameCallback>,
        on_error: Option<ErrorCallback>,
    ) -> Result<(), CaptureError> {
        if self.frame.is_empty() {
            let err = CaptureError::InvalidFrame("replay frame is empty".into());
            self.last_error = Some(err.to_string());
            if let Some(cb) = on_error {
                cb(err.clone());
            }
            return Err(err);
        }
        self.active = true;
        self.last_error = None;
        if let Some(cb) = on_ready {
            cb();
        }
        Ok(())
    }

    fn stop(&mut self) {
        self.active = false;
    }

    fn is_ready(&self) -> bool {
        self.active
    }

    fn poll_game_state(&mut self) -> GameWindowInfo {
        let ok = !self.frame.is_empty();
        GameWindowInfo {
            running: ok,
            visible: ok,
            focused: ok,
            client_rect: Rect {
                x: 0,
                y: 0,
                width: self.frame.width as i32,
                height: self.frame.height as i32,
            },
            has_monitor_origin: false,
            monitor_origin_x: 0,
            monitor_origin_y: 0,
            monitor_name: String::new(),
            window_title: "FISHAO - Replay".to_owned(),
        }
    }

    fn grab_frame(&mut self) -> Result<Frame, CaptureError> {
        if !self.active {
            return Err(CaptureError::NotReady);
        }
        if self.frame.is_empty() {
            return Err(CaptureError::NoFrameAvailable);
        }
        self.seq += 1;
        let mut out = self.frame.clone();
        out.seq = self.seq;
        out.captured_at_sec = monotonic_seconds();
        Ok(out)
    }

    fn last_error(&self) -> Option<String> {
        self.last_error.clone()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::capture::types::PixelFormat;
    use std::sync::atomic::{AtomicBool, Ordering};
    use std::sync::Arc;

    #[test]
    fn file_replay_lifecycle() {
        let frame = Frame {
            pixels: vec![77u8; 8 * 6 * 3],
            width: 8,
            height: 6,
            stride: 24,
            format: PixelFormat::Rgb8,
            ..Frame::default()
        };
        let mut replay = FileReplayBackend::new(frame, CaptureMode::Auto);
        assert_eq!(replay.backend_name(), "file-replay");
        assert!(!replay.is_push_streaming());
        assert!(!replay.is_ready());

        let ready = Arc::new(AtomicBool::new(false));
        let ready_cb = Arc::clone(&ready);
        replay
            .start(
                Some(Box::new(move || ready_cb.store(true, Ordering::SeqCst))),
                None,
                None,
            )
            .expect("start replay");
        assert!(ready.load(Ordering::SeqCst));
        assert!(replay.is_ready());

        let gs = replay.poll_game_state();
        assert!(gs.running && gs.visible && gs.focused);
        assert_eq!(gs.client_rect.width, 8);
        assert_eq!(gs.client_rect.height, 6);

        let f1 = replay.grab_frame().expect("frame 1");
        let f2 = replay.grab_frame().expect("frame 2");
        assert_eq!(f1.seq, 1);
        assert_eq!(f2.seq, 2);

        replay.stop();
        assert!(!replay.is_ready());
        assert!(matches!(replay.grab_frame(), Err(CaptureError::NotReady)));
    }
}
