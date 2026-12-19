"""Unit tests for ``scripts/capture_fish_icons.py`` and bundled ``FMD2`` data."""

from __future__ import annotations

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from scripts import capture_fish_icons as icons

ROOT: Path = Path(__file__).resolve().parent.parent
SEED_PATH: Path = ROOT / "fishao_market" / "seed.json"
DESCRIPTORS_PATH: Path = ROOT / "fishao_market" / "fish_icon_descriptors.bin"


def _make_sprite(
    width: int,
    height: int,
    pixels: list[tuple[int, int, int, int]],
) -> Image.Image:
    image = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    image.putdata(pixels)
    return image


class ColorConversionTests(unittest.TestCase):
    """Verify exact IEC 61966-2-1 sRGB to CIELAB D65 conversion and quantization."""

    def test_black_white_and_primary_colors(self) -> None:
        l_blk, a_blk, b_blk = icons.srgb_to_lab(0, 0, 0)
        self.assertAlmostEqual(l_blk, 0.0, places=4)
        self.assertAlmostEqual(a_blk, 0.0, places=4)
        self.assertAlmostEqual(b_blk, 0.0, places=4)
        self.assertEqual(icons.quantize_lab(l_blk, a_blk, b_blk), (0, 128, 128))

        l_wht, a_wht, b_wht = icons.srgb_to_lab(255, 255, 255)
        self.assertAlmostEqual(l_wht, 100.0, places=4)
        self.assertAlmostEqual(a_wht, 0.0, places=3)
        self.assertAlmostEqual(b_wht, 0.0, places=3)
        self.assertEqual(icons.quantize_lab(l_wht, a_wht, b_wht), (255, 128, 128))

        l_red, a_red, b_red = icons.srgb_to_lab(255, 0, 0)
        # Values match the spec's exact D65 sRGB matrix (Y=0.2126729, Xn=0.95047, Zn=1.08883).
        self.assertAlmostEqual(l_red, 53.2408, places=3)
        self.assertAlmostEqual(a_red, 80.0925, places=3)
        self.assertAlmostEqual(b_red, 67.2032, places=3)

    def test_linearization_threshold_and_clamping(self) -> None:
        l_low, a_low, b_low = icons.srgb_to_lab(10, 10, 10)
        self.assertGreater(l_low, 0.0)
        self.assertAlmostEqual(a_low, 0.0, places=3)
        self.assertAlmostEqual(b_low, 0.0, places=3)
        self.assertEqual(icons.quantize_lab(-10.0, -200.0, 200.0), (0, 0, 255))
        self.assertEqual(icons.quantize_lab(120.0, 200.0, -200.0), (255, 255, 0))


class DescriptorMathTests(unittest.TestCase):
    """Verify tight cropping, pooling, empty cell sentinels, and histograms."""

    def test_tight_crop_ignores_alpha_at_or_below_threshold(self) -> None:
        width, height = 40, 20
        pixels: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * (width * height)
        # Alpha == 64 must be ignored by the strict alpha > 64 foreground check.
        pixels[0] = (255, 0, 0, 64)
        # Foreground rectangle: x in [10..29] (w=20), y in [5..14] (h=10).
        for y in range(5, 15):
            for x in range(10, 30):
                pixels[y * width + x] = (255, 255, 255, 255)
        desc = icons.compute_descriptor(42, _make_sprite(width, height, pixels))
        self.assertEqual(desc.fish_id, 42)
        self.assertEqual(desc.orig_aspect_milli, 2000)
        self.assertTrue(all(value == 255 for value in desc.sil_16x8))
        self.assertTrue(all(value == 255 for value in desc.fine_24x12_occ))
        self.assertEqual(desc.lab_8x4, bytes([255, 128, 128]) * 32)
        self.assertEqual(desc.fine_24x12_lab, bytes([255, 128, 128]) * 288)
        # White lands in L bin 7, a bin 3 (0 in [-86..98]), b bin 4 (0 in [-108..95]).
        self.assertEqual(desc.hist_lab[7], 255)
        self.assertEqual(sum(desc.hist_lab[0:8]), 255)
        self.assertEqual(sum(desc.hist_lab[8:16]), 255)
        self.assertEqual(sum(desc.hist_lab[16:24]), 255)

    def test_empty_cells_use_neutral_lab_sentinel(self) -> None:
        # Place opaque pixels only in the two diagonal corners of a 16x8 image.
        width, height = 16, 8
        pixels: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * (width * height)
        pixels[0] = (0, 0, 0, 255)
        pixels[(height - 1) * width + (width - 1)] = (255, 0, 0, 255)
        desc = icons.compute_descriptor(7, _make_sprite(width, height, pixels))
        # Cell (1, 0) in 8x4 is completely empty -> occupancy 0, LAB [0, 128, 128].
        self.assertEqual(desc.sil_16x8[1], 0)
        self.assertEqual(desc.lab_8x4[3:6], bytes([0, 128, 128]))
        # Histogram splits weight evenly between black (L bin 0) and red (L bin 4).
        self.assertIn(desc.hist_lab[0], (127, 128))
        self.assertIn(desc.hist_lab[4], (127, 128))

    def test_narrow_sprite_pools_without_empty_bucket_errors(self) -> None:
        desc = icons.compute_descriptor(
            9,
            _make_sprite(2, 3, [(12, 120, 240, 200)] * 6),
        )
        self.assertEqual(desc.orig_aspect_milli, 667)
        self.assertEqual(len(desc.fine_24x12_occ), 288)
        self.assertEqual(len(desc.fine_24x12_lab), 864)
        self.assertTrue(all(value == 200 for value in desc.sil_16x8))

    def test_fully_transparent_sprite_raises(self) -> None:
        empty = _make_sprite(8, 8, [(0, 0, 0, 64)] * 64)
        with self.assertRaises(ValueError):
            icons.compute_descriptor(1, empty)


class BinaryFormatTests(unittest.TestCase):
    """Verify FMD2 packing, unpacking, sorting, and error handling."""

    def test_roundtrip_and_sorting(self) -> None:
        rec_hi = icons.compute_descriptor(120, _make_sprite(16, 8, [(255, 0, 0, 255)] * 128))
        rec_lo = icons.compute_descriptor(14, _make_sprite(12, 12, [(0, 255, 0, 255)] * 144))
        blob = icons.pack_fmd2([rec_hi, rec_lo])
        self.assertEqual(len(blob), 16 + 2 * 1408)
        magic, version, count, flags, reserved = struct.unpack_from("<4sHHI4s", blob, 0)
        self.assertEqual(magic, b"FMD2")
        self.assertEqual(version, 2)
        self.assertEqual(count, 2)
        self.assertEqual(flags, 0)
        self.assertEqual(reserved, b"\x00\x00\x00\x00")
        unpacked = icons.unpack_fmd2(blob)
        self.assertEqual([item.fish_id for item in unpacked], [14, 120])
        self.assertEqual(unpacked[0], rec_lo)
        self.assertEqual(unpacked[1], rec_hi)

    def test_rejects_duplicate_and_corrupt_blobs(self) -> None:
        rec = icons.compute_descriptor(14, _make_sprite(4, 4, [(255, 255, 255, 255)] * 16))
        with self.assertRaises(ValueError):
            icons.pack_fmd2([rec, rec])
        valid = icons.pack_fmd2([rec])
        with self.assertRaises(ValueError):
            icons.unpack_fmd2(b"FMD1" + valid[4:])
        with self.assertRaises(ValueError):
            icons.unpack_fmd2(valid[:-1])
        with self.assertRaises(ValueError):
            icons.unpack_fmd2(valid[:4] + struct.pack("<H", 3) + valid[6:])


class CliAndSafetyTests(unittest.TestCase):
    """Verify --rebuild-only and abort-without-overwrite safety behavior."""

    def test_rebuild_only_uses_cache_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            seed = root / "seed.json"
            cache = root / "icons"
            output = root / "out.bin"
            cache.mkdir()
            seed.write_text(json.dumps({"catalog": [[14, "A", "A"], [15, "B", "B"]]}), encoding="utf-8")
            _make_sprite(10, 6, [(200, 100, 50, 255)] * 60).save(cache / "14.png")
            _make_sprite(8, 8, [(50, 100, 200, 255)] * 64).save(cache / "15.png")
            with patch.object(icons, "urlopen", side_effect=AssertionError("unexpected network call")):
                rc = icons.main([
                    "--seed", str(seed),
                    "--cache-dir", str(cache),
                    "--output", str(output),
                    "--rebuild-only",
                ])
            self.assertEqual(rc, 0)
            records = icons.unpack_fmd2(output.read_bytes())
            self.assertEqual([item.fish_id for item in records], [14, 15])

    def test_abort_on_429_preserves_existing_output(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            seed = root / "seed.json"
            cache = root / "icons"
            output = root / "out.bin"
            seed.write_text(json.dumps({"catalog": [[14, "A", "A"], [15, "B", "B"]]}), encoding="utf-8")
            sentinel = b"existing-fmd2-sentinel"
            output.write_bytes(sentinel)
            with patch.object(
                icons,
                "fetch_icon",
                side_effect=icons.HarvestAbortError("HTTP 429"),
            ) as mocked:
                rc = icons.main([
                    "--seed", str(seed),
                    "--cache-dir", str(cache),
                    "--output", str(output),
                    "--delay", "0",
                ])
            self.assertEqual(rc, 1)
            self.assertEqual(mocked.call_count, 1)
            self.assertEqual(output.read_bytes(), sentinel)


class BundledDescriptorsTests(unittest.TestCase):
    """Verify the committed ``fishao_market/fish_icon_descriptors.bin`` artifact."""

    def test_bundled_fmd2_file_matches_seed_catalog(self) -> None:
        self.assertTrue(DESCRIPTORS_PATH.is_file(), f"Missing {DESCRIPTORS_PATH}")
        data = DESCRIPTORS_PATH.read_bytes()
        records = icons.unpack_fmd2(data)
        expected_ids = icons.load_seed_fish_ids(SEED_PATH)
        self.assertEqual(len(records), len(expected_ids))
        self.assertEqual([rec.fish_id for rec in records], expected_ids)
        self.assertEqual(len(data), 16 + len(expected_ids) * 1408)
        for rec in records:
            self.assertTrue(any(value > 0 for value in rec.sil_16x8))
            self.assertTrue(any(value > 0 for value in rec.fine_24x12_occ))
            self.assertGreater(sum(rec.hist_lab[0:8]), 0)


if __name__ == "__main__":
    unittest.main()
