// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "common.hpp"
#include <functional>

namespace kit {
inline constexpr const char* upstream_tag = "2.0.0-alpha.8";
inline constexpr const char* upstream_commit = "7413a57a3f964a6e0e11f491f388da103d947a5d";
// The Clang version of the pinned Windhawk release, which bundles are tested with.
inline constexpr auto tested_compiler = "20.1.3";
// The clang++.exe in a Windhawk folder, a compiler folder, or its bin folder. Files are returned as they are.
fs::path compiler_in(const fs::path& path);
fs::path compiler_for_project(const Json& project, const fs::path& project_directory, const fs::path& data_directory);
std::string compiler_version(const fs::path& compiler, const fs::path& support, const fs::path& diagnostics = {});
Json parse_source(const fs::path& support, std::string_view source, const std::string& language = "en");
std::string new_app_id();

// What the Bundler can tell from a mod's source. A build checks the compiled mod instead.
struct SourceTraits {
    bool injected = false;  // Runs inside the processes it targets instead of in its own.
    bool tray_menu = false; // Opens a menu from its own tray icon.
    std::vector<std::string> menu_items; // The labels it adds to menus. A separator is empty.
};
SourceTraits source_traits(std::string_view source);

struct ModuleBuildError : std::runtime_error {
    fs::path source, log;
    ModuleBuildError(const std::string& message, fs::path source, fs::path log)
        : std::runtime_error(message), source(std::move(source)), log(std::move(log)) {}
};

void bundle(const Json& project, const fs::path& project_directory, const fs::path& kit_directory,
    const std::function<void(std::wstring_view)>& progress);
}  // namespace kit
