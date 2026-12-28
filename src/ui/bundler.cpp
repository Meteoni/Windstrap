// SPDX-License-Identifier: GPL-3.0-only
#include "ui.hpp"
#include "window_state.hpp"
#include "../authoring.hpp"
#include "../tray_model.hpp"
#include <cmath>
#include <cwctype>
#include <map>
#include <sstream>
#include <thread>

namespace kit::ui {
struct FluentIcon {
    std::wstring name, keywords;
    bool available = true;
};

static std::map<wchar_t, FluentIcon> load_fluent_icons(const fs::path& file) {
    std::map<wchar_t, FluentIcon> icons;
    auto catalog = load_json(file);
    std::wstring characters;
    for (const auto& [code, value] : catalog.at("icons").items()) {
        auto symbol = static_cast<wchar_t>(std::stoul(code, nullptr, 16));
        auto name = wide(value.get<std::string>());
        auto description = name;
        std::ranges::transform(description, description.begin(), [](wchar_t ch) { return static_cast<wchar_t>(std::towlower(ch)); });
        auto compact_name = description;
        std::erase_if(compact_name, [](wchar_t ch) { return !std::iswalnum(ch); });
        auto keywords = description + L" " + compact_name + L" " + wide(code);
        auto add_aliases = [&](std::initializer_list<std::wstring_view> terms, std::wstring_view aliases) {
            if (std::ranges::any_of(terms, [&](auto term) { return description.find(term) != description.npos; })) keywords += aliases;
        };
        add_aliases({L"audio", L"volume", L"speaker", L"mute", L"headphone", L"earbud"}, L" audio sound speaker volume mixer playback");
        add_aliases({L"microphone", L"mic "}, L" audio mic microphone voice record input");
        add_aliases({L"desktop", L"monitor", L"window", L"laptop", L"system"}, L" desktop window screen display");
        add_aliases({L"keyboard"}, L" keyboard hotkey shortcut keys");
        add_aliases({L"settings", L"personalize"}, L" gear options preferences");
        std::ranges::transform(keywords, keywords.begin(), [](wchar_t ch) { return static_cast<wchar_t>(std::towlower(ch)); });
        icons.emplace(symbol, FluentIcon{std::move(name), std::move(keywords)});
        characters += symbol;
    }
    // Older Windows fonts can lack glyphs added in the documented version.
    auto dc = CreateCompatibleDC(nullptr);
    auto font = CreateFontW(-16, 0, 0, 0, FW_NORMAL, 0, 0, 0, DEFAULT_CHARSET,
        OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, DEFAULT_QUALITY, DEFAULT_PITCH, L"Segoe Fluent Icons");
    if (dc && font) {
        auto previous = SelectObject(dc, font);
        std::vector<WORD> glyphs(characters.size());
        auto count = static_cast<int>(characters.size());
        if (GetGlyphIndicesW(dc, characters.data(), count, glyphs.data(), GGI_MARK_NONEXISTING_GLYPHS) == static_cast<DWORD>(count)) {
            for (size_t i = 0; i < glyphs.size(); ++i) icons.at(characters[i]).available = glyphs[i] != 0xffff;
        }
        SelectObject(dc, previous);
    }
    if (font) DeleteObject(font);
    if (dc) DeleteDC(dc);
    return icons;
}

struct BundlerWindow {
    Window window;
    FrameworkElement view{nullptr};
    fs::path root = executable_directory();
    fs::path data = root.parent_path() / L"data";
    WindowState window_layout{data / L"window.json"};
    const std::map<wchar_t, FluentIcon> fluent_icons = load_fluent_icons(root / L"authoring/fluent-icons.json");
    fs::path project_path = data / L"project.json";
    Json project;
    std::vector<Json> parsed_sources;
    fs::path compiler, failed_source, status_target;
    bool output_was_edited = false;
    bool name_was_edited = false;
    bool checking_compiler = false;
    bool busy = false;
    int minimum_height = 430;
    int automatic_height = 0;

    BundlerWindow() {
        int argc;
        auto args = CommandLineToArgvW(GetCommandLineW(), &argc);
        if (args && argc == 2) project_path = fs::absolute(args[1]);
        if (args) LocalFree(args);
        fs::create_directories(project_path.parent_path());
        project = load_json(project_path, {{"version", 1}, {"appId", new_app_id()}, {"name", ""},
            {"administrator", false}, {"modules", Json::array()}});
        output_was_edited = project.value("customOutput", project.contains("output"));
        name_was_edited = project.value("customName", !project.value("name", "").empty());
        view = Markup::XamlReader::Load(label(read_file(root / L"bundler.xaml"))).as<FrameworkElement>();
        window.Title(L"Windstrap Bundler");
        set_mica_content(window, view);
        auto handle = hwnd(window);
        const auto maximize = window_layout.flag("maximized", false);
        const auto restored_height = window_layout.restore(handle, 654, 450, 570, minimum_height);
        if (window_layout.flag("autoHeight", !window_layout.values.contains("height"))) automatic_height = restored_height;
        SetWindowSubclass(handle, [](HWND window, UINT message, WPARAM w, LPARAM l, UINT_PTR, DWORD_PTR data) -> LRESULT {
            auto& bundler = *reinterpret_cast<BundlerWindow*>(data);
            if (message == WM_GETMINMAXINFO) {
                auto result = DefSubclassProc(window, message, w, l);
                minimum_size(window, l, 570, bundler.minimum_height);
                MONITORINFO monitor{sizeof(monitor)};
                if (GetMonitorInfoW(MonitorFromWindow(window, MONITOR_DEFAULTTONEAREST), &monitor)) {
                    auto& minimum = reinterpret_cast<MINMAXINFO*>(l)->ptMinTrackSize;
                    minimum.y = (std::min)(minimum.y, monitor.rcWork.bottom - monitor.rcWork.top);
                }
                return result;
            }
            bundler.window_layout.on_message(window, message, w, bundler.automatic_height);
            return DefSubclassProc(window, message, w, l);
        }, 1, reinterpret_cast<DWORD_PTR>(this));
        view.Loaded([this](auto&&, auto&&) { size_for_modules(); show_icon(); });
        auto form_height_changed = [this](auto&&, SizeChangedEventArgs const& event) {
            if (event.NewSize().Height == event.PreviousSize().Height || !view.IsLoaded()) return;
            window.DispatcherQueue().TryEnqueue([this] { size_for_modules(); });
        };
        named<Grid>(view, L"DropTarget").SizeChanged(form_height_changed);
        named<Grid>(view, L"BuildOptions").SizeChanged(form_height_changed);
        auto app_name = named<TextBox>(view, L"AppName");
        auto output = named<TextBox>(view, L"Output");
        app_name.Text(label(project.value("name", "")));
        if (!output_was_edited) set_default_output();
        else output.Text(fs::absolute(project_path.parent_path() / wide(project.value("output", ""))).lexically_normal().wstring());
        auto administrator = named<CheckBox>(view, L"Administrator");
        administrator.IsChecked(project.value("administrator", false));
        administrator.Click([this](auto const& sender, auto&&) {
            project["administrator"] = sender.template as<CheckBox>().IsChecked().GetBoolean();
            save_project();
        });
        auto export_option = named<CheckBox>(view, L"ExportWindhawk");
        export_option.IsChecked(project.value("exportWindhawk", false));
        ToolTipService::SetToolTip(export_option, box_value(L"Write the matching source and DLLs to a separate Windhawk folder beside the app."));
        export_option.Click([this](auto const& sender, auto&&) {
            project["exportWindhawk"] = sender.template as<CheckBox>().IsChecked().GetBoolean();
            save_project();
        });
        app_name.TextChanged([this](auto const& sender, auto&&) {
            auto name = text(sender.template as<TextBox>().Text());
            if (project.value("name", "") == name) return;
            name_was_edited = true;
            project["name"] = std::move(name);
            if (!output_was_edited) set_default_output();
            save_project();
            update_build_button();
        });
        output.TextChanged([this](auto const& sender, auto&&) {
            auto destination = saved_path(fs::path(std::wstring(sender.template as<TextBox>().Text())), project_path.parent_path());
            if (project.value("output", "") == destination) return;
            project["output"] = std::move(destination);
            output_was_edited = true;
            save_project();
            update_build_button();
        });
        named<Button>(view, L"ChooseIcon").Click([this](auto&&, auto&&) {
            try {
                auto paths = pick(hwnd(window), false, false, L"*.ico;*.svg");
                if (!paths.empty()) {
                    project["icon"] = saved_path(paths.front(), project_path.parent_path());
                    show_icon();
                    save_project();
                }
            } catch (const hresult_error& error) { status(error.message()); }
        });
        named<Button>(view, L"ResetIcon").Click([this](auto&&, auto&&) {
            project.erase("icon");
            show_icon();
            save_project();
        });
        show_icon();
        named<Button>(view, L"TrayBehavior").Click([this](auto&&, auto&&) { edit_tray(); });
        named<Button>(view, L"Browse").Click([this, output](auto&&, auto&&) {
            try {
                auto paths = pick(hwnd(window), true, false);
                if (!paths.empty()) output.Text(paths.front().wstring());
            } catch (const hresult_error& error) { status(error.message()); }
        });
        named<Button>(view, L"AddMods").Click([this](auto&&, auto&&) {
            try { add_sources(pick(hwnd(window), false, true, L"*.wh.cpp")); }
            catch (const hresult_error& error) { status(error.message()); }
        });
        auto target = named<Grid>(view, L"DropTarget");
        target.DragOver([this](auto&&, DragEventArgs const& event) {
            if (!busy && event.DataView().Contains(Windows::ApplicationModel::DataTransfer::StandardDataFormats::StorageItems())) {
                event.AcceptedOperation(Windows::ApplicationModel::DataTransfer::DataPackageOperation::Copy);
                event.DragUIOverride().Caption(L"Add mods to Windstrap");
            }
        });
        target.Drop([this](auto&&, DragEventArgs event) -> fire_and_forget {
            if (busy || !event.DataView().Contains(Windows::ApplicationModel::DataTransfer::StandardDataFormats::StorageItems())) co_return;
            auto deferral = event.GetDeferral();
            try {
                auto items = co_await event.DataView().GetStorageItemsAsync();
                std::vector<fs::path> paths;
                for (auto item : items) paths.emplace_back(item.Path().c_str());
                add_sources(paths);
            } catch (const hresult_error& error) { status(error.message()); }
            deferral.Complete();
        });
        named<Button>(view, L"Build").Click([this](auto&&, auto&&) { build(); });
        named<Button>(view, L"StatusAction").Click([this](auto&&, auto&&) {
            if (!status_target.empty()) ShellExecuteW(hwnd(window), L"open", status_target.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
        });
        named<Button>(view, L"SelectCompiler").Click([this](auto&&, auto&&) {
            try {
                auto paths = pick(hwnd(window), false, false, L"*.exe");
                if (!paths.empty()) check_compiler(paths.front(), true);
            } catch (const hresult_error& error) { status(error.message()); }
        });
        auto compiler_path = named<TextBox>(view, L"CompilerPath");
        compiler_path.TextChanged([this, compiler_path](auto&&, auto&&) {
            if (!checking_compiler) {
                auto current = std::wstring(compiler_path.Text());
                compiler_feedback(current.empty() || current == compiler.wstring() ? L"" : L"Press Enter to check this compiler path.");
            }
            update_build_button();
        });
        compiler_path.KeyDown([this, compiler_path](auto&&, Input::KeyRoutedEventArgs const& event) {
            if (event.Key() != Windows::System::VirtualKey::Enter || checking_compiler) return;
            event.Handled(true);
            auto path = std::wstring(compiler_path.Text());
            auto first = path.find_first_not_of(L" \t\"");
            if (first == path.npos) { compiler_path.Text(L""); return; }
            path = path.substr(first, path.find_last_not_of(L" \t\"") - first + 1);
            try { check_compiler(fs::absolute(project_path.parent_path() / path).lexically_normal(), true); }
            catch (const std::exception& error) { compiler_feedback(wide(error.what()), true); }
        });
        for (const auto& module : project.at("modules")) parsed_sources.push_back(get_source(module));
        render_modules();
        status(module_count());
        window.Activate();
        if (maximize) ShowWindow(handle, SW_MAXIMIZE);
        try { check_compiler(compiler_for_project(project, project_path.parent_path(), data), false); }
        catch (const std::exception& error) { compiler_feedback(wide(error.what()), true); }
    }

    // Leave the form and footer in place while giving the module list its own viewport.
    void size_for_modules() {
        auto handle = hwnd(window);
        if (!view.IsLoaded() || IsZoomed(handle) || IsIconic(handle)) return;
        auto rows = view.as<Grid>().RowDefinitions();
        auto title_bar = window.Content().as<Grid>().RowDefinitions().GetAt(0);
        auto margin = view.Margin();
        double fixed_height = title_bar.ActualHeight() + margin.Top + margin.Bottom;
        // Ignore the resizable space above the footer when fitting to content.
        for (uint32_t i : {0, 2, 3, 5}) fixed_height += rows.GetAt(i).ActualHeight();
        RECT outer, client;
        if (!GetWindowRect(handle, &outer) || !GetClientRect(handle, &client)) return;
        auto dpi = GetDpiForWindow(handle);
        auto current_height = outer.bottom - outer.top;
        auto frame = current_height - (client.bottom - client.top);
        bool at_automatic_size = std::abs(current_height - automatic_height) <= 2;
        auto module_height = rows.GetAt(1).ActualHeight();
        MONITORINFO monitor{sizeof(monitor)};
        const bool have_work_area = GetMonitorInfoW(MonitorFromWindow(handle, MONITOR_DEFAULTTONEAREST), &monitor);
        if (have_work_area) {
            double available = (monitor.rcWork.bottom - monitor.rcWork.top - frame) * 96.0 / dpi;
            auto scroll = named<ScrollViewer>(view, L"ModuleScroll");
            double cap = std::clamp(available - fixed_height - 2, 48.0, 240.0);
            if (scroll.MaxHeight() != cap) scroll.MaxHeight(cap);
            if (!parsed_sources.empty()) module_height = (std::min)(module_height, cap + 2);
        }
        int preferred = static_cast<int>(std::ceil(fixed_height + module_height));
        minimum_height = preferred + MulDiv(frame, 96, dpi);
        int target = frame + MulDiv(preferred, dpi, 96);
        if (have_work_area) {
            target = (std::min)(target, static_cast<int>(monitor.rcWork.bottom - monitor.rcWork.top));
            outer.top = std::clamp(outer.top, monitor.rcWork.top, monitor.rcWork.bottom - target);
        }
        if (target == current_height || (target < current_height && !at_automatic_size)) return;
        if (SetWindowPos(handle, nullptr, outer.left, outer.top, outer.right - outer.left, target, SWP_NOZORDER | SWP_NOACTIVATE)) {
            automatic_height = target;
        }
    }

    void set_default_output() {
        auto name = wide(project.value("name", ""));
        for (auto& character : name) if (std::wstring_view(L"\\/:*?\"<>|").find(character) != std::wstring_view::npos) character = L'_';
        fs::path destination;
        if (!name.empty()) {
            PWSTR folder = nullptr;
            auto result = SHGetKnownFolderPath(FOLDERID_Documents, 0, nullptr, &folder);
            const std::unique_ptr<wchar_t, decltype(&CoTaskMemFree)> documents(folder, CoTaskMemFree);
            if (SUCCEEDED(result)) destination = fs::path(documents.get()) / L"Windstrap Bundles" / name;
        }
        project["output"] = saved_path(destination, project_path.parent_path());
        named<TextBox>(view, L"Output").Text(destination.wstring());
    }

    // Keep paths inside this copy usable after moving the whole folder.
    std::string saved_path(const fs::path& path, const fs::path& base) const {
        if (path.is_absolute()) {
            auto inside = path.lexically_relative(root.parent_path());
            if (!inside.empty() && *inside.begin() != L"..") {
                auto relative = path.lexically_relative(base);
                if (!relative.empty()) return utf8(relative.wstring());
            }
        }
        return utf8(path.wstring());
    }

    void save_project() {
        try {
            project["customOutput"] = output_was_edited;
            project["customName"] = name_was_edited;
            save_json(project_path, project);
        } catch (const std::exception& error) { status(wide(error.what())); }
    }

    Json get_source(const Json& module) {
        try {
            return parse_source(root / L"authoring", read_file(project_path.parent_path() / wide(module.at("source").get<std::string>())));
        } catch (const std::exception& error) {
            return {{"error", error.what()}};
        }
    }

    void add_sources(const std::vector<fs::path>& paths) {
        if (busy) return;
        std::vector<std::wstring> invalid;
        const auto base = project_path.parent_path();
        for (const auto& path : paths) {
            auto source = saved_path(path, base);
            if (!source.ends_with(".wh.cpp")) { invalid.push_back(path.filename().wstring()); continue; }
            auto& modules = project.at("modules");
            const auto resolved = (base / path).lexically_normal();
            if (std::ranges::any_of(modules, [&](auto const& mod) {
                auto existing = (base / wide(mod.at("source").get<std::string>())).lexically_normal();
                return _wcsicmp(existing.c_str(), resolved.c_str()) == 0;
            })) continue;
            modules.push_back({{"source", source}});
            parsed_sources.push_back(get_source(modules.back()));
        }
        if (!name_was_edited && parsed_sources.size() == 1 && parsed_sources.front().contains("metadata")) {
            auto name = parsed_sources.front()["metadata"].value("name", "Desktop Tools");
            project["name"] = name;
            named<TextBox>(view, L"AppName").Text(label(name));
            if (!output_was_edited) set_default_output();
        }
        render_modules();
        status(module_count());
        if (!invalid.empty()) status(L"Choose original .wh.cpp files. Skipped " + invalid.front());
        save_project();
    }

    void status(std::wstring_view message) {
        auto control = named<TextBlock>(view, L"Status");
        control.Text(message.substr(0, message.find_first_of(L"\r\n")));
        ToolTipService::SetToolTip(control, box_value(hstring(message)));
    }

    std::wstring module_count() const {
        auto count = parsed_sources.size();
        return std::to_wstring(count) + (count == 1 ? L" module · Windows x64" : L" modules · Windows x64");
    }

    void show_icon() {
        auto path = fs::path(wide(project.value("icon", "")));
        auto caption = path.empty() ? L"Default icon" : path.filename().wstring();
        auto control = named<TextBlock>(view, L"IconLabel");
        control.Text(caption);
        ToolTipService::SetToolTip(control, box_value(caption + L" · Used for the EXE and tray icon"));
        named<Button>(view, L"ResetIcon").IsEnabled(!path.empty() && !busy);
        if (!view.IsLoaded()) return;
        auto preview = named<ContentPresenter>(view, L"AppIconPreview");
        auto fallback = glyph(default_module_glyph);
        fallback.FontSize(16);
        preview.Content(fallback);
        [](ContentPresenter target, FontIcon fallback, fs::path image) -> fire_and_forget {
            try {
                auto icon = co_await load_module_icon(image);
                icon.Width(16);
                icon.Height(16);
                if (target.Content() == fallback) target.Content(icon);
            } catch (const hresult_error&) {}
        }(preview, fallback, path.empty() ? root / L"authoring/default.ico" : project_path.parent_path() / path);
    }

    void update_build_button() {
        named<Button>(view, L"Build").IsEnabled(!busy && !checking_compiler && !compiler.empty() && !parsed_sources.empty()
            && named<TextBox>(view, L"CompilerPath").Text() == compiler.wstring()
            && !project.value("name", "").empty() && !project.value("output", "").empty());
    }

    void compiler_feedback(std::wstring_view message, bool error = false) {
        auto control = named<TextBlock>(view, L"CompilerFeedback");
        control.Text(message.substr(0, message.find_first_of(L"\r\n")));
        ToolTipService::SetToolTip(control, box_value(hstring(message)));
        auto brush = error ? L"SystemFillColorCriticalBrush" : L"TextFillColorSecondaryBrush";
        control.Foreground(Application::Current().Resources().Lookup(box_value(brush)).as<Media::Brush>());
        control.Visibility(message.empty() ? Visibility::Collapsed : Visibility::Visible);
    }

    void check_compiler(fs::path candidate, bool remember) {
        if (candidate.empty()) return;
        checking_compiler = true;
        auto input = named<TextBox>(view, L"CompilerPath");
        input.Text(candidate.wstring());
        input.IsReadOnly(true);
        compiler_feedback(L"");
        if (named<TextBlock>(view, L"Status").Text() == module_count()) status(L"Checking compiler…");
        named<Button>(view, L"SelectCompiler").IsEnabled(false);
        update_build_button();
        auto dispatcher = window.DispatcherQueue();
        std::thread([this, dispatcher, candidate = std::move(candidate), remember] {
            std::wstring version, error;
            try { version = wide(compiler_version(candidate, root / L"authoring")); }
            catch (const std::exception& failure) { error = wide(failure.what()); }
            dispatcher.TryEnqueue([this, candidate, remember, version, error] {
                checking_compiler = false;
                if (error.empty()) {
                    compiler = candidate;
                    if (remember) try {
                        fs::create_directories(data);
                        save_json(data / L"compiler.json", {{"compiler", saved_path(candidate, data)}});
                        project.erase("compiler");
                        project.erase("sdk");
                        save_project();
                    } catch (const std::exception& failure) { status(wide(failure.what())); }
                }
                compiler_feedback(error, !error.empty());
                if (named<TextBlock>(view, L"Status").Text() == L"Checking compiler…") status(module_count());
                auto input = named<TextBox>(view, L"CompilerPath");
                ToolTipService::SetToolTip(input, box_value(error.empty() ? candidate.wstring() + L"\n" + version : candidate.wstring()));
                input.IsReadOnly(false);
                named<Button>(view, L"SelectCompiler").IsEnabled(true);
                update_build_button();
            });
        }).detach();
    }

    void render_modules() {
        auto list = named<StackPanel>(view, L"Modules");
        list.Children().Clear();
        auto& modules = project.at("modules");
        auto project_id = project.at("appId").get<std::string>();
        Json opened = Json::object();
        auto layouts = window_layout.values.find("expandedCards");
        if (layouts != window_layout.values.end() && layouts->is_object()) {
            auto cards = layouts->find(project_id);
            if (cards != layouts->end() && cards->is_object()) opened = *cards;
        }
        auto remember_card = [this, project_id](const std::string& source, bool expanded) {
            auto& layouts = window_layout.values["expandedCards"];
            if (!layouts.is_object()) layouts = Json::object();
            auto& cards = layouts[project_id];
            if (!cards.is_object()) cards = Json::object();
            if (expanded) {
                cards[source] = true;
            } else {
                cards.erase(source);
                if (cards.empty()) layouts.erase(project_id);
            }
            window_layout.save();
        };
        auto pane = named<Border>(view, L"ModulePane");
        auto visibility = modules.empty() ? Visibility::Collapsed : Visibility::Visible;
        if (pane.Visibility() != visibility) {
            pane.Visibility(visibility);
            named<Grid>(view, L"EmptyDropZone").Visibility(modules.empty() ? Visibility::Visible : Visibility::Collapsed);
        }
        for (size_t index = 0; index < modules.size(); ++index) {
            auto& module = modules[index];
            const auto& parsed = parsed_sources[index];
            auto metadata = parsed.value("metadata", Json::object());
            auto source_key = module.at("source").get<std::string>();
            auto source = fs::path(wide(source_key));
            auto default_name = metadata.value("name", utf8(source.stem().wstring()));
            Grid header;
            ColumnDefinition symbol, title, filename, commands;
            symbol.Width({24, GridUnitType::Pixel});
            commands.Width({1, GridUnitType::Auto});
            header.ColumnDefinitions().Append(symbol);
            header.ColumnDefinitions().Append(title);
            header.ColumnDefinitions().Append(filename);
            header.ColumnDefinitions().Append(commands);
            header.ColumnSpacing(7);
            auto default_glyph = module.value("glyph", default_module_glyph);
            auto module_icon = fs::path(wide(module.value("icon", "")));
            ContentPresenter icon_slot;
            icon_slot.VerticalAlignment(VerticalAlignment::Center);
            icon_slot.HorizontalContentAlignment(HorizontalAlignment::Center);
            icon_slot.Content(sidebar_icon(default_glyph));
            header.Children().Append(icon_slot);
            if (!module_icon.empty()) {
                [](ContentPresenter target, fs::path path) -> fire_and_forget {
                    auto fallback = target.Content();
                    try {
                        auto image = co_await load_module_icon(std::move(path));
                        if (target.Content() == fallback) target.Content(sidebar_icon({}, image.Source()));
                    }
                    catch (const hresult_error&) {}
                }(icon_slot, (project_path.parent_path() / module_icon).lexically_normal());
            }
            auto name_label = heading(wide(default_name), 14);
            name_label.TextWrapping(TextWrapping::NoWrap);
            name_label.TextTrimming(TextTrimming::CharacterEllipsis);
            name_label.VerticalAlignment(VerticalAlignment::Center);
            Grid::SetColumn(name_label, 1);
            header.Children().Append(name_label);
            auto source_label = paragraph(source.filename().wstring());
            source_label.FontSize(13);
            source_label.TextWrapping(TextWrapping::NoWrap);
            source_label.TextTrimming(TextTrimming::CharacterEllipsis);
            source_label.VerticalAlignment(VerticalAlignment::Center);
            const bool failed = !failed_source.empty() && fs::absolute(project_path.parent_path() / source).lexically_normal() == failed_source;
            if (parsed.contains("error") || failed) source_label.Text(source.filename().wstring() + L" · Error");
            Grid::SetColumn(source_label, 2);
            header.Children().Append(source_label);
            ToolTipService::SetToolTip(source_label, box_value(source.wstring()));
            Expander row;
            row.Header(header);
            set_accessible_name(row, wide(default_name));
            row.MinHeight(28);
            row.Padding({10, 10, 10, 10});
            row.HorizontalAlignment(HorizontalAlignment::Stretch);
            row.HorizontalContentAlignment(HorizontalAlignment::Stretch);
            row.IsExpanded(opened.contains(source_key) && opened.at(source_key) == true);
            row.Expanding([remember_card, source_key](auto&&, auto&&) { remember_card(source_key, true); });
            row.Collapsed([remember_card, source_key](auto&&, auto&&) { remember_card(source_key, false); });
            StackPanel fields;
            fields.Spacing(6);
            Grid identity;
            ColumnDefinition name_column, icon_column;
            name_column.Width({3, GridUnitType::Star});
            icon_column.Width({2, GridUnitType::Star});
            identity.ColumnDefinitions().Append(name_column);
            identity.ColumnDefinitions().Append(icon_column);
            identity.ColumnSpacing(8);
            identity.RowDefinitions().Append(RowDefinition());
            identity.RowDefinitions().Append(RowDefinition());
            for (auto definition : identity.RowDefinitions()) definition.Height({1, GridUnitType::Auto});
            identity.RowSpacing(4);
            auto name_caption = paragraph(L"Display name");
            identity.Children().Append(name_caption);
            auto icon_caption = paragraph(L"Module icon");
            Grid::SetColumn(icon_caption, 1);
            identity.Children().Append(icon_caption);
            TextBox display_name;
            set_accessible_name(display_name, L"Display name");
            display_name.PlaceholderText(wide(default_name));
            display_name.Text(label(module.value("name", "")));
            display_name.TextChanged([this, index](auto const& sender, auto&&) {
                auto value = text(sender.template as<TextBox>().Text());
                if (value.empty()) project["modules"][index].erase("name");
                else project["modules"][index]["name"] = value;
                save_project();
            });
            Grid::SetRow(display_name, 1);
            identity.Children().Append(display_name);
            Grid icon_picker;
            ColumnDefinition chooser, selection;
            chooser.Width({0, GridUnitType::Auto});
            icon_picker.ColumnDefinitions().Append(chooser);
            icon_picker.ColumnDefinitions().Append(selection);
            icon_picker.ColumnSpacing(6);
            icon_picker.VerticalAlignment(VerticalAlignment::Center);
            auto icon_name = paragraph(module_icon.empty() ? (module.contains("glyph") ? L"Fluent icon" : L"Default") : module_icon.filename().wstring());
            icon_name.TextTrimming(TextTrimming::CharacterEllipsis);
            icon_name.VerticalAlignment(VerticalAlignment::Center);
            Button choose;
            choose.Content(box_value(L"Choose icon…"));
            set_accessible_name(choose, L"Choose module icon");
            choose.Flyout(module_icon_picker(index, icon_slot, icon_name, default_name));
            icon_picker.Children().Append(choose);
            Grid::SetColumn(icon_name, 1);
            icon_picker.Children().Append(icon_name);
            Grid::SetRow(icon_picker, 1);
            Grid::SetColumn(icon_picker, 1);
            identity.Children().Append(icon_picker);
            fields.Children().Append(identity);

            for (auto const& include : metadata.value("include", std::vector<std::string>{})) {
                if (include == "windhawk-mod-uiaccess.exe" || include == "windhawk-mod-elevated.exe") {
                    fields.Children().Append(paragraph(L"This mod declares a higher-privilege Windhawk host. Administrator mode applies to the entire bundle."));
                    break;
                }
            }
            if (parsed.contains("error")) fields.Children().Append(paragraph(wide(parsed.at("error").get<std::string>())));
            Button actions;
            actions.Content(SymbolIcon(Symbol::More));
            actions.Padding({6, 0, 6, 0});
            actions.MinWidth(26);
            actions.MinHeight(26);
            set_accessible_name(actions, wide(default_name) + L" actions");
            ToolTipService::SetToolTip(actions, box_value(L"Module actions"));
            MenuFlyout commands_menu;
            auto add_command = [&](const wchar_t* title, auto handler, bool enabled = true) {
                MenuFlyoutItem item;
                item.Text(title);
                item.IsEnabled(enabled);
                item.Click([handler](auto&&, auto&&) { handler(); });
                commands_menu.Items().Append(item);
            };
            add_command(L"Preview settings…", [this, index] { open_preview(index); });
            for (int direction : {-1, 1}) {
                add_command(direction < 0 ? L"Move up" : L"Move down", [this, index, direction] {
                    if (busy) return;
                    size_t other = direction < 0 ? index - 1 : index + 1;
                    auto& modules = project["modules"];
                    std::swap(modules[index], modules[other]);
                    std::swap(parsed_sources[index], parsed_sources[other]);
                    save_project();
                    render_modules();
                }, direction < 0 ? index > 0 : index + 1 < modules.size());
            }
            commands_menu.Items().Append(MenuFlyoutSeparator());
            add_command(L"Remove", [this, index, remember_card, source_key] {
                if (busy) return;
                auto& modules = project["modules"];
                auto id = parsed_sources[index].value("metadata", Json::object()).value("id", "");
                if (!id.empty() && project.contains("tray")) {
                    auto& items = project["tray"].at("items");
                    for (auto item = items.begin(); item != items.end();) {
                        if (item->value("module", "") == id) item = items.erase(item);
                        else ++item;
                    }
                }
                modules.erase(modules.begin() + index);
                parsed_sources.erase(parsed_sources.begin() + index);
                remember_card(source_key, false);
                save_project();
                render_modules();
                status(module_count());
            });
            actions.Flyout(commands_menu);
            Grid::SetColumn(actions, 3);
            header.Children().Append(actions);
            row.Content(fields);
            list.Children().Append(row);
        }
        update_build_button();
    }

    Flyout module_icon_picker(size_t index, ContentPresenter icon_slot, TextBlock selection_name, const std::string& source_name) {
        static constexpr wchar_t common[] = {
            0xe713, 0xe770, 0xe78b, 0xe8a7, 0xe8a9, 0xe89a, 0xe7f4, 0xe7f7,
            0xe765, 0xe8b0, 0xe767, 0xe74f, 0xe7f6, 0xe7f5, 0xe714, 0xe768,
            0xe7fc, 0xe756, 0xe8a5, 0xe8b7, 0xe8b9, 0xe790, 0xe706, 0xe793,
            0xe701, 0xe702, 0xe774, 0xe753, 0xe785, 0xe7ef, 0xe787, 0xe708,
            0xe718, 0xe8a0, 0xe776, 0xe771
        };
        struct PickerState { bool all = false, synchronizing = false; };
        auto state = std::make_shared<PickerState>();
        Flyout flyout;
        StackPanel body;
        body.Width(328);
        body.Spacing(6);
        TextBox search;
        search.PlaceholderText(L"Search icons");
        search.MinHeight(32);
        set_accessible_name(search, L"Search icons");
        body.Children().Append(search);

        Grid preview;
        ColumnDefinition thumbnail, description, swatches;
        thumbnail.Width({20, GridUnitType::Pixel});
        swatches.Width({0, GridUnitType::Auto});
        for (auto column : {thumbnail, description, swatches}) preview.ColumnDefinitions().Append(column);
        preview.ColumnSpacing(6);
        body.Children().Append(preview);
        auto show_selection = [this, index, weak_slot = weak_ref(icon_slot), selection_name, preview, source_name] {
            auto slot = weak_slot.get();
            if (!slot || index >= project.at("modules").size()) return;
            const auto& module = project["modules"][index];
            auto image = slot.Content().try_as<ImageIcon>();
            auto code = module.value("glyph", default_module_glyph);
            auto path = fs::path(wide(module.value("icon", "")));
            auto symbol = wide(code);
            auto found = symbol.empty() ? fluent_icons.end() : fluent_icons.find(symbol.front());
            auto icon_name = !path.empty() ? path.filename().wstring() : !module.contains("glyph") ? L"Default" :
                found != fluent_icons.end() ? found->second.name : L"Fluent icon";
            auto image_source = image ? image.Source() : Media::ImageSource{nullptr};
            preview.Children().Clear();
            preview.Children().Append(sidebar_icon(code, image_source));
            StackPanel captions;
            captions.VerticalAlignment(VerticalAlignment::Center);
            auto name = paragraph(wide(module.value("name", source_name)));
            auto selected = paragraph(icon_name);
            selected.FontSize(12);
            for (auto caption : {name, selected}) {
                caption.TextWrapping(TextWrapping::NoWrap);
                caption.TextTrimming(TextTrimming::CharacterEllipsis);
                captions.Children().Append(caption);
            }
            Grid::SetColumn(captions, 1);
            preview.Children().Append(captions);
            StackPanel samples;
            samples.Orientation(Orientation::Horizontal);
            samples.Spacing(5);
            for (bool dark : {false, true}) {
                Border sample;
                sample.Width(30);
                sample.Height(28);
                sample.CornerRadius({4, 4, 4, 4});
                sample.Background(Media::SolidColorBrush(dark ? Windows::UI::Color{255,32,32,32} : Windows::UI::Color{255,244,244,244}));
                auto icon = sidebar_icon(code, image_source);
                if (auto font = icon.try_as<FontIcon>()) {
                    font.Foreground(Media::SolidColorBrush(dark ? Windows::UI::Color{255,255,255,255} : Windows::UI::Color{255,32,32,32}));
                }
                icon.VerticalAlignment(VerticalAlignment::Center);
                icon.HorizontalAlignment(HorizontalAlignment::Center);
                sample.Child(icon);
                ToolTipService::SetToolTip(sample, box_value(dark ? L"Dark preview" : L"Light preview"));
                samples.Children().Append(sample);
            }
            Grid::SetColumn(samples, 2);
            preview.Children().Append(samples);
            selection_name.Text(icon_name);
            ToolTipService::SetToolTip(selection_name, box_value(path.empty() ? icon_name : path.wstring()));
        };
        icon_slot.RegisterPropertyChangedCallback(ContentPresenter::ContentProperty(), [show_selection](auto&&, auto&&) { show_selection(); });

        Grid list_header;
        TextBlock count;
        count.VerticalAlignment(VerticalAlignment::Center);
        HyperlinkButton browse;
        browse.HorizontalAlignment(HorizontalAlignment::Right);
        browse.Padding({6, 3, 2, 3});
        list_header.Children().Append(count);
        list_header.Children().Append(browse);
        body.Children().Append(list_header);
        auto grid = Markup::XamlReader::Load(LR"(
<GridView xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation"
          SelectionMode="Single" SingleSelectionFollowsFocus="False" MaxHeight="170">
  <GridView.ItemsPanel>
    <ItemsPanelTemplate><ItemsWrapGrid Orientation="Horizontal" ItemWidth="40" ItemHeight="34"/></ItemsPanelTemplate>
  </GridView.ItemsPanel>
  <GridView.ItemContainerStyle>
    <Style TargetType="GridViewItem">
      <Setter Property="MinWidth" Value="0"/>
      <Setter Property="MinHeight" Value="0"/>
      <Setter Property="Margin" Value="1"/>
      <Setter Property="Padding" Value="0"/>
      <Setter Property="HorizontalContentAlignment" Value="Center"/>
      <Setter Property="VerticalContentAlignment" Value="Center"/>
    </Style>
  </GridView.ItemContainerStyle>
  <GridView.ItemTemplate>
    <DataTemplate><FontIcon FontFamily="Segoe Fluent Icons" FontSize="18" Glyph="{Binding}"/></DataTemplate>
  </GridView.ItemTemplate>
</GridView>)").as<GridView>();
        grid.TabFocusNavigation(Input::KeyboardNavigationMode::Once);
        grid.XYFocusKeyboardNavigation(Input::XYFocusKeyboardNavigationMode::Enabled);
        set_accessible_name(grid, L"Fluent icons");
        body.Children().Append(grid);
        auto no_results = paragraph(L"No icons match your search.");
        no_results.Margin({4, 8, 4, 8});
        body.Children().Append(no_results);
        TextBlock focused_name;
        focused_name.MinHeight(18);
        focused_name.FontSize(12);
        focused_name.TextTrimming(TextTrimming::CharacterEllipsis);
        body.Children().Append(focused_name);

        grid.ContainerContentChanging([this](auto&&, ContainerContentChangingEventArgs const& args) {
            if (args.InRecycleQueue()) return;
            auto symbol = unbox_value<hstring>(args.Item());
            const auto& icon = fluent_icons.at(symbol[0]);
            auto display = icon.available ? icon.name : icon.name + L" (unavailable in this Windows font)";
            auto item = args.ItemContainer();
            set_accessible_name(item, display);
            ToolTipService::SetToolTip(item, box_value(display));
            item.IsEnabled(icon.available);
        });
        auto name_at = [focused_name](DependencyObject node) {
            while (node) {
                if (auto item = node.try_as<GridViewItem>()) {
                    focused_name.Text(Automation::AutomationProperties::GetName(item));
                    break;
                }
                node = Media::VisualTreeHelper::GetParent(node);
            }
        };
        grid.GettingFocus([name_at](auto&&, Input::GettingFocusEventArgs const& args) { name_at(args.NewFocusedElement()); });
        grid.PointerMoved([name_at](auto&&, Input::PointerRoutedEventArgs const& args) {
            name_at(args.OriginalSource().try_as<DependencyObject>());
        });

        auto sync_selection = [this, index, state, weak_grid = weak_ref(grid)] {
            auto control = weak_grid.get();
            if (!control) return;
            const auto& module = project["modules"][index];
            auto wanted = module.value("icon", "").empty() ? label(module.value("glyph", default_module_glyph)) : hstring{};
            state->synchronizing = true;
            auto items = control.Items();
            int32_t selected = -1;
            for (uint32_t i = 0; i < items.Size(); ++i) {
                if (unbox_value<hstring>(items.GetAt(i)) == wanted) { selected = static_cast<int32_t>(i); break; }
            }
            control.SelectedIndex(selected);
            state->synchronizing = false;
        };
        grid.SelectionChanged([this, index, state, weak_slot = weak_ref(icon_slot), sync_selection](auto sender, auto&&) {
            if (state->synchronizing) return;
            auto selected = sender.template as<GridView>().SelectedItem();
            auto slot = weak_slot.get();
            if (!slot) return;
            if (!selected) { sync_selection(); return; }
            auto& module = project["modules"][index];
            auto symbol = unbox_value<hstring>(selected);
            if (!fluent_icons.at(symbol[0]).available) { sync_selection(); return; }
            auto code = text(symbol);
            module.erase("icon");
            module["glyph"] = code;
            slot.Content(sidebar_icon(code));
            save_project();
        });
        auto render = [this, state, grid, count, weak_browse = weak_ref(browse), no_results, focused_name, sync_selection](std::wstring query) {
            for (auto& ch : query) ch = std::iswalnum(ch) ? static_cast<wchar_t>(std::towlower(ch)) : L' ';
            std::wistringstream input(query);
            std::vector<std::wstring> terms;
            for (std::wstring term; input >> term;) {
                if (term != L"u" || query.find(L"u ") != 0) terms.push_back(term);
            }
            const bool filtering = !terms.empty();
            auto items = single_threaded_vector<Windows::Foundation::IInspectable>();
            auto append = [&](wchar_t code) { items.Append(box_value(hstring(std::wstring_view(&code, 1)))); };
            if (!filtering && !state->all) {
                for (auto symbol : common) if (fluent_icons.contains(symbol)) append(symbol);
            } else {
                std::vector<wchar_t> aliases;
                for (const auto& [symbol, icon] : fluent_icons) {
                    if (!std::ranges::all_of(terms, [&](auto& term) { return icon.keywords.find(term) != icon.keywords.npos; })) continue;
                    auto name = icon.name;
                    std::ranges::transform(name, name.begin(), [](wchar_t ch) { return static_cast<wchar_t>(std::towlower(ch)); });
                    if (std::ranges::all_of(terms, [&](auto& term) { return name.find(term) != name.npos; })) append(symbol);
                    else aliases.push_back(symbol);
                }
                for (auto symbol : aliases) append(symbol);
            }
            grid.Visibility(items.Size() ? Visibility::Visible : Visibility::Collapsed);
            no_results.Visibility(items.Size() ? Visibility::Collapsed : Visibility::Visible);
            state->synchronizing = true;
            grid.ItemsSource(items);
            sync_selection();
            if (items.Size()) {
                grid.DispatcherQueue().TryEnqueue([weak_grid = weak_ref(grid), items] {
                    auto current = weak_grid.get();
                    if (current && current.ItemsSource() == items) current.ScrollIntoView(items.GetAt(0), ScrollIntoViewAlignment::Leading);
                });
            }
            count.Text(std::to_wstring(items.Size()) + (filtering ? L" results" : state->all ? L" icons" : L" common icons"));
            if (auto link = weak_browse.get()) link.Content(box_value(!filtering && state->all ? L"Show common" : L"Browse all"));
            focused_name.Text(L"");
        };
        search.TextChanged([render](auto sender, auto&&) { render(std::wstring(sender.template as<TextBox>().Text())); });
        browse.Click([render, state, search](auto&&, auto&&) {
            state->all = !search.Text().empty() || !state->all;
            if (search.Text().empty()) render({});
            else search.Text(L"");
        });
        flyout.Opening([render, state, search, show_selection](auto&&, auto&&) {
            state->all = false;
            if (search.Text().empty()) render({});
            else search.Text(L"");
            show_selection();
        });

        StackPanel commands;
        commands.Orientation(Orientation::Horizontal);
        commands.Spacing(6);
        Button import;
        import.Content(box_value(L"Import SVG / PNG\u2026"));
        set_accessible_name(import, L"Import module image");
        import.Click([this, index, weak_slot = weak_ref(icon_slot), sync_selection](auto sender, auto&&) -> fire_and_forget {
            auto control = sender.template as<Button>();
            try {
                auto paths = pick(hwnd(window), false, false, L"*.svg;*.png");
                if (paths.empty()) co_return;
                auto previous = project["modules"][index];
                control.IsEnabled(false);
                auto image = co_await load_module_icon(paths.front());
                auto slot = weak_slot.get();
                auto& modules = project.at("modules");
                if (!busy && slot && slot.IsLoaded() && index < modules.size() && modules[index] == previous) {
                    modules[index].erase("glyph");
                    modules[index]["icon"] = saved_path(paths.front(), project_path.parent_path());
                    slot.Content(sidebar_icon({}, image.Source()));
                    sync_selection();
                    save_project();
                }
            } catch (const hresult_error& error) { status(error.message()); }
            catch (const std::exception& error) { status(wide(error.what())); }
            control.IsEnabled(true);
        });
        commands.Children().Append(import);
        auto reset = button(L"Reset", [this, index, icon_slot, sync_selection] {
            auto& module = project["modules"][index];
            module.erase("glyph");
            module.erase("icon");
            icon_slot.Content(sidebar_icon(default_module_glyph));
            sync_selection();
            save_project();
        });
        set_accessible_name(reset, L"Reset module icon");
        commands.Children().Append(reset);
        body.Children().Append(commands);
        flyout.Content(body);
        show_selection();
        return flyout;
    }

    fire_and_forget edit_tray() {
        try {
            Json modules = Json::array();
            std::vector<std::pair<std::string, std::wstring>> module_choices;
            for (size_t index = 0; index < parsed_sources.size(); ++index) {
                auto metadata = parsed_sources[index].value("metadata", Json::object());
                if (!metadata.contains("id")) continue;
                const auto& module = project["modules"][index];
                auto id = metadata.at("id").get<std::string>();
                modules.push_back({{"id", id}, {"restartLabel", module.value("restartLabel", "")}});
                module_choices.emplace_back(id, wide(module.value("name", metadata.value("name", id))));
            }
            auto draft = project.contains("tray") ? project.at("tray") : tray_definition(Json::object(), modules);
            auto& items = draft.at("items");
            const std::vector<std::pair<std::string, std::wstring>> click_choices{
                {"settings", L"Open Settings"}, {"menu", L"Show tray menu"}, {"none", L"Do nothing"}};
            const std::vector<std::pair<std::string, std::wstring>> menu_choices{{"settings", L"Open Settings"},
                {"restart", L"Restart module"}, {"toggle", L"Enable / Disable module"}, {"separator", L"Separator"}, {"quit", L"Quit app"}};
            auto combo = [](std::wstring_view name, const auto& choices, const std::string& selected) {
                ComboBox control;
                set_accessible_name(control, name);
                control.PlaceholderText(name);
                control.HorizontalAlignment(HorizontalAlignment::Stretch);
                for (const auto& [key, title] : choices) {
                    ComboBoxItem item;
                    item.Content(box_value(title));
                    item.Tag(box_value(label(key)));
                    control.Items().Append(item);
                    if (key == selected) control.SelectedItem(item);
                }
                return control;
            };
            auto selection = [](ComboBox const& control) {
                auto item = control.SelectedItem().try_as<ComboBoxItem>();
                return item ? text(unbox_value<hstring>(item.Tag())) : "";
            };
            StackPanel content;
            content.Spacing(8);
            content.MinWidth(480);
            Grid clicks;
            clicks.ColumnDefinitions().Append(ColumnDefinition());
            clicks.ColumnDefinitions().Append(ColumnDefinition());
            clicks.ColumnSpacing(8);
            auto left = combo(L"Left click", click_choices, draft.value("leftClick", "settings"));
            auto right = combo(L"Right click", click_choices, draft.value("rightClick", "menu"));
            left.Header(box_value(L"Left click"));
            right.Header(box_value(L"Right click"));
            clicks.Children().Append(left);
            Grid::SetColumn(right, 1);
            clicks.Children().Append(right);
            content.Children().Append(clicks);
            content.Children().Append(heading(L"Tray menu", 15));
            StackPanel rows;
            rows.Spacing(8);
            auto render_rows = [&] (auto& self) -> void {
                rows.Children().Clear();
                for (size_t index = 0; index < items.size(); ++index) {
                    auto& item = items[index];
                    StackPanel row;
                    row.Spacing(4);
                    Grid fields;
                    ColumnDefinition action_column, module_column, controls_column;
                    controls_column.Width({0, GridUnitType::Auto});
                    for (auto column : {action_column, module_column, controls_column}) fields.ColumnDefinitions().Append(column);
                    fields.ColumnSpacing(5);
                    auto action = combo(L"Action", menu_choices, item.value("action", ""));
                    auto module = combo(L"Module", module_choices, item.value("module", ""));
                    TextBox caption;
                    caption.MinHeight(32);
                    set_accessible_name(caption, L"Menu label override");
                    caption.Text(label(item.value("label", "")));
                    auto show_fields = [module, caption](const std::string& value) {
                        module.Visibility(value == "restart" || value == "toggle" ? Visibility::Visible : Visibility::Collapsed);
                        caption.Visibility(value == "separator" ? Visibility::Collapsed : Visibility::Visible);
                        caption.PlaceholderText(value == "toggle" ? L"Module name override (optional)" : L"Label override (optional)");
                    };
                    show_fields(item.value("action", ""));
                    action.SelectionChanged([&items, index, selection, show_fields](auto sender, auto&&) {
                        auto selected = selection(sender.template as<ComboBox>());
                        items[index]["action"] = selected;
                        show_fields(selected);
                    });
                    module.SelectionChanged([&items, index, selection](auto sender, auto&&) {
                        items[index]["module"] = selection(sender.template as<ComboBox>());
                    });
                    caption.TextChanged([&items, index](auto sender, auto&&) {
                        items[index]["label"] = text(sender.template as<TextBox>().Text());
                    });
                    fields.Children().Append(action);
                    Grid::SetColumn(module, 1);
                    fields.Children().Append(module);
                    StackPanel controls;
                    controls.Orientation(Orientation::Horizontal);
                    controls.Spacing(3);
                    for (int direction : {-1, 1, 0}) {
                        auto control = button(direction < 0 ? L"↑" : direction > 0 ? L"↓" : L"×", [&items, &self, index, direction] {
                            if (direction) std::swap(items[index], items[direction < 0 ? index - 1 : index + 1]);
                            else items.erase(items.begin() + index);
                            self(self);
                        });
                        set_accessible_name(control, direction < 0 ? L"Move tray item up" : direction > 0 ? L"Move tray item down" : L"Remove tray item");
                        control.IsEnabled(direction == 0 || (direction < 0 ? index > 0 : index + 1 < items.size()));
                        controls.Children().Append(control);
                    }
                    Grid::SetColumn(controls, 2);
                    fields.Children().Append(controls);
                    row.Children().Append(fields);
                    row.Children().Append(caption);
                    rows.Children().Append(row);
                }
            };
            render_rows(render_rows);
            ScrollViewer scroll;
            scroll.Content(rows);
            scroll.MaxHeight(std::clamp(view.ActualHeight() - 205, 112.0, 250.0));
            content.Children().Append(scroll);
            content.Children().Append(button(L"Add item", [&] {
                items.push_back({{"action", "settings"}});
                render_rows(render_rows);
                scroll.ChangeView(nullptr, scroll.ScrollableHeight(), nullptr, true);
            }));
            auto error = paragraph(L"");
            content.Children().Append(error);
            ContentDialog dialog;
            dialog.XamlRoot(view.XamlRoot());
            dialog.Title(box_value(L"Tray behavior"));
            dialog.Content(content);
            dialog.PrimaryButtonText(L"Save");
            dialog.CloseButtonText(L"Cancel");
            dialog.PrimaryButtonClick([&](auto&&, ContentDialogButtonClickEventArgs const& event) {
                draft["leftClick"] = selection(left);
                draft["rightClick"] = selection(right);
                try {
                    project["tray"] = tray_definition({{"tray", draft}}, modules);
                    save_project();
                } catch (const std::exception& failure) {
                    error.Text(wide(failure.what()));
                    event.Cancel(true);
                }
            });
            co_await dialog.ShowAsync();
            rows.Children().Clear();
        } catch (const hresult_error& error) { status(error.message()); }
        catch (const std::exception& error) { status(wide(error.what())); }
    }

    fire_and_forget open_preview(size_t index) {
        try {
            auto module = project["modules"][index];
            auto source = get_source(module);
            if (source.contains("error")) throw std::runtime_error(source["error"].get<std::string>());
            module["schema"] = std::move(source["initialSettings"]);
            if (!module.contains("presentation")) module["presentation"] = Json::object();
            module["name"] = module.value("name", source.at("metadata").value("name", "Module"));
            auto icon = sidebar_icon(module.value("glyph", default_module_glyph));
            if (auto path = module.value("icon", ""); !path.empty()) try {
                auto image = co_await load_module_icon((project_path.parent_path() / wide(path)).lexically_normal());
                icon = sidebar_icon({}, image.Source());
            } catch (const hresult_error&) {}
            co_await preview_settings(view, std::move(module), icon);
        } catch (const std::exception& error) { status(wide(error.what())); }
        catch (const hresult_error& error) { status(error.message()); }
    }

    void build() {
        if (busy || compiler.empty()) return;
        busy = true;
        save_project();
        failed_source.clear();
        render_modules();
        auto enable_fields = [this](bool enabled) {
            for (auto name : {L"AddMods", L"AppName", L"Output", L"Browse", L"ChooseIcon", L"Administrator", L"ExportWindhawk", L"SelectCompiler", L"TrayBehavior"}) {
                named<Control>(view, name).IsEnabled(enabled);
            }
            named<ScrollViewer>(view, L"ModuleScroll").IsEnabled(enabled);
            named<TextBox>(view, L"CompilerPath").IsEnabled(enabled);
            show_icon();
        };
        enable_fields(false);
        named<Button>(view, L"StatusAction").Visibility(Visibility::Collapsed);
        status(L"Preparing bundle…");
        auto dispatcher = window.DispatcherQueue();
        auto settings = project;
        settings["compiler"] = utf8(compiler.wstring());
        auto output = fs::absolute(project_path.parent_path() / wide(settings.at("output").get<std::string>())).lexically_normal();
        std::thread([this, dispatcher, enable_fields, settings = std::move(settings), output] {
            std::wstring error;
            fs::path failed, log;
            try {
                bundle(settings, project_path.parent_path(), root, [&](std::wstring_view message) {
                    dispatcher.TryEnqueue([this, message = std::wstring(message)] { status(message); });
                });
            } catch (const ModuleBuildError& failure) {
                error = wide(failure.what());
                failed = failure.source.lexically_normal();
                log = failure.log;
            } catch (const std::exception& failure) { error = wide(failure.what()); }
            dispatcher.TryEnqueue([this, enable_fields, error, failed, log, output] {
                busy = false;
                failed_source = failed;
                enable_fields(true);
                render_modules();
                status(error.empty() ? L"Bundle ready" : error);
                status_target = error.empty() ? output : log;
                auto action = named<Button>(view, L"StatusAction");
                action.Content(box_value(error.empty() ? L"Open folder" : L"View build log"));
                action.Visibility(status_target.empty() ? Visibility::Collapsed : Visibility::Visible);
            });
        }).detach();
    }
};

void show_application() {
    static BundlerWindow application;
}
}  // namespace kit::ui
