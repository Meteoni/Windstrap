// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "common.hpp"
#include <functional>

namespace kit {
inline constexpr const char* upstream_tag = "2.0.0-alpha.8";
inline constexpr const char* upstream_commit = "7413a57a3f964a6e0e11f491f388da103d947a5d";
fs::path compiler_for_project(const Json& project, const fs::path& project_directory, const fs::path& data_directory);
std::string compiler_version(const fs::path& compiler, const fs::path& support, const fs::path& diagnostics = {});
Json parse_source(const fs::path& support, std::string_view source, const std::string& language = "en");
std::string new_app_id();

struct ModuleBuildError : std::runtime_error {
    fs::path source, log;
    ModuleBuildError(const std::string& message, fs::path source, fs::path log)
        : std::runtime_error(message), source(std::move(source)), log(std::move(log)) {}
};

void bundle(const Json& project, const fs::path& project_directory, const fs::path& kit_directory,
    const std::function<void(std::wstring_view)>& progress);
}  // namespace kit
