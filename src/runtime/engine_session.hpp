// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "../process.hpp"
#include <ctime>
#include <set>
#include <thread>

namespace kit {
// Hosts the bundled Windhawk engine, which loads modules into the processes they target.
// The engine reads its portable INI files from data/engine and watches them for changes.
class EngineSession {
    using IniSection = std::pair<std::wstring, std::vector<std::pair<std::wstring, std::wstring>>>;
    fs::path binaries, data;
    HANDLE (*begin)() = nullptr;
    BOOL (*poll)(HANDLE) = nullptr;
    BOOL (*end)(HANDLE) = nullptr;
    Handle stopping;
    std::thread watcher;
    std::set<std::wstring> scope;
    bool critical_scope = false;
    static constexpr PCWSTR architectures[]{L"32", L"64", L"arm64"};

    // Reach processes of other accounts, such as dwm.exe, like Windhawk does. Only an app that runs as administrator can.
    static void enable_debug_privilege() {
        HANDLE token;
        if (!OpenProcessToken(GetCurrentProcess(), TOKEN_ADJUST_PRIVILEGES, &token)) return;
        Handle guard(token);
        TOKEN_PRIVILEGES privileges{1, {{{}, SE_PRIVILEGE_ENABLED}}};
        if (LookupPrivilegeValueW(nullptr, L"SeDebugPrivilege", &privileges.Privileges[0].Luid)) {
            AdjustTokenPrivileges(token, FALSE, &privileges, 0, nullptr, nullptr);
        }
    }

    static std::wstring ini_value(std::wstring value) {
        if (value.find_first_of(std::wstring_view(L"\r\n\0", 3)) != value.npos) {
            throw std::runtime_error("Settings for this module can't contain line breaks");
        }
        // Windows trims outer spaces and strips matching outer quotes when it reads a value.
        const bool trimmed = !value.empty() && (value.front() <= L' ' || value.back() <= L' ');
        const bool quoted = value.size() >= 2 && value.front() == value.back() && (value.front() == L'"' || value.front() == L'\'');
        return trimmed || quoted ? L'"' + value + L'"' : value;
    }

    static void write_ini(const fs::path& path, const std::vector<IniSection>& sections) {
        std::wstring text = L"\xFEFF";
        for (const auto& [name, values] : sections) {
            text += L'[' + name + L"]\r\n";
            for (const auto& [key, value] : values) text += key + L'=' + ini_value(value) + L"\r\n";
        }
        auto temporary = path;
        temporary += L".tmp";
        write_file(temporary, {reinterpret_cast<const char*>(text.data()), text.size() * sizeof(wchar_t)});
        for (int attempt = 0; !MoveFileExW(temporary.c_str(), path.c_str(), MOVEFILE_REPLACE_EXISTING); ++attempt) {
            DWORD error = GetLastError();
            if (attempt == 40 || (error != ERROR_SHARING_VIOLATION && error != ERROR_ACCESS_DENIED)) win_error("Write engine settings", error);
            Sleep(10); // A target process is reading the file.
        }
    }

    static std::vector<std::wstring> strings(const Json& list) {
        std::vector<std::wstring> result;
        if (list.is_array()) for (const auto& item : list) if (item.is_string()) result.push_back(wide(item.get<std::string>()));
        return result;
    }
    static std::wstring joined(const std::vector<std::wstring>& items) {
        std::wstring result;
        for (const auto& item : items) result += (result.empty() ? L"" : L"|") + item;
        return result;
    }

public:
    struct Target {
        Json metadata;
        std::wstring library;
        int change_time = 0;
        std::set<std::wstring> processes;
        bool critical_patterns = false;
    };

    EngineSession(const fs::path& app, const fs::path& state) : binaries(app / L"engine/1/64"), data(state / L"engine") {
        fs::create_directories(data / L"Mods/64");
        enable_debug_privilege();
        // Load by full path so another copy's engine is never picked up.
        auto engine = LoadLibraryExW((binaries / L"windhawk.dll").c_str(), nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
        if (!engine) win_error("Load the Windhawk engine");
        begin = reinterpret_cast<decltype(begin)>(GetProcAddress(engine, "GlobalHookSessionStart"));
        poll = reinterpret_cast<decltype(poll)>(GetProcAddress(engine, "GlobalHookSessionHandleNewProcesses"));
        end = reinterpret_cast<decltype(end)>(GetProcAddress(engine, "GlobalHookSessionEnd"));
        if (!begin || !poll || !end) throw std::runtime_error("The bundled Windhawk engine is incomplete");
        stopping.reset(CreateEventW(nullptr, TRUE, FALSE, nullptr));
    }
    ~EngineSession() { stop(); }

    // Loaded libraries can't be replaced, so each build of a module gets its own file name.
    // The builds for different processor architectures share the name.
    Target install(const fs::path& modules, const std::string& id, const Json& libraries, Json metadata) const {
        auto name = id;
        for (const auto& hash : libraries) name += '_' + hash.get<std::string>().substr(0, 12);
        Target target{std::move(metadata), wide(name) + L".dll"};
        for (const auto& item : libraries.items()) {
            const auto folder = wide(item.key());
            auto destination = data / L"Mods" / folder / target.library;
            if (fs::exists(destination)) continue;
            fs::create_directories(destination.parent_path());
            auto temporary = destination;
            temporary += L".tmp";
            fs::copy_file((folder == L"64" ? modules : modules / folder) / (wide(id) + L".dll"), temporary, fs::copy_options::overwrite_existing);
            fs::rename(temporary, destination);
        }
        return target;
    }
    // Remove modules and builds that this version of the app no longer contains.
    void clean(const std::set<std::wstring>& current) const {
        std::error_code ignored;
        auto clean_folder = [&](const fs::path& folder) {
            for (const auto& file : fs::directory_iterator(folder, ignored)) {
                if (file.is_regular_file(ignored) && !current.contains(file.path().filename().wstring())) fs::remove(file.path(), ignored);
            }
        };
        clean_folder(data / L"Mods");
        for (auto architecture : architectures) clean_folder(data / L"Mods" / architecture);
    }

    // Save a module's settings in the engine's format. Loaded copies pick the change up on their own.
    void configure(const std::string& id, Target& target, const Json& preferences, const Json& values, bool enabled) const {
        auto custom = strings(preferences.value("include", Json::array()));
        const bool custom_only = preferences.value("customOnly", false);
        auto include = strings(target.metadata.value("include", Json::array()));
        target.processes = {custom.begin(), custom.end()};
        if (!custom_only) target.processes.insert(include.begin(), include.end());
        target.critical_patterns = preferences.value("criticalPatterns", false);
        target.change_time = (std::max)(static_cast<int>(std::time(nullptr) & 0x7fffffff), target.change_time + 1);
        const auto logging = preferences.value("logging", "off");
        IniSection settings{L"Settings", {}};
        for (const auto& [key, value] : values.items()) {
            settings.second.emplace_back(wide(key), wide(value.is_string() ? value.get<std::string>() : value.dump()));
        }
        write_ini(data / L"Mods" / (wide(id) + L".ini"), {{L"Mod", {
            {L"LibraryFileName", target.library}, {L"Disabled", enabled ? L"0" : L"1"},
            {L"LoggingEnabled", logging == "mod" ? L"1" : L"0"}, {L"DebugLoggingEnabled", logging == "detailed" ? L"1" : L"0"},
            {L"Include", joined(include)}, {L"Exclude", joined(strings(target.metadata.value("exclude", Json::array())))},
            {L"IncludeCustom", joined(custom)}, {L"ExcludeCustom", joined(strings(preferences.value("exclude", Json::array())))},
            {L"IncludeExcludeCustomOnly", custom_only ? L"1" : L"0"},
            {L"PatternsMatchCriticalSystemProcesses", target.critical_patterns ? L"1" : L"0"},
            {L"Architecture", joined(strings(target.metadata.value("architecture", Json::array())))},
            {L"Version", wide(target.metadata.value("version", "1.0"))}, {L"SettingsChangeTime", std::to_wstring(target.change_time)}}},
            std::move(settings)});
    }

    // Limit the engine to the programs that modules name. A pattern needs every process to be considered, but listing it
    // here would override the engine's own protection of critical system processes and games, so exclude nothing instead.
    // Windhawk's setting for the whole app has to agree before a module's patterns can match a critical system process.
    static std::vector<std::pair<std::wstring, std::wstring>> scope_settings(const std::set<std::wstring>& wanted, bool critical) {
        std::vector<std::wstring> named;
        for (const auto& item : wanted) if (item.find_first_of(L"*?") == item.npos) named.push_back(item);
        return {{L"Include", joined(named)}, {L"Exclude", named.size() == wanted.size() ? L"*" : L""},
            {L"InjectIntoCriticalProcesses", critical ? L"1" : L"0"}};
    }

    // Enter only the processes that enabled modules ask for, and none when nothing needs the engine.
    void follow(const std::set<std::wstring>& wanted, bool critical) {
        if (watcher.joinable() && !wanted.empty() && std::ranges::includes(scope, wanted) && critical == critical_scope) return;
        stop();
        if (wanted.empty()) return;
        write_ini(data / L"settings.ini", {{L"Settings", scope_settings(wanted, critical)}});
        ResetEvent(stopping.get());
        auto session = begin();
        if (!session) throw std::runtime_error("The Windhawk engine could not start");
        scope = wanted;
        critical_scope = critical;
        watcher = std::thread([this, session] {
            do poll(session); while (WaitForSingleObject(stopping.get(), 100) == WAIT_TIMEOUT);
            end(session);
        });
    }
    void stop() {
        if (!watcher.joinable()) return;
        SetEvent(stopping.get());
        watcher.join();
        scope.clear();
    }
};
}  // namespace kit
