// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "common.hpp"
#include <algorithm>
#include <set>

namespace kit {
inline constexpr auto default_module_glyph = "\xEE\x9C\x93";
inline constexpr auto default_group_glyph = "\xEE\xAA\x86";

// Modules that the engine loads into other processes, instead of a worker running them.
inline bool runs_in_engine(const Json& module) { return module.value("workerLifecycle", "") == "engine"; }

inline bool lists_id(const Json& ids, std::string_view id) {
    return std::ranges::any_of(ids, [&](const Json& item) { return item.get_ref<const std::string&>() == id; });
}

inline std::string group_name(const Json& group) {
    auto name = group.value("name", "");
    return name.empty() ? "Combined module" : name;
}

// Check the author's combined modules. Members stay separate modules and are referenced by mod ID.
inline Json group_definitions(const Json& project, const Json& modules) {
    auto groups = project.value("groups", Json::array());
    if (!groups.is_array()) throw std::runtime_error("Combined modules must be a list");
    std::set<std::string> used, ids;
    for (auto& group : groups) {
        auto id = group.at("id").get<std::string>();
        if (!id.starts_with("group:") || !ids.insert(id).second) throw std::runtime_error("Invalid combined module ID: " + id);
        group["name"] = group_name(group);
        const auto& members = group.at("modules");
        if (!members.is_array() || members.size() < 2) throw std::runtime_error("Combine at least two modules in " + group["name"].get<std::string>());
        for (const auto& member : members) {
            if (std::ranges::none_of(modules, [&](auto const& module) { return module.at("id") == member; })) {
                throw std::runtime_error("Combined module is not included: " + member.get<std::string>());
            }
            if (!used.insert(member.get<std::string>()).second) {
                throw std::runtime_error("A module can only be combined once: " + member.get<std::string>());
            }
        }
    }
    return groups;
}

// What the app shows as one item: a module, or several modules the author combined.
struct Entry {
    std::string id, name, description, glyph, icon;
    std::vector<size_t> modules;
};

inline std::vector<Entry> app_entries(const Json& catalog) {
    const auto& modules = catalog.at("modules");
    const auto groups = catalog.value("groups", Json::array());
    std::vector<Entry> entries;
    for (size_t index = 0; index < modules.size(); ++index) {
        const auto& module = modules[index];
        const auto& id = module.at("id").get_ref<const std::string&>();
        auto group = std::ranges::find_if(groups, [&](auto const& candidate) {
            return lists_id(candidate.at("modules"), id);
        });
        const bool combined = group != groups.end();
        const auto& source = combined ? *group : module;
        auto entry_id = source.at("id").get<std::string>();
        // A combined entry takes the place of its first member.
        if (std::ranges::any_of(entries, [&](auto const& entry) { return entry.id == entry_id; })) continue;
        Entry entry{entry_id, source.at("name").get<std::string>(), source.value("description", ""),
            source.value("glyph", combined ? default_group_glyph : default_module_glyph), source.value("icon", ""), {}};
        if (!combined) {
            entry.modules.push_back(index);
            if (entry.description.empty() && module.contains("metadata")) entry.description = module["metadata"].value("description", "");
        } else {
            for (const auto& member : source.at("modules")) {
                auto found = std::ranges::find_if(modules, [&](auto const& candidate) { return candidate.at("id") == member; });
                entry.modules.push_back(static_cast<size_t>(found - modules.begin()));
            }
        }
        entries.push_back(std::move(entry));
    }
    return entries;
}
}  // namespace kit
