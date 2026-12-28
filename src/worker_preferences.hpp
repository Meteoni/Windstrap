// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "process.hpp"
#include <array>
#include <optional>

namespace kit {
// A worker exits with this code when its mod asks to start again with the new settings.
inline constexpr DWORD worker_restart_code = 0x57524C44;

enum class WorkerLogging { off, errors, mod };
inline constexpr std::array<std::string_view, 3> worker_logging_keys{"off", "errors", "mod"};

inline std::optional<WorkerLogging> parse_worker_logging(std::string_view key) {
    for (size_t i = 0; i < worker_logging_keys.size(); ++i) {
        if (worker_logging_keys[i] == key) return static_cast<WorkerLogging>(i);
    }
    return std::nullopt;
}

inline Json read_worker_preferences(const fs::path& directory) {
    try {
        auto preferences = load_json(directory / L"preferences.json");
        if (preferences.is_object()) return preferences;
    } catch (const std::exception&) {}
    return Json::object();
}

inline WorkerLogging read_worker_logging(const fs::path& directory) {
    auto preferences = read_worker_preferences(directory);
    auto setting = preferences.find("logging");
    if (setting == preferences.end() || !setting->is_string()) return WorkerLogging::off;
    return parse_worker_logging(setting->get_ref<const std::string&>()).value_or(WorkerLogging::off);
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
