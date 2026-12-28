// SPDX-License-Identifier: GPL-3.0-only
// Comes with ModHost.exe. Windows runs a DLL's startup code before the engine enters the process, so this can prepare
// the engine and the mod as they load, without changing either of them.
#include "tray_menu.hpp"
#include "../worker_preferences.hpp"
#include <shellapi.h>
#include <winternl.h>

using namespace kit;

static fs::path state, engine;
static std::wstring library, label;
static HWND host;
static bool at_top = false;

__declspec(dllexport) int mod_not_loaded() { return mod_not_loaded_code; }

// The engine only writes to the debug output while logging is on, so quiet mods never create a log.
static void WINAPI write_log(PCWSTR text) {
    OutputDebugStringW(text);
    try {
        static const Handle file = open_worker_log(state);
        std::wstring_view line(text);
        while (line.ends_with(L'\n')) line.remove_suffix(1);
        append_worker_log(file.get(), utf8(line));
    } catch (const std::exception&) {}
}

static bool same_path(std::wstring_view first, std::wstring_view second) {
    return CompareStringOrdinal(first.data(), static_cast<int>(first.size()), second.data(), static_cast<int>(second.size()), TRUE) == CSTR_EQUAL;
}

struct LoadedLibrary {
    ULONG flags;
    const UNICODE_STRING *path, *name;
    HMODULE image;
    ULONG size;
};

// Windows calls this once it has bound a library's imports and before the library's own code runs.
static void CALLBACK library_loaded(ULONG reason, const LoadedLibrary* loaded, void*) {
    constexpr ULONG is_loaded = 1;
    if (reason != is_loaded) return;
    auto text = [](const UNICODE_STRING& value) { return std::wstring_view(value.Buffer, value.Length / sizeof(wchar_t)); };
    try {
        if (same_path(text(*loaded->path), engine.native())) redirect_import(loaded->image, "OutputDebugStringW", reinterpret_cast<void*>(write_log));
        else if (host && same_path(text(*loaded->name), library)) TrayMenu::attach(loaded->image, state.filename().native(), host, label, at_top);
    } catch (const std::exception& error) { OutputDebugStringA(error.what()); }
}

// ModHost.exe -windhawk-tool-mod <id> -tool-mod <id> <state directory> <mod library> [<host window> <Settings label> <top|bottom>]
BOOL WINAPI DllMain(HINSTANCE self, DWORD reason, void*) {
    if (reason != DLL_PROCESS_ATTACH) return TRUE;
    int count = 0;
    auto arguments = CommandLineToArgvW(GetCommandLineW(), &count);
    if (!arguments || count < 7) return TRUE;
    state = arguments[5];
    library = arguments[6];
    if (count == 10) {
        host = reinterpret_cast<HWND>(std::stoull(arguments[7]));
        label = arguments[8];
        at_top = arguments[9] == std::wstring_view(L"top");
    }
    LocalFree(arguments);
    wchar_t path[32768];
    GetModuleFileNameW(self, path, ARRAYSIZE(path));
    engine = (fs::path(path).parent_path().parent_path() / engine_folder / L"64/windhawk.dll").make_preferred();
    using Register = NTSTATUS(NTAPI*)(ULONG, decltype(&library_loaded), void*, void**);
    static void* cookie;
    if (auto watch = reinterpret_cast<Register>(GetProcAddress(GetModuleHandleW(L"ntdll.dll"), "LdrRegisterDllNotification"))) {
        watch(0, library_loaded, nullptr, &cookie);
    }
    return TRUE;
}
