// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "common.hpp"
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
}  // namespace kit
