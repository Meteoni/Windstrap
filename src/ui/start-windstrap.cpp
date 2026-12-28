// SPDX-License-Identifier: GPL-3.0-only
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <string>

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR arguments, int) {
    wchar_t filename[32768];
    const auto length = GetModuleFileNameW(nullptr, filename, ARRAYSIZE(filename));
    if (!length || length == ARRAYSIZE(filename)) return 1;
    std::wstring path(filename, length);
    path.resize(path.find_last_of(L"\\/") + 1);
    path += L"app\\ui\\Windstrap.exe";

    // Preserve project arguments and the caller's working directory.
    auto command_line = L"\"" + path + L"\" " + arguments;
    STARTUPINFOW startup{sizeof(startup)};
    PROCESS_INFORMATION child{};
    if (!CreateProcessW(path.c_str(), command_line.data(), nullptr, nullptr, FALSE, 0,
            nullptr, nullptr, &startup, &child)) {
        auto message = L"Could not open Windstrap. Keep the app folder beside this executable.\n\nWindows error " + std::to_wstring(GetLastError());
        MessageBoxW(nullptr, message.c_str(), L"Windstrap", MB_ICONERROR);
        return 1;
    }
    CloseHandle(child.hThread);
    CloseHandle(child.hProcess);
    return 0;
}
