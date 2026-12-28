// SPDX-License-Identifier: GPL-3.0-only
// Extra functions for mods built by Windstrap. Windstrap defines WINDSTRAP and includes this
// file when a mod's source mentions WINDSTRAP, so the same source still builds in Windhawk:
//
//     #ifdef WINDSTRAP
//         Windstrap_OpenSettings();
//     #endif
#pragma once
#include <windows.h>

// Opens this mod's settings page. Works from tool mods and from mods running inside another
// process. Returns FALSE if the Windstrap app that contains the mod isn't running.
inline BOOL Windstrap_OpenSettings() {
    // The mod's DLL is stored in its app's folder, so its path identifies the app.
    WCHAR mod[2048], file[2048];
    HMODULE self;
    if (!GetModuleHandleExW(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,
            reinterpret_cast<LPCWSTR>(&Windstrap_OpenSettings), &self)) return FALSE;
    DWORD length = GetModuleFileNameW(self, file, ARRAYSIZE(file));
    if (!length || length == ARRAYSIZE(file)) return FALSE;
    length = GetLongPathNameW(file, mod, ARRAYSIZE(mod));
    if (!length || length >= ARRAYSIZE(mod)) return FALSE;

    // FNV-1a, matching module_key in Windstrap's host_ipc.hpp.
    UINT32 key = 2166136261u;
    for (const WCHAR* id = WH_MOD_ID; *id; ++id) key = (key ^ *id) * 16777619u;

    for (HWND app = nullptr; (app = FindWindowExW(nullptr, app, L"Windstrap.TrayHost", nullptr)) != nullptr;) {
        DWORD pid = 0;
        GetWindowThreadProcessId(app, &pid);
        HANDLE process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
        if (!process) continue;
        WCHAR image[2048];
        length = ARRAYSIZE(image);
        BOOL found = QueryFullProcessImageNameW(process, 0, image, &length);
        CloseHandle(process);
        if (!found) continue;
        length = GetLongPathNameW(image, file, ARRAYSIZE(file));
        if (!length || length >= ARRAYSIZE(file)) continue;
        while (length && file[length - 1] != L'\\') --length;
        if (!length || CompareStringOrdinal(file, length, mod, length, TRUE) != CSTR_EQUAL) continue;
        AllowSetForegroundWindow(pid);
        return PostMessageW(app, RegisterWindowMessageW(L"Windstrap.OpenSettings"), key, 0);
    }
    return FALSE;
}
