// SPDX-License-Identifier: GPL-3.0-only
#include "tray_editor.hpp"
#include "window_state.hpp"
#include "../authoring.hpp"
#include "../tray_model.hpp"
#include <cmath>
#include <cwctype>
#include <functional>
#include <limits>
#include <map>
#include <set>
#include <optional>
#include <ranges>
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
    fs::path root = executable_directory().parent_path();
    fs::path data = root.parent_path() / L"data";
    WindowState window_layout{data / L"window.json"};
    const std::map<wchar_t, FluentIcon> fluent_icons = load_fluent_icons(root / L"authoring/fluent-icons.json");
    fs::path project_path = data / L"project.json";
    Json project, saved_project; // As the author sees it, and as this window last read or saved it.
    std::vector<Json> parsed_sources;
    fs::path compiler, failed_source, build_log;
    fs::path chosen_compiler; // A folder the author chose that has no compiler yet.
    std::wstring shown_compiler, compiler_message, output_error;
    std::shared_ptr<void> compiler_check, build_cancel; // The events that stop the current check and build.
    bool compiler_failed = false, compiler_missing = false;
    bool icon_missing = false, backdrop_missing = false;
    bool output_was_edited = false;
    bool name_was_edited = false;
    bool busy = false, closing = false;
    bool rendering = false;
    std::wstring progress;
    std::string page = app_page; // Or the source of a module, or the ID of a combined module.
    std::wstring build_error;
    DropDownButton project_button; // In the title bar
    TextBlock project_caption;
    ContentPresenter project_icon;
    NavigationViewItem app_item{nullptr};
    std::vector<NavigationViewItem> module_items;
    std::map<std::string, NavigationViewItem> group_items; // By ID
    std::set<std::string> lost_icons;
    std::shared_ptr<void> preview;
    std::shared_ptr<TrayEditor> tray;
    static constexpr auto icon_files = L"*.svg;*.png;*.ico";
    static constexpr auto app_page = "app", tray_page = "tray";

    BundlerWindow() {
        int argc;
        auto args = CommandLineToArgvW(GetCommandLineW(), &argc);
        if (args && argc == 2) project_path = fs::absolute(args[1]);
        else if (const auto last = window_layout.values.find("profile"); last != window_layout.values.end() && last->is_string()) {
            if (const auto file = data / wide(last->get<std::string>()); fs::is_regular_file(file)) project_path = file;
        }
        if (args) LocalFree(args);
        std::error_code read_only;
        fs::create_directories(project_path.parent_path(), read_only);
        fs::create_directories(data, read_only);
        view = Markup::XamlReader::Load(label(read_file(root / L"ui/bundler.xaml"))).as<FrameworkElement>();
        window.Title(L"Windstrap Bundler");
        MenuFlyout projects;
        projects.Opening([this](auto const& sender, auto&&) { fill_projects(sender.template as<MenuFlyout>()); });
        project_button.Flyout(projects);
        project_button.SizeChanged([this](auto&&, auto&&) { show_project_name(); });
        project_button.ActualThemeChanged([this](auto&&, auto&&) { show_project_name(); });
        project_caption.HorizontalAlignment(HorizontalAlignment::Center);
        project_caption.TextTrimming(TextTrimming::CharacterEllipsis);
        project_icon.HorizontalAlignment(HorizontalAlignment::Left);
        project_icon.VerticalAlignment(VerticalAlignment::Center);
        Grid caption;
        caption.Children().Append(project_icon);
        caption.Children().Append(project_caption);
        project_button.Content(caption);
        project_button.MinHeight(32);
        project_button.Padding({11, 0, 11, 1}); // Leaves the title bar's height to large texts.
        project_button.HorizontalAlignment(HorizontalAlignment::Center);
        project_button.HorizontalContentAlignment(HorizontalAlignment::Stretch);
        set_mica_content(window, view, project_button);
        auto handle = hwnd(window);
        const auto maximize = window_layout.flag("maximized", false);
        window_layout.restore(handle, 900, 620, 570, 430);
        SetWindowSubclass(handle, [](HWND window, UINT message, WPARAM w, LPARAM l, UINT_PTR, DWORD_PTR data) -> LRESULT {
            auto& bundler = *reinterpret_cast<BundlerWindow*>(data);
            if (message == WM_CLOSE && bundler.busy) { bundler.close_while_building(); return 0; }
            if (message == WM_GETMINMAXINFO) {
                auto result = DefSubclassProc(window, message, w, l);
                minimum_size(window, l, 570, 430);
                return result;
            }
            bundler.window_layout.on_message(window, message, w);
            if (message == WM_SETTINGCHANGE && bundler.tray) bundler.tray->follow_taskbar();
            return DefSubclassProc(window, message, w, l);
        }, 1, reinterpret_cast<DWORD_PTR>(this));
        view.Loaded([this](auto&&, auto&&) { show_icon(); });
        auto navigation = view.as<NavigationView>();
        navigation.SelectionChanged([this](auto&&, NavigationViewSelectionChangedEventArgs const& event) {
            auto item = event.SelectedItem().try_as<NavigationViewItem>();
            if (rendering || !item) return;
            page = text(unbox_value<hstring>(item.Tag()));
            render_page();
        });
        navigation.ItemInvoked([this](auto&&, NavigationViewItemInvokedEventArgs const& event) {
            if (event.InvokedItemContainer() && !event.InvokedItemContainer().Tag()) add_mods();
        });
        auto place_page = [this](NavigationView const& nav) {
            // The narrow navigation overlay needs its own row above the page title.
            const bool overlay = nav.IsPaneVisible() && nav.DisplayMode() == NavigationViewDisplayMode::Minimal;
            named<Grid>(view, L"PageHost").Margin({18, overlay ? 52.0 : 12.0, 16, 11});
        };
        navigation.DisplayModeChanged([place_page](auto const& nav, auto&&) { place_page(nav); });
        navigation.RegisterPropertyChangedCallback(NavigationView::IsPaneVisibleProperty(), [place_page](auto const& sender, auto&&) {
            place_page(sender.template as<NavigationView>());
        });
        auto app_name = named<TextBox>(view, L"AppName");
        auto output = named<TextBox>(view, L"Output");
        named<ToggleSwitch>(view, L"Administrator").Toggled([this](auto const& sender, auto&&) {
            set_option("administrator", sender.template as<ToggleSwitch>().IsOn());
        });
        named<ToggleSwitch>(view, L"Arm64").Toggled([this](auto const& sender, auto&&) {
            set_option("arm64", sender.template as<ToggleSwitch>().IsOn());
        });
        named<ToggleSwitch>(view, L"ExportWindhawk").Toggled([this](auto const& sender, auto&&) {
            set_option("exportWindhawk", sender.template as<ToggleSwitch>().IsOn());
        });
        app_name.TextChanged([this](auto const& sender, auto&&) {
            auto name = text(sender.template as<TextBox>().Text());
            if (project.value("name", "") == name) return;
            name_was_edited = true;
            project["name"] = std::move(name);
            show_project_name();
            if (!output_was_edited) set_default_output();
            save_project();
            refresh_footer();
        });
        app_name.LostFocus([this](auto&&, auto&&) {
            if (project.value("name", "").empty() && !default_name().empty()) {
                use_default_name();
                save_project();
            }
            refresh_footer();
        });
        output.TextChanged([this](auto const& sender, auto&&) {
            auto control = sender.template as<TextBox>();
            if (control.Text() == output_path().wstring()) return; // The project's own path, which can be relative.
            auto destination = saved_path(fs::path(std::wstring(control.Text())), project_path.parent_path());
            if (project.value("output", "") == destination) return;
            project["output"] = std::move(destination);
            output_was_edited = true;
            save_project();
            // Look at the folder once its path is complete.
            check_output(control.FocusState() == FocusState::Unfocused);
            refresh_footer();
        });
        output.LostFocus([this](auto&&, auto&&) { check_output(); refresh_footer(); });
        named<Button>(view, L"ResetOutput").Click([this](auto&&, auto&&) {
            output_was_edited = false;
            set_default_output();
            save_project();
            refresh_footer();
        });
        named<Button>(view, L"ChooseIcon").Click([this](auto&&, auto&&) -> fire_and_forget {
            fs::path path;
            try {
                auto paths = pick(hwnd(window), false, false, icon_files);
                if (paths.empty()) co_return;
                path = paths.front();
            } catch (const hresult_error& error) { notice(error.message()); co_return; }
            const auto owner = project_path;
            bool readable = true;
            try { co_await load_module_icon(path); } catch (const hresult_error&) { readable = false; }
            if (!readable) notice(L"Could not open " + path.filename().wstring() + L".");
            else if (!busy && owner == project_path) {
                project["icon"] = saved_path(path, project_path.parent_path());
                show_icon();
                save_project();
                refresh_footer();
            }
        });
        named<Button>(view, L"ResetIcon").Click([this](auto&&, auto&&) {
            project.erase("icon");
            show_icon();
            save_project();
            refresh_footer();
        });
        auto set_backdrop = [this](const std::string& backdrop) {
            if (backdrop.empty()) project.erase("backdrop");
            else project["backdrop"] = backdrop;
            show_backdrop_choice();
            save_project();
            refresh_footer();
        };
        named<MenuFlyoutItem>(view, L"BackdropNone").Click([set_backdrop](auto&&, auto&&) { set_backdrop(""); });
        named<MenuFlyoutItem>(view, L"BackdropWallpaper").Click([set_backdrop](auto&&, auto&&) { set_backdrop("wallpaper"); });
        named<MenuFlyoutItem>(view, L"BackdropImage").Click([this, set_backdrop](auto&&, auto&&) -> fire_and_forget {
            fs::path path;
            try {
                auto paths = pick(hwnd(window), false, false, L"*.jpg;*.jpeg;*.png");
                if (paths.empty()) co_return;
                path = paths.front();
            } catch (const hresult_error& error) { notice(error.message()); co_return; }
            const auto owner = project_path;
            bool readable = true;
            try { co_await load_picture({path}); } catch (const hresult_error&) { readable = false; }
            if (!readable) notice(L"Could not open " + path.filename().wstring() + L".");
            else if (!busy && owner == project_path) set_backdrop(saved_path(path, project_path.parent_path()));
        });
        named<Button>(view, L"Browse").Click([this, output](auto&&, auto&&) {
            try {
                auto paths = pick(hwnd(window), true, false);
                if (paths.empty()) return;
                // The app takes up a whole folder, so give it its own inside one that is already in use.
                auto trial = project;
                trial["output"] = utf8(paths.front().wstring());
                if (!output_problem(trial, project_path.parent_path()).empty()) paths.front() /= folder_name();
                output.Text(paths.front().wstring());
            } catch (const hresult_error& error) { notice(error.message()); }
        });
        named<Button>(view, L"AddMods").Click([this](auto&&, auto&&) { add_mods(); });
        auto target = view;
        target.DragOver([this](auto&&, DragEventArgs const& event) {
            if (tray && tray->drag_outside(event)) return;
            if (!busy && event.DataView().Contains(Windows::ApplicationModel::DataTransfer::StandardDataFormats::StorageItems())) {
                event.AcceptedOperation(Windows::ApplicationModel::DataTransfer::DataPackageOperation::Copy);
                event.DragUIOverride().Caption(L"Add mods to Windstrap");
            }
        });
        target.Drop([this](auto&&, DragEventArgs event) -> fire_and_forget {
            if (tray && tray->drop_outside()) co_return;
            if (busy || !event.DataView().Contains(Windows::ApplicationModel::DataTransfer::StandardDataFormats::StorageItems())) co_return;
            auto deferral = event.GetDeferral();
            try {
                auto items = co_await event.DataView().GetStorageItemsAsync();
                std::vector<fs::path> paths;
                for (auto item : items) paths.emplace_back(item.Path().c_str());
                reload_changed(); // Files can be dropped on a window that isn't active.
                add_sources(paths);
            } catch (const hresult_error& error) { notice(error.message()); }
            deferral.Complete();
        });
        named<InfoBar>(view, L"Notice").Closed([](InfoBar const& bar, auto&&) { if (!bar.IsOpen()) bar.Visibility(Visibility::Collapsed); });
        named<Button>(view, L"Build").Click([this](auto&&, auto&&) { build(); });
        named<Button>(view, L"Cancel").Click([this](auto&&, auto&&) { cancel_build(); });
        named<Button>(view, L"SelectCompiler").Click([this](auto&&, auto&&) {
            try {
                auto paths = pick(hwnd(window), true, false);
                if (!paths.empty()) choose_compiler(compiler_in(paths.front()));
            } catch (const hresult_error& error) { notice(error.message()); }
        });
        named<Button>(view, L"ResetCompiler").Click([this](auto&&, auto&&) { reset_compiler(); });
        auto compiler_path = named<TextBox>(view, L"CompilerPath");
        compiler_path.TextChanged([this](auto&&, auto&&) { show_compiler_feedback(); refresh_footer(); });
        compiler_path.KeyDown([this, compiler_path](auto&&, Input::KeyRoutedEventArgs const& event) {
            if (event.Key() != Windows::System::VirtualKey::Enter || compiler_check) return;
            event.Handled(true);
            auto path = std::wstring(compiler_path.Text());
            auto first = path.find_first_not_of(L" \t\"");
            if (first == path.npos) return reset_compiler();
            path = path.substr(first, path.find_last_not_of(L" \t\"") - first + 1);
            try { choose_compiler(compiler_in(fs::absolute(project_path.parent_path() / path).lexically_normal())); }
            catch (const std::exception& error) { notice(wide(error.what())); }
        });
        window.Activated([this](auto&&, WindowActivatedEventArgs const& event) {
            if (event.WindowActivationState() != WindowActivationState::Deactivated) recheck_files();
        });
        open_or_explain(project_path);
        if (!fs::is_directory(data, read_only)) notice(L"Windstrap can't save changes in its folder. Move it to another one.");
        window.Activate();
        if (maximize) ShowWindow(handle, SW_MAXIMIZE);
    }

    static Json new_project() {
        return {{"version", 1}, {"appId", new_app_id()}, {"name", ""}, {"administrator", false}, {"modules", Json::array()}};
    }
    // Open a project. If it can't be read, say so and keep the current one, or start a new one.
    void open_or_explain(fs::path path) {
        const auto current = project_path;
        try { return open_project(path); }
        catch (const std::exception& error) {
            const auto reason = dynamic_cast<const Json::exception*>(&error) ? std::wstring(L"The file is damaged.") : wide(error.what());
            for (const auto& next : {current, data / wide("project-" + new_app_id() + ".json")}) {
                if (next != path) try { open_project(next); break; } catch (const std::exception&) {}
            }
            notice(L"Could not open " + path.filename().wstring() + L". " + reason, InfoBarSeverity::Error, L"Show in folder", [this, path] {
                ShellExecuteW(hwnd(window), nullptr, L"explorer.exe", (L"/select,\"" + path.wstring() + L"\"").c_str(), nullptr, SW_SHOWNORMAL);
            });
        }
    }
    void open_project(const fs::path& path) {
        auto loaded = load_json(path, new_project());
        for (const auto& module : loaded.at("modules")) module.at("source").get_ref<const std::string&>();
        auto stored = loaded;
        if (loaded.contains("tray")) migrate_tray(loaded["tray"]);
        try { recover_output(loaded, path.parent_path()); } catch (const std::exception&) {} // Bundling reports what is wrong.
        clear_notice();
        project = std::move(loaded);
        saved_project = std::move(stored);
        project_path = path;
        parsed_sources.assign(project.at("modules").size(), Json::object());
        for (size_t index = 0; index < parsed_sources.size(); ++index) read_source(index);
        drop_unknown_references();
        chosen_compiler.clear();
        output_was_edited = project.value("customOutput", project.contains("output"));
        name_was_edited = project.value("customName", !project.value("name", "").empty());
        named<TextBox>(view, L"AppName").Text(label(project.value("name", "")));
        if (!output_was_edited) set_default_output();
        else named<TextBox>(view, L"Output").Text(output_path().wstring());
        named<ToggleSwitch>(view, L"Administrator").IsOn(project.value("administrator", false));
        named<ToggleSwitch>(view, L"Arm64").IsOn(project.value("arm64", false));
        named<ToggleSwitch>(view, L"ExportWindhawk").IsOn(project.value("exportWindhawk", false));
        check_output();
        if (in_data_folder()) {
            window_layout.values["profile"] = utf8(project_path.filename().wstring());
            window_layout.save();
        }
        failed_source.clear();
        page = app_page;
        show_icon();
        show_backdrop_choice();
        render();
        find_compiler();
    }
    void set_option(const char* key, bool on) {
        if (project.value(key, false) == on) return;
        project[key] = on;
        save_project();
        refresh_footer();
    }
    void add_mods() {
        if (busy) return;
        try {
            if (const auto paths = pick(hwnd(window), false, true, L"*.wh.cpp"); !paths.empty()) add_sources(paths);
        }
        catch (const hresult_error& error) { notice(error.message()); }
    }

    // Another window or a text editor can change the project too. Every change made here is already saved.
    void reload_changed() {
        if (busy) return;
        try { if (load_json(project_path, saved_project) == saved_project) return; }
        catch (const Json::exception&) {} // Opening it says that it is damaged, and nothing overwrites it.
        catch (const std::exception&) { return; } // Another program has the file open. Look again next time.
        const auto shown = page;
        open_or_explain(project_path);
        page = shown;
        render();
    }

    // Files can be fixed, moved, or installed in other programs while the window is open.
    void recheck_files() {
        if (busy) return;
        reload_changed();
        bool changed = false;
        for (size_t index = 0; index < parsed_sources.size(); ++index) {
            if (file_time(source_path(index)) == parsed_sources[index].value("time", 0LL)) continue;
            if (build_failed(index)) failed_source.clear();
            read_source(index);
            changed = true;
        }
        if (picture_missing(project, "icon") != icon_missing) show_icon();
        if (picture_missing(project, "backdrop") != backdrop_missing) show_backdrop_choice();
        check_output();
        if (compiler_missing) try {
            if (const auto chosen = compiler_in(chosen_compiler); compiler_problem(chosen).empty()) choose_compiler(chosen);
            else if (const auto found = compiler_for_project(project, project_path.parent_path(), data); compiler_problem(found).empty()) check_compiler(found);
        } catch (const std::exception&) {}
        if (changed || missing_icons() != lost_icons) render();
        else refresh_footer();
    }

    // The title bar lists the projects in the data folder, named after the app they build.
    bool in_data_folder() const { return project_path.parent_path().lexically_normal() == data.lexically_normal(); }
    static hstring project_name(const Json& project) {
        auto name = project.value("name", "");
        return name.empty() ? hstring(L"Untitled") : label(name);
    }
    void show_project_name() {
        const auto name = project_name(project);
        const bool narrow = project_button.Width() < 240, has_icon = !project.value("icon", "").empty() && !icon_missing;
        project_caption.Inlines().Clear();
        Documents::Run title;
        if (!narrow) {
            title.Text(L"Project\u2002");
            title.Foreground(Application::Current().Resources().Lookup(box_value(L"TextFillColorSecondaryBrush")).as<Media::Brush>());
            project_caption.Inlines().Append(title);
        }
        Documents::Run value;
        value.Text(name);
        project_caption.Inlines().Append(value);
        // The icon is at the edge of the button and the name in the middle, or beside each other when there is less room.
        project_button.Content().as<Grid>().HorizontalAlignment(narrow ? HorizontalAlignment::Center : HorizontalAlignment::Stretch);
        project_caption.Margin({has_icon ? 24.0 : 0.0, 0, has_icon && !narrow ? 24.0 : 0.0, 0});
        set_accessible_name(project_button, L"Project: " + name);
        ToolTipService::SetToolTip(project_button, box_value(name));
    }
    void fill_projects(MenuFlyout const& menu) {
        menu.Items().Clear();
        struct Item { std::wstring name; fs::path path, icon; };
        std::vector<Item> items;
        auto add = [&](const Json& found, const fs::path& path) {
            const auto icon = found.value("icon", "");
            items.push_back({std::wstring(project_name(found)), path, icon.empty() ? fs::path() : (path.parent_path() / wide(icon)).lexically_normal()});
        };
        if (!in_data_folder()) add(project, project_path);
        std::error_code ignored;
        for (const auto& file : fs::directory_iterator(data, ignored)) {
            const auto name = file.path().filename().wstring();
            if (!name.starts_with(L"project") || file.path().extension() != L".json") continue;
            try { add(load_json(file.path()), file.path()); }
            catch (const std::exception&) { items.push_back({name + L" (damaged)", file.path()}); }
        }
        std::ranges::sort(items, [](const auto& left, const auto& right) { return _wcsicmp(left.name.c_str(), right.name.c_str()) < 0; });
        for (const auto& [name, path, icon] : items) {
            RadioMenuFlyoutItem item;
            item.Text(name);
            item.GroupName(L"Projects");
            if (!icon.empty()) show_image(item, icon);
            item.IsChecked(path.lexically_normal() == project_path.lexically_normal());
            item.Click([this, path](auto&&, auto&&) { switch_project(path); });
            menu.Items().Append(item);
        }
        menu.Items().Append(MenuFlyoutSeparator());
        add_command(menu, "\uE710", L"New project", [this] { create_project(new_project()); });
        add_command(menu, "\uE8C8", L"Duplicate", [this] {
            auto copy = project;
            copy["appId"] = new_app_id();
            copy["name"] = text(project_name(project)) + " copy";
            copy["customName"] = true;
            // Two apps can't share a folder.
            copy["customOutput"] = false;
            copy.erase("output");
            // The project can come from another folder, which its paths start from.
            auto move_path = [&](Json& entry, const char* key) {
                const auto path = entry.value(key, "");
                if (!path.empty() && path != "wallpaper") entry[key] = saved_path((project_path.parent_path() / wide(path)).lexically_normal(), data);
            };
            for (auto key : {"icon", "backdrop", "compiler", "sdk"}) move_path(copy, key);
            for (auto& module : copy["modules"]) for (auto key : {"source", "icon"}) move_path(module, key);
            if (copy.contains("groups")) for (auto& group : copy["groups"]) move_path(group, "icon");
            create_project(copy);
        });
        if (in_data_folder()) add_command(menu, "\uE74D", L"Delete…", [this] { delete_project(); });
    }
    void switch_project(const fs::path& path) {
        if (!busy && path != project_path) open_or_explain(path);
    }
    void create_project(const Json& contents) {
        const auto path = data / wide("project-" + contents.at("appId").get<std::string>() + ".json");
        try { save_json(path, contents); }
        catch (const std::exception& error) { return notice(L"Could not save the project. " + wide(error.what())); }
        switch_project(path);
    }
    fire_and_forget delete_project() {
        const auto path = project_path;
        if (!co_await confirm(view.XamlRoot(), L"Delete " + project_name(project) + L"?", L"Apps you already bundled aren't deleted.", L"Delete", L"Cancel")
            || busy || path != project_path) co_return;
        std::error_code error;
        fs::remove(path, error); // A new project has no file until something changes.
        if (error) { notice(L"Could not delete the project."); co_return; }
        auto next = data / L"project.json";
        for (const auto& file : fs::directory_iterator(data, error)) {
            if (file.path().filename().wstring().starts_with(L"project") && file.path().extension() == L".json") next = file.path();
        }
        open_or_explain(next); // Starts over if this was the only project.
    }

    std::wstring folder_name() const {
        auto name = wide(project.value("name", ""));
        for (auto& character : name) if (std::wstring_view(L"\\/:*?\"<>|").find(character) != std::wstring_view::npos) character = L'_';
        return name;
    }
    fs::path output_path() const {
        const auto output = project.value("output", "");
        return output.empty() ? fs::path() : fs::absolute(project_path.parent_path() / wide(output)).lexically_normal();
    }
    void set_default_output() {
        const auto name = folder_name();
        fs::path destination;
        if (!name.empty()) {
            PWSTR folder = nullptr;
            auto result = SHGetKnownFolderPath(FOLDERID_Documents, 0, nullptr, &folder);
            const std::unique_ptr<wchar_t, decltype(&CoTaskMemFree)> documents(folder, CoTaskMemFree);
            if (SUCCEEDED(result)) destination = fs::path(documents.get()) / L"Windstrap Bundles" / name;
        }
        project["output"] = saved_path(destination, project_path.parent_path());
        named<TextBox>(view, L"Output").Text(destination.wstring());
        check_output();
    }
    void check_output(bool complete = true) {
        output_error = complete && !project.value("output", "").empty() ? wide(output_problem(project, project_path.parent_path())) : L"";
        auto feedback = named<TextBlock>(view, L"OutputFeedback");
        feedback.Text(output_error);
        feedback.Visibility(output_error.empty() ? Visibility::Collapsed : Visibility::Visible);
    }

    // The app is named after its first mod until the author names it.
    std::string default_name() const {
        return parsed_sources.empty() ? "" : parsed_sources.front().value("metadata", Json::object()).value("name", "");
    }
    void use_default_name() {
        name_was_edited = false;
        project["name"] = default_name();
        named<TextBox>(view, L"AppName").Text(label(default_name()));
        show_project_name();
        if (!output_was_edited) set_default_output();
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
            saved_project = project;
        } catch (const std::exception& error) { notice(L"Could not save your changes. " + wide(error.what())); }
    }

    static long long file_time(const fs::path& path) {
        std::error_code error;
        const auto time = fs::last_write_time(path, error);
        return error ? 0 : static_cast<long long>(time.time_since_epoch().count());
    }
    Json get_source(const fs::path& path) const {
        const auto time = file_time(path);
        try {
            const auto source = read_file(path);
            auto parsed = parse_source(root / L"authoring", source);
            auto traits = source_traits(source, parsed.at("metadata"));
            parsed["traits"] = {{"targets", traits.targets}, {"trayMenu", traits.tray_menu}, {"menuItems", traits.menu_items}};
            parsed["time"] = time;
            return parsed;
        } catch (const std::exception& error) {
            return {{"error", error.what()}, {"time", time}};
        }
    }
    static std::string parsed_id(const Json& parsed) { return parsed.value("metadata", Json::object()).value("id", ""); }

    // The project remembers mod IDs, so combined modules and the tray menu survive a source that can't be read.
    void read_source(size_t index) {
        parsed_sources[index] = get_source(source_path(index));
        const auto id = parsed_id(parsed_sources[index]);
        if (id.empty()) return;
        auto& module = project["modules"][index];
        if (const auto known = module.value("id", ""); !known.empty() && known != id) rename_id(known, id);
        module["id"] = id;
    }
    void rename_id(const std::string& from, const std::string& to) {
        if (project.contains("groups")) for (auto& group : project["groups"]) for (auto& member : group.at("modules")) if (member == from) member = to;
        if (!project.contains("tray")) return;
        auto& tray = project["tray"];
        for (auto list : tray_menus(tray)) for (auto& item : *list) if (item.value("module", "") == from) item["module"] = to;
        if (tray.contains("menus") && tray["menus"].contains(from)) {
            tray["menus"][to] = Json(tray["menus"][from]);
            tray["menus"].erase(from);
        }
    }
    // Forget mods that are no longer in the project. Projects from before IDs were saved can still name them.
    void drop_unknown_references() {
        std::set<std::string> known;
        for (size_t index = 0; index < parsed_sources.size(); ++index) known.insert(module_id(index));
        if (known.contains("")) return;
        std::set<std::string> dissolved;
        if (project.contains("groups")) for (auto& group : project["groups"]) {
            Json members = Json::array();
            for (const auto& member : group.at("modules")) if (known.contains(member.get<std::string>())) members.push_back(member);
            if (members.size() < 2) dissolved.insert(group.at("id").get<std::string>());
            else known.insert(group.at("id").get<std::string>());
            group["modules"] = std::move(members);
        }
        for (const auto& id : dissolved) dissolve(id);
        if (!project.contains("tray")) return;
        std::set<std::string> unknown;
        if (project["tray"].contains("menus")) for (const auto& [id, items] : project["tray"]["menus"].items()) unknown.insert(id);
        for (auto list : tray_menus(project["tray"])) for (const auto& item : *list) unknown.insert(item.value("module", ""));
        for (const auto& id : unknown) if (!known.contains(id)) forget_tray_target(id);
    }

    void add_sources(const std::vector<fs::path>& paths) {
        if (busy) return;
        std::vector<std::wstring> invalid, repeated;
        const auto base = project_path.parent_path();
        const auto before = parsed_sources.size();
        for (const auto& path : paths) {
            auto source = saved_path(path, base);
            if (!source.ends_with(".wh.cpp")) { invalid.push_back(path.filename().wstring()); continue; }
            auto& modules = project.at("modules");
            const auto resolved = (base / path).lexically_normal();
            const auto existing = std::ranges::find_if(modules, [&](auto const& mod) {
                return _wcsicmp((base / wide(mod.at("source").template get<std::string>())).lexically_normal().c_str(), resolved.c_str()) == 0;
            });
            if (existing != modules.end()) { repeated.push_back(wide(module_name(existing - modules.begin()))); continue; }
            if (const auto id = parsed_id(get_source(resolved)); !id.empty()) {
                size_t same = 0;
                while (same < parsed_sources.size() && module_id(same) != id) ++same;
                if (same < parsed_sources.size()) {
                    if (source_missing(same)) use_source(same, resolved); // The file only moved.
                    else repeated.push_back(wide(module_name(same)));
                    continue;
                }
            }
            modules.push_back({{"source", source}});
            parsed_sources.emplace_back();
            read_source(parsed_sources.size() - 1);
        }
        if (!name_was_edited && parsed_sources.size() == 1 && !default_name().empty()) use_default_name();
        if (parsed_sources.size() > before) page = project["modules"].back().at("source").get<std::string>();
        render();
        focus_on({});
        save_project();
        if (!invalid.empty()) notice(invalid.front() + L" isn't a .wh.cpp file.");
        else if (!repeated.empty()) notice(repeated.front() + L" is already in this app.", InfoBarSeverity::Informational);
    }

    fs::path source_path(size_t index) const {
        return (project_path.parent_path() / wide(project.at("modules")[index].at("source").get<std::string>())).lexically_normal();
    }
    bool source_missing(size_t index) const {
        std::error_code ignored;
        return !fs::exists(source_path(index), ignored);
    }
    void use_source(size_t index, const fs::path& path) {
        project["modules"][index]["source"] = saved_path(path, project_path.parent_path());
        read_source(index);
    }
    // Point a module to its moved source file, and other missing ones to the same mods beside it.
    fire_and_forget locate(size_t index) {
        if (busy) co_return;
        // The project can be reloaded whenever the window becomes active again.
        auto gone = [this, index, owner = project_path, source = source_path(index)] {
            return busy || owner != project_path || index >= parsed_sources.size() || source_path(index) != source;
        };
        fs::path path;
        try {
            const auto paths = pick(hwnd(window), false, false, L"*.wh.cpp");
            if (paths.empty() || gone()) co_return;
            path = paths.front();
        } catch (const hresult_error& error) { notice(error.message()); co_return; }
        const auto parsed = get_source(path);
        const auto id = parsed_id(parsed), known = module_id(index);
        for (size_t other = 0; other < parsed_sources.size(); ++other) {
            if (other == index || ((id.empty() || module_id(other) != id) && _wcsicmp(source_path(other).c_str(), path.c_str()))) continue;
            notice(L"That file is already used by " + wide(module_name(other)) + L".");
            co_return;
        }
        if (!id.empty() && !known.empty() && id != known) {
            const auto name = wide(parsed.at("metadata").value("name", id));
            if (!co_await confirm(view.XamlRoot(), L"Use a different mod?", hstring(path.filename().wstring() + L" is " + name + L", not " + wide(module_name(index)) + L"."),
                L"Use it", L"Cancel") || gone()) co_return;
            if (!parsed.at("traits").value("trayMenu", false) && project.contains("tray")) forget_tray_menu(known);
        }
        use_source(index, path);
        page = project["modules"][index].at("source").get<std::string>();
        std::wstring also;
        for (size_t other = 0; other < parsed_sources.size(); ++other) {
            const auto beside = path.parent_path() / source_path(other).filename();
            if (!source_missing(other)) continue;
            const auto found = parsed_id(get_source(beside)), wanted = module_id(other);
            if (found.empty() || (!wanted.empty() && found != wanted)) continue;
            use_source(other, beside);
            also += (also.empty() ? L"" : L", ") + wide(module_name(other));
        }
        save_project();
        render();
        if (!also.empty()) notice(L"Also found: " + also, InfoBarSeverity::Informational);
    }

    // Results and errors stay here until they are closed. The line below always says what bundling needs.
    void notice(std::wstring_view message, InfoBarSeverity severity = InfoBarSeverity::Error, std::wstring_view action = {}, std::function<void()> handler = {}) {
        auto bar = named<InfoBar>(view, L"Notice");
        bar.Severity(severity);
        bar.Message(message.substr(0, message.find_first_of(L"\r\n")));
        ToolTipService::SetToolTip(bar, message.find_first_of(L"\r\n") == message.npos ? nullptr : box_value(hstring(message)));
        bar.ActionButton(handler ? button(action, handler) : Button{nullptr});
        bar.Visibility(Visibility::Visible);
        bar.IsOpen(true);
    }
    void clear_notice() {
        auto bar = named<InfoBar>(view, L"Notice");
        bar.IsOpen(false);
        bar.Visibility(Visibility::Collapsed);
    }

    // What the App page still needs before the app can be bundled.
    std::wstring blocker() {
        const auto name = project.value("name", "");
        if (name.empty()) return L"Enter an app name";
        if (!valid_app_name(name)) return L"Enter a valid app name";
        if (icon_missing) return L"The app icon is missing";
        if (backdrop_missing && blocks().size() > 1) return L"The Home page background is missing";
        if (project.value("output", "").empty()) return L"Choose an output folder";
        if (!output_error.empty()) return L"Choose another output folder";
        if (compiler_check) return L"Checking compiler…";
        if (compiler.empty() || named<TextBox>(view, L"CompilerPath").Text() != shown_compiler) return L"Choose a compiler";
        return {};
    }
    // Why a module can't be bundled. Its own page explains this too.
    std::wstring module_problem(size_t index) const {
        const auto name = wide(module_name(index));
        if (parsed_sources[index].contains("error")) return L"The source file of " + name + (source_missing(index) ? L" is missing" : L" can't be read");
        return picture_missing(project.at("modules")[index], "icon") ? L"The icon of " + name + L" is missing" : L"";
    }
    static std::wstring group_problem(const Json& group) { return L"The icon of " + wide(group_name(group)) + L" is missing"; }
    std::wstring module_blocker() const {
        for (size_t index = 0; index < parsed_sources.size(); ++index) if (auto problem = module_problem(index); !problem.empty()) return problem;
        for (const auto& group : project.value("groups", Json::array())) if (picture_missing(group, "icon")) return group_problem(group);
        return {};
    }
    // The modules and combined modules whose icon is gone.
    std::set<std::string> missing_icons() const {
        std::set<std::string> found;
        for (const auto& module : project.at("modules")) if (picture_missing(module, "icon")) found.insert(module.at("source").get<std::string>());
        for (const auto& group : project.value("groups", Json::array())) if (picture_missing(group, "icon")) found.insert(group.at("id").get<std::string>());
        return found;
    }
    // Mark a page that needs attention, and say why when the pointer is on it.
    static void set_badge(NavigationViewItem const& item, PCWSTR style, const std::wstring& reason) {
        if (!item) return;
        InfoBadge badge{nullptr};
        if (style) {
            badge = InfoBadge();
            badge.Style(Application::Current().Resources().Lookup(box_value(style)).as<Style>());
        }
        item.InfoBadge(badge);
        const std::wstring name(Automation::AutomationProperties::GetName(item));
        ToolTipService::SetToolTip(item, box_value(hstring(style ? name + L"\n" + reason : name)));
        Automation::AutomationProperties::SetHelpText(item, style ? reason : L"");
    }
    // Say what is still missing or what will be bundled, and mark the pages that need attention.
    void refresh_footer() {
        const auto count = parsed_sources.size();
        const auto blocked = count ? blocker() : L"";
        const auto missing = count && blocked.empty() ? module_blocker() : blocked;
        const auto name = project.value("name", "");
        const bool typing = named<TextBox>(view, L"AppName").FocusState() != FocusState::Unfocused; // A space can be on its way to the next word.
        named<UIElement>(view, L"NameFeedback").Visibility(!name.empty() && !valid_app_name(name) && (!typing || name.find_first_of("\\/:*?\"<>|") != name.npos)
            ? Visibility::Visible : Visibility::Collapsed);
        const auto text = busy ? progress : !missing.empty() ? missing : !count ? L"" : std::to_wstring(count) + (count == 1 ? L" module" : L" modules");
        auto control = named<TextBlock>(view, L"Status");
        control.Text(text);
        ToolTipService::SetToolTip(control, text.empty() ? nullptr : box_value(text));
        named<Button>(view, L"Build").IsEnabled(!busy && count && missing.empty());
        named<Button>(view, L"ResetOutput").IsEnabled(output_was_edited);
        set_badge(app_item, blocked.empty() || compiler_check ? nullptr : L"CriticalIconInfoBadgeStyle", blocked);
        struct Mark { std::wstring problem, warning; };
        auto show_mark = [](NavigationViewItem const& item, const Mark& mark) {
            if (!mark.problem.empty()) set_badge(item, L"CriticalIconInfoBadgeStyle", mark.problem);
            else set_badge(item, mark.warning.empty() ? nullptr : L"CautionIconInfoBadgeStyle", mark.warning);
        };
        std::wstring elevated;
        std::vector<Mark> marks(count);
        for (size_t index = 0; index < count; ++index) {
            const auto process = wide(system_process(index));
            if (!process.empty()) elevated += (elevated.empty() ? L"" : L", ") + wide(module_name(index));
            auto& mark = marks[index];
            mark.problem = module_problem(index);
            if (mark.problem.empty() && build_failed(index)) mark.problem = build_error.substr(0, build_error.find_first_of(L"\r\n"));
            if (!process.empty() && !project.value("administrator", false)) mark.warning = L"Loading into " + process + L" requires administrator privileges";
            if (index < module_items.size()) show_mark(module_items[index], mark);
        }
        for (const auto& [id, item] : group_items) if (const auto group = find_group(id)) {
            Mark mark{picture_missing(*group, "icon") ? group_problem(*group) : L"", L""};
            // While the group is collapsed, it stands for the modules in it.
            for (size_t index = 0; index < count && !item.IsExpanded(); ++index) if (group_of(index) == group) {
                if (mark.problem.empty()) mark.problem = marks[index].problem;
                if (mark.warning.empty()) mark.warning = marks[index].warning;
            }
            show_mark(item, mark);
        }
        auto note = named<TextBlock>(view, L"AdministratorNote");
        note.Text(L"Required by " + elevated);
        note.Visibility(elevated.empty() ? Visibility::Collapsed : Visibility::Visible);
    }
    // The first of a mod's targets that Windows runs under an account of its own.
    std::string system_process(size_t index) const {
        static constexpr const char* names[]{"dwm.exe", "winlogon.exe", "logonui.exe", "lsass.exe", "services.exe", "svchost.exe", "audiodg.exe", "wininit.exe"};
        for (const auto& include : parsed_sources[index].value("metadata", Json::object()).value("include", std::vector<std::string>{})) {
            const auto name = include.substr(include.find_last_of('\\') + 1);
            if (std::ranges::any_of(names, [&](auto process) { return _stricmp(name.c_str(), process) == 0; })) return name;
        }
        return {};
    }

    bool picture_missing(const Json& entry, const char* key) const {
        const auto picture = entry.value(key, "");
        std::error_code ignored;
        return !picture.empty() && picture != "wallpaper" && !fs::is_regular_file(project_path.parent_path() / wide(picture), ignored);
    }
    static Windows::Foundation::IAsyncOperation<Media::ImageSource> load_picture(std::vector<fs::path> candidates) {
        auto stream = co_await open_picture(std::move(candidates));
        Media::Imaging::BitmapImage picture;
        picture.DecodePixelHeight(96);
        co_await picture.SetSourceAsync(stream);
        co_return picture;
    }

    void show_icon() {
        auto path = fs::path(wide(project.value("icon", "")));
        icon_missing = picture_missing(project, "icon");
        named<UIElement>(view, L"IconFeedback").Visibility(icon_missing ? Visibility::Visible : Visibility::Collapsed);
        auto caption = path.empty() ? L"Default icon" : path.filename().wstring();
        auto control = named<TextBlock>(view, L"IconLabel");
        control.Text(caption);
        ToolTipService::SetToolTip(control, box_value(caption));
        named<Button>(view, L"ResetIcon").IsEnabled(!path.empty());
        show_project_name();
        project_icon.Content(nullptr);
        if (!view.IsLoaded()) return;
        auto preview = named<ContentPresenter>(view, L"AppIconPreview");
        preview.Content(nullptr);
        if (icon_missing) return;
        auto fallback = glyph(default_module_glyph);
        fallback.FontSize(20);
        preview.Content(fallback);
        // The default icon is Windstrap's own, which the title bar already has.
        [](ContentPresenter target, FontIcon fallback, ContentPresenter title, fs::path image) -> fire_and_forget {
            try {
                auto icon = co_await load_module_icon(image);
                if (target.Content() != fallback) co_return;
                target.Content(icon);
                if (title) title.Content(sidebar_icon({}, icon.Source()));
            } catch (const hresult_error&) {}
        }(preview, fallback, path.empty() ? nullptr : project_icon, path.empty() ? root / L"authoring/default.ico" : project_path.parent_path() / path);
    }

    void show_backdrop_choice() {
        const auto backdrop = project.value("backdrop", "");
        const auto path = fs::path(wide(backdrop));
        backdrop_missing = picture_missing(project, "backdrop");
        named<UIElement>(view, L"BackdropFeedback").Visibility(backdrop_missing ? Visibility::Visible : Visibility::Collapsed);
        auto control = named<TextBlock>(view, L"BackdropLabel");
        control.Text(backdrop.empty() ? L"None" : backdrop == "wallpaper" ? L"Live wallpaper" : path.filename().wstring());
        ToolTipService::SetToolTip(control, box_value(control.Text()));
        auto preview = named<Image>(view, L"BackdropPreview");
        preview.Source(nullptr);
        preview.Visibility(Visibility::Collapsed);
        if (backdrop.empty() || backdrop_missing) return;
        [](BundlerWindow& self, Image target, std::string shown, std::vector<fs::path> pictures) -> fire_and_forget {
            try {
                auto source = co_await load_picture(std::move(pictures));
                if (self.project.value("backdrop", "") != shown) co_return;
                target.Source(source);
                target.Visibility(Visibility::Visible);
            } catch (const hresult_error&) {}
        }(*this, preview, backdrop, backdrop == "wallpaper" ? desktop_wallpaper() : std::vector{project_path.parent_path() / path});
    }

    void compiler_feedback(std::wstring_view message, bool error = false) {
        compiler_message = message;
        compiler_failed = error;
        show_compiler_feedback();
    }
    void show_compiler_feedback() {
        const bool typed = named<TextBox>(view, L"CompilerPath").Text() != shown_compiler;
        const auto message = typed ? std::wstring(L"Press Enter to use this folder.") : compiler_message;
        auto control = named<TextBlock>(view, L"CompilerFeedback");
        control.Text(message.substr(0, message.find_first_of(L"\r\n")));
        ToolTipService::SetToolTip(control, box_value(hstring(message)));
        set_brushes(control, {{L"Foreground", compiler_failed && !typed ? L"SystemFillColorCriticalBrush" : L"TextFillColorSecondaryBrush"}});
        control.Visibility(message.empty() ? Visibility::Collapsed : Visibility::Visible);
    }

    // Say how a working compiler differs from the one that comes with the pinned Windhawk release.
    static std::wstring compiler_note(const fs::path& path, std::wstring_view version) {
        if (!fs::is_regular_file(path.parent_path().parent_path() / L"include/winrt/base.h")) {
            return L"This isn't Windhawk's compiler. Mods that use WinRT won't compile.";
        }
        const auto tested = wide(tested_compiler);
        if (version.find(L"clang version " + tested) != version.npos) return {};
        const auto start = version.find(L"clang version ") + 14;
        return L"Windstrap was tested with Clang " + tested + L". This is " + std::wstring(version.substr(start, version.find(L' ', start) - start)) + L".";
    }

    // A project or the environment can name the compiler. Otherwise the last choice counts, and then what is installed.
    bool compiler_from_environment() const {
        return !project.contains("compiler") && !project.contains("sdk") && GetEnvironmentVariableW(L"WINDSTRAP_COMPILER", nullptr, 0);
    }
    void find_compiler() {
        try { check_compiler(compiler_for_project(project, project_path.parent_path(), data)); }
        catch (const std::exception& error) { compiler_feedback(wide(error.what()), true); }
    }
    void choose_compiler(const fs::path& candidate) {
        chosen_compiler = candidate;
        if (compiler_problem(candidate).empty()) try {
            const bool environment = compiler_from_environment();
            project.erase("compiler");
            project.erase("sdk");
            // The environment would override the remembered compiler, so keep the choice in the project then.
            if (environment) project["compiler"] = saved_path(candidate, project_path.parent_path());
            else save_json(data / L"compiler.json", {{"compiler", saved_path(candidate, data)}});
            save_project();
        } catch (const std::exception& error) { notice(L"Could not save your changes. " + wide(error.what())); }
        check_compiler(candidate);
    }
    void reset_compiler() {
        chosen_compiler.clear();
        project.erase("compiler");
        project.erase("sdk");
        std::error_code ignored;
        fs::remove(data / L"compiler.json", ignored);
        save_project();
        find_compiler();
    }

    void check_compiler(const fs::path& candidate) {
        if (compiler_check) SetEvent(compiler_check.get()); // Only the latest check counts.
        compiler_check.reset();
        compiler.clear();
        const auto problem = wide(compiler_problem(candidate));
        compiler_missing = !problem.empty();
        named<UIElement>(view, L"GetWindhawk").Visibility(compiler_missing ? Visibility::Visible : Visibility::Collapsed);
        std::error_code ignored;
        named<Button>(view, L"ResetCompiler").IsEnabled(!chosen_compiler.empty() || project.contains("compiler") || project.contains("sdk")
            || fs::exists(data / L"compiler.json", ignored));
        shown_compiler = candidate.wstring();
        auto input = named<TextBox>(view, L"CompilerPath");
        input.Text(shown_compiler);
        input.IsReadOnly(!compiler_missing);
        compiler_feedback(problem, compiler_missing);
        if (compiler_missing) return refresh_footer();
        std::shared_ptr<void> check(CreateEventW(nullptr, TRUE, FALSE, nullptr), CloseHandleDeleter());
        compiler_check = check;
        refresh_footer();
        std::thread([this, check, candidate, dispatcher = window.DispatcherQueue()] {
            std::wstring version, error;
            try { version = wide(compiler_version(candidate, root / L"authoring", {}, check.get())); }
            catch (const std::exception& failure) { error = wide(failure.what()); }
            dispatcher.TryEnqueue([this, check, candidate, version, error] {
                if (compiler_check != check) return;
                compiler_check.reset();
                if (error.empty()) compiler = candidate;
                auto message = error.empty() ? compiler_note(candidate, version) : error;
                if (error.empty() && compiler_from_environment()) message = L"Set by WINDSTRAP_COMPILER." + (message.empty() ? L"" : L" " + message);
                compiler_feedback(message, !error.empty());
                auto input = named<TextBox>(view, L"CompilerPath");
                ToolTipService::SetToolTip(input, box_value(error.empty() ? candidate.wstring() + L"\n" + version : candidate.wstring()));
                input.IsReadOnly(false);
                refresh_footer();
            });
        }).detach();
    }

    std::string module_id(size_t index) const {
        const auto id = parsed_id(parsed_sources[index]);
        return id.empty() ? project.at("modules")[index].value("id", "") : id;
    }
    std::string module_name(size_t index) const {
        const auto& module = project.at("modules")[index];
        const auto fallback = utf8(fs::path(wide(module.at("source").get<std::string>())).stem().wstring());
        return module.value("name", parsed_sources[index].value("metadata", Json::object()).value("name", fallback));
    }
    Json* find_group(const std::string& id) {
        if (!project.contains("groups")) return nullptr;
        auto& groups = project["groups"];
        auto found = std::ranges::find_if(groups, [&](const Json& group) { return group.at("id") == id; });
        return found == groups.end() ? nullptr : &*found;
    }
    Json* group_of(size_t index) {
        const auto id = module_id(index);
        if (id.empty() || !project.contains("groups")) return nullptr;
        for (auto& group : project["groups"]) if (lists_id(group.at("modules"), id)) return &group;
        return nullptr;
    }

    // Modules in the order the app shows them, with the members of a combined module together.
    std::vector<std::vector<size_t>> blocks() {
        std::vector<std::vector<size_t>> result;
        std::map<std::string, size_t> placed;
        for (size_t index = 0; index < parsed_sources.size(); ++index) {
            if (auto group = group_of(index)) {
                auto [block, first] = placed.try_emplace(group->at("id").get<std::string>(), result.size());
                if (!first) { result[block->second].push_back(index); continue; }
            }
            result.push_back({index});
        }
        return result;
    }
    void arrange(const std::vector<std::vector<size_t>>& order) {
        Json modules = Json::array();
        std::vector<Json> sources;
        for (const auto& block : order) for (auto index : block) {
            modules.push_back(project["modules"][index]);
            sources.push_back(parsed_sources[index]);
        }
        project["modules"] = std::move(modules);
        parsed_sources = std::move(sources);
        if (project.contains("groups")) for (auto& group : project["groups"]) {
            Json members = Json::array();
            for (size_t index = 0; index < parsed_sources.size(); ++index) {
                if (auto id = module_id(index); !id.empty() && lists_id(group["modules"], id)) members.push_back(id);
            }
            // Keep the place of mods whose source can't be read right now.
            for (const auto& member : group["modules"]) if (auto id = member.get<std::string>(); !lists_id(members, id) && std::ranges::none_of(std::views::iota(size_t{}, parsed_sources.size()),
                [&](size_t index) { return module_id(index) == id; })) members.push_back(id);
            group["modules"] = std::move(members);
        }
        save_project();
        const auto used = Input::FocusManager::GetFocusedElement(view.XamlRoot()).try_as<DependencyObject>();
        render();
        focus_on(used ? Automation::AutomationProperties::GetName(used) : L"");
    }
    static Control find_control(const DependencyObject& tree, const hstring& name) {
        for (int index = 0; index < Media::VisualTreeHelper::GetChildrenCount(tree); ++index) {
            const auto child = Media::VisualTreeHelper::GetChild(tree, index);
            if (const auto control = child.try_as<Control>(); control && Automation::AutomationProperties::GetName(control) == name) return control;
            if (const auto found = find_control(child, name)) return found;
        }
        return nullptr;
    }
    // Drawing the page again takes the focus from the control that was used. Give it to the one with the same name or beside that,
    // or else to the page's item in the sidebar.
    void focus_on(const hstring& name) {
        view.DispatcherQueue().TryEnqueue(Microsoft::UI::Dispatching::DispatcherQueuePriority::Low, [this, name] {
            const auto page_host = named<Grid>(view, L"PageHost");
            const auto same = name.empty() ? Control{nullptr} : find_control(page_host, name);
            if (same && same.Focus(FocusState::Programmatic)) return;
            if (const auto item = view.as<NavigationView>().SelectedItem().try_as<Control>(); !same && item && item.Focus(FocusState::Programmatic)) return;
            const auto near_it = same ? Media::VisualTreeHelper::GetParent(same) : page_host;
            if (const auto control = Input::FocusManager::FindFirstFocusableElement(near_it).try_as<Control>()) control.Focus(FocusState::Programmatic);
        });
    }

    // Show a module as part of another module, or of a combined module.
    void combine(size_t index, size_t with) {
        auto group = group_of(with);
        if (!group) {
            project["groups"].push_back({{"id", "group:" + new_app_id()}, {"name", module_name(with) + " & " + module_name(index)},
                {"modules", Json::array({module_id(with)})}});
            group = &project["groups"].back();
        }
        group->at("modules").push_back(module_id(index));
        page = group->at("id").get<std::string>();
        arrange(blocks());
    }
    void separate(size_t index) {
        auto group = group_of(index);
        if (!group) return;
        auto& members = group->at("modules");
        members.erase(std::ranges::find_if(members, [id = module_id(index)](const Json& member) { return member == id; }));
        if (members.size() < 2) dissolve(group->at("id").get<std::string>());
    }
    void dissolve(std::string id) {
        forget_tray_target(id);
        auto& groups = project["groups"];
        groups.erase(std::ranges::find_if(groups, [&](const Json& group) { return group.at("id") == id; }));
        if (groups.empty()) project.erase("groups");
    }
    void forget_tray_target(const std::string& id) {
        if (id.empty() || !project.contains("tray")) return;
        forget_tray_menu(id);
        for (auto list : tray_menus(project["tray"])) for (auto item = list->begin(); item != list->end();) {
            if (item->value("module", "") == id) item = list->erase(item);
            else ++item;
        }
    }
    void forget_tray_menu(const std::string& id) {
        if (project["tray"].contains("menus")) project["tray"]["menus"].erase(id);
    }

    static void add_command(MenuFlyout const& menu, const char* symbol, const wchar_t* title, std::function<void()> handler, bool enabled = true) {
        MenuFlyoutItem item;
        item.Icon(glyph(symbol));
        item.Text(title);
        item.IsEnabled(enabled);
        item.Click([handler](auto&&, auto&&) { handler(); });
        menu.Items().Append(item);
    }
    void show_title(const hstring& title) {
        const auto block = named<TextBlock>(view, L"PageTitle");
        block.Text(title);
        ToolTipService::SetToolTip(block, box_value(title)); // A long one is cut off.
    }
    static void add_icon_command(StackPanel const& commands, const char* symbol, std::wstring_view title, std::function<void()> handler, bool enabled = true) {
        Button control;
        auto icon = glyph(symbol);
        icon.FontSize(15);
        control.Content(icon);
        control.Padding({8, 7, 8, 7});
        control.IsEnabled(enabled);
        control.Click([handler](auto&&, auto&&) { handler(); });
        set_accessible_name(control, title);
        ToolTipService::SetToolTip(control, box_value(hstring(title)));
        commands.Children().Append(control);
    }

    using Owner = std::function<Json*()>; // The project entry an editor changes, or null once it is gone.

    fs::path image_path(const Json& entry) const {
        const auto image = entry.value("icon", "");
        return image.empty() ? fs::path() : (project_path.parent_path() / wide(image)).lexically_normal();
    }
    bool build_failed(size_t index) const {
        const auto source = wide(project.at("modules")[index].at("source").get<std::string>());
        return !failed_source.empty() && fs::absolute(project_path.parent_path() / source).lexically_normal() == failed_source;
    }

    // The sidebar lists what the app's own sidebar will, after the pages about the app itself.
    void render() {
        rendering = true;
        auto navigation = view.as<NavigationView>();
        const bool empty = parsed_sources.empty();
        navigation.IsPaneVisible(!empty);
        navigation.IsPaneToggleButtonVisible(!empty);
        for (auto name : {L"Header", L"PageScroll"}) named<UIElement>(view, name).Visibility(empty ? Visibility::Collapsed : Visibility::Visible);
        named<UIElement>(view, L"EmptyState").Visibility(empty ? Visibility::Visible : Visibility::Collapsed);
        navigation.MenuItems().Clear();
        module_items.assign(parsed_sources.size(), nullptr);
        group_items.clear();
        lost_icons = missing_icons();
        NavigationViewItem selected{nullptr};
        auto add_item = [&](auto const& items, const std::string& key, const hstring& name, const std::string& symbol, const fs::path& image = {}) {
            NavigationViewItem item;
            item.Content(sidebar_caption(name));
            item.Icon(sidebar_icon(symbol));
            if (!image.empty()) show_image(item, image);
            if (!key.empty()) item.Tag(box_value(label(key)));
            set_accessible_name(item, name);
            ToolTipService::SetToolTip(item, box_value(name));
            items.Append(item);
            if (key == page) selected = item;
            return item;
        };
        auto menu = navigation.MenuItems();
        app_item = add_item(menu, app_page, L"App", "\xEE\xB2\xAA");
        add_item(menu, tray_page, L"Tray icon", "\xEE\xA4\x8E");
        menu.Append(NavigationViewItemSeparator());
        auto add_module = [&](auto const& items, size_t index) {
            const auto& module = project["modules"][index];
            module_items[index] = add_item(items, module.at("source").get<std::string>(), label(module_name(index)), module.value("glyph", default_module_glyph), image_path(module));
        };
        for (const auto& block : blocks()) {
            auto group = group_of(block.front());
            if (!group) { add_module(menu, block.front()); continue; }
            auto item = add_item(menu, group->at("id").get<std::string>(), label(group_name(*group)), group->value("glyph", default_group_glyph), image_path(*group));
            group_items.emplace(group->at("id").get<std::string>(), item);
            for (auto index : block) add_module(item.MenuItems(), index);
            item.IsExpanded(true);
            item.RegisterPropertyChangedCallback(NavigationViewItem::IsExpandedProperty(), [this](auto&&, auto&&) { refresh_footer(); });
        }
        auto add = add_item(menu, {}, L"Add mods…", "\xEE\x9C\x90");
        add.SelectsOnInvoked(false);
        add.IsEnabled(!busy);
        if (!selected) { page = app_page; selected = app_item; }
        navigation.SelectedItem(selected);
        rendering = false;
        render_page();
        named<TextBox>(view, L"AppName").PlaceholderText(label(default_name()));
        refresh_footer();
    }

    void render_page() {
        auto body = named<StackPanel>(view, L"Page");
        auto commands = named<StackPanel>(view, L"Commands");
        body.Children().Clear();
        commands.Children().Clear();
        preview.reset();
        tray.reset();
        named<Border>(view, L"SidePane").Child(nullptr);
        named<Grid>(view, L"Body").MaxWidth(page == tray_page ? 1000 : std::numeric_limits<double>::infinity());
        auto show = [&](const hstring& title, const std::wstring& detail = {}) {
            show_title(title);
            auto line = named<TextBlock>(view, L"PageDetail");
            line.Text(detail);
            line.Visibility(detail.empty() ? Visibility::Collapsed : Visibility::Visible);
        };
        // An app with a single entry has no Home page.
        named<UIElement>(view, L"BackdropCard").Visibility(blocks().size() > 1 ? Visibility::Visible : Visibility::Collapsed);
        named<UIElement>(view, L"AppPage").Visibility(page == app_page ? Visibility::Visible : Visibility::Collapsed);
        if (page == app_page) show(L"App");
        else if (page == tray_page) {
            show(L"Tray icon");
            render_tray(body);
        } else {
            const auto order = blocks();
            for (size_t block = 0; block < order.size(); ++block) {
                auto group = group_of(order[block].front());
                if (group && group->at("id") == page) {
                    show(label(group_name(*group)));
                    render_group(body, commands, order, block);
                }
                for (size_t member = 0; member < order[block].size(); ++member) {
                    const auto index = order[block][member];
                    if (project["modules"][index].at("source") != page) continue;
                    read_source(index);
                    auto detail = fs::path(wide(page)).filename().wstring();
                    std::wstring programs;
                    for (const auto& target : parsed_sources[index].value("traits", Json::object()).value("targets", std::vector<std::string>{})) {
                        programs += (programs.empty() ? L" · Target processes: " : L", ") + (target == "*" ? L"All processes" : wide(target));
                    }
                    detail += programs;
                    show(label(module_name(index)), detail);
                    render_module(body, commands, order, block, member);
                }
            }
        }
        named<ScrollViewer>(view, L"PageScroll").ChangeView(nullptr, 0.0, nullptr, true);
    }

    // The name and icon of a module or a combined module.
    void render_identity(StackPanel const& body, const std::string& default_name, const std::string& default_glyph, const Owner& owner, bool named_by_source) {
        const auto& entry = *owner();
        auto item = view.as<NavigationView>().SelectedItem().as<NavigationViewItem>();
        TextBox display_name;
        display_name.Width(280);
        set_accessible_name(display_name, L"Name");
        display_name.PlaceholderText(wide(default_name));
        display_name.Text(label(entry.value("name", "")));
        display_name.TextChanged([this, owner, item, default_name, named_by_source](auto const& sender, auto&&) {
            auto value = text(sender.template as<TextBox>().Text());
            auto entry = owner();
            if (!entry || entry->value("name", "") == value) return;
            if (value.empty() && named_by_source) entry->erase("name");
            else (*entry)["name"] = value;
            const auto shown = label(value.empty() ? default_name : value);
            item.Content().as<TextBlock>().Text(shown);
            set_accessible_name(item, shown);
            show_title(shown);
            save_project();
            refresh_footer();
        });
        body.Children().Append(setting_card(L"Name", {}, display_name));

        const auto image = image_path(entry);
        ContentPresenter icon_slot;
        icon_slot.VerticalAlignment(VerticalAlignment::Center);
        icon_slot.Content(sidebar_icon(entry.value("glyph", default_glyph)));
        if (!image.empty()) show_image(icon_slot, image);
        auto lost = secondary(L"The file was moved or deleted.");
        set_brushes(lost, {{L"Foreground", L"SystemFillColorCriticalBrush"}});
        lost.Visibility(picture_missing(entry, "icon") ? Visibility::Visible : Visibility::Collapsed);
        icon_slot.RegisterPropertyChangedCallback(ContentPresenter::ContentProperty(), [this, item, owner, default_glyph, lost](auto const& sender, auto&&) {
            auto entry = owner();
            lost.Visibility(entry && picture_missing(*entry, "icon") ? Visibility::Visible : Visibility::Collapsed);
            lost_icons = missing_icons();
            refresh_footer();
            auto picture = sender.template as<ContentPresenter>().Content().template try_as<ImageIcon>();
            if (entry) item.Icon(sidebar_icon(entry->value("glyph", default_glyph), picture ? picture.Source() : Media::ImageSource{nullptr}));
        });
        TextBlock icon_name;
        icon_name.MaxWidth(180);
        icon_name.TextTrimming(TextTrimming::CharacterEllipsis);
        icon_name.VerticalAlignment(VerticalAlignment::Center);
        Button choose;
        choose.Content(box_value(L"Choose…"));
        set_accessible_name(choose, L"Choose module icon");
        choose.Flyout(module_icon_picker(owner, icon_slot, icon_name, default_name, default_glyph));
        StackPanel icon;
        icon.Orientation(Orientation::Horizontal);
        icon.Spacing(8);
        icon.Children().Append(icon_slot);
        icon.Children().Append(icon_name);
        icon.Children().Append(choose);
        body.Children().Append(setting_card(L"Icon", {}, icon, lost));
    }

    // How the app lays out the settings of an entry.
    void render_layout(StackPanel const& body, const Owner& owner) {
        static constexpr const char* layouts[]{"", "single", "pages"};
        ComboBox choice;
        choice.MinWidth(180);
        set_accessible_name(choice, L"Settings layout");
        for (auto title : {L"Automatic", L"One page", L"Separate pages"}) choice.Items().Append(box_value(title));
        const auto layout = owner()->value("settingsLayout", "");
        for (int32_t index = 0; index < 3; ++index) if (layout == layouts[index]) choice.SelectedIndex(index);
        choice.SelectionChanged([this, owner](auto const& sender, auto&&) {
            auto entry = owner();
            const auto index = sender.template as<ComboBox>().SelectedIndex();
            if (!entry || index < 0) return;
            if (index) (*entry)["settingsLayout"] = layouts[index];
            else entry->erase("settingsLayout");
            save_project();
        });
        body.Children().Append(setting_card(L"Settings layout", L"Separate pages make many groups of settings easier to browse.", choice));
    }

    // Move an entry of the app, or a member inside its combined module.
    void add_moves(StackPanel const& commands, const std::vector<std::vector<size_t>>& order, size_t block, std::optional<size_t> member, std::wstring_view name = {}) {
        const size_t position = member.value_or(block), count = member ? order[block].size() : order.size();
        for (int direction : {-1, 1}) {
            const auto title = (direction < 0 ? L"Move up" : L"Move down") + (name.empty() ? L"" : L" " + std::wstring(name));
            add_icon_command(commands, direction < 0 ? "\xEE\x9D\x8A" : "\xEE\x9D\x8B", title, [this, order, block, member, position, direction] {
                if (busy) return;
                auto changed = order;
                if (member) std::swap(changed[block][position], changed[block][position + direction]);
                else std::swap(changed[position], changed[position + direction]);
                arrange(changed);
            }, direction < 0 ? position > 0 : position + 1 < count);
        }
    }

    void render_group(StackPanel const& body, StackPanel const& commands, const std::vector<std::vector<size_t>>& order, size_t block) {
        const auto id = page;
        Owner owner = [this, id] { return find_group(id); };
        add_moves(commands, order, block, std::nullopt);
        commands.Children().Append(button(L"Separate", [this, id] {
            if (busy) return;
            dissolve(id);
            arrange(blocks());
        }));
        render_identity(body, group_name(Json::object()), default_group_glyph, owner, false);
        TextBox description;
        set_accessible_name(description, L"Description");
        description.TextWrapping(TextWrapping::Wrap);
        description.Text(label(owner()->value("description", "")));
        description.TextChanged([this, owner](auto const& sender, auto&&) {
            auto group = owner();
            const auto value = text(sender.template as<TextBox>().Text());
            if (!group || group->value("description", "") == value) return;
            (*group)["description"] = value;
            save_project();
        });
        body.Children().Append(setting_card(L"Description", {}, nullptr, description));
        render_layout(body, owner);
        auto title = heading(L"Modules", 18);
        title.Margin({1, 10, 0, 0});
        body.Children().Append(title);
        for (size_t member = 0; member < order[block].size(); ++member) {
            const auto index = order[block][member];
            StackPanel actions;
            actions.Orientation(Orientation::Horizontal);
            actions.Spacing(6);
            add_moves(actions, order, block, member, wide(module_name(index)));
            auto separate_one = button(L"Separate", [this, index] {
                if (busy) return;
                separate(index);
                arrange(blocks());
            });
            set_accessible_name(separate_one, L"Separate " + wide(module_name(index)));
            actions.Children().Append(separate_one);
            body.Children().Append(setting_card(wide(module_name(index)), {}, actions));
        }
    }

    void render_module(StackPanel const& body, StackPanel const& commands, const std::vector<std::vector<size_t>>& order, size_t block, size_t member) {
        const size_t index = order[block][member];
        const auto& parsed = parsed_sources[index];
        const auto metadata = parsed.value("metadata", Json::object());
        const auto source = fs::path(wide(page));
        ToolTipService::SetToolTip(named<TextBlock>(view, L"PageDetail"), box_value((project_path.parent_path() / source).lexically_normal().wstring()));
        if (group_of(index)) {
            add_moves(commands, order, block, member);
            commands.Children().Append(button(L"Separate", [this, index] {
                if (busy) return;
                separate(index);
                arrange(blocks());
            }));
        } else {
            add_moves(commands, order, block, std::nullopt);
            MenuFlyout others;
            for (size_t other = 0; other < order.size(); ++other) {
                const auto target = order[other].front();
                if (other == block || module_id(target).empty()) continue;
                auto group = group_of(target);
                MenuFlyoutItem item;
                item.Text(label(group ? group_name(*group) : module_name(target)));
                item.Click([this, index, target](auto&&, auto&&) { if (!busy) combine(index, target); });
                others.Items().Append(item);
            }
            DropDownButton combine_with;
            combine_with.Content(box_value(L"Combine with"));
            combine_with.IsEnabled(others.Items().Size() > 0 && !module_id(index).empty());
            combine_with.Flyout(others);
            commands.Children().Append(combine_with);
        }
        add_icon_command(commands, "\xEE\x9D\x8D", L"Remove", [this, index] {
            if (busy) return;
            const bool follows_first = !name_was_edited && project.value("name", "") == default_name();
            forget_tray_target(module_id(index));
            separate(index);
            project["modules"].erase(project["modules"].begin() + index);
            parsed_sources.erase(parsed_sources.begin() + index);
            drop_unknown_references();
            if (follows_first && !default_name().empty()) use_default_name();
            arrange(blocks());
        });

        auto problem = [&](const std::wstring& message, Button const& action = nullptr, InfoBarSeverity severity = InfoBarSeverity::Error) {
            InfoBar bar;
            bar.ActionButton(action);
            bar.Severity(severity);
            bar.IsClosable(false);
            bar.IsOpen(true);
            bar.Message(message);
            body.Children().Append(bar);
        };
        if (source_missing(index)) problem(L"The mod's source file was moved or deleted.", button(L"Locate…", [this, index] { locate(index); }));
        else if (parsed.contains("error")) problem(wide(parsed.at("error").get<std::string>()), button(L"Try again", [this, index] { read_source(index); render(); }));
        else if (build_failed(index)) problem(build_error, button(L"View build log", [this] { open(build_log); }));
        for (const auto& include : metadata.value("include", std::vector<std::string>{})) {
            if (!project.value("administrator", false) && (include == "windhawk-mod-uiaccess.exe" || include == "windhawk-mod-elevated.exe")) {
                body.Children().Append(secondary(L"Windhawk runs this mod with higher privileges. If it doesn't work, turn on Require administrator privileges."));
                break;
            }
        }
        if (const auto name = system_process(index); !name.empty() && !project.value("administrator", false)) {
            problem(L"Loading this mod into " + wide(name) + L" requires administrator privileges.", button(L"Turn on", [this] {
                set_option("administrator", true);
                named<ToggleSwitch>(view, L"Administrator").IsOn(true);
                render();
            }), InfoBarSeverity::Warning);
        }
        Owner owner = [this, index]() -> Json* {
            auto& modules = project["modules"];
            return index < modules.size() ? &modules[index] : nullptr;
        };
        render_identity(body, metadata.value("name", utf8(source.stem().wstring())), default_module_glyph, owner, true);
        if (!group_of(index)) render_layout(body, owner);
        if (parsed.contains("error")) return;
        auto title = heading(L"Settings preview", 18);
        title.Margin({1, 10, 0, 0});
        body.Children().Append(title);
        auto module = project["modules"][index];
        module["schema"] = parsed.at("initialSettings");
        if (!module.contains("presentation")) module["presentation"] = Json::object();
        module["name"] = module_name(index);
        StackPanel fields;
        fields.Spacing(6);
        body.Children().Append(fields);
        // A disabled ToggleSwitch keeps the outline of the theme that it was made in, which can't be seen in the other one.
        fields.ActualThemeChanged([this, module](auto const& sender, auto&&) {
            view.DispatcherQueue().TryEnqueue([this, module, fields = sender.template as<StackPanel>()] {
                if (!fields.IsLoaded()) return;
                fields.Children().Clear();
                preview = preview_settings(fields, module);
            });
        });
        try { preview = preview_settings(fields, std::move(module)); }
        catch (const std::exception& error) { problem(wide(error.what())); }
    }

    Flyout module_icon_picker(Owner owner, ContentPresenter icon_slot, TextBlock selection_name, const std::string& source_name,
        const std::string& default_glyph) {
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
        auto show_selection = [this, owner, weak_slot = weak_ref(icon_slot), selection_name, preview, source_name, default_glyph] {
            auto slot = weak_slot.get();
            auto entry = owner();
            if (!slot || !entry) return;
            const auto& module = *entry;
            auto image = slot.Content().try_as<ImageIcon>();
            auto code = module.value("glyph", default_glyph);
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

        auto sync_selection = [owner, state, default_glyph, weak_grid = weak_ref(grid)] {
            auto control = weak_grid.get();
            auto entry = owner();
            if (!control || !entry) return;
            const auto& module = *entry;
            auto wanted = module.value("icon", "").empty() ? label(module.value("glyph", default_glyph)) : hstring{};
            state->synchronizing = true;
            auto items = control.Items();
            int32_t selected = -1;
            for (uint32_t i = 0; i < items.Size(); ++i) {
                if (unbox_value<hstring>(items.GetAt(i)) == wanted) { selected = static_cast<int32_t>(i); break; }
            }
            control.SelectedIndex(selected);
            state->synchronizing = false;
        };
        grid.SelectionChanged([this, owner, state, weak_slot = weak_ref(icon_slot), sync_selection](auto sender, auto&&) {
            if (state->synchronizing) return;
            auto selected = sender.template as<GridView>().SelectedItem();
            auto slot = weak_slot.get();
            auto entry = owner();
            if (!slot || !entry) return;
            if (!selected) { sync_selection(); return; }
            auto& module = *entry;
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
        import.Content(box_value(L"Import image\u2026"));
        set_accessible_name(import, L"Import module image");
        import.Click([this, owner, weak_slot = weak_ref(icon_slot), sync_selection](auto sender, auto&&) -> fire_and_forget {
            auto control = sender.template as<Button>();
            std::vector<fs::path> paths;
            try {
                paths = pick(hwnd(window), false, false, icon_files);
                if (paths.empty()) co_return;
                auto entry = owner();
                if (!entry) co_return;
                const auto previous = *entry;
                control.IsEnabled(false);
                auto image = co_await load_module_icon(paths.front());
                auto slot = weak_slot.get();
                entry = owner();
                if (!busy && slot && slot.IsLoaded() && entry && *entry == previous) {
                    entry->erase("glyph");
                    (*entry)["icon"] = saved_path(paths.front(), project_path.parent_path());
                    slot.Content(sidebar_icon({}, image.Source()));
                    sync_selection();
                    save_project();
                }
            } catch (const hresult_error& error) { notice(paths.empty() ? std::wstring(error.message()) : L"Could not open " + paths.front().filename().wstring() + L"."); }
            catch (const std::exception& error) { notice(wide(error.what())); }
            control.IsEnabled(true);
        });
        commands.Children().Append(import);
        auto reset = button(L"Reset", [this, owner, default_glyph, icon_slot, sync_selection] {
            auto entry = owner();
            if (!entry) return;
            entry->erase("glyph");
            entry->erase("icon");
            icon_slot.Content(sidebar_icon(default_glyph));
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

    void render_tray(StackPanel const& body) {
        Json modules = Json::array();
        Choices targets;
        std::vector<TrayEditor::Icon> icons{{"", wide(project.value("name", "")), default_module_glyph,
            project.value("icon", "").empty() ? root / L"authoring/default.ico" : image_path(project), {}}};
        for (size_t index = 0; index < parsed_sources.size(); ++index) {
            const auto id = module_id(index);
            if (id.empty()) continue;
            const auto& module = project["modules"][index];
            modules.push_back({{"id", id}, {"restartLabel", module.value("restartLabel", "")}});
            targets.emplace_back(id, wide(module_name(index)));
            const auto traits = parsed_sources[index].value("traits", Json::object());
            // Keep an icon whose menu has added items, so they can be taken out of it whatever became of the mod.
            if (!traits.value("trayMenu", false) && !project.value("tray", Json::object()).value("menus", Json::object()).contains(id)) continue;
            icons.push_back({id, targets.back().second, module.value("glyph", default_module_glyph), image_path(module),
                traits.value("menuItems", std::vector<std::string>{})});
        }
        const auto groups = project.value("groups", Json::array());
        for (const auto& group : groups) targets.emplace_back(group.at("id").get<std::string>(), wide(group_name(group)));
        auto draft = project.contains("tray") ? project.at("tray") : tray_definition(Json::object(), modules);
        auto save = [this, modules, groups, saved = draft](const Json& changed) mutable -> std::wstring {
            try {
                auto checked = tray_definition({{"tray", changed}, {"groups", groups}}, modules);
                // Leave an untouched tray out of the project so it keeps following the modules.
                if (checked == saved) return {};
                project["tray"] = saved = std::move(checked);
                save_project();
                return {};
            } catch (const std::exception& error) { return wide(error.what()); }
        };
        tray = std::make_shared<TrayEditor>(std::move(draft), std::move(targets), std::move(icons), std::move(save));
        tray->show(named<Grid>(view, L"Body"), named<Border>(view, L"SidePane"), body);
    }

    void open(const fs::path& path) { ShellExecuteW(hwnd(window), L"open", path.c_str(), nullptr, nullptr, SW_SHOWNORMAL); }

    void set_busy(bool on) {
        busy = on;
        for (auto part : {L"PageScroll", L"CommandsHost", L"SideHost"}) named<Control>(view, part).IsEnabled(!on);
        project_button.IsEnabled(!on);
        for (auto part : {L"Progress", L"Cancel"}) named<UIElement>(view, part).Visibility(on ? Visibility::Visible : Visibility::Collapsed);
        named<Button>(view, L"Cancel").IsEnabled(on);
    }
    void cancel_build() {
        SetEvent(build_cancel.get());
        progress = L"Canceling…";
        named<Button>(view, L"Cancel").IsEnabled(false);
        refresh_footer();
    }
    fire_and_forget close_while_building() {
        if (closing || !co_await confirm(view.XamlRoot(), L"Stop bundling?", {}, L"Stop", L"Stay")) co_return;
        closing = true;
        if (busy) cancel_build(); // The window closes once the build has cleaned up.
        else window.Close();
    }

    void build(bool quit_app = false) {
        if (busy || parsed_sources.empty() || !blocker().empty() || !module_blocker().empty()) return;
        clear_notice();
        save_project();
        failed_source.clear();
        progress = L"Preparing bundle…";
        build_cancel = std::shared_ptr<void>(CreateEventW(nullptr, TRUE, FALSE, nullptr), CloseHandleDeleter());
        set_busy(true);
        render();
        auto dispatcher = window.DispatcherQueue();
        auto settings = project;
        settings["compiler"] = utf8(compiler.wstring());
        auto output = fs::absolute(project_path.parent_path() / wide(settings.at("output").get<std::string>())).lexically_normal();
        std::thread([this, dispatcher, settings = std::move(settings), output, quit_app, cancel = build_cancel] {
            std::wstring error;
            fs::path failed, log;
            bool canceled = false, running = false;
            try {
                if (quit_app) quit_output(settings, project_path.parent_path(), cancel.get());
                bundle(settings, project_path.parent_path(), root, [&](std::wstring_view message) {
                    dispatcher.TryEnqueue([this, cancel, message = std::wstring(message)] {
                        if (!busy || WaitForSingleObject(cancel.get(), 0) == WAIT_OBJECT_0) return;
                        progress = message;
                        refresh_footer();
                    });
                }, cancel.get());
            } catch (const Canceled&) { canceled = true; }
            catch (const AppRunning& failure) { running = true; error = wide(failure.what()); }
            catch (const ModuleBuildError& failure) {
                error = wide(failure.what());
                failed = failure.source.lexically_normal();
                log = failure.log;
            } catch (const std::exception& failure) { error = wide(failure.what()); }
            dispatcher.TryEnqueue([this, error, failed, log, output, canceled, running] {
                set_busy(false);
                if (closing) return window.Close();
                reload_changed();
                failed_source = failed;
                build_error = error;
                build_log = log;
                bool shown = false; // A module's page explains what is wrong with it.
                for (size_t index = 0; index < parsed_sources.size(); ++index) if (build_failed(index)) {
                    page = project["modules"][index].at("source").get<std::string>();
                    shown = true;
                }
                render();
                if (canceled) notice(L"Canceled", InfoBarSeverity::Informational);
                else if (running) notice(error, InfoBarSeverity::Warning, L"Quit app and bundle", [this] { build(true); });
                else if (!error.empty()) { if (!shown) notice(error, InfoBarSeverity::Error, L"View build log", log.empty() ? std::function<void()>{} : [this] { open(build_log); }); }
                else {
                    std::wstring elevated;
                    for (size_t index = 0; index < parsed_sources.size() && !project.value("administrator", false); ++index) {
                        if (elevated.empty() && !system_process(index).empty()) elevated = wide(module_name(index));
                    }
                    notice(elevated.empty() ? L"Bundle ready" : L"Bundle ready, but " + elevated + L" requires administrator privileges.",
                        elevated.empty() ? InfoBarSeverity::Success : InfoBarSeverity::Warning, L"Open folder", [this, output] { open(output); });
                }
            });
        }).detach();
    }
};

void show_application() {
    static BundlerWindow application;
}
}  // namespace kit::ui
