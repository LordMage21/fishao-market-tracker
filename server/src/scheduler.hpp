#pragma once

#include "store.hpp"

#include <atomic>
#include <condition_variable>
#include <mutex>
#include <string>
#include <thread>

namespace fishao {

struct SyncReport {
    bool catalog_checked = false;
    int catalog_added = 0;
    int catalog_updated = 0;
    bool wiki_updated = false;
    bool wiki_closed = false;
    bool estimates_updated = false;
    int tracker_added = 0;
    std::string summary;
};

class SyncScheduler {
public:
    explicit SyncScheduler(Store& store);
    ~SyncScheduler();

    SyncScheduler(const SyncScheduler&) = delete;
    SyncScheduler& operator=(const SyncScheduler&) = delete;

    /// Perform one full respectful upstream sync (catalog + wiki market + tracker).
    SyncReport sync_once(bool include_catalog = true, bool include_tracker = true);

    /// Start the daily UTC background scheduler thread.
    void start();
    /// Stop and join the scheduler thread.
    void stop();

private:
    void run_loop();
    void sync_catalog_locked_safe(SyncReport& report);

    Store& store_;
    std::atomic<bool> running_{false};
    std::mutex cv_mutex_;
    std::condition_variable cv_;
    std::thread worker_;
};

}  // namespace fishao
