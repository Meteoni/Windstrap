// SPDX-License-Identifier: GPL-3.0-only
#include "../host_ipc.hpp"
#include "../process.hpp"
#include "../settings_model.hpp"
#include "../tray_model.hpp"
#include "../worker_preferences.hpp"
#include <shellapi.h>
#include <functional>
#include <utility>

using namespace kit;

struct TrayHost {
    struct Module {
        std::string id;
        std::wstring name;
        fs::path state;
        bool reload = false, enabled = true, stopping = false, restart = false;
        DWORD pid = 0;
        HWND host = nullptr;
        size_t index = 0;
        HANDLE wait = nullptr;
        Handle process, pipe;

        bool send(std::string_view line) const {
            DWORD written;
            return pipe && WriteFile(pipe.get(), line.data(), static_cast<DWORD>(line.size()), &written, nullptr) && written == line.size();
        }
        void report(std::string_view status, std::string_view detail = {}) const {
            save_json(state / L"controller.json", {{"state", status}, {"pid", pid}, {"enabled", enabled}, {"detail", detail}});
        }
        void log_error(std::string_view detail) const {
            if (read_worker_logging(state) == WorkerLogging::off) return;
            try {
                auto file = open_worker_log(state);
                append_worker_log(file.get(), detail);
            } catch (const std::exception&) {}
        }
    };

    fs::path folder = executable_directory();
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
    bool tray_registered = false, quitting = false;
    bool settings_closing = false, reopen_settings = false;
    std::vector<Module> modules;
    static constexpr UINT tray_message = WM_APP + 8;
    static constexpr UINT worker_exited_message = WM_APP + 10;
    static constexpr UINT settings_exited_message = WM_APP + 11;

    ~TrayHost() {
        if (settings_wait) UnregisterWaitEx(settings_wait, INVALID_HANDLE_VALUE);
        for (auto& module : modules) if (module.wait) UnregisterWaitEx(module.wait, INVALID_HANDLE_VALUE);
        job.reset();
        if (settings) WaitForSingleObject(settings.get(), INFINITE);
    }

    int run(HINSTANCE program) {
        instance.reset(CreateMutexW(nullptr, FALSE, (L"Local\\" + instance_key).c_str()));
        auto error = GetLastError();
        if (!instance) win_error("Create app instance mutex", error);
        if (error == ERROR_ALREADY_EXISTS) {
            for (int attempt = 0; attempt < 40; ++attempt) {
                if (auto existing = FindWindowW(host_window_class, instance_key.c_str())) {
                    DWORD pid;
                    GetWindowThreadProcessId(existing, &pid);
                    AllowSetForegroundWindow(pid);
                    PostMessageW(existing, open_settings_message, 0, 0);
                    return 0;
                }
                Sleep(25);
            }
            throw std::runtime_error("The app is starting or being rebuilt");
        }
        fs::create_directories(state);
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

        icon = LoadIconW(program, MAKEINTRESOURCEW(101));
        if (!icon) icon = LoadIconW(nullptr, IDI_APPLICATION);
        modules.reserve(catalog.at("modules").size());
        for (const auto& definition : catalog.at("modules")) {
            auto& module = modules.emplace_back();
            module.id = definition.at("id").get<std::string>();
            module.name = wide(definition.at("name").get<std::string>());
            module.reload = definition.value("reload", false);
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
            if (module.enabled) start(module);
            else module.report("stopped");
        }
        catalog = Json();
        notify(NIM_ADD);
        if (!tray_registered) open_settings();
        MSG event;
        while (GetMessageW(&event, nullptr, 0, 0) > 0) {
            TranslateMessage(&event);
            DispatchMessageW(&event);
        }
        return 0;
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

    void open_settings() {
        if (settings) {
            if (settings_closing || WaitForSingleObject(settings.get(), 0) != WAIT_TIMEOUT) {
                reopen_settings = true;
                return;
            }
            EnumWindows([](HWND candidate, LPARAM data) -> BOOL {
                DWORD pid;
                GetWindowThreadProcessId(candidate, &pid);
                if (pid != static_cast<DWORD>(data) || !GetPropW(candidate, settings_window_property)) return TRUE;
                AllowSetForegroundWindow(pid);
                PostMessageW(candidate, open_settings_message, 0, 0);
                return FALSE;
            }, settings_pid);
            return;
        }
        auto exe = app / (name + L".exe");
        auto command = quote(exe.wstring());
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
        try {
            SECURITY_ATTRIBUTES security{sizeof(security), nullptr, TRUE};
            HANDLE reader, writer;
            if (!CreatePipe(&reader, &writer, &security, 0)) win_error("Create worker command pipe");
            Handle input(reader), commands(writer);
            if (!SetHandleInformation(commands.get(), HANDLE_FLAG_INHERIT, 0)) win_error("Protect worker command pipe");
            auto output = inherited_file(L"NUL", GENERIC_WRITE, OPEN_EXISTING);
            save_json(module.state / L"status.json", {{"state", "starting"}});
            auto runtime = app / L"runtime";
            auto dll = app / L"modules" / (wide(module.id) + L".dll");
            auto child = launch(runtime / L"Worker.exe", {dll.wstring(), module.state.wstring()}, runtime,
                input.get(), output.get(), CREATE_NO_WINDOW | CREATE_SUSPENDED);
            Handle pending(child.hProcess), thread(child.hThread);
            module.pid = child.dwProcessId;
            if (!AssignProcessToJobObject(job.get(), pending.get()) || !RegisterWaitForSingleObject(&module.wait, pending.get(),
                [](void* data, BOOLEAN) {
                    auto& worker = *static_cast<Module*>(data);
                    PostMessageW(worker.host, worker_exited_message, worker.index, worker.pid);
                }, &module, INFINITE, WT_EXECUTEONLYONCE) || ResumeThread(thread.get()) == DWORD(-1)) {
                auto error = GetLastError();
                if (module.wait) UnregisterWaitEx(std::exchange(module.wait, nullptr), INVALID_HANDLE_VALUE);
                TerminateProcess(pending.get(), 1);
                win_error("Start supervised worker", error);
            }
            module.process = std::move(pending);
            module.pipe = std::move(commands);
            module.report("running");
        } catch (const std::exception& failure) {
            if (!module.process) module.pid = 0;
            module.log_error(failure.what());
            module.report(module.process ? "running" : "stopped", failure.what());
        }
    }

    void stop(Module& module, bool restart) {
        if (restart && !module.enabled) return;
        module.restart = restart;
        if (!module.process) {
            if (restart) { module.restart = false; start(module); }
            else module.report("stopped");
            return;
        }
        if (module.stopping) { module.report("stopping"); return; }
        module.stopping = true;
        module.send("stop\n");
        module.pipe.reset();
        SetTimer(window, module.index + 1, 6500, nullptr);
        module.report("stopping");
    }

    // Save the launch preference before changing the running worker.
    void set_enabled(Module& module, bool enabled) {
        if (module.enabled == enabled) return;
        auto preferences = read_worker_preferences(module.state);
        preferences["enabled"] = enabled;
        save_json(module.state / L"preferences.json", preferences);
        module.enabled = enabled;
        if (enabled) start(module);
        else stop(module, false);
    }

    void worker_exited(Module& module, DWORD pid) {
        if (!module.process || module.pid != pid) return;
        UnregisterWaitEx(std::exchange(module.wait, nullptr), INVALID_HANDLE_VALUE);
        KillTimer(window, module.index + 1);
        DWORD code = 1;
        GetExitCodeProcess(module.process.get(), &code);
        std::string detail = module.stopping ? "" : "Worker exited (" + std::to_string(code) + ")";
        bool failure_reported = false;
        if (!module.stopping) try {
            auto status = load_json(module.state / L"status.json");
            auto reason = status.value("detail", "");
            failure_reported = status.value("state", "") == "failed";
            if (!reason.empty()) detail += " · " + reason;
        } catch (...) {}
        if (!module.stopping && code && !failure_reported) module.log_error(detail);
        module.process.reset();
        module.pipe.reset();
        module.pid = 0;
        module.stopping = false;
        const bool restart = std::exchange(module.restart, false);
        if (!quitting && restart && module.enabled) start(module);
        else module.report("stopped", detail);
        if (quitting && std::ranges::none_of(modules, [](const auto& item) { return bool(item.process); })) DestroyWindow(window);
    }

    void quit() {
        if (std::exchange(quitting, true)) return;
        notify(NIM_DELETE);
        for (auto& module : modules) stop(module, false);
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
                auto module = std::ranges::find_if(modules, [&](const auto& worker) { return item.at("module") == worker.id; });
                if (module == modules.end()) continue;
                if (action == "restart") {
                    add(caption.empty() ? L"Restart " + module->name : caption,
                        [this, module] { stop(*module, true); }, module->enabled && !module->stopping);
                }
                else if (action == "toggle") {
                    add((module->enabled ? L"Disable " : L"Enable ") + (caption.empty() ? module->name : caption),
                        [this, module] { set_enabled(*module, !module->enabled); }, !module->stopping);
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
        if (data.cbData > 256 || quitting) return 0;
        auto action = static_cast<HostAction>(data.dwData);
        if (action == HostAction::quit || (action == HostAction::settings_closed && !tray_registered)) {
            PostMessageW(window, WM_CLOSE, 0, 0);
            return 1;
        }
        if (action == HostAction::settings_closed) { settings_closing = true; return 1; }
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
        if (space == body.npos) return 0;
        if (action == HostAction::logging) {
            auto mode = body.substr(space + 1);
            if (!parse_worker_logging(mode)) return 0;
            try {
                auto preferences = read_worker_preferences(module->state);
                preferences["logging"] = mode;
                save_json(module->state / L"preferences.json", preferences);
            }
            catch (const std::exception&) { return 0; }
            return !module->process || module->stopping || module->send("logging " + std::string(mode) + "\n") ? 1 : 2;
        }
        if (action != HostAction::apply) return 0;
        auto revision = body.substr(space + 1);
        if (revision.empty() || revision.find_first_not_of("{}-0123456789abcdefABCDEF") != revision.npos) return 0;
        if (!module->enabled) return 2;
        if (module->reload && !module->stopping && module->send("reload " + std::string(revision) + "\n")) return 1;
        stop(*module, true);
        return 3;
    }

    static LRESULT CALLBACK message(HWND hwnd, UINT event, WPARAM w, LPARAM l) {
        if (event == WM_NCCREATE) SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(reinterpret_cast<CREATESTRUCTW*>(l)->lpCreateParams));
        auto host = reinterpret_cast<TrayHost*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
        if (!host) return DefWindowProcW(hwnd, event, w, l);
        try {
            if (event == WM_DESTROY) { PostQuitMessage(0); return 0; }
            if (event == WM_CLOSE || (event == WM_ENDSESSION && w)) { host->quit(); return 0; }
            if (event == worker_exited_message && w < host->modules.size()) { host->worker_exited(host->modules[w], static_cast<DWORD>(l)); return 0; }
            if (event == settings_exited_message && host->settings_wait) {
                UnregisterWaitEx(std::exchange(host->settings_wait, nullptr), INVALID_HANDLE_VALUE);
                host->settings.reset();
                host->settings_closing = false;
                if (!host->quitting && std::exchange(host->reopen_settings, false)) host->open_settings();
                return 0;
            }
            if (event == WM_TIMER && w && w <= host->modules.size()) {
                KillTimer(hwnd, w);
                auto& module = host->modules[w - 1];
                if (module.stopping && module.process && TerminateProcess(module.process.get(), 1)) {
                    module.log_error("Worker did not stop within 6.5 seconds and was terminated.");
                }
                return 0;
            }
            if (event == WM_COPYDATA) return host->request(*reinterpret_cast<const COPYDATASTRUCT*>(l));
            if (event == open_settings_message && !host->quitting) { host->open_settings(); return 0; }
            if (event == host->explorer_restarted && !host->quitting) {
                host->notify(NIM_ADD);
                if (!host->tray_registered) host->open_settings();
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
