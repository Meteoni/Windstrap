// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "process.hpp"
#include <map>
#include <set>

namespace kit {
// What the engine reports about a module across the processes it targets.
struct EngineStatus {
    std::set<std::wstring> images; // Programs that have the module loaded.
    int processes = 0;
    std::set<std::wstring> without; // Programs that it was meant for but didn't load into.
    bool loading = false;
    std::wstring task; // For example the progress of a symbol download.
    bool loads_symbols() const { return task.find(L"symbols") != task.npos; }
    // What to say when it tried to load but is nowhere.
    std::wstring failure() const {
        if (processes || without.empty()) return {};
        return L"Couldn't load into " + (without.size() == 1 ? *without.begin() : std::to_wstring(without.size()) + L" programs");
    }
};

struct CloseKeyDeleter { using pointer = HKEY; void operator()(HKEY key) const { RegCloseKey(key); } };
using RegistryKey = std::unique_ptr<HKEY, CloseKeyDeleter>;

// Open a part of the engine's session, "mod-status" or "mod-task". It's in a file when the host doesn't run as administrator.
inline std::vector<RegistryKey> open_session(const fs::path& data, DWORD host, PCWSTR category, REGSAM access) {
    std::vector<RegistryKey> result;
    const auto prefix = std::to_wstring(host) + L"_";
    auto find = [&](HKEY sessions) {
        wchar_t session[128];
        for (DWORD index = 0, length = ARRAYSIZE(session); !RegEnumKeyExW(sessions, index, session, &length, nullptr, nullptr, nullptr, nullptr); ++index, length = ARRAYSIZE(session)) {
            HKEY key;
            if (!std::wstring_view(session).starts_with(prefix)) continue;
            if (!RegOpenKeyExW(sessions, (std::wstring(session) + L'\\' + category).c_str(), 0, access, &key)) result.emplace_back(key);
        }
        RegCloseKey(sessions);
    };
    HKEY sessions;
    if (!RegOpenKeyExW(HKEY_LOCAL_MACHINE, L"SOFTWARE\\WindhawkSessions", 0, KEY_READ | KEY_WOW64_64KEY, &sessions)) find(sessions);
    std::error_code ignored;
    for (const auto& file : fs::directory_iterator(data / L"engine/Sessions", ignored)) {
        if (!file.path().filename().wstring().starts_with(prefix) || file.path().extension() != L".hiv") continue;
        if (!RegLoadAppKeyW(file.path().c_str(), &sessions, KEY_READ | KEY_WRITE, 0, 0)) find(sessions);
    }
    return result;
}

// The engine keeps one "<pid>_<mod>" value per process, holding "<time>|<process creation time>|<image>|<text>".
inline std::map<std::wstring, EngineStatus> read_engine_status(const fs::path& data, DWORD host) {
    std::map<std::wstring, EngineStatus> result;
    for (bool task : {false, true}) for (const auto& key : open_session(data, host, task ? L"mod-task" : L"mod-status", KEY_READ)) {
        for (DWORD item = 0;; ++item) {
            wchar_t name[512], value[2048];
            DWORD name_length = ARRAYSIZE(name), size = sizeof(value) - sizeof(wchar_t), type;
            auto error = RegEnumValueW(key.get(), item, name, &name_length, nullptr, &type, reinterpret_cast<BYTE*>(value), &size);
            if (error == ERROR_MORE_DATA) continue;
            if (error) break;
            value[size / sizeof(wchar_t)] = 0;
            wchar_t* module;
            const DWORD pid = wcstoul(name, &module, 10);
            std::wstring text = value;
            const auto created = text.find(L'|'), image = text.find(L'|', created + 1), status = text.find(L'|', image + 1);
            if (type != REG_SZ || *module != L'_' || created == text.npos || image == text.npos || status == text.npos) continue;
            // A process that ended abruptly leaves its values behind.
            auto process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
            if (!process && GetLastError() == ERROR_INVALID_PARAMETER) continue;
            if (process) {
                ULARGE_INTEGER creation{};
                FILETIME created_at{}, ended{}, kernel, user;
                GetProcessTimes(process, &created_at, &ended, &kernel, &user);
                DWORD code = STILL_ACTIVE;
                GetExitCodeProcess(process, &code);
                CloseHandle(process);
                creation.LowPart = created_at.dwLowDateTime;
                creation.HighPart = created_at.dwHighDateTime;
                if (code != STILL_ACTIVE || std::to_wstring(creation.QuadPart) != text.substr(created + 1, image - created - 1)) continue;
            }
            auto& entry = result[module + 1];
            const auto program = fs::path(text.substr(image + 1, status - image - 1)).filename().wstring();
            text.erase(0, status + 1);
            if (task) {
                // One process downloads the symbols while the others wait for them.
                auto detail = [](const std::wstring& task) { return task.find(L'%') != task.npos ? 3 : task.starts_with(L"Loading symbols") ? 2 : !task.empty(); };
                if (detail(text) > detail(entry.task)) entry.task = std::move(text);
            } else if (text == L"Loaded") {
                ++entry.processes;
                entry.images.insert(program);
            } else if (text == L"Unloaded") entry.without.insert(program);
            else entry.loading = true;
        }
    }
    return result;
}
}  // namespace kit