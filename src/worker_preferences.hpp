// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "process.hpp"


namespace kit {
// A tool mod's process exits with this code when the engine didn't load the mod into it.
inline constexpr DWORD mod_not_loaded_code = 0x57524C44;
inline constexpr PCWSTR engine_folder = L"engine/1";

inline Json read_worker_preferences(const fs::path& directory) {
    try {
        auto preferences = load_json(directory / L"preferences.json");
        if (preferences.is_object()) return preferences;
    } catch (const std::exception&) {}
    return Json::object();
}

// "off", "mod", or "detailed", as in Windhawk. Earlier versions could also save "errors".
inline std::string logging_mode(const Json& preferences) {
    auto mode = preferences.value("logging", "off");
    return mode == "mod" || mode == "detailed" ? mode : "off";
}

// Open on the first message so quiet workers never create a log.
inline Handle open_worker_log(const fs::path& directory) {
    auto file = CreateFileW((directory / L"worker.log").c_str(), FILE_APPEND_DATA,
        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    return Handle(file == INVALID_HANDLE_VALUE ? nullptr : file);
}

inline void append_worker_log(HANDLE file, std::string_view message) {
    if (!file) return;
    const auto line = std::string(message) + "\r\n";
    DWORD written;
    WriteFile(file, line.data(), static_cast<DWORD>(line.size()), &written, nullptr);
}
}  // namespace kit
