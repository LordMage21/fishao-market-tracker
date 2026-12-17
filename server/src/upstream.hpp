#pragma once

#include "store.hpp"

#include <cstdint>
#include <functional>
#include <map>
#include <optional>
#include <set>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

namespace fishao::upstream {

inline constexpr const char* kWikiBase = "https://www.fishao.net";
inline constexpr const char* kMarketUrl = "https://www.fishao.net/wiki/market";
inline constexpr const char* kCatalogUrl = "https://www.fishao.net/wiki/fish?lang=cz";
inline constexpr const char* kTrackerUrl = "https://fishao-tracker.cz/";
inline constexpr const char* kTrackerDailyBase =
    "https://firestore.googleapis.com/v1/projects/fishao-fun/databases/"
    "(default)/documents/fishao_market_daily";
inline constexpr size_t kMaxResponseBytes = 4 * 1024 * 1024;

class SourceError : public std::runtime_error {
public:
    using std::runtime_error::runtime_error;
};

class MarketClosedError : public SourceError {
public:
    MarketClosedError() : SourceError("The market is closed today.") {}
};

class CatalogChangedError : public SourceError {
public:
    size_t missing;
    size_t extra;
    CatalogChangedError(size_t m, size_t e)
        : SourceError("Catalog does not match upstream (" + std::to_string(m) +
                      " missing, " + std::to_string(e) + " extra)."),
          missing(m),
          extra(e) {}
};

class HttpStatusError : public SourceError {
public:
    long status;
    HttpStatusError(long code, const std::string& msg) : SourceError(msg), status(code) {}
};

struct HttpResponse {
    long status = 0;
    std::string body;
    std::string date_header;
    int age = 0;
    std::string effective_url;
};

struct AssetCache {
    std::function<std::optional<std::string>(const std::string&)> load;
    std::function<void(const std::string&, const std::string&)> save;
    std::function<void(const std::vector<std::string>&)> prune;
};

/// Perform one HTTPS GET with browser headers, gzip support, and a strict 4 MB size limit.
HttpResponse http_get(const std::string& url, bool immutable = false);

/// Pure parsers (unit-testable without network).
std::map<int64_t, std::pair<int64_t, int64_t>> parse_market_html(
    const std::string& html, const std::set<int64_t>& expected_ids);

std::map<int64_t, std::pair<int64_t, int64_t>> parse_estimates_js(
    const std::string& script,
    const std::set<int64_t>& expected_ids,
    const std::set<int64_t>& optional_ids = {});

std::vector<CatalogEntry> parse_catalog_assets(const std::string& fish_js,
                                               const std::string& cs_js);

struct TrackerRow {
    int64_t fish_id;
    std::string day;
    int64_t price;
};

std::vector<TrackerRow> parse_tracker_month_json(const std::string& body,
                                                 const std::string& start_day,
                                                 const std::string& end_day);

/// Live upstream fetchers.
MarketSnapshot fetch_market(const std::set<int64_t>& expected_ids);
std::vector<CatalogEntry> fetch_catalog(const AssetCache* cache = nullptr);
EstimatesSnapshot fetch_estimates(const std::set<int64_t>& expected_ids,
                                  const std::set<int64_t>& optional_ids = {});
TrackerHistorySnapshot fetch_tracker_history(const std::set<int64_t>& expected_ids,
                                             const std::set<std::string>& archived_months = {});

}  // namespace fishao::upstream
