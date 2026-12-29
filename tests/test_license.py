"""License scope and packaged notice checks."""

from __future__ import annotations

import unittest
from pathlib import Path

ROOT: Path = Path(__file__).resolve().parent.parent


class LicenseNoticeTests(unittest.TestCase):
    def test_mit_license_file_is_present(self) -> None:
        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        self.assertIn("MIT License", text)
        self.assertIn("Permission is hereby granted, free of charge", text)

    def test_notice_scopes_third_party_game_content(self) -> None:
        notice = " ".join((ROOT / "NOTICE").read_text(encoding="utf-8").split())
        for required in (
            "GamoVation B.V.",
            "registered trademark",
            "not affiliated with, sponsored, endorsed, or approved",
            "does not bundle FISHAO",
            "Optional external asset pack",
            "fish/<fish_id>.webp",
            "fish_icon_descriptors.bin",
            "fishao_market/ui/assets/fish-placeholder.png",
            "such requests will be honoured",
        ):
            self.assertIn(required, notice)

    def test_readmes_reference_license_scope(self) -> None:
        for name in ("README.md", "README.cs.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("NOTICE", text)
            self.assertIn("GamoVation", text)

    def test_packages_include_license_and_notice(self) -> None:
        spec = (ROOT / "scripts" / "FishaoMarket.spec").read_text(encoding="utf-8")
        installer = (ROOT / "scripts" / "FishaoMarket.iss").read_text(encoding="utf-8")
        appimage = (ROOT / "scripts" / "make_appimage.sh").read_text(encoding="utf-8")
        for name in ("LICENSE", "NOTICE"):
            self.assertIn(name, spec)
            self.assertIn(name, installer)
            self.assertIn(name, appimage)


if __name__ == "__main__":
    unittest.main()
