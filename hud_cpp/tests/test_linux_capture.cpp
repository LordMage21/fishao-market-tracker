#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>

#if defined(__GNUC__) || defined(__clang__)
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wpedantic"
#endif
#include <spa/param/video/raw.h>
#if defined(__GNUC__) || defined(__clang__)
#pragma GCC diagnostic pop
#endif

#include "capture/linux_capture.hpp"

using namespace fishao::hud;

namespace {

// Always active even when CMake builds in Release mode (-DNDEBUG).
#define CHECK(cond)                                                                                \
    do {                                                                                           \
        if (!(cond)) {                                                                             \
            std::cerr << "CHECK failed at " << __FILE__ << ":" << __LINE__ << ": " #cond "\n";    \
            std::exit(1);                                                                          \
        }                                                                                          \
    } while (false)

class ScopedTempDir {
public:
    explicit ScopedTempDir(const std::string& name) {
        path_ = std::filesystem::temp_directory_path() / name;
        std::error_code ec;
        std::filesystem::remove_all(path_, ec);
        std::filesystem::create_directories(path_, ec);
    }

    ~ScopedTempDir() {
        std::error_code ec;
        std::filesystem::remove_all(path_, ec);
    }

    const std::filesystem::path& path() const noexcept { return path_; }

private:
    std::filesystem::path path_;
};

class ScopedEnvVar {
public:
    ScopedEnvVar(const char* name, const char* value) : name_(name) {
        const char* prev = std::getenv(name);
        if (prev != nullptr) {
            had_prev_ = true;
            prev_ = prev;
        }
        if (value != nullptr) {
            ::setenv(name, value, 1);
        } else {
            ::unsetenv(name);
        }
    }

    ~ScopedEnvVar() {
        if (had_prev_) {
            ::setenv(name_.c_str(), prev_.c_str(), 1);
        } else {
            ::unsetenv(name_.c_str());
        }
    }

private:
    std::string name_;
    bool had_prev_ = false;
    std::string prev_;
};

void write_bytes(const std::filesystem::path& path, const std::string& data) {
    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    CHECK(out.good());
    out.write(data.data(), static_cast<std::streamsize>(data.size()));
    CHECK(out.good());
}

void test_session_detection_and_override() {
    CHECK(is_wayland_session("wayland-0", "wayland"));
    CHECK(is_wayland_session("wayland-0", ""));
    CHECK(!is_wayland_session("wayland-0", "x11"));
    CHECK(!is_wayland_session("", "wayland"));
    CHECK(!is_wayland_session("", "x11"));
    CHECK(!is_wayland_session("", ""));

    // Explicit FISHAO_HUD_LINUX_BACKEND override takes precedence.
    CHECK(is_wayland_session("", "x11", "wayland"));
    CHECK(is_wayland_session("", "x11", "WAYLAND"));
    CHECK(!is_wayland_session("wayland-0", "wayland", "x11"));
    CHECK(!is_wayland_session("wayland-0", "wayland", "X11"));
    // Unknown override falls back to normal session detection.
    CHECK(is_wayland_session("wayland-0", "wayland", "unknown"));
    CHECK(!is_wayland_session("", "x11", "unknown"));

    CaptureConfig cfg;
    {
        ScopedEnvVar env("FISHAO_HUD_LINUX_BACKEND", "wayland");
        auto backend = create_linux_capture_backend(cfg);
        CHECK(backend != nullptr);
        CHECK(backend->backend_name() == "linux-wayland-pipewire");
    }
    {
        ScopedEnvVar env("FISHAO_HUD_LINUX_BACKEND", "x11");
        auto backend = create_linux_capture_backend(cfg);
        CHECK(backend != nullptr);
        CHECK(backend->backend_name() == "linux-x11-xshm");
    }
    {
        ScopedEnvVar env_override("FISHAO_HUD_LINUX_BACKEND", nullptr);
        ScopedEnvVar env_wl("WAYLAND_DISPLAY", "wayland-1");
        ScopedEnvVar env_type("XDG_SESSION_TYPE", "x11");
        CHECK(!is_wayland_session());
    }
    {
        ScopedEnvVar env_override("FISHAO_HUD_LINUX_BACKEND", nullptr);
        ScopedEnvVar env_wl("WAYLAND_DISPLAY", "wayland-1");
        ScopedEnvVar env_type("XDG_SESSION_TYPE", "wayland");
        CHECK(is_wayland_session());
    }
}

void test_proc_detection() {
    ScopedTempDir tmp("fishao_hud_test_proc");
    const auto missing = tmp.path() / "does_not_exist";
    CHECK(!is_fishao_running(missing));

    // Unrelated processes and non-digit directories must not match.
    write_bytes(tmp.path() / "101" / "cmdline", std::string("/usr/bin/bash\0-l\0", 17));
    write_bytes(tmp.path() / "self" / "cmdline", std::string("fishaogame.exe\0", 15));
    CHECK(!is_fishao_running(tmp.path()));

    // Missing cmdline inside a numeric PID directory must not crash.
    std::error_code ec;
    std::filesystem::create_directories(tmp.path() / "202", ec);
    CHECK(!is_fishao_running(tmp.path()));

    // Case-insensitive match with embedded NUL bytes (typical Wine cmdline).
    std::string wine_cmd;
    wine_cmd.append("wine-preloader");
    wine_cmd.push_back('\0');
    wine_cmd.append("C:\\Games\\FISHAO\\FishaoGame.EXE");
    wine_cmd.push_back('\0');
    write_bytes(tmp.path() / "303" / "cmdline", wine_cmd);
    CHECK(is_fishao_running(tmp.path()));
    CHECK(is_fishao_running(tmp.path(), "fishaogame.exe"));
    CHECK(!is_fishao_running(tmp.path(), "othergame.exe"));
}

void test_restore_tokens() {
    CHECK(screencast_token_path({}, CaptureMode::Monitor).empty());
    CHECK(screencast_token_path({}, CaptureMode::Window).empty());
    CHECK(load_screencast_token({}, CaptureMode::Monitor).empty());
    CHECK(!save_screencast_token({}, CaptureMode::Monitor, "tok"));
    CHECK(!clear_screencast_tokens({}));

    ScopedTempDir tmp("fishao_hud_test_tokens");
    const auto data_dir = tmp.path() / "nested" / "config";

    const auto mon_path = screencast_token_path(data_dir, CaptureMode::Monitor);
    const auto win_path = screencast_token_path(data_dir, CaptureMode::Window);
    CHECK(mon_path.filename() == "screencast_token");
    CHECK(win_path.filename() == "screencast_token_window");

    CHECK(load_screencast_token(data_dir, CaptureMode::Monitor).empty());
    CHECK(!save_screencast_token(data_dir, CaptureMode::Monitor, "   \n"));

    CHECK(save_screencast_token(data_dir, CaptureMode::Monitor, "  mon-token-123\n"));
    CHECK(save_screencast_token(data_dir, CaptureMode::Window, "win-token-456"));
    CHECK(load_screencast_token(data_dir, CaptureMode::Monitor) == "mon-token-123");
    CHECK(load_screencast_token(data_dir, CaptureMode::Window) == "win-token-456");

    CHECK(clear_screencast_tokens(data_dir));
    CHECK(!std::filesystem::exists(mon_path));
    CHECK(!std::filesystem::exists(win_path));
    CHECK(load_screencast_token(data_dir, CaptureMode::Monitor).empty());
    CHECK(load_screencast_token(data_dir, CaptureMode::Window).empty());
    CHECK(!clear_screencast_tokens(data_dir));
}

void test_spa_format_mapping() {
    CHECK(spa_video_format_to_pixel_format(SPA_VIDEO_FORMAT_BGRx) == PixelFormat::BGRX8);
    CHECK(spa_video_format_to_pixel_format(SPA_VIDEO_FORMAT_BGRA) == PixelFormat::BGRA8);
    CHECK(spa_video_format_to_pixel_format(SPA_VIDEO_FORMAT_RGBx) == PixelFormat::RGBA8);
    CHECK(spa_video_format_to_pixel_format(SPA_VIDEO_FORMAT_RGBA) == PixelFormat::RGBA8);
    CHECK(spa_video_format_to_pixel_format(SPA_VIDEO_FORMAT_RGB) == PixelFormat::RGB8);
    CHECK(!spa_video_format_to_pixel_format(SPA_VIDEO_FORMAT_UNKNOWN).has_value());
    CHECK(!spa_video_format_to_pixel_format(SPA_VIDEO_FORMAT_I420).has_value());
}

void test_backend_construction_and_safe_stop() {
    ScopedTempDir tmp("fishao_hud_test_backend");

    // Wayland always forces Window capture even when Monitor is requested.
    CaptureConfig wl_cfg;
    wl_cfg.mode = CaptureMode::Monitor;
    wl_cfg.data_dir = tmp.path();
    auto wl = create_linux_wayland_capture_backend(wl_cfg);
    CHECK(wl != nullptr);
    CHECK(wl->backend_name() == "linux-wayland-pipewire");
    CHECK(wl->active_mode() == CaptureMode::Window);
    CHECK(wl->is_push_streaming());
    CHECK(wl->has_saved_selection_support());
    CHECK(!wl->is_ready());
    CHECK(save_screencast_token(tmp.path(), CaptureMode::Window, "abc"));
    CHECK(wl->clear_saved_selection());
    CHECK(load_screencast_token(tmp.path(), CaptureMode::Window).empty());
    OwnedFrame out;
    CHECK(!wl->grab_frame(out));
    wl->stop();
    wl->stop();

    CaptureConfig x11_cfg;
    x11_cfg.mode = CaptureMode::Monitor;
    x11_cfg.data_dir = tmp.path();
    auto x11 = create_linux_x11_capture_backend(x11_cfg);
    CHECK(x11 != nullptr);
    CHECK(x11->backend_name() == "linux-x11-xshm");
    CHECK(x11->active_mode() == CaptureMode::Monitor);
    CHECK(!x11->is_push_streaming());
    CHECK(!x11->has_saved_selection_support());
    CHECK(!x11->clear_saved_selection());
    CHECK(!x11->is_ready());
    CHECK(!x11->grab_frame(out));
    x11->stop();
    x11->stop();
}

}  // namespace

int main() {
    test_session_detection_and_override();
    test_proc_detection();
    test_restore_tokens();
    test_spa_format_mapping();
    test_backend_construction_and_safe_stop();
    std::cout << "All Linux capture tests passed.\n";
    return 0;
}
