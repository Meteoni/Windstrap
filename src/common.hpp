// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <filesystem>
#include <fstream>
#include <stdexcept>
#include <string>
#include <system_error>
#include <json.hpp>

namespace kit {
namespace fs = std::filesystem;
using Json = nlohmann::ordered_json;

inline std::string utf8(std::wstring_view value) {
    if (value.empty()) return {};
    int length = WideCharToMultiByte(CP_UTF8, WC_ERR_INVALID_CHARS, value.data(),
        static_cast<int>(value.size()), nullptr, 0, nullptr, nullptr);
    if (!length) throw std::runtime_error("Invalid UTF-16 text");
    std::string result(length, '\0');
    WideCharToMultiByte(CP_UTF8, 0, value.data(), static_cast<int>(value.size()),
        result.data(), length, nullptr, nullptr);
    return result;
}

inline std::wstring wide(std::string_view value) {
    if (value.empty()) return {};
    int length = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, value.data(),
        static_cast<int>(value.size()), nullptr, 0);
    if (!length) throw std::runtime_error("Invalid UTF-8 text");
    std::wstring result(length, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, value.data(), static_cast<int>(value.size()), result.data(), length);
    return result;
}

[[noreturn]] inline void win_error(const char* operation, DWORD error = GetLastError()) {
    throw std::system_error(static_cast<int>(error), std::system_category(), operation);
}

inline std::string read_file(const fs::path& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) throw std::runtime_error("Cannot read " + utf8(path.wstring()));
    return {std::istreambuf_iterator<char>(input), {}};
}

inline void write_file(const fs::path& path, std::string_view contents) {
    std::ofstream output(path, std::ios::binary | std::ios::trunc);
    if (!output) throw std::runtime_error("Cannot write " + utf8(path.wstring()));
    output.exceptions(std::ios::badbit | std::ios::failbit);
    output.write(contents.data(), static_cast<std::streamsize>(contents.size()));
    output.close();
}

// Waits until the file is on the disk, so that a power cut can't lose it. That can take a second while the disk is busy.
inline void save_json(const fs::path& path, const Json& value, bool wait_for_disk = true) {
    auto temporary = path;
    temporary += L".tmp";
    write_file(temporary, value.dump(2));
    for (int attempt = 0;; ++attempt) {
        if (MoveFileExW(temporary.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING | (wait_for_disk ? MOVEFILE_WRITE_THROUGH : 0))) return;
        DWORD error = GetLastError();
        if (attempt == 4 || (error != ERROR_SHARING_VIOLATION && error != ERROR_ACCESS_DENIED)) {
            DeleteFileW(temporary.c_str());
            win_error(("Cannot write " + utf8(path.wstring())).c_str(), error);
        }
        Sleep(10);
    }
}

inline Json load_json(const fs::path& path, Json fallback = Json::object()) {
    return fs::exists(path) ? Json::parse(read_file(path)) : std::move(fallback);
}

inline fs::path executable_path() {
    std::wstring path(32768, L'\0');
    DWORD length = GetModuleFileNameW(nullptr, path.data(), static_cast<DWORD>(path.size()));
    if (!length || length == path.size()) win_error("Get executable path");
    path.resize(length);
    return path;
}
inline fs::path executable_directory() { return executable_path().parent_path(); }
}  // namespace kit
