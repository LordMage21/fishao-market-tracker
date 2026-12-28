#pragma once

#include "store.hpp"

#include <array>
#include <chrono>
#include <cstddef>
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

/// Immutable snapshot of the combined server pricing document served from RAM.
struct PublishedPricing {
    std::optional<CachedPricingDoc> combined;
};

/// Loads, validates, pre-gzips and hot-reloads the four source-of-truth JSON
/// files from ``fishao_market`` (seeded into ``pricing_dir`` on deploy):
///   - ``price_defaults.json``       -> ``price_defaults`` section
///   - ``bait_multipliers.json``     -> ``bait_multipliers`` section
///   - ``location_multipliers.json`` -> ``location_multipliers`` section
///   - ``fish_exceptions.json``      -> ``exceptions`` section
///
/// All valid sections are combined into one ``GET /api/v1/pricing`` document.
/// Invalid edits on disk log a warning and keep serving the last valid snapshot.
class PricingConfigStore {
public:
    static constexpr size_t kMaxFileBytes = 1024 * 1024;  // 1 MiB safety bound

    explicit PricingConfigStore(std::filesystem::path pricing_dir);

    /// Force an immediate check & load of all four pricing source files.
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

    enum class Kind {
        PriceDefaults,
        BaitMultipliers,
        LocationMultipliers,
        Exceptions,
    };

    struct Slot {
        std::string filename;
        std::string etag_prefix;
        Kind kind;
        FileStamp stamp;
        std::optional<CachedPricingDoc> cached;
    };

    static FileStamp stat_file(const std::filesystem::path& path);
    static std::string validate_and_canonicalize(Kind kind, const std::string& raw);
    bool refresh_slot_locked(Slot& slot, bool force);
    bool publish_locked();

    std::filesystem::path dir_;
    mutable std::mutex io_mutex_;
    std::array<Slot, 4> slots_;
    mutable std::shared_mutex publish_mutex_;
    std::shared_ptr<const PublishedPricing> published_;
};

}  // namespace fishao
