#pragma once

#include <filesystem>
#include <string>

#include "capture/backend.hpp"

namespace fishao::hud {

/**
 * Deterministic offline capture backend backed by an in-memory frame or PPM file.
 *
 * Used for headless unit tests, benchmarks, and detector development without
 * needing a live game window or display server.
 */
class FileReplayBackend final : public ICaptureBackend {
public:
    explicit FileReplayBackend(OwnedFrame frame, CaptureMode mode = CaptureMode::Monitor);
    static std::unique_ptr<FileReplayBackend> from_ppm_file(
        const std::filesystem::path& path,
        std::string* error = nullptr
    );

    std::string backend_name() const override { return "file-replay"; }
    CaptureMode active_mode() const override { return mode_; }
    bool is_push_streaming() const override { return false; }

    bool start(
        ReadyCallback on_ready,
        FrameCallback on_frame,
        ErrorCallback on_error
    ) override;
    void stop() override;
    bool is_ready() const override { return active_; }
    GameWindowInfo poll_game_state() override;
    bool grab_frame(OwnedFrame& out) override;
    std::string last_error() const override { return last_error_; }

private:
    OwnedFrame frame_;
    CaptureMode mode_;
    bool active_ = false;
    uint64_t seq_ = 0;
    std::string last_error_;
};

}  // namespace fishao::hud
