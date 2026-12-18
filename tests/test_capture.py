"""Tests for the PR screenshot helper's environment and scene selection."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

try:
    from scripts.capture_screenshots import (
        SCENES,
        configure_environment,
        font_dir,
        selected_scenes,
    )
    HAVE_QT: bool = True
except ImportError:  # PySide6 is optional for the non-UI part of the suite
    HAVE_QT = False


@unittest.skipUnless(HAVE_QT, "PySide6 is not available")
class CaptureScreenshotsTests(unittest.TestCase):
    def test_windows_font_dir_is_used_only_when_needed(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            fonts = Path(folder) / "Fonts"
            fonts.mkdir()
            environ = {"WINDIR": folder}
            self.assertEqual(font_dir("win32", environ), fonts)
            self.assertIsNone(font_dir("linux", environ))
            self.assertIsNone(font_dir("win32", {**environ, "QT_QPA_FONTDIR": "custom"}))
            self.assertIsNone(font_dir("win32", {"WINDIR": str(Path(folder) / "missing")}))

    def test_configure_environment_sets_defaults_without_overriding(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            fonts = Path(folder) / "Fonts"
            fonts.mkdir()
            env: dict[str, str] = {"WINDIR": folder}
            configure_environment(env, "win32")
            self.assertEqual(env["QT_QPA_PLATFORM"], "offscreen")
            self.assertEqual(env["QT_QUICK_CONTROLS_STYLE"], "Fusion")
            self.assertEqual(env["FISHAO_SYNC_URL"], "off")
            self.assertEqual(env["QT_QPA_FONTDIR"], str(fonts))

            kept: dict[str, str] = {"QT_QPA_PLATFORM": "minimal", "QT_QPA_FONTDIR": "custom"}
            configure_environment(kept, "win32")
            self.assertEqual(kept["QT_QPA_PLATFORM"], "minimal")
            self.assertEqual(kept["QT_QPA_FONTDIR"], "custom")

    def test_scene_selection_keeps_canonical_order(self) -> None:
        self.assertEqual(selected_scenes(None), list(SCENES))
        self.assertEqual(selected_scenes([]), list(SCENES))
        self.assertEqual(selected_scenes(["exceptions", "detail"]), ["detail", "exceptions"])
        self.assertEqual(selected_scenes(["catalog"]), ["catalog"])


if __name__ == "__main__":
    unittest.main()
