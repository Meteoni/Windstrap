// SPDX-License-Identifier: GPL-3.0-only
#include "ui.hpp"
#include "window_state.hpp"
#include "engine_status.hpp"
#include "startup_task.hpp"
#include "../entries.hpp"
#include "../settings_model.hpp"
#include "../host_ipc.hpp"
#include "../worker_preferences.hpp"
#include <winrt/Microsoft.UI.Composition.h>
#include <winrt/Microsoft.UI.Input.h>
#include <winrt/Microsoft.UI.Xaml.Hosting.h>
#include <winrt/Windows.UI.Core.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <format>
#include <limits>
#include <map>
#include <numbers>
#include <optional>
#include <set>

namespace kit {
std::string settings_as_yaml(const Json&, unsigned depth = 0);
Json settings_from_yaml(std::string_view, const Json&);
}

namespace kit::ui {
struct FieldVisibility {
    FrameworkElement element;
    StackPanel group;
    Json show, hide, default_value;
    bool has_description;
};

struct ModulePage {
    Json definition, schema, defaults, draft, committed, collapsed;
    std::string yaml_text, committed_yaml;
    fs::path directory;
    std::string controller_state;
    std::wstring controller_detail, unreachable;
    bool enabled = true, own_process = false, injected = false;
    std::wstring notice;
    ULONGLONG saved_at = 0; // When the notice said that settings were saved.
    std::map<std::string, FieldVisibility> visibility;

    std::string id() const { return definition.at("id").get<std::string>(); }
    std::wstring name() const { return wide(definition.at("name").get<std::string>()); }
    bool changed() const { return settings_snapshot(draft) != committed || yaml_text != committed_yaml; }

    void commit() {
        Json flat = Json::object();
        auto snapshot = settings_snapshot(draft);
        flatten_values(snapshot, flat);
        // Keep the structured editor state and the flattened values that mods read in one atomic file.
        save_json(directory / L"settings.json", {{"version", 1}, {"sparse", true},
            {"values", flat}, {"draft", snapshot}, {"yaml", yaml_text}});
        committed = std::move(snapshot);
        committed_yaml = yaml_text;
    }
};

// The app's own icon, drawn at the size it is shown in.
static Media::ImageSource app_icon(int size) {
    auto icon = static_cast<HICON>(LoadImageW(GetModuleHandleW(nullptr), MAKEINTRESOURCEW(101), IMAGE_ICON, size, size, 0));
    if (!icon) return nullptr;
    BITMAPINFO info{{sizeof(BITMAPINFOHEADER), size, -size, 1, 32, BI_RGB}};
    void* pixels = nullptr;
    auto dc = CreateCompatibleDC(nullptr);
    auto bitmap = CreateDIBSection(dc, &info, DIB_RGB_COLORS, &pixels, nullptr, 0);
    Media::Imaging::WriteableBitmap image{nullptr};
    if (bitmap) {
        auto previous = SelectObject(dc, bitmap);
        if (DrawIconEx(dc, 0, 0, icon, size, size, 0, nullptr, DI_NORMAL)) {
            GdiFlush();
            image = Media::Imaging::WriteableBitmap(size, size);
            memcpy(image.PixelBuffer().data(), pixels, size_t(size) * size * 4);
        }
        SelectObject(dc, previous);
        DeleteObject(bitmap);
    }
    DeleteDC(dc);
    DestroyIcon(icon);
    return image;
}



// Show a picture that fades away downwards, like the Home pages of Rebound's Control Panel and the WinUI Gallery.
static fire_and_forget show_backdrop(Border host, fs::path path, std::function<void()> failed) {
    try {
        auto file = co_await Windows::Storage::StorageFile::GetFileFromPathAsync(path.make_preferred().wstring());
        auto stream = co_await file.OpenReadAsync();
        // The surface below stays silent about a file it can't read.
        Media::Imaging::BitmapImage probe;
        probe.DecodePixelHeight(1);
        co_await probe.SetSourceAsync(stream.CloneStream());
        auto compositor = Hosting::ElementCompositionPreview::GetElementVisual(host).Compositor();
        auto surface = Media::LoadedImageSurface::StartLoadFromStream(stream, {1920, 1920});
        auto picture = compositor.CreateSurfaceBrush(surface);
        picture.Stretch(Microsoft::UI::Composition::CompositionStretch::UniformToFill);

        // Only the height of the mask matters, so it can be stretched to any width.
        const float height = static_cast<float>(host.Height()), fade = 180;
        auto gradient = compositor.CreateLinearGradientBrush();
        gradient.StartPoint({0, 0});
        gradient.EndPoint({0, 1});
        constexpr int steps = 20;
        for (int step = 0; step <= steps; ++step) {
            const float position = static_cast<float>(step) / steps;
            const auto alpha = static_cast<uint8_t>(std::lround(255 * (1 + std::cos(std::numbers::pi * position)) / 2));
            gradient.ColorStops().Append(compositor.CreateColorGradientStop(1 - fade * (1 - position) / height, {alpha, 0, 0, 0}));
        }
        auto shape = compositor.CreateSpriteVisual();
        shape.Size({16, height});
        shape.Brush(gradient);
        auto shape_surface = compositor.CreateVisualSurface();
        shape_surface.SourceVisual(shape);
        shape_surface.SourceSize(shape.Size());
        auto shape_brush = compositor.CreateSurfaceBrush(shape_surface);
        shape_brush.Stretch(Microsoft::UI::Composition::CompositionStretch::Fill);
        auto masked = compositor.CreateMaskBrush();
        masked.Source(picture);
        masked.Mask(shape_brush);

        auto visual = compositor.CreateSpriteVisual();
        visual.RelativeSizeAdjustment({1, 1});
        visual.Opacity(0);
        visual.Brush(masked);
        Hosting::ElementCompositionPreview::SetElementChildVisual(host, visual);
        surface.LoadCompleted([compositor, visual](auto&&, Media::LoadedImageSourceLoadCompletedEventArgs const& event) {
            if (event.Status() != Media::LoadedImageSourceLoadStatus::Success) return;
            auto appear = compositor.CreateScalarKeyFrameAnimation();
            appear.InsertKeyFrame(1, 0.5f);
            appear.Duration(std::chrono::milliseconds(300));
            visual.StartAnimation(L"Opacity", appear);
        });
        co_return;
    } catch (const hresult_error&) {} // The picture is only decoration.
    failed();
}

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
    std::vector<Entry> entries;
    std::optional<size_t> current; // The entry on screen, or nothing for Home.
    bool advanced = false;
    std::wstring notice; // About the entry as a whole. Modules keep their own.
    struct HomeCard { ToggleSwitch enabled; TextBlock status; };
    std::vector<HomeCard> home_cards;
    std::map<std::wstring, EngineStatus> engine_status;
    bool engine_paused = false;
    bool rendering = false;
    bool preview = false;
    bool has_backdrop = false;
    bool closing = false;
    bool remember_pane = false;
    Microsoft::UI::Dispatching::DispatcherQueueTimer timer{nullptr};

    SettingsWindow() : window(), catalog(load_json(root / L"resources/app-catalog.json")) {
        if (catalog.value("version", 0) != 1 || catalog.at("modules").empty()) throw std::runtime_error("Invalid app catalog");
        entries = app_entries(catalog);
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
            page.own_process = module.at("ownProcess").get<bool>();
            page.injected = loads_into_programs(module);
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
        const bool has_module_navigation = entries.size() > 1;
        navigation.IsPaneVisible(has_module_navigation);
        navigation.IsPaneToggleButtonVisible(has_module_navigation);
        if (has_module_navigation) {
            // Keep controls near their labels on wide windows. A single module gets the full width.
            for (auto part : {L"Header", L"Paused", L"Views", L"Fields", L"Footer"}) named<FrameworkElement>(view, part).MaxWidth(1000);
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
            show_startup();
            navigation.RegisterPropertyChangedCallback(NavigationView::IsPaneOpenProperty(), [this](auto const& sender, auto&&) {
                auto nav = sender.template as<NavigationView>();
                if (remember_pane && nav.IsPaneVisible() && nav.DisplayMode() == NavigationViewDisplayMode::Expanded &&
                    nav.ActualWidth() >= nav.ExpandedModeThresholdWidth()) {
                    window_layout.values["paneOpen"] = nav.IsPaneOpen();
                    window_layout.save();
                }
            });
            auto add_item = [&](const hstring& name, const std::string& code, const std::string& image) {
                NavigationViewItem item;
                TextBlock caption;
                caption.Text(name);
                caption.TextTrimming(TextTrimming::CharacterEllipsis);
                item.Content(caption);
                item.Icon(sidebar_icon(code));
                if (!image.empty()) {
                    item.Loaded([image = root / wide(image)](auto const& sender, auto&&) -> fire_and_forget {
                        auto target = sender.template as<NavigationViewItem>();
                        if (target.Icon().try_as<ImageIcon>()) co_return;
                        try { target.Icon(sidebar_icon({}, (co_await load_module_icon(image)).Source())); }
                        catch (const hresult_error&) {} // Keep the default glyph if the bundled image is unavailable.
                    });
                }
                set_accessible_name(item, name);
                ToolTipService::SetToolTip(item, box_value(name));
                navigation.MenuItems().Append(item);
            };
            add_item(L"Home", "\xEE\xA0\x8F", "");
            for (const auto& entry : entries) add_item(label(entry.name), entry.glyph, entry.icon);
            navigation.SelectedItem(navigation.MenuItems().GetAt(0));
            navigation.SelectionChanged([this](NavigationView const& navigation, NavigationViewSelectionChangedEventArgs const& event) {
                uint32_t index;
                if (!navigation.MenuItems().IndexOf(event.SelectedItem(), index)) return;
                go_to(index ? std::optional<size_t>(index - 1) : std::nullopt);
            });
        } else current = 0;
        if (has_module_navigation) {
            named<Image>(view, L"AppIcon").Source(app_icon(MulDiv(44, GetDpiForWindow(handle), 96)));
            const auto backdrop = catalog.value("backdrop", "");
            const auto picture = backdrop.empty() ? fs::path() : backdrop == "wallpaper" ? desktop_wallpaper() : root / wide(backdrop);
            HIGHCONTRASTW contrast{sizeof(contrast)};
            const bool plain = SystemParametersInfoW(SPI_GETHIGHCONTRAST, sizeof(contrast), &contrast, 0) && (contrast.dwFlags & HCF_HIGHCONTRASTON);
            std::error_code ignored;
            has_backdrop = !plain && fs::is_regular_file(picture, ignored); // The desktop can be a plain color.
            if (has_backdrop) show_backdrop(named<Border>(view, L"Backdrop"), picture, [this] {
                has_backdrop = false;
                if (!current) render();
            });
        }
        named<ToggleSwitch>(view, L"EntryEnabled").Toggled([this](auto const& sender, auto&&) {
            if (current) set_enabled(entries[*current], sender.template as<ToggleSwitch>().IsOn());
        });
        named<Button>(view, L"Resume").Click([this](auto&&, auto&&) { ask_host(host, HostAction::resume_engine); poll(); });
        named<SelectorBar>(view, L"Views").SelectionChanged([this](SelectorBar const& bar, auto&&) {
            const bool wanted = bar.Items().GetAt(1).IsSelected();
            if (advanced == wanted) return;
            notice.clear();
            advanced = wanted;
            render();
        });
        named<Button>(view, L"Restore").Click([this](auto&&, auto&&) {
            for (auto index : entries[*current].modules) {
                pages[index].draft = pages[index].defaults;
                pages[index].yaml_text.clear();
                pages[index].notice = L"Defaults loaded. Apply to save.";
            }
            render();
        });
        named<Button>(view, L"Apply").Click([this](auto&&, auto&&) {
            notice.clear();
            for (auto index : entries[*current].modules) if (pages[index].changed()) apply(pages[index]);
        });
        auto quit_item = named<NavigationViewItem>(view, L"Quit");
        const auto quit_caption = L"Quit " + wide(catalog.at("name").get<std::string>());
        quit_item.Content(box_value(quit_caption));
        ToolTipService::SetToolTip(quit_item, box_value(quit_caption));
        navigation.ItemInvoked([this, quit_item](auto&&, NavigationViewItemInvokedEventArgs const& event) {
            if (event.InvokedItemContainer() == quit_item) quit();
            else if (event.InvokedItemContainer() == named<NavigationViewItem>(view, L"Startup")) open_startup_menu();
        });
        // The host names the module whose page was asked for.
        auto page = wcsstr(GetCommandLineW(), L"--page ");
        if (!page || !open_module(wcstoul(page + 7, nullptr, 10))) render();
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
            reinterpret_cast<SettingsWindow*>(data)->open_module(static_cast<uint32_t>(w));
            return 0;
        }
        if (message == WM_CLOSE && reinterpret_cast<SettingsWindow*>(data)->unsaved()) {
            reinterpret_cast<SettingsWindow*>(data)->close_unsaved();
            return 0;
        }
        reinterpret_cast<SettingsWindow*>(data)->window_layout.on_message(hwnd, message, w);
        return DefSubclassProc(hwnd, message, w, l);
    }

    void poll() {
        for (auto& page : pages) {
            // Go back to the live status after a moment.
            if (page.saved_at && GetTickCount64() - page.saved_at > 4000) {
                page.saved_at = 0;
                if (page.notice.starts_with(L"Settings saved.")) page.notice.clear();
            }
            try {
                auto controller = load_json(page.directory / L"controller.json");
                auto state = controller.value("state", "");
                const bool enabled = controller.value("enabled", true);
                page.controller_detail = wide(controller.value("detail", ""));
                if ((state != page.controller_state || enabled != page.enabled) && state == "stopped") {
                    page.notice = !page.controller_detail.empty() ? page.controller_detail : enabled ? L"Module stopped." : L"";
                } else if (state != page.controller_state && (state == "stopping" || state == "running")) {
                    page.notice.clear();
                }
                page.enabled = enabled;
                page.controller_state = std::move(state);
            } catch (const std::exception&) {}
        }
        DWORD pid = 0;
        GetWindowThreadProcessId(host, &pid);
        engine_status = read_engine_status(state, pid);
        for (auto& page : pages) {
            page.unreachable.clear();
            const auto found = engine_status.find(wide(page.id()));
            if (page.own_process || !page.enabled || (found != engine_status.end() && found->second.processes)) continue;
            const auto preferences = read_worker_preferences(page.directory);
            const auto targets = page.definition.at("targets").get<std::vector<std::string>>();
            if (targets.empty() && preferences.value("include", Json::array()).empty()) page.unreachable = L"No target processes";
            if (targets.empty() || preferences.value("customOnly", false)) continue;
            page.unreachable = unreachable_target(targets, page.definition.at("libraries").contains("arm64"));
        }
        try { engine_paused = load_json(state / L"host.json").value("enginePaused", false); }
        catch (const std::exception&) {}
        refresh_status();
    }

    bool unsaved() const { return !closing && std::ranges::any_of(pages, [](const ModulePage& page) { return page.changed(); }); }
    fire_and_forget close_unsaved() {
        if (IsIconic(handle)) ShowWindow(handle, SW_RESTORE);
        if (!co_await confirm(view.XamlRoot(), L"Unsaved settings", L"You have unsaved settings changes. Are you sure you want to discard them?",
            L"Discard changes", L"Keep editing")) co_return;
        closing = true;
        PostMessageW(handle, WM_CLOSE, 0, 0);
    }
    fire_and_forget quit() {
        const auto name = catalog.at("name").get<std::string>();
        const bool discard = unsaved();
        if (!co_await confirm(view.XamlRoot(), label("Quit " + name + "?"), discard ? L"You have unsaved settings changes." : L"",
            L"Quit", L"Cancel", discard ? ContentDialogButton::Close : ContentDialogButton::Primary)) co_return;
        window_layout.on_message(handle, WM_CLOSE, 0);
        if (!ask_host(host, HostAction::quit)) {
            MessageBoxW(handle, L"The app did not respond.", label(name).c_str(), MB_ICONERROR);
            co_return;
        }
        closing = true;
        window.Close();
    }
    // Show the module with this key. Returns false when no module has it.
    bool open_module(uint32_t key) {
        for (size_t entry = 0; entry < entries.size(); ++entry) for (auto index : entries[entry].modules) {
            if (module_key(wide(pages[index].id())) == key) { go_to(entry, true); return true; }
        }
        return false;
    }
    void go_to(std::optional<size_t> entry, bool force = false) {
        if (current == entry && !force) return;
        current = entry;
        advanced = false;
        notice.clear();
        named<SelectorBar>(view, L"Views").Items().GetAt(0).IsSelected(true);
        auto navigation = view.as<NavigationView>();
        if (entries.size() > 1) navigation.SelectedItem(navigation.MenuItems().GetAt(entry ? static_cast<uint32_t>(*entry + 1) : 0));
        render();
        named<ScrollViewer>(view, L"SettingsScroll").ChangeView(nullptr, 0.0, nullptr, true);
    }
    bool enabled(const Entry& entry) const {
        return std::ranges::any_of(entry.modules, [&](size_t index) { return pages[index].enabled; });
    }
    void set_enabled(ModulePage& page, bool on) {
        if (page.enabled == on) return;
        if (!ask_host(host, on ? HostAction::enable : HostAction::disable, page.id())) {
            page.notice = L"Could not change whether the module is enabled.";
        }
    }
    void set_enabled(const Entry& entry, bool on) {
        if (enabled(entry) == on) return; // The switch only caught up with the app's state.
        for (auto index : entry.modules) set_enabled(pages[index], on);
        poll();
    }
    std::pair<std::wstring, bool> module_status(const ModulePage& page) const;
    std::pair<std::wstring, bool> entry_status(const Entry& entry) const;

    void refresh_status();
    void refresh_header();
    void apply(ModulePage& page);
    fire_and_forget edit_yaml(ModulePage& page);
    void render();
    void render_home(StackPanel panel);
    struct StartupMode { Startup mode; std::wstring title; };
    StartupTask startup_task() const { return {root.parent_path() / (wide(catalog.at("name").get<std::string>()) + L".exe"), state}; }
    std::vector<StartupMode> startup_modes() const;
    int32_t startup_mode() const;
    void set_startup(Startup mode);
    void show_startup();
    void open_startup_menu();
    void render_advanced(const Entry& entry, StackPanel panel);
    void render_fields(ModulePage& page, StackPanel panel);
    void refresh_visibility(ModulePage& page);
    UIElement field(ModulePage& page, const Json& schema, Json& value, const Json& defaults, const std::string& path,
        const std::string& declaration, bool repeat_item = false);
    FrameworkElement grouping(ModulePage& page, std::string path, std::wstring_view title, StackPanel contents, bool initially_collapsed);
};

FrameworkElement SettingsWindow::grouping(ModulePage& module, std::string path, std::wstring_view title, StackPanel contents, bool initially_collapsed) {
    Expander section;
    section.Header(box_value(hstring(title)));
    section.Content(contents);
    section.HorizontalAlignment(HorizontalAlignment::Stretch);
    section.HorizontalContentAlignment(HorizontalAlignment::Stretch);
    auto page = &module;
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

void SettingsWindow::refresh_visibility(ModulePage& page) {
    auto& visibility = page.visibility;
    Json flat = Json::object();
    flatten_values(page.draft, flat);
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

UIElement SettingsWindow::field(ModulePage& page, const Json& schema, Json& value, const Json& defaults, const std::string& path,
    const std::string& declaration, bool repeat_item) {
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
            detail.Foreground(theme_brush(L"TextFillColorSecondaryBrush"));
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
            group.Children().Append(field(page, child, value.at(key), defaults.at(key), path + '.' + key, declaration + '.' + key));
        }
        element = grouping(page, path, title, group, false);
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
            row.Children().Append(field(page, item, value[index], fallback, path + '[' + std::to_string(index) + ']', declaration, true));
            Button options;
            options.Content(glyph("\xEE\x9C\x92"));
            set_accessible_name(options, L"Item " + std::to_wstring(index + 1) + L" actions");
            options.Margin({6, 0, 0, 0});
            MenuFlyout menu;
            for (int direction : {-1, 0, 1}) {
                MenuFlyoutItem action;
                action.Text(direction < 0 ? L"Move up" : direction > 0 ? L"Move down" : L"Remove");
                action.IsEnabled(direction == 0 || (direction < 0 ? index > 0 : index + 1 < value.size()));
                action.Click([this, &page, &value, index, direction](auto&&, auto&&) {
                    if (!direction) value.erase(value.begin() + index);
                    else std::swap(value[index], value[direction < 0 ? index - 1 : index + 1]);
                    page.yaml_text.clear();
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
        list_actions.Children().Append(button(L"Clear list", [this, &page, &value] {
            value = Json::array(); page.yaml_text.clear(); render();
        }));
        if (!preview) list.Children().Append(list_actions);
        element = grouping(page, path, title, list, true);
    } else {
        FrameworkElement editor{nullptr};
        auto commit = [this, &page, &value](Json next) {
            if (rendering || next == value) return;
            value = std::move(next);
            page.notice.clear();
            page.yaml_text.clear();
            refresh_visibility(page);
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
            auto update_options = [this, &page, schema, &value, declaration](const ComboBox& combo) {
                Json options = Json::object();
                for (const auto& option : schema.value("options", Json::array())) {
                    for (const auto& [key, label] : option.items()) options[key] = label;
                }
                if (schema.value("dynamicSelect", false)) {
                    const auto prefix = "::wh_select_option::" + declaration + "::";
                    std::vector<wchar_t> stored(65536);
                    GetPrivateProfileSectionW(L"LocalStorage", stored.data(), static_cast<DWORD>(stored.size()),
                        (state / L"engine/ModsWritable" / (wide(page.id()) + L".ini")).c_str());
                    for (auto line = stored.data(); *line; line += wcslen(line) + 1) {
                        std::wstring_view text(line);
                        auto split = text.find(L'=');
                        if (split == text.npos || !text.starts_with(wide(prefix))) continue;
                        options[utf8(text.substr(prefix.size(), split - prefix.size()))] = utf8(text.substr(split + 1));
                    }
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
            manual.Click([this, &page, commit, control, &value, modifiers, names, key_name](auto&&, auto&&) -> fire_and_forget {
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
                catch (const hresult_error& error) { page.notice = error.message(); refresh_status(); }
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
                auto choose = button(L"Browse…", [this, &page, control, format] {
                    try {
                        auto paths = pick(handle, format == "folderPath", false);
                        if (!paths.empty()) control.Text(paths.front().wstring());
                    } catch (const hresult_error& error) { page.notice = error.message(); refresh_status(); }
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
        reset.Click([this, &page, &value, defaults](auto&&, auto&&) { value = defaults; page.yaml_text.clear(); render(); });
        reset_menu.Items().Append(reset);
        if (!preview) row.ContextFlyout(reset_menu);
        element = row;
    }

    page.visibility.emplace(path, FieldVisibility{element, group, schema.value("showIf", Json::object()),
        schema.value("hideIf", Json::object()), defaults.is_structured() ? Json() : defaults, !description.empty()});
    return element;
}

std::pair<std::wstring, bool> SettingsWindow::module_status(const ModulePage& page) const {
    if (page.controller_state == "stopping") return {L"Stopping…", false};
    if (!page.enabled) return {L"Off", false};
    if (page.injected && engine_paused) return {L"Paused", true};
    if (page.controller_state == "stopped") return {page.controller_detail.empty() ? L"Stopped" : page.controller_detail, true};
    auto found = engine_status.find(wide(page.id()));
    if (found != engine_status.end() && !found->second.task.empty()) return {found->second.task, false};
    if (page.own_process) return {page.controller_state == "running" ? L"Running" : L"Starting…", false};
    if (found != engine_status.end()) {
        const auto& status = found->second;
        const auto where = status.images.size() == 1 ? *status.images.begin() : std::to_wstring(status.images.size()) + L" programs";
        if (status.processes == 1) return {L"Running in " + where, false};
        if (status.processes) return {L"Running in " + where + L" (" + std::to_wstring(status.processes) + L" processes)", false};
    }
    if (!page.unreachable.empty()) return {page.unreachable, true};
    auto targets = page.definition.at("targets").get<std::vector<std::string>>();
    return {L"Waiting for " + (targets.size() == 1 && targets[0].find('*') == std::string::npos ? wide(targets[0]) : L"its programs"), false};
}

// Report the first problem, or how the members are doing as a whole.
std::pair<std::wstring, bool> SettingsWindow::entry_status(const Entry& entry) const {
    if (entry.modules.size() == 1) return module_status(pages[entry.modules.front()]);
    size_t on = 0;
    std::wstring busy;
    for (auto index : entry.modules) {
        const auto& page = pages[index];
        auto [text, problem] = module_status(page);
        if (problem) return {page.name() + L": " + text, true};
        on += page.enabled;
        if (page.enabled && !text.starts_with(L"Running")) busy = page.name() + L": " + text;
    }
    if (!on) return {L"Off", false};
    if (!busy.empty()) return {busy, false};
    if (on < entry.modules.size()) return {std::to_wstring(on) + L" of " + std::to_wstring(entry.modules.size()) + L" modules on", false};
    return {L"Running", false};
}

void SettingsWindow::refresh_status() {
    if (preview) return;
    named<InfoBar>(view, L"Paused").IsOpen(engine_paused);
    auto stopping = [&](const Entry& entry) {
        return std::ranges::any_of(entry.modules, [&](size_t index) { return pages[index].controller_state == "stopping"; });
    };
    auto show = [&](const Entry& entry, ToggleSwitch const& control) {
        control.IsOn(enabled(entry));
        control.IsEnabled(!stopping(entry));
    };
    auto message = named<TextBlock>(view, L"Status");
    if (!current) {
        for (size_t index = 0; index < home_cards.size(); ++index) {
            show(entries[index], home_cards[index].enabled);
            auto [text, problem] = entry_status(entries[index]);
            auto status = home_cards[index].status;
            if (status.Text() == text) continue;
            status.Text(text);
            status.Foreground(theme_brush(problem ? L"SystemFillColorCriticalBrush" : L"TextFillColorSecondaryBrush"));
            ToolTipService::SetToolTip(status, box_value(text));
        }
        return;
    }
    const auto& entry = entries[*current];
    show(entry, named<ToggleSwitch>(view, L"EntryEnabled"));
    const bool changed = std::ranges::any_of(entry.modules, [&](size_t index) { return pages[index].changed(); });
    auto apply_button = named<Button>(view, L"Apply");
    apply_button.IsEnabled(changed);
    apply_button.Visibility(changed || !advanced ? Visibility::Visible : Visibility::Collapsed);
    if (!notice.empty()) { message.Text(notice); return; }
    for (auto index : entry.modules) if (const auto& page = pages[index]; !page.notice.empty()) {
        message.Text(entry.modules.size() > 1 ? page.name() + L": " + page.notice : page.notice);
        return;
    }
    message.Text(changed ? L"Unsaved changes" : entry_status(entry).first);
}

void SettingsWindow::refresh_header() {
    const auto shown = [](bool visible) { return visible ? Visibility::Visible : Visibility::Collapsed; };
    named<TextBlock>(view, L"ModuleTitle").Text(label(current ? entries[*current].name : catalog.at("name").get<std::string>()));
    for (auto name : {L"EntryEnabled", L"Views", L"Footer"}) named<UIElement>(view, name).Visibility(shown(current.has_value()));
    named<Button>(view, L"Restore").Visibility(shown(!advanced));
    // Home introduces the app, so its name is larger and sits on the picture.
    for (auto name : {L"AppIcon", L"Backdrop"}) named<UIElement>(view, name).Visibility(shown(!current && (has_backdrop || name[0] == L'A')));
    named<TextBlock>(view, L"ModuleTitle").FontSize(current ? 26 : 32);
    auto header = named<Grid>(view, L"Header");
    header.Padding({0, current ? 0.0 : has_backdrop ? 56.0 : 6.0, 0, current ? 0.0 : 10.0});
    if (current) set_accessible_name(named<ToggleSwitch>(view, L"EntryEnabled"), L"Turn on " + wide(entries[*current].name));
}

void SettingsWindow::render() {
    refresh_header();
    auto panel = named<StackPanel>(view, L"Fields");
    panel.Children().Clear();
    home_cards.clear();
    if (!current) render_home(panel);
    else if (advanced) render_advanced(entries[*current], panel);
    else {
        const auto& modules = entries[*current].modules;
        for (auto index : modules) {
            auto& page = pages[index];
            if (modules.size() > 1) {
                StackPanel title;
                title.Orientation(Orientation::Horizontal);
                title.Spacing(9);
                title.Margin({1, index == modules.front() ? 2.0 : 16.0, 0, 2});
                ContentPresenter icon;
                icon.Content(sidebar_icon(page.definition.at("glyph").get<std::string>()));
                icon.VerticalAlignment(VerticalAlignment::Center);
                if (auto image = page.definition.value("icon", ""); !image.empty()) show_image(icon, root / wide(image));
                title.Children().Append(icon);
                title.Children().Append(heading(page.name(), 20));
                panel.Children().Append(title);
            }
            StackPanel section;
            section.Spacing(6);
            render_fields(page, section);
            panel.Children().Append(section);
        }
    }
    refresh_status();
}

void SettingsWindow::render_home(StackPanel panel) {
    Grid cards;
    cards.ColumnSpacing(8);
    cards.RowSpacing(8);
    for (size_t index = 0; index < entries.size(); ++index) {
        const auto& entry = entries[index];
        Grid contents;
        contents.RowSpacing(6);
        for (auto unit : {GridUnitType::Auto, GridUnitType::Star, GridUnitType::Auto}) {
            RowDefinition row;
            row.Height({1, unit});
            contents.RowDefinitions().Append(row);
        }
        auto columns = [](Grid const& grid, std::initializer_list<GridUnitType> units) {
            for (auto unit : units) {
                ColumnDefinition column;
                column.Width({1, unit});
                grid.ColumnDefinitions().Append(column);
            }
            grid.ColumnSpacing(9);
        };
        Grid title;
        columns(title, {GridUnitType::Auto, GridUnitType::Star});
        ContentPresenter icon;
        icon.Content(sidebar_icon(entry.glyph));
        icon.VerticalAlignment(VerticalAlignment::Center);
        if (!entry.icon.empty()) show_image(icon, root / wide(entry.icon));
        auto name = heading(wide(entry.name), 15);
        name.TextWrapping(TextWrapping::NoWrap);
        name.TextTrimming(TextTrimming::CharacterEllipsis);
        name.VerticalAlignment(VerticalAlignment::Center);
        ToolTipService::SetToolTip(name, box_value(label(entry.name)));
        ToggleSwitch enabled;
        enabled.OnContent(nullptr);
        enabled.OffContent(nullptr);
        enabled.MinWidth(0);
        enabled.IsOn(this->enabled(entry));
        set_accessible_name(enabled, L"Turn on " + wide(entry.name));
        enabled.Toggled([this, index](auto const& sender, auto&&) {
            set_enabled(entries[index], sender.template as<ToggleSwitch>().IsOn());
        });
        Grid::SetColumn(name, 1);
        title.Children().Append(icon);
        title.Children().Append(name);
        auto status = paragraph(L"");
        status.FontSize(12);
        status.MaxLines(2);
        status.TextTrimming(TextTrimming::CharacterEllipsis);
        StackPanel top;
        top.Spacing(3);
        top.Children().Append(title);
        top.Children().Append(status);
        contents.Children().Append(top);

        auto about = wide(entry.description);
        if (about.empty() && entry.modules.size() > 1) {
            for (auto member : entry.modules) about += (about.empty() ? L"" : L" · ") + pages[member].name();
        }
        auto description = paragraph(about);
        description.FontSize(13);
        description.MaxLines(3);
        description.TextTrimming(TextTrimming::CharacterEllipsis);
        description.Foreground(theme_brush(L"TextFillColorSecondaryBrush"));
        if (!about.empty()) ToolTipService::SetToolTip(description, box_value(about));
        Grid::SetRow(description, 1);
        contents.Children().Append(description);

        Grid footer;
        columns(footer, {GridUnitType::Star, GridUnitType::Auto});
        footer.Margin({0, 8, 0, 0});
        auto open = button(L"Settings", [this, index] { go_to(index); });
        set_accessible_name(open, L"Open " + wide(entry.name));
        enabled.Margin({0, 0, -4, 0});
        Grid::SetColumn(enabled, 1);
        footer.Children().Append(open);
        footer.Children().Append(enabled);
        Grid::SetRow(footer, 2);
        contents.Children().Append(footer);
        home_cards.push_back({enabled, status});
        auto tile = card(contents, {14, 12, 14, 10});
        if (has_backdrop) tile.Background(theme_brush(L"AcrylicInAppFillColorDefaultBrush")); // Blur the picture behind the text.
        cards.Children().Append(tile);
    }
    // Fit as many columns as the width allows, with cards in a row sharing its height.
    auto arrange = [cards](double width) {
        const int count = static_cast<int>(cards.Children().Size());
        const int columns = std::clamp(static_cast<int>(width / 240), 1, 4);
        if (static_cast<int>(cards.ColumnDefinitions().Size()) == columns) return;
        cards.ColumnDefinitions().Clear();
        cards.RowDefinitions().Clear();
        for (int column = 0; column < columns; ++column) cards.ColumnDefinitions().Append(ColumnDefinition());
        for (int row = 0; row < (count + columns - 1) / columns; ++row) {
            RowDefinition definition;
            definition.Height({1, GridUnitType::Auto});
            definition.MinHeight(150);
            cards.RowDefinitions().Append(definition);
        }
        for (int index = 0; index < count; ++index) {
            auto child = cards.Children().GetAt(index).as<FrameworkElement>();
            Grid::SetRow(child, index / columns);
            Grid::SetColumn(child, index % columns);
        }
    };
    arrange(panel.ActualWidth());
    cards.SizeChanged([arrange](auto&&, SizeChangedEventArgs const& event) { arrange(event.NewSize().Width); });
    panel.Children().Append(cards);
}

std::vector<SettingsWindow::StartupMode> SettingsWindow::startup_modes() const {
    // Windows always runs an app that requires administrator privileges as administrator.
    if (catalog.value("administrator", false)) return {{Startup::off, L"Off"}, {Startup::administrator, L"On"}};
    return {{Startup::off, L"Off"}, {Startup::normal, L"Normal"}, {Startup::administrator, L"Administrator"}};
}

// The index of the current choice.
int32_t SettingsWindow::startup_mode() const {
    const auto modes = startup_modes();
    const auto current = std::ranges::find(modes, startup_task().current(), &StartupMode::mode);
    return current == modes.end() ? 0 : static_cast<int32_t>(current - modes.begin());
}

void SettingsWindow::set_startup(Startup mode) {
    try { startup_task().set(mode, handle); }
    catch (const hresult_error& error) {
        if (error.code() == HRESULT_FROM_WIN32(ERROR_CANCELLED)) return;
        MessageBoxW(handle, (L"Could not save this option. " + error.message()).c_str(), window.Title().c_str(), MB_ICONERROR);
    }
}

void SettingsWindow::show_startup() {
    const auto title = startup_modes()[startup_mode()].title;
    named<TextBlock>(view, L"StartupMode").Text(title);
    set_accessible_name(named<NavigationViewItem>(view, L"Startup"), L"Run at startup: " + title);
}

void SettingsWindow::open_startup_menu() {
    MenuFlyout menu;
    const auto modes = startup_modes();
    const auto current = startup_mode();
    for (int32_t index = 0; index < static_cast<int32_t>(modes.size()); ++index) {
        RadioMenuFlyoutItem choice;
        choice.Text(modes[index].title);
        choice.IsChecked(index == current);
        choice.Click([this, mode = modes[index].mode](auto&&, auto&&) {
            if (mode != startup_task().current()) set_startup(mode);
            show_startup();
        });
        menu.Items().Append(choice);
    }
    menu.Placement(Primitives::FlyoutPlacementMode::TopEdgeAlignedRight);
    menu.ShowAt(named<NavigationViewItem>(view, L"Startup"));
}

// Windhawk's Advanced tab for a mod. Combined modules share one set of options.
void SettingsWindow::render_advanced(const Entry& entry, StackPanel panel) {
    const bool combined = entry.modules.size() > 1;
    std::vector<ModulePage*> members, injected;
    for (auto index : entry.modules) {
        members.push_back(&pages[index]);
        if (pages[index].injected) injected.push_back(&pages[index]);
    }
    auto row = [&](std::wstring_view title, std::wstring_view detail, FrameworkElement const& control, FrameworkElement const& below = nullptr) {
        panel.Children().Append(setting_card(title, detail, control, below));
    };
    auto buttons = [](std::initializer_list<FrameworkElement> items) {
        StackPanel strip;
        strip.Orientation(Orientation::Horizontal);
        strip.Spacing(8);
        for (const auto& item : items) if (item) strip.Children().Append(item);
        return strip;
    };
    auto text_area = [](std::wstring_view name) {
        TextBox box;
        box.AcceptsReturn(true);
        box.IsSpellCheckEnabled(false);
        box.MinHeight(92);
        box.MaxHeight(220);
        ScrollViewer::SetVerticalScrollBarVisibility(box, ScrollBarVisibility::Auto);
        set_accessible_name(box, name);
        return box;
    };
    auto toggle = [](std::wstring_view name, bool on, auto changed) {
        ToggleSwitch control;
        control.OnContent(nullptr);
        control.OffContent(nullptr);
        control.MinWidth(0);
        control.Margin({0, 0, -12, 0}); // Line the switch up with other controls, which have no space for a caption.
        control.IsOn(on);
        control.Toggled([changed](auto const& sender, auto&&) { changed(sender.template as<ToggleSwitch>().IsOn()); });
        set_accessible_name(control, name);
        return control;
    };
    auto tell = [this](std::wstring text) { notice = std::move(text); refresh_status(); };
    auto about = [](const ModulePage& page) {
        const auto metadata = page.definition.value("metadata", Json::object());
        auto text = wide(page.id()) + L" · version " + wide(metadata.value("version", "1.0"));
        if (auto author = metadata.value("author", ""); !author.empty()) text += L" · by " + wide(author);
        return text;
    };
    auto restart = [&](ModulePage& page) {
        auto control = button(L"Restart", [this, &page, tell] {
            if (!ask_host(host, HostAction::restart, page.id())) tell(page.enabled ? L"Could not restart the module." : L"Turn the module on before restarting it.");
            else poll();
        });
        set_accessible_name(control, L"Restart " + page.name());
        return control;
    };
    auto show_log = [&](ModulePage& page) -> FrameworkElement {
        if (!page.own_process) return nullptr;
        auto control = button(L"Show log output", [this, &page, tell] {
            auto log = page.directory / L"worker.log";
            if (!fs::is_regular_file(log)) tell(L"There is no log yet. Turn on debug logging first.");
            else ShellExecuteW(handle, L"open", log.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
        });
        set_accessible_name(control, L"Show log output of " + page.name());
        return control;
    };

    auto settings_text = [&] {
        for (auto page : members) {
            auto box = text_area(L"Settings of " + page->name() + L" as JSON");
            box.FontFamily(Media::FontFamily(L"Consolas"));
            auto save = button(L"Save", [this, page, box, tell] {
                try {
                    const auto values = unflatten_values(Json::parse(text(box.Text())));
                    page->draft = merge_defaults(page->defaults, settings_from_yaml(values.dump(), page->schema), true);
                    page->yaml_text.clear();
                } catch (const Json::exception&) { return tell(L"Invalid JSON data"); }
                catch (const std::exception& error) { return tell(wide(error.what())); }
                notice.clear();
                apply(*page);
            });
            save.IsEnabled(false);
            box.TextChanged([save](auto const& sender, auto&&) { save.IsEnabled(!sender.template as<TextBox>().Text().empty()); });
            auto load = button(L"Load", [page, box] {
                Json flat = Json::object();
                flatten_values(settings_snapshot(page->draft), flat);
                box.Text(label(flat.dump(2)));
            });
            StackPanel editor;
            editor.Spacing(8);
            editor.Children().Append(box);
            editor.Children().Append(buttons({load, save, button(L"Edit as YAML…", [this, page] { edit_yaml(*page); })}));
            row(combined ? L"Mod settings: " + page->name() : L"Mod settings", L"Easily export or share your mod settings.", nullptr, editor);
        }
    };

    if (combined) {
        for (auto page : members) {
            auto enabled = toggle(L"Turn on " + page->name(), page->enabled, [this, page](bool on) { set_enabled(*page, on); poll(); });
            row(page->name(), about(*page), buttons({show_log(*page), restart(*page), enabled}));
        }
        settings_text();
        auto shared = heading(L"All modules", 18);
        shared.Margin({1, 10, 0, 0});
        panel.Children().Append(shared);
    }

    // Combined modules can still hold different values from before they were combined.
    const auto& sources = injected.empty() ? members : injected;
    std::vector<Json> preferences;
    for (auto page : sources) preferences.push_back(read_worker_preferences(page->directory));

    using Modes = std::vector<std::pair<std::string, std::wstring>>;
    const Modes modes{{"off", L"None"}, {"mod", L"Mod logs"}, {"detailed", L"Detailed debug logs"}};
    ComboBox logging;
    set_accessible_name(logging, L"Debug logging");
    for (const auto& [key, title] : modes) {
        logging.Items().Append(box_value(title));
        if (std::ranges::all_of(preferences, [&](const Json& saved) { return logging_mode(saved) == key; })) {
            logging.SelectedIndex(static_cast<int32_t>(logging.Items().Size() - 1));
        }
    }
    logging.SelectionChanged([this, members, modes, tell, injected = !injected.empty()](auto const& sender, auto&&) {
        const auto index = sender.template as<ComboBox>().SelectedIndex();
        if (index < 0) return;
        bool saved = true;
        for (auto page : members) saved &= ask_host(host, HostAction::logging, page->id() + ' ' + modes[index].first) != 0;
        tell(!saved ? L"Could not save this option."
            : injected && modes[index].first != "off" ? L"Saved. View the logs with a tool such as DebugView." : L"Saved.");
    });
    row(L"Debug logging", L"Can be useful for troubleshooting issues with the mod.", buttons({combined ? nullptr : show_log(*members.front()), logging}));

    if (!combined) settings_text();

    if (!injected.empty()) {
        auto save_option = [this, injected, tell](const char* key, Json value) {
            bool saved = true;
            for (auto page : injected) saved &= ask_host(host, HostAction::processes, page->id() + ' ' + Json{{key, value}}.dump()) != 0;
            tell(saved ? L"Saved." : L"Could not save this option.");
            return saved;
        };
        auto process_list = [&](std::wstring_view title, std::wstring_view detail, const char* key) {
            std::wstring initial;
            std::set<std::string> seen;
            for (const auto& saved : preferences) for (const auto& item : saved.value(key, std::vector<std::string>{})) {
                if (seen.insert(item).second) initial += (initial.empty() ? L"" : L"\r") + wide(item);
            }
            auto box = text_area(title);
            box.Text(initial);
            box.PlaceholderText(L"Process names/paths, one per line, for example:\nnotepad.exe\n%ProgramFiles%\\Notepad++\\notepad++.exe\nC:\\Windows\\system32\\*");
            auto warning = secondary(L"");
            warning.Foreground(theme_brush(L"SystemFillColorCautionBrush"));
            warning.Visibility(Visibility::Collapsed);
            auto last_saved = std::make_shared<hstring>(initial);
            Button save;
            save.Content(box_value(L"Save"));
            save.IsEnabled(false);
            auto commit = [box, save, last_saved, save_option, key] {
                if (!save.IsEnabled()) return;
                Json list = Json::array();
                std::wstring line;
                for (auto character : std::wstring(box.Text()) + L"\r") {
                    if (character != L'\r' && character != L'\n') {
                        if (std::wstring_view(L"\"/<>|").find(character) == std::wstring_view::npos) line += character;
                        continue;
                    }
                    if (const auto first = line.find_first_not_of(L" \t"); first != line.npos) {
                        list.push_back(utf8(line.substr(first, line.find_last_not_of(L" \t") - first + 1)));
                    }
                    line.clear();
                }
                if (!save_option(key, list)) return;
                std::wstring kept;
                for (const auto& item : list) kept += (kept.empty() ? L"" : L"\r") + wide(item.get<std::string>());
                *last_saved = kept;
                box.Text(kept);
                save.IsEnabled(false);
            };
            save.Click([commit](auto&&, auto&&) { commit(); });
            Input::KeyboardAccelerator shortcut;
            shortcut.Key(Windows::System::VirtualKey::S);
            shortcut.Modifiers(Windows::System::VirtualKeyModifiers::Control);
            shortcut.ScopeOwner(box);
            shortcut.Invoked([commit](auto&&, Input::KeyboardAcceleratorInvokedEventArgs const& event) { commit(); event.Handled(true); });
            save.KeyboardAccelerators().Append(shortcut);
            set_accessible_name(save, L"Save " + std::wstring(title));
            box.TextChanged([save, warning, last_saved](auto const& sender, auto&&) {
                const std::wstring value(sender.template as<TextBox>().Text());
                save.IsEnabled(value != *last_saved);
                std::wstring invalid;
                for (wchar_t character : std::wstring_view(L"\"/<>|")) if (value.find(character) != value.npos) invalid += (invalid.empty() ? L"" : L" ") + std::wstring(1, character);
                warning.Text(L"The process list contains invalid characters which will be stripped: " + invalid);
                warning.Visibility(invalid.empty() ? Visibility::Collapsed : Visibility::Visible);
            });
            StackPanel editor;
            editor.Spacing(8);
            editor.Children().Append(box);
            editor.Children().Append(warning);
            editor.Children().Append(save);
            row(title, detail, nullptr, editor);
        };
        auto option = [&](std::wstring_view title, std::wstring_view detail, const char* key) {
            const bool on = std::ranges::any_of(preferences, [&](const Json& saved) { return saved.value(key, false); });
            row(title, detail, toggle(title, on, [save_option, key](bool value) { save_option(key, value); }));
        };
        process_list(L"Custom process inclusion list", L"A custom list of additional executable file names/paths that the mod will target. "
            L"The list is added to the inclusion list that the mod author defined to determine which processes to target. "
            L"For each process, the mod is loaded if the executable file path matches one of the include entries and doesn't match any exclude entry.", "include");
        process_list(L"Custom process exclusion list", L"A custom list of additional executable file names/paths that the mod will exclude from targeting. "
            L"The list is added to the exclusion list that the mod author defined to determine which processes to target. "
            L"For each process, the mod is loaded if the executable file path matches one of the include entries and doesn't match any exclude entry.", "exclude");
        option(L"Ignore mod inclusion/exclusion lists", L"Ignore the mod's process inclusion/exclusion lists and use only the custom lists above.", "customOnly");
        option(L"Consider inclusion list patterns for critical system processes",
            L"By default, mods are only loaded in critical system processes if the process is included without patterns, e.g. critical.exe, not * or *.exe.", "criticalPatterns");
    }
    if (!combined) row(L"Restart module", {}, restart(*members.front()));
    if (entries.size() == 1) {
        ComboBox startup;
        set_accessible_name(startup, L"Run at startup");
        for (const auto& choice : startup_modes()) startup.Items().Append(box_value(choice.title));
        startup.SelectedIndex(startup_mode());
        startup.SelectionChanged([this](auto const& sender, auto&&) {
            auto control = sender.template as<ComboBox>();
            const auto index = control.SelectedIndex();
            if (index < 0 || index == startup_mode()) return;
            set_startup(startup_modes()[index].mode);
            control.SelectedIndex(startup_mode());
        });
        row(L"Run at startup", {}, startup);
        row(L"Quit " + wide(catalog.at("name").get<std::string>()), {}, button(L"Quit", [this] { quit(); }));
    }
    if (!combined) {
        auto identity = secondary(about(*members.front()));
        identity.FontSize(12);
        identity.IsTextSelectionEnabled(true);
        identity.Margin({3, 2, 0, 0});
        panel.Children().Append(identity);
    }
}
void SettingsWindow::render_fields(ModulePage& page, StackPanel panel) {
    rendering = true;
    page.visibility.clear();
    panel.Children().Clear();
    auto build_field = [&](const Json& schema) {
        auto key = schema.at("key").get<std::string>();
        return field(page, schema, page.draft.at(key), page.defaults.at(key), key, key);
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
                panel.Children().Append(grouping(page, "section:" + title + '/' + card_title, wide(card_title), fields, definition.value("collapsed", true)));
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
    refresh_visibility(page);
}

void SettingsWindow::apply(ModulePage& page) {
    try {
        page.commit();
        auto result = ask_host(host, HostAction::apply, page.id());
        page.notice = result == 5 ? L"Settings saved." : result == 2 ? L"Settings saved. The module is off."
            : result == 4 ? L"Settings saved, but the module could not use them. " + wide(load_json(page.directory / L"controller.json").value("detail", ""))
            : L"Settings saved, but the app did not respond.";
        page.saved_at = result == 5 || result == 2 ? GetTickCount64() : 0;
    } catch (const std::exception& error) { page.notice = L"Could not save settings. " + wide(error.what()); }
    refresh_status();
}

fire_and_forget SettingsWindow::edit_yaml(ModulePage& page) {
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
std::shared_ptr<void> preview_settings(StackPanel target, Json module) {
    auto preview = std::make_shared<SettingsWindow>(target, std::move(module));
    preview->render_fields(preview->pages.front(), target);
    return preview;
}
#else
void show_application() {
    static SettingsWindow application;
}
#endif
}  // namespace kit::ui
