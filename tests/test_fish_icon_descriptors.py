"""Unit tests for ``scripts/capture_fish_icons.py`` and bundled ``FMD3`` data."""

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
    """Verify fixed-frame fitting, joint hue histogram and L histogram."""

    def test_fit_inside_fixed_frame_ignores_alpha_at_or_below_threshold(self) -> None:
        width, height = 40, 20
        pixels: list[tuple[int, int, int, int]] = [(0, 0, 0, 0)] * (width * height)
        # Alpha == 64 must be ignored by the strict alpha > 64 foreground check.
        pixels[0] = (255, 0, 0, 64)
        # Foreground rectangle: x in [10..29] (w=20), y in [5..14] (h=10), aspect 2.0.
        for y in range(5, 15):
            for x in range(10, 30):
                pixels[y * width + x] = (255, 255, 255, 255)
        desc = icons.compute_descriptor(42, _make_sprite(width, height, pixels))
        self.assertEqual(desc.fish_id, 42)
        self.assertEqual(desc.src_aspect_milli, 2000)
        self.assertEqual(len(desc.occ_32x12), icons.GRID_CELLS)
        self.assertEqual(len(desc.lab_32x12), icons.GRID_CELLS * 3)
        # Aspect 2.0 fitted into 32×12: 24 columns wide, 12 rows high, centred.
        for y in range(icons.GRID_H):
            row = desc.occ_32x12[y * icons.GRID_W : (y + 1) * icons.GRID_W]
            self.assertEqual(list(row[:4]), [0, 0, 0, 0])
            self.assertEqual(list(row[4:28]), [255] * 24)
            self.assertEqual(list(row[28:]), [0, 0, 0, 0])
        active_lab = desc.lab_32x12[(0 * icons.GRID_W + 4) * 3 : (0 * icons.GRID_W + 4) * 3 + 3]
        self.assertEqual(bytes(active_lab), bytes([255, 128, 128]))
        # White lands in L bin 7 and joint a* bin 2 × b* bin 4 → index 4*6+2.
        self.assertEqual(desc.hist_l[7], 255)
        self.assertEqual(sum(desc.hist_l), 255)
        self.assertEqual(desc.joint_ab[4 * 6 + 2], 255)
        self.assertEqual(sum(desc.joint_ab), 255)

    def test_long_sprite_keeps_aspect_in_fixed_frame(self) -> None:
        # A 10:1 sprite fills the frame width and only ~3 rows of height.
        pixels = [(20, 120, 220, 255)] * (100 * 10)
        desc = icons.compute_descriptor(7, _make_sprite(100, 10, pixels))
        filled_rows = [
            y for y in range(icons.GRID_H)
            if any(desc.occ_32x12[y * icons.GRID_W : (y + 1) * icons.GRID_W])
        ]
        self.assertLessEqual(len(filled_rows), 4)
        self.assertEqual(desc.occ_32x12[0], 0)
        self.assertEqual(desc.occ_32x12[(icons.GRID_H // 2) * icons.GRID_W], 255)
        self.assertTrue(any(value > 0 for value in desc.joint_ab))

    def test_fully_transparent_sprite_raises(self) -> None:
        empty = _make_sprite(8, 8, [(0, 0, 0, 64)] * 64)
        with self.assertRaises(ValueError):
            icons.compute_descriptor(1, empty)


class BinaryFormatTests(unittest.TestCase):
    """Verify FMD3 packing, unpacking, sorting, and error handling."""

    def test_roundtrip_and_sorting(self) -> None:
        rec_hi = icons.compute_descriptor(120, _make_sprite(16, 8, [(255, 0, 0, 255)] * 128))
        rec_lo = icons.compute_descriptor(14, _make_sprite(12, 12, [(0, 255, 0, 255)] * 144))
        blob = icons.pack_fmd3([rec_hi, rec_lo])
        self.assertEqual(len(blob), 16 + 2 * 1600)
        magic, version, count, flags, reserved = struct.unpack_from("<4sHHI4s", blob, 0)
        self.assertEqual(magic, b"FMD3")
        self.assertEqual(version, 3)
        self.assertEqual(count, 2)
        self.assertEqual(flags, 0)
        self.assertEqual(reserved, b"\x00\x00\x00\x00")
        unpacked = icons.unpack_fmd3(blob)
        self.assertEqual([item.fish_id for item in unpacked], [14, 120])
        self.assertEqual(unpacked[0], rec_lo)
        self.assertEqual(unpacked[1], rec_hi)

    def test_rejects_duplicate_and_corrupt_blobs(self) -> None:
        rec = icons.compute_descriptor(14, _make_sprite(4, 4, [(255, 255, 255, 255)] * 16))
        with self.assertRaises(ValueError):
            icons.pack_fmd3([rec, rec])
        valid = icons.pack_fmd3([rec])
        with self.assertRaises(ValueError):
            icons.unpack_fmd3(b"FMD2" + valid[4:])
        with self.assertRaises(ValueError):
            icons.unpack_fmd3(valid[:-1])
        with self.assertRaises(ValueError):
            icons.unpack_fmd3(valid[:4] + struct.pack("<H", 4) + valid[6:])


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
            records = icons.unpack_fmd3(output.read_bytes())
            self.assertEqual([item.fish_id for item in records], [14, 15])

    def test_abort_on_429_preserves_existing_output(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            seed = root / "seed.json"
            cache = root / "icons"
            output = root / "out.bin"
            seed.write_text(json.dumps({"catalog": [[14, "A", "A"], [15, "B", "B"]]}), encoding="utf-8")
            sentinel = b"existing-fmd3-sentinel"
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

    def test_bundled_fmd3_file_matches_seed_catalog(self) -> None:
        self.assertTrue(DESCRIPTORS_PATH.is_file(), f"Missing {DESCRIPTORS_PATH}")
        data = DESCRIPTORS_PATH.read_bytes()
        records = icons.unpack_fmd3(data)
        expected_ids = icons.load_seed_fish_ids(SEED_PATH)
        self.assertEqual(len(records), len(expected_ids))
        self.assertEqual([rec.fish_id for rec in records], expected_ids)
        self.assertEqual(len(data), 16 + len(expected_ids) * 1600)
        for rec in records:
            self.assertTrue(any(value > 0 for value in rec.occ_32x12))
            self.assertTrue(any(value > 0 for value in rec.joint_ab))
            self.assertGreater(sum(rec.hist_l), 0)
            self.assertGreater(rec.src_aspect_milli, 0)


if __name__ == "__main__":
    unittest.main()
