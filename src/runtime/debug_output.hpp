// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "../process.hpp"
#include <sddl.h>
#include <functional>
#include <thread>

namespace kit {
// Receives what mods inside other programs write to the debug output, as Windhawk's log window and DebugView do.
// Windows hands each message to a single listener, so only listen while someone wants a log, and wait for others to finish.
class DebugOutput {
    struct Message { DWORD process; char text[4096 - sizeof(DWORD)]; };
    Handle stopping{CreateEventW(nullptr, TRUE, FALSE, nullptr)};
    std::thread listener;

    static void listen(HANDLE stopping, const std::function<void(std::string_view)>& receive) {
        // Programs with fewer rights than this one must be able to write too.
        PSECURITY_DESCRIPTOR access = nullptr;
        if (!ConvertStringSecurityDescriptorToSecurityDescriptorW(L"D:(A;;GRGWGX;;;WD)(A;;GRGWGX;;;AC)S:(ML;;NW;;;LW)", SDDL_REVISION_1, &access, nullptr)) return;
        const std::unique_ptr<void, decltype(&LocalFree)> owner(access, LocalFree);
        SECURITY_ATTRIBUTES attributes{sizeof(attributes), access, FALSE};
        for (bool told = false;; told = true) {
            Handle written(CreateEventW(&attributes, FALSE, FALSE, L"DBWIN_DATA_READY"));
            if (written && GetLastError() != ERROR_ALREADY_EXISTS) {
                Handle ready(CreateEventW(&attributes, FALSE, FALSE, L"DBWIN_BUFFER_READY"));
                Handle buffer(CreateFileMappingW(INVALID_HANDLE_VALUE, &attributes, PAGE_READWRITE, 0, sizeof(Message), L"DBWIN_BUFFER"));
                const auto message = buffer ? static_cast<const Message*>(MapViewOfFile(buffer.get(), FILE_MAP_READ, 0, 0, 0)) : nullptr;
                if (!ready || !message) return;
                const HANDLE events[]{stopping, written.get()};
                SetEvent(ready.get());
                while (WaitForMultipleObjects(2, events, FALSE, INFINITE) == WAIT_OBJECT_0 + 1) {
                    const std::string text(message->text, strnlen(message->text, sizeof(message->text)));
                    SetEvent(ready.get()); // The program that wrote it waits for this.
                    receive(text);
                }
                // Stop between two messages. A program in the middle of one would wait 10 seconds for an answer, and so would
                // every other one that writes, because each holds this mutex for as long as it writes.
                const Handle writing(OpenMutexW(SYNCHRONIZE, FALSE, L"DBWinMutex"));
                const HANDLE rest[]{writing.get(), written.get()};
                const auto began = GetTickCount64();
                while (writing && GetTickCount64() - began < 1000 && WaitForMultipleObjects(2, rest, FALSE, 1000) == WAIT_OBJECT_0 + 1) SetEvent(ready.get());
                UnmapViewOfFile(message);
                buffer.reset();
                ready.reset();
                written.reset();
                if (writing) ReleaseMutex(writing.get());
                return;
            }
            if (!told) receive({});
            if (WaitForSingleObject(stopping, 2000) != WAIT_TIMEOUT) return;
        }
    }

public:
    // An empty message means that another program is listening.
    explicit DebugOutput(std::function<void(std::string_view)> receive)
        : listener([event = stopping.get(), receive = std::move(receive)] { listen(event, receive); }) {}
    ~DebugOutput() {
        SetEvent(stopping.get());
        listener.join();
    }
};
}  // namespace kit