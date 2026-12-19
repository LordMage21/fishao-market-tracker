#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <string>
#include <string_view>

#include "capture/windows_capture.hpp"

using namespace fishao::hud;

namespace {

int g_failures = 0;

void check_impl(bool condition, const char* expr, int line) {
    if (!condition) {
        std::cerr << "CHECK FAILED at line " << line << ": " << expr << "\n";
        ++g_failures;
    }
}

#define CHECK(expr) check_impl((expr), #expr, __LINE__)

void test_is_matching_game_title() {
    // Exact title and case-insensitivity.
    CHECK(is_matching_game_title(L"FISHAO - Reborn"));
    CHECK(is_matching_game_title(L"fishao - reborn"));
    CHECK(is_matching_game_title(L"Fishao - REBORN"));
    CHECK(is_matching_game_title(L"FISHAO - Reborn", L"CustomHint"));

    // Positive substring matches.
    CHECK(is_matching_game_title(L"FISHAO"));
    CHECK(is_matching_game_title(L"My fishao window"));
    CHECK(is_matching_game_title(L"Custom Game Window", L"custom game"));

    // Empty inputs.
    CHECK(!is_matching_game_title(L""));
    CHECK(!is_matching_game_title(L"FISHAO", L""));
    CHECK(!is_matching_game_title(L"Notepad"));

    // Excluded substrings (matching fishao_market/shop/platform/windows.py).
    CHECK(!is_matching_game_title(L"FISHAO Market"));
    CHECK(!is_matching_game_title(L"FISHAO Wiki - Google Chrome"));
    CHECK(!is_matching_game_title(L"FISHAO - Mozilla Firefox"));
    CHECK(!is_matching_game_title(L"FISHAO - Microsoft Edge"));
    CHECK(!is_matching_game_title(L"FISHAO - Brave"));
    CHECK(!is_matching_game_title(L"FISHAO - Opera"));
    CHECK(!is_matching_game_title(L"Discord - FISHAO"));
    CHECK(!is_matching_game_title(L"FISHAO - File Explorer"));
    CHECK(!is_matching_game_title(L"Visual Studio - fishao"));
    CHECK(!is_matching_game_title(L"Visual Studio Code - fishao"));
    CHECK(!is_matching_game_title(L"T3 Code - fishao"));
    CHECK(!is_matching_game_title(L"fishao-code-notes"));
}

void test_utf_roundtrip() {
    CHECK(utf8_to_utf16("").empty());
    CHECK(utf16_to_utf8(L"").empty());

    const std::string ascii = "FISHAO - Reborn";
    const std::wstring ascii_w = utf8_to_utf16(ascii);
    CHECK(ascii_w == L"FISHAO - Reborn");
    CHECK(utf16_to_utf8(ascii_w) == ascii);

    const std::string czech = "Naše dnešní ceny";
    const std::wstring czech_w = utf8_to_utf16(czech);
    CHECK(!czech_w.empty());
    CHECK(czech_w == L"Na\u0161e dne\u0161n\u00ed ceny");
    CHECK(utf16_to_utf8(czech_w) == czech);
}

void test_clamp_rect_to_bounds() {
    const Rect bounds{0, 0, 1920, 1080};

    const Rect inside = clamp_rect_to_bounds(Rect{100, 200, 800, 600}, bounds);
    CHECK(inside.x == 100 && inside.y == 200 && inside.width == 800 && inside.height == 600);

    const Rect clipped_tl = clamp_rect_to_bounds(Rect{-50, -30, 200, 100}, bounds);
    CHECK(clipped_tl.x == 0 && clipped_tl.y == 0 && clipped_tl.width == 150 && clipped_tl.height == 70);

    const Rect clipped_br = clamp_rect_to_bounds(Rect{1800, 1000, 300, 200}, bounds);
    CHECK(clipped_br.x == 1800 && clipped_br.y == 1000 && clipped_br.width == 120 && clipped_br.height == 80);

    // Secondary monitor to the left of primary (negative coordinates).
    const Rect left_mon{-1920, 0, 1920, 1080};
    const Rect left_clamped = clamp_rect_to_bounds(Rect{-2000, -10, 500, 300}, left_mon);
    CHECK(left_clamped.x == -1920 && left_clamped.y == 0 &&
          left_clamped.width == 420 && left_clamped.height == 290);

    CHECK(clamp_rect_to_bounds(Rect{2000, 0, 100, 100}, bounds).empty());
    CHECK(clamp_rect_to_bounds(Rect{0, 0, 0, 100}, bounds).empty());
    CHECK(clamp_rect_to_bounds(Rect{10, 10, 100, 100}, Rect{}).empty());
}

void test_monitor_backend() {
    CaptureConfig cfg;
    cfg.mode = CaptureMode::Monitor;
    cfg.allow_without_game = false;

    auto backend = create_windows_capture_backend(cfg);
    CHECK(backend != nullptr);
    if (!backend) {
        return;
    }
    CHECK(backend->active_mode() == CaptureMode::Monitor);
    CHECK(backend->mode_warning().empty());
    CHECK(!backend->is_push_streaming());
    CHECK(!backend->is_ready());
    CHECK(!backend->backend_name().empty());

    // Safe to call stop() before start().
    backend->stop();

    const GameWindowInfo gs = backend->poll_game_state();
    (void)gs;

    bool ready_fired = false;
    const bool started = backend->start([&]() { ready_fired = true; }, nullptr, nullptr);
    CHECK(started);
    CHECK(ready_fired);
    CHECK(backend->is_ready());
    const std::string name = backend->backend_name();
    CHECK(name == "windows-dxgi" || name == "windows-gdi-monitor");

    backend->stop();
    CHECK(!backend->is_ready());
    OwnedFrame frame;
    CHECK(!backend->grab_frame(frame));
}

void test_window_backend() {
    const std::string warn = window_mode_warning_text();
    CHECK(!warn.empty());
    CHECK(warn.find("yellow") != std::string::npos);
    CHECK(warn.find("border") != std::string::npos);

    CaptureConfig cfg;
    cfg.mode = CaptureMode::Window;

    auto backend = create_windows_capture_backend(cfg);
    CHECK(backend != nullptr);
    if (!backend) {
        return;
    }
    CHECK(backend->active_mode() == CaptureMode::Window);
    CHECK(backend->mode_warning() == warn);
    CHECK(!backend->is_push_streaming());
    CHECK(!backend->is_ready());
    CHECK(!backend->backend_name().empty());

    backend->stop();

    const GameWindowInfo gs = backend->poll_game_state();
    (void)gs;

    bool ready_fired = false;
    const bool started = backend->start([&]() { ready_fired = true; }, nullptr, nullptr);
    CHECK(started);
    CHECK(ready_fired);
    CHECK(backend->is_ready());
    const std::string name = backend->backend_name();
    CHECK(name == "windows-wgc" || name == "windows-gdi-window");

    backend->stop();
    CHECK(!backend->is_ready());
    OwnedFrame frame;
    CHECK(!backend->grab_frame(frame));
}

}  // namespace

int main() {
    test_is_matching_game_title();
    test_utf_roundtrip();
    test_clamp_rect_to_bounds();
    test_monitor_backend();
    test_window_backend();

    if (g_failures != 0) {
        std::cerr << g_failures << " Windows capture test(s) failed.\n";
        return 1;
    }
    std::cout << "All Windows capture tests passed.\n";
    return 0;
}
