// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "../common.hpp"
#include <algorithm>
#include <cstdlib>

namespace kit::ui {
struct WindowState {
    Json values = Json::object();

    explicit WindowState(fs::path file = {}) : path(std::move(file)) {
        if (path.empty()) return;
        try {
            auto stored = load_json(path);
            if (stored.is_object()) saved = values = std::move(stored);
        } catch (const std::exception&) {} // A damaged layout must not prevent the window from opening.
        maximized = flag("maximized", false);
    }

    bool flag(const char* key, bool fallback) const {
        auto setting = values.find(key);
        return setting != values.end() && setting->is_boolean() ? setting->get<bool>() : fallback;
    }

    void save() {
        if (path.empty() || values == saved) return;
        try {
            fs::create_directories(path.parent_path());
            save_json(path, values);
            saved = values;
        } catch (const std::exception&) {}
    }

    // Restore the normal dimensions in DIPs on the window's current monitor.
    int restore(HWND window, int width, int height, int min_width, int min_height) const {
        RECT rect;
        auto dpi = GetDpiForWindow(window);
        if (!dpi || !GetWindowRect(window, &rect)) return 0;
        MONITORINFO monitor{sizeof(monitor)};
        const bool have_work_area = GetMonitorInfoW(MonitorFromWindow(window, MONITOR_DEFAULTTONEAREST), &monitor);
        auto dimension = [&](const char* key, int fallback, int minimum, int available) {
            auto setting = values.find(key);
            auto requested = setting != values.end() && setting->is_number_integer() ? setting->get<double>() : fallback;
            auto limit = available * 96.0 / dpi;
            auto size = std::clamp(requested, (std::min)(limit, double(minimum)), limit);
            return (std::min)(available, MulDiv(static_cast<int>(size), dpi, 96));
        };
        int cx = dimension("width", width, min_width, have_work_area ? monitor.rcWork.right - monitor.rcWork.left : 32767);
        int cy = dimension("height", height, min_height, have_work_area ? monitor.rcWork.bottom - monitor.rcWork.top : 32767);
        if (have_work_area) {
            rect.left = std::clamp(rect.left, monitor.rcWork.left, monitor.rcWork.right - cx);
            rect.top = std::clamp(rect.top, monitor.rcWork.top, monitor.rcWork.bottom - cy);
        }
        SetWindowPos(window, nullptr, rect.left, rect.top, cx, cy, SWP_NOZORDER | SWP_NOACTIVATE);
        return cy;
    }

    void on_message(HWND window, UINT message, WPARAM size_kind, int auto_height = -1) {
        if (message == WM_SIZE) {
            if (size_kind == SIZE_MAXIMIZED || size_kind == SIZE_RESTORED) maximized = size_kind == SIZE_MAXIMIZED;
            return;
        }
        if (message != WM_EXITSIZEMOVE && message != WM_CLOSE && message != WM_DESTROY) return;
        WINDOWPLACEMENT placement{sizeof(placement)};
        auto dpi = GetDpiForWindow(window);
        if (dpi && GetWindowPlacement(window, &placement)) {
            const auto& normal = placement.rcNormalPosition;
            const int width = normal.right - normal.left, height = normal.bottom - normal.top;
            if (width > 0 && height > 0) {
                values["width"] = MulDiv(width, 96, dpi);
                values["height"] = MulDiv(height, 96, dpi);
                values["maximized"] = maximized;
                if (auto_height >= 0) values["autoHeight"] = std::abs(height - auto_height) <= 2;
            }
        }
        save();
    }

private:
    fs::path path;
    Json saved = Json::object();
    bool maximized = false;
};
}  // namespace kit::ui
