// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "../engine_status.hpp"
#include "../entries.hpp"
#include "../worker_preferences.hpp"
#include <atomic>
#include <ctime>
#include <functional>
#include <mutex>
#include <set>
#include <thread>

namespace kit {
struct UnusableSettings : std::runtime_error { using std::runtime_error::runtime_error; };

// Hosts the bundled Windhawk engine, which loads modules into their own processes and the programs they target.
// The engine reads its portable INI files from data/engine and watches them for changes.
class EngineSession {
    using IniSection = std::pair<std::wstring, std::vector<std::pair<std::wstring, std::wstring>>>;
    fs::path binaries, data, mod_host, host, ui;
    HANDLE (*begin)() = nullptr;
    BOOL (*poll)(HANDLE) = nullptr;
    BOOL (*end)(HANDLE) = nullptr;
    std::function<void()> on_task;
    Handle stopping, task_changed;
    std::thread watcher;
    std::mutex polling;
    HANDLE session = nullptr;
    std::atomic<bool> idle = false;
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
            throw UnusableSettings("Settings for this module can't contain line breaks");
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
        bool own_process = false;
        std::vector<std::wstring> programs; // The other programs it loads into.
        std::wstring library;
        std::set<std::wstring> files;
        Json values;
        int change_time = 0; // The engine tells the mod that its settings changed when this does.
        std::set<std::wstring> processes;
        bool critical_patterns = false;
    };

    // The callback runs on another thread whenever a mod reports what it is doing, such as loading symbols.
    EngineSession(const fs::path& app, const fs::path& state, const std::wstring& name, std::function<void()> on_task)
        : binaries(app / engine_folder / L"64"), data(state / L"engine"), mod_host(app / L"runtime" / L"ModHost.exe"),
          host(fs::canonical(executable_path())), ui(app / L"ui" / (name + L".exe")), on_task(std::move(on_task)) {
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
        task_changed.reset(CreateEventW(nullptr, FALSE, FALSE, nullptr));
    }
    ~EngineSession() { stop(); }

    // Loaded libraries can't be replaced, so each build of a module gets its own file name.
    // The builds for different processor architectures share the name.
    Target install(const fs::path& modules, const Json& definition) const {
        const auto id = definition.at("id").get<std::string>();
        const auto& libraries = definition.at("libraries");
        auto name = id;
        for (const auto& hash : libraries) name += '_' + hash.get<std::string>().substr(0, 12);
        Target target{definition.at("metadata"), definition.at("ownProcess").get<bool>(), strings(definition.at("targets")), wide(name) + L".dll"};
        target.files = {target.library, wide(id) + L".ini"};
        for (const auto& item : libraries.items()) {
            const auto folder = wide(item.key());
            const auto source = folder == L"64" ? modules : modules / folder;
            auto copy = [&](const std::wstring& from, const std::wstring& to) {
                auto destination = data / L"Mods" / folder / to;
                if (fs::exists(destination) && read_file(destination) == read_file(source / from)) return;
                fs::create_directories(destination.parent_path());
                auto temporary = destination;
                temporary += L".tmp";
                if (temporary.native().size() >= MAX_PATH) throw std::runtime_error("The path of the app's folder is too long. Quit the app and move it to a folder with a shorter path.");
                fs::copy_file(source / from, temporary, fs::copy_options::overwrite_existing);
                for (int attempt = 0; !MoveFileExW(temporary.c_str(), destination.c_str(), MOVEFILE_REPLACE_EXISTING); ++attempt) {
                    DWORD error = GetLastError();
                    if (attempt == 40 || (error != ERROR_SHARING_VIOLATION && error != ERROR_ACCESS_DENIED)) win_error("Install the module", error);
                    Sleep(50); // An antivirus may be reading the new file.
                }
            };
            copy(wide(id) + L".dll", target.library);
            // Mods find the DLLs they bring beside them, as in Windhawk.
            for (const auto& dependency : strings(definition.at("dependencies"))) {
                target.files.insert(dependency);
                if (fs::exists(source / dependency)) copy(dependency, dependency);
            }
        }
        return target;
    }
    // Hand what a tool mod stored under an earlier version of Windstrap to the engine, which keeps its own copy.
    void adopt_storage(const std::string& id, const fs::path& directory) const {
        const auto earlier = directory / L"storage.json", files = directory / L"files";
        const auto storage = data / L"ModsWritable" / (wide(id) + L".ini"), folder = data / L"ModsWritable/mod-storage" / wide(id);
        if (fs::exists(files) && !fs::exists(folder)) {
            fs::create_directories(folder.parent_path());
            fs::rename(files, folder);
        }
        if (!fs::exists(earlier)) return;
        if (!fs::exists(storage)) {
            IniSection values{L"LocalStorage", {}};
            const auto stored = load_json(earlier);
            for (const auto& [key, value] : stored.items()) {
                std::wstring text;
                if (value.is_array()) for (int byte : value) (text += L"0123456789ABCDEF"[byte >> 4]) += L"0123456789ABCDEF"[byte & 15];
                else text = wide(value.is_string() ? value.get<std::string>() : value.dump());
                // The engine refuses to store these too.
                if (key.find_first_of("=\r\n") == key.npos && text.find_first_of(L"\r\n") == text.npos) values.second.emplace_back(wide(key), text);
            }
            fs::create_directories(storage.parent_path());
            write_ini(storage, {values});
        }
        fs::remove(earlier);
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

    // The engine doesn't load symbols again for a while after it failed. Let it try when the user turns the module on.
    void forget_failures(const std::string& id) const {
        const auto storage = data / L"ModsWritable" / (wide(id) + L".ini");
        std::vector<wchar_t> cached(65536);
        GetPrivateProfileSectionW(L"SymbolCache", cached.data(), static_cast<DWORD>(cached.size()), storage.c_str());
        for (auto line = cached.data(); *line; line += wcslen(line) + 1) {
            const std::wstring_view text(line);
            const auto split = text.find(L'=');
            if (split == text.npos || !text.substr(split + 1).starts_with(L"error:")) continue;
            WritePrivateProfileStringW(L"SymbolCache", std::wstring(text.substr(0, split)).c_str(), nullptr, storage.c_str());
        }
    }

    // A mod that stays out of Windhawk's programs stays out of the ones that take their place here.
    std::vector<std::wstring> excluded(const Target& target) const {
        const auto metadata = target.metadata.value("exclude", std::vector<std::string>{});
        std::set<std::wstring> programs;
        for (const auto& item : metadata) {
            programs.insert(wide(item));
            const bool app = names_program(item, {"windhawk.exe"});
            if (app) programs.insert(host.wstring());
            if (names_program(item, {"windhawk-ui.exe"})) programs.insert(ui.wstring());
            // Older tool mods run in windhawk.exe. An exclusion would keep a tool mod out of its own process too.
            if (!target.own_process && (app || names_program(item, {"windhawk-mod.exe", "windhawk-mod-uiaccess.exe", "windhawk-mod-elevated.exe"}))) {
                programs.insert(mod_host.wstring());
            }
        }
        return {programs.begin(), programs.end()};
    }

    // Save a module's settings in the engine's format. Loaded copies pick the change up on their own.
    void configure(const std::string& id, Target& target, const Json& preferences, const Json& values, bool enabled) const {
        auto custom = strings(preferences.value("include", Json::array()));
        const bool custom_only = preferences.value("customOnly", false);
        const auto& include = target.programs;
        if (target.own_process) custom.push_back(mod_host.wstring());
        target.processes = {custom.begin(), custom.end()};
        if (!custom_only) target.processes.insert(include.begin(), include.end());
        target.critical_patterns = preferences.value("criticalPatterns", false);
        const int change_time = target.values == values ? target.change_time
            : (std::max)(static_cast<int>(std::time(nullptr) & 0x7fffffff), target.change_time + 1);
        const auto logging = logging_mode(preferences);
        IniSection settings{L"Settings", {}};
        for (const auto& [key, value] : values.items()) {
            settings.second.emplace_back(wide(key), wide(value.is_string() ? value.get<std::string>() : value.dump()));
        }
        write_ini(data / L"Mods" / (wide(id) + L".ini"), {{L"Mod", {
            {L"LibraryFileName", target.library}, {L"Disabled", enabled ? L"0" : L"1"},
            {L"LoggingEnabled", logging == "mod" ? L"1" : L"0"}, {L"DebugLoggingEnabled", logging == "detailed" ? L"1" : L"0"},
            {L"Include", joined(include)}, {L"Exclude", joined(excluded(target))},
            {L"IncludeCustom", joined(custom)}, {L"ExcludeCustom", joined(strings(preferences.value("exclude", Json::array())))},
            {L"IncludeExcludeCustomOnly", custom_only ? L"1" : L"0"},
            {L"PatternsMatchCriticalSystemProcesses", target.critical_patterns ? L"1" : L"0"},
            {L"Architecture", joined(strings(target.metadata.value("architecture", Json::array())))},
            {L"Version", wide(target.metadata.value("version", "1.0"))}, {L"SettingsChangeTime", std::to_wstring(change_time)}}},
            std::move(settings)});
        target.values = values; // Only settings that could be written.
        target.change_time = change_time;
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
    // Programs it has already entered follow their modules' files on their own until this process ends. They can't report
    // their status to a new session though, so keep the current one whenever it reaches far enough.
    void follow(const std::set<std::wstring>& wanted, bool critical) {
        idle = wanted.empty();
        if (idle || (watcher.joinable() && std::ranges::includes(scope, wanted) && (critical_scope || !critical))) return;
        stop();
        write_ini(data / L"settings.ini", {{L"Settings", scope_settings(wanted, critical)}});
        ResetEvent(stopping.get());
        session = begin();
        if (!session) throw std::runtime_error("The Windhawk engine could not start");
        scope = wanted;
        critical_scope = critical;
        watcher = std::thread([this] {
            // The keys belong to the session, so close them before it ends.
            auto tasks = open_session(data.parent_path(), GetCurrentProcessId(), L"mod-task", KEY_NOTIFY);
            auto watch_tasks = [&] {
                for (const auto& key : tasks) {
                    RegNotifyChangeKeyValue(key.get(), FALSE, REG_NOTIFY_CHANGE_LAST_SET | REG_NOTIFY_THREAD_AGNOSTIC, task_changed.get(), TRUE);
                }
            };
            watch_tasks();
            const HANDLE events[]{stopping.get(), task_changed.get()};
            DWORD event;
            do {
                if (!idle) enter_new_processes();
                event = WaitForMultipleObjects(ARRAYSIZE(events), events, FALSE, 100);
                if (event == WAIT_OBJECT_0 + 1) { watch_tasks(); on_task(); }
            } while (event != WAIT_OBJECT_0);
            tasks.clear();
            end(session);
        });
    }
    // Start a tool mod's process. It stays suspended until the engine is in it, because the mod has to load first.
    PROCESS_INFORMATION launch_mod(const std::string& id, const Target& target, const fs::path& state, const std::vector<std::wstring>& menu) const {
        auto command = quote(mod_host.wstring());
        for (const auto& argument : {std::wstring(L"-windhawk-tool-mod"), wide(id), std::wstring(L"-tool-mod"), wide(id), state.wstring(), target.library}) command += L' ' + quote(argument);
        for (const auto& argument : menu) command += L' ' + quote(argument);
        STARTUPINFOW startup{sizeof(startup)};
        startup.dwFlags = STARTF_FORCEOFFFEEDBACK;
        PROCESS_INFORMATION process{};
        if (!CreateProcessW(mod_host.c_str(), command.data(), nullptr, nullptr, FALSE, CREATE_SUSPENDED, nullptr, mod_host.parent_path().c_str(), &startup, &process)) {
            win_error("Start the module's process");
        }
        return process;
    }
    void enter_new_processes() {
        std::lock_guard lock(polling);
        if (session) poll(session);
    }
    void stop() {
        if (!watcher.joinable()) return;
        SetEvent(stopping.get());
        watcher.join();
        session = nullptr;
        scope.clear();
    }
};
}  // namespace kit
