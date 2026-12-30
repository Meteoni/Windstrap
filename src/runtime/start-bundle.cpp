// SPDX-License-Identifier: GPL-3.0-only
#include "../builds.hpp"
#include "../host_ipc.hpp"
#include "../process.hpp"
#include "../settings_model.hpp"
#include "../tray_model.hpp"
#include "../worker_preferences.hpp"
#include "debug_output.hpp"
#include "engine_session.hpp"
#include <shellapi.h>
#include <winevt.h>
#include <optional>
#include <utility>

using namespace kit;

static std::wstring build_name() {
    const auto found = FindResourceW(nullptr, MAKEINTRESOURCEW(build_resource), MAKEINTRESOURCEW(10));
    return found ? wide({static_cast<const char*>(LockResource(LoadResource(nullptr, found))), SizeofResource(nullptr, found)}) : L"";
}

static Json load_catalog(const fs::path& path) {
    try { return Json::parse(read_file(path)); }
    catch (const std::exception&) {
        throw std::runtime_error("This file of the app is missing or damaged, or its path is too long:\n" + utf8(path.wstring()) + "\n\nGet a new copy of the app, or move it to a folder with a shorter path.");
    }
}

struct TrayHost {
    struct Module {
        std::string id;
        std::wstring name;
        fs::path state;
        bool own_process = false, injected = false; // A module can do both: run in its own process and load into other programs.
        bool enabled = true, stopping = false, restart = false;
        bool own_menu = false, has_icon = false; // Whether it has a tray menu of its own that the app watches, and an icon now.
        DWORD pid = 0;
        HWND host = nullptr;
        size_t index = 0;
        ULONGLONG applied = 0; // When its settings last changed.
        ULONGLONG unloading = 0; // When other programs were last told to unload it for a restart.
        bool active = false;   // Whether the engine was last told to load it.
        bool ended = false;    // Its own process ended by itself, so it stays out of other programs until it is started again.
        bool symbols = false, failed = false; // It is loading symbols, or it couldn't load after that.
        std::string problem;   // Why it could not be installed.
        Json definition;       // What to install when it is started again after that.
        std::string refused;   // Why the engine could not be told about its last change.
        bool untold = false;   // Its file was in use, so try again.
        Json preferences = Json::object(); // Only this program changes them, so it reads them once.
        bool unreadable = false; // They can't be read, so nobody knows whether and where the module may run.
        HANDLE wait = nullptr;
        Handle process;
        EngineSession::Target target;
        Json reported;           // The last report.
        bool unsaved = false;    // It could not be saved.
        void report(std::string_view status, std::string_view detail = {}) {
            const auto earlier = std::exchange(reported, {{"state", status}, {"pid", pid}, {"enabled", enabled}, {"detail", detail}});
            if (reported != earlier) save_report(); // Writing a file takes long while the disk is busy.
        }
        void save_report() {
            // This is only what Settings shows, so go on without it and try again later, for example when the file is in use.
            try {
                save_json(state / L"controller.json", reported, OnDisk::any); // Every start writes it again, so a power cut may lose it.
                unsaved = false;
            } catch (const std::exception&) {
                unsaved = true;
                SetTimer(host, report_timer, 1000, nullptr);
            }
        }
        void read_preferences() {
            try {
                preferences = load_json(preferences_file(state));
                unreadable = !valid_preferences(preferences);
            } catch (const std::exception&) { unreadable = true; }
            if (unreadable) preferences = Json::object();
        }
        void save_preferences(const Json& changes) {
            if (unreadable) throw std::runtime_error("The saved options can't be read");
            auto changed = preferences;
            changed.update(changes);
            save_json(preferences_file(state), changed, OnDisk::soon);
            preferences = std::move(changed);
        }
        Json saved_settings() const {
            try {
                auto values = load_json(state / L"settings.json").at("values");
                if (values.is_object()) return values;
            } catch (const std::exception&) {}
            throw UnusableSettings("The saved settings can't be read. Apply them again in Settings, or restart the module.");
        }
        void log_error(std::string_view detail) const {
            if (logging_mode(preferences) != "off") write_log(state.parent_path(), "[" + id + "] " + std::string(detail));
        }
    };

    fs::path folder = fs::canonical(executable_directory()); // The engine compares full paths.
    const std::wstring build = build_name();
    fs::path app = folder / L"app" / build;
    fs::path state = folder / L"data";
    Json catalog = load_catalog(app / app_catalog);
    std::wstring instance_key = portable_host_key(folder);
    std::wstring name = wide(catalog.at("name").get<std::string>());
    Json tray = tray_definition(catalog, catalog.at("modules"));
    HWND window = nullptr;
    Handle instance, job, settings, progress;
    HANDLE settings_wait = nullptr;
    DWORD settings_pid = 0;
    HICON icon = nullptr;
    UINT explorer_restarted = RegisterWindowMessageW(L"TaskbarCreated");
    UINT open_page = RegisterWindowMessageW(open_settings_name);
    UINT module_icon_changed = RegisterWindowMessageW(module_icon_name);
    bool tray_registered = false, had_icon = false, quitting = false;
    bool tray_only = wcsstr(GetCommandLineW(), L" -tray-only"); // Started when the user signed in.
    bool settings_closing = false, reopen_settings = false;
    uint32_t requested_page = 0;
    std::vector<Module> modules;
    Json groups = Json::array();
    std::unique_ptr<EngineSession> engine;
    std::map<std::string, std::string> logged; // The modules inside other programs that log, and how.
    std::unique_ptr<DebugOutput> debug_output;
    bool engine_paused = false;
    ULONGLONG last_crash = 0;
    ULONGLONG symbols_since = 0; // When modules began to load symbols.
    bool show_progress = false, progress_shown = false, watching_symbols = false;
    EVT_HANDLE crashes = nullptr;
    decltype(&EvtClose) close_event = nullptr;
    const std::string shown_icon = tray.value("icon", "always");
    bool waiting_for_icon = false;
    bool started_quietly = tray_only; // Or something of the app has been seen since it started.
    static constexpr PCWSTR quitting_property = L"Windstrap.Quitting";
    static constexpr UINT tray_message = WM_APP + 8;
    static constexpr UINT process_exited_message = WM_APP + 10;
    static constexpr UINT settings_exited_message = WM_APP + 11;
    static constexpr UINT explorer_crashed_message = WM_APP + 12;
    static constexpr UINT mod_task_message = WM_APP + 13;
    static constexpr UINT_PTR icon_timer = 0x10000, symbols_timer = 0x10001, unload_timer = 0x10002, report_timer = 0x10003, settings_timer = 0x10004;

    ~TrayHost() {
        if (crashes) close_event(crashes);
        engine.reset();
        if (settings_wait) UnregisterWaitEx(settings_wait, INVALID_HANDLE_VALUE);
        for (auto& module : modules) if (module.wait) UnregisterWaitEx(module.wait, INVALID_HANDLE_VALUE);
        job.reset();
        if (settings) WaitForSingleObject(settings.get(), INFINITE);
    }

    int run(HINSTANCE program) {
        instance.reset(CreateMutexW(nullptr, FALSE, (L"Local\\" + instance_key).c_str()));
        auto error = GetLastError();
        // A copy that runs as administrator denies access to an ordinary one.
        if (!instance && error != ERROR_ACCESS_DENIED) win_error("Create app instance mutex", error);
        for (int attempt = 0; !instance || error == ERROR_ALREADY_EXISTS; ++attempt) {
            if (tray_only) return 0;
            const auto existing = FindWindowW(host_window_class, instance_key.c_str());
            if (existing && !GetPropW(existing, quitting_property)) {
                DWORD pid;
                GetWindowThreadProcessId(existing, &pid);
                AllowSetForegroundWindow(pid);
                PostMessageW(existing, open_page, 0, 0);
                return 0;
            }
            // One that is quitting ends within 6.5 seconds. Then this one takes its place.
            if (attempt == 320) throw std::runtime_error("The app is starting or being rebuilt");
            instance.reset();
            Sleep(25);
            instance.reset(CreateMutexW(nullptr, FALSE, (L"Local\\" + instance_key).c_str()));
            error = GetLastError();
        }
        try {
            fs::create_directories(state);
            if (!fs::exists(state / L"host.json")) save_json(state / L"host.json", load_host_state(), OnDisk::soon);
            else write_file(state / L"host.json.tmp", {}); // Another program may only have the file itself open.
        } catch (const std::exception&) {
            throw std::runtime_error(utf8(name) + " can't save changes in its folder. Move it to another one.");
        }
        job.reset(CreateJobObjectW(nullptr, nullptr));
        JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
        limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
        if (!job || !SetInformationJobObject(job.get(), JobObjectExtendedLimitInformation, &limits, sizeof(limits))) {
            win_error("Supervise app processes");
        }
        WNDCLASSW klass{};
        klass.hInstance = program;
        klass.lpszClassName = host_window_class;
        klass.lpfnWndProc = message;
        if (!RegisterClassW(&klass)) win_error("Register tray host window class");
        window = CreateWindowExW(WS_EX_TOOLWINDOW, host_window_class, instance_key.c_str(), WS_POPUP,
            0, 0, 0, 0, nullptr, nullptr, program, this);
        if (!window) win_error("Create tray host window");

        follow_theme();
        icon = LoadIconW(program, MAKEINTRESOURCEW(101));
        if (!icon) icon = LoadIconW(nullptr, IDI_APPLICATION);
        // Mods in ordinary processes must still reach an app that runs as administrator.
        ChangeWindowMessageFilterEx(window, open_page, MSGFLT_ALLOW, nullptr);
        ChangeWindowMessageFilterEx(window, explorer_restarted, MSGFLT_ALLOW, nullptr);
        engine_paused = load_host_state().value("enginePaused", Json()) == true;
        std::string engine_error;
        try { engine = std::make_unique<EngineSession>(app, state, name, [window = window] { PostMessageW(window, mod_task_message, 0, 0); }); }
        catch (const std::exception& failure) { engine_error = failure.what(); }
        std::set<std::wstring> engine_files;
        modules.reserve(catalog.at("modules").size());
        for (const auto& definition : catalog.at("modules")) {
            auto& module = modules.emplace_back();
            module.id = definition.at("id").get<std::string>();
            module.name = wide(definition.at("name").get<std::string>());
            module.own_process = definition.at("ownProcess").get<bool>();
            module.injected = loads_into_programs(definition);
            module.state = state / wide(module.id);
            module.host = window;
            module.index = modules.size() - 1;
            fs::create_directories(module.state);
            module.read_preferences();
            module.enabled = module.preferences.value("enabled", Json()) != false;
            const auto path = module.state / L"settings.json";
            try {
                auto stored = load_json(path, {{"version", 1}, {"values", Json::object()}});
                if (stored.value("version", 0) != 1 || !stored.at("values").is_object()) throw std::runtime_error("Invalid settings snapshot");
                const auto defaults = merge_defaults(setting_defaults(definition.at("schema")), definition.value("defaults", Json::object()));
                const auto declared = declared_names(defaults);
                const bool sparse = stored.value("sparse", false);
                auto draft = stored.value("draft", Json::object());
                // Apps from before 2026-12-30 didn't save `declared`. What is missing there may be new or removed by the user, so it stays that way.
                if (sparse && stored.contains("declared")) add_new_settings(defaults, stored["declared"], draft);
                draft = merge_defaults(defaults, draft, sparse);
                if (sparse) draft = settings_snapshot(draft);
                Json values = Json::object();
                flatten_values(draft, values);
                if (!fs::exists(path) || values != stored["values"] || declared != stored.value("declared", Json())) {
                    save_json(path, {{"version", 1}, {"sparse", sparse}, {"values", values}, {"draft", draft},
                        {"yaml", stored.value("yaml", "")}, {"declared", declared}}, OnDisk::soon);
                }
            } catch (const std::exception&) {} // Leave a damaged snapshot available for repair in Settings.
            module.own_menu = definition.value("trayMenu", false) && (shown_icon != "always" || !added_items(module).empty());
            if (engine) install(module, definition);
            engine_files.merge(std::set(module.target.files));
        }
        groups = catalog.value("groups", Json::array());
        remove_earlier_builds(catalog.value("appId", ""));
        catalog = Json();
        if (engine) {
            engine->clean(engine_files);
            watch_explorer();
        }
        follow_output();
        apply_engine(engine_error);
        start_processes();
        update_icon(true);
        if (tray_only && !start_in_tray()) open_settings();
        MSG event;
        while (GetMessageW(&event, nullptr, 0, 0) > 0) {
            TranslateMessage(&event);
            DispatchMessageW(&event);
        }
        return 0;
    }

    // What an update has replaced. Files that another program still uses go at a later start.
    void remove_earlier_builds(const std::string& app_id) const {
        std::thread([folder = folder, build = build, app_id] {
            try {
                const auto all = builds(folder, app_id);
                const auto current = std::ranges::find(all, build, &Build::name);
                if (current == all.end()) return;
                auto kept = current->catalog.at("inventory");
                // Builds without a folder of their own had ModHost.exe where this one has its copy.
                for (auto name : {"ModHost.exe", "ModHost.dll", "ModHost.exe.manifest"}) kept.push_back(std::string("app/runtime/") + name);
                for (auto earlier = all.begin(); earlier != current; ++earlier) remove_files(folder, earlier->catalog.at("inventory"), kept);
            } catch (const std::exception&) {}
        }).detach();
    }

    void install(Module& module, Json definition) {
        try {
            module.target = engine->install(app / L"modules", definition);
            module.problem.clear();
        } catch (const std::exception& failure) {
            module.problem = failure.what();
            module.definition = std::move(definition);
        }
    }

    Json load_host_state() const {
        try {
            auto stored = load_json(state / L"host.json");
            if (stored.is_object()) return stored;
        } catch (const std::exception&) {}
        return Json::object();
    }

    void save_host_state() const { save_json(state / L"host.json", {{"enginePaused", engine_paused}}, OnDisk::soon); }

    // The user's choice for when the app starts with Windows, which Settings saves.
    bool start_in_tray() const {
        try { return load_json(state / L"window.json").value("startInTray", true); }
        catch (const std::exception&) { return true; }
    }

    // Tool mods write to the log themselves. The messages of modules inside other programs only reach the debug output.
    void follow_output() {
        std::map<std::string, std::string> wanted;
        for (const auto& module : modules) if (module.injected) {
            if (auto mode = logging_mode(module.preferences); mode != "off") wanted.emplace(module.id, std::move(mode));
        }
        if (wanted == logged) return;
        logged = wanted;
        debug_output.reset();
        if (wanted.empty()) return;
        debug_output = std::make_unique<DebugOutput>([data = state, wanted](std::string_view message) {
            if (message.empty()) {
                write_log(data, "Another program, such as DebugView or Windhawk, is reading the debug output. "
                    "Messages of modules inside other programs are missing until it is closed.");
                return;
            }
            // The engine's own messages don't name a mod.
            const bool ours = message.starts_with("[WH] ") && std::ranges::any_of(wanted, [&](const auto& module) {
                return module.second == "detailed" || message.substr(5).starts_with("[" + module.first + "]");
            });
            if (!ours) return;
            std::wstring text(message.size(), L'\0');
            text.resize(MultiByteToWideChar(CP_ACP, 0, message.data(), static_cast<int>(message.size()), text.data(), static_cast<int>(text.size())));
            try { write_log(data, utf8(text)); }
            catch (const std::exception&) {}
        });
    }

    bool paused(const Module& module) const { return engine_paused && module.injected; }

    // Bring the engine and its reported state in line with the saved settings of every module.
    void apply_engine(std::string error = {}, Module* changed = nullptr) {
        if (!engine && error.empty()) error = "The Windhawk engine could not start";
        std::set<std::wstring> wanted, off;
        bool critical = false;
        std::string outcome; // Of the changed module. The others only share an error of the engine itself.
        for (auto& module : modules) {
            std::string detail = error.empty() ? module.problem : error;
            const bool active = module.enabled && !module.stopping && !module.ended && !paused(module) && module.problem.empty() && !module.unreadable;
            if (engine && detail.empty() && (!changed || changed == &module)) try {
                module.refused.clear();
                if (std::exchange(module.active, active) != active || !module.enabled) {
                    if (active) engine->forget_failures(module.id);
                    module.symbols = module.failed = false;
                }
                module.untold = false;
                try {
                    engine->configure(module.id, module.target, module.preferences, active ? module.saved_settings() : module.target.values, active);
                } catch (const UnusableSettings& failure) {
                    // They mustn't keep the module in a program that is excluded now. Go on with the last ones that it could use, if any.
                    module.refused = failure.what();
                    engine->configure(module.id, module.target, module.preferences, module.target.values, !module.target.values.is_null());
                }
            } catch (const std::exception& failure) {
                module.refused = failure.what();
                // Until then the engine goes on with what it was told before, also in a program that is excluded now.
                module.untold = true;
                SetTimer(window, unload_timer, 3000, nullptr);
            }
            if (detail.empty()) detail = module.refused;
            if (module.unreadable && detail.empty()) detail = "The saved options can't be read. Turn the module off and on to start over.";
            const auto& programs = module.target.processes;
            if (active) {
                wanted.insert(programs.begin(), programs.end());
                critical |= module.target.critical_patterns;
            } else if (std::ranges::none_of(programs, [](const auto& program) { return program.find_first_of(L"*?") != program.npos; })) {
                off.insert(programs.begin(), programs.end());
            }
            if (module.own_process) {
                if (module.process && !active) expect_exit(module);
                else if (module.process && !module.stopping) module.report("running", detail);
                else if (!module.process && (!detail.empty() || (!active && !module.ended))) module.report("stopped", detail);
            } else if (!detail.empty()) module.report("stopped", detail);
            else if (!active || !module.failed) module.report(module.stopping ? "stopping" : active ? "running" : "stopped", module.enabled && engine_paused ? "Paused" : "");
            if (changed == &module) outcome = detail;
        }
        // Reach the programs of modules that are off as well, so that turning them on doesn't take a new session.
        if (!wanted.empty()) wanted.merge(off);
        if (engine) try { engine->follow(wanted, critical); }
        catch (const std::exception& failure) {
            outcome = failure.what();
            for (auto& module : modules) if (module.enabled) module.report("stopped", outcome);
        }
        if (changed && !outcome.empty()) throw std::runtime_error(outcome);
    }

    // Windhawk's crash monitor watches the same event: an application error in explorer.exe.
    void watch_explorer() {
        // Linked, Windows would look for this DLL beside the app's program first.
        const auto library = LoadLibraryExW(L"wevtapi.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
        const auto subscribe = reinterpret_cast<decltype(&EvtSubscribe)>(GetProcAddress(library, "EvtSubscribe"));
        close_event = reinterpret_cast<decltype(&EvtClose)>(GetProcAddress(library, "EvtClose"));
        if (!subscribe || !close_event) return;
        crashes = subscribe(nullptr, nullptr, L"Application",
            L"*[System[Level=2 and EventID=1000] and EventData[Data='explorer.exe' or Data='Explorer.EXE' or Data='Explorer.exe']]",
            nullptr, this, [](EVT_SUBSCRIBE_NOTIFY_ACTION action, PVOID data, EVT_HANDLE) -> DWORD {
                if (action == EvtSubscribeActionDeliver) PostMessageW(static_cast<TrayHost*>(data)->window, explorer_crashed_message, 0, 0);
                return 0;
            }, EvtSubscribeToFutureEvents);
    }

    // Two crashes in a minute point at a loaded module, so take them all out until the user decides.
    void explorer_crashed() {
        auto now = GetTickCount64();
        const bool repeated = last_crash && now - last_crash <= 60000;
        last_crash = now;
        const bool running = std::ranges::any_of(modules, [](const auto& module) { return module.injected && module.enabled; });
        if (!repeated || engine_paused || !running) return;
        engine_paused = true;
        apply_engine();
        open_settings();
        save_host_state();
    }

    // Follow modules that load symbols, and tell when one can't load because of them.
    void watch_symbols() {
        const auto status = read_engine_status(state, GetCurrentProcessId());
        bool loading = false, unsettled = false;
        for (auto& module : modules) {
            const auto found = status.find(wide(module.id));
            const auto reported = found == status.end() ? EngineStatus() : found->second;
            const bool settled = reported.task.empty() && !reported.loading;
            if (reported.loads_symbols() && module.active) {
                module.symbols = true;
                if (std::exchange(module.failed, false)) module.report("running");
            } else if (module.failed && reported.processes && (!module.own_process || module.process)) {
                module.failed = false;
                module.report("running");
            } else if (module.symbols && settled && (reported.processes || !module.process)) {
                module.symbols = false;
                if (const auto failure = reported.failure(); module.active && !failure.empty()) symbols_failed(module, utf8(failure));
            }
            loading |= module.symbols;
            unsettled |= module.failed && !settled;
        }
        // Most downloads are short, so only show one that takes a while, and only once.
        const auto now = GetTickCount64();
        if (!loading) symbols_since = 0;
        else if (!symbols_since) { symbols_since = now; progress_shown = false; }
        else if (now - symbols_since >= 2000 && !std::exchange(progress_shown, true)) show_progress = true;
        // Settings shows the same, so the window waits until it is closed.
        if (show_progress && !loading && (settings || std::ranges::none_of(modules, &Module::failed))) show_progress = false;
        if (show_progress && !settings && can_interrupt()) open_progress();
        watching_symbols = loading || unsettled || show_progress;
        if (watching_symbols) SetTimer(window, symbols_timer, 400, nullptr);
        else KillTimer(window, symbols_timer);
    }
    void symbols_failed(Module& module, std::string_view detail) {
        module.symbols = false;
        module.failed = true;
        module.report("failed", detail);
        show_progress = true;
    }
    bool can_interrupt() const {
        QUERY_USER_NOTIFICATION_STATE activity;
        // Someone who started the app wants to know what it does, even while a window fills the screen.
        return FAILED(SHQueryUserNotificationState(&activity)) ||
            (activity != QUNS_NOT_PRESENT && (activity != QUNS_BUSY || !tray_only) && activity != QUNS_RUNNING_D3D_FULL_SCREEN);
    }
    void open_progress() {
        show_progress = false;
        if (!progress || WaitForSingleObject(progress.get(), 0) != WAIT_TIMEOUT) progress = start_ui(L"--progress").first;
    }

    bool module_icon() const { return std::ranges::any_of(modules, &Module::has_icon); }
    // The author chooses whether the app has an icon always, while no module has one, or never.
    void update_icon(bool allow_delay = false) {
        KillTimer(window, icon_timer);
        waiting_for_icon = false;
        if (shown_icon != "always") {
            if (module_icon()) {
                started_quietly = true;
                if (tray_registered) notify(NIM_DELETE);
                return;
            }
            if (allow_delay && std::ranges::any_of(modules, [](const Module& module) { return module.own_menu && module.enabled; })) {
                waiting_for_icon = true;
                SetTimer(window, icon_timer, 5000, nullptr);
                return;
            }
        }
        if (shown_icon == "never") {
            // Someone who starts an app without any icon must still see that it did something.
            if (!std::exchange(started_quietly, true)) open_settings();
            return;
        }
        if (!tray_registered) notify(NIM_ADD);
        if (tray_registered) return;
        if (tray_only || had_icon) { // The taskbar may not be ready yet, or not again.
            waiting_for_icon = true;
            SetTimer(window, icon_timer, 5000, nullptr);
        } else open_settings();
    }

    // An item in the tray menu can name a module or a group of combined modules.
    std::vector<Module*> targets(const std::string& id) {
        std::vector<Module*> found;
        for (const auto& group : groups) if (group.at("id") == id) {
            for (auto& module : modules) if (lists_id(group.at("modules"), module.id)) found.push_back(&module);
        }
        for (auto& module : modules) if (module.id == id) found.push_back(&module);
        return found;
    }
    Module* by_key(WPARAM key) {
        const auto found = std::ranges::find_if(modules, [&](const Module& module) { return module.own_menu && module_key(wide(module.id)) == key; });
        return found == modules.end() ? nullptr : &*found;
    }
    std::wstring caption_for(const std::string& id) {
        for (const auto& group : groups) if (group.at("id") == id) return wide(group.at("name").get<std::string>());
        return targets(id).front()->name;
    }

    void notify(DWORD action) {
        NOTIFYICONDATAW data{sizeof(data)};
        data.hWnd = window;
        data.uID = 1;
        data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP;
        data.hIcon = icon;
        data.uCallbackMessage = tray_message;
        wcsncpy_s(data.szTip, name.c_str(), _TRUNCATE);
        BOOL success = Shell_NotifyIconW(action, &data);
        tray_registered = action == NIM_ADD && success;
        had_icon |= tray_registered;
    }

    // Start the program that has the windows, with the same lifetime as this one. Returns its process and process ID.
    std::pair<Handle, DWORD> start_ui(const std::wstring& arguments) {
        auto exe = app / L"ui" / (name + L".exe");
        if (exe.native().size() >= MAX_PATH) throw PathTooLong();
        auto command = quote(exe.wstring()) + L' ' + arguments;
        STARTUPINFOW startup{sizeof(startup)};
        PROCESS_INFORMATION child{};
        if (!CreateProcessW(exe.c_str(), command.data(), nullptr, nullptr, FALSE, CREATE_SUSPENDED, nullptr, app.c_str(), &startup, &child)) {
            win_error("Open Settings");
        }
        Handle process(child.hProcess), thread(child.hThread);
        if (!AssignProcessToJobObject(job.get(), process.get()) || ResumeThread(thread.get()) == DWORD(-1)) {
            auto error = GetLastError();
            TerminateProcess(process.get(), 1);
            win_error("Start Settings", error);
        }
        return {std::move(process), child.dwProcessId};
    }

    HWND settings_window() const {
        if (!settings) return nullptr;
        std::pair<DWORD, HWND> search{settings_pid, nullptr};
        EnumWindows([](HWND candidate, LPARAM data) -> BOOL {
            auto& [wanted, found] = *reinterpret_cast<std::pair<DWORD, HWND>*>(data);
            DWORD pid;
            GetWindowThreadProcessId(candidate, &pid);
            if (pid == wanted && GetPropW(candidate, settings_window_property)) found = candidate;
            return !found;
        }, reinterpret_cast<LPARAM>(&search));
        return search.second;
    }

    void open_settings(uint32_t page = 0) {
        if (settings) {
            requested_page = page;
            if (settings_closing || WaitForSingleObject(settings.get(), 0) != WAIT_TIMEOUT) {
                reopen_settings = true;
                return;
            }
            if (auto existing = settings_window()) {
                AllowSetForegroundWindow(settings_pid);
                PostMessageW(existing, open_settings_message, requested_page, 0);
            }
            return;
        }
        auto [process, pid] = start_ui(L"--page " + std::to_wstring(page));
        if (!RegisterWaitForSingleObject(&settings_wait, process.get(),
            [](void* data, BOOLEAN) { PostMessageW(static_cast<TrayHost*>(data)->window, settings_exited_message, 0, 0); },
            this, INFINITE, WT_EXECUTEONLYONCE)) {
            auto error = GetLastError();
            TerminateProcess(process.get(), 1);
            win_error("Start Settings", error);
        }
        settings_pid = pid;
        settings = std::move(process);
        AllowSetForegroundWindow(settings_pid);
        // Settings shows what the progress window does. If it is closed before the symbols are loaded, the window comes back.
        if (progress && WaitForSingleObject(progress.get(), 0) == WAIT_TIMEOUT) {
            show_progress = symbols_since;
            TerminateProcess(progress.get(), 0);
        }
        progress.reset();
    }

    void start(Module& module) {
        if (!module.enabled) return;
        if (module.process) {
            if (module.stopping) {
                module.restart = true;
                module.report("stopping");
            }
            return;
        }
        module.stopping = module.ended = false;
        if (!module.problem.empty()) install(module, module.definition);
        if (!module.own_process) { apply_engine({}, &module); return; }
        try { apply_engine({}, &module); }
        catch (const std::exception&) { return; } // Already reported.
        launch(module);
    }

    void launch(Module& module) {
        if (paused(module)) { module.report("stopped", "Paused"); return; }
        try {
            std::vector<std::wstring> menu;
            if (module.own_menu) {
                Json items = Json::array();
                for (const auto& item : added_items(module)) {
                    Json entry{{"caption", utf8(caption(item, true, true))}, {"top", item.value("at", "") == "top"}};
                    if (item.at("action") == "toggle") entry["off"] = utf8(caption(item, false, true));
                    items.push_back(std::move(entry));
                }
                menu = {std::to_wstring(reinterpret_cast<ULONG_PTR>(window)), wide(items.dump())};
            }
            auto child = engine->launch_mod(module.id, module.target, module.state, menu);
            Handle pending(child.hProcess), thread(child.hThread);
            module.pid = child.dwProcessId;
            if (!AssignProcessToJobObject(job.get(), pending.get()) || !RegisterWaitForSingleObject(&module.wait, pending.get(),
                [](void* data, BOOLEAN) {
                    auto& ended = *static_cast<Module*>(data);
                    PostMessageW(ended.host, process_exited_message, ended.index, ended.pid);
                }, &module, INFINITE, WT_EXECUTEONLYONCE)) {
                auto error = GetLastError();
                TerminateProcess(pending.get(), 1);
                win_error("Supervise the module's process", error);
            }
            module.process = std::move(pending);
            engine->enter_new_processes();
            if (ResumeThread(thread.get()) == DWORD(-1)) {
                auto error = GetLastError();
                TerminateProcess(module.process.get(), 1);
                win_error("Start the module's process", error);
            }
            module.report("running", module.refused);
        } catch (const std::exception& failure) {
            if (!module.process) module.pid = 0;
            module.log_error(failure.what());
            module.report(module.process ? "running" : "stopped", failure.what());
        }
    }
    void start_processes() {
        if (!engine) return;
        for (auto& module : modules) {
            if (module.own_process && module.enabled && !module.process && !module.stopping && module.problem.empty() && !module.unreadable) launch(module);
        }
    }

    // The engine unloads a mod that is turned off, which ends its process. The timer ends one that doesn't respond.
    void expect_exit(Module& module) {
        if (!module.stopping) SetTimer(window, module.index + 1, 6500, nullptr);
        module.stopping = true;
        module.report("stopping");
    }

    void stop(Module& module, bool restart) {
        if (restart && (!module.enabled || module.unreadable)) return;
        module.ended = false;
        if (!module.process) {
            if (restart && (!module.injected || !module.problem.empty())) { start(module); return; }
            // Unload first. The timer loads the module again once its hooks are gone.
            module.stopping = restart;
            if (restart) load_later(module);
            apply_engine({}, &module);
            return;
        }
        module.restart = restart;
        expect_exit(module);
        apply_engine({}, &module);
    }

    void load_later(Module& module) {
        module.unloading = GetTickCount64();
        SetTimer(window, module.index + 1, 1500, nullptr);
    }
    // A program that is busy with another module unloads this one later, and wouldn't notice its restart before that.
    // One that hangs never does, so only wait as long as for a process that has to end.
    bool still_loaded(const Module& module) {
        if (!module.stopping || GetTickCount64() - module.unloading > 6500) return false;
        const auto status = read_engine_status(state, GetCurrentProcessId());
        const auto found = status.find(wide(module.id));
        if (found == status.end() || !found->second.processes) return false;
        SetTimer(window, module.index + 1, 250, nullptr);
        return true;
    }

    // Save the launch preference before changing the running module.
    void set_enabled(Module& module, bool enabled) {
        if (module.enabled == enabled) return;
        if (module.unreadable) module.read_preferences(); // Another program may only have had the file open.
        const bool start_over = module.unreadable;
        if (start_over) {
            fs::copy_file(preferences_file(module.state), module.state / L"preferences-damaged.json", fs::copy_options::overwrite_existing);
            module.unreadable = false;
        }
        try { module.save_preferences({{"enabled", enabled}}); }
        catch (const std::exception&) {
            module.unreadable = start_over; // It must not run without the options that nobody could read.
            throw;
        }
        module.enabled = enabled;
        follow_output(); // If they could only be read now.
        if (enabled) start(module);
        else stop(module, false);
    }

    void process_exited(Module& module, DWORD pid) {
        if (!module.process || module.pid != pid) return;
        UnregisterWaitEx(std::exchange(module.wait, nullptr), INVALID_HANDLE_VALUE);
        KillTimer(window, module.index + 1);
        DWORD code = 1;
        GetExitCodeProcess(module.process.get(), &code);
        // A mod can ask to start again with new settings, which ends its process.
        if (!module.stopping && !code && module.applied && GetTickCount64() - module.applied < 5000) module.stopping = module.restart = true;
        const std::string detail = module.stopping ? paused(module) ? "Paused" : ""
            : code == mod_not_loaded_code ? module.refused.empty() ? "The module could not be loaded" : module.refused
            : "The module exited (" + std::to_string(code) + ")";
        if (!module.stopping && code) module.log_error(detail);
        module.process.reset();
        module.pid = 0;
        module.stopping = false;
        module.applied = 0;
        module.active = false;
        const bool restart = std::exchange(module.restart, false) && !quitting && module.enabled;
        if (restart && module.injected) {
            // Give the other programs time to unload it too.
            module.stopping = true;
            module.report("stopping");
            load_later(module);
        } else if (restart) start(module);
        else if (code == mod_not_loaded_code && module.symbols) {
            symbols_failed(module, detail);
            watch_symbols();
        } else module.report("stopped", detail);
        // With settings that it never could use, it isn't in any program, and Apply starts it.
        if (module.injected && !restart && !quitting && module.enabled && (module.refused.empty() || !module.target.values.is_null())) {
            module.ended = true;
            try { apply_engine({}, &module); }
            catch (const std::exception&) {} // Already reported.
        }
        module.has_icon = false;
        if (module.own_menu && !quitting) update_icon(restart);
        if (quitting && std::ranges::none_of(modules, [](const auto& item) { return bool(item.process); })) DestroyWindow(window);
    }

    void quit() {
        if (std::exchange(quitting, true)) return;
        SetPropW(window, quitting_property, HANDLE(1));
        notify(NIM_DELETE);
        for (auto& module : modules) if (module.process) expect_exit(module);
        apply_engine();
        if (std::ranges::none_of(modules, [](const auto& module) { return bool(module.process); })) DestroyWindow(window);
    }

    // Settings asks first if it has unsaved changes. It can't if it doesn't respond.
    void ask_to_quit() {
        DWORD_PTR asking = 0;
        if (auto existing = settings_window(); existing && !quitting) {
            AllowSetForegroundWindow(settings_pid);
            SendMessageTimeoutW(existing, confirm_quit_message, 0, 0, SMTO_ABORTIFHUNG, 2000, &asking);
        }
        if (!asking) quit();
    }

    // What the author adds to the menu of a module that has its own.
    const Json& added_items(const Module& module) const {
        static const Json none = Json::array();
        const auto menus = tray.find("menus");
        if (menus == tray.end()) return none;
        const auto items = menus->find(module.id);
        return items == menus->end() ? none : *items;
    }
    // Empty for a separator. In the menu of a module, the default captions name the app.
    std::wstring caption(const Json& item, bool on, bool in_module) {
        const auto action = item.at("action").get<std::string>();
        auto caption = wide(item.value("label", ""));
        if (action == "separator") return {};
        if (caption.empty()) {
            caption = action == "settings" ? in_module ? name + L" settings" : L"Settings"
                : action == "quit" ? in_module ? L"Quit " + name : L"Quit"
                : (action == "restart" ? L"Restart " : L"") + caption_for(item.at("module").get<std::string>());
        }
        if (action == "toggle") caption = (on ? L"Disable " : L"Enable ") + caption;
        for (size_t at = 0; (at = caption.find(L'&', at)) != caption.npos; at += 2) caption.insert(at, 1, L'&');
        return caption;
    }
    WORD item_state(const Json& item) {
        const auto chosen = targets(item.value("module", ""));
        if (chosen.empty()) return menu_usable;
        const bool on = std::ranges::any_of(chosen, [](auto module) { return module->enabled; });
        const bool settled = std::ranges::none_of(chosen, [](auto module) { return module->stopping; });
        return (settled && (on || item.at("action") == "toggle") ? menu_usable : 0) | (on ? menu_on : 0);
    }
    void choose(const Json& item, bool on) {
        const auto& action = item.at("action");
        if (action == "settings") open_settings();
        else if (action == "quit") ask_to_quit();
        else {
            std::exception_ptr failure; // One module of a group mustn't keep the others from changing.
            for (auto module : targets(item.value("module", ""))) try {
                if (action == "restart") stop(*module, true);
                else if (action == "toggle") set_enabled(*module, !on);
            } catch (const std::exception&) { failure = std::current_exception(); }
            if (failure) std::rethrow_exception(failure);
        }
    }

    void menu() {
        const auto& items = tray.at("items");
        if (items.empty()) return;
        auto popup = CreatePopupMenu();
        if (!popup) return;
        std::vector<WORD> states;
        for (const auto& item : items) {
            const auto state = states.emplace_back(item_state(item));
            const auto text = caption(item, state & menu_on, false);
            if (text.empty()) AppendMenuW(popup, MF_SEPARATOR, 0, nullptr);
            else AppendMenuW(popup, MF_STRING | (state & menu_usable ? MF_ENABLED : MF_GRAYED), states.size(), text.c_str());
        }
        POINT cursor;
        GetCursorPos(&cursor);
        SetForegroundWindow(window);
        auto command = TrackPopupMenu(popup, TPM_RETURNCMD | TPM_RIGHTBUTTON, cursor.x, cursor.y, 0, window, nullptr);
        DestroyMenu(popup);
        PostMessageW(window, WM_NULL, 0, 0);
        if (command > 0 && command <= static_cast<int>(items.size())) choose(items[command - 1], states[command - 1] & menu_on);
    }

    LRESULT request(const COPYDATASTRUCT& data) {
        if (data.cbData > 65536 || quitting) return 0;
        auto action = static_cast<HostAction>(data.dwData);
        if (action == HostAction::quit || (action == HostAction::settings_closed && shown_icon != "never" && !tray_registered && !module_icon() && !waiting_for_icon)) {
            PostMessageW(window, WM_CLOSE, 0, 0);
            return 1;
        }
        if (action == HostAction::settings_closed) {
            settings_closing = true;
            SetTimer(window, settings_timer, 5000, nullptr); // End it if it hangs.
            return 1;
        }
        if (action == HostAction::resume_engine) {
            engine_paused = false;
            last_crash = 0;
            for (auto& module : modules) {
                module.ended = false;
                if (module.stopping && module.process) start(module); // Once its process has ended.
            }
            apply_engine();
            start_processes();
            save_host_state();
            return 1;
        }
        if (!data.cbData || !data.lpData) return 0;
        std::string_view body(static_cast<const char*>(data.lpData), data.cbData);
        auto space = body.find(' ');
        auto module = std::ranges::find_if(modules, [&](const auto& candidate) { return candidate.id == body.substr(0, space); });
        if (module == modules.end()) return 0;
        if (action == HostAction::enable || action == HostAction::disable) {
            try { set_enabled(*module, action == HostAction::enable); return 1; }
            catch (const std::exception&) { return 0; }
        }
        if (action == HostAction::restart) {
            if (!module->enabled || module->unreadable) return 0;
            if (module->stopping) return 1; // It is already on its way.
            stop(*module, true);
            return 1;
        }
        if (space == body.npos && action != HostAction::apply) return 0;
        if (action == HostAction::logging) {
            auto mode = body.substr(space + 1);
            if (mode != "off" && mode != "mod" && mode != "detailed") return 0;
            try { module->save_preferences({{"logging", mode}}); }
            catch (const std::exception&) { return 0; }
            follow_output();
            try { apply_engine({}, &*module); }
            catch (const std::exception&) {} // Saved, and the module's status says what is wrong.
            return 1;
        }
        if (action == HostAction::processes) {
            // Which other processes a module may enter. Only the options named in the request change.
            if (!module->injected) return 0;
            try {
                auto lists = Json::parse(body.substr(space + 1));
                Json changes = Json::object();
                for (auto key : {"include", "exclude", "customOnly", "criticalPatterns"}) if (lists.contains(key)) changes[key] = lists[key];
                module->save_preferences(changes);
            } catch (const std::exception&) { return 0; }
            try { apply_engine({}, &*module); }
            catch (const std::exception&) {}
            return 1;
        }
        if (action != HostAction::apply) return 0;
        module->applied = GetTickCount64();
        const bool refused = !module->refused.empty();
        try { apply_engine({}, &*module); }
        catch (const std::exception&) { return 4; }
        // It may have ended because it couldn't use the settings before.
        if (refused && module->own_process && module->enabled && !module->process && !module->stopping) launch(*module);
        return module->enabled ? 5 : 2;
    }

    // Let the tray menu follow the dark theme. Windhawk uses the same undocumented functions: SetPreferredAppMode(AllowDark),
    // and RefreshImmersiveColorPolicyState and FlushMenuThemes, without which the menu keeps the theme that it had first.
    static void follow_theme() {
        static const auto theme = LoadLibraryExW(L"uxtheme.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
        if (!theme) return;
        if (auto set_mode = reinterpret_cast<int(WINAPI*)(int)>(GetProcAddress(theme, MAKEINTRESOURCEA(135)))) set_mode(1);
        for (int refresh : {104, 136}) if (auto function = reinterpret_cast<void(WINAPI*)()>(GetProcAddress(theme, MAKEINTRESOURCEA(refresh)))) function();
    }

    static LRESULT CALLBACK message(HWND hwnd, UINT event, WPARAM w, LPARAM l) {
        if (event == WM_NCCREATE) SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(reinterpret_cast<CREATESTRUCTW*>(l)->lpCreateParams));
        auto host = reinterpret_cast<TrayHost*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
        if (!host) return DefWindowProcW(hwnd, event, w, l);
        try {
            if (event == WM_DESTROY) { PostQuitMessage(0); return 0; }
            if (event == WM_SETTINGCHANGE && l && !lstrcmpW(reinterpret_cast<const wchar_t*>(l), L"ImmersiveColorSet")) follow_theme();
            if (event == WM_CLOSE) { host->ask_to_quit(); return 0; }
            if (event == WM_ENDSESSION && w) {
                host->quit();
                // Windows may end this process once this returns, and the modules' processes with it. It calls a program hung after 5 seconds.
                const auto began = GetTickCount64();
                for (const auto& module : host->modules) {
                    const auto waited = GetTickCount64() - began;
                    if (module.process && waited < 4000) WaitForSingleObject(module.process.get(), static_cast<DWORD>(4000 - waited));
                }
                return 0;
            }
            if (event == process_exited_message && w < host->modules.size()) { host->process_exited(host->modules[w], static_cast<DWORD>(l)); return 0; }
            if (event == settings_exited_message && host->settings_wait) {
                UnregisterWaitEx(std::exchange(host->settings_wait, nullptr), INVALID_HANDLE_VALUE);
                KillTimer(hwnd, settings_timer);
                DWORD code = 0;
                GetExitCodeProcess(host->settings.get(), &code);
                host->settings.reset();
                host->settings_closing = false;
                constexpr DWORD name_too_long = 0xC0000106; // Windows can't load the libraries of Settings from there (STATUS_NAME_TOO_LONG).
                if (code == name_too_long) throw PathTooLong();
                if (!host->quitting && std::exchange(host->reopen_settings, false)) host->open_settings(host->requested_page);
                return 0;
            }
            if (event == WM_TIMER && w && w <= host->modules.size()) {
                KillTimer(hwnd, w);
                auto& module = host->modules[w - 1];
                if (!module.process) { if (!host->quitting && !host->still_loaded(module)) host->start(module); }
                else if (module.stopping && TerminateProcess(module.process.get(), 1)) {
                    module.log_error("The module did not stop within 6.5 seconds and was terminated.");
                }
                return 0;
            }
            if (event == WM_TIMER && w == icon_timer) { host->update_icon(); return 0; }
            if (event == WM_TIMER && w == settings_timer) {
                KillTimer(hwnd, w);
                if (host->settings && host->settings_closing) TerminateProcess(host->settings.get(), 0);
                return 0;
            }
            if (event == WM_TIMER && w == report_timer) {
                KillTimer(hwnd, w);
                for (auto& module : host->modules) if (module.unsaved) module.save_report();
                return 0;
            }
            if (event == WM_TIMER && w == unload_timer) {
                KillTimer(hwnd, w);
                if (!host->quitting) for (auto& module : host->modules) if (module.untold) {
                    try { host->apply_engine({}, &module); }
                    catch (const std::exception&) { continue; } // If its file is still in use, the timer runs again.
                    if (module.own_process && module.active && !module.process) host->launch(module); // It couldn't start.
                }
                return 0;
            }
            if ((event == WM_TIMER && w == symbols_timer) || (event == mod_task_message && !host->watching_symbols)) {
                if (!host->quitting) host->watch_symbols();
                return 0;
            }
            if (event == explorer_crashed_message && !host->quitting) { host->explorer_crashed(); return 0; }
            if (event == host->open_page && !host->quitting) { host->open_settings(static_cast<uint32_t>(w)); return 0; }
            if (event == host->module_icon_changed && !host->quitting) {
                const auto module = host->by_key(w);
                if (!module) return 0;
                // Give a module that is updating its icon a moment to add it again.
                module->has_icon = l && module->process;
                host->update_icon(true);
                return 0;
            }
            if ((event == menu_state_message || event == menu_choice_message) && !host->quitting) {
                const auto module = host->by_key(w);
                if (!module || LOWORD(l) >= host->added_items(*module).size()) return 0;
                const auto& item = host->added_items(*module)[LOWORD(l)];
                if (event == menu_state_message) return host->item_state(item);
                host->choose(item, HIWORD(l) & menu_on);
                return 0;
            }
            if (event == WM_COPYDATA) return host->request(*reinterpret_cast<const COPYDATASTRUCT*>(l));
            if (event == host->explorer_restarted && !host->quitting) {
                host->tray_registered = false;
                for (auto& module : host->modules) module.has_icon = false;
                host->update_icon(true);
                return 0;
            }
            if (event == tray_message && !host->quitting) {
                auto button = l == WM_LBUTTONUP ? "leftClick" : l == WM_RBUTTONUP || l == WM_CONTEXTMENU ? "rightClick" : nullptr;
                if (button) {
                    const auto& action = host->tray.at(button);
                    if (action == "settings") host->open_settings();
                    else if (action == "menu") host->menu();
                }
                return 0;
            }
        } catch (const std::exception& error) {
            MessageBoxW(hwnd, wide(error.what()).c_str(), host->name.c_str(), MB_ICONERROR);
            return 0;
        }
        return DefWindowProcW(hwnd, event, w, l);
    }
};

int WINAPI wWinMain(HINSTANCE instance, HINSTANCE, PWSTR, int) {
    try {
        TrayHost host;
        return host.run(instance);
    } catch (const std::exception& error) {
        MessageBoxW(nullptr, wide(error.what()).c_str(), executable_path().stem().c_str(), MB_ICONERROR);
        return 1;
    }
}
