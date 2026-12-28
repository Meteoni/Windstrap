// SPDX-License-Identifier: GPL-3.0-only
#include "ui.hpp"
#include "window_state.hpp"
#include "../settings_model.hpp"
#include "../host_ipc.hpp"
#include "../worker_preferences.hpp"
#include <winrt/Microsoft.UI.Input.h>
#include <winrt/Windows.UI.Core.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <format>
#include <limits>
#include <map>
#include <set>

namespace kit {
std::string settings_as_yaml(const Json&, unsigned depth = 0);
Json settings_from_yaml(std::string_view, const Json&);
}

namespace kit::ui {
struct ModulePage {
    Json definition, schema, defaults, draft, committed, collapsed;
    std::string yaml_text, committed_yaml;
    std::string pending_revision;
    fs::path directory;
    std::string controller_state;
    bool enabled = true;
    std::wstring notice;

    std::string commit() {
        GUID guid;
        check_hresult(CoCreateGuid(&guid));
        wchar_t revision[39];
        StringFromGUID2(guid, revision, ARRAYSIZE(revision));
        auto id = utf8(revision);
        Json flat = Json::object();
        auto snapshot = settings_snapshot(draft);
        flatten_values(snapshot, flat);
        // Keep the structured editor state and the flattened worker view in one atomic file.
        save_json(directory / L"settings.json", {{"version", 1}, {"sparse", true}, {"revision", id},
            {"values", flat}, {"draft", snapshot}, {"yaml", yaml_text}});
        committed = std::move(snapshot);
        committed_yaml = yaml_text;
        return id;
    }
};

struct SettingsWindow {
    Window window{nullptr};
    FrameworkElement view{nullptr};
    fs::path root = executable_directory();
    Json catalog;
    fs::path state;
    WindowState window_layout;
    Handle instance;
    HWND handle{}, host{};
    std::wstring instance_property;
    std::vector<ModulePage> pages;
    struct FieldVisibility {
        FrameworkElement element;
        StackPanel group;
        Json show, hide, default_value;
        bool has_description;
    };
    std::map<std::string, FieldVisibility> visibility;
    size_t selected = 0;
    bool rendering = false;
    bool preview = false;
    bool remember_pane = false;
    ToggleMenuFlyoutItem enable_worker{nullptr};
    MenuFlyoutItem restart_worker{nullptr};
    Microsoft::UI::Dispatching::DispatcherQueueTimer timer{nullptr};

    SettingsWindow() : window(), catalog(load_json(root / L"resources/app-catalog.json")) {
        if (catalog.value("version", 0) != 1 || catalog.at("modules").empty()) throw std::runtime_error("Invalid app catalog");
        auto key = portable_host_key(root.parent_path());
        state = root.parent_path() / L"data";
        window_layout = WindowState(state / L"window.json");
        host = FindWindowW(host_window_class, key.c_str());
        if (!host) throw std::runtime_error("Open this app from the executable beside the app folder.");
        instance_property = L"Windstrap.Settings." + key;
        instance.reset(CreateMutexW(nullptr, FALSE, (L"Local\\" + instance_property).c_str()));
        DWORD mutex_error = GetLastError();
        if (!instance) win_error("Create app instance mutex", mutex_error);
        if (mutex_error == ERROR_ALREADY_EXISTS) {
            EnumWindows([](HWND candidate, LPARAM data) -> BOOL {
                if (!GetPropW(candidate, reinterpret_cast<PCWSTR>(data))) return TRUE;
                DWORD pid;
                GetWindowThreadProcessId(candidate, &pid);
                AllowSetForegroundWindow(pid);
                PostMessageW(candidate, open_settings_message, 0, 0);
                return FALSE;
            }, reinterpret_cast<LPARAM>(instance_property.c_str()));
            Application::Current().Exit();
            return;
        }
        wchar_t language[LOCALE_NAME_MAX_LENGTH];
        GetUserDefaultLocaleName(language, ARRAYSIZE(language));
        auto locale = utf8(language);
        for (const auto& module : catalog.at("modules")) {
            auto& page = pages.emplace_back();
            page.definition = module;
            page.schema = module.at("schema");
            auto translations = module.value("translations", Json::object());
            for (auto candidate = locale; !candidate.empty();) {
                auto same_language = translations.begin();
                for (; same_language != translations.end(); ++same_language) {
                    if (_stricmp(same_language.key().c_str(), candidate.c_str()) == 0) break;
                }
                if (same_language != translations.end()) { page.schema = *same_language; break; }
                auto split = candidate.rfind('-');
                candidate = split == candidate.npos ? "" : candidate.substr(0, split);
            }
            page.defaults = merge_defaults(setting_defaults(page.schema), module.value("defaults", Json::object()));
            auto id = wide(module.at("id").get<std::string>());
            page.directory = state / id;
            fs::create_directories(page.directory);
            page.draft = page.defaults;
            page.committed = settings_snapshot(page.draft);
            const auto settings = page.directory / L"settings.json";
            try {
                auto stored = load_json(settings);
                if (stored.value("version", 0) != 1 || !stored.at("values").is_object()) throw std::runtime_error("Invalid settings snapshot");
                page.draft = merge_defaults(page.defaults, stored.value("draft", Json::object()), stored.value("sparse", false));
                page.committed = settings_snapshot(page.draft);
                page.yaml_text = page.committed_yaml = stored.value("yaml", "");
            } catch (const std::exception& error) {
                page.notice = L"Could not load saved settings. " + wide(error.what());
            }
            page.collapsed = Json::object();
            try {
                auto sections = load_json(page.directory / L"sections.json");
                if (sections.is_object()) for (auto& [key, collapsed] : sections.items()) {
                    if (collapsed.is_boolean()) page.collapsed[key] = collapsed;
                }
            } catch (const std::exception&) {} // Section memory is independent of the settings snapshot.
        }

        view = Markup::XamlReader::Load(label(read_file(root / L"settings.xaml"))).as<FrameworkElement>();
        window.Title(label(catalog.at("name").get<std::string>()));
        set_mica_content(window, view);
        handle = hwnd(window);
        SetPropW(handle, instance_property.c_str(), reinterpret_cast<HANDLE>(1));
        SetPropW(handle, settings_window_property, reinterpret_cast<HANDLE>(1));
        const auto maximize = window_layout.flag("maximized", false);
        auto icon = LoadIconW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(101));
        if (!icon) icon = LoadIconW(nullptr, IDI_APPLICATION);
        SendMessageW(handle, WM_SETICON, ICON_SMALL, reinterpret_cast<LPARAM>(icon));
        SendMessageW(handle, WM_SETICON, ICON_BIG, reinterpret_cast<LPARAM>(icon));
        SetWindowSubclass(handle, message_handler, 1, reinterpret_cast<DWORD_PTR>(this));
        auto navigation = view.as<NavigationView>();
        const bool has_module_navigation = pages.size() > 1;
        const bool show_pane = has_module_navigation && !window_layout.flag("fullWidth", false);
        navigation.IsPaneVisible(show_pane);
        navigation.IsPaneToggleButtonVisible(show_pane);
        if (has_module_navigation) {
            auto page_host = named<Grid>(view, L"SettingsPage");
            auto page_margin = page_host.Margin();
            auto place_page = [page_host, page_margin](NavigationView const& nav, NavigationViewDisplayMode mode) {
                auto margin = page_margin;
                // The narrow navigation overlay needs its own row above the page title.
                if (nav.IsPaneVisible() && mode == NavigationViewDisplayMode::Minimal) margin.Top += 40;
                page_host.Margin(margin);
            };
            auto restore_pane = [this](NavigationView const& nav) {
                // Let the adaptive layout settle before restoring the wide-pane preference.
                remember_pane = false;
                nav.DispatcherQueue().TryEnqueue([this, navigation = weak_ref(nav)] {
                    auto control = navigation.get();
                    if (!control || !control.IsPaneVisible() || control.DisplayMode() != NavigationViewDisplayMode::Expanded) return;
                    control.IsPaneOpen(window_layout.flag("paneOpen", true));
                    remember_pane = true;
                });
            };
            place_page(navigation, navigation.DisplayMode());
            navigation.Loaded([restore_pane](auto const& sender, auto&&) {
                restore_pane(sender.template as<NavigationView>());
            });
            navigation.DisplayModeChanged([place_page, restore_pane](auto const& nav, NavigationViewDisplayModeChangedEventArgs const& args) {
                restore_pane(nav);
                place_page(nav, args.DisplayMode());
            });
            navigation.RegisterPropertyChangedCallback(NavigationView::IsPaneVisibleProperty(), [place_page, restore_pane](auto const& sender, auto&&) {
                auto nav = sender.template as<NavigationView>();
                restore_pane(nav);
                place_page(nav, nav.DisplayMode());
            });
            navigation.RegisterPropertyChangedCallback(NavigationView::IsPaneOpenProperty(), [this](auto const& sender, auto&&) {
                auto nav = sender.template as<NavigationView>();
                if (remember_pane && nav.IsPaneVisible() && nav.DisplayMode() == NavigationViewDisplayMode::Expanded &&
                    nav.ActualWidth() >= nav.ExpandedModeThresholdWidth()) {
                    window_layout.values["paneOpen"] = nav.IsPaneOpen();
                    window_layout.save();
                }
            });
            for (const auto& page : pages) {
                NavigationViewItem item;
                auto name = label(page.definition.at("name").get<std::string>());
                TextBlock caption;
                caption.Text(name);
                caption.TextTrimming(TextTrimming::CharacterEllipsis);
                item.Content(caption);
                item.Icon(sidebar_icon(page.definition.at("glyph").get<std::string>()));
                if (auto icon = page.definition.value("icon", ""); !icon.empty()) {
                    item.Loaded([image = root / wide(icon)](auto const& sender, auto&&) -> fire_and_forget {
                        auto target = sender.template as<NavigationViewItem>();
                        if (target.Icon().try_as<ImageIcon>()) co_return;
                        try { target.Icon(sidebar_icon({}, (co_await load_module_icon(image)).Source())); }
                        catch (const hresult_error&) {} // Keep the default glyph if the bundled image is unavailable.
                    });
                }
                set_accessible_name(item, name);
                ToolTipService::SetToolTip(item, box_value(name));
                navigation.MenuItems().Append(item);
            }
            auto initial = window_layout.values.find("module");
            if (initial != window_layout.values.end() && initial->is_number_integer()) {
                selected = static_cast<size_t>(std::clamp(initial->get<double>(), 0.0, double(pages.size() - 1)));
            }
            navigation.SelectedItem(navigation.MenuItems().GetAt(static_cast<uint32_t>(selected)));
            navigation.SelectionChanged([this](NavigationView const& navigation, NavigationViewSelectionChangedEventArgs const& event) {
                uint32_t index;
                if (!navigation.MenuItems().IndexOf(event.SelectedItem(), index) || selected == index) return;
                selected = index;
                window_layout.values["module"] = selected;
                window_layout.save();
                render();
                named<ScrollViewer>(view, L"SettingsScroll").ChangeView(nullptr, 0.0, nullptr, true);
            });
        }
        named<Button>(view, L"Restore").Click([this](auto&&, auto&&) {
            pages[selected].draft = pages[selected].defaults;
            pages[selected].yaml_text.clear();
            pages[selected].notice = L"Defaults loaded. Apply to save.";
            render();
        });
        named<Button>(view, L"Apply").Click([this](auto&&, auto&&) { apply(); });
        MenuFlyout menu;
        enable_worker = ToggleMenuFlyoutItem();
        enable_worker.Text(L"Enable module");
        enable_worker.Click([this](auto&&, auto&&) {
            auto& page = pages[selected];
            auto action = page.enabled ? HostAction::disable : HostAction::enable;
            page.pending_revision.clear();
            if (!ask_host(host, action, page.definition.at("id").get<std::string>())) {
                page.notice = L"Could not change whether the module is enabled.";
            }
            poll();
        });
        menu.Items().Append(enable_worker);
        restart_worker = MenuFlyoutItem();
        restart_worker.Text(L"Restart module");
        restart_worker.Click([this](auto&&, auto&&) {
            auto& page = pages[selected];
            if (!ask_host(host, HostAction::restart, page.definition.at("id").get<std::string>())) page.notice = L"Could not restart the module.";
            poll();
        });
        menu.Items().Append(restart_worker);
        menu.Items().Append(MenuFlyoutSeparator());
        MenuFlyoutItem edit_text;
        edit_text.Text(L"Edit as YAML…");
        edit_text.Click([this](auto&&, auto&&) { edit_yaml(); });
        menu.Items().Append(edit_text);
        if (has_module_navigation) {
            ToggleMenuFlyoutItem focus;
            focus.Text(L"Full-width settings");
            focus.IsChecked(!show_pane);
            focus.Click([this, navigation](auto const& sender, auto&&) {
                bool full_width = sender.template as<ToggleMenuFlyoutItem>().IsChecked();
                window_layout.values["fullWidth"] = full_width;
                navigation.IsPaneVisible(!full_width);
                navigation.IsPaneToggleButtonVisible(!full_width);
                window_layout.save();
            });
            menu.Items().Append(focus);
        }
        MenuFlyoutSubItem logging;
        logging.Text(L"Logging");
        const std::array log_labels{L"Off (default)", L"Errors only", L"Mod logs"};
        for (size_t i = 0; i < log_labels.size(); ++i) {
            RadioMenuFlyoutItem mode;
            mode.GroupName(L"WorkerLogging");
            mode.Text(log_labels[i]);
            mode.Click([this, key = worker_logging_keys[i]](auto&&, auto&&) {
                auto& page = pages[selected];
                auto request = page.definition.at("id").get<std::string>() + ' ' + std::string(key);
                auto result = ask_host(host, HostAction::logging, request);
                if (!result) page.notice = L"Could not save the logging mode.";
                else if (result == 2) page.notice = L"Logging mode saved. Restart the module to apply it.";
                else page.notice = L"Logging mode saved.";
                refresh_status();
            });
            logging.Items().Append(mode);
        }
        menu.Items().Append(logging);
        MenuFlyoutItem log;
        log.Text(L"Open worker log");
        log.Click([this](auto&&, auto&&) { ShellExecuteW(handle, L"open", (pages[selected].directory / L"worker.log").c_str(), nullptr, nullptr, SW_SHOWNORMAL); });
        menu.Items().Append(log);
        menu.Opening([this, logging, log](auto&&, auto&&) {
            const auto& directory = pages[selected].directory;
            auto mode = read_worker_logging(directory);
            logging.Items().GetAt(static_cast<uint32_t>(mode)).as<RadioMenuFlyoutItem>().IsChecked(true);
            std::error_code error;
            log.IsEnabled(fs::is_regular_file(directory / L"worker.log", error));
        });
        menu.Items().Append(MenuFlyoutSeparator());
        MenuFlyoutItem quit_item;
        quit_item.Text(L"Quit app");
        quit_item.Click([this](auto&&, auto&&) {
            window_layout.on_message(handle, WM_CLOSE, 0);
            if (ask_host(host, HostAction::quit)) window.Close();
            else { pages[selected].notice = L"The tray host did not respond."; refresh_status(); }
        });
        menu.Items().Append(quit_item);
        named<Button>(view, L"More").Flyout(menu);
        render();
        poll();
        window.Closed([this](auto&&, auto&&) {
            if (timer) timer.Stop();
            ask_host(host, HostAction::settings_closed);
            RemovePropW(handle, instance_property.c_str());
            RemovePropW(handle, settings_window_property);
            Application::Current().Exit();
        });
        window.Activate();
        window_layout.restore(handle, 865, 600, 560, 420);
        if (maximize) ShowWindow(handle, SW_MAXIMIZE);
        timer = window.DispatcherQueue().CreateTimer();
        timer.Interval(std::chrono::milliseconds(400));
        timer.Tick([this](auto&&, auto&&) { poll(); });
        timer.Start();
    }

    SettingsWindow(FrameworkElement owner, Json module) : view(owner), preview(true) {
        auto& page = pages.emplace_back();
        page.schema = module.at("schema");
        page.defaults = merge_defaults(setting_defaults(page.schema), module.value("defaults", Json::object()));
        page.draft = page.defaults;
        page.collapsed = Json::object();
        page.definition = std::move(module);
    }

    static LRESULT CALLBACK message_handler(HWND hwnd, UINT message, WPARAM w, LPARAM l, UINT_PTR, DWORD_PTR data) {
        if (message == WM_GETMINMAXINFO) {
            auto result = DefSubclassProc(hwnd, message, w, l);
            minimum_size(hwnd, l, 560, 420);
            return result;
        }
        if (message == open_settings_message) {
            ShowWindow(hwnd, IsIconic(hwnd) ? SW_RESTORE : SW_SHOW);
            SetForegroundWindow(hwnd);
            return 0;
        }
        reinterpret_cast<SettingsWindow*>(data)->window_layout.on_message(hwnd, message, w);
        return DefSubclassProc(hwnd, message, w, l);
    }

    void poll() {
        for (auto& page : pages) {
            try {
                auto controller = load_json(page.directory / L"controller.json");
                auto state = controller.value("state", "");
                const bool enabled = controller.value("enabled", true);
                auto worker = load_json(page.directory / L"status.json");
                if (!page.pending_revision.empty() && worker.value("revision", "") == page.pending_revision) {
                    auto status = worker.value("state", "");
                    if (status == "ready") page.notice = L"Worker started with the saved settings.";
                    else if (status == "reloaded") page.notice = L"Settings saved. Worker callback returned.";
                    else if (status == "reload-failed") {
                        page.notice = L"Settings saved. Worker could not reload. " + wide(worker.value("detail", ""));
                    } else if (status == "restart-required") {
                        page.notice = L"Settings saved. Restart the module to apply them.";
                    } else continue;
                    page.pending_revision.clear();
                } else if ((state != page.controller_state || enabled != page.enabled) && state == "stopped") {
                    auto detail = controller.value("detail", "");
                    page.notice = !detail.empty() ? wide(detail) : enabled ? L"Module stopped." : L"Module disabled.";
                    page.pending_revision.clear();
                } else if (state != page.controller_state && state == "stopping" && page.pending_revision.empty()) {
                    page.notice = L"Stopping worker…";
                } else if (state != page.controller_state && state == "running" && page.pending_revision.empty()) {
                    page.notice.clear();
                }
                page.enabled = enabled;
                page.controller_state = std::move(state);
            } catch (const std::exception&) {}
        }
        refresh_status();
    }

    void refresh_status() {
        if (preview) return;
        const auto& page = pages[selected];
        auto changed = settings_snapshot(page.draft) != page.committed || page.yaml_text != page.committed_yaml;
        named<Button>(view, L"Apply").IsEnabled(changed);
        enable_worker.IsChecked(page.enabled);
        enable_worker.IsEnabled(!page.controller_state.empty() && page.controller_state != "stopping");
        restart_worker.IsEnabled(page.enabled && !page.controller_state.empty() && page.controller_state != "stopping");
        named<TextBlock>(view, L"Status").Text(page.notice.empty() && changed ? L"Unsaved changes" : page.notice);
    }

    void apply();
    fire_and_forget edit_yaml();
    void render();
    void render_fields(StackPanel panel);
    void refresh_visibility();
    UIElement field(const Json& schema, Json& value, const Json& defaults, const std::string& path,
        const std::string& declaration, bool repeat_item = false);
    FrameworkElement grouping(std::string path, std::wstring_view title, StackPanel contents, bool initially_collapsed);
};

FrameworkElement SettingsWindow::grouping(std::string path, std::wstring_view title, StackPanel contents, bool initially_collapsed) {
    Expander section;
    section.Header(box_value(hstring(title)));
    section.Content(contents);
    section.HorizontalAlignment(HorizontalAlignment::Stretch);
    section.HorizontalContentAlignment(HorizontalAlignment::Stretch);
    auto page = &pages[selected];
    section.IsExpanded(!page->collapsed.value(path, initially_collapsed));
    auto remember = [page, path, persist = !preview](bool collapsed) {
        try {
            page->collapsed[path] = collapsed;
            if (persist) save_json(page->directory / L"sections.json", page->collapsed);
        } catch (const std::exception& error) { page->notice = wide(error.what()); }
    };
    section.Expanding([remember](auto&&, auto&&) { remember(false); });
    section.Collapsed([remember](auto&&, auto&&) { remember(true); });
    return section;
}

void SettingsWindow::refresh_visibility() {
    Json flat = Json::object();
    flatten_values(pages[selected].draft, flat);
    std::map<std::string, bool> checked;
    auto shown = [&](auto&& self, const std::string& path) -> bool {
        auto rule = visibility.find(path);
        if (rule == visibility.end()) return true;
        auto [cached, first] = checked.try_emplace(path, true);
        if (!first) return cached->second;
        const auto& field = rule->second;
        auto parent_end = path.ends_with(']') ? path.rfind('[') : path.rfind('.');
        if (parent_end != path.npos && !self(self, path.substr(0, parent_end))) return cached->second = false;
        auto conditions_hold = [&](const Json& rules, bool expected_match) {
            for (const auto& [target, values] : rules.items()) {
                auto concrete = target;
                auto declared_prefix = std::string{};
                for (size_t start = 0; start < path.size();) {
                    auto end = path.find('.', start);
                    auto segment = path.substr(start, end == path.npos ? end : end - start);
                    auto bracket = segment.find('[');
                    if (!declared_prefix.empty()) declared_prefix += '.';
                    declared_prefix += segment.substr(0, bracket);
                    if (bracket != segment.npos && (target == declared_prefix || target.starts_with(declared_prefix + '.'))) {
                        concrete.insert(declared_prefix.size() + concrete.size() - target.size(), segment.substr(bracket));
                    }
                    if (end == path.npos) break;
                    start = end + 1;
                }
                if (!self(self, concrete)) return false;
                auto gate = visibility.find(concrete);
                auto actual = flat.value(concrete, gate == visibility.end() ? Json() : gate->second.default_value);
                auto spelling = actual.is_string() ? actual.get<std::string>() : actual.is_null() ? "" :
                    actual.is_boolean() ? (actual.get<bool>() ? "1" : "0") : actual.dump();
                auto integer = std::strtoll(spelling.c_str(), nullptr, 10);
                auto matches = std::ranges::any_of(values, [&](const Json& value) {
                    if (value.is_boolean()) return (integer != 0) == value.get<bool>();
                    if (value.is_number()) return Json(integer) == value;
                    return value.is_string() && spelling == value.get_ref<const std::string&>();
                });
                if (matches != expected_match) return false;
            }
            return true;
        };
        return cached->second = conditions_hold(field.show, true) && conditions_hold(field.hide, false);
    };
    // A group's descendants sort after its own path, so their visibility is ready first.
    for (auto it = visibility.rbegin(); it != visibility.rend(); ++it) {
        const auto& [path, field] = *it;
        bool visible = shown(shown, path);
        if (field.group && visible) {
            visible = false;
            auto children = field.group.Children();
            for (uint32_t index = field.has_description ? 1 : 0; index < children.Size(); ++index) {
                visible = visible || children.GetAt(index).Visibility() == Visibility::Visible;
            }
        }
        field.element.Visibility(visible ? Visibility::Visible : Visibility::Collapsed);
    }
    refresh_status();
}

UIElement SettingsWindow::field(const Json& schema, Json& value, const Json& defaults, const std::string& path,
    const std::string& declaration, bool repeat_item) {
    auto& page = pages[selected];
    const auto& presentation = page.definition.at("presentation");
    auto overrides = presentation.value("fields", Json::object()).value(declaration, Json::object());
    auto title = repeat_item ? L"Item " + std::to_wstring(std::stoull(path.substr(path.rfind('[') + 1)) + 1)
        : wide(overrides.value("name", schema.value("name", schema.at("key").get<std::string>())));
    auto description = repeat_item ? L"" : wide(overrides.value("description", schema.value("description", "")));
    auto caption = [&] {
        StackPanel panel;
        panel.Spacing(3);
        auto name = heading(title, 15);
        if (description.empty()) name.FontWeight(Windows::UI::Text::FontWeights::Normal());
        panel.Children().Append(name);
        if (!description.empty()) {
            auto detail = paragraph(description);
            detail.FontSize(13);
            detail.Foreground(Application::Current().Resources().Lookup(box_value(L"TextFillColorSecondaryBrush")).as<Media::Brush>());
            panel.Children().Append(detail);
        }
        return panel;
    };

    FrameworkElement element{nullptr};
    StackPanel group{nullptr};
    if (defaults.is_object()) {
        if (!value.is_object()) value = merge_defaults(defaults, Json(), true);
        group = StackPanel();
        group.Spacing(6);
        if (!description.empty()) group.Children().Append(paragraph(description));
        for (const auto& child : schema.at("value")) {
            auto key = child.at("key").get<std::string>();
            group.Children().Append(field(child, value.at(key), defaults.at(key), path + '.' + key, declaration + '.' + key));
        }
        element = grouping(path, title, group, false);
    } else if (defaults.is_array()) {
        StackPanel list;
        list.Spacing(8);
        if (!description.empty()) list.Children().Append(paragraph(description));
        const auto& prototypes = schema.at("value");
        auto declared_rows = setting_defaults(Json::array({schema})).at(schema.at("key").get<std::string>());
        for (size_t index = 0; value.is_array() && index < value.size(); ++index) {
            Grid row;
            ColumnDefinition content, actions;
            actions.Width({0, GridUnitType::Auto});
            row.ColumnDefinitions().Append(content);
            row.ColumnDefinitions().Append(actions);
            auto item = schema;
            auto shape = prototypes.empty() ? 0 : settings_row_index(declared_rows, value[index], value[index].is_null() ? 0 : index);
            item["value"] = prototypes.empty() ? Json("") : prototypes[shape];
            item.erase("showIf");
            item.erase("hideIf");
            auto fallback = declared_rows.empty() ? Json("") : declared_rows[shape];
            if (!defaults.empty()) {
                auto match = settings_row_index(defaults, value[index], index);
                fallback = merge_defaults(fallback, defaults[match]);
            }
            row.Children().Append(field(item, value[index], fallback, path + '[' + std::to_string(index) + ']', declaration, true));
            Button options;
            options.Content(glyph("\xEE\x9C\x92"));
            set_accessible_name(options, L"Item " + std::to_wstring(index + 1) + L" actions");
            options.Margin({6, 0, 0, 0});
            MenuFlyout menu;
            for (int direction : {-1, 0, 1}) {
                MenuFlyoutItem action;
                action.Text(direction < 0 ? L"Move up" : direction > 0 ? L"Move down" : L"Remove");
                action.IsEnabled(direction == 0 || (direction < 0 ? index > 0 : index + 1 < value.size()));
                action.Click([this, &value, index, direction](auto&&, auto&&) {
                    if (!direction) value.erase(value.begin() + index);
                    else std::swap(value[index], value[direction < 0 ? index - 1 : index + 1]);
                    pages[selected].yaml_text.clear();
                    render();
                });
                menu.Items().Append(action);
            }
            options.Flyout(menu);
            options.IsEnabled(!preview);
            Grid::SetColumn(options, 1);
            row.Children().Append(options);
            list.Children().Append(row);
        }
        StackPanel list_actions;
        list_actions.Orientation(Orientation::Horizontal);
        list_actions.Spacing(8);
        list_actions.Children().Append(button(L"Add item", [this, &value] {
            value.push_back(nullptr);
            render();
        }));
        list_actions.Children().Append(button(L"Clear list", [this, &value] {
            value = Json::array(); pages[selected].yaml_text.clear(); render();
        }));
        if (!preview) list.Children().Append(list_actions);
        element = grouping(path, title, list, true);
    } else {
        FrameworkElement editor{nullptr};
        auto commit = [this, &value](Json next) {
            if (rendering || next == value) return;
            value = std::move(next);
            pages[selected].notice.clear();
            pages[selected].yaml_text.clear();
            refresh_visibility();
        };
        const auto format = schema.value("format", "");
        // Digit-only editors need a little more space above their visible text.
        constexpr Thickness numeric_padding{8, 5.5, 8, 4.5};
        auto string_value = [&]() { return value.is_string() ? value.get<std::string>() : std::string{}; };
        if (defaults.is_boolean()) {
            ToggleSwitch control;
            control.OnContent(nullptr);
            control.OffContent(nullptr);
            control.MinWidth(0);
            control.HorizontalAlignment(HorizontalAlignment::Right);
            control.IsOn(value.is_null() ? false : value.get<bool>());
            control.Toggled([commit](auto const& sender, auto&&) { commit(sender.template as<ToggleSwitch>().IsOn()); });
            editor = control;
        } else if (schema.contains("options") || schema.value("dynamicSelect", false)) {
            ComboBox control;
            control.HorizontalAlignment(HorizontalAlignment::Stretch);
            auto update_options = [schema, &value, declaration, directory = page.directory](const ComboBox& combo) {
                Json options = Json::object();
                for (const auto& option : schema.value("options", Json::array())) {
                    for (const auto& [key, label] : option.items()) options[key] = label;
                }
                if (schema.value("dynamicSelect", false)) {
                    const auto prefix = "::wh_select_option::" + declaration + "::";
                    try {
                        const auto storage = load_json(directory / L"storage.json");
                        for (const auto& [key, label] : storage.items()) {
                            if (key.starts_with(prefix) && label.is_string()) options[key.substr(prefix.size())] = label;
                        }
                    } catch (...) {}
                }
                const auto current = value.is_string() ? value.get<std::string>() : std::string{};
                combo.Items().Clear();
                combo.PlaceholderText(label(current));
                for (const auto& [key, name] : options.items()) {
                    ComboBoxItem item;
                    item.Tag(box_value(label(key)));
                    TextBlock caption;
                    caption.Text(label(name.get<std::string>()));
                    caption.TextTrimming(TextTrimming::CharacterEllipsis);
                    item.Content(caption);
                    combo.Items().Append(item);
                    if (!value.is_null() && key == current) combo.SelectedItem(item);
                }
            };
            update_options(control);
            if (schema.value("dynamicSelect", false)) control.DropDownOpened([update_options](auto sender, auto&&) { update_options(sender.template as<ComboBox>()); });
            control.SelectionChanged([commit](auto sender, auto&&) {
                if (auto item = sender.template as<ComboBox>().SelectedItem().template try_as<ComboBoxItem>()) {
                    commit(text(unbox_value<hstring>(item.Tag())));
                }
            });
            editor = control;
        } else if (defaults.is_number() || schema.value("float", false)) {
            const bool decimal = schema.value("float", false);
            auto minimum = overrides.value("min", schema.value("min", double(INT_MIN)));
            auto maximum = overrides.value("max", schema.value("max", double(INT_MAX)));
            auto current = std::numeric_limits<double>::quiet_NaN();
            if (value.is_number()) current = value.get<double>();
            if (decimal && value.is_string()) {
                auto spelling = string_value();
                char* end;
                auto parsed = std::strtod(spelling.c_str(), &end);
                if (!spelling.empty() && end == spelling.data() + spelling.size() && std::isfinite(parsed)) current = parsed;
            }
            NumberBox control;
            control.Padding(numeric_padding);
            control.Minimum(minimum);
            control.Maximum(maximum);
            control.SmallChange(decimal ? 0.01 : 1);
            control.SpinButtonPlacementMode(NumberBoxSpinButtonPlacementMode::Compact);
            control.Value(current);
            auto set_number = [commit, decimal, minimum, maximum](double next) {
                if (!std::isfinite(next)) { commit(nullptr); return; }
                next = std::clamp(next, minimum, maximum);
                if (decimal) commit(std::format("{:.15g}", next));
                else commit(static_cast<int>(std::round(next)));
            };
            if (format == "slider" && schema.contains("min") && schema.contains("max") && maximum > minimum) {
                Grid controls;
                ColumnDefinition span, number;
                number.Width({94, GridUnitType::Pixel});
                controls.ColumnDefinitions().Append(span);
                controls.ColumnDefinitions().Append(number);
                controls.ColumnSpacing(8);
                Slider slider;
                slider.Minimum(minimum);
                slider.Maximum(maximum);
                auto step = decimal ? std::pow(10.0, std::floor(std::log10((maximum - minimum) / 100.0))) : 1.0;
                if (step <= 0 || !std::isfinite(step)) step = 1;
                slider.StepFrequency(step);
                slider.SmallChange(step);
                slider.LargeChange(step * 10);
                slider.Value(std::isfinite(current) ? current : minimum);
                auto synchronizing = std::make_shared<bool>(false);
                slider.ValueChanged([number_box = weak_ref(control), set_number, synchronizing](auto&&, Controls::Primitives::RangeBaseValueChangedEventArgs const& e) {
                    if (*synchronizing) return;
                    *synchronizing = true;
                    auto number = e.NewValue();
                    if (auto box = number_box.get(); box && box.Value() != number) box.Value(number);
                    *synchronizing = false;
                    set_number(number);
                });
                control.ValueChanged([range = weak_ref(slider), set_number, synchronizing, minimum](auto&&, NumberBoxValueChangedEventArgs const& e) {
                    if (*synchronizing) return;
                    *synchronizing = true;
                    auto position = std::isfinite(e.NewValue()) ? e.NewValue() : minimum;
                    if (auto bar = range.get(); bar && bar.Value() != position) bar.Value(position);
                    *synchronizing = false;
                    set_number(e.NewValue());
                });
                controls.Children().Append(slider);
                Grid::SetColumn(control, 1);
                controls.Children().Append(control);
                editor = controls;
            } else {
                control.Width(106);
                control.HorizontalAlignment(HorizontalAlignment::Right);
                control.ValueChanged([set_number](auto&&, NumberBoxValueChangedEventArgs const& e) { set_number(e.NewValue()); });
                editor = control;
            }
            set_accessible_name(control, title);
        } else if (format == "colorRgb" || format == "colorArgb") {
            TextBox hex_value;
            hex_value.Padding(numeric_padding);
            hex_value.Text(label(string_value()));
            hex_value.TextChanged([commit](auto sender, auto&&) { commit(text(sender.template as<TextBox>().Text())); });
            set_accessible_name(hex_value, title);
            Button control;
            control.Content(glyph("\xEE\x9E\x90"));
            set_accessible_name(control, L"Choose color");
            ColorPicker picker;
            picker.IsAlphaEnabled(format == "colorArgb");
            picker.IsHexInputVisible(true);
            Flyout flyout;
            flyout.Content(picker);
            control.Flyout(flyout);
            auto setting_picker_value = std::make_shared<bool>(false);
            flyout.Opening([hex_value, picker, format, setting_picker_value](auto&&, auto&&) {
                auto written = text(hex_value.Text());
                auto hex = written.starts_with('#') ? written.substr(1) : written;
                if (hex.size() != (format == "colorArgb" ? 8 : 6) || hex.find_first_not_of("0123456789aAbBcCdDeEfF") != hex.npos) return;
                auto rgba = std::stoul(hex, nullptr, 16);
                *setting_picker_value = true;
                picker.Color({static_cast<uint8_t>(hex.size() == 8 ? rgba >> 24 : 255), static_cast<uint8_t>(rgba >> 16),
                    static_cast<uint8_t>(rgba >> 8), static_cast<uint8_t>(rgba)});
                *setting_picker_value = false;
            });
            picker.ColorChanged([hex_value, format, setting_picker_value](auto&&, ColorChangedEventArgs const& e) {
                if (*setting_picker_value) return;
                auto color = e.NewColor();
                char hex[10];
                if (format == "colorArgb") sprintf_s(hex, "#%02X%02X%02X%02X", color.A, color.R, color.G, color.B);
                else sprintf_s(hex, "#%02X%02X%02X", color.R, color.G, color.B);
                hex_value.Text(label(hex));
            });
            Grid controls;
            ColumnDefinition value_column, picker_column;
            picker_column.Width({0, GridUnitType::Auto});
            controls.ColumnDefinitions().Append(value_column);
            controls.ColumnDefinitions().Append(picker_column);
            controls.ColumnSpacing(6);
            controls.Children().Append(hex_value);
            Grid::SetColumn(control, 1);
            controls.Children().Append(control);
            editor = controls;
        } else if (format == "fontFamily") {
            AutoSuggestBox control;
            control.Text(label(string_value()));
            control.TextChanged([commit](AutoSuggestBox const& sender, AutoSuggestBoxTextChangedEventArgs const& args) {
                if (args.Reason() != AutoSuggestionBoxTextChangeReason::UserInput) return;
                auto input = std::wstring(sender.Text());
                commit(utf8(input));
                std::set<std::wstring> fonts;
                LOGFONTW mask{};
                mask.lfCharSet = DEFAULT_CHARSET;
                auto dc = GetDC(nullptr);
                EnumFontFamiliesExW(dc, &mask, [](const LOGFONTW* font, const TEXTMETRICW*, DWORD, LPARAM result) -> int {
                    if (font->lfFaceName[0] != L'@') reinterpret_cast<std::set<std::wstring>*>(result)->insert(font->lfFaceName);
                    return 1;
                }, reinterpret_cast<LPARAM>(&fonts), 0);
                ReleaseDC(nullptr, dc);
                auto items = single_threaded_vector<hstring>();
                for (const auto& font : fonts) {
                    if (input.empty() || FindStringOrdinal(FIND_FROMSTART, font.c_str(), -1, input.c_str(), -1, TRUE) >= 0) items.Append(hstring(font));
                }
                sender.ItemsSource(items);
            });
            control.SuggestionChosen([commit](auto&&, AutoSuggestBoxSuggestionChosenEventArgs const& args) {
                commit(text(unbox_value<hstring>(args.SelectedItem())));
            });
            editor = control;
        } else if (format == "hotkey") {
            TextBox control;
            const std::pair<int, std::string> modifiers[]{{VK_CONTROL, "ctrl+"}, {VK_MENU, "alt+"}, {VK_SHIFT, "shift+"}, {VK_LWIN, "win+"}};
            const std::wstring_view names[]{L"Ctrl+", L"Alt+", L"Shift+", L"Win+"};
            auto key_name = [](UINT key) -> std::wstring {
                if (key >= '0' && key <= 'Z') return std::wstring(1, static_cast<wchar_t>(key));
                wchar_t name[64];
                UINT scan = MapVirtualKeyW(key, MAPVK_VK_TO_VSC_EX);
                LONG code = ((scan & 0xff) << 16) | ((scan & 0xff00) ? 1 << 24 : 0);
                if (GetKeyNameTextW(code, name, ARRAYSIZE(name))) return name;
                return L"VK " + std::to_wstring(key);
            };
            auto stored = string_value();
            std::string_view remaining = stored;
            std::wstring display;
            for (size_t index = 0; index < ARRAYSIZE(modifiers); ++index) {
                if (!remaining.starts_with(modifiers[index].second)) continue;
                remaining.remove_prefix(modifiers[index].second.size());
                display += names[index];
            }
            try {
                size_t parsed;
                auto key = std::stoul(std::string(remaining), &parsed);
                if (parsed != remaining.size() || key == 0 || key >= 255) throw std::invalid_argument("Invalid virtual key");
                display += key_name(key);
            } catch (...) { display = wide(stored); }
            control.Text(display);
            control.PlaceholderText(L"Press a shortcut");
            control.IsReadOnly(true);
            control.PreviewKeyDown([commit, modifiers, names, key_name](auto const& sender, Input::KeyRoutedEventArgs const& args) {
                auto control = sender.template as<TextBox>();
                UINT key = static_cast<UINT>(args.OriginalKey());
                if (key == VK_TAB || key == VK_ESCAPE) return;
                args.Handled(true);
                if (key == VK_CONTROL || key == VK_SHIFT || key == VK_MENU || key == VK_LWIN || key == VK_RWIN ||
                    (key >= VK_LSHIFT && key <= VK_RMENU) || key == 0 || key >= 255) return;
                std::wstring hotkey;
                std::string stored;
                for (size_t index = 0; index < ARRAYSIZE(modifiers); ++index) {
                    auto modifier = modifiers[index].first;
                    if ((GetKeyState(modifier) & 0x8000) || (modifier == VK_LWIN && (GetKeyState(VK_RWIN) & 0x8000))) {
                        hotkey += names[index];
                        stored += modifiers[index].second;
                    }
                }
                if (key == VK_BACK && hotkey.empty()) { control.Text(L""); commit(""); return; }
                control.Text(hotkey + key_name(key));
                commit(stored + std::to_string(key));
            });
            Button options;
            options.Content(box_value(L"…"));
            set_accessible_name(options, L"Shortcut options");
            MenuFlyout menu;
            MenuFlyoutItem manual;
            manual.Text(L"Enter shortcut manually…");
            manual.Click([this, commit, control, &value, modifiers, names, key_name](auto&&, auto&&) -> fire_and_forget {
                ContentDialog dialog;
                dialog.XamlRoot(view.XamlRoot());
                dialog.Title(box_value(L"Enter shortcut"));
                dialog.PrimaryButtonText(L"Use shortcut");
                dialog.CloseButtonText(L"Cancel");
                StackPanel contents, choices;
                contents.Spacing(6);
                choices.Orientation(Orientation::Horizontal);
                std::array<CheckBox, 4> boxes;
                auto current = value.is_string() ? value.get<std::string>() : std::string{};
                for (size_t index = 0; index < boxes.size(); ++index) {
                    boxes[index].Content(box_value(hstring(names[index].substr(0, names[index].size() - 1))));
                    boxes[index].MinWidth(0);
                    boxes[index].IsChecked(current.find(modifiers[index].second) != current.npos);
                    choices.Children().Append(boxes[index]);
                }
                contents.Children().Append(choices);
                AutoSuggestBox keys;
                keys.Header(box_value(L"Key name or virtual-key code"));
                auto last_modifier = current.rfind('+');
                keys.Text(wide(current.substr(last_modifier == current.npos ? 0 : last_modifier + 1)));
                auto valid_key = [](unsigned key) {
                    return key >= 7 && key < 255 && key != VK_CONTROL && key != VK_SHIFT && key != VK_MENU &&
                        key != VK_LWIN && key != VK_RWIN && (key < VK_LSHIFT || key > VK_RMENU);
                };
                keys.TextChanged([valid_key, key_name](AutoSuggestBox const& sender, AutoSuggestBoxTextChangedEventArgs const& args) {
                    if (args.Reason() != AutoSuggestionBoxTextChangeReason::UserInput) return;
                    auto query = std::wstring(sender.Text());
                    auto items = single_threaded_vector<hstring>();
                    for (unsigned key = 7; key < 255; ++key) {
                        if (!valid_key(key)) continue;
                        auto name = key_name(key);
                        auto code = std::to_wstring(key);
                        if (query.empty() || code.starts_with(query) || FindStringOrdinal(FIND_FROMSTART, name.c_str(), -1, query.c_str(), -1, TRUE) >= 0) {
                            items.Append(hstring(name + L" (" + code + L")"));
                        }
                    }
                    sender.ItemsSource(items);
                });
                auto error = paragraph(L"");
                contents.Children().Append(keys);
                contents.Children().Append(error);
                dialog.Content(contents);
                dialog.PrimaryButtonClick([commit, control, boxes, keys, error, modifiers, names, key_name, valid_key](auto&&, ContentDialogButtonClickEventArgs const& args) {
                    auto input = std::wstring(keys.Text());
                    auto open = input.rfind(L'(');
                    if (open != input.npos && input.ends_with(L')')) input = input.substr(open + 1, input.size() - open - 2);
                    try {
                        size_t consumed;
                        auto key = std::stoul(input, &consumed);
                        if (consumed != input.size() || !valid_key(key)) throw std::invalid_argument("Invalid virtual key code");
                        std::wstring display;
                        std::string stored;
                        for (size_t index = 0; index < boxes.size(); ++index) {
                            if (!boxes[index].IsChecked().GetBoolean()) continue;
                            display += names[index];
                            stored += modifiers[index].second;
                        }
                        control.Text(display + key_name(key));
                        commit(stored + std::to_string(key));
                    } catch (...) {
                        error.Text(L"Choose a key from the suggestions or enter its virtual-key code.");
                        args.Cancel(true);
                    }
                });
                try { co_await dialog.ShowAsync(); }
                catch (const hresult_error& error) { pages[selected].notice = error.message(); refresh_status(); }
            });
            menu.Items().Append(manual);
            MenuFlyoutItem clear;
            clear.Text(L"Clear shortcut");
            clear.Click([control, commit](auto&&, auto&&) { control.Text(L""); commit(""); });
            menu.Items().Append(clear);
            options.Flyout(menu);
            Grid controls;
            ColumnDefinition recording, actions;
            actions.Width({0, GridUnitType::Auto});
            controls.ColumnDefinitions().Append(recording);
            controls.ColumnDefinitions().Append(actions);
            controls.ColumnSpacing(5);
            controls.Children().Append(control);
            Grid::SetColumn(options, 1);
            controls.Children().Append(options);
            set_accessible_name(control, title);
            editor = controls;
        } else {
            TextBox control;
            control.Text(label(string_value()));
            control.TextChanged([commit](auto sender, auto&&) { commit(text(sender.template as<TextBox>().Text())); });
            if (format == "filePath" || format == "folderPath") {
                Grid controls;
                ColumnDefinition path, browse;
                browse.Width({0, GridUnitType::Auto});
                controls.ColumnDefinitions().Append(path);
                controls.ColumnDefinitions().Append(browse);
                controls.ColumnSpacing(6);
                auto choose = button(L"Browse…", [this, control, format] {
                    try {
                        auto paths = pick(handle, format == "folderPath", false);
                        if (!paths.empty()) control.Text(paths.front().wstring());
                    } catch (const hresult_error& error) { pages[selected].notice = error.message(); refresh_status(); }
                });
                controls.Children().Append(control);
                Grid::SetColumn(choose, 1);
                controls.Children().Append(choose);
                set_accessible_name(control, title);
                editor = controls;
            } else editor = control;
        }
        set_accessible_name(editor, title);
        Grid row;
        ColumnDefinition left, right;
        left.Width({3, GridUnitType::Star});
        right.Width({2.5, GridUnitType::Star});
        row.ColumnDefinitions().Append(left);
        row.ColumnDefinitions().Append(right);
        row.RowDefinitions().Append(RowDefinition());
        row.RowDefinitions().Append(RowDefinition());
        row.ColumnSpacing(10);
        row.Padding({11, 4, 11, 4});
        auto labels = caption();
        labels.VerticalAlignment(VerticalAlignment::Center);
        row.Children().Append(labels);
        editor.VerticalAlignment(VerticalAlignment::Center);
        Grid::SetColumn(editor, 1);
        if (preview) {
            ContentControl read_only;
            read_only.HorizontalContentAlignment(HorizontalAlignment::Stretch);
            read_only.Content(editor);
            read_only.IsEnabled(false);
            editor = read_only;
            Grid::SetColumn(editor, 1);
        }
        row.Children().Append(editor);
        auto arrange_row = [labels, editor](bool narrow) {
            Grid::SetRow(editor, narrow ? 1 : 0);
            Grid::SetColumn(editor, narrow ? 0 : 1);
            Grid::SetColumnSpan(editor, narrow ? 2 : 1);
            Grid::SetColumnSpan(labels, narrow ? 2 : 1);
        };
        if (preview) {
            // Keep the auto-sized dialog from changing its own width during layout.
            arrange_row(true);
        } else {
            row.SizeChanged([arrange_row](auto&&, SizeChangedEventArgs const& event) {
                arrange_row(event.NewSize().Width < 420);
            });
        }
        MenuFlyout reset_menu;
        MenuFlyoutItem reset;
        reset.Text(L"Restore default");
        reset.Click([this, &value, defaults](auto&&, auto&&) { value = defaults; pages[selected].yaml_text.clear(); render(); });
        reset_menu.Items().Append(reset);
        if (!preview) row.ContextFlyout(reset_menu);
        element = row;
    }

    visibility.emplace(path, FieldVisibility{element, group, schema.value("showIf", Json::object()),
        schema.value("hideIf", Json::object()), defaults.is_structured() ? Json() : defaults, !description.empty()});
    return element;
}

void SettingsWindow::render() {
    named<TextBlock>(view, L"ModuleTitle").Text(label(pages[selected].definition.at("name").get<std::string>()));
    render_fields(named<StackPanel>(view, L"Fields"));
}

void SettingsWindow::render_fields(StackPanel panel) {
    auto& page = pages[selected];
    rendering = true;
    visibility.clear();
    panel.Children().Clear();
    auto resources = Application::Current().Resources();
    auto card = [&](StackPanel contents) {
        Border border;
        border.Background(resources.Lookup(box_value(L"CardBackgroundFillColorDefaultBrush")).as<Media::Brush>());
        border.BorderBrush(resources.Lookup(box_value(L"CardStrokeColorDefaultBrush")).as<Media::Brush>());
        border.BorderThickness({1, 1, 1, 1});
        border.CornerRadius({7, 7, 7, 7});
        border.Padding({0, 1, 0, 1});
        border.Child(contents);
        return border;
    };
    auto build_field = [&](const Json& schema) {
        auto key = schema.at("key").get<std::string>();
        return field(schema, page.draft.at(key), page.defaults.at(key), key, key);
    };
    std::set<std::string> placed;
    for (const auto& section : page.definition.at("presentation").value("sections", Json::array())) {
        auto title = section.at("title").get<std::string>();
        panel.Children().Append(heading(wide(title), 18));
        for (const auto& definition : section.at("cards")) {
            StackPanel fields;
            for (const auto& key : definition.at("fields")) {
                auto setting = std::ranges::find_if(page.schema, [&](auto const& schema) { return schema.at("key") == key; });
                if (setting == page.schema.end()) continue;
                fields.Children().Append(build_field(*setting));
                placed.insert(key.get<std::string>());
            }
            if (definition.contains("title")) {
                auto card_title = definition.at("title").get<std::string>();
                panel.Children().Append(grouping("section:" + title + '/' + card_title, wide(card_title), fields, definition.value("collapsed", true)));
            } else panel.Children().Append(card(fields));
        }
    }
    for (const auto& schema : page.schema) {
        const auto key = schema.at("key").get<std::string>();
        if (placed.contains(key)) continue;
        auto control = build_field(schema);
        if (control.try_as<Expander>()) panel.Children().Append(control);
        else { StackPanel fields; fields.Children().Append(control); panel.Children().Append(card(fields)); }
    }
    if (page.schema.empty()) panel.Children().Append(paragraph(L"This module has no settings."));
    rendering = false;
    refresh_visibility();
}

void SettingsWindow::apply() {
    auto& page = pages[selected];
    try {
        auto revision = page.commit();
        auto request = page.definition.at("id").get<std::string>() + ' ' + revision;
        auto result = ask_host(host, HostAction::apply, request);
        if (result == 1 || result == 3) {
            page.pending_revision = std::move(revision);
            page.notice = result == 1 ? L"Delivering settings…" : L"Restarting worker…";
        } else {
            page.pending_revision.clear();
            page.notice = result == 2 ? L"Settings saved. Module disabled." : L"Settings saved. The tray host did not respond.";
        }
    } catch (const std::exception& error) { page.notice = L"Could not save settings. " + wide(error.what()); }
    refresh_status();
}

fire_and_forget SettingsWindow::edit_yaml() {
    auto& page = pages[selected];
    auto source = page.yaml_text.empty() ? settings_as_yaml(settings_snapshot(page.draft)) : page.yaml_text;
    ContentDialog dialog;
    dialog.XamlRoot(view.XamlRoot());
    dialog.Title(box_value(L"Edit settings as YAML"));
    dialog.PrimaryButtonText(L"Update draft");
    dialog.CloseButtonText(L"Cancel");
    StackPanel contents;
    contents.Spacing(8);
    TextBox editor;
    editor.Text(label(source));
    editor.MinHeight(310);
    editor.MaxHeight(450);
    editor.AcceptsReturn(true);
    editor.Padding({8, 6, 8, 6});
    editor.FontFamily(Media::FontFamily(L"Consolas"));
    ScrollViewer::SetVerticalScrollBarVisibility(editor, ScrollBarVisibility::Auto);
    set_accessible_name(editor, L"YAML settings");
    TextBlock error = paragraph(L"");
    contents.Children().Append(editor);
    contents.Children().Append(error);
    dialog.Content(contents);
    dialog.PrimaryButtonClick([this, &page, editor, error](auto&&, ContentDialogButtonClickEventArgs const& args) {
        try {
            auto source = text(editor.Text());
            page.draft = merge_defaults(page.defaults, settings_from_yaml(source, page.schema), true);
            page.yaml_text = std::move(source);
            page.notice = L"YAML draft updated. Apply to save.";
            render();
        } catch (const std::exception& failure) {
            error.Text(wide(failure.what()));
            args.Cancel(true);
        }
    });
    try { co_await dialog.ShowAsync(); }
    catch (const hresult_error& error) { page.notice = error.message(); refresh_status(); }
}

#ifdef WINDSTRAP_BUNDLER
Windows::Foundation::IAsyncAction preview_settings(FrameworkElement owner, Json module, IconElement icon) {
    auto display_name = label(module.at("name").get<std::string>());
    SettingsWindow preview(owner, std::move(module));
    StackPanel fields;
    fields.Spacing(6);
    preview.render_fields(fields);
    ScrollViewer scroll;
    scroll.MaxHeight(340);
    scroll.VerticalScrollBarVisibility(ScrollBarVisibility::Auto);
    scroll.Content(fields);
    set_accessible_name(scroll, L"Preview settings fields");
    ContentDialog dialog;
    dialog.XamlRoot(owner.XamlRoot());
    dialog.Title(box_value(L"Settings preview"));
    dialog.CloseButtonText(L"Close");
    Grid contents;
    RowDefinition header;
    header.Height({0, GridUnitType::Auto});
    contents.RowDefinitions().Append(header);
    contents.RowDefinitions().Append(RowDefinition());
    contents.RowSpacing(8);
    StackPanel identity;
    identity.Orientation(Orientation::Horizontal);
    identity.Spacing(8);
    identity.Children().Append(icon);
    auto caption = heading(display_name, 16);
    caption.VerticalAlignment(VerticalAlignment::Center);
    identity.Children().Append(caption);
    contents.Children().Append(identity);
    Grid::SetRow(scroll, 1);
    contents.Children().Append(scroll);
    dialog.Content(contents);
    co_await dialog.ShowAsync();
}
#else
void show_application() {
    static SettingsWindow application;
}
#endif
}  // namespace kit::ui
