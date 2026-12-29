// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "module_status.hpp"
#include "../entries.hpp"
#include "../host_ipc.hpp"

namespace kit::ui {
// Shows modules that load symbols, and the ones that couldn't load after that, in the corner of the screen.
// The tray host opens it. It never takes the focus, and closes on its own once everything has loaded.
class ProgressWindow {
    struct Row {
        ModuleState module;
        bool shown = false;
        Grid element{nullptr};
        ProgressBar bar{nullptr};
        StatusLine status;
        Button restart{nullptr};
        bool refused = false; // The last attempt to restart it failed.
    };
    Window window;
    fs::path root = executable_directory().parent_path(), state = root.parent_path() / L"data";
    Json catalog = load_json(root / L"resources/app-catalog.json");
    HWND handle{}, host{};
    std::vector<Row> rows;
    StackPanel body, list;
    TextBlock title, detail;
    ULONGLONG finished = 0;
    Microsoft::UI::Dispatching::DispatcherQueueTimer timer{nullptr};
    static constexpr int width = 360;

    // The space on the main screen that the taskbar leaves. The work area includes the part that a hidden taskbar covers when it shows.
    static RECT free_area() {
        MONITORINFO screen{sizeof(screen)};
        GetMonitorInfoW(MonitorFromPoint({}, MONITOR_DEFAULTTOPRIMARY), &screen);
        auto area = screen.rcWork;
        for (UINT edge : {ABE_RIGHT, ABE_BOTTOM}) {
            APPBARDATA query{sizeof(query)};
            query.uEdge = edge;
            query.rc = screen.rcMonitor;
            const auto bar = reinterpret_cast<HWND>(SHAppBarMessage(ABM_GETAUTOHIDEBAREX, &query));
            RECT rect;
            if (!bar || !GetWindowRect(bar, &rect)) continue;
            if (edge == ABE_RIGHT) area.right = (std::min)(area.right, screen.rcMonitor.right - (rect.right - rect.left));
            else area.bottom = (std::min)(area.bottom, screen.rcMonitor.bottom - (rect.bottom - rect.top));
        }
        return area;
    }

    // Keep the window in the corner of the free area, as tall as its contents.
    void place() {
        const double scale = GetDpiForWindow(handle) / 96.0;
        body.UpdateLayout();
        body.Measure({static_cast<float>(width), std::numeric_limits<float>::infinity()});
        const int height = static_cast<int>(std::ceil(body.DesiredSize().Height * scale)) + 2;
        const auto area = free_area();
        const int wide = static_cast<int>(width * scale), gap = static_cast<int>(12 * scale);
        const Windows::Graphics::RectInt32 wanted{area.right - wide - gap, area.bottom - height - gap, wide, height};
        const auto position = window.AppWindow().Position();
        const auto size = window.AppWindow().Size();
        if (wanted != Windows::Graphics::RectInt32{position.X, position.Y, size.Width, size.Height}) window.AppWindow().MoveAndResize(wanted);
    }

    void poll() {
        DWORD pid = 0;
        GetWindowThreadProcessId(host, &pid);
        if (!pid) return window.Close();
        const auto engine = read_engine_status(state, pid);
        bool busy = false, waiting = false, failed = false;
        for (auto& row : rows) {
            row.module.read_controller();
            const auto found = engine.find(wide(row.module.id()));
            const bool problem = row.module.enabled && row.module.controller_state == "failed";
            if (!row.shown && !problem && (found == engine.end() || !found->second.loads_symbols())) continue;
            if (!std::exchange(row.shown, true)) list.Children().Append(row.element);
            auto status = row.module.status(engine, false);
            row.refused &= problem;
            if (row.refused) status.text = L"Could not restart the module.";
            const bool working = status.kind == Status::Kind::busy;
            busy |= working;
            waiting |= status.kind == Status::Kind::waiting;
            failed |= problem || status.kind == Status::Kind::error; // The host may not have reported it yet.
            row.bar.Visibility(working ? Visibility::Visible : Visibility::Collapsed);
            row.restart.Visibility(problem ? Visibility::Visible : Visibility::Collapsed);
            row.bar.IsIndeterminate(status.progress < 0);
            if (status.progress >= 0) row.bar.Value(status.progress);
            if (working) status.kind = Status::Kind::none; // The bar says so already.
            row.status.show(status);
        }
        // A module that was restarted waits for a moment before it loads.
        if (busy || !waiting) {
            title.Text(busy ? L"Loading symbols" : failed ? L"Not everything could be loaded" : L"Everything is loaded");
            detail.Visibility(busy ? Visibility::Visible : Visibility::Collapsed);
        }
        if (busy || failed) finished = 0;
        else if (!finished) finished = GetTickCount64();
        else if (GetTickCount64() - finished > 2000) return window.Close();
        place();
    }

public:
    ProgressWindow() {
        host = FindWindowW(host_window_class, portable_host_key(root.parent_path()).c_str());
        const auto name = label(catalog.at("name").get<std::string>());
        window.Title(name);
        handle = hwnd(window);
        auto presenter = Microsoft::UI::Windowing::OverlappedPresenter::CreateForToolWindow();
        presenter.SetBorderAndTitleBar(true, false);
        presenter.IsResizable(false);
        presenter.IsAlwaysOnTop(true);
        window.AppWindow().SetPresenter(presenter);
        window.AppWindow().IsShownInSwitchers(false);
        window.SystemBackdrop(Media::DesktopAcrylicBackdrop());

        auto columns = [](std::initializer_list<GridUnitType> units) {
            Grid grid;
            for (auto unit : units) {
                ColumnDefinition column;
                column.Width({1, unit});
                grid.ColumnDefinitions().Append(column);
            }
            return grid;
        };
        auto place_in = [](Grid const& grid, FrameworkElement const& element, int column) {
            Grid::SetColumn(element, column);
            grid.Children().Append(element);
        };
        auto caption = columns({GridUnitType::Auto, GridUnitType::Star, GridUnitType::Auto});
        caption.ColumnSpacing(8);
        Image icon;
        icon.Width(16);
        icon.Height(16);
        icon.Source(app_icon(MulDiv(16, GetDpiForWindow(handle), 96)));
        auto app = paragraph(name);
        app.FontSize(12);
        app.TextWrapping(TextWrapping::NoWrap);
        app.TextTrimming(TextTrimming::CharacterEllipsis);
        app.VerticalAlignment(VerticalAlignment::Center);
        auto close = button(L"", [this] { window.Close(); });
        auto cross = glyph("\xEE\x9C\x91");
        cross.FontSize(11);
        close.Content(cross);
        close.Padding({8, 7, 8, 7});
        close.Margin({0, -4, -8, -4});
        close.Background(Media::SolidColorBrush(Windows::UI::Color{}));
        close.BorderThickness({});
        set_accessible_name(close, L"Close");
        place_in(caption, icon, 0);
        place_in(caption, app, 1);
        place_in(caption, close, 2);

        title = heading(L"", 15);
        detail = secondary(L"Needed the first time and after some Windows updates.");
        detail.FontSize(12);
        StackPanel texts;
        texts.Spacing(2);
        texts.Children().Append(title);
        texts.Children().Append(detail);

        for (const auto& definition : catalog.at("modules")) {
            ModuleState module;
            module.definition = definition;
            module.directory = state / wide(module.id());
            module.own_process = definition.at("ownProcess").get<bool>();
            module.injected = loads_into_programs(definition);
            auto element = columns({GridUnitType::Star, GridUnitType::Auto});
            auto top = columns({GridUnitType::Auto, GridUnitType::Star});
            top.ColumnSpacing(9);
            ContentPresenter image;
            image.VerticalAlignment(VerticalAlignment::Center);
            image.Content(sidebar_icon(definition.at("glyph").get<std::string>()));
            if (auto path = definition.value("icon", ""); !path.empty()) show_image(image, root / wide(path));
            auto module_name = paragraph(module.name());
            module_name.TextWrapping(TextWrapping::NoWrap);
            module_name.TextTrimming(TextTrimming::CharacterEllipsis);
            place_in(top, image, 0);
            place_in(top, module_name, 1);
            ProgressBar bar;
            set_accessible_name(bar, module.name());
            bar.Margin({25, 4, 0, 2});
            auto [line, status] = status_line(9);
            StackPanel left;
            left.Spacing(2);
            left.Children().Append(top);
            left.Children().Append(bar);
            left.Children().Append(line);
            auto restart = button(L"Restart", [this, index = rows.size(), id = module.id()] {
                rows[index].refused = !ask_host(host, HostAction::restart, id);
                poll();
            });
            set_accessible_name(restart, L"Restart " + module.name());
            restart.VerticalAlignment(VerticalAlignment::Center);
            restart.Margin({12, 0, 0, 0});
            place_in(element, left, 0);
            place_in(element, restart, 1);
            rows.push_back({std::move(module), false, element, bar, status, restart});
        }
        list.Spacing(12);

        auto open = button(L"Open settings", [this] {
            DWORD pid = 0;
            GetWindowThreadProcessId(host, &pid);
            AllowSetForegroundWindow(pid);
            uint32_t page = 0;
            for (const auto& row : rows) if (row.module.controller_state == "failed" && !page) page = module_key(wide(row.module.id()));
            PostMessageW(host, RegisterWindowMessageW(open_settings_name), page, 0);
        });
        open.HorizontalAlignment(HorizontalAlignment::Right);

        body.Spacing(12);
        body.Padding({16, 12, 16, 14});
        body.VerticalAlignment(VerticalAlignment::Top);
        for (UIElement part : {UIElement(caption), UIElement(texts), UIElement(list), UIElement(open)}) body.Children().Append(part);
        window.Content(body);
        window.Closed([this](auto&&, auto&&) {
            if (timer) timer.Stop();
            Application::Current().Exit();
        });
        poll();
        window.AppWindow().Show(false);
        place();
        timer = window.DispatcherQueue().CreateTimer();
        timer.Interval(std::chrono::milliseconds(200));
        timer.Tick([this](auto&&, auto&&) { poll(); });
        timer.Start();
    }
};
}  // namespace kit::ui
