#include "http_server.hpp"
#include "scheduler.hpp"
#include "store.hpp"
#include "time_util.hpp"

#include <curl/curl.h>

#include <atomic>
#include <csignal>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <string>
#include <thread>

namespace {

std::atomic<bool> g_stop{false};

void handle_signal(int /*sig*/) {
    g_stop.store(true);
}

void print_usage(const char* prog) {
    std::cout
        << "Usage: " << prog << " [options]\n"
        << "  --db <path>           SQLite database path (default: /var/lib/fishao-sync/fishao_server.sqlite3)\n"
        << "  --bind <ip>           Bind IPv4 address (default: 127.0.0.1)\n"
        << "  --port <port>         TCP listen port (default: 8080)\n"
        << "  --threads <n>         HTTP epoll worker threads (default: 4)\n"
        << "  --rate-limit <rpm>    Per-IP requests/min limit, 0=off (default: 120)\n"
        << "  --trust-proxy         Trust CF-Connecting-IP / X-Forwarded-For from loopback proxy\n"
        << "  --seed <backup.json>  Seed empty DB from a FISHAO JSON backup\n"
        << "  --meta-dir <dir>      Directory with fish_meta.json, fish_factors.json, fish_baits.json\n"
        << "  --pricing-dir <dir>   Directory with price_defaults.json, bait_multipliers.json,\n"
        << "                        location_multipliers.json and fish_exceptions.json\n"
        << "                        (default: <db-dir>/pricing)\n"
        << "  --sync-now            Run one upstream sync immediately on startup\n"
        << "  --sync-only           Run seed/sync and exit without starting the HTTP server\n"
        << "  --no-scheduler        Disable the background daily UTC sync scheduler\n"
        << "  --help                Show this help\n";
}

}  // namespace

int main(int argc, char** argv) {
    std::filesystem::path db_path = "/var/lib/fishao-sync/fishao_server.sqlite3";
    std::filesystem::path seed_path;
    std::filesystem::path meta_dir;
    fishao::HttpServerConfig http_cfg;
    bool sync_now = false;
    bool sync_only = false;
    bool enable_scheduler = true;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        auto need = [&](const char* flag) -> std::string {
            if (i + 1 >= argc) {
                std::cerr << "Missing value for " << flag << "\n";
                std::exit(2);
            }
            return argv[++i];
        };
        if (arg == "--db") db_path = need("--db");
        else if (arg == "--bind") http_cfg.bind_address = need("--bind");
        else if (arg == "--port") http_cfg.port = static_cast<uint16_t>(std::stoi(need("--port")));
        else if (arg == "--threads") http_cfg.worker_threads = std::stoi(need("--threads"));
        else if (arg == "--rate-limit") http_cfg.rate_limit_per_min = std::stoi(need("--rate-limit"));
        else if (arg == "--trust-proxy") http_cfg.trust_proxy = true;
        else if (arg == "--seed") seed_path = need("--seed");
        else if (arg == "--meta-dir") meta_dir = need("--meta-dir");
        else if (arg == "--pricing-dir") http_cfg.pricing_dir = need("--pricing-dir");
        else if (arg == "--sync-now") sync_now = true;
        else if (arg == "--sync-only") sync_only = true;
        else if (arg == "--no-scheduler") enable_scheduler = false;
        else if (arg == "--help" || arg == "-h") {
            print_usage(argv[0]);
            return 0;
        } else {
            std::cerr << "Unknown option: " << arg << "\n";
            print_usage(argv[0]);
            return 2;
        }
    }

    if (http_cfg.pricing_dir.empty()) {
        http_cfg.pricing_dir = db_path.parent_path() / "pricing";
    }

    std::signal(SIGPIPE, SIG_IGN);
    std::signal(SIGINT, handle_signal);
    std::signal(SIGTERM, handle_signal);

    if (curl_global_init(CURL_GLOBAL_DEFAULT) != 0) {
        std::cerr << "curl_global_init failed\n";
        return 1;
    }

    int exit_code = 0;
    try {
        fishao::Store store(db_path);

        if (!seed_path.empty()) {
            bool seeded = store.seed_from_backup(seed_path, meta_dir);
            if (seeded) {
                auto pub = store.published();
                std::cout << "[" << fishao::time_util::format_utc_stamp(fishao::time_util::now_epoch())
                          << "] Seeded database from " << seed_path << ": "
                          << pub->catalog_count << " fish, " << pub->wiki_days_count << " wiki days, "
                          << pub->observations_count << " observations (rev " << pub->revision << ").\n";
            } else {
                std::cout << "[" << fishao::time_util::format_utc_stamp(fishao::time_util::now_epoch())
                          << "] Database already populated (rev " << store.revision() << "), skipping seed.\n";
            }
        }

        fishao::SyncScheduler scheduler(store);
        if (sync_now || sync_only) {
            auto report = scheduler.sync_once(/*include_catalog=*/true, /*include_tracker=*/true);
            std::cout << "[" << fishao::time_util::format_utc_stamp(fishao::time_util::now_epoch())
                      << "] Sync complete: " << report.summary << "\n";
        }

        if (!sync_only) {
            fishao::HttpServer server(store, http_cfg);
            server.start();
            auto pub = store.published();
            std::cout << "[" << fishao::time_util::format_utc_stamp(fishao::time_util::now_epoch())
                      << "] fishao-sync-server listening on " << http_cfg.bind_address << ":"
                      << server.bound_port() << " with " << http_cfg.worker_threads
                      << " workers (rev=" << pub->revision
                      << ", full_gzip=" << pub->full.gzip.size() << " B).\n"
                      << std::flush;

            if (enable_scheduler) {
                scheduler.start();
            }

            while (!g_stop.load(std::memory_order_relaxed)) {
                std::this_thread::sleep_for(std::chrono::milliseconds(200));
            }

            std::cout << "[" << fishao::time_util::format_utc_stamp(fishao::time_util::now_epoch())
                      << "] Shutting down (served " << server.total_requests() << " requests)...\n";
            scheduler.stop();
            server.stop();
        }
    } catch (const std::exception& exc) {
        std::cerr << "Fatal error: " << exc.what() << "\n";
        exit_code = 1;
    }

    curl_global_cleanup();
    return exit_code;
}
