#pragma once

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <ctime>
#include <optional>
#include <stdexcept>
#include <string>
#include <string_view>

namespace fishao::time_util {

/// First market day where the wiki publishes within-rarity scaled prices directly.
inline constexpr std::string_view kRarityPriceStart = "2026-12-01";
/// First market day in Tracker's published archive.
inline constexpr std::string_view kTrackerHistoryStart = "2026-11-10";

inline std::tm utc_tm(std::time_t t) {
    std::tm tm{};
    gmtime_r(&t, &tm);
    return tm;
}

inline std::time_t now_epoch() {
    return std::time(nullptr);
}

inline std::string format_iso_day(const std::tm& tm) {
    char buf[64];
    std::snprintf(buf, sizeof(buf), "%04d-%02d-%02d",
                  tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday);
    return buf;
}

inline std::string format_utc_stamp(std::time_t t) {
    std::tm tm = utc_tm(t);
    char buf[96];
    std::snprintf(buf, sizeof(buf), "%04d-%02d-%02dT%02d:%02d:%02d+00:00",
                  tm.tm_year + 1900, tm.tm_mon + 1, tm.tm_mday,
                  tm.tm_hour, tm.tm_min, tm.tm_sec);
    return buf;
}

inline std::string today_utc_day(std::time_t now = now_epoch()) {
    return format_iso_day(utc_tm(now));
}

inline bool is_sunday_utc(std::time_t now = now_epoch()) {
    return utc_tm(now).tm_wday == 0;
}

/// Strictly parse YYYY-MM-DD and validate round-trip (rejects 2026-02-30, etc.).
inline std::optional<std::tm> parse_iso_day(std::string_view day) {
    if (day.size() != 10 || day[4] != '-' || day[7] != '-') return std::nullopt;
    for (size_t i : {0u, 1u, 2u, 3u, 5u, 6u, 8u, 9u}) {
        if (day[i] < '0' || day[i] > '9') return std::nullopt;
    }
    int y = std::stoi(std::string(day.substr(0, 4)));
    int m = std::stoi(std::string(day.substr(5, 2)));
    int d = std::stoi(std::string(day.substr(8, 2)));
    if (m < 1 || m > 12 || d < 1 || d > 31) return std::nullopt;

    std::tm tm{};
    tm.tm_year = y - 1900;
    tm.tm_mon = m - 1;
    tm.tm_mday = d;
    std::time_t epoch = timegm(&tm);
    if (epoch == -1) return std::nullopt;
    std::tm check = utc_tm(epoch);
    if (check.tm_year != y - 1900 || check.tm_mon != m - 1 || check.tm_mday != d) {
        return std::nullopt;
    }
    return check;
}

inline bool is_valid_trade_day(std::string_view day) {
    auto tm = parse_iso_day(day);
    return tm.has_value() && tm->tm_wday != 0;  // Market is closed on Sundays.
}

/// Parse an RFC 7231 / IMF-fixdate HTTP Date header into UTC epoch seconds.
inline std::optional<std::time_t> parse_http_date(std::string_view value) {
    // Example: "Wed, 16 Dec 2026 19:40:00 GMT"
    static constexpr const char* kMonths[12] = {
        "Jan", "Feb", "Mar", "Apr", "May", "Jun",
        "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"
    };
    // Trim leading/trailing whitespace.
    while (!value.empty() && (value.front() == ' ' || value.front() == '\t')) value.remove_prefix(1);
    while (!value.empty() && (value.back() == ' ' || value.back() == '\t' || value.back() == '\r')) {
        value.remove_suffix(1);
    }
    auto comma = value.find(',');
    if (comma == std::string_view::npos) return std::nullopt;
    value.remove_prefix(comma + 1);
    while (!value.empty() && value.front() == ' ') value.remove_prefix(1);

    int day = 0, year = 0, hour = 0, min = 0, sec = 0;
    char mon_str[4] = {};
    char tz_str[8] = {};
    std::string s(value);
    if (std::sscanf(s.c_str(), "%2d %3s %4d %2d:%2d:%2d %7s",
                    &day, mon_str, &year, &hour, &min, &sec, tz_str) != 7) {
        return std::nullopt;
    }
    if (std::string_view(tz_str) != "GMT" && std::string_view(tz_str) != "UTC") {
        return std::nullopt;
    }
    int mon = -1;
    for (int i = 0; i < 12; ++i) {
        if (std::string_view(mon_str) == kMonths[i]) {
            mon = i;
            break;
        }
    }
    if (mon < 0) return std::nullopt;

    std::tm tm{};
    tm.tm_year = year - 1900;
    tm.tm_mon = mon;
    tm.tm_mday = day;
    tm.tm_hour = hour;
    tm.tm_min = min;
    tm.tm_sec = sec;
    std::time_t epoch = timegm(&tm);
    if (epoch == -1) return std::nullopt;
    return epoch;
}

/// Half-up rounding matching Python's ``round_half_up`` in ``fishao_market/estimate.py``.
inline int64_t round_half_up(double value) {
    return static_cast<int64_t>(std::floor(value + 0.5 + 1e-12));
}

/// Apply the within-rarity multiplier to pre-2026-12-01 prices (matches ``scale_price``).
inline int64_t scale_price(int64_t price, double factor) {
    if (factor >= 1.0) return price;
    return round_half_up(static_cast<double>(price) / factor);
}

/// Parse JS integer literals including scientific notation like ``1e3``.
inline int64_t parse_js_int(std::string_view text) {
    auto e_pos = text.find('e');
    if (e_pos == std::string_view::npos) e_pos = text.find('E');
    if (e_pos == std::string_view::npos) {
        return std::stoll(std::string(text));
    }
    int64_t base = std::stoll(std::string(text.substr(0, e_pos)));
    int power = std::stoi(std::string(text.substr(e_pos + 1)));
    if (power < 0 || power > 12) throw std::runtime_error("Exponent out of range");
    int64_t mult = 1;
    for (int i = 0; i < power; ++i) mult *= 10;
    return base * mult;
}

}  // namespace fishao::time_util
