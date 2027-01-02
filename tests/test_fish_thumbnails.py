"""Tests for bundled fish thumbnail assets and ``scripts/make_fish_thumbnails.py``."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from scripts import make_fish_thumbnails as thumbs

ROOT: Path = Path(__file__).resolve().parent.parent
SEED_PATH: Path = ROOT / "fishao_market" / "seed.json"
ASSETS_DIR: Path = ROOT / "fishao_market" / "ui" / "assets" / "fish"


def _sprite(width: int, height: int) -> Image.Image:
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    for y in range(20, height - 20):
        for x in range(20, width - 20):
            image.putpixel((x, y), (40, 120, 220, 255))
    return image


class ThumbnailScriptTests(unittest.TestCase):
    """Verify crop, resize, WebP encoding and missing-cache safety."""

    def test_thumbnail_crops_alpha_and_limits_width(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "42.png"
            target = root / "out" / "42.webp"
            _sprite(400, 120).save(source)
            payload = thumbs.make_thumbnail(source, target, 160, 85)
            self.assertEqual(payload, target.read_bytes())
            with Image.open(target) as image:
                self.assertEqual(image.format, "WEBP")
                self.assertIn(image.mode, ("RGB", "RGBA"))
                self.assertEqual(image.width, 160)
                self.assertLessEqual(image.height, 160)

    def test_missing_cache_aborts_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            seed = root / "seed.json"
            cache = root / "icons"
            output = root / "out"
            seed.write_text(json.dumps({"catalog": [[14, "A", "A"], [15, "B", "B"]]}),
                            encoding="utf-8")
            cache.mkdir()
            _sprite(200, 80).save(cache / "14.png")
            rc = thumbs.main([
                "--seed", str(seed), "--cache-dir", str(cache),
                "--output-dir", str(output),
            ])
            self.assertEqual(rc, 1)
            self.assertFalse((output / "14.webp").exists())

    def test_build_writes_all_requested_ids(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cache = root / "icons"
            output = root / "out"
            cache.mkdir()
            _sprite(240, 100).save(cache / "14.png")
            _sprite(240, 100).save(cache / "15.png")
            missing, total = thumbs.build_thumbnails([14, 15], cache, output, 160, 85)
            self.assertEqual(missing, [])
            self.assertGreater(total, 0)
            self.assertTrue((output / "14.webp").is_file())
            self.assertTrue((output / "15.webp").is_file())


class BundledThumbnailsTests(unittest.TestCase):
    """Verify the public repo does not bundle fish artwork; local packs can be built."""

    def test_repository_has_no_bundled_fish_assets(self) -> None:
        self.assertFalse(ASSETS_DIR.exists())
        self.assertFalse((ROOT / "fishao_market" / "fish_icon_descriptors.bin").exists())
        placeholder = ROOT / "fishao_market" / "ui" / "assets" / "fish-placeholder.png"
        self.assertTrue(placeholder.is_file())
        with Image.open(placeholder) as image:
            self.assertEqual(image.size, (240, 160))
            self.assertEqual(image.mode, "RGBA")
            bbox = image.getchannel("A").getbbox()
            self.assertIsNotNone(bbox)
            assert bbox is not None
            self.assertGreater(bbox[2] - bbox[0], 120)

    def test_local_asset_pack_builder_creates_complete_pack(self) -> None:
        from scripts import build_asset_pack

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            seed = root / "seed.json"
            cache = root / "cache"
            output = root / "pack"
            cache.mkdir()
            seed.write_text(json.dumps({"catalog": [[14, "A", "A"], [15, "B", "B"]]}),
                            encoding="utf-8")
            _sprite(240, 100).save(cache / "14.png")
            _sprite(180, 90).save(cache / "15.png")
            count, descriptor_bytes = build_asset_pack.build_pack(seed, cache, output)
            self.assertEqual(count, 2)
            self.assertGreater(descriptor_bytes, 0)
            self.assertTrue((output / "fish_assets" / "14.webp").is_file())
            self.assertTrue((output / "fish_assets" / "15.webp").is_file())
            self.assertTrue((output / "fish_assets" / "fish_icon_descriptors.bin").is_file())
            manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["fish_count"], 2)
            self.assertTrue(manifest["has_descriptors"])


if __name__ == "__main__":
    unittest.main()
