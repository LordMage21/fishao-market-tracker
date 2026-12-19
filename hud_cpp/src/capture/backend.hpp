#pragma once

#include <functional>
#include <memory>
#include <string>

#include "capture/types.hpp"

namespace fishao::hud {

using ReadyCallback = std::function<void()>;
using FrameCallback = std::function<void(const FrameView&)>;
using ErrorCallback = std::function<void(const std::string&)>;

/**
 * Cross-platform contract for passive game detection and screen capture.
 *
 * Push backends (Wayland PipeWire, Windows WGC) deliver frames asynchronously
 * through FrameCallback and also keep the latest frame accessible via grab_frame().
 * Pull backends (X11 XShm, Windows DXGI Desktop Duplication / GDI) produce
 * frames on demand when grab_frame() is called.
 */
class ICaptureBackend {
public:
    virtual ~ICaptureBackend() = default;

    /** Human-readable backend identifier (e.g. "linux-wayland-pipewire", "windows-dxgi"). */
    virtual std::string backend_name() const = 0;

    /** Effective capture mode currently active. */
    virtual CaptureMode active_mode() const = 0;

    /** True when frames are pushed asynchronously via FrameCallback. */
    virtual bool is_push_streaming() const = 0;

    /** Optional user-facing caveat for the active mode (e.g. yellow border on older Win10 WGC). */
    virtual std::string mode_warning() const { return {}; }

    /** Start the capture backend; invokes on_ready or on_error. */
    virtual bool start(
        ReadyCallback on_ready,
        FrameCallback on_frame,
        ErrorCallback on_error
    ) = 0;

    /** Stop capture and release all OS handles / threads / sessions. */
    virtual void stop() = 0;

    /** True once start() succeeded and capture is active. */
    virtual bool is_ready() const = 0;

    /** Lightweight Phase 0 check whether FISHAO is running / visible / focused. */
    virtual GameWindowInfo poll_game_state() = 0;

    /** Grab a frame (pull) or fetch a copy of the newest frame (push). */
    virtual bool grab_frame(OwnedFrame& out) = 0;

    /** True when the backend persists an OS capture selection (Wayland portal token). */
    virtual bool has_saved_selection_support() const { return false; }

    /** Forget any persisted capture selection token. */
    virtual bool clear_saved_selection() { return false; }

    /** Last error string recorded by the backend, if any. */
    virtual std::string last_error() const = 0;
};

/** Instantiate the native capture backend for the current OS. */
std::unique_ptr<ICaptureBackend> create_platform_capture_backend(const CaptureConfig& config);

}  // namespace fishao::hud
