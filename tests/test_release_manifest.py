"""Tests for the release manifest changelog parser."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from scripts.make_release_manifest import parse_changelog


class ChangelogParserTests(unittest.TestCase):
    def test_wrapped_bullets_are_joined(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "CHANGELOG.md"
            path.write_text(
                "# Changelog\n\n"
                "## [Unreleased]\n\n"
                "### English\n\n"
                "- ignored without a date\n\n"
                "## [1.1.0] - 2026-12-28\n\n"
                "### English\n\n"
                "- First line of a long item\n"
                "  that continues here.\n"
                "- Single line item.\n\n"
                "### Czech\n\n"
                "- První řádek dlouhé položky\n"
                "  která pokračuje zde.\n"
                "- Jednořádková položka.\n\n"
                "## [1.0.0] - 2026-12-27\n\n"
                "### English\n\n"
                "- Older release.\n\n"
                "### Czech\n\n"
                "- Starší vydání.\n",
                encoding="utf-8",
            )
            entries = parse_changelog(path)
        self.assertEqual([entry.version for entry in entries], ["1.1.0", "1.0.0"])
        latest = entries[0]
        self.assertEqual(latest.date, "2026-12-28")
        self.assertEqual(latest.items_en, (
            "First line of a long item that continues here.",
            "Single line item.",
        ))
        self.assertEqual(latest.items_cs, (
            "První řádek dlouhé položky která pokračuje zde.",
            "Jednořádková položka.",
        ))
        self.assertEqual(entries[1].items_en, ("Older release.",))


if __name__ == "__main__":
    unittest.main()
