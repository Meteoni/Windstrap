// SPDX-License-Identifier: GPL-3.0-only
#pragma once
#include "ui.hpp"
#include <functional>
#include <optional>

namespace kit::ui {
using Choices = std::vector<std::pair<std::string, std::wstring>>;
inline ComboBox combo(std::wstring_view name, const Choices& choices, const std::string& selected) {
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
inline std::string selection(ComboBox const& control) {
    auto item = control.SelectedItem().try_as<ComboBoxItem>();
    return item ? text(unbox_value<hstring>(item.Tag())) : "";
}

// Edits the app's tray icon on a picture of it. The menu copies the metrics and colors of a native
// Windows 11 menu, so the author arranges what users will see.
class TrayEditor : public std::enable_shared_from_this<TrayEditor> {
public:
    // The app's icon has no ID. The others are modules whose own menu can hold the Settings item.
    struct Icon {
        std::string id;
        std::wstring name;
        std::string glyph;
        fs::path image;
        std::vector<std::string> items;
    };
    using Save = std::function<std::wstring(const Json&)>; // Returns what is wrong, if anything.

    TrayEditor(Json tray, Choices modules, std::vector<Icon> icons, Save save)
        : draft(std::move(tray)), targets(std::move(modules)), icons(std::move(icons)), save(std::move(save)) {}

    void show(Grid const& area, Border const& side, StackPanel const& page) {
        body = page;
        side_pane = side;
        stage = Markup::XamlReader::Load(stage_xaml).as<Grid>();
        menu = named<ListView>(stage, L"Menu");
        tray = named<ListView>(stage, L"Icons");
        owner = draft.value("settingsIn", "");
        if (!find_icon(owner)) owner.clear();

        error.TextWrapping(TextWrapping::Wrap);
        error.Foreground(theme_brush(L"SystemFillColorCriticalBrush"));
        error.Visibility(Visibility::Collapsed);
        details.Spacing(6);
        palette_title = heading(L"Add to menu", 18);
        palette_title.Margin({1, 10, 0, 0});
        fill_palette();
        palette_card = card(palette, {0, 3, 0, 3});
        for (UIElement part : std::initializer_list<UIElement>{error, details, palette_title, palette_card}) body.Children().Append(part);

        menu.SelectionChanged(on([](TrayEditor& self, auto&&, auto&&) {
            if (self.rendering) return;
            self.selected = self.menu.SelectedIndex();
            self.outline_selection();
            self.render_details();
        }));
        menu.PreviewKeyDown(on([](TrayEditor& self, auto&&, Input::KeyRoutedEventArgs const& event) { self.key(event); }));
        menu.DragItemsStarting(on([](TrayEditor& self, auto&&, DragItemsStartingEventArgs const& event) {
            // The list reports the content of an item instead of the item.
            const auto content = event.Items().GetAt(0);
            for (uint32_t index = 0; index < self.menu.Items().Size(); ++index) {
                if (self.menu.Items().GetAt(index).as<ListViewItem>().Content() != content) continue;
                const auto item = self.owner.empty() ? self.items()[index] : Json{{"action", "settings"}};
                const auto name = !self.owner.empty() ? self.settings_caption() : item["action"] == "separator" ? L"Separator" : self.caption(item);
                return self.start_drag(event, {item["action"], static_cast<int>(index), true, name});
            }
            event.Cancel(true);
        }));
        menu.DragItemsCompleted(on([](TrayEditor& self, auto&&, auto&&) { self.end_drag(); }));
        auto frame = named<Grid>(stage, L"MenuFrame");
        frame.DragOver(on([](TrayEditor& self, auto&&, DragEventArgs const& event) {
            if (!self.dragged) return;
            accept(event, (self.dragged->from_menu ? L"Move " : L"Add ") + self.dragged->name, false);
            self.show_insertion(self.position(event));
        }));
        frame.DragLeave(on([](TrayEditor& self, auto&&, auto&&) { self.show_insertion(-1); }));
        frame.Drop(on([](TrayEditor& self, auto&&, DragEventArgs const& event) {
            if (!self.dragged) return;
            event.Handled(true);
            self.later([drag = *self.dragged, position = self.position(event)](TrayEditor& self) { self.drop(drag, position); });
        }));

        tray.ItemClick(on([](TrayEditor& self, auto&&, ItemClickEventArgs const& event) { self.choose(tag(event.ClickedItem())); }));
        area_changed = area.SizeChanged(auto_revoke, on([](TrayEditor& self, auto&&, SizeChangedEventArgs const& event) { self.place(event.NewSize().Width); }));
        stage.ActualThemeChanged(on([](TrayEditor& self, auto&&, auto&&) { self.render_menu(); }));

        // The taskbar has a light or dark setting of its own.
        DWORD light = 0, size = sizeof(light);
        RegGetValueW(HKEY_CURRENT_USER, L"Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize", L"SystemUsesLightTheme",
            RRF_RT_REG_DWORD, nullptr, &light, &size);
        named(stage, L"Taskbar").RequestedTheme(light ? ElementTheme::Light : ElementTheme::Dark);
        wchar_t time[64]{}, date[64]{};
        GetTimeFormatEx(LOCALE_NAME_USER_DEFAULT, TIME_NOSECONDS, nullptr, nullptr, time, ARRAYSIZE(time));
        GetDateFormatEx(LOCALE_NAME_USER_DEFAULT, DATE_SHORTDATE, nullptr, nullptr, date, ARRAYSIZE(date), nullptr);
        named<TextBlock>(stage, L"Clock").Text(std::wstring(time) + L"\n" + date);

        place(area.ActualWidth());
        render_icons();
        render();
    }

    // Dropping an item away from the menu removes it.
    bool drag_outside(DragEventArgs const& event) {
        if (!dragged) return false;
        if (dragged->from_menu) accept(event, L"Remove");
        else event.AcceptedOperation(Operation::None);
        return true;
    }
    bool drop_outside() {
        if (!dragged) return false;
        if (dragged->from_menu) later([index = dragged->index](TrayEditor& self) { self.remove(index); });
        return true;
    }

private:
    using Operation = Windows::ApplicationModel::DataTransfer::DataPackageOperation;
    struct Drag {
        std::string action;
        int index = -1;
        bool from_menu = false;
        std::wstring name;
    };

    Json draft;
    Choices targets;
    std::vector<Icon> icons;
    Save save;
    std::string owner; // The icon whose menu is open.
    int selected = -1;
    bool rendering = false;
    std::optional<bool> beside;
    std::optional<Drag> dragged;
    StackPanel body{nullptr}, details;
    Border side_pane{nullptr};
    Grid stage{nullptr};
    ListView menu{nullptr}, tray{nullptr}, palette;
    TextBlock palette_title{nullptr}, error;
    Border palette_card{nullptr};
    FrameworkElement::SizeChanged_revoker area_changed;

    static constexpr auto stage_xaml = LR"(
<Grid xmlns="http://schemas.microsoft.com/winfx/2006/xaml/presentation" xmlns:x="http://schemas.microsoft.com/winfx/2006/xaml"
      Background="{ThemeResource SolidBackgroundFillColorBaseBrush}" BorderBrush="{ThemeResource CardStrokeColorDefaultBrush}"
      BorderThickness="1" CornerRadius="7" MinHeight="230">
  <Grid.Resources>
    <ResourceDictionary>
      <ResourceDictionary.ThemeDictionaries>
        <ResourceDictionary x:Key="Default">
          <SolidColorBrush x:Key="MenuBackground" Color="#2C2C2C"/><SolidColorBrush x:Key="MenuBorder" Color="#3E3E3E"/>
          <SolidColorBrush x:Key="MenuHot" Color="#353535"/><SolidColorBrush x:Key="MenuLine" Color="#3E3E3E"/>
          <SolidColorBrush x:Key="MenuText" Color="#FFFFFF"/><SolidColorBrush x:Key="MenuDisabledText" Color="#797979"/>
          <SolidColorBrush x:Key="TaskbarBackground" Color="#1C1C1C"/><SolidColorBrush x:Key="TaskbarHot" Color="#2D2D2D"/>
        </ResourceDictionary>
        <ResourceDictionary x:Key="Light">
          <SolidColorBrush x:Key="MenuBackground" Color="#F9F9F9"/><SolidColorBrush x:Key="MenuBorder" Color="#E5E5E5"/>
          <SolidColorBrush x:Key="MenuHot" Color="#F0F0F0"/><SolidColorBrush x:Key="MenuLine" Color="#D7D7D7"/>
          <SolidColorBrush x:Key="MenuText" Color="#000000"/><SolidColorBrush x:Key="MenuDisabledText" Color="#9F9F9F"/>
          <SolidColorBrush x:Key="TaskbarBackground" Color="#EEEEEE"/><SolidColorBrush x:Key="TaskbarHot" Color="#FAFAFA"/>
        </ResourceDictionary>
      </ResourceDictionary.ThemeDictionaries>
      <Style x:Key="MenuItem" TargetType="ListViewItem">
        <Setter Property="MinHeight" Value="0"/><Setter Property="MinWidth" Value="0"/>
        <Setter Property="UseSystemFocusVisuals" Value="True"/><Setter Property="FocusVisualMargin" Value="3,0"/>
        <Setter Property="HorizontalContentAlignment" Value="Stretch"/>
        <Setter Property="Template"><Setter.Value>
          <ControlTemplate TargetType="ListViewItem">
            <Grid Background="Transparent">
              <VisualStateManager.VisualStateGroups><VisualStateGroup x:Name="CommonStates">
                <VisualState x:Name="Normal"/>
                <VisualState x:Name="PointerOver"><VisualState.Setters><Setter Target="Plate.Background" Value="{ThemeResource MenuHot}"/></VisualState.Setters></VisualState>
                <VisualState x:Name="Pressed"><VisualState.Setters><Setter Target="Plate.Background" Value="{ThemeResource MenuHot}"/></VisualState.Setters></VisualState>
                <VisualState x:Name="Selected"><VisualState.Setters><Setter Target="Plate.Background" Value="{ThemeResource MenuHot}"/></VisualState.Setters></VisualState>
                <VisualState x:Name="PointerOverSelected"><VisualState.Setters><Setter Target="Plate.Background" Value="{ThemeResource MenuHot}"/></VisualState.Setters></VisualState>
                <VisualState x:Name="PressedSelected"><VisualState.Setters><Setter Target="Plate.Background" Value="{ThemeResource MenuHot}"/></VisualState.Setters></VisualState>
              </VisualStateGroup></VisualStateManager.VisualStateGroups>
              <Border x:Name="Plate" Margin="3,0" CornerRadius="4"/>
              <ContentPresenter HorizontalContentAlignment="Stretch"/>
            </Grid>
          </ControlTemplate>
        </Setter.Value></Setter>
      </Style>
)" LR"(
      <Style x:Key="TrayIcon" TargetType="ListViewItem">
        <Setter Property="MinHeight" Value="0"/><Setter Property="MinWidth" Value="0"/><Setter Property="UseSystemFocusVisuals" Value="True"/>
        <Setter Property="Template"><Setter.Value>
          <ControlTemplate TargetType="ListViewItem">
            <Grid Background="Transparent" Width="32" Height="40">
              <VisualStateManager.VisualStateGroups><VisualStateGroup x:Name="CommonStates">
                <VisualState x:Name="Normal"/>
                <VisualState x:Name="PointerOver"><VisualState.Setters><Setter Target="Plate.Background" Value="{ThemeResource TaskbarHot}"/></VisualState.Setters></VisualState>
                <VisualState x:Name="Pressed"><VisualState.Setters><Setter Target="Plate.Background" Value="{ThemeResource TaskbarHot}"/></VisualState.Setters></VisualState>
                <VisualState x:Name="Selected"><VisualState.Setters>
                  <Setter Target="Plate.Background" Value="{ThemeResource TaskbarHot}"/><Setter Target="Mark.Visibility" Value="Visible"/></VisualState.Setters></VisualState>
                <VisualState x:Name="PointerOverSelected"><VisualState.Setters>
                  <Setter Target="Plate.Background" Value="{ThemeResource TaskbarHot}"/><Setter Target="Mark.Visibility" Value="Visible"/></VisualState.Setters></VisualState>
                <VisualState x:Name="PressedSelected"><VisualState.Setters>
                  <Setter Target="Plate.Background" Value="{ThemeResource TaskbarHot}"/><Setter Target="Mark.Visibility" Value="Visible"/></VisualState.Setters></VisualState>
              </VisualStateGroup></VisualStateManager.VisualStateGroups>
              <Border x:Name="Plate" Margin="1,4" CornerRadius="4"/>
              <Border x:Name="Mark" Visibility="Collapsed" Width="12" Height="3" CornerRadius="1.5" VerticalAlignment="Bottom" Margin="0,0,0,5"
                      Background="{ThemeResource AccentFillColorDefaultBrush}"/>
              <ContentPresenter HorizontalAlignment="Center" VerticalAlignment="Center"/>
            </Grid>
          </ControlTemplate>
        </Setter.Value></Setter>
      </Style>
    </ResourceDictionary>
  </Grid.Resources>
  <Grid.RowDefinitions><RowDefinition Height="*"/><RowDefinition Height="Auto"/></Grid.RowDefinitions>
  <Grid VerticalAlignment="Bottom">
  <Grid.RowDefinitions><RowDefinition Height="Auto"/><RowDefinition Height="*"/></Grid.RowDefinitions>
  <TextBlock x:Name="Note" Margin="18,14,20,0" FontSize="12" TextWrapping="Wrap" TextAlignment="Right" Foreground="{ThemeResource TextFillColorSecondaryBrush}"/>
  <Grid x:Name="MenuFrame" Grid.Row="1" Margin="12,10,18,10" MinWidth="130" HorizontalAlignment="Right"
        AllowDrop="True" Background="{ThemeResource MenuBackground}" BorderBrush="{ThemeResource MenuBorder}" BorderThickness="1" CornerRadius="8"
        Translation="0,0,24">
    <Grid.Shadow><ThemeShadow/></Grid.Shadow>
    <ListView x:Name="Menu" Padding="0,1" SelectionMode="Single" CanDragItems="True" AutomationProperties.Name="Menu preview">
      <ListView.ItemContainerTransitions><TransitionCollection/></ListView.ItemContainerTransitions>
    </ListView>
    <TextBlock x:Name="Empty" Text="Drop items here" Margin="20,18" FontSize="12" HorizontalAlignment="Center" Visibility="Collapsed"
               Foreground="{ThemeResource MenuDisabledText}"/>
    <Border x:Name="Insertion" Height="2" Margin="6,0" CornerRadius="1" VerticalAlignment="Top" IsHitTestVisible="False" Visibility="Collapsed"
            Background="{ThemeResource AccentFillColorDefaultBrush}"/>
  </Grid>
  </Grid>
  <Border x:Name="Taskbar" Grid.Row="1" CornerRadius="0,0,6,6">
    <Grid Background="{ThemeResource TaskbarBackground}" CornerRadius="0,0,6,6" Padding="8,0,10,0" ColumnSpacing="6">
      <Grid.ColumnDefinitions><ColumnDefinition Width="*"/><ColumnDefinition Width="Auto"/></Grid.ColumnDefinitions>
      <ListView x:Name="Icons" HorizontalAlignment="Right" SelectionMode="Single" IsItemClickEnabled="True" AutomationProperties.Name="Tray icons"
                ScrollViewer.HorizontalScrollMode="Enabled" ScrollViewer.HorizontalScrollBarVisibility="Hidden" ScrollViewer.VerticalScrollMode="Disabled">
        <ListView.ItemsPanel><ItemsPanelTemplate><ItemsStackPanel Orientation="Horizontal"/></ItemsPanelTemplate></ListView.ItemsPanel>
        <ListView.ItemContainerTransitions><TransitionCollection/></ListView.ItemContainerTransitions>
      </ListView>
      <TextBlock x:Name="Clock" Grid.Column="1" FontSize="11" TextAlignment="Right" VerticalAlignment="Center" AutomationProperties.AccessibilityView="Raw"/>
    </Grid>
  </Border>
</Grid>)";

    // XAML can still raise an event after the page that owned the control is gone.
    template <typename Handler>
    auto on(Handler handler) {
        return [weak = weak_from_this(), handler](auto const& sender, auto const& event) {
            if (auto self = weak.lock()) handler(*self, sender, event);
        };
    }
    // Lists can't change while a drag from them is still being completed.
    void later(auto change) {
        stage.DispatcherQueue().TryEnqueue([weak = weak_from_this(), change] { if (auto self = weak.lock()) change(*self); });
    }

    Json& items() { return draft.at("items"); }
    const Icon* find_icon(const std::string& id) const {
        auto found = std::ranges::find(icons, id, &Icon::id);
        return found == icons.end() ? nullptr : &*found;
    }
    bool settings_here() const { return !owner.empty() && draft.value("settingsIn", "") == owner; }
    static bool targeted(const std::string& action) { return action == "toggle" || action == "restart"; }
    static std::string tag(Windows::Foundation::IInspectable const& item) {
        auto element = item.try_as<FrameworkElement>();
        return element && element.Tag() ? text(unbox_value<hstring>(element.Tag())) : "";
    }
    static std::wstring action_name(const std::string& action) {
        return action == "settings" ? L"Open Settings" : action == "toggle" ? L"Enable / Disable module" : action == "restart" ? L"Restart module"
            : action == "separator" ? L"Separator" : L"Quit app";
    }
    // Must match TrayHost::menu.
    std::wstring default_label(const Json& item) const {
        const auto action = item.value("action", ""), id = item.value("module", "");
        if (action == "settings") return L"Settings";
        if (action == "quit") return L"Quit";
        auto target = std::ranges::find(targets, id, &Choices::value_type::first);
        auto name = target == targets.end() ? wide(id) : target->second;
        return action == "restart" ? L"Restart " + name : name;
    }
    std::wstring caption(const Json& item) const {
        const auto custom = wide(item.value("label", ""));
        return (item.value("action", "") == "toggle" ? L"Disable " : L"") + (custom.empty() ? default_label(item) : custom);
    }
    std::wstring settings_caption() const {
        const auto custom = wide(draft.value("settingsLabel", ""));
        return custom.empty() ? icons.front().name + L" settings" : custom;
    }

    Media::Brush brush(std::wstring_view name) const {
        const auto theme = stage.ActualTheme() == ElementTheme::Light ? L"Light" : L"Default";
        return stage.Resources().ThemeDictionaries().Lookup(box_value(theme)).as<ResourceDictionary>().Lookup(box_value(hstring(name))).as<Media::Brush>();
    }

    void place(double width) {
        const bool fits = width >= 620;
        if (beside == fits || !width) return;
        beside = fits;
        side_pane.Child(nullptr);
        uint32_t index;
        if (body.Children().IndexOf(stage, index)) body.Children().RemoveAt(index);
        stage.Width(fits ? 300 : std::numeric_limits<double>::quiet_NaN());
        stage.Margin({fits ? 14.0 : 0, 0, 0, fits ? 0.0 : 4});
        if (fits) side_pane.Child(stage);
        else body.Children().InsertAt(0, stage);
    }

    void fill_palette() {
        palette.SelectionMode(ListViewSelectionMode::None);
        palette.IsItemClickEnabled(true);
        palette.CanDragItems(true);
        set_accessible_name(palette, L"Add to menu");
        for (auto [action, symbol] : {std::pair{"settings", "\xEE\x9C\x93"}, {"toggle", "\xEF\x86\x9F"}, {"restart", "\xEE\x9C\xAC"},
                 {"separator", "\xEE\x9C\xB8"}, {"quit", "\xEE\x9F\xA8"}}) {
            Grid row;
            ColumnDefinition icon_column, name_column, grip_column;
            icon_column.Width({0, GridUnitType::Auto});
            grip_column.Width({0, GridUnitType::Auto});
            for (auto column : {icon_column, name_column, grip_column}) row.ColumnDefinitions().Append(column);
            row.ColumnSpacing(12);
            row.Children().Append(sidebar_icon(symbol));
            auto name = paragraph(action_name(action));
            Grid::SetColumn(name, 1);
            row.Children().Append(name);
            auto grip = glyph("\xEE\x9D\xAF");
            grip.FontSize(14);
            grip.Foreground(theme_brush(L"TextFillColorTertiaryBrush"));
            Grid::SetColumn(grip, 2);
            row.Children().Append(grip);
            row.Tag(box_value(label(action)));
            ListViewItem item;
            item.Content(row);
            item.Tag(row.Tag());
            item.HorizontalContentAlignment(HorizontalAlignment::Stretch);
            item.MinHeight(36);
            item.IsEnabled(!targeted(action) || !targets.empty());
            set_accessible_name(item, action_name(action));
            palette.Items().Append(item);
        }
        palette.ItemClick(on([](TrayEditor& self, auto&&, ItemClickEventArgs const& event) {
            const auto action = tag(event.ClickedItem());
            if (!action.empty()) self.drop({action}, self.selected < 0 ? self.menu.Items().Size() : self.selected + 1);
        }));
        palette.DragItemsStarting(on([](TrayEditor& self, auto&&, DragItemsStartingEventArgs const& event) {
            const auto action = tag(event.Items().GetAt(0));
            if (action.empty()) return event.Cancel(true);
            self.start_drag(event, {action, -1, false, action_name(action)});
        }));
        palette.DragItemsCompleted(on([](TrayEditor& self, auto&&, auto&&) { self.end_drag(); }));
    }

    void render_icons() {
        tray.Items().Clear();
        for (const auto& icon : icons) {
            ListViewItem item;
            item.Style(stage.Resources().Lookup(box_value(L"TrayIcon")).as<Style>());
            ContentPresenter picture;
            picture.Content(sidebar_icon(icon.glyph));
            picture.Tag(box_value(label(icon.id)));
            if (!icon.image.empty()) show_image(picture, icon.image);
            item.Content(picture);
            item.Tag(picture.Tag());
            set_accessible_name(item, icon.name);
            ToolTipService::SetToolTip(item, box_value(icon.name));
            item.AllowDrop(true);
            item.DragOver(on([id = icon.id, name = icon.name](TrayEditor& self, auto&&, DragEventArgs const& event) {
                // Only Settings can live in a module's own menu.
                if (!self.dragged || (!id.empty() && self.dragged->action != "settings")) return;
                accept(event, (self.dragged->from_menu ? L"Move to " : L"Add to ") + name);
            }));
            item.Drop(on([id = icon.id](TrayEditor& self, auto&&, DragEventArgs const& event) {
                if (!self.dragged || (!id.empty() && self.dragged->action != "settings")) return;
                event.Handled(true);
                self.later([id, drag = *self.dragged](TrayEditor& self) { self.drop_on_icon(id, drag); });
            }));
            tray.Items().Append(item);
        }
    }

    void render() {
        render_menu();
        render_details();
    }
    void render_menu() {
        rendering = true;
        menu.Items().Clear();
        NONCLIENTMETRICSW metrics{sizeof(metrics)};
        SystemParametersInfoForDpi(SPI_GETNONCLIENTMETRICS, sizeof(metrics), &metrics, 0, 96);
        const Media::FontFamily font(metrics.lfMenuFont.lfFaceName);
        const double size = std::abs(metrics.lfMenuFont.lfHeight);
        // An empty caption is a separator.
        auto line = [&](const std::wstring& value, std::wstring_view name, bool enabled) {
            Border row;
            row.BorderThickness({1, 1, 1, 1});
            row.CornerRadius({4, 4, 4, 4});
            row.Margin({3, 0, 3, 0});
            if (value.empty()) {
                Border rule;
                rule.Height(1);
                rule.Margin({3, 3, 3, 3});
                rule.Background(brush(L"MenuLine"));
                row.Child(rule);
            } else {
                auto text = paragraph(value);
                text.TextWrapping(TextWrapping::NoWrap);
                text.TextTrimming(TextTrimming::CharacterEllipsis);
                text.FontFamily(font);
                text.FontSize(size);
                text.Foreground(brush(enabled ? L"MenuText" : L"MenuDisabledText"));
                text.Margin({33, 2, 55, 2});
                row.Child(text);
            }
            ListViewItem item;
            item.Style(stage.Resources().Lookup(box_value(L"MenuItem")).as<Style>());
            item.Content(row);
            item.IsEnabled(enabled);
            set_accessible_name(item, name);
            menu.Items().Append(item);
        };
        const auto& icon = *find_icon(owner);
        if (owner.empty()) {
            for (const auto& item : items()) {
                const bool separator = item.value("action", "") == "separator";
                line(separator ? L"" : caption(item), separator ? L"Separator" : caption(item), true);
            }
            selected = (std::min)(selected, static_cast<int>(items().size()) - 1);
        } else {
            const bool here = settings_here(), top = draft.value("settingsAt", "") == "top";
            auto known = icon.items;
            auto repeated = std::ranges::unique(known, [](const auto& left, const auto& right) { return left.empty() && right.empty(); });
            known.erase(repeated.begin(), repeated.end());
            while (!known.empty() && known.back().empty()) known.pop_back();
            if (known.empty()) known.push_back("…");
            if (here && top) {
                line(settings_caption(), settings_caption(), true);
                line({}, L"Separator", false);
            }
            for (const auto& item : known) line(wide(item), item.empty() ? L"Separator" : wide(item), false);
            if (here && !top) {
                line({}, L"Separator", false);
                line(settings_caption(), settings_caption(), true);
            }
            selected = !here ? -1 : top ? 0 : static_cast<int>(menu.Items().Size()) - 1;
        }
        menu.SelectedIndex(selected);
        outline_selection();
        for (auto entry : tray.Items()) {
            auto item = entry.as<ListViewItem>();
            const auto id = tag(item);
            if (id == owner) tray.SelectedItem(item);
            // Windstrap's icon steps aside for the module that holds Settings.
            item.Content().as<UIElement>().Opacity(id.empty() && draft.contains("settingsIn") ? 0.4 : 1);
        }
        named(stage, L"Empty").Visibility(menu.Items().Size() ? Visibility::Collapsed : Visibility::Visible);
        const bool unreachable = draft.value("leftClick", "") != "menu" && draft.value("rightClick", "") != "menu";
        const auto holder = find_icon(draft.value("settingsIn", ""));
        auto note = named<TextBlock>(stage, L"Note");
        note.Text(!owner.empty() ? L"Read from the mod's source. The actual menu can differ."
            : holder && !holder->id.empty() ? L"Only shown while " + holder->name + L" has no tray icon."
            : unreachable ? L"Neither click shows this menu." : L"");
        rendering = false;
    }
    void outline_selection() {
        for (uint32_t index = 0; index < menu.Items().Size(); ++index) {
            auto row = menu.Items().GetAt(index).as<ListViewItem>().Content().as<Border>();
            row.BorderBrush(static_cast<int>(index) == selected ? theme_brush(L"AccentFillColorDefaultBrush") : nullptr);
        }
    }

    // Options of the selected menu item, or of the icon when no item is selected.
    void render_details() {
        details.Children().Clear();
        const bool here = settings_here();
        palette_title.Visibility(here ? Visibility::Collapsed : Visibility::Visible);
        palette_card.Visibility(palette_title.Visibility());
        for (auto entry : palette.Items()) {
            auto item = entry.as<ListViewItem>();
            item.Visibility(owner.empty() || tag(item) == "settings" ? Visibility::Visible : Visibility::Collapsed);
        }
        auto text_option = [&](std::wstring_view title, const std::string& value, const std::wstring& placeholder, auto change) {
            TextBox box;
            box.Width(190);
            box.Text(label(value));
            box.PlaceholderText(placeholder);
            set_accessible_name(box, title);
            box.TextChanged(on([change](TrayEditor& self, auto const& sender, auto&&) {
                change(self, text(sender.template as<TextBox>().Text()));
                self.render_menu();
                self.commit();
            }));
            details.Children().Append(setting_card(title, {}, box));
        };
        auto choice = [&](std::wstring_view title, const Choices& choices, const std::string& value, auto change) {
            auto control = combo(title, choices, value);
            control.Width(190);
            control.SelectionChanged(on([change](TrayEditor& self, auto const& sender, auto&&) {
                change(self, selection(sender.template as<ComboBox>()));
                self.render_menu();
                self.commit();
            }));
            details.Children().Append(setting_card(title, {}, control));
        };
        auto item_title = [&](const std::string& action, int index) {
            StackPanel control;
            Button command;
            auto icon = glyph("\xEE\x9D\x8D");
            icon.FontSize(15);
            command.Content(icon);
            command.Padding({8, 7, 8, 7});
            set_accessible_name(command, L"Remove");
            ToolTipService::SetToolTip(command, box_value(L"Remove"));
            command.Click(on([index](TrayEditor& self, auto&&, auto&&) { self.remove(index); }));
            control.Children().Append(command);
            details.Children().Append(setting_card(action_name(action), {}, control));
        };

        if (here) {
            item_title("settings", selected);
            text_option(L"Label", draft.value("settingsLabel", ""), icons.front().name + L" settings", [](TrayEditor& self, std::string value) {
                if (value.empty()) self.draft.erase("settingsLabel");
                else self.draft["settingsLabel"] = std::move(value);
            });
            choice(L"Position", {{"top", L"Top"}, {"bottom", L"Bottom"}}, draft.value("settingsAt", "bottom"),
                [](TrayEditor& self, const std::string& value) { self.set_place(value == "top"); });
        } else if (owner.empty() && selected >= 0) {
            const auto& item = items()[selected];
            const auto action = item.value("action", "");
            item_title(action, selected);
            if (action == "separator") return;
            text_option(L"Label", item.value("label", ""), default_label(item), [index = selected](TrayEditor& self, std::string value) {
                if (value.empty()) self.items()[index].erase("label");
                else self.items()[index]["label"] = std::move(value);
            });
            if (targeted(action)) {
                choice(L"Module", targets, item.value("module", ""), [index = selected](TrayEditor& self, std::string value) {
                    self.items()[index]["module"] = std::move(value);
                    self.later([](TrayEditor& self) { self.render_details(); }); // The label's placeholder names the module.
                });
            }
        } else if (owner.empty()) {
            const Choices clicks{{"settings", L"Open Settings"}, {"menu", L"Show tray menu"}, {"none", L"Do nothing"}};
            choice(L"Left click", clicks, draft.value("leftClick", "settings"), [](TrayEditor& self, std::string value) { self.draft["leftClick"] = std::move(value); });
            choice(L"Right click", clicks, draft.value("rightClick", "menu"), [](TrayEditor& self, std::string value) { self.draft["rightClick"] = std::move(value); });
        }
    }

    void commit() { error.Text(save(draft)); error.Visibility(error.Text().empty() ? Visibility::Collapsed : Visibility::Visible); }
    void changed() {
        render();
        commit();
    }
    void choose(const std::string& id) {
        owner = id;
        selected = -1;
        render();
    }
    void set_place(bool top) {
        if (top) draft["settingsAt"] = "top";
        else draft.erase("settingsAt");
    }
    // Take Settings out of a module's menu. The app's icon is the only way in again.
    void take_settings_back() {
        for (auto key : {"settingsIn", "settingsLabel", "settingsAt"}) draft.erase(key);
        const bool reachable = draft.value("leftClick", "") == "settings" || draft.value("rightClick", "") == "settings"
            || std::ranges::any_of(items(), [](const Json& item) { return item.value("action", "") == "settings"; });
        if (!reachable) items().insert(items().begin(), {{"action", "settings"}});
    }

    // Put an item into the open menu, before the item that is at this position now.
    void drop(const Drag& item, int position) {
        if (!owner.empty()) {
            draft["settingsIn"] = owner;
            set_place(position == 0);
        } else {
            Json moved{{"action", item.action}};
            if (item.from_menu) {
                moved = items()[item.index];
                items().erase(items().begin() + item.index);
                if (position > item.index) --position;
            } else if (targeted(item.action)) moved["module"] = targets.front().first;
            items().insert(items().begin() + position, std::move(moved));
            selected = position;
        }
        changed();
    }
    void drop_on_icon(const std::string& id, const Drag& item) {
        if (item.from_menu && id == owner) return;
        if (id.empty() && item.from_menu) take_settings_back();
        owner = id;
        selected = -1;
        if (id.empty() && !item.from_menu) return drop(item, static_cast<int>(items().size()));
        if (!id.empty()) {
            draft["settingsIn"] = id;
            set_place(false);
        }
        changed();
    }
    void remove(int index, bool select_next = false) {
        if (owner.empty()) items().erase(items().begin() + index);
        else take_settings_back();
        selected = select_next ? index : -1;
        changed();
    }

    void key(Input::KeyRoutedEventArgs const& event) {
        using Windows::System::VirtualKey;
        const bool up = event.Key() == VirtualKey::Up;
        if (selected < 0) return;
        if (event.Key() == VirtualKey::Delete) remove(selected, true);
        else if (event.Key() == VirtualKey::Escape && owner.empty()) choose(owner);
        else if ((up || event.Key() == VirtualKey::Down) && GetKeyState(VK_CONTROL) < 0) {
            if (!owner.empty()) drop({"settings"}, up ? 0 : 1);
            else if (up ? selected > 0 : selected + 1 < static_cast<int>(items().size())) drop({"", selected, true}, up ? selected - 1 : selected + 2);
        } else return;
        event.Handled(true);
        menu.UpdateLayout();
        if (selected >= 0) menu.Items().GetAt(selected).as<ListViewItem>().Focus(FocusState::Keyboard);
        else menu.Focus(FocusState::Keyboard);
    }

    // Over the menu, the picture of the dragged item would cover the place it goes to.
    static void accept(DragEventArgs const& event, std::wstring_view caption, bool show_item = true) {
        event.Handled(true);
        event.AcceptedOperation(Operation::Move);
        event.DragUIOverride().Caption(caption);
        event.DragUIOverride().IsGlyphVisible(false);
        event.DragUIOverride().IsContentVisible(show_item);
    }
    void start_drag(DragItemsStartingEventArgs const& event, Drag drag) {
        dragged = std::move(drag);
        event.Data().RequestedOperation(Operation::Move);
        event.Data().SetData(L"Windstrap.TrayItem", box_value(L"")); // Of no use to other apps.
    }
    void end_drag() {
        dragged.reset();
        show_insertion(-1);
    }
    // Where an item dropped at the pointer goes. A module's menu only offers its top and bottom.
    int position(DragEventArgs const& event) const {
        const int count = menu.Items().Size();
        const double pointer = event.GetPosition(menu).Y;
        if (!owner.empty()) return pointer < menu.ActualHeight() / 2 ? 0 : count;
        for (int index = 0; index < count; ++index) {
            auto item = menu.Items().GetAt(index).as<ListViewItem>();
            if (item.IsLoaded() && pointer < item.TransformToVisual(menu).TransformPoint({}).Y + item.ActualHeight() / 2) return index;
        }
        return count;
    }
    void show_insertion(int position) {
        auto mark = named(stage, L"Insertion");
        const int count = menu.Items().Size();
        mark.Visibility(position < 0 || !count ? Visibility::Collapsed : Visibility::Visible);
        if (position < 0 || !count) return;
        auto item = menu.Items().GetAt((std::min)(position, count - 1)).as<ListViewItem>();
        if (!item.IsLoaded()) return;
        const double top = item.TransformToVisual(menu).TransformPoint({}).Y + (position == count ? item.ActualHeight() : 0);
        mark.Margin({6, (std::max)(0.0, top - 1), 6, 0});
    }
};
}  // namespace kit::ui
