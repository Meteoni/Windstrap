// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "common.hpp"
#include <cstdint>

namespace kit {
inline constexpr PCWSTR host_window_class = L"Windstrap.TrayHost";
inline constexpr PCWSTR settings_window_property = L"Windstrap.Settings";
inline constexpr UINT open_settings_message = WM_APP + 9;
// Sent to Settings before the app quits. Returns whether Settings quits the app itself, once nothing is unsaved or the user agrees.
inline constexpr UINT confirm_quit_message = WM_APP + 16;
// Posted by mods and by the settings window's launcher. wParam is the module_key to show, or 0 for Home.
inline constexpr PCWSTR open_settings_name = L"Windstrap.OpenSettings";
// Posted from the process of a module with its own tray menu. lParam says whether its icon is in the tray.
inline constexpr PCWSTR module_icon_name = L"Windstrap.ModuleIcon";
// About an item that the app added to the menu of the module in wParam. LOWORD(lParam) is its index.
inline constexpr UINT menu_state_message = WM_APP + 14;  // Sent. Returns the flags below.
inline constexpr UINT menu_choice_message = WM_APP + 15; // Posted, with the flags it was shown with in HIWORD(lParam).
inline constexpr WORD menu_usable = 1, menu_on = 2;
enum class HostAction : ULONG_PTR { enable = 1, disable, apply, quit, settings_closed, logging, restart, processes, resume_engine };

inline uint32_t module_key(std::wstring_view id) {
    uint32_t hash = 2166136261u;
    for (wchar_t character : id) hash = (hash ^ character) * 16777619u;
    return hash;
}

// Copies of the same bundle can run independently when their folders differ.
inline std::wstring portable_host_key(const fs::path& folder) {
    auto path = fs::weakly_canonical(folder).wstring();
    CharLowerBuffW(path.data(), static_cast<DWORD>(path.size()));
    uint64_t hash = 14695981039346656037ull;
    for (wchar_t character : path) hash = (hash ^ character) * 1099511628211ull;
    return L"Windstrap.TrayHost." + std::to_wstring(hash);
}

inline LRESULT ask_host(HWND host, HostAction action, std::string_view payload = {}) {
    COPYDATASTRUCT request{static_cast<ULONG_PTR>(action), static_cast<DWORD>(payload.size()), const_cast<char*>(payload.data())};
    DWORD_PTR result = 0;
    if (host) SendMessageTimeoutW(host, WM_COPYDATA, 0, reinterpret_cast<LPARAM>(&request), SMTO_ABORTIFHUNG | SMTO_BLOCK, 1800, &result);
    return static_cast<LRESULT>(result);
}
} // namespace kit
