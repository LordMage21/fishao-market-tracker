#include "store.hpp"

#include "gzip_util.hpp"
#include "json.hpp"
#include "time_util.hpp"

#include <algorithm>
#include <cmath>
#include <fstream>
#include <sstream>
#include <stdexcept>

namespace fishao {

namespace {

constexpr const char* kSchemaSql = R"SQL(
PRAGMA foreign_keys = ON;
PRAGMA journal_mode = WAL;
PRAGMA synchronous = NORMAL;
PRAGMA busy_timeout = 5000;

CREATE TABLE IF NOT EXISTS catalog (
    id INTEGER PRIMARY KEY CHECK(id > 0),
    name_cs TEXT NOT NULL,
    name_en TEXT NOT NULL,
    rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
    level INTEGER NOT NULL CHECK(level >= 0),
    factor REAL NOT NULL CHECK(factor > 0 AND factor <= 1.0),
    baits_json TEXT NOT NULL,
    added_day TEXT,
    revision INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS estimates (
    fish_id INTEGER PRIMARY KEY REFERENCES catalog(id),
    low INTEGER NOT NULL CHECK(low > 0),
    high INTEGER NOT NULL CHECK(high >= low),
    revision INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS wiki_days (
    day TEXT PRIMARY KEY,
    recorded_at TEXT NOT NULL,
    revision INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS observations (
    fish_id INTEGER NOT NULL REFERENCES catalog(id),
    day TEXT NOT NULL,
    shiny INTEGER NOT NULL CHECK(shiny IN (0, 1)),
    price INTEGER NOT NULL CHECK(price > 0),
    source TEXT NOT NULL CHECK(source IN ('wiki', 'tracker')),
    recorded_at TEXT NOT NULL,
    revision INTEGER NOT NULL,
    PRIMARY KEY(fish_id, day, shiny)
);

CREATE INDEX IF NOT EXISTS idx_observations_rev ON observations(revision);
CREATE INDEX IF NOT EXISTS idx_catalog_rev ON catalog(revision);
CREATE INDEX IF NOT EXISTS idx_estimates_rev ON estimates(revision);
CREATE INDEX IF NOT EXISTS idx_wiki_days_rev ON wiki_days(revision);

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS source_assets (
    url TEXT PRIMARY KEY,
    body TEXT NOT NULL,
    fetched_at TEXT NOT NULL
);
)SQL";

class Stmt {
public:
    Stmt(sqlite3* db, const char* sql) {
        if (sqlite3_prepare_v2(db, sql, -1, &stmt_, nullptr) != SQLITE_OK) {
            throw std::runtime_error(std::string("SQLite prepare failed: ") + sqlite3_errmsg(db));
        }
    }
    ~Stmt() {
        if (stmt_) sqlite3_finalize(stmt_);
    }
    Stmt(const Stmt&) = delete;
    Stmt& operator=(const Stmt&) = delete;

    sqlite3_stmt* get() const { return stmt_; }

    void reset() {
        sqlite3_reset(stmt_);
        sqlite3_clear_bindings(stmt_);
    }

private:
    sqlite3_stmt* stmt_ = nullptr;
};

struct Transaction {
    sqlite3* db = nullptr;
    bool active = false;

    explicit Transaction(sqlite3* d) : db(d) {
        char* err = nullptr;
        if (sqlite3_exec(db, "BEGIN IMMEDIATE;", nullptr, nullptr, &err) != SQLITE_OK) {
            std::string msg = err ? err : "BEGIN failed";
            sqlite3_free(err);
            throw std::runtime_error(msg);
        }
        active = true;
    }

    void commit() {
        if (!active) return;
        char* err = nullptr;
        if (sqlite3_exec(db, "COMMIT;", nullptr, nullptr, &err) != SQLITE_OK) {
            std::string msg = err ? err : "COMMIT failed";
            sqlite3_free(err);
            throw std::runtime_error(msg);
        }
        active = false;
    }

    ~Transaction() {
        if (active) {
            sqlite3_exec(db, "ROLLBACK;", nullptr, nullptr, nullptr);
        }
    }
};

std::string read_file_text(const std::filesystem::path& path) {
    std::ifstream ifs(path, std::ios::binary);
    if (!ifs) {
        throw std::runtime_error("Cannot open file: " + path.string());
    }
    std::ostringstream oss;
    oss << ifs.rdbuf();
    return oss.str();
}

std::string encode_baits_json(const std::vector<std::string>& baits) {
    std::string out = "[";
    for (size_t i = 0; i < baits.size(); ++i) {
        if (i > 0) out.push_back(',');
        json::append_escaped_string(out, baits[i]);
    }
    out.push_back(']');
    return out;
}

std::string col_text(sqlite3_stmt* s, int idx) {
    const unsigned char* p = sqlite3_column_text(s, idx);
    int len = sqlite3_column_bytes(s, idx);
    return p ? std::string(reinterpret_cast<const char*>(p), static_cast<size_t>(len)) : std::string();
}

void validate_catalog_entry(const CatalogEntry& e) {
    if (e.id <= 0 || e.id > Store::kMaxPrice) throw std::runtime_error("Invalid fish ID");
    if (e.name_cs.empty() || e.name_cs.size() > 250 || e.name_en.empty() || e.name_en.size() > 250) {
        throw std::runtime_error("Invalid fish name");
    }
    if (e.rating < 1 || e.rating > 5) throw std::runtime_error("Invalid rarity");
    if (e.level < 0) throw std::runtime_error("Invalid level");
    if (!(e.factor > 0.0 && e.factor <= 1.0)) throw std::runtime_error("Invalid rarity factor");
    for (const auto& b : e.baits) {
        if (b.empty() || b.size() > 40) throw std::runtime_error("Invalid bait key");
    }
    if (e.added_day.has_value() && !time_util::parse_iso_day(*e.added_day).has_value()) {
        throw std::runtime_error("Invalid added_day");
    }
}

}  // namespace

Store::Store(const std::filesystem::path& db_path) : db_path_(db_path) {
    if (db_path_.has_parent_path()) {
        std::filesystem::create_directories(db_path_.parent_path());
    }
    if (sqlite3_open(db_path_.c_str(), &db_) != SQLITE_OK) {
        std::string msg = db_ ? sqlite3_errmsg(db_) : "sqlite3_open failed";
        if (db_) sqlite3_close(db_);
        db_ = nullptr;
        throw std::runtime_error("Cannot open SQLite DB: " + msg);
    }
    try {
        init_schema();
        std::lock_guard<std::mutex> lock(db_mutex_);
        publish_locked();
    } catch (...) {
        sqlite3_close(db_);
        db_ = nullptr;
        throw;
    }
}

Store::~Store() {
    if (db_) {
        sqlite3_close(db_);
        db_ = nullptr;
    }
}

void Store::exec_sql(const char* sql) {
    char* err = nullptr;
    if (sqlite3_exec(db_, sql, nullptr, nullptr, &err) != SQLITE_OK) {
        std::string msg = err ? err : "SQLite error";
        sqlite3_free(err);
        throw std::runtime_error(msg);
    }
}

void Store::init_schema() {
    std::lock_guard<std::mutex> lock(db_mutex_);
    exec_sql(kSchemaSql);
}

std::string Store::get_meta_locked(const std::string& key, const std::string& def) {
    Stmt s(db_, "SELECT value FROM meta WHERE key = ?1;");
    sqlite3_bind_text(s.get(), 1, key.c_str(), static_cast<int>(key.size()), SQLITE_TRANSIENT);
    if (sqlite3_step(s.get()) == SQLITE_ROW) {
        return col_text(s.get(), 0);
    }
    return def;
}

void Store::set_meta_locked(const std::string& key, const std::string& value) {
    Stmt s(db_, "INSERT OR REPLACE INTO meta(key, value) VALUES (?1, ?2);");
    sqlite3_bind_text(s.get(), 1, key.c_str(), static_cast<int>(key.size()), SQLITE_TRANSIENT);
    sqlite3_bind_text(s.get(), 2, value.c_str(), static_cast<int>(value.size()), SQLITE_TRANSIENT);
    if (sqlite3_step(s.get()) != SQLITE_DONE) {
        throw std::runtime_error(std::string("Failed writing meta: ") + sqlite3_errmsg(db_));
    }
}

int64_t Store::current_revision_locked() {
    std::string raw = get_meta_locked("revision", "0");
    return raw.empty() ? 0 : std::stoll(raw);
}

int64_t Store::bump_revision_locked() {
    int64_t next = current_revision_locked() + 1;
    set_meta_locked("revision", std::to_string(next));
    return next;
}

int64_t Store::revision() {
    std::lock_guard<std::mutex> lock(db_mutex_);
    return current_revision_locked();
}

std::set<int64_t> Store::catalog_ids() {
    std::lock_guard<std::mutex> lock(db_mutex_);
    std::set<int64_t> ids;
    Stmt s(db_, "SELECT id FROM catalog;");
    while (sqlite3_step(s.get()) == SQLITE_ROW) {
        ids.insert(sqlite3_column_int64(s.get(), 0));
    }
    return ids;
}

std::set<int64_t> Store::catalog_added_ids() {
    std::lock_guard<std::mutex> lock(db_mutex_);
    std::set<int64_t> ids;
    Stmt s(db_, "SELECT id FROM catalog WHERE added_day IS NOT NULL AND added_day != '';");
    while (sqlite3_step(s.get()) == SQLITE_ROW) {
        ids.insert(sqlite3_column_int64(s.get(), 0));
    }
    return ids;
}

std::set<std::string> Store::tracker_archived_months() {
    std::lock_guard<std::mutex> lock(db_mutex_);
    std::set<std::string> months;
    Stmt s(db_, "SELECT key FROM meta WHERE key LIKE 'tracker-month:%' AND value = '1';");
    while (sqlite3_step(s.get()) == SQLITE_ROW) {
        std::string key = col_text(s.get(), 0);
        constexpr std::string_view prefix = "tracker-month:";
        if (key.size() > prefix.size()) {
            months.insert(key.substr(prefix.size()));
        }
    }
    return months;
}

std::string Store::last_wiki_day() {
    std::lock_guard<std::mutex> lock(db_mutex_);
    Stmt s(db_, "SELECT MAX(day) FROM wiki_days;");
    if (sqlite3_step(s.get()) == SQLITE_ROW && sqlite3_column_type(s.get(), 0) != SQLITE_NULL) {
        return col_text(s.get(), 0);
    }
    return "";
}

bool Store::has_wiki_day(const std::string& day) {
    std::lock_guard<std::mutex> lock(db_mutex_);
    Stmt s(db_, "SELECT 1 FROM wiki_days WHERE day = ?1;");
    sqlite3_bind_text(s.get(), 1, day.c_str(), static_cast<int>(day.size()), SQLITE_TRANSIENT);
    return sqlite3_step(s.get()) == SQLITE_ROW;
}

std::optional<std::string> Store::load_source_asset(const std::string& url) {
    std::lock_guard<std::mutex> lock(db_mutex_);
    Stmt s(db_, "SELECT body FROM source_assets WHERE url = ?1;");
    sqlite3_bind_text(s.get(), 1, url.c_str(), static_cast<int>(url.size()), SQLITE_TRANSIENT);
    if (sqlite3_step(s.get()) == SQLITE_ROW) {
        return col_text(s.get(), 0);
    }
    return std::nullopt;
}

void Store::save_source_asset(const std::string& url, const std::string& body) {
    std::lock_guard<std::mutex> lock(db_mutex_);
    Transaction tx(db_);
    Stmt s(db_, "INSERT OR REPLACE INTO source_assets(url, body, fetched_at) VALUES (?1, ?2, ?3);");
    std::string stamp = time_util::format_utc_stamp(time_util::now_epoch());
    sqlite3_bind_text(s.get(), 1, url.c_str(), static_cast<int>(url.size()), SQLITE_TRANSIENT);
    sqlite3_bind_text(s.get(), 2, body.c_str(), static_cast<int>(body.size()), SQLITE_TRANSIENT);
    sqlite3_bind_text(s.get(), 3, stamp.c_str(), static_cast<int>(stamp.size()), SQLITE_TRANSIENT);
    if (sqlite3_step(s.get()) != SQLITE_DONE) {
        throw std::runtime_error(std::string("Failed saving source asset: ") + sqlite3_errmsg(db_));
    }
    tx.commit();
}

void Store::keep_source_assets(const std::vector<std::string>& urls) {
    std::lock_guard<std::mutex> lock(db_mutex_);
    Transaction tx(db_);
    if (urls.empty()) {
        exec_sql("DELETE FROM source_assets;");
    } else {
        std::string sql = "DELETE FROM source_assets WHERE url NOT IN (";
        for (size_t i = 0; i < urls.size(); ++i) {
            if (i > 0) sql.push_back(',');
            sql += "?" + std::to_string(i + 1);
        }
        sql += ");";
        Stmt s(db_, sql.c_str());
        for (size_t i = 0; i < urls.size(); ++i) {
            sqlite3_bind_text(s.get(), static_cast<int>(i + 1),
                              urls[i].c_str(), static_cast<int>(urls[i].size()), SQLITE_TRANSIENT);
        }
        if (sqlite3_step(s.get()) != SQLITE_DONE) {
            throw std::runtime_error(std::string("Failed pruning source assets: ") + sqlite3_errmsg(db_));
        }
    }
    tx.commit();
}

bool Store::seed_from_backup(const std::filesystem::path& backup_path,
                             const std::filesystem::path& meta_dir) {
    std::lock_guard<std::mutex> lock(db_mutex_);
    {
        Stmt check(db_, "SELECT COUNT(*) FROM catalog;");
        if (sqlite3_step(check.get()) == SQLITE_ROW && sqlite3_column_int64(check.get(), 0) > 0) {
            return false;  // Already seeded.
        }
    }

    // Load bundled metadata maps.
    std::map<int64_t, std::pair<int, int>> meta_map;
    std::map<int64_t, double> factor_map;
    std::map<int64_t, std::vector<std::string>> bait_map;

    auto load_bundled = [&](const char* filename, auto&& handler) {
        auto p = meta_dir / filename;
        if (!std::filesystem::is_regular_file(p)) return;
        json::Value doc = json::parse(read_file_text(p));
        const json::Value* fish = doc.find("fish");
        if (!fish || !fish->is_object()) return;
        for (const auto& [k, v] : fish->as_object()) {
            handler(std::stoll(k), v);
        }
    };

    load_bundled("fish_meta.json", [&](int64_t id, const json::Value& v) {
        const auto& arr = v.as_array();
        if (arr.size() == 2) {
            meta_map[id] = {static_cast<int>(arr[0].as_int()), static_cast<int>(arr[1].as_int())};
        }
    });
    load_bundled("fish_factors.json", [&](int64_t id, const json::Value& v) {
        double f = v.as_double();
        if (f > 0.0 && f <= 1.0) factor_map[id] = f;
    });
    load_bundled("fish_baits.json", [&](int64_t id, const json::Value& v) {
        std::vector<std::string> keys;
        for (const auto& item : v.as_array()) keys.push_back(item.as_string());
        bait_map[id] = std::move(keys);
    });

    // Parse backup JSON.
    json::Value doc = json::parse(read_file_text(backup_path));
    if (!doc.is_object()) throw std::runtime_error("Backup root must be JSON object");

    const json::Value* settings_val = doc.find("settings");
    std::map<std::string, std::string> settings;
    if (settings_val && settings_val->is_object()) {
        for (const auto& [k, v] : settings_val->as_object()) {
            if (v.is_string()) settings[k] = v.as_string();
        }
    }

    // Apply optional extra overrides from settings.
    std::map<int64_t, std::string> added_dates;
    if (auto it = settings.find("catalog_added"); it != settings.end() && !it->second.empty()) {
        json::Value parsed = json::parse(it->second);
        for (const auto& [k, v] : parsed.as_object()) {
            added_dates[std::stoll(k)] = v.as_string();
        }
    }
    if (auto it = settings.find("fish_meta_extra"); it != settings.end() && !it->second.empty()) {
        json::Value parsed = json::parse(it->second);
        for (const auto& [k, v] : parsed.as_object()) {
            const auto& arr = v.as_array();
            if (arr.size() == 2) {
                meta_map[std::stoll(k)] = {static_cast<int>(arr[0].as_int()), static_cast<int>(arr[1].as_int())};
            }
        }
    }
    if (auto it = settings.find("fish_factor_extra"); it != settings.end() && !it->second.empty()) {
        json::Value parsed = json::parse(it->second);
        for (const auto& [k, v] : parsed.as_object()) {
            double f = v.as_double();
            if (f > 0.0 && f <= 1.0) factor_map[std::stoll(k)] = f;
        }
    }
    if (auto it = settings.find("fish_bait_extra"); it != settings.end() && !it->second.empty()) {
        json::Value parsed = json::parse(it->second);
        for (const auto& [k, v] : parsed.as_object()) {
            std::vector<std::string> keys;
            for (const auto& item : v.as_array()) keys.push_back(item.as_string());
            bait_map[std::stoll(k)] = std::move(keys);
        }
    }

    const bool needs_rarity_scale = (settings.find("rarity_prices_v1") == settings.end() ||
                                     settings["rarity_prices_v1"].empty());

    const json::Value* catalog_val = doc.find("catalog");
    const json::Value* estimates_val = doc.find("estimates");
    const json::Value* wiki_days_val = doc.find("wiki_days");
    const json::Value* obs_val = doc.find("observations");
    if (!catalog_val || !catalog_val->is_array() ||
        !estimates_val || !estimates_val->is_array() ||
        !wiki_days_val || !wiki_days_val->is_array() ||
        !obs_val || !obs_val->is_array()) {
        throw std::runtime_error("Backup JSON is missing required tables");
    }

    Transaction tx(db_);
    int64_t rev = bump_revision_locked();

    {
        Stmt ins(db_,
                 "INSERT INTO catalog(id, name_cs, name_en, rating, level, factor, baits_json, added_day, revision) "
                 "VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9);");
        for (const auto& row_val : catalog_val->as_array()) {
            const auto& row = row_val.as_array();
            if (row.size() != 3) throw std::runtime_error("Invalid catalog row");
            CatalogEntry entry;
            entry.id = row[0].as_int();
            entry.name_cs = row[1].as_string();
            entry.name_en = row[2].as_string();
            if (auto it = meta_map.find(entry.id); it != meta_map.end()) {
                entry.rating = it->second.first;
                entry.level = it->second.second;
            }
            if (auto it = factor_map.find(entry.id); it != factor_map.end()) {
                entry.factor = it->second;
            }
            if (auto it = bait_map.find(entry.id); it != bait_map.end()) {
                entry.baits = it->second;
            }
            if (auto it = added_dates.find(entry.id); it != added_dates.end()) {
                entry.added_day = it->second;
            }
            validate_catalog_entry(entry);

            ins.reset();
            std::string baits_json = encode_baits_json(entry.baits);
            sqlite3_bind_int64(ins.get(), 1, entry.id);
            sqlite3_bind_text(ins.get(), 2, entry.name_cs.c_str(), static_cast<int>(entry.name_cs.size()), SQLITE_TRANSIENT);
            sqlite3_bind_text(ins.get(), 3, entry.name_en.c_str(), static_cast<int>(entry.name_en.size()), SQLITE_TRANSIENT);
            sqlite3_bind_int(ins.get(), 4, entry.rating);
            sqlite3_bind_int(ins.get(), 5, entry.level);
            sqlite3_bind_double(ins.get(), 6, entry.factor);
            sqlite3_bind_text(ins.get(), 7, baits_json.c_str(), static_cast<int>(baits_json.size()), SQLITE_TRANSIENT);
            if (entry.added_day.has_value()) {
                sqlite3_bind_text(ins.get(), 8, entry.added_day->c_str(), static_cast<int>(entry.added_day->size()), SQLITE_TRANSIENT);
            } else {
                sqlite3_bind_null(ins.get(), 8);
            }
            sqlite3_bind_int64(ins.get(), 9, rev);
            if (sqlite3_step(ins.get()) != SQLITE_DONE) {
                throw std::runtime_error(std::string("Seed catalog insert failed: ") + sqlite3_errmsg(db_));
            }
        }
    }

    {
        Stmt ins(db_, "INSERT INTO estimates(fish_id, low, high, revision) VALUES (?1, ?2, ?3, ?4);");
        for (const auto& row_val : estimates_val->as_array()) {
            const auto& row = row_val.as_array();
            if (row.size() != 3) throw std::runtime_error("Invalid estimate row");
            int64_t fish_id = row[0].as_int();
            int64_t low = row[1].as_int();
            int64_t high = row[2].as_int();
            if (needs_rarity_scale) {
                auto it = factor_map.find(fish_id);
                if (it != factor_map.end() && it->second < 1.0) {
                    low = time_util::scale_price(low, it->second);
                    high = time_util::scale_price(high, it->second);
                }
            }
            ins.reset();
            sqlite3_bind_int64(ins.get(), 1, fish_id);
            sqlite3_bind_int64(ins.get(), 2, low);
            sqlite3_bind_int64(ins.get(), 3, high);
            sqlite3_bind_int64(ins.get(), 4, rev);
            if (sqlite3_step(ins.get()) != SQLITE_DONE) {
                throw std::runtime_error(std::string("Seed estimate insert failed: ") + sqlite3_errmsg(db_));
            }
        }
    }

    {
        Stmt ins(db_, "INSERT INTO wiki_days(day, recorded_at, revision) VALUES (?1, ?2, ?3);");
        for (const auto& row_val : wiki_days_val->as_array()) {
            const auto& row = row_val.as_array();
            if (row.size() != 2) throw std::runtime_error("Invalid wiki_days row");
            const std::string& day = row[0].as_string();
            const std::string& stamp = row[1].as_string();
            if (!time_util::is_valid_trade_day(day)) throw std::runtime_error("Invalid wiki day in seed");
            ins.reset();
            sqlite3_bind_text(ins.get(), 1, day.c_str(), static_cast<int>(day.size()), SQLITE_TRANSIENT);
            sqlite3_bind_text(ins.get(), 2, stamp.c_str(), static_cast<int>(stamp.size()), SQLITE_TRANSIENT);
            sqlite3_bind_int64(ins.get(), 3, rev);
            if (sqlite3_step(ins.get()) != SQLITE_DONE) {
                throw std::runtime_error(std::string("Seed wiki_days insert failed: ") + sqlite3_errmsg(db_));
            }
        }
    }

    {
        Stmt ins(db_,
                 "INSERT INTO observations(fish_id, day, shiny, price, source, recorded_at, revision) "
                 "VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7);");
        for (const auto& row_val : obs_val->as_array()) {
            const auto& row = row_val.as_array();
            if (row.size() != 6) throw std::runtime_error("Invalid observation row");
            int64_t fish_id = row[0].as_int();
            const std::string& day = row[1].as_string();
            int shiny = static_cast<int>(row[2].as_int());
            int64_t price = row[3].as_int();
            const std::string& source = row[4].as_string();
            const std::string& stamp = row[5].as_string();
            // Server only distributes canonical public sources (wiki & tracker), never personal manual entries.
            if (source != "wiki" && source != "tracker") continue;
            if (!time_util::is_valid_trade_day(day) || (shiny != 0 && shiny != 1) ||
                price <= 0 || price > kMaxPrice) {
                throw std::runtime_error("Invalid observation in seed");
            }
            if (needs_rarity_scale && day < time_util::kRarityPriceStart) {
                auto it = factor_map.find(fish_id);
                if (it != factor_map.end() && it->second < 1.0) {
                    price = time_util::scale_price(price, it->second);
                }
            }
            ins.reset();
            sqlite3_bind_int64(ins.get(), 1, fish_id);
            sqlite3_bind_text(ins.get(), 2, day.c_str(), static_cast<int>(day.size()), SQLITE_TRANSIENT);
            sqlite3_bind_int(ins.get(), 3, shiny);
            sqlite3_bind_int64(ins.get(), 4, price);
            sqlite3_bind_text(ins.get(), 5, source.c_str(), static_cast<int>(source.size()), SQLITE_TRANSIENT);
            sqlite3_bind_text(ins.get(), 6, stamp.c_str(), static_cast<int>(stamp.size()), SQLITE_TRANSIENT);
            sqlite3_bind_int64(ins.get(), 7, rev);
            if (sqlite3_step(ins.get()) != SQLITE_DONE) {
                throw std::runtime_error(std::string("Seed observation insert failed: ") + sqlite3_errmsg(db_));
            }
        }
    }

    if (auto it = settings.find("estimates_at"); it != settings.end() && !it->second.empty()) {
        set_meta_locked("estimates_at", it->second);
    }
    for (const auto& [k, v] : settings) {
        if (k.rfind("tracker-month:", 0) == 0 && v == "1") {
            set_meta_locked(k, "1");
        }
    }
    set_meta_locked("rarity_prices_v1", "1");

    tx.commit();
    publish_locked();
    return true;
}

bool Store::apply_market_snapshot(const MarketSnapshot& snapshot) {
    if (!time_util::is_valid_trade_day(snapshot.day)) {
        throw std::runtime_error("Invalid market day");
    }
    if (snapshot.recorded_at.size() < 10 || snapshot.recorded_at.substr(0, 10) != snapshot.day) {
        throw std::runtime_error("Snapshot timestamp and day do not match");
    }

    std::lock_guard<std::mutex> lock(db_mutex_);

    // Verify full catalog coverage and load rarity factors if day < kRarityPriceStart.
    std::map<int64_t, double> factors;
    std::set<int64_t> known;
    {
        Stmt s(db_, "SELECT id, factor FROM catalog;");
        while (sqlite3_step(s.get()) == SQLITE_ROW) {
            int64_t id = sqlite3_column_int64(s.get(), 0);
            known.insert(id);
            factors[id] = sqlite3_column_double(s.get(), 1);
        }
    }
    if (known.empty() || known.size() != snapshot.prices.size()) {
        throw std::runtime_error("Incomplete wiki snapshot");
    }
    for (const auto& [id, pair] : snapshot.prices) {
        if (known.find(id) == known.end()) throw std::runtime_error("Unknown fish in snapshot");
        if (pair.first <= 0 || pair.second < pair.first || pair.second > kMaxPrice) {
            throw std::runtime_error("Invalid price in snapshot");
        }
    }

    // Check if the exact same wiki prices for this day are already stored (avoid spurious revision bumps).
    bool day_exists = false;
    bool prices_differ = false;
    {
        Stmt wd(db_, "SELECT 1 FROM wiki_days WHERE day = ?1;");
        sqlite3_bind_text(wd.get(), 1, snapshot.day.c_str(), static_cast<int>(snapshot.day.size()), SQLITE_TRANSIENT);
        day_exists = (sqlite3_step(wd.get()) == SQLITE_ROW);
    }

    if (day_exists) {
        std::map<std::pair<int64_t, int>, std::pair<int64_t, std::string>> existing;
        Stmt ex(db_, "SELECT fish_id, shiny, price, source FROM observations WHERE day = ?1;");
        sqlite3_bind_text(ex.get(), 1, snapshot.day.c_str(), static_cast<int>(snapshot.day.size()), SQLITE_TRANSIENT);
        while (sqlite3_step(ex.get()) == SQLITE_ROW) {
            existing[{sqlite3_column_int64(ex.get(), 0), sqlite3_column_int(ex.get(), 1)}] = {
                sqlite3_column_int64(ex.get(), 2), col_text(ex.get(), 3)
            };
        }
        for (const auto& [id, pair] : snapshot.prices) {
            int64_t p0 = pair.first;
            int64_t p1 = pair.second;
            if (snapshot.day < time_util::kRarityPriceStart && factors[id] < 1.0) {
                p0 = time_util::scale_price(p0, factors[id]);
                p1 = time_util::scale_price(p1, factors[id]);
            }
            auto it0 = existing.find({id, 0});
            auto it1 = existing.find({id, 1});
            if (it0 == existing.end() || it0->second.first != p0 || it0->second.second != "wiki" ||
                it1 == existing.end() || it1->second.first != p1 || it1->second.second != "wiki") {
                prices_differ = true;
                break;
            }
        }
        if (!prices_differ) {
            return false;  // Identical snapshot already stored.
        }
    }

    Transaction tx(db_);
    int64_t rev = bump_revision_locked();

    {
        Stmt up_wd(db_,
                   "INSERT INTO wiki_days(day, recorded_at, revision) VALUES (?1, ?2, ?3) "
                   "ON CONFLICT(day) DO UPDATE SET recorded_at = excluded.recorded_at, revision = excluded.revision;");
        sqlite3_bind_text(up_wd.get(), 1, snapshot.day.c_str(), static_cast<int>(snapshot.day.size()), SQLITE_TRANSIENT);
        sqlite3_bind_text(up_wd.get(), 2, snapshot.recorded_at.c_str(), static_cast<int>(snapshot.recorded_at.size()), SQLITE_TRANSIENT);
        sqlite3_bind_int64(up_wd.get(), 3, rev);
        if (sqlite3_step(up_wd.get()) != SQLITE_DONE) {
            throw std::runtime_error(std::string("wiki_days upsert failed: ") + sqlite3_errmsg(db_));
        }
    }

    {
        Stmt up_obs(db_,
                    "INSERT INTO observations(fish_id, day, shiny, price, source, recorded_at, revision) "
                    "VALUES (?1, ?2, ?3, ?4, 'wiki', ?5, ?6) "
                    "ON CONFLICT(fish_id, day, shiny) DO UPDATE SET "
                    "price = excluded.price, source = 'wiki', recorded_at = excluded.recorded_at, "
                    "revision = excluded.revision;");
        for (const auto& [id, pair] : snapshot.prices) {
            int64_t vals[2] = {pair.first, pair.second};
            if (snapshot.day < time_util::kRarityPriceStart && factors[id] < 1.0) {
                vals[0] = time_util::scale_price(vals[0], factors[id]);
                vals[1] = time_util::scale_price(vals[1], factors[id]);
            }
            for (int shiny = 0; shiny <= 1; ++shiny) {
                up_obs.reset();
                sqlite3_bind_int64(up_obs.get(), 1, id);
                sqlite3_bind_text(up_obs.get(), 2, snapshot.day.c_str(), static_cast<int>(snapshot.day.size()), SQLITE_TRANSIENT);
                sqlite3_bind_int(up_obs.get(), 3, shiny);
                sqlite3_bind_int64(up_obs.get(), 4, vals[shiny]);
                sqlite3_bind_text(up_obs.get(), 5, snapshot.recorded_at.c_str(), static_cast<int>(snapshot.recorded_at.size()), SQLITE_TRANSIENT);
                sqlite3_bind_int64(up_obs.get(), 6, rev);
                if (sqlite3_step(up_obs.get()) != SQLITE_DONE) {
                    throw std::runtime_error(std::string("observation upsert failed: ") + sqlite3_errmsg(db_));
                }
            }
        }
    }

    // Advance any added_day that is later than snapshot.day (keeps snapshot consistency invariant).
    {
        Stmt adv(db_,
                 "UPDATE catalog SET added_day = ?1, revision = ?2 "
                 "WHERE added_day IS NOT NULL AND added_day > ?1;");
        sqlite3_bind_text(adv.get(), 1, snapshot.day.c_str(), static_cast<int>(snapshot.day.size()), SQLITE_TRANSIENT);
        sqlite3_bind_int64(adv.get(), 2, rev);
        if (sqlite3_step(adv.get()) != SQLITE_DONE) {
            throw std::runtime_error(std::string("catalog added_day advance failed: ") + sqlite3_errmsg(db_));
        }
    }

    tx.commit();
    publish_locked();
    return true;
}

std::pair<int, int> Store::apply_catalog(const std::vector<CatalogEntry>& entries,
                                         const std::string& added_day) {
    if (!time_util::parse_iso_day(added_day).has_value()) {
        throw std::runtime_error("Invalid added_day for catalog update");
    }
    for (const auto& e : entries) validate_catalog_entry(e);

    std::lock_guard<std::mutex> lock(db_mutex_);
    std::map<int64_t, CatalogEntry> existing;
    {
        Stmt s(db_, "SELECT id, name_cs, name_en, rating, level, factor, baits_json, added_day FROM catalog;");
        while (sqlite3_step(s.get()) == SQLITE_ROW) {
            CatalogEntry e;
            e.id = sqlite3_column_int64(s.get(), 0);
            e.name_cs = col_text(s.get(), 1);
            e.name_en = col_text(s.get(), 2);
            e.rating = sqlite3_column_int(s.get(), 3);
            e.level = sqlite3_column_int(s.get(), 4);
            e.factor = sqlite3_column_double(s.get(), 5);
            std::string baits_raw = col_text(s.get(), 6);
            json::Value parsed = json::parse(baits_raw);
            for (const auto& b : parsed.as_array()) e.baits.push_back(b.as_string());
            if (sqlite3_column_type(s.get(), 7) != SQLITE_NULL) {
                e.added_day = col_text(s.get(), 7);
            }
            existing[e.id] = std::move(e);
        }
    }

    std::vector<CatalogEntry> to_add;
    std::vector<CatalogEntry> to_update;
    for (const auto& e : entries) {
        auto it = existing.find(e.id);
        if (it == existing.end()) {
            CatalogEntry copy = e;
            copy.added_day = added_day;
            to_add.push_back(std::move(copy));
        } else {
            const auto& cur = it->second;
            if (cur.name_cs != e.name_cs || cur.name_en != e.name_en ||
                cur.rating != e.rating || cur.level != e.level ||
                std::fabs(cur.factor - e.factor) > 1e-12 || cur.baits != e.baits) {
                CatalogEntry copy = e;
                copy.added_day = cur.added_day;
                to_update.push_back(std::move(copy));
            }
        }
    }

    if (to_add.empty() && to_update.empty()) {
        return {0, 0};
    }

    Transaction tx(db_);
    int64_t rev = bump_revision_locked();

    if (!to_add.empty()) {
        Stmt ins(db_,
                 "INSERT INTO catalog(id, name_cs, name_en, rating, level, factor, baits_json, added_day, revision) "
                 "VALUES (?1, ?2, ?3, ?4, ?5, ?6, ?7, ?8, ?9);");
        for (const auto& e : to_add) {
            ins.reset();
            std::string baits_json = encode_baits_json(e.baits);
            sqlite3_bind_int64(ins.get(), 1, e.id);
            sqlite3_bind_text(ins.get(), 2, e.name_cs.c_str(), static_cast<int>(e.name_cs.size()), SQLITE_TRANSIENT);
            sqlite3_bind_text(ins.get(), 3, e.name_en.c_str(), static_cast<int>(e.name_en.size()), SQLITE_TRANSIENT);
            sqlite3_bind_int(ins.get(), 4, e.rating);
            sqlite3_bind_int(ins.get(), 5, e.level);
            sqlite3_bind_double(ins.get(), 6, e.factor);
            sqlite3_bind_text(ins.get(), 7, baits_json.c_str(), static_cast<int>(baits_json.size()), SQLITE_TRANSIENT);
            sqlite3_bind_text(ins.get(), 8, e.added_day->c_str(), static_cast<int>(e.added_day->size()), SQLITE_TRANSIENT);
            sqlite3_bind_int64(ins.get(), 9, rev);
            if (sqlite3_step(ins.get()) != SQLITE_DONE) {
                throw std::runtime_error(std::string("Catalog insert failed: ") + sqlite3_errmsg(db_));
            }
        }
    }

    if (!to_update.empty()) {
        Stmt upd(db_,
                 "UPDATE catalog SET name_cs = ?2, name_en = ?3, rating = ?4, level = ?5, "
                 "factor = ?6, baits_json = ?7, revision = ?8 WHERE id = ?1;");
        for (const auto& e : to_update) {
            upd.reset();
            std::string baits_json = encode_baits_json(e.baits);
            sqlite3_bind_int64(upd.get(), 1, e.id);
            sqlite3_bind_text(upd.get(), 2, e.name_cs.c_str(), static_cast<int>(e.name_cs.size()), SQLITE_TRANSIENT);
            sqlite3_bind_text(upd.get(), 3, e.name_en.c_str(), static_cast<int>(e.name_en.size()), SQLITE_TRANSIENT);
            sqlite3_bind_int(upd.get(), 4, e.rating);
            sqlite3_bind_int(upd.get(), 5, e.level);
            sqlite3_bind_double(upd.get(), 6, e.factor);
            sqlite3_bind_text(upd.get(), 7, baits_json.c_str(), static_cast<int>(baits_json.size()), SQLITE_TRANSIENT);
            sqlite3_bind_int64(upd.get(), 8, rev);
            if (sqlite3_step(upd.get()) != SQLITE_DONE) {
                throw std::runtime_error(std::string("Catalog update failed: ") + sqlite3_errmsg(db_));
            }
        }
    }

    tx.commit();
    publish_locked();
    return {static_cast<int>(to_add.size()), static_cast<int>(to_update.size())};
}

bool Store::apply_estimates(const EstimatesSnapshot& snapshot) {
    if (snapshot.prices.empty()) throw std::runtime_error("Empty estimates snapshot");

    std::lock_guard<std::mutex> lock(db_mutex_);
    std::set<int64_t> known;
    {
        Stmt s(db_, "SELECT id FROM catalog;");
        while (sqlite3_step(s.get()) == SQLITE_ROW) known.insert(sqlite3_column_int64(s.get(), 0));
    }
    for (const auto& [id, pair] : snapshot.prices) {
        if (known.find(id) == known.end()) throw std::runtime_error("Unknown fish in estimates");
        if (pair.first <= 0 || pair.second < pair.first || pair.second > kMaxPrice) {
            throw std::runtime_error("Invalid estimate bounds");
        }
    }

    std::map<int64_t, std::pair<int64_t, int64_t>> current;
    {
        Stmt s(db_, "SELECT fish_id, low, high FROM estimates;");
        while (sqlite3_step(s.get()) == SQLITE_ROW) {
            current[sqlite3_column_int64(s.get(), 0)] = {
                sqlite3_column_int64(s.get(), 1), sqlite3_column_int64(s.get(), 2)
            };
        }
    }

    std::vector<EstimateEntry> changed;
    for (const auto& [id, pair] : snapshot.prices) {
        auto it = current.find(id);
        if (it == current.end() || it->second != pair) {
            changed.push_back({id, pair.first, pair.second});
        }
    }

    if (changed.empty()) {
        return false;
    }

    Transaction tx(db_);
    int64_t rev = bump_revision_locked();
    Stmt up(db_,
            "INSERT INTO estimates(fish_id, low, high, revision) VALUES (?1, ?2, ?3, ?4) "
            "ON CONFLICT(fish_id) DO UPDATE SET low = excluded.low, high = excluded.high, revision = excluded.revision;");
    for (const auto& e : changed) {
        up.reset();
        sqlite3_bind_int64(up.get(), 1, e.fish_id);
        sqlite3_bind_int64(up.get(), 2, e.low);
        sqlite3_bind_int64(up.get(), 3, e.high);
        sqlite3_bind_int64(up.get(), 4, rev);
        if (sqlite3_step(up.get()) != SQLITE_DONE) {
            throw std::runtime_error(std::string("Estimate upsert failed: ") + sqlite3_errmsg(db_));
        }
    }
    set_meta_locked("estimates_at", snapshot.recorded_at);
    tx.commit();
    publish_locked();
    return true;
}

int Store::apply_tracker_history(const TrackerHistorySnapshot& snapshot) {
    std::lock_guard<std::mutex> lock(db_mutex_);
    std::map<int64_t, double> factors;
    {
        Stmt s(db_, "SELECT id, factor FROM catalog;");
        while (sqlite3_step(s.get()) == SQLITE_ROW) {
            factors[sqlite3_column_int64(s.get(), 0)] = sqlite3_column_double(s.get(), 1);
        }
    }

    // Filter down to genuinely new observations before bumping revision.
    struct PendingRow {
        int64_t fish_id;
        std::string day;
        int64_t price;
    };
    std::vector<PendingRow> pending;
    Stmt exists_stmt(db_, "SELECT 1 FROM observations WHERE fish_id = ?1 AND day = ?2 AND shiny = 0;");
    for (const auto& [key, raw_price] : snapshot.prices) {
        auto it = factors.find(key.first);
        if (it == factors.end()) continue;
        if (!time_util::is_valid_trade_day(key.second)) continue;
        int64_t price = raw_price;
        if (key.second < time_util::kRarityPriceStart && it->second < 1.0) {
            price = time_util::scale_price(price, it->second);
        }
        if (price <= 0 || price > kMaxPrice) continue;
        exists_stmt.reset();
        sqlite3_bind_int64(exists_stmt.get(), 1, key.first);
        sqlite3_bind_text(exists_stmt.get(), 2, key.second.c_str(), static_cast<int>(key.second.size()), SQLITE_TRANSIENT);
        if (sqlite3_step(exists_stmt.get()) != SQLITE_ROW) {
            pending.push_back({key.first, key.second, price});
        }
    }

    if (pending.empty() && snapshot.archived_months.empty()) {
        return 0;
    }

    Transaction tx(db_);
    int added = 0;
    if (!pending.empty()) {
        int64_t rev = bump_revision_locked();
        Stmt ins(db_,
                 "INSERT INTO observations(fish_id, day, shiny, price, source, recorded_at, revision) "
                 "VALUES (?1, ?2, 0, ?3, 'tracker', ?4, ?5) "
                 "ON CONFLICT(fish_id, day, shiny) DO NOTHING;");
        for (const auto& row : pending) {
            ins.reset();
            sqlite3_bind_int64(ins.get(), 1, row.fish_id);
            sqlite3_bind_text(ins.get(), 2, row.day.c_str(), static_cast<int>(row.day.size()), SQLITE_TRANSIENT);
            sqlite3_bind_int64(ins.get(), 3, row.price);
            sqlite3_bind_text(ins.get(), 4, snapshot.recorded_at.c_str(), static_cast<int>(snapshot.recorded_at.size()), SQLITE_TRANSIENT);
            sqlite3_bind_int64(ins.get(), 5, rev);
            if (sqlite3_step(ins.get()) != SQLITE_DONE) {
                throw std::runtime_error(std::string("Tracker insert failed: ") + sqlite3_errmsg(db_));
            }
            added += sqlite3_changes(db_);
        }
    }
    for (const auto& month : snapshot.archived_months) {
        set_meta_locked("tracker-month:" + month, "1");
    }
    tx.commit();
    if (added > 0) {
        publish_locked();
    }
    return added;
}

std::string Store::serialize_sync_locked(int64_t since_rev, int64_t rev,
                                         const std::string& generated_at,
                                         const std::string& estimates_at) {
    const bool is_delta = (since_rev > 0 && since_rev < rev);
    std::string out;
    out.reserve(is_delta ? 32768 : 2 * 1024 * 1024);

    out += "{\"format\":1,\"mode\":";
    out += is_delta ? "\"delta\"" : "\"full\"";
    out += ",\"revision\":";
    out += std::to_string(rev);
    out += ",\"generated_at\":";
    json::append_escaped_string(out, generated_at);
    out += ",\"estimates_at\":";
    json::append_escaped_string(out, estimates_at);

    // catalog: [id, name_cs, name_en, rating, level, factor, baits_array, added_day_or_null]
    out += ",\"catalog\":[";
    {
        const char* sql = is_delta
            ? "SELECT id, name_cs, name_en, rating, level, factor, baits_json, added_day "
              "FROM catalog WHERE revision > ?1 ORDER BY id;"
            : "SELECT id, name_cs, name_en, rating, level, factor, baits_json, added_day "
              "FROM catalog ORDER BY id;";
        Stmt s(db_, sql);
        if (is_delta) sqlite3_bind_int64(s.get(), 1, since_rev);
        bool first = true;
        while (sqlite3_step(s.get()) == SQLITE_ROW) {
            if (!first) out.push_back(',');
            first = false;
            out.push_back('[');
            out += std::to_string(sqlite3_column_int64(s.get(), 0));
            out.push_back(',');
            json::append_escaped_string(out, col_text(s.get(), 1));
            out.push_back(',');
            json::append_escaped_string(out, col_text(s.get(), 2));
            out.push_back(',');
            out += std::to_string(sqlite3_column_int(s.get(), 3));
            out.push_back(',');
            out += std::to_string(sqlite3_column_int(s.get(), 4));
            out.push_back(',');
            json::append_double(out, sqlite3_column_double(s.get(), 5));
            out.push_back(',');
            out += col_text(s.get(), 6);  // Already valid JSON array.
            out.push_back(',');
            if (sqlite3_column_type(s.get(), 7) == SQLITE_NULL) {
                out += "null";
            } else {
                json::append_escaped_string(out, col_text(s.get(), 7));
            }
            out.push_back(']');
        }
    }

    // estimates: [fish_id, low, high]
    out += "],\"estimates\":[";
    {
        const char* sql = is_delta
            ? "SELECT fish_id, low, high FROM estimates WHERE revision > ?1 ORDER BY fish_id;"
            : "SELECT fish_id, low, high FROM estimates ORDER BY fish_id;";
        Stmt s(db_, sql);
        if (is_delta) sqlite3_bind_int64(s.get(), 1, since_rev);
        bool first = true;
        while (sqlite3_step(s.get()) == SQLITE_ROW) {
            if (!first) out.push_back(',');
            first = false;
            out.push_back('[');
            out += std::to_string(sqlite3_column_int64(s.get(), 0));
            out.push_back(',');
            out += std::to_string(sqlite3_column_int64(s.get(), 1));
            out.push_back(',');
            out += std::to_string(sqlite3_column_int64(s.get(), 2));
            out.push_back(']');
        }
    }

    // wiki_days: [day, recorded_at]
    out += "],\"wiki_days\":[";
    {
        const char* sql = is_delta
            ? "SELECT day, recorded_at FROM wiki_days WHERE revision > ?1 ORDER BY day;"
            : "SELECT day, recorded_at FROM wiki_days ORDER BY day;";
        Stmt s(db_, sql);
        if (is_delta) sqlite3_bind_int64(s.get(), 1, since_rev);
        bool first = true;
        while (sqlite3_step(s.get()) == SQLITE_ROW) {
            if (!first) out.push_back(',');
            first = false;
            out.push_back('[');
            json::append_escaped_string(out, col_text(s.get(), 0));
            out.push_back(',');
            json::append_escaped_string(out, col_text(s.get(), 1));
            out.push_back(']');
        }
    }

    // observations: [fish_id, day, shiny, price, source, recorded_at]
    out += "],\"observations\":[";
    {
        const char* sql = is_delta
            ? "SELECT fish_id, day, shiny, price, source, recorded_at "
              "FROM observations WHERE revision > ?1 ORDER BY fish_id, day, shiny;"
            : "SELECT fish_id, day, shiny, price, source, recorded_at "
              "FROM observations ORDER BY fish_id, day, shiny;";
        Stmt s(db_, sql);
        if (is_delta) sqlite3_bind_int64(s.get(), 1, since_rev);
        bool first = true;
        while (sqlite3_step(s.get()) == SQLITE_ROW) {
            if (!first) out.push_back(',');
            first = false;
            out.push_back('[');
            out += std::to_string(sqlite3_column_int64(s.get(), 0));
            out.push_back(',');
            json::append_escaped_string(out, col_text(s.get(), 1));
            out.push_back(',');
            out += std::to_string(sqlite3_column_int(s.get(), 2));
            out.push_back(',');
            out += std::to_string(sqlite3_column_int64(s.get(), 3));
            out.push_back(',');
            json::append_escaped_string(out, col_text(s.get(), 4));
            out.push_back(',');
            json::append_escaped_string(out, col_text(s.get(), 5));
            out.push_back(']');
        }
    }

    out += "]}";
    return out;
}

void Store::publish() {
    std::lock_guard<std::mutex> lock(db_mutex_);
    publish_locked();
}

void Store::publish_locked() {
    auto state = std::make_shared<PublishedState>();
    state->revision = current_revision_locked();
    state->etag = "\"rev-" + std::to_string(state->revision) + "\"";
    state->estimates_at = get_meta_locked("estimates_at", "");
    state->generated_at = time_util::format_utc_stamp(time_util::now_epoch());

    {
        Stmt s(db_, "SELECT MAX(day), COUNT(*) FROM wiki_days;");
        if (sqlite3_step(s.get()) == SQLITE_ROW) {
            if (sqlite3_column_type(s.get(), 0) != SQLITE_NULL) {
                state->last_wiki_day = col_text(s.get(), 0);
            }
            state->wiki_days_count = sqlite3_column_int64(s.get(), 1);
        }
    }
    {
        Stmt s(db_, "SELECT COUNT(*) FROM catalog;");
        if (sqlite3_step(s.get()) == SQLITE_ROW) {
            state->catalog_count = sqlite3_column_int64(s.get(), 0);
        }
    }
    {
        Stmt s(db_, "SELECT COUNT(*) FROM observations;");
        if (sqlite3_step(s.get()) == SQLITE_ROW) {
            state->observations_count = sqlite3_column_int64(s.get(), 0);
        }
    }

    // Build pre-serialized + pre-gzipped ping payload.
    {
        std::string p;
        p.reserve(256);
        p += "{\"format\":1,\"ok\":true,\"revision\":";
        p += std::to_string(state->revision);
        p += ",\"last_wiki_day\":";
        json::append_escaped_string(p, state->last_wiki_day);
        p += ",\"estimates_at\":";
        json::append_escaped_string(p, state->estimates_at);
        p += ",\"catalog_count\":";
        p += std::to_string(state->catalog_count);
        p += ",\"wiki_days_count\":";
        p += std::to_string(state->wiki_days_count);
        p += ",\"observations_count\":";
        p += std::to_string(state->observations_count);
        p += ",\"generated_at\":";
        json::append_escaped_string(p, state->generated_at);
        p += "}";
        state->ping.gzip = gzip::compress(p);
        state->ping.raw = std::move(p);
    }

    // Build pre-serialized + pre-gzipped full sync payload.
    {
        std::string full = serialize_sync_locked(0, state->revision, state->generated_at, state->estimates_at);
        state->full.gzip = gzip::compress(full);
        state->full.raw = std::move(full);
    }

    // Pre-build incremental delta payloads for the last kMaxCachedDeltas revisions.
    int64_t first_delta = std::max<int64_t>(1, state->revision - kMaxCachedDeltas);
    for (int64_t since = first_delta; since < state->revision; ++since) {
        std::string delta = serialize_sync_locked(since, state->revision, state->generated_at, state->estimates_at);
        PrebuiltPayload payload;
        payload.gzip = gzip::compress(delta);
        payload.raw = std::move(delta);
        state->deltas.emplace(since, std::move(payload));
    }

    std::unique_lock<std::shared_mutex> pub_lock(publish_mutex_);
    published_ = std::move(state);
}

std::shared_ptr<const PublishedState> Store::published() const {
    std::shared_lock<std::shared_mutex> lock(publish_mutex_);
    return published_;
}

}  // namespace fishao
