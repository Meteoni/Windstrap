// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "common.hpp"
#include <cstdint>

namespace kit {
inline constexpr PCWSTR host_window_class = L"Windstrap.TrayHost";
inline constexpr PCWSTR settings_window_property = L"Windstrap.Settings";
inline constexpr UINT open_settings_message = WM_APP + 9;
enum class HostAction : ULONG_PTR { enable = 1, disable, apply, quit, settings_closed, logging, restart };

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
