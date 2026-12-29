// SPDX-License-Identifier: GPL-3.0-only
#include "ui.hpp"
#include "window_state.hpp"
#include "progress_window.hpp"
#include "startup_task.hpp"
#include "../settings_model.hpp"
#include "../worker_preferences.hpp"
#include <winrt/Microsoft.UI.Composition.h>
#include <winrt/Microsoft.UI.Input.h>
#include <winrt/Microsoft.UI.Xaml.Hosting.h>
#include <winrt/Windows.Globalization.NumberFormatting.h>
#include <winrt/Windows.UI.Core.h>
#include <algorithm>
#include <array>
#include <cmath>
#include <cstring>
#include <format>
#include <functional>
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
    std::wstring text; // What a search looks at.
};

// A titled part of a module's settings: a group of the mod, or a section that the author of the app arranged.
struct SettingsSection {
    std::string path;
    std::wstring title, summary;
    StackPanel contents;
    std::vector<std::string> keys; // The top-level settings in it.
    FrameworkElement shown{nullptr}; // The heading or link that stands for it.
    UIElement unsaved{nullptr};
};

// What just happened, which the status line shows instead of how the module is doing.
struct Notice {
    std::wstring text;
    bool failed = false;

    Notice() = default;
    template <std::convertible_to<std::wstring_view> Text>
    Notice(const Text& text, bool failed = false) : text(std::wstring_view(text)), failed(failed) {}
    void clear() { *this = Notice(); }
    Status status() const { return {failed ? Status::Kind::error : Status::Kind::none, text}; }
};

struct ModulePage : ModuleState {
    Json schema, defaults, draft, committed, collapsed;
    std::string yaml_text, committed_yaml;
    Notice notice;
    ULONGLONG saved_at = 0; // When the notice said that settings were saved.
    std::map<std::string, FieldVisibility> visibility;
    std::vector<std::pair<FrameworkElement, StackPanel>> containers; // Hidden while nothing in them is visible.
    std::vector<SettingsSection> sections;
    std::map<std::string, std::wstring> typed; // Unsaved text on the Advanced page or in a dialog, and the settings as text.
    bool damaged = false; // The saved settings can't be read.
    unsigned edition = 0; // Goes up when values in the draft move. Editors from before still get events, but point to where the values were.

    bool changed() const { return settings_snapshot(draft) != committed || yaml_text != committed_yaml; }
    bool can_apply() const { return damaged || changed() || typed.contains("yaml"); }
    void replace_draft(Json next) { draft = std::move(next); ++edition; }
    // The settings as text, without and with what was typed since.
    std::wstring saved_text() const {
        auto source = wide(yaml_text.empty() ? settings_as_yaml(settings_snapshot(draft)) : yaml_text);
        std::ranges::replace(source, L'\r', L'\n');
        return source;
    }
    std::wstring shown_text() const {
        const auto found = typed.find("yaml");
        return found == typed.end() ? saved_text() : found->second;
    }

    void commit() {
        Json flat = Json::object();
        auto snapshot = settings_snapshot(draft);
        flatten_values(snapshot, flat);
        // Keep the structured editor state and the flattened values that mods read in one atomic file.
        save_json(directory / L"settings.json", {{"version", 1}, {"sparse", true},
            {"values", flat}, {"draft", snapshot}, {"yaml", yaml_text}});
        committed = std::move(snapshot);
        committed_yaml = yaml_text;
        damaged = false;
    }
};

static bool any_visible(StackPanel const& panel, uint32_t from = 0) {
    const auto children = panel.Children();
    for (auto index = from; index < children.Size(); ++index) if (children.GetAt(index).Visibility() == Visibility::Visible) return true;
    return false;
}

static size_t count_settings(const Json& defaults) {
    if (!defaults.is_object()) return 1;
    size_t count = 0;
    for (const auto& value : defaults) count += count_settings(value);
    return count;
}

// An Expander that looks like a heading above its contents instead of a box around them.
static Style heading_style() {
    static const auto style = Markup::XamlReader::Load(LR"(
<Style xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml" TargetType="Expander">
  <Setter Property="IsTabStop" Value="False"/>
  <Setter Property="Template"><Setter.Value><ControlTemplate TargetType="Expander">
    <Grid RowSpacing="4">
      <Grid.RowDefinitions><RowDefinition Height="Auto"/><RowDefinition Height="Auto"/></Grid.RowDefinitions>
      <VisualStateManager.VisualStateGroups><VisualStateGroup x:Name="ExpandStates">
        <VisualState x:Name="ExpandDown"><VisualState.Setters><Setter Target="ExpanderContent.Visibility" Value="Visible"/></VisualState.Setters></VisualState>
        <VisualState x:Name="ExpandUp"><VisualState.Setters><Setter Target="ExpanderContent.Visibility" Value="Visible"/></VisualState.Setters></VisualState>
        <VisualState x:Name="CollapseUp"/>
        <VisualState x:Name="CollapseDown"/>
      </VisualStateGroup></VisualStateManager.VisualStateGroups>
      <ToggleButton x:Name="ExpanderHeader" AutomationProperties.AutomationId="ExpanderToggleButton" HorizontalAlignment="Left" Margin="-6,0,0,0" Content="{TemplateBinding Header}" FontSize="16" FontWeight="SemiBold"
                    AutomationProperties.HeadingLevel="Level2" IsChecked="{Binding IsExpanded, Mode=TwoWay, RelativeSource={RelativeSource TemplatedParent}}">
        <ToggleButton.Template><ControlTemplate TargetType="ToggleButton">
          <Grid x:Name="Root" Background="Transparent" CornerRadius="4" Padding="7,3,10,4" ColumnSpacing="9">
            <Grid.ColumnDefinitions><ColumnDefinition Width="Auto"/><ColumnDefinition Width="*"/></Grid.ColumnDefinitions>
            <VisualStateManager.VisualStateGroups><VisualStateGroup x:Name="CommonStates">
              <VisualState x:Name="Normal"/>
              <VisualState x:Name="PointerOver"><VisualState.Setters><Setter Target="Root.Background" Value="{ThemeResource SubtleFillColorSecondaryBrush}"/></VisualState.Setters></VisualState>
              <VisualState x:Name="Pressed"><VisualState.Setters><Setter Target="Root.Background" Value="{ThemeResource SubtleFillColorTertiaryBrush}"/></VisualState.Setters></VisualState>
              <VisualState x:Name="Checked"><VisualState.Setters><Setter Target="Chevron.Glyph" Value="&#xE70D;"/></VisualState.Setters></VisualState>
              <VisualState x:Name="CheckedPointerOver"><VisualState.Setters><Setter Target="Chevron.Glyph" Value="&#xE70D;"/><Setter Target="Root.Background" Value="{ThemeResource SubtleFillColorSecondaryBrush}"/></VisualState.Setters></VisualState>
              <VisualState x:Name="CheckedPressed"><VisualState.Setters><Setter Target="Chevron.Glyph" Value="&#xE70D;"/><Setter Target="Root.Background" Value="{ThemeResource SubtleFillColorTertiaryBrush}"/></VisualState.Setters></VisualState>
            </VisualStateGroup></VisualStateManager.VisualStateGroups>
            <FontIcon x:Name="Chevron" Glyph="&#xE76C;" FontSize="12" Foreground="{ThemeResource TextFillColorSecondaryBrush}"/>
            <ContentPresenter Grid.Column="1" Content="{TemplateBinding Content}" FontSize="{TemplateBinding FontSize}" FontWeight="{TemplateBinding FontWeight}" TextWrapping="Wrap"/>
          </Grid>
        </ControlTemplate></ToggleButton.Template>
      </ToggleButton>
      <Border x:Name="ExpanderContentClip" Grid.Row="1">
        <Border x:Name="ExpanderContent" Visibility="Collapsed">
          <ContentPresenter Content="{TemplateBinding Content}" HorizontalContentAlignment="Stretch"/>
        </Border>
      </Border>
    </Grid>
  </ControlTemplate></Setter.Value></Setter>
</Style>)").as<Style>();
    return style;
}

// Show a picture that fades away downwards, like the Home pages of Rebound's Control Panel and the WinUI Gallery.
static fire_and_forget show_backdrop(Border host, std::vector<fs::path> pictures, std::function<void()> failed) {
    try {
        auto stream = co_await open_picture(std::move(pictures));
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
    fs::path root = executable_directory().parent_path();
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
    bool textual = false; // Settings are shown as text instead of a form.
    std::vector<std::pair<ModulePage*, TextBox>> editors; // Of settings as text.
    std::optional<std::pair<size_t, std::string>> section; // The module and path of the section that has the page to itself.
    double overview_offset = 0; // Where the page that links to it was scrolled to.
    std::wstring query; // What the search box says.
    std::vector<std::pair<size_t, StackPanel>> results; // The modules on the page while searching.
    TextBlock no_results{nullptr};
    Notice notice; // About the entry as a whole. Modules keep their own.
    ULONGLONG told_at = 0; // When the notice said that something worked.
    std::optional<StatusLine> footer;
    struct HomeCard { ToggleSwitch enabled; StatusLine status; };
    std::vector<HomeCard> home_cards;
    std::vector<std::pair<ModulePage*, ToggleSwitch>> member_switches; // Of a combined entry, on its Advanced page.
    std::map<std::wstring, EngineStatus> engine_status;
    bool engine_paused = false;
    bool rendering = false;
    bool preview = false;
    bool has_backdrop = false;
    bool closing = false;
    ContentDialog open_dialog{nullptr};
    std::function<Windows::Foundation::IAsyncAction()> question; // What to ask in place of the open dialog.
    bool remember_pane = false;
    Microsoft::UI::Dispatching::DispatcherQueueTimer timer{nullptr}, second_click{nullptr};
    POINT opened_at{};
    ULONGLONG pressed_at = 0; // With a mouse button, a pen, or a finger.
    std::map<std::string, FrameworkElement> stops; // Controls of the current page that can get the focus after a change.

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
            } catch (const std::exception&) {
                page.damaged = true;
                page.notice = {L"Could not load saved settings. Apply to replace them with the ones shown here.", true};
            }
            page.collapsed = Json::object();
            try {
                auto sections = load_json(page.directory / L"sections.json");
                if (sections.is_object()) for (auto& [key, collapsed] : sections.items()) {
                    if (collapsed.is_boolean()) page.collapsed[key] = collapsed;
                }
            } catch (const std::exception&) {} // Section memory is independent of the settings snapshot.
        }

        view = Markup::XamlReader::Load(label(read_file(root / L"ui/settings.xaml"))).as<FrameworkElement>();
        window.Title(label(catalog.at("name").get<std::string>()));
        set_mica_content(window, view);
        footer.emplace(named<ContentPresenter>(view, L"StatusMark"), named<TextBlock>(view, L"Status"));
        handle = hwnd(window);
        SetPropW(handle, instance_property.c_str(), reinterpret_cast<HANDLE>(1));
        SetPropW(handle, settings_window_property, reinterpret_cast<HANDLE>(1));
        const auto maximize = window_layout.flag("maximized", false);
        SetWindowSubclass(handle, message_handler, 1, reinterpret_cast<DWORD_PTR>(this));
        auto navigation = view.as<NavigationView>();
        const bool has_module_navigation = entries.size() > 1;
        navigation.IsPaneVisible(has_module_navigation);
        navigation.IsPaneToggleButtonVisible(has_module_navigation);
        if (has_module_navigation) {
            // Keep controls near their labels on wide windows. A single module gets the full width.
            for (auto part : {L"Header", L"Paused", L"ViewsRow", L"FieldsArea", L"Footer"}) named<FrameworkElement>(view, part).MaxWidth(1000);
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
            refresh_log_item();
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
                item.Content(sidebar_caption(name));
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
            std::vector<fs::path> pictures;
            if (backdrop == "wallpaper") pictures = desktop_wallpaper();
            else if (!backdrop.empty()) pictures.push_back(root / wide(backdrop));
            HIGHCONTRASTW contrast{sizeof(contrast)};
            const bool plain = SystemParametersInfoW(SPI_GETHIGHCONTRAST, sizeof(contrast), &contrast, 0) && (contrast.dwFlags & HCF_HIGHCONTRASTON);
            has_backdrop = !plain && !pictures.empty();
            if (has_backdrop) show_backdrop(named<Border>(view, L"Backdrop"), std::move(pictures), [this] {
                has_backdrop = false;
                if (!current) render();
            });
        }
        named<ToggleSwitch>(view, L"EntryEnabled").Toggled([this](auto const& sender, auto&&) {
            if (current) set_enabled(entries[*current], sender.template as<ToggleSwitch>().IsOn());
        });
        named<Button>(view, L"Resume").Click([this](auto&&, auto&&) {
            if (!ask_host(host, HostAction::resume_engine)) show_message(L"Could not resume the modules");
            poll();
        });
        named<SelectorBar>(view, L"Views").SelectionChanged([this](SelectorBar const& bar, auto&&) {
            // The item that was selected before still says that it is.
            const bool wanted = bar.SelectedItem() == bar.Items().GetAt(1);
            if (advanced == wanted) return;
            notice.clear();
            clear_search();
            if (wanted) read_texts(false);
            advanced = wanted;
            render();
        });
        named<RadioButton>(view, L"VisualMode").Checked([this](auto&&, auto&&) { set_textual(false); });
        named<RadioButton>(view, L"TextMode").Checked([this](auto&&, auto&&) { set_textual(true); });
        named<ScrollViewer>(view, L"SettingsScroll").SizeChanged([this](auto&&, auto&&) { size_editors(); });
        named<AutoSuggestBox>(view, L"Search").TextChanged([this](AutoSuggestBox const& box, auto&&) {
            const std::wstring next(box.Text());
            if (next == query) return;
            const bool same_view = !next.empty() && !query.empty();
            query = next;
            if (same_view) show_results();
            else render();
        });
        // The breadcrumb gives its parts any width they want, and would cut off a long name.
        named<BreadcrumbBar>(view, L"Crumbs").LayoutUpdated([this](auto&&, auto&&) {
            const auto crumbs = named<BreadcrumbBar>(view, L"Crumbs");
            if (section && crumbs.ActualWidth()) limit_names(crumbs, (std::max)(100.0, crumbs.ActualWidth() - 80)); // Beside "…" and the arrow
        });
        named<BreadcrumbBar>(view, L"Crumbs").ItemClicked([this](auto&&, BreadcrumbBarItemClickedEventArgs const& event) { if (!event.Index()) go_back(); });
        // settings.xaml gives the links other brushes than WinUI, which don't follow the theme on their own.
        view.ActualThemeChanged([this](auto&&, auto&&) {
            const auto all = Application::Current().Resources(), own = named<BreadcrumbBar>(view, L"Crumbs").Resources();
            for (auto [name, brush] : {std::pair(L"BreadcrumbBarForegroundBrush", L"TextFillColorSecondaryBrush"),
                     {L"BreadcrumbBarNormalForegroundBrush", L"TextFillColorSecondaryBrush"}, {L"BreadcrumbBarHoverForegroundBrush", L"TextFillColorPrimaryBrush"}}) {
                own.Insert(box_value(name), all.Lookup(box_value(brush)));
            }
            // The links are made again, and would lose the focus to a text box.
            auto focused = Input::FocusManager::GetFocusedElement(view.XamlRoot()).try_as<DependencyObject>();
            while (focused && focused != named<BreadcrumbBar>(view, L"Crumbs")) focused = Media::VisualTreeHelper::GetParent(focused);
            refresh_header();
            named<BreadcrumbBar>(view, L"Crumbs").UpdateLayout();
            if (focused) focus_on("back");
        });
        Input::KeyboardAccelerator back;
        back.Key(Windows::System::VirtualKey::Left);
        back.Modifiers(Windows::System::VirtualKeyModifiers::Menu);
        back.Invoked([this](auto&&, Input::KeyboardAcceleratorInvokedEventArgs const& event) { event.Handled(go_back()); });
        view.KeyboardAcceleratorPlacementMode(Input::KeyboardAcceleratorPlacementMode::Hidden);
        view.KeyboardAccelerators().Append(back);
        view.AddHandler(UIElement::PointerPressedEvent(), box_value(Input::PointerEventHandler([this](auto&&, Input::PointerRoutedEventArgs const& event) {
            pressed_at = GetTickCount64();
            if (event.GetCurrentPoint(view).Properties().IsXButton1Pressed()) event.Handled(go_back());
        })), true);
        view.AddHandler(UIElement::PointerMovedEvent(), box_value(Input::PointerEventHandler([this](auto&&, auto&&) {
            POINT now;
            if (GetCursorPos(&now) && (std::abs(now.x - opened_at.x) > GetSystemMetrics(SM_CXDOUBLECLK) / 2 || std::abs(now.y - opened_at.y) > GetSystemMetrics(SM_CYDOUBLECLK) / 2)) {
                named<UIElement>(view, L"FieldsArea").IsHitTestVisible(true);
            }
        })), true);
        named<Button>(view, L"Restore").Click([this](auto&&, auto&&) {
            for (auto index : entries[*current].modules) {
                pages[index].replace_draft(pages[index].defaults);
                pages[index].yaml_text.clear();
                pages[index].typed.erase("yaml");
                if (pages[index].can_apply()) pages[index].notice = L"Defaults loaded. Apply to save.";
                else pages[index].notice.clear();
            }
            render();
        });
        named<Button>(view, L"Apply").Click([this](auto&&, auto&&) {
            notice.clear();
            if (!read_texts()) return;
            for (auto index : entries[*current].modules) if (pages[index].can_apply()) apply(pages[index]);
        });
        auto quit_item = named<NavigationViewItem>(view, L"Quit");
        const auto quit_caption = L"Quit " + wide(catalog.at("name").get<std::string>());
        quit_item.Content(sidebar_caption(hstring(quit_caption)));
        set_accessible_name(quit_item, quit_caption);
        ToolTipService::SetToolTip(quit_item, box_value(quit_caption));
        navigation.ItemInvoked([this, quit_item](auto&&, NavigationViewItemInvokedEventArgs const& event) {
            if (event.InvokedItemContainer() == quit_item) quit();
            else if (event.InvokedItemContainer() == named<NavigationViewItem>(view, L"ShowLog")) show_log();
            else if (event.InvokedItemContainer() == named<NavigationViewItem>(view, L"Startup")) open_startup_menu();
            else if (event.InvokedItemContainer() == named<NavigationViewItem>(view, L"StartInTray")) {
                open_choices(L"StartInTray", {L"Off", L"On"}, start_in_tray(), [this](int32_t on) { set_start_in_tray(on); });
            }
        });
        // The host names the module whose page was asked for.
        auto page = wcsstr(GetCommandLineW(), L"--page ");
        if (!page || !open_module(wcstoul(page + 7, nullptr, 10))) render();
        poll();
        window.Closed([this](auto&&, auto&&) {
            if (timer) timer.Stop();
            ask_host(host, HostAction::settings_closed);
            // The host may have asked for a page before it knew. Now it opens Settings again once this process has ended.
            if (MSG missed; PeekMessageW(&missed, handle, open_settings_message, open_settings_message, PM_REMOVE)) {
                PostMessageW(host, RegisterWindowMessageW(open_settings_name), missed.wParam, 0);
            }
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
        if (message == confirm_quit_message) {
            auto settings = reinterpret_cast<SettingsWindow*>(data);
            if (!settings->unsaved()) return 0;
            ShowWindow(hwnd, IsIconic(hwnd) ? SW_RESTORE : SW_SHOW);
            SetForegroundWindow(hwnd);
            settings->view.DispatcherQueue().TryEnqueue([settings] { settings->quit(); });
            return 1;
        }
        if (message == WM_CLOSE && reinterpret_cast<SettingsWindow*>(data)->unsaved()) {
            reinterpret_cast<SettingsWindow*>(data)->close_unsaved();
            return 0;
        }
        reinterpret_cast<SettingsWindow*>(data)->window_layout.on_message(hwnd, message, w);
        return DefSubclassProc(hwnd, message, w, l);
    }

    void poll() {
        // Go back to the live status after a moment.
        if (told_at && GetTickCount64() - told_at > 4000) {
            told_at = 0;
            notice.clear();
        }
        for (auto& page : pages) {
            if (page.saved_at && GetTickCount64() - page.saved_at > 4000) {
                page.saved_at = 0;
                if (page.notice.text.starts_with(L"Settings saved.")) page.notice.clear();
            }
            const auto before = std::pair(page.controller_state, page.enabled);
            page.read_controller();
            // The status says what happened.
            if (!before.first.empty() && before != std::pair(page.controller_state, page.enabled)) {
                page.notice.clear();
                if (current && std::ranges::any_of(entries[*current].modules, [&](size_t index) { return &pages[index] == &page; })) notice.clear();
            }
        }
        DWORD pid = 0;
        GetWindowThreadProcessId(host, &pid);
        engine_status = read_engine_status(state, pid);
        // Listing the running programs is slow, so do it once for all modules, and only when one waits and somebody can see it.
        std::optional<std::vector<PROCESSENTRY32W>> programs;
        if (!IsIconic(handle)) for (auto& page : pages) {
            page.unreachable.clear();
            const auto found = engine_status.find(wide(page.id()));
            if (page.own_process || !page.enabled || (found != engine_status.end() && found->second.processes)) continue;
            const auto preferences = read_worker_preferences(page.directory);
            const auto targets = page.definition.at("targets").get<std::vector<std::string>>();
            if (targets.empty() && preferences.value("include", Json::array()).empty()) page.unreachable = L"No target processes";
            if (targets.empty() || preferences.value("customOnly", false)) continue;
            if (!programs) programs = running_programs();
            page.unreachable = unreachable_target(targets, page.definition.at("libraries").contains("arm64"), *programs);
        }
        try { engine_paused = load_json(state / L"host.json").value("enginePaused", false); }
        catch (const std::exception&) {}
        refresh_status();
    }

    bool unsaved() const { return !closing && std::ranges::any_of(pages, [](const ModulePage& page) { return page.changed() || !page.typed.empty(); }); }
    // Show a dialog. A question about closing the window can take its place, and brings it back if the user stays.
    // Dialogs with an editor keep its unsaved text in page.typed["dialog"] until then.
    fire_and_forget show(ContentDialog dialog, ModulePage* page = nullptr) {
        bool replaced = false; // Rather than closed by the user, after which it still fades out for a moment.
        const auto closing_starts = dialog.Closing(auto_revoke, [&](auto&&, auto&&) { replaced = question != nullptr; });
        try {
            do {
                const auto closed = dialog.ShowAsync();
                open_dialog = dialog;
                co_await closed;
                if (open_dialog != dialog) break; // Another one opened while this one was closing.
                open_dialog = nullptr;
                if (!question) break;
                co_await std::exchange(question, nullptr)();
            } while (replaced && !closing);
        } catch (const hresult_error&) {} // Another dialog is open.
        if (page) page->typed.erase("dialog");
    }
    void show_message(std::wstring_view title, const hstring& detail = {}) {
        ContentDialog dialog;
        dialog.XamlRoot(view.XamlRoot());
        dialog.Title(box_value(hstring(title)));
        if (!detail.empty()) dialog.Content(paragraph(detail));
        dialog.CloseButtonText(L"Close");
        show(dialog);
    }
    bool replace_dialog(std::function<Windows::Foundation::IAsyncAction()> next) {
        if (!open_dialog) return false;
        question = std::move(next);
        open_dialog.Hide();
        return true;
    }
    Windows::Foundation::IAsyncAction close_unsaved() {
        if (replace_dialog([this] { return close_unsaved(); })) co_return;
        if (IsIconic(handle)) ShowWindow(handle, SW_RESTORE);
        if (!co_await confirm(view.XamlRoot(), L"Unsaved settings", L"You have unsaved settings changes. Are you sure you want to discard them?",
            L"Discard changes", L"Keep editing")) co_return;
        closing = true;
        PostMessageW(handle, WM_CLOSE, 0, 0);
    }
    Windows::Foundation::IAsyncAction quit() {
        if (replace_dialog([this] { return quit(); })) co_return;
        const auto name = catalog.at("name").get<std::string>();
        const bool discard = unsaved();
        if (!co_await confirm(view.XamlRoot(), label("Quit " + name + "?"), discard ? L"You have unsaved settings changes." : L"",
            L"Quit", L"Cancel", discard ? ContentDialogButton::Close : ContentDialogButton::Primary)) co_return;
        window_layout.on_message(handle, WM_CLOSE, 0);
        closing = true; // The host asks whether anything is unsaved.
        if (!ask_host(host, HostAction::quit)) {
            closing = false;
            co_await confirm(view.XamlRoot(), L"The app did not respond", {}, {}, L"Close");
            co_return;
        }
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
        textual = entry && std::ranges::any_of(entries[*entry].modules, [&](size_t index) { return pages[index].typed.contains("yaml"); });
        section.reset();
        clear_search();
        notice.clear();
        named<SelectorBar>(view, L"Views").Items().GetAt(0).IsSelected(true);
        auto navigation = view.as<NavigationView>();
        if (entries.size() > 1) navigation.SelectedItem(navigation.MenuItems().GetAt(entry ? static_cast<uint32_t>(*entry + 1) : 0));
        render();
        named<ScrollViewer>(view, L"SettingsScroll").ChangeView(nullptr, 0.0, nullptr, true);
    }
    void clear_search() {
        query.clear();
        named<AutoSuggestBox>(view, L"Search").Text(L"");
    }
    // Limit the width of each name of the breadcrumb, but not of its symbols.
    static void limit_names(const DependencyObject& tree, double width) {
        for (int index = 0; index < Media::VisualTreeHelper::GetChildrenCount(tree); ++index) {
            const auto child = Media::VisualTreeHelper::GetChild(tree, index);
            const auto name = child.try_as<TextBlock>();
            if (!name) limit_names(child, width);
            else if (name.TextTrimming() == TextTrimming::CharacterEllipsis && name.MaxWidth() != width) name.MaxWidth(width);
        }
    }
    // Drawing the page again takes the focus from the control that was used. Give it to the one in its place, once that can take it.
    void focus_on(std::string key) {
        view.DispatcherQueue().TryEnqueue(Microsoft::UI::Dispatching::DispatcherQueuePriority::Low, [this, key = std::move(key)] {
            const auto stop = stops.find(key);
            if (stop == stops.end() || open_dialog) return; // The page is behind a dialog that was opened meanwhile.
            const auto inside = Input::FocusManager::FindFirstFocusableElement(stop->second).try_as<Control>();
            if (const auto control = inside ? inside : stop->second.try_as<Control>()) control.Focus(FocusState::Programmatic);
        });
    }
    // The second click of a double click would use what the first one opened. A click in another place counts.
    void ignore_second_click() {
        if (GetTickCount64() - pressed_at > GetDoubleClickTime() || !GetCursorPos(&opened_at)) return;
        named<UIElement>(view, L"FieldsArea").IsHitTestVisible(false);
        if (!second_click) {
            second_click = view.DispatcherQueue().CreateTimer();
            second_click.IsRepeating(false);
            second_click.Tick([this](auto&&, auto&&) { named<UIElement>(view, L"FieldsArea").IsHitTestVisible(true); });
        }
        second_click.Interval(std::chrono::milliseconds(GetDoubleClickTime()));
        second_click.Start();
    }
    void open_section(size_t module, const std::string& path) {
        const auto scroll = named<ScrollViewer>(view, L"SettingsScroll");
        overview_offset = scroll.VerticalOffset();
        section = {module, path};
        render();
        scroll.UpdateLayout();
        scroll.ChangeView(nullptr, 0.0, nullptr, true);
        focus_on("back");
    }
    // Return to the page that links to this section, where the user left it.
    bool go_back() {
        if (!section) return false;
        const auto [module, path] = *std::exchange(section, std::nullopt);
        render();
        const auto scroll = named<ScrollViewer>(view, L"SettingsScroll");
        scroll.UpdateLayout();
        scroll.ChangeView(nullptr, overview_offset, nullptr, true);
        for (const auto& item : pages[module].sections) if (item.path == path && item.shown) item.shown.Focus(FocusState::Programmatic);
        return true;
    }
    // Whether each section of the entry's settings gets a page of its own.
    bool paged(const Entry& entry) const {
        if (!entry.layout.empty()) return entry.layout == "pages";
        size_t sections = 0, settings = 0;
        for (auto index : entry.modules) {
            const auto& page = pages[index];
            const auto arranged = page.definition.at("presentation").value("sections", Json::array());
            sections += arranged.empty() ? std::ranges::count_if(page.defaults, [](const Json& value) { return value.is_object(); }) : arranged.size();
            settings += count_settings(page.defaults);
        }
        return sections >= 3 && settings > 20;
    }
    bool enabled(const Entry& entry) const {
        return std::ranges::any_of(entry.modules, [&](size_t index) { return pages[index].enabled; });
    }
    void set_enabled(ModulePage& page, bool on) {
        if (page.enabled == on) return;
        if (!ask_host(host, on ? HostAction::enable : HostAction::disable, page.id())) {
            page.notice = {L"Could not change whether the module is enabled.", true};
        }
    }
    void set_enabled(const Entry& entry, bool on) {
        if (enabled(entry) == on) return; // The switch only caught up with the app's state.
        for (auto index : entry.modules) set_enabled(pages[index], on);
        poll();
    }
    Status entry_status(const Entry& entry) const;

    void refresh_status();
    void refresh_header();
    void apply(ModulePage& page);
    bool read_texts(bool open_mistake = true);
    void set_textual(bool on);
    UIElement text_editor(ModulePage& page);
    void size_editors();
    void render();
    void render_home(StackPanel panel);
    struct StartupMode { Startup mode; std::wstring title; };
    StartupTask startup_task() const { return {root.parent_path() / (wide(catalog.at("name").get<std::string>()) + L".exe"), state}; }
    std::vector<StartupMode> startup_modes() const;
    int32_t startup_mode() const;
    void set_startup(Startup mode);
    void show_startup();
    void open_startup_menu();
    // The log can be opened from every page while something is written to it.
    bool logging() const {
        return std::ranges::any_of(pages, [](const auto& page) { return logging_mode(read_worker_preferences(page.directory)) != "off"; });
    }
    void refresh_log_item() { named<UIElement>(view, L"ShowLog").Visibility(logging() ? Visibility::Visible : Visibility::Collapsed); }
    void show_log() {
        const auto log = log_file(state);
        if (fs::is_regular_file(log)) ShellExecuteW(handle, L"open", log.c_str(), nullptr, nullptr, SW_SHOWNORMAL);
        else show_message(L"There is no log yet", logging() ? L"Nothing has been logged so far." : L"Turn on debug logging first.");
    }
    // Whether Settings stays closed when the app starts with Windows. The host reads this.
    bool start_in_tray() const { return window_layout.flag("startInTray", true); }
    void set_start_in_tray(bool on) {
        window_layout.values["startInTray"] = on;
        if (window_layout.save()) return;
        window_layout.values["startInTray"] = !on;
        not_saved({});
        view.DispatcherQueue().TryEnqueue([this] { render(); });
    }
    void not_saved(const hstring& reason) { show_message(L"Could not save this option", reason); }
    std::wstring start_in_tray_title() const {
        return catalog.value("tray", Json::object()).value("icon", "") == "never" ? L"Start hidden" : L"Start in tray";
    }
    void open_choices(PCWSTR item, const std::vector<std::wstring>& titles, int32_t current, std::function<void(int32_t)> choose);
    void render_advanced(const Entry& entry, StackPanel panel);
    enum class Layout { headings, links };
    void render_fields(ModulePage& page, StackPanel panel, Layout layout = Layout::headings, const std::string& only = {});
    void refresh_visibility(ModulePage& page);
    void show_results();
    enum class Level { page, section, nested };
    UIElement field(ModulePage& page, const Json& schema, Json& value, const Json& defaults, const std::string& path,
        const std::string& declaration, Level level, bool repeat_item = false);
    Expander grouping(ModulePage& page, std::string path, std::wstring_view title, StackPanel contents, bool initially_collapsed, bool search_opens = true);
    Button section_link(ModulePage& page, SettingsSection& item);
};

// Follow what is typed into the text box inside a control. The control itself reports it later, when the user may already have done something else.
template <typename Changed>
static void follow_text(Control const& control, Changed changed) {
    control.GotFocus([changed, followed = false](auto&&, RoutedEventArgs const& event) mutable {
        auto input = event.OriginalSource().try_as<TextBox>();
        if (!input || std::exchange(followed, true)) return;
        input.TextChanged([changed](auto const& sender, auto&&) mutable { changed(std::wstring(sender.template as<TextBox>().Text())); });
    });
}

static std::wstring setting_title(const ModulePage& page, const Json& schema, const std::string& declaration) {
    const auto overrides = page.definition.at("presentation").value("fields", Json::object()).value(declaration, Json::object());
    return wide(overrides.value("name", schema.value("name", schema.at("key").get<std::string>())));
}

Expander SettingsWindow::grouping(ModulePage& module, std::string path, std::wstring_view title, StackPanel contents, bool initially_collapsed, bool search_opens) {
    Expander section;
    section.Header(box_value(hstring(title)));
    section.Content(contents);
    section.HorizontalAlignment(HorizontalAlignment::Stretch);
    section.HorizontalContentAlignment(HorizontalAlignment::Stretch);
    auto page = &module;
    if (!query.empty() && search_opens) {
        section.IsExpanded(true);
        return section;
    }
    section.IsExpanded(!page->collapsed.value(path, initially_collapsed));
    auto remember = [page, path, persist = !preview](bool collapsed) {
        try {
            page->collapsed[path] = collapsed;
            if (persist) save_json(page->directory / L"sections.json", page->collapsed);
        } catch (const std::exception& error) { page->notice = {wide(error.what()), true}; }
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
    // Search in a setting and the groups around it. A list is found by what it holds, and shown whole.
    auto found = [&](const std::string& path) {
        if (query.empty() || path.find('[') != path.npos) return true;
        auto contains = [&](const FieldVisibility& field) {
            return FindStringOrdinal(FIND_FROMSTART, field.text.c_str(), -1, query.c_str(), -1, TRUE) >= 0;
        };
        for (auto part = path;; part.resize(part.rfind('.'))) {
            if (auto field = visibility.find(part); field != visibility.end() && contains(field->second)) return true;
            if (part.find('.') == part.npos) break;
        }
        for (auto field = visibility.lower_bound(path + '['); field != visibility.end() && field->first.starts_with(path + '['); ++field) {
            if (contains(field->second)) return true;
        }
        return false;
    };
    // A group's descendants sort after its own path, so their visibility is ready first.
    for (auto it = visibility.rbegin(); it != visibility.rend(); ++it) {
        const auto& [path, field] = *it;
        bool visible = shown(shown, path);
        if (visible) visible = field.group ? any_visible(field.group, field.has_description) : found(path);
        field.element.Visibility(visible ? Visibility::Visible : Visibility::Collapsed);
    }
    for (const auto& [element, contents] : page.containers) element.Visibility(any_visible(contents) ? Visibility::Visible : Visibility::Collapsed);
    for (const auto& item : page.sections) if (item.shown) item.shown.Visibility(item.contents.Visibility());
    refresh_status();
}

UIElement SettingsWindow::field(ModulePage& page, const Json& schema, Json& value, const Json& defaults, const std::string& path,
    const std::string& declaration, Level level, bool repeat_item) {
    const auto place = std::to_string(&page - pages.data()) + ' ' + path; // In stops
    const auto& presentation = page.definition.at("presentation");
    auto overrides = presentation.value("fields", Json::object()).value(declaration, Json::object());
    auto title = repeat_item ? L"Item " + std::to_wstring(std::stoull(path.substr(path.rfind('[') + 1)) + 1)
        : setting_title(page, schema, declaration);
    auto description = repeat_item ? L"" : wide(overrides.value("description", schema.value("description", "")));
    auto caption = [&] {
        StackPanel panel;
        panel.Spacing(3);
        auto name = heading(title, 15);
        if (description.empty() || level != Level::nested) name.FontWeight(Windows::UI::Text::FontWeights::Normal());
        panel.Children().Append(name);
        if (!description.empty()) {
            auto detail = paragraph(description);
            detail.FontSize(13);
            set_brushes(detail, {{L"Foreground", L"TextFillColorSecondaryBrush"}});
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
        if (!description.empty()) group.Children().Append(level == Level::page ? secondary(description) : paragraph(description));
        for (const auto& child : schema.at("value")) {
            auto key = child.at("key").get<std::string>();
            group.Children().Append(field(page, child, value.at(key), defaults.at(key), path + '.' + key, declaration + '.' + key,
                level == Level::page ? Level::section : Level::nested));
        }
        if (level == Level::page) element = group; // Its heading or link is added later.
        else element = grouping(page, path, title, group, !repeat_item);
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
            row.Children().Append(field(page, item, value[index], fallback, path + '[' + std::to_string(index) + ']', declaration, Level::nested, true));
            Button options;
            options.Content(glyph("\xEE\x9C\x92"));
            set_accessible_name(options, L"Item " + std::to_wstring(index + 1) + L" actions");
            options.Margin({6, 0, 0, 0});
            MenuFlyout menu;
            for (int direction : {-1, 1, 0}) {
                MenuFlyoutItem action;
                action.Icon(glyph(direction < 0 ? "\uE74A" : direction > 0 ? "\uE74B" : "\uE74D"));
                action.Text(direction < 0 ? L"Move up" : direction > 0 ? L"Move down" : L"Remove");
                action.IsEnabled(direction == 0 || (direction < 0 ? index > 0 : index + 1 < value.size()));
                action.Click([this, &page, &value, index, direction, place](auto&&, auto&&) {
                    if (!direction) value.erase(value.begin() + index);
                    else std::swap(value[index], value[direction < 0 ? index - 1 : index + 1]);
                    ++page.edition;
                    page.notice.clear();
                    page.yaml_text.clear();
                    const auto next = direction ? index + direction : (std::min)(index + 1, value.size()) - 1;
                    focus_on(value.empty() ? place + " add" : place + '[' + std::to_string(next) + "] actions");
                    render();
                });
                menu.Items().Append(action);
            }
            options.Flyout(menu);
            options.IsEnabled(!preview);
            stops.emplace(place + '[' + std::to_string(index) + "] actions", options);
            Grid::SetColumn(options, 1);
            row.Children().Append(options);
            list.Children().Append(row);
        }
        StackPanel list_actions;
        list_actions.Orientation(Orientation::Horizontal);
        list_actions.Spacing(8);
        auto add = button(L"Add item", [this, &page, &value, place] {
            value.push_back(nullptr);
            ++page.edition;
            focus_on(place + " add");
            render();
        });
        auto clear = button(L"Clear list", [this, &page, &value, place] {
            focus_on(place + " clear");
            value = Json::array(); ++page.edition; page.notice.clear(); page.yaml_text.clear(); render();
        });
        stops.emplace(place + " add", add);
        stops.emplace(place + " clear", clear);
        list_actions.Children().Append(add);
        list_actions.Children().Append(clear);
        if (!preview) list.Children().Append(list_actions);
        element = grouping(page, path, title, list, true, false);
    } else {
        FrameworkElement editor{nullptr};
        auto commit = [this, &page, &value, edition = page.edition](Json next) {
            if (rendering || edition != page.edition || next == value) return;
            value = std::move(next);
            page.notice.clear();
            page.yaml_text.clear();
            refresh_visibility(page);
        };
        const auto format = schema.value("format", "");
        // Digit-only editors need a little more space above their visible text.
        constexpr Thickness numeric_padding{8, 5.5, 8, 4.5};
        auto string_value = [&]() { return value.is_string() ? value.get<std::string>() : std::string{}; };
        // Say below the controls when the text isn't what the format asks for, as Windhawk does. It is still saved.
        auto add_hint = [](const Grid& controls, const TextBox& box, std::wstring_view expected, auto valid) {
            auto hint = paragraph(expected);
            hint.FontSize(13);
            hint.Margin({0, 4, 0, 0});
            set_brushes(hint, {{L"Foreground", L"SystemFillColorCautionBrush"}});
            for (int index = 0; index < 2; ++index) {
                RowDefinition line;
                line.Height({0, GridUnitType::Auto});
                controls.RowDefinitions().Append(line);
            }
            Grid::SetRow(hint, 1);
            Grid::SetColumnSpan(hint, 2);
            controls.Children().Append(hint);
            auto check = [hint, valid](const TextBox& box) {
                const auto written = text(box.Text());
                hint.Visibility(written.empty() || valid(written) ? Visibility::Collapsed : Visibility::Visible);
            };
            check(box);
            box.TextChanged([check](auto const& sender, auto&&) { check(sender.template as<TextBox>()); });
        };
        if (defaults.is_boolean()) {
            ToggleSwitch control;
            control.OnContent(nullptr);
            control.OffContent(nullptr);
            control.MinWidth(0);
            control.HorizontalAlignment(HorizontalAlignment::Right);
            control.Margin({0, -4, -12, -4}); // Line the switch up with other controls, which have no space around them.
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
            // The box takes over what is typed when it loses the focus. Follow the text, because Apply or closing the window can come first.
            follow_text(control, [set_number, box = weak_ref(control), typed = false](const std::wstring& written) mutable {
                auto control = box.get();
                if (!control) return;
                if (written == control.Text()) { // The text that belongs to the box's value.
                    if (std::exchange(typed, false)) set_number(control.Value());
                    return;
                }
                typed = true;
                const auto start = written.find_first_not_of(L' ');
                if (start == written.npos) return set_number(std::numeric_limits<double>::quiet_NaN());
                const auto number = control.NumberFormatter().as<Windows::Globalization::NumberFormatting::INumberParser>()
                    .ParseDouble(written.substr(start, written.find_last_not_of(L' ') - start + 1));
                set_number(number ? number.Value() : control.Value()); // The box goes back to its value if the text isn't a number.
            });
            // Show the whole number that is saved. This comes before the slider follows the box.
            if (!decimal) control.ValueChanged([](NumberBox const& box, auto&&) { if (std::isfinite(box.Value())) box.Value(std::round(box.Value())); });
            if (format == "slider" && schema.contains("min") && schema.contains("max") && maximum > minimum) {
                Grid controls;
                ColumnDefinition span, number;
                number.Width({94, GridUnitType::Pixel});
                controls.ColumnDefinitions().Append(span);
                controls.ColumnDefinitions().Append(number);
                controls.ColumnSpacing(8);
                Slider slider;
                set_accessible_name(slider, title);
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
                control.ValueChanged([range = weak_ref(slider), set_number, synchronizing, minimum](NumberBox const& box, auto&&) {
                    if (*synchronizing) return;
                    *synchronizing = true;
                    auto position = std::isfinite(box.Value()) ? box.Value() : minimum;
                    if (auto bar = range.get(); bar && bar.Value() != position) bar.Value(position);
                    *synchronizing = false;
                    set_number(box.Value());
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
            auto is_hex = [digits = format == "colorArgb" ? 8u : 6u](const std::string& hex) {
                return hex.size() == digits && hex.find_first_not_of("0123456789aAbBcCdDeEfF") == hex.npos;
            };
            flyout.Opening([hex_value, picker, is_hex, setting_picker_value](auto&&, auto&&) {
                auto written = text(hex_value.Text());
                auto hex = written.starts_with('#') ? written.substr(1) : written;
                if (!is_hex(hex)) return;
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
            add_hint(controls, hex_value, format == "colorArgb" ? L"Enter a color as #AARRGGBB, or leave it empty" : L"Enter a color as #RRGGBB, or leave it empty",
                [is_hex](const std::string& written) { return written.starts_with('#') && is_hex(written.substr(1)); });
            editor = controls;
        } else if (format == "fontFamily") {
            AutoSuggestBox control;
            control.Text(label(string_value()));
            follow_text(control, [commit](const std::wstring& input) { commit(utf8(input)); });
            control.TextChanged([](AutoSuggestBox const& sender, AutoSuggestBoxTextChangedEventArgs const& args) {
                if (args.Reason() != AutoSuggestionBoxTextChangeReason::UserInput) return;
                auto input = std::wstring(sender.Text());
                std::set<std::wstring> fonts;
                LOGFONTW mask{};
                mask.lfCharSet = DEFAULT_CHARSET;
                auto dc = GetDC(nullptr);
                EnumFontFamiliesExW(dc, &mask, [](const LOGFONTW* font, const TEXTMETRICW*, DWORD, LPARAM result) -> int {
                    if (font->lfFaceName[0] != L'@') reinterpret_cast<std::set<std::wstring>*>(result)->insert(font->lfFaceName);
                    return 1;
                }, reinterpret_cast<LPARAM>(&fonts), 0);
                ReleaseDC(nullptr, dc);
                auto items = single_threaded_vector<Windows::Foundation::IInspectable>(); // ItemsSource fails with a list of strings.
                for (const auto& font : fonts) {
                    if (input.empty() || FindStringOrdinal(FIND_FROMSTART, font.c_str(), -1, input.c_str(), -1, TRUE) >= 0) items.Append(box_value(hstring(font)));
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
            manual.Click([this, &page, commit, control, &value, modifiers, names, key_name](auto&&, auto&&) {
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
                for (const auto& box : boxes) box.Click([&page](auto&&, auto&&) { page.typed["dialog"]; });
                follow_text(keys, [&page](const std::wstring& input) { page.typed["dialog"] = input; });
                keys.TextChanged([valid_key, key_name](AutoSuggestBox const& sender, AutoSuggestBoxTextChangedEventArgs const& args) {
                    if (args.Reason() != AutoSuggestionBoxTextChangeReason::UserInput) return;
                    auto query = std::wstring(sender.Text());
                    auto items = single_threaded_vector<Windows::Foundation::IInspectable>(); // ItemsSource fails with a list of strings.
                    for (unsigned key = 7; key < 255; ++key) {
                        if (!valid_key(key)) continue;
                        auto name = key_name(key);
                        auto code = std::to_wstring(key);
                        if (query.empty() || code.starts_with(query) || FindStringOrdinal(FIND_FROMSTART, name.c_str(), -1, query.c_str(), -1, TRUE) >= 0) {
                            items.Append(box_value(hstring(name + L" (" + code + L")")));
                        }
                    }
                    sender.ItemsSource(items);
                });
                // The box keeps Escape for itself, also while it shows no suggestions.
                keys.PreviewKeyDown([weak_dialog = weak_ref(dialog)](auto const& sender, Input::KeyRoutedEventArgs const& args) {
                    if (args.Key() != Windows::System::VirtualKey::Escape || sender.template as<AutoSuggestBox>().IsSuggestionListOpen()) return;
                    args.Handled(true);
                    if (auto dialog = weak_dialog.get()) dialog.Hide();
                });
                auto error = paragraph(L"");
                set_brushes(error, {{L"Foreground", L"SystemFillColorCriticalBrush"}});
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
                show(dialog, &page);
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
                    } catch (const hresult_error& error) { page.notice = {error.message(), true}; refresh_status(); }
                });
                controls.Children().Append(control);
                Grid::SetColumn(choose, 1);
                controls.Children().Append(choose);
                add_hint(controls, control, L"Enter an absolute path, or leave it empty", [](const std::string& written) { return fs::path(wide(written)).is_absolute(); });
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
        for (int index = 0; index < 2; ++index) {
            RowDefinition line;
            line.Height({0, GridUnitType::Auto});
            row.RowDefinitions().Append(line);
        }
        row.ColumnSpacing(10);
        row.Padding({11, 4, 11, 4});
        if (level != Level::nested) row.Padding({14, 7, 14, 7});
        auto labels = caption();
        labels.VerticalAlignment(VerticalAlignment::Center);
        row.Children().Append(labels);
        editor.VerticalAlignment(VerticalAlignment::Center);
        Grid::SetColumn(editor, 1);
        if (preview) {
            ContentControl read_only;
            read_only.HorizontalContentAlignment(HorizontalAlignment::Stretch);
            read_only.VerticalAlignment(VerticalAlignment::Center);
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
            labels.Margin({0, 0, 0, narrow ? 6.0 : 0.0});
        };
        row.SizeChanged([arrange_row](auto&&, SizeChangedEventArgs const& event) {
            arrange_row(event.NewSize().Width < 420);
        });
        MenuFlyout reset_menu;
        MenuFlyoutItem reset;
        reset.Text(L"Restore default");
        stops.emplace(place, editor);
        reset.Click([this, &page, &value, defaults, place](auto&&, auto&&) {
            focus_on(place);
            value = defaults; page.notice.clear(); page.yaml_text.clear(); render();
        });
        reset_menu.Items().Append(reset);
        if (!preview) row.ContextFlyout(reset_menu);
        if (level == Level::nested) element = row;
        else {
            row.VerticalAlignment(VerticalAlignment::Center);
            element = card(row);
            element.MinHeight(48); // As tall as an Expander.
        }
    }

    page.visibility.emplace(path, FieldVisibility{element, group, schema.value("showIf", Json::object()),
        schema.value("hideIf", Json::object()), defaults.is_structured() ? Json() : defaults, !description.empty(), title + L'\n' + description});
    return element;
}

// Report the first problem, or how the members are doing as a whole.
Status SettingsWindow::entry_status(const Entry& entry) const {
    using enum Status::Kind;
    if (entry.modules.size() == 1) return pages[entry.modules.front()].status(engine_status, engine_paused);
    size_t on = 0;
    Status pending;
    for (auto index : entry.modules) {
        const auto& page = pages[index];
        auto status = page.status(engine_status, engine_paused);
        status.text = page.name() + L": " + status.text;
        if (status.kind >= warning) return status;
        on += page.enabled;
        if (page.enabled && status.kind != running && status.kind > pending.kind) pending = std::move(status);
    }
    if (!on) return {off, L"Off"};
    if (pending.kind != none) return pending;
    if (on < entry.modules.size()) return {running, std::to_wstring(on) + L" of " + std::to_wstring(entry.modules.size()) + L" modules on"};
    return {running, L"Running"};
}
static Status notice_of(const Entry& entry, const ModulePage& page) {
    auto status = page.notice.status();
    if (entry.modules.size() > 1) status.text = page.name() + L": " + status.text;
    return status;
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
    if (!current) {
        for (size_t index = 0; index < home_cards.size(); ++index) {
            show(entries[index], home_cards[index].enabled);
            auto status = entry_status(entries[index]);
            for (auto member : entries[index].modules) if (pages[member].notice.failed) status = notice_of(entries[index], pages[member]);
            home_cards[index].status.show(status);
        }
        return;
    }
    const auto& entry = entries[*current];
    show(entry, named<ToggleSwitch>(view, L"EntryEnabled"));
    for (const auto& [page, control] : member_switches) {
        control.IsOn(page->enabled);
        control.IsEnabled(page->controller_state != "stopping");
    }
    const bool changed = std::ranges::any_of(entry.modules, [&](size_t index) { return pages[index].can_apply(); });
    auto apply_button = named<Button>(view, L"Apply");
    apply_button.IsEnabled(changed);
    apply_button.Visibility(changed || !advanced ? Visibility::Visible : Visibility::Collapsed);
    for (auto index : entry.modules) {
        auto& page = pages[index];
        if (std::ranges::none_of(page.sections, [](const auto& item) { return bool(item.unsaved); })) continue;
        const auto draft = settings_snapshot(page.draft);
        for (const auto& item : page.sections) if (item.unsaved) {
            const bool edited = std::ranges::any_of(item.keys, [&](const auto& key) { return draft.value(key, Json()) != page.committed.value(key, Json()); });
            item.unsaved.Visibility(edited ? Visibility::Visible : Visibility::Collapsed);
            set_accessible_name(item.shown, item.title + (edited ? L", unsaved changes" : L""));
        }
    }
    if (!notice.text.empty()) return footer->show(notice.status());
    for (auto index : entry.modules) if (!pages[index].notice.text.empty()) return footer->show(notice_of(entry, pages[index]));
    footer->show(changed ? Status{{}, L"Unsaved changes"} : entry_status(entry));
}
void SettingsWindow::refresh_header() {
    const auto shown = [](bool visible) { return visible ? Visibility::Visible : Visibility::Collapsed; };
    named<TextBlock>(view, L"ModuleTitle").Text(label(current ? entries[*current].name : catalog.at("name").get<std::string>()));
    named<UIElement>(view, L"Footer").Visibility(shown(current.has_value()));
    // A section's page has the way back in place of the title.
    for (auto name : {L"EntryEnabled", L"ViewsRow"}) named<UIElement>(view, name).Visibility(shown(current && !section));
    named<UIElement>(view, L"ModuleTitle").Visibility(shown(!section));
    named<UIElement>(view, L"Search").Visibility(shown(current && !section && !advanced && !textual && paged(entries[*current])));
    const bool has_settings = current && std::ranges::any_of(entries[*current].modules, [&](size_t index) { return !pages[index].schema.empty(); });
    named<UIElement>(view, L"Modes").Visibility(shown(has_settings && !advanced));
    named<RadioButton>(view, textual ? L"TextMode" : L"VisualMode").IsChecked(true);
    auto crumbs = named<BreadcrumbBar>(view, L"Crumbs");
    auto owner = named<TextBlock>(view, L"SectionOwner");
    crumbs.Visibility(shown(section.has_value()));
    owner.Visibility(shown(section && entries[*current].modules.size() > 1));
    if (section) {
        const auto& page = pages[section->first];
        const auto item = std::ranges::find(page.sections, section->second, &SettingsSection::path);
        crumbs.ItemsSource(single_threaded_vector<Windows::Foundation::IInspectable>(
            {box_value(label(entries[*current].name)), box_value(hstring(item == page.sections.end() ? L"" : item->title))}));
        owner.Text(page.name());
    }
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
    member_switches.clear();
    editors.clear();
    results.clear();
    stops.clear();
    if (section) stops.emplace("back", named<BreadcrumbBar>(view, L"Crumbs"));
    if (!current) render_home(panel);
    else if (advanced) render_advanced(entries[*current], panel);
    else if (section) render_fields(pages[section->first], panel, Layout::links, section->second);
    else {
        const auto& modules = entries[*current].modules;
        const bool links = query.empty() && paged(entries[*current]);
        for (auto index : modules) {
            auto& page = pages[index];
            StackPanel part;
            part.Spacing(6);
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
                part.Children().Append(title);
            }
            if (textual) part.Children().Append(text_editor(page));
            else {
                StackPanel settings;
                settings.Spacing(6);
                render_fields(page, settings, links ? Layout::links : Layout::headings);
                part.Children().Append(settings);
            }
            panel.Children().Append(part);
            if (!query.empty()) results.emplace_back(index, part);
        }
        if (!query.empty()) {
            no_results = paragraph(L"No settings found.");
            panel.Children().Append(no_results);
            show_results();
        }
        size_editors();
    }
    refresh_status();
}

// Keep the settings that match the search.
void SettingsWindow::show_results() {
    bool any = false;
    for (const auto& [index, part] : results) {
        refresh_visibility(pages[index]);
        const bool found = any_visible(part.Children().GetAt(part.Children().Size() - 1).as<StackPanel>());
        part.Visibility(found ? Visibility::Visible : Visibility::Collapsed);
        any |= found;
    }
    no_results.Visibility(any ? Visibility::Collapsed : Visibility::Visible);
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
        auto title = columns({GridUnitType::Auto, GridUnitType::Star});
        title.ColumnSpacing(9);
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
        auto [status_row, status] = status_line(9);
        StackPanel top;
        top.Spacing(3);
        top.Children().Append(title);
        top.Children().Append(status_row);
        contents.Children().Append(top);

        auto about = wide(entry.description);
        if (about.empty() && entry.modules.size() > 1) {
            for (auto member : entry.modules) about += (about.empty() ? L"" : L" · ") + pages[member].name();
        }
        auto description = paragraph(about);
        description.FontSize(13);
        description.MaxLines(3);
        description.TextTrimming(TextTrimming::CharacterEllipsis);
        set_brushes(description, {{L"Foreground", L"TextFillColorSecondaryBrush"}});
        if (!about.empty()) ToolTipService::SetToolTip(description, box_value(about));
        Grid::SetRow(description, 1);
        contents.Children().Append(description);

        auto footer = columns({GridUnitType::Star, GridUnitType::Auto});
        footer.ColumnSpacing(9);
        footer.Margin({0, 8, 0, 0});
        auto open = button(L"Settings", [this, index] { go_to(index); ignore_second_click(); });
        set_accessible_name(open, L"Open " + wide(entry.name));
        enabled.Margin({0, 0, -4, 0});
        Grid::SetColumn(enabled, 1);
        footer.Children().Append(open);
        footer.Children().Append(enabled);
        Grid::SetRow(footer, 2);
        contents.Children().Append(footer);
        home_cards.push_back({enabled, status});
        // Blur a picture behind the text.
        auto tile = card(contents, {14, 12, 14, 10}, has_backdrop ? L"AcrylicInAppFillColorDefaultBrush" : L"CardBackgroundFillColorDefaultBrush");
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
        not_saved(error.message());
    }
}

void SettingsWindow::show_startup() {
    const auto mode = startup_mode();
    const auto title = startup_modes()[mode].title;
    named<TextBlock>(view, L"StartupMode").Text(title);
    set_accessible_name(named<NavigationViewItem>(view, L"Startup"), L"Run at startup: " + title);

    const std::wstring tray = start_in_tray() ? L"On" : L"Off";
    auto item = named<NavigationViewItem>(view, L"StartInTray");
    item.IsEnabled(mode); // It only matters when the app starts with Windows.
    named<TextBlock>(view, L"StartInTrayTitle").Text(start_in_tray_title());
    named<TextBlock>(view, L"StartInTrayMode").Text(tray);
    ToolTipService::SetToolTip(item, box_value(start_in_tray_title()));
    set_accessible_name(item, start_in_tray_title() + L": " + tray);
}

void SettingsWindow::open_startup_menu() {
    std::vector<std::wstring> titles;
    for (const auto& choice : startup_modes()) titles.push_back(choice.title);
    open_choices(L"Startup", titles, startup_mode(), [this](int32_t index) {
        if (const auto mode = startup_modes()[index].mode; mode != startup_task().current()) set_startup(mode);
    });
}

// The menu of an option at the bottom of the sidebar.
void SettingsWindow::open_choices(PCWSTR item, const std::vector<std::wstring>& titles, int32_t current, std::function<void(int32_t)> choose) {
    MenuFlyout menu;
    for (int32_t index = 0; index < static_cast<int32_t>(titles.size()); ++index) {
        RadioMenuFlyoutItem choice;
        choice.Text(titles[index]);
        choice.IsChecked(index == current);
        choice.Click([this, choose, index](auto&&, auto&&) {
            choose(index);
            show_startup();
        });
        menu.Items().Append(choice);
    }
    menu.Placement(Primitives::FlyoutPlacementMode::TopEdgeAlignedRight);
    menu.ShowAt(named<NavigationViewItem>(view, item));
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
    auto tell = [this](Notice said) { told_at = said.failed ? 0 : GetTickCount64(); notice = std::move(said); refresh_status(); };
    auto about = [](const ModulePage& page) {
        const auto metadata = page.definition.value("metadata", Json::object());
        auto text = wide(page.id()) + L" · version " + wide(metadata.value("version", "1.0"));
        if (auto author = metadata.value("author", ""); !author.empty()) text += L" · by " + wide(author);
        return text;
    };
    auto restart = [&](ModulePage& page) {
        auto control = button(L"Restart", [this, &page, tell] {
            if (!ask_host(host, HostAction::restart, page.id())) tell(page.enabled ? Notice(L"Could not restart the module.", true) : L"Turn the module on before restarting it.");
            else poll();
        });
        set_accessible_name(control, L"Restart " + page.name());
        return control;
    };

    auto settings_text = [&] {
        for (auto page : members) {
            auto box = text_area(L"Settings of " + page->name() + L" as JSON");
            box.FontFamily(Media::FontFamily(L"Consolas"));
            auto kept = std::make_shared<hstring>(); // What was loaded or saved last.
            auto save = button(L"Save", [this, page, box, kept, tell] {
                try {
                    const auto values = unflatten_values(Json::parse(text(box.Text())));
                    page->replace_draft(merge_defaults(page->defaults, settings_from_yaml(values.dump(), page->schema), true));
                    page->yaml_text.clear();
                    page->typed.erase("yaml");
                } catch (const Json::exception&) { return tell({L"Invalid JSON data", true}); }
                catch (const std::exception& error) { return tell({wide(error.what()), true}); }
                notice.clear();
                *kept = box.Text();
                page->typed.erase("json");
                apply(*page);
            });
            auto edited = [page, save, kept](const hstring& value) {
                save.IsEnabled(!value.empty());
                if (value.empty() || value == *kept) page->typed.erase("json");
                else page->typed["json"] = value;
            };
            if (const auto typed = page->typed.find("json"); typed != page->typed.end()) box.Text(typed->second);
            edited(box.Text());
            box.TextChanged([edited](auto const& sender, auto&&) { edited(sender.template as<TextBox>().Text()); });
            auto load = button(L"Load", [page, box, kept] {
                Json flat = Json::object();
                flatten_values(settings_snapshot(page->draft), flat);
                box.Text(label(flat.dump(2)));
                *kept = box.Text();
                page->typed.erase("json");
            });
            StackPanel editor;
            editor.Spacing(8);
            editor.Children().Append(box);
            editor.Children().Append(buttons({load, save}));
            row(combined ? L"Mod settings: " + page->name() : L"Mod settings", L"Easily export or share your mod settings.", nullptr, editor);
        }
    };

    if (combined) {
        for (auto page : members) {
            auto enabled = toggle(L"Turn on " + page->name(), page->enabled, [this, page](bool on) {
                if (page->enabled == on) return; // The switch only caught up with the app's state.
                set_enabled(*page, on);
                poll();
            });
            member_switches.emplace_back(page, enabled);
            row(page->name(), about(*page), buttons({restart(*page), enabled}));
        }
        settings_text();
        auto shared = heading(L"All modules", 18);
        shared.Margin({1, 10, 0, 0});
        panel.Children().Append(shared);
    }

    // Combined modules can still hold different values from before they were combined.
    std::vector<Json> logged, preferences;
    for (auto page : members) logged.push_back(read_worker_preferences(page->directory));
    for (auto page : injected) preferences.push_back(read_worker_preferences(page->directory));

    using Modes = std::vector<std::pair<std::string, std::wstring>>;
    const Modes modes{{"off", L"None"}, {"mod", L"Mod logs"}, {"detailed", L"Detailed debug logs"}};
    ComboBox logging;
    logging.MinWidth(180); // Every choice fits, so the button beside it stays in place.
    logging.VerticalAlignment(VerticalAlignment::Center);
    set_accessible_name(logging, L"Debug logging");
    for (const auto& [key, title] : modes) {
        logging.Items().Append(box_value(title));
        if (std::ranges::all_of(logged, [&](const Json& saved) { return logging_mode(saved) == key; })) {
            logging.SelectedIndex(static_cast<int32_t>(logging.Items().Size() - 1));
        }
    }
    // After a failed save, the controls go back to what is saved.
    auto show_saved = [this] { view.DispatcherQueue().TryEnqueue([this] { render(); }); };
    logging.SelectionChanged([this, members, modes, tell, show_saved](auto const& sender, auto&&) {
        const auto index = sender.template as<ComboBox>().SelectedIndex();
        if (index < 0) return;
        bool saved = true;
        for (auto page : members) saved &= ask_host(host, HostAction::logging, page->id() + ' ' + modes[index].first) != 0;
        refresh_log_item();
        tell(saved ? L"Saved." : Notice(L"Could not save this option.", true));
        if (!saved) show_saved();
    });
    row(L"Debug logging", L"Can be useful for troubleshooting issues with the mod.", buttons({button(L"Show log output", [this] { show_log(); }), logging}));

    if (!combined) settings_text();

    if (!injected.empty()) {
        auto save_option = [this, injected, tell](const char* key, Json value) {
            bool saved = true;
            for (auto page : injected) saved &= ask_host(host, HostAction::processes, page->id() + ' ' + Json{{key, value}}.dump()) != 0;
            tell(saved ? L"Saved." : Notice(L"Could not save this option.", true));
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
            set_brushes(warning, {{L"Foreground", L"SystemFillColorCautionBrush"}});
            warning.Visibility(Visibility::Collapsed);
            auto last_saved = std::make_shared<hstring>(initial);
            Button save;
            save.Content(box_value(L"Save"));
            save.IsEnabled(false);
            auto commit = [box, save, last_saved, save_option, key, injected] {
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
                injected.front()->typed.erase(key);
            };
            save.Click([commit](auto&&, auto&&) { commit(); });
            Input::KeyboardAccelerator shortcut;
            shortcut.Key(Windows::System::VirtualKey::S);
            shortcut.Modifiers(Windows::System::VirtualKeyModifiers::Control);
            shortcut.ScopeOwner(box);
            shortcut.Invoked([commit](auto&&, Input::KeyboardAcceleratorInvokedEventArgs const& event) { commit(); event.Handled(true); });
            save.KeyboardAccelerators().Append(shortcut);
            set_accessible_name(save, L"Save " + std::wstring(title));
            auto edited = [save, warning, last_saved, key, owner = injected.front()](const std::wstring& value) {
                save.IsEnabled(value != *last_saved);
                if (value == *last_saved) owner->typed.erase(key);
                else owner->typed[key] = value;
                std::wstring invalid;
                for (wchar_t character : std::wstring_view(L"\"/<>|")) if (value.find(character) != value.npos) invalid += (invalid.empty() ? L"" : L" ") + std::wstring(1, character);
                warning.Text(L"The process list contains invalid characters which will be stripped: " + invalid);
                warning.Visibility(invalid.empty() ? Visibility::Collapsed : Visibility::Visible);
            };
            if (const auto typed = injected.front()->typed.find(key); typed != injected.front()->typed.end()) box.Text(typed->second);
            edited(std::wstring(box.Text()));
            box.TextChanged([edited](auto const& sender, auto&&) { edited(std::wstring(sender.template as<TextBox>().Text())); });
            StackPanel editor;
            editor.Spacing(8);
            editor.Children().Append(box);
            editor.Children().Append(warning);
            editor.Children().Append(save);
            row(title, detail, nullptr, editor);
        };
        auto option = [&](std::wstring_view title, std::wstring_view detail, const char* key) {
            const bool on = std::ranges::any_of(preferences, [&](const Json& saved) { return saved.value(key, false); });
            row(title, detail, toggle(title, on, [save_option, show_saved, key](bool value) { if (!save_option(key, value)) show_saved(); }));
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
        auto tray = toggle(start_in_tray_title(), start_in_tray(), [this](bool on) { set_start_in_tray(on); });
        tray.IsEnabled(startup_mode()); // It only matters when the app starts with Windows.
        row(start_in_tray_title(), {}, tray);
        ComboBox startup;
        set_accessible_name(startup, L"Run at startup");
        for (const auto& choice : startup_modes()) startup.Items().Append(box_value(choice.title));
        startup.SelectedIndex(startup_mode());
        startup.SelectionChanged([this, tray](auto const& sender, auto&&) {
            auto control = sender.template as<ComboBox>();
            const auto index = control.SelectedIndex();
            if (index < 0 || index == startup_mode()) return;
            set_startup(startup_modes()[index].mode);
            control.SelectedIndex(startup_mode());
            tray.IsEnabled(startup_mode());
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
// A card that opens a section on a page of its own.
Button SettingsWindow::section_link(ModulePage& page, SettingsSection& item) {
    auto row = columns({GridUnitType::Star, GridUnitType::Auto, GridUnitType::Auto});
    row.ColumnSpacing(12);
    StackPanel texts;
    texts.Spacing(2);
    auto title = paragraph(item.title);
    title.FontSize(15);
    auto summary = secondary(item.summary);
    summary.TextWrapping(TextWrapping::NoWrap);
    summary.TextTrimming(TextTrimming::CharacterEllipsis);
    texts.Children().Append(title);
    texts.Children().Append(summary);
    Shapes::Ellipse unsaved;
    unsaved.Width(8);
    unsaved.Height(8);
    set_brushes(unsaved, {{L"Fill", L"AccentFillColorDefaultBrush"}});
    unsaved.Visibility(Visibility::Collapsed);
    ToolTipService::SetToolTip(unsaved, box_value(L"Unsaved changes"));
    auto chevron = glyph("\xEE\x9D\xAC");
    chevron.FontSize(12);
    Grid::SetColumn(unsaved, 1);
    Grid::SetColumn(chevron, 2);
    for (UIElement part : {UIElement(texts), UIElement(unsaved), UIElement(chevron)}) row.Children().Append(part);
    auto link = button(L"", [this, module = static_cast<size_t>(&page - pages.data()), path = item.path] { open_section(module, path); ignore_second_click(); });
    link.Content(row);
    set_brushes(link, {{L"Background", L"CardBackgroundFillColorDefaultBrush"}, {L"BorderBrush", L"CardStrokeColorDefaultBrush"}});
    link.CornerRadius({7, 7, 7, 7});
    link.Padding({14, 10, 14, 10});
    link.HorizontalAlignment(HorizontalAlignment::Stretch);
    link.HorizontalContentAlignment(HorizontalAlignment::Stretch);
    set_accessible_name(link, item.title);
    item.unsaved = unsaved;
    return link;
}

// Show the settings outside sections first, then each section under a heading or behind a link. Or show only one section.
void SettingsWindow::render_fields(ModulePage& page, StackPanel panel, Layout layout, const std::string& only) {
    rendering = true;
    page.visibility.clear();
    page.containers.clear();
    page.sections.clear();
    panel.Children().Clear();
    auto build_field = [&](const Json& schema, Level level) {
        auto key = schema.at("key").get<std::string>();
        return field(page, schema, page.draft.at(key), page.defaults.at(key), key, key, level);
    };
    auto add_name = [&](SettingsSection& item, const Json& schema, const std::string& declaration) {
        item.summary += (item.summary.empty() ? L"" : L", ") + setting_title(page, schema, declaration);
    };
    std::set<std::string> placed;
    for (const auto& arranged : page.definition.at("presentation").value("sections", Json::array())) {
        const auto title = arranged.at("title").get<std::string>();
        SettingsSection item{"section:" + title, wide(title)};
        item.contents.Spacing(6);
        for (const auto& definition : arranged.at("cards")) {
            StackPanel fields;
            const auto card_title = definition.value("title", "");
            for (const auto& key : definition.at("fields")) {
                auto setting = std::ranges::find_if(page.schema, [&](auto const& schema) { return schema.at("key") == key; });
                if (setting == page.schema.end()) continue;
                fields.Children().Append(build_field(*setting, Level::nested));
                item.keys.push_back(key.get<std::string>());
                page.visibility.at(item.keys.back()).text += L'\n' + wide(title) + L'\n' + wide(card_title);
                add_name(item, *setting, item.keys.back());
                placed.insert(item.keys.back());
            }
            FrameworkElement shown = card_title.empty() ? FrameworkElement(card(fields))
                : grouping(page, item.path + '/' + card_title, wide(card_title), fields, definition.value("collapsed", true));
            item.contents.Children().Append(shown);
            page.containers.emplace_back(shown, fields);
        }
        page.containers.emplace_back(item.contents, item.contents);
        page.sections.push_back(std::move(item));
    }
    StackPanel loose;
    loose.Spacing(6);
    SettingsSection all{"*", L"All settings", {}, loose};
    for (const auto& schema : page.schema) {
        const auto key = schema.at("key").get<std::string>();
        if (placed.contains(key)) continue;
        auto control = build_field(schema, Level::page);
        if (page.defaults.at(key).is_object()) {
            SettingsSection item{key, setting_title(page, schema, key), {}, control.as<StackPanel>(), {key}};
            for (const auto& child : schema.at("value")) add_name(item, child, key + '.' + child.at("key").get<std::string>());
            page.sections.push_back(std::move(item));
        } else {
            loose.Children().Append(control);
            all.keys.push_back(key);
            add_name(all, schema, key);
        }
    }
    page.containers.emplace_back(loose, loose);
    // Keep a mod without groups from pushing the next one's links down the page.
    if (layout == Layout::links && page.sections.empty() && all.keys.size() > 3 && entries[*current].modules.size() > 1) page.sections.push_back(std::move(all));
    else if (only.empty() && !all.keys.empty()) panel.Children().Append(loose);
    for (auto& item : page.sections) {
        if (!only.empty()) {
            if (item.path == only) panel.Children().Append(item.contents);
            continue;
        }
        if (layout == Layout::links) item.shown = section_link(page, item);
        else {
            auto expander = grouping(page, item.path, item.title, item.contents, false);
            expander.Style(heading_style());
            if (panel.Children().Size()) expander.Margin({0, 8, 0, 0});
            item.shown = expander;
        }
        panel.Children().Append(item.shown);
    }
    if (page.schema.empty() && query.empty()) panel.Children().Append(paragraph(L"This module has no settings."));
    rendering = false;
    refresh_visibility(page);
}
void SettingsWindow::apply(ModulePage& page) {
    try {
        page.commit();
        auto result = ask_host(host, HostAction::apply, page.id());
        const bool done = result == 5 || result == 2;
        page.notice = {result == 5 ? L"Settings saved." : result == 2 ? L"Settings saved. The module is off."
            : result == 4 ? L"Settings saved, but the module could not use them. " + wide(load_json(page.directory / L"controller.json").value("detail", ""))
            : L"Settings saved, but the app did not respond.", !done};
        page.saved_at = done ? GetTickCount64() : 0;
        page.read_controller(); // Applying can start the module. poll() would clear the notice because of that.
    } catch (const std::exception& error) { page.notice = {L"Could not save settings. " + wide(error.what()), true}; }
    refresh_status();
}

// What is in the settings editors goes into the draft. Stops at the first mistake and shows it, on the Advanced page only as a message.
bool SettingsWindow::read_texts(bool open_mistake) {
    for (auto index : entries[*current].modules) {
        auto& page = pages[index];
        const auto typed = page.typed.find("yaml");
        if (typed == page.typed.end()) continue;
        std::optional<size_t> line;
        try {
            auto source = utf8(typed->second);
            page.replace_draft(merge_defaults(page.defaults, settings_from_yaml(source, page.schema), true));
            page.yaml_text = std::move(source);
            page.typed.erase(typed);
            page.notice.clear();
            continue;
        } catch (const SettingsTextError& error) {
            page.notice = {wide(error.what()), true};
            line = error.line;
        } catch (const std::exception& error) { page.notice = {wide(error.what()), true}; }
        if (open_mistake) {
            if (advanced) {
                advanced = false;
                textual = true;
                named<SelectorBar>(view, L"Views").Items().GetAt(0).IsSelected(true);
                render();
                view.UpdateLayout();
            }
            for (const auto& [owner, box] : editors) if (owner == &page && line) {
                const std::wstring written(box.Text());
                size_t start = 0;
                for (auto end = written.find(L'\r'); *line && end != written.npos; end = written.find(L'\r', start), --*line) start = end + 1;
                const auto end = (std::min)(written.find(L'\r', start), written.size());
                box.Focus(FocusState::Programmatic);
                box.Select(static_cast<int32_t>(start), static_cast<int32_t>(end - start));
            }
        }
        refresh_status();
        return false;
    }
    return true;
}

void SettingsWindow::set_textual(bool on) {
    if (textual == on) return;
    notice.clear();
    clear_search();
    if (!on && !read_texts()) return refresh_header(); // The switch goes back to Text.
    textual = on;
    render();
}

// Settings as text, in place of the form.
UIElement SettingsWindow::text_editor(ModulePage& page) {
    if (page.schema.empty()) return paragraph(L"This module has no settings.");
    TextBox box;
    box.AcceptsReturn(true); // Before the text, which is cut off after its first line otherwise.
    box.TextWrapping(TextWrapping::Wrap);
    box.IsSpellCheckEnabled(false);
    box.Padding({8, 6, 8, 6});
    box.FontFamily(Media::FontFamily(L"Consolas"));
    ScrollViewer::SetVerticalScrollBarVisibility(box, ScrollBarVisibility::Auto);
    set_accessible_name(box, L"Settings of " + page.name() + L" as YAML");
    box.Text(page.shown_text());
    box.TextChanged([this, &page](auto const& sender, auto&&) {
        std::wstring next(sender.template as<TextBox>().Text());
        std::ranges::replace(next, L'\r', L'\n');
        if (next == page.shown_text()) return;
        if (next == page.saved_text()) page.typed.erase("yaml");
        else page.typed["yaml"] = std::move(next);
        page.notice.clear();
        refresh_status();
    });
    editors.emplace_back(&page, box);
    return box;
}

// Share the height of the page between its editors.
void SettingsWindow::size_editors() {
    if (editors.empty()) return;
    const double titles = entries[*current].modules.size() > 1 ? 52.0 * entries[*current].modules.size() : 0;
    const double height = (named<ScrollViewer>(view, L"SettingsScroll").ActualHeight() - titles - 1) / editors.size();
    for (const auto& [page, box] : editors) box.Height((std::max)(height, 180.0));
}

#ifdef WINDSTRAP_BUNDLER
std::shared_ptr<void> preview_settings(StackPanel target, Json module) {
    auto preview = std::make_shared<SettingsWindow>(target, std::move(module));
    preview->render_fields(preview->pages.front(), target);
    return preview;
}
#else
void show_application() {
    if (wcsstr(GetCommandLineW(), L" --progress")) static ProgressWindow progress;
    else static SettingsWindow application;
}
#endif
}  // namespace kit::ui
