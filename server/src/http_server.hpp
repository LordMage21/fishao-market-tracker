#pragma once

#include "pricing_config.hpp"
#include "store.hpp"

#include <atomic>
#include <cstdint>
#include <filesystem>
#include <memory>
#include <string>
#include <thread>
#include <vector>

namespace fishao {

struct HttpServerConfig {
    std::string bind_address = "127.0.0.1";
    uint16_t port = 8080;
    int worker_threads = 4;
    int max_connections_per_worker = 512;
    int rate_limit_per_min = 120;  // 0 disables rate limiting
    int rate_limit_burst = 40;
    int read_timeout_sec = 5;
    int write_timeout_sec = 15;
    int keepalive_timeout_sec = 10;
    bool trust_proxy = false;  // Honor CF-Connecting-IP / X-Forwarded-For from loopback peers.
    std::filesystem::path pricing_dir;  // Directory with price_defaults/bait/location/exceptions JSONs.
    int pricing_reload_interval_ms = 2000;  // Hot-reload poll cadence for pricing JSON files.
};

class HttpServer {
public:
    HttpServer(Store& store, HttpServerConfig config);
    ~HttpServer();

    HttpServer(const HttpServer&) = delete;
    HttpServer& operator=(const HttpServer&) = delete;

    /// Bind sockets and start epoll worker threads.
    void start();
    /// Signal workers to stop and join all threads cleanly.
    void stop();

    /// Actual listening port (useful when config.port == 0 in tests).
    uint16_t bound_port() const { return bound_port_.load(); }
    uint64_t total_requests() const { return total_requests_.load(); }
    /// Force an immediate reload of pricing JSON documents from disk.
    void reload_pricing();

private:
    int create_listen_socket(uint16_t port, bool reuse_port, uint16_t* actual_port);
    void worker_loop(int worker_id, int listen_fd);

    Store& store_;
    HttpServerConfig config_;
    std::unique_ptr<PricingConfigStore> pricing_;
    std::atomic<bool> running_{false};
    std::atomic<uint16_t> bound_port_{0};
    std::atomic<uint64_t> total_requests_{0};
    int64_t started_at_ = 0;
    std::vector<int> listen_fds_;
    std::vector<std::thread> workers_;
};

}  // namespace fishao
