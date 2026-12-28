// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "entries.hpp"

namespace kit {
// Populate the default menu for new projects and migrate the old per-module restart labels.
inline Json tray_definition(const Json& project, const Json& modules) {
    if (!project.contains("tray")) {
        auto items = Json::array({{{"action", "settings"}}});
        for (const auto& module : modules) {
            if (auto label = module.value("restartLabel", ""); !label.empty()) {
                items.push_back({{"action", "restart"}, {"module", module.at("id")}, {"label", label}});
            }
        }
        items.push_back({{"action", "separator"}});
        items.push_back({{"action", "quit"}});
        return {{"leftClick", "settings"}, {"rightClick", "menu"}, {"items", std::move(items)}};
    }
    auto tray = project.at("tray");
    for (auto button : {"leftClick", "rightClick"}) {
        auto action = tray.at(button).get<std::string>();
        if (action != "settings" && action != "menu" && action != "none") {
            throw std::runtime_error("Choose a valid tray click action");
        }
    }
    auto included = [&](const Json& list, const std::string& id) {
        return std::ranges::any_of(list, [&](auto const& module) { return module.at("id") == id; });
    };
    // Settings can live in the menu of a module that already has a tray icon.
    if (auto id = tray.value("settingsIn", ""); !id.empty() && !included(modules, id)) {
        throw std::runtime_error("Select an included module for the Settings menu item");
    }
    if (auto place = tray.value("settingsAt", "bottom"); place != "top" && place != "bottom") {
        throw std::runtime_error("The Settings menu item can be at the top or bottom");
    }
    if (!tray.at("items").is_array()) throw std::runtime_error("Tray menu items must be an ordered list");
    for (const auto& item : tray.at("items")) {
        auto action = item.at("action").get<std::string>();
        if (action == "restart" || action == "toggle") {
            auto id = item.value("module", "");
            if (!included(modules, id) && !included(project.value("groups", Json::array()), id)) {
                throw std::runtime_error("Select an included module for every Restart or Enable / Disable item");
            }
        } else if (action != "settings" && action != "separator" && action != "quit") {
            throw std::runtime_error("Choose a supported tray menu action");
        }
        if (item.contains("label") && !item["label"].is_string()) throw std::runtime_error("Tray menu labels must be text");
    }
    return tray;
}
}  // namespace kit
