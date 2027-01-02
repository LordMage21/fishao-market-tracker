"""Unit tests for external asset pack discovery and settings persistence."""

from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from fishao_market.assets import (
    ASSET_PACK_ENV,
    FISH_ASSETS_DIR,
    FISH_DIR,
    MAP_ASSETS_DIR,
    MAPS_DIR,
    AssetPackInfo,
    inspect_asset_pack,
    map_image_path,
    resolve_asset_pack,
    thumbnail_path,
)
from fishao_market.store import Store, StoreError, read_backup, validate_backup
from scripts.build_asset_pack import _copy_optional_maps, build_pack


def _make_pack(root: Path, *, fish_ids: tuple[int, ...] = (), descriptors: bool = False) -> None:
    root.mkdir(parents=True, exist_ok=True)
    if fish_ids:
        fish = root / FISH_DIR
        fish.mkdir(exist_ok=True)
        for fish_id in fish_ids:
            (fish / f"{fish_id}.webp").write_bytes(b"webp")
    if descriptors:
        (root / "fish_icon_descriptors.bin").write_bytes(b"fmd3")


class AssetPackResolverTests(unittest.TestCase):
    def test_empty_and_partial_packs(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            self.assertTrue(inspect_asset_pack(root).is_empty)
            fish_only = root / "fish-only"
            _make_pack(fish_only, fish_ids=(17, 18))
            info = inspect_asset_pack(fish_only)
            self.assertEqual(info.fish_count, 2)
            self.assertIsNone(info.descriptors)
            self.assertEqual(thumbnail_path(info, 17), (fish_only / "fish" / "17.webp").resolve())
            self.assertIsNone(thumbnail_path(info, 999))
            desc_only = root / "desc-only"
            _make_pack(desc_only, descriptors=True)
            self.assertEqual(inspect_asset_pack(desc_only).fish_count, 0)
            self.assertIsNotNone(inspect_asset_pack(desc_only).descriptors)

    def test_priority_and_auto_detection(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            data = root / "data"
            _make_pack(source / "local_data" / "fish_assets", fish_ids=(1,))
            _make_pack(data / "fish_assets", fish_ids=(2,))
            env_pack = root / "env-pack"
            _make_pack(env_pack, fish_ids=(3,))
            setting_pack = root / "setting-pack"
            _make_pack(setting_pack, fish_ids=(4,))

            env = {ASSET_PACK_ENV: str(env_pack)}
            # Explicit setting beats env, env beats local_data, local_data beats data_dir.
            info = resolve_asset_pack(
                str(setting_pack), env=env, data_dir=data, source_root=source
            )
            self.assertEqual(info.source, "setting")
            self.assertEqual(info.fish_count, 1)
            self.assertTrue(thumbnail_path(info, 4) is not None)

            info = resolve_asset_pack("", env=env, data_dir=data, source_root=source)
            self.assertEqual(info.source, "env")
            self.assertTrue(thumbnail_path(info, 3) is not None)

            info = resolve_asset_pack("", env={}, data_dir=data, source_root=source)
            self.assertEqual(info.source, "local_data")
            self.assertTrue(thumbnail_path(info, 1) is not None)

            (source / "local_data" / "fish_assets" / "fish" / "1.webp").unlink()
            # The local pack became empty, so data_dir should win.
            info = resolve_asset_pack("", env={}, data_dir=data, source_root=source)
            self.assertEqual(info.source, "data_dir")
            self.assertTrue(thumbnail_path(info, 2) is not None)

    def test_env_off_disables_auto_but_allows_setting(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            _make_pack(source / "local_data" / "fish_assets", fish_ids=(1,))
            setting_pack = root / "setting"
            _make_pack(setting_pack, fish_ids=(2,))
            env = {ASSET_PACK_ENV: "off"}
            self.assertTrue(resolve_asset_pack("", env=env, source_root=source).is_empty)
            info = resolve_asset_pack(str(setting_pack), env=env, source_root=source)
            self.assertEqual(info.root, setting_pack.resolve())
            self.assertEqual(info.source, "setting")

    def test_invalid_configured_settings_falls_back(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "source"
            _make_pack(source / "local_data" / "fish_assets", descriptors=True)
            info = resolve_asset_pack(
                str(root / "missing"), env={}, source_root=source
            )
            self.assertEqual(info.source, "local_data")
            self.assertIsNotNone(info.descriptors)
            self.assertTrue(AssetPackInfo().is_empty)


class AssetPackSettingsTests(unittest.TestCase):
    def test_store_setting_validation_clear_and_backup(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            with closing(Store(root / "fishao.sqlite3")) as store:
                self.assertEqual(store.asset_pack_dir(), "")
                with self.assertRaises(StoreError):
                    store.set_asset_pack_dir(str(root / "missing"))
                empty_dir = root / "empty"
                empty_dir.mkdir()
                with self.assertRaises(StoreError):
                    store.set_asset_pack_dir(str(empty_dir))
                pack = root / "pack"
                _make_pack(pack, fish_ids=(17,), descriptors=True)
                saved = store.set_asset_pack_dir(str(pack))
                self.assertEqual(saved, str(pack.resolve()))
                self.assertEqual(store.asset_pack_dir(), saved)

                backup_path = root / "backup.json"
                store.export(backup_path)
                exported = read_backup(backup_path)
                settings = exported["settings"]
                assert isinstance(settings, dict)
                self.assertEqual(settings["asset_pack_dir"], saved)

                bad = json.loads(backup_path.read_text(encoding="utf-8"))
                bad["settings"]["asset_pack_dir"] = "x" * 1025
                with self.assertRaises(StoreError):
                    validate_backup(bad)
                bad["settings"]["asset_pack_dir"] = "bad\x00path"
                with self.assertRaises(StoreError):
                    validate_backup(bad)

                self.assertEqual(store.set_asset_pack_dir(""), "")
                self.assertEqual(store.asset_pack_dir(), "")

                # HUD recognition mode persistence and backup validation.
                self.assertEqual(store.hud_recognition(), "")
                with self.assertRaises(StoreError):
                    store.set_hud_recognition("both")
                self.assertEqual(store.set_hud_recognition("names"), "names")
                self.assertEqual(store.hud_recognition(), "names")
                self.assertEqual(store.set_hud_recognition("icons"), "icons")
                self.assertEqual(store.hud_recognition(), "icons")

                rec_backup = root / "rec_backup.json"
                store.export(rec_backup)
                rec_data = read_backup(rec_backup)
                rec_settings = rec_data["settings"]
                assert isinstance(rec_settings, dict)
                self.assertEqual(rec_settings["hud_recognition"], "icons")

                bad_rec = json.loads(rec_backup.read_text(encoding="utf-8"))
                bad_rec["settings"]["hud_recognition"] = "bogus"
                with self.assertRaises(StoreError):
                    validate_backup(bad_rec)

    def test_packaging_spec_excludes_third_party_assets(self) -> None:
        spec = (Path(__file__).resolve().parent.parent / "scripts" /
                "FishaoMarket.spec").read_text(encoding="utf-8")
        self.assertIn("Third-party fish assets must not be packaged", spec)
        self.assertNotIn("assets/fish", spec)


class AssetPackMapsTests(unittest.TestCase):
    def test_inspect_counts_maps_and_maps_only_pack_is_non_empty(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            pack = Path(folder) / "maps-only"
            maps = pack / MAPS_DIR
            maps.mkdir(parents=True)
            (maps / "palm_island.png").write_bytes(b"png")
            (maps / "readme.txt").write_text("ignore", encoding="utf-8")
            info = inspect_asset_pack(pack)
            self.assertEqual(info.fish_count, 0)
            self.assertIsNone(info.descriptors)
            self.assertEqual(info.map_count, 1)
            self.assertFalse(info.is_empty)

            (maps / "other_zone.webp").write_bytes(b"webp")
            self.assertEqual(inspect_asset_pack(pack).map_count, 2)

    def test_map_image_path_resolution_and_traversal_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            pack = Path(folder) / "pack"
            maps = pack / MAPS_DIR
            maps.mkdir(parents=True)
            (maps / "palm_island.webp").write_bytes(b"webp")
            (maps / "second_map.png").write_bytes(b"png")
            (pack / "secret.png").write_bytes(b"secret")
            info = inspect_asset_pack(pack)

            self.assertEqual(
                map_image_path(info, "palm_island"),
                (maps / "palm_island.webp").resolve(),
            )
            self.assertEqual(
                map_image_path(info, "second_map"),
                (maps / "second_map.png").resolve(),
            )
            self.assertIsNone(map_image_path(info, "missing"))
            self.assertIsNone(map_image_path(info, ""))
            self.assertIsNone(map_image_path(info, "../secret"))
            self.assertIsNone(map_image_path(info, "a/b"))
            self.assertIsNone(map_image_path(info, "a\\b"))

    def test_copy_optional_maps_copies_webp_converts_png_and_skips_absent(self) -> None:
        from PIL import Image

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            output = root / "out"
            output.mkdir()

            # Absent / None / missing / empty source dirs are skipped cleanly.
            self.assertEqual(_copy_optional_maps(None, output), 0)
            self.assertEqual(_copy_optional_maps(root / "missing", output), 0)
            empty_src = root / "empty"
            empty_src.mkdir()
            self.assertEqual(_copy_optional_maps(empty_src, output), 0)
            self.assertFalse((output / MAPS_DIR).exists())

            src = root / "src"
            src.mkdir()
            (src / "zone_a.webp").write_bytes(b"raw-webp")
            image = Image.new("RGB", (8, 8), (12, 34, 56))
            image.save(src / "palm_island.png", format="PNG")
            (src / "notes.txt").write_text("ignored", encoding="utf-8")

            count = _copy_optional_maps(src, output)
            self.assertEqual(count, 2)
            self.assertEqual((output / MAP_ASSETS_DIR / "zone_a.webp").read_bytes(), b"raw-webp")
            converted = output / MAP_ASSETS_DIR / "palm_island.webp"
            self.assertTrue(converted.is_file())
            with Image.open(converted) as opened:
                self.assertEqual(opened.format, "WEBP")
                self.assertEqual(opened.size, (8, 8))
            self.assertFalse((output / MAP_ASSETS_DIR / "notes.webp").exists())

    def test_new_assets_root_layout_and_palm_map_only_build(self) -> None:
        from PIL import Image

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            source = root / "repo"
            assets_root = source / "assets"
            fish_dir = assets_root / FISH_ASSETS_DIR
            maps_dir = assets_root / MAP_ASSETS_DIR
            fish_dir.mkdir(parents=True)
            maps_dir.mkdir(parents=True)
            (fish_dir / "17.webp").write_bytes(b"webp")
            (fish_dir / "fish_icon_descriptors.bin").write_bytes(b"fmd3")
            (maps_dir / "palm_island.webp").write_bytes(b"map")
            # Legacy local_data/fish_assets should lose to repo/assets/.
            _make_pack(source / "local_data" / "fish_assets", fish_ids=(99,))

            info = resolve_asset_pack("", env={}, data_dir=root / "data", source_root=source)
            self.assertEqual(info.source, "assets")
            self.assertEqual(info.fish_count, 1)
            self.assertEqual(info.map_count, 1)
            self.assertIsNotNone(info.descriptors)
            self.assertEqual(thumbnail_path(info, 17), (fish_dir / "17.webp").resolve())
            self.assertEqual(map_image_path(info, "palm_island"), (maps_dir / "palm_island.webp").resolve())

            # Map-only build with --palm-map succeeds without needing 615 fish PNGs.
            palm_src = root / "palm.png"
            Image.new("RGB", (16, 16), (0, 120, 200)).save(palm_src, format="PNG")
            out_dir = root / "map-only-out"
            fish_count, desc_bytes = build_pack(
                Path("fishao_market/seed.json"), None, out_dir, maps_dir=None, palm_map=palm_src,
            )
            self.assertEqual((fish_count, desc_bytes), (0, 0))
            self.assertTrue((out_dir / MAP_ASSETS_DIR / "palm_island.webp").is_file())


if __name__ == "__main__":
    unittest.main()
