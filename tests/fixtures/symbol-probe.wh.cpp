// SPDX-License-Identifier: GPL-3.0-only
// ==WindhawkMod==
// @id              symbol-probe
// @name            Symbol Probe Test
// @description     Asks the test's own server for symbols that it doesn't have.
// @version         1.0
// @include         windstrap-symbol-target.exe
// ==/WindhawkMod==

// ==WindhawkModSettings==
/*
- Server: ""
  $name: Symbol server
- Required: 1
  $name: Only load with symbols
*/
// ==/WindhawkModSettings==

#include <windhawk_utils.h>

BOOL Wh_ModInit() {
    auto server = Wh_GetStringSetting(L"Server");
    static void* original;
    WindhawkUtils::SYMBOL_HOOK hooks[]{{{L"no such symbol"}, &original}};
    WH_HOOK_SYMBOLS_OPTIONS options{sizeof(options), server, FALSE, L""};
    // An empty server would mean Microsoft's.
    const bool found = *server && WindhawkUtils::HookSymbols(GetModuleHandleW(L"kernel32.dll"), hooks, ARRAYSIZE(hooks), &options);
    Wh_FreeStringSetting(server);
    return found || !Wh_GetIntSetting(L"Required");
}
