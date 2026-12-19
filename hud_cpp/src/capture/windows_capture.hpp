#pragma once

#include <memory>
#include <string>
#include <string_view>

#include "capture/backend.hpp"
#include "capture/types.hpp"

namespace fishao::hud {

/**
 * Return true if `title` matches the FISHAO game window.
 *
 * Matches exact "FISHAO - Reborn" (case-insensitive) or any title containing
 * `hint` (case-insensitive) that does not contain known non-game substrings
 * (browsers, market/wiki tabs, editors, Discord, Explorer).
 */
bool is_matching_game_title(
    std::wstring_view title,
    std::wstring_view hint = L"FISHAO"
);

/** Convert a UTF-16 string view to UTF-8 (returns empty string on failure). */
std::string utf16_to_utf8(std::wstring_view ws);

/** Convert a UTF-8 string view to UTF-16 (returns empty string on failure). */
std::wstring utf8_to_utf16(std::string_view s);

/** Clamp `inner` to lie within `bounds`; returns an empty Rect if disjoint. */
Rect clamp_rect_to_bounds(const Rect& inner, const Rect& bounds) noexcept;

/** User-facing warning for CaptureMode::Window (WGC yellow border on older Win10). */
std::string window_mode_warning_text();

/**
 * Create the Windows capture backend.
 *
 * - CaptureMode::Monitor (default): DXGI Desktop Duplication with GDI BitBlt fallback.
 * - CaptureMode::Window (optional): Windows Graphics Capture (WGC) for the FISHAO
 *   window with GDI PrintWindow/BitBlt fallback. Reports a yellow-border caveat
 *   in mode_warning() for older Windows 10 builds.
 */
std::unique_ptr<ICaptureBackend> create_windows_capture_backend(const CaptureConfig& config);

}  // namespace fishao::hud
