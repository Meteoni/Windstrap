// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "ui.hpp"
#include <aclapi.h>
#include <comdef.h>
#include <taskschd.h>

namespace kit::ui {
enum class Startup { off, normal, administrator };

// Starts the app when the user signs in. Like PowerToys, this uses a scheduled task, because Windows
// doesn't start programs as administrator from the Startup folder.
class StartupTask {
    std::wstring name, command;
    fs::path file;

    static std::wstring variable(PCWSTR key) {
        wchar_t value[512]{};
        GetEnvironmentVariableW(key, value, ARRAYSIZE(value));
        return value;
    }
    static std::wstring escape(std::wstring_view text) {
        std::wstring result;
        for (wchar_t character : text) result += character == L'&' ? std::wstring(L"&amp;") : std::wstring(1, character);
        return result;
    }
    static com_ptr<ITaskFolder> folder() {
        auto service = create_instance<ITaskService>(__uuidof(TaskScheduler));
        check_hresult(service->Connect(_variant_t(), _variant_t(), _variant_t(), _variant_t()));
        com_ptr<ITaskFolder> root;
        check_hresult(service->GetFolder(_bstr_t(L"\\"), root.put()));
        return root;
    }
    // Only an administrator can change a task that runs as administrator, so let Windows ask.
    void change_as_administrator(const std::wstring& arguments, HWND owner) const {
        const auto line = arguments + L" /tn \"" + name + L"\" /f";
        wchar_t system[MAX_PATH]{};
        GetSystemDirectoryW(system, ARRAYSIZE(system));
        const auto program = fs::path(system) / L"schtasks.exe";
        SHELLEXECUTEINFOW run{sizeof(run)};
        run.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC;
        run.hwnd = owner;
        run.lpVerb = L"runas";
        run.lpFile = program.c_str();
        run.lpParameters = line.c_str();
        run.nShow = SW_HIDE;
        check_bool(ShellExecuteExW(&run));
        Handle process(run.hProcess);
        DWORD code = 1;
        WaitForSingleObject(process.get(), 15000);
        GetExitCodeProcess(process.get(), &code);
        if (code) throw hresult_error(E_FAIL, L"Task Scheduler reported an error.");
    }
    void remove(HWND owner) const {
        const auto result = folder()->DeleteTask(_bstr_t(name.c_str()), 0);
        if (result == E_ACCESSDENIED) change_as_administrator(L"/delete", owner);
        else check_hresult(result);
    }

public:
    StartupTask(const fs::path& program, const fs::path& state)
        : name(L"\\Windstrap\\" + program.stem().wstring() + L" for " + variable(L"USERNAME")),
          command(L"<Command>" + escape(program.wstring()) + L"</Command>"), file(state / L"startup-task.xml") {}

    // Whether the user is an administrator, even if this process doesn't run as one. For others, a task can't do more than they can.
    static bool for_administrator() {
        TOKEN_ELEVATION_TYPE type{};
        DWORD size = 0;
        return IsUserAnAdmin() || (GetTokenInformation(GetCurrentProcessToken(), TokenElevationType, &type, sizeof(type), &size) && type == TokenElevationTypeLimited);
    }

    // Whether programs without administrator rights can change the app's folder, and so what the task runs.
    static bool unprotected(const fs::path& folder) {
        HANDLE token = nullptr;
        OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY | TOKEN_DUPLICATE, &token);
        Handle user(token);
        TOKEN_ELEVATION_TYPE type{};
        TOKEN_LINKED_TOKEN linked{};
        DWORD size = 0;
        // This process may have more rights than the others.
        if (GetTokenInformation(user.get(), TokenElevationType, &type, sizeof(type), &size) && type == TokenElevationTypeFull
            && GetTokenInformation(user.get(), TokenLinkedToken, &linked, sizeof(linked), &size)) user.reset(linked.LinkedToken);
        DuplicateToken(user.get(), SecurityIdentification, &token);
        user.reset(token);
        PSECURITY_DESCRIPTOR rights = nullptr;
        if (GetNamedSecurityInfoW(folder.c_str(), SE_FILE_OBJECT, OWNER_SECURITY_INFORMATION | GROUP_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION,
                nullptr, nullptr, nullptr, nullptr, &rights)) return true;
        GENERIC_MAPPING mapping{FILE_GENERIC_READ, FILE_GENERIC_WRITE, FILE_GENERIC_EXECUTE, FILE_ALL_ACCESS};
        PRIVILEGE_SET privileges{};
        DWORD granted = 0, privileges_size = sizeof(privileges);
        BOOL allowed = TRUE;
        const bool checked = AccessCheck(rights, user.get(), FILE_ADD_FILE, &mapping, &privileges, &privileges_size, &granted, &allowed);
        LocalFree(rights);
        return !checked || allowed;
    }

    // How the task starts this copy of the app.
    Startup current() const {
        try {
            com_ptr<IRegisteredTask> task;
            if (FAILED(folder()->GetTask(_bstr_t(name.c_str()), task.put()))) return Startup::off;
            VARIANT_BOOL on = VARIANT_FALSE;
            check_hresult(task->get_Enabled(&on));
            _bstr_t definition;
            check_hresult(task->get_Xml(definition.GetAddress()));
            const std::wstring_view xml(definition, definition.length());
            if (!on || xml.find(command) == xml.npos) return Startup::off;
            return xml.find(L"<RunLevel>HighestAvailable</RunLevel>") == xml.npos ? Startup::normal : Startup::administrator;
        } catch (const hresult_error&) { return Startup::off; }
    }
    void set(Startup mode, HWND owner) const {
        // A task that an administrator created stays protected when it's changed, so start over with a new one.
        if (mode == Startup::off || current() == Startup::administrator) remove(owner);
        if (mode == Startup::off) return;
        const auto user = L"<UserId>" + escape(variable(L"USERDOMAIN") + L"\\" + variable(L"USERNAME")) + L"</UserId>";
        // The delay gives Explorer time to start, and tasks run with a low priority by default.
        const auto xml = LR"(<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task"><Triggers><LogonTrigger><Delay>PT3S</Delay>)" + user +
            L"</LogonTrigger></Triggers><Principals><Principal>" + user + L"<LogonType>InteractiveToken</LogonType><RunLevel>" +
            (mode == Startup::administrator ? L"HighestAvailable" : L"LeastPrivilege") + L"</RunLevel></Principal></Principals><Settings>"
            L"<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>"
            L"<ExecutionTimeLimit>PT0S</ExecutionTimeLimit><Priority>4</Priority></Settings><Actions><Exec>" +
            command + L"<Arguments>-tray-only</Arguments></Exec></Actions></Task>";
        com_ptr<IRegisteredTask> task;
        const auto result = folder()->RegisterTask(_bstr_t(name.c_str()), _bstr_t(xml.c_str()), TASK_CREATE_OR_UPDATE,
            _variant_t(), _variant_t(), TASK_LOGON_INTERACTIVE_TOKEN, _variant_t(), task.put());
        if (result != E_ACCESSDENIED) {
            check_hresult(result);
            return;
        }
        const auto contents = utf8(xml);
        std::error_code ignored;
        try {
            write_file(file, contents);
            // Keep other programs from changing the file while Windows asks. One may have done so just now.
            const Handle locked(CreateFileW(file.c_str(), GENERIC_READ, FILE_SHARE_READ, nullptr, OPEN_EXISTING, 0, nullptr));
            if (locked.get() == INVALID_HANDLE_VALUE || read_file(file) != contents) throw std::runtime_error("Another program is using " + utf8(file.wstring()));
            change_as_administrator(L"/create /xml \"" + file.wstring() + L"\"", owner);
        } catch (const std::exception& error) {
            fs::remove(file, ignored);
            throw hresult_error(E_FAIL, hstring(wide(error.what())));
        } catch (...) {
            fs::remove(file, ignored);
            throw;
        }
        fs::remove(file, ignored);
    }
};
} // namespace kit::ui
