// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "../process.hpp"
#include <aclapi.h>

namespace kit {
// The rights of programs that the user starts without administrator rights. This process may have more.
inline Handle ordinary_rights() {
    HANDLE token = nullptr;
    OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY | TOKEN_DUPLICATE, &token);
    Handle user(token);
    TOKEN_ELEVATION_TYPE type{};
    TOKEN_LINKED_TOKEN linked{};
    DWORD size = 0;
    if (GetTokenInformation(user.get(), TokenElevationType, &type, sizeof(type), &size) && type == TokenElevationTypeFull
        && GetTokenInformation(user.get(), TokenLinkedToken, &linked, sizeof(linked), &size)) user.reset(linked.LinkedToken);
    token = nullptr;
    DuplicateToken(user.get(), SecurityIdentification, &token);
    return Handle(token);
}

// Whether any of these rights to a file or folder is granted. What can't be checked counts as granted.
inline bool grants(const fs::path& path, HANDLE user, DWORD any) {
    PSECURITY_DESCRIPTOR rights = nullptr;
    if (GetNamedSecurityInfoW(path.c_str(), SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | GROUP_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
            nullptr, nullptr, nullptr, nullptr, &rights)) return true;
    GENERIC_MAPPING mapping{FILE_GENERIC_READ, FILE_GENERIC_WRITE, FILE_GENERIC_EXECUTE, FILE_ALL_ACCESS};
    PRIVILEGE_SET privileges{};
    DWORD granted = 0, privileges_size = sizeof(privileges);
    BOOL allowed = FALSE;
    const bool checked = AccessCheck(rights, user, MAXIMUM_ALLOWED, &mapping, &privileges, &privileges_size, &granted, &allowed);
    LocalFree(rights);
    return !checked || (allowed && (granted & any));
}

// Whether programs with these rights can change an app, and so what runs when its program starts.
inline bool unprotected(const fs::path& program, HANDLE user) {
    // Who can delete or rename something can put something else in its place.
    constexpr DWORD replace = DELETE | FILE_DELETE_CHILD | WRITE_DAC | WRITE_OWNER;
    constexpr DWORD change = replace | FILE_WRITE_DATA | FILE_APPEND_DATA; // Or add a file or folder.
    const auto folder = program.parent_path(), data = folder / L"data";
    if (grants(folder, user, change) || grants(program, user, change)) return true;
    try {
        // The rest of `data` isn't code.
        for (const auto& path : {data, data / L"engine"}) if (fs::exists(path) && grants(path, user, replace)) return true;
        for (const auto& path : {folder / L"app", data / L"engine/Mods"}) {
            if (!fs::exists(path)) continue;
            if (grants(path, user, change)) return true;
            for (const auto& inside : fs::recursive_directory_iterator(path)) if (grants(inside.path(), user, change)) return true;
        }
    } catch (const fs::filesystem_error&) { return true; }
    return false;
}
} // namespace kit
