// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "common.hpp"
#include <memory>

namespace kit {
struct CloseHandleDeleter { void operator()(void* value) const { CloseHandle(value); } };
using Handle = std::unique_ptr<void, CloseHandleDeleter>;

// Quote one argument using the Windows CRT command-line rules.
inline std::wstring quote(std::wstring_view argument) {
    std::wstring result = L"\"";
    size_t backslashes = 0;
    for (auto character : argument) {
        if (character == L'\\') { ++backslashes; continue; }
        result.append(backslashes * (character == L'"' ? 2 : 1), L'\\');
        backslashes = 0;
        if (character == L'"') result += L'\\';
        result += character;
    }
    result.append(backslashes * 2, L'\\');
    return result + L'"';
}

inline PROCESS_INFORMATION launch(const fs::path& exe, const std::vector<std::wstring>& arguments,
    const fs::path& directory, HANDLE input, HANDLE output, DWORD flags) {
    std::wstring command = quote(exe.wstring());
    for (const auto& argument : arguments) command += L" " + quote(argument);
    STARTUPINFOEXW startup{};
    startup.StartupInfo.cb = sizeof(startup);
    startup.StartupInfo.dwFlags = STARTF_USESTDHANDLES;
    startup.StartupInfo.hStdInput = input;
    startup.StartupInfo.hStdOutput = startup.StartupInfo.hStdError = output;
    SIZE_T size = 0;
    InitializeProcThreadAttributeList(nullptr, 1, 0, &size);
    std::vector<std::byte> attributes(size);
    startup.lpAttributeList = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(attributes.data());
    if (!InitializeProcThreadAttributeList(startup.lpAttributeList, 1, 0, &size)) win_error("Initialize process attributes");
    HANDLE inherited[] = {input, output};
    BOOL prepared = UpdateProcThreadAttribute(startup.lpAttributeList, 0, PROC_THREAD_ATTRIBUTE_HANDLE_LIST,
        inherited, sizeof(inherited), nullptr, nullptr);
    PROCESS_INFORMATION process{};
    BOOL started = prepared && CreateProcessW(exe.c_str(), command.data(), nullptr, nullptr, TRUE,
        flags | EXTENDED_STARTUPINFO_PRESENT, nullptr, directory.c_str(), &startup.StartupInfo, &process);
    DWORD error = GetLastError();
    DeleteProcThreadAttributeList(startup.lpAttributeList);
    if (!started) win_error("Start child process", error);
    return process;
}

inline Handle inherited_file(const fs::path& path, DWORD access, DWORD disposition) {
    SECURITY_ATTRIBUTES security{sizeof(security), nullptr, TRUE};
    HANDLE file = CreateFileW(path.c_str(), access, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
        &security, disposition, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file == INVALID_HANDLE_VALUE) win_error("Open child process stream");
    return Handle(file);
}

struct Canceled : std::runtime_error { Canceled() : std::runtime_error("Canceled") {} };

// Run a program to its end. Setting the cancel event stops it and throws Canceled.
inline DWORD run_logged(const fs::path& exe, const std::vector<std::wstring>& arguments,
    const fs::path& directory, const fs::path& log, HANDLE cancel = nullptr, DWORD timeout = INFINITE) {
    // The job also ends what the program started, such as Clang's linker, even if this process ends first.
    Handle job(CreateJobObjectW(nullptr, nullptr));
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION limits{};
    limits.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!job || !SetInformationJobObject(job.get(), JobObjectExtendedLimitInformation, &limits, sizeof(limits))) win_error("Supervise child process");
    auto input = inherited_file(L"NUL", GENERIC_READ, OPEN_EXISTING);
    auto output = inherited_file(log, GENERIC_WRITE, CREATE_ALWAYS);
    auto process = launch(exe, arguments, directory, input.get(), output.get(), CREATE_NO_WINDOW | CREATE_SUSPENDED);
    Handle child(process.hProcess), thread(process.hThread);
    if (!AssignProcessToJobObject(job.get(), child.get()) || ResumeThread(thread.get()) == DWORD(-1)) {
        const auto error = GetLastError();
        TerminateProcess(child.get(), 1);
        win_error("Supervise child process", error);
    }
    const HANDLE events[]{child.get(), cancel};
    const auto finished = WaitForMultipleObjects(cancel ? 2 : 1, events, FALSE, timeout);
    if (finished != WAIT_OBJECT_0) {
        const auto error = GetLastError();
        TerminateJobObject(job.get(), 1);
        WaitForSingleObject(child.get(), 5000); // Its files can only be removed once it's gone.
        if (finished == WAIT_OBJECT_0 + 1) throw Canceled();
        if (finished == WAIT_TIMEOUT) throw std::runtime_error(utf8(exe.filename().wstring()) + " did not respond");
        win_error("Wait for child process", error);
    }
    DWORD code;
    if (!GetExitCodeProcess(child.get(), &code)) win_error("Get child exit code");
    return code;
}
}  // namespace kit
