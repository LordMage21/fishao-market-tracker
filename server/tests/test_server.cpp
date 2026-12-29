#include "gzip_util.hpp"
#include "http_server.hpp"
#include "json.hpp"
#include "pricing_config.hpp"
#include "store.hpp"
#include "time_util.hpp"
#include "upstream.hpp"

#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>

#include <cassert>
#include <chrono>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

namespace {

#define EXPECT(cond)                                                                         \
    do {                                                                                     \
        if (!(cond)) {                                                                       \
            std::cerr << "FAIL " << __FILE__ << ":" << __LINE__ << ": " #cond << std::endl; \
            std::exit(1);                                                                    \
        }                                                                                    \
    } while (0)

struct RawHttpReply {
    int status = 0;
    std::string headers;
    std::string body;
};

RawHttpReply http_request(uint16_t port, const std::string& raw_req) {
    int fd = ::socket(AF_INET, SOCK_STREAM, 0);
    EXPECT(fd >= 0);

    timeval tv{};
    tv.tv_sec = 5;
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    sockaddr_in addr{};
    addr.sin_family = AF_INET;
    addr.sin_port = htons(port);
    inet_pton(AF_INET, "127.0.0.1", &addr.sin_addr);
    EXPECT(::connect(fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) == 0);

    size_t sent = 0;
    while (sent < raw_req.size()) {
        ssize_t n = ::send(fd, raw_req.data() + sent, raw_req.size() - sent, 0);
        EXPECT(n > 0);
        sent += static_cast<size_t>(n);
    }

    std::string resp;
    char buf[4096];
    while (true) {
        ssize_t n = ::recv(fd, buf, sizeof(buf), 0);
        if (n <= 0) break;
        resp.append(buf, static_cast<size_t>(n));
    }
    ::close(fd);

    auto sep = resp.find("\r\n\r\n");
    EXPECT(sep != std::string::npos);
    RawHttpReply out;
    out.headers = resp.substr(0, sep);
    out.body = resp.substr(sep + 4);
    auto sp1 = out.headers.find(' ');
    EXPECT(sp1 != std::string::npos);
    out.status = std::stoi(out.headers.substr(sp1 + 1, 3));
    return out;
}

void test_json_and_gzip() {
    auto v = fishao::json::parse(R"({"a":1,"b":"Pira\u0148a","c":[true,null,0.25]})");
    EXPECT(v.is_object());
    EXPECT(v.find("a")->as_int() == 1);
    EXPECT(v.find("b")->as_string() == "Piraňa");
    EXPECT(v.find("c")->as_array().size() == 3);

    std::string raw = fishao::json::dump(v);
    std::string gz = fishao::gzip::compress(raw);
    std::string back = fishao::gzip::decompress(gz);
    EXPECT(back == raw);
}

void test_time_and_scaling() {
    EXPECT(fishao::time_util::is_valid_trade_day("2026-12-16"));   // Wednesday
    EXPECT(!fishao::time_util::is_valid_trade_day("2026-12-13"));  // Sunday
    EXPECT(!fishao::time_util::is_valid_trade_day("2026-02-30"));  // Invalid calendar day

    auto dt = fishao::time_util::parse_http_date("Wed, 16 Dec 2026 19:40:00 GMT");
    EXPECT(dt.has_value());
    EXPECT(fishao::time_util::today_utc_day(*dt) == "2026-12-16");

    EXPECT(fishao::time_util::parse_js_int("1e3") == 1000);
    EXPECT(fishao::time_util::scale_price(10, 0.01) == 1000);
    EXPECT(fishao::time_util::round_half_up(2.5) == 3);
}

void test_upstream_parsers() {
    std::string html =
        R"(<h1>Fish market prices</h1> <span class="pill up">Open</span>)"
        R"(<script>kit.start(app, el, {data:{prices:{"14":{price:8,shiny:25,change:-22},"1000":{price:59,shiny:178,change:null}}}});</script>)";
    auto prices = fishao::upstream::parse_market_html(html, {14, 1000});
    EXPECT(prices.size() == 2);
    EXPECT(prices[14].first == 8 && prices[14].second == 25);
    EXPECT(prices[1000].first == 59 && prices[1000].second == 178);

    // Closed market throws MarketClosedError.
    bool closed_thrown = false;
    try {
        fishao::upstream::parse_market_html(
            R"(<h1>Market</h1><span class="pill down">Closed</span>)", {14});
    } catch (const fishao::upstream::MarketClosedError&) {
        closed_thrown = true;
    }
    EXPECT(closed_thrown);

    // Catalog mismatch throws CatalogChangedError.
    bool changed_thrown = false;
    try {
        fishao::upstream::parse_market_html(html, {14});
    } catch (const fishao::upstream::CatalogChangedError& exc) {
        changed_thrown = (exc.extra == 1 && exc.missing == 0);
    }
    EXPECT(changed_thrown);

    // Estimates parser.
    auto est = fishao::upstream::parse_estimates_js(
        "window.FISHAO_ESTIMATED_PRICES = {14:{min:8,max:20},1e3:{min:216,max:540}};",
        {14, 1000});
    EXPECT(est[1000].first == 216 && est[1000].second == 540);

    // Catalog parser (including Lucky Raft level 100 -> 0).
    std::string fish_js =
        "fish:[{id:14,name:`Piranha`,rating:4,factor:1,locs:[2,10],baits:[`fish`,`insects`]},"
        "{id:1000,name:`Greenland Shark`,rating:5,factor:.01,locs:[7],baits:[`monster`]}],"
        "locations:[{id:2,name:`Pond`,lock:null},{id:7,name:`Sea`,lock:{level:20}},"
        "{id:10,name:`Raft`,lock:{level:100}}]";
    std::string cs_js = R"(JSON.parse(`{"0":{"name":"Piraňa"},"1":{"name":"Žralok"}}`))";
    auto cat = fishao::upstream::parse_catalog_assets(fish_js, cs_js);
    EXPECT(cat.size() == 2);
    EXPECT(cat[0].id == 14 && cat[0].name_cs == "Piraňa" && cat[0].level == 0 && cat[0].baits.size() == 2);
    EXPECT(cat[1].id == 1000 && cat[1].name_cs == "Žralok" && cat[1].level == 20 && cat[1].factor == 0.01);
}

void test_store_deltas_and_http_server() {
    auto tmp_dir = std::filesystem::temp_directory_path() /
                   ("fishao_sync_test_" + std::to_string(getpid()));
    std::filesystem::remove_all(tmp_dir);
    std::filesystem::create_directories(tmp_dir);

    auto db_path = tmp_dir / "server.sqlite3";
    auto seed_path = tmp_dir / "seed.json";
    auto meta_dir = tmp_dir / "meta";
    std::filesystem::create_directories(meta_dir);

    {
        std::ofstream(meta_dir / "fish_meta.json") << R"({"format":1,"fish":{"14":[4,0],"15":[5,10]}})";
        std::ofstream(meta_dir / "fish_factors.json") << R"({"format":1,"fish":{"15":0.2}})";
        std::ofstream(meta_dir / "fish_baits.json") << R"({"format":1,"fish":{"14":["fish"],"15":["lures"]}})";
        std::ofstream(seed_path) << R"({
            "format": 2,
            "catalog": [[14, "Piraňa", "Piranha"], [15, "Žralok", "Shark"]],
            "estimates": [[14, 8, 20], [15, 100, 250]],
            "wiki_days": [["2026-12-15", "2026-12-15T12:00:00+00:00"]],
            "observations": [
                [14, "2026-12-15", 0, 12, "wiki", "2026-12-15T12:00:00+00:00"],
                [14, "2026-12-15", 1, 36, "wiki", "2026-12-15T12:00:00+00:00"],
                [15, "2026-12-15", 0, 150, "wiki", "2026-12-15T12:00:00+00:00"],
                [15, "2026-12-15", 1, 450, "wiki", "2026-12-15T12:00:00+00:00"],
                [14, "2026-12-14", 0, 11, "tracker", "2026-12-15T12:00:00+00:00"],
                [14, "2026-12-12", 0, 99, "manual", "2026-12-15T12:00:00+00:00"]
            ],
            "settings": {
                "estimates_at": "2026-12-15T12:00:00+00:00"
            }
        })";
    }

    fishao::Store store(db_path);
    EXPECT(store.seed_from_backup(seed_path, meta_dir));
    EXPECT(!store.seed_from_backup(seed_path, meta_dir));  // Idempotent!
    EXPECT(store.revision() == 1);
    EXPECT(store.published()->observations_count == 5);  // Personal manual entry excluded!

    // Apply next day's market snapshot -> revision becomes 2.
    fishao::MarketSnapshot snap;
    snap.day = "2026-12-16";
    snap.recorded_at = "2026-12-16T08:30:00+00:00";
    snap.prices = {{14, {15, 45}}, {15, {180, 540}}};
    EXPECT(store.apply_market_snapshot(snap));
    EXPECT(store.revision() == 2);
    // Applying identical snapshot does not bump revision.
    EXPECT(!store.apply_market_snapshot(snap));
    EXPECT(store.revision() == 2);

    // Start live HTTP server on ephemeral localhost port.
    fishao::HttpServerConfig cfg;
    cfg.bind_address = "127.0.0.1";
    cfg.port = 0;
    cfg.worker_threads = 1;
    cfg.rate_limit_per_min = 0;  // Disable for unit test burst.
    fishao::HttpServer server(store, cfg);
    server.start();
    uint16_t port = server.bound_port();
    EXPECT(port > 0);

    // 1. /health
    auto h = http_request(port, "GET /health HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n");
    EXPECT(h.status == 200);
    EXPECT(fishao::json::parse(h.body).find("revision")->as_int() == 2);

    // 2. /api/v1/ping (gzipped)
    auto p = http_request(port,
        "GET /api/v1/ping HTTP/1.1\r\nHost: localhost\r\nAccept-Encoding: gzip\r\nConnection: close\r\n\r\n");
    EXPECT(p.status == 200);
    EXPECT(p.headers.find("Content-Encoding: gzip") != std::string::npos);
    auto p_json = fishao::json::parse(fishao::gzip::decompress(p.body));
    EXPECT(p_json.find("revision")->as_int() == 2);
    EXPECT(p_json.find("last_wiki_day")->as_string() == "2026-12-16");

    // 3. /api/v1/sync?since=2 -> 304 Not Modified
    auto nm = http_request(port,
        "GET /api/v1/sync?since=2 HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n");
    EXPECT(nm.status == 304);
    EXPECT(nm.body.empty());

    // 4. /api/v1/sync?since=1 -> incremental delta (only 2026-12-16's 4 observations!)
    auto d = http_request(port,
        "GET /api/v1/sync?since=1 HTTP/1.1\r\nHost: localhost\r\nAccept-Encoding: gzip\r\nConnection: close\r\n\r\n");
    EXPECT(d.status == 200);
    auto d_json = fishao::json::parse(fishao::gzip::decompress(d.body));
    EXPECT(d_json.find("mode")->as_string() == "delta");
    EXPECT(d_json.find("catalog")->as_array().empty());
    EXPECT(d_json.find("wiki_days")->as_array().size() == 1);
    EXPECT(d_json.find("observations")->as_array().size() == 4);

    // 5. /api/v1/sync -> full snapshot (all 9 observations)
    auto full = http_request(port,
        "GET /api/v1/sync HTTP/1.1\r\nHost: localhost\r\nAccept-Encoding: gzip\r\nConnection: close\r\n\r\n");
    EXPECT(full.status == 200);
    auto full_json = fishao::json::parse(fishao::gzip::decompress(full.body));
    EXPECT(full_json.find("mode")->as_string() == "full");
    EXPECT(full_json.find("catalog")->as_array().size() == 2);
    EXPECT(full_json.find("observations")->as_array().size() == 9);

    // 6. POST rejected with 405
    auto post = http_request(port,
        "POST /api/v1/sync HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n");
    EXPECT(post.status == 405);

    server.stop();

    // 7. Trusted local proxy rate limiting uses CF-Connecting-IP per client.
    fishao::HttpServerConfig proxy_cfg;
    proxy_cfg.bind_address = "127.0.0.1";
    proxy_cfg.port = 0;
    proxy_cfg.worker_threads = 1;
    proxy_cfg.rate_limit_per_min = 60;
    proxy_cfg.rate_limit_burst = 1;
    proxy_cfg.trust_proxy = true;
    fishao::HttpServer proxy_server(store, proxy_cfg);
    proxy_server.start();
    uint16_t proxy_port = proxy_server.bound_port();
    EXPECT(proxy_port > 0);

    auto cf_a1 = http_request(proxy_port,
        "GET /health HTTP/1.1\r\nHost: localhost\r\nCF-Connecting-IP: 203.0.113.10\r\nConnection: close\r\n\r\n");
    auto cf_a2 = http_request(proxy_port,
        "GET /health HTTP/1.1\r\nHost: localhost\r\nCF-Connecting-IP: 203.0.113.10\r\nConnection: close\r\n\r\n");
    auto cf_b1 = http_request(proxy_port,
        "GET /health HTTP/1.1\r\nHost: localhost\r\nCF-Connecting-IP: 2001:db8::42\r\nConnection: close\r\n\r\n");
    EXPECT(cf_a1.status == 200);
    EXPECT(cf_a2.status == 429);
    EXPECT(cf_b1.status == 200);

    proxy_server.stop();
    std::filesystem::remove_all(tmp_dir);
}

void test_pricing_config_endpoints_and_hot_reload() {
    auto tmp_dir = std::filesystem::temp_directory_path() /
                   ("fishao_pricing_test_" + std::to_string(getpid()));
    std::filesystem::remove_all(tmp_dir);
    auto pricing_dir = tmp_dir / "pricing";
    std::filesystem::create_directories(pricing_dir);

    auto db_path = tmp_dir / "server.sqlite3";
    auto price_path = pricing_dir / "price_defaults.json";
    auto bait_path = pricing_dir / "bait_multipliers.json";
    auto loc_path = pricing_dir / "location_multipliers.json";
    auto exc_path = pricing_dir / "fish_exceptions.json";

    {
        std::ofstream(price_path) << R"({
            "format": 1,
            "kind": "fishao-market-price-defaults",
            "note": "Initial test formula",
            "global": 0.95,
            "base": [6, 16, 42, 125, 410],
            "level_step": 40,
            "range_low": 0.8,
            "range_high": 1.35,
            "shiny_factor": 3.0,
            "stats_from": "2026-12-14"
        })";
        std::ofstream(bait_path) << R"({
            "format": 1,
            "kind": "fishao-market-bait-multipliers",
            "factors": {"monster": 2.5, "shark": 1.25}
        })";
        std::ofstream(loc_path) << R"({
            "format": 1,
            "kind": "fishao-market-location-multipliers",
            "locations": [
                {"id": 1, "name": "Laketown", "factor": 1.0},
                {"id": 9, "name": "Thombani Town", "factor": 2.9}
            ]
        })";
        std::ofstream(exc_path) << R"({
            "format": 2,
            "kind": "fishao-market-exceptions",
            "exceptions": {
                "184": {"location_factor": 2.2, "effective_from": "2026-12-19", "description": "Server rule"}
            }
        })";
    }

    fishao::Store store(db_path);
    fishao::HttpServerConfig cfg;
    cfg.bind_address = "127.0.0.1";
    cfg.port = 0;
    cfg.worker_threads = 1;
    cfg.rate_limit_per_min = 0;
    cfg.pricing_dir = pricing_dir;
    cfg.pricing_reload_interval_ms = 50;

    fishao::HttpServer server(store, cfg);
    server.start();
    uint16_t port = server.bound_port();
    EXPECT(port > 0);

    // 1. GET /api/v1/pricing (combined, gzipped + ETag + 304)
    auto response = http_request(port,
        "GET /api/v1/pricing HTTP/1.1\r\nHost: localhost\r\nAccept-Encoding: gzip\r\nConnection: close\r\n\r\n");
    EXPECT(response.status == 200);
    EXPECT(response.headers.find("Content-Encoding: gzip") != std::string::npos);
    auto payload = fishao::json::parse(fishao::gzip::decompress(response.body));
    EXPECT(payload.find("kind")->as_string() == "fishao-market-pricing");
    EXPECT(payload.find("price_defaults")->find("kind")->as_string() == "fishao-market-price-defaults");
    EXPECT(payload.find("price_defaults")->find("global")->as_double() == 0.95);
    EXPECT(payload.find("price_defaults")->find("stats_from")->as_string() == "2026-12-14");
    EXPECT(payload.find("bait_multipliers")->find("factors")->find("monster")->as_double() == 2.5);
    EXPECT(payload.find("location_multipliers")->find("locations")->as_array().size() == 2);
    EXPECT(payload.find("exceptions")->find("exceptions")->find("184")->find("location_factor")->as_double() == 2.2);
    EXPECT(payload.find("exceptions")->find("exceptions")->find("184")->find("effective_from")->as_string() == "2026-12-19");

    auto etag_pos = response.headers.find("ETag: ");
    EXPECT(etag_pos != std::string::npos);
    auto etag_end = response.headers.find("\r\n", etag_pos);
    std::string etag = response.headers.substr(etag_pos + 6, etag_end - (etag_pos + 6));
    auto not_modified = http_request(port,
        "GET /api/v1/pricing HTTP/1.1\r\nHost: localhost\r\nIf-None-Match: " +
        etag + "\r\nConnection: close\r\n\r\n");
    EXPECT(not_modified.status == 304);
    EXPECT(not_modified.body.empty());

    // 2. Invalid edit keeps serving the last valid section.
    {
        std::ofstream(price_path) << R"({"format":1,"kind":"fishao-market-price-defaults","global":-5})";
        std::ofstream(exc_path) << R"({"format":2,"kind":"fishao-market-exceptions","exceptions":{"184":{"effective_from":"19.12.2026"}}})";
    }
    server.reload_pricing();
    auto still_valid = http_request(port,
        "GET /api/v1/pricing HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n");
    EXPECT(still_valid.status == 200);
    auto still_json = fishao::json::parse(still_valid.body);
    EXPECT(still_json.find("price_defaults")->find("global")->as_double() == 0.95);
    EXPECT(still_json.find("exceptions")->find("exceptions")->find("184")->find("effective_from")->as_string() == "2026-12-19");

    // 3. Valid edit reloads cleanly and changes ETag.
    {
        std::ofstream(price_path) << R"({
            "format": 1,
            "kind": "fishao-market-price-defaults",
            "global": 0.85,
            "base": [5, 15, 40, 120, 400],
            "level_step": 40,
            "range_low": 0.75,
            "range_high": 1.25,
            "shiny_factor": 3.0,
            "stats_from": null
        })";
    }
    server.reload_pricing();
    auto updated = http_request(port,
        "GET /api/v1/pricing HTTP/1.1\r\nHost: localhost\r\nIf-None-Match: " +
        etag + "\r\nConnection: close\r\n\r\n");
    EXPECT(updated.status == 200);
    auto updated_json = fishao::json::parse(updated.body);
    EXPECT(updated_json.find("price_defaults")->find("global")->as_double() == 0.85);
    EXPECT(updated_json.find("price_defaults")->find("stats_from")->is_null());

    // 4. Removed file drops only its section; the rest stays online.
    std::filesystem::remove(bait_path);
    server.reload_pricing();
    auto without_bait = http_request(port,
        "GET /api/v1/pricing HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n");
    EXPECT(without_bait.status == 200);
    auto without_json = fishao::json::parse(without_bait.body);
    EXPECT(without_json.find("bait_multipliers") == nullptr);
    EXPECT(without_json.find("price_defaults") != nullptr);
    EXPECT(without_json.find("exceptions") != nullptr);

    // 5. Compatibility: an older pricing directory without fish_exceptions.json
    // still serves the remaining sections (clients keep their current exception layer).
    std::filesystem::remove(exc_path);
    server.reload_pricing();
    auto without_exceptions = http_request(port,
        "GET /api/v1/pricing HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n");
    EXPECT(without_exceptions.status == 200);
    auto without_exc_json = fishao::json::parse(without_exceptions.body);
    EXPECT(without_exc_json.find("exceptions") == nullptr);
    EXPECT(without_exc_json.find("price_defaults") != nullptr);

    server.stop();
    std::filesystem::remove_all(tmp_dir);
}

}  // namespace

int main() {
    test_json_and_gzip();
    test_time_and_scaling();
    test_upstream_parsers();
    test_store_deltas_and_http_server();
    test_pricing_config_endpoints_and_hot_reload();
    std::cout << "ALL SERVER TESTS PASSED" << std::endl;
    return 0;
}
