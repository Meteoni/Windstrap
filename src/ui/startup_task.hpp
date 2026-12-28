// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "ui.hpp"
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
        SHELLEXECUTEINFOW run{sizeof(run)};
        run.fMask = SEE_MASK_NOCLOSEPROCESS | SEE_MASK_NOASYNC;
        run.hwnd = owner;
        run.lpVerb = L"runas";
        run.lpFile = L"schtasks.exe";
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
        try { write_file(file, utf8(xml)); }
        catch (const std::exception& error) { throw hresult_error(E_FAIL, hstring(wide(error.what()))); }
        std::error_code ignored;
        try { change_as_administrator(L"/create /xml \"" + file.wstring() + L"\"", owner); }
        catch (...) {
            fs::remove(file, ignored);
            throw;
        }
        fs::remove(file, ignored);
    }
};
} // namespace kit::ui
