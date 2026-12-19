#include "capture/backend.hpp"

#if defined(_WIN32)
#include "capture/windows_capture.hpp"
#elif defined(__linux__)
#include "capture/linux_capture.hpp"
#endif

namespace fishao::hud {

std::unique_ptr<ICaptureBackend> create_platform_capture_backend(const CaptureConfig& config) {
#if defined(_WIN32)
    return create_windows_capture_backend(config);
#elif defined(__linux__)
    return create_linux_capture_backend(config);
#else
    (void)config;
    return nullptr;
#endif
}

}  // namespace fishao::hud
