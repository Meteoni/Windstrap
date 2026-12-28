// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "../worker_preferences.hpp"
#include <atomic>
#include <mutex>

namespace kit {
// InternalWhModPtr points here for the entire lifetime of the loaded DLL.
struct ModContext {
    fs::path directory;
    std::mutex mutex;
    Json settings = Json::object();
    Json storage = Json::object();

    bool log_enabled(bool error = false) const {
        auto mode = logging.load(std::memory_order_relaxed);
        return mode == WorkerLogging::mod || (error && mode == WorkerLogging::errors);
    }

    void set_logging(WorkerLogging mode) {
        std::lock_guard lock(log_mutex);
        logging.store(mode, std::memory_order_relaxed);
        if (mode == WorkerLogging::off) log_file.reset();
    }

    void log(std::string_view message, bool error = false) {
        if (!log_enabled(error)) return;
        try {
            std::lock_guard lock(log_mutex);
            if (!log_enabled(error)) return;
            if (!log_file) log_file = open_worker_log(directory);
            append_worker_log(log_file.get(), message);
        } catch (const std::exception&) {}
    }

private:
    std::atomic<WorkerLogging> logging{WorkerLogging::off};
    std::mutex log_mutex;
    Handle log_file;
};
}  // namespace kit
