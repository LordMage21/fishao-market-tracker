#pragma once

#include <zlib.h>

#include <cstddef>
#include <stdexcept>
#include <string>
#include <string_view>

namespace fishao::gzip {

/// Compress raw bytes into a standard gzip stream (windowBits = 15 + 16).
inline std::string compress(std::string_view input, int level = Z_DEFAULT_COMPRESSION) {
    z_stream zs{};
    if (deflateInit2(&zs, level, Z_DEFLATED, 15 + 16, 8, Z_DEFAULT_STRATEGY) != Z_OK) {
        throw std::runtime_error("zlib deflateInit2 failed");
    }

    zs.next_in = reinterpret_cast<Bytef*>(const_cast<char*>(input.data()));
    zs.avail_in = static_cast<uInt>(input.size());

    std::string out;
    out.resize(deflateBound(&zs, static_cast<uLong>(input.size())) + 64);

    zs.next_out = reinterpret_cast<Bytef*>(out.data());
    zs.avail_out = static_cast<uInt>(out.size());

    int ret = deflate(&zs, Z_FINISH);
    size_t total_out = zs.total_out;
    deflateEnd(&zs);

    if (ret != Z_STREAM_END) {
        throw std::runtime_error("zlib deflate failed");
    }
    out.resize(total_out);
    return out;
}

/// Decompress a gzip stream with an explicit upper output limit to prevent zip bombs.
inline std::string decompress(std::string_view input, size_t max_bytes = 4 * 1024 * 1024) {
    z_stream zs{};
    if (inflateInit2(&zs, 15 + 16) != Z_OK) {
        throw std::runtime_error("zlib inflateInit2 failed");
    }

    zs.next_in = reinterpret_cast<Bytef*>(const_cast<char*>(input.data()));
    zs.avail_in = static_cast<uInt>(input.size());

    std::string out;
    char chunk[16384];
    int ret = Z_OK;

    while (ret == Z_OK) {
        zs.next_out = reinterpret_cast<Bytef*>(chunk);
        zs.avail_out = sizeof(chunk);
        ret = inflate(&zs, Z_NO_FLUSH);
        if (ret != Z_OK && ret != Z_STREAM_END) {
            inflateEnd(&zs);
            throw std::runtime_error("zlib inflate failed");
        }
        size_t produced = sizeof(chunk) - zs.avail_out;
        if (out.size() + produced > max_bytes) {
            inflateEnd(&zs);
            throw std::runtime_error("Decompressed response exceeds size limit");
        }
        out.append(chunk, produced);
    }

    inflateEnd(&zs);
    return out;
}

}  // namespace fishao::gzip
