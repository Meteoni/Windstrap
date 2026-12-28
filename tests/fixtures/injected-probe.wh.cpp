// SPDX-License-Identifier: GPL-3.0-only
// ==WindhawkMod==
// @id              injected-probe
// @name            Injected Probe Test
// @description     Hooks a function in the test's own target process.
// @version         1.0
// @include         windstrap-probe-target.exe
// ==/WindhawkMod==

// ==WindhawkModSettings==
/*
- Answer: 1234
  $name: Answer
- Label: "quoted text"
  $name: Label
*/
// ==/WindhawkModSettings==

static decltype(&GetSystemDefaultLangID) original;

static LANGID WINAPI Hooked() { return static_cast<LANGID>(Wh_GetIntSetting(L"Answer")); }

// The target passes the file to write to in its environment.
static void Report(PCWSTR event) {
    Wh_Log(L"%s %d", event, GetSystemDefaultLangID());
    WCHAR path[1024], line[256];
    if (!GetEnvironmentVariableW(L"WINDSTRAP_PROBE_OUTPUT", path, ARRAYSIZE(path))) return;
    auto label = Wh_GetStringSetting(L"Label");
    int length = wsprintfW(line, L"%s answer=%d label=[%s]\n", event, GetSystemDefaultLangID(), label);
    Wh_FreeStringSetting(label);
    char text[768];
    length = WideCharToMultiByte(CP_UTF8, 0, line, length, text, sizeof(text), nullptr, nullptr);
    HANDLE file = CreateFileW(path, FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE, nullptr, OPEN_ALWAYS, 0, nullptr);
    DWORD written;
    WriteFile(file, text, length, &written, nullptr);
    CloseHandle(file);
}

BOOL Wh_ModInit() {
    return Wh_SetFunctionHook(reinterpret_cast<void*>(GetSystemDefaultLangID), reinterpret_cast<void*>(Hooked),
        reinterpret_cast<void**>(&original));
}
void Wh_ModAfterInit() {
    Report(L"loaded");
#ifdef WINDSTRAP
    if (Wh_GetIntSetting(L"Answer") == 4321) Report(Windstrap_OpenSettings() ? L"opened" : L"not opened");
#endif
}
void Wh_ModSettingsChanged() { Report(L"changed"); }
void Wh_ModUninit() { Report(L"unloaded"); }