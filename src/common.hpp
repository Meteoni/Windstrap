// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#define WIN32_LEAN_AND_MEAN
#define NOMINMAX
#include <windows.h>
#include <condition_variable>
#include <cstddef>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <mutex>
#include <set>
#include <stdexcept>
#include <string>
#include <system_error>
#include <thread>
#include <vector>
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

// Makes Windows write saved files to the disk on a thread of its own, because that can take a second while the disk is busy.
// It finishes what is left before the program ends.
struct DiskWriter {
    void add(const fs::path& path) {
        { std::lock_guard lock(mutex); waiting.insert(path); }
        changed.notify_one();
    }
    ~DiskWriter() {
        { std::lock_guard lock(mutex); ending = true; }
        changed.notify_one();
        thread.join();
    }

private:
    std::mutex mutex;
    std::condition_variable changed;
    std::set<fs::path> waiting;
    bool ending = false;
    std::thread thread{[this] {
        for (std::unique_lock lock(mutex);;) {
            changed.wait(lock, [this] { return ending || !waiting.empty(); });
            if (waiting.empty()) return;
            const auto path = waiting.extract(waiting.begin()).value();
            lock.unlock();
            // Others can read, replace, and delete the file meanwhile.
            HANDLE file = CreateFileW(path.c_str(), GENERIC_WRITE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING, 0, nullptr);
            if (file != INVALID_HANDLE_VALUE) {
                FlushFileBuffers(file);
                CloseHandle(file);
            }
            lock.lock();
        }
    }};
};

// Replaces a file that is open, which MoveFileEx can't, if whoever has it open allows that. DiskWriter does.
inline bool replace_open_file(const fs::path& from, const fs::path& to) {
    static_assert(FileRenameInfoEx == 22, "The headers number it by the Windows version that they are for");
    HANDLE file = CreateFileW(from.c_str(), DELETE | SYNCHRONIZE, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING, 0, nullptr);
    if (file == INVALID_HANDLE_VALUE) return false;
    const auto& name = to.native();
    const auto bytes = name.size() * sizeof(wchar_t);
    std::vector<std::max_align_t> buffer((sizeof(FILE_RENAME_INFO) + bytes) / sizeof(std::max_align_t) + 1);
    auto info = reinterpret_cast<FILE_RENAME_INFO*>(buffer.data());
    info->Flags = FILE_RENAME_FLAG_REPLACE_IF_EXISTS | FILE_RENAME_FLAG_POSIX_SEMANTICS;
    info->FileNameLength = static_cast<DWORD>(bytes);
    std::memcpy(info->FileName, name.c_str(), bytes);
    const bool replaced = SetFileInformationByHandle(file, FileRenameInfoEx, info, static_cast<DWORD>(sizeof(FILE_RENAME_INFO) + bytes));
    CloseHandle(file);
    return replaced;
}

// When a saved file has to be on the disk, so that a power cut can't lose it.
enum class OnDisk {
    now,   // Before save_json returns
    soon,  // Right after it, for threads that a window or a tray icon waits for
    any,   // Whenever Windows writes it
};

inline void save_json(const fs::path& path, const Json& value, OnDisk on_disk = OnDisk::now) {
    auto temporary = path;
    temporary += L".tmp";
    write_file(temporary, value.dump(2));
    for (int attempt = 0;; ++attempt) {
        if (MoveFileExW(temporary.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING | (on_disk == OnDisk::now ? MOVEFILE_WRITE_THROUGH : 0))) break;
        DWORD error = GetLastError();
        if (on_disk == OnDisk::soon && error == ERROR_ACCESS_DENIED && replace_open_file(temporary, path)) break;
        if (attempt == 4 || (error != ERROR_SHARING_VIOLATION && error != ERROR_ACCESS_DENIED)) {
            DeleteFileW(temporary.c_str());
            win_error(("Cannot write " + utf8(path.wstring())).c_str(), error);
        }
        Sleep(10);
    }
    if (on_disk == OnDisk::soon) {
        static DiskWriter writer;
        writer.add(path);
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
