// SPDX-License-Identifier: GPL-3.0-only
// Saves files that something else has open, as DiskWriter does while the next save comes. verify-bundle.py runs this.
// Usage: Saving.exe <new folder>
#include "../../src/common.hpp"
#include <cstdio>

using namespace kit;

static HANDLE open(const fs::path& path, DWORD share) {
    HANDLE file = CreateFileW(path.c_str(), GENERIC_READ | GENERIC_WRITE, share, nullptr, OPEN_EXISTING, 0, nullptr);
    if (file == INVALID_HANDLE_VALUE) win_error("Open the file");
    return file;
}
static void check(bool passed, const char* what) {
    if (!passed) throw std::runtime_error(what);
}

int wmain(int count, wchar_t** arguments) {
    if (count != 2) return 2;
    try {
        const fs::path folder = arguments[1], path = folder / L"settings.json";
        fs::create_directories(folder);
        save_json(path, 1, OnDisk::soon);

        HANDLE file = open(path, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE);
        save_json(path, 2, OnDisk::soon);
        check(load_json(path) == 2, "A file that is being written to the disk wasn't replaced");
        check(FlushFileBuffers(file), "The replaced file can't be written to the disk anymore");
        CloseHandle(file);

        file = open(path, FILE_SHARE_READ | FILE_SHARE_WRITE);
        bool refused = false;
        try { save_json(path, 3, OnDisk::soon); } catch (const std::system_error&) { refused = true; }
        CloseHandle(file);
        check(refused && load_json(path) == 2, "A file that another program keeps was replaced");

        for (int value = 0; value < 500; ++value) {
            save_json(path, value, OnDisk::soon);
            check(load_json(path) == value, "A save was lost");
        }
        save_json(path, "last", OnDisk::soon);
        check(std::distance(fs::directory_iterator(folder), {}) == 1, "Something was left beside the file");
        return 10;
    } catch (const std::exception& error) {
        std::puts(error.what());
        return 1;
    }
}