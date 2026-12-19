#include "capture/file_replay.hpp"

#include <chrono>
#include <cctype>
#include <fstream>
#include <utility>

namespace fishao::hud {

double monotonic_seconds() noexcept {
    using namespace std::chrono;
    return duration<double>(steady_clock::now().time_since_epoch()).count();
}

bool write_frame_ppm(
    const FrameView& frame,
    const std::filesystem::path& path,
    std::string* error
) {
    if (frame.empty()) {
        if (error) {
            *error = "Cannot write empty frame to PPM.";
        }
        return false;
    }

    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        if (error) {
            *error = "Failed to open output file: " + path.string();
        }
        return false;
    }

    out << "P6\n" << frame.width << ' ' << frame.height << "\n255\n";
    std::vector<uint8_t> row_rgb(static_cast<size_t>(frame.width) * 3U);

    for (int y = 0; y < frame.height; ++y) {
        const uint8_t* src = frame.data + static_cast<size_t>(y) * static_cast<size_t>(frame.stride);
        uint8_t* dst = row_rgb.data();
        switch (frame.format) {
            case PixelFormat::RGB8:
                std::copy_n(src, static_cast<size_t>(frame.width) * 3U, dst);
                break;
            case PixelFormat::RGBA8:
                for (int x = 0; x < frame.width; ++x) {
                    dst[x * 3 + 0] = src[x * 4 + 0];
                    dst[x * 3 + 1] = src[x * 4 + 1];
                    dst[x * 3 + 2] = src[x * 4 + 2];
                }
                break;
            case PixelFormat::BGRA8:
            case PixelFormat::BGRX8:
                for (int x = 0; x < frame.width; ++x) {
                    dst[x * 3 + 0] = src[x * 4 + 2];
                    dst[x * 3 + 1] = src[x * 4 + 1];
                    dst[x * 3 + 2] = src[x * 4 + 0];
                }
                break;
        }
        out.write(reinterpret_cast<const char*>(row_rgb.data()), static_cast<std::streamsize>(row_rgb.size()));
    }

    if (!out.good()) {
        if (error) {
            *error = "Write error while writing PPM file: " + path.string();
        }
        return false;
    }
    return true;
}

namespace {

bool read_ppm_token(std::istream& in, std::string& token) {
    token.clear();
    char ch = 0;
    while (in.get(ch)) {
        if (std::isspace(static_cast<unsigned char>(ch))) {
            continue;
        }
        if (ch == '#') {
            std::string comment;
            std::getline(in, comment);
            continue;
        }
        token.push_back(ch);
        while (in.get(ch)) {
            if (std::isspace(static_cast<unsigned char>(ch))) {
                break;
            }
            if (ch == '#') {
                std::string comment;
                std::getline(in, comment);
                break;
            }
            token.push_back(ch);
        }
        return true;
    }
    return false;
}

}  // namespace

bool read_ppm_file(
    const std::filesystem::path& path,
    OwnedFrame& out,
    std::string* error
) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        if (error) {
            *error = "Failed to open PPM file: " + path.string();
        }
        return false;
    }

    std::string magic;
    std::string w_tok;
    std::string h_tok;
    std::string max_tok;
    if (!read_ppm_token(in, magic) || magic != "P6" ||
        !read_ppm_token(in, w_tok) ||
        !read_ppm_token(in, h_tok) ||
        !read_ppm_token(in, max_tok)) {
        if (error) {
            *error = "Invalid PPM (P6) header in: " + path.string();
        }
        return false;
    }

    int width = 0;
    int height = 0;
    int maxval = 0;
    try {
        width = std::stoi(w_tok);
        height = std::stoi(h_tok);
        maxval = std::stoi(max_tok);
    } catch (...) {
        if (error) {
            *error = "Failed to parse PPM dimensions in: " + path.string();
        }
        return false;
    }

    if (width <= 0 || height <= 0 || maxval != 255 || width > 16384 || height > 16384) {
        if (error) {
            *error = "Unsupported PPM dimensions or maxval in: " + path.string();
        }
        return false;
    }

    const size_t total = static_cast<size_t>(width) * static_cast<size_t>(height) * 3U;
    OwnedFrame loaded;
    loaded.width = width;
    loaded.height = height;
    loaded.stride = width * 3;
    loaded.format = PixelFormat::RGB8;
    loaded.pixels.resize(total);
    in.read(reinterpret_cast<char*>(loaded.pixels.data()), static_cast<std::streamsize>(total));
    if (static_cast<size_t>(in.gcount()) != total) {
        if (error) {
            *error = "Truncated PPM pixel payload in: " + path.string();
        }
        return false;
    }

    out = std::move(loaded);
    return true;
}

FileReplayBackend::FileReplayBackend(OwnedFrame frame, CaptureMode mode)
    : frame_(std::move(frame)), mode_(mode) {}

std::unique_ptr<FileReplayBackend> FileReplayBackend::from_ppm_file(
    const std::filesystem::path& path,
    std::string* error
) {
    OwnedFrame loaded;
    if (!read_ppm_file(path, loaded, error)) {
        return nullptr;
    }
    return std::make_unique<FileReplayBackend>(std::move(loaded));
}

bool FileReplayBackend::start(
    ReadyCallback on_ready,
    FrameCallback /*on_frame*/,
    ErrorCallback on_error
) {
    if (frame_.empty()) {
        last_error_ = "Replay frame is empty.";
        if (on_error) {
            on_error(last_error_);
        }
        return false;
    }
    active_ = true;
    last_error_.clear();
    if (on_ready) {
        on_ready();
    }
    return true;
}

void FileReplayBackend::stop() {
    active_ = false;
}

GameWindowInfo FileReplayBackend::poll_game_state() {
    GameWindowInfo info;
    info.running = !frame_.empty();
    info.visible = info.running;
    info.focused = info.running;
    info.client_rect = Rect{0, 0, frame_.width, frame_.height};
    info.window_title = "FISHAO - Replay";
    return info;
}

bool FileReplayBackend::grab_frame(OwnedFrame& out) {
    if (!active_ || frame_.empty()) {
        return false;
    }
    ++seq_;
    out = frame_;
    out.seq = seq_;
    out.captured_at_sec = monotonic_seconds();
    return true;
}

}  // namespace fishao::hud
