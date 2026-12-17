#include "upstream.hpp"

#include "gzip_util.hpp"
#include "json.hpp"
#include "time_util.hpp"

#include <curl/curl.h>

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <regex>
#include <sstream>

namespace fishao::upstream {

namespace {

std::string to_lower(std::string s) {
    for (char& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

std::string trim(std::string_view sv) {
    while (!sv.empty() && std::isspace(static_cast<unsigned char>(sv.front()))) sv.remove_prefix(1);
    while (!sv.empty() && std::isspace(static_cast<unsigned char>(sv.back()))) sv.remove_suffix(1);
    return std::string(sv);
}

std::string extract_host(const std::string& url) {
    auto pos = url.find("://");
    if (pos == std::string::npos) return "";
    size_t start = pos + 3;
    size_t end = url.find('/', start);
    return end == std::string::npos ? url.substr(start) : url.substr(start, end - start);
}

std::string resolve_same_origin(const std::string& base, const std::string& path) {
    std::string resolved;
    if (path.rfind("https://", 0) == 0) {
        resolved = path;
    } else if (!path.empty() && path[0] == '/') {
        auto pos = base.find("://");
        if (pos == std::string::npos) throw SourceError("Invalid base URL.");
        size_t slash = base.find('/', pos + 3);
        std::string origin = (slash == std::string::npos) ? base : base.substr(0, slash);
        resolved = origin + path;
    } else {
        // Resolve relative path (e.g. "../chunks/foo.js") against base directory.
        auto pos = base.find("://");
        if (pos == std::string::npos) throw SourceError("Invalid base URL.");
        size_t host_end = base.find('/', pos + 3);
        std::string origin = (host_end == std::string::npos) ? base : base.substr(0, host_end);
        std::string base_path = (host_end == std::string::npos) ? "/" : base.substr(host_end);
        auto q = base_path.find('?');
        if (q != std::string::npos) base_path.resize(q);
        auto last_slash = base_path.rfind('/');
        std::string dir = (last_slash == std::string::npos) ? "/" : base_path.substr(0, last_slash + 1);
        std::string combined = dir + path;

        // Normalize "." and ".." segments.
        std::vector<std::string> segs;
        std::istringstream iss(combined);
        std::string seg;
        while (std::getline(iss, seg, '/')) {
            if (seg.empty() || seg == ".") continue;
            if (seg == "..") {
                if (!segs.empty()) segs.pop_back();
            } else {
                segs.push_back(seg);
            }
        }
        resolved = origin;
        for (const auto& s : segs) {
            resolved.push_back('/');
            resolved += s;
        }
    }

    if (resolved.rfind("https://", 0) != 0 || extract_host(resolved) != extract_host(base)) {
        throw SourceError("Unexpected resource address.");
    }
    return resolved;
}

struct WriteBuffer {
    std::string data;
    bool overflow = false;
};

size_t write_cb(char* ptr, size_t size, size_t nmemb, void* userdata) {
    auto* buf = static_cast<WriteBuffer*>(userdata);
    size_t bytes = size * nmemb;
    if (buf->data.size() + bytes > kMaxResponseBytes) {
        buf->overflow = true;
        return 0;  // Aborts transfer with CURLE_WRITE_ERROR.
    }
    buf->data.append(ptr, bytes);
    return bytes;
}

struct HeaderCollector {
    std::string date_header;
    std::string content_encoding;
    int age = 0;
};

size_t header_cb(char* buffer, size_t size, size_t nitems, void* userdata) {
    size_t total = size * nitems;
    auto* col = static_cast<HeaderCollector*>(userdata);
    std::string_view line(buffer, total);
    auto colon = line.find(':');
    if (colon != std::string_view::npos) {
        std::string name = to_lower(trim(line.substr(0, colon)));
        std::string val = trim(line.substr(colon + 1));
        if (name == "date") {
            col->date_header = val;
        } else if (name == "content-encoding") {
            col->content_encoding = to_lower(val);
        } else if (name == "age") {
            try {
                col->age = std::max(0, std::stoi(val));
            } catch (...) {
                col->age = 0;
            }
        }
    }
    return total;
}

/// Extract the brace-balanced body following an anchor pattern (matching ``_pairs`` in sources.py).
std::string extract_brace_block(const std::string& body, const std::regex& anchor_re) {
    std::smatch m;
    if (!std::regex_search(body, m, anchor_re)) {
        throw SourceError("Price data was not found.");
    }
    size_t pos = static_cast<size_t>(m.position() + m.length());
    while (pos < body.size() && std::isspace(static_cast<unsigned char>(body[pos]))) ++pos;
    if (pos >= body.size() || body[pos] != '{') {
        throw SourceError("Price data was not found.");
    }
    size_t start = pos + 1;
    int depth = 1;
    size_t i = start;
    while (i < body.size() && depth > 0) {
        if (body[i] == '{') ++depth;
        else if (body[i] == '}') --depth;
        ++i;
    }
    if (depth != 0) throw SourceError("Price data block is unterminated.");
    return body.substr(start, (i - 1) - start);
}

void check_coverage(const std::map<int64_t, std::pair<int64_t, int64_t>>& prices,
                    const std::set<int64_t>& expected_ids,
                    const std::set<int64_t>& optional_ids = {}) {
    size_t missing = 0;
    for (int64_t id : expected_ids) {
        if (prices.find(id) == prices.end() && optional_ids.find(id) == optional_ids.end()) {
            ++missing;
        }
    }
    size_t extra = 0;
    for (const auto& [id, _] : prices) {
        if (expected_ids.find(id) == expected_ids.end()) {
            ++extra;
        }
    }
    if (missing > 0 || extra > 0) {
        throw CatalogChangedError(missing, extra);
    }
}

void check_market_date(const std::string& date_header, int age, std::time_t now) {
    auto server_time = time_util::parse_http_date(date_header);
    if (!server_time.has_value()) {
        throw SourceError("The response date could not be verified.");
    }
    if (time_util::today_utc_day(*server_time) != time_util::today_utc_day(now) ||
        std::llabs(static_cast<long long>(now - *server_time)) > 900 ||
        age > 900) {
        throw SourceError("The market response is stale or the system clock is incorrect.");
    }
}

std::optional<std::string> find_preloaded_chunk(const std::string& page) {
    static const std::regex kLinkTag(R"RE(<link\b[^>]*>)RE");
    static const std::regex kPreload(R"RE(\brel="modulepreload")RE");
    static const std::regex kHref(R"RE(\bhref="([^"]+)")RE");

    std::vector<std::string> links;
    for (auto it = std::sregex_iterator(page.begin(), page.end(), kLinkTag);
         it != std::sregex_iterator(); ++it) {
        std::string tag = (*it)[0].str();
        if (!std::regex_search(tag, kPreload)) continue;
        std::smatch hm;
        if (std::regex_search(tag, hm, kHref)) {
            links.push_back(hm[1].str());
        }
    }
    int route_idx = -1;
    for (int i = static_cast<int>(links.size()) - 1; i >= 0; --i) {
        if (links[static_cast<size_t>(i)].find("/nodes/") != std::string::npos) {
            route_idx = i;
            break;
        }
    }
    if (route_idx < 0) return std::nullopt;
    for (int i = route_idx - 1; i >= 0; --i) {
        if (links[static_cast<size_t>(i)].find("/chunks/") != std::string::npos) {
            return links[static_cast<size_t>(i)];
        }
    }
    return std::nullopt;
}

std::string fetch_asset(const std::string& url, const AssetCache* cache) {
    if (cache && cache->load) {
        try {
            if (auto cached = cache->load(url); cached.has_value()) {
                return *cached;
            }
        } catch (...) {
            // Cache read failure must not break synchronization.
        }
    }
    std::string body = http_get(url, /*immutable=*/true).body;
    if (cache && cache->save) {
        try {
            cache->save(url, body);
        } catch (...) {
            // Cache write failure must not discard valid data.
        }
    }
    return body;
}

}  // namespace

HttpResponse http_get(const std::string& url, bool immutable) {
    CURL* curl = curl_easy_init();
    if (!curl) throw SourceError("Failed to initialize libcurl.");

    WriteBuffer buf;
    HeaderCollector headers;
    struct curl_slist* hdr_list = nullptr;
    hdr_list = curl_slist_append(
        hdr_list,
        "User-Agent: Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36");
    hdr_list = curl_slist_append(
        hdr_list,
        "Accept: text/html,application/xhtml+xml,application/xml;q=0.9,application/json;q=0.8,*/*;q=0.1");
    hdr_list = curl_slist_append(hdr_list, "Accept-Language: cs,en;q=0.9");
    hdr_list = curl_slist_append(hdr_list, "Accept-Encoding: gzip");
    if (!immutable) {
        hdr_list = curl_slist_append(hdr_list, "Cache-Control: no-cache");
    }

    curl_easy_setopt(curl, CURLOPT_URL, url.c_str());
    curl_easy_setopt(curl, CURLOPT_HTTPHEADER, hdr_list);
    curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT, 10L);
    curl_easy_setopt(curl, CURLOPT_TIMEOUT, 20L);
    curl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 1L);
    curl_easy_setopt(curl, CURLOPT_MAXREDIRS, 5L);
#if LIBCURL_VERSION_NUM >= 0x075500
    curl_easy_setopt(curl, CURLOPT_PROTOCOLS_STR, "https");
    curl_easy_setopt(curl, CURLOPT_REDIR_PROTOCOLS_STR, "https");
#else
    curl_easy_setopt(curl, CURLOPT_PROTOCOLS, CURLPROTO_HTTPS);
    curl_easy_setopt(curl, CURLOPT_REDIR_PROTOCOLS, CURLPROTO_HTTPS);
#endif
    curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, write_cb);
    curl_easy_setopt(curl, CURLOPT_WRITEDATA, &buf);
    curl_easy_setopt(curl, CURLOPT_HEADERFUNCTION, header_cb);
    curl_easy_setopt(curl, CURLOPT_HEADERDATA, &headers);
    curl_easy_setopt(curl, CURLOPT_NOSIGNAL, 1L);

    CURLcode rc = curl_easy_perform(curl);
    long status = 0;
    char* eff_url = nullptr;
    curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &status);
    curl_easy_getinfo(curl, CURLINFO_EFFECTIVE_URL, &eff_url);
    std::string effective = eff_url ? eff_url : url;

    curl_slist_free_all(hdr_list);
    curl_easy_cleanup(curl);

    if (buf.overflow) {
        throw SourceError("Response exceeds the size limit.");
    }
    if (rc != CURLE_OK) {
        throw SourceError(std::string("Network request failed: ") + curl_easy_strerror(rc));
    }
    if (status < 200 || status >= 300) {
        throw HttpStatusError(status, "Upstream HTTP status " + std::to_string(status));
    }
    // Verify redirect stayed on same HTTPS host.
    resolve_same_origin(url, effective);

    HttpResponse resp;
    resp.status = status;
    resp.date_header = headers.date_header;
    resp.age = headers.age;
    resp.effective_url = effective;

    if (headers.content_encoding == "gzip") {
        resp.body = gzip::decompress(buf.data, kMaxResponseBytes);
    } else if (headers.content_encoding.empty() || headers.content_encoding == "identity") {
        resp.body = std::move(buf.data);
    } else {
        throw SourceError("Unsupported response encoding: " + headers.content_encoding);
    }
    return resp;
}

std::map<int64_t, std::pair<int64_t, int64_t>> parse_market_html(
    const std::string& html, const std::set<int64_t>& expected_ids) {
    static const std::regex kBadge(R"RE(</h1>\s*<span class="pill (up|down)"[^>]*>)RE");
    std::smatch badge;
    if (!std::regex_search(html, badge, kBadge)) {
        throw SourceError("The market status could not be verified.");
    }
    if (badge[1].str() == "down") {
        throw MarketClosedError();
    }

    static const std::regex kAnchor(R"(\bprices\s*:)");
    std::string block = extract_brace_block(html, kAnchor);

    static const std::regex kRow(
        R"RE("(\d+(?:e[0-9]{1,2})?)"\s*:\s*\{\s*price\s*:\s*(\d+(?:e[0-9]{1,2})?)\s*,\s*shiny\s*:\s*(\d+(?:e[0-9]{1,2})?)\s*,\s*change\s*:\s*(?:-?\d+(?:e[0-9]{1,2})?|null)\s*\})RE");

    std::map<int64_t, std::pair<int64_t, int64_t>> result;
    size_t matched_chars = 0;
    for (auto it = std::sregex_iterator(block.begin(), block.end(), kRow);
         it != std::sregex_iterator(); ++it) {
        int64_t fish_id = time_util::parse_js_int((*it)[1].str());
        int64_t regular = time_util::parse_js_int((*it)[2].str());
        int64_t shiny = time_util::parse_js_int((*it)[3].str());
        if (result.count(fish_id) || regular <= 0 || shiny < regular || shiny > Store::kMaxPrice) {
            throw SourceError("Invalid or duplicate price.");
        }
        result.emplace(fish_id, std::make_pair(regular, shiny));
        matched_chars += static_cast<size_t>((*it).length());
    }
    if (result.empty() || matched_chars == 0) {
        throw SourceError("Unexpected price data format.");
    }
    // Ensure there are no unparsed entries (every '{' in the block corresponds to one parsed row).
    size_t brace_count = static_cast<size_t>(std::count(block.begin(), block.end(), '{'));
    if (brace_count != result.size()) {
        throw SourceError("Unexpected price data format.");
    }

    check_coverage(result, expected_ids);
    return result;
}

MarketSnapshot fetch_market(const std::set<int64_t>& expected_ids) {
    if (time_util::is_sunday_utc()) {
        throw MarketClosedError();
    }
    HttpResponse resp = http_get(kMarketUrl, /*immutable=*/false);
    std::time_t now = time_util::now_epoch();
    if (time_util::is_sunday_utc(now)) {
        throw MarketClosedError();
    }
    check_market_date(resp.date_header, resp.age, now);
    MarketSnapshot snap;
    snap.day = time_util::today_utc_day(now);
    snap.recorded_at = time_util::format_utc_stamp(now);
    snap.prices = parse_market_html(resp.body, expected_ids);
    return snap;
}

std::map<int64_t, std::pair<int64_t, int64_t>> parse_estimates_js(
    const std::string& script,
    const std::set<int64_t>& expected_ids,
    const std::set<int64_t>& optional_ids) {
    static const std::regex kAnchor(R"(\bwindow\.FISHAO_ESTIMATED_PRICES\s*=)");
    std::string block = extract_brace_block(script, kAnchor);

    static const std::regex kRow(
        R"RE((\d+(?:e[0-9]{1,2})?)\s*:\s*\{\s*min\s*:\s*(\d+(?:e[0-9]{1,2})?)\s*,\s*max\s*:\s*(\d+(?:e[0-9]{1,2})?)\s*\})RE");

    std::map<int64_t, std::pair<int64_t, int64_t>> result;
    for (auto it = std::sregex_iterator(block.begin(), block.end(), kRow);
         it != std::sregex_iterator(); ++it) {
        int64_t fish_id = time_util::parse_js_int((*it)[1].str());
        int64_t low = time_util::parse_js_int((*it)[2].str());
        int64_t high = time_util::parse_js_int((*it)[3].str());
        if (result.count(fish_id) || low <= 0 || high < low || high > Store::kMaxPrice) {
            throw SourceError("Invalid or duplicate estimate.");
        }
        result.emplace(fish_id, std::make_pair(low, high));
    }
    size_t brace_count = static_cast<size_t>(std::count(block.begin(), block.end(), '{'));
    if (result.empty() || brace_count != result.size()) {
        throw SourceError("Unexpected estimate data format.");
    }
    check_coverage(result, expected_ids, optional_ids);
    return result;
}

EstimatesSnapshot fetch_estimates(const std::set<int64_t>& expected_ids,
                                  const std::set<int64_t>& optional_ids) {
    HttpResponse page = http_get(kTrackerUrl, /*immutable=*/false);
    static const std::regex kAsset(R"RE(<script\b[^>]*\bsrc="(/dist/app\.[\w-]+\.min\.js)")RE");
    std::smatch m;
    if (!std::regex_search(page.body, m, kAsset)) {
        throw SourceError("The Tracker data file could not be found.");
    }
    HttpResponse script = http_get(resolve_same_origin(kTrackerUrl, m[1].str()), /*immutable=*/false);
    EstimatesSnapshot snap;
    snap.recorded_at = time_util::format_utc_stamp(time_util::now_epoch());
    snap.prices = parse_estimates_js(script.body, expected_ids, optional_ids);
    return snap;
}

std::vector<CatalogEntry> parse_catalog_assets(const std::string& fish_js,
                                               const std::string& cs_js) {
    auto fish_start = fish_js.find("fish:[");
    if (fish_start == std::string::npos) {
        throw SourceError("The wiki catalog format has changed.");
    }
    auto fish_end = fish_js.find("],locations:", fish_start + 6);
    if (fish_end == std::string::npos) {
        throw SourceError("The wiki catalog format has changed.");
    }
    std::string fish_block = fish_js.substr(fish_start + 6, fish_end - (fish_start + 6));
    std::string loc_tail = fish_js.substr(fish_end + 12);

    auto cs_start = cs_js.find("JSON.parse(`");
    if (cs_start == std::string::npos) {
        throw SourceError("The wiki language format has changed.");
    }
    auto cs_end = cs_js.find("`)", cs_start + 12);
    if (cs_end == std::string::npos) {
        throw SourceError("The wiki language format has changed.");
    }
    json::Value translations = json::parse(cs_js.substr(cs_start + 12, cs_end - (cs_start + 12)));
    if (!translations.is_object()) {
        throw SourceError("Invalid wiki translations.");
    }

    // Parse location unlock levels.
    std::map<int, int> levels;
    {
        static const std::regex kLoc(R"(\{id:(\d+),name:`[^`]*`,lock:(null|\{[^}]*\}))");
        static const std::regex kLevel(R"(level:(\d+))");
        for (auto it = std::sregex_iterator(loc_tail.begin(), loc_tail.end(), kLoc);
             it != std::sregex_iterator(); ++it) {
            int loc_id = std::stoi((*it)[1].str());
            std::string lock = (*it)[2].str();
            std::smatch lm;
            if (std::regex_search(lock, lm, kLevel)) {
                levels[loc_id] = std::stoi(lm[1].str());
            } else {
                levels[loc_id] = 0;
            }
        }
    }

    // Parse each fish segment inside fish:[...].
    static const std::regex kFishHead(R"(\{id:(\d+(?:e[0-9]{1,2})?),name:`([^`\\]+)`)");
    struct Span {
        size_t pos;
        int64_t id;
        std::string english;
    };
    std::vector<Span> spans;
    for (auto it = std::sregex_iterator(fish_block.begin(), fish_block.end(), kFishHead);
         it != std::sregex_iterator(); ++it) {
        spans.push_back({static_cast<size_t>((*it).position()),
                         time_util::parse_js_int((*it)[1].str()),
                         (*it)[2].str()});
    }
    if (spans.empty()) {
        throw SourceError("Incomplete wiki catalog.");
    }

    static const std::regex kRating(R"(rating:(\d+))");
    static const std::regex kFactor(R"(\bfactor:([0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?))");
    static const std::regex kBaits(R"(baits:\[([^\]]*)\])");
    static const std::regex kBaitKey(R"(`([^`]+)`)");
    static const std::regex kLocs(R"(locs:\[([^\]]*)\])");

    std::vector<CatalogEntry> entries;
    entries.reserve(spans.size());
    std::set<int64_t> seen_ids;

    for (size_t i = 0; i < spans.size(); ++i) {
        size_t seg_end = (i + 1 < spans.size()) ? spans[i + 1].pos : fish_block.size();
        std::string segment = fish_block.substr(spans[i].pos, seg_end - spans[i].pos);

        CatalogEntry entry;
        entry.id = spans[i].id;
        if (!seen_ids.insert(entry.id).second) {
            throw SourceError("Duplicate fish ID in wiki catalog.");
        }
        entry.name_en = spans[i].english;
        entry.name_cs = spans[i].english;
        if (const json::Value* tr = translations.find(std::to_string(i)); tr && tr->is_object()) {
            if (const json::Value* nm = tr->find("name"); nm && nm->is_string() && !nm->as_string().empty()) {
                entry.name_cs = nm->as_string();
            }
        }

        std::smatch rm;
        if (!std::regex_search(segment, rm, kRating)) {
            throw SourceError("Missing rating in wiki catalog.");
        }
        entry.rating = std::stoi(rm[1].str());

        std::smatch fm;
        if (std::regex_search(segment, fm, kFactor)) {
            entry.factor = std::stod(fm[1].str());
        } else {
            entry.factor = 1.0;
        }
        if (!(entry.factor > 0.0 && entry.factor <= 1.0)) {
            throw SourceError("Invalid rarity factor in wiki catalog.");
        }

        std::smatch bm;
        if (std::regex_search(segment, bm, kBaits)) {
            std::string bait_list = bm[1].str();
            for (auto bit = std::sregex_iterator(bait_list.begin(), bait_list.end(), kBaitKey);
                 bit != std::sregex_iterator(); ++bit) {
                std::string key = (*bit)[1].str();
                if (key.empty() || key.size() > 40) throw SourceError("Invalid bait key.");
                entry.baits.push_back(std::move(key));
            }
        }

        std::smatch lm;
        int min_level = -1;
        if (std::regex_search(segment, lm, kLocs)) {
            std::istringstream iss(lm[1].str());
            std::string tok;
            while (std::getline(iss, tok, ',')) {
                std::string t = trim(tok);
                if (t.empty()) continue;
                int loc_id = std::stoi(t);
                int lv = levels.count(loc_id) ? levels[loc_id] : 0;
                // Lucky Raft (level 100) behaves as a base location in estimates.
                if (lv == 100) lv = 0;
                if (min_level < 0 || lv < min_level) min_level = lv;
            }
        }
        entry.level = (min_level < 0) ? 0 : min_level;
        entries.push_back(std::move(entry));
    }

    return entries;
}

std::vector<CatalogEntry> fetch_catalog(const AssetCache* cache) {
    HttpResponse page = http_get(kCatalogUrl, /*immutable=*/false);
    static const std::regex kCoreAsset(R"RE(href="(/_app/immutable/nodes/2\.[\w-]+\.js)")RE");
    std::smatch core_m;
    if (!std::regex_search(page.body, core_m, kCoreAsset)) {
        throw SourceError("The wiki catalog page could not be located.");
    }
    std::string core_url = resolve_same_origin(kWikiBase, core_m[1].str());
    std::string core = fetch_asset(core_url, cache);

    static const std::regex kDataPat1(R"RE(\ba as \w+,o as \w+\}from"(\.\./chunks/[\w-]+\.js)")RE");
    static const std::regex kDataPat2(R"RE(\bo as \w+,s as \w+\}from"(\.\./chunks/[\w-]+\.js)")RE");
    static const std::regex kDataPat3(R"RE(\{o as \w+\}from"(\.\./chunks/[\w-]+\.js)")RE");
    static const std::regex kAnyChunk(R"RE(from"(\.\./chunks/[\w-]+\.js)")RE");
    static const std::regex kCsAsset(R"RE(/langs/cz\.json":\(\)=>\w+\(\(\)=>import\(`(\.\./chunks/[\w-]+\.js)`)RE");

    std::vector<std::string> candidate_urls;
    auto push_unique = [&](const std::string& url) {
        if (std::find(candidate_urls.begin(), candidate_urls.end(), url) == candidate_urls.end()) {
            candidate_urls.push_back(url);
        }
    };

    std::smatch data_m;
    if (std::regex_search(core, data_m, kDataPat1) ||
        std::regex_search(core, data_m, kDataPat2) ||
        std::regex_search(core, data_m, kDataPat3)) {
        push_unique(resolve_same_origin(core_url, data_m[1].str()));
    }
    if (auto pre = find_preloaded_chunk(page.body); pre.has_value()) {
        push_unique(resolve_same_origin(kWikiBase, *pre));
    }
    for (auto it = std::sregex_iterator(core.begin(), core.end(), kAnyChunk);
         it != std::sregex_iterator(); ++it) {
        push_unique(resolve_same_origin(core_url, (*it)[1].str()));
    }
    if (candidate_urls.empty()) {
        throw SourceError("The wiki catalog data could not be located.");
    }

    std::smatch cs_m;
    if (!std::regex_search(core, cs_m, kCsAsset)) {
        throw SourceError("The wiki language data could not be located.");
    }
    std::string cs_url = resolve_same_origin(core_url, cs_m[1].str());

    std::string data_url;
    std::string fish_js;
    for (const auto& candidate : candidate_urls) {
        std::string body = fetch_asset(candidate, cache);
        if (body.find("fish:[") != std::string::npos &&
            body.find("],locations:") != std::string::npos) {
            data_url = candidate;
            fish_js = std::move(body);
            break;
        }
    }
    if (data_url.empty()) {
        throw SourceError("The wiki catalog format has changed.");
    }

    std::string cs_js = fetch_asset(cs_url, cache);
    auto entries = parse_catalog_assets(fish_js, cs_js);

    if (cache && cache->prune) {
        try {
            cache->prune({core_url, data_url, cs_url});
        } catch (...) {
            // Never discard valid catalog data on cache cleanup failure.
        }
    }
    return entries;
}

std::vector<TrackerRow> parse_tracker_month_json(const std::string& body,
                                                 const std::string& start_day,
                                                 const std::string& end_day) {
    json::Value doc = json::parse(body);
    const json::Value* fields = doc.find("fields");
    if (!fields || !fields->is_object()) throw SourceError("Invalid Tracker document.");
    const json::Value* days_outer = fields->find("days");
    if (!days_outer || !days_outer->is_object()) throw SourceError("Invalid Tracker days.");
    const json::Value* days_map = days_outer->find("mapValue");
    if (!days_map || !days_map->is_object()) throw SourceError("Invalid Tracker mapValue.");
    const json::Value* days_fields = days_map->find("fields");
    if (!days_fields || !days_fields->is_object()) return {};

    auto decode_price = [](const json::Value& v) -> int64_t {
        if (!v.is_object()) throw SourceError("Invalid Firestore price.");
        if (const json::Value* iv = v.find("integerValue"); iv && iv->is_string()) {
            int64_t val = std::stoll(iv->as_string());
            if (val <= 0 || val > Store::kMaxPrice) throw SourceError("Price out of range.");
            return val;
        }
        if (const json::Value* dv = v.find("doubleValue"); dv && dv->is_number()) {
            double d = dv->as_double();
            if (!std::isfinite(d) || std::trunc(d) != d || d <= 0.0 ||
                d > static_cast<double>(Store::kMaxPrice)) {
                throw SourceError("Invalid double price.");
            }
            return static_cast<int64_t>(d);
        }
        throw SourceError("Unsupported Firestore price type.");
    };

    std::vector<TrackerRow> rows;
    for (const auto& [day, fish_outer] : days_fields->as_object()) {
        if (!time_util::parse_iso_day(day).has_value()) throw SourceError("Invalid ISO date.");
        if (day < start_day || day > end_day || !time_util::is_valid_trade_day(day)) continue;
        const json::Value* fm = fish_outer.find("mapValue");
        if (!fm || !fm->is_object()) throw SourceError("Invalid fish map.");
        const json::Value* ff = fm->find("fields");
        if (!ff || !ff->is_object()) continue;

        for (const auto& [fish_id_str, val] : ff->as_object()) {
            int64_t fish_id = std::stoll(fish_id_str);
            if (const json::Value* av = val.find("arrayValue"); av && av->is_object()) {
                if (const json::Value* vals = av->find("values"); vals && vals->is_array()) {
                    for (const auto& item : vals->as_array()) {
                        rows.push_back({fish_id, day, decode_price(item)});
                    }
                }
            } else {
                rows.push_back({fish_id, day, decode_price(val)});
            }
        }
    }
    return rows;
}

TrackerHistorySnapshot fetch_tracker_history(const std::set<int64_t>& expected_ids,
                                             const std::set<std::string>& archived_months) {
    std::time_t now = time_util::now_epoch();
    std::tm end_tm = time_util::utc_tm(now);
    std::string end_day = time_util::format_iso_day(end_tm);
    int end_year = end_tm.tm_year + 1900;
    int end_month = end_tm.tm_mon + 1;

    int y = 2026;
    int m = 11;
    std::vector<TrackerRow> all_rows;
    std::vector<std::string> completed;

    while (y < end_year || (y == end_year && m <= end_month)) {
        char month_buf[32];
        std::snprintf(month_buf, sizeof(month_buf), "%04d-%02d", y, m);
        std::string month_str = month_buf;
        bool closed = (y < end_year || m < end_month);

        int next_y = (m == 12) ? y + 1 : y;
        int next_m = (m == 12) ? 1 : m + 1;

        std::string start_day = month_str + "-01";
        if (start_day < time_util::kTrackerHistoryStart) {
            start_day = std::string(time_util::kTrackerHistoryStart);
        }
        // Compute last day of month via timegm(next month day 1) - 86400.
        std::tm next_tm{};
        next_tm.tm_year = next_y - 1900;
        next_tm.tm_mon = next_m - 1;
        next_tm.tm_mday = 1;
        std::string month_end = time_util::format_iso_day(time_util::utc_tm(timegm(&next_tm) - 86400));
        std::string stop_day = std::min(end_day, month_end);

        y = next_y;
        m = next_m;

        if (start_day > stop_day || (closed && archived_months.count(month_str))) {
            continue;
        }
        try {
            HttpResponse resp = http_get(
                std::string(kTrackerDailyBase) + "/" + month_str + "?mask.fieldPaths=days",
                /*immutable=*/false);
            auto rows = parse_tracker_month_json(resp.body, start_day, stop_day);
            all_rows.insert(all_rows.end(), rows.begin(), rows.end());
            if (closed) completed.push_back(month_str);
        } catch (const HttpStatusError& exc) {
            if (exc.status == 404) continue;
            // Stop on 403 / 429 / 5xx without retrying.
            if (completed.empty() && all_rows.empty()) throw;
            break;
        } catch (const SourceError&) {
            if (completed.empty() && all_rows.empty()) throw;
            break;
        }
    }

    // Deduplicate and discard ambiguous same-day prices (matches _tracker_snapshot).
    std::map<std::pair<int64_t, std::string>, std::set<int64_t>> candidates;
    for (const auto& r : all_rows) {
        if (expected_ids.count(r.fish_id)) {
            candidates[{r.fish_id, r.day}].insert(r.price);
        }
    }

    TrackerHistorySnapshot snap;
    snap.recorded_at = time_util::format_utc_stamp(now);
    snap.archived_months = std::move(completed);
    for (const auto& [key, vals] : candidates) {
        if (vals.size() == 1) {
            snap.prices.emplace(key, *vals.begin());
        }
    }
    return snap;
}

}  // namespace fishao::upstream
