// SPDX-License-Identifier: GPL-3.0-only
// ==WindhawkMod==
// @id              tray-menu
// @name            Tray Menu Test
// @description     Shows a tray icon with its own menu.
// @version         1.0
// @include         windhawk-mod.exe
// @architecture    x86-64
// @compilerOptions -lshell32 -luser32
// ==/WindhawkMod==

// ==WindhawkModSettings==
/*
- Style: returned
  $name: Menu style
  $description: How the menu reports the chosen item
  $options:
    - returned: Return value
    - command: WM_COMMAND
- Hidden: false
  $name: Hide the tray icon
- Restart: false
  $name: Restart when settings change
*/
// ==/WindhawkModSettings==

#include <windhawk_tool_mod.h>
#include <shellapi.h>

static constexpr UINT icon_message = WM_APP + 1, update_message = WM_APP + 2;
static HWND window;
static HANDLE thread;

static void Choose(UINT command) {
    Wh_Log(L"chose %u", command);
    if (command != 2) return;
#ifdef WINDSTRAP
    Wh_Log(L"opened settings: %d", Windstrap_OpenSettings());
#else
    Wh_Log(L"built for Windhawk");
#endif
}

static void ShowIcon(bool add) {
    NOTIFYICONDATAW data{sizeof(data)};
    data.hWnd = window;
    data.uID = 7;
    data.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP;
    data.uCallbackMessage = icon_message;
    data.hIcon = LoadIconW(nullptr, IDI_INFORMATION);
    lstrcpyW(data.szTip, L"Tray Menu Test");
    Wh_Log(L"icon %d: %d", add, Shell_NotifyIconW(add ? NIM_ADD : NIM_DELETE, &data));
}

static LRESULT CALLBACK WindowProc(HWND hwnd, UINT message, WPARAM w, LPARAM l) {
    if (message == icon_message && l == WM_RBUTTONUP) {
        auto style = Wh_GetStringSetting(L"Style");
        const bool returned = lstrcmpW(style, L"returned") == 0;
        Wh_FreeStringSetting(style);
        HMENU menu = CreatePopupMenu();
        AppendMenuW(menu, MF_STRING, 1, L"Say &hello");
        AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
        AppendMenuW(menu, MF_STRING, 2, L"Mod settings\tF2");
        POINT cursor;
        GetCursorPos(&cursor);
        SetForegroundWindow(hwnd);
        UINT command = returned ? TrackPopupMenuEx(menu, TPM_RETURNCMD | TPM_NONOTIFY, cursor.x, cursor.y, hwnd, nullptr)
            : TrackPopupMenu(menu, 0, cursor.x, cursor.y, 0, hwnd, nullptr);
        if (returned) Choose(command);
        DestroyMenu(menu);
        return 0;
    }
    if (message == WM_COMMAND) { Choose(LOWORD(w)); return 0; }
    if (message == update_message) { ShowIcon(!Wh_GetIntSetting(L"Hidden")); return 0; }
    if (message == WM_DESTROY) { ShowIcon(false); PostQuitMessage(0); return 0; }
    return DefWindowProcW(hwnd, message, w, l);
}

static DWORD WINAPI WindowThread(LPVOID) {
    WNDCLASSW windowClass{};
    windowClass.lpfnWndProc = WindowProc;
    windowClass.lpszClassName = L"WindstrapTrayMenuTest";
    RegisterClassW(&windowClass);
    window = CreateWindowW(windowClass.lpszClassName, L"", WS_POPUP, 0, 0, 0, 0, nullptr, nullptr, nullptr, nullptr);
    SendMessageW(window, update_message, 0, 0);
    MSG message;
    while (GetMessageW(&message, nullptr, 0, 0) > 0) DispatchMessageW(&message);
    return 0;
}

BOOL WhTool_ModInit() {
    thread = CreateThread(nullptr, 0, WindowThread, nullptr, 0, nullptr);
    return TRUE;
}
void WhTool_ModSettingsChanged(BOOL* bReload) {
    Wh_Log(L"settings changed");
    *bReload = Wh_GetIntSetting(L"Restart");
    PostMessageW(window, update_message, 0, 0);
}
void WhTool_ModUninit() {
    PostMessageW(window, WM_CLOSE, 0, 0);
    WaitForSingleObject(thread, 3000);
}