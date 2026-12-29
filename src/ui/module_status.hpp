// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "ui.hpp"
#include "../engine_status.hpp"
#include <tlhelp32.h>
#include <winrt/Microsoft.UI.Xaml.Shapes.h>

namespace kit::ui {
inline std::vector<PROCESSENTRY32W> running_programs() {
    std::vector<PROCESSENTRY32W> programs;
    auto snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snapshot == INVALID_HANDLE_VALUE) return programs;
    Handle guard(snapshot);
    PROCESSENTRY32W entry{sizeof(entry)};
    for (BOOL more = Process32FirstW(snapshot, &entry); more; more = Process32NextW(snapshot, &entry)) programs.push_back(entry);
    return programs;
}

// Why a mod can't load into the programs it names although they are running, or nothing.
inline std::wstring unreachable_target(const std::vector<std::string>& include, bool with_arm64, const std::vector<PROCESSENTRY32W>& programs) {
    std::set<std::wstring> names;
    for (const auto& target : include) if (target.find_first_of("*?") == target.npos) {
        auto name = fs::path(wide(target)).filename().wstring();
        CharLowerBuffW(name.data(), static_cast<DWORD>(name.size()));
        names.insert(std::move(name));
    }
    if (names.empty()) return {};
    std::wstring reason;
    for (const auto& entry : programs) {
        std::wstring name = entry.szExeFile;
        CharLowerBuffW(name.data(), static_cast<DWORD>(name.size()));
        if (!names.contains(name)) continue;
        Handle process(OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION | PROCESS_CREATE_THREAD | PROCESS_VM_OPERATION | PROCESS_VM_WRITE, FALSE, entry.th32ProcessID));
        if (!process) {
            if (GetLastError() == ERROR_ACCESS_DENIED && !IsUserAnAdmin()) reason = L"Loading into " + std::wstring(entry.szExeFile) + L" requires administrator privileges";
            continue;
        }
        PROCESS_MACHINE_INFORMATION machine{};
        if (with_arm64 || !GetProcessInformation(process.get(), ProcessMachineTypeInfo, &machine, sizeof(machine)) || machine.ProcessMachine != IMAGE_FILE_MACHINE_ARM64) return {};
        reason = std::wstring(entry.szExeFile) + L" is an ARM64 program, which this app doesn't support";
    }
    return reason;
}

// How a module is doing, as Home, its page, and the loading window show it.
struct Status {
    enum class Kind { none, off, waiting, busy, running, warning, error } kind = Kind::none;
    std::wstring text;
    double progress = -1; // In percent, if a busy module reports it.
};

struct ModuleState {
    Json definition;
    fs::path directory;
    std::string controller_state;
    std::wstring controller_detail, unreachable;
    bool enabled = true, own_process = false, injected = false;

    std::string id() const { return definition.at("id").get<std::string>(); }
    std::wstring name() const { return wide(definition.at("name").get<std::string>()); }

    // Read what the tray host last reported. It may be replacing the file at this instant.
    bool read_controller() {
        try {
            const auto controller = load_json(directory / L"controller.json");
            controller_detail = wide(controller.value("detail", ""));
            enabled = controller.value("enabled", true);
            controller_state = controller.value("state", "");
            return true;
        } catch (const std::exception&) { return false; }
    }

    Status status(const std::map<std::wstring, EngineStatus>& engine, bool paused) const {
        using enum Status::Kind;
        if (controller_state == "stopping") return {busy, L"Stopping…"};
        if (!enabled) return {off, L"Off"};
        if (injected && paused) return {warning, L"Paused"};
        if (controller_state == "stopped" || controller_state == "failed") return {error, controller_detail.empty() ? L"Stopped" : controller_detail};
        const auto found = engine.find(wide(id()));
        const auto reported = found == engine.end() ? EngineStatus() : found->second;
        if (auto task = reported.task; !task.empty()) {
            const auto percent = task.find(L'%');
            const auto number = percent == task.npos ? percent : task.find_last_not_of(L"0123456789", percent - 1) + 1;
            const double progress = number < percent && percent != task.npos ? _wtof(task.c_str() + number) : -1;
            if (const auto dots = task.find(L"..."); dots != task.npos) task.replace(dots, 3, L"…");
            return {busy, task, progress};
        }
        if (own_process) return controller_state == "running" ? Status{running, L"Running"} : Status{busy, L"Starting…"};
        if (reported.processes) {
            const auto where = reported.images.size() == 1 ? *reported.images.begin() : std::to_wstring(reported.images.size()) + L" programs";
            return {running, L"Running in " + where + (reported.processes == 1 ? L"" : L" (" + std::to_wstring(reported.processes) + L" processes)")};
        }
        if (reported.loading) return {busy, L"Loading…"};
        if (auto failure = reported.failure(); !failure.empty()) return {error, failure};
        if (!unreachable.empty()) return {warning, unreachable};
        const auto targets = definition.at("targets").get<std::vector<std::string>>();
        return {waiting, L"Waiting for " + (targets.size() == 1 && targets[0].find('*') == std::string::npos ? wide(targets[0]) : L"its programs")};
    }
};

// Text with a mark in front of it: a dot, a ring that fills with the progress, or a warning. The mark never moves the text.
class StatusLine {
    ContentPresenter mark;
    TextBlock text;
    Status::Kind shown = Status::Kind::none;

public:
    StatusLine(ContentPresenter mark, TextBlock text) : mark(mark), text(text) {
        set_brushes(text, {{L"Foreground", L"TextFillColorSecondaryBrush"}});
    }

    void show(const Status& status) {
        using enum Status::Kind;
        if (status.kind != shown) {
            shown = status.kind;
            set_brushes(text, {{L"Foreground", shown == error ? L"SystemFillColorCriticalBrush" : L"TextFillColorSecondaryBrush"}});
            if (shown == busy) {
                ProgressRing ring;
                ring.MinWidth(0);
                ring.MinHeight(0);
                ring.Width(14);
                ring.Height(14);
                mark.Content(ring);
            } else if (shown == warning || shown == error) {
                auto sign = glyph(shown == error ? "\xEE\x9E\x83" : "\xEE\x9E\xBA");
                sign.FontSize(14);
                set_brushes(sign, {{L"Foreground", shown == error ? L"SystemFillColorCriticalBrush" : L"SystemFillColorCautionBrush"}});
                mark.Content(sign);
            } else if (shown != none) {
                Shapes::Ellipse dot;
                dot.Width(8);
                dot.Height(8);
                set_brushes(dot, {{shown == off ? L"Stroke" : L"Fill", shown == running ? L"SystemFillColorSuccessBrush" : L"SystemFillColorNeutralBrush"}});
                if (shown == off) dot.StrokeThickness(1.5);
                mark.Content(dot);
            }
            mark.Visibility(shown == none ? Visibility::Collapsed : Visibility::Visible);
        }
        if (auto ring = mark.Content().try_as<ProgressRing>(); ring && shown == busy) {
            ring.IsIndeterminate(status.progress < 0);
            if (status.progress >= 0) ring.Value(status.progress);
        }
        if (text.Text() == status.text) return;
        text.Text(status.text);
        ToolTipService::SetToolTip(text, status.text.empty() ? nullptr : box_value(hstring(status.text)));
    }
};

// Lay out a new status line whose mark has the width of an icon, so that it lines up with one above it.
inline std::pair<Grid, StatusLine> status_line(double gap) {
    Grid row;
    ColumnDefinition mark_column, text_column;
    mark_column.Width({16, GridUnitType::Pixel});
    row.ColumnDefinitions().Append(mark_column);
    row.ColumnDefinitions().Append(text_column);
    row.ColumnSpacing(gap);
    ContentPresenter mark;
    mark.Width(16);
    mark.Height(16);
    mark.VerticalAlignment(VerticalAlignment::Top);
    mark.HorizontalContentAlignment(HorizontalAlignment::Center);
    mark.VerticalContentAlignment(VerticalAlignment::Center);
    auto text = paragraph(L"");
    text.FontSize(12);
    text.MaxLines(2);
    text.TextTrimming(TextTrimming::CharacterEllipsis);
    Grid::SetColumn(text, 1);
    row.Children().Append(mark);
    row.Children().Append(text);
    return {row, StatusLine(mark, text)};
}
}  // namespace kit::ui
