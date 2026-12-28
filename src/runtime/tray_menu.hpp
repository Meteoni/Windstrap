// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "../host_ipc.hpp"
#include <shellapi.h>
#include <algorithm>
#include <atomic>
#include <mutex>
#include <set>
#include <vector>

namespace kit {
// Point one of a loaded library's imports at another function.
inline void redirect_import(HMODULE image, std::string_view name, void* replacement) {
    auto base = reinterpret_cast<BYTE*>(image);
    auto headers = reinterpret_cast<IMAGE_NT_HEADERS*>(base + reinterpret_cast<IMAGE_DOS_HEADER*>(base)->e_lfanew);
    auto imports = headers->OptionalHeader.DataDirectory[IMAGE_DIRECTORY_ENTRY_IMPORT].VirtualAddress;
    if (!imports) return;
    for (auto library = reinterpret_cast<IMAGE_IMPORT_DESCRIPTOR*>(base + imports); library->Name; ++library) {
        auto symbol = reinterpret_cast<IMAGE_THUNK_DATA*>(base + (library->OriginalFirstThunk ? library->OriginalFirstThunk : library->FirstThunk));
        auto address = reinterpret_cast<IMAGE_THUNK_DATA*>(base + library->FirstThunk);
        for (; symbol->u1.AddressOfData; ++symbol, ++address) {
            if (IMAGE_SNAP_BY_ORDINAL(symbol->u1.Ordinal) ||
                name != reinterpret_cast<IMAGE_IMPORT_BY_NAME*>(base + symbol->u1.AddressOfData)->Name) continue;
            DWORD protection;
            if (!VirtualProtect(&address->u1.Function, sizeof(void*), PAGE_READWRITE, &protection)) win_error("Redirect a library import");
            address->u1.Function = reinterpret_cast<ULONG_PTR>(replacement);
            VirtualProtect(&address->u1.Function, sizeof(void*), protection, &protection);
        }
    }
}

// Adds a Settings item to the menu a module opens from its own tray icon. Only the module's
// imports are redirected, so its code and the rest of the process are unaffected.
class TrayMenu {
    struct Icon {
        HWND window;
        UINT id;
        GUID guid;
        UINT callback;
        bool hidden;
    };
    static inline HWND host;
    static inline std::wstring label;
    static inline bool at_top = false;
    static inline WPARAM module;
    static inline UINT open_message, icon_message;
    static inline std::mutex mutex;
    static inline std::vector<Icon> icons;
    static inline std::set<DWORD> watched_threads;
    static inline std::atomic<ULONGLONG> last_click{0};

    static void note_message(HWND window, UINT message, LPARAM event) {
        // Hovering also reports to the icon's window.
        if (message < WM_USER || LOWORD(event) == WM_MOUSEMOVE) return;
        std::lock_guard lock(mutex);
        for (const auto& icon : icons) {
            if (icon.window == window && icon.callback == message) last_click = GetTickCount64();
        }
    }
    static LRESULT CALLBACK sent(int code, WPARAM w, LPARAM l) {
        auto message = reinterpret_cast<const CWPSTRUCT*>(l);
        if (code == HC_ACTION) note_message(message->hwnd, message->message, message->lParam);
        return CallNextHookEx(nullptr, code, w, l);
    }
    static LRESULT CALLBACK posted(int code, WPARAM w, LPARAM l) {
        auto message = reinterpret_cast<const MSG*>(l);
        if (code == HC_ACTION && w == PM_REMOVE) note_message(message->hwnd, message->message, message->lParam);
        return CallNextHookEx(nullptr, code, w, l);
    }

    static BOOL WINAPI notify_icon(DWORD action, NOTIFYICONDATAW* data) {
        BOOL result = Shell_NotifyIconW(action, data);
        DWORD error = GetLastError();
        if (result && data && (action == NIM_ADD || action == NIM_MODIFY || action == NIM_DELETE)) {
            std::lock_guard lock(mutex);
            const GUID guid = data->uFlags & NIF_GUID ? data->guidItem : GUID{};
            auto icon = std::ranges::find_if(icons, [&](const Icon& known) {
                return data->uFlags & NIF_GUID ? !memcmp(&known.guid, &guid, sizeof(guid))
                    : known.window == data->hWnd && known.id == data->uID;
            });
            if (action == NIM_DELETE) {
                if (icon != icons.end()) icons.erase(icon);
            } else {
                if (icon == icons.end()) icon = icons.insert(icon, {data->hWnd, data->uID, guid, 0, false});
                icon->window = data->hWnd;
                if (data->uFlags & NIF_MESSAGE) icon->callback = data->uCallbackMessage;
                if ((data->uFlags & NIF_STATE) && (data->dwStateMask & NIS_HIDDEN)) icon->hidden = data->dwState & NIS_HIDDEN;
                auto thread = GetWindowThreadProcessId(data->hWnd, nullptr);
                if (thread && watched_threads.insert(thread).second) {
                    SetWindowsHookExW(WH_CALLWNDPROC, sent, nullptr, thread);
                    SetWindowsHookExW(WH_GETMESSAGE, posted, nullptr, thread);
                }
            }
            if (action != NIM_MODIFY || (data->uFlags & NIF_STATE)) {
                PostMessageW(host, icon_message, module, std::ranges::any_of(icons, [](const Icon& known) { return !known.hidden; }));
            }
        }
        SetLastError(error);
        return result;
    }

    static BOOL show(HMENU menu, UINT flags, HWND owner, auto open) {
        MENUINFO info{sizeof(info), MIM_STYLE};
        // Leave menus alone that weren't opened from the tray icon or that report items by position.
        if (GetTickCount64() - last_click.exchange(0) > 1500 || !GetMenuInfo(menu, &info) || (info.dwStyle & MNS_NOTIFYBYPOS)) {
            return open(flags);
        }
        UINT id = 0xEFFF;
        while (GetMenuState(menu, id, MF_BYCOMMAND) != UINT(-1) || GetMenuState(menu, id - 1, MF_BYCOMMAND) != UINT(-1)) id -= 2;
        MENUITEMINFOW separator{sizeof(separator), MIIM_FTYPE | MIIM_ID, MFT_SEPARATOR};
        separator.wID = id - 1;
        InsertMenuItemW(menu, at_top ? 0 : UINT(-1), TRUE, &separator);
        InsertMenuW(menu, at_top ? 0 : UINT(-1), MF_BYPOSITION | MF_STRING, id, label.c_str());
        UINT command = open(flags | TPM_RETURNCMD);
        DWORD error = GetLastError();
        DeleteMenu(menu, id, MF_BYCOMMAND);
        DeleteMenu(menu, id - 1, MF_BYCOMMAND);
        if (command == id) {
            DWORD pid;
            GetWindowThreadProcessId(host, &pid);
            AllowSetForegroundWindow(pid);
            PostMessageW(host, open_message, 0, 0); // The app's entry point, so no particular module.
            command = 0;
        }
        SetLastError(error);
        if (flags & TPM_RETURNCMD) return command;
        if (command && !(flags & TPM_NONOTIFY)) PostMessageW(owner, WM_COMMAND, command, 0);
        return TRUE;
    }
    static BOOL WINAPI track(HMENU menu, UINT flags, int x, int y, int reserved, HWND owner, const RECT* area) {
        return show(menu, flags, owner, [&](UINT actual) { return TrackPopupMenu(menu, actual, x, y, reserved, owner, area); });
    }
    static BOOL WINAPI track_ex(HMENU menu, UINT flags, int x, int y, HWND owner, LPTPMPARAMS area) {
        return show(menu, flags, owner, [&](UINT actual) { return TrackPopupMenuEx(menu, actual, x, y, owner, area); });
    }



public:
    static void attach(HMODULE image, std::wstring_view module_id, HWND app, std::wstring caption, bool top) {
        host = app;
        label = std::move(caption);
        at_top = top;
        module = module_key(module_id);
        open_message = RegisterWindowMessageW(open_settings_name);
        icon_message = RegisterWindowMessageW(module_icon_name);
        redirect_import(image, "Shell_NotifyIconW", reinterpret_cast<void*>(notify_icon));
        redirect_import(image, "TrackPopupMenu", reinterpret_cast<void*>(track));
        redirect_import(image, "TrackPopupMenuEx", reinterpret_cast<void*>(track_ex));
    }
};
}  // namespace kit
