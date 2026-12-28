// SPDX-License-Identifier: GPL-3.0-only
// ==WindhawkMod==
// @id              hybrid-probe
// @name            Hybrid Tool Mod Test
// @description     Runs in its own process and inside the test's own process.
// @version         1.0
// @include         windhawk-mod.exe
// @include         windstrap-probe-target.exe
// ==/WindhawkMod==

// ==WindhawkModSettings==
/*
- Answer: 5
  $name: Answer
*/
// ==/WindhawkModSettings==

#define WH_TOOL_MOD_HYBRID
#include <windhawk_tool_mod.h>

// The target passes the file to write to in its environment. The mod's own process writes to the log.
static void Report(PCWSTR event) {
    WCHAR path[1024];
    if (!GetEnvironmentVariableW(L"WINDSTRAP_HYBRID_OUTPUT", path, ARRAYSIZE(path))) return;
    char line[128];
    int length = wsprintfA(line, "%S %d\n", event, Wh_GetIntSetting(L"Answer"));
    HANDLE file = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_ALWAYS, 0, nullptr);
    DWORD written;
    WriteFile(file, line, length, &written, nullptr);
    CloseHandle(file);
}

BOOL Wh_ModInit() { Report(L"loaded"); return TRUE; }
void Wh_ModSettingsChanged() { Report(L"changed"); }
void Wh_ModUninit() { Report(L"unloaded"); }

BOOL WhTool_ModInit() { Wh_Log(L"own process %d", Wh_GetIntSetting(L"Answer")); return TRUE; }
void WhTool_ModSettingsChanged() { Wh_Log(L"own process changed %d", Wh_GetIntSetting(L"Answer")); }
void WhTool_ModUninit() { Wh_Log(L"own process ended"); }
