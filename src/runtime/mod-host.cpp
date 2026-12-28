// SPDX-License-Identifier: GPL-3.0-only
// The process of a tool mod. The engine loads the mod before this code runs, and the mod takes over from there.
#include <windows.h>

__declspec(dllimport) int mod_not_loaded();

int WINAPI wWinMain(HINSTANCE, HINSTANCE, PWSTR, int) { return mod_not_loaded(); }
