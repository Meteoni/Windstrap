// SPDX-License-Identifier: GPL-3.0-only
#include "../settings_model.hpp"
#define YAML_DECLARE_STATIC
#include <yaml.h>
#include <algorithm>
#include <array>
#include <charconv>
#include <cmath>
#include <cstdlib>
#include <cstring>

namespace kit {
// Quote text only where YAML would read it differently without quotes.
static std::string yaml_text(const std::string& value) {
    static constexpr std::string_view words[]{"true", "false", "null", "yes", "no", "on", "off", "y", "n", ".inf", ".nan"};
    const auto is_word = [&](std::string_view word) { return _stricmp(value.c_str(), word.data()) == 0; };
    const auto unprintable = [](unsigned char character) { return character < 0x20 || character == 0x7F; };
    const bool plain = !value.empty() && value.front() != ' ' && value.back() != ' ' && value.back() != ':'
        && !std::strchr("-?:,[]{}#&*!|>'\"%@`~=<", value.front())
        && value.find(": ") == value.npos && value.find(" #") == value.npos
        && std::ranges::none_of(value, unprintable) && std::ranges::none_of(words, is_word)
        // Numbers, dates and times.
        && !(std::strchr("0123456789.+", value.front()) && value.find_first_not_of("0123456789abcdefABCDEFxXo.:+-_") == value.npos)
        // Line breaks and a byte order mark in Unicode.
        && std::ranges::none_of(std::array{"\xC2\x85", "\xE2\x80\xA8", "\xE2\x80\xA9", "\xEF\xBB\xBF"}, [&](auto mark) { return value.find(mark) != value.npos; });
    return plain ? value : Json(value).dump();
}

// Render settings in their own order.
std::string settings_as_yaml(const Json& value, unsigned depth) {
    if (value.empty()) return depth ? value.dump() + '\n' : std::string{};
    std::string output;
    for (const auto& [key, child] : value.items()) {
        output.append(depth * 2, ' ');
        output += value.is_array() ? "-" : yaml_text(key) + ':';
        if (child.is_structured() && !child.empty()) {
            const auto nested = settings_as_yaml(child, depth + 1);
            // The first line of a list item goes beside its dash.
            output += value.is_array() ? ' ' + nested.substr((depth + 1) * 2) : '\n' + nested;
        } else output += ' ' + (child.is_string() ? yaml_text(child.get<std::string>()) : child.dump()) + '\n';
    }
    return output;
}

// Parse settings with the same declaration-based types used by the form. Colors and paths are only checked if there are `accepted` values,
// a list of flat settings. As in Windhawk, what a setting has there is fine, such as a value from before the mod asked for a color.
Json settings_from_yaml(std::string_view source, const Json& schema, const Json& accepted) {
    if (source.size() > 4 * 1024 * 1024) throw std::runtime_error("Settings text exceeds 4 MiB");
    yaml_parser_t parser{};
    if (!yaml_parser_initialize(&parser)) throw std::bad_alloc();
    auto dispose_parser = std::unique_ptr<yaml_parser_t, decltype(&yaml_parser_delete)>(&parser, yaml_parser_delete);
    yaml_parser_set_input_string(&parser, reinterpret_cast<const unsigned char*>(source.data()), source.size());
    yaml_document_t document{};
    auto parse = [&](yaml_document_t& output) {
        if (yaml_parser_load(&parser, &output)) return;
        // A missing colon is only noticed after its line.
        const bool key = parser.context && !std::strcmp(parser.context, "while scanning a simple key");
        const auto line = (key ? parser.context_mark : parser.problem_mark).line;
        throw SettingsTextError("YAML line " + std::to_string(line + 1) + ": " +
            (parser.problem ? parser.problem : "invalid settings text"), line);
    };
    parse(document);
    auto dispose_doc = std::unique_ptr<yaml_document_t, decltype(&yaml_document_delete)>(&document, yaml_document_delete);
    auto scalar = [](const yaml_node_t* node) {
        return std::string(reinterpret_cast<const char*>(node->data.scalar.value), node->data.scalar.length);
    };
    unsigned visited = 0;
    auto parse_node = [&](auto&& self, const yaml_node_t* node, const Json& declaration,
        const Json& prototype, const std::string& path, unsigned depth) -> Json {
        if (depth > 64 || ++visited > 100000) throw std::runtime_error("YAML is nested too deeply or has too many entries");
        auto invalid = [&](std::string_view expected) -> Json {
            throw SettingsTextError((path.empty() ? std::string("Settings") : path) + " expects " + std::string(expected), node->start_mark.line);
        };
        if (!node) return depth ? Json() : Json::object();
        if (prototype.is_object()) {
            if (node->type != YAML_MAPPING_NODE) return invalid("a mapping");
            std::map<std::string, const yaml_node_t*> children;
            for (auto pair = node->data.mapping.pairs.start; pair != node->data.mapping.pairs.top; ++pair) {
                auto name = yaml_document_get_node(&document, pair->key);
                if (name->type != YAML_SCALAR_NODE) return invalid("string keys");
                auto key = scalar(name);
                if (!prototype.contains(key) || !children.emplace(key, yaml_document_get_node(&document, pair->value)).second) {
                    throw SettingsTextError("Unknown or duplicate setting " + (path.empty() ? key : path + '.' + key), name->start_mark.line);
                }
            }
            Json result = Json::object();
            for (const auto& field : declaration) {
                auto key = field.at("key").get<std::string>();
                auto child = children.find(key);
                if (child == children.end()) continue;
                const auto& type = prototype.at(key);
                const auto& definition = type.is_object() ? field.at("value") : field;
                result[key] = self(self, child->second, definition, type,
                    path.empty() ? key : path + '.' + key, depth + 1);
            }
            return result;
        }
        if (prototype.is_array()) {
            if (node->type != YAML_SEQUENCE_NODE) return invalid("a list");
            Json result = Json::array();
            const auto& schemas = declaration.at("value");
            size_t index = 0;
            for (auto item = node->data.sequence.items.start; item != node->data.sequence.items.top; ++item, ++index) {
                auto row = yaml_document_get_node(&document, *item);
                if (row->type == YAML_SCALAR_NODE && row->data.scalar.style == YAML_PLAIN_SCALAR_STYLE && scalar(row) == "null") {
                    result.push_back(nullptr);
                    continue;
                }
                auto collect_keys = [&](auto&& self, const yaml_node_t* mapping, unsigned level) -> Json {
                    if (level > 64 || ++visited > 100000) throw std::runtime_error("YAML is nested too deeply or has too many entries");
                    if (mapping->type != YAML_MAPPING_NODE) return nullptr;
                    Json keys = Json::object();
                    for (auto pair = mapping->data.mapping.pairs.start; pair != mapping->data.mapping.pairs.top; ++pair) {
                        auto key = yaml_document_get_node(&document, pair->key);
                        if (key->type == YAML_SCALAR_NODE) {
                            keys[scalar(key)] = self(self, yaml_document_get_node(&document, pair->value), level + 1);
                        }
                    }
                    return keys;
                };
                auto keys = prototype.size() > 1 ? collect_keys(collect_keys, row, depth + 1) : Json();
                auto shape = prototype.empty() ? 0 : settings_row_index(prototype, keys, index);
                auto type = prototype.empty() ? Json("") : prototype[shape];
                const auto& definition = type.is_object() ? schemas[shape] : declaration;
                result.push_back(self(self, row, definition, type,
                    path + '[' + std::to_string(index) + ']', depth + 1));
            }
            return result;
        }
        if (node->type != YAML_SCALAR_NODE) return invalid("a scalar value");
        auto text = scalar(node);
        if (prototype.is_boolean()) {
            if (text == "false" || text == "False" || text == "FALSE" || text == "0") return false;
            if (text == "true" || text == "True" || text == "TRUE" || text == "1") return true;
            return invalid("true or false");
        }
        const auto decimal = declaration.value("float", false);
        if (prototype.is_number_integer() || decimal) {
            double numeric = 0;
            if (decimal) {
                char* end;
                numeric = std::strtod(text.c_str(), &end);
                if (text.empty() || end != text.c_str() + text.size() || !std::isfinite(numeric)) return invalid("a decimal number");
            } else {
                int integer;
                auto [end, error] = std::from_chars(text.data(), text.data() + text.size(), integer);
                if (error != std::errc{} || end != text.data() + text.size() || node->data.scalar.style != YAML_PLAIN_SCALAR_STYLE) {
                    return invalid("an integer");
                }
                numeric = integer;
            }
            if (numeric < declaration.value("min", -HUGE_VAL) || numeric > declaration.value("max", HUGE_VAL)) {
                return invalid("a number within its declared range");
            }
            return decimal ? Json(text) : Json(static_cast<int>(numeric));
        }
        const auto format = declaration.value("format", "");
        if (!accepted.empty() && !declaration.contains("options") && !declaration.value("dynamicSelect", false) && !fits_format(format, text)
            && std::ranges::none_of(accepted, [&](const Json& flat) { return flat.contains(path) && flat[path] == text; })) {
            return invalid(expected_text(format) + ", or nothing");
        }
        return text;
    };
    const auto result = parse_node(parse_node, yaml_document_get_root_node(&document), schema, setting_defaults(schema), "", 0);
    yaml_document_t extra{};
    parse(extra);
    auto dispose_extra = std::unique_ptr<yaml_document_t, decltype(&yaml_document_delete)>(&extra, yaml_document_delete);
    if (yaml_document_get_root_node(&extra)) throw std::runtime_error("Use one YAML document for settings");
    return result;
}
}  // namespace kit
