// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "common.hpp"
#include <functional>

namespace kit {
inline constexpr const char* upstream_tag = "2.0.0-beta.1";
inline constexpr const char* upstream_commit = "1b0004cf9099d13b8020672d6130d4809e914a84";
// The Clang version of the pinned Windhawk release, which bundles are tested with.
inline constexpr auto tested_compiler = "20.1.3";
// The clang++.exe in a Windhawk folder, a compiler folder, or its bin folder. Other paths are returned as they are.
fs::path compiler_in(const fs::path& path);
// The compiler that WINDSTRAP_COMPILER names, the last choice, or what is installed. Without one, this is a Windhawk folder that lacks it, or nothing.
fs::path default_compiler(const fs::path& data_directory);
// Why a path can't be a compiler, or nothing if it can.
std::string compiler_problem(const fs::path& compiler);
std::string compiler_version(const fs::path& compiler, const fs::path& support, const fs::path& diagnostics = {}, HANDLE cancel = nullptr);
Json parse_source(const fs::path& support, std::string_view source, const std::string& language = "en");
std::string new_app_id();

// What the Bundler can tell from a mod's source. A build checks the compiled mod instead.
struct SourceTraits {
    std::vector<std::string> targets; // The programs it loads into, besides its own process.
    bool tray_menu = false; // Opens a menu from its own tray icon.
    std::vector<std::string> menu_items; // The labels it adds to menus. A separator is empty.
};
SourceTraits source_traits(std::string_view source, const Json& metadata);
// Whether a mod's code names registry keys, files or programs of Windhawk itself, which an app doesn't have.
bool uses_windhawk(std::string source);

struct ModuleBuildError : std::runtime_error {
    fs::path source, log;
    ModuleBuildError(const std::string& message, fs::path source, fs::path log)
        : std::runtime_error(message), source(std::move(source)), log(std::move(log)) {}
};

struct AppRunning : std::runtime_error { AppRunning() : std::runtime_error("The app is running.") {} };

bool valid_app_name(const std::string& name);
// Why the project's output folder can't be used, or nothing if it can.
std::string output_problem(const Json& project, const fs::path& project_directory);
// Clean up what a build that ended abruptly left beside the output.
void remove_leftovers(const Json& project, const fs::path& project_directory);
// Ask the app in the output folder to quit. Throws if it keeps running.
void quit_output(const Json& project, const fs::path& project_directory, HANDLE cancel);

// Setting the cancel event stops the build, unless it is already publishing.
void bundle(const Json& project, const fs::path& project_directory, const fs::path& kit_directory, const fs::path& compiler,
    const std::function<void(std::wstring_view)>& progress, HANDLE cancel = nullptr);
}  // namespace kit
