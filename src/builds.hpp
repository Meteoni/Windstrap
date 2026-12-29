// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "common.hpp"
#include <algorithm>
#include <ranges>
#include <set>
#include <vector>

namespace kit {
// Every build of an app has a folder of its own, app/<build>, so an update never has to replace files that are still in use.
// The app's program names its build in a resource. A later build has a higher name.
// Apps that were bundled before there were such folders have everything in `app` itself. Their name is empty.
struct Build { std::wstring name; Json catalog; };
inline constexpr WORD build_resource = 102;
inline constexpr PCWSTR app_catalog = L"resources/app-catalog.json";

// The builds of an app in its folder, from the earliest to the latest.
inline std::vector<Build> builds(const fs::path& folder, const std::string& app_id) {
    std::vector<Build> found;
    auto add = [&](const std::wstring& name) {
        try {
            auto catalog = load_json(folder / L"app" / name / app_catalog);
            if (catalog.value("appId", "") == app_id && catalog.at("inventory").is_array()) found.push_back({name, std::move(catalog)});
        } catch (const std::exception&) {}
    };
    add({});
    std::error_code ignored;
    for (const auto& entry : fs::directory_iterator(folder / L"app", ignored)) {
        const auto name = entry.path().filename().wstring(); // Such as 20261229-153012
        if (name.size() == 15 && name[8] == L'-' && name.find_first_not_of(L"0123456789-") == name.npos) add(name);
    }
    std::ranges::sort(found, {}, &Build::name);
    return found;
}

// Remove the files that a build brought, except those that another one lists too. The first one is the list itself.
// If a file is still in use, the list stays for the next attempt, and this returns false.
inline bool remove_files(const fs::path& folder, const Json& inventory, const Json& kept) {
    std::set<std::string> keep;
    for (const auto& file : kept) keep.insert(file.get<std::string>());
    std::set<fs::path> folders;
    std::error_code error;
    bool removed = true;
    auto remove = [&](const Json& file) {
        if (keep.contains(file.get<std::string>())) return;
        const fs::path path = wide(file.get<std::string>());
        for (auto parent = path.parent_path(); !parent.empty(); parent = parent.parent_path()) folders.insert(parent);
        if (!fs::remove(folder / path, error) && error) removed = false;
    };
    for (size_t index = 1; index < inventory.size(); ++index) remove(inventory[index]);
    if (removed && !inventory.empty()) remove(inventory[0]);
    for (const auto& empty : folders | std::views::reverse) fs::remove(folder / empty, error); // Fails for the others.
    return removed;
}
}  // namespace kit
