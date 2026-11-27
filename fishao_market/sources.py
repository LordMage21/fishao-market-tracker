"""Read only public wiki and Tracker data. Never execute downloaded scripts."""

import csv
import io
import json
import re
from collections.abc import Collection
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit
from urllib.request import Request, urlopen

WIKI = "https://www.fishao.net"
MARKET_URL = f"{WIKI}/wiki/market"
TRACKER_URL = "https://fishao-tracker.cz/"
# The same public, read-only daily price archive used by the Tracker's chart.
TRACKER_DAILY = (
    "https://firestore.googleapis.com/v1/projects/fishao-fun/databases/"
    "(default)/documents/fishao_market_daily"
)
TRACKER_HISTORY_START = date(2026, 11, 10)  # Tracker's published market reset.
TRACKER_BUNDLE = Path(__file__).with_name("tracker-2026-11-26.csv")
MAX_RESPONSE = 4 * 1024 * 1024
NUMBER = r"\d+(?:e[0-9]{1,2})?"


class SourceError(Exception):
    """A network or source-format error that leaves saved data untouched."""


class MarketClosed(SourceError):
    pass


class SourceHttpError(SourceError):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class MarketSnapshot:
    day: str
    recorded_at: str
    prices: dict[int, tuple[int, int]]


@dataclass(frozen=True)
class Estimates:
    recorded_at: str
    prices: dict[int, tuple[int, int]]


@dataclass(frozen=True)
class TrackerHistory:
    recorded_at: str
    prices: dict[tuple[int, str], int]
    ambiguous: int = 0
    unknown: int = 0
    archived_months: tuple[str, ...] = ()
    interruption: SourceError | None = None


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


def _get(url: str) -> tuple[str, str | None, int]:
    request = Request(url, headers={
        "User-Agent": "FISHAO Market Offline/1.0",
        "Accept": "text/html, application/json, application/javascript;q=0.9, */*;q=0.1",
        "Cache-Control": "no-cache",
    })
    try:
        with urlopen(request, timeout=15) as response:
            _resource(url, response.geturl())
            body = response.read(MAX_RESPONSE + 1)
            if len(body) > MAX_RESPONSE:
                raise SourceError("Response exceeds the size limit.")
            age = max(0, int(response.headers.get("Age", "0")))
            return body.decode("utf-8"), response.headers.get("Date"), age
    except HTTPError as exc:
        raise SourceHttpError(exc.code, str(exc)) from exc
    except (URLError, OSError, ValueError) as exc:
        raise SourceError(str(exc)) from exc


def _pairs(body: str, anchor: str, row: str) -> dict[int, tuple[int, int]]:
    block = re.search(anchor + r"\s*\{((?:[^{}]|\{[^{}]*\})*)\}", body)
    if block is None:
        raise SourceError("Price data was not found.")
    result = {}
    for field in re.split(r"\},\s*", block[1].strip().rstrip(",")):
        match = re.fullmatch(row, field.removesuffix("}").strip())
        if match is None:
            raise SourceError("Unexpected price data format.")
        fish_id, first, second = map(js_int, match.groups())
        if fish_id in result or not (0 < first <= second <= 1_000_000_000):
            raise SourceError("Invalid or duplicate price.")
        result[fish_id] = first, second
    return result


def _check_coverage(prices: dict, expected_ids: set[int]) -> None:
    if prices.keys() != expected_ids:
        missing = len(expected_ids - prices.keys())
        extra = len(prices.keys() - expected_ids)
        raise SourceError(
            f"Catalog does not match the source ({missing} missing, {extra} unknown)."
        )


def parse_market(html: str, expected_ids: set[int]) -> dict[int, tuple[int, int]]:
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


def parse_estimates(script: str, expected_ids: set[int]) -> dict[int, tuple[int, int]]:
    row = rf"({NUMBER})\s*:\s*\{{\s*min\s*:\s*({NUMBER})\s*,\s*max\s*:\s*({NUMBER})\s*"
    prices = _pairs(script, r"\bwindow\.FISHAO_ESTIMATED_PRICES\s*=", row)
    _check_coverage(prices, expected_ids)
    return prices


def fetch_estimates(expected_ids: set[int]) -> Estimates:
    page, _, _ = _get(TRACKER_URL)
    asset = re.search(r'<script\b[^>]*\bsrc="(/dist/app\.[\w-]+\.min\.js)"', page)
    if asset is None:
        raise SourceError("The Tracker data file could not be found.")
    script, _, _ = _get(_resource(TRACKER_URL, asset[1]))
    return Estimates(utc_stamp(datetime.now(UTC)), parse_estimates(script, expected_ids))


def _tracker_fields(value: dict) -> dict:
    fields = value["mapValue"].get("fields", {})
    if not isinstance(fields, dict):
        raise ValueError("Invalid map")
    return fields


def _tracker_price(value: dict) -> int:
    if "integerValue" in value:
        raw = str(value["integerValue"])
        if not re.fullmatch(r"[0-9]{1,10}", raw):
            raise ValueError("Invalid whole price")
        amount = int(raw)
        if not 0 < amount <= 1_000_000_000:
            raise ValueError("Invalid whole price")
        return amount
    raw = value["doubleValue"]
    if type(raw) not in (int, float) or not (0 < raw <= 1_000_000_000) or int(raw) != raw:
        raise ValueError("Invalid whole price")
    return int(raw)


def parse_tracker_month(body: str, start: date, end: date) -> list[tuple[int, str, int]]:
    """Decode the Firestore document without using accounts or SDK credentials."""
    try:
        document = json.loads(body)
        days = _tracker_fields(document["fields"]["days"])
        rows = []
        for day, fish in days.items():
            current = date.fromisoformat(day)
            if current.isoformat() != day:
                raise ValueError("Invalid ISO date")
            if not start <= current <= end or current.weekday() == 6:
                continue
            for fish_id, value in _tracker_fields(fish).items():
                if not re.fullmatch(r"[0-9]{1,10}", fish_id):
                    raise ValueError("Invalid fish ID")
                prices = value["arrayValue"].get("values", []) if "arrayValue" in value else [value]
                for price in prices:
                    rows.append((int(fish_id), day, _tracker_price(price)))
        return rows
    except (KeyError, AttributeError, TypeError, ValueError, OverflowError) as exc:
        raise SourceError("The Tracker daily history format could not be read.") from exc


def _tracker_snapshot(
    rows: list[tuple[int, str, int]], expected_ids: set[int], now: datetime
) -> TrackerHistory:
    candidates: dict[tuple[int, str], set[int]] = {}
    unknown = set()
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
    rows, completed = [], []
    interruption = None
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
        rows = []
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


def fetch_catalog() -> dict[int, tuple[str, str]]:
    """Capture Czech/English names from the wiki's public catalog assets."""
    page, _, _ = _get(f"{WIKI}/wiki/fish?lang=cz")
    core_asset = re.search(r'href="(/_app/immutable/nodes/2\.[\w-]+\.js)"', page)
    if core_asset is None:
        raise SourceError("The wiki language data could not be located.")
    core, _, _ = _get(_resource(WIKI, core_asset[1]))
    fish_asset = re.search(r'\ba as \w+,o as \w+\}from"(\.\./chunks/[\w-]+\.js)"', core)
    cs_asset = re.search(r'/langs/cz\.json":\(\)=>\w+\(\(\)=>import\(`(\.\./chunks/[\w-]+\.js)`', core)
    if fish_asset is None or cs_asset is None:
        raise SourceError("The wiki catalog files could not be located.")
    core_url = _resource(WIKI, core_asset[1])
    fish, _, _ = _get(_resource(core_url, fish_asset[1]))
    cs, _, _ = _get(_resource(core_url, cs_asset[1]))
    fish_block = re.search(r"\bfish:\[(.*?)\],locations:", fish, re.DOTALL)
    cs_block = re.search(r"JSON\.parse\(`(.*?)`\)", cs, re.DOTALL)
    if fish_block is None or cs_block is None:
        raise SourceError("The wiki catalog format has changed.")
    rows = re.findall(rf"\{{id:({NUMBER}),name:`([^`\\]+)`,rating:", fish_block[1])
    try:
        translations = json.loads(cs_block[1])
        # Wiki translations address the catalog's positions, not fish IDs.
        names = {
            js_int(raw_id): (translations.get(str(index), {}).get("name", english), english)
            for index, (raw_id, english) in enumerate(rows)
        }
        if (
            len(names) != len(rows)
            or len(rows) != len(re.findall(rf"\{{id:{NUMBER},", fish_block[1]))
            or not names
        ):
            raise ValueError("Incomplete catalog")
    except (ValueError, TypeError, AttributeError) as exc:
        raise SourceError("The wiki catalog format has changed.") from exc
    return names
