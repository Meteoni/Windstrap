// SPDX-License-Identifier: GPL-3.0-only
#include "ui.hpp"
#include "window_state.hpp"
#include "../authoring.hpp"
#include "../tray_model.hpp"
#include <cmath>
#include <cwctype>
#include <functional>
#include <map>
#include <optional>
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
    bool rendering = false;
    bool showing_summary = true;
    std::string page = app_page; // Or the source of a module, or the ID of a combined module.
    std::wstring build_error;
    DropDownButton profile;
    std::shared_ptr<void> preview;
    struct TrayEditor {
        Json draft, modules, groups, saved;
        std::vector<std::pair<std::string, std::wstring>> targets;
        RadioButtons entry_point;
        ComboBox menu_owner{nullptr}, left{nullptr}, right{nullptr};
        TextBox menu_label;
        StackPanel rows;
        TextBlock error;
    };
    std::optional<TrayEditor> tray;
    static constexpr auto app_page = "app", tray_page = "tray";

    BundlerWindow() {
        int argc;
        auto args = CommandLineToArgvW(GetCommandLineW(), &argc);
        if (args && argc == 2) project_path = fs::absolute(args[1]);
        else if (auto last = window_layout.values.value("profile", ""); fs::is_regular_file(data / wide(last))) project_path = data / wide(last);
        if (args) LocalFree(args);
        fs::create_directories(project_path.parent_path());
        view = Markup::XamlReader::Load(label(read_file(root / L"bundler.xaml"))).as<FrameworkElement>();
        window.Title(L"Windstrap Bundler");
        MenuFlyout profile_menu;
        profile_menu.Opening([this](auto const& sender, auto&&) { fill_profiles(sender.template as<MenuFlyout>()); });
        profile.Flyout(profile_menu);
        profile.MaxWidth(320);
        profile.Padding({10, 3, 10, 4});
        set_accessible_name(profile, L"Profile");
        set_mica_content(window, view, profile);
        auto handle = hwnd(window);
        const auto maximize = window_layout.flag("maximized", false);
        window_layout.restore(handle, 900, 620, 570, 430);
        SetWindowSubclass(handle, [](HWND window, UINT message, WPARAM w, LPARAM l, UINT_PTR, DWORD_PTR data) -> LRESULT {
            auto& bundler = *reinterpret_cast<BundlerWindow*>(data);
            if (message == WM_GETMINMAXINFO) {
                auto result = DefSubclassProc(window, message, w, l);
                minimum_size(window, l, 570, 430);
                return result;
            }
            bundler.window_layout.on_message(window, message, w);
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
        named<ToggleSwitch>(view, L"ExportWindhawk").Toggled([this](auto const& sender, auto&&) {
            set_option("exportWindhawk", sender.template as<ToggleSwitch>().IsOn());
        });
        app_name.TextChanged([this](auto const& sender, auto&&) {
            auto name = text(sender.template as<TextBox>().Text());
            if (project.value("name", "") == name) return;
            name_was_edited = true;
            project["name"] = std::move(name);
            show_profile();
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
        named<Button>(view, L"Browse").Click([this, output](auto&&, auto&&) {
            try {
                auto paths = pick(hwnd(window), true, false);
                if (!paths.empty()) output.Text(paths.front().wstring());
            } catch (const hresult_error& error) { status(error.message()); }
        });
        named<Button>(view, L"AddMods").Click([this](auto&&, auto&&) { add_mods(); });
        auto target = view;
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
        open_project(project_path);
        window.Activate();
        if (maximize) ShowWindow(handle, SW_MAXIMIZE);
    }

    static Json new_project() {
        return {{"version", 1}, {"appId", new_app_id()}, {"name", ""}, {"administrator", false}, {"modules", Json::array()}};
    }
    void open_project(const fs::path& path) {
        project = load_json(path, new_project());
        project_path = path;
        parsed_sources.clear();
        for (const auto& module : project.at("modules")) parsed_sources.push_back(get_source(module));
        output_was_edited = project.value("customOutput", project.contains("output"));
        name_was_edited = project.value("customName", !project.value("name", "").empty());
        named<TextBox>(view, L"AppName").Text(label(project.value("name", "")));
        if (!output_was_edited) set_default_output();
        else named<TextBox>(view, L"Output").Text(fs::absolute(project_path.parent_path() / wide(project.value("output", ""))).lexically_normal().wstring());
        named<ToggleSwitch>(view, L"Administrator").IsOn(project.value("administrator", false));
        named<ToggleSwitch>(view, L"ExportWindhawk").IsOn(project.value("exportWindhawk", false));
        named<Button>(view, L"StatusAction").Visibility(Visibility::Collapsed);
        if (is_profile()) {
            window_layout.values["profile"] = utf8(project_path.filename().wstring());
            window_layout.save();
        }
        failed_source.clear();
        page = app_page;
        show_icon();
        show_profile();
        show_summary();
        render();
        try { check_compiler(compiler_for_project(project, project_path.parent_path(), data), false); }
        catch (const std::exception& error) { compiler_feedback(wide(error.what()), true); }
    }
    void set_option(const char* key, bool on) {
        if (project.value(key, false) == on) return;
        project[key] = on;
        save_project();
    }
    void add_mods() {
        if (busy) return;
        try { add_sources(pick(hwnd(window), false, true, L"*.wh.cpp")); }
        catch (const hresult_error& error) { status(error.message()); }
    }

    // Profiles are the project files in the data folder, named after the app they build.
    bool is_profile() const { return project_path.parent_path().lexically_normal() == data.lexically_normal(); }
    static hstring profile_name(const Json& project) {
        auto name = project.value("name", "");
        return name.empty() ? hstring(L"Untitled") : label(name);
    }
    void show_profile() {
        TextBlock caption;
        caption.Text(profile_name(project));
        caption.TextTrimming(TextTrimming::CharacterEllipsis);
        profile.Content(caption);
    }
    void fill_profiles(MenuFlyout const& menu) {
        menu.Items().Clear();
        std::vector<std::pair<std::wstring, fs::path>> profiles;
        if (!is_profile()) profiles.emplace_back(profile_name(project), project_path);
        std::error_code ignored;
        for (const auto& file : fs::directory_iterator(data, ignored)) {
            const auto name = file.path().filename().wstring();
            if (!name.starts_with(L"project") || file.path().extension() != L".json") continue;
            try { profiles.emplace_back(profile_name(load_json(file.path())), file.path()); }
            catch (const std::exception&) {} // Leave a damaged file alone.
        }
        std::ranges::sort(profiles, [](const auto& left, const auto& right) { return _wcsicmp(left.first.c_str(), right.first.c_str()) < 0; });
        for (const auto& [name, path] : profiles) {
            RadioMenuFlyoutItem item;
            item.Text(name);
            item.GroupName(L"Profiles");
            item.IsChecked(path.lexically_normal() == project_path.lexically_normal());
            item.Click([this, path](auto&&, auto&&) { switch_project(path); });
            menu.Items().Append(item);
        }
        menu.Items().Append(MenuFlyoutSeparator());
        add_command(menu, L"New", [this] { create_profile(new_project()); });
        add_command(menu, L"Duplicate", [this] {
            auto copy = project;
            copy["appId"] = new_app_id();
            copy["name"] = text(profile_name(project)) + " copy";
            copy["customName"] = true;
            // Two apps can't share a folder.
            copy["customOutput"] = false;
            copy.erase("output");
            create_profile(copy);
        }, is_profile());
        add_command(menu, L"Delete…", [this] { delete_profile(); }, is_profile());
    }
    void switch_project(const fs::path& path) {
        if (busy || path == project_path) return;
        try { open_project(path); }
        catch (const std::exception& error) { status(wide(error.what())); }
    }
    void create_profile(const Json& contents) {
        const auto path = data / wide("project-" + contents.at("appId").get<std::string>() + ".json");
        try { save_json(path, contents); }
        catch (const std::exception& error) { return status(wide(error.what())); }
        switch_project(path);
    }
    fire_and_forget delete_profile() {
        ContentDialog dialog;
        dialog.XamlRoot(view.XamlRoot());
        dialog.Title(box_value(L"Delete " + profile_name(project) + L"?"));
        dialog.Content(box_value(L"Apps you already bundled aren't deleted."));
        dialog.PrimaryButtonText(L"Delete");
        dialog.CloseButtonText(L"Cancel");
        dialog.DefaultButton(ContentDialogButton::Close);
        const auto path = project_path;
        try { if (co_await dialog.ShowAsync() != ContentDialogResult::Primary || busy || path != project_path) co_return; }
        catch (const hresult_error&) { co_return; } // Another dialog is open.
        std::error_code error;
        if (!fs::remove(path, error)) { status(L"Could not delete the profile."); co_return; }
        auto next = data / L"project.json";
        for (const auto& file : fs::directory_iterator(data, error)) {
            if (file.path().filename().wstring().starts_with(L"project") && file.path().extension() == L".json") next = file.path();
        }
        switch_project(next);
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
            const auto source = read_file(project_path.parent_path() / wide(module.at("source").get<std::string>()));
            auto parsed = parse_source(root / L"authoring", source);
            auto traits = source_traits(source);
            parsed["traits"] = {{"injected", traits.injected}, {"trayMenu", traits.tray_menu}, {"menuItems", traits.menu_items}};
            return parsed;
        } catch (const std::exception& error) {
            return {{"error", error.what()}};
        }
    }

    void add_sources(const std::vector<fs::path>& paths) {
        if (busy) return;
        std::vector<std::wstring> invalid;
        const auto base = project_path.parent_path();
        const auto before = parsed_sources.size();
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
            show_profile();
            if (!output_was_edited) set_default_output();
        }
        if (parsed_sources.size() > before) page = project["modules"].back().at("source").get<std::string>();
        show_summary();
        render();
        if (!invalid.empty()) status(L"Choose original .wh.cpp files. Skipped " + invalid.front());
        save_project();
    }

    void status(std::wstring_view message) {
        showing_summary = false;
        auto control = named<TextBlock>(view, L"Status");
        control.Text(message.substr(0, message.find_first_of(L"\r\n")));
        ToolTipService::SetToolTip(control, box_value(hstring(message)));
    }

    // Say what is still missing, or what will be bundled.
    void show_summary() {
        const auto count = parsed_sources.size();
        status(!count ? L"" : checking_compiler ? L"Checking compiler…"
            : compiler.empty() || named<TextBox>(view, L"CompilerPath").Text() != compiler.wstring() ? L"Choose a compiler"
            : project.value("name", "").empty() ? L"Enter an app name" : project.value("output", "").empty() ? L"Choose an output folder"
            : std::to_wstring(count) + (count == 1 ? L" module" : L" modules"));
        showing_summary = true;
    }

    void show_icon() {
        auto path = fs::path(wide(project.value("icon", "")));
        auto caption = path.empty() ? L"Default icon" : path.filename().wstring();
        auto control = named<TextBlock>(view, L"IconLabel");
        control.Text(caption);
        ToolTipService::SetToolTip(control, box_value(caption));
        named<Button>(view, L"ResetIcon").IsEnabled(!path.empty());
        if (!view.IsLoaded()) return;
        auto preview = named<ContentPresenter>(view, L"AppIconPreview");
        auto fallback = glyph(default_module_glyph);
        fallback.FontSize(20);
        preview.Content(fallback);
        [](ContentPresenter target, FontIcon fallback, fs::path image) -> fire_and_forget {
            try {
                auto icon = co_await load_module_icon(image);
                if (target.Content() == fallback) target.Content(icon);
            } catch (const hresult_error&) {}
        }(preview, fallback, path.empty() ? root / L"authoring/default.ico" : project_path.parent_path() / path);
    }

    void update_build_button() {
        named<Button>(view, L"Build").IsEnabled(!busy && !checking_compiler && !compiler.empty() && !parsed_sources.empty()
            && named<TextBox>(view, L"CompilerPath").Text() == compiler.wstring()
            && !project.value("name", "").empty() && !project.value("output", "").empty());
        if (showing_summary) show_summary();
    }

    void compiler_feedback(std::wstring_view message, bool error = false) {
        auto control = named<TextBlock>(view, L"CompilerFeedback");
        control.Text(message.substr(0, message.find_first_of(L"\r\n")));
        ToolTipService::SetToolTip(control, box_value(hstring(message)));
        control.Foreground(theme_brush(error ? L"SystemFillColorCriticalBrush" : L"TextFillColorSecondaryBrush"));
        control.Visibility(message.empty() ? Visibility::Collapsed : Visibility::Visible);
    }

    void check_compiler(fs::path candidate, bool remember) {
        if (candidate.empty()) return;
        checking_compiler = true;
        auto input = named<TextBox>(view, L"CompilerPath");
        input.Text(candidate.wstring());
        input.IsReadOnly(true);
        compiler_feedback(L"");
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
                auto input = named<TextBox>(view, L"CompilerPath");
                ToolTipService::SetToolTip(input, box_value(error.empty() ? candidate.wstring() + L"\n" + version : candidate.wstring()));
                input.IsReadOnly(false);
                named<Button>(view, L"SelectCompiler").IsEnabled(true);
                update_build_button();
            });
        }).detach();
    }

    std::string module_id(size_t index) const {
        return parsed_sources[index].value("metadata", Json::object()).value("id", "");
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
            group["modules"] = std::move(members);
        }
        save_project();
        render();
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
    void dissolve(const std::string& id) {
        forget_tray_target(id);
        auto& groups = project["groups"];
        groups.erase(std::ranges::find_if(groups, [&](const Json& group) { return group.at("id") == id; }));
        if (groups.empty()) project.erase("groups");
    }
    void forget_tray_target(const std::string& id) {
        if (id.empty() || !project.contains("tray")) return;
        auto& items = project["tray"].at("items");
        for (auto item = items.begin(); item != items.end();) {
            if (item->value("module", "") == id) item = items.erase(item);
            else ++item;
        }
        if (project["tray"].value("settingsIn", "") == id) project["tray"].erase("settingsIn");
    }

    static void add_command(MenuFlyout const& menu, const wchar_t* title, std::function<void()> handler, bool enabled = true) {
        MenuFlyoutItem item;
        item.Text(title);
        item.IsEnabled(enabled);
        item.Click([handler](auto&&, auto&&) { handler(); });
        menu.Items().Append(item);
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

    static fire_and_forget show_image(ContentPresenter target, fs::path path) {
        auto fallback = target.Content();
        try {
            auto image = co_await load_module_icon(std::move(path));
            if (target.Content() == fallback) target.Content(sidebar_icon({}, image.Source()));
        } catch (const hresult_error&) {}
    }
    static fire_and_forget show_image(NavigationViewItem target, fs::path path) {
        auto fallback = target.Icon();
        try {
            auto image = co_await load_module_icon(std::move(path));
            if (target.Icon() == fallback) target.Icon(sidebar_icon({}, image.Source()));
        } catch (const hresult_error&) {}
    }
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
        NavigationViewItem selected{nullptr};
        auto add_item = [&](auto const& items, const std::string& key, const hstring& name, const std::string& symbol, const fs::path& image = {}) {
            NavigationViewItem item;
            TextBlock caption;
            caption.Text(name);
            caption.TextTrimming(TextTrimming::CharacterEllipsis);
            item.Content(caption);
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
        auto app = add_item(menu, app_page, L"App", "\xEE\xB2\xAA");
        add_item(menu, tray_page, L"Tray icon", "\xEE\xA4\x8E");
        menu.Append(NavigationViewItemSeparator());
        auto add_module = [&](auto const& items, size_t index) {
            const auto& module = project["modules"][index];
            auto item = add_item(items, module.at("source").get<std::string>(), label(module_name(index)), module.value("glyph", default_module_glyph), image_path(module));
            if (!parsed_sources[index].contains("error") && !build_failed(index)) return;
            InfoBadge badge;
            badge.Style(Application::Current().Resources().Lookup(box_value(L"CriticalIconInfoBadgeStyle")).as<Style>());
            item.InfoBadge(badge);
        };
        for (const auto& block : blocks()) {
            auto group = group_of(block.front());
            if (!group) { add_module(menu, block.front()); continue; }
            auto item = add_item(menu, group->at("id").get<std::string>(), label(group->value("name", "")), group->value("glyph", default_group_glyph), image_path(*group));
            for (auto index : block) add_module(item.MenuItems(), index);
            item.IsExpanded(true);
        }
        auto add = add_item(menu, {}, L"Add mods…", "\xEE\x9C\x90");
        add.SelectsOnInvoked(false);
        if (!selected) { page = app_page; selected = app; }
        navigation.SelectedItem(selected);
        rendering = false;
        render_page();
        update_build_button();
    }

    void render_page() {
        auto body = named<StackPanel>(view, L"Page");
        auto commands = named<StackPanel>(view, L"Commands");
        body.Children().Clear();
        commands.Children().Clear();
        preview.reset();
        tray.reset();
        auto show = [&](const hstring& title, const std::wstring& detail = {}) {
            named<TextBlock>(view, L"PageTitle").Text(title);
            auto line = named<TextBlock>(view, L"PageDetail");
            line.Text(detail);
            line.Visibility(detail.empty() ? Visibility::Collapsed : Visibility::Visible);
        };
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
                    show(label(group->value("name", "")));
                    render_group(body, commands, order, block);
                }
                for (size_t member = 0; member < order[block].size(); ++member) {
                    const auto index = order[block][member];
                    if (project["modules"][index].at("source") != page) continue;
                    parsed_sources[index] = get_source(project["modules"][index]);
                    auto detail = fs::path(wide(page)).filename().wstring();
                    if (parsed_sources[index].value("traits", Json::object()).value("injected", false)) {
                        std::wstring programs;
                        for (const auto& include : parsed_sources[index]["metadata"].value("include", std::vector<std::string>{})) {
                            programs += (programs.empty() ? L" · Target processes: " : L", ") + (include == "*" ? L"All processes" : wide(include));
                        }
                        detail += programs;
                    }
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
            ToolTipService::SetToolTip(item, box_value(shown));
            named<TextBlock>(view, L"PageTitle").Text(shown);
            save_project();
        });
        body.Children().Append(setting_card(L"Name", {}, display_name));

        const auto image = image_path(entry);
        ContentPresenter icon_slot;
        icon_slot.VerticalAlignment(VerticalAlignment::Center);
        icon_slot.Content(sidebar_icon(entry.value("glyph", default_glyph)));
        if (!image.empty()) show_image(icon_slot, image);
        icon_slot.RegisterPropertyChangedCallback(ContentPresenter::ContentProperty(), [item, owner, default_glyph](auto const& sender, auto&&) {
            auto entry = owner();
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
        body.Children().Append(setting_card(L"Icon", {}, icon));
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
        render_identity(body, "Combined module", default_group_glyph, owner, false);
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
                item.Text(label(group ? group->value("name", "") : module_name(target)));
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
            forget_tray_target(module_id(index));
            separate(index);
            project["modules"].erase(project["modules"].begin() + index);
            parsed_sources.erase(parsed_sources.begin() + index);
            show_summary();
            arrange(blocks());
        });

        auto problem = [&](const std::wstring& message) {
            InfoBar bar;
            bar.Severity(InfoBarSeverity::Error);
            bar.IsClosable(false);
            bar.IsOpen(true);
            bar.Message(message);
            body.Children().Append(bar);
        };
        if (parsed.contains("error")) problem(wide(parsed.at("error").get<std::string>()));
        else if (build_failed(index)) problem(build_error);
        for (const auto& include : metadata.value("include", std::vector<std::string>{})) {
            if (include == "windhawk-mod-uiaccess.exe" || include == "windhawk-mod-elevated.exe") {
                body.Children().Append(secondary(L"This mod declares a higher-privilege Windhawk host. Administrator mode applies to the entire bundle."));
                break;
            }
        }
        render_identity(body, metadata.value("name", utf8(source.stem().wstring())), default_module_glyph, [this, index]() -> Json* {
            auto& modules = project["modules"];
            return index < modules.size() ? &modules[index] : nullptr;
        }, true);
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
        import.Content(box_value(L"Import SVG / PNG\u2026"));
        set_accessible_name(import, L"Import module image");
        import.Click([this, owner, weak_slot = weak_ref(icon_slot), sync_selection](auto sender, auto&&) -> fire_and_forget {
            auto control = sender.template as<Button>();
            try {
                auto paths = pick(hwnd(window), false, false, L"*.svg;*.png");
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
            } catch (const hresult_error& error) { status(error.message()); }
            catch (const std::exception& error) { status(wide(error.what())); }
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

    using Choices = std::vector<std::pair<std::string, std::wstring>>;
    static ComboBox combo(std::wstring_view name, const Choices& choices, const std::string& selected) {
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
    }
    static std::string selection(ComboBox const& control) {
        auto item = control.SelectedItem().try_as<ComboBoxItem>();
        return item ? text(unbox_value<hstring>(item.Tag())) : "";
    }

    void save_tray() {
        if (!tray) return;
        auto draft = tray->draft;
        draft["leftClick"] = selection(tray->left);
        draft["rightClick"] = selection(tray->right);
        draft.erase("settingsIn");
        draft.erase("settingsLabel");
        if (tray->entry_point.SelectedIndex() == 1) {
            draft["settingsIn"] = selection(tray->menu_owner);
            if (!tray->menu_label.Text().empty()) draft["settingsLabel"] = text(tray->menu_label.Text());
        }
        try {
            auto checked = tray_definition({{"tray", draft}, {"groups", tray->groups}}, tray->modules);
            tray->error.Text(L"");
            // Leave an untouched tray out of the project so it keeps following the modules.
            if (checked == tray->saved) return;
            project["tray"] = tray->saved = std::move(checked);
            save_project();
        } catch (const std::exception& failure) { tray->error.Text(wide(failure.what())); }
    }

    void render_tray_items() {
        static const Choices actions{{"settings", L"Open Settings"}, {"restart", L"Restart module"},
            {"toggle", L"Enable / Disable module"}, {"separator", L"Separator"}, {"quit", L"Quit app"}};
        auto& items = tray->draft.at("items");
        tray->rows.Children().Clear();
        for (size_t index = 0; index < items.size(); ++index) {
            const auto& item = items[index];
            Grid fields;
            ColumnDefinition action_column, module_column, label_column, controls_column;
            controls_column.Width({0, GridUnitType::Auto});
            for (auto column : {action_column, module_column, label_column, controls_column}) fields.ColumnDefinitions().Append(column);
            fields.ColumnSpacing(6);
            auto action = combo(L"Action", actions, item.value("action", ""));
            auto module = combo(L"Module", tray->targets, item.value("module", ""));
            TextBox caption;
            set_accessible_name(caption, L"Label");
            caption.PlaceholderText(L"Label (optional)");
            caption.Text(label(item.value("label", "")));
            auto show_fields = [module, caption](const std::string& value) {
                const bool targeted = value == "restart" || value == "toggle";
                module.Visibility(targeted ? Visibility::Visible : Visibility::Collapsed);
                caption.Visibility(value == "separator" ? Visibility::Collapsed : Visibility::Visible);
                Grid::SetColumn(caption, targeted ? 2 : 1);
                Grid::SetColumnSpan(caption, targeted ? 1 : 2);
            };
            show_fields(item.value("action", ""));
            auto change = [this, index](const char* key, std::string value) {
                if (!tray || index >= tray->draft["items"].size()) return;
                tray->draft["items"][index][key] = std::move(value);
                save_tray();
            };
            action.SelectionChanged([show_fields, change, module](auto const& sender, auto&&) {
                const auto selected = selection(sender.template as<ComboBox>());
                if ((selected == "restart" || selected == "toggle") && module.SelectedIndex() < 0) module.SelectedIndex(0);
                show_fields(selected);
                change("action", selected);
            });
            module.SelectionChanged([change](auto const& sender, auto&&) { change("module", selection(sender.template as<ComboBox>())); });
            caption.TextChanged([change](auto const& sender, auto&&) { change("label", text(sender.template as<TextBox>().Text())); });
            for (FrameworkElement control : {action.as<FrameworkElement>(), module.as<FrameworkElement>(), caption.as<FrameworkElement>()}) control.VerticalAlignment(VerticalAlignment::Center);
            fields.Children().Append(action);
            Grid::SetColumn(module, 1);
            fields.Children().Append(module);
            fields.Children().Append(caption);
            StackPanel controls;
            controls.Orientation(Orientation::Horizontal);
            controls.Spacing(4);
            for (int direction : {-1, 1, 0}) {
                add_icon_command(controls, direction < 0 ? "\xEE\x9D\x8A" : direction > 0 ? "\xEE\x9D\x8B" : "\xEE\x9D\x8D",
                    direction < 0 ? L"Move up" : direction > 0 ? L"Move down" : L"Remove", [this, index, direction] {
                        auto& items = tray->draft["items"];
                        if (direction) std::swap(items[index], items[index + direction]);
                        else items.erase(items.begin() + index);
                        render_tray_items();
                        save_tray();
                    }, direction == 0 || (direction < 0 ? index > 0 : index + 1 < items.size()));
            }
            Grid::SetColumn(controls, 3);
            fields.Children().Append(controls);
            tray->rows.Children().Append(card(fields, {10, 8, 10, 8}));
        }
    }

    void render_tray(StackPanel const& body) {
        auto& editor = tray.emplace();
        editor.modules = Json::array();
        Choices menu_owners;
        std::map<std::string, std::vector<std::string>> menu_items;
        for (size_t index = 0; index < parsed_sources.size(); ++index) {
            const auto id = module_id(index);
            if (id.empty()) continue;
            editor.modules.push_back({{"id", id}, {"restartLabel", project["modules"][index].value("restartLabel", "")}});
            editor.targets.emplace_back(id, wide(module_name(index)));
            const auto& traits = parsed_sources[index]["traits"];
            if (!traits.value("trayMenu", false)) continue;
            menu_owners.push_back(editor.targets.back());
            menu_items[id] = traits["menuItems"].get<std::vector<std::string>>();
        }
        editor.groups = project.value("groups", Json::array());
        for (const auto& group : editor.groups) editor.targets.emplace_back(group.at("id").get<std::string>(), wide(group.value("name", "")));
        editor.draft = project.contains("tray") ? project.at("tray") : tray_definition(Json::object(), editor.modules);
        try { editor.saved = tray_definition({{"tray", editor.draft}, {"groups", editor.groups}}, editor.modules); }
        catch (const std::exception&) {} // The first change reports what is wrong.

        // Modules with a tray menu of their own can hold the way into Settings.
        StackPanel own_icon, in_menu;
        own_icon.Spacing(6);
        in_menu.Spacing(6);
        const auto chosen_owner = editor.draft.value("settingsIn", "");
        editor.entry_point.Items().Append(box_value(L"The app's own tray icon"));
        editor.entry_point.Items().Append(box_value(L"A module's tray menu"));
        editor.entry_point.SelectedIndex(chosen_owner.empty() ? 0 : 1);
        set_accessible_name(editor.entry_point, L"Open Settings from");
        editor.menu_owner = combo(L"Module", menu_owners, chosen_owner.empty() && !menu_owners.empty() ? menu_owners.front().first : chosen_owner);
        editor.menu_owner.MinWidth(280);
        set_accessible_name(editor.menu_label, L"Menu item");
        editor.menu_label.Width(280);
        editor.menu_label.PlaceholderText(label(project.value("name", "") + " settings"));
        editor.menu_label.Text(label(editor.draft.value("settingsLabel", "")));
        in_menu.Children().Append(setting_card(L"Module", {}, editor.menu_owner));
        in_menu.Children().Append(setting_card(L"Menu item", {}, editor.menu_label));
        StackPanel lines;
        Border frame;
        frame.Background(theme_brush(L"SolidBackgroundFillColorQuarternaryBrush"));
        frame.BorderBrush(theme_brush(L"ControlStrongStrokeColorDefaultBrush"));
        frame.BorderThickness({1, 1, 1, 1});
        frame.CornerRadius({7, 7, 7, 7});
        frame.Padding({4, 4, 4, 4});
        frame.Margin({0, 10, 0, 0});
        frame.HorizontalAlignment(HorizontalAlignment::Center);
        frame.MinWidth(230);
        frame.Child(lines);
        set_accessible_name(frame, L"Menu preview");
        in_menu.Children().Append(frame);
        auto show_menu = [this, lines, menu_items] {
            if (!tray) return;
            lines.Children().Clear();
            auto line = [&](std::wstring_view caption, bool added) {
                if (caption.empty()) {
                    Border separator;
                    separator.Height(1);
                    separator.Margin({0, 3, 0, 3});
                    separator.Background(theme_brush(L"DividerStrokeColorDefaultBrush"));
                    lines.Children().Append(separator);
                    return;
                }
                Border row;
                row.Padding({12, 5, 12, 6});
                row.CornerRadius({4, 4, 4, 4});
                auto text = paragraph(caption);
                text.Foreground(theme_brush(added ? L"TextOnAccentFillColorPrimaryBrush" : L"TextFillColorSecondaryBrush"));
                if (added) row.Background(theme_brush(L"AccentFillColorDefaultBrush"));
                row.Child(text);
                lines.Children().Append(row);
            };
            auto found = menu_items.find(selection(tray->menu_owner));
            auto known = found == menu_items.end() ? std::vector<std::string>{} : found->second;
            auto repeated = std::ranges::unique(known, [](const auto& left, const auto& right) { return left.empty() && right.empty(); });
            known.erase(repeated.begin(), repeated.end());
            while (!known.empty() && known.back().empty()) known.pop_back();
            constexpr size_t shown = 6;
            for (size_t index = 0; index < (std::min)(known.size(), shown); ++index) line(wide(known[index]), false);
            if (known.empty() || known.size() > shown) line(L"…", false);
            line({}, false);
            line(tray->menu_label.Text().empty() ? tray->menu_label.PlaceholderText() : tray->menu_label.Text(), true);
        };
        show_menu();
        auto show_entry_point = [this, own_icon, in_menu] {
            const bool inside = tray && tray->entry_point.SelectedIndex() == 1;
            in_menu.Visibility(inside ? Visibility::Visible : Visibility::Collapsed);
            own_icon.Visibility(inside ? Visibility::Collapsed : Visibility::Visible);
        };
        show_entry_point();
        editor.entry_point.SelectionChanged([this, show_entry_point](auto&&, auto&&) { show_entry_point(); save_tray(); });
        editor.menu_owner.SelectionChanged([this, show_menu](auto&&, auto&&) { show_menu(); save_tray(); });
        editor.menu_label.TextChanged([this, show_menu](auto&&, auto&&) { show_menu(); save_tray(); });
        if (!menu_owners.empty()) body.Children().Append(setting_card(L"Open Settings from", {}, nullptr, editor.entry_point));
        body.Children().Append(in_menu);
        body.Children().Append(own_icon);

        const Choices clicks{{"settings", L"Open Settings"}, {"menu", L"Show tray menu"}, {"none", L"Do nothing"}};
        editor.left = combo(L"Left click", clicks, editor.draft.value("leftClick", "settings"));
        editor.right = combo(L"Right click", clicks, editor.draft.value("rightClick", "menu"));
        for (auto control : {editor.left, editor.right}) {
            control.MinWidth(180);
            control.SelectionChanged([this](auto&&, auto&&) { save_tray(); });
        }
        own_icon.Children().Append(setting_card(L"Left click", {}, editor.left));
        own_icon.Children().Append(setting_card(L"Right click", {}, editor.right));
        auto title = heading(L"Tray menu", 18);
        title.Margin({1, 10, 0, 0});
        own_icon.Children().Append(title);
        editor.rows.Spacing(6);
        render_tray_items();
        own_icon.Children().Append(editor.rows);
        own_icon.Children().Append(button(L"Add item", [this] {
            tray->draft["items"].push_back({{"action", "settings"}});
            render_tray_items();
            save_tray();
        }));
        editor.error.TextWrapping(TextWrapping::Wrap);
        editor.error.Foreground(theme_brush(L"SystemFillColorCriticalBrush"));
        body.Children().Append(editor.error);
    }

    void build() {
        if (busy || compiler.empty()) return;
        busy = true;
        save_project();
        failed_source.clear();
        render();
        auto enable_fields = [this](bool enabled) {
            named<ScrollViewer>(view, L"PageScroll").IsEnabled(enabled);
            profile.IsEnabled(enabled);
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
                build_error = error;
                if (!failed.empty()) for (const auto& module : project.at("modules")) {
                    const auto source = module.at("source").get<std::string>();
                    if (fs::absolute(project_path.parent_path() / wide(source)).lexically_normal() == failed) page = source;
                }
                render();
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
