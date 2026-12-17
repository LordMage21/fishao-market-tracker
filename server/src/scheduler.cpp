#include "scheduler.hpp"

#include "time_util.hpp"
#include "upstream.hpp"

#include <chrono>
#include <iostream>
#include <set>
#include <sstream>

namespace fishao {

namespace {

void log_info(const std::string& msg) {
    std::cout << "[" << time_util::format_utc_stamp(time_util::now_epoch()) << "] [sync] "
              << msg << std::endl;
}

void log_warn(const std::string& msg) {
    std::cerr << "[" << time_util::format_utc_stamp(time_util::now_epoch()) << "] [sync][warn] "
              << msg << std::endl;
}

}  // namespace

SyncScheduler::SyncScheduler(Store& store) : store_(store) {}

SyncScheduler::~SyncScheduler() {
    stop();
}

void SyncScheduler::sync_catalog_locked_safe(SyncReport& report) {
    upstream::AssetCache cache{
        [this](const std::string& url) { return store_.load_source_asset(url); },
        [this](const std::string& url, const std::string& body) { store_.save_source_asset(url, body); },
        [this](const std::vector<std::string>& urls) { store_.keep_source_assets(urls); },
    };
    auto entries = upstream::fetch_catalog(&cache);
    std::string today = time_util::today_utc_day();
    auto [added, updated] = store_.apply_catalog(entries, today);
    report.catalog_checked = true;
    report.catalog_added += added;
    report.catalog_updated += updated;
    if (added > 0 || updated > 0) {
        log_info("Catalog updated: +" + std::to_string(added) + " new, " +
                 std::to_string(updated) + " refreshed.");
    }
}

SyncReport SyncScheduler::sync_once(bool include_catalog, bool include_tracker) {
    SyncReport report;
    std::ostringstream summary;

    // 1. Catalog check (1 request when wiki version is unchanged due to asset cache).
    if (include_catalog || store_.catalog_ids().empty()) {
        try {
            sync_catalog_locked_safe(report);
        } catch (const std::exception& exc) {
            log_warn(std::string("Catalog sync failed: ") + exc.what());
        }
    }

    // 2. Daily wiki market prices (Mon-Sat). If catalog changed, auto-sync catalog and retry once.
    if (time_util::is_sunday_utc()) {
        report.wiki_closed = true;
        log_info("Sunday UTC: wiki market is closed, skipping market fetch.");
    } else {
        auto expected = store_.catalog_ids();
        if (!expected.empty()) {
            try {
                auto snap = upstream::fetch_market(expected);
                report.wiki_updated = store_.apply_market_snapshot(snap);
                log_info(report.wiki_updated
                             ? ("Wiki market saved for " + snap.day + " (" +
                                std::to_string(snap.prices.size()) + " fish, rev " +
                                std::to_string(store_.revision()) + ").")
                             : ("Wiki market for " + snap.day + " already up to date."));
            } catch (const upstream::CatalogChangedError& exc) {
                log_info(std::string("Wiki catalog mismatch detected: ") + exc.what() +
                         " Refreshing catalog and retrying market once...");
                try {
                    sync_catalog_locked_safe(report);
                    auto refreshed_ids = store_.catalog_ids();
                    auto snap = upstream::fetch_market(refreshed_ids);
                    report.wiki_updated = store_.apply_market_snapshot(snap);
                    log_info("Wiki market saved after catalog refresh for " + snap.day +
                             " (rev " + std::to_string(store_.revision()) + ").");
                } catch (const upstream::MarketClosedError&) {
                    report.wiki_closed = true;
                    log_info("Wiki market is currently closed.");
                } catch (const std::exception& inner) {
                    log_warn(std::string("Wiki market retry failed: ") + inner.what());
                }
            } catch (const upstream::MarketClosedError&) {
                report.wiki_closed = true;
                log_info("Wiki market is currently closed.");
            } catch (const std::exception& exc) {
                log_warn(std::string("Wiki market fetch failed: ") + exc.what());
            }
        }
    }

    // 3. Optional Tracker estimates + daily archive (best-effort; never fails wiki prices).
    if (include_tracker) {
        auto expected = store_.catalog_ids();
        auto optional_ids = store_.catalog_added_ids();
        if (!expected.empty()) {
            try {
                auto est = upstream::fetch_estimates(expected, optional_ids);
                report.estimates_updated = store_.apply_estimates(est);
                if (report.estimates_updated) {
                    log_info("Tracker estimates updated (rev " + std::to_string(store_.revision()) + ").");
                }
            } catch (const std::exception& exc) {
                log_warn(std::string("Tracker estimates skipped: ") + exc.what());
            }

            try {
                auto archived = store_.tracker_archived_months();
                auto hist = upstream::fetch_tracker_history(expected, archived);
                report.tracker_added = store_.apply_tracker_history(hist);
                if (report.tracker_added > 0) {
                    log_info("Tracker history added " + std::to_string(report.tracker_added) +
                             " prices (rev " + std::to_string(store_.revision()) + ").");
                }
            } catch (const std::exception& exc) {
                log_warn(std::string("Tracker history skipped: ") + exc.what());
            }
        }
    }

    summary << "rev=" << store_.revision()
            << " catalog_added=" << report.catalog_added
            << " catalog_updated=" << report.catalog_updated
            << " wiki_updated=" << (report.wiki_updated ? "1" : "0")
            << " wiki_closed=" << (report.wiki_closed ? "1" : "0")
            << " estimates_updated=" << (report.estimates_updated ? "1" : "0")
            << " tracker_added=" << report.tracker_added;
    report.summary = summary.str();
    return report;
}

void SyncScheduler::start() {
    if (running_.exchange(true)) return;
    worker_ = std::thread(&SyncScheduler::run_loop, this);
}

void SyncScheduler::stop() {
    if (!running_.exchange(false)) return;
    cv_.notify_all();
    if (worker_.joinable()) {
        worker_.join();
    }
}

void SyncScheduler::run_loop() {
    // Respectful daily UTC schedule:
    // - On startup: if today (Mon-Sat) is missing from wiki_days, sync once immediately.
    // - Each day at 00:15 UTC: run full daily sync (catalog + wiki + tracker).
    // - If today's wiki snapshot is still missing (e.g. market opened slightly late),
    //   retry politely at 01:00, 02:00, 06:00 UTC.
    // - At 12:15 UTC: one midday wiki market check to pick up any intraday update.
    log_info("Daily UTC scheduler started.");

    std::string last_daily_run_day;
    std::string last_midday_run_day;
    std::set<int> retried_hours_today;
    std::string retry_day;

    auto today = time_util::today_utc_day();
    if (!time_util::is_sunday_utc() && !store_.has_wiki_day(today)) {
        log_info("Startup check: today (" + today + ") has no wiki snapshot yet; syncing now.");
        sync_once(/*include_catalog=*/true, /*include_tracker=*/true);
        last_daily_run_day = today;
    }

    while (running_.load(std::memory_order_relaxed)) {
        {
            std::unique_lock<std::mutex> lock(cv_mutex_);
            cv_.wait_for(lock, std::chrono::seconds(60),
                         [this]() { return !running_.load(std::memory_order_relaxed); });
        }
        if (!running_.load(std::memory_order_relaxed)) break;

        std::time_t now = time_util::now_epoch();
        std::tm tm = time_util::utc_tm(now);
        std::string day = time_util::format_iso_day(tm);
        if (day != retry_day) {
            retry_day = day;
            retried_hours_today.clear();
        }

        // Primary daily run after 00:15 UTC.
        if (last_daily_run_day != day && (tm.tm_hour > 0 || tm.tm_min >= 15)) {
            last_daily_run_day = day;
            sync_once(/*include_catalog=*/true, /*include_tracker=*/true);
            continue;
        }

        if (tm.tm_wday == 0) continue;  // Sunday: market is closed.

        // Polite retry slots if today's wiki snapshot is still missing.
        if (!store_.has_wiki_day(day)) {
            if ((tm.tm_hour == 1 || tm.tm_hour == 2 || tm.tm_hour == 6) &&
                tm.tm_min >= 5 && !retried_hours_today.count(tm.tm_hour)) {
                retried_hours_today.insert(tm.tm_hour);
                log_info("Retrying today's missing wiki snapshot at " + std::to_string(tm.tm_hour) + ":05 UTC.");
                sync_once(/*include_catalog=*/false, /*include_tracker=*/false);
                continue;
            }
        }

        // Single midday check at 12:15 UTC for intraday price corrections.
        if (last_midday_run_day != day && (tm.tm_hour > 12 || (tm.tm_hour == 12 && tm.tm_min >= 15))) {
            last_midday_run_day = day;
            sync_once(/*include_catalog=*/false, /*include_tracker=*/false);
        }
    }

    log_info("Daily UTC scheduler stopped.");
}

}  // namespace fishao
