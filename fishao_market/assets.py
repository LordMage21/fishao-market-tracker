"""Discovery of the optional external fish asset pack.

The public repository ships no third-party FISHAO artwork. Users who have a
compatible local asset pack can point the app at it via Settings or the
``FISHAO_ASSET_PACK`` environment variable. The expected layout is::

    <pack>/
      fish/<fish_id>.webp
      fish_icon_descriptors.bin
      manifest.json          # optional, currently informational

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
ASSET_PACK_DIRNAME: str = "fish_assets"
FISH_DIR: str = "fish"
DESCRIPTORS_FILENAME: str = "fish_icon_descriptors.bin"
SOURCE_ROOT: Path = Path(__file__).resolve().parent.parent

AssetPackSource: TypeAlias = Literal["setting", "env", "local_data", "data_dir", "executable", "none"]


@dataclass(frozen=True)
class AssetPackInfo:
    """Resolved external pack root and the runtime-relevant files found in it."""

    root: Path | None = None
    fish_dir: Path | None = None
    descriptors: Path | None = None
    fish_count: int = 0
    source: AssetPackSource = "none"

    @property
    def is_empty(self) -> bool:
        """Whether no usable fish thumbnails or descriptors were found."""
        return self.fish_count == 0 and self.descriptors is None


def inspect_asset_pack(path: str | Path, source: AssetPackSource = "none") -> AssetPackInfo:
    """Inspect one candidate directory without searching any fallbacks."""
    root = Path(path).expanduser()
    if not root.is_dir():
        return AssetPackInfo()
    try:
        root = root.resolve()
    except OSError:
        root = root.absolute()
    fish_dir = root / FISH_DIR
    fish_count = 0
    if fish_dir.is_dir():
        try:
            fish_count = sum(1 for _ in fish_dir.glob("*.webp"))
        except OSError:
            fish_count = 0
    descriptor_candidate = root / DESCRIPTORS_FILENAME
    descriptors: Path | None = descriptor_candidate if descriptor_candidate.is_file() else None
    return AssetPackInfo(
        root=root,
        fish_dir=fish_dir if fish_dir.is_dir() else None,
        descriptors=descriptors,
        fish_count=fish_count,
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
    add(base / "local_data" / ASSET_PACK_DIRNAME, "local_data")
    if data_dir is not None:
        add(data_dir / ASSET_PACK_DIRNAME, "data_dir")
    if getattr(sys, "frozen", False):
        exe_dir = Path(sys.executable).resolve().parent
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
    """Resolve the first usable asset pack in Settings/env/local/data order.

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
