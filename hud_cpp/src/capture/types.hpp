#pragma once

#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

namespace fishao::hud {

/** Raw pixel memory layout of a captured frame. */
enum class PixelFormat : uint8_t {
    BGRA8 = 0,
    BGRX8 = 1,
    RGBA8 = 2,
    RGB8 = 3,
};

constexpr int bytes_per_pixel(PixelFormat fmt) noexcept {
    switch (fmt) {
        case PixelFormat::RGB8:
            return 3;
        case PixelFormat::BGRA8:
        case PixelFormat::BGRX8:
        case PixelFormat::RGBA8:
            return 4;
    }
    return 4;
}

constexpr std::string_view pixel_format_name(PixelFormat fmt) noexcept {
    switch (fmt) {
        case PixelFormat::BGRA8:
            return "BGRA8";
        case PixelFormat::BGRX8:
            return "BGRX8";
        case PixelFormat::RGBA8:
            return "RGBA8";
        case PixelFormat::RGB8:
            return "RGB8";
    }
    return "UNKNOWN";
}

/**
 * Capture target mode.
 *
 * Monitor (default): captures the monitor hosting the game (full-screen
 * desktop duplication / ScreenCast monitor). No OS capture border on Windows.
 *
 * Window (optional): captures only the game window (WGC on Windows, window
 * source on Linux). On older Windows 10 builds WGC may draw a yellow capture
 * border around the target window.
 */
enum class CaptureMode : uint8_t {
    Monitor = 0,
    Window = 1,
};

constexpr std::string_view capture_mode_name(CaptureMode mode) noexcept {
    switch (mode) {
        case CaptureMode::Monitor:
            return "monitor";
        case CaptureMode::Window:
            return "window";
    }
    return "monitor";
}

inline std::optional<CaptureMode> parse_capture_mode(std::string_view text) noexcept {
    if (text == "monitor" || text == "screen" || text == "fullscreen") {
        return CaptureMode::Monitor;
    }
    if (text == "window") {
        return CaptureMode::Window;
    }
    return std::nullopt;
}

/** Integer rectangle in physical desktop pixels. */
struct Rect {
    int x = 0;
    int y = 0;
    int width = 0;
    int height = 0;

    constexpr bool empty() const noexcept { return width <= 0 || height <= 0; }
    constexpr int right() const noexcept { return x + width; }
    constexpr int bottom() const noexcept { return y + height; }
};

/** Snapshot of the FISHAO game process / window state. */
struct GameWindowInfo {
    bool running = false;
    bool visible = false;
    bool focused = false;
    Rect client_rect{};
    bool has_monitor_origin = false;
    int monitor_origin_x = 0;
    int monitor_origin_y = 0;
    std::string monitor_name;
    std::string window_title;
};

/** Non-owning zero-copy view of one captured frame. */
struct FrameView {
    const uint8_t* data = nullptr;
    int width = 0;
    int height = 0;
    int stride = 0;
    PixelFormat format = PixelFormat::BGRA8;
    int origin_x = 0;
    int origin_y = 0;
    bool has_monitor_origin = false;
    int monitor_origin_x = 0;
    int monitor_origin_y = 0;
    std::string_view monitor_name{};
    float dpr = 1.0f;
    uint64_t seq = 0;
    double captured_at_sec = 0.0;

    bool empty() const noexcept {
        return data == nullptr || width <= 0 || height <= 0 || stride < width * bytes_per_pixel(format);
    }
};

/** Owning copy of a captured frame (used by pull backends & replay/tests). */
struct OwnedFrame {
    std::vector<uint8_t> pixels;
    int width = 0;
    int height = 0;
    int stride = 0;
    PixelFormat format = PixelFormat::BGRA8;
    int origin_x = 0;
    int origin_y = 0;
    bool has_monitor_origin = false;
    int monitor_origin_x = 0;
    int monitor_origin_y = 0;
    std::string monitor_name;
    float dpr = 1.0f;
    uint64_t seq = 0;
    double captured_at_sec = 0.0;

    bool empty() const noexcept { return view().empty(); }

    FrameView view() const noexcept {
        FrameView fv;
        fv.data = pixels.empty() ? nullptr : pixels.data();
        fv.width = width;
        fv.height = height;
        fv.stride = stride;
        fv.format = format;
        fv.origin_x = origin_x;
        fv.origin_y = origin_y;
        fv.has_monitor_origin = has_monitor_origin;
        fv.monitor_origin_x = monitor_origin_x;
        fv.monitor_origin_y = monitor_origin_y;
        fv.monitor_name = monitor_name;
        fv.dpr = dpr;
        fv.seq = seq;
        fv.captured_at_sec = captured_at_sec;
        return fv;
    }

    static OwnedFrame copy_from(const FrameView& src) {
        OwnedFrame dst;
        if (src.empty()) {
            return dst;
        }
        const int bpp = bytes_per_pixel(src.format);
        const int tight_stride = src.width * bpp;
        dst.width = src.width;
        dst.height = src.height;
        dst.stride = tight_stride;
        dst.format = src.format;
        dst.origin_x = src.origin_x;
        dst.origin_y = src.origin_y;
        dst.has_monitor_origin = src.has_monitor_origin;
        dst.monitor_origin_x = src.monitor_origin_x;
        dst.monitor_origin_y = src.monitor_origin_y;
        dst.monitor_name = std::string(src.monitor_name);
        dst.dpr = src.dpr;
        dst.seq = src.seq;
        dst.captured_at_sec = src.captured_at_sec;
        dst.pixels.resize(static_cast<size_t>(tight_stride) * static_cast<size_t>(src.height));
        for (int y = 0; y < src.height; ++y) {
            const uint8_t* row_src = src.data + static_cast<size_t>(y) * static_cast<size_t>(src.stride);
            uint8_t* row_dst = dst.pixels.data() + static_cast<size_t>(y) * static_cast<size_t>(tight_stride);
            std::copy_n(row_src, tight_stride, row_dst);
        }
        return dst;
    }
};

/** Runtime configuration passed to a capture backend. */
struct CaptureConfig {
    CaptureMode mode = CaptureMode::Monitor;
    std::filesystem::path data_dir{};
    int max_fps = 60;
    std::string window_title_hint = "FISHAO";
    std::string process_name_hint = "fishaogame.exe";
    /**
     * When true (CLI diagnostics), Monitor mode may capture the primary monitor
     * even if FISHAO is not currently running. Production HUD leaves this false.
     */
    bool allow_without_game = false;
};

/** Monotonic timestamp in seconds (steady_clock). */
double monotonic_seconds() noexcept;

/** Write any supported FrameView to a binary PPM (P6) RGB image for inspection. */
bool write_frame_ppm(
    const FrameView& frame,
    const std::filesystem::path& path,
    std::string* error = nullptr
);

/** Read a binary PPM (P6) RGB image into an OwnedFrame. */
bool read_ppm_file(
    const std::filesystem::path& path,
    OwnedFrame& out,
    std::string* error = nullptr
);

}  // namespace fishao::hud
