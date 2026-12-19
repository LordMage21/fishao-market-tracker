#pragma once

#include <cstdint>
#include <filesystem>
#include <memory>
#include <optional>
#include <string>
#include <string_view>

#include "capture/backend.hpp"

namespace fishao::hud {

/**
 * Determine whether the session should use Wayland capture.
 *
 * When backend_override is "wayland" or "x11" (case-insensitive), it takes
 * precedence. Otherwise returns true when wayland_display is non-empty and
 * xdg_session_type is not "x11" (matching fishao_market/shop/platform/linux.py).
 */
bool is_wayland_session(
    std::string_view wayland_display,
    std::string_view xdg_session_type,
    std::string_view backend_override = {}
) noexcept;

/** Read WAYLAND_DISPLAY, XDG_SESSION_TYPE and FISHAO_HUD_LINUX_BACKEND from env. */
bool is_wayland_session();

/**
 * Cheap Phase 0 check: scan <proc_root>/<pid>/cmdline for a case-insensitive
 * match of process_name_hint. Never throws on missing/unreadable entries.
 */
bool is_fishao_running(
    const std::filesystem::path& proc_root = std::filesystem::path("/proc"),
    std::string_view process_name_hint = "fishaogame.exe"
);

/**
 * Return the persisted Wayland ScreenCast restore-token file path for the
 * given capture mode, or an empty path when data_dir is empty.
 */
std::filesystem::path screencast_token_path(
    const std::filesystem::path& data_dir,
    CaptureMode mode
);

/** Load the persisted restore token (empty string if missing/unreadable). */
std::string load_screencast_token(
    const std::filesystem::path& data_dir,
    CaptureMode mode
);

/** Save a non-empty restore token for the given mode (creates parent dirs). */
bool save_screencast_token(
    const std::filesystem::path& data_dir,
    CaptureMode mode,
    std::string_view token
);

/** Remove both Monitor and Window persisted restore-token files. */
bool clear_screencast_tokens(const std::filesystem::path& data_dir);

/** Map a PipeWire/SPA enum spa_video_format value to PixelFormat. */
std::optional<PixelFormat> spa_video_format_to_pixel_format(uint32_t spa_format) noexcept;

/** Explicitly construct the Wayland ScreenCast + PipeWire backend. */
std::unique_ptr<ICaptureBackend> create_linux_wayland_capture_backend(const CaptureConfig& config);

/** Explicitly construct the X11 MIT-SHM / XCB backend. */
std::unique_ptr<ICaptureBackend> create_linux_x11_capture_backend(const CaptureConfig& config);

/**
 * Create the Linux capture backend (Wayland ScreenCast + PipeWire or X11 XShm).
 *
 * Automatically chooses Wayland when WAYLAND_DISPLAY is set (and XDG_SESSION_TYPE
 * is not explicitly "x11"), falling back to X11 MIT-SHM otherwise. Honors the
 * optional FISHAO_HUD_LINUX_BACKEND=wayland|x11 override.
 */
std::unique_ptr<ICaptureBackend> create_linux_capture_backend(const CaptureConfig& config);

}  // namespace fishao::hud
