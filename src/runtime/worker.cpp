// SPDX-License-Identifier: GPL-3.0-only
#include "context.hpp"
#include "tray_menu.hpp"
#include <atomic>
#include <iostream>
#include <thread>

using namespace kit;

int wmain(int argc, wchar_t** argv) {
    if (argc != 3 && argc != 6) {
        fputs("Usage: Worker.exe <module.dll> <state directory> [<host window> <Settings menu label> <top|bottom>]\n", stderr);
        return 2;
    }
    ModContext context;
    context.directory = fs::absolute(argv[2]);
    auto report = [&](std::string_view state, std::string_view detail = {}, std::string_view revision = {}) {
        const bool error = state == "failed" || state == "reload-failed";
        if (context.log_enabled(error)) context.log(std::string("Worker ") + std::string(state) + " " + std::string(detail), error);
        save_json(context.directory / L"status.json", {{"state", state}, {"detail", detail}, {"revision", revision}, {"pid", GetCurrentProcessId()}});
    };
    try {
        fs::create_directories(context.directory);
        context.set_logging(read_worker_logging(context.directory));
        report("starting");
        if (!SetDefaultDllDirectories(LOAD_LIBRARY_SEARCH_SYSTEM32 | LOAD_LIBRARY_SEARCH_USER_DIRS)) {
            win_error("Set DLL search paths");
        }
        const auto runtime = executable_directory();
        if (!AddDllDirectory(runtime.c_str())) win_error("Add runtime directory");
        constexpr DWORD load_flags = LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32 |
                                     LOAD_LIBRARY_SEARCH_USER_DIRS;
        // An installed Windhawk engine can already have a DLL with this name loaded.
        // Bind the mod's imports to the private file through a scoped activation context.
        auto manifest = runtime / L"worker-imports.manifest";
        ACTCTXW binding{};
        binding.cbSize = sizeof(binding);
        binding.lpSource = manifest.c_str();
        HANDLE activation = CreateActCtxW(&binding);
        if (activation == INVALID_HANDLE_VALUE) win_error("Open worker import manifest");
        ULONG_PTR cookie;
        if (!ActivateActCtx(activation, &cookie)) win_error("Activate private Windhawk DLL binding");
        HMODULE compat = LoadLibraryExW((runtime / L"windhawk.dll").c_str(), nullptr, load_flags);
        if (!compat) win_error("Load compatibility DLL");
        const auto path = fs::absolute(argv[1]);
        HMODULE module = LoadLibraryExW(path.c_str(), nullptr, load_flags);
        DWORD load_error = GetLastError();
        DeactivateActCtx(0, cookie);
        ReleaseActCtx(activation);
        if (!module) win_error(("Load " + utf8(path.filename().wstring())).c_str(), load_error);
        auto slot = reinterpret_cast<void**>(GetProcAddress(module, "InternalWhModPtr"));
        auto init = reinterpret_cast<BOOL(*)()>(GetProcAddress(module, "_Z14WhTool_ModInitv"));
        auto after_init = reinterpret_cast<void(*)()>(GetProcAddress(module, "_Z19WhTool_ModAfterInitv"));
        auto before_uninit = reinterpret_cast<void(*)()>(GetProcAddress(module, "_Z22WhTool_ModBeforeUninitv"));
        auto uninit = reinterpret_cast<void(*)()>(GetProcAddress(module, "_Z16WhTool_ModUninitv"));
        auto settings_changed = reinterpret_cast<void(*)()>(GetProcAddress(module, "_Z25WhTool_ModSettingsChangedv"));
        auto settings_changed_reload = reinterpret_cast<void(*)(BOOL*)>(GetProcAddress(module, "_Z25WhTool_ModSettingsChangedPi"));
        auto entry = reinterpret_cast<void(*)()>(GetProcAddress(module, "_Z20WhTool_ModEntryPointv"));
        bool modern = GetProcAddress(module, "InternalWhToolModMarker") != nullptr;
        if (!slot || (!modern && !init) || (!modern && entry)) throw std::runtime_error("Expected Windhawk tool-mod exports");
        *slot = &context;
        if (argc == 6) {
            TrayMenu::attach(module, path.stem().wstring(), reinterpret_cast<HWND>(std::stoull(argv[3])), argv[4], argv[5] == std::wstring_view(L"top"));
        }

        auto read_settings = [&](std::string_view expected = {}) {
            auto snapshot = load_json(context.directory / L"settings.json");
            if (!snapshot.is_object() || snapshot.value("version", 0) != 1 || !snapshot.at("values").is_object()) {
                throw std::runtime_error("Invalid settings snapshot");
            }
            auto revision = snapshot.value("revision", "");
            if (!expected.empty() && revision != expected) throw std::runtime_error("Settings revision was superseded");
            std::lock_guard lock(context.mutex);
            context.settings = std::move(snapshot["values"]);
            return revision;
        };
        const auto startup_revision = read_settings();
        context.storage = load_json(context.directory / L"storage.json");
        if (init && !init()) throw std::runtime_error("WhTool_ModInit returned FALSE");
        if (after_init) after_init();

        // Prepare the main-thread queue before the controller can request shutdown.
        MSG message;
        PeekMessageW(&message, nullptr, 0, 0, PM_NOREMOVE);
        DWORD main_thread = GetCurrentThreadId();
        constexpr UINT stop_message = WM_QUIT;
        std::atomic_bool entry_returned = false, restart = false;
        auto command = [&](std::string_view line) {
            if (line == "stop") return false;
            if (line.starts_with("logging ")) {
                if (auto mode = parse_worker_logging(line.substr(8))) context.set_logging(*mode);
                return true;
            }
            if (line != "reload" && !line.starts_with("reload ")) return true;
            auto requested = line.size() > 7 ? line.substr(7) : std::string_view{};
            try {
                if (!settings_changed && !settings_changed_reload) {
                    report("restart-required", {}, requested);
                    return true;
                }
                auto revision = read_settings(requested);
                BOOL reload = FALSE;
                if (settings_changed_reload) settings_changed_reload(&reload);
                else settings_changed();
                if (reload) {
                    restart = true;
                    // The entry point might not return. The host waits this long too when it stops a worker.
                    std::thread([] { Sleep(6500); ExitProcess(worker_restart_code); }).detach();
                    return false;
                }
                report("reloaded", "Settings callback returned", revision);
            } catch (const std::exception& error) {
                report("reload-failed", error.what(), requested);
            }
            return true;
        };
        auto commands = [&] {
            try {
                auto input = GetStdHandle(STD_INPUT_HANDLE);
                if (entry && GetFileType(input) == FILE_TYPE_PIPE) {
                    // Poll the dedicated pipe so an entry point that returns on its own can join the reader.
                    bool listening = true;
                    std::string pending;
                    while (listening && !entry_returned) {
                        DWORD available;
                        if (!PeekNamedPipe(input, nullptr, 0, nullptr, &available, nullptr)) break;
                        if (!available) { Sleep(15); continue; }
                        char buffer[256];
                        DWORD count;
                        if (!ReadFile(input, buffer, (std::min)(available, DWORD(sizeof(buffer))), &count, nullptr)) break;
                        pending.append(buffer, count);
                        for (auto newline = pending.find('\n'); newline != pending.npos && !entry_returned; newline = pending.find('\n')) {
                            auto line = std::string_view(pending).substr(0, newline);
                            if (line.ends_with('\r')) line.remove_suffix(1);
                            listening = command(line);
                            pending.erase(0, newline + 1);
                            if (!listening) break;
                        }
                        if (pending.size() > 1024) throw std::runtime_error("Worker command exceeded its line limit");
                    }
                } else {
                    std::string line;
                    while (!entry_returned && std::getline(std::cin, line) && command(line)) {}
                }
            } catch (const std::exception& error) {
                context.log(error.what(), true);
            }
            if (entry) PostThreadMessageW(main_thread, stop_message, 0, 0);
        };

        report("ready", modern ? "header lifecycle" : "legacy lifecycle", startup_revision);
        if (entry) {
            if (GetFileType(GetStdHandle(STD_INPUT_HANDLE)) == FILE_TYPE_CHAR) {
                throw std::runtime_error("Modern tool workers require a command pipe or redirected input");
            }
            std::thread controller(commands);
            entry();
            entry_returned = true;
            controller.join();
        } else {
            commands();
        }
        if (before_uninit) before_uninit();
        if (uninit) uninit();
        report("stopped");
        // Keep the DLL and its context live until the process tears down every thread.
        ExitProcess(restart ? worker_restart_code : 0);
    } catch (const std::exception& error) {
        try { report("failed", error.what()); }
        catch (...) { context.log(error.what(), true); }
        ExitProcess(1);
    }
}
