"""Version consistency tests across Python, Rust and CHANGELOG."""

from __future__ import annotations

import re
import unittest
from pathlib import Path

from fishao_market import __version__


class VersionTests(unittest.TestCase):
    def test_version_is_semver(self) -> None:
        self.assertRegex(__version__, r"^\d+\.\d+\.\d+$")

    def test_rust_hud_version_matches(self) -> None:
        cargo = Path(__file__).resolve().parents[1] / "hud_rs" / "Cargo.toml"
        match = re.search(r'^version = "([^"]+)"', cargo.read_text(encoding="utf-8"), re.MULTILINE)
        self.assertIsNotNone(match)
        assert match is not None
        self.assertEqual(match.group(1), __version__)

    def test_changelog_has_current_version(self) -> None:
        changelog = Path(__file__).resolve().parents[1] / "CHANGELOG.md"
        text = changelog.read_text(encoding="utf-8")
        self.assertIn(f"## [{__version__}]", text)


if __name__ == "__main__":
    unittest.main()
