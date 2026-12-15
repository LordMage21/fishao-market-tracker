"""Read only public wiki and Tracker data. Never execute downloaded scripts."""

from __future__ import annotations

import csv
import gzip
import io
import json
import re
import zlib
from collections.abc import Callable, Collection
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import TypeAlias, cast
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

from .types import FishBaits, FishFactors, FishMeta, PriceRange

WIKI: str = "https://www.fishao.net"
MARKET_URL: str = f"{WIKI}/wiki/market"
CATALOG_URL: str = f"{WIKI}/wiki/fish?lang=cz"
TRACKER_URL: str = "https://fishao-tracker.cz/"
# The same public, read-only daily price archive used by the Tracker's chart.
TRACKER_DAILY: str = (
    "https://firestore.googleapis.com/v1/projects/fishao-fun/databases/"
    "(default)/documents/fishao_market_daily"
)
TRACKER_HISTORY_START: date = date(2026, 11, 10)  # Tracker's published market reset.
MAX_RESPONSE: int = 4 * 1024 * 1024
NUMBER: str = r"\d+(?:e[0-9]{1,2})?"
# Public wiki pages sit behind Cloudflare and reject application-specific UAs.
BROWSER_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.1",
    "Accept-Language": "cs,en;q=0.9",
    "Accept-Encoding": "gzip",
    "Cache-Control": "no-cache",
}

# ``(regular, shiny)`` prices keyed by fish ID.
PriceMap: TypeAlias = dict[int, PriceRange]
# Czech/English names keyed by fish ID.
FishNames: TypeAlias = dict[int, tuple[str, str]]
# Everything a catalog sync needs from the wiki assets.
CatalogDetails: TypeAlias = tuple[FishNames, FishMeta, FishFactors, FishBaits]
# Month batches decoded from the Tracker's daily Firestore documents.
TrackerRow: TypeAlias = tuple[int, str, int]


class SourceError(Exception):
    """A network or source-format error that leaves saved data untouched."""


class MarketClosed(SourceError):
    """The market is closed today, so no prices may be published."""


class CatalogChanged(SourceError):
    """The source catalog no longer matches the local one."""

    def __init__(self, missing: int, extra: int) -> None:
        super().__init__(f"Catalog does not match the source ({missing} missing, {extra} unknown).")
        self.missing: int = missing
        self.extra: int = extra


class SourceHttpError(SourceError):
    """An HTTP status returned by a public source."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status: int = status


@dataclass(frozen=True)
class MarketSnapshot:
    """One verified wiki market day."""

    day: str
    recorded_at: str
    prices: PriceMap


@dataclass(frozen=True)
class Estimates:
    """Tracker estimates captured at one point in time."""

    recorded_at: str
    prices: PriceMap


@dataclass(frozen=True)
class TrackerHistory:
    """Dated prices decoded from the Tracker's public archive."""

    recorded_at: str
    prices: dict[tuple[int, str], int]
    ambiguous: int = 0
    unknown: int = 0
    archived_months: tuple[str, ...] = ()
    interruption: SourceError | None = None


@dataclass(frozen=True)
class CatalogAssetCache:
    """Persistent store for immutable, versioned wiki catalog assets."""

    load: Callable[[str], str | None]
    save: Callable[[str, str], None]
    prune: Callable[[Collection[str]], None]


def utc_stamp(now: datetime) -> str:
    return now.astimezone(UTC).isoformat(timespec="seconds")


def js_int(text: str) -> int:
    value, exponent, power = text.partition("e")
    return int(value) * (10 ** int(power) if exponent else 1)


def _resource(base: str, path: str) -> str:
    url = urljoin(base, path)
    parsed = urlsplit(url)
    if parsed.scheme != "https" or parsed.netloc != urlsplit(base).netloc:
        raise SourceError("Unexpected resource address.")
    return url


def _get(url: str, *, immutable: bool = False) -> tuple[str, str | None, int]:
    headers = dict(BROWSER_HEADERS)
    if immutable:
        # Versioned assets may be reused by the caller; a blanket no-cache
        # header would only defeat the HTTP cache without making them fresher.
        headers.pop("Cache-Control")
    request = Request(url, headers=headers)
    try:
        with urlopen(request, timeout=15) as response:
            _resource(url, response.geturl())
            body = response.read(MAX_RESPONSE + 1)
            if len(body) > MAX_RESPONSE:
                raise SourceError("Response exceeds the size limit.")
            encoding = response.headers.get("Content-Encoding", "").strip().lower()
            if encoding == "gzip":
                with gzip.GzipFile(fileobj=io.BytesIO(body)) as stream:
                    body = stream.read(MAX_RESPONSE + 1)
                if len(body) > MAX_RESPONSE:
                    raise SourceError("Response exceeds the size limit.")
            elif encoding not in ("", "identity"):
                raise SourceError("Unsupported response encoding.")
            age = max(0, int(response.headers.get("Age", "0")))
            return body.decode("utf-8"), response.headers.get("Date"), age
    except HTTPError as exc:
        raise SourceHttpError(exc.code, str(exc)) from exc
    except (URLError, OSError, EOFError, ValueError, zlib.error) as exc:
        raise SourceError(str(exc)) from exc


def _pairs(body: str, anchor: str, row: str) -> PriceMap:
    block = re.search(anchor + r"\s*\{((?:[^{}]|\{[^{}]*\})*)\}", body)
    if block is None:
        raise SourceError("Price data was not found.")
    result: PriceMap = {}
    for field in re.split(r"\},\s*", block[1].strip().rstrip(",")):
        match = re.fullmatch(row, field.removesuffix("}").strip())
        if match is None:
            raise SourceError("Unexpected price data format.")
        fish_id, first, second = map(js_int, match.groups())
        if fish_id in result or not (0 < first <= second <= 1_000_000_000):
            raise SourceError("Invalid or duplicate price.")
        result[fish_id] = first, second
    return result


def _check_coverage(
    prices: PriceMap, expected_ids: set[int], optional_ids: Collection[int] = (),
) -> None:
    missing = len(expected_ids - prices.keys() - set(optional_ids))
    extra = len(prices.keys() - expected_ids)
    if missing or extra:
        raise CatalogChanged(missing, extra)


def parse_market(html: str, expected_ids: set[int]) -> PriceMap:
    badge = re.search(r'</h1>\s*<span class="pill (up|down)"[^>]*>', html)
    if badge is None:
        raise SourceError("The market status could not be verified.")
    if badge[1] == "down":
        raise MarketClosed()
    row = (
        rf'"({NUMBER})"\s*:\s*\{{\s*price\s*:\s*({NUMBER})\s*,'
        rf"\s*shiny\s*:\s*({NUMBER})\s*,\s*change\s*:\s*(?:-?{NUMBER}|null)\s*"
    )
    prices = _pairs(html, r"\bprices\s*:", row)
    _check_coverage(prices, expected_ids)
    return prices


def _check_market_date(date_header: str | None, age: int, now: datetime) -> None:
    try:
        server_time = parsedate_to_datetime(date_header) if date_header else None
        if server_time is None or server_time.tzinfo is None:
            raise ValueError
        server_time = server_time.astimezone(UTC)
    except (ValueError, TypeError, OverflowError) as exc:
        raise SourceError("The response date could not be verified.") from exc
    if (
        server_time.date() != now.date()
        or abs((now - server_time).total_seconds()) > 900
        or age > 900
    ):
        raise SourceError("The market response is stale or the system clock is incorrect.")


def fetch_market(expected_ids: set[int]) -> MarketSnapshot:
    if datetime.now(UTC).weekday() == 6:
        raise MarketClosed()
    html, date_header, age = _get(MARKET_URL)
    now = datetime.now(UTC)
    if now.weekday() == 6:
        raise MarketClosed()
    _check_market_date(date_header, age, now)
    return MarketSnapshot(
        now.date().isoformat(), utc_stamp(now), parse_market(html, expected_ids)
    )


def parse_estimates(
    script: str, expected_ids: set[int], optional_ids: Collection[int] = (),
) -> PriceMap:
    row = rf"({NUMBER})\s*:\s*\{{\s*min\s*:\s*({NUMBER})\s*,\s*max\s*:\s*({NUMBER})\s*"
    prices = _pairs(script, r"\bwindow\.FISHAO_ESTIMATED_PRICES\s*=", row)
    _check_coverage(prices, expected_ids, optional_ids)
    return prices


def fetch_estimates(
    expected_ids: set[int], optional_ids: Collection[int] = (),
) -> Estimates:
    page, _, _ = _get(TRACKER_URL)
    asset = re.search(r'<script\b[^>]*\bsrc="(/dist/app\.[\w-]+\.min\.js)"', page)
    if asset is None:
        raise SourceError("The Tracker data file could not be found.")
    script, _, _ = _get(_resource(TRACKER_URL, asset[1]))
    return Estimates(utc_stamp(datetime.now(UTC)), parse_estimates(script, expected_ids, optional_ids))


def _tracker_fields(value: object) -> dict[str, object]:
    """Return the ``fields`` map of one Firestore map value."""
    if not isinstance(value, dict):
        raise ValueError("Invalid map")
    inner = value.get("mapValue")
    if not isinstance(inner, dict):
        raise ValueError("Invalid map")
    fields = inner.get("fields", {})
    if not isinstance(fields, dict):
        raise ValueError("Invalid map")
    return cast(dict[str, object], fields)


def _tracker_price(value: object) -> int:
    """Decode one whole Firestore price, whatever numeric type it uses."""
    if not isinstance(value, dict):
        raise ValueError("Invalid whole price")
    if "integerValue" in value:
        raw = str(value["integerValue"])
        if not re.fullmatch(r"[0-9]{1,10}", raw):
            raise ValueError("Invalid whole price")
        amount = int(raw)
        if not 0 < amount <= 1_000_000_000:
            raise ValueError("Invalid whole price")
        return amount
    raw_number = value["doubleValue"]
    if (
        isinstance(raw_number, bool)
        or not isinstance(raw_number, (int, float))
        or not (0 < raw_number <= 1_000_000_000)
        or int(raw_number) != raw_number
    ):
        raise ValueError("Invalid whole price")
    return int(raw_number)


def parse_tracker_month(body: str, start: date, end: date) -> list[TrackerRow]:
    """Decode the Firestore document without using accounts or SDK credentials."""
    try:
        document = json.loads(body)
        days = _tracker_fields(document["fields"]["days"])
        rows: list[TrackerRow] = []
        for day, fish in days.items():
            current = date.fromisoformat(day)
            if current.isoformat() != day:
                raise ValueError("Invalid ISO date")
            if not start <= current <= end or current.weekday() == 6:
                continue
            for fish_id, value in _tracker_fields(fish).items():
                if not re.fullmatch(r"[0-9]{1,10}", fish_id):
                    raise ValueError("Invalid fish ID")
                if not isinstance(value, dict):
                    raise ValueError("Invalid price value")
                if "arrayValue" in value:
                    array = value["arrayValue"]
                    if not isinstance(array, dict):
                        raise ValueError("Invalid price array")
                    raw_prices = array.get("values", [])
                    if not isinstance(raw_prices, list):
                        raise ValueError("Invalid price array")
                    prices: list[object] = raw_prices
                else:
                    prices = [value]
                for price in prices:
                    rows.append((int(fish_id), day, _tracker_price(price)))
        return rows
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError) as exc:
        raise SourceError("The Tracker daily history format could not be read.") from exc


def _tracker_snapshot(
    rows: list[TrackerRow], expected_ids: set[int], now: datetime
) -> TrackerHistory:
    candidates: dict[tuple[int, str], set[int]] = {}
    unknown: set[tuple[int, str]] = set()
    for fish_id, day, price in rows:
        key = fish_id, day
        if not 0 < price <= 1_000_000_000:
            raise SourceError("Invalid price in Tracker history.")
        if fish_id not in expected_ids:
            unknown.add(key)
        else:
            candidates.setdefault(key, set()).add(price)
    prices = {key: next(iter(values)) for key, values in candidates.items() if len(values) == 1}
    return TrackerHistory(utc_stamp(now), prices, len(candidates) - len(prices), len(unknown))


def fetch_tracker_history(
    expected_ids: set[int], archived_months: Collection[str] = (),
) -> TrackerHistory:
    now = datetime.now(UTC)
    end = now.date()
    current = end.replace(day=1)
    cursor = TRACKER_HISTORY_START.replace(day=1)
    rows: list[TrackerRow] = []
    completed: list[str] = []
    interruption: SourceError | None = None
    while cursor <= current:
        month = cursor.strftime("%Y-%m")
        next_month = (cursor + timedelta(days=32)).replace(day=1)
        stop = min(end, next_month - timedelta(days=1))
        start = max(cursor, TRACKER_HISTORY_START)
        closed = cursor < current
        cursor = next_month
        if start > stop or (closed and month in archived_months):
            continue
        try:
            body, _, _ = _get(f"{TRACKER_DAILY}/{month}?mask.fieldPaths=days")
            rows.extend(parse_tracker_month(body, start, stop))
        except SourceError as exc:
            if isinstance(exc, SourceHttpError) and exc.status == 404:
                continue
            # Stop on the first error, with no alternate endpoint or retry.
            if not completed:
                raise
            interruption = exc
            break
        if closed:
            completed.append(month)
    return replace(
        _tracker_snapshot(rows, expected_ids, now),
        archived_months=tuple(completed),
        interruption=interruption,
    )


def read_tracker_csv(path: Path, expected_ids: set[int]) -> TrackerHistory:
    """Offline fallback for dated prices transcribed or shared as a CSV."""
    now = datetime.now(UTC)
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_RESPONSE + 1)
        if len(raw) > MAX_RESPONSE:
            raise ValueError("The Tracker CSV exceeds the size limit.")
        text = raw.decode("utf-8-sig")
        first = text.partition("\n")[0]
        fields = csv.reader(io.StringIO(text, newline=""), delimiter=";" if ";" in first else ",", strict=True)
        if tuple(cell.strip() for cell in next(fields, [])) != ("date", "fish_id", "price"):
            raise ValueError("Expected CSV header: date,fish_id,price")
        rows: list[TrackerRow] = []
        for row in fields:
            if not row or not any(cell.strip() for cell in row):
                continue
            try:
                day, fish_id, price = (cell.strip() for cell in row)
                current = date.fromisoformat(day)
                if current.isoformat() != day or current > now.date() or current.weekday() == 6:
                    raise ValueError
                if any(not re.fullmatch(r"[0-9]{1,10}", cell) for cell in (fish_id, price)):
                    raise ValueError
                numeric_id, numeric_price = int(fish_id), int(price)
                if not (numeric_id > 0 and 0 < numeric_price <= 1_000_000_000):
                    raise ValueError
            except ValueError as exc:
                raise ValueError(f"Invalid observation on CSV line {fields.line_num}.") from exc
            rows.append((numeric_id, day, numeric_price))
    except (ValueError, OSError, csv.Error) as exc:
        raise SourceError(str(exc)) from exc
    return _tracker_snapshot(rows, expected_ids, now)


DATA_ASSET_PATTERNS: tuple[str, ...] = (
    # Known import signatures of the catalog data chunk. Their minified names
    # changed between wiki deployments, but the surrounding import shape did not.
    r'\ba as \w+,o as \w+\}from"(\.\./chunks/[\w-]+\.js)"',
    r'\bo as \w+,s as \w+\}from"(\.\./chunks/[\w-]+\.js)"',
)


def _preloaded_chunk(page: str) -> str | None:
    """The last page chunk preloaded before the fish route node.

    SvelteKit emits a route's dependencies before the route module itself.
    This is only a candidate: its contents are verified before use.
    """
    links: list[str] = []
    for tag in re.findall(r"<link\b[^>]*>", page):
        if not re.search(r'\brel="modulepreload"', tag):
            continue
        href = re.search(r'\bhref="([^"]+)"', tag)
        if href:
            links.append(href[1])
    route = next((index for index in range(len(links) - 1, -1, -1)
                  if "/nodes/" in links[index]), None)
    if route is None:
        return None
    return next((href for href in reversed(links[:route]) if "/chunks/" in href), None)


def _asset(url: str, cache: CatalogAssetCache | None) -> str:
    """Return an immutable wiki asset, using the optional cache as a shortcut."""
    if cache is not None:
        try:
            cached = cache.load(url)
        except Exception:
            cached = None
        if cached is not None:
            return cached
    body = _get(url, immutable=True)[0]
    if cache is not None:
        try:
            cache.save(url, body)
        except Exception:
            pass  # The cache is only an optimization; keep the downloaded data.
    return body


def fetch_catalog_details(cache: CatalogAssetCache | None = None) -> CatalogDetails:
    """Capture names, rarities, locations, rarity factors and baits from the wiki assets."""
    page, _, _ = _get(CATALOG_URL)
    core_asset = re.search(r'href="(/_app/immutable/nodes/2\.[\w-]+\.js)"', page)
    if core_asset is None:
        raise SourceError("The wiki catalog page could not be located.")
    core_url = _resource(WIKI, core_asset[1])
    core = _asset(core_url, cache)
    data_match = next((match for pattern in DATA_ASSET_PATTERNS
                       if (match := re.search(pattern, core))), None)
    data_path = data_match[1] if data_match else _preloaded_chunk(page)
    cs_asset = re.search(r'/langs/cz\.json":\(\)=>\w+\(\(\)=>import\(`(\.\./chunks/[\w-]+\.js)`', core)
    if data_path is None:
        raise SourceError("The wiki catalog data could not be located.")
    if cs_asset is None:
        raise SourceError("The wiki language data could not be located.")
    data_url = _resource(core_url if data_match else WIKI, data_path)
    cs_url = _resource(core_url, cs_asset[1])
    fish = _asset(data_url, cache)
    cs = _asset(cs_url, cache)
    fish_block = re.search(r"\bfish:\[(.*?)\],locations:", fish, re.DOTALL)
    cs_block = re.search(r"JSON\.parse\(`(.*?)`\)", cs, re.DOTALL)
    if fish_block is None or cs_block is None:
        raise SourceError("The wiki catalog format has changed.")
    try:
        translations = json.loads(cs_block[1])
        rows = re.findall(rf"\{{id:({NUMBER}),name:`([^`\\]+)`,rating:", fish_block[1])
        # Wiki translations address the catalog's positions, not fish IDs.
        names: FishNames = {
            js_int(raw_id): (translations.get(str(index), {}).get("name", english), english)
            for index, (raw_id, english) in enumerate(rows)
        }
        if (
            len(names) != len(rows)
            or len(rows) != len(re.findall(rf"\{{id:{NUMBER},", fish_block[1]))
            or not names
        ):
            raise ValueError("Incomplete catalog")

        levels: dict[int, int] = {}
        for location_id, lock in re.findall(
            r"\{id:(\d+),name:`[^`]*`,lock:(null|\{[^}]*\})", fish[fish_block.end():]
        ):
            level = re.search(r"level:(\d+)", lock)
            levels[int(location_id)] = int(level[1]) if level else 0

        meta: FishMeta = {}
        factors: FishFactors = {}
        baits: FishBaits = {}
        positions = list(re.finditer(rf"\{{id:({NUMBER}),name:`", fish_block[1]))
        for index, match in enumerate(positions):
            fish_id = js_int(match[1])
            segment = fish_block[1][match.start():positions[index + 1].start()
                                     if index + 1 < len(positions) else len(fish_block[1])]
            rating_match = re.search(r"rating:(\d+)", segment)
            if rating_match is None:
                raise ValueError("Missing rarity")
            rating = int(rating_match[1])
            factor_match = re.search(r"\bfactor:([0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?)", segment)
            factor = float(factor_match[1]) if factor_match else 1.0
            if not 0 < factor <= 1:
                raise ValueError("Invalid rarity factor")
            if factor < 1:
                factors[fish_id] = factor
            bait_match = re.search(r"baits:\[([^\]]*)\]", segment)
            keys = tuple(re.findall(r"`([^`]+)`", bait_match[1])) if bait_match else ()
            if any(not 0 < len(value) <= 40 for value in keys):
                raise ValueError("Invalid bait")
            if keys:
                baits[fish_id] = keys
            locs = re.search(r"locs:\[([^\]]*)\]", segment)
            locations = [int(value) for value in locs[1].split(",") if value.strip()] if locs else []
            # Lucky Raft (level 100) behaves as a base location in Tracker estimates.
            location_levels = [0 if levels.get(loc, 0) == 100 else levels.get(loc, 0)
                               for loc in locations]
            meta[fish_id] = (rating, min(location_levels) if location_levels else 0)
        if set(meta) != set(names):
            raise ValueError("Incomplete metadata")
        if cache is not None:
            try:
                cache.prune((core_url, data_url, cs_url))
            except Exception:
                pass  # A cache cleanup failure must not discard valid catalog data.
        return names, meta, factors, baits
    except (ValueError, TypeError, AttributeError, IndexError) as exc:
        raise SourceError("The wiki catalog format has changed.") from exc


def fetch_catalog() -> FishNames:
    """Capture Czech/English names from the wiki's public catalog assets."""
    return fetch_catalog_details()[0]
