// SPDX-License-Identifier: GPL-3.0-only
// ==WindhawkMod==
// @id              timing-hybrid
// @name            Timing Hybrid Test
// @description     Takes as long to stop as the test asks. Without one of its programs it is a tool mod or an injected mod.
// @version         1.0
// @include         windhawk-mod.exe
// @include         windstrap-timing-target.exe
// @architecture    x86-64
// ==/WindhawkMod==

// ==WindhawkModSettings==
/*
- Answer: 1
  $name: Answer
- Label: ""
  $name: Label
- Delay: 0
  $name: Milliseconds to stop
- ExitAfter: 0
  $name: Milliseconds until its own process ends after a change
*/
// ==/WindhawkModSettings==

#define WH_TOOL_MOD_HYBRID
#include <windhawk_tool_mod.h>

// The host and the target pass the file to write to in their environment.
static void Report(PCWSTR event) {
    Wh_Log(L"%s", event);
    WCHAR path[1024];
    if (!GetEnvironmentVariableW(L"WINDSTRAP_TIMING_OUTPUT", path, ARRAYSIZE(path))) return;
    char line[256];
    int length = wsprintfA(line, "%S %S %d\n", WH_MOD_ID, event, Wh_GetIntSetting(L"Answer"));
    HANDLE file = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_ALWAYS, 0, nullptr);
    DWORD written;
    WriteFile(file, line, length, &written, nullptr);
    CloseHandle(file);
}

static DWORD WINAPI Exit(LPVOID) {
    Sleep(Wh_GetIntSetting(L"ExitAfter"));
    ExitProcess(0);
}

BOOL Wh_ModInit() { Report(L"inside loaded"); return TRUE; }
void Wh_ModSettingsChanged() { Report(L"inside changed"); }
void Wh_ModUninit() {
    Sleep(Wh_GetIntSetting(L"Delay"));
    Report(L"inside unloaded");
}

BOOL WhTool_ModInit() { Report(L"own loaded"); return TRUE; }
void WhTool_ModSettingsChanged() {
    Report(L"own changed");
    if (Wh_GetIntSetting(L"ExitAfter")) CloseHandle(CreateThread(nullptr, 0, Exit, nullptr, 0, nullptr));
}
void WhTool_ModUninit() {
    Sleep(Wh_GetIntSetting(L"Delay"));
    Report(L"own unloaded");
}
