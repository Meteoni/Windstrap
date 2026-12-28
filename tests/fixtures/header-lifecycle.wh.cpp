// SPDX-License-Identifier: GPL-3.0-only
// ==WindhawkMod==
// @id              header-lifecycle
// @name            Header Lifecycle Test
// @version         1.0
// @include         windhawk-mod.exe
// @architecture    x86-64
// ==/WindhawkMod==

// ==WindhawkModSettings==
/*
- General:
  - Enabled: true
    $name: Enabled
    $name:fr: Activé
  - Strength: "0.5"
    $name: Strength
    #! $float: true
    #! $format: slider
    #! $min: 0
    #! $max: 1
    #! $showIf: {Enabled: true}
  - Accent: "#4090E0"
    #! $format: colorRgb
  - Overlay: "#7F4090E0"
    #! $format: colorArgb
  - File: ""
    #! $format: filePath
  - Folder: ""
    #! $format: folderPath
  - Font: "Segoe UI"
    #! $format: fontFamily
  - Shortcut: "ctrl+alt+75"
    #! $format: hotkey
  - Device: first
    #! $dynamicSelect: true
    $options:
      - first: First device
      - fallback: Fallback device
  - Rules:
    - - Action: keep
        $options:
          - keep: Keep
          - hide: Hide
      - Title: fixture
        #! $hideIf: {Action: hide}
  $name: General
*/
// ==/WindhawkModSettings==

#include <windhawk_tool_mod.h>

static DWORD loading_thread;

BOOL WINAPI DllMain(HINSTANCE, DWORD reason, LPVOID) {
    if (reason == DLL_PROCESS_ATTACH) loading_thread = GetCurrentThreadId();
    return TRUE;
}

// Init is optional. This entry point owns the worker's main message loop.
void WhTool_ModEntryPoint() {
    Wh_Log(L"entry thread matches loader: %d", GetCurrentThreadId() == loading_thread);
    Wh_ClearDynamicSelectOptions(L"General.Device");
    Wh_SetDynamicSelectOption(L"General.Device", L"first", L"First device (online)");
    Wh_SetDynamicSelectOption(L"General.Device", L"second", L"Second device");
    MSG message;
    while (GetMessageW(&message, nullptr, 0, 0) > 0) {
        TranslateMessage(&message);
        DispatchMessageW(&message);
    }
    Wh_Log(L"entry loop returned");
}

void WhTool_ModSettingsChanged() {
    auto title = Wh_GetStringSetting(L"General.Rules[%d].Title", 0);
    Wh_Log(L"reloaded rule: %s", title);
    Wh_FreeStringSetting(title);
}

void WhTool_ModAfterInit() { Wh_Log(L"fixture after init"); }
void WhTool_ModBeforeUninit() { Wh_Log(L"fixture before uninit"); }
void WhTool_ModUninit() { Wh_Log(L"fixture uninitialized"); }
