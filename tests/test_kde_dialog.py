"""Unit tests for the stdlib-only KDE/kdialog adapter.

These tests must pass without PySide6 (Windows/macOS CI included): the
module under test imports only the standard library.
"""

from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path, PurePosixPath

from fishao_market.store import THEMES
from fishao_market.ui import kde_dialog


def parse_colors(text: str) -> dict[str, dict[str, str]]:
    """Parse rendered .colors text into {section: {key: value}}."""
    sections = {}
    current = None
    for line in text.splitlines():
        stripped = line.strip()
        header = re.match(r"^\[(.*)\]$", stripped)
        if header:
            current = header.group(1).strip()
            sections.setdefault(current, {})
        elif current is not None and "=" in stripped and not stripped.startswith("#"):
            key, value = stripped.split("=", 1)
            sections[current][key.strip()] = value.strip()
    return sections


def rgb_of(hex_color: str) -> str:
    digits = hex_color.lstrip("#")
    if len(digits) == 8:
        digits = digits[2:]
    return ",".join(str(int(digits[i:i + 2], 16)) for i in (0, 2, 4))


MINI_TEMPLATE: str = """\
[General]
Name=Breeze Dark
ColorScheme=BreezeDark
shadeSortColumn=true

[ColorEffects:Disabled]
Color=56,56,56
IntensityEffect=2

[ColorEffects:Inactive]
Color=112,111,110
Enable=false

[Colors:Window]
BackgroundNormal=1,1,1
ForegroundNormal=2,2,2
CustomKey=keepme

[WM]
activeBackground=3,3,3
"""

USER_KDEGLOBALS: str = """\
[General]
ColorSchemeHash=abc123
font=Noto Sans,10

[KDE]
LookAndFeelPackage=org.kde.breezedark.desktop

[Colors:Window]
BackgroundNormal=41,44,48
ForegroundNormal=252,252,252
CustomKey=keepme

[KFileDialog Settings]
Recent Files=/tmp/a.json
"""

KDE_ENV: dict[str, str] = {"XDG_CURRENT_DESKTOP": "KDE"}


class KdeSessionTests(unittest.TestCase):
    def test_linux_kde_variants(self) -> None:
        for env in (
            {"XDG_CURRENT_DESKTOP": "KDE"},
            {"XDG_CURRENT_DESKTOP": "kde"},
            {"XDG_CURRENT_DESKTOP": "plasma"},
            {"XDG_CURRENT_DESKTOP": "ubuntu:Plasma"},
            {"XDG_CURRENT_DESKTOP": "KDE:GNOME"},
            {"KDE_FULL_SESSION": "true"},
            {"KDE_FULL_SESSION": "TRUE"},
            {"KDE_FULL_SESSION": "True", "XDG_CURRENT_DESKTOP": "GNOME"},
            {"XDG_CURRENT_DESKTOP": "KDE", "QT_QPA_PLATFORM": "wayland"},
            {"XDG_CURRENT_DESKTOP": "KDE", "QT_QPA_PLATFORM": "xcb;wayland"},
        ):
            with self.subTest(env=env):
                self.assertTrue(kde_dialog.is_kde_session(env, "linux"))

    def test_non_kde_and_other_platforms(self) -> None:
        cases = (
            ({}, "linux"),
            ({"XDG_CURRENT_DESKTOP": "GNOME"}, "linux"),
            ({"XDG_CURRENT_DESKTOP": ""}, "linux"),
            ({"KDE_FULL_SESSION": "false"}, "linux"),
            ({"KDE_FULL_SESSION": "1"}, "linux"),
            ({"KDE_FULL_SESSION": "yes"}, "linux"),
            (KDE_ENV, "win32"),
            (KDE_ENV, "darwin"),
            (KDE_ENV, ""),
        )
        for env, platform in cases:
            with self.subTest(env=env, platform=platform):
                self.assertFalse(kde_dialog.is_kde_session(env, platform))

    def test_headless_qpa_backends_are_not_kde_sessions(self) -> None:
        for qpa in ("offscreen", "minimal", "minimalegl", "eglfs", "linuxfb",
                    "vnc", "wayland;offscreen", "xcb;minimal", "offscreen:args"):
            with self.subTest(qpa=qpa):
                env = {**KDE_ENV, "QT_QPA_PLATFORM": qpa}
                self.assertFalse(kde_dialog.is_kde_session(env, "linux"))

    def test_availability_matrix(self) -> None:
        present = lambda _name: "/usr/bin/kdialog"
        absent = lambda _name: None
        self.assertTrue(kde_dialog.is_available(KDE_ENV, "linux", present))
        self.assertFalse(kde_dialog.is_available(KDE_ENV, "linux", absent))
        self.assertFalse(kde_dialog.is_available(
            {"XDG_CURRENT_DESKTOP": "GNOME"}, "linux", present))
        self.assertFalse(kde_dialog.is_available(KDE_ENV, "win32", present))
        self.assertFalse(kde_dialog.is_available(KDE_ENV, "darwin", present))
        self.assertFalse(kde_dialog.is_available(
            {**KDE_ENV, "QT_QPA_PLATFORM": "offscreen"}, "linux", present))
        # The finder is consulted with the program name.
        seen = []
        kde_dialog.is_available(KDE_ENV, "linux", lambda name: seen.append(name) or "/x")
        self.assertEqual(seen, ["kdialog"])


class KdeDialogCommandTests(unittest.TestCase):
    def test_save_commands(self) -> None:
        self.assertEqual(
            kde_dialog.build_command(
                "export", "/home/u", "FISHAO backup", "json", "Export",
                "fishao-backup.json"),
            ["kdialog", "--title", "Export", "--getsavefilename",
             "/home/u/fishao-backup.json", "FISHAO backup (*.json)"])
        self.assertEqual(
            kde_dialog.build_command(
                "export_exceptions", "/home/u", "Exceptions", "json", "Export"),
            ["kdialog", "--title", "Export", "--getsavefilename",
             "/home/u", "Exceptions (*.json)"])

    def test_open_commands(self) -> None:
        for action, ext in (("exceptions_import", "json"), ("restore", "json"),
                            ("csv", "csv")):
            with self.subTest(action=action):
                self.assertEqual(
                    kde_dialog.build_command(action, "/data", "Label", ext, "Title"),
                    ["kdialog", "--title", "Title", "--getopenfilename",
                     "/data", f"Label (*.{ext})"])

    def test_open_ignores_default_filename_and_ext_dot_is_normalized(self) -> None:
        command = kde_dialog.build_command(
            "csv", "/data", "Label", ".csv", "Title", "ignored.csv")
        self.assertEqual(command[4], "/data")
        self.assertEqual(command[5], "Label (*.csv)")

    def test_unknown_action_raises(self) -> None:
        for action in ("", "bogus", "EXPORT", "open"):
            with self.subTest(action=action):
                with self.assertRaises(ValueError):
                    kde_dialog.build_command(action, "/data", "Label", "json", "T")

    def test_child_env_points_xdg_config_at_theme_dir(self) -> None:
        base = {"PATH": "/usr/bin", "QT_QPA_PLATFORMTHEME": "xdgdesktopportal",
                "XDG_CONFIG_HOME": "/home/u/.config",
                "KDE_COLOR_SCHEME_PATH": "/old/fishao-deep_ocean.colors"}
        child = kde_dialog.build_child_env(
            base, PurePosixPath("/tmp/fishao-config-deep_ocean"))
        self.assertEqual(child["XDG_CONFIG_HOME"],
                         "/tmp/fishao-config-deep_ocean")
        self.assertEqual(child["QT_QPA_PLATFORMTHEME"], "kde")
        self.assertNotIn("KDE_COLOR_SCHEME_PATH", child)
        self.assertEqual(child["PATH"], "/usr/bin")
        # The caller's env mapping is left untouched.
        self.assertEqual(base["QT_QPA_PLATFORMTHEME"], "xdgdesktopportal")
        self.assertEqual(base["XDG_CONFIG_HOME"], "/home/u/.config")

    def test_child_env_always_pins_kde_platform_theme(self) -> None:
        for theme in (None, "", "kde", "xdgdesktopportal", "XDGDesktopPortal",
                      "qt6ct", "gtk3"):
            with self.subTest(theme=theme):
                base = {} if theme is None else {"QT_QPA_PLATFORMTHEME": theme}
                child = kde_dialog.build_child_env(base, "/tmp/fishao-config-x")
                self.assertEqual(child["QT_QPA_PLATFORMTHEME"], "kde")
                self.assertEqual(child["XDG_CONFIG_HOME"], "/tmp/fishao-config-x")

    def test_normalize_selected_path(self) -> None:
        norm = kde_dialog.normalize_selected_path
        self.assertIsNone(norm("", is_save=True, default_suffix="json"))
        self.assertIsNone(norm("  \n ", is_save=False))
        self.assertEqual(norm(" /tmp/a.json\n", is_save=False), "/tmp/a.json")
        self.assertEqual(norm("/tmp/a", is_save=True, default_suffix="json"),
                         "/tmp/a.json")
        self.assertEqual(norm("/tmp/a", is_save=True, default_suffix=".json"),
                         "/tmp/a.json")
        self.assertEqual(norm("/tmp/a.json", is_save=True, default_suffix="json"),
                         "/tmp/a.json")
        self.assertEqual(norm("/tmp/a.JSON", is_save=True, default_suffix="json"),
                         "/tmp/a.JSON")
        self.assertEqual(norm("/tmp/a", is_save=True), "/tmp/a")
        self.assertEqual(norm("/tmp/a", is_save=False, default_suffix="json"),
                         "/tmp/a")


class KdeThemeRenderTests(unittest.TestCase):
    def test_palettes_cover_store_themes(self) -> None:
        self.assertEqual(set(THEMES), set(kde_dialog.THEME_PALETTES))
        expected_dark = {"deep_ocean": True, "dark_wood": True, "alpine_lake": False}
        for theme in THEMES:
            palette = kde_dialog.THEME_PALETTES[theme]
            self.assertEqual(palette["is_dark"], expected_dark[theme], theme)
            self.assertEqual(palette["tealDark"], palette["tealHover"], theme)
            self.assertEqual(palette["border"], palette["line"], theme)
            self.assertEqual(palette["surfaceHover"], palette["buttonHover"], theme)

    def test_palettes_match_theme_qml_hex_values(self) -> None:
        qml = (Path(__file__).parent.parent
               / "fishao_market" / "ui" / "qml" / "Theme.qml").read_text(
                   encoding="utf-8")
        pattern = re.compile(
            r"readonly property color (\w+):\s*(.*?)$", re.MULTILINE)
        found = {}
        for name, rhs in pattern.findall(qml):
            hexes = re.findall(r'"(#[0-9A-Fa-f]{6,8})"', rhs)
            self.assertIn(len(hexes), (2, 3), f"{name}: {rhs}")
            if len(hexes) == 2:  # deep_ocean ? x : y (dark_wood shares y)
                hexes = [hexes[0], hexes[1], hexes[1]]
            found[name] = hexes
        self.assertGreater(len(found), 40)
        for theme, index in (("deep_ocean", 0), ("dark_wood", 1), ("alpine_lake", 2)):
            palette = kde_dialog.THEME_PALETTES[theme]
            for name, hexes in found.items():
                self.assertIn(name, palette, f"{theme} missing {name}")
                self.assertEqual(palette[name].upper(), hexes[index].upper(),
                                 f"{theme}.{name}")

    def test_render_overrides_all_themes(self) -> None:
        expected = {
            "Colors:Window": "ground",
            "Colors:View": "inputBg",
            "Colors:Button": "surface",
            "Colors:Selection": "teal",
            "Colors:Header": "headerBg",
            "Colors:Tooltip": "paper",
            "Colors:Complementary": "footerBg",
        }
        for theme in THEMES:
            with self.subTest(theme=theme):
                palette = kde_dialog.THEME_PALETTES[theme]
                rendered = parse_colors(kde_dialog.render_colors(theme, MINI_TEMPLATE))
                self.assertEqual(rendered["General"]["ColorScheme"], f"fishao-{theme}")
                self.assertIn("FISHAO", rendered["General"]["Name"])
                self.assertEqual(rendered["General"]["shadeSortColumn"], "true")
                for section, key in expected.items():
                    self.assertEqual(rendered[section]["BackgroundNormal"],
                                     rgb_of(palette[key]), f"{theme} {section}")
                self.assertEqual(rendered["Colors:Window"]["ForegroundNormal"],
                                 rgb_of(palette["ink"]))
                self.assertEqual(rendered["Colors:Selection"]["ForegroundNormal"],
                                 rgb_of(palette["primaryText"]))
                self.assertEqual(rendered["Colors:Header"]["ForegroundNormal"],
                                 rgb_of(palette["headerInk"]))
                self.assertIn("Colors:Header][Inactive", rendered)
                self.assertEqual(
                    rendered["Colors:Header][Inactive"]["BackgroundNormal"],
                    rgb_of(palette["headerBg"]))
                # Untouched template content survives verbatim.
                self.assertEqual(rendered["ColorEffects:Disabled"]["Color"], "56,56,56")
                self.assertEqual(rendered["ColorEffects:Inactive"]["Enable"], "false")
                self.assertEqual(rendered["Colors:Window"]["CustomKey"], "keepme")
                self.assertEqual(rendered["WM"]["activeBackground"], "3,3,3")

    def test_render_unknown_theme_falls_back_to_default(self) -> None:
        self.assertEqual(kde_dialog.render_colors("neon", MINI_TEMPLATE),
                         kde_dialog.render_colors("alpine_lake", MINI_TEMPLATE))
        self.assertEqual(kde_dialog.render_colors("", MINI_TEMPLATE),
                         kde_dialog.render_colors("alpine_lake", MINI_TEMPLATE))

    def test_render_without_template_uses_system_or_builtin(self) -> None:
        for theme in (*THEMES, "neon"):
            with self.subTest(theme=theme):
                rendered = parse_colors(kde_dialog.render_colors(theme))
                for section in ("General", "Colors:Window", "Colors:View",
                                "Colors:Button", "Colors:Selection",
                                "Colors:Header", "Colors:Header][Inactive",
                                "Colors:Tooltip", "Colors:Complementary",
                                "ColorEffects:Disabled"):
                    self.assertIn(section, rendered)
                canonical = theme if theme in THEMES else "alpine_lake"
                self.assertEqual(rendered["General"]["ColorScheme"],
                                 f"fishao-{canonical}")

    def test_write_theme_colors_file(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            cache = Path(folder) / "nested" / "themes"
            path = kde_dialog.write_theme_colors_file("dark_wood", cache)
            self.assertTrue(path.is_absolute())
            self.assertEqual(path.name, "fishao-dark_wood.colors")
            self.assertEqual(path.read_text(encoding="utf-8"),
                             kde_dialog.render_colors("dark_wood"))
            # Rewriting replaces cleanly and leaves no temporary files.
            kde_dialog.write_theme_colors_file("dark_wood", cache)
            self.assertEqual([p.name for p in cache.iterdir()],
                             ["fishao-dark_wood.colors"])
            unknown = kde_dialog.write_theme_colors_file("neon", cache)
            self.assertEqual(unknown.name, "fishao-alpine_lake.colors")

    def test_write_theme_config_dir_merges_user_kdeglobals(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "user-config"
            source.mkdir()
            (source / "kdeglobals").write_text(USER_KDEGLOBALS, encoding="utf-8")
            (source / "breezerc").write_text("[Other]\nkey=1\n", encoding="utf-8")
            (source / "subdir").mkdir()
            cache = root / "cache"
            path = kde_dialog.write_theme_config_dir(
                "deep_ocean", cache, {"XDG_CONFIG_HOME": str(source)})
            self.assertEqual(path.name, "fishao-config-deep_ocean")
            self.assertTrue(path.is_absolute())
            merged = parse_colors((path / "kdeglobals").read_text(encoding="utf-8"))
            palette = kde_dialog.THEME_PALETTES["deep_ocean"]
            # App-theme colors win over the user's previous scheme.
            self.assertEqual(merged["General"]["ColorScheme"], "fishao-deep_ocean")
            self.assertIn("FISHAO", merged["General"]["Name"])
            self.assertNotIn("ColorSchemeHash", merged["General"])
            self.assertEqual(merged["Colors:Window"]["BackgroundNormal"],
                             rgb_of(palette["ground"]))
            self.assertEqual(merged["Colors:View"]["BackgroundNormal"],
                             rgb_of(palette["inputBg"]))
            # Non-color user settings survive untouched.
            self.assertEqual(merged["General"]["font"], "Noto Sans,10")
            self.assertEqual(merged["KDE"]["LookAndFeelPackage"],
                             "org.kde.breezedark.desktop")
            self.assertEqual(merged["Colors:Window"]["CustomKey"], "keepme")
            self.assertEqual(merged["KFileDialog Settings"]["Recent Files"],
                             "/tmp/a.json")
            # Sibling config resolves to the user's real files when the OS
            # allows symlinks; _link_source_config is best-effort and ignores
            # OSError (e.g. Windows without symlink privilege).
            probe = root / "_symlink_probe"
            try:
                probe.symlink_to(source / "breezerc")
            except (OSError, NotImplementedError):
                return
            (source / "subdir" / "marker").write_text("x", encoding="utf-8")
            self.assertTrue((path / "breezerc").is_symlink())
            self.assertEqual((path / "breezerc").resolve(),
                             (source / "breezerc").resolve())
            self.assertTrue((path / "subdir" / "marker").is_file())

    def test_write_theme_config_dir_without_user_kdeglobals(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = kde_dialog.write_theme_config_dir(
                "alpine_lake", root / "cache",
                {"XDG_CONFIG_HOME": str(root / "missing")})
            merged = parse_colors((path / "kdeglobals").read_text(encoding="utf-8"))
            self.assertEqual(merged["General"]["ColorScheme"],
                             "fishao-alpine_lake")
            for section in ("Colors:Window", "Colors:View", "Colors:Button",
                            "Colors:Selection", "Colors:Header",
                            "Colors:Tooltip", "Colors:Complementary",
                            "ColorEffects:Disabled"):
                self.assertIn(section, merged)

    def test_write_theme_config_dir_unknown_theme_and_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "user-config"
            source.mkdir()
            (source / "kdeglobals").write_text(USER_KDEGLOBALS, encoding="utf-8")
            cache = root / "cache"
            env = {"XDG_CONFIG_HOME": str(source)}
            path = kde_dialog.write_theme_config_dir("neon", cache, env)
            self.assertEqual(path.name, "fishao-config-alpine_lake")
            again = kde_dialog.write_theme_config_dir("neon", cache, env)
            self.assertEqual(path, again)
            self.assertEqual(
                [p.name for p in path.iterdir() if p.name != "kdeglobals"], [])
            self.assertFalse(any(p.suffix == ".tmp" for p in path.iterdir()))

    def test_user_config_dir_resolution(self) -> None:
        absolute = Path(tempfile.gettempdir()).resolve() / "fishao-u-config"
        self.assertEqual(
            kde_dialog._user_config_dir({"XDG_CONFIG_HOME": str(absolute)}),
            absolute)
        relative = kde_dialog._user_config_dir({"XDG_CONFIG_HOME": "rel/cfg"})
        self.assertTrue(relative.is_absolute())
        self.assertEqual(relative.name, "cfg")


if __name__ == "__main__":
    unittest.main()
