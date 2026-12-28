// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "entries.hpp"

namespace kit {
// Every list of menu items: the app's own menu, then what it adds to the menus of modules.
inline std::vector<Json*> tray_menus(Json& tray) {
    std::vector<Json*> lists{&tray.at("items")};
    if (tray.contains("menus")) for (auto& [id, items] : tray["menus"].items()) lists.push_back(&items);
    return lists;
}

// Earlier projects could only add Settings, to one module, and that also hid the app's icon.
inline void migrate_tray(Json& tray) {
    if (auto id = tray.value("settingsIn", ""); !id.empty()) {
        Json item{{"action", "settings"}};
        if (auto label = tray.value("settingsLabel", ""); !label.empty()) item["label"] = label;
        if (tray.value("settingsAt", "") == "top") item["at"] = "top";
        tray["icon"] = "fallback";
        tray["menus"][id] = Json::array({item});
    }
    for (auto key : {"settingsIn", "settingsLabel", "settingsAt"}) tray.erase(key);
}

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
    migrate_tray(tray);
    for (auto button : {"leftClick", "rightClick"}) {
        auto action = tray.at(button).get<std::string>();
        if (action != "settings" && action != "menu" && action != "none") {
            throw std::runtime_error("Choose a valid tray click action");
        }
    }
    auto included = [&](const Json& list, const std::string& id) {
        return std::ranges::any_of(list, [&](auto const& module) { return module.at("id") == id; });
    };
    // "fallback" shows the app's icon while no module has one.
    if (auto icon = tray.value("icon", "always"); icon != "always" && icon != "fallback" && icon != "never") {
        throw std::runtime_error("The tray icon can be shown always, as a fallback, or never");
    }
    if (tray.contains("menus")) {
        auto& menus = tray["menus"];
        for (auto menu = menus.begin(); menu != menus.end();) {
            if (menu->empty()) { menu = menus.erase(menu); continue; }
            if (!included(modules, menu.key())) throw std::runtime_error("Select an included module for every tray menu");
            ++menu;
        }
        if (menus.empty()) tray.erase("menus");
    }
    for (auto list : tray_menus(tray)) if (!list->is_array()) throw std::runtime_error("Tray menu items must be an ordered list");
    // Added items go above or below the module's own.
    if (tray.contains("menus")) for (auto& [id, items] : tray["menus"].items()) {
        for (const auto& item : items) if (auto place = item.value("at", "bottom"); place != "top" && place != "bottom") {
            throw std::runtime_error("Items can be at the top or bottom of a module's tray menu");
        }
        std::ranges::stable_partition(items, [](const Json& item) { return item.value("at", "") == "top"; });
    }
    for (auto list : tray_menus(tray)) for (const auto& item : *list) {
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
