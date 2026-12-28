"""Generate the web download manifest (latest.json) for a GitHub release.

Reads CHANGELOG.md for bilingual release notes and computes SHA-256 and size
for the Windows and Linux release assets.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

ROOT: Path = Path(__file__).resolve().parent.parent
CHANGELOG: Path = ROOT / "CHANGELOG.md"


@dataclass(frozen=True)
class ChangelogEntry:
    version: str
    date: str
    items_en: tuple[str, ...]
    items_cs: tuple[str, ...]


def parse_changelog(path: Path = CHANGELOG) -> list[ChangelogEntry]:
    """Parse `## [version] - date` sections with English/Czech bullet lists."""
    text = path.read_text(encoding="utf-8")
    entries: list[ChangelogEntry] = []
    current_version: str | None = None
    current_date: str = ""
    section: str = ""
    items_en: list[str] = []
    items_cs: list[str] = []
    item_open = False

    def flush() -> None:
        if current_version is not None:
            entries.append(
                ChangelogEntry(
                    current_version, current_date, tuple(items_en), tuple(items_cs)
                )
            )

    for raw in text.splitlines():
        line = raw.rstrip()
        header = re.match(r"^## \[([^\]]+)\] - (\d{4}-\d{2}-\d{2})$", line)
        if header:
            flush()
            current_version = header.group(1)
            current_date = header.group(2)
            section = ""
            items_en = []
            items_cs = []
            item_open = False
            continue
        if current_version is None:
            continue
        if line.startswith("### "):
            section = line[4:].strip().lower()
            item_open = False
            continue
        if line.startswith("- "):
            item = line[2:].strip()
            if section == "english":
                items_en.append(item)
            elif section == "czech":
                items_cs.append(item)
            item_open = section in ("english", "czech")
            continue
        # Wrapped markdown bullets continue on indented lines; join them so the
        # manifest and release notes keep the whole item instead of its first line.
        if item_open and line[:1].isspace() and line.strip():
            items = items_en if section == "english" else items_cs
            items[-1] = f"{items[-1]} {line.strip()}"
        else:
            item_open = False
    flush()
    return entries


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def human_size(size: int) -> str:
    if size >= 1024 * 1024:
        return f"{size / (1024 * 1024):.0f} MB"
    if size >= 1024:
        return f"{size / 1024:.0f} kB"
    return f"{size} B"


def platform_entry(
    *,
    label: str,
    fmt: str,
    arch: str,
    filename: str,
    url: str,
    path: Path,
    hint_cs: str,
    hint_en: str,
) -> dict[str, object]:
    size = path.stat().st_size
    return {
        "label": label,
        "format": fmt,
        "arch": arch,
        "filename": filename,
        "url": url,
        "size": human_size(size),
        "sha256": sha256_file(path),
        "available": True,
        "hint_cs": hint_cs,
        "hint_en": hint_en,
    }


def build_manifest(
    version: str,
    assets_dir: Path,
    base_url: str,
    released_at: str,
) -> dict[str, object]:
    windows_name = f"FishaoMarket-Setup-{version}.exe"
    linux_name = f"FishaoMarket-{version}-x86_64.AppImage"
    windows_path = assets_dir / windows_name
    linux_path = assets_dir / linux_name
    for required in (windows_path, linux_path):
        if not required.is_file():
            raise FileNotFoundError(f"Missing release asset: {required}")

    entries = parse_changelog()
    latest = next((entry for entry in entries if entry.version == version), None)
    changelog: list[dict[str, object]] = []
    for entry in entries:
        changelog.append(
            {
                "version": entry.version,
                "date": entry.date,
                "items_cs": list(entry.items_cs),
                "items_en": list(entry.items_en),
            }
        )
    if latest is None:
        raise ValueError(f"CHANGELOG.md has no entry for version {version}")

    return {
        "version": version,
        "released_at": released_at or latest.date,
        "platforms": {
            "windows": platform_entry(
                label="Windows",
                fmt=".exe",
                arch="64-bit",
                filename=windows_name,
                url=f"{base_url}/{windows_name}",
                path=windows_path,
                hint_cs="Klasický 64-bit instalátor (.exe) pro Windows 10/11",
                hint_en="Standard 64-bit installer (.exe) for Windows 10/11",
            ),
            "linux": platform_entry(
                label="Linux",
                fmt=".AppImage",
                arch="x86_64",
                filename=linux_name,
                url=f"{base_url}/{linux_name}",
                path=linux_path,
                hint_cs="Jediný spustitelný soubor (.AppImage) · X11 & Wayland",
                hint_en="Single executable bundle (.AppImage) · X11 & Wayland",
            ),
        },
        "changelog": changelog,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--assets-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--base-url",
        default="",
        help="Asset base URL (default: GitHub release v<version> download URL)",
    )
    parser.add_argument("--released-at", default="")
    parser.add_argument("--notes-out", type=Path, default=None)
    args = parser.parse_args(argv)

    base = args.base_url or (
        "https://github.com/LordMage21/fishao-market-tracker/releases/download/"
        f"v{args.version}"
    )
    manifest = build_manifest(args.version, args.assets_dir, base, args.released_at)
    args.out.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {args.out}")
    if args.notes_out is not None:
        entry = next(e for e in parse_changelog() if e.version == args.version)
        lines = [f"# FISHAO Market v{entry.version}", "", f"Released: {entry.date}", ""]
        lines.extend(f"- {item}" for item in entry.items_en)
        args.notes_out.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"Wrote {args.notes_out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
