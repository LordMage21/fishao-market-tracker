#pragma once

#include <sqlite3.h>

#include <cstdint>
#include <filesystem>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <set>
#include <shared_mutex>
#include <string>
#include <tuple>
#include <unordered_map>
#include <utility>
#include <vector>

namespace fishao {

struct CatalogEntry {
    int64_t id = 0;
    std::string name_cs;
    std::string name_en;
    int rating = 1;
    int level = 0;
    double factor = 1.0;
    std::vector<std::string> baits;
    std::optional<std::string> added_day;
};

struct EstimateEntry {
    int64_t fish_id = 0;
    int64_t low = 0;
    int64_t high = 0;
};

struct MarketSnapshot {
    std::string day;
    std::string recorded_at;
    // fish_id -> (regular, shiny)
    std::map<int64_t, std::pair<int64_t, int64_t>> prices;
};

struct EstimatesSnapshot {
    std::string recorded_at;
    // fish_id -> (low, high)
    std::map<int64_t, std::pair<int64_t, int64_t>> prices;
};

struct TrackerHistorySnapshot {
    std::string recorded_at;
    // (fish_id, day) -> regular price
    std::map<std::pair<int64_t, std::string>, int64_t> prices;
    std::vector<std::string> archived_months;
};

struct PrebuiltPayload {
    std::string raw;
    std::string gzip;
};

/// Immutable snapshot served lock-free on the HTTP hot path.
struct PublishedState {
    int64_t revision = 0;
    std::string etag;  // e.g. "\"rev-1\""
    std::string last_wiki_day;
    std::string estimates_at;
    std::string generated_at;
    int64_t catalog_count = 0;
    int64_t wiki_days_count = 0;
    int64_t observations_count = 0;

    PrebuiltPayload ping;
    PrebuiltPayload full;
    // Prebuilt incremental deltas keyed by client's ``since`` revision.
    std::unordered_map<int64_t, PrebuiltPayload> deltas;
};

class Store {
public:
    static constexpr int64_t kMaxPrice = 1000000000LL;
    static constexpr int64_t kMaxCachedDeltas = 30;

    explicit Store(const std::filesystem::path& db_path);
    ~Store();

    Store(const Store&) = delete;
    Store& operator=(const Store&) = delete;

    /// Seed the database from a FISHAO JSON backup + bundled metadata JSON directory.
    /// Idempotent: if the catalog is already non-empty, returns false without modifying data.
    bool seed_from_backup(const std::filesystem::path& backup_path,
                          const std::filesystem::path& meta_dir);

    /// Current catalog fish IDs.
    std::set<int64_t> catalog_ids();
    /// Fish IDs that have an explicit ``added_day`` (optional for Tracker estimates).
    std::set<int64_t> catalog_added_ids();
    /// Archived closed Tracker months (YYYY-MM).
    std::set<std::string> tracker_archived_months();
    /// Latest recorded wiki day (YYYY-MM-DD), or empty if none.
    std::string last_wiki_day();
    bool has_wiki_day(const std::string& day);

    /// Source asset cache (immutable SvelteKit chunks keyed by exact URL).
    std::optional<std::string> load_source_asset(const std::string& url);
    void save_source_asset(const std::string& url, const std::string& body);
    void keep_source_assets(const std::vector<std::string>& urls);

    /// Apply a verified daily wiki market snapshot. Returns true if revision changed.
    bool apply_market_snapshot(const MarketSnapshot& snapshot);

    /// Apply catalog additions and/or metadata/name updates.
    /// Returns (added_count, updated_count).
    std::pair<int, int> apply_catalog(const std::vector<CatalogEntry>& entries,
                                      const std::string& added_day);

    /// Apply Tracker estimates snapshot. Returns true if any estimate changed.
    bool apply_estimates(const EstimatesSnapshot& snapshot);

    /// Apply Tracker daily history without overwriting existing rows.
    /// Returns number of inserted observations.
    int apply_tracker_history(const TrackerHistorySnapshot& snapshot);

    /// Rebuild the immutable RAM cache from SQLite and swap it in atomically.
    void publish();

    /// Lock-minimized read of the current published HTTP cache.
    std::shared_ptr<const PublishedState> published() const;

    /// Current revision number.
    int64_t revision();

private:
    void exec_sql(const char* sql);
    void init_schema();
    std::string get_meta_locked(const std::string& key, const std::string& def = "");
    void set_meta_locked(const std::string& key, const std::string& value);
    int64_t current_revision_locked();
    int64_t bump_revision_locked();
    void publish_locked();
    std::string serialize_sync_locked(int64_t since_rev, int64_t rev,
                                      const std::string& generated_at,
                                      const std::string& estimates_at);

    std::filesystem::path db_path_;
    sqlite3* db_ = nullptr;
    mutable std::mutex db_mutex_;
    mutable std::shared_mutex publish_mutex_;
    std::shared_ptr<const PublishedState> published_;
};

}  // namespace fishao
