// SPDX-License-Identifier: GPL-3.0-only
#include "authoring.hpp"
#include "builds.hpp"
#include "host_ipc.hpp"
#include "process.hpp"
#include "settings_model.hpp"
#include "tray_model.hpp"
#include <bcrypt.h>
#include <objbase.h>
#include <shellapi.h>
#include <tlhelp32.h>
#include <algorithm>
#include <array>
#include <cstring>
#include <cwctype>
#include <limits>
#include <map>
#include <ranges>
#include <regex>
#include <set>

using namespace kit;

fs::path kit::compiler_in(const fs::path& path) {
    std::error_code ignored;
    if (_wcsicmp(path.filename().c_str(), L"windhawk.exe") == 0) return compiler_in(path.parent_path());
    if (fs::is_directory(path, ignored)) for (auto inside : {L"Compiler/bin/clang++.exe", L"bin/clang++.exe", L"clang++.exe"}) {
        if (fs::is_regular_file(path / inside, ignored)) return (path / inside).lexically_normal();
    }
    return path;
}

// Folders that can hold Windhawk: where a copy is running or installed, then the usual places.
static std::vector<fs::path> windhawk_folders() {
    std::vector<fs::path> folders;
    wchar_t path[32768];
    if (GetEnvironmentVariableW(L"WINDHAWK_SDK", path, ARRAYSIZE(path))) folders.emplace_back(path);
    Handle processes(CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0));
    PROCESSENTRY32W entry{sizeof(entry)};
    if (processes.get() != INVALID_HANDLE_VALUE) for (BOOL more = Process32FirstW(processes.get(), &entry); more; more = Process32NextW(processes.get(), &entry)) {
        if (_wcsicmp(entry.szExeFile, L"windhawk.exe")) continue;
        Handle process(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, entry.th32ProcessID));
        DWORD length = ARRAYSIZE(path);
        if (process && QueryFullProcessImageNameW(process.get(), 0, path, &length)) folders.push_back(fs::path(path).parent_path());
    }
    DWORD size = sizeof(path);
    if (!RegGetValueW(HKEY_LOCAL_MACHINE, L"SYSTEM\\CurrentControlSet\\Services\\Windhawk", L"ImagePath", RRF_RT_REG_SZ | RRF_RT_REG_EXPAND_SZ,
            nullptr, path, &size)) {
        int count = 0;
        if (auto command = CommandLineToArgvW(path, &count)) {
            if (count) folders.push_back(fs::path(command[0]).parent_path());
            LocalFree(command);
        }
    }
    for (PCWSTR variable : {L"ProgramFiles", L"LOCALAPPDATA", L"USERPROFILE"}) {
        const auto length = GetEnvironmentVariableW(variable, path, ARRAYSIZE(path));
        if (length && length < ARRAYSIZE(path)) for (auto name : {L"Windhawk", L"Portable Programs/Windhawk"}) folders.push_back(fs::path(path) / name);
    }
    return folders;
}

fs::path kit::default_compiler(const fs::path& data_directory) {
    wchar_t path[32768];
    DWORD length = GetEnvironmentVariableW(L"WINDSTRAP_COMPILER", path, ARRAYSIZE(path));
    if (length && length < ARRAYSIZE(path)) return compiler_in(fs::absolute(path));
    std::error_code ignored;
    try {
        if (const auto remembered = load_json(data_directory / L"compiler.json").value("compiler", ""); !remembered.empty()) {
            // The remembered compiler can move or be removed. Look for another one then.
            auto candidate = (data_directory / wide(remembered)).lexically_normal();
            if (fs::is_regular_file(candidate, ignored)) return candidate;
        }
    } catch (const std::exception&) {} // A damaged file only loses the choice.
    fs::path incomplete;
    for (const auto& folder : windhawk_folders()) {
        if (auto candidate = folder / L"Compiler/bin/clang++.exe"; fs::is_regular_file(candidate, ignored)) return candidate;
        if (incomplete.empty() && fs::is_regular_file(folder / L"windhawk.exe", ignored)) incomplete = folder;
    }
    return incomplete;
}

std::string kit::compiler_problem(const fs::path& compiler) {
    std::error_code ignored;
    if (compiler.empty()) return "Install Windhawk with its development tools, or choose its folder.";
    if (fs::is_regular_file(compiler / L"windhawk.exe", ignored)) return "Windhawk's development tools are not installed.";
    auto name = compiler.filename().wstring();
    CharLowerBuffW(name.data(), static_cast<DWORD>(name.size()));
    if (name.ends_with(L"clang++.exe") && fs::is_regular_file(compiler, ignored)) return {};
    return "Windhawk's compiler was not found in " + utf8(compiler.wstring());
}

// Convert BOM-marked UTF-16 once so parsing and compilation see the same text.
static std::string source_as_utf8(std::string_view source) {
    if (source.size() > (std::numeric_limits<int>::max)()) throw std::runtime_error("Mod source is too large");
    if (source.starts_with(std::string_view("\xff\xfe\0\0", 4)) ||
        source.starts_with(std::string_view("\0\0\xfe\xff", 4))) {
        throw std::runtime_error("Mod source is UTF-32. Save it as UTF-8 or UTF-16 with a byte-order mark.");
    }
    const bool little_endian = source.starts_with("\xff\xfe");
    if (little_endian || source.starts_with("\xfe\xff")) {
        source.remove_prefix(2);
        if (source.size() % 2) throw std::runtime_error("Mod source contains incomplete UTF-16 text");
        std::wstring text(source.size() / 2, L'\0');
        for (size_t i = 0; i < text.size(); ++i) {
            auto first = static_cast<unsigned char>(source[i * 2]);
            auto second = static_cast<unsigned char>(source[i * 2 + 1]);
            text[i] = static_cast<wchar_t>(little_endian ? (second << 8) | first : (first << 8) | second);
        }
        return utf8(text);
    }
    if (!source.empty() && !MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS,
            source.data(), static_cast<int>(source.size()), nullptr, 0)) {
        throw std::runtime_error("Mod source must be UTF-8 or UTF-16 with a byte-order mark.");
    }
    return std::string(source);
}

// What a mod reads for a setting that isn't set, in the shape of a declared value.
static Json unset_value(const Json& declared) {
    if (declared.is_string()) return "";
    if (declared.is_boolean()) return false;
    if (declared.is_number()) return 0;
    if (declared.empty() || !declared.front().is_object()) return declared.empty() ? declared : Json::array({unset_value(declared.front())});
    auto group = declared;
    for (auto& field : group) field["value"] = unset_value(field.at("value"));
    return group;
}

// Windhawk shows every item of a list of groups with the fields of the first item, and their names, options, formats, and conditions.
static void follow_first_item(const Json& declared, Json& fields) {
    auto own = std::exchange(fields, Json::array());
    for (const auto& first : declared) {
        const auto& pattern = first.at("value");
        const auto field = std::ranges::find_if(own, [&](const Json& candidate) { return candidate.at("key") == first.at("key"); });
        auto value = field == own.end() ? unset_value(pattern) : std::move((*field)["value"]);
        if (field != own.end()) own.erase(field);
        if (value.is_array() && !value.empty() && pattern.is_array() && !pattern.empty()) {
            if (value.front().is_array() && pattern.front().is_array()) for (auto& item : value) follow_first_item(pattern.front(), item);
            else if (value.front().is_object() && pattern.front().is_object()) follow_first_item(pattern, value);
        }
        fields.push_back(first);
        fields.back()["value"] = std::move(value);
    }
    for (auto& field : own) fields.push_back(std::move(field));
}

static Json parse_utf8_source(const fs::path& support, std::string_view source, const std::string& language = "en") {
    const auto core_path = support / L"windhawk-core.dll";
    HMODULE core = LoadLibraryExW(core_path.c_str(), nullptr, LOAD_LIBRARY_SEARCH_DLL_LOAD_DIR | LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!core) win_error("Cannot load windhawk-core.dll");
    auto release_core = [](std::remove_pointer_t<HMODULE>* module) { FreeLibrary(module); };
    std::unique_ptr<std::remove_pointer_t<HMODULE>, decltype(release_core)> library(core, release_core);
    auto invoke = reinterpret_cast<char*(*)(const char*)>(GetProcAddress(core, "WhCoreInvokeStateless"));
    auto release = reinterpret_cast<void(*)(char*)>(GetProcAddress(core, "WhCoreFree"));
    auto info = reinterpret_cast<char*(*)()>(GetProcAddress(core, "WhCoreGetInfoJson"));
    if (!invoke || !release || !info) throw std::runtime_error("Cannot load windhawk-core.dll");
    std::unique_ptr<char, decltype(release)> version(info(), release);
    if (!version || std::string_view(version.get()).find(upstream_tag) == std::string_view::npos) {
        throw std::runtime_error(std::string("Windstrap needs the parser from Windhawk ") + upstream_tag);
    }
    if (source.starts_with("\xef\xbb\xbf")) source.remove_prefix(3);
    Json request = {{"command", "parseModSource"}, {"params", {{"source", source}, {"language", language}}}};
    std::unique_ptr<char, decltype(release)> response(invoke(request.dump().c_str()), release);
    if (!response) throw std::runtime_error("Windhawk parser returned no response");
    auto result = Json::parse(response.get());
    if (!result.at("ok").get<bool>()) throw std::runtime_error(result.at("error").dump());
    auto parsed = std::move(result["result"]);
    const auto& errors = parsed.at("errors");
    for (auto section : {"metadata", "initialSettings"}) {
        if (errors.contains(section)) throw std::runtime_error(errors.at(section).get<std::string>());
    }
    if (!parsed["metadata"].is_object() || !parsed["metadata"].contains("id")) throw std::runtime_error("Missing Windhawk mod ID");
    if (parsed["initialSettings"].is_null()) parsed["initialSettings"] = Json::array();
    follow_first_item(Json(parsed["initialSettings"]), parsed["initialSettings"]);
    return parsed;
}

Json kit::parse_source(const fs::path& support, std::string_view source, const std::string& language) {
    return parse_utf8_source(support, source_as_utf8(source), language);
}

SourceTraits kit::source_traits(std::string_view bytes, const Json& metadata) {
    const auto source = source_as_utf8(bytes);
    SourceTraits traits;
    const bool own_process = has_own_process(metadata, source.find("WhTool_Mod") != source.npos);
    traits.targets = target_programs(metadata, own_process);
    traits.tray_menu = own_process && source.find("Shell_NotifyIcon") != source.npos && source.find("TrackPopupMenu") != source.npos;
    for (size_t at = 0; traits.tray_menu && (at = source.find("AppendMenu", at)) != source.npos; ++at) {
        auto call = std::string_view(source).substr(at, 400);
        call = call.substr(0, call.find(";"));
        if (call.find("MF_SEPARATOR") != call.npos) { traits.menu_items.emplace_back(); continue; }
        auto start = call.find("L\"");
        if (start == call.npos) { traits.menu_items.emplace_back("…"); continue; } // Only known at run time.
        std::string label;
        for (size_t index = start + 2; index < call.size() && call[index] != '"'; ++index) {
            if (call[index] == '\\' && index + 1 < call.size()) {
                if (call[++index] == 't') break; // The rest is a keyboard shortcut.
                label += call[index];
            } else if (call[index] != '&') label += call[index];
        }
        if (!label.empty()) traits.menu_items.push_back(std::move(label));
    }
    return traits;
}

bool kit::uses_windhawk(std::string source) {
    std::ranges::transform(source, source.begin(), [](unsigned char character) { return static_cast<char>(std::tolower(character)); });
    // As they are written in code. Many mods only compare the name of a program with windhawk.exe, which does no harm.
    return std::ranges::any_of(std::array{R"(windhawk\\engine)", R"(windhawk\\settings)", R"(windhawk\\modswritable)", R"(\\engine\\mods)",
        R"(\\windhawk.ini)", R"(\\engine.ini)", R"(\\windhawk.exe)"}, [&](auto part) { return source.find(part) != source.npos; });
}

std::string kit::new_app_id() {
    GUID guid;
    if (FAILED(CoCreateGuid(&guid))) throw std::runtime_error("Could not create app ID");
    wchar_t text[40];
    StringFromGUID2(guid, text, ARRAYSIZE(text));
    std::wstring_view value(text);
    return utf8(value.substr(1, value.size() - 2));
}

static std::string sha256(std::string_view bytes) {
    if (bytes.size() > ULONG_MAX) throw std::runtime_error("File exceeds hash input limit");
    std::array<UCHAR, 32> digest{};
    BCRYPT_ALG_HANDLE algorithm;
    if (BCryptOpenAlgorithmProvider(&algorithm, BCRYPT_SHA256_ALGORITHM, nullptr, 0) < 0) {
        throw std::runtime_error("Could not open SHA-256 provider");
    }
    BCRYPT_HASH_HANDLE hash{};
    auto status = BCryptCreateHash(algorithm, &hash, nullptr, 0, nullptr, 0, 0);
    if (status >= 0) {
        status = BCryptHashData(hash, reinterpret_cast<PUCHAR>(const_cast<char*>(bytes.data())), static_cast<ULONG>(bytes.size()), 0);
        if (status >= 0) status = BCryptFinishHash(hash, digest.data(), static_cast<ULONG>(digest.size()), 0);
        BCryptDestroyHash(hash);
    }
    BCryptCloseAlgorithmProvider(algorithm, 0);
    if (status < 0) throw std::runtime_error("Could not calculate SHA-256");
    std::string result;
    for (auto byte : digest) {
        result += "0123456789abcdef"[byte >> 4];
        result += "0123456789abcdef"[byte & 15];
    }
    return result;
}

struct PeImage {
    std::set<std::string> exports;
    std::map<std::string, std::vector<std::string>> imports;
    bool delay_loads = false;
    bool uses(const std::string& dll, std::string_view symbol) const {
        auto found = imports.find(dll);
        return found != imports.end() && std::ranges::find(found->second, symbol) != found->second.end();
    }
};

// Resolve PE addresses against raw section data without executing the image.
static PeImage inspect_pe(std::string_view bytes, WORD machine = IMAGE_FILE_MACHINE_AMD64) {
    auto read = [&]<typename T>(size_t offset) {
        if (offset > bytes.size() || sizeof(T) > bytes.size() - offset) throw std::runtime_error("Truncated PE image");
        T result;
        memcpy(&result, bytes.data() + offset, sizeof(T));
        return result;
    };
    auto dos = read.operator()<IMAGE_DOS_HEADER>(0);
    if (dos.e_magic != IMAGE_DOS_SIGNATURE || dos.e_lfanew < 0) throw std::runtime_error("Invalid PE image");
    auto nt = read.operator()<IMAGE_NT_HEADERS64>(dos.e_lfanew);
    if (nt.Signature != IMAGE_NT_SIGNATURE || nt.FileHeader.Machine != machine) throw std::runtime_error("The PE image has an unexpected architecture");
    const bool is_32_bit = machine == IMAGE_FILE_MACHINE_I386;
    size_t section_table = dos.e_lfanew + offsetof(IMAGE_NT_HEADERS64, OptionalHeader) + nt.FileHeader.SizeOfOptionalHeader;
    auto offset = [&](DWORD rva) -> size_t {
        for (unsigned index = 0; index < nt.FileHeader.NumberOfSections; ++index) {
            auto section = read.operator()<IMAGE_SECTION_HEADER>(section_table + index * sizeof(IMAGE_SECTION_HEADER));
            if (rva >= section.VirtualAddress && rva - section.VirtualAddress < section.SizeOfRawData) {
                return size_t(section.PointerToRawData) + (rva - section.VirtualAddress);
            }
        }
        throw std::runtime_error("Invalid PE directory address");
    };
    auto name = [&](DWORD rva) {
        auto start = offset(rva);
        auto end = bytes.find('\0', start);
        if (end == std::string_view::npos) throw std::runtime_error("Invalid PE name");
        return std::string(bytes.substr(start, end - start));
    };
    PeImage image;
    const auto nt32 = read.operator()<IMAGE_NT_HEADERS32>(dos.e_lfanew);
    auto directories = is_32_bit ? nt32.OptionalHeader.DataDirectory : nt.OptionalHeader.DataDirectory;
    if (auto rva = directories[IMAGE_DIRECTORY_ENTRY_EXPORT].VirtualAddress) {
        auto table = read.operator()<IMAGE_EXPORT_DIRECTORY>(offset(rva));
        if (table.NumberOfNames) {
            auto names = offset(table.AddressOfNames);
            for (DWORD index = 0; index < table.NumberOfNames; ++index) {
                image.exports.insert(name(read.operator()<DWORD>(names + size_t(index) * sizeof(DWORD))));
            }
        }
    }
    if (auto rva = directories[IMAGE_DIRECTORY_ENTRY_IMPORT].VirtualAddress) {
        auto descriptor = offset(rva);
        for (;; descriptor += sizeof(IMAGE_IMPORT_DESCRIPTOR)) {
            auto entry = read.operator()<IMAGE_IMPORT_DESCRIPTOR>(descriptor);
            if (!entry.Name) break;
            auto dll = name(entry.Name);
            for (auto& character : dll) if (character >= 'A' && character <= 'Z') character += 'a' - 'A';
            auto& symbols = image.imports[dll];
            for (auto thunk = offset(entry.OriginalFirstThunk ? entry.OriginalFirstThunk : entry.FirstThunk);; thunk += is_32_bit ? sizeof(DWORD) : sizeof(ULONGLONG)) {
                const ULONGLONG symbol = is_32_bit ? read.operator()<DWORD>(thunk) : read.operator()<ULONGLONG>(thunk);
                if (!symbol) break;
                const bool ordinal = is_32_bit ? IMAGE_SNAP_BY_ORDINAL32(symbol) : IMAGE_SNAP_BY_ORDINAL64(symbol);
                symbols.push_back(ordinal ? "#" + std::to_string(IMAGE_ORDINAL64(symbol))
                    : name(static_cast<DWORD>(symbol) + sizeof(WORD)));
            }
        }
    }
    image.delay_loads = directories[IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT].VirtualAddress != 0;
    return image;
}

// A processor architecture that mods are compiled for, with Windhawk's name for its folder.
struct Architecture {
    PCWSTR target, folder, exported;
    WORD machine;
    // Files for x64 are kept directly in their folder, and others in a folder inside it.
    fs::path in(const fs::path& parent) const { return machine == IMAGE_FILE_MACHINE_AMD64 ? parent : parent / folder; }
};
static constexpr Architecture x64{L"--target=x86_64-w64-mingw32", L"64", L"x64", IMAGE_FILE_MACHINE_AMD64},
    x86{L"--target=i686-w64-mingw32", L"32", L"x86", IMAGE_FILE_MACHINE_I386},
    arm64{L"--target=aarch64-w64-mingw32", L"arm64", L"arm64", IMAGE_FILE_MACHINE_ARM64};

// Follow Windhawk's compile_targets.rs: a mod without @architecture is built for x86 and x86-64, and x86-64 includes ARM64 where it's enabled.
static std::vector<Architecture> architectures(const Json& metadata, bool with_arm64) {
    const auto listed = metadata.value("architecture", std::vector<std::string>{});
    auto lists = [&](std::string_view name) { return std::ranges::find(listed, name) != listed.end(); };
    const bool all = listed.empty();
    std::vector<Architecture> result;
    if (all || lists("x86-64") || lists("amd64")) result.push_back(x64);
    if (all || lists("x86")) result.push_back(x86);
    if (with_arm64 && (all || lists("x86-64") || lists("arm64"))) result.push_back(arm64);
    return result;
}

// Compile and link against the headers and import library used by actual bundles.
std::string kit::compiler_version(const fs::path& compiler, const fs::path& support, const fs::path& diagnostics, HANDLE cancel) {
    if (const auto problem = compiler_problem(compiler); !problem.empty()) throw std::runtime_error(problem);
    auto directory = fs::temp_directory_path() / (L"Windstrap-" + wide(new_app_id()));
    fs::create_directory(directory);
    auto cleanup = [](fs::path* path) { std::error_code ignored; fs::remove_all(*path, ignored); };
    std::unique_ptr<fs::path, decltype(cleanup)> probe(&directory, cleanup);
    auto version_log = (diagnostics.empty() ? directory : diagnostics) / L"compiler-version.txt";
    auto probe_log = (diagnostics.empty() ? directory : diagnostics) / L"compiler-probe.log";
    if (run_logged(compiler, {L"--driver-mode=g++", L"--version"}, directory, version_log, cancel, 60000)) {
        throw std::runtime_error("Could not query the compiler.\n" + read_file(version_log));
    }
    auto version = read_file(version_log);
    if (version.find("clang version") == version.npos) throw std::runtime_error("This isn't Windhawk's compiler: " + utf8(compiler.wstring()));
    version.resize((std::min)(version.size(), version.find_first_of("\r\n")));
    const auto source = directory / L"probe.cpp";
    const auto dll = directory / L"probe.dll";
    write_file(source, "#include <windhawk_api.h>\n#include <string>\n"
        "extern \"C\" __declspec(dllexport) int probe() { return Wh_GetIntSetting(L\"probe\") + std::wstring(L\"x64\").size(); }\n");
    if (run_logged(compiler, {L"--driver-mode=g++", x64.target, L"-std=c++23", L"-fuse-ld=lld", L"-stdlib=libc++",
            L"-DUNICODE", L"-D_UNICODE", L"-DWH_MOD", L"-mguard=cf-nochecks", L"-shared", L"-static",
            L"-I", (support / L"include").wstring(), source.wstring(), (support / L"windhawk.lib").wstring(), L"-o", dll.wstring()},
            directory, probe_log, cancel, 120000)) {
        throw std::runtime_error("This compiler could not build a Windows x64 DLL. Choose the one that comes with Windhawk.\n" + read_file(probe_log));
    }
    if (!inspect_pe(read_file(dll)).imports.contains("windhawk.dll")) {
        throw std::runtime_error("The selected compiler did not produce a Windhawk-compatible DLL");
    }
    return version;
}

// The compiler argument order and compatibility includes follow Windhawk's
// GPL-3.0 flags.rs at the pinned revision. Compile the same UTF-8 snapshot used for parsing.
static std::vector<std::wstring> compiler_args(const Architecture& arch, const Json& metadata, const fs::path& support,
    const fs::path& source, const fs::path& original, const fs::path& result, bool windstrap) {
    const auto id = metadata.at("id").get<std::string>();
    const auto version = metadata.value("version", "1.0");
    std::vector<std::wstring> options;
    std::wstring token;
    wchar_t delimiter = 0;
    for (auto character : wide(metadata.value("compilerOptions", "")) + L" ") {
        if ((character == L'\'' || character == L'"') && (!delimiter || delimiter == character)) {
            delimiter = delimiter ? 0 : character;
        } else if (!delimiter && iswspace(character)) {
            if (!token.empty()) options.push_back(std::exchange(token, {}));
        } else token += character;
    }
    if (delimiter) throw std::runtime_error("Unclosed quote in @compilerOptions");
    for (const auto& option : options) {
        if (option.starts_with(L"-o") || option.starts_with(L"--output") || option.starts_with(L"@") ||
            option.starts_with(L"-Xlinker") || option.starts_with(L"--for-linker") ||
            (option.starts_with(L"-Wl,") && option.find(L",-o") != std::wstring::npos)) {
            throw std::runtime_error("Unsupported compiler option: " + utf8(option));
        }
    }
    std::vector<std::wstring> args{L"--driver-mode=g++", arch.target, L"-std=c++23", L"-fuse-ld=lld", L"-stdlib=libc++",
        L"-O2", L"-ffp-exception-behavior=maytrap", L"-mguard=cf-nochecks", L"-shared", L"-static"};
    if (std::ranges::none_of(options, [](const auto& arg) { return arg.starts_with(L"-g") && arg != L"-g0"; })) args.push_back(L"-s");
    args.insert(args.end(), {L"-DUNICODE", L"-D_UNICODE", L"-Wno-unneeded-internal-declaration", L"-Wno-deprecated-declarations"});
    if (id != "classic-taskdlg-fix" || version != "1.1.0") {
        args.insert(args.end(), {L"-DWINVER=0x0A00", L"-D_WIN32_WINNT=0x0A00", L"-D_WIN32_IE=0x0A00", L"-DNTDDI_VERSION=0x0A000008"});
    }
    auto literal = [](const std::string& value) {
        std::wstring result = L"L\"";
        for (auto character : wide(value)) {
            if (character == L'\\' || character == L'"') result += L'\\';
            result += character;
        }
        return result + L'"';
    };
    args.insert(args.end(), {L"-D__USE_MINGW_ANSI_STDIO=0", L"-DWH_MOD", L"-DWH_MOD_ID=" + literal(id),
        L"-DWH_MOD_VERSION=" + literal(version), L"-DWH_WINDHAWK_VERSION=0x02000000",
        L"-I", (support / L"include").wstring(), L"-iquote", original.parent_path().wstring(),
        source.wstring(), (arch.in(support) / L"windhawk.lib").wstring(), L"-include", L"windhawk_api.h",
        L"-Wl,--export-all-symbols", L"-o", result.wstring()});
    if (windstrap) args.insert(args.end(), {L"-DWINDSTRAP=1", L"-include", L"windstrap_api.h"});
    args.insert(args.end(), options.begin(), options.end());
    // The static C++ library needs it, and Clang leaves it out for mods that link windowsapp.
    args.push_back(L"-lkernel32");
    auto identity = id + '\n' + version;
    if (identity == "chrome-ui-tweaks\n1.0.0" || identity == "sib-plusplus-tweaker\n0.7.1") args.insert(args.end(), {L"-include", L"atomic"});
    if (identity == "chrome-ui-tweaks\n1.0.0") args.insert(args.end(), {L"-include", L"optional"});
    if (identity == "classic-explorer-treeview\n1.1.3" || identity == "sysdm-general-tab\n1.1") args.insert(args.end(), {L"-include", L"cmath"});
    if (identity == "ce-disable-process-button-flashing\n1.0.1" || identity == "windows-7-clock-spacing\n1.0.0") args.insert(args.end(), {L"-include", L"vector"});
    if (identity == "explorer-toolbar-links-item\n1.1.1" || identity == "hide-titlebar-elements\n1.0") args.push_back(L"-DWH_NO_CALLBACK_PROTOTYPES");
    return args;
}

static std::wstring icon_type(const fs::path& icon) {
    for (auto type : {L".svg", L".png", L".ico"}) if (_wcsicmp(icon.extension().c_str(), type) == 0) return type;
    throw std::runtime_error("Icons must be SVG, PNG, or ICO files");
}

// What Explorer shows on the Details page of the app's program. See VS_VERSIONINFO.
static std::string version_info(const std::string& name, const std::string& version) {
    auto node = [](std::wstring_view key, std::string_view value, WORD value_length, WORD type, std::initializer_list<std::string> children) {
        std::string data(6, '\0');
        auto align = [&] { data.resize((data.size() + 3) / 4 * 4); };
        data.append(reinterpret_cast<const char*>(key.data()), key.size() * 2).append(2, '\0');
        align();
        data += value;
        for (const auto& child : children) { align(); data += child; }
        const WORD header[]{static_cast<WORD>(data.size()), value_length, type};
        memcpy(data.data(), header, sizeof(header));
        return data;
    };
    auto text = [&](std::wstring_view key, const std::string& value) {
        const auto wide_value = wide(value);
        return node(key, {reinterpret_cast<const char*>(wide_value.c_str()), wide_value.size() * 2 + 2}, static_cast<WORD>(wide_value.size() + 1), 1, {});
    };
    WORD parts[4]{};
    sscanf_s(version.c_str(), "%hu.%hu.%hu.%hu", &parts[0], &parts[1], &parts[2], &parts[3]);
    VS_FIXEDFILEINFO fixed{VS_FFI_SIGNATURE, VS_FFI_STRUCVERSION};
    fixed.dwFileVersionMS = fixed.dwProductVersionMS = MAKELONG(parts[1], parts[0]);
    fixed.dwFileVersionLS = fixed.dwProductVersionLS = MAKELONG(parts[3], parts[2]);
    fixed.dwFileFlagsMask = VS_FFI_FILEFLAGSMASK;
    fixed.dwFileOS = VOS_NT_WINDOWS32;
    fixed.dwFileType = VFT_APP;
    const WORD language[]{0x0409, 1200};
    return node(L"VS_VERSION_INFO", {reinterpret_cast<const char*>(&fixed), sizeof(fixed)}, sizeof(fixed), 0, {
        node(L"StringFileInfo", {}, 0, 1, {node(L"040904B0", {}, 0, 1, {
            text(L"FileDescription", name), text(L"FileVersion", version), text(L"ProductName", name), text(L"ProductVersion", version)})}),
        node(L"VarFileInfo", {}, 0, 1, {node(L"Translation", {reinterpret_cast<const char*>(language), sizeof(language)}, sizeof(language), 0, {})})});
}

struct Resource { WORD type, id; std::string data; };

// Write an Explorer icon and other resources into the selected launcher template.
static void brand_icon(const fs::path& application, const fs::path& icon, const std::vector<Resource>& others = {}, int retries = 40) {
    const auto bytes = read_file(icon);
    auto word = [&](size_t offset) { WORD value; memcpy(&value, &bytes[offset], 2); return value; };
    auto dword = [&](size_t offset) { DWORD value; memcpy(&value, &bytes[offset], 4); return value; };
    if (bytes.size() < 6 || word(0) != 0 || word(2) != 1 || word(4) == 0 || 6 + size_t(word(4)) * 16 > bytes.size()) {
        throw std::runtime_error("Select a valid Windows .ico file");
    }
    HANDLE update = BeginUpdateResourceW(application.c_str(), FALSE);
    if (!update) win_error("Open launcher resources");
    try {
        std::string group(bytes.data(), 6);
        for (WORD index = 0; index < word(4); ++index) {
            const size_t record = 6 + size_t(index) * 16;
            DWORD length = dword(record + 8), data = dword(record + 12);
            WORD icon_id = index + 100;
            if (!length || data > bytes.size() || length > bytes.size() - data) throw std::runtime_error("Invalid icon image size");
            if (!UpdateResourceW(update, MAKEINTRESOURCEW(3), MAKEINTRESOURCEW(icon_id), 0,
                    const_cast<char*>(bytes.data() + data), length)) win_error("Write launcher icon image");
            group.append(bytes.data() + record, 12);
            group.append(reinterpret_cast<const char*>(&icon_id), 2);
        }
        if (!UpdateResourceW(update, MAKEINTRESOURCEW(14), MAKEINTRESOURCEW(101), 0, group.data(), static_cast<DWORD>(group.size()))) {
            win_error("Write launcher icon group");
        }
        for (const auto& [type, id, data] : others) if (!UpdateResourceW(update, MAKEINTRESOURCEW(type), MAKEINTRESOURCEW(id), 0,
                const_cast<char*>(data.data()), static_cast<DWORD>(data.size()))) win_error("Write the app's resources");
    } catch (...) {
        EndUpdateResourceW(update, TRUE);
        throw;
    }
    if (EndUpdateResourceW(update, FALSE)) return;
    const auto error = GetLastError();
    // Another program, such as an antivirus, can still be reading the copied file.
    if (!retries || (error != ERROR_OPEN_FAILED && error != ERROR_SHARING_VIOLATION && error != ERROR_ACCESS_DENIED)) win_error("Cannot write the app's icon", error);
    Sleep(50);
    brand_icon(application, icon, others, retries - 1);
}

bool kit::valid_app_name(const std::string& name) {
    return !name.empty() && name.find_first_of("\\/:*?\"<>|") == name.npos && name.back() != '.' && name.back() != ' ';
}

static std::string checked_app_id(const Json& project) {
    auto id = project.at("appId").get<std::string>();
    if (!std::regex_match(id, std::regex("[a-fA-F0-9]{8}(-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}"))) throw std::runtime_error("Invalid app ID");
    return id;
}

// The name only depends on the app and its output, so a later build finds what an interrupted one left behind.
static fs::path work_folder(const fs::path& output, const std::string& app_id) { return output.parent_path() / (L".windstrap-" + wide(app_id)); }
static fs::path staged_app(const fs::path& work) { return work / L"portable/app"; }

// Windows only opens longer paths for programs that are made for them, which neither Settings nor the tools here are.
static void check_length(const fs::path& path) {
    if (path.native().size() >= MAX_PATH) throw std::runtime_error("Choose a folder with a shorter path. The app wouldn't work there.");
}

static fs::path output_folder(const Json& project, const fs::path& project_directory) {
    auto output = fs::absolute(project_directory / wide(project.at("output").get<std::string>())).lexically_normal();
    if (output != output.root_path() && !output.has_filename()) output = output.parent_path();
    if (output == output.root_path()) throw std::runtime_error("Choose a folder below the drive root.");
    // The linker replaces each % in the folder that it works in with a random character.
    if (output.parent_path().native().find(L'%') != std::wstring::npos) throw std::runtime_error("Choose a folder that isn't inside one with % in its name. The compiler can't write there.");
    // The longest files of every app. `bundle` checks those of the modules.
    for (const auto& file : {fs::path(L"ui/Microsoft.UI.Xaml/Assets/NoiseAsset_256x256_PNG.png"), L"ui" / fs::path(wide(project.value("name", "")) + L".exe")}) {
        check_length(output / L"app/00000000-000000" / file);
        check_length(staged_app(work_folder(output, project.value("appId", ""))) / file);
    }
    return output;
}
static fs::path export_folder(const fs::path& output) { return output.parent_path() / (output.filename().wstring() + L" Windhawk"); }

static constexpr auto export_catalog = L"build-identity.json";

static bool has_files(const fs::path& folder) {
    if (!fs::exists(folder)) return false;
    if ((GetFileAttributesW(folder.c_str()) & FILE_ATTRIBUTE_REPARSE_POINT) || !fs::is_directory(folder)) {
        throw std::runtime_error("Choose a regular folder: " + utf8(folder.wstring()));
    }
    return !fs::is_empty(folder);
}
// What is in a folder from before. Anything that isn't from this app is an error.
static std::vector<Build> earlier_builds(const fs::path& output, const std::string& app_id) {
    if (!has_files(output)) return {};
    auto found = builds(output, app_id);
    if (found.empty()) throw std::runtime_error("This folder already has other files: " + utf8(output.wstring()));
    return found;
}
static Json earlier_export(const fs::path& folder, const std::string& app_id) {
    if (!has_files(folder)) return Json::array();
    Json identity;
    try { identity = load_json(folder / export_catalog); } catch (const Json::exception&) {}
    if (!identity.is_object() || identity.value("appId", "") != app_id) throw std::runtime_error("This folder already has other files: " + utf8(folder.wstring()));
    return identity.at("inventory");
}

// The time in UTC, so that builds from anywhere sort. A clock that is behind doesn't make a build older than one that is there.
static std::wstring next_build(const std::vector<Build>& earlier) {
    SYSTEMTIME now;
    GetSystemTime(&now);
    wchar_t name[16];
    swprintf(name, ARRAYSIZE(name), L"%04d%02d%02d-%02d%02d%02d", now.wYear, now.wMonth, now.wDay, now.wHour, now.wMinute, now.wSecond);
    if (earlier.empty() || earlier.back().name < name) return name;
    auto digits = earlier.back().name;
    digits.erase(8, 1);
    return std::to_wstring(std::stoull(digits) + 1).insert(8, L"-");
}

// The files in a folder by the names that they get in the output, beginning with the catalog, which will list them.
static Json inventory(const fs::path& from, const fs::path& to, const fs::path& catalog) {
    auto files = Json::array({utf8((to / catalog).generic_wstring())});
    for (const auto& entry : fs::recursive_directory_iterator(from)) {
        if (entry.is_regular_file()) files.push_back(utf8((to / entry.path().lexically_relative(from)).generic_wstring()));
    }
    return files;
}
static void check_overwriting(const fs::path& folder, const Json& files, const Json& earlier) {
    for (const auto& file : files) if (fs::exists(folder / wide(file.get<std::string>())) && std::ranges::find(earlier, file) == earlier.end()) {
        throw std::runtime_error("Bundle would overwrite your file: " + file.get<std::string>());
    }
}

static void move_into_place(const fs::path& from, const fs::path& to, DWORD flags = 0) {
    for (int attempt = 0;; ++attempt) {
        if (MoveFileExW(from.c_str(), to.c_str(), MOVEFILE_WRITE_THROUGH | flags)) return;
        DWORD error = GetLastError();
        if (attempt == 60 || (error != ERROR_ACCESS_DENIED && error != ERROR_SHARING_VIOLATION)) {
            win_error(("Cannot write " + utf8(to.wstring()) + ". Close programs that use it").c_str(), error);
        }
        Sleep(100);
    }
}

// Replaces files in a folder so that the ones from before can come back.
struct Replacement {
    fs::path folder, earlier; // `earlier` keeps copies of what was there.
    std::vector<fs::path> placed;

    void place(const fs::path& from, const fs::path& file) {
        const auto to = (folder / file).make_preferred();
        for (const auto& target : {to, earlier / file}) fs::create_directories(target.parent_path());
        if (fs::exists(to)) fs::copy_file(to, earlier / file);
        move_into_place(from, to, MOVEFILE_REPLACE_EXISTING);
        placed.push_back(file);
    }
    // Returns the files that another program keeps in place. The first file lists the others, so it stays with them.
    std::string undo() {
        std::string left;
        std::error_code ignored;
        for (const auto& file : placed | std::views::reverse) {
            if (!left.empty() && file == placed.front()) break;
            const auto to = (folder / file).make_preferred();
            try {
                if (fs::exists(earlier / file)) move_into_place(earlier / file, to, MOVEFILE_REPLACE_EXISTING);
                else fs::remove(to);
            } catch (const std::exception&) { left += '\n' + utf8(to.wstring()); }
            for (auto parent = file.parent_path(); !parent.empty(); parent = parent.parent_path()) fs::remove(folder / parent, ignored); // Fails if there is anything else.
        }
        fs::remove(folder, ignored);
        return left;
    }
};

static void remove_folder(const fs::path& folder) {
    // The files for the zip can have longer paths than check_length allows. This form of a path has no limit.
    auto path = folder.native();
    if (!path.starts_with(L"\\\\")) path.insert(0, L"\\\\?\\");
    else if (!path.starts_with(L"\\\\?\\")) path.replace(0, 2, L"\\\\?\\UNC\\");
    std::error_code error;
    // A program that was just stopped, or an antivirus, can hold a file for a moment.
    for (int attempt = 0; fs::remove_all(path, error), error && attempt < 10; ++attempt) Sleep(50);
}

struct ReleaseMutexDeleter { void operator()(void* lock) const { ReleaseMutex(lock); } };
struct BuildLock {
    Handle mutex;
    std::unique_ptr<void, ReleaseMutexDeleter> held;
    explicit BuildLock(const std::string& app_id) : mutex(CreateMutexW(nullptr, FALSE, (L"Local\\WindhawkToolModKit.Build." + wide(app_id)).c_str())) {
        if (!mutex) win_error("Create app build lock");
        const auto wait = WaitForSingleObject(mutex.get(), 0);
        if (wait == WAIT_OBJECT_0 || wait == WAIT_ABANDONED) held.reset(mutex.get());
    }
};

static bool output_running(const fs::path& output) {
    Handle host(OpenMutexW(SYNCHRONIZE, FALSE, (L"Local\\" + portable_host_key(output)).c_str()));
    return host || GetLastError() == ERROR_ACCESS_DENIED; // An app that runs as administrator denies access.
}

std::string kit::output_problem(const Json& project, const fs::path& project_directory) {
    try { earlier_builds(output_folder(project, project_directory), project.value("appId", "")); }
    catch (const std::exception& error) { return error.what(); }
    return {};
}

void kit::remove_leftovers(const Json& project, const fs::path& project_directory) {
    const auto app_id = checked_app_id(project);
    BuildLock lock(app_id);
    if (!lock.held) return;
    if (const auto work = work_folder(output_folder(project, project_directory), app_id); fs::exists(work)) remove_folder(work);
}

void kit::quit_output(const Json& project, const fs::path& project_directory, HANDLE cancel) {
    const auto output = output_folder(project, project_directory);
    AllowSetForegroundWindow(ASFW_ANY); // The app's Settings window may have to ask about unsaved changes.
    ask_host(FindWindowW(host_window_class, portable_host_key(output).c_str()), HostAction::quit);
    for (int attempt = 0; output_running(output); ++attempt) {
        if (attempt == 100) throw std::runtime_error("The app is still running. If its Settings window asks about unsaved changes, answer it, or quit the app from its tray icon. Then bundle again.");
        if (WaitForSingleObject(cancel, 100) == WAIT_OBJECT_0) throw Canceled();
    }
}

void kit::bundle(const Json& project, const fs::path& project_directory, const fs::path& kit_directory, const fs::path& clang,
    const std::function<void(std::wstring_view)>& progress, HANDLE cancel) {
    if (project.value("version", 0) != 1 || !project.at("modules").is_array() || project.at("modules").empty()) {
        throw std::runtime_error("Add at least one .wh.cpp file to the version 1 project");
    }
    auto name = project.at("name").get<std::string>();
    const auto app_id = checked_app_id(project);
    if (!valid_app_name(name)) throw std::runtime_error("Enter an app name that can be used as a Windows filename");
    const auto app_version = project.value("appVersion", "");
    if (!app_version.empty() && !valid_app_name(app_version)) throw std::runtime_error("Enter a version that can be used in a Windows filename");
    const auto output = output_folder(project, project_directory);
    const auto data = kit_directory.parent_path() / L"data";
    const auto support = kit_directory / L"authoring";
    const auto scratch = work_folder(output, app_id);
    const auto stage = scratch / L"portable";
    const auto payload = staged_app(scratch), ui = payload / L"ui";
    const auto snapshots = scratch / L"snapshots";
    const auto export_stage = scratch / L"windhawk";
    const bool export_windhawk = project.value("exportWindhawk", false);
    auto diagnostics = data / L"build-logs" / wide(app_id);
    BuildLock lock(app_id);
    if (!lock.held) throw std::runtime_error("A build for this app is already running");
    remove_leftovers(project, project_directory);
    if (output_running(output)) throw AppRunning();
    fs::create_directories(diagnostics);
    const auto earlier = earlier_builds(output, app_id);
    const auto build = next_build(earlier);
    const auto exported = export_folder(output);
    const auto earlier_exported = export_windhawk ? earlier_export(exported, app_id) : Json::array();

    // Read every source and check what refers to the mods first, so mistakes show up before anything is compiled.
    struct Source { fs::path input, log; std::string filename, text; Json parsed; std::vector<Architecture> targets; };
    auto module_error = [](const Source& source, const std::exception& error) {
        std::ofstream details(source.log, std::ios::binary | std::ios::app);
        details << "\n" << source.filename << ": " << error.what() << "\n";
        return ModuleBuildError(source.filename + ": " + error.what(), source.input, source.log);
    };
    std::vector<Source> sources;
    std::set<std::string> ids;
    Json listed = Json::array();
    for (const auto& definition : project.at("modules")) {
        Source source;
        source.input = fs::absolute(project_directory / wide(definition.at("source").get<std::string>()));
        source.filename = utf8(source.input.filename().wstring());
        source.log = diagnostics / (std::to_wstring(sources.size() + 1) + L"-" + source.input.filename().wstring() + L".log");
        try {
            write_file(source.log, {});
            if (!source.filename.ends_with(".wh.cpp")) throw std::runtime_error("Expected a .wh.cpp source file");
            source.text = source_as_utf8(read_file(source.input));
            source.parsed = parse_utf8_source(support, source.text);
            const auto id = source.parsed.at("metadata").at("id").get<std::string>();
            if (!std::regex_match(id, std::regex("[a-z0-9][a-z0-9-]*")) || !ids.insert(id).second) {
                throw std::runtime_error("Invalid or duplicate mod ID: " + id);
            }

            source.targets = architectures(source.parsed.at("metadata"), project.value("arm64", false));
            if (source.targets.empty()) throw std::runtime_error("This mod is only for ARM64 PCs. Turn on support for them for the app.");
            listed.push_back(Json{{"id", id}});
        } catch (const std::exception& error) { throw module_error(source, error); }
        sources.push_back(std::move(source));
    }
    auto groups = group_definitions(project, listed);
    for (const auto& module : project.at("modules")) settings_layout(module);
    for (const auto& group : groups) settings_layout(group);
    auto tray = tray_definition(project, listed);
    size_t entries = sources.size();
    for (const auto& group : groups) entries -= group.at("modules").size() - 1;
    // An app with a single entry has no Home page.
    const auto backdrop = entries > 1 ? project.value("backdrop", "") : "";
    auto check_picture = [&](const std::string& picture) {
        if (!picture.empty() && !fs::is_regular_file(project_directory / wide(picture))) throw std::runtime_error("File not found: " + picture);
    };
    check_picture(project.value("icon", ""));
    if (backdrop != "wallpaper") check_picture(backdrop);
    for (const auto& module : project.at("modules")) check_picture(module.value("icon", ""));
    for (const auto& group : groups) check_picture(group.value("icon", ""));
    auto checkpoint = [cancel] { if (cancel && WaitForSingleObject(cancel, 0) == WAIT_OBJECT_0) throw Canceled(); };
    const bool admin = project.value("administrator", false);
    Json catalog = {{"version", 1}, {"appId", app_id}, {"name", name}, {"architecture", "x64"},
        {"administrator", admin}, {"upstream", upstream_commit}, {"modules", Json::array()}};
    if (!app_version.empty()) catalog["appVersion"] = app_version;
    try {
        fs::create_directories(payload);
        fs::copy(kit_directory / L"templates" / (admin ? L"administrator" : L"standard"), ui, fs::copy_options::recursive);
        auto filename = wide(name) + L".exe";
        fs::rename(ui / L"Launcher.exe", ui / filename);
        fs::rename(ui / L"Launcher.pri", ui / (wide(name) + L".pri"));
        fs::copy_file(support / L"StartBundle.exe", stage / filename);
        auto convert_icon = [&](const fs::path& picture, const std::wstring& stem, const std::string& name) {
            auto converted = scratch / (stem + L".ico");
            auto log = diagnostics / (stem + L".log");
            if (run_logged(support / L"IconConverter.exe", {picture.wstring(), converted.wstring()}, scratch, log, cancel)) {
                throw ModuleBuildError("Could not convert " + name + ": " + read_file(log), {}, log);
            }
            return converted;
        };
        auto icon = project.value("icon", "");
        auto app_icon = icon.empty() ? support / L"default.ico" : fs::absolute(project_directory / wide(icon));
        if (icon_type(app_icon) != L".ico") app_icon = convert_icon(app_icon, L"app-icon", "the app icon");
        auto privilege = admin ? "requireAdministrator" : "asInvoker";
        auto host_manifest = std::string(R"(<assembly xmlns="urn:schemas-microsoft-com:asm.v1" manifestVersion="1.0"><trustInfo xmlns="urn:schemas-microsoft-com:asm.v3"><security><requestedPrivileges><requestedExecutionLevel level=")")
            + privilege + R"(" uiAccess="false"/></requestedPrivileges></security></trustInfo>)"
            R"(<compatibility xmlns="urn:schemas-microsoft-com:compatibility.v1"><application><supportedOS Id="{8e0f7a12-bfb3-4fe8-b9a5-48fd50a15a9a}"/></application></compatibility>)"
            R"(<application xmlns="urn:schemas-microsoft-com:asm.v3"><windowsSettings><dpiAwareness xmlns="http://schemas.microsoft.com/SMI/2016/WindowsSettings">PerMonitorV2</dpiAwareness></windowsSettings></application></assembly>)";
        std::vector<Resource> resources{{24, 1, host_manifest}, {10, build_resource, utf8(build)}};
        if (!app_version.empty()) resources.push_back({16, 1, version_info(name, app_version)});
        brand_icon(stage / filename, app_icon, resources);
        if (!icon.empty()) brand_icon(ui / filename, app_icon);
        fs::create_directories(payload / L"runtime");
        fs::create_directories(payload / L"modules");
        fs::create_directories(payload / L"resources");
        fs::create_directories(snapshots);
        fs::copy(kit_directory / L"runtime", payload / L"runtime", fs::copy_options::recursive);
        brand_icon(payload / L"runtime/ModHost.exe", app_icon); // Windows lists the processes of tool mods with it.

        if (backdrop == "wallpaper") catalog["backdrop"] = backdrop;
        else if (!backdrop.empty()) {
            const auto source = project_directory / wide(backdrop);
            const auto extension = source.extension().wstring();
            if (std::ranges::none_of(std::array{L".jpg", L".jpeg", L".png"}, [&](auto type) { return _wcsicmp(extension.c_str(), type) == 0; })) {
                throw std::runtime_error("The Home background must be a JPG or PNG file");
            }
            const auto destination = fs::path(L"resources") / (L"backdrop" + extension);
            fs::copy_file(source, payload / destination);
            catalog["backdrop"] = utf8(destination.generic_wstring());
        }
        auto package_icon = [&](const std::string& icon, const std::wstring& stem) {
            auto source = fs::absolute(project_directory / wide(icon));
            auto destination = fs::path(L"resources") / (stem + icon_type(source));
            convert_icon(source, L"icon", "the icon " + utf8(source.filename().wstring())); // Settings would show nothing in place of a damaged one.
            fs::copy_file(source, payload / destination);
            return utf8(destination.generic_wstring());
        };
        const auto version = compiler_version(clang, support, diagnostics, cancel);
        std::set<std::wstring> engine_folders{x64.folder}; // The host itself always loads the x64 engine.
        wchar_t system_directory[MAX_PATH], system_directory_32[MAX_PATH];
        if (!GetSystemDirectoryW(system_directory, ARRAYSIZE(system_directory))) win_error("Find Windows system directory");
        if (!GetSystemWow64DirectoryW(system_directory_32, ARRAYSIZE(system_directory_32))) win_error("Find Windows system directory");

        for (size_t module_index = 0; module_index < sources.size(); ++module_index) {
            const auto& definition = project.at("modules")[module_index];
            const auto& [input, log, filename, source, parsed, targets] = sources[module_index];
            try {
                const auto& metadata = parsed.at("metadata");
                const auto id = metadata.at("id").get<std::string>();
                auto snapshot = snapshots / (wide(id) + L".wh.cpp");
                write_file(snapshot, source);
                // A mod that uses Windstrap's API needs a second DLL without it for Windhawk.
                const bool windstrap = source.find("WINDSTRAP") != source.npos;
                PeImage image; // The first build, which is the x64 one unless the mod excludes x64.
                bool own_process = false;
                std::vector<std::string> programs;
                std::string hash, export_hash;
                Json libraries = Json::object();
                std::set<std::string> dependencies;
                for (const auto& arch : targets) {
                    const bool first = libraries.empty();
                    if (!first && own_process && programs.empty()) break; // The mod's own process is an x64 one.
                    checkpoint();
                    progress(L"Compiling " + wide(metadata.value("name", id)) + (first ? L"" : L" for " + std::wstring(arch.exported)) + L"…");
                    const auto dll = arch.in(payload / L"modules") / (wide(id) + L".dll");
                    check_length(dll);
                    const auto export_dll = export_stage / arch.exported / dll.filename();
                    fs::create_directories(dll.parent_path());
                    if (export_windhawk) fs::create_directories(export_dll.parent_path());
                    auto exit_code = run_logged(clang, compiler_args(arch, metadata, support, snapshot, input, dll, windstrap), input.parent_path(), log, cancel);
                    if (!exit_code && windstrap && export_windhawk) {
                        exit_code = run_logged(clang, compiler_args(arch, metadata, support, snapshot, input, export_dll, false), input.parent_path(), log, cancel);
                    }
                    // The staged source disappears on failure. Keep source locations clickable in the log.
                    auto compiler_output = read_file(log);
                    for (const auto& staged_name : {utf8(snapshot.wstring()), utf8(snapshot.generic_wstring())}) {
                        for (size_t at = 0; (at = compiler_output.find(staged_name, at)) != std::string::npos;) {
                            auto original_name = utf8(input.wstring());
                            compiler_output.replace(at, staged_name.size(), original_name);
                            at += original_name.size();
                        }
                    }
                    write_file(log, compiler_output);
                    if (exit_code) throw std::runtime_error("Clang compilation failed for " + utf8(arch.exported));
                    const auto dll_bytes = read_file(dll);
                    const auto built = inspect_pe(dll_bytes, arch.machine);
                    if (built.delay_loads) throw std::runtime_error("Delay-loaded DLLs aren't supported");
                    if (first) {
                        image = built;
                        hash = sha256(dll_bytes);
                        // Older tool mods bring the code that starts their process, which looks for this argument.
                        own_process = has_own_process(metadata, image.exports.contains("InternalWhToolModMarker") ||
                            image.exports.contains("_Z14WhTool_ModInitv") || source.find("L\"-tool-mod\"") != source.npos);
                        programs = target_programs(metadata, own_process);
                        if (own_process && arch.machine != x64.machine) throw std::runtime_error("Mod metadata does not allow x64");
                        if (!own_process && !programs.empty() && std::ranges::all_of(programs, [](const auto& program) { return names_program(program, {"windhawk.exe"}); })) {
                            throw std::runtime_error("The mod has no @include process that Windstrap can load it into");
                        }
                    }
                    const auto api = inspect_pe(read_file(kit_directory / L"engine/1" / arch.folder / L"windhawk.dll"), arch.machine);
                    const fs::path system = arch.machine == x86.machine ? system_directory_32 : system_directory;
                    std::function<void(const PeImage&)> package_dependencies = [&](const PeImage& pe) {
                        for (const auto& [dependency, symbols] : pe.imports) {
                            if (dependency == "windhawk.dll") {
                                for (const auto& symbol : symbols) if (!api.exports.contains(symbol)) {
                                    throw std::runtime_error("Unsupported Windhawk API import: " + symbol);
                                }
                                continue;
                            }
                            if (dependency.starts_with("api-ms-win-") || dependency.starts_with("ext-ms-win-") ||
                                fs::is_regular_file(system / wide(dependency))) continue;
                            if (!std::regex_match(dependency, std::regex("[a-z0-9_+.-]+\\.(dll|whl)"))) {
                                throw std::runtime_error("Invalid DLL dependency name: " + dependency);
                            }
                            const auto packaged = arch.in(payload / L"modules") / wide(dependency);
                            dependencies.insert(dependency);
                            if (fs::exists(packaged)) continue;
                            const auto toolchain = clang.parent_path().parent_path();
                            const fs::path locations[]{toolchain / std::wstring_view(arch.target).substr(9) / L"bin", // After --target=.
                                toolchain.parent_path() / L"ModsRuntime" / arch.folder};
                            const auto located = std::ranges::find_if(locations, [&](const auto& location) {
                                return fs::is_regular_file(location / wide(dependency));
                            });
                            if (located == std::ranges::end(locations)) throw std::runtime_error("Missing compiler runtime dependency: " + dependency);
                            const auto bytes = read_file(*located / wide(dependency));
                            write_file(packaged, bytes);
                            package_dependencies(inspect_pe(bytes, arch.machine));
                        }
                    };
                    package_dependencies(built);
                    if (export_windhawk) {
                        if (!windstrap) fs::copy_file(dll, export_dll);
                        else if (first) export_hash = sha256(read_file(export_dll));
                    }
                    libraries[utf8(arch.folder)] = sha256(dll_bytes);
                    engine_folders.insert(arch.folder);
                }
                // The app installs each module for the engine when it starts.
                for (const auto& library : libraries.items()) check_length(output / L"data/engine/Mods" / wide(library.key()) / (installed_library(id, libraries) + L".tmp"));
                if (export_windhawk) fs::copy_file(snapshot, export_stage / snapshot.filename());
                Json module = {{"id", id}, {"name", definition.value("name", metadata.value("name", id))},
                    {"metadata", metadata}, {"schema", parsed["initialSettings"]}, {"glyph", definition.value("glyph", default_module_glyph)},
                    {"presentation", definition.value("presentation", Json::object())},
                    {"ownProcess", own_process}, {"targets", programs}, {"libraries", libraries},
                    {"trayMenu", own_process && image.uses("shell32.dll", "Shell_NotifyIconW") &&
                        (image.uses("user32.dll", "TrackPopupMenu") || image.uses("user32.dll", "TrackPopupMenuEx"))},
                    {"sourceSha256", sha256(source)}, {"dllSha256", hash}, {"dependencies", dependencies},
                    {"compiler", version}};

                if (!export_hash.empty()) module["exportDllSha256"] = export_hash;
                static const std::regex localized(R"(\$(?:name|description|options):([a-zA-Z0-9_-]+)[ \t]*:)");
                Json translations = Json::object();
                for (auto match = std::sregex_iterator(source.begin(), source.end(), localized); match != std::sregex_iterator(); ++match) {
                    std::string language = (*match)[1];
                    if (!translations.contains(language)) translations[language] = parse_utf8_source(support, source, language)["initialSettings"];
                }
                if (!translations.empty()) module["translations"] = std::move(translations);
                if (definition.contains("defaults")) module["defaults"] = definition["defaults"];
                if (auto layout = settings_layout(definition); !layout.empty()) module["settingsLayout"] = layout;
                if (auto icon = definition.value("icon", ""); !icon.empty()) module["icon"] = package_icon(icon, wide(id));
                catalog["modules"].push_back(std::move(module));
            } catch (const Canceled&) { throw; }
            catch (const std::exception& error) { throw module_error(sources[module_index], error); }
        }
        if (!groups.empty()) {
            for (size_t index = 0; index < groups.size(); ++index) {
                if (auto icon = groups[index].value("icon", ""); !icon.empty()) {
                    groups[index]["icon"] = package_icon(icon, L"group." + std::to_wstring(index + 1));
                }
            }
            catalog["groups"] = std::move(groups);
        }
        catalog["tray"] = std::move(tray);
        for (const auto& module : catalog["modules"]) {
            if (catalog["tray"].value("menus", Json::object()).contains(module["id"].get<std::string>()) && !module["trayMenu"].get<bool>()) {
                throw std::runtime_error(module["name"].get<std::string>() + " doesn't open a tray menu that items can be added to");
            }
        }
        fs::create_directories(payload / L"engine/1");
        for (const auto& folder : engine_folders) {
            fs::copy(kit_directory / L"engine/1" / folder, payload / L"engine/1" / folder, fs::copy_options::recursive);
        }
        fs::copy_file(kit_directory / L"engine/1/engine.ini", payload / L"engine/1/engine.ini");
        if (fs::is_directory(kit_directory / L"licenses")) fs::copy(kit_directory / L"licenses", payload / L"licenses", fs::copy_options::recursive);
        auto identity = catalog;
        catalog["inventory"] = inventory(payload, fs::path(L"app") / build, app_catalog);
        catalog["inventory"].push_back(utf8(filename));
        save_json(payload / app_catalog, catalog);
        auto built = payload, program = stage / filename;
        const auto archive = scratch / L"app.zip";
        const auto archive_name = wide(name + (app_version.empty() ? "" : " " + app_version)) + L".zip";
        if (project.value("zip", false)) {
            checkpoint();
            progress(L"Creating zip…");
            // Pack what was built, not the output, which also has the settings and logs of this PC.
            const auto packed = scratch / L"zip";
            fs::create_directories(packed / L"app");
            move_into_place(built, packed / L"app" / build);
            move_into_place(program, packed / filename);
            built = packed / L"app" / build;
            program = packed / filename;
            wchar_t system[MAX_PATH];
            GetSystemDirectoryW(system, ARRAYSIZE(system));
            const auto log = diagnostics / L"zip.log";
            // A pattern for the program, because tar gives names that begin with @ another meaning.
            if (run_logged(fs::path(system) / L"tar.exe", {L"-c", L"--format", L"zip", L"--options", L"zip:hdrcharset=UTF-8", L"-f", archive.wstring(), L"--", L"app", L"*.exe"},
                    packed, log, cancel)) throw ModuleBuildError("Could not create the zip: " + read_file(log), {}, log);
            // Only the app here has the zip beside it.
            catalog["inventory"].push_back(utf8(archive_name));
            save_json(built / app_catalog, catalog);
        }
        checkpoint();
        progress(L"Publishing bundle…");
        // Keep the app closed while its program is replaced.
        Handle publish_guard(CreateMutexW(nullptr, FALSE, (L"Local\\" + portable_host_key(output)).c_str()));
        auto publish_error = GetLastError();
        if (publish_error == ERROR_ALREADY_EXISTS || (!publish_guard && publish_error == ERROR_ACCESS_DENIED)) throw AppRunning();
        if (!publish_guard) win_error("Protect the output while publishing", publish_error);
        Json known = Json::array();
        for (const auto& before : earlier) for (const auto& file : before.catalog.at("inventory")) known.push_back(file);
        check_overwriting(output, catalog["inventory"], known);
        const auto export_files = export_windhawk ? inventory(export_stage, {}, export_catalog) : Json::array();
        check_overwriting(exported, export_files, earlier_exported);
        // The app stays the earlier build until its program is replaced. If that fails, everything from before has to be back.
        const auto internal = output / L"app";
        Replacement new_export{exported, scratch / L"earlier-export", {}}, new_zip{output, scratch / L"earlier-zip", {}};
        try {
            if (export_windhawk) {
                // List the earlier files as well until all is done, so that the next build knows them if this one is interrupted.
                identity["inventory"] = export_files;
                for (const auto& file : earlier_exported) identity["inventory"].push_back(file);
                save_json(export_stage / export_catalog, identity);
                for (const auto& file : export_files) new_export.place(export_stage / wide(file.get<std::string>()), wide(file.get<std::string>()));
            }
            fs::create_directories(internal);
            move_into_place(built, internal / build);
            if (fs::exists(archive)) new_zip.place(archive, archive_name);
            move_into_place(program, output / filename, MOVEFILE_REPLACE_EXISTING);
        } catch (const std::exception& error) {
            std::error_code ignored;
            remove_folder(internal / build);
            fs::remove(internal, ignored); // Fails if there is anything else.
            const auto left = new_zip.undo() + (export_windhawk ? new_export.undo() : "");
            if (left.empty()) throw;
            throw std::runtime_error(std::string(error.what()) + "\nThe app is still the earlier build, but another program keeps these new files in place:" + left);
        }
        for (const auto& before : earlier) remove_files(output, before.catalog.at("inventory"), catalog["inventory"]);
        if (export_windhawk && remove_files(exported, earlier_exported, export_files)) try {
            identity["inventory"] = export_files;
            save_json(exported / export_catalog, identity);
        } catch (const std::exception&) {} // The longer list does no harm.
        remove_folder(scratch);
    } catch (...) {
        remove_folder(scratch);
        throw;
    }
}
