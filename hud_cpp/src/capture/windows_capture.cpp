#include "capture/windows_capture.hpp"

#if defined(_WIN32)

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif

#include <windows.h>

#include <d3d11.h>
#include <dwmapi.h>
#include <dxgi1_2.h>
#include <roapi.h>
#include <shellscalingapi.h>
#include <winstring.h>
#include <wrl/client.h>

#include <windows.foundation.h>
#include <windows.graphics.h>
#include <windows.graphics.directx.h>
#include <windows.graphics.directx.direct3d11.h>
#include <windows.graphics.directx.direct3d11.interop.h>
#include <windows.graphics.capture.h>
#include <windows.graphics.capture.interop.h>

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <limits>
#include <mutex>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>

#ifndef PW_RENDERFULLCONTENT
#define PW_RENDERFULLCONTENT 0x00000002u
#endif

namespace fishao::hud {
namespace {

using Microsoft::WRL::ComPtr;

constexpr wchar_t kExactGameTitle[] = L"FISHAO - Reborn";
constexpr wchar_t kGraphicsCaptureItemClass[] =
    L"Windows.Graphics.Capture.GraphicsCaptureItem";
constexpr wchar_t kCaptureFramePoolClass[] =
    L"Windows.Graphics.Capture.Direct3D11CaptureFramePool";

// Kept in sync with fishao_market/shop/platform/windows.py.
constexpr std::array<std::wstring_view, 12> kExcludedTitleSubstrings = {
    L"market",
    L"wiki",
    L"chrome",
    L"firefox",
    L"edge",
    L"brave",
    L"opera",
    L"discord",
    L"explorer",
    L"visual studio",
    L"code",
    L"t3 code",
};

constexpr D3D_FEATURE_LEVEL kFeatureLevels[] = {
    D3D_FEATURE_LEVEL_11_1,
    D3D_FEATURE_LEVEL_11_0,
    D3D_FEATURE_LEVEL_10_1,
    D3D_FEATURE_LEVEL_10_0,
};

constexpr int kMinValidDpi = 48;
constexpr int kMaxValidDpi = 960;

using GetDpiForWindowFn = UINT(WINAPI*)(HWND);
using GetDpiForMonitorFn = HRESULT(WINAPI*)(HMONITOR, MONITOR_DPI_TYPE, UINT*, UINT*);
using CreateDirect3D11DeviceFromDXGIDeviceFn =
    HRESULT(WINAPI*)(IDXGIDevice*, IInspectable**);

wchar_t ascii_to_lower(wchar_t ch) noexcept {
    if (ch >= L'A' && ch <= L'Z') {
        return static_cast<wchar_t>(ch + (L'a' - L'A'));
    }
    return ch;
}

bool equals_ignore_case_ascii(std::wstring_view a, std::wstring_view b) noexcept {
    if (a.size() != b.size()) {
        return false;
    }
    for (std::size_t i = 0; i < a.size(); ++i) {
        if (ascii_to_lower(a[i]) != ascii_to_lower(b[i])) {
            return false;
        }
    }
    return true;
}

bool contains_ignore_case_ascii(
    std::wstring_view haystack,
    std::wstring_view needle
) noexcept {
    if (needle.empty()) {
        return false;
    }
    if (needle.size() > haystack.size()) {
        return false;
    }
    const std::size_t last_start = haystack.size() - needle.size();
    for (std::size_t i = 0; i <= last_start; ++i) {
        bool matched = true;
        for (std::size_t j = 0; j < needle.size(); ++j) {
            if (ascii_to_lower(haystack[i + j]) != ascii_to_lower(needle[j])) {
                matched = false;
                break;
            }
        }
        if (matched) {
            return true;
        }
    }
    return false;
}

Rect rect_from_win32(const RECT& r) noexcept {
    return Rect{
        static_cast<int>(r.left),
        static_cast<int>(r.top),
        std::max(0, static_cast<int>(r.right - r.left)),
        std::max(0, static_cast<int>(r.bottom - r.top)),
    };
}

bool rects_equal(const Rect& a, const Rect& b) noexcept {
    return a.x == b.x && a.y == b.y && a.width == b.width && a.height == b.height;
}

bool is_supported_capture_format(DXGI_FORMAT fmt) noexcept {
    return fmt == DXGI_FORMAT_B8G8R8A8_UNORM || fmt == DXGI_FORMAT_B8G8R8X8_UNORM;
}

struct HStringHolder {
    HSTRING value = nullptr;

    HStringHolder() = default;
    ~HStringHolder() { reset(); }

    HStringHolder(const HStringHolder&) = delete;
    HStringHolder& operator=(const HStringHolder&) = delete;

    HStringHolder(HStringHolder&& other) noexcept
        : value(std::exchange(other.value, nullptr)) {}

    HStringHolder& operator=(HStringHolder&& other) noexcept {
        if (this != &other) {
            reset();
            value = std::exchange(other.value, nullptr);
        }
        return *this;
    }

    void reset() noexcept {
        if (value != nullptr) {
            WindowsDeleteString(value);
            value = nullptr;
        }
    }

    HRESULT assign(std::wstring_view text) noexcept {
        reset();
        if (text.size() > static_cast<std::size_t>(std::numeric_limits<UINT32>::max())) {
            return E_INVALIDARG;
        }
        return WindowsCreateString(
            text.data(),
            static_cast<UINT32>(text.size()),
            &value
        );
    }
};

void close_closable(IUnknown* obj) noexcept {
    if (obj == nullptr) {
        return;
    }
    ComPtr<::ABI::Windows::Foundation::IClosable> closable;
    if (SUCCEEDED(obj->QueryInterface(IID_PPV_ARGS(&closable))) && closable) {
        (void)closable->Close();
    }
}

struct ClosableGuard {
    IUnknown* obj = nullptr;
    ~ClosableGuard() { close_closable(obj); }
};

std::wstring read_window_title(HWND hwnd) {
    if (hwnd == nullptr) {
        return {};
    }
    const int len = GetWindowTextLengthW(hwnd);
    if (len <= 0) {
        return {};
    }
    std::wstring buf(static_cast<std::size_t>(len) + 1u, L'\0');
    const int copied = GetWindowTextW(hwnd, buf.data(), len + 1);
    if (copied <= 0) {
        return {};
    }
    buf.resize(static_cast<std::size_t>(copied));
    return buf;
}

struct MonitorDetails {
    HMONITOR handle = nullptr;
    Rect rect{};
    std::string name;
};

MonitorDetails query_monitor_details(HMONITOR hmon) {
    MonitorDetails out;
    if (hmon == nullptr) {
        return out;
    }
    MONITORINFOEXW mi{};
    mi.cbSize = sizeof(mi);
    if (!GetMonitorInfoW(hmon, &mi)) {
        return out;
    }
    out.handle = hmon;
    out.rect = rect_from_win32(mi.rcMonitor);
    out.name = utf16_to_utf8(mi.szDevice);
    return out;
}

MonitorDetails monitor_for_window(HWND hwnd) {
    if (hwnd == nullptr) {
        return {};
    }
    return query_monitor_details(MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST));
}

MonitorDetails primary_monitor_details() {
    return query_monitor_details(MonitorFromPoint(POINT{0, 0}, MONITOR_DEFAULTTOPRIMARY));
}

float query_dpi_scale(HWND hwnd, HMONITOR hmon) noexcept {
    // 1. Per-window DPI (Windows 10 1607+), resolved dynamically for portability.
    if (hwnd != nullptr) {
        static GetDpiForWindowFn get_dpi_for_window = []() noexcept -> GetDpiForWindowFn {
            HMODULE user32 = GetModuleHandleW(L"user32.dll");
            if (user32 == nullptr) {
                return nullptr;
            }
            return reinterpret_cast<GetDpiForWindowFn>(
                GetProcAddress(user32, "GetDpiForWindow")
            );
        }();
        if (get_dpi_for_window != nullptr) {
            const UINT dpi = get_dpi_for_window(hwnd);
            if (dpi >= static_cast<UINT>(kMinValidDpi) &&
                dpi <= static_cast<UINT>(kMaxValidDpi)) {
                return static_cast<float>(dpi) / 96.0f;
            }
        }
    }

    // 2. Per-monitor effective DPI via shcore.dll (Windows 8.1+).
    if (hmon != nullptr) {
        struct ShcoreHolder {
            HMODULE module = nullptr;
            bool owns_module = false;
            GetDpiForMonitorFn get_dpi_for_monitor = nullptr;

            ShcoreHolder() noexcept {
                module = GetModuleHandleW(L"shcore.dll");
                if (module == nullptr) {
                    module = LoadLibraryExW(
                        L"shcore.dll",
                        nullptr,
                        LOAD_LIBRARY_SEARCH_SYSTEM32
                    );
                    owns_module = (module != nullptr);
                }
                if (module != nullptr) {
                    get_dpi_for_monitor = reinterpret_cast<GetDpiForMonitorFn>(
                        GetProcAddress(module, "GetDpiForMonitor")
                    );
                }
            }

            ~ShcoreHolder() {
                if (owns_module && module != nullptr) {
                    FreeLibrary(module);
                }
            }
        };
        static ShcoreHolder shcore;
        if (shcore.get_dpi_for_monitor != nullptr) {
            UINT dpi_x = 0;
            UINT dpi_y = 0;
            if (SUCCEEDED(shcore.get_dpi_for_monitor(
                    hmon,
                    MDT_EFFECTIVE_DPI,
                    &dpi_x,
                    &dpi_y
                )) &&
                dpi_x >= static_cast<UINT>(kMinValidDpi) &&
                dpi_x <= static_cast<UINT>(kMaxValidDpi)) {
                return static_cast<float>(dpi_x) / 96.0f;
            }
        }
    }

    // 3. Legacy GDI desktop DC fallback.
    HDC dc = GetDC(nullptr);
    if (dc != nullptr) {
        const int dpi = GetDeviceCaps(dc, LOGPIXELSX);
        ReleaseDC(nullptr, dc);
        if (dpi >= kMinValidDpi && dpi <= kMaxValidDpi) {
            return static_cast<float>(dpi) / 96.0f;
        }
    }
    return 1.0f;
}

Rect query_window_capture_bounds(HWND hwnd) noexcept {
    RECT rc{};
    if (SUCCEEDED(DwmGetWindowAttribute(
            hwnd,
            DWMWA_EXTENDED_FRAME_BOUNDS,
            &rc,
            sizeof(rc)
        ))) {
        Rect extended = rect_from_win32(rc);
        if (!extended.empty()) {
            return extended;
        }
    }
    if (GetWindowRect(hwnd, &rc)) {
        return rect_from_win32(rc);
    }
    return {};
}

struct EnumWindowsContext {
    std::wstring_view hint;
    HWND found = nullptr;
};

BOOL CALLBACK enum_windows_proc(HWND hwnd, LPARAM lparam) {
    auto* ctx = reinterpret_cast<EnumWindowsContext*>(lparam);
    if (ctx == nullptr || IsWindowVisible(hwnd) == FALSE) {
        return TRUE;
    }
    const std::wstring title = read_window_title(hwnd);
    if (title.empty()) {
        return TRUE;
    }
    if (is_matching_game_title(title, ctx->hint)) {
        ctx->found = hwnd;
        return FALSE;
    }
    return TRUE;
}

struct FoundGameWindow {
    HWND hwnd = nullptr;
    GameWindowInfo info{};
    MonitorDetails monitor{};
};

FoundGameWindow build_game_window(HWND hwnd) {
    FoundGameWindow result;
    result.hwnd = hwnd;
    if (hwnd == nullptr) {
        return result;
    }

    result.info.running = true;
    const bool visible_flag = IsWindowVisible(hwnd) != FALSE && IsIconic(hwnd) == FALSE;
    result.info.focused = (GetForegroundWindow() == hwnd);
    result.info.window_title = utf16_to_utf8(read_window_title(hwnd));

    RECT client_rc{};
    if (!GetClientRect(hwnd, &client_rc)) {
        result.info.visible = visible_flag;
        return result;
    }

    POINT top_left{client_rc.left, client_rc.top};
    if (!ClientToScreen(hwnd, &top_left)) {
        result.hwnd = nullptr;
        result.info = GameWindowInfo{};
        return result;
    }

    const int width = std::max(0, static_cast<int>(client_rc.right - client_rc.left));
    const int height = std::max(0, static_cast<int>(client_rc.bottom - client_rc.top));
    result.info.client_rect = Rect{
        static_cast<int>(top_left.x),
        static_cast<int>(top_left.y),
        width,
        height,
    };
    result.info.visible = visible_flag && width > 0 && height > 0;

    result.monitor = monitor_for_window(hwnd);
    if (result.monitor.handle != nullptr) {
        result.info.has_monitor_origin = true;
        result.info.monitor_origin_x = result.monitor.rect.x;
        result.info.monitor_origin_y = result.monitor.rect.y;
        result.info.monitor_name = result.monitor.name;
    }
    return result;
}

FoundGameWindow find_fishao_window(std::wstring_view hint) {
    HWND hwnd = nullptr;

    // Fast path for the standard exact title before enumerating all windows.
    HWND exact = FindWindowW(nullptr, kExactGameTitle);
    if (exact != nullptr &&
        IsWindowVisible(exact) != FALSE &&
        is_matching_game_title(kExactGameTitle, hint)) {
        hwnd = exact;
    }

    if (hwnd == nullptr) {
        EnumWindowsContext ctx{hint, nullptr};
        EnumWindows(enum_windows_proc, reinterpret_cast<LPARAM>(&ctx));
        hwnd = ctx.found;
    }

    return build_game_window(hwnd);
}

bool ensure_staging_texture(
    ID3D11Device* device,
    ComPtr<ID3D11Texture2D>& staging_tex,
    UINT width,
    UINT height,
    DXGI_FORMAT format
) {
    if (device == nullptr || width == 0 || height == 0) {
        return false;
    }
    if (staging_tex) {
        D3D11_TEXTURE2D_DESC existing{};
        staging_tex->GetDesc(&existing);
        if (existing.Width == width &&
            existing.Height == height &&
            existing.Format == format) {
            return true;
        }
        staging_tex.Reset();
    }

    D3D11_TEXTURE2D_DESC desc{};
    desc.Width = width;
    desc.Height = height;
    desc.MipLevels = 1;
    desc.ArraySize = 1;
    desc.Format = format;
    desc.SampleDesc.Count = 1;
    desc.SampleDesc.Quality = 0;
    desc.Usage = D3D11_USAGE_STAGING;
    desc.BindFlags = 0;
    desc.CPUAccessFlags = D3D11_CPU_ACCESS_READ;
    desc.MiscFlags = 0;
    return SUCCEEDED(device->CreateTexture2D(&desc, nullptr, &staging_tex)) && staging_tex;
}

bool copy_texture_to_staging(
    ID3D11Device* device,
    ID3D11DeviceContext* context,
    ID3D11Texture2D* src_tex,
    ComPtr<ID3D11Texture2D>& staging_tex,
    D3D11_TEXTURE2D_DESC& out_desc
) {
    if (device == nullptr || context == nullptr || src_tex == nullptr) {
        return false;
    }
    src_tex->GetDesc(&out_desc);
    if (!is_supported_capture_format(out_desc.Format) ||
        out_desc.SampleDesc.Count != 1 ||
        out_desc.Width == 0 ||
        out_desc.Height == 0) {
        return false;
    }
    if (!ensure_staging_texture(
            device,
            staging_tex,
            out_desc.Width,
            out_desc.Height,
            out_desc.Format
        )) {
        return false;
    }
    context->CopyResource(staging_tex.Get(), src_tex);
    return true;
}

bool read_staging_to_frame(
    ID3D11DeviceContext* context,
    ID3D11Texture2D* staging_tex,
    UINT copy_width,
    UINT copy_height,
    OwnedFrame& out
) {
    if (context == nullptr || staging_tex == nullptr || copy_width == 0 || copy_height == 0) {
        return false;
    }
    D3D11_MAPPED_SUBRESOURCE mapped{};
    if (FAILED(context->Map(staging_tex, 0, D3D11_MAP_READ, 0, &mapped)) ||
        mapped.pData == nullptr) {
        return false;
    }

    constexpr UINT kBytesPerPixel = 4u;
    const UINT tight_stride = copy_width * kBytesPerPixel;
    bool ok = false;
    if (mapped.RowPitch >= tight_stride) {
        const std::size_t total_bytes =
            static_cast<std::size_t>(tight_stride) * static_cast<std::size_t>(copy_height);
        out.width = static_cast<int>(copy_width);
        out.height = static_cast<int>(copy_height);
        out.stride = static_cast<int>(tight_stride);
        out.format = PixelFormat::BGRA8;
        out.pixels.resize(total_bytes);

        const auto* src_bytes = static_cast<const uint8_t*>(mapped.pData);
        for (UINT y = 0; y < copy_height; ++y) {
            const uint8_t* src_row =
                src_bytes + static_cast<std::size_t>(y) * static_cast<std::size_t>(mapped.RowPitch);
            uint8_t* dst_row =
                out.pixels.data() + static_cast<std::size_t>(y) * static_cast<std::size_t>(tight_stride);
            std::memcpy(dst_row, src_row, tight_stride);
        }
        ok = true;
    }

    context->Unmap(staging_tex, 0);
    return ok;
}

struct GdiBuffer {
    HDC mem_dc = nullptr;
    HBITMAP bitmap = nullptr;
    HGDIOBJ prev_obj = nullptr;
    void* bits = nullptr;
    int width = 0;
    int height = 0;

    ~GdiBuffer() { reset(); }

    void reset() noexcept {
        if (mem_dc != nullptr && prev_obj != nullptr) {
            SelectObject(mem_dc, prev_obj);
        }
        prev_obj = nullptr;
        if (bitmap != nullptr) {
            DeleteObject(bitmap);
            bitmap = nullptr;
        }
        if (mem_dc != nullptr) {
            DeleteDC(mem_dc);
            mem_dc = nullptr;
        }
        bits = nullptr;
        width = 0;
        height = 0;
    }

    bool ensure(int w, int h) noexcept {
        if (w <= 0 || h <= 0) {
            return false;
        }
        if (mem_dc != nullptr && bitmap != nullptr && bits != nullptr &&
            width == w && height == h) {
            return true;
        }
        reset();

        HDC screen_dc = GetDC(nullptr);
        if (screen_dc == nullptr) {
            return false;
        }
        mem_dc = CreateCompatibleDC(screen_dc);
        BITMAPINFO bmi{};
        bmi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
        bmi.bmiHeader.biWidth = w;
        // Negative height requests a top-down DIB matching PixelFormat::BGRA8 memory order.
        bmi.bmiHeader.biHeight = -h;
        bmi.bmiHeader.biPlanes = 1;
        bmi.bmiHeader.biBitCount = 32;
        bmi.bmiHeader.biCompression = BI_RGB;
        bitmap = CreateDIBSection(screen_dc, &bmi, DIB_RGB_COLORS, &bits, nullptr, 0);
        ReleaseDC(nullptr, screen_dc);

        if (mem_dc == nullptr || bitmap == nullptr || bits == nullptr) {
            reset();
            return false;
        }
        prev_obj = SelectObject(mem_dc, bitmap);
        if (prev_obj == nullptr || prev_obj == HGDI_ERROR) {
            prev_obj = nullptr;
            reset();
            return false;
        }
        width = w;
        height = h;
        return true;
    }

    bool copy_to_frame(OwnedFrame& out) const {
        if (bits == nullptr || width <= 0 || height <= 0) {
            return false;
        }
        GdiFlush();
        const int stride = width * 4;
        const std::size_t total_bytes =
            static_cast<std::size_t>(stride) * static_cast<std::size_t>(height);
        out.width = width;
        out.height = height;
        out.stride = stride;
        out.format = PixelFormat::BGRA8;
        out.pixels.resize(total_bytes);
        std::memcpy(out.pixels.data(), bits, total_bytes);
        return true;
    }
};

struct DxgiState {
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    ComPtr<IDXGIOutputDuplication> duplication;
    ComPtr<ID3D11Texture2D> staging_tex;
    Rect monitor_rect{};
    Rect requested_monitor_rect{};

    void reset() noexcept {
        staging_tex.Reset();
        duplication.Reset();
        context.Reset();
        device.Reset();
        monitor_rect = Rect{};
        requested_monitor_rect = Rect{};
    }

    bool init_for_monitor(const Rect& target_rect, std::string* error_out) {
        reset();

        ComPtr<IDXGIFactory1> factory;
        HRESULT hr = CreateDXGIFactory1(IID_PPV_ARGS(&factory));
        if (FAILED(hr) || !factory) {
            if (error_out != nullptr) {
                *error_out = "CreateDXGIFactory1 failed";
            }
            return false;
        }

        const int center_x = target_rect.x + target_rect.width / 2;
        const int center_y = target_rect.y + target_rect.height / 2;

        ComPtr<IDXGIAdapter1> matched_adapter;
        ComPtr<IDXGIOutput> matched_output;
        Rect matched_rect{};

        ComPtr<IDXGIAdapter1> fallback_adapter;
        ComPtr<IDXGIOutput> fallback_output;
        Rect fallback_rect{};

        for (UINT ai = 0;; ++ai) {
            ComPtr<IDXGIAdapter1> adapter;
            if (factory->EnumAdapters1(ai, &adapter) == DXGI_ERROR_NOT_FOUND || !adapter) {
                break;
            }
            for (UINT oi = 0;; ++oi) {
                ComPtr<IDXGIOutput> output;
                if (adapter->EnumOutputs(oi, &output) == DXGI_ERROR_NOT_FOUND || !output) {
                    break;
                }
                DXGI_OUTPUT_DESC desc{};
                if (FAILED(output->GetDesc(&desc)) || desc.AttachedToDesktop == FALSE) {
                    continue;
                }
                const Rect out_rect = rect_from_win32(desc.DesktopCoordinates);
                if (!fallback_output) {
                    fallback_adapter = adapter;
                    fallback_output = output;
                    fallback_rect = out_rect;
                }
                if (!target_rect.empty()) {
                    if (rects_equal(out_rect, target_rect) ||
                        (out_rect.x == target_rect.x && out_rect.y == target_rect.y)) {
                        matched_adapter = adapter;
                        matched_output = output;
                        matched_rect = out_rect;
                        break;
                    }
                    if (!matched_output &&
                        center_x >= out_rect.x && center_x < out_rect.right() &&
                        center_y >= out_rect.y && center_y < out_rect.bottom()) {
                        matched_adapter = adapter;
                        matched_output = output;
                        matched_rect = out_rect;
                    }
                } else if (out_rect.x == 0 && out_rect.y == 0) {
                    matched_adapter = adapter;
                    matched_output = output;
                    matched_rect = out_rect;
                    break;
                }
            }
            if (matched_output &&
                (target_rect.empty() ||
                 rects_equal(matched_rect, target_rect) ||
                 (matched_rect.x == target_rect.x && matched_rect.y == target_rect.y))) {
                break;
            }
        }

        if (!matched_output) {
            matched_adapter = std::move(fallback_adapter);
            matched_output = std::move(fallback_output);
            matched_rect = fallback_rect;
        }
        if (!matched_adapter || !matched_output) {
            if (error_out != nullptr) {
                *error_out = "No attached DXGI desktop output found";
            }
            return false;
        }

        // Desktop Duplication must use a D3D11 device created on the output's own adapter,
        // which requires D3D_DRIVER_TYPE_UNKNOWN when a non-null adapter is passed.
        hr = D3D11CreateDevice(
            matched_adapter.Get(),
            D3D_DRIVER_TYPE_UNKNOWN,
            nullptr,
            D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            kFeatureLevels,
            static_cast<UINT>(std::size(kFeatureLevels)),
            D3D11_SDK_VERSION,
            &device,
            nullptr,
            &context
        );
        if (FAILED(hr) || !device || !context) {
            if (error_out != nullptr) {
                *error_out = "D3D11CreateDevice for DXGI duplication failed";
            }
            reset();
            return false;
        }

        ComPtr<IDXGIOutput1> output1;
        hr = matched_output.As(&output1);
        if (FAILED(hr) || !output1) {
            if (error_out != nullptr) {
                *error_out = "IDXGIOutput1 interface unavailable";
            }
            reset();
            return false;
        }

        hr = output1->DuplicateOutput(device.Get(), &duplication);
        if (FAILED(hr) || !duplication) {
            if (error_out != nullptr) {
                *error_out = "IDXGIOutput1::DuplicateOutput failed";
            }
            reset();
            return false;
        }

        monitor_rect = matched_rect;
        requested_monitor_rect = target_rect;
        return true;
    }
};

struct WgcState {
    ComPtr<ID3D11Device> device;
    ComPtr<ID3D11DeviceContext> context;
    ComPtr<ID3D11Texture2D> staging_tex;
    ComPtr<::ABI::Windows::Graphics::DirectX::Direct3D11::IDirect3DDevice> winrt_device;
    ComPtr<IGraphicsCaptureItemInterop> item_interop;
#if defined(__x_ABI_CWindows_CGraphics_CCapture_CIDirect3D11CaptureFramePoolStatics2_INTERFACE_DEFINED__)
    ComPtr<::ABI::Windows::Graphics::Capture::IDirect3D11CaptureFramePoolStatics2> pool_statics2;
#endif
    ComPtr<::ABI::Windows::Graphics::Capture::IGraphicsCaptureItem> item;
    ComPtr<::ABI::Windows::Graphics::Capture::IDirect3D11CaptureFramePool> frame_pool;
    ComPtr<::ABI::Windows::Graphics::Capture::IGraphicsCaptureSession> session;
    ::ABI::Windows::Graphics::SizeInt32 pool_size{};
    HWND target_hwnd = nullptr;

    void close_session() noexcept {
        if (session) {
            close_closable(session.Get());
            session.Reset();
        }
        if (frame_pool) {
            close_closable(frame_pool.Get());
            frame_pool.Reset();
        }
        item.Reset();
        staging_tex.Reset();
        pool_size = ::ABI::Windows::Graphics::SizeInt32{};
        target_hwnd = nullptr;
    }

    void reset() noexcept {
        close_session();
        winrt_device.Reset();
        context.Reset();
        device.Reset();
        item_interop.Reset();
#if defined(__x_ABI_CWindows_CGraphics_CCapture_CIDirect3D11CaptureFramePoolStatics2_INTERFACE_DEFINED__)
        pool_statics2.Reset();
#endif
    }

    bool init_runtime(std::string* error_out) {
        reset();
#if !defined(__x_ABI_CWindows_CGraphics_CCapture_CIDirect3D11CaptureFramePoolStatics2_INTERFACE_DEFINED__)
        if (error_out != nullptr) {
            *error_out = "Windows SDK lacks IDirect3D11CaptureFramePoolStatics2";
        }
        return false;
#else
        HMODULE d3d11_mod = GetModuleHandleW(L"d3d11.dll");
        if (d3d11_mod == nullptr) {
            if (error_out != nullptr) {
                *error_out = "d3d11.dll not loaded";
            }
            return false;
        }
        const auto create_winrt_d3d =
            reinterpret_cast<CreateDirect3D11DeviceFromDXGIDeviceFn>(
                GetProcAddress(d3d11_mod, "CreateDirect3D11DeviceFromDXGIDevice")
            );
        if (create_winrt_d3d == nullptr) {
            if (error_out != nullptr) {
                *error_out = "CreateDirect3D11DeviceFromDXGIDevice unavailable";
            }
            return false;
        }

        HRESULT hr = D3D11CreateDevice(
            nullptr,
            D3D_DRIVER_TYPE_HARDWARE,
            nullptr,
            D3D11_CREATE_DEVICE_BGRA_SUPPORT,
            kFeatureLevels,
            static_cast<UINT>(std::size(kFeatureLevels)),
            D3D11_SDK_VERSION,
            &device,
            nullptr,
            &context
        );
        if (FAILED(hr) || !device || !context) {
            hr = D3D11CreateDevice(
                nullptr,
                D3D_DRIVER_TYPE_WARP,
                nullptr,
                D3D11_CREATE_DEVICE_BGRA_SUPPORT,
                kFeatureLevels,
                static_cast<UINT>(std::size(kFeatureLevels)),
                D3D11_SDK_VERSION,
                &device,
                nullptr,
                &context
            );
        }
        if (FAILED(hr) || !device || !context) {
            if (error_out != nullptr) {
                *error_out = "D3D11CreateDevice for WGC failed";
            }
            reset();
            return false;
        }

        ComPtr<IDXGIDevice> dxgi_device;
        hr = device.As(&dxgi_device);
        if (FAILED(hr) || !dxgi_device) {
            if (error_out != nullptr) {
                *error_out = "IDXGIDevice interface unavailable";
            }
            reset();
            return false;
        }

        ComPtr<IInspectable> inspectable_device;
        hr = create_winrt_d3d(dxgi_device.Get(), &inspectable_device);
        if (FAILED(hr) || !inspectable_device) {
            if (error_out != nullptr) {
                *error_out = "CreateDirect3D11DeviceFromDXGIDevice failed";
            }
            reset();
            return false;
        }
        hr = inspectable_device.As(&winrt_device);
        if (FAILED(hr) || !winrt_device) {
            if (error_out != nullptr) {
                *error_out = "WinRT IDirect3DDevice interface unavailable";
            }
            reset();
            return false;
        }

        HStringHolder item_class;
        if (FAILED(item_class.assign(kGraphicsCaptureItemClass)) ||
            FAILED(RoGetActivationFactory(item_class.value, IID_PPV_ARGS(&item_interop))) ||
            !item_interop) {
            if (error_out != nullptr) {
                *error_out = "GraphicsCaptureItem activation factory unavailable";
            }
            reset();
            return false;
        }

        HStringHolder pool_class;
        if (FAILED(pool_class.assign(kCaptureFramePoolClass)) ||
            FAILED(RoGetActivationFactory(pool_class.value, IID_PPV_ARGS(&pool_statics2))) ||
            !pool_statics2) {
            if (error_out != nullptr) {
                *error_out = "Direct3D11CaptureFramePoolStatics2 unavailable";
            }
            reset();
            return false;
        }

        return true;
#endif
    }

    bool start_session_for_hwnd(HWND hwnd, std::string* error_out) {
        close_session();
#if !defined(__x_ABI_CWindows_CGraphics_CCapture_CIDirect3D11CaptureFramePoolStatics2_INTERFACE_DEFINED__)
        (void)hwnd;
        if (error_out != nullptr) {
            *error_out = "Windows SDK lacks IDirect3D11CaptureFramePoolStatics2";
        }
        return false;
#else
        if (hwnd == nullptr || !item_interop || !pool_statics2 || !winrt_device) {
            return false;
        }

        HRESULT hr = item_interop->CreateForWindow(hwnd, IID_PPV_ARGS(&item));
        if (FAILED(hr) || !item) {
            if (error_out != nullptr) {
                *error_out = "IGraphicsCaptureItemInterop::CreateForWindow failed";
            }
            close_session();
            return false;
        }

        ::ABI::Windows::Graphics::SizeInt32 size{};
        hr = item->get_Size(&size);
        if (FAILED(hr) || size.Width <= 0 || size.Height <= 0) {
            if (error_out != nullptr) {
                *error_out = "GraphicsCaptureItem returned empty size";
            }
            close_session();
            return false;
        }

        // CreateFreeThreaded avoids requiring a WinRT DispatcherQueue on CLI/sidecar threads.
        hr = pool_statics2->CreateFreeThreaded(
            winrt_device.Get(),
            ::ABI::Windows::Graphics::DirectX::DirectXPixelFormat_B8G8R8A8UIntNormalized,
            2,
            size,
            &frame_pool
        );
        if (FAILED(hr) || !frame_pool) {
            if (error_out != nullptr) {
                *error_out = "IDirect3D11CaptureFramePoolStatics2::CreateFreeThreaded failed";
            }
            close_session();
            return false;
        }

        hr = frame_pool->CreateCaptureSession(item.Get(), &session);
        if (FAILED(hr) || !session) {
            if (error_out != nullptr) {
                *error_out = "CreateCaptureSession failed";
            }
            close_session();
            return false;
        }

#if defined(__x_ABI_CWindows_CGraphics_CCapture_CIGraphicsCaptureSession2_INTERFACE_DEFINED__)
        {
            ComPtr<::ABI::Windows::Graphics::Capture::IGraphicsCaptureSession2> session2;
            if (SUCCEEDED(session.As(&session2)) && session2) {
                (void)session2->put_IsCursorCaptureEnabled(static_cast<boolean>(FALSE));
            }
        }
#endif

#if defined(__x_ABI_CWindows_CGraphics_CCapture_CIGraphicsCaptureSession3_INTERFACE_DEFINED__)
        {
            // Removes the yellow capture border on Windows 11 22H2+; ignored on older Windows 10.
            ComPtr<::ABI::Windows::Graphics::Capture::IGraphicsCaptureSession3> session3;
            if (SUCCEEDED(session.As(&session3)) && session3) {
                (void)session3->put_IsBorderRequired(static_cast<boolean>(FALSE));
            }
        }
#endif

        hr = session->StartCapture();
        if (FAILED(hr)) {
            if (error_out != nullptr) {
                *error_out = "IGraphicsCaptureSession::StartCapture failed";
            }
            close_session();
            return false;
        }

        pool_size = size;
        target_hwnd = hwnd;
        return true;
#endif
    }
};

class WindowsCaptureBackend final : public ICaptureBackend {
public:
    explicit WindowsCaptureBackend(const CaptureConfig& config)
        : config_(config),
          title_hint_w_(utf8_to_utf16(config.window_title_hint)),
          backend_name_(config.mode == CaptureMode::Window ? "windows-wgc" : "windows-dxgi") {}

    ~WindowsCaptureBackend() override { stop(); }

    WindowsCaptureBackend(const WindowsCaptureBackend&) = delete;
    WindowsCaptureBackend& operator=(const WindowsCaptureBackend&) = delete;

    std::string backend_name() const override {
        std::lock_guard<std::mutex> lock(mu_);
        return backend_name_;
    }

    CaptureMode active_mode() const override { return config_.mode; }

    bool is_push_streaming() const override { return false; }

    std::string mode_warning() const override {
        return config_.mode == CaptureMode::Window ? window_mode_warning_text() : std::string{};
    }

    bool start(
        ReadyCallback on_ready,
        FrameCallback /*on_frame*/,
        ErrorCallback /*on_error*/
    ) override {
        {
            std::lock_guard<std::mutex> lock(mu_);
            stop_locked();
            last_error_.clear();

            if (config_.mode == CaptureMode::Monitor) {
                start_monitor_locked();
            } else {
                start_window_locked();
            }
            ready_ = true;
        }

        if (on_ready) {
            on_ready();
        }
        return true;
    }

    void stop() override {
        std::lock_guard<std::mutex> lock(mu_);
        stop_locked();
    }

    bool is_ready() const override {
        std::lock_guard<std::mutex> lock(mu_);
        return ready_;
    }

    GameWindowInfo poll_game_state() override {
        return find_fishao_window(title_hint_w_).info;
    }

    bool grab_frame(OwnedFrame& out) override {
        std::lock_guard<std::mutex> lock(mu_);
        if (!ready_) {
            return false;
        }
        if (config_.mode == CaptureMode::Monitor) {
            return grab_monitor_locked(out);
        }
        return grab_window_locked(out);
    }

    std::string last_error() const override {
        std::lock_guard<std::mutex> lock(mu_);
        return last_error_;
    }

private:
    bool ensure_ro_initialized_locked() noexcept {
        if (ro_initialized_) {
            return true;
        }
        const HRESULT hr = RoInitialize(RO_INIT_MULTITHREADED);
        if (hr == S_OK || hr == S_FALSE) {
            // S_FALSE still increments the thread's apartment count and must be balanced.
            ro_initialized_ = true;
            ro_init_thread_ = std::this_thread::get_id();
            return true;
        }
        if (hr == RPC_E_CHANGED_MODE) {
            // Caller already initialized STA COM on this thread; do not call RoUninitialize.
            return true;
        }
        return false;
    }

    void uninit_ro_if_owned_locked() noexcept {
        if (ro_initialized_ && std::this_thread::get_id() == ro_init_thread_) {
            RoUninitialize();
            ro_initialized_ = false;
        }
    }

    void stop_locked() noexcept {
        ready_ = false;
        wgc_.reset();
        dxgi_.reset();
        gdi_.reset();
        last_frame_ = OwnedFrame{};
        last_frame_rect_ = Rect{};
        use_dxgi_ = false;
        use_wgc_ = false;
        uninit_ro_if_owned_locked();
    }

    void start_monitor_locked() {
        const FoundGameWindow game = find_fishao_window(title_hint_w_);
        const MonitorDetails target_mon =
            (game.hwnd != nullptr && game.monitor.handle != nullptr)
                ? game.monitor
                : primary_monitor_details();

        std::string dxgi_err;
        if (dxgi_.init_for_monitor(target_mon.rect, &dxgi_err)) {
            use_dxgi_ = true;
            backend_name_ = "windows-dxgi";
            last_error_.clear();
        } else {
            use_dxgi_ = false;
            backend_name_ = "windows-gdi-monitor";
            last_error_ = std::move(dxgi_err);
        }
    }

    void start_window_locked() {
        if (!ensure_ro_initialized_locked()) {
            use_wgc_ = false;
            backend_name_ = "windows-gdi-window";
            last_error_ = "RoInitialize failed; falling back to GDI window capture";
            return;
        }

        std::string wgc_err;
        if (!wgc_.init_runtime(&wgc_err)) {
            use_wgc_ = false;
            backend_name_ = "windows-gdi-window";
            last_error_ = std::move(wgc_err);
            return;
        }

        const FoundGameWindow game = find_fishao_window(title_hint_w_);
        if (game.hwnd != nullptr && game.info.visible) {
            if (!wgc_.start_session_for_hwnd(game.hwnd, &wgc_err)) {
                wgc_.reset();
                use_wgc_ = false;
                backend_name_ = "windows-gdi-window";
                last_error_ = std::move(wgc_err);
                return;
            }
        }

        use_wgc_ = true;
        backend_name_ = "windows-wgc";
        last_error_.clear();
    }

    bool return_cached_frame_locked(const Rect& expected_rect, OwnedFrame& out) {
        if (last_frame_.empty() || !rects_equal(last_frame_rect_, expected_rect)) {
            return false;
        }
        last_frame_.seq = ++seq_;
        last_frame_.captured_at_sec = monotonic_seconds();
        out = last_frame_;
        return true;
    }

    void stamp_metadata(
        OwnedFrame& frame,
        const Rect& origin_rect,
        const MonitorDetails& monitor,
        HWND hwnd
    ) {
        frame.origin_x = origin_rect.x;
        frame.origin_y = origin_rect.y;
        frame.has_monitor_origin = (monitor.handle != nullptr);
        frame.monitor_origin_x = monitor.rect.x;
        frame.monitor_origin_y = monitor.rect.y;
        frame.monitor_name = monitor.name;
        frame.dpr = query_dpi_scale(hwnd, monitor.handle);
        frame.seq = ++seq_;
        frame.captured_at_sec = monotonic_seconds();
    }

    bool grab_monitor_locked(OwnedFrame& out) {
        const FoundGameWindow game = find_fishao_window(title_hint_w_);
        const bool game_ready = game.info.running && game.info.visible && game.info.focused;
        if (!config_.allow_without_game && !game_ready) {
            return false;
        }

        const MonitorDetails target_mon =
            (game.hwnd != nullptr && game.info.visible && game.monitor.handle != nullptr)
                ? game.monitor
                : primary_monitor_details();
        if (target_mon.rect.empty()) {
            return false;
        }

        if (use_dxgi_) {
            if (!rects_equal(dxgi_.requested_monitor_rect, target_mon.rect)) {
                last_frame_ = OwnedFrame{};
                last_frame_rect_ = Rect{};
                std::string dxgi_err;
                if (!dxgi_.init_for_monitor(target_mon.rect, &dxgi_err)) {
                    use_dxgi_ = false;
                    backend_name_ = "windows-gdi-monitor";
                    last_error_ = std::move(dxgi_err);
                }
            }
        }

        if (use_dxgi_) {
            if (grab_monitor_dxgi_locked(target_mon, game.hwnd, out)) {
                return true;
            }
            if (use_dxgi_) {
                return false;
            }
            // DXGI fell back to GDI during this call; complete immediately with BitBlt.
        }

        return grab_monitor_gdi_locked(target_mon, game.hwnd, out);
    }

    bool grab_monitor_dxgi_locked(
        const MonitorDetails& target_mon,
        HWND hwnd,
        OwnedFrame& out
    ) {
        if (!dxgi_.duplication || !dxgi_.device || !dxgi_.context) {
            return false;
        }

        DXGI_OUTDUPL_FRAME_INFO frame_info{};
        ComPtr<IDXGIResource> desktop_resource;
        HRESULT hr = dxgi_.duplication->AcquireNextFrame(16, &frame_info, &desktop_resource);

        if (hr == DXGI_ERROR_WAIT_TIMEOUT) {
            return return_cached_frame_locked(target_mon.rect, out);
        }

        if (hr == DXGI_ERROR_ACCESS_LOST || hr == DXGI_ERROR_INVALID_CALL) {
            dxgi_.reset();
            std::string dxgi_err;
            if (!dxgi_.init_for_monitor(target_mon.rect, &dxgi_err)) {
                use_dxgi_ = false;
                backend_name_ = "windows-gdi-monitor";
                last_error_ = std::move(dxgi_err);
            }
            return false;
        }

        if (FAILED(hr) || !desktop_resource) {
            last_error_ = "AcquireNextFrame failed";
            return false;
        }

        // Only skip GPU->CPU copy on cursor-only updates when we already have a cached frame.
        if (frame_info.LastPresentTime.QuadPart == 0 &&
            !last_frame_.empty() &&
            rects_equal(last_frame_rect_, target_mon.rect)) {
            desktop_resource.Reset();
            (void)dxgi_.duplication->ReleaseFrame();
            return return_cached_frame_locked(target_mon.rect, out);
        }

        ComPtr<ID3D11Texture2D> src_tex;
        hr = desktop_resource.As(&src_tex);
        D3D11_TEXTURE2D_DESC src_desc{};
        bool copied = false;
        if (SUCCEEDED(hr) && src_tex) {
            copied = copy_texture_to_staging(
                dxgi_.device.Get(),
                dxgi_.context.Get(),
                src_tex.Get(),
                dxgi_.staging_tex,
                src_desc
            );
        }

        // Release DXGI surface references and call ReleaseFrame() before CPU mapping/copying.
        src_tex.Reset();
        desktop_resource.Reset();
        (void)dxgi_.duplication->ReleaseFrame();

        if (!copied) {
            dxgi_.reset();
            use_dxgi_ = false;
            backend_name_ = "windows-gdi-monitor";
            last_error_ = "Unsupported DXGI desktop surface format; falling back to GDI";
            return false;
        }

        OwnedFrame frame;
        if (!read_staging_to_frame(
                dxgi_.context.Get(),
                dxgi_.staging_tex.Get(),
                src_desc.Width,
                src_desc.Height,
                frame
            )) {
            last_error_ = "Failed to map DXGI staging texture";
            return false;
        }

        stamp_metadata(frame, target_mon.rect, target_mon, hwnd);
        last_frame_ = frame;
        last_frame_rect_ = target_mon.rect;
        out = std::move(frame);
        return true;
    }

    bool grab_monitor_gdi_locked(
        const MonitorDetails& target_mon,
        HWND hwnd,
        OwnedFrame& out
    ) {
        if (!gdi_.ensure(target_mon.rect.width, target_mon.rect.height)) {
            last_error_ = "Failed to allocate GDI DIBSection for monitor capture";
            return false;
        }
        HDC screen_dc = GetDC(nullptr);
        if (screen_dc == nullptr) {
            last_error_ = "GetDC(nullptr) failed";
            return false;
        }
        const BOOL blt_ok = BitBlt(
            gdi_.mem_dc,
            0,
            0,
            target_mon.rect.width,
            target_mon.rect.height,
            screen_dc,
            target_mon.rect.x,
            target_mon.rect.y,
            SRCCOPY
        );
        ReleaseDC(nullptr, screen_dc);
        if (!blt_ok) {
            last_error_ = "GDI BitBlt monitor capture failed";
            return false;
        }

        OwnedFrame frame;
        if (!gdi_.copy_to_frame(frame)) {
            return false;
        }
        stamp_metadata(frame, target_mon.rect, target_mon, hwnd);
        last_frame_ = frame;
        last_frame_rect_ = target_mon.rect;
        out = std::move(frame);
        return true;
    }

    bool grab_window_locked(OwnedFrame& out) {
        const FoundGameWindow game = find_fishao_window(title_hint_w_);
        if (game.hwnd == nullptr || !game.info.visible) {
            if (wgc_.target_hwnd != nullptr && game.hwnd != wgc_.target_hwnd) {
                wgc_.close_session();
                last_frame_ = OwnedFrame{};
                last_frame_rect_ = Rect{};
            }
            return false;
        }

        if (use_wgc_) {
            if (wgc_.target_hwnd != game.hwnd) {
                last_frame_ = OwnedFrame{};
                last_frame_rect_ = Rect{};
                std::string wgc_err;
                if (!wgc_.start_session_for_hwnd(game.hwnd, &wgc_err)) {
                    wgc_.reset();
                    use_wgc_ = false;
                    backend_name_ = "windows-gdi-window";
                    last_error_ = std::move(wgc_err);
                }
            }
        }

        if (use_wgc_) {
            if (grab_window_wgc_locked(game, out)) {
                return true;
            }
            if (use_wgc_) {
                return false;
            }
        }

        return grab_window_gdi_locked(game, out);
    }

    bool grab_window_wgc_locked(const FoundGameWindow& game, OwnedFrame& out) {
        if (!wgc_.frame_pool || !wgc_.device || !wgc_.context) {
            return false;
        }

        ComPtr<::ABI::Windows::Graphics::Capture::IDirect3D11CaptureFrame> cap_frame;
        HRESULT hr = wgc_.frame_pool->TryGetNextFrame(&cap_frame);
        if (FAILED(hr)) {
            wgc_.close_session();
            last_error_ = "TryGetNextFrame failed";
            return false;
        }

        // Wait briefly only before the first frame arrives; otherwise return cached frame at once.
        if (!cap_frame && last_frame_.empty()) {
            const double deadline = monotonic_seconds() + 0.016;
            while (!cap_frame && monotonic_seconds() < deadline) {
                Sleep(2);
                hr = wgc_.frame_pool->TryGetNextFrame(&cap_frame);
                if (FAILED(hr)) {
                    wgc_.close_session();
                    last_error_ = "TryGetNextFrame failed";
                    return false;
                }
            }
        }

        const Rect win_bounds = query_window_capture_bounds(game.hwnd);
        if (!cap_frame) {
            if (!last_frame_.empty()) {
                last_frame_.seq = ++seq_;
                last_frame_.captured_at_sec = monotonic_seconds();
                if (!win_bounds.empty()) {
                    last_frame_.origin_x = win_bounds.x;
                    last_frame_.origin_y = win_bounds.y;
                }
                out = last_frame_;
                return true;
            }
            return false;
        }

        ::ABI::Windows::Graphics::SizeInt32 content_size{};
        D3D11_TEXTURE2D_DESC src_desc{};
        bool copied = false;
        bool need_recreate = false;

        {
            ClosableGuard close_frame{cap_frame.Get()};

            if (FAILED(cap_frame->get_ContentSize(&content_size)) ||
                content_size.Width <= 0 || content_size.Height <= 0) {
                return false;
            }
            need_recreate =
                (content_size.Width != wgc_.pool_size.Width ||
                 content_size.Height != wgc_.pool_size.Height);

            ComPtr<::ABI::Windows::Graphics::DirectX::Direct3D11::IDirect3DSurface> surface;
            if (FAILED(cap_frame->get_Surface(&surface)) || !surface) {
                return false;
            }

            ComPtr<::Windows::Graphics::DirectX::Direct3D11::IDirect3DDxgiInterfaceAccess> access;
            if (FAILED(surface.As(&access)) || !access) {
                return false;
            }

            ComPtr<ID3D11Texture2D> src_tex;
            if (FAILED(access->GetInterface(IID_PPV_ARGS(&src_tex))) || !src_tex) {
                return false;
            }

            copied = copy_texture_to_staging(
                wgc_.device.Get(),
                wgc_.context.Get(),
                src_tex.Get(),
                wgc_.staging_tex,
                src_desc
            );
        }

        if (need_recreate && content_size.Width > 0 && content_size.Height > 0) {
            if (SUCCEEDED(wgc_.frame_pool->Recreate(
                    wgc_.winrt_device.Get(),
                    ::ABI::Windows::Graphics::DirectX::DirectXPixelFormat_B8G8R8A8UIntNormalized,
                    2,
                    content_size
                ))) {
                wgc_.pool_size = content_size;
            }
        }

        if (!copied) {
            wgc_.reset();
            use_wgc_ = false;
            backend_name_ = "windows-gdi-window";
            last_error_ = "Unsupported WGC surface format; falling back to GDI";
            return false;
        }

        const UINT copy_w = std::min(src_desc.Width, static_cast<UINT>(content_size.Width));
        const UINT copy_h = std::min(src_desc.Height, static_cast<UINT>(content_size.Height));
        OwnedFrame frame;
        if (!read_staging_to_frame(
                wgc_.context.Get(),
                wgc_.staging_tex.Get(),
                copy_w,
                copy_h,
                frame
            )) {
            last_error_ = "Failed to map WGC staging texture";
            return false;
        }

        const Rect origin_rect = !win_bounds.empty() ? win_bounds : game.info.client_rect;
        stamp_metadata(frame, origin_rect, game.monitor, game.hwnd);
        last_frame_ = frame;
        last_frame_rect_ = origin_rect;
        out = std::move(frame);
        return true;
    }

    bool grab_window_gdi_locked(const FoundGameWindow& game, OwnedFrame& out) {
        RECT win_rc{};
        if (!GetWindowRect(game.hwnd, &win_rc)) {
            last_error_ = "GetWindowRect failed";
            return false;
        }
        const Rect rect = rect_from_win32(win_rc);
        if (rect.empty()) {
            return false;
        }
        if (!gdi_.ensure(rect.width, rect.height)) {
            last_error_ = "Failed to allocate GDI DIBSection for window capture";
            return false;
        }

        bool captured = (PrintWindow(game.hwnd, gdi_.mem_dc, PW_RENDERFULLCONTENT) != FALSE);
        if (!captured) {
            HDC screen_dc = GetDC(nullptr);
            if (screen_dc != nullptr) {
                captured = (BitBlt(
                                gdi_.mem_dc,
                                0,
                                0,
                                rect.width,
                                rect.height,
                                screen_dc,
                                rect.x,
                                rect.y,
                                SRCCOPY
                            ) != FALSE);
                ReleaseDC(nullptr, screen_dc);
            }
        }
        if (!captured) {
            last_error_ = "GDI PrintWindow/BitBlt window capture failed";
            return false;
        }

        OwnedFrame frame;
        if (!gdi_.copy_to_frame(frame)) {
            return false;
        }
        stamp_metadata(frame, rect, game.monitor, game.hwnd);
        last_frame_ = frame;
        last_frame_rect_ = rect;
        out = std::move(frame);
        return true;
    }

    CaptureConfig config_;
    std::wstring title_hint_w_;
    mutable std::mutex mu_;
    std::string backend_name_;
    std::string last_error_;
    bool ready_ = false;
    bool use_dxgi_ = false;
    bool use_wgc_ = false;
    bool ro_initialized_ = false;
    std::thread::id ro_init_thread_{};
    DxgiState dxgi_{};
    WgcState wgc_{};
    GdiBuffer gdi_{};
    OwnedFrame last_frame_{};
    Rect last_frame_rect_{};
    uint64_t seq_ = 0;
};

}  // namespace

bool is_matching_game_title(std::wstring_view title, std::wstring_view hint) {
    if (title.empty()) {
        return false;
    }
    if (equals_ignore_case_ascii(title, kExactGameTitle)) {
        return true;
    }
    if (!contains_ignore_case_ascii(title, hint)) {
        return false;
    }
    for (std::wstring_view excluded : kExcludedTitleSubstrings) {
        if (contains_ignore_case_ascii(title, excluded)) {
            return false;
        }
    }
    return true;
}

std::string utf16_to_utf8(std::wstring_view ws) {
    if (ws.empty() ||
        ws.size() > static_cast<std::size_t>(std::numeric_limits<int>::max())) {
        return {};
    }
    const int src_len = static_cast<int>(ws.size());
    const int needed = WideCharToMultiByte(
        CP_UTF8,
        0,
        ws.data(),
        src_len,
        nullptr,
        0,
        nullptr,
        nullptr
    );
    if (needed <= 0) {
        return {};
    }
    std::string out(static_cast<std::size_t>(needed), '\0');
    const int written = WideCharToMultiByte(
        CP_UTF8,
        0,
        ws.data(),
        src_len,
        out.data(),
        needed,
        nullptr,
        nullptr
    );
    if (written <= 0) {
        return {};
    }
    out.resize(static_cast<std::size_t>(written));
    return out;
}

std::wstring utf8_to_utf16(std::string_view s) {
    if (s.empty() ||
        s.size() > static_cast<std::size_t>(std::numeric_limits<int>::max())) {
        return {};
    }
    const int src_len = static_cast<int>(s.size());
    const int needed = MultiByteToWideChar(
        CP_UTF8,
        0,
        s.data(),
        src_len,
        nullptr,
        0
    );
    if (needed <= 0) {
        return {};
    }
    std::wstring out(static_cast<std::size_t>(needed), L'\0');
    const int written = MultiByteToWideChar(
        CP_UTF8,
        0,
        s.data(),
        src_len,
        out.data(),
        needed
    );
    if (written <= 0) {
        return {};
    }
    out.resize(static_cast<std::size_t>(written));
    return out;
}

Rect clamp_rect_to_bounds(const Rect& inner, const Rect& bounds) noexcept {
    if (inner.empty() || bounds.empty()) {
        return Rect{};
    }
    const int64_t left = std::max<int64_t>(inner.x, bounds.x);
    const int64_t top = std::max<int64_t>(inner.y, bounds.y);
    const int64_t right = std::min<int64_t>(
        static_cast<int64_t>(inner.x) + static_cast<int64_t>(inner.width),
        static_cast<int64_t>(bounds.x) + static_cast<int64_t>(bounds.width)
    );
    const int64_t bottom = std::min<int64_t>(
        static_cast<int64_t>(inner.y) + static_cast<int64_t>(inner.height),
        static_cast<int64_t>(bounds.y) + static_cast<int64_t>(bounds.height)
    );
    if (right <= left || bottom <= top) {
        return Rect{};
    }
    return Rect{
        static_cast<int>(left),
        static_cast<int>(top),
        static_cast<int>(right - left),
        static_cast<int>(bottom - top),
    };
}

std::string window_mode_warning_text() {
    return "Window-only capture (WGC) may display a yellow capture border around "
           "the FISHAO window on older Windows 10 builds. Use monitor mode (default) "
           "to avoid the border.";
}

std::unique_ptr<ICaptureBackend> create_windows_capture_backend(const CaptureConfig& config) {
    return std::make_unique<WindowsCaptureBackend>(config);
}

}  // namespace fishao::hud

#endif  // defined(_WIN32)
