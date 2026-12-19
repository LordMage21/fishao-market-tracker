#include "capture/linux_capture.hpp"

#include <algorithm>
#include <array>
#include <atomic>
#include <cctype>
#include <charconv>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <iterator>
#include <limits>
#include <mutex>
#include <sstream>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>

#include <gio/gio.h>
#include <gio/gunixfdlist.h>
#include <sys/ipc.h>
#include <sys/mman.h>
#include <sys/shm.h>
#include <unistd.h>
#include <xcb/randr.h>
#include <xcb/shm.h>
#include <xcb/xcb.h>

// PipeWire / SPA C headers contain C99 extensions that warn under -Wpedantic in C++20.
#if defined(__GNUC__) || defined(__clang__)
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wpedantic"
#endif
#include <pipewire/pipewire.h>
#include <spa/buffer/buffer.h>
#include <spa/param/param.h>
#include <spa/param/video/format-utils.h>
#include <spa/param/video/raw.h>
#include <spa/pod/builder.h>
#include <spa/utils/type.h>
#if defined(__GNUC__) || defined(__clang__)
#pragma GCC diagnostic pop
#endif

namespace fishao::hud {
namespace {

constexpr const char* kPortalBus = "org.freedesktop.portal.Desktop";
constexpr const char* kPortalPath = "/org/freedesktop/portal/desktop";
constexpr const char* kScreenCastIface = "org.freedesktop.portal.ScreenCast";
constexpr const char* kRequestIface = "org.freedesktop.portal.Request";
constexpr const char* kSessionIface = "org.freedesktop.portal.Session";

// Wayland ScreenCast always requests a Window source: compositors deliver the
// game window without a yellow capture border and without our layer-shell HUD.
constexpr uint32_t kPortalSourceWindow = 2u;
constexpr uint32_t kPortalCursorHidden = 1u;
constexpr uint32_t kPortalPersistAcrossRuns = 2u;

std::string to_lower_ascii(std::string_view sv) {
    std::string out;
    out.reserve(sv.size());
    for (char ch : sv) {
        out.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(ch))));
    }
    return out;
}

std::string_view trim_ascii(std::string_view sv) noexcept {
    auto is_ws = [](char ch) noexcept {
        return ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n';
    };
    while (!sv.empty() && is_ws(sv.front())) {
        sv.remove_prefix(1);
    }
    while (!sv.empty() && is_ws(sv.back())) {
        sv.remove_suffix(1);
    }
    return sv;
}

std::string read_env(const char* name) {
    const char* val = std::getenv(name);
    return val != nullptr ? std::string(val) : std::string{};
}

bool iequals_ascii(std::string_view a, std::string_view b) noexcept {
    if (a.size() != b.size()) {
        return false;
    }
    for (size_t i = 0; i < a.size(); ++i) {
        if (std::tolower(static_cast<unsigned char>(a[i])) !=
            std::tolower(static_cast<unsigned char>(b[i]))) {
            return false;
        }
    }
    return true;
}

bool is_all_digits(std::string_view sv) noexcept {
    if (sv.empty()) {
        return false;
    }
    for (char ch : sv) {
        if (ch < '0' || ch > '9') {
            return false;
        }
    }
    return true;
}

bool remove_file_if_exists(const std::filesystem::path& path, bool* had_error = nullptr) {
    if (path.empty()) {
        return false;
    }
    std::error_code ec;
    const bool removed = std::filesystem::remove(path, ec);
    if (ec && had_error != nullptr) {
        *had_error = true;
    }
    return removed && !ec;
}

std::string make_portal_token(std::string_view prefix) {
    static std::atomic<uint64_t> counter{0};
    const uint64_t seq = ++counter;
    const uint64_t now_ns = static_cast<uint64_t>(
        std::chrono::duration_cast<std::chrono::nanoseconds>(
            std::chrono::steady_clock::now().time_since_epoch()
        ).count()
    );
    std::ostringstream oss;
    oss << prefix << '_' << static_cast<unsigned long>(::getpid()) << '_' << seq << '_' << (now_ns & 0xffffu);
    return oss.str();
}

std::string dbus_sender_to_path_token(std::string_view unique_name) {
    if (!unique_name.empty() && unique_name.front() == ':') {
        unique_name.remove_prefix(1);
    }
    std::string out(unique_name);
    std::replace(out.begin(), out.end(), '.', '_');
    return out;
}

std::string gerror_message(const GError* err, std::string_view fallback) {
    if (err != nullptr && err->message != nullptr) {
        return std::string(err->message);
    }
    return std::string(fallback);
}

void ensure_pipewire_init() {
    static std::once_flag flag;
    std::call_once(flag, []() {
        pw_init(nullptr, nullptr);
    });
}

// Helper to append a SPA_POD_CHOICE_Enum of uint32_t ids without C99 compound literals.
void append_id_enum_choice(
    struct spa_pod_builder* b,
    uint32_t key,
    std::initializer_list<uint32_t> values
) {
    spa_pod_builder_prop(b, key, 0);
    struct spa_pod_frame frame{};
    spa_pod_builder_push_choice(b, &frame, SPA_CHOICE_Enum, 0);
    if (values.size() > 0) {
        // First element is the default value in SPA_CHOICE_Enum.
        spa_pod_builder_id(b, *values.begin());
        for (uint32_t v : values) {
            spa_pod_builder_id(b, v);
        }
    }
    spa_pod_builder_pop(b, &frame);
}

void append_rect_range_choice(
    struct spa_pod_builder* b,
    uint32_t key,
    const struct spa_rectangle& def,
    const struct spa_rectangle& min_v,
    const struct spa_rectangle& max_v
) {
    spa_pod_builder_prop(b, key, 0);
    struct spa_pod_frame frame{};
    spa_pod_builder_push_choice(b, &frame, SPA_CHOICE_Range, 0);
    spa_pod_builder_rectangle(b, def.width, def.height);
    spa_pod_builder_rectangle(b, min_v.width, min_v.height);
    spa_pod_builder_rectangle(b, max_v.width, max_v.height);
    spa_pod_builder_pop(b, &frame);
}

void append_fraction_range_choice(
    struct spa_pod_builder* b,
    uint32_t key,
    const struct spa_fraction& def,
    const struct spa_fraction& min_v,
    const struct spa_fraction& max_v
) {
    spa_pod_builder_prop(b, key, 0);
    struct spa_pod_frame frame{};
    spa_pod_builder_push_choice(b, &frame, SPA_CHOICE_Range, 0);
    spa_pod_builder_fraction(b, def.num, def.denom);
    spa_pod_builder_fraction(b, min_v.num, min_v.denom);
    spa_pod_builder_fraction(b, max_v.num, max_v.denom);
    spa_pod_builder_pop(b, &frame);
}

void append_int_range_choice(
    struct spa_pod_builder* b,
    uint32_t key,
    int32_t def,
    int32_t min_v,
    int32_t max_v
) {
    spa_pod_builder_prop(b, key, 0);
    struct spa_pod_frame frame{};
    spa_pod_builder_push_choice(b, &frame, SPA_CHOICE_Range, 0);
    spa_pod_builder_int(b, def);
    spa_pod_builder_int(b, min_v);
    spa_pod_builder_int(b, max_v);
    spa_pod_builder_pop(b, &frame);
}

void append_int_flags_choice(struct spa_pod_builder* b, uint32_t key, int32_t flags) {
    spa_pod_builder_prop(b, key, 0);
    struct spa_pod_frame frame{};
    spa_pod_builder_push_choice(b, &frame, SPA_CHOICE_Flags, 0);
    spa_pod_builder_int(b, flags);
    spa_pod_builder_int(b, flags);
    spa_pod_builder_pop(b, &frame);
}

bool rect_contains(const Rect& r, int px, int py) noexcept {
    return px >= r.x && px < r.right() && py >= r.y && py < r.bottom();
}

Rect clamp_rect(const Rect& a, const Rect& b) noexcept {
    const int x0 = std::max(a.x, b.x);
    const int y0 = std::max(a.y, b.y);
    const int x1 = std::min(a.right(), b.right());
    const int y1 = std::min(a.bottom(), b.bottom());
    if (x1 <= x0 || y1 <= y0) {
        return Rect{};
    }
    return Rect{x0, y0, x1 - x0, y1 - y0};
}

struct MmapGuard {
    void* addr = MAP_FAILED;
    size_t length = 0;

    MmapGuard() = default;
    MmapGuard(const MmapGuard&) = delete;
    MmapGuard& operator=(const MmapGuard&) = delete;

    ~MmapGuard() {
        if (addr != MAP_FAILED && addr != nullptr && length > 0) {
            ::munmap(addr, length);
        }
    }
};

struct BufferRequeueGuard {
    struct pw_stream* stream = nullptr;
    struct pw_buffer* buffer = nullptr;

    ~BufferRequeueGuard() {
        if (stream != nullptr && buffer != nullptr) {
            pw_stream_queue_buffer(stream, buffer);
        }
    }
};

// ---------------------------------------------------------------------------
// Wayland ScreenCast Portal + native PipeWire backend
// ---------------------------------------------------------------------------

class WaylandPipeWireBackend final : public ICaptureBackend {
public:
    explicit WaylandPipeWireBackend(const CaptureConfig& config)
        : config_(config) {}

    ~WaylandPipeWireBackend() override {
        stop();
    }

    std::string backend_name() const override {
        return "linux-wayland-pipewire";
    }

    CaptureMode active_mode() const override {
        return CaptureMode::Window;
    }

    bool is_push_streaming() const override {
        return true;
    }

    bool has_saved_selection_support() const override {
        return true;
    }

    bool clear_saved_selection() override {
        return clear_screencast_tokens(config_.data_dir);
    }

    bool is_ready() const override {
        return ready_.load(std::memory_order_acquire);
    }

    std::string last_error() const override {
        std::lock_guard<std::mutex> lock(error_mutex_);
        return last_error_;
    }

    GameWindowInfo poll_game_state() override {
        GameWindowInfo info;
        info.running = is_fishao_running("/proc", config_.process_name_hint);
        if (!info.running) {
            return info;
        }
        // Wayland provides no portable active-window / geometry query.
        info.visible = true;
        info.focused = true;
        std::lock_guard<std::mutex> lock(origin_mutex_);
        if (has_monitor_origin_) {
            info.has_monitor_origin = true;
            info.monitor_origin_x = monitor_origin_x_;
            info.monitor_origin_y = monitor_origin_y_;
        }
        return info;
    }

    bool grab_frame(OwnedFrame& out) override {
        if (!ready_.load(std::memory_order_acquire)) {
            return false;
        }
        std::lock_guard<std::mutex> lock(latest_mutex_);
        if (latest_frame_.empty()) {
            return false;
        }
        out = latest_frame_;
        return true;
    }

    bool start(
        ReadyCallback on_ready,
        FrameCallback on_frame,
        ErrorCallback on_error
    ) override {
        stop();

        {
            std::lock_guard<std::mutex> lock(error_mutex_);
            last_error_.clear();
        }
        {
            std::lock_guard<std::mutex> lock(origin_mutex_);
            has_monitor_origin_ = false;
            monitor_origin_x_ = 0;
            monitor_origin_y_ = 0;
        }
        {
            std::lock_guard<std::mutex> lock(latest_mutex_);
            latest_frame_ = OwnedFrame{};
        }

        stopping_.store(false, std::memory_order_release);
        ready_.store(false, std::memory_order_release);
        seq_.store(0, std::memory_order_release);
        video_width_ = 0;
        video_height_ = 0;
        video_format_ = PixelFormat::BGRX8;
        has_negotiated_format_ = false;
        last_emit_sec_ = 0.0;

        on_ready_ = std::move(on_ready);
        on_frame_ = std::move(on_frame);
        on_error_ = std::move(on_error);

        {
            std::lock_guard<std::mutex> lock(state_mutex_);
            cancellable_ = g_cancellable_new();
        }

        setup_thread_ = std::thread([this]() { run_portal_setup(); });
        return true;
    }

    void stop() override {
        stopping_.store(true, std::memory_order_release);
        ready_.store(false, std::memory_order_release);

        // Cancel any pending D-Bus call and wake the setup thread's GMainContext.
        {
            std::lock_guard<std::mutex> lock(state_mutex_);
            if (cancellable_ != nullptr) {
                g_cancellable_cancel(cancellable_);
            }
            if (setup_ctx_ != nullptr) {
                g_main_context_wakeup(setup_ctx_);
            }
        }

        if (setup_thread_.joinable() && setup_thread_.get_id() != std::this_thread::get_id()) {
            setup_thread_.join();
        }

        // Stop the PipeWire thread loop BEFORE clearing/destroying stream handles
        // so callbacks running on the loop thread never observe a torn pw_stream_.
        struct pw_thread_loop* loop = nullptr;
        {
            std::lock_guard<std::mutex> lock(state_mutex_);
            loop = std::exchange(pw_loop_, nullptr);
        }
        if (loop != nullptr) {
            pw_thread_loop_stop(loop);
        }

        struct pw_stream* stream = nullptr;
        struct pw_core* core = nullptr;
        struct pw_context* context = nullptr;
        int pw_fd = -1;
        bool has_stream_listener = false;
        bool has_core_listener = false;

        {
            std::lock_guard<std::mutex> lock(state_mutex_);
            stream = std::exchange(pw_stream_, nullptr);
            core = std::exchange(pw_core_, nullptr);
            context = std::exchange(pw_context_, nullptr);
            pw_fd = std::exchange(pw_fd_, -1);
            has_stream_listener = std::exchange(stream_listener_registered_, false);
            has_core_listener = std::exchange(core_listener_registered_, false);
        }

        if (stream != nullptr) {
            if (has_stream_listener) {
                spa_hook_remove(&stream_listener_);
            }
            pw_stream_destroy(stream);
        }
        if (core != nullptr) {
            if (has_core_listener) {
                spa_hook_remove(&core_listener_);
            }
            pw_core_disconnect(core);
        }
        if (context != nullptr) {
            pw_context_destroy(context);
        }
        if (loop != nullptr) {
            pw_thread_loop_destroy(loop);
        }
        if (pw_fd >= 0) {
            ::close(pw_fd);
        }

        GDBusConnection* conn = nullptr;
        std::string session_path;
        GCancellable* cancellable = nullptr;
        {
            std::lock_guard<std::mutex> lock(state_mutex_);
            conn = std::exchange(dbus_conn_, nullptr);
            session_path = std::exchange(session_path_, std::string{});
            cancellable = std::exchange(cancellable_, nullptr);
        }

        if (conn != nullptr) {
            if (!session_path.empty()) {
                GError* gerr = nullptr;
                GVariant* res = g_dbus_connection_call_sync(
                    conn,
                    kPortalBus,
                    session_path.c_str(),
                    kSessionIface,
                    "Close",
                    nullptr,
                    nullptr,
                    G_DBUS_CALL_FLAGS_NONE,
                    1000,
                    nullptr,
                    &gerr
                );
                if (res != nullptr) {
                    g_variant_unref(res);
                }
                if (gerr != nullptr) {
                    g_error_free(gerr);
                }
            }
            g_object_unref(conn);
        }
        if (cancellable != nullptr) {
            g_object_unref(cancellable);
        }

        {
            std::lock_guard<std::mutex> lock(latest_mutex_);
            latest_frame_ = OwnedFrame{};
        }
        seq_.store(0, std::memory_order_release);
    }

private:
    struct PortalResponseWait {
        bool received = false;
        guint code = 2;
        GVariant* results = nullptr;
        GMainContext* ctx = nullptr;

        ~PortalResponseWait() {
            if (results != nullptr) {
                g_variant_unref(results);
            }
        }
    };

    struct TimeoutWake {
        GMainContext* ctx = nullptr;
    };

    static void on_portal_response(
        GDBusConnection* /*connection*/,
        const gchar* /*sender_name*/,
        const gchar* /*object_path*/,
        const gchar* /*interface_name*/,
        const gchar* /*signal_name*/,
        GVariant* parameters,
        gpointer user_data
    ) {
        auto* wait = static_cast<PortalResponseWait*>(user_data);
        if (wait == nullptr || parameters == nullptr) {
            return;
        }
        guint code = 2;
        GVariant* results = nullptr;
        g_variant_get(parameters, "(u@a{sv})", &code, &results);
        if (wait->results != nullptr) {
            g_variant_unref(wait->results);
        }
        wait->code = code;
        wait->results = results;
        wait->received = true;
        if (wait->ctx != nullptr) {
            g_main_context_wakeup(wait->ctx);
        }
    }

    static gboolean on_poll_timeout(gpointer user_data) {
        auto* wake = static_cast<TimeoutWake*>(user_data);
        if (wake != nullptr && wake->ctx != nullptr) {
            g_main_context_wakeup(wake->ctx);
        }
        return G_SOURCE_CONTINUE;
    }

    void report_error(const std::string& message) {
        {
            std::lock_guard<std::mutex> lock(error_mutex_);
            last_error_ = message;
        }
        if (!stopping_.load(std::memory_order_acquire) && on_error_) {
            on_error_(message);
        }
    }

    bool portal_request(
        GDBusConnection* conn,
        GCancellable* cancellable,
        GMainContext* ctx,
        std::string_view sender_token,
        const char* method,
        GVariant* params,
        const std::string& handle_token,
        int timeout_sec,
        guint& out_code,
        GVariant*& out_results,
        std::string& out_error
    ) {
        out_code = 2;
        out_results = nullptr;

        const std::string req_path =
            "/org/freedesktop/portal/desktop/request/" + std::string(sender_token) + "/" + handle_token;

        PortalResponseWait wait;
        wait.ctx = ctx;

        const guint sub_id = g_dbus_connection_signal_subscribe(
            conn,
            kPortalBus,
            kRequestIface,
            "Response",
            req_path.c_str(),
            nullptr,
            G_DBUS_SIGNAL_FLAGS_NONE,
            &WaylandPipeWireBackend::on_portal_response,
            &wait,
            nullptr
        );

        GError* gerr = nullptr;
        GVariant* call_reply = g_dbus_connection_call_sync(
            conn,
            kPortalBus,
            kPortalPath,
            kScreenCastIface,
            method,
            params,
            G_VARIANT_TYPE("(o)"),
            G_DBUS_CALL_FLAGS_NONE,
            15000,
            cancellable,
            &gerr
        );
        if (call_reply == nullptr) {
            g_dbus_connection_signal_unsubscribe(conn, sub_id);
            out_error = std::string("Portal ") + method + " failed: " + gerror_message(gerr, "unknown error");
            if (gerr != nullptr) {
                g_error_free(gerr);
            }
            return false;
        }
        g_variant_unref(call_reply);

        TimeoutWake wake{ctx};
        GSource* timer = g_timeout_source_new(100);
        g_source_set_callback(timer, &WaylandPipeWireBackend::on_poll_timeout, &wake, nullptr);
        g_source_attach(timer, ctx);

        const auto deadline = std::chrono::steady_clock::now() + std::chrono::seconds(timeout_sec);
        while (!wait.received && !stopping_.load(std::memory_order_acquire)) {
            if (std::chrono::steady_clock::now() >= deadline) {
                break;
            }
            g_main_context_iteration(ctx, TRUE);
        }

        g_source_destroy(timer);
        g_source_unref(timer);
        g_dbus_connection_signal_unsubscribe(conn, sub_id);

        if (stopping_.load(std::memory_order_acquire)) {
            out_error = "ScreenCast request cancelled.";
            return false;
        }
        if (!wait.received) {
            out_error = std::string("ScreenCast ") + method + " timed out waiting for response.";
            return false;
        }

        out_code = wait.code;
        if (wait.results != nullptr) {
            out_results = g_variant_ref(wait.results);
        }
        return true;
    }

    void run_portal_setup() {
        GMainContext* ctx = g_main_context_new();
        g_main_context_push_thread_default(ctx);
        {
            std::lock_guard<std::mutex> lock(state_mutex_);
            setup_ctx_ = ctx;
        }

        auto cleanup_ctx = [&]() {
            {
                std::lock_guard<std::mutex> lock(state_mutex_);
                setup_ctx_ = nullptr;
            }
            g_main_context_pop_thread_default(ctx);
            g_main_context_unref(ctx);
        };

        GCancellable* cancellable = nullptr;
        {
            std::lock_guard<std::mutex> lock(state_mutex_);
            if (cancellable_ != nullptr) {
                cancellable = static_cast<GCancellable*>(g_object_ref(cancellable_));
            }
        }

        auto release_cancellable = [&]() {
            if (cancellable != nullptr) {
                g_object_unref(cancellable);
                cancellable = nullptr;
            }
        };

        if (stopping_.load(std::memory_order_acquire)) {
            release_cancellable();
            cleanup_ctx();
            return;
        }

        GError* gerr = nullptr;
        GDBusConnection* conn = g_bus_get_sync(G_BUS_TYPE_SESSION, cancellable, &gerr);
        if (conn == nullptr) {
            const std::string err = "Failed to connect to D-Bus session bus: " +
                                    gerror_message(gerr, "unknown error");
            if (gerr != nullptr) {
                g_error_free(gerr);
            }
            report_error(err);
            release_cancellable();
            cleanup_ctx();
            return;
        }

        {
            std::lock_guard<std::mutex> lock(state_mutex_);
            if (stopping_.load(std::memory_order_acquire)) {
                g_object_unref(conn);
                release_cancellable();
                cleanup_ctx();
                return;
            }
            dbus_conn_ = conn;
        }

        const char* unique_name = g_dbus_connection_get_unique_name(conn);
        if (unique_name == nullptr) {
            report_error("D-Bus connection has no unique name.");
            release_cancellable();
            cleanup_ctx();
            return;
        }
        const std::string sender_token = dbus_sender_to_path_token(unique_name);

        // 1. CreateSession
        const std::string tok1 = make_portal_token("fishao");
        const std::string sess_tok = "s_" + tok1;
        GVariantBuilder b1;
        g_variant_builder_init(&b1, G_VARIANT_TYPE("a{sv}"));
        g_variant_builder_add(&b1, "{sv}", "handle_token", g_variant_new_string(tok1.c_str()));
        g_variant_builder_add(&b1, "{sv}", "session_handle_token", g_variant_new_string(sess_tok.c_str()));

        guint code = 2;
        GVariant* res = nullptr;
        std::string err;
        if (!portal_request(
                conn, cancellable, ctx, sender_token, "CreateSession",
                g_variant_new("(a{sv})", &b1), tok1, 15, code, res, err)) {
            report_error(err);
            release_cancellable();
            cleanup_ctx();
            return;
        }

        std::string session_path;
        if (code == 0 && res != nullptr) {
            const gchar* sp = nullptr;
            if (g_variant_lookup(res, "session_handle", "&s", &sp) && sp != nullptr) {
                session_path = sp;
            }
        }
        if (res != nullptr) {
            g_variant_unref(res);
            res = nullptr;
        }
        if (code != 0 || session_path.empty()) {
            report_error("ScreenCast CreateSession was rejected.");
            release_cancellable();
            cleanup_ctx();
            return;
        }

        {
            std::lock_guard<std::mutex> lock(state_mutex_);
            session_path_ = session_path;
        }

        // 2. SelectSources (always Window on Wayland — clean capture, no OS border)
        const std::string tok2 = make_portal_token("fishao");
        const uint32_t source_types = kPortalSourceWindow;
        const std::string saved_token = load_screencast_token(config_.data_dir, CaptureMode::Window);

        GVariantBuilder b2;
        g_variant_builder_init(&b2, G_VARIANT_TYPE("a{sv}"));
        g_variant_builder_add(&b2, "{sv}", "handle_token", g_variant_new_string(tok2.c_str()));
        g_variant_builder_add(&b2, "{sv}", "types", g_variant_new_uint32(source_types));
        g_variant_builder_add(&b2, "{sv}", "multiple", g_variant_new_boolean(FALSE));
        g_variant_builder_add(&b2, "{sv}", "cursor_mode", g_variant_new_uint32(kPortalCursorHidden));
        g_variant_builder_add(&b2, "{sv}", "persist_mode", g_variant_new_uint32(kPortalPersistAcrossRuns));
        if (!saved_token.empty()) {
            g_variant_builder_add(&b2, "{sv}", "restore_token", g_variant_new_string(saved_token.c_str()));
        }

        if (!portal_request(
                conn, cancellable, ctx, sender_token, "SelectSources",
                g_variant_new("(oa{sv})", session_path.c_str(), &b2), tok2, 15, code, res, err)) {
            report_error(err);
            release_cancellable();
            cleanup_ctx();
            return;
        }
        if (res != nullptr) {
            g_variant_unref(res);
            res = nullptr;
        }
        if (code != 0) {
            report_error("ScreenCast SelectSources was rejected.");
            release_cancellable();
            cleanup_ctx();
            return;
        }

        // 3. Start (interactive picker or silent restore using saved token)
        const std::string tok3 = make_portal_token("fishao");
        GVariantBuilder b3;
        g_variant_builder_init(&b3, G_VARIANT_TYPE("a{sv}"));
        g_variant_builder_add(&b3, "{sv}", "handle_token", g_variant_new_string(tok3.c_str()));

        if (!portal_request(
                conn, cancellable, ctx, sender_token, "Start",
                g_variant_new("(osa{sv})", session_path.c_str(), "", &b3), tok3, 120, code, res, err)) {
            report_error(err);
            release_cancellable();
            cleanup_ctx();
            return;
        }
        if (code != 0 || res == nullptr) {
            if (res != nullptr) {
                g_variant_unref(res);
            }
            if (!saved_token.empty()) {
                remove_file_if_exists(screencast_token_path(config_.data_dir, CaptureMode::Window));
            }
            report_error("ScreenCast selection cancelled.");
            release_cancellable();
            cleanup_ctx();
            return;
        }

        const gchar* new_token = nullptr;
        if (g_variant_lookup(res, "restore_token", "&s", &new_token) && new_token != nullptr) {
            save_screencast_token(config_.data_dir, CaptureMode::Window, new_token);
        }

        bool found_stream = false;
        uint32_t node_id = 0;
        bool has_origin = false;
        int origin_x = 0;
        int origin_y = 0;

        GVariant* streams = g_variant_lookup_value(res, "streams", G_VARIANT_TYPE("a(ua{sv})"));
        if (streams != nullptr) {
            if (g_variant_n_children(streams) > 0) {
                guint32 sid = 0;
                GVariant* props = nullptr;
                g_variant_get_child(streams, 0, "(u@a{sv})", &sid, &props);
                node_id = sid;
                found_stream = true;
                if (props != nullptr) {
                    gint32 px = 0;
                    gint32 py = 0;
                    if (g_variant_lookup(props, "position", "(ii)", &px, &py)) {
                        has_origin = true;
                        origin_x = static_cast<int>(px);
                        origin_y = static_cast<int>(py);
                    }
                    g_variant_unref(props);
                }
            }
            g_variant_unref(streams);
        }
        g_variant_unref(res);
        res = nullptr;

        if (!found_stream) {
            report_error("No PipeWire stream returned by ScreenCast portal.");
            release_cancellable();
            cleanup_ctx();
            return;
        }

        {
            std::lock_guard<std::mutex> lock(origin_mutex_);
            has_monitor_origin_ = has_origin;
            monitor_origin_x_ = origin_x;
            monitor_origin_y_ = origin_y;
        }

        // 4. OpenPipeWireRemote -> Unix FD for native PipeWire connection
        GVariantBuilder b4;
        g_variant_builder_init(&b4, G_VARIANT_TYPE("a{sv}"));
        GUnixFDList* fd_list = nullptr;
        gerr = nullptr;
        GVariant* fd_reply = g_dbus_connection_call_with_unix_fd_list_sync(
            conn,
            kPortalBus,
            kPortalPath,
            kScreenCastIface,
            "OpenPipeWireRemote",
            g_variant_new("(oa{sv})", session_path.c_str(), &b4),
            G_VARIANT_TYPE("(h)"),
            G_DBUS_CALL_FLAGS_NONE,
            15000,
            nullptr,
            &fd_list,
            cancellable,
            &gerr
        );
        if (fd_reply == nullptr) {
            err = "OpenPipeWireRemote failed: " + gerror_message(gerr, "unknown error");
            if (gerr != nullptr) {
                g_error_free(gerr);
            }
            if (fd_list != nullptr) {
                g_object_unref(fd_list);
            }
            report_error(err);
            release_cancellable();
            cleanup_ctx();
            return;
        }

        gint32 fd_index = 0;
        g_variant_get(fd_reply, "(h)", &fd_index);
        g_variant_unref(fd_reply);

        if (fd_list == nullptr) {
            report_error("OpenPipeWireRemote returned no Unix FD list.");
            release_cancellable();
            cleanup_ctx();
            return;
        }

        gerr = nullptr;
        // g_unix_fd_list_get returns a newly duplicated FD owned by the caller.
        const int pw_fd = g_unix_fd_list_get(fd_list, fd_index, &gerr);
        g_object_unref(fd_list);
        if (pw_fd < 0) {
            err = "Failed to extract PipeWire FD: " + gerror_message(gerr, "invalid fd");
            if (gerr != nullptr) {
                g_error_free(gerr);
            }
            report_error(err);
            release_cancellable();
            cleanup_ctx();
            return;
        }

        if (stopping_.load(std::memory_order_acquire)) {
            ::close(pw_fd);
            release_cancellable();
            cleanup_ctx();
            return;
        }

        if (!start_pipewire_stream(pw_fd, node_id, err)) {
            report_error(err);
            release_cancellable();
            cleanup_ctx();
            return;
        }

        release_cancellable();
        cleanup_ctx();

        if (!stopping_.load(std::memory_order_acquire)) {
            ready_.store(true, std::memory_order_release);
            if (on_ready_) {
                on_ready_();
            }
        }
    }

    bool start_pipewire_stream(int pw_fd, uint32_t node_id, std::string& out_error) {
        ensure_pipewire_init();

        struct pw_thread_loop* loop = pw_thread_loop_new("fishao-hud-pipewire", nullptr);
        if (loop == nullptr) {
            ::close(pw_fd);
            out_error = "Failed to create PipeWire thread loop.";
            return false;
        }

        struct pw_context* context = pw_context_new(pw_thread_loop_get_loop(loop), nullptr, 0);
        if (context == nullptr) {
            pw_thread_loop_destroy(loop);
            ::close(pw_fd);
            out_error = "Failed to create PipeWire context.";
            return false;
        }

        // pw_core_connect_fd takes ownership of pw_fd on success.
        struct pw_core* core = pw_context_connect_fd(context, pw_fd, nullptr, 0);
        if (core == nullptr) {
            pw_context_destroy(context);
            pw_thread_loop_destroy(loop);
            ::close(pw_fd);
            out_error = "Failed to connect to PipeWire remote FD.";
            return false;
        }

        static const struct pw_core_events kCoreEvents = []() {
            struct pw_core_events ev{};
            ev.version = PW_VERSION_CORE_EVENTS;
            ev.error = &WaylandPipeWireBackend::on_core_error;
            return ev;
        }();
        std::memset(&core_listener_, 0, sizeof(core_listener_));
        pw_core_add_listener(core, &core_listener_, &kCoreEvents, this);

        struct pw_properties* props = pw_properties_new(
            PW_KEY_MEDIA_TYPE, "Video",
            PW_KEY_MEDIA_CATEGORY, "Capture",
            PW_KEY_MEDIA_ROLE, "Screen",
            nullptr
        );
        struct pw_stream* stream = pw_stream_new(core, "fishao-hud-capture", props);
        if (stream == nullptr) {
            spa_hook_remove(&core_listener_);
            pw_core_disconnect(core);
            pw_context_destroy(context);
            pw_thread_loop_destroy(loop);
            out_error = "Failed to create PipeWire video stream.";
            return false;
        }

        static const struct pw_stream_events kStreamEvents = []() {
            struct pw_stream_events ev{};
            ev.version = PW_VERSION_STREAM_EVENTS;
            ev.state_changed = &WaylandPipeWireBackend::on_stream_state_changed;
            ev.param_changed = &WaylandPipeWireBackend::on_stream_param_changed;
            ev.process = &WaylandPipeWireBackend::on_stream_process;
            return ev;
        }();
        std::memset(&stream_listener_, 0, sizeof(stream_listener_));
        pw_stream_add_listener(stream, &stream_listener_, &kStreamEvents, this);

        uint8_t pod_buf[1024];
        struct spa_pod_builder builder{};
        builder.data = pod_buf;
        builder.size = sizeof(pod_buf);

        const int32_t max_fps = config_.max_fps > 0 ? config_.max_fps : 240;
        const int32_t def_fps = config_.max_fps > 0 ? config_.max_fps : 60;

        struct spa_pod_frame obj_frame{};
        spa_pod_builder_push_object(
            &builder,
            &obj_frame,
            SPA_TYPE_OBJECT_Format,
            SPA_PARAM_EnumFormat
        );
        spa_pod_builder_add(
            &builder,
            SPA_FORMAT_mediaType, SPA_POD_Id(SPA_MEDIA_TYPE_video),
            SPA_FORMAT_mediaSubtype, SPA_POD_Id(SPA_MEDIA_SUBTYPE_raw),
            0
        );
        append_id_enum_choice(
            &builder,
            SPA_FORMAT_VIDEO_format,
            {
                SPA_VIDEO_FORMAT_BGRx,
                SPA_VIDEO_FORMAT_BGRA,
                SPA_VIDEO_FORMAT_RGBx,
                SPA_VIDEO_FORMAT_RGBA,
                SPA_VIDEO_FORMAT_RGB,
            }
        );
        append_rect_range_choice(
            &builder,
            SPA_FORMAT_VIDEO_size,
            spa_rectangle{1920, 1080},
            spa_rectangle{1, 1},
            spa_rectangle{16384, 16384}
        );
        append_fraction_range_choice(
            &builder,
            SPA_FORMAT_VIDEO_framerate,
            spa_fraction{static_cast<uint32_t>(def_fps), 1},
            spa_fraction{0, 1},
            spa_fraction{static_cast<uint32_t>(max_fps), 1}
        );
        const struct spa_pod* params[1] = {
            static_cast<const struct spa_pod*>(spa_pod_builder_pop(&builder, &obj_frame))
        };

        const int connect_rc = pw_stream_connect(
            stream,
            PW_DIRECTION_INPUT,
            node_id,
            static_cast<enum pw_stream_flags>(
                PW_STREAM_FLAG_AUTOCONNECT | PW_STREAM_FLAG_MAP_BUFFERS
            ),
            params,
            1
        );
        if (connect_rc < 0) {
            spa_hook_remove(&stream_listener_);
            pw_stream_destroy(stream);
            spa_hook_remove(&core_listener_);
            pw_core_disconnect(core);
            pw_context_destroy(context);
            pw_thread_loop_destroy(loop);
            out_error = "pw_stream_connect failed with code " + std::to_string(connect_rc);
            return false;
        }

        {
            std::lock_guard<std::mutex> lock(state_mutex_);
            if (stopping_.load(std::memory_order_acquire)) {
                spa_hook_remove(&stream_listener_);
                pw_stream_destroy(stream);
                spa_hook_remove(&core_listener_);
                pw_core_disconnect(core);
                pw_context_destroy(context);
                pw_thread_loop_destroy(loop);
                out_error = "Capture stopped before PipeWire loop started.";
                return false;
            }
            pw_context_ = context;
            pw_core_ = core;
            pw_stream_ = stream;
            pw_fd_ = -1;  // Owned by pw_core.
            core_listener_registered_ = true;
            stream_listener_registered_ = true;
            if (pw_thread_loop_start(loop) < 0) {
                spa_hook_remove(&stream_listener_);
                pw_stream_destroy(stream);
                spa_hook_remove(&core_listener_);
                pw_core_disconnect(core);
                pw_context_destroy(context);
                pw_thread_loop_destroy(loop);
                pw_stream_ = nullptr;
                pw_core_ = nullptr;
                pw_context_ = nullptr;
                core_listener_registered_ = false;
                stream_listener_registered_ = false;
                out_error = "Failed to start PipeWire thread loop.";
                return false;
            }
            pw_loop_ = loop;
        }
        return true;
    }

    static void on_core_error(
        void* userdata,
        uint32_t id,
        int seq,
        int res,
        const char* message
    ) {
        auto* self = static_cast<WaylandPipeWireBackend*>(userdata);
        if (self == nullptr || self->stopping_.load(std::memory_order_acquire)) {
            return;
        }
        if (id == PW_ID_CORE) {
            self->ready_.store(false, std::memory_order_release);
            std::ostringstream oss;
            oss << "PipeWire core error (seq=" << seq << ", res=" << res << "): "
                << (message != nullptr ? message : "unknown");
            self->report_error(oss.str());
        }
    }

    static void on_stream_state_changed(
        void* userdata,
        enum pw_stream_state /*old_state*/,
        enum pw_stream_state state,
        const char* error
    ) {
        auto* self = static_cast<WaylandPipeWireBackend*>(userdata);
        if (self == nullptr || self->stopping_.load(std::memory_order_acquire)) {
            return;
        }
        if (state == PW_STREAM_STATE_ERROR) {
            self->ready_.store(false, std::memory_order_release);
            self->report_error(
                std::string("PipeWire stream error: ") + (error != nullptr ? error : "unknown")
            );
        }
    }

    static void on_stream_param_changed(
        void* userdata,
        uint32_t id,
        const struct spa_pod* param
    ) {
        auto* self = static_cast<WaylandPipeWireBackend*>(userdata);
        if (self == nullptr || param == nullptr || id != SPA_PARAM_Format) {
            return;
        }
        if (self->pw_stream_ == nullptr) {
            return;
        }

        uint32_t media_type = 0;
        uint32_t media_subtype = 0;
        if (spa_format_parse(param, &media_type, &media_subtype) < 0) {
            return;
        }
        if (media_type != SPA_MEDIA_TYPE_video || media_subtype != SPA_MEDIA_SUBTYPE_raw) {
            return;
        }

        struct spa_video_info_raw info{};
        if (spa_format_video_raw_parse(param, &info) < 0) {
            return;
        }
        const auto fmt = spa_video_format_to_pixel_format(static_cast<uint32_t>(info.format));
        if (!fmt.has_value() || info.size.width == 0 || info.size.height == 0) {
            self->report_error("Negotiated PipeWire video format is unsupported.");
            return;
        }

        self->video_width_ = static_cast<int>(info.size.width);
        self->video_height_ = static_cast<int>(info.size.height);
        self->video_format_ = *fmt;
        self->has_negotiated_format_ = true;

        // Explicitly request CPU-readable shared memory buffers (MemPtr | MemFd), not opaque DMA-BUFs.
        uint8_t buf_pod[512];
        struct spa_pod_builder builder{};
        builder.data = buf_pod;
        builder.size = sizeof(buf_pod);

        struct spa_pod_frame frame{};
        spa_pod_builder_push_object(
            &builder,
            &frame,
            SPA_TYPE_OBJECT_ParamBuffers,
            SPA_PARAM_Buffers
        );
        append_int_range_choice(&builder, SPA_PARAM_BUFFERS_buffers, 4, 2, 8);
        spa_pod_builder_prop(&builder, SPA_PARAM_BUFFERS_blocks, 0);
        spa_pod_builder_int(&builder, 1);
        append_int_flags_choice(
            &builder,
            SPA_PARAM_BUFFERS_dataType,
            static_cast<int32_t>((1u << SPA_DATA_MemPtr) | (1u << SPA_DATA_MemFd))
        );
        const struct spa_pod* buf_params[1] = {
            static_cast<const struct spa_pod*>(spa_pod_builder_pop(&builder, &frame))
        };
        pw_stream_update_params(self->pw_stream_, buf_params, 1);
    }

    static void on_stream_process(void* userdata) {
        auto* self = static_cast<WaylandPipeWireBackend*>(userdata);
        if (self == nullptr || self->stopping_.load(std::memory_order_acquire)) {
            return;
        }
        struct pw_stream* stream = self->pw_stream_;
        if (stream == nullptr) {
            return;
        }

        // Drain queued buffers so we always process the freshest compositor frame.
        struct pw_buffer* latest = nullptr;
        struct pw_buffer* next = nullptr;
        while ((next = pw_stream_dequeue_buffer(stream)) != nullptr) {
            if (latest != nullptr) {
                pw_stream_queue_buffer(stream, latest);
            }
            latest = next;
        }
        if (latest == nullptr) {
            return;
        }
        BufferRequeueGuard requeue{stream, latest};

        if (!self->has_negotiated_format_ || latest->buffer == nullptr || latest->buffer->n_datas == 0) {
            return;
        }

        const double now = monotonic_seconds();
        if (self->config_.max_fps > 0 && self->last_emit_sec_ > 0.0) {
            const double min_interval = (1.0 / static_cast<double>(self->config_.max_fps)) * 0.9;
            if ((now - self->last_emit_sec_) < min_interval) {
                return;
            }
        }

        struct spa_data* d = &latest->buffer->datas[0];
        if (d->chunk == nullptr) {
            return;
        }

        const uint8_t* base = nullptr;
        size_t avail = 0;
        MmapGuard mmap_guard;

        if (d->type == SPA_DATA_MemPtr) {
            if (d->data == nullptr || d->maxsize == 0) {
                return;
            }
            base = static_cast<const uint8_t*>(d->data);
            avail = static_cast<size_t>(d->maxsize);
        } else if (d->type == SPA_DATA_MemFd) {
            if (d->data != nullptr && d->maxsize > 0) {
                base = static_cast<const uint8_t*>(d->data);
                avail = static_cast<size_t>(d->maxsize);
            } else if (d->fd >= 0 && d->maxsize > 0) {
                const long page_size_raw = ::sysconf(_SC_PAGESIZE);
                const size_t page_size = page_size_raw > 0 ? static_cast<size_t>(page_size_raw) : 4096u;
                const size_t raw_off = static_cast<size_t>(d->mapoffset);
                const size_t aligned_off = raw_off & ~(page_size - 1u);
                const size_t delta = raw_off - aligned_off;
                const size_t map_len = static_cast<size_t>(d->maxsize) + delta;
                void* mapped = ::mmap(
                    nullptr,
                    map_len,
                    PROT_READ,
                    MAP_SHARED,
                    static_cast<int>(d->fd),
                    static_cast<off_t>(aligned_off)
                );
                if (mapped == MAP_FAILED) {
                    return;
                }
                mmap_guard.addr = mapped;
                mmap_guard.length = map_len;
                base = static_cast<const uint8_t*>(mapped) + delta;
                avail = static_cast<size_t>(d->maxsize);
            } else {
                return;
            }
        } else {
            return;
        }

        const int width = self->video_width_;
        const int height = self->video_height_;
        const PixelFormat fmt = self->video_format_;
        const int bpp = bytes_per_pixel(fmt);
        const int32_t stride = d->chunk->stride > 0 ? d->chunk->stride : (width * bpp);
        if (width <= 0 || height <= 0 || stride < width * bpp) {
            return;
        }

        const size_t offset = static_cast<size_t>(d->chunk->offset);
        if (offset > avail) {
            return;
        }
        const size_t usable = d->chunk->size > 0
                                  ? std::min(static_cast<size_t>(d->chunk->size), avail - offset)
                                  : (avail - offset);
        const size_t required =
            static_cast<size_t>(stride) * static_cast<size_t>(height - 1) +
            static_cast<size_t>(width) * static_cast<size_t>(bpp);
        if (required > usable) {
            return;
        }

        bool has_origin = false;
        int origin_x = 0;
        int origin_y = 0;
        {
            std::lock_guard<std::mutex> lock(self->origin_mutex_);
            has_origin = self->has_monitor_origin_;
            origin_x = self->monitor_origin_x_;
            origin_y = self->monitor_origin_y_;
        }

        const uint64_t seq = self->seq_.fetch_add(1, std::memory_order_relaxed) + 1;
        self->last_emit_sec_ = now;

        FrameView fv;
        fv.data = base + offset;
        fv.width = width;
        fv.height = height;
        fv.stride = stride;
        fv.format = fmt;
        fv.origin_x = has_origin ? origin_x : 0;
        fv.origin_y = has_origin ? origin_y : 0;
        fv.has_monitor_origin = has_origin;
        fv.monitor_origin_x = origin_x;
        fv.monitor_origin_y = origin_y;
        fv.dpr = 1.0f;
        fv.seq = seq;
        fv.captured_at_sec = now;

        {
            std::lock_guard<std::mutex> lock(self->latest_mutex_);
            self->latest_frame_ = OwnedFrame::copy_from(fv);
        }

        if (self->on_frame_) {
            self->on_frame_(fv);
        }
    }

    CaptureConfig config_;
    std::atomic<bool> stopping_{false};
    std::atomic<bool> ready_{false};
    std::atomic<uint64_t> seq_{0};

    ReadyCallback on_ready_;
    FrameCallback on_frame_;
    ErrorCallback on_error_;

    std::thread setup_thread_;

    mutable std::mutex state_mutex_;
    GMainContext* setup_ctx_ = nullptr;
    GCancellable* cancellable_ = nullptr;
    GDBusConnection* dbus_conn_ = nullptr;
    std::string session_path_;
    struct pw_thread_loop* pw_loop_ = nullptr;
    struct pw_context* pw_context_ = nullptr;
    struct pw_core* pw_core_ = nullptr;
    struct pw_stream* pw_stream_ = nullptr;
    struct spa_hook core_listener_{};
    struct spa_hook stream_listener_{};
    bool core_listener_registered_ = false;
    bool stream_listener_registered_ = false;
    int pw_fd_ = -1;

    mutable std::mutex error_mutex_;
    std::string last_error_;

    mutable std::mutex origin_mutex_;
    bool has_monitor_origin_ = false;
    int monitor_origin_x_ = 0;
    int monitor_origin_y_ = 0;

    mutable std::mutex latest_mutex_;
    OwnedFrame latest_frame_;

    // Accessed solely from the PipeWire thread loop.
    int video_width_ = 0;
    int video_height_ = 0;
    PixelFormat video_format_ = PixelFormat::BGRX8;
    bool has_negotiated_format_ = false;
    double last_emit_sec_ = 0.0;
};

// ---------------------------------------------------------------------------
// X11 MIT-SHM + RandR backend
// ---------------------------------------------------------------------------

class X11XShmBackend final : public ICaptureBackend {
public:
    explicit X11XShmBackend(const CaptureConfig& config)
        : config_(config) {}

    ~X11XShmBackend() override {
        stop();
    }

    std::string backend_name() const override {
        return "linux-x11-xshm";
    }

    CaptureMode active_mode() const override {
        return config_.mode;
    }

    bool is_push_streaming() const override {
        return false;
    }

    bool is_ready() const override {
        return ready_.load(std::memory_order_acquire);
    }

    std::string last_error() const override {
        std::lock_guard<std::mutex> lock(error_mutex_);
        return last_error_;
    }

    GameWindowInfo poll_game_state() override {
        GameWindowInfo info;
        info.running = is_fishao_running("/proc", config_.process_name_hint);
        if (!info.running) {
            return info;
        }
        info.visible = true;
        info.focused = true;

        std::lock_guard<std::mutex> lock(x11_mutex_);
        if (conn_ != nullptr && screen_ != nullptr) {
            populate_ewmh_state_unlocked(conn_, screen_, atoms_, monitors_, info);
            return info;
        }

        // Allow --info before start() to report accurate X11 geometry/focus.
        int screen_num = 0;
        xcb_connection_t* tmp_conn = xcb_connect(nullptr, &screen_num);
        if (tmp_conn == nullptr || xcb_connection_has_error(tmp_conn)) {
            if (tmp_conn != nullptr) {
                xcb_disconnect(tmp_conn);
            }
            return info;
        }
        xcb_screen_t* tmp_screen = find_screen(tmp_conn, screen_num);
        if (tmp_screen != nullptr) {
            const EwmhAtoms tmp_atoms = intern_ewmh_atoms(tmp_conn);
            const std::vector<MonitorInfo> tmp_mons = discover_monitors(tmp_conn, tmp_screen);
            populate_ewmh_state_unlocked(tmp_conn, tmp_screen, tmp_atoms, tmp_mons, info);
        }
        xcb_disconnect(tmp_conn);
        return info;
    }

    bool start(
        ReadyCallback on_ready,
        FrameCallback /*on_frame*/,
        ErrorCallback on_error
    ) override {
        stop();

        std::lock_guard<std::mutex> lock(x11_mutex_);
        int screen_num = 0;
        xcb_connection_t* conn = xcb_connect(nullptr, &screen_num);
        if (conn == nullptr || xcb_connection_has_error(conn)) {
            if (conn != nullptr) {
                xcb_disconnect(conn);
            }
            set_error("Failed to connect to X11 display.");
            if (on_error) {
                on_error(last_error());
            }
            return false;
        }

        xcb_screen_t* screen = find_screen(conn, screen_num);
        if (screen == nullptr) {
            xcb_disconnect(conn);
            set_error("Failed to locate default X11 screen.");
            if (on_error) {
                on_error(last_error());
            }
            return false;
        }

        conn_ = conn;
        screen_ = screen;
        root_bounds_ = Rect{0, 0, screen->width_in_pixels, screen->height_in_pixels};
        atoms_ = intern_ewmh_atoms(conn_);
        monitors_ = discover_monitors(conn_, screen_);
        pixel_format_ = (screen_->root_depth == 32) ? PixelFormat::BGRA8 : PixelFormat::BGRX8;
        bpp_ = detect_pixmap_bpp(conn_, screen_->root_depth);

        xcb_shm_query_version_cookie_t shm_cookie = xcb_shm_query_version(conn_);
        xcb_shm_query_version_reply_t* shm_reply =
            xcb_shm_query_version_reply(conn_, shm_cookie, nullptr);
        if (shm_reply != nullptr) {
            shm_available_ = true;
            std::free(shm_reply);
        } else {
            shm_available_ = false;
        }

        seq_ = 0;
        set_error("");
        ready_.store(true, std::memory_order_release);
        if (on_ready) {
            on_ready();
        }
        return true;
    }

    void stop() override {
        ready_.store(false, std::memory_order_release);
        std::lock_guard<std::mutex> lock(x11_mutex_);
        destroy_shm_unlocked();
        if (conn_ != nullptr) {
            xcb_disconnect(conn_);
            conn_ = nullptr;
        }
        screen_ = nullptr;
        monitors_.clear();
        root_bounds_ = Rect{};
        shm_available_ = false;
        seq_ = 0;
    }

    bool grab_frame(OwnedFrame& out) override {
        if (!ready_.load(std::memory_order_acquire)) {
            return false;
        }

        std::lock_guard<std::mutex> lock(x11_mutex_);
        if (conn_ == nullptr || screen_ == nullptr) {
            return false;
        }

        GameWindowInfo gs;
        gs.running = is_fishao_running("/proc", config_.process_name_hint);
        if (gs.running) {
            gs.visible = true;
            gs.focused = true;
            populate_ewmh_state_unlocked(conn_, screen_, atoms_, monitors_, gs);
        } else if (config_.allow_without_game) {
            populate_ewmh_state_unlocked(conn_, screen_, atoms_, monitors_, gs);
        }

        if (!config_.allow_without_game && (!gs.running || !gs.visible || !gs.focused)) {
            return false;
        }

        if (monitors_.empty()) {
            monitors_ = discover_monitors(conn_, screen_);
        }

        Rect cap_rect{};
        int mon_origin_x = 0;
        int mon_origin_y = 0;
        std::string mon_name;

        if (config_.mode == CaptureMode::Window) {
            if (gs.client_rect.empty()) {
                set_error("FISHAO window geometry not available on X11.");
                return false;
            }
            cap_rect = clamp_rect(gs.client_rect, root_bounds_);
            if (cap_rect.empty()) {
                set_error("FISHAO window lies outside X11 root screen bounds.");
                return false;
            }
            const MonitorInfo* mon = monitor_for_point(
                monitors_,
                cap_rect.x + cap_rect.width / 2,
                cap_rect.y + cap_rect.height / 2
            );
            if (mon != nullptr) {
                mon_origin_x = mon->rect.x;
                mon_origin_y = mon->rect.y;
                mon_name = mon->name;
            }
        } else {
            const MonitorInfo* chosen = pick_monitor_unlocked(gs.client_rect);
            if (chosen == nullptr) {
                set_error("No X11 monitors available for capture.");
                return false;
            }
            cap_rect = clamp_rect(chosen->rect, root_bounds_);
            if (cap_rect.empty()) {
                set_error("Selected X11 monitor lies outside root screen bounds.");
                return false;
            }
            mon_origin_x = chosen->rect.x;
            mon_origin_y = chosen->rect.y;
            mon_name = chosen->name;
        }

        const int width = cap_rect.width;
        const int height = cap_rect.height;
        const int stride = width * 4;
        const size_t required_bytes = static_cast<size_t>(stride) * static_cast<size_t>(height);

        if (bpp_ != 32) {
            set_error("Unsupported X11 pixmap bpp (expected 32-bit ZPixmap).");
            return false;
        }

        bool captured = false;
        if (shm_available_ && ensure_shm_unlocked(width, height)) {
            xcb_shm_get_image_cookie_t cookie = xcb_shm_get_image(
                conn_,
                screen_->root,
                static_cast<int16_t>(cap_rect.x),
                static_cast<int16_t>(cap_rect.y),
                static_cast<uint16_t>(width),
                static_cast<uint16_t>(height),
                ~0U,
                XCB_IMAGE_FORMAT_Z_PIXMAP,
                shm_seg_,
                0
            );
            xcb_generic_error_t* err = nullptr;
            xcb_shm_get_image_reply_t* reply = xcb_shm_get_image_reply(conn_, cookie, &err);
            if (reply != nullptr && err == nullptr) {
                out.width = width;
                out.height = height;
                out.stride = stride;
                out.format = pixel_format_;
                out.pixels.resize(required_bytes);
                std::memcpy(out.pixels.data(), shm_addr_, required_bytes);
                std::free(reply);
                captured = true;
            } else {
                if (reply != nullptr) {
                    std::free(reply);
                }
                if (err != nullptr) {
                    std::free(err);
                }
                destroy_shm_unlocked();
                shm_available_ = false;
            }
        }

        if (!captured) {
            xcb_get_image_cookie_t cookie = xcb_get_image(
                conn_,
                XCB_IMAGE_FORMAT_Z_PIXMAP,
                screen_->root,
                static_cast<int16_t>(cap_rect.x),
                static_cast<int16_t>(cap_rect.y),
                static_cast<uint16_t>(width),
                static_cast<uint16_t>(height),
                ~0U
            );
            xcb_generic_error_t* err = nullptr;
            xcb_get_image_reply_t* reply = xcb_get_image_reply(conn_, cookie, &err);
            if (reply == nullptr || err != nullptr) {
                if (reply != nullptr) {
                    std::free(reply);
                }
                if (err != nullptr) {
                    std::free(err);
                }
                set_error("xcb_get_image failed.");
                return false;
            }
            const int len = xcb_get_image_data_length(reply);
            if (len < 0 || static_cast<size_t>(len) < required_bytes) {
                std::free(reply);
                set_error("xcb_get_image returned truncated pixel buffer.");
                return false;
            }
            out.width = width;
            out.height = height;
            out.stride = stride;
            out.format = pixel_format_;
            out.pixels.resize(required_bytes);
            std::memcpy(out.pixels.data(), xcb_get_image_data(reply), required_bytes);
            std::free(reply);
        }

        ++seq_;
        out.origin_x = cap_rect.x;
        out.origin_y = cap_rect.y;
        out.has_monitor_origin = true;
        out.monitor_origin_x = mon_origin_x;
        out.monitor_origin_y = mon_origin_y;
        out.monitor_name = mon_name;
        out.dpr = 1.0f;
        out.seq = seq_;
        out.captured_at_sec = monotonic_seconds();
        return true;
    }

private:
    struct EwmhAtoms {
        xcb_atom_t net_active_window = XCB_ATOM_NONE;
        xcb_atom_t net_client_list = XCB_ATOM_NONE;
        xcb_atom_t net_wm_name = XCB_ATOM_NONE;
        xcb_atom_t utf8_string = XCB_ATOM_NONE;
        xcb_atom_t wm_name = XCB_ATOM_WM_NAME;
    };

    struct MonitorInfo {
        Rect rect{};
        std::string name;
        bool primary = false;
    };

    void set_error(const std::string& msg) {
        std::lock_guard<std::mutex> lock(error_mutex_);
        last_error_ = msg;
    }

    static xcb_screen_t* find_screen(xcb_connection_t* conn, int screen_num) {
        const xcb_setup_t* setup = xcb_get_setup(conn);
        if (setup == nullptr) {
            return nullptr;
        }
        xcb_screen_iterator_t iter = xcb_setup_roots_iterator(setup);
        for (int i = 0; i < screen_num && iter.rem > 0; ++i) {
            xcb_screen_next(&iter);
        }
        return iter.rem > 0 ? iter.data : nullptr;
    }

    static int detect_pixmap_bpp(xcb_connection_t* conn, uint8_t depth) {
        const xcb_setup_t* setup = xcb_get_setup(conn);
        if (setup == nullptr) {
            return 32;
        }
        xcb_format_iterator_t iter = xcb_setup_pixmap_formats_iterator(setup);
        for (; iter.rem > 0; xcb_format_next(&iter)) {
            if (iter.data->depth == depth) {
                return static_cast<int>(iter.data->bits_per_pixel);
            }
        }
        return 32;
    }

    static EwmhAtoms intern_ewmh_atoms(xcb_connection_t* conn) {
        auto req = [&](const char* name) {
            return xcb_intern_atom(conn, 0, static_cast<uint16_t>(std::strlen(name)), name);
        };
        auto finish = [&](xcb_intern_atom_cookie_t cookie) -> xcb_atom_t {
            xcb_intern_atom_reply_t* reply = xcb_intern_atom_reply(conn, cookie, nullptr);
            if (reply == nullptr) {
                return XCB_ATOM_NONE;
            }
            const xcb_atom_t atom = reply->atom;
            std::free(reply);
            return atom;
        };
        xcb_intern_atom_cookie_t c1 = req("_NET_ACTIVE_WINDOW");
        xcb_intern_atom_cookie_t c2 = req("_NET_CLIENT_LIST");
        xcb_intern_atom_cookie_t c3 = req("_NET_WM_NAME");
        xcb_intern_atom_cookie_t c4 = req("UTF8_STRING");
        EwmhAtoms atoms;
        atoms.net_active_window = finish(c1);
        atoms.net_client_list = finish(c2);
        atoms.net_wm_name = finish(c3);
        atoms.utf8_string = finish(c4);
        return atoms;
    }

    static std::string query_atom_name(xcb_connection_t* conn, xcb_atom_t atom) {
        if (atom == XCB_ATOM_NONE) {
            return {};
        }
        xcb_get_atom_name_cookie_t cookie = xcb_get_atom_name(conn, atom);
        xcb_get_atom_name_reply_t* reply = xcb_get_atom_name_reply(conn, cookie, nullptr);
        if (reply == nullptr) {
            return {};
        }
        std::string out(
            xcb_get_atom_name_name(reply),
            static_cast<size_t>(xcb_get_atom_name_name_length(reply))
        );
        std::free(reply);
        return out;
    }

    static std::vector<MonitorInfo> discover_monitors(xcb_connection_t* conn, xcb_screen_t* screen) {
        std::vector<MonitorInfo> mons;
        const xcb_query_extension_reply_t* randr_ext = xcb_get_extension_data(conn, &xcb_randr_id);
        if (randr_ext != nullptr && randr_ext->present) {
            xcb_randr_get_monitors_cookie_t cookie = xcb_randr_get_monitors(conn, screen->root, 1);
            xcb_randr_get_monitors_reply_t* reply =
                xcb_randr_get_monitors_reply(conn, cookie, nullptr);
            if (reply != nullptr) {
                xcb_randr_monitor_info_iterator_t iter =
                    xcb_randr_get_monitors_monitors_iterator(reply);
                for (; iter.rem > 0; xcb_randr_monitor_info_next(&iter)) {
                    const xcb_randr_monitor_info_t* mi = iter.data;
                    if (mi->width == 0 || mi->height == 0) {
                        continue;
                    }
                    MonitorInfo info;
                    info.rect = Rect{mi->x, mi->y, mi->width, mi->height};
                    info.primary = (mi->primary != 0);
                    info.name = query_atom_name(conn, mi->name);
                    if (info.name.empty()) {
                        info.name = "X11-Monitor-" + std::to_string(mons.size());
                    }
                    mons.push_back(std::move(info));
                }
                std::free(reply);
            }
        }
        if (mons.empty()) {
            MonitorInfo fallback;
            fallback.rect = Rect{0, 0, screen->width_in_pixels, screen->height_in_pixels};
            fallback.name = "X11-Root";
            fallback.primary = true;
            mons.push_back(std::move(fallback));
        }
        return mons;
    }

    static const MonitorInfo* monitor_for_point(
        const std::vector<MonitorInfo>& mons,
        int x,
        int y
    ) noexcept {
        for (const auto& mon : mons) {
            if (rect_contains(mon.rect, x, y)) {
                return &mon;
            }
        }
        return nullptr;
    }

    const MonitorInfo* pick_monitor_unlocked(const Rect& game_rect) const {
        if (monitors_.empty()) {
            return nullptr;
        }
        const std::string override_str = read_env("FISHAO_X11_MONITOR");
        if (!override_str.empty() && is_all_digits(override_str)) {
            size_t idx = 0;
            const auto [ptr, ec] =
                std::from_chars(override_str.data(), override_str.data() + override_str.size(), idx);
            if (ec == std::errc{} && ptr == override_str.data() + override_str.size() &&
                idx < monitors_.size()) {
                return &monitors_[idx];
            }
        }
        if (!game_rect.empty()) {
            const MonitorInfo* hosting = monitor_for_point(
                monitors_,
                game_rect.x + game_rect.width / 2,
                game_rect.y + game_rect.height / 2
            );
            if (hosting != nullptr) {
                return hosting;
            }
        }
        for (const auto& mon : monitors_) {
            if (mon.primary) {
                return &mon;
            }
        }
        return &monitors_.front();
    }

    static std::string query_window_title(
        xcb_connection_t* conn,
        const EwmhAtoms& atoms,
        xcb_window_t win
    ) {
        auto read_prop = [&](xcb_atom_t prop, xcb_atom_t type) -> std::string {
            if (prop == XCB_ATOM_NONE || type == XCB_ATOM_NONE) {
                return {};
            }
            xcb_get_property_cookie_t cookie = xcb_get_property(conn, 0, win, prop, type, 0, 256);
            xcb_get_property_reply_t* reply = xcb_get_property_reply(conn, cookie, nullptr);
            if (reply == nullptr) {
                return {};
            }
            std::string title;
            const int len = xcb_get_property_value_length(reply);
            if (len > 0) {
                title.assign(static_cast<const char*>(xcb_get_property_value(reply)), static_cast<size_t>(len));
            }
            std::free(reply);
            return title;
        };

        std::string title = read_prop(atoms.net_wm_name, atoms.utf8_string);
        if (title.empty()) {
            title = read_prop(atoms.wm_name, XCB_ATOM_STRING);
        }
        return title;
    }

    static bool query_window_geometry(
        xcb_connection_t* conn,
        xcb_window_t root,
        xcb_window_t win,
        Rect& out_rect,
        bool& out_viewable
    ) {
        out_viewable = true;
        xcb_get_geometry_cookie_t geo_cookie = xcb_get_geometry(conn, win);
        xcb_get_window_attributes_cookie_t attr_cookie = xcb_get_window_attributes(conn, win);
        xcb_get_geometry_reply_t* geo = xcb_get_geometry_reply(conn, geo_cookie, nullptr);
        xcb_get_window_attributes_reply_t* attr =
            xcb_get_window_attributes_reply(conn, attr_cookie, nullptr);

        if (attr != nullptr) {
            out_viewable = (attr->map_state == XCB_MAP_STATE_VIEWABLE);
            std::free(attr);
        }
        if (geo == nullptr) {
            return false;
        }
        const int w = geo->width;
        const int h = geo->height;
        const int gx = geo->x;
        const int gy = geo->y;
        std::free(geo);

        xcb_translate_coordinates_cookie_t tr_cookie =
            xcb_translate_coordinates(conn, win, root, 0, 0);
        xcb_translate_coordinates_reply_t* tr =
            xcb_translate_coordinates_reply(conn, tr_cookie, nullptr);
        int x = gx;
        int y = gy;
        if (tr != nullptr) {
            x = tr->dst_x;
            y = tr->dst_y;
            std::free(tr);
        }
        out_rect = Rect{x, y, w, h};
        return !out_rect.empty();
    }

    bool title_matches(std::string_view title) const {
        if (title.empty()) {
            return false;
        }
        const std::string lower = to_lower_ascii(title);
        const std::string hint = to_lower_ascii(config_.window_title_hint);
        if (!hint.empty() && lower.find(hint) != std::string::npos) {
            return true;
        }
        return lower.find("fishao") != std::string::npos;
    }

    void populate_ewmh_state_unlocked(
        xcb_connection_t* conn,
        xcb_screen_t* screen,
        const EwmhAtoms& atoms,
        const std::vector<MonitorInfo>& mons,
        GameWindowInfo& info
    ) const {
        xcb_window_t active_win = XCB_WINDOW_NONE;
        if (atoms.net_active_window != XCB_ATOM_NONE) {
            xcb_get_property_cookie_t cookie = xcb_get_property(
                conn, 0, screen->root, atoms.net_active_window, XCB_ATOM_WINDOW, 0, 1
            );
            xcb_get_property_reply_t* reply = xcb_get_property_reply(conn, cookie, nullptr);
            if (reply != nullptr) {
                if (xcb_get_property_value_length(reply) >= static_cast<int>(sizeof(xcb_window_t))) {
                    std::memcpy(&active_win, xcb_get_property_value(reply), sizeof(xcb_window_t));
                }
                std::free(reply);
            }
        }

        xcb_window_t game_win = XCB_WINDOW_NONE;
        std::string game_title;

        if (active_win != XCB_WINDOW_NONE) {
            const std::string active_title = query_window_title(conn, atoms, active_win);
            if (title_matches(active_title)) {
                game_win = active_win;
                game_title = active_title;
            }
        }

        if (game_win == XCB_WINDOW_NONE && atoms.net_client_list != XCB_ATOM_NONE) {
            xcb_get_property_cookie_t cookie = xcb_get_property(
                conn, 0, screen->root, atoms.net_client_list, XCB_ATOM_WINDOW, 0, 512
            );
            xcb_get_property_reply_t* reply = xcb_get_property_reply(conn, cookie, nullptr);
            if (reply != nullptr) {
                const int len = xcb_get_property_value_length(reply);
                const int count = len / static_cast<int>(sizeof(xcb_window_t));
                const auto* wins = static_cast<const xcb_window_t*>(xcb_get_property_value(reply));
                for (int i = 0; i < count; ++i) {
                    const std::string title = query_window_title(conn, atoms, wins[i]);
                    if (title_matches(title)) {
                        game_win = wins[i];
                        game_title = title;
                        break;
                    }
                }
                std::free(reply);
            }
        }

        if (game_win == XCB_WINDOW_NONE) {
            // Gracefully leave visible/focused unchanged (true when running) if EWMH found no match.
            return;
        }

        Rect rect{};
        bool viewable = true;
        query_window_geometry(conn, screen->root, game_win, rect, viewable);
        info.visible = viewable;
        info.focused = (active_win == XCB_WINDOW_NONE) ? true : (active_win == game_win);
        info.window_title = std::move(game_title);
        info.client_rect = rect;

        if (!rect.empty()) {
            const MonitorInfo* mon =
                monitor_for_point(mons, rect.x + rect.width / 2, rect.y + rect.height / 2);
            if (mon != nullptr) {
                info.has_monitor_origin = true;
                info.monitor_origin_x = mon->rect.x;
                info.monitor_origin_y = mon->rect.y;
                info.monitor_name = mon->name;
            }
        }
    }

    bool ensure_shm_unlocked(int width, int height) {
        const size_t bytes = static_cast<size_t>(width) * static_cast<size_t>(height) * 4u;
        if (shm_attached_ && shm_width_ == width && shm_height_ == height && shm_bytes_ == bytes) {
            return true;
        }

        destroy_shm_unlocked();

        const int shmid = ::shmget(IPC_PRIVATE, bytes, IPC_CREAT | 0600);
        if (shmid < 0) {
            shm_available_ = false;
            return false;
        }
        void* addr = ::shmat(shmid, nullptr, 0);
        if (addr == reinterpret_cast<void*>(-1) || addr == nullptr) {
            ::shmctl(shmid, IPC_RMID, nullptr);
            shm_available_ = false;
            return false;
        }

        const xcb_shm_seg_t seg = xcb_generate_id(conn_);
        xcb_void_cookie_t attach_cookie =
            xcb_shm_attach_checked(conn_, seg, static_cast<uint32_t>(shmid), 0);
        xcb_generic_error_t* err = xcb_request_check(conn_, attach_cookie);
        if (err != nullptr) {
            std::free(err);
            ::shmdt(addr);
            ::shmctl(shmid, IPC_RMID, nullptr);
            shm_available_ = false;
            return false;
        }

        // Mark segment for automatic kernel cleanup once both X server and process detach.
        ::shmctl(shmid, IPC_RMID, nullptr);

        shm_id_ = -1;
        shm_addr_ = addr;
        shm_seg_ = seg;
        shm_attached_ = true;
        shm_width_ = width;
        shm_height_ = height;
        shm_bytes_ = bytes;
        return true;
    }

    void destroy_shm_unlocked() {
        if (shm_attached_ && conn_ != nullptr) {
            xcb_shm_detach(conn_, shm_seg_);
            xcb_flush(conn_);
        }
        if (shm_addr_ != nullptr && shm_addr_ != reinterpret_cast<void*>(-1)) {
            ::shmdt(shm_addr_);
        }
        if (shm_id_ >= 0) {
            ::shmctl(shm_id_, IPC_RMID, nullptr);
        }
        shm_attached_ = false;
        shm_addr_ = nullptr;
        shm_id_ = -1;
        shm_seg_ = 0;
        shm_width_ = 0;
        shm_height_ = 0;
        shm_bytes_ = 0;
    }

    CaptureConfig config_;
    std::atomic<bool> ready_{false};

    mutable std::mutex error_mutex_;
    std::string last_error_;

    std::mutex x11_mutex_;
    xcb_connection_t* conn_ = nullptr;
    xcb_screen_t* screen_ = nullptr;
    Rect root_bounds_{};
    EwmhAtoms atoms_{};
    std::vector<MonitorInfo> monitors_;
    PixelFormat pixel_format_ = PixelFormat::BGRX8;
    int bpp_ = 32;
    bool shm_available_ = false;
    bool shm_attached_ = false;
    int shm_id_ = -1;
    void* shm_addr_ = nullptr;
    xcb_shm_seg_t shm_seg_ = 0;
    int shm_width_ = 0;
    int shm_height_ = 0;
    size_t shm_bytes_ = 0;
    uint64_t seq_ = 0;
};

}  // namespace

// ---------------------------------------------------------------------------
// Public testable Linux helpers & factories
// ---------------------------------------------------------------------------

bool is_wayland_session(
    std::string_view wayland_display,
    std::string_view xdg_session_type,
    std::string_view backend_override
) noexcept {
    if (!backend_override.empty()) {
        if (iequals_ascii(backend_override, "wayland")) {
            return true;
        }
        if (iequals_ascii(backend_override, "x11")) {
            return false;
        }
    }
    return !wayland_display.empty() && xdg_session_type != "x11";
}

bool is_wayland_session() {
    const std::string wayland_display = read_env("WAYLAND_DISPLAY");
    const std::string xdg_session_type = read_env("XDG_SESSION_TYPE");
    const std::string backend_override = read_env("FISHAO_HUD_LINUX_BACKEND");
    return is_wayland_session(wayland_display, xdg_session_type, backend_override);
}

bool is_fishao_running(
    const std::filesystem::path& proc_root,
    std::string_view process_name_hint
) {
    if (process_name_hint.empty()) {
        return false;
    }
    const std::string needle = to_lower_ascii(process_name_hint);

    std::error_code ec;
    std::filesystem::directory_iterator it(proc_root, ec);
    if (ec) {
        return false;
    }

    const std::filesystem::directory_iterator end;
    for (; it != end; it.increment(ec)) {
        if (ec) {
            ec.clear();
            continue;
        }
        const std::string name = it->path().filename().string();
        if (!is_all_digits(name)) {
            continue;
        }
        std::ifstream cmdline(it->path() / "cmdline", std::ios::binary);
        if (!cmdline) {
            continue;
        }
        std::string raw(
            (std::istreambuf_iterator<char>(cmdline)),
            std::istreambuf_iterator<char>()
        );
        if (raw.empty()) {
            continue;
        }
        if (to_lower_ascii(raw).find(needle) != std::string::npos) {
            return true;
        }
    }
    return false;
}

std::filesystem::path screencast_token_path(
    const std::filesystem::path& data_dir,
    CaptureMode mode
) {
    if (data_dir.empty()) {
        return {};
    }
    return data_dir / (mode == CaptureMode::Window ? "screencast_token_window" : "screencast_token");
}

std::string load_screencast_token(
    const std::filesystem::path& data_dir,
    CaptureMode mode
) {
    const std::filesystem::path path = screencast_token_path(data_dir, mode);
    if (path.empty()) {
        return {};
    }
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        return {};
    }
    std::string raw(
        (std::istreambuf_iterator<char>(in)),
        std::istreambuf_iterator<char>()
    );
    return std::string(trim_ascii(raw));
}

bool save_screencast_token(
    const std::filesystem::path& data_dir,
    CaptureMode mode,
    std::string_view token
) {
    const std::filesystem::path path = screencast_token_path(data_dir, mode);
    const std::string_view trimmed = trim_ascii(token);
    if (path.empty() || trimmed.empty()) {
        return false;
    }
    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    if (ec) {
        return false;
    }
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        return false;
    }
    out.write(trimmed.data(), static_cast<std::streamsize>(trimmed.size()));
    return out.good();
}

bool clear_screencast_tokens(const std::filesystem::path& data_dir) {
    if (data_dir.empty()) {
        return false;
    }
    bool had_error = false;
    const bool removed_monitor =
        remove_file_if_exists(screencast_token_path(data_dir, CaptureMode::Monitor), &had_error);
    const bool removed_window =
        remove_file_if_exists(screencast_token_path(data_dir, CaptureMode::Window), &had_error);
    return (removed_monitor || removed_window) && !had_error;
}

std::optional<PixelFormat> spa_video_format_to_pixel_format(uint32_t spa_format) noexcept {
    switch (spa_format) {
        case SPA_VIDEO_FORMAT_BGRx:
            return PixelFormat::BGRX8;
        case SPA_VIDEO_FORMAT_BGRA:
            return PixelFormat::BGRA8;
        case SPA_VIDEO_FORMAT_RGBx:
        case SPA_VIDEO_FORMAT_RGBA:
            return PixelFormat::RGBA8;
        case SPA_VIDEO_FORMAT_RGB:
            return PixelFormat::RGB8;
        default:
            return std::nullopt;
    }
}

std::unique_ptr<ICaptureBackend> create_linux_wayland_capture_backend(const CaptureConfig& config) {
    return std::make_unique<WaylandPipeWireBackend>(config);
}

std::unique_ptr<ICaptureBackend> create_linux_x11_capture_backend(const CaptureConfig& config) {
    return std::make_unique<X11XShmBackend>(config);
}

std::unique_ptr<ICaptureBackend> create_linux_capture_backend(const CaptureConfig& config) {
    if (is_wayland_session()) {
        return create_linux_wayland_capture_backend(config);
    }
    return create_linux_x11_capture_backend(config);
}

}  // namespace fishao::hud
