// SPDX-License-Identifier: GPL-3.0-only
// Says whether others can change an app, as Settings asks before the app starts as administrator. verify-bundle.py runs this.
// Usage: Protection.exe ordinary|others <program of the app>
#include "../../src/ui/protection.hpp"
#include <cstdio>
#include <string_view>

using namespace kit;

// Rights without those that this user has by name or as an administrator, so that a test can protect files of its own.
static Handle others() {
    HANDLE token = nullptr;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY | TOKEN_DUPLICATE, &token)) win_error("Open the token");
    const Handle own(token);
    alignas(TOKEN_USER) char user[256], administrators[SECURITY_MAX_SID_SIZE];
    DWORD size = 0, sid_size = sizeof(administrators);
    if (!GetTokenInformation(own.get(), TokenUser, user, sizeof(user), &size)) win_error("Read the token");
    if (!CreateWellKnownSid(WinBuiltinAdministratorsSid, nullptr, administrators, &sid_size)) win_error("Name the administrators");
    SID_AND_ATTRIBUTES without[]{{reinterpret_cast<TOKEN_USER*>(user)->User.Sid, 0}, {administrators, 0}};
    if (!CreateRestrictedToken(own.get(), DISABLE_MAX_PRIVILEGE, ARRAYSIZE(without), without, 0, nullptr, 0, nullptr, &token)) win_error("Restrict the token");
    const Handle restricted(token);
    token = nullptr;
    if (!DuplicateToken(restricted.get(), SecurityIdentification, &token)) win_error("Copy the token");
    return Handle(token);
}

int wmain(int count, wchar_t** arguments) {
    if (count != 3) return 2;
    try {
        const auto rights = std::wstring_view(arguments[1]) == L"others" ? others() : ordinary_rights();
        return unprotected(arguments[2], rights.get()) ? 11 : 10; // Text was lost a few times as the program ended.
    } catch (const std::exception& error) {
        std::puts(error.what());
        return 1;
    }
}
