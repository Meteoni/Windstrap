// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "common.hpp"
#include <algorithm>
#include <cctype>
#include <cstring>
#include <optional>
#include <tuple>

namespace kit {
// Convert upstream declaration nodes into editable values with explicit arrays.
inline Json setting_defaults(const Json& schema) {
    Json defaults = Json::object();
    for (const auto& field : schema) {
        const auto& value = field.at("value");
        Json result = value;
        if (value.is_array() && !value.empty()) {
            if (value.front().is_object()) result = setting_defaults(value);
            if (value.front().is_array()) {
                result = Json::array();
                for (const auto& row : value) result.push_back(setting_defaults(row));
            }
        }
        defaults[field.at("key").get<std::string>()] = std::move(result);
    }
    return defaults;
}

// Recognize heterogeneous object rows after a reorder instead of using their old position.
inline size_t settings_row_index(const Json& rows, const Json& item, size_t position) {
    auto index = (std::min)(position, rows.size() - 1);
    if (!item.is_object() || !rows[index].is_object()) return index;
    auto score = [&](const Json& row) {
        size_t unknown = 0, type_mismatches = 0, missing = 0;
        auto compare = [&](auto&& self, const Json& schema, const Json& actual) -> void {
            for (const auto& [key, value] : actual.items()) {
                auto match = schema.find(key);
                if (match == schema.end()) ++unknown;
                else if (value.is_object() && match->is_object()) self(self, *match, value);
                else if (!value.is_null() && value.type() != match->type() &&
                         !(value.is_number_integer() && match->is_number_integer())) ++type_mismatches;
            }
            for (const auto& [key, value] : schema.items()) if (!actual.contains(key)) ++missing;
        };
        compare(compare, row, item);
        return std::tuple(unknown, type_mismatches, missing);
    };
    auto best = score(rows[index]);
    for (size_t i = 0; i < rows.size(); ++i) {
        if (!rows[i].is_object() || i == index) continue;
        auto candidate = score(rows[i]);
        if (candidate < best) { index = i; best = candidate; }
    }
    return index;
}

// What a setting that holds a color or a path expects, or nothing for the other formats.
inline std::string expected_text(const std::string& format) {
    return format == "colorRgb" ? "a color as #RRGGBB" : format == "colorArgb" ? "a color as #AARRGGBB"
        : format == "filePath" || format == "folderPath" ? "an absolute path" : "";
}

// Whether text is a value of such a format. The rules are Windhawk's. Empty text is no color, or no path.
inline bool fits_format(const std::string& format, const std::string& text) {
    if (text.empty() || expected_text(format).empty()) return true;
    if (format.starts_with("color")) {
        return text.size() == (format == "colorArgb" ? 9 : 7) && text[0] == '#' && text.find_first_not_of("0123456789abcdefABCDEF", 1) == text.npos;
    }
    const bool drive = text.size() > 2 && std::isalpha(static_cast<unsigned char>(text[0])) && text[1] == ':' && text[2] == '\\';
    if (!drive && !(text.size() > 2 && text.starts_with("\\\\"))) return false;
    return std::none_of(text.begin() + 2, text.end(), [](unsigned char character) { return character < 0x20 || std::strchr("\"*/<>:|?", character); });
}

// What the user typed for such a setting, tidied as Windhawk does, or nothing if it is no value of the format.
inline std::optional<std::string> read_format(const std::string& format, std::string text) {
    text.erase(0, text.find_first_not_of(" \t\r\n"));
    text.erase(text.find_last_not_of(" \t\r\n") + 1);
    if (format.starts_with("color")) {
        if (text.starts_with('#')) text.erase(0, 1);
        const bool alpha = format == "colorArgb";
        if (text.size() == 3 || (alpha && text.size() == 4)) { // Each digit stands for two.
            std::string digits;
            for (auto digit : text) digits.append(2, digit);
            text = std::move(digits);
        }
        if (alpha && text.size() == 6) text = "FF" + text;
        for (auto& digit : text) digit = static_cast<char>(std::toupper(static_cast<unsigned char>(digit)));
        if (!text.empty()) text.insert(0, 1, '#');
    } else {
        // "Copy as path" in Explorer adds quotes.
        if (text.size() > 1 && text.front() == '"' && text.back() == '"') text = text.substr(1, text.size() - 2);
        std::ranges::replace(text, '/', '\\');
    }
    return fits_format(format, text) ? std::optional(std::move(text)) : std::nullopt;
}

// A mistake in settings that were written as text.
struct SettingsTextError : std::runtime_error {
    size_t line; // Counted from zero.
    SettingsTextError(const std::string& problem, size_t line) : std::runtime_error(problem), line(line) {}
};

// Preserve saved values and array lengths. Sparse snapshots keep deliberately unset fields empty.
inline Json merge_defaults(const Json& defaults, const Json& saved, bool sparse = false) {
    if (defaults.is_object()) {
        Json merged = Json::object();
        for (const auto& [key, value] : defaults.items()) {
            merged[key] = merge_defaults(value, saved.is_object() ? saved.value(key, Json()) : Json(), sparse);
        }
        return merged;
    }
    if (defaults.is_array() && saved.is_array()) {
        if (defaults.empty()) return saved;
        Json merged = Json::array();
        for (size_t index = 0; index < saved.size(); ++index) {
            if (sparse && saved[index].is_null()) merged.push_back(nullptr);
            else merged.push_back(merge_defaults(defaults[settings_row_index(defaults, saved[index], index)], saved[index], sparse));
        }
        return merged;
    }
    if (sparse && saved.is_null()) return saved;
    return defaults.type() == saved.type() || (defaults.is_number_integer() && saved.is_number_integer()) ? saved : defaults;
}

// The names of a mod's settings. A list counts as one.
inline Json declared_names(const Json& defaults, const std::string& path = {}) {
    Json names = Json::array();
    for (const auto& [key, value] : defaults.items()) {
        const auto name = path.empty() ? key : path + '.' + key;
        if (value.is_object()) for (const auto& child : declared_names(value, name)) names.push_back(child);
        else names.push_back(name);
    }
    return names;
}

// As when Windhawk updates a mod, settings that are new get their defaults. `declared` are the names that were there before,
// so what the user has unset or emptied since then stays that way.
inline void add_new_settings(const Json& defaults, const Json& declared, Json& saved, const std::string& path = {}) {
    for (const auto& [key, value] : defaults.items()) {
        const auto name = path.empty() ? key : path + '.' + key;
        if (value.is_object()) {
            auto group = saved.value(key, Json::object());
            if (!group.is_object()) group = Json::object();
            add_new_settings(value, declared, group, name);
            if (!group.empty()) saved[key] = std::move(group);
        } else if (!saved.contains(key) && std::ranges::find(declared, Json(name)) == declared.end()) saved[key] = value;
    }
}

// Discard untouched editor rows at the tail while preserving indexes of later saved values.
inline Json settings_snapshot(const Json& value) {
    if (!value.is_structured()) return value;
    Json snapshot = value.is_array() ? Json::array() : Json::object();
    for (const auto& [key, child] : value.items()) {
        auto stored = settings_snapshot(child);
        if (value.is_array()) snapshot.push_back(std::move(stored));
        else if (!stored.is_null() && !(stored.is_structured() && stored.empty())) snapshot[key] = std::move(stored);
    }
    if (snapshot.is_array()) {
        while (!snapshot.empty() && (snapshot.back().is_null() ||
                (snapshot.back().is_object() && snapshot.back().empty()))) {
            snapshot.erase(snapshot.end() - 1);
        }
    }
    return snapshot;
}

// Windhawk exposes dots for groups and zero-based brackets for list items.
inline void flatten_values(const Json& value, Json& flat, const std::string& path = {}) {
    if (value.is_object()) {
        for (const auto& [key, child] : value.items()) {
            flatten_values(child, flat, path.empty() ? key : path + '.' + key);
        }
    } else if (value.is_array()) {
        for (size_t index = 0; index < value.size(); ++index) {
            flatten_values(value[index], flat, path + '[' + std::to_string(index) + ']');
        }
    } else if (!value.is_null()) {
        flat[path] = value.is_boolean() ? Json(value.get<bool>() ? 1 : 0) : value;
    }
}

// Rebuild groups and lists from the flat names that Windhawk uses when it exports settings.
inline Json unflatten_values(const Json& flat) {
    if (!flat.is_object()) throw std::runtime_error("Settings must be a JSON object");
    Json result = Json::object();
    for (const auto& [path, value] : flat.items()) {
        if (value.is_structured()) throw std::runtime_error(path + " expects a single value");
        Json* node = &result;
        for (size_t at = 0; at < path.size();) {
            if (path[at] == '[') {
                const auto close = path.find(']', at);
                const auto digits = close == path.npos ? "" : path.substr(at + 1, close - at - 1);
                if (digits.empty() || digits.size() > 4 || digits.find_first_not_of("0123456789") != digits.npos) {
                    throw std::runtime_error("Invalid setting name " + path);
                }
                node = &(*node)[static_cast<size_t>(std::stoul(digits))];
                at = close + 1;
            } else {
                if (path[at] == '.') ++at;
                const auto end = (std::min)(path.find_first_of(".[", at), path.size());
                node = &(*node)[path.substr(at, end - at)];
                at = end;
            }
        }
        *node = value;
    }
    return result;
}
}  // namespace kit
