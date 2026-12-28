// SPDX-License-Identifier: GPL-3.0-only
#include "../host_ipc.hpp"
#include "../process.hpp"
#include "../settings_model.hpp"
#include "../tray_model.hpp"
#include "../worker_preferences.hpp"
#include "engine_session.hpp"
#include <shellapi.h>
#include <winevt.h>
#include <functional>
#include <optional>
#include <utility>

using namespace kit;

struct TrayHost {
    struct Module {
        std::string id;
        std::wstring name;
        fs::path state;
        bool own_process = false, injected = false; // A module can do both: run in its own process and load into other programs.
        bool enabled = true, stopping = false, restart = false;
        DWORD pid = 0;
        HWND host = nullptr;
        size_t index = 0;
        ULONGLONG applied = 0; // When its settings last changed.
        std::string problem;   // Why it could not be installed.
        HANDLE wait = nullptr;
        Handle process;
        EngineSession::Target target;
        void report(std::string_view status, std::string_view detail = {}) const {
            // This is only what Settings shows, so go on without it, for example when the disk is full.
            try { save_json(state / L"controller.json", {{"state", status}, {"pid", pid}, {"enabled", enabled}, {"detail", detail}}); }
            catch (const std::exception&) {}
        }
        void log_error(std::string_view detail) const {
            if (logging_mode(read_worker_preferences(state)) == "off") return;
            try {
                auto file = open_worker_log(state);
                append_worker_log(file.get(), detail);
            } catch (const std::exception&) {}
        }
    };

    fs::path folder = fs::canonical(executable_directory()); // The engine compares full paths.
    fs::path app = folder / L"app";
    fs::path state = folder / L"data";
    Json catalog = load_json(app / L"resources/app-catalog.json");
    std::wstring instance_key = portable_host_key(folder);
    std::wstring name = wide(catalog.at("name").get<std::string>());
    Json tray = tray_definition(catalog, catalog.at("modules"));
    HWND window = nullptr;
    Handle instance, job, settings;
    HANDLE settings_wait = nullptr;
    DWORD settings_pid = 0;
    HICON icon = nullptr;
    UINT explorer_restarted = RegisterWindowMessageW(L"TaskbarCreated");
    UINT open_page = RegisterWindowMessageW(open_settings_name);
    UINT module_icon_changed = RegisterWindowMessageW(module_icon_name);
    bool tray_registered = false, quitting = false;
    bool tray_only = wcsstr(GetCommandLineW(), L" -tray-only"); // Started when the user signed in.
    bool settings_closing = false, reopen_settings = false;
    uint32_t requested_page = 0;
    std::vector<Module> modules;
    Json groups = Json::array();
    std::unique_ptr<EngineSession> engine;
    bool engine_paused = false;
    ULONGLONG last_crash = 0;
    EVT_HANDLE crashes = nullptr;
    // The module whose tray menu holds the Settings item, if the author chose one.
    Module* icon_module = nullptr;
    bool module_icon = false, waiting_for_icon = false;
    static constexpr UINT tray_message = WM_APP + 8;
    static constexpr UINT process_exited_message = WM_APP + 10;
    static constexpr UINT settings_exited_message = WM_APP + 11;
    static constexpr UINT explorer_crashed_message = WM_APP + 12;
    static constexpr UINT_PTR icon_timer = 0x10000;

    ~TrayHost() {
        if (crashes) EvtClose(crashes);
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
        if (!instance || error == ERROR_ALREADY_EXISTS) {
            if (tray_only) return 0;
            for (int attempt = 0; attempt < 40; ++attempt) {
                if (auto existing = FindWindowW(host_window_class, instance_key.c_str())) {
                    DWORD pid;
                    GetWindowThreadProcessId(existing, &pid);
                    AllowSetForegroundWindow(pid);
                    PostMessageW(existing, open_page, 0, 0);
                    return 0;
                }
                Sleep(25);
            }
            throw std::runtime_error("The app is starting or being rebuilt");
        }
        try {
            fs::create_directories(state);
            save_json(state / L"host.json", load_host_state());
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

        // Let the tray menu follow the dark theme. Windhawk uses the same undocumented function, SetPreferredAppMode(AllowDark).
        if (auto theme = LoadLibraryExW(L"uxtheme.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32)) {
            if (auto set_mode = reinterpret_cast<int(WINAPI*)(int)>(GetProcAddress(theme, MAKEINTRESOURCEA(135)))) set_mode(1);
        }
        icon = LoadIconW(program, MAKEINTRESOURCEW(101));
        if (!icon) icon = LoadIconW(nullptr, IDI_APPLICATION);
        // Mods in ordinary processes must still reach an app that runs as administrator.
        ChangeWindowMessageFilterEx(window, open_page, MSGFLT_ALLOW, nullptr);
        ChangeWindowMessageFilterEx(window, explorer_restarted, MSGFLT_ALLOW, nullptr);
        engine_paused = load_host_state().value("enginePaused", false);
        std::string engine_error;
        try { engine = std::make_unique<EngineSession>(app, state); }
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
            const auto preferences = read_worker_preferences(module.state);
            module.enabled = !preferences.contains("enabled") || preferences["enabled"] != false;
            const auto path = module.state / L"settings.json";
            try {
                auto stored = load_json(path, {{"version", 1}, {"values", Json::object()}});
                if (stored.value("version", 0) != 1 || !stored.at("values").is_object()) throw std::runtime_error("Invalid settings snapshot");
                if (!stored.value("sparse", false)) {
                    auto defaults = merge_defaults(setting_defaults(definition.at("schema")), definition.value("defaults", Json::object()));
                    auto draft = merge_defaults(defaults, stored.value("draft", Json::object()));
                    Json values = Json::object();
                    flatten_values(draft, values);
                    if (!fs::exists(path) || values != stored["values"]) {
                        save_json(path, {{"version", 1}, {"values", values}, {"draft", draft}, {"yaml", stored.value("yaml", "")}});
                    }
                }
            } catch (const std::exception&) {} // Leave a damaged snapshot available for repair in Settings.
            if (module.id == tray.value("settingsIn", "")) icon_module = &module;
            if (engine) try {
                module.target = engine->install(app / L"modules", definition);
                engine_files.merge(std::set(module.target.files));
            } catch (const std::exception& failure) { module.problem = failure.what(); }
            if (engine && module.own_process) try { engine->adopt_storage(module.id, module.state); }
            catch (const std::exception& failure) { module.log_error(failure.what()); } // The mod starts without its earlier data.
        }
        groups = catalog.value("groups", Json::array());
        catalog = Json();
        if (engine) {
            engine->clean(engine_files);
            watch_explorer();
        }
        apply_engine(engine_error);
        start_processes();
        update_icon(true);
        MSG event;
        while (GetMessageW(&event, nullptr, 0, 0) > 0) {
            TranslateMessage(&event);
            DispatchMessageW(&event);
        }
        return 0;
    }

    Json load_host_state() const {
        try {
            auto stored = load_json(state / L"host.json");
            if (stored.is_object()) return stored;
        } catch (const std::exception&) {}
        return Json::object();
    }

    bool paused(const Module& module) const { return engine_paused && module.injected; }

    // Bring the engine and its reported state in line with the saved settings of every module.
    void apply_engine(std::string error = {}, Module* changed = nullptr) {
        if (!engine && error.empty()) error = "The Windhawk engine could not start";
        std::set<std::wstring> wanted, off;
        bool critical = false;
        for (auto& module : modules) {
            std::string detail = error.empty() ? module.problem : error;
            const bool active = module.enabled && !module.stopping && !paused(module) && module.problem.empty();
            if (engine && detail.empty() && (!changed || changed == &module)) try {
                // Settings that can't be used mustn't keep a module from being turned off.
                const auto values = active ? load_json(module.state / L"settings.json").at("values") : module.target.values;
                engine->configure(module.id, module.target, read_worker_preferences(module.state), values, active);
            } catch (const std::exception& failure) { detail = failure.what(); }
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
                else if (!module.process && (!detail.empty() || !active)) module.report("stopped", detail);
            } else if (!detail.empty()) module.report("stopped", detail);
            else module.report(module.stopping ? "stopping" : active ? "running" : "stopped", module.enabled && engine_paused ? "Paused" : "");
            if (changed == &module && !detail.empty()) error = detail;
        }
        // Reach the programs of modules that are off as well, so that turning them on doesn't take a new session.
        if (!wanted.empty()) wanted.merge(off);
        if (engine) try { engine->follow(wanted, critical); }
        catch (const std::exception& failure) {
            error = failure.what();
            for (auto& module : modules) if (module.enabled) module.report("stopped", error);
        }
        if (!quitting) save_json(state / L"host.json", {{"enginePaused", engine_paused}});
        if (changed && !error.empty()) throw std::runtime_error(error);
    }

    // Windhawk's crash monitor watches the same event: an application error in explorer.exe.
    void watch_explorer() {
        crashes = EvtSubscribe(nullptr, nullptr, L"Application",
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
    }

    // Use the module's own icon when it has one in the tray, and Windstrap's icon otherwise.
    void update_icon(bool allow_delay = false) {
        KillTimer(window, icon_timer);
        waiting_for_icon = false;
        if (module_icon) {
            if (tray_registered) notify(NIM_DELETE);
            return;
        }
        if (allow_delay && icon_module && icon_module->enabled) {
            waiting_for_icon = true;
            SetTimer(window, icon_timer, 5000, nullptr);
            return;
        }
        if (!tray_registered) notify(NIM_ADD);
        if (tray_registered) return;
        if (tray_only) SetTimer(window, icon_timer, 5000, nullptr); // The taskbar may not be ready yet.
        else open_settings();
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
    }

    void open_settings(uint32_t page = 0) {
        if (settings) {
            requested_page = page;
            if (settings_closing || WaitForSingleObject(settings.get(), 0) != WAIT_TIMEOUT) {
                reopen_settings = true;
                return;
            }
            EnumWindows([](HWND candidate, LPARAM data) -> BOOL {
                DWORD pid;
                GetWindowThreadProcessId(candidate, &pid);
                auto host = reinterpret_cast<const TrayHost*>(data);
                if (pid != host->settings_pid || !GetPropW(candidate, settings_window_property)) return TRUE;
                AllowSetForegroundWindow(pid);
                PostMessageW(candidate, open_settings_message, host->requested_page, 0);
                return FALSE;
            }, reinterpret_cast<LPARAM>(this));
            return;
        }
        auto exe = app / (name + L".exe");
        auto command = quote(exe.wstring()) + L" --page " + std::to_wstring(page);
        STARTUPINFOW startup{sizeof(startup)};
        PROCESS_INFORMATION child{};
        if (!CreateProcessW(exe.c_str(), command.data(), nullptr, nullptr, FALSE, CREATE_SUSPENDED, nullptr, app.c_str(), &startup, &child)) {
            win_error("Open Settings");
        }
        Handle process(child.hProcess), thread(child.hThread);
        if (!AssignProcessToJobObject(job.get(), process.get()) || !RegisterWaitForSingleObject(&settings_wait, process.get(),
            [](void* data, BOOLEAN) { PostMessageW(static_cast<TrayHost*>(data)->window, settings_exited_message, 0, 0); },
            this, INFINITE, WT_EXECUTEONLYONCE) || ResumeThread(thread.get()) == DWORD(-1)) {
            auto error = GetLastError();
            if (settings_wait) UnregisterWaitEx(std::exchange(settings_wait, nullptr), INVALID_HANDLE_VALUE);
            TerminateProcess(process.get(), 1);
            win_error("Start Settings", error);
        }
        settings_pid = child.dwProcessId;
        settings = std::move(process);
        AllowSetForegroundWindow(settings_pid);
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
        module.stopping = false;
        if (!module.own_process) { apply_engine({}, &module); return; }
        try { apply_engine({}, &module); }
        catch (const std::exception&) { return; } // Already reported.
        launch(module);
    }

    void launch(Module& module) {
        if (paused(module)) { module.report("stopped", "Paused"); return; }
        try {
            std::vector<std::wstring> menu;
            if (&module == icon_module) {
                auto label = tray.value("settingsLabel", "");
                menu = {std::to_wstring(reinterpret_cast<ULONG_PTR>(window)), label.empty() ? name + L" settings" : wide(label), wide(tray.value("settingsAt", "bottom"))};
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
            module.report("running");
        } catch (const std::exception& failure) {
            if (!module.process) module.pid = 0;
            module.log_error(failure.what());
            module.report(module.process ? "running" : "stopped", failure.what());
        }
    }
    void start_processes() {
        if (!engine) return;
        for (auto& module : modules) {
            if (module.own_process && module.enabled && !module.process && !module.stopping && module.problem.empty()) launch(module);
        }
    }

    // The engine unloads a mod that is turned off, which ends its process. The timer ends one that doesn't respond.
    void expect_exit(Module& module) {
        if (!module.stopping) SetTimer(window, module.index + 1, 6500, nullptr);
        module.stopping = true;
        module.report("stopping");
    }

    void stop(Module& module, bool restart) {
        if (restart && !module.enabled) return;
        if (!module.process) {
            if (restart && !module.injected) { start(module); return; }
            // Unload first. The timer loads the module again once its hooks are gone.
            module.stopping = restart;
            apply_engine({}, &module);
            if (restart) SetTimer(window, module.index + 1, 1500, nullptr);
            return;
        }
        module.restart = restart;
        expect_exit(module);
        apply_engine({}, &module);
    }

    // Save the launch preference before changing the running module.
    void set_enabled(Module& module, bool enabled) {
        if (module.enabled == enabled) return;
        auto preferences = read_worker_preferences(module.state);
        preferences["enabled"] = enabled;
        save_json(module.state / L"preferences.json", preferences);
        module.enabled = enabled;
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
        const std::string detail = module.stopping ? paused(module) ? "Paused" : "" : code == mod_not_loaded_code ? "The module could not be loaded"
            : "The module exited (" + std::to_string(code) + ")";
        if (!module.stopping && code) module.log_error(detail);
        module.process.reset();
        module.pid = 0;
        module.stopping = false;
        module.applied = 0;
        const bool restart = std::exchange(module.restart, false) && !quitting && module.enabled;
        if (restart && module.injected) {
            // Give the other programs time to unload it too.
            module.stopping = true;
            module.report("stopping");
            SetTimer(window, module.index + 1, 1500, nullptr);
        } else if (restart) start(module);
        else module.report("stopped", detail);
        if (&module == icon_module && !quitting) {
            module_icon = false;
            update_icon(restart);
        }
        if (quitting && std::ranges::none_of(modules, [](const auto& item) { return bool(item.process); })) DestroyWindow(window);
    }

    void quit() {
        if (std::exchange(quitting, true)) return;
        notify(NIM_DELETE);
        for (auto& module : modules) if (module.process) expect_exit(module);
        apply_engine();
        if (std::ranges::none_of(modules, [](const auto& module) { return bool(module.process); })) DestroyWindow(window);
    }

    void menu() {
        if (tray.at("items").empty()) return;
        auto popup = CreatePopupMenu();
        if (!popup) return;
        std::vector<std::function<void()>> actions;
        auto add = [&](std::wstring caption, auto action, bool enabled = true) {
            for (size_t at = 0; (at = caption.find(L'&', at)) != caption.npos; at += 2) caption.insert(at, 1, L'&');
            actions.emplace_back(std::move(action));
            AppendMenuW(popup, MF_STRING | (enabled ? MF_ENABLED : MF_GRAYED), actions.size(), caption.c_str());
        };
        for (const auto& item : tray.at("items")) {
            auto action = item.at("action").get<std::string>();
            auto caption = wide(item.value("label", ""));
            if (action == "separator") AppendMenuW(popup, MF_SEPARATOR, 0, nullptr);
            else if (action == "settings") add(caption.empty() ? L"Settings" : caption, [this] { open_settings(); });
            else if (action == "quit") add(caption.empty() ? L"Quit" : caption, [this] { quit(); });
            else {
                const auto id = item.at("module").get<std::string>();
                const auto chosen = targets(id);
                if (chosen.empty()) continue;
                if (caption.empty()) caption = (action == "restart" ? L"Restart " : L"") + caption_for(id);
                const bool enabled = std::ranges::any_of(chosen, [](auto module) { return module->enabled; });
                const bool settled = std::ranges::none_of(chosen, [](auto module) { return module->stopping; });
                if (action == "restart") {
                    add(caption, [this, chosen] { for (auto module : chosen) stop(*module, true); }, enabled && settled);
                } else if (action == "toggle") {
                    add((enabled ? L"Disable " : L"Enable ") + caption,
                        [this, chosen, enabled] { for (auto module : chosen) set_enabled(*module, !enabled); }, settled);
                }
            }
        }
        POINT cursor;
        GetCursorPos(&cursor);
        SetForegroundWindow(window);
        auto command = TrackPopupMenu(popup, TPM_RETURNCMD | TPM_RIGHTBUTTON, cursor.x, cursor.y, 0, window, nullptr);
        DestroyMenu(popup);
        PostMessageW(window, WM_NULL, 0, 0);
        if (command && command <= actions.size()) actions[command - 1]();
    }

    LRESULT request(const COPYDATASTRUCT& data) {
        if (data.cbData > 65536 || quitting) return 0;
        auto action = static_cast<HostAction>(data.dwData);
        if (action == HostAction::quit || (action == HostAction::settings_closed && !tray_registered && !module_icon && !waiting_for_icon)) {
            PostMessageW(window, WM_CLOSE, 0, 0);
            return 1;
        }
        if (action == HostAction::settings_closed) { settings_closing = true; return 1; }
        if (action == HostAction::resume_engine) {
            engine_paused = false;
            last_crash = 0;
            apply_engine();
            start_processes();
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
            if (!module->enabled || module->stopping) return 0;
            stop(*module, true);
            return 1;
        }
        if (space == body.npos && action != HostAction::apply) return 0;
        if (action == HostAction::logging) {
            auto mode = body.substr(space + 1);
            if (mode != "off" && mode != "mod" && mode != "detailed") return 0;
            try {
                auto preferences = read_worker_preferences(module->state);
                preferences["logging"] = mode;
                save_json(module->state / L"preferences.json", preferences);
            } catch (const std::exception&) { return 0; }
            try { apply_engine({}, &*module); }
            catch (const std::exception&) {} // Saved, and the module's status says what is wrong.
            return 1;
        }
        if (action == HostAction::processes) {
            // Which other processes a module may enter. Only the options named in the request change.
            if (!module->injected) return 0;
            try {
                auto lists = Json::parse(body.substr(space + 1));
                auto preferences = read_worker_preferences(module->state);
                for (auto key : {"include", "exclude", "customOnly", "criticalPatterns"}) if (lists.contains(key)) preferences[key] = lists[key];
                save_json(module->state / L"preferences.json", preferences);
            } catch (const std::exception&) { return 0; }
            try { apply_engine({}, &*module); }
            catch (const std::exception&) {}
            return 1;
        }
        if (action != HostAction::apply) return 0;
        module->applied = GetTickCount64();
        try { apply_engine({}, &*module); }
        catch (const std::exception&) { return 4; }
        return module->enabled ? 5 : 2;
    }

    static LRESULT CALLBACK message(HWND hwnd, UINT event, WPARAM w, LPARAM l) {
        if (event == WM_NCCREATE) SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(reinterpret_cast<CREATESTRUCTW*>(l)->lpCreateParams));
        auto host = reinterpret_cast<TrayHost*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
        if (!host) return DefWindowProcW(hwnd, event, w, l);
        try {
            if (event == WM_DESTROY) { PostQuitMessage(0); return 0; }
            if (event == WM_CLOSE || (event == WM_ENDSESSION && w)) { host->quit(); return 0; }
            if (event == process_exited_message && w < host->modules.size()) { host->process_exited(host->modules[w], static_cast<DWORD>(l)); return 0; }
            if (event == settings_exited_message && host->settings_wait) {
                UnregisterWaitEx(std::exchange(host->settings_wait, nullptr), INVALID_HANDLE_VALUE);
                host->settings.reset();
                host->settings_closing = false;
                if (!host->quitting && std::exchange(host->reopen_settings, false)) host->open_settings(host->requested_page);
                return 0;
            }
            if (event == WM_TIMER && w && w <= host->modules.size()) {
                KillTimer(hwnd, w);
                auto& module = host->modules[w - 1];
                if (!module.process) { if (!host->quitting) host->start(module); }
                else if (module.stopping && TerminateProcess(module.process.get(), 1)) {
                    module.log_error("The module did not stop within 6.5 seconds and was terminated.");
                }
                return 0;
            }
            if (event == WM_TIMER && w == icon_timer) { host->update_icon(); return 0; }
            if (event == explorer_crashed_message && !host->quitting) { host->explorer_crashed(); return 0; }
            if (event == host->open_page && !host->quitting) { host->open_settings(static_cast<uint32_t>(w)); return 0; }
            if (event == host->module_icon_changed && !host->quitting) {
                if (!host->icon_module || module_key(wide(host->icon_module->id)) != w) return 0;
                // Give a module that is updating its icon a moment to add it again.
                host->module_icon = l && host->icon_module->process;
                host->update_icon(true);
                return 0;
            }
            if (event == WM_COPYDATA) return host->request(*reinterpret_cast<const COPYDATASTRUCT*>(l));
            if (event == host->explorer_restarted && !host->quitting) {
                host->tray_registered = host->module_icon = false;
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
        MessageBoxW(nullptr, wide(error.what()).c_str(), L"Windstrap", MB_ICONERROR);
        return 1;
    }
}
