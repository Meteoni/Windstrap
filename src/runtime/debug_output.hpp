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
            const Handle written(CreateEventW(&attributes, FALSE, FALSE, L"DBWIN_DATA_READY"));
            if (written && GetLastError() != ERROR_ALREADY_EXISTS) {
                const Handle ready(CreateEventW(&attributes, FALSE, FALSE, L"DBWIN_BUFFER_READY"));
                const Handle buffer(CreateFileMappingW(INVALID_HANDLE_VALUE, &attributes, PAGE_READWRITE, 0, sizeof(Message), L"DBWIN_BUFFER"));
                const auto message = buffer ? static_cast<const Message*>(MapViewOfFile(buffer.get(), FILE_MAP_READ, 0, 0, 0)) : nullptr;
                if (!ready || !message) return;
                const HANDLE events[]{stopping, written.get()};
                SetEvent(ready.get());
                while (WaitForMultipleObjects(2, events, FALSE, INFINITE) == WAIT_OBJECT_0 + 1) {
                    const std::string text(message->text, strnlen(message->text, sizeof(message->text)));
                    SetEvent(ready.get()); // The program that wrote it waits for this.
                    receive(text);
                }
                UnmapViewOfFile(message);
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