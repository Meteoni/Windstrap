// SPDX-License-Identifier: GPL-3.0-only
#include "context.hpp"
#include <windhawk_api_internal.h>
#include <algorithm>
#include <cstring>

using namespace kit;
#define WH_API extern "C" __declspec(dllexport)

static std::wstring format(PCWSTR pattern, va_list args) {
    va_list copy;
    va_copy(copy, args);
    int length = _vscwprintf(pattern, copy);
    va_end(copy);
    if (length < 0 || length > 65535) return {};
    std::wstring buffer(length + 1, L'\0');
    _vsnwprintf(buffer.data(), buffer.size(), pattern, args);
    buffer.resize(length);
    return buffer;
}

WH_API BOOL InternalWh_IsLogEnabled(void* mod) { return mod && static_cast<ModContext*>(mod)->log_enabled(); }

WH_API void InternalWh_Log(void* mod, PCWSTR pattern, va_list args) {
    if (!InternalWh_IsLogEnabled(mod)) return;
    auto& context = *static_cast<ModContext*>(mod);
    try { context.log(utf8(format(pattern, args))); }
    catch (...) { context.log("Could not format mod log message", true); }
}

WH_API int InternalWh_GetIntSetting(void* mod, PCWSTR pattern, va_list args) {
    if (!mod) return 0;
    try {
        auto& context = *static_cast<ModContext*>(mod);
        auto key = utf8(format(pattern, args));
        std::lock_guard lock(context.mutex);
        auto value = context.settings.find(key);
        if (value == context.settings.end()) return 0;
        if (value->is_boolean()) return value->get<bool>();
        if (value->is_number_integer()) return value->get<int>();
        if (value->is_string()) return std::stoi(value->get<std::string>());
    } catch (...) {}
    return 0;
}

WH_API PCWSTR InternalWh_GetStringSetting(void* mod, PCWSTR pattern, va_list args) {
    std::wstring result;
    if (mod) try {
        auto& context = *static_cast<ModContext*>(mod);
        auto key = utf8(format(pattern, args));
        std::lock_guard lock(context.mutex);
        auto value = context.settings.find(key);
        if (value != context.settings.end()) {
            result = wide(value->is_string() ? value->get<std::string>() : value->dump());
        }
    } catch (...) {}
    auto bytes = (result.size() + 1) * sizeof(wchar_t);
    auto buffer = static_cast<PWSTR>(HeapAlloc(GetProcessHeap(), 0, bytes));
    if (buffer) memcpy(buffer, result.c_str(), bytes);
    return buffer;
}

WH_API void InternalWh_FreeStringSetting(void*, PCWSTR value) {
    if (value) HeapFree(GetProcessHeap(), 0, const_cast<PWSTR>(value));
}

static Json storage_value(void* mod, const std::string& key) {
    auto& context = *static_cast<ModContext*>(mod);
    std::lock_guard lock(context.mutex);
    return context.storage.value(key, Json());
}

static BOOL change_storage(void* mod, const std::string& key, Json value, bool clear_prefix = false) {
    auto& context = *static_cast<ModContext*>(mod);
    std::lock_guard lock(context.mutex);
    auto next = context.storage;
    if (clear_prefix) {
        for (auto item = next.begin(); item != next.end();) {
            if (item.key().starts_with(key)) item = next.erase(item);
            else ++item;
        }
    } else if (value.is_null()) {
        next.erase(key);
    } else {
        next[key] = std::move(value);
    }
    save_json(context.directory / L"storage.json", next);
    context.storage = std::move(next);
    return TRUE;
}

// Buffer lengths follow the upstream API, including the terminating NUL for text.
static size_t copy_text(std::wstring_view value, PWSTR buffer, size_t capacity) {
    if (!buffer || value.size() >= capacity) return 0;
    std::copy(value.begin(), value.end(), buffer);
    buffer[value.size()] = L'\0';
    return value.size();
}

WH_API int InternalWh_GetIntValue(void* mod, PCWSTR key, int fallback) {
    if (mod) try { return storage_value(mod, utf8(key)).get<int>(); } catch (...) {}
    return fallback;
}
WH_API BOOL InternalWh_SetIntValue(void* mod, PCWSTR key, int value) {
    if (mod) try { return change_storage(mod, utf8(key), value); } catch (...) {}
    return FALSE;
}
WH_API size_t InternalWh_GetStringValue(void* mod, PCWSTR key, PWSTR buffer, size_t capacity) {
    if (mod) try { return copy_text(wide(storage_value(mod, utf8(key)).get<std::string>()), buffer, capacity); }
    catch (...) {}
    return 0;
}
WH_API BOOL InternalWh_SetStringValue(void* mod, PCWSTR key, PCWSTR value) {
    if (mod) try { return change_storage(mod, utf8(key), utf8(value)); } catch (...) {}
    return FALSE;
}
WH_API size_t InternalWh_GetBinaryValue(void* mod, PCWSTR key, void* buffer, size_t capacity) {
    if (mod) try {
        auto bytes = storage_value(mod, utf8(key)).get<std::vector<unsigned char>>();
        if (!buffer || bytes.size() > capacity) return 0;
        if (!bytes.empty()) memcpy(buffer, bytes.data(), bytes.size());
        return bytes.size();
    } catch (...) {}
    return 0;
}
WH_API BOOL InternalWh_SetBinaryValue(void* mod, PCWSTR key, const void* buffer, size_t length) {
    if (mod) try {
        auto first = static_cast<const unsigned char*>(buffer);
        return change_storage(mod, utf8(key), length ? Json(std::vector(first, first + length)) : Json::array());
    } catch (...) {}
    return FALSE;
}
WH_API BOOL InternalWh_DeleteValue(void* mod, PCWSTR key) {
    if (mod) try { return change_storage(mod, utf8(key), nullptr); } catch (...) {}
    return FALSE;
}
WH_API size_t InternalWh_GetModStoragePath(void* mod, PWSTR buffer, size_t capacity) {
    if (mod) try {
        auto path = static_cast<ModContext*>(mod)->directory / L"files";
        fs::create_directories(path);
        return copy_text(path.wstring(), buffer, capacity);
    } catch (...) {}
    return 0;
}
WH_API BOOL InternalWh_SetDynamicSelectOption(void* mod, PCWSTR path, PCWSTR value, PCWSTR label) {
    if (mod) try { return change_storage(mod, "::wh_select_option::" + utf8(path) + "::" + utf8(value), utf8(label)); }
    catch (...) {}
    return FALSE;
}
WH_API BOOL InternalWh_DeleteDynamicSelectOption(void* mod, PCWSTR path, PCWSTR value) {
    if (mod) try { return change_storage(mod, "::wh_select_option::" + utf8(path) + "::" + utf8(value), nullptr); }
    catch (...) {}
    return FALSE;
}
WH_API BOOL InternalWh_ClearDynamicSelectOptions(void* mod, PCWSTR path) {
    if (mod) try { return change_storage(mod, "::wh_select_option::" + utf8(path) + "::", nullptr, true); }
    catch (...) {}
    return FALSE;
}

// The stock launcher links this symbol. The standalone worker never calls that launcher.
WH_API BOOL InternalWh_SetFunctionHook(void* mod, void*, void*, void**) {
    if (mod) static_cast<ModContext*>(mod)->log("Unsupported API called: Wh_SetFunctionHook", true);
    SetLastError(ERROR_NOT_SUPPORTED);
    return FALSE;
}
