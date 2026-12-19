#include <algorithm>
#include <atomic>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <filesystem>
#include <iomanip>
#include <iostream>
#include <mutex>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

#include "capture/backend.hpp"
#include "capture/file_replay.hpp"

namespace {

using namespace fishao::hud;

void print_usage(std::string_view prog) {
    std::cout
        << "Usage: " << prog << " [options]\n"
        << "  --info                  Print backend info and current FISHAO game state.\n"
        << "  --live                  Run live screen capture benchmark.\n"
        << "  --mode monitor|window   Capture mode (default: monitor = full screen).\n"
        << "  --seconds N             Live capture duration in seconds (default: 5).\n"
        << "  --fps N                 Target max FPS (default: 60).\n"
        << "  --save-ppm <path>       Save the first non-empty frame as a PPM image.\n"
        << "  --data-dir <path>       Directory for persisted Wayland ScreenCast restore token.\n"
        << "  --window-title <text>   Override target window title substring (default: FISHAO).\n"
        << "  --any-screen            Allow Monitor capture even when FISHAO is not running.\n"
        << "  --reset-selection       Clear saved OS screen capture selection (Wayland).\n"
        << "  --replay <file.ppm>     Run offline replay capture check from a PPM file.\n"
        << "  -h, --help              Show this help.\n";
}

double percentile(std::vector<double> values, double p) {
    if (values.empty()) {
        return 0.0;
    }
    std::sort(values.begin(), values.end());
    const size_t idx = std::min(
        values.size() - 1,
        static_cast<size_t>(p * static_cast<double>(values.size() - 1))
    );
    return values[idx];
}

void print_game_state(const GameWindowInfo& gs) {
    std::cout << "Game state:\n"
              << "  running: " << (gs.running ? "yes" : "no") << "\n"
              << "  visible: " << (gs.visible ? "yes" : "no") << "\n"
              << "  focused: " << (gs.focused ? "yes" : "no") << "\n";
    if (!gs.window_title.empty()) {
        std::cout << "  title:   " << gs.window_title << "\n";
    }
    if (!gs.client_rect.empty()) {
        std::cout << "  rect:    " << gs.client_rect.x << "," << gs.client_rect.y
                  << " " << gs.client_rect.width << "x" << gs.client_rect.height << "\n";
    }
    if (!gs.monitor_name.empty()) {
        std::cout << "  monitor: " << gs.monitor_name;
        if (gs.has_monitor_origin) {
            std::cout << " (" << gs.monitor_origin_x << "," << gs.monitor_origin_y << ")";
        }
        std::cout << "\n";
    }
}

}  // namespace

int main(int argc, char** argv) {
    CaptureConfig cfg;
    bool mode_info = false;
    bool mode_live = false;
    bool reset_selection = false;
    int duration_sec = 5;
    std::filesystem::path save_ppm_path;
    std::filesystem::path replay_path;

    for (int i = 1; i < argc; ++i) {
        std::string_view arg = argv[i];
        auto need_val = [&](std::string_view flag) -> const char* {
            if (i + 1 >= argc) {
                std::cerr << "Missing value for " << flag << "\n";
                std::exit(2);
            }
            return argv[++i];
        };

        if (arg == "-h" || arg == "--help") {
            print_usage(argv[0]);
            return 0;
        } else if (arg == "--info") {
            mode_info = true;
        } else if (arg == "--live") {
            mode_live = true;
        } else if (arg == "--mode") {
            const char* raw = need_val(arg);
            auto parsed = parse_capture_mode(raw);
            if (!parsed) {
                std::cerr << "Unknown --mode value: " << raw << " (use monitor or window)\n";
                return 2;
            }
            cfg.mode = *parsed;
        } else if (arg == "--seconds") {
            duration_sec = std::max(1, std::stoi(need_val(arg)));
        } else if (arg == "--fps") {
            cfg.max_fps = std::max(1, std::min(240, std::stoi(need_val(arg))));
        } else if (arg == "--save-ppm") {
            save_ppm_path = need_val(arg);
        } else if (arg == "--data-dir") {
            cfg.data_dir = need_val(arg);
        } else if (arg == "--window-title") {
            cfg.window_title_hint = need_val(arg);
        } else if (arg == "--any-screen") {
            cfg.allow_without_game = true;
        } else if (arg == "--reset-selection") {
            reset_selection = true;
        } else if (arg == "--replay") {
            replay_path = need_val(arg);
        } else {
            std::cerr << "Unknown option: " << arg << "\n";
            print_usage(argv[0]);
            return 2;
        }
    }

    if (!mode_info && !mode_live && !reset_selection && replay_path.empty()) {
        mode_info = true;
    }

    std::unique_ptr<ICaptureBackend> backend;
    if (!replay_path.empty()) {
        std::string err;
        backend = FileReplayBackend::from_ppm_file(replay_path, &err);
        if (!backend) {
            std::cerr << "Replay error: " << err << "\n";
            return 1;
        }
        mode_live = true;
    } else {
        backend = create_platform_capture_backend(cfg);
        if (!backend) {
            std::cerr << "No capture backend available for this platform.\n";
            return 1;
        }
    }

    if (reset_selection) {
        if (!backend->has_saved_selection_support()) {
            std::cout << "Saved selection reset is not applicable on " << backend->backend_name() << ".\n";
        } else if (backend->clear_saved_selection()) {
            std::cout << "Cleared saved capture selection.\n";
        } else {
            std::cout << "No saved capture selection found (or failed to clear).\n";
        }
        if (!mode_info && !mode_live) {
            return 0;
        }
    }

    std::cout << "Backend: " << backend->backend_name()
              << " | mode=" << capture_mode_name(backend->active_mode())
              << " | push=" << (backend->is_push_streaming() ? "yes" : "no") << "\n";
    if (const std::string note = backend->mode_warning(); !note.empty()) {
        std::cout << "Note: " << note << "\n";
    }

    const GameWindowInfo initial_state = backend->poll_game_state();
    print_game_state(initial_state);

    if (!mode_live) {
        return 0;
    }

    std::mutex mu;
    std::condition_variable cv;
    bool ready = false;
    bool failed = false;
    std::string error_msg;
    uint64_t pushed_frames = 0;
    bool saved_ppm = false;
    int last_w = 0;
    int last_h = 0;
    PixelFormat last_fmt = PixelFormat::BGRA8;
    float last_dpr = 1.0f;
    int last_ox = 0;
    int last_oy = 0;
    std::vector<double> frame_intervals_ms;
    double prev_push_sec = 0.0;

    auto on_ready = [&]() {
        {
            std::lock_guard<std::mutex> lock(mu);
            ready = true;
        }
        cv.notify_all();
    };
    auto on_error = [&](const std::string& err) {
        {
            std::lock_guard<std::mutex> lock(mu);
            failed = true;
            error_msg = err;
        }
        cv.notify_all();
    };
    auto on_frame = [&](const FrameView& fv) {
        if (fv.empty()) {
            return;
        }
        const double now = monotonic_seconds();
        std::lock_guard<std::mutex> lock(mu);
        ++pushed_frames;
        last_w = fv.width;
        last_h = fv.height;
        last_fmt = fv.format;
        last_dpr = fv.dpr;
        last_ox = fv.origin_x;
        last_oy = fv.origin_y;
        if (prev_push_sec > 0.0) {
            frame_intervals_ms.push_back((now - prev_push_sec) * 1000.0);
        }
        prev_push_sec = now;
        if (!save_ppm_path.empty() && !saved_ppm) {
            std::string ppm_err;
            if (write_frame_ppm(fv, save_ppm_path, &ppm_err)) {
                saved_ppm = true;
                std::cout << "Saved frame to " << save_ppm_path.string() << "\n";
            } else {
                std::cerr << "PPM save failed: " << ppm_err << "\n";
            }
        }
    };

    if (!backend->start(on_ready, on_frame, on_error)) {
        std::cerr << "Failed to start capture: " << backend->last_error() << "\n";
        return 1;
    }

    // Wait up to 90s for interactive portal pickers (e.g. Wayland ScreenCast).
    {
        std::unique_lock<std::mutex> lock(mu);
        cv.wait_for(lock, std::chrono::seconds(90), [&]() { return ready || failed; });
        if (failed) {
            std::cerr << "Capture error: " << error_msg << "\n";
            backend->stop();
            return 1;
        }
        if (!ready) {
            std::cerr << "Timed out waiting for capture to become ready.\n";
            backend->stop();
            return 1;
        }
    }

    std::cout << "Capture ready (" << backend->backend_name() << "). Measuring for "
              << duration_sec << "s...\n";

    const double started = monotonic_seconds();
    const double deadline = started + static_cast<double>(duration_sec);
    uint64_t pulled_frames = 0;
    std::vector<double> grab_ms;

    if (backend->is_push_streaming()) {
        while (monotonic_seconds() < deadline) {
            {
                std::lock_guard<std::mutex> lock(mu);
                if (failed) {
                    break;
                }
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(50));
        }
    } else {
        const auto period = std::chrono::microseconds(1000000 / std::max(1, cfg.max_fps));
        OwnedFrame frame;
        while (monotonic_seconds() < deadline) {
            const auto t0 = std::chrono::steady_clock::now();
            if (backend->grab_frame(frame) && !frame.empty()) {
                const auto t1 = std::chrono::steady_clock::now();
                grab_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());
                ++pulled_frames;
                last_w = frame.width;
                last_h = frame.height;
                last_fmt = frame.format;
                last_dpr = frame.dpr;
                last_ox = frame.origin_x;
                last_oy = frame.origin_y;
                if (!save_ppm_path.empty() && !saved_ppm) {
                    std::string ppm_err;
                    if (write_frame_ppm(frame.view(), save_ppm_path, &ppm_err)) {
                        saved_ppm = true;
                        std::cout << "Saved frame to " << save_ppm_path.string() << "\n";
                    } else {
                        std::cerr << "PPM save failed: " << ppm_err << "\n";
                    }
                }
            }
            const auto elapsed = std::chrono::steady_clock::now() - t0;
            if (elapsed < period) {
                std::this_thread::sleep_for(period - elapsed);
            }
        }
    }

    const double elapsed_sec = std::max(0.001, monotonic_seconds() - started);
    backend->stop();

    const uint64_t total_frames = backend->is_push_streaming() ? pushed_frames : pulled_frames;
    std::cout << std::fixed << std::setprecision(2);
    std::cout << "Summary:\n"
              << "  backend:  " << backend->backend_name() << "\n"
              << "  frames:   " << total_frames << " in " << elapsed_sec << "s ("
              << (static_cast<double>(total_frames) / elapsed_sec) << " FPS)\n";
    if (total_frames > 0) {
        std::cout << "  frame:    " << last_w << "x" << last_h
                  << " " << pixel_format_name(last_fmt)
                  << " origin=(" << last_ox << "," << last_oy << ")"
                  << " dpr=" << last_dpr << "\n";
    }
    if (!grab_ms.empty()) {
        std::cout << "  grab ms:  min=" << percentile(grab_ms, 0.0)
                  << " median=" << percentile(grab_ms, 0.5)
                  << " p95=" << percentile(grab_ms, 0.95)
                  << " max=" << percentile(grab_ms, 1.0) << "\n";
    }
    if (!frame_intervals_ms.empty()) {
        std::cout << "  push dt:  min=" << percentile(frame_intervals_ms, 0.0)
                  << " median=" << percentile(frame_intervals_ms, 0.5)
                  << " max=" << percentile(frame_intervals_ms, 1.0) << " ms\n";
    }
    if (!error_msg.empty()) {
        std::cerr << "  error:    " << error_msg << "\n";
        return 1;
    }
    return total_frames > 0 ? 0 : 1;
}
