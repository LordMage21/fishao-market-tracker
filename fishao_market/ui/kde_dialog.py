"""Native KDE/Dolphin file-dialog adapter (``kdialog``).

This module is deliberately 100 % standard-library only: it must import and
unit-test cleanly on Windows, macOS and Linux without PySide6.  All Qt and
process handling lives in :mod:`fishao_market.ui.controller`; this module
only decides whether ``kdialog`` is usable, renders KDE color values that
mirror the app theme into a per-theme ``kdeglobals``, and builds the
``kdialog`` command line and child environment.

Strategy (two tiers):

1. On a KDE Plasma session with ``kdialog`` installed, the controller runs
   ``kdialog --getopenfilename`` / ``--getsavefilename`` with
   ``XDG_CONFIG_HOME`` pointing at a per-theme config directory whose
   ``kdeglobals`` is the user's own file merged with app-theme ``[Colors:*]``
   overrides (:func:`write_theme_config_dir`), so the Dolphin-backed picker
   matches the app exactly while fonts, widget style and bookmarks stay
   intact.  ``KDE_COLOR_SCHEME_PATH`` cannot do this: in Plasma 6's
   ``KDEPlasmaPlatformTheme6.so`` it is only a ``QCoreApplication`` property
   name read by the X11 integration (to publish the scheme path as a window
   property), never an environment variable feeding the palette — the
   palette comes from ``kdeglobals`` under ``XDG_CONFIG_HOME``.  This was
   verified live against ``kdialog`` 26.12 (disassembly + screenshots).
2. Otherwise the controller emits ``fileDialogFallbackRequested`` and QML
   opens the standard Qt ``FileDialog`` (which, thanks to
   ``_prefer_portal_file_dialogs`` in ``app.py``, is itself the
   ``xdg-desktop-portal-kde`` Dolphin picker on KDE when available).
"""

from __future__ import annotations

import os
import posixpath
import shutil
import sys
import tempfile
from collections.abc import Callable, Mapping
from pathlib import Path, PurePath

DEFAULT_THEME_ID: str = "alpine_lake"
_KDIALOG: str = "kdialog"

HEADLESS_QPA_PLATFORMS: frozenset[str] = frozenset(
    {"offscreen", "minimal", "minimalegl", "eglfs", "linuxfb", "vnc"}
)

SAVE_ACTIONS: frozenset[str] = frozenset({"export", "export_exceptions"})
OPEN_ACTIONS: frozenset[str] = frozenset({"exceptions_import", "restore", "csv"})
FILE_DIALOG_ACTIONS: frozenset[str] = SAVE_ACTIONS | OPEN_ACTIONS

_SYSTEM_SCHEMES: dict[bool, Path] = {
    True: Path("/usr/share/color-schemes/BreezeDark.colors"),
    False: Path("/usr/share/color-schemes/BreezeLight.colors"),
}


def _palette(is_dark: bool, **colors: str) -> dict[str, str | bool]:
    """Build one theme palette, adding the semantic aliases used by renderers."""
    palette: dict[str, str | bool] = {"is_dark": is_dark, **colors}
    palette.setdefault("tealDark", colors["tealHover"])
    palette.setdefault("border", colors["line"])
    palette.setdefault("surfaceHover", colors["buttonHover"])
    return palette


# Mirror of fishao_market/ui/qml/Theme.qml.  Keep the hex values identical;
# tests/test_kde_dialog.py parses Theme.qml and enforces parity.  Aliases:
# tealDark == tealHover, border == line, surfaceHover == buttonHover.
THEME_PALETTES: dict[str, dict[str, str | bool]] = {
    "deep_ocean": _palette(
        True,
        ocean="#0A141C", ink="#EAF4F6", muted="#8CAAB5", teal="#14B8A6",
        tealHover="#0F9A8A", accent="#2DD4BF", primaryText="#042420",
        mint="#12393B", line="#21394B", ground="#0D1821", paper="#13222E",
        surface="#182B3A", blue="#60A5FA", violet="#A78BFA", up="#34D399",
        upBadgeBg="#123B2E", down="#F87171", downBadgeBg="#3D2226",
        gold="#FBBF24", danger="#F87171", headerBg="#0A141C",
        headerInk="#F0F7F8", headerMuted="#93B2BC", headerAccent="#2DD4BF",
        headerButtonBg="#162B3A", headerButtonHover="#1E3A4F",
        headerButtonBorder="#2A4A5E", headerBadgeBg="#122A3A",
        headerBadgeActiveBg="#0F766E", headerBadgeBorder="#2A4A5E",
        headerBadgeText="#F0F7F8", footerBg="#0B151D", buttonHover="#1B3142",
        buttonDisabledBg="#1B2C3A", buttonDisabledText="#5F7C8A",
        buttonDarkDisabledBg="#162B3A", focusRingDark="#2DD4BF",
        rowHover="#1B3142", rowDivider="#1B3040", tableHeaderBg="#162938",
        inputBg="#0F1C27", inputBorder="#21394B", switchTrack="#0F1D28",
        badgeBg="#12393B", badgeAltBg="#182B3A", overlayBackdrop="#B30D1821",
        starEmpty="#324B5C", chartAxis="#3D5A6E", chartGrid="#1D3345",
        chartGridMinor="#162938", chartBand="#2A2340",
        chartBandCustom="#1F60A5FA", chartMin="#C89B6A", chartMax="#F28B71",
        chartPopupBg="#182B3A", chartPopupBorder="#2A4A5E",
        chartDashed="#6E93A5", chartException="#F472B6",
    ),
    "dark_wood": _palette(
        True,
        ocean="#19100A", ink="#F6EAD7", muted="#BAA287", teal="#1E7A56",
        tealHover="#176345", accent="#E5A23C", primaryText="#FFFFFF",
        mint="#432D15", line="#5A391B", ground="#1F150E", paper="#2A1C13",
        surface="#342318", blue="#7EB2EA", violet="#C4A5F5", up="#4ADE80",
        upBadgeBg="#193625", down="#F87171", downBadgeBg="#3A211B",
        gold="#E5A23C", danger="#F87171", headerBg="#19100A",
        headerInk="#F6EAD7", headerMuted="#C2AA8C", headerAccent="#E5A23C",
        headerButtonBg="#2A1C13", headerButtonHover="#38261A",
        headerButtonBorder="#5A391B", headerBadgeBg="#432D15",
        headerBadgeActiveBg="#1E7A56", headerBadgeBorder="#5A391B",
        headerBadgeText="#F6EAD7", footerBg="#1A110B", buttonHover="#38261A",
        buttonDisabledBg="#2E2015", buttonDisabledText="#8A755C",
        buttonDarkDisabledBg="#2E2015", focusRingDark="#E5A23C",
        rowHover="#38261A", rowDivider="#422B1A", tableHeaderBg="#312015",
        inputBg="#22160E", inputBorder="#5A391B", switchTrack="#21150D",
        badgeBg="#432D15", badgeAltBg="#342318", overlayBackdrop="#B31F150E",
        starEmpty="#59412C", chartAxis="#6E5138", chartGrid="#3A2818",
        chartGridMinor="#2E2015", chartBand="#3A2C1C",
        chartBandCustom="#1F7EB2EA", chartMin="#C89B6A", chartMax="#F28B71",
        chartPopupBg="#342318", chartPopupBorder="#5A391B",
        chartDashed="#A98A68", chartException="#F472B6",
    ),
    "alpine_lake": _palette(
        False,
        ocean="#EAF4F3", ink="#13202B", muted="#526575", teal="#0B7A75",
        tealHover="#085E5A", accent="#0B7A75", primaryText="#FFFFFF",
        mint="#DCF3EB", line="#DCE4EC", ground="#F4F7FA", paper="#FFFFFF",
        surface="#F7FAFC", blue="#365F91", violet="#6C4FA3", up="#177A4D",
        upBadgeBg="#DCF3EB", down="#C44536", downBadgeBg="#F9E8E5",
        gold="#C08826", danger="#B33A2B", headerBg="#EAF4F3",
        headerInk="#13202B", headerMuted="#516575", headerAccent="#0B7A75",
        headerButtonBg="#FFFFFF", headerButtonHover="#DCF3EB",
        headerButtonBorder="#BFD9D3", headerBadgeBg="#FFFFFF",
        headerBadgeActiveBg="#DCF3EB", headerBadgeBorder="#BFD9D3",
        headerBadgeText="#13202B", footerBg="#EAEFF4", buttonHover="#E6F2EE",
        buttonDisabledBg="#EAF0EE", buttonDisabledText="#788D8B",
        buttonDarkDisabledBg="#D8E4E1", focusRingDark="#0B7A75",
        rowHover="#EEF4F7", rowDivider="#E7EEF3", tableHeaderBg="#EEF3F7",
        inputBg="#F7FAFC", inputBorder="#DCE4EC", switchTrack="#E9EEF3",
        badgeBg="#DCF3EB", badgeAltBg="#EAF0F8", overlayBackdrop="#D9FFFFFF",
        starEmpty="#C9D6E0", chartAxis="#A8BCC9", chartGrid="#DFE9EF",
        chartGridMinor="#EDF3F6", chartBand="#EFE9F6",
        chartBandCustom="#12365F91", chartMin="#80603D", chartMax="#A04B35",
        chartPopupBg="#FFFFFF", chartPopupBorder="#A4B5C1",
        chartDashed="#778E9A", chartException="#A21CAF",
    ),
}


def _env_str(env: Mapping[str, str] | None, key: str) -> str:
    value = env.get(key, "") if env is not None else ""
    return value if isinstance(value, str) else str(value or "")


def _is_headless_qpa(env: Mapping[str, str] | None) -> bool:
    names = []
    for chunk in _env_str(env, "QT_QPA_PLATFORM").split(";"):
        name = chunk.split(":", 1)[0].strip().lower()
        if name:
            names.append(name)
    return any(name in HEADLESS_QPA_PLATFORMS for name in names)


def is_kde_session(env: Mapping[str, str] | None = None, platform: str | None = None) -> bool:
    """True on a Linux KDE/Plasma session with a non-headless QPA platform."""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if not str(platform).startswith("linux"):
        return False
    if _is_headless_qpa(env):
        return False
    desktops = {
        part.strip().lower()
        for part in _env_str(env, "XDG_CURRENT_DESKTOP").split(":")
        if part.strip()
    }
    if desktops.intersection({"kde", "plasma"}):
        return True
    return _env_str(env, "KDE_FULL_SESSION").strip().lower() == "true"


def is_available(env: Mapping[str, str] | None = None, platform: str | None = None,
                 which: Callable[[str], str | None] | None = None) -> bool:
    """True when a KDE session can actually run ``kdialog``."""
    if not is_kde_session(env, platform):
        return False
    finder = which or shutil.which
    return bool(finder(_KDIALOG))


def canonical_theme(theme_id: str) -> str:
    """Known theme id, falling back to the default app theme."""
    return theme_id if theme_id in THEME_PALETTES else DEFAULT_THEME_ID


def _rgb(hex_color: str) -> str:
    """``#RRGGBB`` (or ``#AARRGGBB``) -> KDE ``r,g,b`` triple."""
    digits = str(hex_color).lstrip("#")
    if len(digits) == 8:  # alpha-prefixed #AARRGGBB, as in Theme.qml
        digits = digits[2:]
    red, green, blue = (int(digits[i:i + 2], 16) for i in (0, 2, 4))
    return f"{red},{green},{blue}"


def _section_overrides(palette: Mapping[str, str | bool], theme_id: str) -> dict[str, dict[str, str]]:
    """KDE color-scheme sections derived from one app-theme palette."""
    colors: dict[str, str] = {key: str(value) for key, value in palette.items()}
    accent = colors["accent"]
    foregrounds = {
        "ForegroundNormal": colors["ink"],
        "ForegroundInactive": colors["muted"],
        "ForegroundActive": accent,
        "ForegroundLink": colors["blue"],
        "ForegroundNegative": colors["danger"],
        "ForegroundPositive": colors["up"],
        "ForegroundNeutral": colors["gold"],
        "ForegroundVisited": colors["violet"],
        "DecorationFocus": accent,
        "DecorationHover": accent,
    }
    header_foregrounds = {
        **foregrounds,
        "ForegroundNormal": colors["headerInk"],
        "ForegroundInactive": colors["headerMuted"],
        "ForegroundActive": colors["headerAccent"],
        "DecorationFocus": colors["headerAccent"],
        "DecorationHover": colors["headerAccent"],
    }
    selection_foregrounds = {
        "ForegroundNormal": colors["primaryText"],
        "ForegroundInactive": colors["primaryText"],
        "ForegroundActive": colors["primaryText"],
        "ForegroundLink": colors["primaryText"],
        "ForegroundNegative": colors["primaryText"],
        "ForegroundPositive": colors["primaryText"],
        "ForegroundNeutral": colors["primaryText"],
        "ForegroundVisited": colors["primaryText"],
        "DecorationFocus": accent,
        "DecorationHover": accent,
    }
    display_name = "FISHAO " + theme_id.replace("_", " ").title()
    return {
        "General": {
            "Name": display_name,
            "ColorScheme": f"fishao-{theme_id}",
        },
        "Colors:Window": {
            "BackgroundNormal": colors["ground"],
            "BackgroundAlternate": colors["surface"],
            **foregrounds,
        },
        "Colors:View": {
            "BackgroundNormal": colors["inputBg"],
            "BackgroundAlternate": colors["surface"],
            **foregrounds,
        },
        "Colors:Button": {
            "BackgroundNormal": colors["surface"],
            "BackgroundAlternate": colors["surfaceHover"],
            **foregrounds,
        },
        "Colors:Selection": {
            "BackgroundNormal": colors["teal"],
            "BackgroundAlternate": colors["tealDark"],
            **selection_foregrounds,
        },
        "Colors:Header": {
            "BackgroundNormal": colors["headerBg"],
            "BackgroundAlternate": colors["surface"],
            **header_foregrounds,
        },
        "Colors:Header][Inactive": {
            "BackgroundNormal": colors["headerBg"],
            "BackgroundAlternate": colors["ground"],
            **header_foregrounds,
        },
        "Colors:Tooltip": {
            "BackgroundNormal": colors["paper"],
            "BackgroundAlternate": colors["surface"],
            **foregrounds,
        },
        "Colors:Complementary": {
            "BackgroundNormal": colors["footerBg"],
            "BackgroundAlternate": colors["surface"],
            **foregrounds,
        },
    }


# Clean Breeze-compatible template used when the system scheme file is
# absent (e.g. minimal installs).  The sections that matter are overridden
# from the app palette below anyway; [ColorEffects:*] matches Breeze.
_BUILTIN_TEMPLATE: str = """\
[ColorEffects:Disabled]
Color=56,56,56
ColorAmount=0
ColorEffect=0
ContrastAmount=0.65
ContrastEffect=1
IntensityAmount=0.1
IntensityEffect=2

[ColorEffects:Inactive]
ChangeSelectionColor=true
Color=112,111,110
ColorAmount=0.025
ColorEffect=2
ContrastAmount=0.1
ContrastEffect=2
Enable=false
IntensityAmount=0
IntensityEffect=0

[Colors:Button]
BackgroundAlternate=252,252,252
BackgroundNormal=252,252,252
DecorationFocus=61,174,233
DecorationHover=61,174,233
ForegroundActive=61,174,233
ForegroundInactive=112,125,138
ForegroundLink=41,128,185
ForegroundNegative=218,68,83
ForegroundNeutral=246,116,0
ForegroundNormal=35,38,41
ForegroundPositive=39,174,96
ForegroundVisited=155,89,182

[Colors:Complementary]
BackgroundAlternate=42,46,50
BackgroundNormal=42,46,50
DecorationFocus=61,174,233
DecorationHover=61,174,233
ForegroundActive=61,174,233
ForegroundInactive=161,169,177
ForegroundLink=29,153,243
ForegroundNegative=218,68,83
ForegroundNeutral=246,116,0
ForegroundNormal=252,252,252
ForegroundPositive=39,174,96
ForegroundVisited=155,89,182

[Colors:Header]
BackgroundAlternate=239,240,241
BackgroundNormal=222,224,226
DecorationFocus=61,174,233
DecorationHover=61,174,233
ForegroundActive=61,174,233
ForegroundInactive=112,125,138
ForegroundLink=41,128,185
ForegroundNegative=218,68,83
ForegroundNeutral=246,116,0
ForegroundNormal=35,38,41
ForegroundPositive=39,174,96
ForegroundVisited=155,89,182

[Colors:Header][Inactive]
BackgroundAlternate=227,229,231
BackgroundNormal=239,240,241
DecorationFocus=61,174,233
DecorationHover=61,174,233
ForegroundActive=61,174,233
ForegroundInactive=112,125,138
ForegroundLink=41,128,185
ForegroundNegative=218,68,83
ForegroundNeutral=246,116,0
ForegroundNormal=35,38,41
ForegroundPositive=39,174,96
ForegroundVisited=155,89,182

[Colors:Selection]
BackgroundAlternate=61,174,233
BackgroundNormal=61,174,233
DecorationFocus=61,174,233
DecorationHover=61,174,233
ForegroundActive=252,252,252
ForegroundInactive=252,252,252
ForegroundLink=252,252,252
ForegroundNegative=252,252,252
ForegroundNeutral=252,252,252
ForegroundNormal=252,252,252
ForegroundPositive=252,252,252
ForegroundVisited=252,252,252

[Colors:Tooltip]
BackgroundAlternate=252,252,252
BackgroundNormal=252,252,252
DecorationFocus=61,174,233
DecorationHover=61,174,233
ForegroundActive=35,38,41
ForegroundInactive=112,125,138
ForegroundLink=41,128,185
ForegroundNegative=218,68,83
ForegroundNeutral=246,116,0
ForegroundNormal=35,38,41
ForegroundPositive=39,174,96
ForegroundVisited=155,89,182

[Colors:View]
BackgroundAlternate=252,252,252
BackgroundNormal=252,252,252
DecorationFocus=61,174,233
DecorationHover=61,174,233
ForegroundActive=61,174,233
ForegroundInactive=112,125,138
ForegroundLink=41,128,185
ForegroundNegative=218,68,83
ForegroundNeutral=246,116,0
ForegroundNormal=35,38,41
ForegroundPositive=39,174,96
ForegroundVisited=155,89,182

[Colors:Window]
BackgroundAlternate=252,252,252
BackgroundNormal=252,252,252
DecorationFocus=61,174,233
DecorationHover=61,174,233
ForegroundActive=61,174,233
ForegroundInactive=112,125,138
ForegroundLink=41,128,185
ForegroundNegative=218,68,83
ForegroundNeutral=246,116,0
ForegroundNormal=35,38,41
ForegroundPositive=39,174,96
ForegroundVisited=155,89,182

[General]
ColorScheme=BreezeLight
Name=Breeze Light
shadeSortColumn=true

[KDE]

[WM]
activeBackground=239,240,241
activeBlend=252,252,252
activeForeground=35,38,41
inactiveBackground=252,252,252
inactiveBlend=161,169,177
inactiveForeground=112,125,138
"""


def _system_template(is_dark: bool) -> str | None:
    if not sys.platform.startswith("linux"):
        return None
    try:
        return _SYSTEM_SCHEMES[bool(is_dark)].read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None


def _section_of(line: str) -> str | None:
    stripped = line.strip()
    if stripped.startswith("[") and stripped.endswith("]") and len(stripped) > 2:
        return stripped[1:-1].strip()
    return None


def _apply_overrides(template_text: str, overrides: Mapping[str, Mapping[str, str]]) -> str:
    """Set ``Key=r,g,b``/``Key=text`` lines, preserving everything else.

    Sections and keys not listed in ``overrides`` (comments, other keys,
    ``[ColorEffects:*]``, ``[WM]``, localized ``Name[xx]`` entries) keep
    their original text and order.  Missing keys are appended at the end
    of their section; missing sections are appended at the end of the file.
    """
    lines = template_text.splitlines()
    output: list[str] = []
    seen: dict[str, set[str]] = {section: set() for section in overrides}
    present: set[str] = set()
    current: str | None = None
    for line in lines:
        section = _section_of(line)
        if section is not None:
            current = section
            if current in overrides:
                present.add(current)
            output.append(line)
            continue
        stripped = line.strip()
        if current is not None and current in overrides and stripped and not stripped.startswith(("#", ";")) \
                and "=" in stripped:
            key = stripped.split("=", 1)[0].strip()
            if key in overrides[current]:
                output.append(f"{key}={overrides[current][key]}")
                seen[current].add(key)
                continue
        output.append(line)

    # Insert missing keys at the end of existing sections: just before the
    # next section header after the target section (or at end of file).
    for section, values in overrides.items():
        missing = [key for key in values if key not in seen[section]]
        if not missing or section not in present:
            continue
        start = next(index for index, line in enumerate(output)
                     if _section_of(line) == section)
        insert_at = len(output)
        for index in range(start + 1, len(output)):
            if _section_of(output[index]) is not None:
                insert_at = index
                break
        for key in missing:
            output.insert(insert_at, f"{key}={values[key]}")
            insert_at += 1

    # Append fully missing sections.
    for section, values in overrides.items():
        if section in present:
            continue
        if output and output[-1].strip():
            output.append("")
        output.append(f"[{section}]")
        for key, value in values.items():
            output.append(f"{key}={value}")
    return "\n".join(output) + "\n"


def render_colors(theme_id: str, template_text: str | None = None) -> str:
    """Render a KDE ``.colors`` scheme matching the app theme.

    Unknown theme ids fall back to the default (``alpine_lake``) theme.
    Without ``template_text`` the matching system Breeze scheme is used as
    the base when present, otherwise a built-in Breeze-compatible template.
    """
    canonical = canonical_theme(theme_id)
    palette = THEME_PALETTES[canonical]
    if template_text is None:
        template_text = _system_template(bool(palette["is_dark"])) or _BUILTIN_TEMPLATE
    overrides = {
        section: {
            key: (value if section == "General" else _rgb(value))
            for key, value in values.items()
        }
        for section, values in _section_overrides(palette, canonical).items()
    }
    return _apply_overrides(template_text, overrides)


def _write_text_atomic(target: Path, content: str) -> None:
    """Write ``content`` to ``target`` atomically (temp file + ``os.replace``)."""
    fd, temporary = tempfile.mkstemp(
        dir=str(target.parent), prefix=target.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


def write_theme_colors_file(theme_id: str, cache_dir: Path | None = None) -> Path:
    """Write the rendered scheme for ``theme_id`` and return its path.

    The write is atomic within the target directory (temporary file plus
    ``os.replace``), so a concurrent ``kdialog`` never sees a partial file.
    """
    canonical = canonical_theme(theme_id)
    directory = (
        Path(cache_dir) if cache_dir is not None
        else Path(tempfile.gettempdir()) / "fishao-market-themes"
    )
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / f"fishao-{canonical}.colors"
    _write_text_atomic(target, render_colors(canonical))
    return target.resolve()


def _user_config_dir(env: Mapping[str, str] | None = None) -> Path:
    """The user's config root: ``$XDG_CONFIG_HOME`` or ``~/.config``."""
    configured = _env_str(os.environ if env is None else env,
                          "XDG_CONFIG_HOME").strip()
    if not configured:
        return Path.home() / ".config"
    path = Path(configured).expanduser()
    return path if path.is_absolute() else Path.cwd() / path


def _remove_general_key(text: str, key: str) -> str:
    """Drop ``key=...`` lines from the ``[General]`` section of ``text``."""
    lines: list[str] = []
    section: str | None = None
    for line in text.splitlines():
        header = _section_of(line)
        if header is not None:
            section = header
        elif section == "General":
            stripped = line.strip()
            if "=" in stripped and stripped.split("=", 1)[0].strip() == key:
                continue
        lines.append(line)
    return "\n".join(lines) + ("\n" if lines else "")


def _link_source_config(config_dir: Path, source_dir: Path) -> None:
    """Symlink every sibling of the source ``kdeglobals`` into ``config_dir``.

    Other config (``breezerc``, ``kdialogrc``, subdirectories, ...) then
    resolves to the user's real files through the per-theme config root.
    Best effort only: real files already in the cache copy are never
    clobbered, and any ``OSError`` (e.g. Windows without symlink privilege)
    simply skips that entry.
    """
    try:
        entries = list(source_dir.iterdir())
    except OSError:
        return
    for entry in entries:
        if entry.name == "kdeglobals":
            continue
        link = config_dir / entry.name
        try:
            if link.is_symlink():
                if os.readlink(link) == str(entry):
                    continue
                link.unlink()
            elif link.exists():
                continue
            link.symlink_to(entry)
        except OSError:
            pass


def write_theme_config_dir(theme_id: str, cache_dir: Path | None = None,
                           env: Mapping[str, str] | None = None) -> Path:
    """Per-theme ``XDG_CONFIG_HOME`` whose ``kdeglobals`` carries the app theme.

    The generated ``kdeglobals`` is the user's own file (fonts, widget
    style, ``[KFileDialog Settings]``, ...) with every ``[Colors:*]`` value
    and ``[General] ColorScheme`` overridden from the app-theme palette, so
    Plasma's KDE platform theme builds exactly the app palette for the
    ``kdialog`` child.  Sibling config entries are symlinked to the user's
    real files; ``XDG_DATA_HOME`` is left untouched, so bookmarks
    (``user-places.xbel``) keep working.  Without a user ``kdeglobals``
    the system Breeze scheme (or the built-in template) is the base.
    """
    canonical = canonical_theme(theme_id)
    directory = (
        Path(cache_dir) if cache_dir is not None
        else Path(tempfile.gettempdir()) / "fishao-market-themes"
    )
    config_dir = directory / f"fishao-config-{canonical}"
    config_dir.mkdir(parents=True, exist_ok=True)
    source_dir = _user_config_dir(env)
    template = None
    try:
        raw = (source_dir / "kdeglobals").read_text(
            encoding="utf-8", errors="replace")
    except OSError:
        raw = None
    if raw:
        # The stale hash describes the user's previous scheme, not ours.
        template = _remove_general_key(raw, "ColorSchemeHash")
    _write_text_atomic(config_dir / "kdeglobals",
                       render_colors(canonical, template))
    _link_source_config(config_dir, source_dir)
    return config_dir.resolve()


def build_command(action: str, start_dir: str, filter_label: str, ext: str,
                  title: str, default_filename: str | None = None) -> list[str]:
    """``kdialog`` argv for one of the five file-picker actions."""
    suffix = str(ext).lstrip(".")
    name_filter = f"{filter_label} (*.{suffix})"
    if action in SAVE_ACTIONS:
        # kdialog is a Linux/POSIX tool; always join with POSIX separators so
        # command construction is identical on every host OS.
        start_target = (
            posixpath.join(start_dir, default_filename)
            if default_filename else start_dir
        )
        return [_KDIALOG, "--title", title, "--getsavefilename",
                start_target, name_filter]
    if action in OPEN_ACTIONS:
        return [_KDIALOG, "--title", title, "--getopenfilename",
                start_dir, name_filter]
    raise ValueError(f"Unknown file-dialog action: {action!r}")


def build_child_env(base_env: Mapping[str, str],
                    config_dir: PurePath | str) -> dict[str, str]:
    """Environment for the ``kdialog`` child process.

    ``XDG_CONFIG_HOME`` points at the per-theme config directory from
    :func:`write_theme_config_dir`, whose merged ``kdeglobals`` makes
    Plasma's KDE platform theme build the app palette.  The theme is
    pinned to ``kde`` (replacing e.g. ``xdgdesktopportal`` set by
    ``_prefer_portal_file_dialogs`` for the fallback tier) so ``kdialog``
    never bounces back through the portal.  ``KDE_COLOR_SCHEME_PATH`` is
    removed: it does not feed the palette (see module docstring).
    """
    child = dict(base_env)
    child["XDG_CONFIG_HOME"] = str(config_dir)
    child["QT_QPA_PLATFORMTHEME"] = "kde"
    child.pop("KDE_COLOR_SCHEME_PATH", None)
    return child


def normalize_selected_path(raw_stdout: str, *, is_save: bool,
                            default_suffix: str = "") -> str | None:
    """Normalize ``kdialog`` stdout into a usable path (or ``None``)."""
    path = (raw_stdout or "").strip()
    if not path:
        return None
    suffix = str(default_suffix or "").lstrip(".")
    if is_save and suffix and not path.lower().endswith(f".{suffix.lower()}"):
        path = f"{path}.{suffix}"
    return path

