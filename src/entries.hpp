// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "common.hpp"
#include <algorithm>
#include <set>

namespace kit {
inline constexpr auto default_module_glyph = "\xEE\x9C\x93";
inline constexpr auto default_group_glyph = "\xEE\xAA\x86";

inline bool names_program(const std::string& target, std::initializer_list<const char*> programs) {
    return std::ranges::any_of(programs, [&](auto program) { return _stricmp(target.c_str(), program) == 0; });
}

// As in Windhawk, a mod gets a process of its own by naming one of the programs Windhawk runs tool mods in,
// or by naming windhawk.exe and having a tool mod's code.
inline bool has_own_process(const Json& metadata, bool tool_code) {
    return std::ranges::any_of(metadata.value("include", std::vector<std::string>{}), [&](const auto& target) {
        return names_program(target, {"windhawk-mod.exe", "windhawk-mod-uiaccess.exe", "windhawk-mod-elevated.exe"}) ||
            (tool_code && names_program(target, {"windhawk.exe"}));
    });
}

// The programs a mod loads into, besides its own process.
inline std::vector<std::string> target_programs(const Json& metadata, bool own_process) {
    auto targets = metadata.value("include", std::vector<std::string>{});
    if (own_process) std::erase_if(targets, [](const auto& target) {
        return names_program(target, {"windhawk.exe", "windhawk-mod.exe", "windhawk-mod-uiaccess.exe", "windhawk-mod-elevated.exe"});
    });
    return targets;
}

// A mod that names no program at all loads into the ones that the user adds.
inline bool loads_into_programs(const Json& module) { return !module.at("ownProcess").get<bool>() || !module.at("targets").empty(); }

// The file that the engine loads a module from. Loaded libraries can't be replaced, so each build of a module gets its own file name.
// The builds for different processor architectures share the name.
inline std::wstring installed_library(const std::string& id, const Json& libraries) {
    auto name = id;
    for (const auto& hash : libraries) name += '_' + hash.get<std::string>().substr(0, 12);
    return wide(name) + L".dll";
}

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

inline std::string settings_layout(const Json& entry) {
    auto layout = entry.value("settingsLayout", "");
    if (!layout.empty() && layout != "single" && layout != "pages") throw std::runtime_error("Unknown settings layout: " + layout);
    return layout;
}

// What the app shows as one item: a module, or several modules the author combined.
struct Entry {
    std::string id, name, description, glyph, icon;
    std::string layout; // How its settings are laid out: on a "single" page, on separate "pages", or as it suits them.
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
            source.value("glyph", combined ? default_group_glyph : default_module_glyph), source.value("icon", ""), settings_layout(source), {}};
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
