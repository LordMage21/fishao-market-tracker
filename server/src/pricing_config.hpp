#pragma once

#include "store.hpp"

#include <chrono>
#include <cstdint>
#include <filesystem>
#include <memory>
#include <mutex>
#include <optional>
#include <shared_mutex>
#include <string>

namespace fishao {

struct CachedPricingDoc {
    PrebuiltPayload payload;
    std::string etag;
};

/// Immutable snapshot of the three standalone pricing JSON documents served from RAM.
struct PublishedPricing {
    std::optional<CachedPricingDoc> custom_estimate;
    std::optional<CachedPricingDoc> bait_multipliers;
    std::optional<CachedPricingDoc> location_multipliers;
};

/// Loads, validates, pre-gzips and hot-reloads standalone pricing JSON files from disk.
///
/// The three files live independently in ``pricing_dir``:
///   - ``custom_estimate.json``      -> GET /api/v1/custom-estimate
///   - ``bait_multipliers.json``     -> GET /api/v1/bait-multipliers
///   - ``location_multipliers.json`` -> GET /api/v1/location-multipliers
///
/// Invalid edits on disk log a warning and keep serving the last valid snapshot.
class PricingConfigStore {
public:
    static constexpr size_t kMaxFileBytes = 1024 * 1024;  // 1 MiB safety bound

    explicit PricingConfigStore(std::filesystem::path pricing_dir);

    /// Force an immediate check & load of all three pricing files.
    void reload();

    /// Reload any file whose mtime or size changed since the last check.
    /// Returns true if the published snapshot changed.
    bool reload_if_changed();

    /// Lock-minimized read of the current published pricing cache.
    std::shared_ptr<const PublishedPricing> published() const;

    const std::filesystem::path& dir() const { return dir_; }

private:
    struct FileStamp {
        bool exists = false;
        uintmax_t size = 0;
        std::filesystem::file_time_type mtime{};

        bool operator==(const FileStamp& other) const = default;
    };

    struct Slot {
        std::string filename;
        std::string etag_prefix;
        FileStamp stamp;
        std::optional<CachedPricingDoc> cached;
    };

    enum class Kind {
        CustomEstimate,
        BaitMultipliers,
        LocationMultipliers,
    };

    static FileStamp stat_file(const std::filesystem::path& path);
    static std::string validate_and_canonicalize(Kind kind, const std::string& raw);
    bool refresh_slot_locked(Slot& slot, Kind kind, bool force);
    void publish_locked();

    std::filesystem::path dir_;
    mutable std::mutex io_mutex_;
    Slot custom_slot_;
    Slot bait_slot_;
    Slot location_slot_;

    mutable std::shared_mutex publish_mutex_;
    std::shared_ptr<const PublishedPricing> published_;
};

}  // namespace fishao
