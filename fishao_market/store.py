"""Local catalog and daily observations, with versioned JSON backups."""

import json
import os
import sqlite3
import sys
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from statistics import median
from tempfile import NamedTemporaryFile
from typing import Sequence

from .estimate import default_config, load_meta, normalize_config, shiny_price
from .sources import TRACKER_BUNDLE, Estimates, MarketSnapshot, TrackerHistory, utc_stamp

SEED_PATH = Path(__file__).with_name("seed.json")
MAX_BACKUP = 128 * 1024 * 1024
MAX_PRICE = 1_000_000_000
FORMAT = 2
TRACKER_MONTH_PREFIX = "tracker-month:"
TRACKER_BUNDLE_KEY = f"tracker-bundle:{TRACKER_BUNDLE.stem}"
CUSTOM_ESTIMATE_KEY = "custom_estimate"
CATALOG_ADDED_KEY = "catalog_added"
FISH_META_EXTRA_KEY = "fish_meta_extra"

TABLES = {
    "catalog": ("id", "name_cs", "name_en"),
    "estimates": ("fish_id", "low", "high"),
    "wiki_days": ("day", "recorded_at"),
    "observations": ("fish_id", "day", "shiny", "price", "source", "recorded_at"),
}

OBSERVATIONS_SCHEMA = """
CREATE TABLE IF NOT EXISTS observations(
    fish_id INTEGER NOT NULL REFERENCES catalog(id),
    day TEXT NOT NULL, shiny INTEGER NOT NULL CHECK(shiny IN (0,1)),
    price INTEGER NOT NULL CHECK(price > 0),
    source TEXT NOT NULL CHECK(source IN ('wiki','manual','tracker')), recorded_at TEXT NOT NULL,
    PRIMARY KEY(fish_id, day, shiny));
"""

SCHEMA = """
CREATE TABLE IF NOT EXISTS catalog(
    id INTEGER PRIMARY KEY CHECK(id > 0), name_cs TEXT NOT NULL, name_en TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS estimates(
    fish_id INTEGER PRIMARY KEY REFERENCES catalog(id),
    low INTEGER NOT NULL CHECK(low > 0), high INTEGER NOT NULL CHECK(high >= low));
CREATE TABLE IF NOT EXISTS wiki_days(day TEXT PRIMARY KEY, recorded_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
""" + OBSERVATIONS_SCHEMA


class StoreError(ValueError):
    pass


@dataclass(frozen=True)
class Fish:
    id: int
    name_cs: str
    name_en: str
    estimate: tuple[int, int] | None
    observed: tuple[int, int] | None
    typical: int | float | None
    days: int
    latest: str | None
    today: int | None = None
    previous: int | None = None
    change: float | None = None

    @property
    def sale_observed_high(self):
        if self.observed:
            return self.observed[1]
        # A single earlier day is a reference for a live offer. Today's first
        # observation alone cannot tell us how good today's price is.
        return self.previous if self.days == 1 and self.today is None else None

    @property
    def sale_target(self):
        observed = self.sale_observed_high
        tracker = self.estimate[1] if self.estimate else None
        if observed is None:
            return tracker
        if tracker is None:
            return observed
        return (observed + max(observed, tracker)) / 2

    def sale_score(self, offer):
        target = self.sale_target
        if offer is None or not target:
            return None
        return max(0, min(100, 100 * offer / target))


@dataclass(frozen=True)
class Observation:
    day: str
    price: int
    source: str


@dataclass(frozen=True)
class FishHistory:
    observations: tuple[Observation, ...]
    estimate: tuple[int, int] | None


@dataclass(frozen=True)
class TrackerImport:
    added: int
    conflicts: int


def price_stats(prices: Sequence[int]) -> tuple[tuple[int, int] | None, int | float | None]:
    observed = (min(prices), max(prices)) if len(prices) >= 2 else None
    typical = median(prices) if prices else None
    return observed, typical


def market_day(now: datetime | None = None) -> date:
    """The current market day in UTC; Sunday keeps Saturday's prices."""
    day = (now or datetime.now(UTC)).date()
    return day - timedelta(days=day.weekday() == 6)


def data_dir() -> Path:
    fallback = Path.home() / ".local" / "share"
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or fallback)
    else:
        candidate = Path(os.environ.get("XDG_DATA_HOME") or fallback)
        base = candidate if candidate.is_absolute() else fallback
    return base / "FishaoMarket"


def normalize(text: str) -> str:
    return "".join(
        letter for letter in unicodedata.normalize("NFKD", text.casefold())
        if not unicodedata.combining(letter)
    )


def iso_day(value: str) -> date:
    try:
        result = date.fromisoformat(value)
        if result.isoformat() == value:
            return result
    except (ValueError, TypeError):
        pass
    raise StoreError("Invalid ISO date.")


def _trade_day(value: str) -> date:
    result = iso_day(value)
    if result.weekday() == 6:
        raise StoreError("The market is closed on Sundays.")
    return result


def _stamp(value: str) -> datetime:
    try:
        result = datetime.fromisoformat(value)
        if result.tzinfo is not None and result.utcoffset() == UTC.utcoffset(None):
            return result
    except (ValueError, TypeError):
        pass
    raise StoreError("Invalid UTC timestamp.")


def _integer(value: int, low: int = 1, high: int = MAX_PRICE) -> None:
    if type(value) is not int or not low <= value <= high:
        raise StoreError("Invalid integer.")


def _name(value: str) -> None:
    if not isinstance(value, str) or not value.strip() or len(value) > 250:
        raise StoreError("Invalid fish name.")


def atomic_json(path: Path, data: dict) -> None:
    temp = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent, delete=False
        ) as output:
            temp = Path(output.name)
            output.write('{\n')
            for index, (key, value) in enumerate(data.items()):
                if index:
                    output.write(",\n")
                output.write(f'  {json.dumps(key)}: ')
                if isinstance(value, list) and value:
                    output.write("[\n")
                    for row_index, row in enumerate(value):
                        if row_index:
                            output.write(",\n")
                        output.write("    " + json.dumps(row, ensure_ascii=False))
                    output.write("\n  ]")
                else:
                    output.write(json.dumps(value, ensure_ascii=False))
            output.write("\n}\n")
        temp.replace(path)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def read_backup(path: Path) -> dict:
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_BACKUP + 1)
        if len(raw) > MAX_BACKUP:
            raise StoreError("The backup is too large.")
        data = json.loads(raw)
    except (ValueError, UnicodeError) as exc:
        if isinstance(exc, StoreError):
            raise
        raise StoreError("The backup is not valid JSON.") from exc
    validate_backup(data)
    return data


def validate_backup(data: dict) -> None:
    if (
        not isinstance(data, dict)
        or type(data.get("format")) is not int
        or data["format"] not in (1, FORMAT)
    ):
        raise StoreError("Unsupported backup version.")
    for table, cols in TABLES.items():
        rows = data.get(table)
        if not isinstance(rows, list) or any(
            not isinstance(row, list) or len(row) != len(cols) for row in rows
        ):
            raise StoreError(f"Invalid backup table: {table}.")

    settings = data.get("settings")
    if not isinstance(settings, dict) or any(
        not isinstance(value, str) for value in settings.values()
    ) or settings.get("language", "cs") not in ("cs", "en"):
        raise StoreError("Invalid settings.")
    if settings.get("market_start"):
        iso_day(settings["market_start"])
    if settings.get("estimates_at"):
        _stamp(settings["estimates_at"])
    if settings.get("custom_estimate"):
        try:
            normalize_config(json.loads(settings["custom_estimate"]))
        except (ValueError, TypeError) as exc:
            raise StoreError("Invalid custom estimate settings.") from exc

    ids = set()
    for fish_id, cs, en in data["catalog"]:
        _integer(fish_id)
        _name(cs)
        _name(en)
        if fish_id in ids:
            raise StoreError("Duplicate fish.")
        ids.add(fish_id)
    if not ids:
        raise StoreError("The backup catalog is empty.")

    added_dates = {}
    if settings.get(CATALOG_ADDED_KEY):
        try:
            raw_added = json.loads(settings[CATALOG_ADDED_KEY])
            if not isinstance(raw_added, dict):
                raise ValueError
            for raw_id, value in raw_added.items():
                fish_id = int(raw_id)
                added_dates[fish_id] = iso_day(value)
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise StoreError("Invalid catalog addition dates.") from exc
        if not added_dates.keys() <= ids:
            raise StoreError("A catalog addition date references an unknown fish.")

    if settings.get(FISH_META_EXTRA_KEY):
        try:
            raw_meta = json.loads(settings[FISH_META_EXTRA_KEY])
            if not isinstance(raw_meta, dict):
                raise ValueError
            for raw_id, value in raw_meta.items():
                fish_id = int(raw_id)
                if fish_id not in ids or not isinstance(value, list) or len(value) != 2:
                    raise ValueError
                rating, level = value
                if type(rating) is not int or not 1 <= rating <= 5:
                    raise ValueError
                if type(level) is not int or level < 0:
                    raise ValueError
        except (ValueError, TypeError, json.JSONDecodeError) as exc:
            raise StoreError("Invalid custom fish metadata.") from exc

    seen = set()
    for fish_id, low, high in data["estimates"]:
        _integer(fish_id)
        _integer(low)
        _integer(high, low)
        if fish_id not in ids or fish_id in seen:
            raise StoreError("Unknown or duplicate estimate.")
        seen.add(fish_id)

    wiki_days = {}
    for day, stamp in data["wiki_days"]:
        market_day = _trade_day(day)
        if day in wiki_days or _stamp(stamp).date() != market_day:
            raise StoreError("Invalid wiki snapshot date.")
        wiki_days[day] = stamp
    wiki_counts = defaultdict(int)
    sources = ("wiki", "manual", "tracker") if data["format"] >= 2 else ("wiki", "manual")
    seen.clear()
    for fish_id, day, shiny, price, source, stamp in data["observations"]:
        _integer(fish_id)
        _integer(shiny, 0, 1)
        _integer(price)
        _trade_day(day)
        _stamp(stamp)
        key = fish_id, day, shiny
        if fish_id not in ids or key in seen or source not in sources:
            raise StoreError("Invalid or duplicate observation.")
        seen.add(key)
        if source == "wiki":
            if wiki_days.get(day) != stamp:
                raise StoreError("Observation is missing its wiki snapshot.")
            wiki_counts[day] += 1
    for day in wiki_days:
        expected = sum(
            1 for fish_id in ids
            if fish_id not in added_dates or added_dates[fish_id] <= date.fromisoformat(day)
        )
        if wiki_counts[day] != 2 * expected:
            raise StoreError("Incomplete wiki snapshot.")

class Store:
    def __init__(self, path: Path, seed: Path = SEED_PATH, *, read_only: bool = False):
        self.path = path
        if read_only:
            self.connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=5)
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(path, timeout=5)
        try:
            self.connection.execute("PRAGMA foreign_keys=ON")
            self._upgrade()
            if not self.ids():
                self._replace(read_backup(seed))
        except Exception:
            self.close()
            raise

    def _upgrade(self) -> None:
        version = self.connection.execute("PRAGMA user_version").fetchone()[0]
        if version > FORMAT:
            raise StoreError("This database requires a newer version of FISHAO Market.")
        exists = self.connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='observations'"
        ).fetchone()
        if version < 2 and exists:
            self.connection.executescript(
                "BEGIN IMMEDIATE;"
                "ALTER TABLE observations RENAME TO old_observations;"
                + OBSERVATIONS_SCHEMA
                + "INSERT INTO observations SELECT * FROM old_observations;"
                "DROP TABLE old_observations;"
                "PRAGMA user_version=2;"
                "COMMIT;"
            )
        self.connection.executescript(SCHEMA + f"PRAGMA user_version={FORMAT};")

    def close(self) -> None:
        self.connection.close()

    def setting(self, key: str, default: str = "") -> str:
        row = self.connection.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def _set(self, key: str, value: str) -> None:
        self.connection.execute("INSERT OR REPLACE INTO settings VALUES (?,?)", (key, value))

    def set_language(self, value: str) -> None:
        if value not in ("cs", "en"):
            raise StoreError("Unknown language.")
        with self.connection:
            self._set("language", value)

    def custom_estimate_config(self):
        raw = self.setting(CUSTOM_ESTIMATE_KEY)
        if not raw:
            return default_config()
        try:
            return normalize_config(json.loads(raw))
        except (ValueError, TypeError):
            # A damaged setting must not prevent the catalog from opening.
            return default_config()

    def set_custom_estimate(self, value):
        config = normalize_config(value)
        with self.connection:
            self._set(CUSTOM_ESTIMATE_KEY, json.dumps(config, separators=(",", ":"), sort_keys=True))
        return config

    def reset_custom_estimate(self):
        with self.connection:
            self.connection.execute("DELETE FROM settings WHERE key=?", (CUSTOM_ESTIMATE_KEY,))
        return default_config()

    def fish_meta(self):
        meta = load_meta()
        raw = self.setting(FISH_META_EXTRA_KEY)
        if raw:
            try:
                extra = json.loads(raw)
                if isinstance(extra, dict):
                    for fish_id, value in extra.items():
                        rating, level = value
                        meta[int(fish_id)] = (int(rating), int(level))
            except (ValueError, TypeError):
                pass
        return meta

    def catalog_added_ids(self) -> set[int]:
        raw = self.setting(CATALOG_ADDED_KEY)
        if not raw:
            return set()
        try:
            added = json.loads(raw)
            if not isinstance(added, dict):
                return set()
            return {int(fish_id) for fish_id in added}
        except (ValueError, TypeError, json.JSONDecodeError):
            return set()

    def ids(self) -> set[int]:
        return {row[0] for row in self.connection.execute("SELECT id FROM catalog")}

    def last_wiki_day(self) -> str | None:
        return self.connection.execute("SELECT MAX(day) FROM wiki_days").fetchone()[0]

    def has_wiki_day(self, day: str) -> bool:
        return self.connection.execute("SELECT 1 FROM wiki_days WHERE day=?", (day,)).fetchone() is not None

    def _write_market(self, snapshot: MarketSnapshot) -> None:
        rows = []
        for fish_id, prices in snapshot.prices.items():
            if len(prices) != 2:
                raise StoreError("Expected a regular and shiny price.")
            for shiny, price in enumerate(prices):
                _integer(price)
                rows.append((fish_id, snapshot.day, shiny, price, "wiki", snapshot.recorded_at))
        self.connection.execute(
            """INSERT INTO wiki_days VALUES (?,?)
               ON CONFLICT(day) DO UPDATE SET recorded_at=excluded.recorded_at""",
            (snapshot.day, snapshot.recorded_at),
        )
        self.connection.executemany(
            """INSERT INTO observations VALUES (?,?,?,?,?,?)
               ON CONFLICT(fish_id,day,shiny) DO UPDATE SET
               price=excluded.price, source=excluded.source, recorded_at=excluded.recorded_at""",
            rows,
        )
        self._advance_catalog_added(snapshot.day)

    def _advance_catalog_added(self, day: str) -> None:
        """A fish seen in an older snapshot cannot start later than that snapshot."""
        raw = self.setting(CATALOG_ADDED_KEY)
        if not raw:
            return
        try:
            added = json.loads(raw)
            if not isinstance(added, dict):
                return
            changed = {key: day for key, value in added.items() if value > day}
        except (ValueError, TypeError, json.JSONDecodeError):
            return
        if changed:
            added.update(changed)
            self._set(CATALOG_ADDED_KEY, json.dumps(added, separators=(",", ":"), sort_keys=True))

    def add_market(self, snapshot: MarketSnapshot) -> bool:
        if _stamp(snapshot.recorded_at).date() != _trade_day(snapshot.day):
            raise StoreError("Snapshot timestamp and day do not match.")
        if self.ids() != snapshot.prices.keys():
            raise StoreError("Incomplete wiki snapshot.")
        with self.connection:
            self._write_market(snapshot)
        return True

    def add_catalog_fish(self, rows, meta, added_day, snapshot=None):
        """Add newly discovered fish and optionally refresh today's wiki prices."""
        added = iso_day(added_day)
        new_ids = {row[0] for row in rows}
        if not new_ids or len(new_ids) != len(rows):
            raise StoreError("Invalid new fish rows.")
        existing = self.ids()
        if new_ids & existing:
            raise StoreError("The new fish are already in the catalog.")
        if set(meta) != new_ids:
            raise StoreError("Missing metadata for new fish.")
        for fish_id, name_cs, name_en in rows:
            _integer(fish_id)
            _name(name_cs)
            _name(name_en)
        for fish_id, (rating, level) in meta.items():
            if type(rating) is not int or not 1 <= rating <= 5:
                raise StoreError("Invalid rarity for a new fish.")
            if type(level) is not int or level < 0:
                raise StoreError("Invalid location level for a new fish.")
        if snapshot is not None:
            if _stamp(snapshot.recorded_at).date() != _trade_day(snapshot.day):
                raise StoreError("Snapshot timestamp and day do not match.")
            if (existing | new_ids) != snapshot.prices.keys():
                raise StoreError("Incomplete wiki snapshot.")

        added_map = {}
        raw_added = self.setting(CATALOG_ADDED_KEY)
        if raw_added:
            added_map = json.loads(raw_added)
        meta_map = {}
        raw_meta = self.setting(FISH_META_EXTRA_KEY)
        if raw_meta:
            meta_map = json.loads(raw_meta)
        for fish_id in new_ids:
            added_map[str(fish_id)] = added.isoformat()
            meta_map[str(fish_id)] = list(meta[fish_id])
        with self.connection:
            self.connection.executemany("INSERT INTO catalog VALUES (?,?,?)", rows)
            self._set(CATALOG_ADDED_KEY, json.dumps(added_map, separators=(",", ":"), sort_keys=True))
            self._set(FISH_META_EXTRA_KEY, json.dumps(meta_map, separators=(",", ":"), sort_keys=True))
            if snapshot is not None:
                self._write_market(snapshot)
        return len(new_ids)

    def set_estimates(self, snapshot: Estimates) -> None:
        _stamp(snapshot.recorded_at)
        if not snapshot.prices or not snapshot.prices.keys() <= self.ids():
            raise StoreError("Incomplete Tracker snapshot.")
        rows = []
        for fish_id, (low, high) in snapshot.prices.items():
            _integer(low)
            _integer(high, low)
            rows.append((fish_id, low, high))
        with self.connection:
            self.connection.executemany("INSERT OR REPLACE INTO estimates VALUES (?,?,?)", rows)
            self._set("estimates_at", snapshot.recorded_at)

    def tracker_archived_months(self) -> set[str]:
        return {
            key.removeprefix(TRACKER_MONTH_PREFIX) for (key,) in self.connection.execute(
                "SELECT key FROM settings WHERE key GLOB ? AND value='1'",
                (TRACKER_MONTH_PREFIX + "*",),
            )
        }

    def has_tracker_bundle(self) -> bool:
        return self.setting(TRACKER_BUNDLE_KEY) == "1"

    def add_tracker_history(self, snapshot: TrackerHistory, *, bundled: bool = False) -> TrackerImport:
        captured = _stamp(snapshot.recorded_at).date()
        ids = self.ids()
        for month in snapshot.archived_months:
            if iso_day(month + "-01") >= captured.replace(day=1):
                raise StoreError("Cannot mark the current or a future archive month as finished.")
        for (fish_id, day), price in snapshot.prices.items():
            _integer(fish_id)
            _integer(price)
            if fish_id not in ids or _trade_day(day) > captured:
                raise StoreError("Invalid Tracker observation.")
        added = conflicts = 0
        with self.connection:
            for (fish_id, day), price in snapshot.prices.items():
                changed = self.connection.execute(
                    "INSERT INTO observations VALUES (?,?,0,?,'tracker',?) "
                    "ON CONFLICT(fish_id,day,shiny) DO NOTHING",
                    (fish_id, day, price, snapshot.recorded_at),
                ).rowcount
                added += changed
                if not changed and self.observation(fish_id, day, 0)[0] != price:
                    conflicts += 1
            for month in snapshot.archived_months:
                self._set(TRACKER_MONTH_PREFIX + month, "1")
            if bundled:
                self._set(TRACKER_BUNDLE_KEY, "1")
        return TrackerImport(added, conflicts)

    def observation(self, fish_id: int, day: str, shiny: int) -> tuple[int, str] | None:
        return self.connection.execute(
            "SELECT price,source FROM observations WHERE fish_id=? AND day=? AND shiny=?",
            (fish_id, day, shiny),
        ).fetchone()

    def fish_history(self, fish_id: int, shiny: int) -> FishHistory:
        if shiny:
            merged = {}
            for day, price in self.connection.execute(
                "SELECT day,price FROM observations WHERE fish_id=? AND shiny=0",
                (fish_id,),
            ):
                merged[day] = Observation(day, shiny_price(price), "derived")
            for day, price, source in self.connection.execute(
                "SELECT day,price,source FROM observations WHERE fish_id=? AND shiny=1",
                (fish_id,),
            ):
                merged[day] = Observation(day, price, source)
            observations = tuple(merged[day] for day in sorted(merged))
        else:
            rows = self.connection.execute(
                "SELECT day,price,source FROM observations WHERE fish_id=? AND shiny=0 ORDER BY day",
                (fish_id,),
            )
            observations = tuple(Observation(*row) for row in rows)

        estimate = self.connection.execute(
            "SELECT low,high FROM estimates WHERE fish_id=?", (fish_id,)
        ).fetchone()
        if estimate is not None and shiny:
            estimate = (shiny_price(estimate[0]), shiny_price(estimate[1]))
        return FishHistory(observations, estimate)

    def add_manual(self, fish_id: int, day: str, shiny: int, price: int) -> bool:
        _integer(fish_id)
        _integer(shiny, 0, 1)
        _integer(price)
        now = datetime.now(UTC)
        if _trade_day(day) > now.date():
            raise StoreError("The date cannot be in the future.")
        with self.connection:
            return bool(self.connection.execute(
                """INSERT INTO observations VALUES (?,?,?,?,?,?)
                   ON CONFLICT(fish_id,day,shiny) DO UPDATE SET
                   price=excluded.price, source=excluded.source, recorded_at=excluded.recorded_at
                   WHERE observations.source IN ('manual','tracker')""",
                (fish_id, day, shiny, price, "manual", utc_stamp(now)),
            ).rowcount)

    def summaries(self, shiny: int, today: str | None = None) -> list[Fish]:
        today = today or market_day().isoformat()
        normal = defaultdict(dict)
        exact = defaultdict(dict)
        query = (
            "SELECT fish_id,day,price,shiny FROM observations WHERE shiny IN (0,1)"
            if shiny else
            "SELECT fish_id,day,price,shiny FROM observations WHERE shiny=0"
        )
        for fish_id, day, price, variant in self.connection.execute(query):
            (exact if variant else normal)[fish_id][day] = price

        result = []
        for fish_id, cs, en, low, high in self.connection.execute(
            "SELECT catalog.id,name_cs,name_en,low,high FROM catalog LEFT JOIN estimates"
            " ON estimates.fish_id=catalog.id"
        ):
            if shiny:
                # Exact wiki/manual shiny prices win; regular prices fill the
                # remaining days with the documented 3x shiny multiplier.
                merged = {
                    day: shiny_price(price)
                    for day, price in normal[fish_id].items()
                }
                merged.update(exact[fish_id])
                obs = sorted(merged.items())
                estimate = (shiny_price(low), shiny_price(high)) if low is not None else None
            else:
                obs = sorted(normal[fish_id].items())
                estimate = (low, high) if low is not None else None

            prices = [price for _, price in obs]
            observed, typical = price_stats(prices)
            current = next((price for day, price in obs if day == today), None)
            earlier = max(((day, price) for day, price in obs if day < today), default=None)
            change = None
            if current is not None and typical:
                change = (current - typical) / typical * 100
            result.append(Fish(
                fish_id, cs, en, estimate, observed, typical, len(prices),
                max((day for day, _ in obs), default=None),
                current, earlier[1] if earlier else None, change,
            ))
        return result

    def export(self, path: Path) -> None:
        if path.resolve() == self.path.resolve():
            raise StoreError("A backup cannot overwrite the active database.")
        # Hold a consistent SQLite read snapshot across every table.
        with self.connection:
            self.connection.execute("BEGIN")
            data = {"format": FORMAT}
            for table, columns in TABLES.items():
                order = "1,2,3" if table == "observations" else "1"
                data[table] = list(self.connection.execute(
                    f"SELECT {','.join(columns)} FROM {table} ORDER BY {order}"
                ))
            data["settings"] = dict(self.connection.execute("SELECT key,value FROM settings ORDER BY key"))
        atomic_json(path, data)

    def restore(self, path: Path) -> None:
        self._replace(read_backup(path))

    def _replace(self, data: dict) -> None:
        with self.connection:
            for table in reversed(TABLES):
                self.connection.execute(f"DELETE FROM {table}")
            self.connection.execute("DELETE FROM settings")
            for table, columns in TABLES.items():
                self.connection.executemany(
                    f"INSERT INTO {table} VALUES ({','.join('?' for _ in columns)})", data[table]
                )
            self.connection.executemany("INSERT INTO settings VALUES (?,?)", data["settings"].items())
