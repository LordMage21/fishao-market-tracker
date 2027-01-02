"""Discovery of the optional external asset pack (fish thumbnails, maps & HUD).

The public repository ships no third-party FISHAO artwork. Users who have a
compatible local asset pack can place it in ``assets/`` or point the app at it
via Settings or ``FISHAO_ASSET_PACK``.

Preferred layout (``assets/``)::

    assets/
      fish_assets/
        <fish_id>.webp             # 160 px thumbnails (or fish/<fish_id>.webp)
        fish_icon_descriptors.bin  # optional FMD3 HUD descriptors
      map_assets/
        palm_island.webp           # optional zone maps (.webp/.png/.jpg)
      manifest.json                # optional, informational

Legacy ``fish_assets/`` layout (``fish/<fish_id>.webp``, ``maps/``,
``fish_icon_descriptors.bin`` at root) and ``local_data/fish_assets/`` remain
fully supported as automatic fallbacks.

The resolver is intentionally free of Qt imports so it can be used by the HUD
bridge, headless checks and unit tests.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, TypeAlias

ASSET_PACK_ENV: str = "FISHAO_ASSET_PACK"
ASSET_ROOT_DIRNAME: str = "assets"
ASSET_PACK_DIRNAME: str = "fish_assets"
FISH_ASSETS_DIR: str = "fish_assets"
MAP_ASSETS_DIR: str = "map_assets"
FISH_DIR: str = "fish"
MAPS_DIR: str = "maps"
DESCRIPTORS_FILENAME: str = "fish_icon_descriptors.bin"
MAP_IMAGE_SUFFIXES: tuple[str, ...] = (".webp", ".png", ".jpg", ".jpeg")
SOURCE_ROOT: Path = Path(__file__).resolve().parent.parent

AssetPackSource: TypeAlias = Literal[
    "setting", "env", "assets", "local_data", "data_dir", "executable", "none"
]


@dataclass(frozen=True)
class AssetPackInfo:
    """Resolved external pack root and the runtime-relevant files found in it."""

    root: Path | None = None
    fish_dir: Path | None = None
    maps_dir: Path | None = None
    descriptors: Path | None = None
    fish_count: int = 0
    map_count: int = 0
    source: AssetPackSource = "none"

    @property
    def is_empty(self) -> bool:
        """Whether no usable fish thumbnails, maps or descriptors were found."""
        return self.fish_count == 0 and self.map_count == 0 and self.descriptors is None


def _count_webp(directory: Path) -> int:
    try:
        return sum(1 for _ in directory.glob("*.webp"))
    except OSError:
        return 0


def _count_maps(directory: Path) -> int:
    try:
        return sum(
            1 for item in directory.iterdir()
            if item.is_file() and item.suffix.lower() in MAP_IMAGE_SUFFIXES
        )
    except OSError:
        return 0


def _resolve_fish_dir(root: Path) -> tuple[Path | None, int]:
    """Locate fish thumbnails inside ``assets/fish_assets/`` or legacy ``fish/``."""
    candidates = (
        root / FISH_ASSETS_DIR / FISH_DIR,
        root / FISH_ASSETS_DIR,
        root / FISH_DIR,
    )
    fallback_dir: Path | None = None
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        if fallback_dir is None:
            fallback_dir = candidate
        count = _count_webp(candidate)
        if count > 0:
            return candidate, count
    # Also allow pointing Settings directly at a folder containing <id>.webp files.
    root_count = _count_webp(root)
    if root_count > 0:
        return root, root_count
    return fallback_dir, 0


def _resolve_maps_dir(root: Path) -> tuple[Path | None, int]:
    """Locate optional map images inside ``map_assets/`` or legacy ``maps/``."""
    candidates = (
        root / MAP_ASSETS_DIR,
        root / MAPS_DIR,
    )
    fallback_dir: Path | None = None
    for candidate in candidates:
        if not candidate.is_dir():
            continue
        if fallback_dir is None:
            fallback_dir = candidate
        count = _count_maps(candidate)
        if count > 0:
            return candidate, count
    return fallback_dir, 0


def _resolve_descriptors(root: Path) -> Path | None:
    """Locate optional FMD3 descriptors in ``fish_assets/`` or pack root."""
    for candidate in (
        root / FISH_ASSETS_DIR / DESCRIPTORS_FILENAME,
        root / DESCRIPTORS_FILENAME,
    ):
        if candidate.is_file():
            return candidate
    return None


def inspect_asset_pack(path: str | Path, source: AssetPackSource = "none") -> AssetPackInfo:
    """Inspect one candidate directory without searching any fallbacks."""
    root = Path(path).expanduser()
    if not root.is_dir():
        return AssetPackInfo()
    try:
        root = root.resolve()
    except OSError:
        root = root.absolute()
    fish_dir, fish_count = _resolve_fish_dir(root)
    maps_dir, map_count = _resolve_maps_dir(root)
    descriptors = _resolve_descriptors(root)
    return AssetPackInfo(
        root=root,
        fish_dir=fish_dir,
        maps_dir=maps_dir,
        descriptors=descriptors,
        fish_count=fish_count,
        map_count=map_count,
        source=source,
    )


def _candidate_dirs(
    configured: str,
    *,
    env: Mapping[str, str],
    data_dir: Path | None,
    source_root: Path | None,
) -> list[tuple[Path, AssetPackSource]]:
    candidates: list[tuple[Path, AssetPackSource]] = []
    raw_env = env.get(ASSET_PACK_ENV, "").strip()
    disable_auto = raw_env.lower() in ("off", "0", "false", "none")

    def add(value: str | Path | None, source: AssetPackSource) -> None:
        if value is None:
            return
        text = str(value).strip()
        if not text:
            return
        path = Path(text).expanduser()
        if not path.is_absolute():
            path = Path.cwd() / path
        if not any(existing == path for existing, _ in candidates):
            candidates.append((path, source))

    add(configured, "setting")
    if disable_auto:
        return candidates
    add(raw_env, "env")
    base = source_root if source_root is not None else SOURCE_ROOT
    add(base / ASSET_ROOT_DIRNAME, "assets")
    add(base / "local_data" / ASSET_PACK_DIRNAME, "local_data")
    if data_dir is not None:
        add(data_dir / ASSET_ROOT_DIRNAME, "data_dir")
        add(data_dir / ASSET_PACK_DIRNAME, "data_dir")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
        add(exe_dir / ASSET_ROOT_DIRNAME, "executable")
        add(exe_dir / "_internal" / ASSET_ROOT_DIRNAME, "executable")
        add(exe_dir / ASSET_PACK_DIRNAME, "executable")
        add(exe_dir / "_internal" / ASSET_PACK_DIRNAME, "executable")
    return candidates


def resolve_asset_pack(
    configured: str = "",
    *,
    env: Mapping[str, str] | None = None,
    data_dir: Path | None = None,
    source_root: Path | None = None,
) -> AssetPackInfo:
    """Resolve the first usable asset pack in Settings/env/assets/local/data order.

    Setting ``FISHAO_ASSET_PACK`` to off/0/false/none disables automatic
    fallbacks while still honoring an explicit Settings path.
    """
    environment = os.environ if env is None else env
    for candidate, source in _candidate_dirs(
        configured, env=environment, data_dir=data_dir, source_root=source_root
    ):
        info = inspect_asset_pack(candidate, source)
        if not info.is_empty:
            return info
    return AssetPackInfo()


def thumbnail_path(pack: AssetPackInfo, fish_id: int) -> Path | None:
    """Return the external thumbnail for one fish, or ``None`` if absent."""
    if pack.fish_dir is None or fish_id <= 0:
        return None
    candidate = pack.fish_dir / f"{fish_id}.webp"
    return candidate if candidate.is_file() else None


def map_image_path(pack: AssetPackInfo, map_name: str) -> Path | None:
    """Return an optional user-supplied zone map image from ``map_assets/`` or ``maps/``."""
    if pack.maps_dir is None or not map_name or "/" in map_name or "\\" in map_name:
        return None
    for suffix in MAP_IMAGE_SUFFIXES:
        candidate = pack.maps_dir / f"{map_name}{suffix}"
        if candidate.is_file():
            return candidate
    return None
