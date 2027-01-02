"""Tests for the SQLite store, backup format and public source parsers."""

from __future__ import annotations

import gzip
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from datetime import UTC, date, datetime
from email.utils import format_datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from fishao_market.estimate import estimate, load_fish_spots, load_location_spots
from fishao_market.sources import (
    CatalogAssetCache, CatalogChanged, Estimates, MarketClosed, MarketSnapshot, ServerCatalogRow,
    ServerPricingPayload, ServerSyncPayload, SourceError, SourceHttpError, TrackerHistory,
    _check_market_date, _get, fetch_catalog_details, fetch_estimates,
    fetch_market, fetch_server_pricing, fetch_server_sync, fetch_tracker_history, parse_estimates,
    parse_market, parse_server_pricing, parse_server_sync, parse_tracker_month,
    parse_wiki_string_list, read_tracker_csv, resolve_sync_url,
)
from fishao_market.store import (
    FISH_SPOT_EXTRA_KEY, SCHEMA, SEED_PATH, Fish, FishHudMetric, Store,
    StoreError, atomic_json, data_dir, hud_score_tone, market_day, normalize, read_backup,
    read_exception_export, validate_backup,
)
from fishao_market.types import JsonObject


def snapshot(day: str, price: int = 40) -> MarketSnapshot:
    return MarketSnapshot(day, f"{day}T13:00:00+00:00", {14: (price, price * 3)})


def market_html(prices: str, status: str = "up") -> str:
    return (
        f'<h1>Fish market prices</h1> <span class="pill {status}">Status</span>'
        f"<script>kit.start(app, element, {{data:{{prices:{{{prices}}}}}}});</script>"
    )


def tracker_document(days: dict[str, int]) -> tuple[str, str | None, int]:
    mapped = {day: {"mapValue": {"fields": {
        "14": {"integerValue": str(price)}
    }}} for day, price in days.items()}
    return json.dumps({"fields": {"days": {"mapValue": {"fields": mapped}}}}), None, 0


class SourceTests(unittest.TestCase):
    def test_wiki_and_tracker_parsers(self) -> None:
        html = market_html('"14":{price:8,shiny:25,change:-22},"1000":{price:59,shiny:178,change:null}')
        self.assertEqual(parse_market(html, {14, 1000}), {14: (8, 25), 1000: (59, 178)})
        tracker = "window.FISHAO_ESTIMATED_PRICES = {14:{min:8,max:20},1e3:{min:216,max:540}};"
        self.assertEqual(parse_estimates(tracker, {14, 1000})[1000], (216, 540))

    def test_market_uses_one_request_for_all_fish(self) -> None:
        now = datetime(2026, 11, 27, 12, tzinfo=UTC)
        html = market_html('"14":{price:8,shiny:25,change:0}')
        with (
            patch("fishao_market.sources.datetime", wraps=datetime) as clock,
            patch("fishao_market.sources._get", return_value=(html, format_datetime(now), 0)) as get,
        ):
            clock.now.return_value = now
            result = fetch_market({14})
        self.assertEqual(result.prices, {14: (8, 25)})
        get.assert_called_once_with("https://www.fishao.net/wiki/market")

    def test_estimates_use_two_requests_and_no_fish_urls(self) -> None:
        page = '<script src="/dist/app.test.min.js"></script>'
        script = "window.FISHAO_ESTIMATED_PRICES = {14:{min:8,max:20}};"
        with patch("fishao_market.sources._get", side_effect=[(page, None, 0), (script, None, 0)]) as get:
            result = fetch_estimates({14})
        self.assertEqual(result.prices, {14: (8, 20)})
        self.assertEqual(get.call_count, 2)
        self.assertTrue(all("14" not in call.args[0] for call in get.call_args_list))

    def test_estimates_tolerate_new_catalog_fish_but_require_old_ones(self) -> None:
        tracker = "window.FISHAO_ESTIMATED_PRICES = {14:{min:8,max:20}};"
        self.assertEqual(parse_estimates(tracker, {14, 9999}, {9999}), {14: (8, 20)})
        with self.assertRaises(CatalogChanged):
            parse_estimates(tracker, {14, 9999})
        with self.assertRaises(CatalogChanged):
            parse_estimates("window.FISHAO_ESTIMATED_PRICES = {14:{min:8,max:20},9999:{min:1,max:2}};",
                            {14}, {9999})

    def test_catalog_sync_uses_a_few_assets_and_no_fish_urls(self) -> None:
        page = '<a href="/_app/immutable/nodes/2.abc.js">'
        core = (
            'import{o as k,s as A}from"../chunks/fish.js";'
            'var j=e({load:()=>F}),M=Object.assign({'
            '"/src/lib/wiki/langs/cz.json":()=>t(()=>import(`../chunks/cz.js`),[],import.meta.url),'
            '"/src/lib/wiki/langs/en.json":()=>t(()=>import(`../chunks/en.js`),[],import.meta.url)})'
        )
        fish = (
            'fish:[{id:14,name:`Piranha`,rating:4,factor:1,hue:-42,min:11,avg:20,max:40,'
            'locs:[2,10],baits:[`fish`,`insects`],places:[],times:[],dates:[],collections:[],fruitCombos:[]},'
            '{id:1000,name:`Greenland Shark`,rating:5,factor:.01,hue:0,min:1,avg:2,max:3,'
            'locs:[7],baits:[],places:[],times:[],dates:[],collections:[],fruitCombos:[]}],'
            'locations:[{id:2,name:`Pond`,lock:null},{id:7,name:`Sea`,lock:null},'
            '{id:10,name:`Raft`,lock:{level:100}}]'
        )
        cs = 'JSON.parse(`{"0":{"name":"Piraňa"},"1":{"name":"Žralok"}}`)'

        def fake_get(url: str, immutable: bool = False) -> tuple[str, str | None, int]:
            if "/wiki/fish?lang=cz" in url:
                return page, None, 0
            if "/nodes/2.abc.js" in url:
                return core, None, 0
            if url.endswith("/fish.js"):
                return fish, None, 0
            if url.endswith("/cz.js"):
                return cs, None, 0
            raise AssertionError(url)

        with patch("fishao_market.sources._get", side_effect=fake_get) as get:
            names, meta, factors, baits, sizes, locations, fish_locations = fetch_catalog_details()
        self.assertEqual(names[14], ("Piraňa", "Piranha"))
        self.assertEqual(names[1000], ("Žralok", "Greenland Shark"))
        self.assertEqual(meta, {14: (4, 0), 1000: (5, 0)})
        self.assertEqual(factors, {1000: 0.01})
        self.assertEqual(baits, {14: ("fish", "insects")})
        self.assertEqual(sizes, {14: (11, 20, 40), 1000: (1, 2, 3)})
        self.assertEqual(locations, {2: ("Pond", 0), 7: ("Sea", 0), 10: ("Raft", 100)})
        self.assertEqual(fish_locations, {14: (2, 10), 1000: (7,)})
        self.assertEqual(get.call_count, 4)
        self.assertTrue(all("14" not in call.args[0] and "1000" not in call.args[0]
                            for call in get.call_args_list))
        self.assertTrue(all(call.kwargs.get("immutable") for call in get.call_args_list[1:]))
        self.assertEqual(get.call_args_list[0].kwargs, {})

    def test_catalog_assets_are_reused_by_their_exact_urls(self) -> None:
        page = '<a href="/_app/immutable/nodes/2.abc.js">'
        core = (
            'import{o as k,s as A}from"../chunks/fish.js";'
            '"/src/lib/wiki/langs/cz.json":()=>t(()=>import(`../chunks/cz.js`),[],import.meta.url)'
        )
        fish = ('fish:[{id:14,name:`Piranha`,rating:4,min:11,avg:20,max:40,locs:[2],baits:[]}],'
                'locations:[{id:2,name:`Pond`,lock:null}]')
        cs = 'JSON.parse(`{"0":{"name":"Piraňa"}}`)'
        network = []

        def fake_get(url: str, immutable: bool = False) -> tuple[str, str | None, int]:
            network.append(url)
            if "/wiki/fish?lang=cz" in url:
                return page, None, 0
            if "/nodes/2.abc.js" in url:
                return core, None, 0
            if url.endswith("/fish.js"):
                return fish, None, 0
            if url.endswith("/cz.js"):
                return cs, None, 0
            raise AssertionError(url)

        class Cache:
            def __init__(self) -> None:
                self.rows = {}
                self.pruned = None

            def load(self, url: str) -> str | None:
                return self.rows.get(url)

            def save(self, url: str, body: str) -> None:
                self.rows[url] = body

            def prune(self, urls: set[str]) -> None:
                self.pruned = set(urls)

        cache = Cache()
        adapter = CatalogAssetCache(cache.load, cache.save, cache.prune)
        with patch("fishao_market.sources._get", side_effect=fake_get):
            first = fetch_catalog_details(adapter)
            self.assertEqual(len(network), 4)
            self.assertEqual(len(cache.rows), 3)
            network.clear()
            second = fetch_catalog_details(adapter)
        self.assertEqual(first, second)
        self.assertEqual(network, ["https://www.fishao.net/wiki/fish?lang=cz"])
        self.assertNotIn("https://www.fishao.net/wiki/fish?lang=cz", cache.pruned)
        self.assertEqual(len(cache.pruned), 3)

    def test_catalog_finds_the_versioned_data_chunk_before_the_route_node(self) -> None:
        page = (
            '<link href="/_app/immutable/nodes/2.abc.js" rel="modulepreload">'
            '<link href="/_app/immutable/chunks/shared.js" rel="modulepreload">'
            '<link href="/_app/immutable/chunks/data.js" rel="modulepreload">'
            '<link href="/_app/immutable/nodes/14.def.js" rel="modulepreload">'
        )
        core = ('import{x as y}from"../chunks/shared.js";'
                '"/src/lib/wiki/langs/cz.json":()=>t(()=>import(`../chunks/cz.js`),[],import.meta.url)')
        fish = ('fish:[{id:14,name:`Piranha`,rating:4,min:11,avg:20,max:40,locs:[2],baits:[]}],'
                'locations:[{id:2,name:`Pond`,lock:null}]')
        cs = 'JSON.parse(`{"0":{"name":"Piraňa"}}`)'

        def fake_get(url: str, immutable: bool = False) -> tuple[str, str | None, int]:
            if "/wiki/fish?lang=cz" in url:
                return page, None, 0
            if "/nodes/2.abc.js" in url:
                return core, None, 0
            if "/chunks/data.js" in url:
                return fish, None, 0
            if "/chunks/cz.js" in url:
                return cs, None, 0
            raise AssertionError(url)

        with patch("fishao_market.sources._get", side_effect=fake_get) as get:
            names = fetch_catalog_details()[0]
        self.assertEqual(names, {14: ("Piraňa", "Piranha")})
        self.assertEqual(get.call_count, 4)

    def test_catalog_stops_instead_of_scanning_unknown_chunks(self) -> None:
        page = (
            '<link href="/_app/immutable/nodes/2.abc.js" rel="modulepreload">'
            '<link href="/_app/immutable/nodes/14.def.js" rel="modulepreload">'
        )
        core = (
            'import{x as y}from"../chunks/one.js";'
            'import{z as q}from"../chunks/two.js";'
            '"/src/lib/wiki/langs/cz.json":()=>t(()=>import(`../chunks/cz.js`),[],import.meta.url)'
        )
        with patch("fishao_market.sources._get",
                   side_effect=[(page, None, 0), (core, None, 0)]) as get:
            with self.assertRaises(SourceError):
                fetch_catalog_details()
        self.assertEqual(get.call_count, 2)

    def test_wiki_requests_ask_for_gzip_and_only_assets_allow_reuse(self) -> None:
        class Response:
            def __init__(self, body: bytes) -> None:
                self.body = body
                self.headers = {"Content-Encoding": "gzip", "Age": "0"}

            def __enter__(self) -> Response:
                return self

            def __exit__(self, *args: object) -> bool:
                return False

            def geturl(self) -> str:
                return "https://www.fishao.net/wiki/market"

            def read(self, size: int = -1) -> bytes:
                return self.body

        with patch("fishao_market.sources.urlopen", return_value=Response(gzip.compress(b"market"))) as open:
            body, _, _ = _get("https://www.fishao.net/wiki/market")
        self.assertEqual(body, "market")
        request = open.call_args.args[0]
        self.assertEqual(request.get_header("Accept-encoding"), "gzip")
        self.assertEqual(request.get_header("Cache-control"), "no-cache")

        with patch("fishao_market.sources.urlopen", return_value=Response(gzip.compress(b"asset"))) as open:
            self.assertEqual(_get("https://www.fishao.net/_app/asset.js", immutable=True)[0], "asset")
        self.assertIsNone(open.call_args.args[0].get_header("Cache-control"))

    def test_incomplete_or_closed_market_is_not_a_snapshot(self) -> None:
        row = '"14":{price:8,shiny:25,change:0}'
        with self.assertRaises(SourceError):
            parse_market(market_html(row), {14, 1000})
        with self.assertRaises(SourceError):
            parse_market(market_html(f"{row},{row}"), {14})
        with self.assertRaises(SourceError):
            parse_market(market_html(row.replace("price:8", "price:0")), {14})
        with self.assertRaises(MarketClosed):
            parse_market(market_html(row, "down"), {14})

    def test_stale_or_undated_wiki_response_is_rejected(self) -> None:
        now = datetime(2026, 11, 26, 13, 1, tzinfo=UTC)
        _check_market_date("Thu, 26 Nov 2026 13:00:00 GMT", 0, now)
        for value, age in (("Wed, 25 Nov 2026 13:00:00 GMT", 0),
                           ("Thu, 26 Nov 2026 13:00:00 GMT", 901),
                           (None, 0)):
            with self.assertRaises(SourceError):
                _check_market_date(value, age, now)

    def test_tracker_month_preserves_the_daily_value_and_conflicts(self) -> None:
        def m(fields: JsonObject) -> JsonObject:
            return {"mapValue": {"fields": fields}}

        def i(value: int) -> dict[str, str]:
            return {"integerValue": str(value)}

        body = json.dumps({"fields": {"days": m({
            "2026-11-07": m({"14": i(500)}),
            "2026-11-25": m({"14": i(24), "17": {"arrayValue": {"values": [i(1), i(10)]}}}),
            "2026-11-26": m({"14": {"doubleValue": 37.0}}),
        })}})
        rows = parse_tracker_month(body, date(2026, 11, 13), date(2026, 11, 26))
        self.assertEqual(rows, [(14, "2026-11-25", 24), (17, "2026-11-25", 1),
                                (17, "2026-11-25", 10), (14, "2026-11-26", 37)])

    def test_tracker_quota_does_not_retry(self) -> None:
        with patch("fishao_market.sources._get", side_effect=SourceHttpError(429, "Quota exceeded")) as get:
            with self.assertRaises(SourceHttpError):
                fetch_tracker_history({14})
            get.assert_called_once()

    def test_tracker_backfills_from_reset_including_november_10(self) -> None:
        now = datetime(2026, 12, 4, 12, tzinfo=UTC)
        with (
            patch("fishao_market.sources.datetime", wraps=datetime) as clock,
            patch("fishao_market.sources._get", side_effect=[
                tracker_document({"2026-11-09": 9, "2026-11-10": 20, "2026-11-22": 21}),
                tracker_document({"2026-12-04": 33, "2026-12-05": 41}),
            ]) as get,
        ):
            clock.now.return_value = now
            result = fetch_tracker_history({14})
        self.assertEqual(result.prices, {(14, "2026-11-10"): 20, (14, "2026-12-04"): 33})
        self.assertEqual(result.archived_months, ("2026-11",))
        self.assertEqual(get.call_count, 2)
        self.assertIn("/2026-11?mask.", get.call_args_list[0].args[0])
        self.assertIn("/2026-12?mask.", get.call_args_list[1].args[0])

    def test_tracker_skips_finished_months_and_retains_partial_history_on_quota(self) -> None:
        with (
            patch("fishao_market.sources.datetime", wraps=datetime) as clock,
            patch("fishao_market.sources._get", side_effect=[
                tracker_document({"2026-12-01": 28}), SourceHttpError(429, "Quota exceeded"),
            ]) as get,
        ):
            clock.now.return_value = datetime(2027, 2, 4, 12, tzinfo=UTC)
            result = fetch_tracker_history({14}, {"2026-11"})
        self.assertEqual(get.call_count, 2)
        self.assertIn("/2026-12?mask.", get.call_args_list[0].args[0])
        self.assertIn("/2027-01?mask.", get.call_args_list[1].args[0])
        self.assertEqual(result.prices, {(14, "2026-12-01"): 28})
        self.assertEqual(result.archived_months, ("2026-12",))
        self.assertEqual(result.interruption.status, 429)

    def test_tracker_csv_groups_duplicates_and_skips_conflicts(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prices.csv"
            path.write_text("date;fish_id;price\n2026-01-05;14;25\n2026-01-05;14;25\n"
                            "2026-01-06;14;30\n2026-01-06;14;40\n2026-01-07;900;10\n",
                            encoding="utf-8-sig")
            history = read_tracker_csv(path, {14})
            self.assertEqual(history.prices, {(14, "2026-01-05"): 25})
            self.assertEqual((history.ambiguous, history.unknown), (1, 1))
            path.write_text("date,fish_id,price\n2026-01-11,14,25\n", encoding="utf-8")
            with self.assertRaisesRegex(SourceError, "CSV line 2"):
                read_tracker_csv(path, {14})

    def test_wiki_string_list_helper(self) -> None:
        segment = "locs:[3,8],places:[`EFPT_SEAGULL_HARBOR_BOAT`,`EFPT_PANHEIRA_BEACH_JETTY`]"
        self.assertEqual(
            parse_wiki_string_list(segment, "places"),
            ("EFPT_SEAGULL_HARBOR_BOAT", "EFPT_PANHEIRA_BEACH_JETTY"),
        )
        self.assertEqual(parse_wiki_string_list("locs:[1],places:[]", "places"), ())
        self.assertEqual(parse_wiki_string_list("locs:[1]", "places"), ())

    def test_data_path_supports_absolute_xdg_and_keeps_windows_path(self) -> None:
        absolute = Path.home() / "test-fishao-config"
        with patch("fishao_market.store.sys.platform", "linux"), patch.dict(
            os.environ, {"XDG_DATA_HOME": str(absolute)}
        ):
            self.assertEqual(data_dir(), absolute / "FishaoMarket")
        with patch("fishao_market.store.sys.platform", "linux"), patch.dict(
            os.environ, {"XDG_DATA_HOME": "relative"}
        ):
            self.assertEqual(data_dir(), Path.home() / ".local" / "share" / "FishaoMarket")
        with patch("fishao_market.store.sys.platform", "win32"), patch.dict(
            os.environ, {"LOCALAPPDATA": str(absolute)}
        ):
            self.assertEqual(data_dir(), absolute / "FishaoMarket")


class StoreTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)
        seed = self.folder / "seed.json"
        atomic_json(seed, {
            "format": 2, "catalog": [[14, "Piraňa obecná", "Piranha"]],
            "estimates": [[14, 20, 80]], "wiki_days": [], "observations": [],
            "settings": {"language": "cs"},
        })
        self.store = Store(self.folder / "test.sqlite3", seed)
        self.addCleanup(self.store.close)

    def test_bundled_seed_starts_offline(self) -> None:
        with patch("fishao_market.sources.urlopen", side_effect=AssertionError("Unexpected network")):
            store = Store(self.folder / "full.sqlite3")
            try:
                self.assertEqual(len(store.ids()), 615)
                row = {row.id: row for row in store.summaries(0)}[413]
                self.assertEqual((normalize(row.name_cs), row.name_en), ("akilolo zeleny", "Bird Wrasse"))
                self.assertEqual(row.days, 0)
                self.assertIsNone(row.estimate)
                self.assertIsNone(row.observed)
                self.assertIsNone(row.typical)
                self.assertEqual(store.fish_history(413, 0).observations, ())
                self.assertEqual(store.fish_baits()[606], ("fish", "insects"))
            finally:
                store.close()

    def test_existing_fish_update_keeps_history_and_refreshes_metadata(self) -> None:
        self.store.add_manual(14, "2026-01-05", 0, 80)
        names = {14: ("Nová piraňa", "New piranha"), 999: ("Nová", "New")}
        meta = {14: (3, 10), 999: (5, 0)}
        factors = {14: 0.2, 999: 0.5}
        baits = {14: ("dough",), 999: ("fish", "lures")}
        sizes = {14: (20, 45, 90), 999: (1, 2, 3)}
        locations = {14: (1, 9), 999: (1,)}
        location_catalog = {1: ("Laketown", 0), 9: ("Thombani Town", 80)}
        self.assertEqual(self.store.update_catalog_fish(
            names, meta, factors, baits, sizes, locations, location_catalog, {14}), 1)
        self.assertEqual(self.store.fish_meta()[14], (3, 10))
        self.assertEqual(self.store.fish_factors()[14], 0.2)
        self.assertEqual(self.store.fish_baits()[14], ("dough",))
        self.assertEqual(self.store.fish_sizes()[14], (20, 45, 90))
        self.assertEqual(self.store.fish_locations()[14], (1, 9))
        self.assertEqual(self.store.locations()[9], ("Thombani Town", 80))
        self.assertEqual(self.store.observation(14, "2026-01-05", 0), (80, "manual"))
        self.assertEqual(self.store.summaries(0)[0].name_cs, "Nová piraňa")
        backup = self.folder / "updated.json"
        self.store.export(backup)
        restored = Store(self.folder / "updated-restored.sqlite3", self.folder / "seed.json")
        try:
            restored.restore(backup)
            self.assertEqual(restored.fish_meta()[14], (3, 10))
            self.assertEqual(restored.fish_factors()[14], 0.2)
            self.assertEqual(restored.fish_baits()[14], ("dough",))
            self.assertEqual(restored.fish_sizes()[14], (20, 45, 90))
            self.assertEqual(restored.fish_locations()[14], (1, 9))
            self.assertEqual(restored.locations()[9], ("Thombani Town", 80))
            self.assertEqual(restored.observation(14, "2026-01-05", 0), (80, "manual"))
        finally:
            restored.close()
        with self.assertRaises(StoreError):
            self.store.update_catalog_fish(
                names, meta, factors, baits, sizes, locations, location_catalog, {14, 999})

    def test_deduplication_and_precedence_over_manual(self) -> None:
        day = "2026-01-05"
        self.assertTrue(self.store.add_manual(14, day, 0, 80))
        self.assertTrue(self.store.add_market(snapshot(day)))
        self.assertTrue(self.store.add_market(snapshot(day, 75)))
        self.assertFalse(self.store.add_manual(14, day, 0, 100))
        self.assertEqual(self.store.observation(14, day, 0), (75, "wiki"))
        self.assertEqual(self.store.observation(14, day, 1), (225, "wiki"))
        self.assertEqual(self.store.summaries(0)[0].days, 1)
        self.assertEqual(self.store.summaries(0)[0].typical, 75)
        self.assertEqual(self.store.summaries(1)[0].estimate, (60, 240))

    def test_remove_manual_deletes_only_own_prices(self) -> None:
        self.assertTrue(self.store.add_manual(14, "2026-01-05", 0, 80))
        self.assertTrue(self.store.add_manual(14, "2026-01-05", 1, 240))
        self.assertTrue(self.store.remove_manual(14, "2026-01-05", 0))
        self.assertIsNone(self.store.observation(14, "2026-01-05", 0))
        self.assertEqual(self.store.observation(14, "2026-01-05", 1), (240, "manual"))
        # a manual price replaces the user's own record automatically
        self.assertTrue(self.store.add_manual(14, "2026-01-05", 1, 250))
        self.assertEqual(self.store.observation(14, "2026-01-05", 1), (250, "manual"))
        self.assertFalse(self.store.remove_manual(14, "2026-01-05", 0))
        self.store.add_market(snapshot("2026-01-06"))
        self.assertFalse(self.store.remove_manual(14, "2026-01-06", 0))
        self.assertEqual(self.store.observation(14, "2026-01-06", 0), (40, "wiki"))
        self.store.add_tracker_history(TrackerHistory(
            "2026-01-07T12:00:00+00:00", {(14, "2026-01-07"): 33}))
        tracker_price = self.store.observation(14, "2026-01-07", 0)
        self.assertIsNotNone(tracker_price)
        assert tracker_price is not None
        self.assertEqual(tracker_price[1], "tracker")
        self.assertFalse(self.store.remove_manual(14, "2026-01-07", 0))
        self.assertEqual(self.store.observation(14, "2026-01-07", 0), tracker_price)
        # a Tracker price is protected like a wiki price: manual entry cannot replace it
        self.assertFalse(self.store.add_manual(14, "2026-01-07", 0, 999))
        self.assertEqual(self.store.observation(14, "2026-01-07", 0), tracker_price)

    def test_shiny_history_derives_missing_days_and_exact_prices_win(self) -> None:
        self.store.add_market(snapshot("2026-01-05", 10))
        self.store.add_manual(14, "2026-01-06", 0, 12)
        self.store.add_manual(14, "2026-01-06", 1, 40)
        self.store.add_manual(14, "2026-01-07", 0, 14)

        history = self.store.fish_history(14, 1)
        self.assertEqual(
            [(o.day, o.price, o.source) for o in history.observations],
            [("2026-01-05", 30, "wiki"), ("2026-01-06", 40, "manual"),
             ("2026-01-07", 42, "derived")],
        )
        self.assertEqual(history.estimate, (60, 240))
        row = self.store.summaries(1, today="2026-01-07")[0]
        self.assertEqual((row.today, row.previous, row.observed, row.typical, row.days),
                         (42, 40, (30, 42), 40, 3))

    def test_range_median_over_distinct_days(self) -> None:
        self.store.add_market(snapshot("2026-01-05", 10))
        self.store.add_manual(14, "2026-01-06", 0, 12)
        self.assertEqual(self.store.summaries(0)[0].observed, (10, 12))
        self.assertEqual(self.store.summaries(0)[0].typical, 11)
        for day, price in (("07", 14), ("08", 16), ("09", 50)):
            self.store.add_market(snapshot(f"2026-01-{day}", price))
        row = self.store.summaries(0)[0]
        self.assertEqual((row.observed, row.typical, row.days), ((10, 50), 14, 5))
        history = self.store.fish_history(14, 0)
        self.assertEqual(
            [(o.day, o.price, o.source) for o in history.observations],
            [("2026-01-05", 10, "wiki"), ("2026-01-06", 12, "manual"),
             ("2026-01-07", 14, "wiki"), ("2026-01-08", 16, "wiki"), ("2026-01-09", 50, "wiki")],
        )
        self.assertEqual(history.estimate, (20, 80))
        shiny = self.store.fish_history(14, 1)
        self.assertEqual(len(shiny.observations), 5)
        self.assertEqual(
            [(o.day, o.price, o.source) for o in shiny.observations],
            [("2026-01-05", 30, "wiki"), ("2026-01-06", 36, "derived"),
             ("2026-01-07", 42, "wiki"), ("2026-01-08", 48, "wiki"),
             ("2026-01-09", 150, "wiki")],
        )
        self.assertEqual(shiny.estimate, (60, 240))
        for bad_day in ("2026-01-11", "2026-01-99", "2100-01-01"):
            with self.assertRaises(StoreError):
                self.store.add_manual(14, bad_day, 0, 20)

    def test_today_price_and_change_follow_the_current_market_day(self) -> None:
        for day, price in (("05", 10), ("06", 20), ("07", 30)):
            self.assertTrue(self.store.add_manual(14, f"2026-01-{day}", 0, price))
        row = self.store.summaries(0, today="2026-01-07")[0]
        self.assertEqual((row.today, row.previous, row.change), (30, 20, 50.0))
        early = self.store.summaries(0, today="2026-01-06")[0]
        self.assertEqual((early.today, early.previous, early.change), (20, 10, 0.0))
        missing = self.store.summaries(0, today="2026-01-08")[0]
        self.assertIsNone(missing.today)
        self.assertEqual(missing.previous, 30)
        self.assertIsNone(missing.change)
        for day, price in (("05", 30), ("06", 60), ("07", 90)):
            self.assertTrue(self.store.add_manual(14, f"2026-01-{day}", 1, price))
        shiny = self.store.summaries(1, today="2026-01-07")[0]
        self.assertEqual((shiny.today, shiny.previous, shiny.change), (90, 60, 50.0))

    def test_sale_target_takes_the_higher_bound(self) -> None:
        # Tracker upper bound is 80. First recorded price alone isn't an independent reference.
        self.store.add_market(snapshot("2026-01-05", 40))
        normal = self.store.summaries(0, today="2026-01-05")[0]
        shiny = self.store.summaries(1, today="2026-01-05")[0]
        # The band is the estimate (20-80) until an observed range exists.
        self.assertAlmostEqual(normal.sale_score(normal.today), 100 / 3, places=5)
        self.assertAlmostEqual(shiny.sale_score(shiny.today), 100 / 3, places=5)
        earlier_shiny = self.store.summaries(1, today="2026-01-06")[0]
        self.assertIsNone(earlier_shiny.sale_score(earlier_shiny.today))
        # An offer at the lower estimate edge scores 0 %, not a share of the target.
        self.assertEqual(earlier_shiny.sale_score(60), 0)
        self.assertAlmostEqual(earlier_shiny.sale_score(150), 50, places=5)

        self.store.add_market(snapshot("2026-01-06", 60))
        normal = self.store.summaries(0, today="2026-01-06")[0]
        self.assertEqual(normal.sale_target, 80)
        self.assertEqual(normal.sale_floor_for(), 20)
        self.assertAlmostEqual(normal.sale_score(63), 100 * 43 / 60, places=5)
        self.assertAlmostEqual(normal.sale_score(75), 100 * 55 / 60, places=5)
        self.store.add_market(snapshot("2026-01-07", 100))
        normal = self.store.summaries(0, today="2026-01-07")[0]
        self.assertEqual(normal.sale_target, 100)
        self.assertEqual(normal.sale_floor_for(), 20)
        self.assertAlmostEqual(normal.sale_score(99), 100 * 79 / 80, places=5)
        # A point band has no width: only an offer at or above it is perfect.
        point = Fish(1, "Ryba", "Fish", (20, 20), None, 20, 1, "2026-01-04")
        self.assertEqual(point.sale_score(19), 0)
        self.assertEqual(point.sale_score(20), 100)

    def test_sale_score_can_use_the_custom_estimate(self) -> None:
        fish = Fish(1, "Ryba", "Fish", (8, 20), (10, 20), 15, 4, "2026-01-04",
                    today=20, previous=10, change=33.3)
        self.assertEqual(fish.sale_score(20), 100)
        # floor = min(observed 10, estimate 8) = 8, target = max(20, 25) = 25.
        self.assertAlmostEqual(fish.sale_score(20, (8, 25)), 100 * 12 / 17, places=5)

    def test_market_day_keeps_saturday_on_sunday(self) -> None:
        self.assertEqual(market_day(datetime(2026, 11, 27, 12, tzinfo=UTC)), date(2026, 11, 27))
        self.assertEqual(market_day(datetime(2026, 11, 29, 12, tzinfo=UTC)), date(2026, 11, 28))

    def test_stats_start_limits_observed_and_typical(self) -> None:
        for day, price in (("2026-01-01", 10), ("2026-01-02", 20), ("2026-01-03", 30)):
            self.assertTrue(self.store.add_manual(14, day, 0, price))
        full = self.store.summaries(0, today="2026-01-03")
        self.assertEqual((full[0].observed, full[0].typical, full[0].days), ((10, 30), 20, 3))
        filtered = self.store.summaries(0, today="2026-01-03", stats_start="2026-01-02")
        self.assertEqual((filtered[0].observed, filtered[0].typical, filtered[0].days),
                         ((20, 30), 25, 3))
        one_day = self.store.summaries(0, today="2026-01-03", stats_start="2026-01-03")
        self.assertEqual((one_day[0].observed, one_day[0].typical), (None, 30))

    def test_exception_effective_from_uses_later_of_global_and_exception_date(self) -> None:
        for day, price in (("2026-12-10", 10), ("2026-12-15", 20), ("2026-12-21", 30)):
            self.assertTrue(self.store.add_manual(14, day, 0, price))
        self.store.set_stats_start("2026-12-15")
        # Earlier exception date keeps the later global stats_start while the exception stays active.
        self.store.set_estimate_exception(14, {"location_factor": 2.0, "effective_from": "2026-12-10"})
        starts = self.store.exception_stats_starts()
        self.assertEqual(starts[14], "2026-12-10")
        rows = {
            row.id: row for row in self.store.summaries(
                0, today="2026-12-21", stats_start=self.store.stats_start(),
                fish_stats_starts=starts,
            )
        }
        self.assertEqual((rows[14].observed, rows[14].typical), ((20, 30), 25))
        # Later exception date takes precedence over an earlier or unbounded global stats_start.
        self.store.set_stats_start("2026-12-15")
        self.store.set_estimate_exception(14, {"location_factor": 2.0, "effective_from": "2026-12-21"})
        starts = self.store.exception_stats_starts()
        rows = {
            row.id: row for row in self.store.summaries(
                0, today="2026-12-21", stats_start=self.store.stats_start(),
                fish_stats_starts=starts,
            )
        }
        self.assertEqual((rows[14].observed, rows[14].typical), (None, 30))
        # Unbounded global stats_start still respects the exception's effective_from.
        self.store.set_stats_start("")
        rows = {
            row.id: row for row in self.store.summaries(
                0, today="2026-12-21", stats_start=self.store.stats_start(),
                fish_stats_starts=starts,
            )
        }
        self.assertEqual((rows[14].observed, rows[14].typical), (None, 30))
        # Materialized HUD metrics follow the exact same rule and keep the exception active.
        self.store.set_stats_start("2026-12-15")
        self.store.set_estimate_exception(14, {"location_factor": 2.0, "effective_from": "2026-12-10"})
        self.store.refresh_hud_metrics("2026-12-21")
        metric = self.store.hud_metrics(0)[14]
        self.assertEqual((metric.observed_low, metric.observed_high, metric.typical_price),
                         (20, 30, 25.0))
        # Custom estimate still uses the exception's location_factor=2.0.
        self.assertEqual((metric.custom_low, metric.custom_high), (173, 281))
        # Clearing a built-in effective_from with None persists through exports.
        self.store.delete_estimate_exception(14)
        self.store.apply_server_pricing(ServerPricingPayload(
            exceptions={14: {"location_factor": 2.0, "effective_from": "2026-12-19"}},
            etag='"test-exc-from"',
        ))
        self.assertEqual(self.store.exception_stats_starts()[14], "2026-12-19")
        self.store.set_estimate_exception(14, {"effective_from": None})
        self.assertNotIn(14, self.store.exception_stats_starts())
        exported = self.folder / "exceptions-effective-from.json"
        self.store.export_exceptions(exported)
        self.store.delete_estimate_exception(14)
        self.assertEqual(self.store.exception_stats_starts()[14], "2026-12-19")
        imported = self.store.import_exceptions(exported, overwrite_conflicts=True)
        self.assertEqual(imported.added, 1)
        self.assertNotIn(14, self.store.exception_stats_starts())

    def test_stats_settings_persist_and_survive_restore(self) -> None:
        self.assertFalse(self.store.show_default_estimate())
        # Unset falls back to the bundled default day; an explicit clear stores
        # the whole history and survives a backup round-trip.
        self.assertEqual(self.store.stats_start(), "2026-12-14")
        self.assertIsNone(self.store.set_stats_start(""))
        self.assertIsNone(self.store.stats_start())
        backup = self.folder / "stats-whole.json"
        self.store.export(backup)
        self.store.set_stats_start("2026-01-02")
        self.store.restore(backup)
        self.assertIsNone(self.store.stats_start())

        self.store.set_show_default_estimate(True)
        self.store.set_stats_start("2026-01-02")
        self.assertTrue(self.store.show_default_estimate())
        self.assertEqual(self.store.stats_start(), "2026-01-02")
        backup = self.folder / "stats.json"
        self.store.export(backup)
        self.store.set_show_default_estimate(False)
        self.store.set_stats_start("")
        self.store.restore(backup)
        self.assertTrue(self.store.show_default_estimate())
        self.assertEqual(self.store.stats_start(), "2026-01-02")
        with self.assertRaises(StoreError):
            self.store.set_stats_start("not-a-day")

    def test_invalid_imports_leave_original_data(self) -> None:
        self.store.add_market(snapshot("2026-01-05"))
        with self.assertRaises(StoreError):
            self.store.add_market(MarketSnapshot("2026-01-06", "2026-01-06T12:00:00+00:00", {}))
        with self.assertRaises(StoreError):
            self.store.set_estimates(Estimates("2026-01-06T12:00:00+00:00", {}))
        self.assertEqual(self.store.last_wiki_day(), "2026-01-05")
        self.assertEqual(self.store.summaries(0)[0].estimate, (20, 80))

    def test_custom_estimate_config_persists_and_resets(self) -> None:
        default = self.store.custom_estimate_config()
        self.assertEqual(default["global"], 0.9)
        self.assertEqual(default["shiny_factor"], 3.0)
        self.assertEqual(default["bait_factors"]["monster"], 2.0)
        changed = {
            "global": 1.0,
            "base": [5, 15, 40, 120, 400],
            "level_step": 40,
            "range_low": 0.6,
            "range_high": 1.5,
            "shiny_factor": 2.5,
            "bait_factors": {"monster": 1.5, "fish": 1.2},
            "location_factors": dict(default["location_factors"]),
        }
        self.store.set_custom_estimate(changed)
        self.assertEqual(self.store.custom_estimate_config()["global"], 1.0)
        self.assertEqual(self.store.custom_estimate_config()["shiny_factor"], 2.5)
        self.assertEqual(self.store.custom_estimate_config()["bait_factors"],
                         {"monster": 1.5, "fish": 1.2})
        backup = self.folder / "custom.json"
        self.store.export(backup)
        self.store.reset_custom_estimate()
        self.assertEqual(self.store.custom_estimate_config()["global"], 0.9)
        self.assertEqual(self.store.custom_estimate_config()["shiny_factor"], 3.0)
        self.assertEqual(self.store.custom_estimate_config()["bait_factors"], {"monster": 2.0})
        self.store.restore(backup)
        self.assertEqual(self.store.custom_estimate_config()["global"], 1.0)
        self.assertEqual(self.store.custom_estimate_config()["bait_factors"],
                         {"monster": 1.5, "fish": 1.2})

    def test_estimate_exceptions_persist_in_backup_and_can_be_removed(self) -> None:
        self.store.set_estimate_exception(14, {"location_factor": 2.0, "description": "test"})
        self.assertEqual(self.store.estimate_exceptions()[14]["location_factor"], 2.0)
        backup = self.folder / "exceptions.json"
        self.store.export(backup)
        self.store.delete_estimate_exception(14)
        self.assertEqual(self.store.estimate_exceptions(), {})
        self.store.restore(backup)
        self.assertEqual(self.store.estimate_exceptions()[14]["description"], "test")
        self.store.delete_estimate_exception(14)
        self.assertEqual(self.store.estimate_exceptions(), {})

    def test_exception_export_import_roundtrip_and_unknown_fish(self) -> None:
        self.store.set_estimate_exception(14, {"location_factor": 2.0, "description": "test"})
        path = self.folder / "exception-export.json"
        self.store.export_exceptions(path)
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(data["format"], 2)
        self.assertEqual(data["kind"], "fishao-market-exceptions")
        self.assertEqual(data["exceptions"]["14"]["location_factor"], 2.0)
        self.assertEqual(read_exception_export(path)[14]["description"], "test")
        self.store.delete_estimate_exception(14)
        report = self.store.import_exceptions(path)
        self.assertTrue(report.applied)
        self.assertEqual((report.added, report.replaced, report.kept, report.unknown),
                         (1, 0, 0, 0))
        self.assertEqual(self.store.estimate_exceptions()[14]["description"], "test")
        report = self.store.import_exceptions(path)
        self.assertTrue(report.applied)
        self.assertEqual((report.added, report.replaced, report.kept), (0, 0, 1))

        data["exceptions"]["999"] = {"location_factor": 2.0}
        atomic_json(path, data)
        self.store.delete_estimate_exception(14)
        report = self.store.import_exceptions(path)
        self.assertTrue(report.applied)
        self.assertEqual(report.unknown, 1)
        self.assertIn(14, self.store.estimate_exceptions())
        self.assertNotIn(999, self.store.estimate_exceptions())

    def test_exception_import_requires_a_conflict_decision(self) -> None:
        self.store.set_estimate_exception(14, {"location_factor": 1.5})
        path = self.folder / "exception-conflict.json"
        self.store.export_exceptions(path)
        self.store.set_estimate_exception(14, {"location_factor": 2.5})

        report = self.store.import_exceptions(path)
        self.assertFalse(report.applied)
        self.assertEqual(report.conflicts, (14,))
        self.assertEqual(self.store.estimate_exceptions()[14]["location_factor"], 2.5)

        report = self.store.import_exceptions(path, overwrite_conflicts=False)
        self.assertTrue(report.applied)
        self.assertEqual((report.added, report.replaced, report.kept), (0, 0, 1))
        self.assertEqual(self.store.estimate_exceptions()[14]["location_factor"], 2.5)

        report = self.store.import_exceptions(path, overwrite_conflicts=True)
        self.assertTrue(report.applied)
        self.assertEqual((report.added, report.replaced, report.kept), (0, 1, 0))
        self.assertEqual(self.store.estimate_exceptions()[14]["location_factor"], 1.5)

    def test_invalid_exception_export_leaves_existing_exceptions(self) -> None:
        self.store.set_estimate_exception(14, {"location_factor": 1.5})
        path = self.folder / "bad-exceptions.json"
        atomic_json(path, {"format": 2, "kind": "other", "exceptions": {}})
        with self.assertRaises(StoreError):
            self.store.import_exceptions(path)
        self.assertEqual(self.store.estimate_exceptions()[14]["location_factor"], 1.5)

        atomic_json(path, {
            "format": 2,
            "kind": "fishao-market-exceptions",
            "exceptions": {"14": {"location_factor": 0}},
        })
        with self.assertRaises(StoreError):
            self.store.import_exceptions(path)
        self.assertEqual(self.store.estimate_exceptions()[14]["location_factor"], 1.5)

    def test_exception_export_contains_only_user_overrides(self) -> None:
        path = self.folder / "all-exceptions.json"
        with closing(Store(self.folder / "full.sqlite3")) as store:
            store.export_exceptions(path)
            self.assertEqual(read_exception_export(path), {})
            store.set_estimate_exception(184, {"location_factor": 2.5})
            store.export_exceptions(path)
            self.assertEqual(read_exception_export(path)[184]["location_factor"], 2.5)

    def test_new_catalog_fish_keep_old_wiki_days_valid(self) -> None:
        self.store.add_market(snapshot("2026-01-05"))
        new_snapshot = MarketSnapshot(
            "2026-01-06", "2026-01-06T12:00:00+00:00",
            {14: (12, 36), 999: (216, 540)},
        )
        self.assertEqual(self.store.add_catalog_fish(
            [(999, "Nová ryba", "New fish")], {999: (5, 0)}, "2026-01-06", new_snapshot,
        ), 1)
        self.assertEqual(self.store.fish_meta()[999], (5, 0))
        self.assertEqual(self.store.observation(999, "2026-01-06", 0), (216, "wiki"))
        backup = self.folder / "synced.json"
        self.store.export(backup)
        restored = Store(self.folder / "restored.sqlite3", self.folder / "seed.json")
        try:
            restored.restore(backup)
            self.assertIn(999, restored.ids())
            self.assertEqual(restored.fish_meta()[999], (5, 0))
            self.assertEqual(restored.observation(999, "2026-01-06", 1), (540, "wiki"))
        finally:
            restored.close()

    def test_new_fish_rarity_factor_is_kept_and_refreshed(self) -> None:
        self.store.add_catalog_fish(
            [(999, "Nová ryba", "New fish")], {999: (4, 0)}, "2026-01-06",
            factors={999: 0.01}, baits={999: ("fish", "lures")},
        )
        self.assertEqual(self.store.fish_factors()[999], 0.01)
        self.assertEqual(self.store.fish_baits()[999], ("fish", "lures"))
        self.store.set_fish_factors({999: 0.2})
        self.assertEqual(self.store.fish_factors()[999], 0.2)
        self.store.add_tracker_history(TrackerHistory("2026-12-01T12:00:00+00:00", {
            (999, "2026-11-30"): 10, (999, "2026-12-01"): 10,
        }))
        self.assertEqual(self.store.observation(999, "2026-11-30", 0), (50, "tracker"))
        self.assertEqual(self.store.observation(999, "2026-12-01", 0), (10, "tracker"))
        backup = self.folder / "factor.json"
        self.store.export(backup)
        restored = Store(self.folder / "factor-restored.sqlite3", self.folder / "seed.json")
        try:
            restored.restore(backup)
            self.assertEqual(restored.fish_factors()[999], 0.2)
            self.assertEqual(restored.observation(999, "2026-11-30", 0), (50, "tracker"))
        finally:
            restored.close()
        self.store.set_fish_factors({999: 1.0})
        self.assertNotIn(999, self.store.fish_factors())
        with self.assertRaises(StoreError):
            self.store.add_catalog_fish(
                [(998, "Další", "Another")], {998: (4, 0)}, "2026-01-06", factors={999: 0.1},
            )

    def test_snapshot_covering_a_future_added_fish_moves_its_start_day(self) -> None:
        self.store.add_market(snapshot("2026-01-05"))
        self.store.add_catalog_fish([(999, "Nová ryba", "New fish")], {999: (5, 0)}, "2026-01-06")
        self.store.add_market(MarketSnapshot(
            "2026-01-05", "2026-01-05T13:00:00+00:00",
            {14: (40, 120), 999: (216, 540)},
        ))
        backup = self.folder / "advanced.json"
        self.store.export(backup)
        restored = Store(self.folder / "advanced.sqlite3", self.folder / "seed.json")
        try:
            restored.restore(backup)
            self.assertEqual(restored.observation(999, "2026-01-05", 0), (216, "wiki"))
        finally:
            restored.close()

    def test_tracker_estimates_allow_new_fish_without_tracker_data(self) -> None:
        self.store.add_market(snapshot("2026-01-05"))
        self.store.add_catalog_fish([(999, "Nová", "New")], {999: (5, 0)}, "2026-01-06")
        self.store.set_estimates(Estimates("2026-01-06T12:00:00+00:00", {14: (25, 100)}))
        rows = {row.id: row for row in self.store.summaries(0)}
        self.assertEqual(rows[14].estimate, (25, 100))
        self.assertIsNone(rows[999].estimate)

    def test_export_restore_and_incomplete_backup(self) -> None:
        self.store.add_market(snapshot("2026-01-05"))
        self.store.set_language("en")
        backup = self.folder / "backup.json"
        self.store.export(backup)
        original = read_backup(backup)
        self.store.add_manual(14, "2026-01-06", 0, 20)
        self.store.set_language("cs")
        self.store.restore(backup)
        self.assertEqual(self.store.summaries(0)[0].days, 1)
        self.assertEqual(self.store.setting("language"), "en")
        original["observations"].pop()
        atomic_json(backup, original)
        with self.assertRaises(StoreError):
            self.store.restore(backup)
        self.assertEqual(self.store.observation(14, "2026-01-05", 1), (120, "wiki"))

    def test_export_range_keeps_only_prices_inside_the_days(self) -> None:
        self.store.add_market(snapshot("2026-01-05"))
        self.store.add_manual(14, "2026-01-06", 0, 30)
        self.store.add_market(snapshot("2026-01-07"))
        self.store.set_language("en")
        path = self.folder / "ranged.json"
        self.store.export(path, "2026-01-06", "2026-01-07")
        data = read_backup(path)
        self.assertEqual(data["range"], {"from": "2026-01-06", "to": "2026-01-07"})
        self.assertEqual({row[1] for row in data["observations"]}, {"2026-01-06", "2026-01-07"})
        self.assertEqual([row[0] for row in data["wiki_days"]], ["2026-01-07"])
        # The catalog, estimates and settings are always exported whole.
        self.assertEqual(data["settings"]["language"], "en")
        self.assertEqual(len(data["catalog"]), 1)

    def test_export_range_can_be_open_ended_and_validates_bounds(self) -> None:
        self.store.add_market(snapshot("2026-01-05"))
        self.store.add_market(snapshot("2026-01-07"))
        from_only = self.folder / "from.json"
        self.store.export(from_only, day_from="2026-01-06")
        data = read_backup(from_only)
        self.assertEqual(data["range"], {"from": "2026-01-06", "to": None})
        self.assertEqual({row[1] for row in data["observations"]}, {"2026-01-07"})
        to_only = self.folder / "to.json"
        self.store.export(to_only, day_to="2026-01-06")
        self.assertEqual({row[1] for row in read_backup(to_only)["observations"]}, {"2026-01-05"})
        # Empty bounds mean the full history, so no range marker is written.
        everything = self.folder / "all.json"
        self.store.export(everything, "", "")
        self.assertNotIn("range", read_backup(everything))
        with self.assertRaises(StoreError):
            self.store.export(self.folder / "bad.json", "2026-01-07", "2026-01-05")

    def test_backup_range_is_validated_before_restore(self) -> None:
        self.store.add_market(snapshot("2026-01-05"))
        path = self.folder / "ranged.json"
        self.store.export(path, "2026-01-05", "2026-01-05")
        original = read_backup(path)
        original["range"] = {"from": "2026-01-06", "to": "2026-01-07"}
        atomic_json(path, original)
        with self.assertRaises(StoreError):
            self.store.restore(path)
        self.assertEqual(self.store.observation(14, "2026-01-05", 0), (40, "wiki"))
        original["range"] = {"from": "2026-01-05", "to": "2026-01-04"}
        atomic_json(path, original)
        with self.assertRaises(StoreError):
            self.store.restore(path)
        self.assertEqual(self.store.observation(14, "2026-01-05", 0), (40, "wiki"))

    def test_merge_restore_keeps_prices_outside_the_backup(self) -> None:
        self.store.set_language("cs")
        self.store.add_market(snapshot("2026-01-05"))
        path = self.folder / "slice.json"
        self.store.export(path, "2026-01-05", "2026-01-05")
        # Local work after the export: a newer day, an updated in-range price
        # and a setting the merge must not overwrite.
        self.store.add_market(snapshot("2026-01-07"))
        self.store.add_market(snapshot("2026-01-05", 75))
        self.store.set_language("en")
        self.store.restore(path, merge=True)
        self.assertEqual(self.store.observation(14, "2026-01-05", 0), (40, "wiki"))
        self.assertEqual(self.store.observation(14, "2026-01-07", 0), (40, "wiki"))
        self.assertEqual(self.store.setting("language"), "en")
        # A plain restore still replaces everything with the backup.
        self.store.restore(path)
        self.assertIsNone(self.store.observation(14, "2026-01-07", 0))
        self.assertEqual(self.store.setting("language"), "cs")

    def test_tracker_days_are_weighted_the_same_as_local_days(self) -> None:
        self.store.add_market(snapshot("2026-01-05", 10))
        self.store.add_manual(14, "2026-01-06", 0, 30)
        history = TrackerHistory("2026-01-09T12:00:00+00:00", {
            (14, "2026-01-05"): 13, (14, "2026-01-06"): 30, (14, "2026-01-07"): 23,
        })
        report = self.store.add_tracker_history(history)
        self.assertEqual((report.added, report.conflicts), (1, 1))
        self.assertEqual(self.store.add_tracker_history(history).added, 0)
        self.assertEqual(self.store.observation(14, "2026-01-05", 0), (10, "wiki"))
        self.assertEqual(self.store.observation(14, "2026-01-06", 0), (30, "manual"))
        self.assertEqual(self.store.observation(14, "2026-01-07", 0), (23, "tracker"))
        row = self.store.summaries(0)[0]
        self.assertEqual((row.observed, row.typical, row.days), ((10, 30), 23, 3))
        shiny = self.store.summaries(1)[0]
        self.assertEqual((shiny.observed, shiny.typical, shiny.days), ((30, 90), 69, 3))
        backup = self.folder / "sources.json"
        self.store.export(backup)
        self.store.add_manual(14, "2026-01-08", 0, 45)
        self.assertEqual(self.store.observation(14, "2026-01-08", 0), (45, "manual"))
        self.store.restore(backup)
        self.assertIsNone(self.store.observation(14, "2026-01-08", 0))
        self.assertEqual(self.store.observation(14, "2026-01-07", 0), (23, "tracker"))
        self.store.add_market(snapshot("2026-01-07", 22))
        self.assertEqual(self.store.observation(14, "2026-01-07", 0), (22, "wiki"))

    def test_finished_months_persist_with_history_and_in_backup(self) -> None:
        archive = TrackerHistory("2026-12-03T12:00:00+00:00", {(14, "2026-11-10"): 20},
                                 archived_months=("2026-11",))
        self.store.add_tracker_history(archive)
        self.assertEqual(self.store.tracker_archived_months(), {"2026-11"})
        self.assertEqual(self.store.fish_history(14, 0).observations[0].day, "2026-11-10")
        path = self.folder / "tracker-backup.json"
        self.store.export(path)
        self.store.restore(path)
        self.assertEqual(self.store.tracker_archived_months(), {"2026-11"})

    def test_wiki_asset_cache_is_versioned_and_pruned(self) -> None:
        first = "https://www.fishao.net/_app/immutable/chunks/one.js"
        second = "https://www.fishao.net/_app/immutable/chunks/two.js"
        self.assertIsNone(self.store.source_asset(first))
        self.store.save_source_asset(first, "first body")
        self.store.save_source_asset(second, "second body")
        self.assertEqual(self.store.source_asset(first), "first body")
        self.store.keep_source_assets({first})
        self.assertEqual(self.store.source_asset(first), "first body")
        self.assertIsNone(self.store.source_asset(second))
        with self.assertRaises(StoreError):
            self.store.save_source_asset("http://example.com/a.js", "body")
        with self.assertRaises(StoreError):
            self.store.save_source_asset(first, "")

    def test_server_sync_url_and_payload_parser(self) -> None:
        self.assertEqual(resolve_sync_url("https://fishao.kvalitak.me/"), "https://fishao.kvalitak.me")
        self.assertEqual(resolve_sync_url("https://example.com/api/"), "https://example.com/api")
        self.assertEqual(resolve_sync_url("off"), "")
        self.assertEqual(resolve_sync_url(""), "")
        self.assertEqual(resolve_sync_url("ftp://bad.example"), "")

        raw = json.dumps({
            "format": 1,
            "mode": "delta",
            "revision": 3,
            "generated_at": "2026-12-16T12:00:00+00:00",
            "estimates_at": "2026-12-16T12:00:00+00:00",
            "catalog": [[14, "Piraňa", "Piranha", 4, 0, 1.0, ["fish"], None]],
            "estimates": [[14, 10, 25]],
            "wiki_days": [["2026-12-16", "2026-12-16T12:00:00+00:00"]],
            "observations": [
                [14, "2026-12-16", 0, 18, "wiki", "2026-12-16T12:00:00+00:00"],
                [14, "2026-12-16", 1, 54, "wiki", "2026-12-16T12:00:00+00:00"],
            ],
        })
        parsed = parse_server_sync(raw)
        self.assertEqual(parsed.revision, 3)
        self.assertEqual(parsed.mode, "delta")
        self.assertEqual(len(parsed.catalog), 1)
        self.assertEqual(len(parsed.observations), 2)

        with self.assertRaises(SourceError):
            parse_server_sync('{"format": 99}')
        with self.assertRaises(SourceError):
            parse_server_sync(json.dumps({
                "format": 1, "mode": "full", "revision": 1,
                "generated_at": "", "estimates_at": "",
                "catalog": [], "estimates": [], "wiki_days": [],
                "observations": [[14, "2026-12-16", 0, 18, "manual", "2026-12-16T12:00:00+00:00"]],
            }))

    def test_fetch_server_sync_gzip_and_304(self) -> None:
        payload_bytes = gzip.compress(json.dumps({
            "format": 1,
            "mode": "full",
            "revision": 5,
            "generated_at": "2026-12-16T12:00:00+00:00",
            "estimates_at": "",
            "catalog": [],
            "estimates": [],
            "wiki_days": [],
            "observations": [],
        }).encode("utf-8"))

        class SyncHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                if self.headers.get("If-None-Match") == '"rev-5"' or "since=5" in self.path:
                    self.send_response(304)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Encoding", "gzip")
                self.send_header("ETag", '"rev-5"')
                self.send_header("Content-Length", str(len(payload_bytes)))
                self.end_headers()
                self.wfile.write(payload_bytes)

        server = ThreadingHTTPServer(("127.0.0.1", 0), SyncHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{port}"
            first = fetch_server_sync(url, 0)
            self.assertIsNotNone(first)
            assert first is not None
            self.assertEqual(first.revision, 5)
            second = fetch_server_sync(url, 5)
            self.assertIsNone(second)
        finally:
            server.shutdown()
            server.server_close()

    def test_apply_server_sync_merges_safely_preserves_settings_and_validates_backup(self) -> None:
        self.store.set_language("en")
        self.store.set_theme("dark_wood")
        self.store.add_manual(14, "2026-01-06", 0, 33)
        self.store.add_manual(14, "2026-01-07", 0, 29)

        payload = ServerSyncPayload(
            revision=7,
            mode="full",
            generated_at="2026-01-07T12:00:00+00:00",
            estimates_at="2026-01-07T12:00:00+00:00",
            catalog=(
                ServerCatalogRow(14, "Piraňa", "Piranha", 4, 0, 1.0, ("fish",), None),
                ServerCatalogRow(999, "Nová ryba", "New Fish", 5, 10, 0.5, ("monster",), "2026-01-07"),
            ),
            estimates=((14, 12, 28), (999, 200, 500)),
            wiki_days=(("2026-01-07", "2026-01-07T12:00:00+00:00"),),
            observations=(
                # Tracker must NOT overwrite user's manual price on 2026-01-06.
                (14, "2026-01-06", 0, 19, "tracker", "2026-01-07T12:00:00+00:00"),
                # Wiki DOES supersede manual price on 2026-01-07.
                (14, "2026-01-07", 0, 22, "wiki", "2026-01-07T12:00:00+00:00"),
                (14, "2026-01-07", 1, 66, "wiki", "2026-01-07T12:00:00+00:00"),
                (999, "2026-01-07", 0, 310, "wiki", "2026-01-07T12:00:00+00:00"),
                (999, "2026-01-07", 1, 930, "wiki", "2026-01-07T12:00:00+00:00"),
            ),
        )
        report = self.store.apply_server_sync(payload)
        self.assertEqual(report.revision, 7)
        self.assertEqual(report.added_fish, 1)
        self.assertEqual(report.added_prices, 3)
        self.assertEqual(report.updated_prices, 1)
        self.assertTrue(report.estimates_updated)
        self.assertEqual(self.store.server_sync_revision(), 7)
        # User preferences preserved.
        self.assertEqual(self.store.setting("language"), "en")
        self.assertEqual(self.store.setting("theme"), "dark_wood")
        # Precedence preserved: manual survives tracker, wiki wins over manual.
        self.assertEqual(self.store.observation(14, "2026-01-06", 0), (33, "manual"))
        self.assertEqual(self.store.observation(14, "2026-01-07", 0), (22, "wiki"))
        self.assertEqual(self.store.observation(999, "2026-01-07", 0), (310, "wiki"))
        # Exported backup passes full validation.
        backup_path = self.folder / "after-sync.json"
        self.store.export(backup_path)
        read_backup(backup_path)

        # Invalid payload must leave database completely untouched.
        bad = ServerSyncPayload(
            revision=8,
            mode="delta",
            generated_at="2026-01-08T12:00:00+00:00",
            estimates_at="",
            catalog=(),
            estimates=(),
            wiki_days=(),
            observations=((14, "2026-01-04", 0, 10, "wiki", "2026-01-04T12:00:00+00:00"),),  # Sunday!
        )
        with self.assertRaises(StoreError):
            self.store.apply_server_sync(bad)
        self.assertEqual(self.store.server_sync_revision(), 7)

        # Stale payload (lower revision than local) must be ignored without changing DB.
        stale = ServerSyncPayload(
            revision=5,
            mode="delta",
            generated_at="2026-01-05T12:00:00+00:00",
            estimates_at="",
            catalog=(),
            estimates=(),
            wiki_days=(),
            observations=((14, "2026-01-07", 0, 999, "wiki", "2026-01-07T12:00:00+00:00"),),
        )
        stale_report = self.store.apply_server_sync(stale)
        self.assertEqual(stale_report.revision, 7)
        self.assertEqual(stale_report.added_prices, 0)
        self.assertEqual(stale_report.updated_prices, 0)
        self.assertEqual(self.store.server_sync_revision(), 7)
        self.assertEqual(self.store.observation(14, "2026-01-07", 0), (22, "wiki"))

        # server_sync_auto defaults to True, persists cleanly, and is validated in backups.
        self.assertTrue(self.store.server_sync_auto())
        self.assertFalse(self.store.set_server_sync_auto(False))
        self.assertFalse(self.store.server_sync_auto())
        self.store.export(backup_path)
        exported = read_backup(backup_path)
        self.assertEqual(exported["settings"]["server_sync_auto"], "0")
        exported["settings"]["server_sync_auto"] = "2"
        with self.assertRaises(StoreError):
            validate_backup(exported)

    def test_fetch_and_apply_server_pricing_override_layer(self) -> None:
        def price_section(global_value: float, stats_from: str | None) -> dict[str, object]:
            return {
                "format": 1,
                "kind": "fishao-market-price-defaults",
                "global": global_value,
                "base": [6, 16, 42, 125, 410],
                "level_step": 40,
                "range_low": 0.75,
                "range_high": 1.35,
                "shiny_factor": 3.0,
                "stats_from": stats_from,
            }

        def combined(
            global_value: float = 0.85,
            stats_from: str | None = "2026-12-20",
            bait: dict[str, float] | None = None,
            location_factor: float = 3.0,
        ) -> dict[str, object]:
            return {
                "format": 1,
                "kind": "fishao-market-pricing",
                "price_defaults": price_section(global_value, stats_from),
                "bait_multipliers": {
                    "format": 1,
                    "kind": "fishao-market-bait-multipliers",
                    "factors": bait or {"monster": 2.4, "shark": 1.5},
                },
                "location_multipliers": {
                    "format": 1,
                    "kind": "fishao-market-location-multipliers",
                    "locations": [
                        {"id": 1, "name": "Laketown", "factor": 1.0},
                        {"id": 9, "name": "Thombani Town", "factor": 3.1},
                    ],
                },
                "exceptions": {
                    "format": 2,
                    "kind": "fishao-market-exceptions",
                    "exceptions": {
                        "14": {"location_factor": location_factor, "description": "Server rule"},
                    },
                },
            }

        payload_json = json.dumps(combined())
        requests: list[tuple[str, str]] = []
        etag = '"pricing-1"'

        class PricingHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                requests.append((self.path, self.headers.get("If-None-Match", "")))
                if self.path != "/api/v1/pricing":
                    self.send_response(404)
                    self.end_headers()
                    return
                if self.headers.get("If-None-Match") == etag:
                    self.send_response(304)
                    self.end_headers()
                    return
                body = gzip.compress(payload_json.encode("utf-8"))
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Encoding", "gzip")
                self.send_header("ETag", etag)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        # Parser rejects invalid, unknown or empty pricing payloads.
        with self.assertRaises(SourceError):
            parse_server_pricing("{not json")
        with self.assertRaises(SourceError):
            parse_server_pricing(json.dumps({"format": 1, "kind": "wrong"}))
        with self.assertRaises(SourceError):
            parse_server_pricing(json.dumps({"format": 1, "kind": "fishao-market-pricing"}))
        with self.assertRaises(SourceError):
            parse_server_pricing(json.dumps({
                "format": 1,
                "kind": "fishao-market-pricing",
                "location_multipliers": {
                    "format": 1, "kind": "fishao-market-location-multipliers", "locations": [],
                },
            }))
        with self.assertRaises(SourceError):
            fetch_server_pricing("")

        server = ThreadingHTTPServer(("127.0.0.1", 0), PricingHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            url = f"http://127.0.0.1:{port}"
            fetched = fetch_server_pricing(url)
            self.assertIsNotNone(fetched)
            assert fetched is not None
            self.assertFalse(fetched.is_empty)
            self.assertEqual(fetched.etag, etag)
            self.assertEqual(fetched.price_defaults["global"], 0.85)  # type: ignore[index]
            self.assertEqual(fetched.bait_factors, {"monster": 2.4, "shark": 1.5})
            self.assertEqual(fetched.location_factors, {"1": 1.0, "9": 3.1})
            self.assertEqual(fetched.exceptions[14]["location_factor"], 3.0)  # type: ignore[index]

            # Sending the stored ETag yields 304 / None without a body.
            self.assertIsNone(fetch_server_pricing(url, etag))
            self.assertEqual(requests[-1][1], etag)

            # The auto-sync flag defaults to True and persists in backups.
            self.assertTrue(self.store.pricing_auto_sync())
            self.assertTrue(self.store.default_estimate_config()["global"] == 0.9)
            self.assertEqual(self.store.default_stats_from(), "2026-12-14")
            self.assertNotIn(14, self.store.system_exceptions())

            before_14 = self.store.hud_metrics(0)[14].custom_low
            self.assertTrue(self.store.apply_server_pricing(fetched))
            defaults = self.store.default_estimate_config()
            self.assertEqual(defaults["global"], 0.85)
            self.assertEqual(defaults["base"], [6.0, 16.0, 42.0, 125.0, 410.0])
            self.assertEqual(defaults["bait_factors"], {"monster": 2.4, "shark": 1.5})
            self.assertEqual(defaults["location_factors"]["9"], 3.1)
            self.assertEqual(self.store.default_stats_from(), "2026-12-20")
            self.assertEqual(self.store.stats_start(), "2026-12-20")
            self.assertEqual(self.store.system_exceptions()[14]["location_factor"], 3.0)
            self.assertEqual(self.store.custom_estimate_config(), defaults)
            self.assertEqual(self.store.setting("custom_estimate"), "")
            self.assertNotEqual(self.store.hud_metrics(0)[14].custom_low, before_14)
            self.assertEqual(self.store.server_pricing_etag(), etag)

            # Applying the identical payload is a no-op.
            self.assertFalse(self.store.apply_server_pricing(fetched))

            # A user's own calculation is never overwritten by newer server defaults.
            manual = self.store.default_estimate_config()
            manual["global"] = 1.25
            manual["bait_factors"] = {"monster": 4.0}
            self.store.set_custom_estimate(manual)
            second = parse_server_pricing(json.dumps(combined(
                global_value=0.80, stats_from="2026-12-21",
                bait={"monster": 2.2}, location_factor=3.2,
            )))
            self.assertTrue(self.store.apply_server_pricing(second))
            user_config = self.store.custom_estimate_config()
            self.assertEqual(user_config["global"], 1.25)
            self.assertEqual(user_config["bait_factors"], {"monster": 4.0})
            self.assertEqual(self.store.default_estimate_config()["global"], 0.80)
            self.assertEqual(self.store.default_estimate_config()["bait_factors"], {"monster": 2.2})
            self.assertEqual(self.store.default_stats_from(), "2026-12-21")
            self.assertEqual(self.store.system_exceptions()[14]["location_factor"], 3.2)
            reset = self.store.reset_custom_estimate()
            self.assertEqual(reset["global"], 0.80)
            self.assertEqual(reset["bait_factors"], {"monster": 2.2})
            self.assertEqual(self.store.setting("custom_estimate"), "")

            # Partial payloads only replace the sections present.
            partial = parse_server_pricing(json.dumps({
                "format": 1,
                "kind": "fishao-market-pricing",
                "price_defaults": price_section(0.81, "2026-12-22"),
            }))
            self.assertTrue(self.store.apply_server_pricing(partial))
            self.assertEqual(self.store.default_estimate_config()["global"], 0.81)
            self.assertEqual(self.store.default_estimate_config()["bait_factors"], {"monster": 2.2})
            self.assertEqual(self.store.default_estimate_config()["location_factors"]["9"], 3.1)
            self.assertEqual(self.store.system_exceptions()[14]["location_factor"], 3.2)
            self.assertEqual(self.store.default_stats_from(), "2026-12-22")

            # One invalid section rejects the whole payload without touching data.
            bad = ServerPricingPayload(
                price_defaults=price_section(0.42, "2026-12-23"),  # type: ignore[arg-type]
                location_factors={"1": -1.0},
                etag='"bad"',
            )
            with self.assertRaises(StoreError):
                self.store.apply_server_pricing(bad)
            self.assertEqual(self.store.default_estimate_config()["global"], 0.81)
            self.assertEqual(self.store.default_stats_from(), "2026-12-22")
            self.assertEqual(self.store.default_estimate_config()["location_factors"]["9"], 3.1)
            self.assertNotEqual(self.store.server_pricing_etag(), '"bad"')

            # Pricing sync flag and override layers are validated in JSON backups.
            self.assertFalse(self.store.set_pricing_auto_sync(False))
            self.assertFalse(self.store.pricing_auto_sync())
            backup_path = self.folder / "pricing-flags-backup.json"
            self.store.export(backup_path)
            exported = read_backup(backup_path)
            settings = exported["settings"]
            assert isinstance(settings, dict)
            self.assertEqual(settings["pricing_auto_sync"], "0")
            for key in (
                "price_defaults_override",
                "bait_multipliers_override",
                "location_multipliers_override",
                "system_exceptions_override",
            ):
                self.assertIn(key, settings)
            for key in (
                "pricing_auto_sync",
                "price_defaults_override",
                "bait_multipliers_override",
                "location_multipliers_override",
                "system_exceptions_override",
            ):
                bad_doc = json.loads(backup_path.read_text(encoding="utf-8"))
                bad_doc["settings"][key] = "invalid" if key == "pricing_auto_sync" else "not json"
                with self.assertRaises(StoreError):
                    validate_backup(bad_doc)
            self.assertTrue(ServerPricingPayload().is_empty)
        finally:
            server.shutdown()
            server.server_close()

    def test_hud_metrics_lifecycle_and_migration(self) -> None:
        self.assertEqual(hud_score_tone(None), "neutral")
        self.assertEqual(hud_score_tone(90.0), "good")
        self.assertEqual(hud_score_tone(89.9), "mid")
        self.assertEqual(hud_score_tone(65.0), "mid")
        self.assertEqual(hud_score_tone(64.9), "low")
        # Threshold below SALE_MID_THRESHOLD (65) classifies >= threshold directly as good.
        self.assertEqual(hud_score_tone(60.0, high_threshold=60.0), "good")
        self.assertEqual(hud_score_tone(59.9, high_threshold=60.0), "low")
        self.assertEqual(hud_score_tone(64.0, high_threshold=60.0), "good")
        self.assertEqual(hud_score_tone(80.0, high_threshold=85.0), "mid")
        self.assertEqual(hud_score_tone(85.0, high_threshold=85.0), "good")

        # Initial store populates both normal and shiny materialized rows.
        normal: dict[int, FishHudMetric] = self.store.hud_metrics(0)
        shiny: dict[int, FishHudMetric] = self.store.hud_metrics(1)
        self.assertIn(14, normal)
        self.assertIn(14, shiny)
        self.assertIsNotNone(normal[14].custom_low)
        self.assertIsNotNone(normal[14].custom_high)
        self.assertGreater(shiny[14].custom_high or 0, normal[14].custom_high or 0)

        # Price update recomputes today_price, observed range, typical and sale_score.
        today = market_day().isoformat()
        self.store.set_stats_start(None)
        self.store.add_manual(14, "2026-12-01", 0, 100)
        self.store.add_manual(14, today, 0, 200)
        m = self.store.hud_metrics(0)[14]
        self.assertEqual(m.today_price, 200)
        self.assertEqual((m.observed_low, m.observed_high), (100, 200))
        self.assertEqual(m.typical_price, 150.0)
        expected_target = max(200, m.custom_high or 0)
        expected_floor = min(100, m.custom_low or 0)
        self.assertEqual(m.sale_target, float(expected_target))
        self.assertAlmostEqual(
            m.sale_score or 0.0,
            min(100.0, 100.0 * (200 - expected_floor) / (expected_target - expected_floor)),
        )

        # stats_start update recomputes observed/typical/sale_target/sale_score.
        self.store.set_stats_start(today)
        m_filtered = self.store.hud_metrics(0)[14]
        self.assertIsNone(m_filtered.observed_low)
        self.assertIsNone(m_filtered.observed_high)
        self.assertEqual(m_filtered.typical_price, 200.0)

        # Custom green threshold (60-100%) and hotkey persist and validate cleanly.
        self.assertEqual(self.store.sale_high_threshold(), 90)
        self.assertEqual(self.store.hud_hotkey(), "Ctrl+Alt+H")
        self.store.set_hud_hotkey("ctrl+shift+f9")
        self.assertEqual(self.store.hud_hotkey(), "Ctrl+Shift+F9")
        with self.assertRaises(StoreError):
            self.store.set_hud_hotkey("A")
        with self.assertRaises(StoreError):
            self.store.set_sale_high_threshold(59)
        with self.assertRaises(StoreError):
            self.store.set_sale_high_threshold(101)
        # Re-seed price score around 70% to verify rematerialization across threshold change.
        self.store.set_stats_start(None)
        m_before = self.store.hud_metrics(0)[14]
        score = m_before.sale_score or 0.0
        target_high = max(60, min(99, int(score) + 5)) if score < 95 else 95
        target_low = max(60, int(score))
        self.store.set_sale_high_threshold(target_low)
        self.assertEqual(self.store.hud_metrics(0)[14].sale_score_tone, "good")
        self.store.set_sale_high_threshold(target_high)
        if score < target_high:
            self.assertNotEqual(self.store.hud_metrics(0)[14].sale_score_tone, "good")
        backup_path = self.folder / "hud-settings-backup.json"
        self.store.export(backup_path)
        backup = read_backup(backup_path)
        self.assertEqual(backup["settings"]["hud_hotkey"], "Ctrl+Shift+F9")
        self.assertEqual(backup["settings"]["sale_high_threshold"], str(target_high))
        validate_backup(backup)
        bad_backup = json.loads(json.dumps(backup))
        bad_backup["settings"]["sale_high_threshold"] = "59"
        with self.assertRaises(StoreError):
            validate_backup(bad_backup)
        bad_hk = json.loads(json.dumps(backup))
        bad_hk["settings"]["hud_hotkey"] = "Alt+F4"
        with self.assertRaises(StoreError):
            validate_backup(bad_hk)

        # Estimate exception change recomputes custom range and sale_score.
        self.store.set_estimate_exception(14, {"base": 1000, "range_low": 1.0, "range_high": 1.0})
        m_exc = self.store.hud_metrics(0)[14]
        self.assertGreater(m_exc.custom_high or 0, m_filtered.custom_high or 0)
        self.assertLess(m_exc.sale_score or 0.0, m_filtered.sale_score or 0.0)
        self.store.delete_estimate_exception(14)

        # Custom estimate config change recomputes metrics.
        cfg = self.store.custom_estimate_config()
        cfg["global"] = 50.0
        self.store.set_custom_estimate(cfg)
        m_custom = self.store.hud_metrics(0)[14]
        self.assertGreater(m_custom.custom_high or 0, m_filtered.custom_high or 0)

        # Backup format v2 stays 100% compatible (does not include fish_hud_metrics).
        backup_path = self.folder / "hud-backup.json"
        self.store.export(backup_path)
        raw_backup = json.loads(backup_path.read_text(encoding="utf-8"))
        self.assertEqual(raw_backup["format"], 2)
        self.assertNotIn("fish_hud_metrics", raw_backup)
        validate_backup(raw_backup)

        # Restore (full replace with FK enabled) succeeds and recomputes fish_hud_metrics.
        other_path = self.folder / "other.sqlite3"
        with closing(Store(other_path)) as other:
            other.restore(backup_path, merge=False)
            restored = other.hud_metrics(0)[14]
            self.assertEqual(restored.today_price, 200)
            self.assertEqual(restored.custom_high, m_custom.custom_high)

    def test_store_spots_load_on_fresh_store(self) -> None:
        self.assertEqual(self.store.location_spots(), load_location_spots())
        self.assertEqual(self.store.fish_spots(), load_fish_spots())
        self.assertIn(1082, self.store.location_spots())

    def test_backup_validation_for_spot_extras(self) -> None:
        backup_path = self.folder / "extras.json"
        self.store.export(backup_path)
        valid_doc = read_backup(backup_path)
        valid_settings = valid_doc["settings"]
        assert isinstance(valid_settings, dict)
        valid_settings[FISH_SPOT_EXTRA_KEY] = json.dumps({"14": [1082, 1111]})
        validate_backup(valid_doc)

        invalid_spot_values: tuple[str, ...] = (
            json.dumps({"999": [1082]}),   # unknown fish ID
            json.dumps({"14": 1082}),      # non-list
            json.dumps({"14": [0]}),       # zero spot ID
            json.dumps({"14": [-5]}),      # negative spot ID
        )
        for bad_value in invalid_spot_values:
            with self.subTest(bad_spot=bad_value):
                bad_doc = json.loads(backup_path.read_text(encoding="utf-8"))
                bad_doc["settings"][FISH_SPOT_EXTRA_KEY] = bad_value
                with self.assertRaises(StoreError):
                    validate_backup(bad_doc)

    def test_refresh_hud_metrics_supports_spot_id_exception_and_override(self) -> None:
        self.store.set_estimate_exception(14, {"locations": (1082,)})
        self.assertGreater(self.store.refresh_hud_metrics(), 0)
        cfg = self.store.custom_estimate_config()
        meta = self.store.fish_meta()[14]
        factors = self.store.fish_factors()
        baits = self.store.fish_baits()
        parent_expected = estimate(
            meta[0], meta[1], cfg, factors.get(14, 1.0), baits.get(14, ()),
            exception={"location_factor": cfg["location_factors"]["8"]},
        )
        metric = self.store.hud_metrics(0)[14]
        self.assertEqual((metric.custom_low, metric.custom_high), parent_expected)

        # Direct override on the sub-location spot ID replaces parent in fish_hud_metrics.
        cfg["location_factors"]["1082"] = 5.0
        self.store.set_custom_estimate(cfg)
        self.store.refresh_hud_metrics()
        spot_expected = estimate(
            meta[0], meta[1], cfg, factors.get(14, 1.0), baits.get(14, ()),
            exception={"location_factor": 5.0},
        )
        metric_after = self.store.hud_metrics(0)[14]
        self.assertEqual((metric_after.custom_low, metric_after.custom_high), spot_expected)
        self.assertNotEqual((metric_after.custom_low, metric_after.custom_high), parent_expected)


if __name__ == "__main__":
    unittest.main()
