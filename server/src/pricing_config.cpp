#include "pricing_config.hpp"

#include "gzip_util.hpp"
#include "json.hpp"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <set>
#include <stdexcept>
#include <string_view>

namespace fishao {

namespace {

uint64_t fnv1a_64(std::string_view s) {
    uint64_t h = 14695981039346656037ULL;
    for (unsigned char c : s) {
        h ^= c;
        h *= 1099511628211ULL;
    }
    return h;
}

std::string make_etag(std::string_view prefix, std::string_view body) {
    char hex[17];
    std::snprintf(hex, sizeof(hex), "%016llx",
                  static_cast<unsigned long long>(fnv1a_64(body)));
    std::string out;
    out.reserve(prefix.size() + 20);
    out.push_back('"');
    out.append(prefix);
    out.push_back('-');
    out.append(hex);
    out.push_back('"');
    return out;
}

double require_positive_number(const json::Value* val, const char* name) {
    if (!val || !val->is_number()) {
        throw std::runtime_error(std::string(name) + " must be a number");
    }
    double num = val->as_double();
    if (!std::isfinite(num) || num <= 0.0) {
        throw std::runtime_error(std::string(name) + " must be positive");
    }
    return num;
}

int64_t require_int(const json::Value* val, const char* name) {
    if (!val || !val->is_int()) {
        throw std::runtime_error(std::string(name) + " must be an integer");
    }
    return val->as_int();
}

bool is_non_blank(std::string_view text) {
    for (unsigned char c : text) {
        if (c > ' ') return true;
    }
    return false;
}

std::string trim_copy(std::string_view text) {
    size_t start = 0;
    size_t end = text.size();
    while (start < end && static_cast<unsigned char>(text[start]) <= ' ') ++start;
    while (end > start && static_cast<unsigned char>(text[end - 1]) <= ' ') --end;
    return std::string(text.substr(start, end - start));
}

void check_envelope(const json::Value& doc, int expected_format,
                    std::string_view expected_kind,
                    const std::set<std::string>& allowed_keys,
                    const char* label) {
    if (!doc.is_object()) {
        throw std::runtime_error(std::string(label) + " JSON must be an object");
    }
    const auto& obj = doc.as_object();
    for (const auto& [k, _] : obj) {
        if (allowed_keys.find(k) == allowed_keys.end()) {
            throw std::runtime_error(std::string("Unknown field in ") + label + ": " + k);
        }
    }
    const auto* fmt = doc.find("format");
    if (!fmt || !fmt->is_int() || fmt->as_int() != expected_format) {
        throw std::runtime_error(std::string("Unsupported ") + label + " format");
    }
    const auto* kind = doc.find("kind");
    if (!kind || !kind->is_string() || kind->as_string() != expected_kind) {
        throw std::runtime_error(std::string("Unexpected ") + label + " kind");
    }
    const auto* note = doc.find("note");
    if (note != nullptr && (!note->is_string() || note->as_string().size() > 300)) {
        throw std::runtime_error(std::string("Invalid note in ") + label);
    }
}

bool valid_iso_date(std::string_view text) {
    if (text.size() != 10 || text[4] != '-' || text[7] != '-') return false;
    for (size_t i = 0; i < text.size(); ++i) {
        if (i == 4 || i == 7) continue;
        if (text[i] < '0' || text[i] > '9') return false;
    }
    int year = std::atoi(std::string(text.substr(0, 4)).c_str());
    int month = std::atoi(std::string(text.substr(5, 2)).c_str());
    int day = std::atoi(std::string(text.substr(8, 2)).c_str());
    if (year < 1 || month < 1 || month > 12 || day < 1) return false;
    static constexpr int kDays[] = {31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31};
    int limit = kDays[month - 1];
    bool leap = (year % 4 == 0 && year % 100 != 0) || (year % 400 == 0);
    if (month == 2 && leap) limit = 29;
    return day <= limit;
}

std::string canonicalize_price_defaults(const json::Value& doc) {
    static const std::set<std::string> kAllowed = {
        "format", "kind", "note", "global", "base", "level_step",
        "range_low", "range_high", "shiny_factor", "stats_from",
    };
    check_envelope(doc, 1, "fishao-market-price-defaults", kAllowed, "price defaults");

    double global_v = require_positive_number(doc.find("global"), "global");
    double level_step = require_positive_number(doc.find("level_step"), "level_step");
    double range_low = require_positive_number(doc.find("range_low"), "range_low");
    double range_high = require_positive_number(doc.find("range_high"), "range_high");
    if (range_high < range_low) {
        throw std::runtime_error("range_high must be >= range_low");
    }
    double shiny_factor = require_positive_number(doc.find("shiny_factor"), "shiny_factor");
    if (shiny_factor < 1.0) {
        throw std::runtime_error("shiny_factor must be >= 1");
    }

    const auto* base_val = doc.find("base");
    if (!base_val || !base_val->is_array() || base_val->as_array().size() != 5) {
        throw std::runtime_error("base must be an array of 5 positive numbers");
    }
    double bases[5];
    for (size_t i = 0; i < 5; ++i) {
        bases[i] = require_positive_number(&base_val->as_array()[i], "base entry");
    }

    std::string stats_from;
    const auto* stats_val = doc.find("stats_from");
    if (stats_val != nullptr && !stats_val->is_null()) {
        if (!stats_val->is_string() || !valid_iso_date(stats_val->as_string())) {
            throw std::runtime_error("Invalid default statistics start");
        }
        stats_from = stats_val->as_string();
    }

    std::string out;
    out.reserve(320);
    out += "{\"format\":1,\"kind\":\"fishao-market-price-defaults\",\"global\":";
    json::append_double(out, global_v);
    out += ",\"base\":[";
    for (size_t i = 0; i < 5; ++i) {
        if (i > 0) out.push_back(',');
        json::append_double(out, bases[i]);
    }
    out += "],\"level_step\":";
    json::append_double(out, level_step);
    out += ",\"range_low\":";
    json::append_double(out, range_low);
    out += ",\"range_high\":";
    json::append_double(out, range_high);
    out += ",\"shiny_factor\":";
    json::append_double(out, shiny_factor);
    out += ",\"stats_from\":";
    if (stats_from.empty()) {
        out += "null";
    } else {
        json::append_escaped_string(out, stats_from);
    }
    out.push_back('}');
    return out;
}

std::string canonicalize_bait_multipliers(const json::Value& doc) {
    static const std::set<std::string> kAllowed = {
        "format", "kind", "note", "factors",
    };
    check_envelope(doc, 1, "fishao-market-bait-multipliers", kAllowed, "bait multipliers");

    const auto* factors_val = doc.find("factors");
    if (!factors_val || !factors_val->is_object()) {
        throw std::runtime_error("factors must be an object");
    }

    std::string out;
    out.reserve(256);
    out += "{\"format\":1,\"kind\":\"fishao-market-bait-multipliers\",\"factors\":{";
    bool first = true;
    for (const auto& [key, value] : factors_val->as_object()) {
        if (key.empty() || key.size() > 40 || !is_non_blank(key)) {
            throw std::runtime_error("Invalid bait multiplier key");
        }
        double factor = require_positive_number(&value, "bait multiplier");
        if (!first) out.push_back(',');
        first = false;
        json::append_escaped_string(out, key);
        out.push_back(':');
        json::append_double(out, factor);
    }
    out += "}}";
    return out;
}

std::string canonicalize_location_multipliers(const json::Value& doc) {
    static const std::set<std::string> kAllowed = {
        "format", "kind", "note", "locations",
    };
    check_envelope(doc, 1, "fishao-market-location-multipliers", kAllowed,
                   "location multipliers");

    const auto* locs_val = doc.find("locations");
    if (!locs_val || !locs_val->is_array() || locs_val->as_array().empty()) {
        throw std::runtime_error("locations must be a non-empty array");
    }

    std::set<int64_t> seen_ids;
    std::string out;
    out.reserve(2048);
    out += "{\"format\":1,\"kind\":\"fishao-market-location-multipliers\",\"locations\":[";
    bool first = true;
    for (const auto& entry : locs_val->as_array()) {
        if (!entry.is_object()) {
            throw std::runtime_error("Location entry must be an object");
        }
        int64_t loc_id = require_int(entry.find("id"), "location id");
        if (loc_id <= 0 || !seen_ids.insert(loc_id).second) {
            throw std::runtime_error("Invalid or duplicate location id");
        }
        const auto* name_val = entry.find("name");
        if (!name_val || !name_val->is_string() || name_val->as_string().empty() ||
            name_val->as_string().size() > 80 || !is_non_blank(name_val->as_string())) {
            throw std::runtime_error("Invalid location name");
        }
        double factor = require_positive_number(entry.find("factor"), "location factor");

        if (!first) out.push_back(',');
        first = false;
        out += "{\"id\":";
        out += std::to_string(loc_id);
        out += ",\"name\":";
        json::append_escaped_string(out, name_val->as_string());
        out += ",\"factor\":";
        json::append_double(out, factor);
        out.push_back('}');
    }
    out += "]}";
    return out;
}

std::string read_bounded_file(const std::filesystem::path& path, size_t max_bytes) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        throw std::runtime_error("Failed to open " + path.string());
    }
    std::string content;
    char buf[4096];
    while (in) {
        in.read(buf, sizeof(buf));
        std::streamsize n = in.gcount();
        if (n > 0) {
            if (content.size() + static_cast<size_t>(n) > max_bytes) {
                throw std::runtime_error("Pricing JSON exceeds size limit: " + path.string());
            }
            content.append(buf, static_cast<size_t>(n));
        }
    }
    return content;
}

}  // namespace

PricingConfigStore::PricingConfigStore(std::filesystem::path pricing_dir)
    : dir_(std::move(pricing_dir)),
      slots_{{
          {"price_defaults.json", "pd", Kind::PriceDefaults, {}, std::nullopt},
          {"bait_multipliers.json", "bm", Kind::BaitMultipliers, {}, std::nullopt},
          {"location_multipliers.json", "lm", Kind::LocationMultipliers, {}, std::nullopt},
      }},
      published_(std::make_shared<PublishedPricing>()) {
    reload();
}

PricingConfigStore::FileStamp PricingConfigStore::stat_file(const std::filesystem::path& path) {
    FileStamp st;
    std::error_code ec;
    if (!std::filesystem::is_regular_file(path, ec) || ec) {
        return st;
    }
    st.exists = true;
    st.size = std::filesystem::file_size(path, ec);
    if (ec) {
        st.exists = false;
        return st;
    }
    st.mtime = std::filesystem::last_write_time(path, ec);
    if (ec) {
        st.exists = false;
        return st;
    }
    return st;
}

std::string PricingConfigStore::validate_and_canonicalize(Kind kind, const std::string& raw) {
    auto doc = json::parse(raw);
    switch (kind) {
        case Kind::PriceDefaults:
            return canonicalize_price_defaults(doc);
        case Kind::BaitMultipliers:
            return canonicalize_bait_multipliers(doc);
        case Kind::LocationMultipliers:
            return canonicalize_location_multipliers(doc);
    }
    throw std::runtime_error("Unknown pricing document kind");
}

bool PricingConfigStore::refresh_slot_locked(Slot& slot, bool force) {
    if (dir_.empty()) return false;
    const auto path = dir_ / slot.filename;
    const FileStamp current = stat_file(path);
    if (!force && current == slot.stamp) {
        return false;
    }
    slot.stamp = current;
    if (!current.exists) {
        if (slot.cached.has_value()) {
            slot.cached.reset();
            return true;
        }
        return false;
    }
    try {
        std::string raw = read_bounded_file(path, kMaxFileBytes);
        std::string canonical = validate_and_canonicalize(slot.kind, raw);
        std::string etag = make_etag(slot.etag_prefix, canonical);
        if (slot.cached.has_value() && slot.cached->etag == etag &&
            slot.cached->payload.raw == canonical) {
            return false;
        }
        CachedPricingDoc next;
        next.etag = std::move(etag);
        next.payload.gzip = gzip::compress(canonical);
        next.payload.raw = std::move(canonical);
        slot.cached = std::move(next);
        return true;
    } catch (const std::exception& exc) {
        // Keep serving the last valid snapshot if the operator left a syntax
        // or validation error while editing the file on disk.
        std::cerr << "[pricing] Ignoring invalid " << path.string() << ": " << exc.what() << "\n";
        return false;
    }
}

bool PricingConfigStore::publish_locked() {
    static constexpr const char* kSectionNames[] = {
        "price_defaults", "bait_multipliers", "location_multipliers",
    };
    std::string combined = "{\"format\":1,\"kind\":\"fishao-market-pricing\"";
    bool any = false;
    for (size_t i = 0; i < slots_.size(); ++i) {
        if (!slots_[i].cached.has_value()) continue;
        combined += ",\"";
        combined += kSectionNames[i];
        combined += "\":";
        combined += slots_[i].cached->payload.raw;
        any = true;
    }
    if (!any) {
        std::unique_lock<std::shared_mutex> lock(publish_mutex_);
        if (!published_->combined.has_value()) return false;
        published_ = std::make_shared<PublishedPricing>();
        return true;
    }
    combined.push_back('}');
    std::string etag = make_etag("pr", combined);

    std::unique_lock<std::shared_mutex> lock(publish_mutex_);
    if (published_->combined.has_value() &&
        published_->combined->etag == etag &&
        published_->combined->payload.raw == combined) {
        return false;
    }
    auto next = std::make_shared<PublishedPricing>();
    CachedPricingDoc doc;
    doc.etag = std::move(etag);
    doc.payload.raw = std::move(combined);
    doc.payload.gzip = gzip::compress(doc.payload.raw);
    next->combined = std::move(doc);
    published_ = std::move(next);
    return true;
}

void PricingConfigStore::reload() {
    std::lock_guard<std::mutex> lock(io_mutex_);
    for (auto& slot : slots_) {
        refresh_slot_locked(slot, /*force=*/true);
    }
    publish_locked();
}

bool PricingConfigStore::reload_if_changed() {
    if (dir_.empty()) return false;
    std::lock_guard<std::mutex> lock(io_mutex_);
    bool changed = false;
    for (auto& slot : slots_) {
        changed |= refresh_slot_locked(slot, /*force=*/false);
    }
    if (!changed) return false;
    return publish_locked();
}

std::shared_ptr<const PublishedPricing> PricingConfigStore::published() const {
    std::shared_lock<std::shared_mutex> lock(publish_mutex_);
    return published_;
}

}  // namespace fishao
