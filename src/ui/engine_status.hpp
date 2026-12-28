// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "../common.hpp"
#include <shlobj.h>
#include <tlhelp32.h>
#include <map>
#include <set>

namespace kit::ui {
// What the engine reports about a module across the processes it targets.
struct EngineStatus {
    std::set<std::wstring> images; // Programs that have the module loaded.
    int processes = 0;
    std::wstring task; // For example the progress of a symbol download.
};

// The engine keeps one "<pid>_<mod>" value per process, holding "<time>|<process creation time>|<image>|<text>".
inline std::map<std::wstring, EngineStatus> read_engine_status(const fs::path& data, DWORD host) {
    std::map<std::wstring, EngineStatus> result;
    const auto session_prefix = std::to_wstring(host) + L"_";
    auto read_store = [&](HKEY sessions) {
        for (DWORD index = 0;; ++index) {
            wchar_t session[128];
            DWORD length = ARRAYSIZE(session);
            if (RegEnumKeyExW(sessions, index, session, &length, nullptr, nullptr, nullptr, nullptr)) return;
            if (!std::wstring_view(session).starts_with(session_prefix)) continue;
            for (bool task : {false, true}) {
                HKEY key;
                if (RegOpenKeyExW(sessions, (std::wstring(session) + (task ? L"\\mod-task" : L"\\mod-status")).c_str(), 0, KEY_READ, &key)) continue;
                for (DWORD item = 0;; ++item) {
                    wchar_t name[512], value[2048];
                    DWORD name_length = ARRAYSIZE(name), size = sizeof(value) - sizeof(wchar_t), type;
                    auto error = RegEnumValueW(key, item, name, &name_length, nullptr, &type, reinterpret_cast<BYTE*>(value), &size);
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
                    if (task) entry.task = text.substr(status + 1);
                    else if (text.substr(status + 1) == L"Loaded") {
                        ++entry.processes;
                        entry.images.insert(fs::path(text.substr(image + 1, status - image - 1)).filename().wstring());
                    }
                }
                RegCloseKey(key);
            }
        }
    };
    HKEY sessions;
    if (!RegOpenKeyExW(HKEY_LOCAL_MACHINE, L"SOFTWARE\\WindhawkSessions", 0, KEY_READ | KEY_WOW64_64KEY, &sessions)) {
        read_store(sessions);
        RegCloseKey(sessions);
    }
    std::error_code ignored;
    for (const auto& file : fs::directory_iterator(data / L"engine/Sessions", ignored)) {
        if (!file.path().filename().wstring().starts_with(session_prefix) || file.path().extension() != L".hiv") continue;
        if (RegLoadAppKeyW(file.path().c_str(), &sessions, KEY_READ | KEY_WRITE, 0, 0)) continue;
        read_store(sessions);
        RegCloseKey(sessions);
    }
    return result;
}

// Why a mod can't load into the programs it names although they are running, or nothing.
inline std::wstring unreachable_target(const std::vector<std::string>& include, bool with_arm64) {
    std::set<std::wstring> names;
    for (const auto& target : include) if (target.find_first_of("*?") == target.npos) {
        auto name = fs::path(wide(target)).filename().wstring();
        CharLowerBuffW(name.data(), static_cast<DWORD>(name.size()));
        names.insert(std::move(name));
    }
    if (names.empty()) return {};
    std::wstring reason;
    auto snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snapshot == INVALID_HANDLE_VALUE) return {};
    Handle guard(snapshot);
    PROCESSENTRY32W entry{sizeof(entry)};
    for (BOOL more = Process32FirstW(snapshot, &entry); more; more = Process32NextW(snapshot, &entry)) {
        std::wstring name = entry.szExeFile;
        CharLowerBuffW(name.data(), static_cast<DWORD>(name.size()));
        if (!names.contains(name)) continue;
        Handle process(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_CREATE_THREAD | PROCESS_VM_OPERATION | PROCESS_VM_WRITE, FALSE, entry.th32ProcessID));
        if (!process) {
            if (GetLastError() == ERROR_ACCESS_DENIED && !IsUserAnAdmin()) reason = L"Loading into " + std::wstring(entry.szExeFile) + L" requires administrator privileges";
            continue;
        }
        PROCESS_MACHINE_INFORMATION machine{};
        if (with_arm64 || !GetProcessInformation(process.get(), ProcessMachineTypeInfo, &machine, sizeof(machine)) || machine.ProcessMachine != IMAGE_FILE_MACHINE_ARM64) return {};
        reason = std::wstring(entry.szExeFile) + L" is an ARM64 program, which this app doesn't support";
    }
    return reason;
}
}  // namespace kit::ui