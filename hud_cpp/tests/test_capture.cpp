#include <cstdint>
#include <cstdlib>
#include <filesystem>
#include <iostream>
#include <string>

#include "capture/backend.hpp"
#include "capture/file_replay.hpp"
#include "capture/types.hpp"

using namespace fishao::hud;

namespace {

#define CHECK(cond)                                                                      \
    do {                                                                                 \
        if (!(cond)) {                                                                   \
            std::cerr << "CHECK failed at " << __FILE__ << ":" << __LINE__ << ": "       \
                      << #cond << "\n";                                                  \
            std::exit(1);                                                                \
        }                                                                                \
    } while (false)

void test_pixel_format_and_modes() {
    CHECK(bytes_per_pixel(PixelFormat::BGRA8) == 4);
    CHECK(bytes_per_pixel(PixelFormat::BGRX8) == 4);
    CHECK(bytes_per_pixel(PixelFormat::RGBA8) == 4);
    CHECK(bytes_per_pixel(PixelFormat::RGB8) == 3);
    CHECK(pixel_format_name(PixelFormat::BGRA8) == "BGRA8");

    CHECK(parse_capture_mode("monitor") == CaptureMode::Monitor);
    CHECK(parse_capture_mode("fullscreen") == CaptureMode::Monitor);
    CHECK(parse_capture_mode("window") == CaptureMode::Window);
    CHECK(!parse_capture_mode("invalid").has_value());
    CHECK(capture_mode_name(CaptureMode::Monitor) == "monitor");
    CHECK(capture_mode_name(CaptureMode::Window) == "window");
}

void test_owned_frame_copy_and_ppm_roundtrip() {
    // Source BGRA frame with padded stride to verify row stripping + channel conversion.
    const int w = 4;
    const int h = 3;
    const int padded_stride = w * 4 + 8;
    std::vector<uint8_t> raw(static_cast<size_t>(padded_stride) * static_cast<size_t>(h), 0xAA);
    for (int y = 0; y < h; ++y) {
        uint8_t* row = raw.data() + static_cast<size_t>(y) * static_cast<size_t>(padded_stride);
        for (int x = 0; x < w; ++x) {
            row[x * 4 + 0] = static_cast<uint8_t>(10 + x);  // B
            row[x * 4 + 1] = static_cast<uint8_t>(50 + y);  // G
            row[x * 4 + 2] = static_cast<uint8_t>(200 + x); // R
            row[x * 4 + 3] = 255;                           // A
        }
    }

    FrameView src;
    src.data = raw.data();
    src.width = w;
    src.height = h;
    src.stride = padded_stride;
    src.format = PixelFormat::BGRA8;
    src.origin_x = 100;
    src.origin_y = 200;
    src.dpr = 1.5f;
    src.seq = 42;

    OwnedFrame copied = OwnedFrame::copy_from(src);
    CHECK(!copied.empty());
    CHECK(copied.stride == w * 4);
    CHECK(copied.origin_x == 100 && copied.origin_y == 200);
    CHECK(copied.seq == 42);

    const auto tmp = std::filesystem::temp_directory_path() / "fishao_hud_test_roundtrip.ppm";
    std::string err;
    CHECK(write_frame_ppm(copied.view(), tmp, &err));

    OwnedFrame reloaded;
    CHECK(read_ppm_file(tmp, reloaded, &err));
    std::error_code ec;
    std::filesystem::remove(tmp, ec);

    CHECK(reloaded.width == w && reloaded.height == h);
    CHECK(reloaded.format == PixelFormat::RGB8);
    // Pixel (2, 1): R=202, G=51, B=12
    const size_t off = (1U * static_cast<size_t>(w) + 2U) * 3U;
    CHECK(reloaded.pixels[off + 0] == 202);
    CHECK(reloaded.pixels[off + 1] == 51);
    CHECK(reloaded.pixels[off + 2] == 12);
}

void test_file_replay_backend() {
    OwnedFrame frame;
    frame.width = 8;
    frame.height = 6;
    frame.stride = 24;
    frame.format = PixelFormat::RGB8;
    frame.pixels.assign(static_cast<size_t>(frame.stride) * static_cast<size_t>(frame.height), 77);

    FileReplayBackend replay(frame);
    CHECK(replay.backend_name() == "file-replay");
    CHECK(!replay.is_push_streaming());
    CHECK(!replay.is_ready());

    bool ready_fired = false;
    CHECK(replay.start([&]() { ready_fired = true; }, nullptr, nullptr));
    CHECK(ready_fired);
    CHECK(replay.is_ready());

    const auto gs = replay.poll_game_state();
    CHECK(gs.running && gs.visible && gs.focused);
    CHECK(gs.client_rect.width == 8 && gs.client_rect.height == 6);

    OwnedFrame out;
    CHECK(replay.grab_frame(out));
    CHECK(out.seq == 1);
    CHECK(replay.grab_frame(out));
    CHECK(out.seq == 2);

    replay.stop();
    CHECK(!replay.is_ready());
    CHECK(!replay.grab_frame(out));
}

void test_platform_factory() {
    CaptureConfig cfg;
    auto backend = create_platform_capture_backend(cfg);
    CHECK(backend != nullptr);
    CHECK(!backend->backend_name().empty());
    if (backend->backend_name() == "linux-wayland-pipewire") {
        CHECK(backend->active_mode() == CaptureMode::Window);
    } else {
        CHECK(backend->active_mode() == CaptureMode::Monitor);
    }
}

}  // namespace

int main() {
    test_pixel_format_and_modes();
    test_owned_frame_copy_and_ppm_roundtrip();
    test_file_replay_backend();
    test_platform_factory();
    std::cout << "All core capture tests passed.\n";
    return 0;
}
