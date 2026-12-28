#include "http_server.hpp"

#include "time_util.hpp"

#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <sys/epoll.h>
#include <sys/socket.h>
#include <sys/uio.h>
#include <unistd.h>

#include <algorithm>
#include <cctype>
#include <cerrno>
#include <chrono>
#include <cstring>
#include <iostream>
#include <memory>
#include <stdexcept>
#include <string_view>
#include <unordered_map>

namespace fishao {

namespace {

constexpr size_t kMaxRequestBytes = 8192;
constexpr int kMaxEpollEvents = 128;

int64_t steady_ms() {
    using namespace std::chrono;
    return duration_cast<milliseconds>(steady_clock::now().time_since_epoch()).count();
}

void set_nonblocking(int fd) {
    int flags = fcntl(fd, F_GETFL, 0);
    if (flags >= 0) {
        fcntl(fd, F_SETFL, flags | O_NONBLOCK);
    }
}

bool contains_ci(std::string_view haystack, std::string_view needle) {
    if (needle.empty() || haystack.size() < needle.size()) return false;
    for (size_t i = 0; i + needle.size() <= haystack.size(); ++i) {
        bool match = true;
        for (size_t j = 0; j < needle.size(); ++j) {
            if (std::tolower(static_cast<unsigned char>(haystack[i + j])) !=
                std::tolower(static_cast<unsigned char>(needle[j]))) {
                match = false;
                break;
            }
        }
        if (match) return true;
    }
    return false;
}

bool etag_matches(std::string_view if_none_match, std::string_view current_etag) {
    if (if_none_match.empty() || current_etag.empty()) return false;
    // Strip optional weak prefix W/ and compare tokens separated by commas.
    size_t pos = 0;
    while (pos < if_none_match.size()) {
        size_t comma = if_none_match.find(',', pos);
        std::string_view tok = (comma == std::string_view::npos)
            ? if_none_match.substr(pos)
            : if_none_match.substr(pos, comma - pos);
        while (!tok.empty() && (tok.front() == ' ' || tok.front() == '\t')) tok.remove_prefix(1);
        while (!tok.empty() && (tok.back() == ' ' || tok.back() == '\t')) tok.remove_suffix(1);
        if (tok.size() >= 2 && tok[0] == 'W' && tok[1] == '/') tok.remove_prefix(2);
        if (tok == "*" || tok == current_etag) return true;
        if (comma == std::string_view::npos) break;
        pos = comma + 1;
    }
    return false;
}

struct ParsedRequest {
    std::string method;
    std::string path;
    std::string query;
    bool keep_alive = true;
    bool accepts_gzip = false;
    std::string if_none_match;
    std::string cf_connecting_ip;
    std::string x_forwarded_for;
};

enum class ParseStatus {
    Incomplete,
    Complete,
    BadRequest,
    TooLarge,
};

ParseStatus parse_http_request(std::string_view buf, ParsedRequest& out, size_t& consumed) {
    auto header_end = buf.find("\r\n\r\n");
    if (header_end == std::string_view::npos) {
        if (buf.size() >= kMaxRequestBytes) return ParseStatus::TooLarge;
        return ParseStatus::Incomplete;
    }
    consumed = header_end + 4;
    std::string_view head = buf.substr(0, header_end);
    auto first_eol = head.find("\r\n");
    std::string_view req_line = (first_eol == std::string_view::npos) ? head : head.substr(0, first_eol);

    auto sp1 = req_line.find(' ');
    if (sp1 == std::string_view::npos) return ParseStatus::BadRequest;
    auto sp2 = req_line.find(' ', sp1 + 1);
    if (sp2 == std::string_view::npos) return ParseStatus::BadRequest;

    out.method = std::string(req_line.substr(0, sp1));
    std::string_view target = req_line.substr(sp1 + 1, sp2 - sp1 - 1);
    std::string_view version = req_line.substr(sp2 + 1);
    if (version != "HTTP/1.1" && version != "HTTP/1.0") return ParseStatus::BadRequest;
    out.keep_alive = (version == "HTTP/1.1");

    auto q = target.find('?');
    if (q == std::string_view::npos) {
        out.path = std::string(target);
        out.query.clear();
    } else {
        out.path = std::string(target.substr(0, q));
        out.query = std::string(target.substr(q + 1));
    }

    out.accepts_gzip = false;
    out.if_none_match.clear();
    out.cf_connecting_ip.clear();
    out.x_forwarded_for.clear();

    if (first_eol != std::string_view::npos) {
        size_t pos = first_eol + 2;
        while (pos < head.size()) {
            size_t eol = head.find("\r\n", pos);
            std::string_view line = (eol == std::string_view::npos)
                ? head.substr(pos)
                : head.substr(pos, eol - pos);
            auto colon = line.find(':');
            if (colon != std::string_view::npos) {
                std::string_view key = line.substr(0, colon);
                std::string_view val = line.substr(colon + 1);
                while (!val.empty() && (val.front() == ' ' || val.front() == '\t')) val.remove_prefix(1);
                while (!val.empty() && (val.back() == ' ' || val.back() == '\t')) val.remove_suffix(1);

                if (key.size() == 15 && contains_ci(key, "accept-encoding")) {
                    out.accepts_gzip = contains_ci(val, "gzip");
                } else if (key.size() == 13 && contains_ci(key, "if-none-match")) {
                    out.if_none_match = std::string(val);
                } else if (key.size() == 10 && contains_ci(key, "connection")) {
                    if (contains_ci(val, "close")) out.keep_alive = false;
                    else if (contains_ci(val, "keep-alive")) out.keep_alive = true;
                } else if (key.size() == 16 && contains_ci(key, "cf-connecting-ip")) {
                    out.cf_connecting_ip = std::string(val);
                } else if (key.size() == 15 && contains_ci(key, "x-forwarded-for")) {
                    auto comma = val.find(',');
                    std::string_view first = (comma == std::string_view::npos) ? val : val.substr(0, comma);
                    while (!first.empty() && (first.back() == ' ' || first.back() == '\t')) first.remove_suffix(1);
                    out.x_forwarded_for = std::string(first);
                }
            }
            if (eol == std::string_view::npos) break;
            pos = eol + 2;
        }
    }
    return ParseStatus::Complete;
}

int64_t parse_since_param(std::string_view query) {
    size_t pos = 0;
    while (pos < query.size()) {
        size_t amp = query.find('&', pos);
        std::string_view part = (amp == std::string_view::npos)
            ? query.substr(pos)
            : query.substr(pos, amp - pos);
        if (part.rfind("since=", 0) == 0) {
            std::string_view val = part.substr(6);
            if (val.empty() || val.size() > 18) return -1;
            int64_t num = 0;
            for (char c : val) {
                if (c < '0' || c > '9') return -1;
                num = num * 10 + (c - '0');
            }
            return num;
        }
        if (amp == std::string_view::npos) break;
        pos = amp + 1;
    }
    return -1;
}

bool is_loopback_ipv4(uint32_t net_order_ip) {
    return (ntohl(net_order_ip) & 0xFF000000u) == 0x7F000000u;
}

uint64_t fnv1a_64(std::string_view s) {
    uint64_t h = 14695981039346656037ULL;
    for (unsigned char c : s) {
        h ^= c;
        h *= 1099511628211ULL;
    }
    return h;
}

struct TokenBucket {
    double tokens = 0.0;
    int64_t last_ms = 0;
};

class RateLimiter {
public:
    RateLimiter(int per_min, int burst)
        : enabled_(per_min > 0),
          rate_per_ms_(static_cast<double>(per_min) / 60000.0),
          burst_(static_cast<double>(std::max(1, burst))) {}

    bool allow(uint64_t client_key, int64_t now_ms) {
        if (!enabled_) return true;
        if (buckets_.size() > 16384 && now_ms - last_cleanup_ms_ > 30000) {
            for (auto it = buckets_.begin(); it != buckets_.end();) {
                if (now_ms - it->second.last_ms > 120000) it = buckets_.erase(it);
                else ++it;
            }
            last_cleanup_ms_ = now_ms;
        }
        auto& b = buckets_[client_key];
        if (b.last_ms == 0) {
            b.tokens = burst_ - 1.0;
            b.last_ms = now_ms;
            return true;
        }
        double elapsed = static_cast<double>(std::max<int64_t>(0, now_ms - b.last_ms));
        b.tokens = std::min(burst_, b.tokens + elapsed * rate_per_ms_);
        b.last_ms = now_ms;
        if (b.tokens >= 1.0) {
            b.tokens -= 1.0;
            return true;
        }
        return false;
    }

private:
    bool enabled_;
    double rate_per_ms_;
    double burst_;
    int64_t last_cleanup_ms_ = 0;
    std::unordered_map<uint64_t, TokenBucket> buckets_;
};

struct Connection {
    int fd = -1;
    uint32_t peer_ip = 0;
    int64_t last_active_ms = 0;
    bool writing = false;
    bool keep_alive = true;

    std::string read_buf;
    std::string resp_headers;
    std::string owned_body;  // Only for tiny dynamic responses (/health, errors).
    // Zero-copy view into immutable PublishedState / PublishedPricing when serving /api/v1/*.
    std::shared_ptr<const PublishedState> pinned_state;
    std::shared_ptr<const PublishedPricing> pinned_pricing;
    const char* body_ptr = nullptr;
    size_t body_len = 0;
    size_t header_sent = 0;
    size_t body_sent = 0;

    void reset_response() {
        writing = false;
        resp_headers.clear();
        owned_body.clear();
        pinned_state.reset();
        pinned_pricing.reset();
        body_ptr = nullptr;
        body_len = 0;
        header_sent = 0;
        body_sent = 0;
    }
};

}  // namespace

HttpServer::HttpServer(Store& store, HttpServerConfig config)
    : store_(store),
      config_(std::move(config)),
      pricing_(config_.pricing_dir.empty()
                   ? nullptr
                   : std::make_unique<PricingConfigStore>(config_.pricing_dir)) {}

void HttpServer::reload_pricing() {
    if (pricing_) {
        pricing_->reload();
    }
}

HttpServer::~HttpServer() {
    stop();
}

int HttpServer::create_listen_socket(uint16_t port, bool reuse_port, uint16_t* actual_port) {
    int fd = ::socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (fd < 0) {
        throw std::runtime_error(std::string("socket() failed: ") + std::strerror(errno));
    }

    int one = 1;
    setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
    if (reuse_port) {
        setsockopt(fd, SOL_SOCKET, SO_REUSEPORT, &one, sizeof(one));
    }

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(port);
    if (inet_pton(AF_INET, config_.bind_address.c_str(), &addr.sin_addr) != 1) {
        ::close(fd);
        throw std::runtime_error("Invalid bind address: " + config_.bind_address);
    }

    if (::bind(fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) < 0) {
        int err = errno;
        ::close(fd);
        throw std::runtime_error("bind(" + config_.bind_address + ":" + std::to_string(port) +
                                 ") failed: " + std::strerror(err));
    }
    if (::listen(fd, 1024) < 0) {
        int err = errno;
        ::close(fd);
        throw std::runtime_error(std::string("listen() failed: ") + std::strerror(err));
    }

    if (actual_port) {
        sockaddr_in bound{};
        socklen_t len = sizeof(bound);
        if (::getsockname(fd, reinterpret_cast<sockaddr*>(&bound), &len) == 0) {
            *actual_port = ntohs(bound.sin_port);
        }
    }
    return fd;
}

void HttpServer::start() {
    if (running_.exchange(true)) return;
    started_at_ = time_util::now_epoch();

    int num_workers = std::max(1, config_.worker_threads);
    if (config_.port == 0) {
        // Ephemeral test port: bind once and run a single worker on that port.
        num_workers = 1;
    }

    uint16_t actual = config_.port;
    try {
        for (int i = 0; i < num_workers; ++i) {
            int fd = create_listen_socket(config_.port, num_workers > 1, i == 0 ? &actual : nullptr);
            listen_fds_.push_back(fd);
        }
    } catch (...) {
        for (int fd : listen_fds_) ::close(fd);
        listen_fds_.clear();
        running_.store(false);
        throw;
    }
    bound_port_.store(actual);

    for (int i = 0; i < num_workers; ++i) {
        workers_.emplace_back(&HttpServer::worker_loop, this, i, listen_fds_[static_cast<size_t>(i)]);
    }
}

void HttpServer::stop() {
    if (!running_.exchange(false)) return;
    for (auto& t : workers_) {
        if (t.joinable()) t.join();
    }
    workers_.clear();
    for (int fd : listen_fds_) {
        ::close(fd);
    }
    listen_fds_.clear();
}

void HttpServer::worker_loop(int worker_id, int listen_fd) {
    int ep = ::epoll_create1(EPOLL_CLOEXEC);
    if (ep < 0) return;

    epoll_event lev{};
    lev.events = EPOLLIN;
    lev.data.fd = listen_fd;
    ::epoll_ctl(ep, EPOLL_CTL_ADD, listen_fd, &lev);

    std::unordered_map<int, Connection> conns;
    RateLimiter limiter(config_.rate_limit_per_min, config_.rate_limit_burst);
    epoll_event events[kMaxEpollEvents];

    auto close_conn = [&](int fd) {
        ::epoll_ctl(ep, EPOLL_CTL_DEL, fd, nullptr);
        ::close(fd);
        conns.erase(fd);
    };

    auto set_events = [&](int fd, uint32_t ev) {
        epoll_event e{};
        e.events = ev;
        e.data.fd = fd;
        ::epoll_ctl(ep, EPOLL_CTL_MOD, fd, &e);
    };

    auto build_response = [&](Connection& c, const ParsedRequest& req, int64_t now_ms) {
        c.reset_response();
        c.keep_alive = req.keep_alive;
        c.writing = true;

        auto make_simple = [&](const char* status_line, const char* content_type,
                               std::string body, bool head_only, const char* extra_headers = "") {
            c.owned_body = std::move(body);
            c.body_ptr = head_only ? nullptr : c.owned_body.data();
            c.body_len = head_only ? 0 : c.owned_body.size();
            c.resp_headers.reserve(256);
            c.resp_headers += "HTTP/1.1 ";
            c.resp_headers += status_line;
            c.resp_headers += "\r\nContent-Type: ";
            c.resp_headers += content_type;
            c.resp_headers += "\r\nContent-Length: ";
            c.resp_headers += std::to_string(c.owned_body.size());
            c.resp_headers += "\r\nX-Content-Type-Options: nosniff\r\n";
            if (extra_headers && *extra_headers) c.resp_headers += extra_headers;
            c.resp_headers += c.keep_alive ? "Connection: keep-alive\r\n\r\n" : "Connection: close\r\n\r\n";
        };

        uint64_t client_key = static_cast<uint64_t>(c.peer_ip);
        if (config_.trust_proxy && is_loopback_ipv4(c.peer_ip)) {
            // Only honor proxy headers from a local reverse proxy / Cloudflare Tunnel.
            const std::string& forwarded = !req.cf_connecting_ip.empty()
                ? req.cf_connecting_ip
                : req.x_forwarded_for;
            if (!forwarded.empty()) {
                client_key = fnv1a_64(forwarded);
            }
        }

        if (!limiter.allow(client_key, now_ms)) {
            c.keep_alive = false;
            make_simple("429 Too Many Requests", "application/json; charset=utf-8",
                        "{\"error\":\"rate_limited\"}", req.method == "HEAD",
                        "Retry-After: 10\r\n");
            return;
        }

        const bool is_head = (req.method == "HEAD");
        if (req.method != "GET" && !is_head) {
            c.keep_alive = false;
            make_simple("405 Method Not Allowed", "application/json; charset=utf-8",
                        "{\"error\":\"method_not_allowed\"}", false,
                        "Allow: GET, HEAD\r\n");
            return;
        }

        auto state = store_.published();
        if (!state) {
            make_simple("503 Service Unavailable", "application/json; charset=utf-8",
                        "{\"error\":\"initializing\"}", is_head);
            return;
        }

        if (req.path == "/health") {
            int64_t uptime = std::max<int64_t>(0, time_util::now_epoch() - started_at_);
            std::string body = "{\"ok\":true,\"revision\":" + std::to_string(state->revision) +
                               ",\"last_wiki_day\":\"" + state->last_wiki_day +
                               "\",\"uptime_sec\":" + std::to_string(uptime) + "}";
            make_simple("200 OK", "application/json; charset=utf-8", std::move(body), is_head,
                        "Cache-Control: no-store\r\n");
            return;
        }

        auto send_not_modified = [&](const std::string& etag) {
            c.resp_headers.reserve(200);
            c.resp_headers += "HTTP/1.1 304 Not Modified\r\nETag: ";
            c.resp_headers += etag;
            c.resp_headers += "\r\nCache-Control: public, max-age=30\r\n"
                              "X-Content-Type-Options: nosniff\r\n";
            c.resp_headers += c.keep_alive ? "Connection: keep-alive\r\n\r\n" : "Connection: close\r\n\r\n";
        };

        auto send_cached = [&](const PrebuiltPayload& payload, const std::string& etag,
                               const char* cache_control) {
            const std::string& chosen = req.accepts_gzip ? payload.gzip : payload.raw;
            c.body_ptr = is_head ? nullptr : chosen.data();
            c.body_len = is_head ? 0 : chosen.size();

            c.resp_headers.reserve(300);
            c.resp_headers += "HTTP/1.1 200 OK\r\n"
                              "Content-Type: application/json; charset=utf-8\r\n"
                              "ETag: ";
            c.resp_headers += etag;
            c.resp_headers += "\r\nCache-Control: ";
            c.resp_headers += cache_control;
            c.resp_headers += "\r\nVary: Accept-Encoding\r\n"
                              "X-Content-Type-Options: nosniff\r\n";
            if (req.accepts_gzip) {
                c.resp_headers += "Content-Encoding: gzip\r\n";
            }
            c.resp_headers += "Content-Length: ";
            c.resp_headers += std::to_string(chosen.size());
            c.resp_headers += c.keep_alive ? "\r\nConnection: keep-alive\r\n\r\n"
                                           : "\r\nConnection: close\r\n\r\n";
        };

        if (req.path == "/api/v1/ping") {
            if (etag_matches(req.if_none_match, state->etag)) {
                send_not_modified(state->etag);
            } else {
                c.pinned_state = state;
                send_cached(state->ping, state->etag, "public, max-age=30");
            }
            return;
        }

        if (req.path == "/api/v1/sync") {
            int64_t since = parse_since_param(req.query);
            if ((since >= 0 && since == state->revision && state->revision > 0) ||
                etag_matches(req.if_none_match, state->etag)) {
                send_not_modified(state->etag);
                return;
            }
            c.pinned_state = state;
            if (since > 0 && since < state->revision) {
                auto it = state->deltas.find(since);
                if (it != state->deltas.end()) {
                    send_cached(it->second, state->etag, "public, max-age=60");
                    return;
                }
            }
            send_cached(state->full, state->etag, "public, max-age=60");
            return;
        }

        if (req.path == "/api/v1/custom-estimate" ||
            req.path == "/api/v1/bait-multipliers" ||
            req.path == "/api/v1/location-multipliers") {
            if (pricing_) {
                auto pricing_state = pricing_->published();
                const std::optional<CachedPricingDoc>* doc = nullptr;
                if (req.path == "/api/v1/custom-estimate") {
                    doc = &pricing_state->custom_estimate;
                } else if (req.path == "/api/v1/bait-multipliers") {
                    doc = &pricing_state->bait_multipliers;
                } else {
                    doc = &pricing_state->location_multipliers;
                }
                if (doc->has_value()) {
                    if (etag_matches(req.if_none_match, (*doc)->etag)) {
                        send_not_modified((*doc)->etag);
                    } else {
                        c.pinned_pricing = pricing_state;
                        send_cached((*doc)->payload, (*doc)->etag, "public, max-age=60");
                    }
                    return;
                }
            }
            make_simple("404 Not Found", "application/json; charset=utf-8",
                        "{\"error\":\"not_found\"}", is_head);
            return;
        }

        make_simple("404 Not Found", "application/json; charset=utf-8",
                    "{\"error\":\"not_found\"}", is_head);
    };

    auto try_write = [&](Connection& c, int64_t now_ms) -> bool {
        while (c.header_sent < c.resp_headers.size() || c.body_sent < c.body_len) {
            iovec iov[2];
            int iovcnt = 0;
            if (c.header_sent < c.resp_headers.size()) {
                iov[iovcnt].iov_base = const_cast<char*>(c.resp_headers.data() + c.header_sent);
                iov[iovcnt].iov_len = c.resp_headers.size() - c.header_sent;
                ++iovcnt;
            }
            if (c.body_sent < c.body_len && c.body_ptr != nullptr) {
                iov[iovcnt].iov_base = const_cast<char*>(c.body_ptr + c.body_sent);
                iov[iovcnt].iov_len = c.body_len - c.body_sent;
                ++iovcnt;
            }
            ssize_t n = ::writev(c.fd, iov, iovcnt);
            if (n > 0) {
                c.last_active_ms = now_ms;
                size_t written = static_cast<size_t>(n);
                size_t hdr_rem = c.resp_headers.size() - c.header_sent;
                if (written <= hdr_rem) {
                    c.header_sent += written;
                } else {
                    c.header_sent = c.resp_headers.size();
                    c.body_sent += (written - hdr_rem);
                }
            } else if (n < 0 && (errno == EAGAIN || errno == EWOULDBLOCK)) {
                return true;  // Wait for EPOLLOUT.
            } else if (n < 0 && errno == EINTR) {
                continue;
            } else {
                return false;  // Peer disconnected or socket error.
            }
        }
        // Full response written!
        bool keep = c.keep_alive;
        c.reset_response();
        if (!keep) return false;
        set_events(c.fd, EPOLLIN);
        return true;
    };

    int64_t last_sweep_ms = steady_ms();
    int64_t last_pricing_check_ms = last_sweep_ms;

    while (running_.load(std::memory_order_relaxed)) {
        int nfds = ::epoll_wait(ep, events, kMaxEpollEvents, 200);
        int64_t now_ms = steady_ms();

        for (int i = 0; i < nfds; ++i) {
            int fd = events[i].data.fd;
            uint32_t ev = events[i].events;

            if (fd == listen_fd) {
                while (true) {
                    sockaddr_in peer{};
                    socklen_t peer_len = sizeof(peer);
                    int cfd = ::accept4(listen_fd, reinterpret_cast<sockaddr*>(&peer), &peer_len,
                                        SOCK_NONBLOCK | SOCK_CLOEXEC);
                    if (cfd < 0) {
                        if (errno == EAGAIN || errno == EWOULDBLOCK) break;
                        if (errno == EINTR) continue;
                        break;
                    }
                    if (static_cast<int>(conns.size()) >= config_.max_connections_per_worker) {
                        ::close(cfd);
                        continue;
                    }
                    int one = 1;
                    setsockopt(cfd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
                    set_nonblocking(cfd);

                    Connection c;
                    c.fd = cfd;
                    c.peer_ip = peer.sin_addr.s_addr;
                    c.last_active_ms = now_ms;
                    conns.emplace(cfd, std::move(c));

                    epoll_event cev{};
                    cev.events = EPOLLIN;
                    cev.data.fd = cfd;
                    ::epoll_ctl(ep, EPOLL_CTL_ADD, cfd, &cev);
                }
                continue;
            }

            auto it = conns.find(fd);
            if (it == conns.end()) continue;
            Connection& c = it->second;

            if (ev & (EPOLLERR | EPOLLHUP)) {
                close_conn(fd);
                continue;
            }

            if ((ev & EPOLLIN) && !c.writing) {
                char tmp[2048];
                bool closed = false;
                while (c.read_buf.size() < kMaxRequestBytes) {
                    ssize_t n = ::recv(fd, tmp, std::min(sizeof(tmp), kMaxRequestBytes - c.read_buf.size()), 0);
                    if (n > 0) {
                        c.read_buf.append(tmp, static_cast<size_t>(n));
                        c.last_active_ms = now_ms;
                    } else if (n == 0) {
                        closed = true;
                        break;
                    } else if (errno == EAGAIN || errno == EWOULDBLOCK) {
                        break;
                    } else if (errno == EINTR) {
                        continue;
                    } else {
                        closed = true;
                        break;
                    }
                }
                if (closed && c.read_buf.empty()) {
                    close_conn(fd);
                    continue;
                }

                ParsedRequest req;
                size_t consumed = 0;
                ParseStatus st = parse_http_request(c.read_buf, req, consumed);
                if (st == ParseStatus::Complete) {
                    c.read_buf.erase(0, consumed);
                    total_requests_.fetch_add(1, std::memory_order_relaxed);
                    build_response(c, req, now_ms);
                    if (!try_write(c, now_ms)) {
                        close_conn(fd);
                        continue;
                    }
                    if (c.writing) {
                        set_events(fd, EPOLLOUT);
                    }
                } else if (st == ParseStatus::BadRequest || st == ParseStatus::TooLarge) {
                    c.reset_response();
                    c.keep_alive = false;
                    c.writing = true;
                    c.resp_headers = (st == ParseStatus::TooLarge)
                        ? "HTTP/1.1 431 Request Header Fields Too Large\r\nContent-Length: 0\r\nConnection: close\r\n\r\n"
                        : "HTTP/1.1 400 Bad Request\r\nContent-Length: 0\r\nConnection: close\r\n\r\n";
                    if (!try_write(c, now_ms)) {
                        close_conn(fd);
                        continue;
                    }
                    if (c.writing) set_events(fd, EPOLLOUT);
                } else if (closed) {
                    close_conn(fd);
                    continue;
                }
            } else if ((ev & EPOLLOUT) && c.writing) {
                if (!try_write(c, now_ms)) {
                    close_conn(fd);
                    continue;
                }
            }
        }

        // Periodic timeout sweep once per second.
        if (now_ms - last_sweep_ms >= 1000) {
            last_sweep_ms = now_ms;
            std::vector<int> expired;
            for (const auto& [cfd, c] : conns) {
                int64_t idle_ms = now_ms - c.last_active_ms;
                int64_t limit_ms = c.writing
                    ? static_cast<int64_t>(config_.write_timeout_sec) * 1000
                    : (c.read_buf.empty()
                           ? static_cast<int64_t>(config_.keepalive_timeout_sec) * 1000
                           : static_cast<int64_t>(config_.read_timeout_sec) * 1000);
                if (idle_ms > limit_ms) expired.push_back(cfd);
            }
            for (int cfd : expired) close_conn(cfd);
        }

        // Worker 0 periodically checks pricing JSON files for hot-reload without touching disk on the hot path.
        if (worker_id == 0 && pricing_ && config_.pricing_reload_interval_ms > 0 &&
            now_ms - last_pricing_check_ms >= config_.pricing_reload_interval_ms) {
            last_pricing_check_ms = now_ms;
            pricing_->reload_if_changed();
        }
    }

    for (auto& [cfd, _] : conns) {
        ::close(cfd);
    }
    ::close(ep);
}

}  // namespace fishao
