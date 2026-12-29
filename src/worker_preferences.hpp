// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "process.hpp"


namespace kit {
// A tool mod's process exits with this code when the engine didn't load the mod into it.
inline constexpr DWORD mod_not_loaded_code = 0x57524C44;
inline constexpr PCWSTR engine_folder = L"engine/1";

inline fs::path preferences_file(const fs::path& directory) { return directory / L"preferences.json"; }

// Whether every option has the type that the app saves it with.
inline bool valid_preferences(const Json& preferences) {
    static const Json saved{{"enabled", true}, {"logging", ""}, {"include", Json::array()}, {"exclude", Json::array()}, {"customOnly", false}, {"criticalPatterns", false}};
    if (!preferences.is_object()) return false;
    for (const auto& [key, value] : preferences.items()) if (saved.contains(key) && saved.at(key).type() != value.type()) return false;
    return true;
}

// What to show. The host, which saves them, must know when they can't be read.
inline Json read_worker_preferences(const fs::path& directory) {
    try {
        auto preferences = load_json(preferences_file(directory));
        if (valid_preferences(preferences)) return preferences;
    } catch (const std::exception&) {}
    return Json::object();
}

// "off", "mod", or "detailed", as in Windhawk. Earlier versions could also save "errors".
inline std::string logging_mode(const Json& preferences) {
    auto mode = preferences.value("logging", "off");
    return mode == "mod" || mode == "detailed" ? mode : "off";
}

// All modules share one log. Several processes write to it, so each message opens it anew.
inline fs::path log_file(const fs::path& data) { return data / L"log.txt"; }

inline void write_log(const fs::path& data, std::string_view message) {
    constexpr LONGLONG full = 2 * 1024 * 1024;
    constexpr DWORD shared = FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE;
    const auto opened = CreateFileW(log_file(data).c_str(), FILE_APPEND_DATA | FILE_READ_ATTRIBUTES, shared, nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (opened == INVALID_HANDLE_VALUE) return;
    const Handle file(opened);
    SYSTEMTIME now;
    GetLocalTime(&now);
    char time[40];
    snprintf(time, sizeof(time), "%04d-%02d-%02d %02d:%02d:%02d.%03d ", now.wYear, now.wMonth, now.wDay, now.wHour, now.wMinute, now.wSecond, now.wMilliseconds);
    while (message.ends_with('\n') || message.ends_with('\r')) message.remove_suffix(1);
    const auto line = time + std::string(message) + "\r\n";
    DWORD written;
    WriteFile(file.get(), line.data(), static_cast<DWORD>(line.size()), &written, nullptr);

    // Start over when the log is full, and keep only the part before. Renaming the open file is safe if two processes do it at once.
    // While another program keeps the log from being renamed, it goes on growing.
    LARGE_INTEGER size;
    if (!GetFileSizeEx(file.get(), &size) || size.QuadPart < full) return;
    const auto movable = ReOpenFile(file.get(), DELETE, shared, 0);
    if (movable == INVALID_HANDLE_VALUE) return;
    const Handle moved(movable);
    const auto previous = (data / L"log-previous.txt").wstring();
    std::vector<BYTE> request(sizeof(FILE_RENAME_INFO) + previous.size() * sizeof(wchar_t));
    auto rename = reinterpret_cast<FILE_RENAME_INFO*>(request.data());
    rename->ReplaceIfExists = TRUE;
    rename->FileNameLength = static_cast<DWORD>(previous.size() * sizeof(wchar_t));
    memcpy(rename->FileName, previous.data(), rename->FileNameLength);
    SetFileInformationByHandle(moved.get(), FileRenameInfo, rename, static_cast<DWORD>(request.size()));
}
}  // namespace kit
